from datetime import date

import pytest

from formedla import demo as d, mislife, prognos as p, tjanst as t

FODD, DAG = date(1966, 9, 23), date(2026, 12, 29)


def _fors(moment, premie=""):
    x = (f'<mislife xmlns="{mislife.NS}" version="mislife20" implementation="1.2.5"><filinformation>'
         f'<skapadTidpunkt>2026-01-01T00:00:00</skapadTidpunkt></filinformation><forsakring><parter/><administration/>'
         f'{premie}{moment}</forsakring></mislife>')
    f = mislife.las_bestand(x.encode())["forsakringar"][0]
    return [{"id": 1, "bolag": "B", "nummer": "1", "detaljer": {"uppdaterad": "2026-12-01", "moment": f["moment"],
             "premiestatus": f["premiestatus"], "arspremie": f["arspremie"], "varningar": f["varningar"]}}]


def _moment(handelse, inre, fore="", status="Aktiv"):
    return (f"<moment><id>1</id><status>{status}</status>{fore}<typAvForsakringshandelse>{handelse}"
            f"</typAvForsakringshandelse>{inre}</moment>")


def _forman(period, start="<zTidpunkt>2031-09-23</zTidpunkt>", termin="3"):
    return (f"<forman><utbetalningstyp>Löpande</utbetalningstyp><utbetalningstermin>{termin}</utbetalningstermin>"
            f"<utbetalningstidpunkt>{start}</utbetalningstidpunkt>{period}</forman>")


def _period(tidstyp, tid, belopp, forskjuten=""):
    return (f"<utbetalningsperiod><utbetalningstidstyp>{tidstyp}</utbetalningstidstyp>"
            + (f"<utbetalningstid>{tid}</utbetalningstid>" if tid else "")
            + "<enhetForUtbetalningstid>Månader</enhetForUtbetalningstid>"
            + (f"<periodstartRelativtZ>{forskjuten}</periodstartRelativtZ>" if forskjuten else "")
            + "".join(f"<belopp><formanstyp>{n}</formanstyp><belopp>{b}</belopp></belopp>" for n, b in belopp)
            + "</utbetalningsperiod>")


def _belopp(inre, termin="1", typ="Löpande", villkor=""):
    return (f"<forsakringsbelopp><utbetalningstyp>{typ}</utbetalningstyp><utbetalningstermin>{termin}"
            f"</utbetalningstermin>{villkor}{inre}</forsakringsbelopp>")


def _tid(typ, tid=None, karens=None, belopp="<belopp>1000</belopp>"):
    return (f"<utbetalningstid><utbetalningstidstyp>{typ}</utbetalningstidstyp>"
            + (f"<enhetForUtbetalningstid>Månader</enhetForUtbetalningstid><utbetalningstid>{tid}</utbetalningstid>"
               if tid else "") + (f"<karenstid>{karens}</karenstid>" if karens else "")
            + f"<belopp>{belopp}</belopp></utbetalningstid>")


UNDER65 = ("<alderOchTidpunktsvillkor><typAvAldersvillkor>Under ålder</typAvAldersvillkor><alder>780</alder>"
           "</alderOchTidpunktsvillkor>")


def test_pension_raknar_om_termin_och_tid_fran_start():
    # 3 000 kr per kvartal är 1 000 kr per månad. Perioden börjar efter 5 år men slutar 10 år efter pensionens start.
    f = _fors(_moment("LIVSFALL", _forman(_period("Temporär", 120, [("Hittills intjänat", 3000)], 60))))
    r = p.pension(f, FODD, p.FORTSATT, DAG)
    assert [(x["fran"], x["till"], x["manad"], x["underlag"]) for x in r["lopande"]] == [
        (date(2036, 9, 23), date(2041, 9, 23), 100000, "Hittills intjänat")]
    assert p.summa(r["lopande"], date(2041, 9, 22)) == 100000 and p.summa(r["lopande"], date(2041, 9, 23)) == 0


def test_pension_anvander_aldrig_hogre_underlag_an_valt():
    f = _fors(_moment("LIVSFALL", _forman(_period("Livsvarig", None, [("Fortsatt premieinbetalning", 3000)]))))
    r = p.pension(f, FODD, p.UTAN, DAG)
    assert not r["lopande"] and "inget belopp" in r["noter"][0]


