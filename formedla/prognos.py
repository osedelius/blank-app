"""Prognoser ur MIS Life-uppgifter. Rena funktioner utan databas eller gränssnitt.

Belopp är i öre och före skatt. Det som inte går att tolka säkert räknas inte med, utan hamnar i noter.
"""
import calendar
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

FORTSATT, UTAN, HITTILLS = "Fortsatt premieinbetalning", "Utan fortsatt premieinbetalning", "Hittills intjänat"
# Saknas det valda underlaget används nästa, som aldrig bygger på fler premier.
UNDERLAG = {FORTSATT: [FORTSATT, UTAN, HITTILLS], UTAN: [UTAN, HITTILLS], HITTILLS: [HITTILLS]}
# Fastställda av regeringen, i kronor per år.
BASBELOPP = {2026: {"Prisbasbelopp": 59200, "Förhöjt prisbasbelopp": 60500, "Inkomstbasbelopp": 83400},
             2027: {"Prisbasbelopp": 59600, "Förhöjt prisbasbelopp": 60900, "Inkomstbasbelopp": 86600}}
SJUK = {"SJUKFALL", "OLYCKSFALL/SJUKFALL"}
VID_HANDELSE = {"DIAGNOS": "Vid diagnos", "OLYCKSFALL": "Vid olycksfall"}


# --- Datum ------------------------------------------------------------------------
def plus(d: date, tid: dict | None) -> date:
    """Lägger till {n, enhet}. Den sista i månaden stannar på månadens sista dag."""
    if not tid:
        return d
    if tid["enhet"] == "Dagar":
        return d + timedelta(days=min(tid["n"], 80000))
    m = d.year * 12 + d.month - 1 + min(tid["n"], 2400)
    ar, man = divmod(m, 12)
    return date(ar, man + 1, min(d.day, calendar.monthrange(ar, man + 1)[1]))


def manader(n: int) -> dict:
    return {"n": n, "enhet": "Månader"}


def fodd(idnr: str | None, uppgift: str | None = None) -> date | None:
    """Födelsedag ur filens uppgift eller personnumret. Samordningsnummer har 60 tillagt på dagen."""
    try:
        if uppgift:
            return date.fromisoformat(uppgift)
        s = re.sub(r"\D", "", idnr or "")
        dag = int(s[6:8])
        return date(int(s[:4]), int(s[4:6]), dag - 60 if dag > 60 else dag)
    except ValueError:
        return None


def alder(f: date, d: date) -> int:
    """Ålder i hela månader."""
    return (d.year - f.year) * 12 + d.month - f.month - (d.day < f.day)


def _datum(text) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


# --- Gemensamt --------------------------------------------------------------------
def har_underlag(f: dict) -> bool:
    """Finns de uppgifter som prognoserna behöver? Äldre inläsningar saknar dem."""
    d = f["detaljer"]
    return bool(d.get("uppdaterad")) and all("formaner" in m for m in d["moment"])


def namn(f: dict) -> str:
    return f"{f['bolag']} {f['nummer']}"


def _moment(f: dict, dag: date, handelser) -> list[dict]:
    """Moment som gäller för den försäkrade på dagen."""
    return [m for m in f["detaljer"]["moment"]
            if m["handelse"] in handelser and m["status"] not in ("Slutbetald", "Nyteckning") and m["huvudforsakrad"]
            and not m["samordning"] and not ((s := _datum(m["slutdatum"])) and s <= dag)]


def summa(poster: list[dict], dag: date) -> int:
    """Månadsbelopp en viss dag. Slutdagen räknas inte med."""
    return sum(p["manad"] for p in poster if p["fran"] <= dag and (p["till"] is None or dag < p["till"]))


