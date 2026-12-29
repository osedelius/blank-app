from datetime import date

import streamlit as st

from .. import regler, tjanst as t, ui


def visa(anv):
    st.title("Byrån")
    if anv["roll"] != "admin":
        return _utbildning(anv)
    f = st.tabs(["Utbildning", "Medarbetare", "Byråns uppgifter", "Läs in bestånd", "Kontroll"])
    with f[0]:
        _utbildning(anv)
    with f[1]:
        _medarbetare(anv)
    with f[2]:
        _uppgifter(anv)
    with f[3]:
        _bestand(anv)
    with f[4]:
        st.write("Låsta rådgivningar är länkade med kontrollsummor. Om någon ändrar ett dokument direkt i databasen "
                 "syns det här.")
        if st.button("Kontrollera dokumenten", type="primary"):
            n, fel = t.kontrollera_kedja(anv)
            if fel:
                st.error(f"Dokument {', '.join(map(str, fel))} stämmer inte med sin kontrollsumma.")
            else:
                st.success(f"Alla {n} låsta dokument är oförändrade.")


def _utbildning(anv):
    ar = st.selectbox("År", [date.today().year - i for i in range(4)])
    for p in t.utbildning(anv, ar):
        h = f"{p['minuter'] / 60:g}".replace(".", ",")
        st.progress(min(p["minuter"] / regler.UTBILDNING_MINUTER, 1.0), f"**{p['namn']}**: {h} av 15 timmar")
    with st.form("utb", clear_on_submit=True):
        alla = {x["id"]: x["namn"] for x in t.anvandare(anv) if x["aktiv"]
                and (anv["roll"] == "admin" or x["id"] == anv["id"])}
        a, b, c = st.columns(3)
        vem = a.selectbox("Person", alla, format_func=alla.get)
        dag = b.date_input("Datum", date.today(), max_value=date.today())
        tim = c.number_input("Timmar", 0.25, 40.0, 1.0, 0.25)
        amne = st.text_input("Ämne")
        if st.form_submit_button("Registrera utbildning"):
            with ui.fangar_fel():
                t.ny_utbildning(anv, vem, dag.isoformat(), amne, round(tim * 60))
                ui.klart("Utbildningen är registrerad")
    if p := t.utbildningspass(anv, ar):
        ui.tabell(p, {"dag": "Datum", "namn": "Person", "amne": "Ämne", "minuter": "Minuter"})


def _medarbetare(anv):
    for x in t.anvandare(anv):
        a, b = st.columns([5, 1], vertical_alignment="center")
        a.markdown(f"**{x['namn']}**  \n{x['epost']} · {'Administratör' if x['roll'] == 'admin' else 'Förmedlare'}"
                   + ("" if x["aktiv"] else " · Avstängd"))
        if x["id"] != anv["id"] and b.button("Stäng av" if x["aktiv"] else "Aktivera", key=f"akt{x['id']}"):
            t.satt_aktiv(anv, x["id"], not x["aktiv"])
            st.rerun()
    with st.form("ny_medarb", clear_on_submit=True):
        st.markdown("**Ny medarbetare**")
        a, b = st.columns(2)
        namn, epost = a.text_input("Namn"), b.text_input("E-post")
        losen = a.text_input("Lösenord, minst 12 tecken", type="password")
        roll = b.selectbox("Behörighet", ["formedlare", "admin"], format_func={
            "formedlare": "Förmedlare, egna kunder", "admin": "Administratör, hela byrån"}.get)
        if st.form_submit_button("Lägg till"):
            with ui.fangar_fel():
                t.ny_anvandare(anv, namn, epost, losen, roll)
                ui.klart("Medarbetaren är tillagd")


def _uppgifter(anv):
    b = t.byra()
    with st.form("byra"):
        x, y = st.columns(2)
        v = {"namn": x.text_input("Namn", b["namn"]), "orgnr": y.text_input("Organisationsnummer", b["orgnr"]),
             "epost": x.text_input("E-post", b["epost"]), "telefon": y.text_input("Telefon", b["telefon"]),
             "adress": st.text_input("Adress", b["adress"]),
             "klagomal": st.text_area("Så klagar kunden. Texten hamnar sist i rådgivningsdokumentet.", b["klagomal"])}
        if st.form_submit_button("Spara", type="primary"):
            with ui.fangar_fel():
                t.spara_byra(anv, **v)
                ui.klart("Byråns uppgifter är sparade")
    st.subheader("Försäkringsbolag")
    st.write(", ".join(x["namn"] for x in t.bolag()) or "Inga bolag är upplagda.")
    with st.form("nytt_bolag", clear_on_submit=True):
        a, b = st.columns(2)
        namn = a.text_input("Bolag", help="Skriv ett befintligt namn för att lägga till organisationsnummer.")
        orgnr = b.text_input("Organisationsnummer")
        if st.form_submit_button("Spara bolag"):
            with ui.fangar_fel():
                t.nytt_bolag(anv, namn, orgnr)
                ui.klart("Bolaget är sparat")


def _bestand(anv):
    st.write("Flytta över kunder och försäkringar från ett annat system. Filen provkörs först och inget sparas förrän "
             "alla rader är rätt.")
    st.download_button("Hämta mall", ";".join(t.BESTAND) + "\n", "bestand-mall.csv", "text/csv")
    fil = st.file_uploader("Beståndsfil (CSV)", ["csv"])
    if fil:
        with ui.fangar_fel():
            ut = t.importera_bestand(anv, fil.getvalue())
            if ut["fel"]:
                st.error(f"{len(ut['fel'])} rader behöver rättas.")
                return st.markdown("\n".join(f"- {x}" for x in ut["fel"][:50]))
            st.success(f"Filen är rätt: {ut['kunder']} nya kunder och {ut['forsakringar']} försäkringar.")
            if st.button("Läs in", type="primary"):
                t.importera_bestand(anv, fil.getvalue(), skarpt=True)
                ui.klart("Beståndet är inläst")
