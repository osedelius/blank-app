"""Personalrapporter från företagskunder och veckovis avstämning mot MIS Life."""
from datetime import date

import streamlit as st

from .. import avstamning as av, personal as p, regler, tjanst as t, ui
from ..regler import kr


def visa(anv):
    st.title("Personal")
    alla = {k["id"]: k for k in av.foretag(anv)}
    if not alla:
        return st.info("Här stäms företagens personal av mot försäkringarna. Lägg till en företagskund först.")
    val = st.session_state.get("personal_kund")
    if val not in alla:  # börja där det finns något att göra
        val = max(alla, key=lambda i: (alla[i]["oppna"], bool(alla[i]["rapport"])))
    kid = st.selectbox("Företag", alla, list(alla).index(val), lambda i: alla[i]["namn"] + (
        f" · {alla[i]['oppna']} öppna" if alla[i]["oppna"] else ""))
    st.session_state["personal_kund"] = kid
    k = alla[kid]
    if not k["rapport"]:
        st.info("Ingen personalrapport är inläst för företaget ännu.")
        return _rapport(anv, k)
    flikar = st.tabs(["Avstämning", "Läs in rapport", "Anställda", "Premieregel"])
    for flik, visa_del in zip(flikar, (_avstamning, _rapport, _anstallda, _regel)):
        with flik:
            visa_del(anv, k)


# --- Avstämning -------------------------------------------------------------------
def _avstamning(anv, k):
    hist, oppna = av.avstamningar(anv, k["id"]), av.avvikelser(anv, k["id"])
    kvar = [a for a in oppna if a["status"] != "Godkänd"]
    a, b, c = st.columns(3)
    a.metric("Anställda", len(av.anstallda(anv, k["id"])), border=True)
    b.metric("Avvikelser att utreda", len(kvar), border=True)
    c.metric("Avstämt till och med", hist[0]["vecka"].replace("-V", " vecka ") if hist else "–", border=True,
             help="Avstämningen körs automatiskt första gången någon loggar in varje vecka.")
    for x in av.lage(anv, k["id"]):
        st.warning(x, icon=":material/info:")
    a, b, _ = st.columns([1.5, 1, 2])
    if a.button("Hämta från bolagen och stäm av", type="primary", width="stretch"):
        with ui.fangar_fel():
            with st.spinner("Väntar på bolagen"):
                svar = av.hamta(anv, k["id"])
                n = av.stam_av(anv, k["id"])
            ui.klart(f"{'. '.join(svar)}. {n} avvikelser att utreda")
    if b.button("Stäm av nu", width="stretch"):
        with ui.fangar_fel():
            ui.klart(f"Avstämt. {av.stam_av(anv, k['id'])} avvikelser att utreda")

    if not oppna:
        st.success("Personalen och försäkringarna stämmer överens.", icon=":material/check:")
    for typ in dict.fromkeys(x["typ"] for x in oppna):
        grupp = [x for x in oppna if x["typ"] == typ]
        st.subheader(f"{typ} ({len(grupp)})")
        for x in grupp:
            with st.container(border=True):
                a, b = st.columns([5, 1.3], vertical_alignment="center")
                a.markdown(f"**{x['namn']}** · {x['idnr']}  \n{x['text']}")
                a.caption(f"{x['status']} · upptäckt {x['forst']}" + (f" · {x['kommentar']}" if x["kommentar"] else ""))
                if b.button("Hantera", key=f"avv{x['id']}", width="stretch"):
                    _hantera(anv, x)
    if oppna:
        st.download_button("Hämta avvikelserna som Excel-fil (CSV)", av.som_csv(oppna), f"avvikelser-{t.idag()}.csv",
                           "text/csv")
    if len(hist) > 1 or any(h["losta"] for h in hist):
        with st.expander("Tidigare veckor"):
            ui.tabell(hist, {"vecka": "Vecka", "anstallda": "Anställda", "oppna": "Att utreda", "losta": "Lösta"})
    if losta := av.avvikelser(anv, k["id"], losta=True):
        with st.expander(f"Lösta avvikelser ({len(losta)})"):
            ui.tabell(losta, {"lost": "Löst", "typ": "Avvikelse", "namn": "Namn", "text": "Detalj",
                              "kommentar": "Kommentar"})


