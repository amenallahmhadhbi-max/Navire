"""
Tableau de bord d'aide à la navigation : AIDAcosma, Méditerranée occidentale.
Lancer :  streamlit run app.py      (dans le dossier qui contient vitesse.py)
Données : copie du graphe Neo4j (par défaut) ou lecture directe avec la case « Lire Neo4j »
(variables d'environnement NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD, jamais dans le code).
"""
import os

import pandas as pd
import pydeck as pdk
import streamlit as st

import vitesse as m

import vitesse as m

st.set_page_config(page_title="AIDAcosma · aide à la navigation", layout="wide")

# Sur Streamlit Cloud, les identifiants viennent des « Secrets » : on les copie dans l'environnement
try:
    for _k in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"):
        if _k in st.secrets and _k not in os.environ:
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass  # pas de secrets en local : on utilise les variables d'environnement

# Coordonnées APPROXIMATIVES des ports (pour la carte seulement)
PORTS = pd.DataFrame(
    {"port": ["Palma", "Barcelone", "Marseille", "La Spezia", "Civitavecchia"],
     "lat": [39.55, 41.35, 43.30, 44.10, 42.09],
     "lon": [2.63, 2.17, 5.35, 9.83, 11.79]})

# ---------------- Photo du navire ----------------
def find_ship_photo():
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (here, os.path.join(here, "data")):
        for name in ("navire.jpg", "navire.jpeg", "navire.png", "navire.webp"):
            p = os.path.join(folder, name)
            if os.path.exists(p):
                return p
    return None


# ---------------- Barre latérale ----------------
photo = find_ship_photo()
if photo:
    st.sidebar.image(photo, caption="AIDAcosma (photo : voir sources)")
else:
    st.sidebar.info("Pour afficher la photo du navire, placez navire.jpg (ou .png) "
                    "dans le dossier de app.py.")
st.sidebar.header("Paramètres")
lam = st.sidebar.slider("λ : poids du confort (t de carburant par m²·h)", 0.0, 5.0, 0.0, 0.1,
                        help="0 = carburant seul. Plus λ est grand, plus on ralentit moins "
                             "dans la houle pour réduire l'exposition.")
storm = st.sidebar.checkbox("Houle de tempête (95e percentile)", value=False)
st.sidebar.subheader("Hypothèses (modifiables)")
m.P_HOTEL = st.sidebar.slider("Charge hôtelière (MW)", 8.0, 16.0, 11.4, 0.1)
m.LOSS_PER_M = st.sidebar.slider("Perte de vitesse (%/m de houle)", 0.0, 3.0, 1.5, 0.1) / 100
m.BUFFER_H = st.sidebar.slider("Marge d'arrivée (h)", 0.0, 3.0, 1.0, 0.5)
use_neo4j = st.sidebar.checkbox("Lire les tronçons dans Neo4j", value=False)


@st.cache_data(show_spinner=False)
def get_legs(neo):
    return m.load_legs(neo)


try:
    legs = get_legs(use_neo4j)
except Exception as e:  # identifiants absents, réseau, etc.
    st.sidebar.error(f"Neo4j indisponible ({type(e).__name__}) : données intégrées utilisées.")
    legs = m.LEGS_FALLBACK

hi = 1 if storm else 0


def solve(lmb):
    speeds, infeasible = [], []
    for lid, seq, d, T, hs, hs_st in legs:
        h = (hs, hs_st)[hi]
        v_req = max(m.required_speed(d, T, h), m.V_FLOOR)
        v_free = (lmb * h * h / (2 * m.K * m.SFC)) ** (1 / 3) if lmb > 0 else 0.0
        if v_req > m.V_MAX + 1e-9:
            infeasible.append(lid)
        v = max(v_req, v_free)
        speeds.append(min(v, m.V_MAX))
    return speeds, infeasible


def metrics(speeds):
    e_prop = D = hours = 0.0
    rows = []
    for (lid, seq, d, T, hs, hs_st), v in zip(legs, speeds):
        h = (hs, hs_st)[hi]
        t = d / (v * (1 - m.LOSS_PER_M * h))
        e = m.leg_energy_prop(d, v, h)
        e_prop += e
        D += t * h * h
        hours += t
        rows.append({"Tronçon": lid, "Distance (nm)": d, "Fenêtre (h)": T, "Houle (m)": h,
                     "Vitesse (nd)": round(v, 1), "Durée (h)": round(t, 1)})
    fuel = (e_prop + sum(m.P_HOTEL * T for _, _, _, T, _, _ in legs)) * m.SFC
    return fuel, D, rows


v_ref = max(m.required_speed(d, T, (hs, hs_st)[hi]) for _, _, d, T, hs, hs_st in legs)
ref_speeds = [min(v_ref, m.V_MAX)] * len(legs)
speeds, bad = solve(lam)
fuel, D, rows = metrics(speeds)
fuel_ref, D_ref, _ = metrics(ref_speeds)

