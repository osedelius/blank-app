from datetime import date, timedelta

import pandas as pd
import streamlit as st

from .. import regler, tjanst as t, ui
from ..regler import kr


def visa(anv):
    a, b = st.columns([4, 1.2], vertical_alignment="bottom")
    a.title("Offerter")
    if b.button("Ny upphandling", type="primary", icon=":material/add:", width="stretch"):
        _ny(anv)
    lista = t.upphandlingar(anv)
    if not lista:
        return st.info("Jämför premie, självrisk och omfattning sida vid sida. Börja med Ny upphandling.")
    val = {u["id"]: u for u in lista}
    uid = st.selectbox("Upphandling", val, format_func=lambda i: f"{val[i]['kund']}: {val[i]['gren']} "
                       f"({'avgjord ' + val[i]['avgjord'] if val[i]['avgjord'] else 'pågår'})")
    u = val[uid]
    off = t.offerter(anv, uid)
    if u["behov"]:
        st.write(u["behov"])
    if off:
        _jamfor(u, off)
    else:
        st.info("Inga offerter är inlagda.")
    if u["avgjord"]:
        vald = next(o for o in off if o["id"] == u["vald_offert_id"])
        st.success(f"{vald['bolag']} valdes {u['avgjord']}.")
        return st.write(f"Motivering: {u['motivering']}")
    if off:
        with st.container(border=True):
            st.subheader("Välj offert")
            namn = {o["id"]: f"{o['bolag']}, {kr(o['premie'])}" for o in off}
            oid = st.selectbox("Offert", namn, format_func=namn.get)
            if v := regler_konflikt(oid, off):
                st.warning(v, icon=":material/balance:")
            mot = st.text_area("Motivering", key=f"mot{uid}")
            if st.button("Välj offerten", type="primary"):
                with ui.fangar_fel():
                    t.valj_offert(anv, uid, oid, mot)
                    ui.klart("Valet är sparat")
    with st.expander("Lägg till offert", icon=":material/add:", expanded=not off):
        with st.form(f"offert{uid}", clear_on_submit=True, border=False):
            bid = ui.bolagsval("of_bolag")
            a, b, c, d = st.columns(4)
            pr = a.number_input("Årspremie (kr)", 0, step=1000)
            sj = b.number_input("Självrisk (kr)", 0, step=1000)
            pv = c.number_input("Provision (%)", 0.0, 100.0, step=0.5)
            gi = d.date_input("Giltig till", date.today() + timedelta(days=30))
            upp = st.multiselect("Uppfyller", u["moment"], placeholder="Välj moment")
            un = st.text_input("Undantag och särskilda villkor")
            if st.form_submit_button("Spara offert"):
                with ui.fangar_fel():
                    if not bid:
                        raise regler.Fel("Välj försäkringsbolag.")
                    t.ny_offert(anv, uid, bid, pr * 100, sj * 100, round(pv * 100), upp, un, gi.isoformat())
                    ui.klart("Offerten är sparad")


def regler_konflikt(oid, off):
    return t.intressekonflikt(next(o for o in off if o["id"] == oid), off)


def _jamfor(u, off):
    rad = {"Årspremie": [kr(o["premie"]) for o in off], "Självrisk": [kr(o["sjalvrisk"]) for o in off]}
    for m in u["moment"]:
        rad[m] = ["Ja" if m in o["uppfyller"] else "Nej" for o in off]
    rad["Undantag"] = [o["undantag"] or "–" for o in off]
    rad["Giltig till"] = [o["giltig_till"] or "–" for o in off]
    rad["Provision till byrån"] = [kr(o["provision"]) for o in off]
    kolumner = [o["bolag"] for o in off]
    if len(set(kolumner)) < len(kolumner):
        kolumner = [f"{n} ({i})" for i, n in enumerate(kolumner, 1)]
    st.table(pd.DataFrame.from_dict(rad, orient="index", columns=kolumner)
             .style.map(lambda v: "color:#A3341F;font-weight:600" if v == "Nej" else ""))


@st.dialog("Ny upphandling", width="large")
def _ny(anv):
    kid = ui.kundval(anv, "uph_kund")
    gren = st.selectbox("Gren", regler.ALLA_GRENAR)
    behov = st.text_area("Vad ska försäkras?")
    mom = st.text_area("Moment att jämföra, ett per rad", placeholder="Ansvar 10 mkr\nRättsskydd")
    if st.button("Starta", type="primary"):
        with ui.fangar_fel():
            if not kid:
                raise regler.Fel("Välj kund.")
            t.ny_upphandling(anv, kid, gren, behov, mom.splitlines())
            ui.klart("Upphandlingen är startad")