@st.dialog("Hantera avvikelse")
def _hantera(anv, x):
    st.markdown(f"**{x['typ']}: {x['namn']}**  \n{x['text']}")
    status = st.selectbox("Status", av.STATUS, av.STATUS.index(x["status"]),
                          help="Godkänd betyder att skillnaden är i sin ordning. Den öppnas igen om uppgifterna ändras.")
    kommentar = st.text_input("Kommentar", x["kommentar"])
    st.caption("Avvikelsen löses av sig själv när uppgifterna stämmer vid nästa avstämning.")
    if st.button("Spara", type="primary"):
        with ui.fangar_fel():
            av.spara_avvikelse(anv, x["id"], status, kommentar)
            ui.klart("Avvikelsen är uppdaterad")


# --- Läs in ------------------------------------------------------------------------
@st.cache_data
def _mall():
    return p.mall()


def _rapport(anv, k):
    a, b = st.columns([3, 1], vertical_alignment="center")
    a.write("Läs in arbetsgivarens lista över anställda från Excel eller CSV. Bara de kolumner du väljer sparas, inte "
            "filen. Välj inte kolumner om sjukfrånvaro.")
    b.download_button("Hämta Excel-mall", _mall(), "personalrapport-mall.xlsx", width="stretch")
    fil = st.file_uploader("Personalrapport", ["xlsx", "csv", "txt"], max_upload_size=10,
                           key=f"pfil{k['id']}{st.session_state.get('pfil_nr', 0)}")
    if not fil:
        return
    with ui.fangar_fel():
        innehall = fil.getvalue()
        rubriker, poster = p.las_fil(fil.name, innehall)
        nyckel = f"{k['id']}{fil.file_id}"
        a, b, c = st.columns(3, vertical_alignment="bottom")
        dag = a.date_input("Uppgifterna gäller per", date.today(), max_value=date.today(), key=f"pdag{nyckel}")
        full = b.toggle("Listan innehåller alla anställda", True, key=f"pfull{nyckel}",
                        help="De som saknas i listan får då ett slutdatum.")
        gissat = p.gissa(rubriker, av.installning(anv, k["id"])["kolumner"])
        with st.expander("Kolumner i filen", expanded=not (gissat["idnr"] and (gissat["namn"] or gissat["fornamn"]))):
            kol, spalter = {}, st.columns(3)
            for i, (f, namn) in enumerate(p.FALT.items()):
                val = [None, *rubriker]
                kol[f] = spalter[i % 3].selectbox(namn, val, val.index(gissat[f]), key=f"pk{f}{nyckel}",
                                                  format_func=lambda x: x or "Finns inte")
        arslon = c.toggle("Lönen är per år", p.lon_per_ar(kol["lon"]), key=f"par{nyckel}{kol['lon']}",
                          disabled=not kol["lon"])
        arg = (anv, k["id"], fil.name, innehall, kol, dag.isoformat(), full, arslon)
        ut = av.las_in_rapport(*arg)
        antal = {n: sum(x["typ"] in typer for x in ut["rader"]) for n, typer in
                 [("Nya", ("Ny", "Återanställd")), ("Slutar", ("Slutar",)), ("Ändrade", ("Ändrad",)),
                  ("Oförändrade", ("Oförändrad",))]}
        for kolumn, (n, v) in zip(st.columns(4), antal.items()):
            kolumn.metric(n, v, border=True)
        if ut["fel"]:
            st.warning(f"{len(ut['fel'])} {'rad' if len(ut['fel']) == 1 else 'rader'} läses inte in:\n" + "\n".join(f"- {f}" for f in ut["fel"][:10]) +
                       (f"\n- och {len(ut['fel']) - 10} till" if len(ut["fel"]) > 10 else ""), icon=":material/info:")
        if any(x["typ"] == "Oklar" for x in ut["rader"]):
            st.warning("Ingen avslutas automatiskt förrän alla personnummer i filen går att läsa.", icon=":material/info:")
        visas = [x for x in ut["rader"] if x["typ"] != "Oförändrad"]
        if visas:
            ui.tabell(visas, {"typ": "Händelse", "namn": "Namn", "idnr": "Personnummer", "text": "Detalj"})
        ok = not ut["manga_slutar"] or st.checkbox(
            f"{ut['bort']} av {ut['aktiva']} anställda saknas i listan. Jag har kontrollerat att de har slutat.",
            key=f"pok{nyckel}")
        if st.button("Läs in och stäm av", type="primary", disabled=not ok or not sum(antal.values())):
            av.las_in_rapport(*arg, skarpt=True, bekraftat=ok)
            st.session_state["pfil_nr"] = st.session_state.get("pfil_nr", 0) + 1
            ui.klart("Rapporten är inläst och avstämd")


