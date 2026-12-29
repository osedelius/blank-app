"""MIS Life 2.0, SSEK 2.0 och S4I:s provisionsfil."""
import ssl
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from lxml import etree

from formedla import demo as d, mislife, provisionsfil, regler as r, ssek, testbolag, tjanst as t, xmlbas
from formedla.regler import Fel


def _cert(mapp, namn, cn):
    nyckel = rsa.generate_private_key(65537, 2048)
    n = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, cn)])
    nu = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(nyckel.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(nu - timedelta(days=1))
         .not_valid_after(nu + timedelta(days=2))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
         .add_extension(x509.BasicConstraints(True, None), True).sign(nyckel, hashes.SHA256()))
    (mapp / f"{namn}.pem").write_bytes(c.public_bytes(serialization.Encoding.PEM))
    (mapp / f"{namn}.key").write_bytes(nyckel.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return nyckel, c


@pytest.fixture(scope="module")
def certmapp(tmp_path_factory):
    m = tmp_path_factory.mktemp("cert")
    return m, _cert(m, "byra", "Demobyran"), _cert(m, "bolag", "Nordlinjen"), _cert(m, "annan", "Nordlinjen")


@pytest.fixture
def cert(certmapp, monkeypatch):
    monkeypatch.setenv("FORMEDLA_CERT", str(certmapp[0]))
    return certmapp[1:]


def _bolag(namn=testbolag.NAMN):
    return next(b for b in t.bolag() if b["namn"] == namn)


def _kund(anv, sok):
    return t.kunder(anv, sok)[0]["id"]


# --- MIS Life ---------------------------------------------------------------
def _svar(idnr):
    q = xmlbas.las(mislife.fraga(d.org(900), d.org(910), idnr))
    return mislife.som_xml(testbolag.bestand(q, d.org(910), d.testbestand()))


def test_fraga_foljer_schemat_och_skiljer_person_fran_foretag():
    x = mislife.fraga(d.org(900), d.org(910), [d.pnr("19810412"), d.org(101)]).decode()
    assert f"<forsakrad>{d.pnr('19810412')}</forsakrad>" in x
    assert f"<forsakringstagare>16{d.org(101)}</forsakringstagare>" in x


def test_testbolagets_svar_foljer_schemat():
    b = mislife.las_bestand(_svar([d.pnr("19810412"), d.org(101), d.pnr("19700101")]))
    assert len(b["forsakringar"]) == 4 and b["utelamnade"][0]["idnr"] == d.pnr("19700101")
    f = b["forsakringar"][0]
    assert (f["arspremie"], f["kapital"], f["gren"]) == (2400000, 43125000, "Privat pension")


def _mis(inre):
    return (f'<mislife xmlns="{mislife.NS}" version="mislife20" implementation="1.2.3"><filinformation>'
            f'<skapadTidpunkt>2026-01-01T00:00:00</skapadTidpunkt></filinformation><forsakring>{inre}'
            '</forsakring></mislife>').encode()


@pytest.mark.parametrize("pf,vantat", [
    ("<status>Premiedragande</status><inbetalningstermin>3</inbetalningstermin><kommandePremie><premiebelopp>1500"
     "</premiebelopp></kommandePremie>", 600000),
    ("<status>Avslutad</status><senastePremie><premiebelopp>1500</premiebelopp></senastePremie>", 0),
    ("<kommandePremie><premiebelopp>1500</premiebelopp></kommandePremie>", None),
    ("<inbetalningstermin>1</inbetalningstermin><senastePremie><premiebelopp>9000</premiebelopp><typAvPremie>"
     "Engångsinbetalning</typAvPremie></senastePremie>", None)])
def test_premie_raknas_om_till_ar_eller_lamnas_oppen(pf, vantat):
    x = _mis(f"<parter/><administration/><premieforfarande>{pf}</premieforfarande>")
    assert mislife.las_bestand(x)["forsakringar"][0]["arspremie"] == vantat


def test_kapital_raknas_inte_dubbelt():
    x = _mis("<parter/><administration/><moment><kapital><individuellForvaltning><totaltInnehav>"
             "<totaltAktuelltInnehav>100</totaltAktuelltInnehav></totaltInnehav><innehav><varde>60</varde></innehav>"
             "<innehav><varde>40</varde></innehav></individuellForvaltning></kapital></moment>")
    assert mislife.las_bestand(x)["forsakringar"][0]["kapital"] == 10000


def test_avvisar_osaker_och_felaktig_xml():
    for x in (b'<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>', b"inte xml", b"<a/>",
              _mis("<okand/>")):
        with pytest.raises(Fel):
            mislife.las_bestand(x)


def test_inlasning(demo):
    admin, elias = demo
    kid = _kund(elias, "Åsa")
    xml, bara = t.hamta_fran_bolag(elias, _bolag()["id"], [kid])
    fore = len(t.forsakringar(elias, kid))
    st = {x["nummer"]: x["status"] for x in t.las_in_mis(elias, xml, bara=bara)["rader"]}
    assert st == {"NL-204118": "Ändrad", "NL-311906": "Ny"}
    assert len(t.forsakringar(elias, kid)) == fore  # granskning ändrar inget
    t.las_in_mis(elias, xml, skarpt=True, bara=bara)
    f = {x["nummer"]: x for x in t.forsakringar(elias, kid)}
    # Arbetsgivaren är en annan förmedlares kund. Försäkringen hamnar hos personen som frågan gällde.
    assert f["NL-311906"]["gren"] == "Tjänstepension"
    ny = f["NL-204 118"]
    assert (ny["kapital"], ny["provision_bps"], ny["kapital_bps"]) == (43125000, 300, 40)
    igen = t.las_in_mis(elias, xml, skarpt=True, bara=bara)
    assert {x["status"] for x in igen["rader"]} == {"Oförändrad"}
    assert t.meddelanden(elias)[0]["resultat"] == "2 försäkringar"


def test_svar_om_nagon_annan_lases_inte_in(demo):
    _, elias = demo
    ut = t.las_in_mis(elias, _svar([d.pnr("19660923")]), skarpt=True, bara={d.pnr("19810412")})
    assert ut["rader"][0]["status"] == "Hoppas över"


def test_andra_formedlares_kunder_rors_inte(demo):
    admin, elias = demo
    fil = _svar([d.org(101)])
    t.spara_kund(admin, _kund(admin, "Exempelbygg"), ansvarig_id=admin["id"], **{
        n: t.kund(admin, _kund(admin, "Exempelbygg"))[n] for n in
        ("namn", "epost", "telefon", "adress", "foretradare", "profil")})
    assert {x["status"] for x in t.las_in_mis(elias, fil, skarpt=True)["rader"]} == {"Okänd kund"}
    # Även när saknade kunder ska läggas upp: felet stannar på raden och inget halvfärdigt sparas
    n = len(t.kunder(admin))
    assert {x["status"] for x in t.las_in_mis(elias, fil, True, True)["rader"]} == {"Hoppas över"}
    assert len(t.kunder(admin)) == n


def test_fraga_kraver_fullmakt(demo):
    _, elias = demo
    kid = _kund(elias, "Exempelbygg")
    with pytest.raises(Fel, match="fullmakt"):
        t.hamta_fran_bolag(elias, _bolag()["id"], [kid])


def test_uppdatering_flyttar_inte_provisionens_betalningsmanad():
    p = [{"fran": "2025-02-01", "till": "2025-06-01", "premie": 100000, "provision_bps": 1000, "per_ar": 1},
         {"fran": "2025-06-01", "till": None, "premie": 200000, "provision_bps": 1000, "per_ar": 1,
          "ankare": "2025-02-01"}]
    assert [m for m in r.manader("2025-01", "2026-12") if r.forvantad_provision(p, None, m)] == ["2025-02", "2026-02"]


# --- SSEK --------------------------------------------------------------------
def _signerat(cert, vem=1, cn_fran="Nordlinjen", tx="t"):
    n, c = cert[vem]
    return ssek.kuvert(etree.fromstring(b"<a><b>1</b></a>"), cn_fran, "Demobyran", "CN", tx, n, c)


def test_ssek_huvudet_foljer_schemat(cert):
    x = xmlbas.las(_signerat(cert, tx=str(uuid.uuid4())))
    h = x.find(f".//{{{ssek.SSEK}}}SSEK")
    assert h.get(f"{{{ssek.SOAP}}}mustUnderstand") == "1"
    assert xmlbas._schema("ssek2.0.xsd").validate(etree.fromstring(etree.tostring(h)))


def test_signatur_godkanns_och_forfalskning_avvisas(cert):
    ok = _signerat(cert)
    oppna = lambda x: ssek.oppna(x, "Nordlinjen", "Demobyran", "t", cert[1][1])
    assert oppna(ok).findtext("b") == "1"
    andrat = ok.replace(b"<b>1</b>", b"<b>2</b>")
    with pytest.raises(Fel, match="ändrat"):
        oppna(andrat)
    with pytest.raises(Fel, match="okänt certifikat"):  # samma namn, annan nyckel
        oppna(_signerat(cert, 2))
    with pytest.raises(Fel):
        oppna(ssek.kuvert(etree.fromstring(b"<a/>"), "Nordlinjen", "Demobyran", "CN", "t"))
    with pytest.raises(Fel, match="hör inte till"):
        ssek.oppna(ok, "Nordlinjen", "Demobyran", "annat", cert[1][1])


def test_omslaget_signerat_meddelande_avvisas(cert):
    """Signature wrapping: det signerade flyttas undan och en ny kropp läggs i dess ställe."""
    x = etree.fromstring(_signerat(cert))
    s = f"{{{ssek.SOAP}}}"
    kropp = x.find(s + "Body")
    x.remove(kropp)
    etree.SubElement(x.find(s + "Header"), "gomd").append(kropp)
    etree.SubElement(etree.SubElement(x, s + "Body"), "a")
    with pytest.raises(Fel, match="inte signerat"):
        ssek.oppna(etree.tostring(x), "Nordlinjen", "Demobyran", "t", cert[1][1])


def test_soapfel_visas():
    x = (f'<s:Envelope xmlns:s="{ssek.SOAP}"><s:Body><s:Fault><faultcode>ssek:SenderIdUnknown</faultcode>'
         '<faultstring>Okänd avsändare</faultstring></s:Fault></s:Body></s:Envelope>').encode()
    with pytest.raises(Fel, match="SenderIdUnknown"):
        ssek.oppna(x, "a", "b", "t", None)


def test_hela_vagen_over_https(demo, cert, certmapp):
    """Signerad fråga med klientcertifikat till en riktig TLS-server, och signerat svar tillbaka."""
    admin, elias = demo
    mottaget = {}

    class Bolag(BaseHTTPRequestHandler):
        def do_POST(self):
            xml = self.rfile.read(int(self.headers["Content-Length"]))
            mottaget.update(action=self.headers["SOAPAction"], klient=self.connection.getpeercert() != {})
            if self.path == "/flytt":
                self.send_response(302)
                self.send_header("Location", "https://localhost/annan")
                return self.end_headers()
            ssek.kontrollera_signatur(etree.fromstring(xml), cert[0][1])
            svar = testbolag.svara(xml, d.org(910), d.testbestand(), *cert[1])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(svar)

        def log_message(self, *a):
            pass

    server = HTTPServer(("localhost", 0), Bolag)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certmapp[0] / "bolag.pem", certmapp[0] / "bolag.key")
    ctx.load_verify_locations(certmapp[0] / "byra.pem")
    ctx.verify_mode = ssl.CERT_REQUIRED
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        bid, kid = _bolag()["id"], _kund(elias, "Åsa")
        spara = lambda vag: t.spara_anslutning(
            admin, bid, d.org(910), f"https://localhost:{server.server_port}{vag}", "urn:fraga", "", True, "byra.pem",
            "byra.key", "bolag.pem", True, "bolag.pem")
        spara("/mis")
        xml, bara = t.hamta_fran_bolag(elias, bid, [kid])
        assert len(mislife.las_bestand(xml)["forsakringar"]) == 2
        assert mottaget == {"action": '"urn:fraga"', "klient": True}
        spara("/flytt")
        with pytest.raises(Fel, match="302"):
            t.hamta_fran_bolag(elias, bid, [kid])
    finally:
        server.shutdown()
        server.server_close()


