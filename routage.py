"""
Modèle v4 : choix de la route de chaque tronçon (routes alternatives).

Pour chaque tronçon, plusieurs routes sont possibles (points de passage). Chacune a :
  - une distance (somme des segments entre points de passage, x ALLOWANCE) ;
  - une part de son trajet dans chaque zone météo (Open-Meteo) -> houle moyenne et de tempête.
Le navire doit respecter la fenêtre horaire du tronçon (vitesse <= V_MAX, marge d'arrivée comprise).
On choisit, tronçon par tronçon, la route qui minimise  carburant + lambda * inconfort
(même indice d'inconfort que confort.py : heures en mer x houle^2).

ATTENTION : points de passage et parts de zones sont des ESTIMATIONS (à vérifier sur une
carte marine). Les zones météo ne sont pas des polygones : chaque part est une affectation
approximative. Le détroit de Bonifacio (vent, pilotage) n'est pas pris en compte.

Usage :  python routage.py            (met vitesse.py dans le même dossier)
         python routage.py --write    (crée les noeuds RouteOption dans Neo4j ;
                                       NEO4J_URI / NEO4J_USER / NEO4J_PASSWORD en variables d'environnement)
"""
import os
import sys
from math import asin, cos, radians, sin, sqrt

import vitesse as m

ALLOWANCE = 1.05      # x distance entre points de passage (manoeuvres, écarts) : estimation
ZONES = {"Mer des Baléares": (1.7, 3.3), "Golfe du Lion": (2.1, 3.8),
         "Mer Ligure": (1.9, 3.7), "Mer Tyrrhénienne": (1.7, 3.2)}      # (houle moyenne, tempête) en m
PORTS = {"Palma": (39.55, 2.63), "Barcelone": (41.35, 2.17), "Marseille": (43.30, 5.35),
         "La Spezia": (44.10, 9.83), "Civitavecchia": (42.09, 11.79)}   # positions approximatives
WINDOW_H = {"L1": 11.0, "L2": 14.0, "L3": 17.0, "L4": 13.0, "L5": 33.0}  # fenêtres CruiseMapper

P = PORTS
OPTIONS = {  # tronçon -> [(id, nom, points de passage intermédiaires, {zone: part})]
    "L1": [("L1-D", "Directe", [], {"Mer des Baléares": 1.0})],
    "L2": [("L2-D", "Directe (large)", [], {"Golfe du Lion": 1.0}),
           ("L2-C", "Côtière", [(42.30, 3.50), (43.10, 4.10), (43.25, 4.90)], {"Golfe du Lion": 1.0})],
    "L3": [("L3-D", "Directe", [], {"Mer Ligure": 1.0}),
           ("L3-C", "Côtière (Côte d'Azur, Gênes)", [(43.35, 6.40), (43.45, 7.35), (44.15, 8.60)],
            {"Mer Ligure": 1.0})],
    "L4": [("L4-P", "Canal de Piombino", [(43.30, 9.90), (42.85, 10.35)],
            {"Mer Ligure": 0.45, "Mer Tyrrhénienne": 0.55}),
           ("L4-C", "Ouest de Capraia", [(43.45, 9.30), (42.70, 9.95)],
            {"Mer Ligure": 0.5, "Mer Tyrrhénienne": 0.5})],
    "L5": [("L5-B", "Détroit de Bonifacio", [(41.20, 9.30), (41.30, 8.00), (40.40, 5.50)],
            {"Mer Tyrrhénienne": 0.30, "Mer des Baléares": 0.70}),
           ("L5-S", "Sud de la Sardaigne", [(39.50, 10.30), (38.60, 9.00), (38.90, 7.00)],
            {"Mer Tyrrhénienne": 0.45, "Mer des Baléares": 0.55}),
           ("L5-N", "Nord de la Corse", [(42.90, 9.70), (42.60, 8.00), (41.00, 5.20)],
            {"Mer Tyrrhénienne": 0.2, "Mer Ligure": 0.25, "Golfe du Lion": 0.25, "Mer des Baléares": 0.30})],
}
ENDS = {"L1": ("Palma", "Barcelone"), "L2": ("Barcelone", "Marseille"), "L3": ("Marseille", "La Spezia"),
        "L4": ("La Spezia", "Civitavecchia"), "L5": ("Civitavecchia", "Palma")}


