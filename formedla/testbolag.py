"""Låtsasbolag för demo och test. Svarar på en SSEK-fråga med ett bestånd i MIS Life 2.0."""
from datetime import date

from lxml import etree

from . import mislife, ssek
from .mislife import NS, NS_FRAGA, _barn

NAMN = "Nordlinjen Liv"
FUNKTION = "demo:testbolag"


def _forsakring(rot, nr, bolag_orgnr, forsakrad, tagare, premie, kapital, produkt, tjanst):
    E = _barn
    f = E(rot, "forsakring", None)
    E(f, "id", nr)
    E(f, "informationstidpunkt", date.today().isoformat())
    p = E(f, "parter", None)
    if forsakrad:
        x = E(p, "forsakrad", None)
        E(x, "personnummer", forsakrad[0]), E(x, "personnamn", forsakrad[1])
    g = E(p, "forsakringsgivare", None)
    E(g, "organisationsnummer", mislife.till_mis(bolag_orgnr)), E(g, "organisationsnamn", NAMN)
    x = E(p, "forsakringstagare", None)
    org = tagare[0].startswith("16")
    E(x, "organisationsnummer" if org else "personnummer", tagare[0])
    E(x, "organisationsnamn" if org else "personnamn", tagare[1])
    a = E(f, "administration", None)
    E(a, "forsakringsnummer", nr), E(a, "forsakringsbeskrivning", produkt), E(a, "datering", "2022-03-01")
    if premie:
        pf = E(f, "premieforfarande", None)
        E(pf, "status", "Premiedragande"), E(pf, "valuta", "SEK"), E(pf, "inbetalningstermin", "1")
        E(E(pf, "kommandePremie", None), "premiebelopp", str(premie))
    m = E(f, "moment", None)
    E(m, "id", "1"), E(m, "namn", "Ålderspension"), E(m, "status", "Aktiv" if premie else "Fribrev")
    E(m, "teckningstyp", "Tjänst" if tjanst else "Privat"), E(m, "skattekategori", "Pension")
    E(m, "typAvForsakringshandelse", "LIVSFALL")
    k = E(m, "kapital", None)
    E(k, "forvaltningstyp", "Fond")
    t = E(E(k, "individuellForvaltning", None), "totaltInnehav", None)
    E(t, "totaltAktuelltInnehav", str(kapital)), E(t, "valuta", "SEK")
    E(E(m, "aterbetalningsskydd", None), "beskrivenSomEgetForsakringsbelopp", "false")


def bestand(fraga: etree._Element, bolag_orgnr: str, kanda: dict[str, list]) -> etree._Element:
    q = {"q": NS_FRAGA}
    rot = etree.Element(f"{{{NS}}}mislife", nsmap={None: NS}, version="mislife20",
                        implementation=mislife.IMPLEMENTATION)
    fil = _barn(rot, "filinformation", None)
    _barn(fil, "skapadTidpunkt", f"{date.today()}T08:00:00")
    _barn(fil, "transaktionsIdentitet", fraga.findtext("q:filinformation/q:transaktionsIdentitet", None, q))
    sokta = [e.text for e in fraga.find("q:sokkriterier", q)]
    okanda = [s for s in sokta if s not in kanda]
    if okanda:
        u = _barn(rot, "utelamnat", None)
        for s in okanda:
            x = _barn(u, "sokning", None)
            _barn(x, "organisationsnummer" if s.startswith("16") else "personnummer", s)
            _barn(_barn(x, "information", None), "orsak", "Inga försäkringar hittades")
    for s in sokta:
        for v in kanda.get(s, []):
            _forsakring(rot, bolag_orgnr=bolag_orgnr, **v)
    return rot


def svara(xml: bytes, bolag_orgnr: str, kanda: dict[str, list], nyckel=None, cert=None) -> bytes:
    kuv = etree.fromstring(xml)
    n = {"s": ssek.SSEK}
    h = kuv.find(".//s:SSEK", n)
    fraga = kuv.find(f"{{{ssek.SOAP}}}Body")[0]
    return ssek.kuvert(bestand(fraga, bolag_orgnr, kanda), h.findtext("s:ReceiverId", None, n),
                       h.findtext("s:SenderId", None, n), h.find("s:SenderId", n).get(f"{{{ssek.SSEK}}}Type"),
                       h.findtext("s:TxId", None, n), nyckel, cert)