def pension(fors: list[dict], f_dag: date, underlag: str, dag: date) -> dict:
    lopande, engang, noter = [], [], []
    for f in fors:
        n = namn(f)
        for m in _moment(f, dag, {"LIVSFALL"}):
            if not m["formaner"]:
                noter.append(f"{n}: bolaget har inte lämnat någon pensionsprognos.")
            if len({x["start"] or x["alder"] for x in m["formaner"]}) > 1:
                noter.append(f"{n}: flera förmåner med olika start läggs ihop. Kontrollera att de inte är alternativ "
                             "till varandra.")
            for x in m["formaner"]:
                z = _datum(x["start"]) or (plus(f_dag, manader(x["alder"])) if x["alder"] is not None else None)
                if not z:
                    noter.append(f"{n}: startdatum för pensionen saknas.")
                    continue
                for p in x["perioder"]:
                    finns = {b["typ"]: b for b in p["belopp"] if b["belopp"] is not None}
                    b = next((finns[u] for u in UNDERLAG[underlag] if u in finns), finns.get(""))
                    if not b:
                        noter.append(f"{n}: inget belopp finns för ”{underlag.lower()}”.")
                        continue
                    start = plus(z, p["forskjuten"])
                    post = {"namn": n, "id": f["id"], "fran": start, "underlag": b["typ"] or "Anges inte"}
                    if x["engang"] or p["typ"] in ("Engång", "Engångs"):
                        engang.append(post | {"belopp": b["belopp"]})
                        continue
                    if not x["termin"] or x["termin"] < 1:
                        noter.append(f"{n}: det framgår inte hur ofta pensionen betalas ut.")
                        continue
                    # Tiden räknas från pensionens start, även när perioden börjar senare.
                    if p["typ"] == "Livsvarig":
                        till = None
                    elif p["tid"]:
                        till = plus(z, p["tid"])
                    elif p["typ"] == "Maximering före 65":
                        till = plus(f_dag, manader(65 * 12))
                    else:
                        noter.append(f"{n}: utbetalningstiden framgår inte.")
                        continue
                    if till and till <= start:
                        noter.append(f"{n}: utbetalningen slutar innan den börjar.")
                        continue
                    lopande.append(post | {"till": till, "manad": round(b["belopp"] / x["termin"]),
                                           "garanterat": round(b["garanterat"] / x["termin"])
                                           if b["garanterat"] is not None else None})
    return {"lopande": lopande, "engang": engang, "noter": list(dict.fromkeys(noter))}


# --- Pension: simulering ------------------------------------------------------------
def simulerbar(f: dict, dag: date) -> str | None:
    """None om försäkringen kan simuleras, annars orsaken."""
    m = _moment(f, dag, {"LIVSFALL"})
    if not m:
        return "har ingen pensionsdel"
    if any(x["status"] in ("Under utbetalning", "Pausad utbetalning") for x in m):
        return "betalas redan ut"
    if any(x["formansbestamd"] for x in m):
        return "är förmånsbestämd"
    if any(y["fast"] for x in m for y in x["formaner"]):
        return "har fast utbetalning"
    if not any(x["kapital"] for x in m) and not f["detaljer"]["arspremie"]:
        return "saknar både kapital och premie"
    return None


def kapital_nu(fors: list[dict], dag: date) -> int:
    return sum(m["kapital"] for f in fors for m in _moment(f, dag, {"LIVSFALL"}))


def simulera(kapital: int, premie_ar: int, dag: date, uttag: date, ar: int, avkastning: float, avgift: float) -> dict:
    """Kapitalet växer till uttaget och betalas sedan ut med lika stora belopp. Räntor i procent per år."""
    n = max(0, alder(dag, uttag))
    i = ((1 + avkastning / 100) * (1 - avgift / 100)) ** (1 / 12) - 1
    fv = (1 + i) ** n
    vid = kapital * fv + premie_ar / 12 * (n if abs(i) < 1e-12 else (fv - 1) / i)
    u = ar * 12
    manad = vid / u if abs(i) < 1e-12 else vid * i / (1 - (1 + i) ** -u)
    start = max(dag, uttag)
    return {"kapital": round(vid), "manad": round(manad), "fran": start, "till": plus(start, manader(u))}


# --- Försäkringsbelopp: sjukdom och dödsfall ---------------------------------------------
def _uppfyllt(villkor: list[dict], f_dag: date, dag: date) -> tuple[bool, date | None]:
    """Gäller beloppet på dagen, och till vilken dag? Alla villkor ska vara uppfyllda."""
    galler, slut = True, None
    for v in villkor:
        g = _datum(v["datum"]) or (plus(f_dag, manader(v["alder"])) if v["alder"] is not None else None)
        if not g:
            continue
        if v["typ"] == "Under ålder":
            galler &= dag < g
            slut = min(slut or g, g)
        elif v["typ"] == "Över ålder":
            galler &= dag >= g
    return galler, slut


def _varde(t: dict, dag: date) -> int | None:
    if t["belopp"] is not None:
        return t["belopp"]
    try:
        antal = Decimal(t["basbelopp"])
        return round(antal * BASBELOPP[min(max(dag.year, min(BASBELOPP)), max(BASBELOPP))][t["basbeloppstyp"]] * 100)
    except (TypeError, InvalidOperation, KeyError):
        return None