def test_anslutning_kontrolleras(demo, cert):
    admin, elias = demo
    b = _bolag("Tallvik Pension")["id"]
    a = lambda **v: t.spara_anslutning(admin, **{**dict(
        bolag_id=b, orgnr=d.org(911), url="https://x.example", soap_action="", mottagare="", signera=True,
        cert="byra.pem", nyckel="byra.key", bolagets_cert="bolag.pem"), **v})
    a()
    for fel in (dict(url="http://x.example"), dict(nyckel="annan.key"), dict(cert="../byra.pem"),
                dict(bolagets_cert="saknas.pem")):
        with pytest.raises(Fel):
            a(**fel)
    with pytest.raises(Fel):
        t.spara_anslutning(elias, b, d.org(911), "https://x.example", "", "", False)


# --- Provisionsfil -------------------------------------------------------------
def _prov(rader, total=None, mottagare=None, anv="Betalspec", impl="1.1.0"):
    detaljer = "".join(
        f"<detaljrad><id>{i}</id><typAvDetaljrad>Provision</typAvDetaljrad><forsakringsnummer>{n}</forsakringsnummer>"
        "<orsakskod>1</orsakskod><provisionsintervall>Löpande</provisionsintervall><berakningsgrund>Premie"
        "</berakningsgrund><produktomrade>Spar</produktomrade><skattekategori>Pension</skattekategori><teckningstyp>"
        f"Privat</teckningstyp><belopp>{b}</belopp></detaljrad>" for i, n, b in rader)
    return f"""<provision implementation="{impl}"><metadata><filidentifikation>{uuid.uuid4()}</filidentifikation>
      <anvandning>{anv}</anvandning><mottagare>16{mottagare or d.org(900)}</mottagare><avsandare>16{d.org(911)}</avsandare>
      <tidpunktForSkapande>2026-05-25T08:00:00</tidpunktForSkapande>
      <totalbelopp>{sum(x[2] for x in rader) if total is None else total}</totalbelopp>
      <datumForBetalning>2026-05-25</datumForBetalning></metadata><provision><avserPeriod>
      <fromDatum>2026-05-01</fromDatum><tomDatum>2026-05-31</tomDatum><forsakringsgivare>16{d.org(911)}</forsakringsgivare>
      <maklarkod><forsakringsmaklarbolagskod>1</forsakringsmaklarbolagskod><forsakringsmaklarkod>1</forsakringsmaklarkod>
      <forsakringstagare><forsakringstagare>{d.pnr('19660923')}</forsakringstagare><forsakrad><forsakrad>
      {d.pnr('19660923')}</forsakrad>{detaljer}</forsakrad></forsakringstagare></maklarkod></avserPeriod></provision>
      </provision>""".encode()


