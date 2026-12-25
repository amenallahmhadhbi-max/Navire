"""
Modèle v2 : compromis carburant / confort (AIDAcosma).

Indice d'inconfort (hypothèse de modélisation, pas une norme) :
    D = somme sur les tronçons de  t_i * Hs_i^2     [m².h]
t_i = temps passé en mer sur le tronçon, Hs_i = houle moyenne de la zone.
Idée : plus on reste longtemps dans une mer agitée, plus les passagers la ressentent,
et l'effet croît plus vite que la hauteur de houle (terme au carré).

Problème par tronçon : minimiser  carburant(v) + lambda * D(v)
avec v dans [v_requis, V_MAX]. Fonction convexe, solution fermée :
    v* = ( lambda * Hs^2 / (2 * K * SFC) )^(1/3), borné à [v_requis, V_MAX]
lambda = tonnes de carburant que l'on accepte de payer pour réduire D d'un m².h.
lambda = 0 retrouve le modèle v1 (carburant seul).

Usage : python modele_confort.py   (mêmes données et hypothèses que modele_vitesse.py)
"""
import vitesse as m

legs = m.LEGS_FALLBACK


def point(lam, hs_index=0):
    speeds = []
    for lid, seq, d, T, hs, hs_st in legs:
        h = (hs, hs_st)[hs_index]
        v_req = max(m.required_speed(d, T, hs), m.V_FLOOR)
        v_free = (lam * h * h / (2 * m.K * m.SFC)) ** (1 / 3) if lam > 0 else 0.0
        speeds.append(min(max(v_req, v_free), m.V_MAX))
    D, e_prop = 0.0, 0.0
    for (lid, seq, d, T, hs, hs_st), v in zip(legs, speeds):
        h = (hs, hs_st)[hs_index]
        t = d / (v * (1 - m.LOSS_PER_M * h))
        D += t * h * h
        e_prop += m.leg_energy_prop(d, v, h)
    fuel = (e_prop + sum(m.P_HOTEL * T for _, _, _, T, _, _ in legs)) * m.SFC
    return speeds, fuel, D


v0, f0, D0 = point(0)
print("Frontière carburant / confort (hypothèses : voir modele_vitesse.py)\n")
print(f"{'lambda':>8} {'v L1..L5 (nd)':>32} {'carburant t':>12} {'+ t':>6} {'D m².h':>8} {'D -%':>6} {'t carb. / 1 % D':>16}")
prev = (f0, D0)
for lam in (0, 1, 2, 3, 4, 6, 10):
    v, f, D = point(lam)
    gain = 100 * (1 - D / D0)
    cout = (f - f0) / gain if gain > 0.05 else float("nan")
    print(f"{lam:8.2f} {' '.join(f'{x:5.1f}' for x in v):>32} {f:12.1f} {f-f0:6.1f} {D:8.1f} {gain:6.1f} {cout:16.2f}")

_, fm, Dm = point(1e6)
print(f"\nBornes : carburant seul {f0:.1f} t / D = {D0:.1f} m².h ; tout à {m.V_MAX:.0f} nd -> {fm:.1f} t / D = {Dm:.1f} m².h")
print(f"Gain de confort maximal possible : {100*(1-Dm/D0):.1f} % pour +{fm-f0:.1f} t de carburant")