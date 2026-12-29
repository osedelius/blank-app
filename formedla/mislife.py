"""MIS Life 2.0 (S4I): läser beståndsfiler och skapar kundfrågor.

Förmåner, försäkringsbelopp och innehav läses till prognoserna i prognos.py. Koderna följer S4I:s detaljbeskrivning.

Diagnoser, pågående försäkringsfall och löneuppgifter läses medvetet inte in. Systemet behöver dem inte.
"""
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation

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
    return {"idnr": fran_mis(org or _t(el, "personnummer")), "fodd": _t(el, "fodelsedatum"), "namn": namn or "Saknas",
            "typ": "foretag" if org else "privat"}


def _sant(el, vag: str) -> bool:
    return _t(el, vag) in ("true", "1")


def _tal(text) -> int | None:
    try:
        return int(Decimal(text))
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _procent(text) -> float | None:
    try:
        v = Decimal((text or "").replace("%", "").replace(",", ".").strip())
        return float(v) if v.is_finite() else None
    except InvalidOperation:
        return None


def _pengar(el, falt: str, varningar: set) -> int | None:
    """Belopp i öre. Andra valutor än kronor räknas inte om."""
    v = _t(el, falt)
    if v is None:
        return None
    if (_t(el, "valuta") or "SEK").upper() != "SEK":
        varningar.add("Belopp i annan valuta än kronor räknas inte med")
        return None
    return _ore(v)


def _kapital(m, varningar: set) -> list[dict]:
    """Momentets kapital. Totalt innehav går före enskilda innehav, som annars skulle räknas dubbelt."""
    ut = []
    for k in _alla(m, "kapital"):
        innehav = [{"namn": _t(i, "namn") or _t(i, "bolagsspecifikProdukt/bolagsspecifikBeskrivning") or "Namn saknas",
                    "typ": _t(i, "innehavstyp") or "", "isin": _t(i, "isin") or "", "antal": _t(i, "antal") or "",
                    "varde": _pengar(i, "varde", varningar), "anskaffning": _pengar(i, "anskaffningsvarde", varningar),
                    "avgift": _procent(_t(i, "forvaltningsavgiftIProcent")),
                    "premieandel": _procent(_t(i, "framtidaPremieandelIProcent")), "datum": _t(i, "datum") or ""}
                   for i in _alla(k, "individuellForvaltning/innehav")]
        belopp, datum = None, ""
        for vag, falt in [("individuellForvaltning/totaltInnehav", "totaltAktuelltInnehav"),
                          ("traditionellForvaltning/retrospektivreserv", "retrospektivreserv"),
                          ("traditionellForvaltning/teknisktAterkopsvarde", "teknisktAterkopsvarde")]:
            el = next(iter(_alla(k, vag)), None)
            if el is not None and _t(el, falt) is not None:
                belopp, datum = _pengar(el, falt, varningar) or 0, _t(el, "datum") or ""
                break
        if belopp is None:
            belopp = sum(i["varde"] or 0 for i in innehav)
        fl = k.find("m:flyttbarhet/m:flyttbartBelopp", _N)
        flyttbart = None
        if fl is not None:
            flyttbart = belopp if _sant(fl, "helaKapitaletArFlyttbart") else _pengar(fl, "flyttbartBelopp", varningar)
        ut.append({"forvaltning": _t(k, "forvaltningstyp") or "", "belopp": belopp, "datum": datum,
                   "flyttbart": flyttbart, "innehav": innehav})
    return ut


def _tid(el, falt: str, enhet: str, standard: str | None = None) -> dict | None:
    n, e = _tal(_t(el, falt)), _t(el, enhet) or standard
    return {"n": n, "enhet": e} if n is not None and e in ("Dagar", "Månader") else None


