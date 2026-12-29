"""MIS Life 2.0 (S4I): läser beståndsfiler och skapar kundfrågor.

Diagnoser, pågående försäkringsfall och löneuppgifter läses medvetet inte in. Systemet behöver dem inte.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from lxml import etree

from . import xmlbas
from .regler import Fel

NS = "http://www.mis.sfm.se/mis20/1.2"
NS_FRAGA = "http://www.mis.sfm.se/mis20kundfraga"
IMPLEMENTATION = "1.2.5"
_N = {"m": NS}


def till_mis(idnr: str) -> str:
    """Tio siffror är ett organisationsnummer och får 16 framför sig."""
    return "16" + idnr if len(idnr) == 11 else idnr


def fran_mis(nr: str | None) -> str | None:
    if not nr or set(nr) <= set("0-"):
        return None
    return nr[2:] if nr.startswith("16") else nr


def _t(el, vag: str) -> str | None:
    x = el.find("/".join(f"m:{d}" for d in vag.split("/")), _N)
    return x.text.strip() if x is not None and x.text and x.text.strip() else None


def _alla(el, vag: str):
    return el.findall("/".join(f"m:{d}" for d in vag.split("/")), _N)


def _ore(text) -> int:
    return round(Decimal(text) * 100)


def _part(el) -> dict | None:
    if el is None:
        return None
    namn = _t(el, "personnamn") or _t(el, "organisationsnamn") or " ".join(
        x for x in (_t(el, "fornamn"), _t(el, "efternamn")) if x)
    org = _t(el, "organisationsnummer")
    return {"idnr": fran_mis(org or _t(el, "personnummer")), "namn": namn or "Saknas",
            "typ": "foretag" if org else "privat"}


def _kapital(m, varningar: set) -> int:
    """Momentets värde. Totalt innehav går före enskilda innehav, som annars skulle räknas dubbelt."""
    summa = 0
    for k in _alla(m, "kapital"):
        def belopp(el, falt):
            v = _t(el, falt)
            if v is None:
                return None
            if (_t(el, "valuta") or "SEK").upper() != "SEK":
                varningar.add("Kapital i annan valuta än kronor räknas inte med")
                return 0
            return _ore(v)

        for el, falt in [(k.find("m:individuellForvaltning/m:totaltInnehav", _N), "totaltAktuelltInnehav"),
                         (k.find("m:traditionellForvaltning/m:retrospektivreserv", _N), "retrospektivreserv"),
                         (k.find("m:traditionellForvaltning/m:teknisktAterkopsvarde", _N), "teknisktAterkopsvarde")]:
            v = belopp(el, falt) if el is not None else None
            if v is not None:
                summa += v
                break
        else:
            summa += sum(belopp(i, "varde") or 0 for i in _alla(k, "individuellForvaltning/innehav"))
    return summa


def _arspremie(f, varningar: set) -> int | None:
    """Årspremie i öre, eller None när filen inte säger något."""
    pf = f.find("m:premieforfarande", _N)
    if pf is None:
        return None
    if _t(pf, "status") in ("Avslutad", "Vilande"):
        return 0
    belopp = next((_t(p, "premiebelopp") for p in _alla(pf, "kommandePremie") if _t(p, "premiebelopp")), None)
    if belopp is None:
        belopp = next((_t(p, "premiebelopp") for p in _alla(pf, "senastePremie")
                       if _t(p, "typAvPremie") in (None, "Löpande inbetalning")), None)
    if belopp is None:
        return None
    if (_t(pf, "valuta") or "SEK").upper() != "SEK":
        varningar.add("Premie i annan valuta än kronor lästes inte in")
        return None
    try:
        termin = int(_t(pf, "inbetalningstermin") or "")  # anges i månader
        if not 1 <= termin <= 12:
            raise ValueError
    except ValueError:
        varningar.add("Premien saknar användbar inbetalningstermin och lästes inte in")
        return None
    return round(Decimal(_ore(belopp)) * 12 / termin)


def _gren(moment: list[dict], kundtyp: str, grupp: bool) -> str:
    h = {m["handelse"] for m in moment}
    if "LIVSFALL" in h:
        if any(m["teckningstyp"] == "Tjänst" for m in moment):
            return "Tjänstepension"
        if any(m["skatt"] == "Kapital" for m in moment):
            return "Kapitalförsäkring"
        return "Tjänstepension" if kundtyp == "foretag" else "Privat pension"
    if "SJUKVÅRD" in h:
        return "Sjukvård"
    if "DÖDSFALL" in h:
        return "Grupplivförsäkring" if grupp and kundtyp == "foretag" else "Livförsäkring"
    if h & {"SJUKFALL", "DIAGNOS"}:
        return "Sjuk- och inkomst"
    if h & {"OLYCKSFALL", "OLYCKSFALL/SJUKFALL"}:
        return "Olycksfall"
    return "Övrigt"


def las_bestand(xml: bytes) -> dict:
    rot = xmlbas.las(xml)
    if rot.tag != f"{{{NS}}}mislife":
        raise Fel("Det här är ingen beståndsfil i formatet MIS Life 2.0.")
    xmlbas.kontrollera(rot, "mislife20.xsd", "MIS Life 2.0")
    ut = []
    for f in _alla(rot, "forsakring"):
        varningar: set[str] = set()
        givare, tagare = f.find("m:parter/m:forsakringsgivare", _N), f.find("m:parter/m:forsakringstagare", _N)
        tagare = _part(tagare)
        moment = []
        for m in _alla(f, "moment"):
            moment.append({
                "namn": _t(m, "namn") or _t(m, "beskrivning") or "", "handelse": _t(m, "typAvForsakringshandelse") or "",
                "status": _t(m, "status") or "", "teckningstyp": _t(m, "teckningstyp") or "",
                "skatt": _t(m, "skattekategori") or "", "kapital": _kapital(m, varningar),
                "forvaltning": ", ".join(sorted({x for k in _alla(m, "kapital") if (x := _t(k, "forvaltningstyp"))})),
                "aterbetalningsskydd": m.find("m:aterbetalningsskydd", _N) is not None,
                "formanstagare": _t(m, "parter/formanstagarforordnande/formanstagarkod") or
                                 _t(m, "parter/formanstagarforordnande/forordnandeText") or ""})
        info = _t(f, "informationstidpunkt")
        typ = (tagare or {}).get("typ", "privat")
        ut.append({
            "nummer": _t(f, "administration/forsakringsnummer"), "givare": _part(givare), "tagare": tagare,
            "avsandare": fran_mis(_t(f, "avsandandeOrganisationsnummer")),
            "forsakrad": _part(f.find("m:parter/m:forsakrad", _N)),
            "fran": _t(f, "administration/datering") or _t(f, "administration/teckningsdatum"),
            "informationsdag": info, "arspremie": _arspremie(f, varningar),
            "kapital": sum(m["kapital"] for m in moment) if any(_alla(m, "kapital") for m in _alla(f, "moment")) else None,
            "gren": _gren(moment, typ, f.find("m:parter/m:forsakradGrupp", _N) is not None),
            "beskrivning": _t(f, "administration/forsakringsbeskrivning") or
                           _t(f, "administration/produktkoppling/produktnamn") or "",
            "pantsatt": _t(f, "administration/arPantsatt") in ("true", "1"),
            "premiestatus": _t(f, "premieforfarande/status") or "", "moment": moment,
            "varningar": sorted(varningar)})
    return {"txid": _t(rot, "filinformation/transaktionsIdentitet"),
            "avsandare": _part(rot.find("m:filinformation/m:avsandare", _N)),
            "utelamnade": [{"idnr": fran_mis(_t(s, "personnummer") or _t(s, "organisationsnummer")),
                            "orsak": _t(s, "information/orsak") or "Ingen orsak angiven"}
                           for s in _alla(rot, "utelamnat/sokning")],
            "forsakringar": ut}


def som_xml(rot) -> bytes:
    return etree.tostring(rot, xml_declaration=True, encoding="UTF-8", with_tail=False)


def fraga(byra_orgnr: str, bolag_orgnr: str, idnr: list[str], txid: str | None = None) -> bytes:
    """Kundfråga: privatpersoner söks som försäkrade, företag som försäkringstagare."""
    E = lambda foralder, namn, text=None: _barn(foralder, namn, text)
    rot = etree.Element(f"{{{NS_FRAGA}}}mislife", nsmap={None: NS_FRAGA}, version="mislife20",
                        implementation=IMPLEMENTATION)
    fil = E(rot, "filinformation")
    E(E(fil, "avsandare"), "organisationsnummer", till_mis(byra_orgnr))
    E(E(fil, "mottagare"), "organisationsnummer", till_mis(bolag_orgnr))
    E(fil, "skapadTidpunkt", datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
    E(fil, "transaktionsIdentitet", txid or str(uuid.uuid4()))
    sok = E(rot, "sokkriterier")
    for n in (x for x in idnr if len(x) != 11):
        E(sok, "forsakrad", till_mis(n))
    for n in (x for x in idnr if len(x) == 11):
        E(sok, "forsakringstagare", till_mis(n))
    xmlbas.kontrollera(rot, "mislife_fraga.xsd", "MIS Life kundfråga")
    return etree.tostring(rot, xml_declaration=True, encoding="UTF-8")


def _barn(foralder, namn, text):
    el = etree.SubElement(foralder, f"{{{etree.QName(foralder).namespace}}}{namn}")
    if text is not None:
        el.text = text
    return el
