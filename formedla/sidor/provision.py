from datetime import date

import streamlit as st

from .. import regler, tjanst as t, ui
from ..provisionsfil import ar_provisionsfil, las
from ..regler import kr


def visa(anv):
    st.title("Provision")
    if anv["roll"] == "admin":
        a, b = st.tabs(["Avstämning", "Läs in fil"])
        with a:
            _avstamning(anv)
        with b:
            _inlasning(anv)
    else:
        _avstamning(anv)


def _manader():
    i = date.today()
    return regler.manader(date(i.year - 2, i.month, 1).isoformat(), i.isoformat())


def _avstamning(anv):
    man = _manader()
    fran, till = st.select_slider("Månader", man, (man[-4], man[-2]))
    ut = t.stam_av(anv, fran, till)
    rader = ut["rader"]
    if ut["saknade_filer"]:
        antal = len(ut["saknade_filer"])
        with st.expander(f"{antal} {'fil är' if antal == 1 else 'filer är'} inte inlästa och räknas inte med",
                         icon=":material/upload_file:"):
            for b, m in ut["saknade_filer"]:
                st.write(f"{b}, {m}")
    if not rader:
        return st.info("Ingen provision att stämma av för de här månaderna. Läs in bolagens filer först.")
    a, b, c = st.columns(3)
    a.metric("Väntat", kr(sum(r["vantat"] for r in rader)), border=True)
    b.metric("Utbetalt", kr(sum(r["utbetalt"] for r in rader)), border=True)
    c.metric("Att kräva in", kr(-sum(r["diff"] for r in rader if r["status"] in ("Saknas", "För lågt"))), border=True)
    bara = st.toggle("Visa bara avvikelser", True)
    visas = [r for r in rader if not bara or r["status"] != "Stämmer"]
    if not visas:
        return st.success("All inläst provision stämmer.")
    ui.tabell(visas, {"status": "Status", "kund": "Kund", "bolag": "Bolag", "nummer": "Nummer", "vantat": "Väntat",
                      "utbetalt": "Utbetalt", "diff": "Skillnad"}, ("vantat", "utbetalt", "diff"))
    st.caption("Skillnader upp till 5 % eller 1 kr räknas som att de stämmer, eftersom fondvärden ändras.")


def _gissa(kol, ord_):
    return next((i for i, k in enumerate(kol) if any(o in k.lower() for o in ord_)), None)


def _inlasning(anv):
    a, b = st.columns(2)
    with a:
        bid = ui.bolagsval("prov_bolag")
    man = _manader()[::-1]
    manad = b.selectbox("Utbetalningsmånad", man, 1)
    fil = st.file_uploader("Provisionsfil från bolaget", ["xml", "csv", "txt"],
                           help="XML enligt S4I:s standard för ersättningsrapportering, eller CSV.")
    if fil and ar_provisionsfil(fil.getvalue()):
        with ui.fangar_fel():
            p = las(fil.getvalue())
            st.success(f"Filen följer branschstandarden: {len(p['rader'])} rader, {kr(p['summa'], True)}"
                       + (f", utbetalt {p['manad']}." if p["manad"] else "."))
            if st.button("Läs in filen", type="primary"):
                n, dubbla = t.importera_provisionsfil(anv, fil.name, fil.getvalue(), bid, manad)
                ui.klart(f"{n} rader är inlästa" + (f", {dubbla} fanns redan" if dubbla else ""))
    elif fil:
        with ui.fangar_fel():
            poster = t.las_csv(fil.getvalue())
            kol = list(poster[0])
            a, b = st.columns(2)
            kn = a.selectbox("Kolumn med försäkringsnummer", kol, _gissa(kol, ["nummer", "nr", "avtal"]))
            kb = b.selectbox("Kolumn med belopp", kol, _gissa(kol, ["belopp", "provision", "summa"]))
            st.dataframe(poster[:5], hide_index=True)
            if st.button(f"Läs in {len(poster)} rader", type="primary", disabled=not (bid and kn and kb)):
                n = t.importera_provision(anv, bid, manad, fil.name, fil.getvalue(), kn, kb)
                ui.klart(f"{n} rader är inlästa")
    inl = t.avrakningar(anv)
    if inl:
        st.subheader("Inlästa filer")
        v = ui.tabell(inl, {"manad": "Månad", "bolag": "Bolag", "filnamn": "Fil", "antal": "Rader", "summa": "Summa"},
                      ("summa",), key="avrtabell", valjbar=True)
        if v and st.button(f"Ångra inläsningen av {v['filnamn']}"):
            t.angra_avrakning(anv, v["id"])
            ui.klart("Inläsningen är ångrad")