@pytest.mark.parametrize("moment", [
    _moment("LIVSFALL", _forman(_period("Enligt regelverk", None, [("Hittills intjänat", 9)]))),
    _moment("LIVSFALL", _forman(_period("Livsvarig", None, [("Hittills intjänat", 9)]), start="")),
    _moment("LIVSFALL", _forman(_period("Livsvarig", None, [("Hittills intjänat", 9)]), termin="x"))])
def test_oklar_pension_raknas_inte_utan_visas(moment):
    r = p.pension(_fors(moment), FODD, p.FORTSATT, DAG)
    assert not r["lopande"] and r["noter"]


def test_simulering():
    s = p.simulera(12000000, 0, date(2026, 1, 1), date(2031, 1, 1), 10, 0, 0)
    assert (s["kapital"], s["manad"], s["till"]) == (12000000, 100000, date(2041, 1, 1))
    s = p.simulera(0, 1200000, date(2026, 1, 1), date(2027, 1, 1), 5, 0, 0)
    assert s["kapital"] == 1200000
    # 100 000 kr med 5 % i 10 år är 162 889 kr
    assert p.simulera(10000000, 0, date(2026, 1, 1), date(2036, 1, 1), 5, 5, 0)["kapital"] == 16288946
    # Uttag direkt: summan av utbetalningarna är kapitalet när räntan är noll
    assert p.simulera(6000000, 0, DAG, date(2020, 1, 1), 5, 0, 0)["manad"] == 100000


def test_formansbestamd_och_pagaende_simuleras_inte():
    kap = ("<kapital><traditionellForvaltning><retrospektivreserv><retrospektivreserv>5</retrospektivreserv>"
           "</retrospektivreserv></traditionellForvaltning></kapital>")
    assert p.simulerbar(_fors(_moment("LIVSFALL", kap))[0], DAG) is None
    assert "utbetalas" not in (x := p.simulerbar(_fors(_moment("LIVSFALL", kap, status="Under utbetalning"))[0], DAG))
    assert x == "betalas redan ut"
    fb = kap and "<moment><premiebestamdEllerFormansbestamd>Förmånsbestämd</premiebestamdEllerFormansbestamd>" \
        f"<typAvForsakringshandelse>LIVSFALL</typAvForsakringshandelse>{kap}</moment>"
    assert p.simulerbar(_fors(fb)[0], DAG) == "är förmånsbestämd"


def test_sjuk_karens_alder_och_rorlig_karens():
    f = _fors(_moment("SJUKFALL", _belopp(_tid("Ej temporär", karens="90"), villkor=UNDER65)
                      + _belopp(_tid("Till R-karens", karens="30")) + _belopp(_tid("Ej temporär", karens="R"))))
    r = p.sjuk(f, FODD, DAG, 6)
    assert [(x["fran"], x["till"]) for x in r["lopande"]] == [
        (date(2027, 3, 29), date(2031, 9, 23)), (date(2027, 1, 28), date(2027, 6, 29)), (date(2027, 6, 29), None)]
    assert r["rorlig"]
    # Den som har fyllt 65 har inget skydd
    assert not p.sjuk(_fors(_moment("SJUKFALL", _belopp(_tid("Ej temporär", karens="90"), villkor=UNDER65))),
                      date(1960, 1, 1), DAG)["lopande"]


def test_efterlevande_basbelopp_och_tid():
    bas = "<beloppAngivetIBasbelopp>6</beloppAngivetIBasbelopp><typAvBasbelopp>Prisbasbelopp</typAvBasbelopp>"
    f = _fors(_moment("DÖDSFALL", _belopp(_tid("Engång", belopp=bas), typ="Engång", villkor=UNDER65)
                      + _belopp(_tid("Temporär", 60), villkor=UNDER65)))
    r = p.efterlevande(f, FODD, DAG)
    assert r["engang"][0]["belopp"] == 6 * 59200 * 100
    # Åldersgränsen gäller dödsfallet. Utbetalningen fortsätter fem år.
    assert r["lopande"][0]["till"] == date(2031, 12, 29)
    assert p.efterlevande(f, FODD, date(2027, 1, 1))["engang"][0]["belopp"] == 6 * 59600 * 100
    assert not p.efterlevande(f, date(1961, 1, 1), DAG)["engang"]


