import io
import json
import types

import openpyxl
import pytest

from formedla import db, demo as d, rapport as r, tjanst as t, text2sql as x
from formedla.rapportdata import TABELLER, natbara, omraden
from formedla.regler import Fel


@pytest.mark.parametrize("omrade", TABELLER)
def test_alla_kolumner_gar_att_ta_ut(demo, omrade):
    admin, elias = demo
    for anv in demo:
        if omrade not in omraden(anv):
            with pytest.raises(Fel, match="behörighet"):
                r.kor_definition(anv, r._def(omrade, f"{omrade}.x"))
            continue
        kol = r.valbara(anv, omrade)
        svar = r.kor_definition(anv, r._def(omrade, " ".join(kol)))
        assert len(svar["kolumner"]) == len(kol) == len(set(svar["kolumner"]))
        # Kopplade områden får aldrig göra raderna fler
        assert len(svar["rader"]) == r.kor(anv, f"SELECT COUNT(*) FROM {omrade}")["rader"][0][0]


def test_varje_kolumn_fylls_av_sitt_omrade(demo):
    """Fångar stavfel: fältet i kolumnlistan ska finnas i raderna."""
    from formedla.rapportdata import Kalla
    with db.las() as con:
        q = Kalla(con, demo[0])
        for n, tab in TABELLER.items():
            for rad in tab.hamta(q):
                assert set(rad) <= set(tab.kolumner), n


def test_standardrapporten_stammer_med_registret(demo):
    _, elias = demo
    s = r.kor_definition(elias, r.STANDARD["Försäkringsrapport"])
    fors = t.forsakringar(elias)
    assert {x[3] for x in s["rader"]} == {f["nummer"] for f in fors}
    summa = r.summor(elias, r.STANDARD["Försäkringsrapport"], s)
    assert round(summa["Kapital (kr)"] * 100) == sum(f["kapital"] for f in fors)


def test_formedlare_far_bara_egna_kunder(demo):
    admin, elias = demo
    alla, egna = ({x[0] for x in r.kor(a, "SELECT namn FROM kunder")["rader"]} for a in demo)
    assert egna == {k["namn"] for k in t.kunder(elias)} < alla
    for tab in omraden(elias):
        kol = [k for k in ("kund_id", "forsakring_id") if k in TABELLER[tab].kolumner]
        for k in kol:
            mal = "kunder" if k == "kund_id" else "forsakringar"
            assert r.kor(elias, f"SELECT COUNT(*) FROM {tab} WHERE {k} IS NOT NULL AND {k} NOT IN "
                                f"(SELECT {k} FROM {mal})")["rader"] == [[0]]
    with pytest.raises(Fel):
        r.kor(elias, "SELECT * FROM avrakningar")


