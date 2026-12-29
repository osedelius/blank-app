from datetime import date

import pandas as pd
import streamlit as st

from .. import diagram, rapport as r, text2sql, ui
from ..rapportdata import TABELLER, omraden
from ..regler import Fel

NY = "Ny rapport"


def visa(anv):
    st.title("Rapporter")
    if text2sql.aktiv():
        a, b = st.tabs(["Rapporter", "Fråga med egna ord"])
        with a:
            _rapporter(anv)
        with b:
            _fraga(anv)
    else:
        _rapporter(anv)
        st.divider()
        st.caption("Rapporter ur frågor med egna ord kräver en nyckel till Claude API. "
                   "Den läggs i miljövariabeln ANTHROPIC_API_KEY på servern.")


# --- Välj och bygg ---------------------------------------------------------------------------
def _rapporter(anv):
    egna = {f"id{x['id']}": x for x in r.sparade(anv)}
    val = [*egna, *r.STANDARD, NY]
    if (vald := st.session_state.pop("rapport_ny", None)) in val:  # nyss sparad
        st.session_state["rapport_val"] = vald
    if st.session_state.get("rapport_val") not in val:
        st.session_state["rapport_val"] = "Försäkringsrapport"

    def text(v):
        x = egna.get(v)
        return v if not x else f"{x['namn']} (egen)" if x["egen"] else f"{x['namn']} (delad av {x['agare']})"
    vald = st.selectbox("Rapport", val, format_func=text, key="rapport_val")
    sparad = egna.get(vald)
    # Nyckeln byts när rapporten sparas eller återställs, så att fälten läses in på nytt.
    nyckel = f"rap_{vald}_{sparad['andrad'] if sparad else ''}_{st.session_state.get('rapport_nollad', 0)}"
    if sparad and "sql" in sparad["definition"]:
        d = sparad["definition"]
        if d.get("forklaring"):
            st.write(d["forklaring"])
    else:
        d = _byggare(anv, sparad["definition"] if sparad else r.STANDARD.get(vald), nyckel)
    if not d:
        return
    svar = r.kor_definition(anv, d)
    namn = sparad["namn"] if sparad else vald
    _resultat(anv, d, svar, namn, nyckel)
    _spara(anv, d, sparad, "" if vald == NY else namn, nyckel)


def _byggare(anv, start, nyckel) -> dict | None:
    if not start:
        omr = {n: x for n, x in omraden(anv).items()}
        bas = st.selectbox("Rapporten ska visa", omr, index=None, placeholder="Välj område", key=f"{nyckel}_omr",
                           format_func=lambda n: f"{omr[n].rubrik}: {omr[n].beskrivning[0].lower()}{omr[n].beskrivning[1:]}")
        if not bas:
            return None
        nyckel += bas
        forsta = [f"{bas}.{f}" for f, (_, typ, _) in TABELLER[bas].kolumner.items() if typ != "id"][:8]
        start = r._def(bas, " ".join(forsta))
    kol = r.valbara(anv, start["omrade"])

    def namn(k):
        rub, _, omr = kol[k]
        return rub if k.startswith(start["omrade"] + ".") or omr == rub else f"{omr}: {rub}"
    kn, sn, fn = f"{nyckel}_kol", f"{nyckel}_sum", f"{nyckel}_filt"
    if kn not in st.session_state:
        st.session_state[kn] = [k for k in start["kolumner"] if k in kol]
        st.session_state[sn] = [k for k in start["summera"] if k in kol]
        st.session_state[fn] = [f["kolumn"] for f in start["filter"] if f["kolumn"] in kol]
    st.multiselect("Kolumner", kol, key=kn, format_func=namn, placeholder="Sök och lägg till kolumner")
    valda = st.session_state[kn]
    a, b, c, e = st.columns(4)
    with a.popover("Ordning", icon=":material/swap_horiz:", width="stretch", disabled=len(valda) < 2):
        _ordning(kn, valda, namn, nyckel)
    with b.popover("Sortera", icon=":material/sort:", width="stretch"):
        mojliga = [None, *valda, *(k for k in st.session_state[sn] if k not in valda)]
        sortera = st.selectbox("Sortera efter", mojliga, mojliga.index(start["sortera"]) if start["sortera"] in mojliga else 0,
                               format_func=lambda k: namn(k) if k else "Ingen sortering", key=f"{nyckel}_sort")
        fallande = st.toggle("Störst eller senast först", start["fallande"], key=f"{nyckel}_fall")
    with c.popover("Summera", icon=":material/functions:", width="stretch"):
        st.multiselect("En rad per", kol, key=sn, format_func=namn, placeholder="Välj kolumner",
                       help="Belopp och antal läggs ihop. Procent och åldrar blir medelvärden. Bara siffror från "
                            f"området {TABELLER[start['omrade']].rubrik.lower()} räknas, så att inget räknas två gånger.")
    if e.button("Återställ", icon=":material/undo:", width="stretch", key=f"{nyckel}_ater"):
        st.session_state["rapport_nollad"] = st.session_state.get("rapport_nollad", 0) + 1
        st.rerun()
    filtrerat = st.session_state[fn]
    with st.expander(f"Filter ({len(filtrerat)})" if filtrerat else "Filter", icon=":material/filter_alt:"):
        st.multiselect("Filtrera på", kol, key=fn, format_func=namn, placeholder="Sök och lägg till filter")
        filter_ = [_filter(anv, start, k, kol[k][1], namn(k), nyckel) for k in st.session_state[fn]]
    if not valda and not st.session_state[sn]:
        st.info("Välj minst en kolumn.")
        return None
    return {"omrade": start["omrade"], "kolumner": valda, "filter": filter_, "sortera": sortera, "fallande": fallande,
            "summera": st.session_state[sn]}


