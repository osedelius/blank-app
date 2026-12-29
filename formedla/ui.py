"""Gemensamma byggstenar för sidorna."""
from contextlib import contextmanager
from datetime import date

import pandas as pd
import streamlit as st

from . import regler, tjanst as t

BETALNING = {12: "Varje månad", 4: "Varje kvartal", 2: "Varje halvår", 1: "En gång per år"}
SIDOR: dict[str, st.Page] = {}


def oppna_kund(kund_id: int) -> None:
    st.session_state["kund_id"] = kund_id
    st.switch_page(SIDOR["kunder"])


def oppna_prognos(kund_id: int) -> None:
    st.session_state["prognos_kund"] = kund_id
    st.switch_page(SIDOR["prognoser"])


def oppna_personal(kund_id: int) -> None:
    st.session_state["personal_kund"] = kund_id
    st.switch_page(SIDOR["personal"])


def oppna_radgivning(rid: int) -> None:
    st.session_state["rad_id"] = rid
    st.switch_page(SIDOR["radgivning"])


@contextmanager
def fangar_fel():
    """Visar affärsfel för användaren. Övriga fel ska synas i serverloggen."""
    try:
        yield
    except regler.Fel as e:
        st.error(str(e), icon=":material/error:")


def klart(text: str) -> None:
    """Bekräftelse som överlever omladdningen."""
    st.session_state["_klart"] = text
    st.rerun()


def visa_klart() -> None:
    if text := st.session_state.pop("_klart", None):
        st.toast(text, icon=":material/check:")


def tabell(rader: list[dict], kolumner: dict[str, str], pengar=(), key=None, valjbar=False):
    """Visar rader. kolumner: fält -> rubrik. Ger vald rad om valjbar."""
    df = pd.DataFrame([{rubrik: r.get(f) for f, rubrik in kolumner.items()} for r in rader])
    if pengar and rader:  # svensk form i cellen, men kolumnen sorteras som tal
        df = df.style.format({kolumner[f]: lambda v: "" if pd.isna(v) else regler.kr(int(v)) for f in pengar if f in kolumner})
    mer = {"on_select": "rerun", "selection_mode": "single-row", "key": key} if valjbar else {}
    ut = st.dataframe(df, hide_index=True, width="stretch", placeholder="", **mer)
    if valjbar and ut.selection.rows and ut.selection.rows[0] < len(rader):
        return rader[ut.selection.rows[0]]
    return None


def frist(dag: str) -> str:
    n = (date.fromisoformat(dag) - date.today()).days
    if n < 0:
        return f":red[**{-n} {'dag' if n == -1 else 'dagar'} sen**]"
    if n == 0:
        return ":red[**I dag**]"
    text = f"om {n} {'dag' if n == 1 else 'dagar'}"
    return f":orange[**{text}**]" if n <= 7 else text


def kundval(anv, key: str, typ=None):
    alla = {k["id"]: k for k in t.kunder(anv) if typ in (None, k["typ"])}
    return st.selectbox("Kund", alla, format_func=lambda i: f"{alla[i]['namn']} ({alla[i]['idnr']})", key=key,
                        index=None, placeholder="Välj kund")


def bolagsval(key: str, **mer):
    b = {x["id"]: x["namn"] for x in t.bolag()}
    return st.selectbox("Försäkringsbolag", b, format_func=b.get, key=key, index=None, placeholder="Välj bolag", **mer)


def villkorsfalt(key: str, f: dict | None = None, start: date | None = None) -> dict:
    """Period, premie och provision. Används för ny försäkring och förnyelse."""
    f = f or {}
    a, b, c = st.columns(3)
    fran = a.date_input("Gäller från", start or date.today(), key=f"{key}_fran", min_value=date(1950, 1, 1))
    tv = b.selectbox("Löptid", ["Ett år", "Tills vidare"], key=f"{key}_tv",
                     index=0 if f.get("till") else 1)
    per_ar = c.selectbox("Provision betalas", list(BETALNING), format_func=BETALNING.get, key=f"{key}_per",
                         index=list(BETALNING).index(f.get("per_ar", 12)))
    a, b, c, d = st.columns(4)
    premie = a.number_input("Årspremie (kr)", 0.0, value=f.get("premie", 0) / 100, step=100.0, key=f"{key}_pr")
    prov = b.number_input("Provision på premie (%)", 0.0, 100.0, f.get("provision_bps", 0) / 100, 0.1, key=f"{key}_bps")
    kap = c.number_input("Kapital (kr)", 0.0, value=f.get("kapital", 0) / 100, step=1000.0, key=f"{key}_kap")
    kbps = d.number_input("Provision på kapital (%)", 0.0, 100.0, f.get("kapital_bps", 0) / 100, 0.05, key=f"{key}_kb")
    return {"fran": fran.isoformat(), "till": regler.ett_ar_till(fran.isoformat()) if tv == "Ett år" else None,
            "per_ar": per_ar, "premie": round(premie * 100), "provision_bps": round(prov * 100),
            "kapital": round(kap * 100), "kapital_bps": round(kbps * 100)}