def _belopp(f: dict, m: dict, f_dag: date, dag: date, noter: list):
    """Ger (försäkringsbelopp, tid, belopp i öre, är engångsbelopp, slutdag enligt villkor) för det som gäller."""
    n = f"{namn(f)}, {m['namn'] or m['handelse'].capitalize()}"
    if m["loneskatt"]:
        noter.append(f"{n}: beloppet är angivet inklusive löneskatt. Mottagaren får mindre.")
    betalas = m["status"] != "Fribrev" and f["detaljer"]["premiestatus"] not in ("Avslutad", "Vilande")
    for b in m["belopp"]:
        galler, slut = _uppfyllt(b["villkor"], f_dag, dag)
        if not galler:
            noter.append(f"{n}: gäller inte vid kundens ålder.")
            continue
        # Samma skydd kan anges både med och utan fortsatta premier.
        valda = [t for t in b["tider"] if t["utan_premie"] != betalas] or b["tider"]
        if not valda:
            noter.append(f"{n}: belopp saknas.")
        for t in valda:
            v = _varde(t, dag)
            if v is None:
                noter.append(f"{n}: beloppet går inte att räkna fram.")
                continue
            if t["utan_premie"] and betalas:
                noter.append(f"{n}: beloppet gäller om premierna upphör.")
            if t["grundbelopp"]:
                noter.append(f"{n}: grundbelopp. Ersättningen beror på vilka förmånstagare som finns.")
            if t["ej_nedtrappat"]:
                noter.append(f"{n}: beloppet kan vara nedtrappat på grund av ålder.")
            engang = b["utbetalning"] == "Engång" or t["typ"] == "Engång" or (
                not b["utbetalning"] and not t["typ"] and b["typ"] == "Dödsfallskapital")
            if not engang:
                if not b["termin"] or b["termin"] < 1:
                    noter.append(f"{n}: det framgår inte hur ofta ersättningen betalas ut.")
                    continue
                v = round(v / b["termin"])
            yield b, t, v, engang, slut


def _lopande(f: dict, m: dict, t: dict, v: int, start: date, tak: date | None, noter: list, rslut: date | None = None):
    n = f"{namn(f)}, {m['namn'] or m['handelse'].capitalize()}"
    if t["typ"] == "Till R-karens" and rslut:
        till = rslut
    elif t["tid"]:
        till = plus(start, t["tid"])
    elif t["typ"] in ("Ej temporär", "Livsvarig") or tak:
        till = None
    else:
        noter.append(f"{n}: utbetalningstiden framgår inte. {v // 100} kr per månad räknas inte med.")
        return None
    till = min((d for d in (till, tak) if d), default=None)
    if till and till <= start:
        return None
    return {"namn": n, "id": f["id"], "fran": start, "till": till, "manad": v}


def sjuk(fors: list[dict], f_dag: date, dag: date, rorlig: int = 12) -> dict:
    """Ersättning om kunden blir helt arbetsoförmögen på dagen och förblir det."""
    lopande, engang, noter, befrielse, har_r = [], [], [], [], False
    for f in fors:
        if any(m["premiebefrielse"] for m in _moment(f, dag, {m["handelse"] for m in f["detaljer"]["moment"]})):
            befrielse.append(namn(f))
        for m in _moment(f, dag, SJUK | set(VID_HANDELSE)):
            if m["handelse"] in SJUK and not m["belopp"] and not m["premiebefrielse"]:
                noter.append(f"{namn(f)}, {m['namn'] or 'Sjukfall'}: belopp saknas.")
            for b, t, v, ar_engang, tak in _belopp(f, m, f_dag, dag, noter):
                n = f"{namn(f)}, {m['namn'] or m['handelse'].capitalize()}"
                if ar_engang or m["handelse"] in VID_HANDELSE:
                    engang.append({"namn": n, "vad": b["typ"] or "Engångsbelopp", "belopp": v,
                                   "nar": VID_HANDELSE.get(m["handelse"], "Vid sjukdom eller olycksfall"),
                                   "form": "Engångsbelopp" if ar_engang else "Per månad"})
                    continue
                if t["karens_okand"]:
                    noter.append(f"{n}: karenstiden går inte att tolka. {v // 100} kr per månad räknas inte med.")
                    continue
                r = plus(dag, manader(rorlig))
                har_r |= t["karens"] == "R" or t["typ"] == "Till R-karens"
                if t["karens"] is None:
                    noter.append(f"{n}: karens anges inte. Ersättningen räknas från första dagen.")
                p = _lopande(f, m, t, v, r if t["karens"] == "R" else plus(dag, t["karens"]), tak, noter, r)
                if p:
                    lopande.append(p)
    return {"lopande": lopande, "engang": engang, "premiebefrielse": befrielse, "rorlig": har_r,
            "noter": list(dict.fromkeys(noter))}