@pytest.mark.parametrize("sql", [
    "DELETE FROM kunder", "UPDATE kunder SET namn = 'x'", "DROP TABLE kunder", "INSERT INTO kunder (namn) VALUES ('x')",
    "ATTACH DATABASE 'data/formedla.db' AS x", "PRAGMA query_only = OFF", "SELECT 1; SELECT 2", "", "SELECT * FROM anvandare",
    "CREATE TABLE x (a)", "SELECT losen FROM medarbetare", "SELECT load_extension('x')", "BEGIN", "VACUUM INTO 'x.db'",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n"])
def test_sql_kan_bara_lasa(demo, sql, monkeypatch):
    monkeypatch.setattr(r, "MAX_SEKUNDER", 0.3)
    fore = len(t.kunder(demo[0]))
    with pytest.raises(Fel):
        r.kor(demo[0], sql)
    assert len(t.kunder(demo[0])) == fore


def test_losenord_och_certifikat_finns_inte_i_rapporterna():
    falt = {f for x in TABELLER.values() for f in x.kolumner}
    assert not falt & {"losen", "nyckel", "cert", "innehall", "hash", "ogonblick"}


def test_filter_och_sortering(demo):
    _, elias = demo

    def nummer(*filter_, **mer):
        return [x[0] for x in r.kor_definition(elias, r._def("forsakringar", "forsakringar.nummer", filter_, **mer))["rader"]]

    def f(kol, op, varde=None):
        return {"kolumn": f"forsakringar.{kol}", "op": op, "varde": varde}
    fors = t.forsakringar(elias)
    assert set(nummer(f("kapital", "är minst", 1_000_000))) == {x["nummer"] for x in fors if x["kapital"] >= 10 ** 8}
    assert set(nummer(f("till", "saknas"))) == {x["nummer"] for x in fors if not x["till"]}
    assert set(nummer(f("bolag", "är", ["Tallvik Pension"]))) == {x["nummer"] for x in fors if x["bolag"] == "Tallvik Pension"}
    assert not set(nummer(f("bolag", "är inte", ["Tallvik Pension"]))) & set(nummer(f("bolag", "är", ["Tallvik Pension"])))
    assert set(nummer(f("till", "infaller inom så här många dagar", 30))) == {
        x["nummer"] for x in fors if x["till"] and t.idag() <= x["till"] <= t.om_dagar(30)}
    # Ett filter som inte är ifyllt räknas inte
    assert len(nummer(f("bolag", "är", []))) == len(fors)
    with pytest.raises(Fel):
        nummer(f("kapital", "innehåller", "1"))
    with pytest.raises(Fel):
        r.kor_definition(elias, r._def("forsakringar", "forsakringar.nummer;--"))
    namn = [x[0] for x in r.kor_definition(elias, r._def("kunder", "kunder.namn", sortera="kunder.namn"))["rader"]]
    assert namn[-1].startswith("Åsa")
    s = r.kor_definition(elias, r._def("kunder", "kunder.namn", [
        {"kolumn": "kunder.namn", "op": "innehåller", "varde": "ÅSA"}]))
    assert len(s["rader"]) == 1


def test_summering_raknar_inget_tva_ganger(demo):
    admin, _ = demo
    s = r.kor_definition(admin, r._def("innehav", "innehav.varde forsakringar.arspremie", summera=["forsakringar.bolag"]))
    assert s["kolumner"] == ["Försäkringsbolag", "Antal", "Värde (kr)"]  # premien upprepas per innehav och tas inte med
    s = r.kor_definition(admin, r.STANDARD["Bestånd per bolag"])
    assert round(sum(x[3] for x in s["rader"]) * 100) == sum(f["kapital"] for f in t.forsakringar(admin))


def test_rakneord_mot_provisionsavstamningen(demo):
    admin, _ = demo
    man = r.kor(admin, "SELECT DISTINCT manad FROM provision WHERE fil_inlast = 'Ja' ORDER BY 1")["rader"]
    s = r.kor(admin, "SELECT SUM(vantad), SUM(utbetald) FROM provision WHERE fil_inlast = 'Ja'")["rader"][0]
    facit = t.stam_av(admin, man[0][0], man[-1][0])["rader"]
    assert [round(v * 100) for v in s] == [sum(x["vantat"] for x in facit), sum(x["utbetalt"] for x in facit)]


def test_spara_andra_dela_och_ta_bort(demo):
    admin, elias = demo
    egen = r.STANDARD["Försäkringsrapport"] | {"kolumner": ["kunder.namn", "forsakringar.fondavgift"]}
    i = r.spara(elias, "Min rapport", egen)
    assert r.sparade(elias)[0]["definition"] == egen and not r.sparade(admin)
    with pytest.raises(Fel, match="redan"):
        r.spara(elias, "Min rapport", egen)
    r.spara(elias, "Min rapport", egen | {"kolumner": ["kunder.namn"]}, True, i)
    delad = r.sparade(admin)[0]
    assert not delad["egen"] and delad["definition"]["kolumner"] == ["kunder.namn"]
    # Samma rapport visar läsarens egna kunder
    assert len(r.kor_definition(admin, delad["definition"])["rader"]) > len(r.kor_definition(elias, egen)["rader"])
    with pytest.raises(Fel, match="äger"):
        r.spara(admin, "Min rapport", egen, False, i)
    j = r.spara(admin, "Adminrapport", egen, True)
    with pytest.raises(Fel, match="äger"):
        r.ta_bort(elias, j)
    r.ta_bort(elias, i)
    assert [x["id"] for x in r.sparade(elias)] == [j]


def test_export_gor_inte_text_till_formler():
    svar = {"kolumner": ["Namn", "Belopp (kr)"], "rader": [["=1+1", 1234.5], [None, None]], "avkortad": False}
    b = openpyxl.load_workbook(io.BytesIO(r.som_excel(svar, "A/B: rapport"))).active
    assert (b["A2"].value, b["A2"].data_type, b["B2"].value, b["A3"].value) == ("=1+1", "s", 1234.5, None)
    assert "'=1+1;1234,5" in r.som_csv(svar).decode("utf-8-sig")


# --- Frågor med egna ord -----------------------------------------------------------------------
class Klient:
    """Låtsas vara Claude. Sparar det som skickas."""

    def __init__(self, *svar, stop="end_turn"):
        self.svar, self.stop, self.anrop = list(svar), stop, []
        self.beta = types.SimpleNamespace(messages=self)

    def create(self, **kw):
        self.anrop.append(json.loads(json.dumps(kw, default=str)))
        s = {"kan_besvaras": True, "titel": "T", "forklaring": "F", "sql": "", "diagram": "inget", "diagram_etikett": "",
             "diagram_varde": ""} | self.svar.pop(0)
        return types.SimpleNamespace(stop_reason=self.stop, content=[types.SimpleNamespace(type="text", text=json.dumps(s))])


def test_inga_kunduppgifter_skickas(demo):
    _, elias = demo
    k = Klient({"sql": "SELECT nummer AS Nummer FROM forsakringar WHERE gemener(forsakrad) LIKE '%' || gemener(:namn_1) || '%'",
                "titel": "Försäkringar för :namn_1"})
    svar_d, svar = x.fraga(elias, "Vilka försäkringar har johan provberg, 660923-2381, johan@kund.example? "
                                  "Jämför med Testholms och NL-310550.", klient=k)
    skickat = json.dumps(k.anrop, ensure_ascii=False).casefold()
    for hemligt in ("provberg", "johan", "2381", "testholm", "310550", "kund.example"):
        assert hemligt not in skickat
    assert {"NL-310550", "TP-550921"} <= {x[0] for x in svar["rader"]}
    assert svar_d["titel"].casefold() == "försäkringar för johan provberg"
    assert svar_d["parametrar"]["nummer_2"] == "19660923-2381"
    with db.las() as con:
        assert "Provberg" not in db.rader(con, "SELECT text FROM logg WHERE typ = 'Rapport'")[-1]["text"]


def test_beskrivningen_innehaller_inga_kunduppgifter(demo):
    text = x._REGLER + x.tabellbeskrivning(demo[0])
    for k in t.kunder(demo[0]):
        assert k["namn"] not in text and k["idnr"] not in text
    assert "avrakningar:" in text and "avrakningar:" not in x.tabellbeskrivning(demo[1])


def test_vanliga_ord_byts_inte_ut(demo):
    for f in ("Per bolag, hur stort är kapitalet?", "Vilka kunder i Umeå saknar fullmakt?", "Provision per månad 2026-11"):
        assert x.dolj(demo[0], f) == (f, {})


def test_felaktig_sql_rattas_en_gang(demo):
    k = Klient({"sql": "SELECT finnsinte FROM kunder"}, {"sql": "SELECT COUNT(*) AS Antal FROM kunder;"})
    _, svar = x.fraga(demo[0], "Hur många kunder?", klient=k)
    assert svar["rader"] == [[6]] and "no such column: finnsinte" in k.anrop[1]["messages"][-1]["content"]
    k = Klient({"sql": "DELETE FROM kunder"}, {"sql": "DELETE FROM kunder"})
    with pytest.raises(Fel, match="Formulera om"):
        x.fraga(demo[0], "Ta bort alla kunder", klient=k)


def test_fragan_kan_byggas_vidare(demo):
    k = Klient({"sql": "SELECT :namn_1 AS A"}, {"sql": "SELECT :namn_1 AS A, :namn_2 AS B"})
    forsta, _ = x.fraga(demo[0], "Visa Provberg", klient=k)
    _, svar = x.fraga(demo[0], "Lägg till Testholm", forsta, klient=k)
    assert svar["rader"] == [["Provberg", "Testholm"]]
    assert "SELECT :namn_1 AS A" in k.anrop[1]["messages"][0]["content"]


def test_nej_och_avbrutna_svar(demo):
    with pytest.raises(Fel, match="Väder"):
        x.fraga(demo[0], "Blir det regn?", klient=Klient({"kan_besvaras": False, "forklaring": "Väder finns inte här."}))
    for stop in ("refusal", "max_tokens", "schema_enforcement_failed"):
        with pytest.raises(Fel):
            x.fraga(demo[0], "Hej", klient=Klient({"sql": "SELECT 1"}, stop=stop))


def test_kopplingar_finns():
    for n in TABELLER:
        assert set(natbara(n)) <= set(TABELLER)
