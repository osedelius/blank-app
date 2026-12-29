"""Förmedla. Starta med: streamlit run streamlit_app.py"""
import time
from functools import partial

import streamlit as st

from formedla import avstamning, demo, regler, tjanst as t, ui
from formedla.sidor import administration, byran, idag, kunder, offerter, personal, prognos, provision, radgivning, rapporter

INAKTIV_SEKUNDER = 60 * 60


def forsta_start():
    st.title("Förmedla")
    st.write("Verksamhetssystem för försäkringsförmedlare: rådgivning, bestånd, offerter och provision.")
    a, b = st.columns(2, gap="large")
    with a:
        st.subheader("Prova med demodata")
        st.write("En påhittad byrå med kunder, försäkringar och provisionsfiler.")
        if st.button("Starta demo", type="primary"):
            demo.ladda()
            st.rerun()
    with b, st.form("byra", border=False):
        st.subheader("Lägg upp er byrå")
        namn, orgnr = st.text_input("Byråns namn"), st.text_input("Organisationsnummer")
        vem, epost = st.text_input("Ditt namn"), st.text_input("E-post")
        losen = st.text_input("Lösenord, minst 12 tecken", type="password")
        if st.form_submit_button("Skapa byrå"):
            with ui.fangar_fel():
                t.skapa_byra(namn, orgnr, vem, epost, losen)
                st.rerun()


def inloggning(byra):
    _, mitt, _ = st.columns([1, 1.6, 1])
    with mitt:
        st.title("Förmedla")
        st.write(byra["namn"])

        def forsok(epost, losen):
            with ui.fangar_fel():
                st.session_state["anv_id"] = t.logga_in(epost, losen)["id"]
                st.session_state["aktiv"] = time.time()
                st.rerun()

        with st.form("login"):
            epost = st.text_input("E-post", autocomplete="username")
            losen = st.text_input("Lösenord", type="password", autocomplete="current-password")
            if st.form_submit_button("Logga in", type="primary", width="stretch"):
                forsok(epost, losen)
        if byra["demo"]:
            st.caption("Demobyrå med påhittade uppgifter")
            a, b = st.columns(2)
            if a.button("Prova som förmedlare", width="stretch"):
                forsok(demo.FORMEDLARE, demo.LOSEN)
            if b.button("Prova som administratör", width="stretch"):
                forsok(demo.ADMIN, demo.LOSEN)


def main():
    st.set_page_config("Förmedla", ":material/shield_person:", layout="wide")
    byra = t.byra()
    if not byra:
        return forsta_start()
    anv = t.aktuell(st.session_state["anv_id"]) if "anv_id" in st.session_state else None
    if anv and time.time() - st.session_state["aktiv"] > INAKTIV_SEKUNDER:
        anv = None
    if not anv:
        st.session_state.clear()
        return inloggning(byra)
    st.session_state["aktiv"] = time.time()
    if st.session_state.get("avstamd") != avstamning.vecka():  # en gång per vecka och inloggning
        avstamning.veckans(anv)
        st.session_state["avstamd"] = avstamning.vecka()

    for nyckel, modul, namn, ikon in [
        ("idag", idag, "Att göra", "checklist"), ("kunder", kunder, "Kunder", "group"),
        ("radgivning", radgivning, "Rådgivning", "edit_note"),
        ("prognoser", prognos, "Prognoser", "monitoring"), ("offerter", offerter, "Offerter", "compare_arrows"),
        ("administration", administration, "Administration", "folder_managed"),
        ("personal", personal, "Personal", "badge"),
        ("provision", provision, "Provision", "payments"),
        ("rapporter", rapporter, "Rapporter", "table_view"), ("byran", byran, "Byrån", "apartment"),
    ]:
        ui.SIDOR[nyckel] = st.Page(partial(modul.visa, anv), title=namn, icon=f":material/{ikon}:", url_path=nyckel,
                                   default=nyckel == "idag")
    sida = st.navigation(list(ui.SIDOR.values()))
    with st.sidebar:
        st.markdown(f"**{anv['namn']}**  \n{byra['namn']}")
        if byra["demo"]:
            st.caption("Demo med påhittade uppgifter")
        if st.button("Logga ut", icon=":material/logout:"):
            st.session_state.clear()
            st.rerun()
    ui.visa_klart()
    try:
        sida.run()
    except regler.Fel as e:
        st.error(str(e), icon=":material/error:")


main()
