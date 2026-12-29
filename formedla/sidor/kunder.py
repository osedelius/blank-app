from datetime import date, timedelta

import streamlit as st

from .. import regler, tjanst as t, ui
from ..regler import GRENAR, kr


def visa(anv):
    if kid := st.session_state.get("kund_id"):
        with ui.fangar_fel():
            return _kundkort(anv, t.kund(anv, kid))
        st.session_state.pop("kund_id")
    _lista(anv)


def _lista(anv):
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    a.title("Kunder")
    if b.button("Ny kund", type="primary", icon=":material/add:", width="stretch"):
        _ny_kund(anv)
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    sok = a.text_input("Sök på namn, nummer eller e-post")
    ark = b.toggle("Arkiverade")
    lista = t.kunder(anv, sok, ark)
    if not lista:
        st.info("Inga kunder matchar." if sok or ark else "Här visas dina kunder. Lägg till den första med Ny kund.")
        return
    st.caption(f"{len(lista)} {'kund' if len(lista) == 1 else 'kunder'}. Markera en rad för att öppna kundkortet.")
    for k in lista:
        k["sort"] = "Företag" if k["typ"] == "foretag" else "Privat"
        k["rad"] = (k["senaste_rad"] or "")[:10] or "Aldrig"
    vald = ui.tabell(lista, {"namn": "Namn", "idnr": "Person-/orgnr", "sort": "Typ", "antal": "Försäkringar",
                             "rad": "Senaste rådgivning", "ansvarig": "Ansvarig"}, key="kundtabell", valjbar=True)
    if vald:
        st.session_state["kund_id"] = vald["id"]
        st.rerun()


@st.dialog("Ny kund", width="large")
def _ny_kund(anv):
    typ = st.segmented_control("Kundtyp", ["privat", "foretag"], default="privat", required=True,
                               format_func={"privat": "Privatperson", "foretag": "Företag"}.get)
    a, b = st.columns(2)
    namn = a.text_input("Namn")
    idnr = b.text_input("Personnummer" if typ == "privat" else "Organisationsnummer",
                        placeholder="ÅÅÅÅMMDD-NNNN" if typ == "privat" else "NNNNNN-NNNN")
    a, b = st.columns(2)
    epost, telefon = a.text_input("E-post"), b.text_input("Telefon")
    foretr = st.text_input("Företrädare") if typ == "foretag" else ""
    if st.button("Lägg upp kund", type="primary"):
        with ui.fangar_fel():
            st.session_state["kund_id"] = t.ny_kund(anv, typ=typ, namn=namn, idnr=idnr, epost=epost, telefon=telefon,
                                                    foretradare=foretr)
            ui.klart("Kunden är upplagd")


def _kundkort(anv, k):
    if st.button("Alla kunder", icon=":material/arrow_back:", type="tertiary"):
        st.session_state.pop("kund_id")
        st.session_state.pop("kundtabell", None)
        st.rerun()
    a, c, b = st.columns([3, 1.1, 1.3], vertical_alignment="bottom")
    a.title(k["namn"])
    if c.button("Prognoser", icon=":material/monitoring:", width="stretch"):
        ui.oppna_prognos(k["id"])
    if b.button("Ny rådgivning", type="primary", icon=":material/edit_note:", width="stretch"):
        ui.oppna_radgivning(t.ny_radgivning(anv, k["id"]))
    st.caption(" · ".join(x for x in (k["idnr"], k["foretradare"], k["epost"], k["telefon"],
                                      f"Ansvarig: {k['ansvarig']}") if x))
    fors = t.forsakringar(anv, k["id"])
    fm = t.giltig_fullmakt(anv, k["id"])
    a, b, c, d = st.columns(4)
    a.metric("Aktiva försäkringar", len(fors), border=True)
    b.metric("Årspremie", kr(sum(f["premie"] for f in fors)), border=True)
    c.metric("Kapital", kr(sum(f["kapital"] for f in fors)), border=True)
    d.metric("Fullmakt", f"Till {fm['till']}" if fm else "Saknas", border=True)

    flikar = st.tabs(["Försäkringar", "Rådgivning", "Uppgifter om kunden", "Fullmakt och dokument", "Skador och klagomål",
                      "Historik"])
    with flikar[0]:
        _forsakringar(anv, k, fors)
    with flikar[1]:
        rg = t.radgivningar(anv, k["id"])
        if not rg:
            st.info("Ingen rådgivning är dokumenterad. Börja med Ny rådgivning.")
        for r in rg:
            with st.container(border=True):
                a, b = st.columns([5, 1], vertical_alignment="center")
                a.markdown(f"**Rådgivning {r['id']}** · {'Låst ' + r['last_tid'][:10] if r['last_tid'] else 'Utkast'}"
                           f" · {r['formedlare']}" + (f" · ersätter {r['ersatter_id']}" if r["ersatter_id"] else ""))
                if b.button("Öppna", key=f"rg{r['id']}", width="stretch"):
                    ui.oppna_radgivning(r["id"])
    with flikar[2]:
        _uppgifter(anv, k)
    with flikar[3]:
        _dokument(anv, k)
    with flikar[4]:
        _skador(anv, k, fors)
    with flikar[5]:
        with st.form("anteckning", clear_on_submit=True):
            a, b = st.columns([1, 3])
            typ = a.selectbox("Typ", ["Samtal", "Möte", "E-post", "Anteckning"])
            text = b.text_input("Vad hände?")
            if st.form_submit_button("Spara"):
                with ui.fangar_fel():
                    t.anteckna(anv, k["id"], typ, text)
                    ui.klart("Anteckningen är sparad")
        h = t.historik(anv, k["id"])
        for x in h:
            x["nar"] = x["tid"][:16].replace("T", " ")
        ui.tabell(h, {"nar": "Tid (UTC)", "typ": "Typ", "text": "Händelse", "vem": "Av"})