# ---------------- En-tête et indicateurs ----------------
st.title("AIDAcosma · Méditerranée occidentale, 26 nov. - 3 déc. 2026")
st.caption("Palma → Barcelone → Marseille → La Spezia → Civitavecchia → Palma · "
           "modèle de vitesse par tronçon, calé sur EU MRV 2025")

if bad:
    st.error(f"Horaire intenable avec cette houle sur : {', '.join(bad)} "
             f"(vitesse requise > {m.V_MAX:.0f} nd).")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Carburant", f"{fuel:,.0f} t", f"{fuel - fuel_ref:+.0f} t vs vitesse constante",
          delta_color="inverse")
c2.metric("CO₂", f"{fuel * m.EF_CO2:,.0f} t", f"{(fuel - fuel_ref) * m.EF_CO2:+.0f} t",
          delta_color="inverse")
c3.metric("Inconfort D", f"{D:,.0f} m²·h", f"{100 * (D / D_ref - 1):+.1f} %", delta_color="inverse")
c4.metric("Vitesse de référence", f"{ref_speeds[0]:.1f} nd", "constante sur tout l'itinéraire",
          delta_color="off")

left, right = st.columns([3, 2])
with left:
    st.subheader("Plan de vitesses par tronçon")
    df = pd.DataFrame(rows)
    st.dataframe(df, hide_index=True)
    st.bar_chart(df.set_index("Tronçon")["Vitesse (nd)"])
with right:
    st.subheader("Itinéraire")
    order = ["Palma", "Barcelone", "Marseille", "La Spezia", "Civitavecchia", "Palma"]
    coords = PORTS.set_index("port")
    path = [[float(coords.loc[p, "lon"]), float(coords.loc[p, "lat"])] for p in order]
    segs = pd.DataFrame({
        "path": [[a, b] for a, b in zip(path[:-1], path[1:])],
        "txt": [f'{r["Tronçon"]}  {r["Vitesse (nd)"]} nd' for r in rows]})
    segs["mid"] = [[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] for a, b in zip(path[:-1], path[1:])]
    layers = [
        pdk.Layer("PathLayer", segs, get_path="path", get_color=[228, 87, 46, 230],
                  get_width=1, width_units="meters", width_min_pixels=3, width_max_pixels=3),
        pdk.Layer("ScatterplotLayer", PORTS, get_position=["lon", "lat"], get_radius=1,
                  radius_units="pixels", radius_min_pixels=6, radius_max_pixels=6,
                  get_fill_color=[255, 255, 255], get_line_color=[11, 119, 133],
                  stroked=True, line_width_min_pixels=2),
        pdk.Layer("TextLayer", PORTS, get_position=["lon", "lat"], get_text="port", get_size=14,
                  get_color=[255, 255, 255], get_pixel_offset=[0, -16]),
        pdk.Layer("TextLayer", segs, get_position="mid", get_text="txt", get_size=12,
                  get_color=[255, 214, 102], get_pixel_offset=[0, 14]),
    ]
    st.pydeck_chart(pdk.Deck(layers=layers, map_style=None,
                             initial_view_state=pdk.ViewState(latitude=41.8, longitude=7.0,
                                                              zoom=5.0, pitch=0),
                             tooltip=False), height=430)
    st.caption("Trajet L1 à L5 avec la vitesse de chaque tronçon ; positions approximatives des ports.")

# ---------------- Frontière carburant / confort ----------------
st.subheader("Compromis carburant / confort")
pts = []
for lmb in [x / 10 for x in range(0, 61, 2)]:
    s, _ = solve(lmb)
    f, d_, _ = metrics(s)
    pts.append({"Carburant (t)": f, "Inconfort D (m²·h)": d_, "λ": lmb})
pf = pd.DataFrame(pts)
import altair as alt
base = alt.Chart(pf).encode(
    x=alt.X("Carburant (t):Q", scale=alt.Scale(zero=False)),
    y=alt.Y("Inconfort D (m²·h):Q", scale=alt.Scale(zero=False)))
cur = alt.Chart(pd.DataFrame({"Carburant (t)": [fuel], "Inconfort D (m²·h)": [D]})).mark_point(
    size=200, filled=True, color="#E4572E").encode(x="Carburant (t):Q", y="Inconfort D (m²·h):Q")
st.altair_chart(base.mark_line(point=True) + cur, use_container_width=True)
st.caption(f"Point choisi : λ = {lam:.1f} → {fuel:.0f} t, D = {D:.0f} m²·h.")

with st.expander("Hypothèses et limites"):
    st.markdown(
        "- Propulsion en v³ (37 MW à 17 nd), charge hôtelière et perte de vitesse modifiables ci-contre.\n"
        "- Calage : 4,17 t/h en mer à ≈ 11 nd (EU MRV 2025). Un seul point de calage.\n"
        "- Distances estimées (haversine × 1,08) ; tirant d'eau indicatif.\n"
        "- Indice d'inconfort D = heures en mer × houle² : choix de modélisation, pas une norme.\n"
        "- Houle : moyenne 15 nov-15 déc 2023-2026 (Open-Meteo), pas une prévision.")