# --- Register och regel --------------------------------------------------------------
def _anstallda(anv, k):
    slutade = st.toggle("Visa även de som har slutat")
    lista = av.anstallda(anv, k["id"], slutade)
    for x in lista:
        x["g"] = f"{x['grad']:g} %".replace(".", ",") if x["grad"] is not None else ""
    if lista:
        ui.tabell(lista, {"namn": "Namn", "idnr": "Personnummer", "anstnr": "Anst.nr", "kategori": "Kategori",
                          "fran": "Anställd från", "slut": "Till", "lon": "Månadslön", "g": "Grad"} |
                  ({"premie": "Premie enligt arbetsgivaren"} if any(x["premie"] is not None for x in lista) else {}),
                  ("lon", "premie"))
    else:
        st.info("Inga aktiva anställda.")
    with st.expander("Ändringar i rapporterna"):
        ui.tabell(av.handelser(anv, k["id"]), {"dag": "Rapport", "typ": "Händelse", "namn": "Namn", "text": "Detalj"})
    with st.expander("Inlästa rapporter"):
        ui.tabell(av.rapporter(anv, k["id"]), {"dag": "Gäller per", "filnamn": "Fil", "antal": "Personer", "vem": "Inläst av"})


def _regel(anv, k):
    r = av.installning(anv, k["id"])["regel"]
    st.write("Regeln räknar ut vilken premie bolagen borde ha för varje anställd. Anger arbetsgivaren premien i rapporten "
             "används den i stället. Med 0 % kontrolleras inte premien.")
    with st.form("premieregel"):
        a, b = st.columns(2)
        under = a.number_input("Premie på lön upp till 7,5 inkomstbasbelopp (%)", 0.0, 100.0, float(r["under"]), 0.5)
        over = b.number_input("Premie på lön däröver (%)", 0.0, 100.0, float(r["over"]), 0.5)
        fran = a.number_input("Gäller från ålder", 0, 70, r["fran_alder"], help="0 betyder ingen nedre gräns.")
        till = b.number_input("Gäller till ålder", 0, 80, r["till_alder"], help="0 betyder ingen övre gräns.")
        st.caption("Lönen ska vara den som betalas ut, inte uppräknad till heltid. Skillnader under "
                   "50 kr eller 2 % visas inte. Bolagets premie kan även omfatta sjukförsäkring.")
        if st.form_submit_button("Spara och stäm av", type="primary"):
            with ui.fangar_fel():
                av.spara_regel(anv, k["id"], under, over, fran, till)
                av.stam_av(anv, k["id"])
                ui.klart("Regeln är sparad")
