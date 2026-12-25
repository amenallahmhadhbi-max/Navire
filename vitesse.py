"""
Modèle v1 : vitesse optimale par tronçon (AIDAcosma, Méditerranée occidentale).

Principe
- Une décision par tronçon i : la vitesse v_i (nœuds, vitesse surface).
- Le navire doit arriver dans la fenêtre horaire du tronçon (heure de départ et
  heure d'arrivée fixées par l'itinéraire), avec une marge de sécurité.
- La houle ralentit le navire : vitesse fond = v_i * (1 - perte), perte = k * Hs.
- Carburant : puissance de propulsion ~ v^3 (loi cubique), calibrée sur P_PROP_MAX à V_MAX.
  Énergie de propulsion d'un tronçon = k * d * v^2 / (1 - perte).
- La charge hôtelière tourne pendant toute la fenêtre, donc elle est identique
  dans tous les scénarios.

Usage
  python modele_vitesse.py              # utilise les données intégrées (copie du graphe)
  python modele_vitesse.py --neo4j      # lit les tronçons dans Neo4j
  python modele_vitesse.py --neo4j --write   # et écrit les résultats dans les noeuds Leg

Variables d'environnement pour --neo4j : NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
(ne les écrivez jamais dans le fichier).
"""
import os
import sys

# ---------- HYPOTHESES (à présenter comme telles) ----------
V_MAX = 17.0          # nœuds, vitesse max (Meyer Werft)
P_PROP_MAX = 37.0     # MW, puissance de propulsion à V_MAX (Meyer Werft: 37 MW de propulsion)
P_HOTEL = 11.4        # MW, charge hôtelière : calée pour retrouver 4,17 t/h en mer à 11,2 nd (mesure EU MRV 2025)
SFC = 0.190           # t de carburant par MWh (hypothèse, ~190 g/kWh)
EF_CO2 = 2.688        # t CO2 par t de carburant (mesure 2025 : GNL + fuel liquide)
BUFFER_H = 1.0        # h de marge avant l'heure d'arrivée
LOSS_PER_M = 0.015    # perte de vitesse par mètre de houle (hypothèse)
V_FLOOR = 8.0         # nœuds, vitesse minimale d'exploitation (hypothèse)

K = P_PROP_MAX / V_MAX ** 3   # MW / nœud^3

# Données du graphe Neo4j (tronçons, fenêtres horaires, houle des zones traversées)
LEGS_FALLBACK = [
    # id, seq, distance (nm), fenêtre (h), houle moyenne (m), houle tempête (m)
    ("L1", 1, 118, 11.0, 1.7, 3.3),
    ("L2", 2, 198, 14.0, 2.1, 3.8),
    ("L3", 3, 216, 17.0, 1.9, 3.7),
    ("L4", 4, 160, 13.0, 1.9, 3.7),
    ("L5", 5, 478, 33.0, 1.7, 3.3),
]

QUERY = """
MATCH (l:Leg)-[:CROSSES]->(z:WeatherZone)
RETURN l.id AS id, l.seq AS seq, l.distanceNm AS d, l.availableH AS T,
       max(z.avgWaveM) AS hs, max(z.stormWaveM) AS hs_storm
ORDER BY seq
"""


def load_legs(use_neo4j):
    if not use_neo4j:
        return LEGS_FALLBACK
    from neo4j import GraphDatabase
    drv = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]),
    )
    with drv.session() as s:
        rows = [(r["id"], r["seq"], r["d"], r["T"], r["hs"], r["hs_storm"])
                for r in s.run(QUERY)]
    drv.close()
    return rows


def required_speed(d, T, hs):
    """Vitesse surface minimale pour arriver à l'heure, houle comprise."""
    loss = LOSS_PER_M * hs
    return d / ((T - BUFFER_H) * (1.0 - loss))


def leg_energy_prop(d, v, hs):
    """Énergie de propulsion (MWh) = K * d * v^2 / (1 - perte)."""
    return K * d * v ** 2 / (1.0 - LOSS_PER_M * hs)


def optimise_leg(d, T, hs):
    """Minimise l'énergie de propulsion sous contrainte d'arrivée. Retourne v, ou None si infaisable."""
    v_req = max(required_speed(d, T, hs), V_FLOOR)
    if v_req > V_MAX + 1e-9:
        return None
    try:  # vérification numérique par un solveur (le problème est convexe)
        from scipy.optimize import minimize_scalar
        res = minimize_scalar(lambda v: leg_energy_prop(d, v, hs),
                              bounds=(v_req, V_MAX), method="bounded",
                              options={"xatol": 1e-9})
        v_num = res.x
        assert abs(v_num - v_req) < 1e-3, "le minimum devrait être à la borne basse"
    except ImportError:
        pass
    return v_req