def _ordning(kn, valda, namn, nyckel):
    vilken = st.selectbox("Flytta kolumnen", valda, format_func=namn, key=f"{nyckel}_flytta")

    def flytta(steg):
        lista = list(st.session_state[kn])
        i = lista.index(vilken)
        lista.insert(max(0, i + steg), lista.pop(i))
        st.session_state[kn] = lista
    st.button("Först", on_click=flytta, args=(-len(valda),), key=f"{nyckel}_forst", width="stretch")
    st.button("Åt vänster", on_click=flytta, args=(-1,), key=f"{nyckel}_v", width="stretch")
    st.button("Åt höger", on_click=flytta, args=(1,), key=f"{nyckel}_h", width="stretch")


def _filter(anv, start, k, typ, namn, nyckel) -> dict:
    fanns = next((f for f in start["filter"] if f["kolumn"] == k), {})
    ops = [o for o, (typer, *_) in r.FILTER.items() if typ in typer.split()]
    a, b = st.columns([2, 3])
    op = a.selectbox(namn, ops, ops.index(fanns["op"]) if fanns.get("op") in ops else 0, key=f"{nyckel}_op_{k}")
    fyll, v = r.FILTER[op][2], fanns.get("varde") if fanns.get("op") == op else None
    mer = {"key": f"{nyckel}_v_{k}_{op}", "label_visibility": "hidden"}
    if fyll == "val":
        alla = r.varden(anv, start["omrade"], k)
        v = b.multiselect("Värden", list(dict.fromkeys([*(v or []), *alla])), v or [], placeholder="Välj värden", **mer)
    elif fyll == "text":
        v = b.text_input("Text", v or "", **mer).strip()
    elif fyll == "tal":
        v = b.number_input("Värde", value=v, step=1.0 if v is None else None, **mer)
    elif fyll == "datum":
        d = b.date_input("Datum", date.fromisoformat(v) if v else None, min_value=date(1950, 1, 1),
                         max_value=date(2100, 1, 1), **mer)
        v = d.isoformat() if d else None
    elif fyll:
        v = b.number_input("Dagar", 0, 36500, v if v is not None else 90, **mer)
    return {"kolumn": k, "op": op, "varde": v}


# --- Visa och spara -----------------------------------------------------------------------------
def _tal(v):
    if pd.isna(v):
        return ""
    if abs(v - round(v)) < 0.005:
        return f"{v:,.0f}".replace(",", "\u00a0")
    return f"{v:,.2f}".replace(",", "\u00a0").replace(".", ",")


def _resultat(anv, d, svar, namn, nyckel):
    rader, kolumner = svar["rader"], svar["kolumner"]
    if not rader:
        st.info("Inga uppgifter passar in på urvalet.")
        return
    if (g := d.get("diagram") or {}).get("typ", "inget") != "inget":
        _diagram(g, svar)
    df = pd.DataFrame(rader, columns=kolumner)
    tal = [k for k in kolumner if pd.api.types.is_numeric_dtype(df[k])]
    if df.size <= 200_000:  # större tabeller klarar inte svensk form i cellerna
        st.dataframe(df.style.format({k: _tal for k in tal}), hide_index=True, width="stretch", placeholder="")
    else:
        st.dataframe(df, hide_index=True, width="stretch", placeholder="",
                     column_config={k: st.column_config.NumberColumn(format="localized") for k in tal})
    text = f"{_tal(len(rader))} {'rad' if len(rader) == 1 else 'rader'}"
    for k, v in r.summor(anv, d, svar).items():
        text += f" · {k.removesuffix(' (kr)')} totalt {_tal(v)} kr"
    st.caption(text)
    if svar["avkortad"]:
        st.warning(f"Rapporten visar bara de första {_tal(r.MAX_RADER)} raderna. Filtrera för att få med allt.")
    a, b, _ = st.columns([1, 1, 2])
    fil = f"{namn} {date.today().isoformat()}"
    a.download_button("Hämta Excel", lambda: r.som_excel(svar, namn), f"{fil}.xlsx", key=f"{nyckel}_xlsx", width="stretch",
                      icon=":material/download:")
    b.download_button("Hämta CSV", lambda: r.som_csv(svar), f"{fil}.csv", "text/csv", key=f"{nyckel}_csv", width="stretch",
                      icon=":material/download:")


