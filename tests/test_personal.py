import io
import json
from datetime import date, datetime, timedelta

import openpyxl
import pytest

from formedla import avstamning as av, demo as d, personal as p, tjanst as t, veckojobb
from formedla.regler import Fel

A, B, C = d.pnr("19750820"), d.pnr("19830314"), d.pnr("19900702")


def _excel(rader):
    bok = openpyxl.Workbook()
    for r in rader:
        bok.active.append(r)
    ut = io.BytesIO()
    bok.save(ut)
    return ut.getvalue()


def _kid(anv, sok="Påhittade"):
    return t.kunder(anv, sok)[0]["id"]


def _csv(*rader):
    return ("Personnummer;Namn;Månadslön\n" + "\n".join(rader)).encode()


KOL = {"idnr": "Personnummer", "namn": "Namn", "lon": "Månadslön"}


def test_excel_med_rubrik_langre_ned_och_talformat():
    fil = _excel([["Personalrapport december"], [], ["Pers.nr", "First name", "Last name", "Hire date", "Årslön", "FTE", "Sjukfrånvaro"],
                  [int(A.replace("-", "")), "Vera", "Provlind", datetime(2015, 1, 1), 624000.0, 0.8, "ja"]])
    rubriker, rader = p.las_fil("a.xlsx", fil)
    kol = p.gissa(rubriker)
    assert (kol["idnr"], kol["fornamn"], kol["lon"], kol["namn"]) == ("Pers.nr", "First name", "Årslön", None)
    r = p.tolka(rader, kol, p.lon_per_ar(kol["lon"]))
    assert not r["fel"]
    x = r["personer"][0]
    assert (x["idnr"], x["namn"], x["fran"], x["lon"], x["grad"]) == (A, "Vera Provlind", "2015-01-01", 5200000, 80)
    assert "ja" not in x.values()


def test_avvisar_trasiga_filer():
    for namn, fil in [("a.xlsx", b"inte excel"), ("a.csv", b"a;b\n1;2"), ("a.csv", b"Personnummer;Namn\n")]:
        with pytest.raises(Fel):
            p.las_fil(namn, fil)


def test_fel_pa_rad_avslutar_ingen(demo):
    _, elias = demo
    kid = _kid(elias)
    fore = {x["idnr"] for x in av.anstallda(elias, kid)}
    # Ett oläsligt personnummer: de som saknas kan vara just den raden
    ut = av.las_in_rapport(elias, kid, "a.csv", _csv(f"{A};Vera;52000", "19830314-0000;Nils;1"), KOL, t.idag(), skarpt=True)
    assert len(ut["fel"]) == 1 and {x["typ"] for x in ut["rader"]} == {"Ändrad", "Oklar"}
    assert {x["idnr"] for x in av.anstallda(elias, kid)} == fore
    # Läsligt personnummer men trasig lön: personen avslutas inte
    ut = av.las_in_rapport(elias, kid, "b.csv", _csv(f"{A};Vera;52000", f"{B};Nils;abc"), KOL, t.idag())
    assert B not in {x["idnr"] for x in ut["rader"]}


def test_dubblett_i_filen_lases_inte_in():
    _, rader = p.las_fil("a.csv", _csv(f"{A};Vera;1000", f"{A};Vera;2000", f"{B};Nils;1"))
    r = p.tolka(rader, KOL)
    assert [x["idnr"] for x in r["personer"]] == [B] and "rad 2" in r["fel"][0] and A in r["trasiga"]


def test_livscykel_och_skydd_mot_halv_fil(demo):
    _, elias = demo
    kid = _kid(elias)
    with pytest.raises(Fel, match="Bekräfta"):
        av.las_in_rapport(elias, kid, "a.csv", _csv(f"{A};Vera Provlind;52000"), KOL, t.idag(), skarpt=True)
    # En lista över bara några anställda avslutar ingen
    n = len(av.anstallda(elias, kid))
    av.las_in_rapport(elias, kid, "a.csv", _csv(f"{A};Vera Provlind;52000"), KOL, t.idag(), False, skarpt=True)
    assert len(av.anstallda(elias, kid)) == n
    with pytest.raises(Fel, match="redan inläst"):
        av.las_in_rapport(elias, kid, "a.csv", _csv(f"{A};Vera Provlind;52000"), KOL, t.idag(), False)
    with pytest.raises(Fel, match="nyare"):
        av.las_in_rapport(elias, kid, "x.csv", _csv(f"{A};Vera;1"), KOL, t.om_dagar(-60))
    # Olle har slutat men kommer tillbaka
    olle = d.pnr("19690505")
    ut = av.las_in_rapport(elias, kid, "c.csv", _csv(f"{olle};Olle Fiktivberg;46000"), KOL, t.idag(), False, skarpt=True)
    assert ut["rader"][0]["typ"] == "Återanställd"
    assert "Slutat, men premien betalas" not in {a["typ"] for a in av.avvikelser(elias, kid)}


