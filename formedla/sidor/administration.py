"""Försäkringsadministration: bestånd, MIS Life-filer och frågor till bolagen."""
import streamlit as st

from .. import regler, testbolag, tjanst as t, ui
from ..regler import kr


def visa(anv):
    st.title("Administration")
    namn = ["Bestånd", "Fråga bolag", "Läs in MIS Life-fil"] + (["Anslutningar"] if anv["roll"] == "admin" else [])
    f = st.tabs(namn)
    with f[0]:
        _bestand(anv)
    with f[1]:
        _fraga(anv)
    with f[2]:
        _fil(anv)
    if anv["roll"] == "admin":
        with f[3]:
            _anslutningar(anv)


def _bestand(anv):
    alla = t.forsakringar(anv)
    if not alla:
        return st.info("Här visas alla försäkringar. Fråga ett bolag eller läs in en fil för att fylla på.")
    a, b, c = st.columns(3)
    bolag = a.multiselect("Bolag", sorted({f["bolag"] for f in alla}), placeholder="Alla")
    gren = b.multiselect("Gren", sorted({f["gren"] for f in alla}), placeholder="Alla")
    brist = c.selectbox("Visa", ["Alla försäkringar", "Saknar provisionsvillkor", "Utan löpande premie"])
    visas = [f for f in alla if (not bolag or f["bolag"] in bolag) and (not gren or f["gren"] in gren)
             and (brist != "Saknar provisionsvillkor" or not (f["provision_bps"] or f["kapital_bps"]))
             and (brist != "Utan löpande premie" or not f["premie"])]
    a, b, c = st.columns(3)
    a.metric("Försäkringar", len(visas), border=True)
    b.metric("Årspremie", kr(sum(f["premie"] for f in visas)), border=True)
    c.metric("Kapital", kr(sum(f["kapital"] for f in visas)), border=True)
    if not visas:
        return st.info("Inga försäkringar matchar urvalet.")
    for f in visas:
        f["info"] = f["detaljer"].get("uppdaterad", "")
    vald = ui.tabell(visas, {"kund": "Kund", "gren": "Gren", "bolag": "Bolag", "nummer": "Nummer",
                             "premie": "Årspremie", "kapital": "Kapital", "info": "Uppgift från bolaget"},
                     ("premie", "kapital"), key="bestandstabell", valjbar=True)
    a, b, _ = st.columns([1, 1.4, 3])
    if a.button("Öppna kund", disabled=not vald, width="stretch"):
        ui.oppna_kund(vald["kund_id"])
    b.download_button("Hämta som Excel-fil (CSV)", t.bestand_csv(anv, visas), "bestand.csv", "text/csv", width="stretch")


def _granska(anv, xml, nyckel, bara=None):
    """Visar vad som skulle hända och läser in först när användaren säger till."""
    skapa = False
    if bara is None:
        skapa = st.toggle("Lägg upp kunder som saknas", key=f"skapa_{nyckel}")
    ut = t.las_in_mis(anv, xml, skapa, bara=bara)
    antal = {s: sum(r["status"] == s for r in ut["rader"]) for s in ("Ny", "Ändrad", "Oförändrad")}
    ovriga = len(ut["rader"]) - sum(antal.values())
    for kol, (n, v) in zip(st.columns(4), [("Nya", antal["Ny"]), ("Ändrade", antal["Ändrad"]),
                                           ("Oförändrade", antal["Oförändrad"]), ("Läses inte in", ovriga)]):
        kol.metric(n, v, border=True)
    if ut["rader"]:
        for r in ut["rader"]:
            r["premie"], r["kapital"] = kr(r["premie"]), kr(r["kapital"])
        ui.tabell(ut["rader"], {"status": "Status", "kund": "Kund", "gren": "Gren", "bolag": "Bolag",
                                "nummer": "Nummer", "premie": "Årspremie", "kapital": "Kapital", "info": "Detalj"})
    for u in ut["utelamnade"]:
        st.caption(f"Bolaget utelämnade {u['idnr']}: {u['orsak']}")
    if st.button("Läs in", type="primary", key=f"las_{nyckel}", disabled=not (antal["Ny"] + antal["Ändrad"]
                                                                              + antal["Oförändrad"])):
        t.las_in_mis(anv, xml, skapa, skarpt=True, bara=bara)
        st.session_state.pop("mis_svar", None)
        ui.klart("Försäkringarna är inlästa")