def _forsakringar(anv, k, fors):
    for l in regler.luckor(k["typ"], k["profil"], {f["gren"] for f in fors}):
        st.markdown(f":material/help: **{l['omrade']}:** {l['varfor']}")
    if fors:
        st.caption("Frågorna bygger bara på det som är registrerat här. Kunden kan ha skydd på annat håll.")
        for f in fors:
            f["forfall"] = f["till"] or "Tills vidare"
        vald = ui.tabell(fors, {"gren": "Gren", "bolag": "Bolag", "nummer": "Nummer", "premie": "Årspremie",
                                "kapital": "Kapital", "forfall": "Förfaller"}, ("premie", "kapital"),
                         key="forstabell", valjbar=True)
        if vald:
            _mis_detaljer(vald)
            a, b, _ = st.columns([1, 1, 3])
            if a.button("Förnya eller ändra", width="stretch"):
                _fornya(anv, vald)
            if b.button("Avsluta", width="stretch"):
                _avsluta(anv, vald)
    if st.button("Registrera försäkring", icon=":material/add:"):
        _ny_forsakring(anv, k)


def _mis_detaljer(f):
    d = f["detaljer"]
    if not d.get("uppdaterad"):
        return
    st.markdown(" · ".join(x for x in (f"**{d['produkt']}**" if d["produkt"] else "",
                                       f"Försäkrad: {d['forsakrad']}" if d["forsakrad"] else "", d["premiestatus"],
                                       "Pantsatt" if d["pantsatt"] else "", f"Uppgifter från bolaget {d['uppdaterad']}")
                           if x))
    if d["moment"]:
        for m in d["moment"]:
            m["skydd"] = "Ja" if m["aterbetalningsskydd"] else "Nej"
            m["for"] = m["formanstagare"] or "Ej angivet"
        ui.tabell(d["moment"], {"namn": "Moment", "status": "Status", "forvaltning": "Förvaltning", "kapital": "Kapital",
                                "skydd": "Återbetalningsskydd", "for": "Förmånstagare"}, ("kapital",))


@st.dialog("Registrera försäkring", width="large")
def _ny_forsakring(anv, k):
    a, b, c = st.columns(3)
    with a:
        bid = ui.bolagsval("nf_bolag")
    nr = b.text_input("Försäkringsnummer")
    gren = c.selectbox("Gren", GRENAR[k["typ"]])
    v = ui.villkorsfalt("nf")
    if st.button("Registrera", type="primary"):
        with ui.fangar_fel():
            if not bid:
                raise regler.Fel("Välj försäkringsbolag. Nya bolag läggs till under Byrån.")
            t.ny_forsakring(anv, kund_id=k["id"], bolag_id=bid, nummer=nr, gren=gren, **v)
            ui.klart("Försäkringen är registrerad")


@st.dialog("Förnya eller ändra", width="large")
def _fornya(anv, f):
    st.write(f"{f['gren']} {f['nummer']} hos {f['bolag']}. De nuvarande villkoren sparas i historiken.")
    start = max(date.fromisoformat(f["till"]) if f["till"] else date.today(),
                date.fromisoformat(f["fran"]) + timedelta(days=1))
    v = ui.villkorsfalt(f"fn{f['id']}", f, start)
    if f["premie"]:
        andr = (v["premie"] - f["premie"]) / f["premie"] * 100
        st.caption(f"Premien ändras med {andr:+.1f} %".replace(".", ",") if andr else "Premien är oförändrad")
    if st.button("Spara ny period", type="primary"):
        with ui.fangar_fel():
            t.fornya(anv, f["id"], **v)
            ui.klart("Försäkringen är förnyad")


