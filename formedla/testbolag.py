"""Låtsasbolag för demo och test. Svarar på en SSEK-fråga med ett bestånd i MIS Life 2.0."""
from datetime import date

from lxml import etree

from . import mislife, prognos, ssek
from .mislife import NS, NS_FRAGA, _barn

NAMN = "Nordlinjen Liv"
FUNKTION = "demo:testbolag"


def _bygg(foralder, innehall: list) -> None:
    """Lägger till element. Värdet är text, eller en lista med nya element."""
    for namn, varde in innehall:
        if varde is not None:
            el = _barn(foralder, namn, None if isinstance(varde, list) else str(varde))
            if isinstance(varde, list):
                _bygg(el, varde)


def _moment(nr, namn, handelse, tjanst, status, innehall):
    return ("moment", [("id", nr), ("namn", namn), ("status", status), ("teckningstyp", "Tjänst" if tjanst else "Privat"),
                       ("skattekategori", "Pension" if handelse == "LIVSFALL" else "Kapital"),
                       ("typAvForsakringshandelse", handelse), *innehall])


def _pension(p, forsakrad, premie, kapital, tjanst, idag):
    """Pensionsmoment med prognos, innehav och återbetalningsskydd."""
    f = prognos.fodd(forsakrad[0])
    z = prognos.plus(f, prognos.manader(65 * 12))

    def manad(k, pr, ranta):
        return prognos.simulera(k * 100, pr * 1200, idag, z, p["ar"], ranta, 0.5)["manad"] // 100

    belopp = [("belopp", [("formanstyp", typ), ("belopp", b), ("garanteradDelAvBelopp", round(b * p.get("garanti", 0))),
                          ("datum", idag), ("valuta", "SEK")])
              for typ, b in [(prognos.FORTSATT, manad(kapital, premie, 1.9)), (prognos.UTAN, manad(kapital, 0, 1.9)),
                             (prognos.HITTILLS, manad(kapital, 0, 0.5))] if premie or typ != prognos.FORTSATT]
    innehav, kvar = [], kapital
    for i, (namn, typ, isin, andel, avgift, vinst) in enumerate(p["innehav"]):
        v = kvar if i == len(p["innehav"]) - 1 else round(kapital * andel)
        kvar -= v
        innehav.append(("innehav", [("innehavstyp", typ), ("namn", namn), ("varde", v), ("valuta", "SEK"), ("datum", idag),
                                    ("framtidaPremieandelIProcent", round(andel * 100) if premie else None),
                                    ("isin", isin), ("forvaltningsavgiftIProcent", avgift),
                                    ("anskaffningsvarde", round(v / (1 + vinst)))]))
    forvaltning = ("individuellForvaltning", [("totaltInnehav", [("totaltAktuelltInnehav", kapital), ("valuta", "SEK"),
                                                                 ("datum", idag)]), *innehav]) if innehav else (
        "traditionellForvaltning", [("retrospektivreserv", [("retrospektivreserv", kapital), ("valuta", "SEK"),
                                                            ("datum", idag)])])
    return _moment("1", "Ålderspension", "LIVSFALL", tjanst, "Aktiv" if premie else "Fribrev", [
        ("parter", [("formanstagarforordnande", [("formanstagarkod", p["till"])])]) if p.get("till") else ("parter", None),
        ("forman", [("utbetalningstyp", "Löpande"), ("utbetalningstermin", "1"),
                    ("utbetalningstidpunkt", [("zTidpunkt", z), ("utbetalningsalder", "780")]),
                    ("utbetalningsperiod", [("utbetalningstidstyp", "Temporär"), ("utbetalningstid", p["ar"] * 12),
                                            ("enhetForUtbetalningstid", "Månader"), *belopp])]),
        ("kapital", [("forvaltningstyp", "Fond" if innehav else "Trad"),
                     ("flyttbarhet", [("flyttbartBelopp", [("helaKapitaletArFlyttbart", "true")])]), forvaltning]),
        ("aterbetalningsskydd", [("delAvForsakringskapitalIProcent", "100"),
                                 ("beskrivenSomEgetForsakringsbelopp", "false")]) if p.get("till") else
        ("aterbetalningsskydd", None)])


def _sjuk(nr, tjanst, perioder):
    """Perioder är (karens i dagar, dagar eller None för till 65, kronor per månad)."""
    return _moment(nr, "Sjukförsäkring", "SJUKFALL", tjanst, "Aktiv", [
        ("forsakringsbelopp", [
            ("utbetalningstyp", "Löpande"), ("utbetalningstermin", "1"),
            ("alderOchTidpunktsvillkor", [("typAvAldersvillkor", "Under ålder"), ("alder", "780")]),
            ("utbetalningstid", [("utbetalningstidstyp", "Temporär" if tid else "Ej temporär"),
                                 ("enhetForUtbetalningstid", "Dagar" if tid else None), ("utbetalningstid", tid),
                                 ("enhetForKarenstid", "Dagar"), ("karenstid", karens),
                                 ("belopp", [("belopp", kr), ("valuta", "SEK")])])]) for karens, tid, kr in perioder])