def _fraga(anv):
    ansl = {a["bolag_id"]: a for a in t.anslutningar(anv)}
    kunder = {k["id"]: k for k in t.kunder(anv) if t.giltig_fullmakt(anv, k["id"])}
    bolag = {b["id"]: b for b in t.bolag() if b["orgnr"]}
    if not kunder:
        return st.info("Det krävs en giltig fullmakt för att fråga ett bolag. Registrera den på kundkortet.")
    if not bolag:
        return st.info("Lägg först in bolagens organisationsnummer under Byrån.")
    st.write("Hämta kundernas försäkringar direkt från bolaget. Bara kunder med giltig fullmakt går att välja.")
    a, b = st.columns([1, 2])
    bid = a.selectbox("Bolag", sorted(bolag, key=lambda i: i not in ansl), format_func=lambda i: bolag[i]["namn"]
                      + (" (ansluten)" if i in ansl else ""))
    val = b.multiselect("Kunder", kunder, format_func=lambda i: kunder[i]["namn"], placeholder="Välj kunder")
    if bid in ansl:
        if ansl[bid]["url"] == testbolag.FUNKTION:
            st.caption("Demo: svaret kommer från ett låtsasbolag. Inget skickas ut från systemet.")
        if st.button("Ställ frågan", type="primary", disabled=not val):
            with ui.fangar_fel():
                with st.spinner("Väntar på bolaget"):
                    st.session_state["mis_svar"] = t.hamta_fran_bolag(anv, bid, val)
    else:
        st.caption("Bolaget har ingen SSEK-anslutning. Hämta frågan som fil och skicka den på det sätt ni har kommit "
                   "överens om. Filen innehåller personnummer.")
        if val:
            with ui.fangar_fel():
                xml, _ = t.mis_fraga(anv, bolag[bid]["orgnr"], val)
                st.download_button("Hämta frågefil", xml, "mislife-fraga.xml", "application/xml")
    if "mis_svar" in st.session_state:
        st.subheader("Svar från bolaget")
        with ui.fangar_fel():
            _granska(anv, st.session_state["mis_svar"][0], "ssek", st.session_state["mis_svar"][1])
    if m := t.meddelanden(anv):
        with st.expander("Tidigare frågor"):
            for x in m:
                x["nar"] = x["tid"][:16].replace("T", " ")
            ui.tabell(m, {"nar": "Tid (UTC)", "bolag": "Bolag", "antal": "Kunder", "resultat": "Resultat", "vem": "Av",
                          "txid": "TxId"})


def _fil(anv):
    st.write("Läs in ett bestånd i formatet MIS Life 2.0. Diagnoser, försäkringsfall och löner sparas inte.")
    fil = st.file_uploader("MIS Life-fil", ["xml"])
    if fil:
        with ui.fangar_fel():
            _granska(anv, fil.getvalue(), "fil")


def _anslutningar(anv):
    st.write("Bolaget lämnar adress, SOAPAction och uppgift om signering. Certifikat och nycklar läggs som PEM-filer i "
             "serverns certifikatmapp. Här anges bara filnamnen.")
    for a in t.anslutningar(anv):
        x, y = st.columns([5, 1], vertical_alignment="center")
        x.markdown(f"**{a['bolag']}**  \n{'Låtsasbolag för demo' if a['url'] == testbolag.FUNKTION else a['url']} · "
                   f"{'signerad' if a['signera'] else 'utan signering'}")
        if y.button("Ta bort", key=f"ansl{a['bolag_id']}"):
            t.ta_bort_anslutning(anv, a["bolag_id"])
            ui.klart("Anslutningen är borttagen")
    with st.container(border=True):
        st.subheader("Ny anslutning")
        a, b = st.columns(2)
        with a:
            bid = ui.bolagsval("ansl_bolag")
        orgnr = b.text_input("Bolagets organisationsnummer")
        url = a.text_input("Adress", placeholder="https://")
        action = b.text_input("SOAPAction")
        sign = a.checkbox("Signera meddelanden", True)
        klient = b.checkbox("Klientcertifikat vid anslutning")
        cert = nyckel = bcert = mott = ""
        if sign or klient:
            cert, nyckel = a.text_input("Ert certifikat (fil)"), b.text_input("Er privata nyckel (fil)")
        if sign:
            bcert = a.text_input("Bolagets certifikat (fil)")
        else:
            mott = a.text_input("Bolagets identitet i SSEK", help="Lämna tomt för organisationsnumret.")
        ca = b.text_input("Egen CA (fil, valfritt)")
        if st.button("Spara anslutning", type="primary"):
            with ui.fangar_fel():
                if not bid:
                    raise regler.Fel("Välj försäkringsbolag.")
                t.spara_anslutning(anv, bid, orgnr, url, action, mott, sign, cert, nyckel, bcert, klient, ca)
                ui.klart("Anslutningen är sparad")