@st.dialog("Avsluta försäkring")
def _avsluta(anv, f):
    st.write(f"{f['gren']} {f['nummer']} hos {f['bolag']}")
    dag = st.date_input("Upphör", date.today())
    orsak = st.text_input("Orsak")
    if st.button("Avsluta försäkringen", type="primary"):
        with ui.fangar_fel():
            t.avsluta(anv, f["id"], dag.isoformat(), orsak)
            ui.klart("Försäkringen är avslutad")


def _uppgifter(anv, k):
    p = k["profil"]
    with st.form("kunduppgifter"):
        a, b = st.columns(2)
        v = {"namn": a.text_input("Namn", k["namn"]), "adress": b.text_input("Adress", k["adress"]),
             "epost": a.text_input("E-post", k["epost"]), "telefon": b.text_input("Telefon", k["telefon"])}
        v["foretradare"] = st.text_input("Företrädare", k["foretradare"]) if k["typ"] == "foretag" else ""
        if k["typ"] == "privat":
            a, b = st.columns(2)
            civ = ["", "Ensamstående", "Sambo", "Gift", "Registrerad partner", "Änka", "Änkling"]
            c0 = p.get("civilstand", "")
            ny = {"civilstand": a.selectbox("Civilstånd", civ, civ.index(c0) if c0 in civ else 0),
                  "barn": b.number_input("Antal barn", 0, 20, p.get("barn", 0))}
            for kol, (n, namn) in zip(st.columns(3), [("inkomst", "Årsinkomst (kr)"), ("sparande", "Sparande (kr)"),
                                                      ("skulder", "Skulder (kr)")]):
                ny[n] = kol.number_input(namn, 0, value=p.get(n, 0), step=1000)
        else:
            a, b = st.columns(2)
            ny = {"anstallda": a.number_input("Anställda", 0, value=p.get("anstallda", 0)),
                  "omsattning": b.number_input("Omsättning (kr)", 0, value=p.get("omsattning", 0), step=10000),
                  "kollektivavtal": a.checkbox("Har kollektivavtal", p.get("kollektivavtal", False)),
                  "styrelse": b.checkbox("Har extern styrelse", p.get("styrelse", False))}
        if anv["roll"] == "admin":
            alla = {x["id"]: x["namn"] for x in t.anvandare(anv) if x["aktiv"] or x["id"] == k["ansvarig_id"]}
            v["ansvarig_id"] = st.selectbox("Ansvarig förmedlare", alla, list(alla).index(k["ansvarig_id"]), alla.get)
        if st.form_submit_button("Spara", type="primary"):
            with ui.fangar_fel():
                t.spara_kund(anv, k["id"], profil=p | ny, **v)
                ui.klart("Uppgifterna är sparade")
    a, b = st.columns(2)
    if a.button("Ta fram registerutdrag"):
        st.session_state["utdrag"] = (k["id"], t.registerutdrag(anv, k["id"]))
    if st.session_state.get("utdrag", (0,))[0] == k["id"]:
        a.download_button("Ladda ner registerutdrag", st.session_state["utdrag"][1], f"registerutdrag-{k['id']}.json",
                          "application/json")
    if b.button("Återställ kunden" if k["arkiverad"] else "Arkivera kunden"):
        t.arkivera(anv, k["id"], not k["arkiverad"])
        ui.klart("Kunden är återställd" if k["arkiverad"] else "Kunden är arkiverad")


def _dokument(anv, k):
    st.subheader("Fullmakter")
    for f in t.fullmakter(anv, k["id"]):
        a, b = st.columns([5, 1], vertical_alignment="center")
        giltig = not f["aterkallad"] and f["fran"] <= t.idag() <= f["till"]
        lage = "Gäller" if giltig else f"Återkallad {f['aterkallad']}" if f["aterkallad"] else "Gäller inte i dag"
        a.markdown(f"**{f['omfattning']}**  \n{f['fran']} till {f['till']} · {lage}")
        if giltig and b.button("Återkalla", key=f"aterk{f['id']}"):
            t.aterkalla_fullmakt(anv, f["id"])
            ui.klart("Fullmakten är återkallad")
    with st.form("ny_fullmakt", clear_on_submit=True):
        omf = st.text_input("Vad fullmakten omfattar", "Inhämta uppgifter om pension och försäkring")
        a, b = st.columns(2)
        fran = a.date_input("Från", date.today())
        till = b.date_input("Till", date.today() + timedelta(days=365))
        if st.form_submit_button("Registrera fullmakt"):
            with ui.fangar_fel():
                t.ny_fullmakt(anv, k["id"], omf, fran.isoformat(), till.isoformat())
                ui.klart("Fullmakten är registrerad")
    st.subheader("Dokument")
    for d in t.dokument(anv, k["id"]):
        a, b = st.columns([5, 1], vertical_alignment="center")
        a.markdown(f"**{d['namn']}**  \n{d['kategori']} · {d['tid'][:10]}")
        b.download_button("Hämta", lambda d=d: t.dokument_innehall(anv, d["id"]), d["namn"], key=f"dok{d['id']}")
    with st.form("nytt_dok", clear_on_submit=True):
        fil = st.file_uploader("Lägg till dokument", max_upload_size=10)
        kat = st.selectbox("Kategori", ["Försäkringsbrev", "Fullmakt", "Offert", "Avtal", "Övrigt"])
        if st.form_submit_button("Spara dokument"):
            with ui.fangar_fel():
                if not fil:
                    raise regler.Fel("Välj en fil först.")
                t.nytt_dokument(anv, k["id"], fil.name, kat, fil.getvalue())
                ui.klart("Dokumentet är sparat")


