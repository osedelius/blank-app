import io
import sqlite3
from datetime import date

import pytest
from pypdf import PdfReader

from formedla import db, demo as d, regler as r, tjanst as t
from formedla.pdf import radgivning_pdf
from formedla.regler import Fel


def test_personnummer():
    p = d.pnr("19810412")
    assert r.personnummer(p) == p == r.personnummer(p[2:])
    assert r.personnummer(d.pnr("19810412")[2:].replace("-", "+"), date(2090, 1, 1)).startswith("1981")
    fel = p[:-1] + str((int(p[-1]) + 1) % 10)
    for x in (fel, "19811399-1234", "abc", ""):
        with pytest.raises(Fel):
            r.personnummer(x)


def test_orgnummer():
    assert r.orgnummer(d.org(101).replace("-", "")) == d.org(101)
    assert r.orgnummer("16" + d.org(101)) == d.org(101)
    with pytest.raises(Fel):
        r.orgnummer("559999-1010")


@pytest.mark.parametrize("text,ore", [("1 234,50", 123450), ("1.234,50", 123450), ("1,234.50", 123450),
                                      ("-12.5", -1250), ("300\u00a0kr", 30000), ("\u22125", -500), ("7,00-", -700)])
def test_belopp(text, ore):
    assert r.till_ore(text) == ore


@pytest.mark.parametrize("text", ["1.234", "1,234", "", "abc", "NaN", "Infinity"])
def test_belopp_gissar_inte(text):
    with pytest.raises(Fel):
        r.till_ore(text)


def test_forvantad_provision_foljer_periodens_villkor():
    p = [{"fran": "2024-01-15", "till": "2025-01-15", "premie": 120000, "provision_bps": 1000, "per_ar": 4},
         {"fran": "2025-01-15", "till": None, "premie": 240000, "provision_bps": 1000, "per_ar": 4,
          "kapital": 1200000, "kapital_bps": 100}]
    f = lambda m, slut=None: r.forvantad_provision(p, slut, m)
    assert (f("2023-12"), f("2024-01"), f("2024-02"), f("2024-04")) == (0, 3000, 0, 3000)
    assert f("2025-01") == 6000 + 3000
    assert f("2025-04", "2025-04-01") == 0


def test_behorighet(demo):
    admin, elias = demo
    andras = next(k for k in t.kunder(admin) if k["ansvarig_id"] == admin["id"])["id"]
    assert andras not in {k["id"] for k in t.kunder(elias)}
    for f in (t.kund, t.historik, t.forsakringar, t.registerutdrag, t.ny_radgivning, t.dokument):
        with pytest.raises(Fel):
            f(elias, andras)
    andras_f = t.forsakringar(admin, andras)[0]["id"]
    with pytest.raises(Fel):
        t.avsluta(elias, andras_f, t.idag(), "x")
    for f in (t.avrakningar, t.kontrollera_kedja):
        with pytest.raises(Fel):
            f(elias)
    assert all(x["kund_id"] for x in t.stam_av(elias, "2000-01", "2099-12")["rader"])


def test_konto_lases_efter_fem_forsok(demo):
    for _ in range(5):
        with pytest.raises(Fel):
            t.logga_in(d.ADMIN, "fel")
    with pytest.raises(Fel):
        t.logga_in(d.ADMIN, d.LOSEN)


def test_last_radgivning(demo):
    admin, elias = demo
    last = next(x for x in t.radgivningar(elias) if x["status"] == "last")
    rg = t.radgivning(elias, last["id"])
    with pytest.raises(Fel):
        t.spara_radgivning(elias, last["id"], {}, rg["version"])
    for sql in ("UPDATE radgivning SET data = '{}' WHERE id = ?", "DELETE FROM radgivning WHERE id = ?"):
        with pytest.raises(sqlite3.IntegrityError), db.tx() as con:
            con.execute(sql, (last["id"],))
    # Kundens uppgifter i dokumentet påverkas inte av senare ändringar
    k = t.kund(elias, rg["kund_id"])
    t.spara_kund(elias, k["id"], **{n: k[n] for n in ("epost", "telefon", "adress", "foretradare", "profil")},
                 namn="Nytt Namn")
    text = "\n".join(s.extract_text() for s in PdfReader(io.BytesIO(radgivning_pdf(rg))).pages)
    assert "Johan Provberg" in text and "Nytt Namn" not in text and "DEMO" in text
    assert t.kontrollera_kedja(admin) == (1, [])
    with db.tx() as con:  # den som går runt skyddet syns i kedjan
        con.execute("DROP TRIGGER radgivning_last_andra")
        con.execute("UPDATE radgivning SET ogonblick = replace(ogonblick, 'Medel', 'Hög') WHERE id = ?", (last["id"],))
    assert t.kontrollera_kedja(admin) == (1, [last["id"]])


