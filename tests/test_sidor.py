"""Öppnar varje sida som användaren ser den, för båda rollerna."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from formedla import demo as d, tjanst as t

SIDOR = ["idag", "kunder", "radgivning", "prognos", "offerter", "administration", "personal", "provision", "rapporter", "byran"]


def _sida(sida: str, anv_id: int):
    import importlib

    import streamlit as st

    from formedla import tjanst, ui
    for n in ("kunder", "radgivning", "prognoser", "personal", "administration"):
        ui.SIDOR.setdefault(n, st.Page(lambda: None, title=n, url_path=n))
    importlib.import_module(f"formedla.sidor.{sida}").visa(tjanst.aktuell(anv_id))


def _oppna(sida, anv, **lage):
    at = AppTest.from_function(_sida, args=(sida, anv["id"]), default_timeout=30)
    for k, v in lage.items():
        at.session_state[k] = v
    at.run()
    assert not at.exception, at.exception[0].message + "\n" + "\n".join(at.exception[0].stack_trace[-6:])
    assert not at.error, at.error[0].value
    return at


@pytest.mark.parametrize("sida", SIDOR)
def test_sidorna_oppnas(demo, sida):
    for anv in demo:
        _oppna(sida, anv)


def test_varje_kund_i_prognoser_personal_och_kundkort(demo):
    admin, elias = demo
    d._las_in(elias, "Nordlinjen Liv", d.org(910), d.testbestand(), d.org(101))
    for k in t.kunder(admin):
        _oppna("prognos", admin, prognos_kund=k["id"])
        _oppna("kunder", admin, kund_id=k["id"])
        if k["typ"] == "foretag":
            _oppna("personal", admin, personal_kund=k["id"])


def test_simulering_i_sidan(demo):
    _, elias = demo
    at = _oppna("prognos", elias, prognos_kund=t.kunder(elias, "Johan")[0]["id"])

    def manad():
        return next(m.value for m in at.metric if m.label.startswith("Per månad vid") and m.delta)
    fore = manad()
    next(x for x in at.number_input if x.label.startswith("Extra")).set_value(5000).run()
    assert not at.exception and manad() != fore


def test_startsidan_laddas(demo):
    at = AppTest.from_file(str(Path(__file__).parent.parent / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception
    next(b for b in at.button if b.label == "Prova som förmedlare").click().run()
    assert not at.exception and at.title[0].value == "Att göra"


def test_rapportbyggaren(demo):
    from formedla import rapport
    _, elias = demo
    for vald in [*rapport.STANDARD, "Ny rapport"]:
        at = _oppna("rapporter", elias, rapport_val=vald)
    at.selectbox[1].set_value("skador").run()
    assert not at.exception and at.dataframe
    at = _oppna("rapporter", elias)
    kol = next(m for m in at.multiselect if m.label == "Kolumner")
    kol.set_value([*kol.value[1:], "forsakringar.fondavgift"]).run()
    assert not at.exception
    df = at.dataframe[0].value
    assert "Kund" not in df.columns and "Genomsnittlig fondavgift (%)" in df.columns
    next(b for b in at.button if b.label == "Spara som ny").click().run()
    assert not at.exception and at.session_state["rapport_val"].startswith("id")
    assert "Genomsnittlig fondavgift (%)" in at.dataframe[0].value.columns
    assert rapport.sparade(elias)[0]["namn"] == "Försäkringsrapport, egen"
    next(b for b in at.button if b.label == "Först").click().run()
    assert not at.exception


def test_fraga_med_egna_ord_i_sidan(demo, monkeypatch):
    from test_rapport import Klient

    from formedla import text2sql
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setattr(text2sql, "_klient", lambda: Klient({
        "sql": 'SELECT bolag AS Bolag, SUM(kapital) AS "Kapital (kr)" FROM forsakringar GROUP BY 1', "diagram": "staplar",
        "diagram_etikett": "Bolag", "diagram_varde": "Kapital (kr)", "titel": "Kapital per bolag"}))
    at = _oppna("rapporter", demo[1])
    next(x for x in at.text_input if x.label == "Vad vill du veta?").set_value("Kapital per bolag?")
    next(b for b in at.button if b.label == "Skapa rapport").click().run()
    assert not at.exception and "Kapital per bolag" in [s.value for s in at.subheader]