def efterlevande(fors: list[dict], f_dag: date, dag: date) -> dict:
    """Vad som betalas ut om kunden dör på dagen."""
    lopande, engang, skydd, noter, utan = [], [], [], [], []
    for f in fors:
        alla = f["detaljer"]["moment"]
        liv = _moment(f, dag, {"LIVSFALL"})
        skyddade = {}
        for m in alla:
            if m["handelse"] == "DÖDSFALL" and m not in _moment(f, dag, {"DÖDSFALL"}):
                continue
            for s in m["skydd"]:
                if s["eget"]:  # beskrivs av momentets försäkringsbelopp
                    if m["handelse"] != "DÖDSFALL":
                        noter.append(f"{namn(f)}: återbetalningsskyddets belopp framgår inte.")
                    skyddade.setdefault(s["moment"] or m["id"], None)
                    if not s["moment"]:
                        skyddade.update({x["id"]: None for x in liv if len(liv) == 1})
                    continue
                mal = next((x for x in alla if s["moment"] and x["id"] == s["moment"]), None)
                if not mal and not s["moment"]:
                    mal = m if m["handelse"] == "LIVSFALL" else liv[0] if len(liv) == 1 else None
                andel = 100.0 if s["andel"] is None else s["andel"]
                if not mal or not 1 < andel <= 101:
                    noter.append(f"{namn(f)}: återbetalningsskyddets omfattning går inte att tolka.")
                    continue
                if mal["id"] in skyddade:
                    continue
                skyddade[mal["id"]] = None
                if mal["kapital"]:
                    skydd.append({"namn": namn(f), "id": f["id"], "vad": "Återbetalningsskydd",
                                  "belopp": round(mal["kapital"] * andel / 100),
                                  "till": m["formanstagare"] or mal["formanstagare"] or "Anges inte"})
        if any(m["kapital"] and m["id"] not in skyddade for m in liv):
            utan.append({"namn": namn(f), "belopp": sum(m["kapital"] for m in liv if m["id"] not in skyddade)})
        for m in _moment(f, dag, {"DÖDSFALL"}):
            if not m["belopp"] and not m["skydd"]:
                noter.append(f"{namn(f)}, {m['namn'] or 'Dödsfall'}: belopp saknas.")
            # Åldersvillkor avgör om skyddet gäller vid dödsfallet, inte hur länge det betalas.
            for b, t, v, ar_engang, _ in _belopp(f, m, f_dag, dag, noter):
                ft = m["formanstagare"] or "Anges inte"
                if ar_engang:
                    engang.append({"namn": namn(f), "id": f["id"], "vad": b["typ"] or m["namn"] or "Dödsfallskapital",
                                   "belopp": v, "till": ft})
                elif p := _lopande(f, m, t, v, dag, None, noter):
                    lopande.append(p | {"mottagare": ft})
    return {"lopande": lopande, "engang": engang, "skydd": skydd, "utan": utan, "noter": list(dict.fromkeys(noter))}


# --- Kapital ----------------------------------------------------------------------
def kapital(fors: list[dict]) -> dict:
    """Alla innehav. Bolagets totalvärde gäller, så skillnaden mot innehaven visas på en egen rad."""
    rader, delar = [], []
    for f in fors:
        for m in f["detaljer"]["moment"]:
            for k in m["kapitaldelar"]:
                delar.append(k)
                bas = {"forsakring": namn(f), "forvaltning": k["forvaltning"] or "Anges inte", "typ": "", "isin": "", "antal": "",
                       "avgift": None, "premieandel": None, "utveckling": None, "datum": k["datum"]}
                for i in k["innehav"]:
                    if i["varde"] is None:
                        continue
                    rader.append(bas | {
                        "namn": i["namn"], "typ": i["typ"], "isin": i["isin"], "antal": i["antal"], "varde": i["varde"], "avgift": i["avgift"],
                        "premieandel": i["premieandel"], "datum": i["datum"] or k["datum"],
                        "utveckling": i["varde"] - i["anskaffning"] if i["anskaffning"] is not None else None})
                rest = k["belopp"] - sum(i["varde"] or 0 for i in k["innehav"])
                if abs(rest) >= 100:
                    text = ("Skillnad mot bolagets totalvärde" if k["innehav"] else
                            "Traditionell förvaltning" if k["forvaltning"] == "Trad" else "Innehav anges inte")
                    rader.append(bas | {"namn": text, "varde": rest})
    total = sum(r["varde"] for r in rader)
    for r in rader:
        r["andel"] = r["varde"] / total * 100 if total else 0
    med = [r for r in rader if r["avgift"] is not None]
    kand = sum(r["varde"] for r in med)
    fl = [k["flyttbart"] for k in delar if k["flyttbart"] is not None]
    return {"rader": sorted(rader, key=lambda r: -r["varde"]), "total": total,
            "avgift": sum(r["varde"] * r["avgift"] for r in med) / kand if kand else None,
            "avgift_tackning": kand / total * 100 if total else 0,
            "flyttbart": sum(fl) if fl else None, "flytt_okand": len(delar) - len(fl)}