def test_ofullstandig_kan_inte_lasas(demo):
    _, elias = demo
    u = next(x for x in t.radgivningar(elias) if x["status"] == "utkast")
    with pytest.raises(Fel, match="Minst ett råd"):
        t.las_radgivning(elias, u["id"])


def test_samtidig_redigering_skriver_inte_over(demo):
    _, elias = demo
    u = next(x for x in t.radgivningar(elias) if x["status"] == "utkast")
    rg = t.radgivning(elias, u["id"])
    t.spara_radgivning(elias, u["id"], rg["data"], rg["version"])
    with pytest.raises(Fel, match="Någon annan"):
        t.spara_radgivning(elias, u["id"], rg["data"], rg["version"])


def test_avstamning(demo):
    admin, _ = demo
    man = r.manader(t.om_dagar(-92), t.idag())[-4:-1]
    st = {x["nummer"]: x for x in t.stam_av(admin, man[0], man[-1])["rader"]}
    assert st["NL-204 377"]["status"] == "Saknas" and st["NL-204 377"]["vantat"] == 3 * 3900
    assert st["TP-771300"]["status"] == "För lågt"
    assert st["TP-999105"]["status"] == "Okänd försäkring"
    assert st["TP-550921"]["status"] == "Stämmer"
    # Månader utan inläst fil är inte "saknad provision", utan en saknad fil
    tom = t.stam_av(admin, "2020-01", t.idag()[:7])
    assert tom["saknade_filer"]


def test_provisionsimport_allt_eller_inget(demo):
    admin, _ = demo
    b = t.bolag()[0]["id"]
    n = len(t.avrakningar(admin))
    with pytest.raises(Fel, match="Rad 3"):
        t.importera_provision(admin, b, "2026-01", "x.csv", b"Nr;Belopp\nA1;10,00\nA2;abc", "Nr", "Belopp")
    assert len(t.avrakningar(admin)) == n
    fil = "Nr;Belopp\nÅ1;1 000,00".encode("cp1252")
    assert t.importera_provision(admin, b, "2026-01", "x.csv", fil, "Nr", "Belopp") == 1
    with pytest.raises(Fel, match="redan inläst"):
        t.importera_provision(admin, b, "2026-01", "y.csv", fil, "Nr", "Belopp")


def test_fornyelse_behaller_historik(demo):
    _, elias = demo
    f = next(x for x in t.forsakringar(elias) if x["gren"] == "Villa")
    t.fornya(elias, f["id"], f["till"], r.ett_ar_till(f["till"]), 900000, 1000, 1)
    ny = next(x for x in t.forsakringar(elias) if x["id"] == f["id"])
    assert ny["fran"] == f["till"] and ny["premie"] == 900000
    with db.las() as con:
        assert len(db.rader(con, "SELECT * FROM period WHERE forsakring_id = ?", f["id"])) == 2


def test_intressekonflikt(demo):
    _, elias = demo
    u = t.upphandlingar(elias)[0]
    dyr = max(t.offerter(elias, u["id"]), key=lambda o: o["premie"])
    with pytest.raises(Fel, match="intressekonflikt"):
        t.valj_offert(elias, u["id"], dyr["id"], "Bäst")
    t.valj_offert(elias, u["id"], dyr["id"], "Kunden har dokumenterat dålig erfarenhet av det andra bolagets skadereglering.")
    assert t.upphandlingar(elias)[0]["avgjord"]


def test_import_av_bestand(demo):
    admin, _ = demo
    rubr = ";".join(t.BESTAND)
    ok = f"privat;Nils Öberg;{d.pnr('19700101')};;;Nytt Bolag;N-1;Hem;2026-01-01;2027-01-01;1 200,00;10;1"
    fel = f"privat;Fel Person;19700101-0000;;;Nytt Bolag;N-2;Hem;2026-01-01;;100,00;10;1"
    fore = len(t.kunder(admin))
    assert t.importera_bestand(admin, f"{rubr}\n{ok}".encode())["kunder"] == 1
    assert t.importera_bestand(admin, f"{rubr}\n{ok}\n{fel}".encode(), True)["fel"]
    assert len(t.kunder(admin)) == fore
    t.importera_bestand(admin, f"{rubr}\n{ok}".encode(), True)
    assert len(t.kunder(admin)) == fore + 1 and t.kunder(admin, "öberg")


def test_att_gora_och_klagomal(demo):
    _, elias = demo
    typer = {x["typ"] for x in t.att_gora(elias)}
    assert {"Klagomål", "Förnyelse", "Fullmakt", "Rådgivning", "Uppgift"} <= typer
    k = t.klagomal(elias)[0]
    assert k["frist"] == t.om_dagar(3)
    t.skjut_upp_klagomal(elias, k["id"], t.om_dagar(20), "Väntar på bolaget")
    assert t.klagomal(elias)[0]["frist"] == t.om_dagar(20)
    t.besvara_klagomal(elias, k["id"], "Svar")
    assert "Klagomål" not in {x["typ"] for x in t.att_gora(elias)}