def _dod(nr, tjanst, d):
    ut = []
    if d.get("kapital") or d.get("basbelopp"):
        ut.append(("forsakringsbelopp", [
            ("typAvForsakringsbelopp", "Dödsfallskapital"), ("utbetalningstyp", "Engång"),
            ("utbetalningstid", [("utbetalningstidstyp", "Engång"), ("belopp", [
                ("belopp", d.get("kapital")), ("beloppAngivetIBasbelopp", d.get("basbelopp")),
                ("typAvBasbelopp", "Prisbasbelopp" if d.get("basbelopp") else None), ("valuta", "SEK")])])]))
    if d.get("manad"):
        ut.append(("forsakringsbelopp", [
            ("utbetalningstyp", "Löpande"), ("utbetalningstermin", "1"),
            ("utbetalningstid", [("utbetalningstidstyp", "Temporär"), ("enhetForUtbetalningstid", "Månader"),
                                 ("utbetalningstid", d["ar"] * 12), ("belopp", [("belopp", d["manad"]), ("valuta", "SEK")])])]))
    return _moment(nr, d["namn"], "DÖDSFALL", tjanst, "Aktiv",
                   [("parter", [("formanstagarforordnande", [("formanstagarkod", d["till"])])]), *ut])


def _forsakring(rot, nr, bolag, forsakrad, tagare, premie, kapital, produkt, tjanst, pension=None, sjuk=None, dod=None):
    idag, org = date.today(), tagare[0].startswith("16")
    moment = []
    if pension:
        moment.append(_pension(pension, forsakrad, premie, kapital, tjanst, idag))
    if sjuk:
        moment.append(_sjuk(str(len(moment) + 1), tjanst, sjuk))
    if dod:
        moment.append(_dod(str(len(moment) + 1), tjanst, dod))
    _bygg(rot, [("forsakring", [
        ("id", nr), ("informationstidpunkt", idag),
        ("parter", [("forsakrad", [("personnummer", forsakrad[0]), ("personnamn", forsakrad[1])]),
                    ("forsakringsgivare", [("organisationsnummer", mislife.till_mis(bolag[1])),
                                           ("organisationsnamn", bolag[0])]),
                    ("forsakringstagare", [("organisationsnummer" if org else "personnummer", tagare[0]),
                                           ("organisationsnamn" if org else "personnamn", tagare[1])])]),
        ("administration", [("forsakringsnummer", nr), ("forsakringsbeskrivning", produkt), ("datering", "2022-03-01")]),
        ("premieforfarande", [("status", "Premiedragande"), ("valuta", "SEK"), ("inbetalningstermin", "1"),
                              ("kommandePremie", [("premiebelopp", premie)])] if premie else None), *moment])])


def bestand(fraga: etree._Element, bolag_orgnr: str, kanda: dict[str, list], bolag: str = NAMN) -> etree._Element:
    q = {"q": NS_FRAGA}
    rot = etree.Element(f"{{{NS}}}mislife", nsmap={None: NS}, version="mislife20",
                        implementation=mislife.IMPLEMENTATION)
    fil = _barn(rot, "filinformation", None)
    _barn(fil, "skapadTidpunkt", f"{date.today()}T08:00:00")
    _barn(fil, "transaktionsIdentitet", fraga.findtext("q:filinformation/q:transaktionsIdentitet", None, q))
    sokta = [e.text for e in fraga.find("q:sokkriterier", q)]
    # Företag söks som försäkringstagare och får alla sina försäkringar, personer söks som försäkrade.
    alla = [v for lista in kanda.values() for v in lista]
    kanda = {s: [v for v in alla if v["tagare" if s.startswith("16") else "forsakrad"][0] == s] for s in sokta}
    okanda = [s for s in sokta if not kanda[s]]
    if okanda:
        u = _barn(rot, "utelamnat", None)
        for s in okanda:
            x = _barn(u, "sokning", None)
            _barn(x, "organisationsnummer" if s.startswith("16") else "personnummer", s)
            _barn(_barn(x, "information", None), "orsak", "Inga försäkringar hittades")
    for s in sokta:
        for v in kanda[s]:
            _forsakring(rot, bolag=(bolag, bolag_orgnr), **v)
    return rot


def svara(xml: bytes, bolag_orgnr: str, kanda: dict[str, list], nyckel=None, cert=None) -> bytes:
    kuv = etree.fromstring(xml)
    n = {"s": ssek.SSEK}
    h = kuv.find(".//s:SSEK", n)
    fraga = kuv.find(f"{{{ssek.SOAP}}}Body")[0]
    return ssek.kuvert(bestand(fraga, bolag_orgnr, kanda), h.findtext("s:ReceiverId", None, n),
                       h.findtext("s:SenderId", None, n), h.find("s:SenderId", n).get(f"{{{ssek.SSEK}}}Type"),
                       h.findtext("s:TxId", None, n), nyckel, cert)