def _skador(anv, k, fors):
    st.subheader("Skador")
    for s in t.skador(anv, k["id"]):
        with st.container(border=True):
            st.markdown(f"**{s['beskrivning']}**  \n{s['gren']} hos {s['bolag']} · inträffade {s['intraffad']} · "
                        f"{s['status']} · reserv {kr(s['reserv'])} · utbetalt {kr(s['utbetalt'])}")
            if s["status"] == "Öppen":
                a, b, c = st.columns(3, vertical_alignment="bottom")
                ny = a.selectbox("Status", ["Öppen", "Reglerad", "Avböjd"], key=f"ss{s['id']}")
                utb = b.number_input("Utbetalt (kr)", 0, s["utbetalt"] // 100 + 10**9, s["utbetalt"] // 100,
                                     key=f"su{s['id']}")
                if c.button("Uppdatera", key=f"sb{s['id']}"):
                    t.spara_skada(anv, s["id"], ny, utb * 100)
                    ui.klart("Skadan är uppdaterad")
    if fors:
        with st.expander("Registrera skada", icon=":material/add:"), st.form("ny_skada", border=False):
            val = {f["id"]: f"{f['gren']} {f['nummer']}" for f in fors}
            a, b, c = st.columns(3)
            fid = a.selectbox("Försäkring", val, format_func=val.get)
            dag = b.date_input("Inträffade", date.today(), max_value=date.today())
            ref = c.text_input("Bolagets skadenummer")
            besk = st.text_area("Beskrivning")
            res = st.number_input("Reserv (kr)", 0, step=1000)
            if st.form_submit_button("Registrera skada"):
                with ui.fangar_fel():
                    t.ny_skada(anv, fid, dag.isoformat(), besk, ref, res * 100)
                    ui.klart("Skadan är registrerad")
    st.subheader("Klagomål")
    for x in t.klagomal(anv, k["id"]):
        with st.container(border=True):
            st.markdown(f"**{x['beskrivning']}**  \nInkom {x['inkom']} · " +
                        (f"besvarat {x['besvarat']}" if x["besvarat"] else f"svar senast {x['frist']}, "
                         f"{ui.frist(x['frist'])}"))
            if x["besvarat"]:
                st.write(x["svar"])
                continue
            svar = st.text_area("Svar till kunden", key=f"ks{x['id']}")
            if st.button("Registrera svar", key=f"kb{x['id']}", type="primary"):
                with ui.fangar_fel():
                    t.besvara_klagomal(anv, x["id"], svar)
                    ui.klart("Klagomålet är besvarat")
            with st.popover("Svaret dröjer"):
                st.write("Kunden ska få veta varför svaret dröjer och när det kommer.")
                nytt = st.date_input("Nytt svarsdatum", date.today() + timedelta(days=14), key=f"kd{x['id']}")
                ors = st.text_input("Förklaring som kunden har fått", key=f"ko{x['id']}")
                if st.button("Kunden är meddelad", key=f"km{x['id']}"):
                    with ui.fangar_fel():
                        t.skjut_upp_klagomal(anv, x["id"], nytt.isoformat(), ors)
                        ui.klart("Ny frist är sparad")
    with st.expander("Registrera klagomål", icon=":material/add:"), st.form("nytt_klag", border=False):
        dag = st.date_input("Inkom", date.today(), max_value=date.today())
        besk = st.text_area("Vad gäller klagomålet?")
        if st.form_submit_button("Registrera klagomål"):
            with ui.fangar_fel():
                t.nytt_klagomal(anv, k["id"], dag.isoformat(), besk)
                ui.klart("Klagomålet är registrerat")