def _diagram(g, svar):
    k = svar["kolumner"]
    if g["etikett"] not in k or g["varde"] not in k:
        return
    i, j = k.index(g["etikett"]), k.index(g["varde"])
    rader = [(x[i] if x[i] is not None else "Saknas", x[j]) for x in svar["rader"] if isinstance(x[j], (int, float))]
    if 1 < len(rader) <= (20 if g["typ"] == "staplar" else 60) and len({x[0] for x in rader}) == len(rader):
        st.altair_chart(diagram.rapport(rader, g["typ"], g["etikett"], g["varde"]), width="stretch")


def _spara(anv, d, sparad, namn, nyckel):
    egen = bool(sparad and sparad["egen"])
    with st.expander("Spara rapporten", icon=":material/save:"):
        nytt = st.text_input("Namn", namn if egen else f"{namn}, egen" if namn else "", key=f"{nyckel}_namn")
        delad = st.toggle("Dela med byrån", bool(egen and sparad["delad"]), key=f"{nyckel}_delad",
                          help="Kollegor ser bara sina egna kunder i rapporten, men de ser namnet och värdena i filtren.")
        a, b, c = st.columns(3)
        if not egen:
            a, b = b, a
        with ui.fangar_fel():
            if egen and a.button("Spara ändringar", type="primary", key=f"{nyckel}_andra", width="stretch"):
                st.session_state["rapport_ny"] = f"id{r.spara(anv, nytt, d, delad, sparad['id'])}"
                ui.klart("Rapporten är sparad")
            if b.button("Spara som ny", type="secondary" if egen else "primary", key=f"{nyckel}_ny", width="stretch"):
                st.session_state["rapport_ny"] = f"id{r.spara(anv, nytt, d, delad)}"
                ui.klart("Rapporten är sparad")
            if sparad and (egen or anv["roll"] == "admin") and c.button("Ta bort", key=f"{nyckel}_bort", width="stretch"):
                r.ta_bort(anv, sparad["id"])
                ui.klart("Rapporten är borttagen")


# --- Fråga med egna ord ----------------------------------------------------------------------------
def _fraga(anv):
    nu = st.session_state.get("rapport_ai")
    with st.form("rapportfraga", border=False):
        text = st.text_input("Vad vill du veta?", key="rapport_text",
                             placeholder="Hur stort är kapitalet per bolag för kunder över 60 år?")
        a, b = st.columns([1, 3], vertical_alignment="center")
        skicka = a.form_submit_button("Skapa rapport", type="primary", width="stretch")
        bygg_vidare = b.checkbox("Ändra rapporten nedan i stället för att börja om") if nu and "skickad_fraga" in nu else False
    st.caption("Frågan skickas till Claude, men inga uppgifter ur registret. Kända namn och nummer byts ut först. "
               "Felstavade namn kan slinka igenom, så skriv inget känsligt i frågan.")
    if skicka:
        with ui.fangar_fel(), st.spinner("Skapar rapporten"):
            nu, _ = text2sql.fraga(anv, text, nu if bygg_vidare else None)
            st.session_state["rapport_ai"] = nu
            st.session_state["rapport_ai_nr"] = st.session_state.get("rapport_ai_nr", 0) + 1
            st.rerun()
    if not nu:
        return
    nyckel = f"ai{st.session_state.get('rapport_ai_nr', 0)}"
    st.subheader(nu["titel"])
    st.write(nu["forklaring"])
    try:
        _resultat(anv, nu, r.kor_definition(anv, nu), nu["titel"], nyckel)
    except Fel as e:
        st.error(str(e), icon=":material/error:")
    _spara(anv, nu, None, nu["titel"], nyckel)
    with st.expander("Så räknades rapporten", icon=":material/code:"):
        sql = st.text_area("SQL", nu["sql"], height=260, key=f"{nyckel}_sql")
        if st.button("Kör ändrad SQL", key=f"{nyckel}_kor"):
            # En ändrad fråga kan innehålla namn och skickas därför inte vidare till Claude.
            with ui.fangar_fel():
                ny = {k: v for k, v in nu.items() if k != "skickad_fraga"} | {"sql": sql.strip().rstrip(";")}
                r.kor_definition(anv, ny)
                st.session_state["rapport_ai"] = ny
                st.rerun()
        st.write("Det här skickades till Claude, tillsammans med beskrivningen av tabellerna:")
        st.code(nu.get("skickat", ""), language=None, wrap_lines=True)
