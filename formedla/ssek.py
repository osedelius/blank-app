"""SSEK 2.0: SOAP-kuvert, signering enligt WS-Security, kontroll av svar och överföring med TLS.

Beteckningar som TX002 och SIG03 hänvisar till kraven i specifikationen.
"""
import base64
import hashlib
import os
import ssl
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from lxml import etree

from . import xmlbas
from .regler import Fel

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
SSEK = "http://schemas.ssek.org/ssek/2006-05-10/"
WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
DS = "http://www.w3.org/2000/09/xmldsig#"
C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
X509V3 = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-x509-token-profile-1.0#X509v3"
B64 = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
RSA_SHA1, SHA1 = DS + "rsa-sha1", DS + "sha1"  # SIG08 kräver rsa-sha1
_N = {"soap": SOAP, "ssek": SSEK, "wsse": WSSE, "wsu": WSU, "ds": DS}
KLOCKSKILLNAD = timedelta(minutes=5)


def _el(foralder, ns, namn, text=None, **attr):
    e = etree.SubElement(foralder, f"{{{ns}}}{namn}", **attr)
    e.text = text
    return e


def _c14n(el) -> bytes:
    return etree.tostring(el, method="c14n", exclusive=True, with_comments=False)


def _digest(el) -> str:
    return base64.b64encode(hashlib.sha1(_c14n(el)).digest()).decode()


def cn(cert: x509.Certificate) -> str:
    namn = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    if not namn:
        raise Fel("Certifikatet saknar Common Name.")
    return namn[0].value


def cert_fil(filnamn: str) -> Path:
    """Certifikat ligger i en egen mapp på servern, aldrig i databasen."""
    if not filnamn or Path(filnamn).name != filnamn:
        raise Fel("Ange bara certifikatets filnamn, utan sökväg.")
    fil = Path(os.environ.get("FORMEDLA_CERT", "certifikat")) / filnamn
    if not fil.is_file():
        raise Fel(f"Certifikatfilen {filnamn} finns inte i certifikatmappen.")
    return fil


def las_cert(filnamn: str) -> x509.Certificate:
    try:
        return x509.load_pem_x509_certificate(cert_fil(filnamn).read_bytes())
    except ValueError:
        raise Fel(f"{filnamn} är inget giltigt PEM-certifikat.") from None


def las_nyckel(filnamn: str) -> rsa.RSAPrivateKey:
    try:
        nyckel = serialization.load_pem_private_key(cert_fil(filnamn).read_bytes(), None)
    except (ValueError, TypeError):
        raise Fel(f"{filnamn} innehåller ingen läsbar privat nyckel.") from None
    if not isinstance(nyckel, rsa.RSAPrivateKey):
        raise Fel("SSEK kräver en RSA-nyckel.")
    return nyckel


def kuvert(innehall: etree._Element, avsandare: str, mottagare: str, idtyp: str, txid: str,
           nyckel: rsa.RSAPrivateKey | None = None, cert: x509.Certificate | None = None) -> bytes:
    if nyckel and (idtyp != "CN" or cn(cert) != avsandare):
        raise Fel("Vid signering ska avsändaren vara certifikatets Common Name.")  # TX003, TX004
    kuv = etree.Element(f"{{{SOAP}}}Envelope", nsmap={"soap": SOAP, "ssek": SSEK, "wsu": WSU})
    huvud = _el(kuv, SOAP, "Header")
    s = _el(huvud, SSEK, "SSEK", **{f"{{{SOAP}}}mustUnderstand": "1"})  # TX002
    _el(s, SSEK, "SenderId", avsandare, **{f"{{{SSEK}}}Type": idtyp})
    _el(s, SSEK, "ReceiverId", mottagare, **{f"{{{SSEK}}}Type": idtyp})
    _el(s, SSEK, "TxId", txid)
    kropp = _el(kuv, SOAP, "Body")
    kropp.append(innehall)  # B005: ett enda element
    if nyckel:
        _signera(huvud, s, kropp, nyckel, cert)
    return etree.tostring(kuv, xml_declaration=True, encoding="UTF-8")