def test_premieregel():
    regel = {"under": 4.5, "over": 30, "fran_alder": 0, "till_alder": 0}
    dag = date(2026, 12, 1)  # 7,5 inkomstbasbelopp per månad är 52 125 kr
    assert p.vantad_premie({"premie": None, "lon": 5212500}, regel, dag) == 234562
    assert p.vantad_premie({"premie": None, "lon": 6212500}, regel, dag) == 234562 + 300000
    assert p.vantad_premie({"premie": 100, "lon": 6212500}, regel, dag) == 100
    assert p.vantad_premie({"premie": None, "lon": 1}, p.TOM_REGEL, dag) is None


def test_demons_avvikelser_foljs_upp(demo):
    _, elias = demo
    kid = _kid(elias)
    a = {(x["typ"], x["namn"]): x for x in av.avvikelser(elias, kid)}
    assert set(a) == {("Finns inte i personalrapporten", "Tuva Modellgren"), ("Premien avviker", "Johan Provberg"),
                      ("Premien avviker", "Nils Exempelsson"), ("Saknar försäkring", "Ines Påhittsson"),
                      ("Slutat, men premien betalas", "Olle Fiktivberg")}
    nils = a[("Premien avviker", "Nils Exempelsson")]
    with pytest.raises(Fel, match="varför"):
        av.spara_avvikelse(elias, nils["id"], "Godkänd", " ")
    av.spara_avvikelse(elias, nils["id"], "Godkänd", "Ändringen är på väg")
    assert av.stam_av(elias, kid) == 4  # godkännandet står kvar
    # Ny lön ger ett nytt läge, och då öppnas den igen
    av.las_in_rapport(elias, kid, "a.csv", _csv(f"{B};Nils Exempelsson;60000"), KOL, t.idag(), False, skarpt=True)
    assert next(x for x in av.avvikelser(elias, kid) if x["idnr"] == B)["status"] == "Öppen"
    # Rätt lön löser den
    av.las_in_rapport(elias, kid, "b.csv", _csv(f"{B};Nils Exempelsson;42000"), KOL, t.idag(), False, skarpt=True)
    assert [x["idnr"] for x in av.avvikelser(elias, kid, losta=True)] == [B]


def test_veckans_korning_en_gang(demo, monkeypatch, capsys):
    _, elias = demo
    assert av.veckans(elias) == 0
    om_en_vecka = date.today() + timedelta(days=7)
    monkeypatch.setattr(av, "vecka", lambda dag=None: "{}-V{:02d}".format(*om_en_vecka.isocalendar()[:2]))
    assert av.veckans(elias) == 1 and av.veckans(elias) == 0
    assert len(av.avstamningar(elias, _kid(elias))) == 2
    assert veckojobb.kor(True) == 0
    ut = capsys.readouterr().out
    assert "6 av 6 försäkringar inlästa" in ut and "Provberg" not in ut and "1966" not in ut


def test_vecka_vid_arsskifte():
    assert av.vecka(date(2027, 1, 1)) == "2026-V53" and av.vecka(date(2027, 1, 4)) == "2027-V01"


def test_behorighet(demo):
    admin, elias = demo
    kid = _kid(admin, "Fiktiva")
    for f in (lambda: av.anstallda(elias, kid), lambda: av.stam_av(elias, kid), lambda: av.avvikelser(elias, kid),
              lambda: av.las_in_rapport(elias, kid, "a.csv", _csv(f"{A};Vera;1"), KOL, t.idag(), skarpt=True),
              lambda: av.hamta(elias, kid)):
        with pytest.raises(Fel, match="behörighet"):
            f()
    assert kid not in {k["id"] for k in av.foretag(elias)}
    with pytest.raises(Fel, match="företagskunder"):
        av.stam_av(elias, _kid(elias, "Johan"))


def test_forsakring_hos_annan_formedlares_kund_ger_inget_falsklarm(demo):
    admin, elias = demo
    j = t.kund(elias, _kid(elias, "Johan"))
    t.spara_kund(admin, j["id"], ansvarig_id=admin["id"], **{
        n: j[n] for n in ("namn", "epost", "telefon", "adress", "foretradare", "profil")})
    av.stam_av(elias, _kid(elias))
    assert ("Saknar försäkring", j["idnr"]) not in {(x["typ"], x["idnr"]) for x in av.avvikelser(elias, _kid(elias))}


def test_registerutdrag_och_export(demo):
    _, elias = demo
    u = json.loads(t.registerutdrag(elias, _kid(elias, "Johan")))
    assert u["anstalld"][0]["arbetsgivare"] == "Påhittade Konsulterna AB"
    x = av.som_csv([{"typ": "T", "idnr": A, "namn": "=1+1", "text": "x", "forst": "", "status": "", "kommentar": ""}])
    assert b"'=1+1" in x


def test_mallen_gar_att_lasa_in_igen():
    bok = openpyxl.load_workbook(io.BytesIO(p.mall()))
    bok.active["A2"], bok.active["B2"], bok.active["C2"], bok.active["H2"] = A, "Vera", "Provlind", 52000
    ut = io.BytesIO()
    bok.save(ut)
    rubriker, rader = p.las_fil("mall.xlsx", ut.getvalue())
    kol = p.gissa(rubriker)
    assert all(kol[f] for f in p.FALT if f != "namn")
    assert p.tolka(rader, kol)["personer"][0]["lon"] == 5200000
