import json
from datetime import date

import pandas as pd
import streamlit as st

from .. import regler, tjanst as t, ui
from ..pdf import radgivning_pdf

ANALYS = ["", "Opartisk och personlig analys av ett tillräckligt stort antal försäkringsavtal",
          "Rådgivning på ett begränsat urval av försäkringsgivare", "Enbart avtal från en försäkringsgivare",
          "Förmedling utan rådgivning"]
BESLUT = ["", "Följer rådet", "Följer rådet delvis", "Följer inte rådet", "Vill återkomma"]


def visa(anv):
    if rid := st.session_state.get("rad_id"):
        with ui.fangar_fel():
            r = t.radgivning(anv, rid)
            k = t.kund(anv, r["kund_id"])
            if st.button("Alla rådgivningar", icon=":material/arrow_back:", type="tertiary"):
                st.session_state.pop("rad_id")
                st.session_state.pop("radtabell", None)
                st.rerun()
            return _last(anv, r, k) if r["status"] == "last" else _utkast(anv, r, k)
        st.session_state.pop("rad_id", None)
    st.title("Rådgivning")
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    with a:
        kid = ui.kundval(anv, "ny_rad_kund")
    if b.button("Påbörja", type="primary", disabled=not kid, width="stretch"):
        ui.oppna_radgivning(t.ny_radgivning(anv, kid))
    lista = t.radgivningar(anv)
    if not lista:
        return st.info("Här samlas all dokumenterad rådgivning. Välj en kund för att börja.")
    st.subheader("Dokumenterad rådgivning")
    for r in lista:
        r["lage"] = "Utkast" if r["status"] == "utkast" else "Utlämnad" if r["utlamnad"] else "Låst, ej utlämnad"
        r["dag"] = (r["last_tid"] or r["skapad"])[:10]
    if vald := ui.tabell(lista, {"id": "Nr", "kund": "Kund", "lage": "Läge", "dag": "Datum", "formedlare": "Förmedlare"},
                         key="radtabell", valjbar=True):
        ui.oppna_radgivning(vald["id"])


def _utkast(anv, r, k):
    rid = r["id"]
    bas_nyckel = f"rad_bas_{rid}"
    # Fälten utgår från samma grundvärden hela sessionen. Annars nollställs tabellerna när vi sparar.
    s = st.session_state.setdefault(bas_nyckel, {"data": r["data"], "sparat": r["data"], "version": r["version"]})
    d0 = s["data"]
    st.title(f"Rådgivning med {k['namn']}")

    vanster, hoger = st.columns([3, 1.15], gap="large")
    with vanster:
        d = _falt(anv, d0, k, rid)
    with hoger:
        if d != s["sparat"]:
            with ui.fangar_fel():
                s["version"] = t.spara_radgivning(anv, rid, d, s["version"])
                s["sparat"] = json.loads(json.dumps(d))
        if d == s["sparat"]:
            st.caption(":material/cloud_done: Utkastet är sparat")
        kvar = regler.brister(d, k["typ"])
        with st.container(border=True):
            st.subheader("Återstår" if kvar else "Klart att låsa")
            if kvar:
                st.markdown("\n".join(f"- {x}" for x in kvar))
            else:
                st.write("Allt som krävs är ifyllt. Efter låsning kan dokumentet inte ändras, bara ersättas.")
            if st.button("Lås dokumentationen", type="primary", disabled=bool(kvar), width="stretch"):
                with ui.fangar_fel():
                    t.las_radgivning(anv, rid)
                    st.session_state.pop(bas_nyckel)
                    ui.klart("Dokumentationen är låst")
        fr = regler.luckor(k["typ"], k["profil"], {f["gren"] for f in t.forsakringar(anv, k["id"])})
        if fr:
            with st.container(border=True):
                st.subheader("Fråga kunden om")
                st.markdown("\n".join(f"- **{x['omrade']}:** {x['varfor']}" for x in fr))
        with st.popover("Ta bort utkastet"):
            st.write("Allt i utkastet försvinner.")
            if st.button("Ta bort", key="slang"):
                t.slang_utkast(anv, rid)
                for n in (bas_nyckel, "rad_id"):
                    st.session_state.pop(n, None)
                ui.klart("Utkastet är borttaget")