def test_aterbetalningsskydd_raknas_en_gang():
    kap = ("<kapital><individuellForvaltning><totaltInnehav><totaltAktuelltInnehav>1000</totaltAktuelltInnehav>"
           "</totaltInnehav></individuellForvaltning></kapital>")
    skydd = ("<aterbetalningsskydd><aterbetalningsskyddForMomentid>1</aterbetalningsskyddForMomentid>"
             "<delAvForsakringskapitalIProcent>{}</delAvForsakringskapitalIProcent></aterbetalningsskydd>")
    dod = "<moment><id>2</id><typAvForsakringshandelse>DÖDSFALL</typAvForsakringshandelse>{}</moment>"
    r = p.efterlevande(_fors(_moment("LIVSFALL", kap) + dod.format(skydd.format(50)) + dod.format(skydd.format(50))),
                       FODD, DAG)
    assert [x["belopp"] for x in r["skydd"]] == [50000] and not r["utan"]
    r = p.efterlevande(_fors(_moment("LIVSFALL", kap)), FODD, DAG)
    assert not r["skydd"] and r["utan"][0]["belopp"] == 100000


def test_annan_forsakrad_och_avslutade_moment_raknas_inte():
    inre = _belopp(_tid("Engång"), typ="Engång")
    annan = "<parter><forsakradPaMoment><momentTackerHuvudforsakrad>false</momentTackerHuvudforsakrad></forsakradPaMoment></parter>"
    for m in (_moment("DÖDSFALL", annan + inre), _moment("DÖDSFALL", inre, status="Slutbetald"),
              _moment("DÖDSFALL", inre, "<slutdatum>2026-01-01</slutdatum>")):
        assert not p.efterlevande(_fors(m), FODD, DAG)["engang"]
    assert p.efterlevande(_fors(_moment("DÖDSFALL", inre)), FODD, DAG)["engang"]


def test_kapital_visar_rest_och_hoppar_over_annan_valuta():
    def innehav(varde, mer=""):
        return f"<innehav><namn>F</namn><varde>{varde}</varde>{mer}</innehav>"
    f = _fors(_moment("LIVSFALL", "<kapital><individuellForvaltning><totaltInnehav><totaltAktuelltInnehav>100"
                      "</totaltAktuelltInnehav></totaltInnehav>" + innehav(60, "<forvaltningsavgiftIProcent>0.5"
                      "</forvaltningsavgiftIProcent><anskaffningsvarde>70</anskaffningsvarde>")
                      + innehav(30, "<valuta>EUR</valuta>") + "</individuellForvaltning></kapital>"))
    r = p.kapital(f)
    assert r["total"] == 10000 and [x["varde"] for x in r["rader"]] == [6000, 4000]
    assert r["rader"][0]["utveckling"] == -1000 and (r["avgift"], r["avgift_tackning"]) == (0.5, 60)
    assert "valuta" in f[0]["detaljer"]["varningar"][0]


def test_datum():
    assert p.plus(date(2026, 1, 31), p.manader(1)) == date(2026, 2, 28)
    assert p.fodd("19810472-2380") == date(1981, 4, 12) and p.fodd("") is None
    assert p.alder(date(2000, 2, 29), date(2026, 2, 28)) == 26 * 12 - 1


def test_underlag_per_person_och_behorighet(demo):
    admin, elias = demo
    kid = t.kunder(elias, "Påhittade")[0]["id"]
    u = t.prognosunderlag(elias, kid, d.pnr("19750820"))
    assert u["personer"][d.pnr("19750820")] == "Vera Provlind" and u["profil"]["inkomst"] == 624000
    assert [f["nummer"] for f in u["forsakringar"]] == ["NL-311201"]
    johan = t.prognosunderlag(elias, t.kunder(elias, "Johan")[0]["id"])
    assert len(johan["forsakringar"]) == 3 and all(p.har_underlag(f) for f in johan["forsakringar"])
    with pytest.raises(t.Fel):
        t.prognosunderlag(elias, t.kunder(admin, "Fiktiva")[0]["id"])
