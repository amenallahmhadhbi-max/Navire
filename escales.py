"""
Modèle v3 : ordonnancement des escales (AIDAcosma, Méditerranée occidentale).

Question : à quelle heure arriver et repartir de chaque port, et à quelle vitesse naviguer
entre deux ports, pour consommer le moins possible tout en gardant du temps à terre
pour les passagers ?

Décisions (temps en pas de 30 minutes) :
  a_i : heure d'arrivée au port de fin du tronçon i      d_i : heure de départ du tronçon i
Contraintes :
  - départ de Palma et arrivée finale à Palma fixés (horaires commerciaux) ;
  - chaque escale a lieu le jour prévu : arrivée après OUVERTURE, départ avant FERMETURE ;
  - séjour à quai d'au moins S_MIN heures ;
  - vitesse entre le minimum d'exploitation (V_FLOOR) et V_MAX (si le navire arrive tôt, il attend).
Objectif : minimiser le carburant de propulsion, pour un temps à terre total donné
(frontière carburant / temps à terre).
Solveur : OR-Tools CP-SAT (programmation par contraintes, entiers).

Les horaires viennent de CruiseMapper (comme le graphe Neo4j). Ouverture, fermeture et
séjour minimal sont des HYPOTHESES modifiables ci-dessous.

Usage : python escales.py      (pip install ortools ; vitesse.py dans le même dossier)
"""
from datetime import datetime, timedelta

from ortools.sat.python import cp_model

import vitesse as m

# ---------------- Données et hypothèses ----------------
T0 = datetime(2026, 11, 26, 22, 0)             # départ de Palma
STEP_H = 0.5                                   # pas de temps : 30 min
PORTS = ["Palma", "Barcelone", "Marseille", "La Spezia", "Civitavecchia", "Palma"]
SCHED = [  # (départ, arrivée) de chaque tronçon L1..L5, horaires CruiseMapper
    ("2026-11-26T22:00", "2026-11-27T09:00"),
    ("2026-11-28T17:00", "2026-11-29T07:00"),
    ("2026-11-29T15:00", "2026-11-30T08:00"),
    ("2026-11-30T19:00", "2026-12-01T08:00"),
    ("2026-12-01T20:00", "2026-12-03T05:00"),
]
OPEN_H = 5       # h : un navire ne peut pas accoster avant (pilotes, quai)  [hypothèse]
CLOSE_H = 23     # h : il doit avoir quitté le port avant                    [hypothèse]
S_MIN = 6.0      # h : séjour minimal à quai pour les excursions             [hypothèse]


def tick(dt):
    return round((dt - T0).total_seconds() / 3600 / STEP_H)


sched = [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in SCHED]
legs = m.LEGS_FALLBACK            # (id, seq, distance nm, fenêtre h, houle moy., houle tempête)
N = len(legs)


def leg_cost_kg(i, hours):
    """Carburant de propulsion (kg) du tronçon i s'il dispose de `hours` heures ; None si infaisable."""
    _, _, d, _, hs, _ = legs[i]
    hours = hours - m.BUFFER_H            # marge d'arrivée (comme dans vitesse.py)
    if hours <= 0:
        return None
    sail = min(hours, d / (m.V_FLOOR * (1 - m.LOSS_PER_M * hs)))   # au-delà, le navire attend
    v = d / (sail * (1 - m.LOSS_PER_M * hs))
    if v > m.V_MAX + 1e-9:
        return None
    return round(m.leg_energy_prop(d, v, hs) * m.SFC * 1000)