def _signera(huvud, ssek_el, kropp, nyckel, cert):
    wid = f"{{{WSU}}}Id"
    sak = etree.SubElement(huvud, f"{{{WSSE}}}Security", nsmap={"wsse": WSSE})
    sak.set(f"{{{SOAP}}}mustUnderstand", "1")
    nu = datetime.now(timezone.utc)
    ts = _el(sak, WSU, "Timestamp")  # SIG02
    _el(ts, WSU, "Created", nu.strftime("%Y-%m-%dT%H:%M:%SZ"))
    _el(ts, WSU, "Expires", (nu + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    bst = _el(sak, WSSE, "BinarySecurityToken",  # SIG04
              base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode(),
              EncodingType=B64, ValueType=X509V3)
    for el in (ssek_el, ts, kropp, bst):
        el.set(wid, "id-" + uuid.uuid4().hex)
    sig = etree.SubElement(sak, f"{{{DS}}}Signature", nsmap={"ds": DS})
    si = _el(sig, DS, "SignedInfo")
    _el(si, DS, "CanonicalizationMethod", Algorithm=C14N)
    _el(si, DS, "SignatureMethod", Algorithm=RSA_SHA1)
    for el in (ssek_el, ts, kropp):  # SIG03, SIG06, SIG07
        ref = _el(si, DS, "Reference", URI="#" + el.get(wid))
        _el(_el(ref, DS, "Transforms"), DS, "Transform", Algorithm=C14N)
        _el(ref, DS, "DigestMethod", Algorithm=SHA1)
        _el(ref, DS, "DigestValue", _digest(el))
    varde = nyckel.sign(_c14n(si), padding.PKCS1v15(), hashes.SHA1())
    _el(sig, DS, "SignatureValue", base64.b64encode(varde).decode())
    ref = _el(_el(sig, DS, "KeyInfo"), WSSE, "SecurityTokenReference")  # SIG05
    _el(ref, WSSE, "Reference", URI="#" + bst.get(wid), ValueType=X509V3)


def _ett(el, vag, vad):
    x = el.findall(vag, _N)
    if len(x) != 1:
        raise Fel(f"Svaret från bolaget är inte godkänt: {vad} saknas eller förekommer flera gånger.")
    return x[0]


def kontrollera_signatur(kuv, betrodd: x509.Certificate) -> None:
    """Godtar bara en signatur från det certifikat som är upplagt för bolaget."""
    def krav(ok, text):
        if not ok:
            raise Fel(f"Svaret från bolaget är inte godkänt: {text}.")

    huvud, kropp = _ett(kuv, "soap:Header", "SOAP-huvudet"), _ett(kuv, "soap:Body", "meddelandet")
    sak = _ett(huvud, "wsse:Security", "säkerhetshuvudet")
    sig, ts = _ett(sak, "ds:Signature", "signaturen"), _ett(sak, "wsu:Timestamp", "tidsstämpeln")
    si = _ett(sig, "ds:SignedInfo", "signaturinformationen")
    krav(_ett(si, "ds:CanonicalizationMethod", "metoden").get("Algorithm") == C14N
         and _ett(si, "ds:SignatureMethod", "metoden").get("Algorithm") == RSA_SHA1, "signaturmetoden stöds inte")

    der = betrodd.public_bytes(serialization.Encoding.DER)
    token = _ett(sak, "wsse:BinarySecurityToken", "certifikatet")
    try:
        krav(base64.b64decode(token.text or "") == der, "det är signerat med ett okänt certifikat")
        nu = datetime.now(timezone.utc)
        krav(betrodd.not_valid_before_utc <= nu <= betrodd.not_valid_after_utc, "certifikatet gäller inte i dag")
        betrodd.public_key().verify(base64.b64decode(_ett(sig, "ds:SignatureValue", "signaturvärdet").text or ""),
                                    _c14n(si), padding.PKCS1v15(), hashes.SHA1())
    except (InvalidSignature, ValueError):
        raise Fel("Svaret från bolaget är inte godkänt: signaturen stämmer inte.") from None

    # Varje id måste vara unikt, annars kan ett utbytt meddelande gömmas bakom det signerade.
    med_id: dict[str, list] = {}
    for el in kuv.iter(etree.Element):
        if i := el.get(f"{{{WSU}}}Id"):
            med_id.setdefault(i, []).append(el)
    signerade = []
    for ref in si.findall("ds:Reference", _N):
        el = med_id.get((ref.get("URI") or "")[1:], [])
        krav(len(el) == 1, "en signerad del kan inte pekas ut")
        tr = [t.get("Algorithm") for t in ref.findall("ds:Transforms/ds:Transform", _N)]
        krav(tr == [C14N] and _ett(ref, "ds:DigestMethod", "metoden").get("Algorithm") == SHA1,
             "signaturmetoden stöds inte")
        krav("".join((ref.findtext("ds:DigestValue", "", _N)).split()) == _digest(el[0]), "innehållet är ändrat")
        signerade.append(el[0])
    for el, namn in [(kropp, "meddelandet"), (ts, "tidsstämpeln"), (_ett(huvud, "ssek:SSEK", "SSEK-huvudet"), "huvudet")]:
        krav(any(el is s for s in signerade), f"{namn} är inte signerat")

    def tid(namn):
        try:
            t = datetime.fromisoformat((ts.findtext(f"wsu:{namn}", "", _N)).replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except ValueError:
            raise Fel("Svaret från bolaget är inte godkänt: tidsstämpeln går inte att läsa.") from None
    krav(tid("Created") - KLOCKSKILLNAD <= nu <= tid("Expires") + KLOCKSKILLNAD, "tidsstämpeln är för gammal")


def oppna(xml: bytes, avsandare: str, mottagare: str, txid: str, betrodd: x509.Certificate | None) -> etree._Element:
    """Kontrollerar ett svar och ger innehållet i meddelandet."""
    kuv = xmlbas.las(xml)
    if kuv.tag != f"{{{SOAP}}}Envelope":
        raise Fel("Bolaget svarade inte med ett SOAP-meddelande.")
    kropp = _ett(kuv, "soap:Body", "meddelandet")
    if (fel := kropp.find("soap:Fault", _N)) is not None:
        kod = (fel.findtext("faultcode") or "okänd kod").split(":")[-1]
        raise Fel(f"Bolaget avvisade frågan: {kod}. {fel.findtext('faultstring') or ''}".strip())
    if betrodd:
        kontrollera_signatur(kuv, betrodd)
    s = _ett(kuv, "soap:Header/ssek:SSEK", "SSEK-huvudet")
    if (s.findtext("ssek:SenderId", "", _N), s.findtext("ssek:ReceiverId", "", _N)) != (avsandare, mottagare):
        raise Fel("Svaret har fel avsändare eller mottagare.")
    if (s.findtext("ssek:TxId", "", _N)).lower() != txid.lower():  # TX008
        raise Fel("Svaret hör inte till den fråga som skickades.")
    if len(kropp) != 1:
        raise Fel("Svaret innehåller inte exakt ett meddelande.")
    if kropp[0].tag == f"{{{SSEK}}}Receipt":
        raise Fel("Bolaget har tagit emot frågan och svarar senare. Asynkrona svar stöds inte ännu.")
    return kropp[0]


class _IngaOmdirigeringar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None  # kunduppgifter ska aldrig följa med till en annan adress


def skicka(url: str, soap_action: str, xml: bytes, klientcert: str = "", klientnyckel: str = "",
           ca_fil: str = "", timeout: int = 60) -> bytes:
    if not url.lower().startswith("https://"):
        raise Fel("SSEK kräver en adress som börjar med https.")  # S001
    ctx = ssl.create_default_context(cafile=str(cert_fil(ca_fil)) if ca_fil else None)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if klientcert:
        ctx.load_cert_chain(cert_fil(klientcert), cert_fil(klientnyckel))  # S002
    oppnare = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _IngaOmdirigeringar)
    fraga = urllib.request.Request(url, xml, {"Content-Type": "text/xml; charset=utf-8",
                                              "SOAPAction": f'"{soap_action}"'})
    try:
        with oppnare.open(fraga, timeout=timeout) as svar:
            return svar.read(xmlbas.MAX_BYTE + 1)
    except urllib.error.HTTPError as e:
        if e.code == 500:  # SOAP-fel skickas med status 500
            return e.read(xmlbas.MAX_BYTE + 1)
        raise Fel(f"Bolagets tjänst svarade med status {e.code}.") from None
    except TimeoutError:  # TX011: ingen automatisk omsändning
        raise Fel("Bolaget svarade inte i tid. Frågan skickas inte om automatiskt.") from None
    except (urllib.error.URLError, ssl.SSLError, OSError) as e:
        raise Fel(f"Det gick inte att ansluta till bolaget: {getattr(e, 'reason', e)}") from None