def evaluate(legs, speeds, hs_index):
    rows, e_prop, e_hotel = [], 0.0, 0.0
    for (lid, seq, d, T, hs, hs_st), v in zip(legs, speeds):
        h = (hs, hs_st)[hs_index]
        e_p = leg_energy_prop(d, v, h)
        e_h = P_HOTEL * T
        rows.append((lid, v, d / (v * (1 - LOSS_PER_M * h)), e_p))
        e_prop += e_p
        e_hotel += e_h
    fuel = (e_prop + e_hotel) * SFC
    return rows, e_prop, fuel


def main():
    global LOSS_PER_M
    use_neo4j = "--neo4j" in sys.argv
    legs = load_legs(use_neo4j)

    # --- Scénario de référence : une seule vitesse constante sur tout l'itinéraire ---
    v_ref = max(required_speed(d, T, hs) for _, _, d, T, hs, _ in legs)
    ref_speeds = [v_ref] * len(legs)

    # --- Scénario optimisé : une vitesse par tronçon ---
    opt_speeds = []
    for lid, seq, d, T, hs, hs_st in legs:
        v = optimise_leg(d, T, hs)
        if v is None:
            raise SystemExit(f"{lid}: infaisable (vitesse requise > {V_MAX} nœuds)")
        opt_speeds.append(v)

    ref_rows, ref_ep, ref_fuel = evaluate(legs, ref_speeds, 0)
    opt_rows, opt_ep, opt_fuel = evaluate(legs, opt_speeds, 0)

    print(f"Paramètres : Pmax propulsion {P_PROP_MAX} MW à {V_MAX} nd, hôtel {P_HOTEL} MW, "
          f"SFC {SFC*1000:.0f} g/kWh, marge {BUFFER_H} h, perte {LOSS_PER_M*100:.1f} %/m, plancher {V_FLOOR} nd\n")
    print(f"{'Tronçon':8}{'d (nm)':>8}{'fenêtre h':>11}{'v réf':>8}{'v opt':>8}{'durée opt h':>13}")
    for (lid, seq, d, T, hs, hs_st), (_, v_o, t_o, _) in zip(legs, opt_rows):
        print(f"{lid:8}{d:8.0f}{T:11.1f}{v_ref:8.1f}{v_o:8.1f}{t_o:13.1f}")

    print(f"\nVitesse constante de référence : {v_ref:.1f} nœuds (imposée par le tronçon le plus contraint)")
    print(f"Propulsion  : réf {ref_ep:7.0f} MWh | opt {opt_ep:7.0f} MWh | gain {100*(1-opt_ep/ref_ep):.1f} %")
    print(f"Carburant total (propulsion + hôtel) : réf {ref_fuel:6.1f} t | opt {opt_fuel:6.1f} t "
          f"| gain {ref_fuel-opt_fuel:5.1f} t ({100*(1-opt_fuel/ref_fuel):.1f} %)")
    print(f"CO2         : réf {ref_fuel*EF_CO2:6.1f} t | opt {opt_fuel*EF_CO2:6.1f} t "
          f"| gain {(ref_fuel-opt_fuel)*EF_CO2:5.1f} t")

    # --- Robustesse : mêmes vitesses, mais houle de tempête (95e percentile) ---
    print("\nRobustesse (houle de tempête) :")
    for lid, seq, d, T, hs, hs_st in legs:
        v_need = required_speed(d, T, hs_st)
        etat = "faisable" if v_need <= V_MAX else "INFAISABLE"
        print(f"  {lid}: vitesse requise {v_need:5.1f} nd (max {V_MAX}) -> {etat}")

    # --- Sensibilité à la charge hôtelière (n'affecte que le total, pas la vitesse optimale) ---
    print("\nSensibilité du gain au coefficient de perte de vitesse :")
    base = LOSS_PER_M
    for k in (0.0, 0.01, 0.015, 0.03):
        LOSS_PER_M = k
        vr = max(required_speed(d, T, hs) for _, _, d, T, hs, _ in legs)
        ov = [max(required_speed(d, T, hs), V_FLOOR) for _, _, d, T, hs, _ in legs]
        _, e_r, _ = evaluate(legs, [vr] * len(legs), 0)
        _, e_o, _ = evaluate(legs, ov, 0)
        print(f"  perte {k*100:.1f} %/m : gain propulsion {100*(1-e_o/e_r):.1f} %")
    LOSS_PER_M = base

    if use_neo4j and "--write" in sys.argv:
        from neo4j import GraphDatabase
        drv = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]),
        )
        with drv.session() as s:
            for (lid, *_), v_o, (_, _, t_o, e_o) in zip(legs, opt_speeds, opt_rows):
                s.run("MATCH (l:Leg {id:$id}) SET l.optSpeedKn=$v, l.optDurationH=$t, "
                      "l.refSpeedKn=$vr", id=lid, v=round(v_o, 1), t=round(t_o, 1),
                      vr=round(v_ref, 1))
        drv.close()
        print("\nRésultats écrits dans les noeuds Leg.")


if __name__ == "__main__":
    main()