def solve(shore_target_h=None, fixed_schedule=False):
    mdl = cp_model.CpModel()
    horizon = tick(sched[-1][1])
    a = [mdl.NewIntVar(0, horizon, f"a{i}") for i in range(N)]
    d = [mdl.NewIntVar(0, horizon, f"d{i}") for i in range(N)]
    costs = []
    mdl.Add(d[0] == tick(sched[0][0]))
    mdl.Add(a[N - 1] == tick(sched[N - 1][1]))
    for i in range(N):
        t = mdl.NewIntVar(1, horizon, f"t{i}")
        mdl.Add(t == a[i] - d[i])
        table = [cost if (cost := leg_cost_kg(i, k * STEP_H)) is not None else 10 ** 9
                 for k in range(horizon + 1)]
        c = mdl.NewIntVar(0, 10 ** 9, f"c{i}")
        mdl.AddElement(t, table, c)
        mdl.Add(c < 10 ** 9)
        costs.append(c)
        if fixed_schedule:                                  # horaires commerciaux imposés
            mdl.Add(d[i] == tick(sched[i][0]))
            mdl.Add(a[i] == tick(sched[i][1]))
    stays = []
    for i in range(N - 1):                                  # escale i : arrivée a[i], départ d[i+1]
        day_arr, day_dep = sched[i][1], sched[i + 1][0]
        mdl.Add(a[i] >= tick(day_arr.replace(hour=OPEN_H, minute=0)))
        mdl.Add(a[i] <= tick(day_arr.replace(hour=CLOSE_H, minute=0)))
        mdl.Add(d[i + 1] <= tick(day_dep.replace(hour=CLOSE_H, minute=0)))
        mdl.Add(d[i + 1] >= tick(day_dep.replace(hour=OPEN_H, minute=0)))
        s = mdl.NewIntVar(0, horizon, f"s{i}")
        mdl.Add(s == d[i + 1] - a[i])
        mdl.Add(s >= int(S_MIN / STEP_H))
        stays.append(s)
    shore = sum(stays)
    if shore_target_h is not None:
        mdl.Add(shore >= int(round(shore_target_h / STEP_H)))
    mdl.Minimize(sum(costs))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 20
    st = solver.Solve(mdl)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    res = dict(fuel_t=solver.ObjectiveValue() / 1000,
               shore_h=solver.Value(shore) * STEP_H,
               arr=[T0 + timedelta(hours=solver.Value(x) * STEP_H) for x in a],
               dep=[T0 + timedelta(hours=solver.Value(x) * STEP_H) for x in d],
               optimal=(st == cp_model.OPTIMAL))
    res["speeds"] = []
    for i in range(N):
        _, _, dist, _, hs, _ = legs[i]
        hrs = (res["arr"][i] - res["dep"][i]).total_seconds() / 3600 - m.BUFFER_H
        sail = min(hrs, dist / (m.V_FLOOR * (1 - m.LOSS_PER_M * hs)))
        res["speeds"].append(dist / (sail * (1 - m.LOSS_PER_M * hs)))
    return res


def show(title, r):
    print(f"\n{title}")
    print(f"  carburant de propulsion : {r['fuel_t']:.1f} t | temps à quai : {r['shore_h']:.1f} h"
          f" | {'optimal' if r['optimal'] else 'solution réalisable'}")
    for i, (v, aa, dd) in enumerate(zip(r["speeds"], r["arr"], r["dep"])):
        nxt = r["dep"][i + 1] if i + 1 < N else None
        stay = f" | quai {(nxt - aa).total_seconds()/3600:4.1f} h, repart {nxt:%d/%m %H:%M}" if nxt else ""
        print(f"  L{i+1} {PORTS[i]:>13} → {PORTS[i+1]:<13} {v:5.1f} nd, arrive {aa:%d/%m %H:%M}{stay}")


if __name__ == "__main__":
    base = solve(fixed_schedule=True)
    show("Horaires commerciaux imposés (CruiseMapper)", base)
    free = solve(shore_target_h=base["shore_h"])
    show(f"Horaires libres, même temps à quai ({base['shore_h']:.0f} h)", free)
    print(f"\n  gain : {base['fuel_t'] - free['fuel_t']:.1f} t de carburant de propulsion "
          f"({100 * (1 - free['fuel_t'] / base['fuel_t']):.1f} %)")
    print("\nFrontière carburant / temps à quai (horaires libres) :")
    print(f"{'quai (h)':>9} {'carburant (t)':>14} {'vs commercial':>14}")
    for target in sorted({35, 40, 45, 50, 55, 60, base["shore_h"], 65, 70}):
        r = solve(shore_target_h=target)
        if r is None:
            print(f"{target:9.0f}   infaisable")
            break
        print(f"{r['shore_h']:9.1f} {r['fuel_t']:14.1f} {r['fuel_t'] - base['fuel_t']:+14.1f} t")