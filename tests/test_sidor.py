"""Öppnar varje sida som användaren ser den, för båda rollerna."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from formedla import demo as d, tjanst as t

SIDOR = ["idag", "kunder", "radgivning", "prognos", "offerter", "administration", "personal", "provision", "byran"]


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