def hav(a, b):
    la1, lo1, la2, lo2 = map(radians, (*a, *b))
    h = sin((la2 - la1) / 2) ** 2 + cos(la1) * cos(la2) * sin((lo2 - lo1) / 2) ** 2
    return 2 * 3440.065 * asin(sqrt(h))


def build():
    rows = []
    for leg, opts in OPTIONS.items():
        a, b = ENDS[leg]
        for oid, name, via, shares in opts:
            pts = [P[a], *via, P[b]]
            dist = sum(hav(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) * ALLOWANCE
            hs = sum(s * ZONES[z][0] for z, s in shares.items())
            hs_st = sum(s * ZONES[z][1] for z, s in shares.items())
            rows.append(dict(leg=leg, id=oid, name=name, d=dist, hs=hs, hs_st=hs_st, shares=shares))
    return rows


def evaluate(o, lam):
    T = WINDOW_H[o["leg"]]
    loss = m.LOSS_PER_M * o["hs"]
    v_req = max(o["d"] / ((T - m.BUFFER_H) * (1 - loss)), m.V_FLOOR)
    loss_st = m.LOSS_PER_M * o["hs_st"]
    v_storm = o["d"] / ((T - m.BUFFER_H) * (1 - loss_st))
    v_free = (lam * o["hs"] ** 2 / (2 * m.K * m.SFC)) ** (1 / 3) if lam > 0 else 0.0
    v = min(max(v_req, v_free), m.V_MAX)
    feasible = v_req <= m.V_MAX + 1e-9
    hours = o["d"] / (v * (1 - loss))
    fuel = m.K * o["d"] * v ** 2 / (1 - loss) * m.SFC          # t de carburant de propulsion
    D = hours * o["hs"] ** 2
    return dict(v=v, v_req=v_req, feasible=feasible, robust=v_storm <= m.V_MAX, fuel=fuel, D=D,
                cost=fuel + lam * D)


def main():
    rows = build()
    print(f"Distances = points de passage x {ALLOWANCE} ; houle = moyenne pondérée par zone\n")
    print(f"{'Option':7}{'Route':30}{'d (nm)':>8}{'Hs (m)':>8}{'v requise':>11}{'carb (t)':>10}{'D':>7}  état")
    for o in rows:
        e = evaluate(o, 0)
        etat = "INFAISABLE (> 17 nd)" if not e["feasible"] else ("OK" if e["robust"] else "OK, mais pas en tempête")
        print(f"{o['id']:7}{o['name']:30}{o['d']:8.0f}{o['hs']:8.2f}{e['v_req']:11.1f}{e['fuel']:10.1f}{e['D']:7.1f}  {etat}")
    for lam in (0.0, 2.0):
        tot_f = tot_D = 0.0
        print(f"\nChoix par tronçon, lambda = {lam}")
        for leg in OPTIONS:
            best = min((o for o in rows if o["leg"] == leg and evaluate(o, lam)["feasible"]),
                       key=lambda o: evaluate(o, lam)["cost"])
            e = evaluate(best, lam)
            tot_f += e["fuel"]; tot_D += e["D"]
            print(f"  {leg}: {best['name']:30} {best['d']:5.0f} nm à {e['v']:4.1f} nd")
        print(f"  total : propulsion {tot_f:.1f} t, inconfort D = {tot_D:.1f} m².h")

    if "--write" in sys.argv:
        from neo4j import GraphDatabase
        drv = GraphDatabase.driver(os.environ["NEO4J_URI"],
                                   auth=(os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]))
        with drv.session() as s:
            for o in rows:
                s.run("MATCH (l:Leg {id:$leg}) "
                      "MERGE (r:RouteOption {id:$id}) "
                      "SET r.name=$name, r.distanceNm=$d, r.avgWaveM=$hs, r.stormWaveM=$hs_st "
                      "MERGE (r)-[:OPTION_OF]->(l)", leg=o["leg"], id=o["id"], name=o["name"],
                      d=round(o["d"]), hs=round(o["hs"], 2), hs_st=round(o["hs_st"], 2))
                for z, share in o["shares"].items():
                    s.run("MATCH (r:RouteOption {id:$id}), (z:WeatherZone {name:$z}) "
                          "MERGE (r)-[c:CROSSES]->(z) SET c.share=$share", id=o["id"], z=z, share=share)
        drv.close()
        print("\nRouteOption écrits dans Neo4j.")


if __name__ == "__main__":
    main()