def test_provisionsfil(demo):
    admin, _ = demo
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    assert t.importera_provisionsfil(admin, "a.xml", _prov([(a, "TP-550921", 448)])) == (1, 0)
    # Samma rad i en ny fil räknas inte en gång till
    assert t.importera_provisionsfil(admin, "b.xml", _prov([(a, "TP-550921", 448), (b, "TP-X", 5)], impl="1.0.4")) == (1, 1)
    rad = next(x for x in t.stam_av(admin, "2026-05", "2026-05")["rader"] if x["nummer"] == "TP-550921")
    assert rad["utbetalt"] == 44800


@pytest.mark.parametrize("fel", [dict(total=999), dict(anv="Aggregering"), dict(mottagare=d.org(555))])
def test_provisionsfil_avvisas(demo, fel):
    with pytest.raises(Fel):
        t.importera_provisionsfil(demo[0], "x.xml", _prov([(str(uuid.uuid4()), "TP-550921", 448)], **fel))


def test_export_oskadliggor_formler(demo):
    ut = t.bestand_csv(demo[0], [dict(kund="=cmd()", gren="Hem", bolag="B", nummer="1", premie=100, kapital=0,
                                      fran="2026-01-01", till=None)]).decode("utf-8-sig")
    assert "'=cmd()" in ut