def _falt(anv, d0, k, rid) -> dict:
    d = dict(d0)

    def text(namn, n, hjalp=None, hojd=90):
        d[n] = st.text_area(namn, d0[n], key=f"{rid}_{n}", help=hjalp, height=hojd)

    def dag(kol, namn, n):
        v = kol.date_input(namn, date.fromisoformat(d0[n]) if d0[n] else None, key=f"{rid}_{n}")
        d[n] = v.isoformat() if v else ""

    def val(kol, namn, n, alt):
        d[n] = kol.selectbox(namn, alt, alt.index(d0[n]) if d0[n] in alt else 0, key=f"{rid}_{n}",
                             format_func=lambda x: x or "Välj")

    f1, f2, f3, f4 = st.tabs(["1. Mötet", "2. Situation", "3. Behov och råd", "4. Beslut"])
    with f1:
        a, b = st.columns(2)
        dag(a, "Mötesdag", "motesdag")
        val(b, "Mötesform", "motesform", ["Fysiskt möte", "Videomöte", "Telefon", "Skriftligt"])
        d["deltagare"] = st.text_input("Deltagare", d0["deltagare"], key=f"{rid}_delt")
        dag(st, "Förköpsinformation lämnad", "forkop_dag")
        val(st, "Vad rådet bygger på", "analys", ANALYS)
        text("Ersättning för uppdraget", "ersattning", "Vem som betalar, hur ersättningen räknas ut och hur stor den är.")
    with f2:
        text("Bakgrund och önskemål", "bakgrund")
        text("Ekonomi", "ekonomi", "Inkomster, utgifter, tillgångar och skulder. Hämtat från kundkortet där det går.")
        if k["typ"] == "privat":
            text("Familj", "familj", hojd=70)
        d["placering"] = st.toggle("Rådet gäller även sparande eller fondval", d0["placering"], key=f"{rid}_plac")
        if d["placering"]:
            text("Syfte med placeringen", "syfte", hojd=70)
            text("Kunskap och erfarenhet", "kunskap", hojd=70)
            a, b = st.columns(2)
            val(a, "Risktolerans", "risk", ["", "Mycket låg", "Låg", "Medel", "Hög", "Mycket hög"])
            val(b, "Placeringshorisont", "horisont", ["", "Under 3 år", "3–5 år", "5–10 år", "Över 10 år"])
            text("Hållbarhetspreferenser", "hallbarhet", hojd=70)
    grenar = regler.ALLA_GRENAR if k["typ"] == "foretag" else regler.GRENAR["privat"]
    with f3:
        st.markdown("**Kundens behov**")
        d["behov"] = _rader(d0["behov"], ["omrade", "beskrivning"], f"{rid}_behov", {
            "omrade": st.column_config.SelectboxColumn("Område", options=grenar, width="small"),
            "beskrivning": st.column_config.TextColumn("Behov", width="large")})
        st.markdown("**Råd**")
        st.caption("Varje behov ovan ska få minst ett råd med samma område. ”Behåll” och ”Avråd” är också råd.")
        d["rad"] = _rader(d0["rad"], ["atgard", "omrade", "bolag", "produkt", "premie", "motivering"], f"{rid}_rad", {
            "atgard": st.column_config.SelectboxColumn("Åtgärd", options=regler.ATGARDER, width="small"),
            "omrade": st.column_config.SelectboxColumn("Område", options=grenar, width="small"),
            "bolag": st.column_config.SelectboxColumn("Bolag", options=[b["namn"] for b in t.bolag()], width="small"),
            "produkt": st.column_config.TextColumn("Produkt"),
            "premie": st.column_config.NumberColumn("Kr per år", min_value=0),
            "motivering": st.column_config.TextColumn("Motivering", width="large")})
    with f4:
        val(st, "Kundens beslut", "kundens_beslut", BESLUT)
        if d["kundens_beslut"] in ("Följer rådet delvis", "Följer inte rådet"):
            text("Hur och varför kunden avviker från rådet", "avvikelse")
    return d


def _rader(start, falt, key, konf) -> list[dict]:
    df = pd.DataFrame(start, columns=falt)
    for f in falt:
        df[f] = df[f].astype("float64" if f == "premie" else "object")
    ut = st.data_editor(df, key=key, num_rows="dynamic", hide_index=True, width="stretch", placeholder="", column_config=konf)
    rader = [{f: None if pd.isna(v) else v for f, v in r.items()} for r in ut.to_dict("records")]
    return [r for r in rader if any(v not in (None, "") for v in r.values())]


def _last(anv, r, k):
    b = json.loads(r["ogonblick"])
    st.title(f"Rådgivning med {b['kund']['namn']}")
    st.caption(f"Dokument {r['id']} · låst {r['last_tid'][:10]} av {b['last_av']} · kontrollsumma {r['hash'][:16]}")
    a, c, e = st.columns(3)
    a.download_button("Ladda ner PDF", radgivning_pdf(r), f"radgivning-{r['id']}.pdf", "application/pdf",
                      type="primary", icon=":material/download:", width="stretch")
    if r["utlamnad"]:
        c.success(f"Utlämnad {r['utlamnad']}")
    elif c.button("Markera som utlämnad i dag", width="stretch"):
        t.registrera_utlamnad(anv, r["id"], t.idag())
        ui.klart("Utlämnandet är registrerat")
    if e.button("Skapa ny version", width="stretch"):
        ui.oppna_radgivning(t.ny_radgivning(anv, k["id"], r["id"]))
    d = b["data"]
    for rubrik, n in [("Bakgrund och önskemål", "bakgrund"), ("Ekonomi", "ekonomi"), ("Familj", "familj")]:
        if d[n]:
            st.markdown(f"**{rubrik}**")
            st.text(d[n])
    st.markdown("**Behov**")
    ui.tabell(d["behov"], {"omrade": "Område", "beskrivning": "Behov"})
    st.markdown("**Råd**")
    ui.tabell([x | {"premie": round(x["premie"] * 100) if x.get("premie") else None} for x in d["rad"]],
              {"atgard": "Åtgärd", "omrade": "Område", "bolag": "Bolag", "produkt": "Produkt", "premie": "Per år",
               "motivering": "Motivering"}, pengar=("premie",))
    st.markdown(f"**Kundens beslut:** {d['kundens_beslut']}")
    if d["avvikelse"]:
        st.text(d["avvikelse"])