def _formaner(m, varningar: set) -> list[dict]:
    """Pensionsförmåner så som bolaget har räknat fram dem."""
    return [{
        "namn": _t(f, "namn") or "", "engang": _t(f, "utbetalningstyp") == "Engång",
        "termin": _tal(_t(f, "utbetalningstermin")), "start": _t(f, "utbetalningstidpunkt/zTidpunkt"),
        "alder": _tal(_t(f, "utbetalningstidpunkt/utbetalningsalder")),
        "fast": _sant(f, "utbetalningstidpunkt/arFast") or any(_sant(p, "arFast") for p in _alla(f, "utbetalningsperiod")),
        "perioder": [{
            "typ": _t(p, "utbetalningstidstyp") or "",
            "tid": _tid(p, "utbetalningstid", "enhetForUtbetalningstid"),
            "forskjuten": _tid(p, "periodstartRelativtZ", "enhetForUtbetalningstid"),
            "belopp": [{"typ": _t(b, "formanstyp") or "", "belopp": _pengar(b, "belopp", varningar),
                        "garanterat": _pengar(b, "garanteradDelAvBelopp", varningar)}
                       for b in _alla(p, "belopp") if not _sant(b, "beloppEjBerakningsbart")]}
            for p in _alla(f, "utbetalningsperiod")]} for f in _alla(m, "forman")]


def _forsakringsbelopp(m, varningar: set) -> list[dict]:
    """Belopp vid sjukdom, dödsfall och liknande, med karens och åldersvillkor."""
    ut = []
    for f in _alla(m, "forsakringsbelopp"):
        tider = []
        for u in _alla(f, "utbetalningstid"):
            b = u.find("m:belopp", _N)
            b = etree.Element("tom") if b is None else b
            tider.append({
                "typ": _t(u, "utbetalningstidstyp") or "", "tid": _tid(u, "utbetalningstid", "enhetForUtbetalningstid"),
                "karens": "R" if (_t(u, "karenstid") or "").upper() == "R"
                          else _tid(u, "karenstid", "enhetForKarenstid", "Dagar"),
                "karens_okand": _t(u, "karenstid") is not None and _t(u, "karenstid").upper() != "R"
                                and _tid(u, "karenstid", "enhetForKarenstid", "Dagar") is None,
                "belopp": _pengar(b, "belopp", varningar), "basbelopp": _t(b, "beloppAngivetIBasbelopp"),
                "basbeloppstyp": _t(b, "typAvBasbelopp") or "", "grundbelopp": _sant(b, "arGrundbelopp"),
                "utan_premie": _sant(b, "medAvbrutenPremieinbetalning"),
                "ej_nedtrappat": _t(b, "nedtrappningshantering") == "Ej nedtrappat"})
        ut.append({"typ": _t(f, "typAvForsakringsbelopp") or "", "utbetalning": _t(f, "utbetalningstyp") or "",
                   "termin": _tal(_t(f, "utbetalningstermin")), "tider": tider,
                   "villkor": [{"typ": _t(v, "typAvAldersvillkor") or "", "alder": _tal(_t(v, "alder")),
                                "datum": _t(v, "datum")} for v in _alla(f, "alderOchTidpunktsvillkor")]})
    return ut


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
            kapital = _kapital(m, varningar)
            moment.append({
                "id": _t(m, "id") or f"nr{len(moment) + 1}",
                "namn": _t(m, "namn") or _t(m, "beskrivning") or "", "handelse": _t(m, "typAvForsakringshandelse") or "",
                "status": _t(m, "status") or "", "teckningstyp": _t(m, "teckningstyp") or "",
                "skatt": _t(m, "skattekategori") or "", "kapital": sum(k["belopp"] for k in kapital),
                "kapitaldelar": kapital, "formaner": _formaner(m, varningar),
                "belopp": _forsakringsbelopp(m, varningar),
                "skydd": [{"moment": _t(a, "aterbetalningsskyddForMomentid") or "",
                           "andel": _procent(_t(a, "delAvForsakringskapitalIProcent")),
                           "eget": _sant(a, "beskrivenSomEgetForsakringsbelopp")} for a in _alla(m, "aterbetalningsskydd")],
                "slutdatum": _t(m, "slutdatum"), "samordning": _sant(m, "endastSamordningsmoment"),
                "huvudforsakrad": _t(m, "parter/forsakradPaMoment/momentTackerHuvudforsakrad") not in ("false", "0"),
                "formansbestamd": (_t(m, "premiebestamdEllerFormansbestamd") or "").lower().startswith("förmån"),
                "premiebefrielse": m.find("m:premiebefrielse", _N) is not None,
                "loneskatt": _sant(m, "beloppAngivnaInklusiveLoneskatt"),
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
