"""Personalrapporter från arbetsgivare: tolkning av filer och jämförelse mot försäkringarna.

Rena funktioner utan databas. Kolumner som användaren inte har valt, till exempel om frånvaro, läses aldrig in.
"""
import csv
import io
import re
import zipfile
from datetime import date, datetime

from . import prognos, regler
from .regler import Fel, kr

FALT = {"idnr": "Personnummer", "namn": "Namn", "fornamn": "Förnamn", "efternamn": "Efternamn",
        "anstnr": "Anställningsnummer", "kategori": "Kategori", "fran": "Anställd från", "slut": "Anställd till",
        "lon": "Lön", "grad": "Sysselsättningsgrad (%)", "premie": "Pensionspremie per månad"}
_ORD = {"idnr": ["personnummer", "personnr", "pnr", "persnr", "personalidentitynumber", "nationalid", "ssn", "personid"],
        "namn": ["namn", "name", "fullname", "anstalld", "medarbetare", "employee", "employeename"],
        "fornamn": ["fornamn", "tilltalsnamn", "firstname", "givenname"],
        "efternamn": ["efternamn", "lastname", "surname", "familyname"],
        "anstnr": ["anstallningsnummer", "anstallningsnr", "anstnr", "employeeid", "employeenumber", "employeeno"],
        "kategori": ["kategori", "personalkategori", "befattningskategori", "category", "avtal", "kollektivavtal"],
        "fran": ["anstalldfran", "anstallningsdatum", "startdatum", "anstdatum", "anstallningsdag", "hiredate", "startdate",
                 "fromdatum"],
        "slut": ["anstalldtill", "slutdatum", "avgangsdatum", "slutdag", "avgangsdag", "enddate", "terminationdate",
                 "tomdatum"],
        "lon": ["lon", "manadslon", "grundlon", "arslon", "salary", "monthlysalary", "annualsalary", "basesalary"],
        "grad": ["sysselsattningsgrad", "tjanstgoringsgrad", "sysselsattning", "tjgrad", "fte", "grad", "workpercentage"],
        "premie": ["pensionspremie", "tjanstepensionspremie", "premie", "pensionpremium", "premium"]}
MAX_RADER = 20000


def _nyckel(text) -> str:
    s = re.sub(r"\(.*?\)", "", str(text or "")).lower().translate(str.maketrans("åäöé", "aaoe"))
    return re.sub(r"[^a-z]", "", s)


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else f"{v:.4f}".rstrip("0")
    return str(v).strip()


def las_fil(filnamn: str, innehall: bytes) -> tuple[list[str], list[dict]]:
    """Ger kolumnnamn och rader. Rubrikraden är den första rad där minst två kolumner känns igen."""
    if filnamn.lower().endswith((".xlsx", ".xlsm")):
        tabeller = _excel(innehall)
    else:
        tabeller = [_csv(innehall)]
    kanda = {o for ord_ in _ORD.values() for o in ord_}
    for tabell in tabeller:
        for i, rad in enumerate(tabell[:30]):
            if sum(_nyckel(c) in kanda for c in rad) < 2:
                continue
            rubriker = []
            for j, c in enumerate(rad):
                n = c or f"Kolumn {j + 1}"
                rubriker.append(n if n not in rubriker else f"{n} ({j + 1})")
            rader = [{"_rad": nr} | dict(zip(rubriker, r + [""] * (len(rubriker) - len(r))))
                     for nr, r in enumerate(tabell[i + 1:], i + 2) if any(r)]
            if not rader:
                raise Fel("Filen har rubriker men inga rader.")
            return rubriker, rader
    raise Fel("Rubrikraden gick inte att hitta. Filen behöver minst personnummer och namn, med rubriker.")


def _excel(innehall: bytes) -> list[list[list[str]]]:
    import openpyxl
    try:
        with zipfile.ZipFile(io.BytesIO(innehall)) as z:
            if sum(i.file_size for i in z.infolist()) > 200_000_000:
                raise Fel("Excel-filen är för stor.")
        bok = openpyxl.load_workbook(io.BytesIO(innehall), read_only=True, data_only=True)
        ut = []
        for blad in bok.worksheets:
            rader = []
            for r in blad.iter_rows(values_only=True, max_col=100):
                if len(rader) > MAX_RADER:
                    raise Fel(f"Filen har fler än {MAX_RADER} rader.")
                rader.append([_cell(v) for v in r])
            ut.append(rader)
        return ut
    except Fel:
        raise
    except Exception:
        raise Fel("Excel-filen gick inte att läsa. Är den lösenordsskyddad? Spara den utan lösenord eller som CSV.") from None


def _csv(innehall: bytes) -> list[list[str]]:
    try:
        text = innehall.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = innehall.decode("cp1252", errors="replace")
    borjan = text[:5000]
    try:
        ut = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), delimiter=max(";\t,", key=borjan.count))]
    except csv.Error:
        raise Fel("Filen gick inte att läsa som CSV.") from None
    if len(ut) > MAX_RADER:
        raise Fel(f"Filen har fler än {MAX_RADER} rader.")
    return ut


def gissa(rubriker: list[str], sparad: dict | None = None) -> dict:
    """Kolumn för varje fält. Kundens sparade val går först."""
    ut = {}
    for f in FALT:
        k = (sparad or {}).get(f)
        traff = k if k in rubriker else next((r for o in _ORD[f] for r in rubriker if _nyckel(r) == o), None)
        ut[f] = traff if traff not in ut.values() else None
    if ut["namn"] and ut["fornamn"] and ut["efternamn"]:
        ut["namn"] = None
    return ut


def lon_per_ar(rubrik: str | None) -> bool:
    return _nyckel(rubrik) in ("arslon", "annualsalary")


def tolka(rader: list[dict], kol: dict, arslon=False) -> dict:
    """Tolkar raderna. 'olast' är True när någon person inte gick att identifiera."""
    if not kol.get("idnr") or not (kol.get("namn") or (kol.get("fornamn") and kol.get("efternamn"))):
        raise Fel("Välj kolumner för personnummer och namn.")
    ut, fel, olast, sedda, trasiga = [], [], False, {}, set()

    def v(r, f):
        return r.get(kol[f], "") if kol.get(f) else ""

    for r in rader:
        try:
            idnr = regler.personnummer(re.sub(r"\.0+$", "", v(r, "idnr")))
        except Fel as e:
            olast = True
            fel.append(f"Rad {r['_rad']}: {e}")
            continue
        try:
            if idnr in sedda:
                raise Fel(f"personen finns även på rad {sedda[idnr]}. Slå ihop raderna i filen.")
            sedda[idnr] = r["_rad"]
            namn = v(r, "namn") or f"{v(r, 'fornamn')} {v(r, 'efternamn')}".strip()
            if not namn:
                raise Fel("namn saknas.")
            p = {"idnr": idnr, "namn": namn, "anstnr": v(r, "anstnr"), "kategori": v(r, "kategori"),
                 "fran": regler.datum(v(r, "fran")) if v(r, "fran") else None,
                 "slut": regler.datum(v(r, "slut")) if v(r, "slut") else None,
                 "lon": regler.till_ore(v(r, "lon")) if v(r, "lon") else None,
                 "premie": regler.till_ore(v(r, "premie")) if v(r, "premie") else None, "grad": None}
            if p["lon"] is not None and arslon:
                p["lon"] = round(p["lon"] / 12)
            if any(p[n] is not None and p[n] < 0 for n in ("lon", "premie")):
                raise Fel("beloppet är negativt.")
            if p["fran"] and p["slut"] and p["slut"] < p["fran"]:
                raise Fel("slutdatum ligger före startdatum.")
            if v(r, "grad"):
                g = regler.till_ore(v(r, "grad").replace("%", "")) / 100
                procent = "%" in v(r, "grad") or g > 1
                p["grad"] = g if procent else g * 100  # 0,8 och 1 är andelar
                if not 0 <= p["grad"] <= 150:
                    raise Fel("sysselsättningsgraden är orimlig.")
            ut.append(p)
        except Fel as e:
            trasiga.add(idnr)
            fel.append(f"Rad {r['_rad']}: {e}")
    return {"personer": [p for p in ut if p["idnr"] not in trasiga], "fel": fel, "olast": olast, "trasiga": trasiga}


def skillnader(gamla: dict[str, dict], nya: list[dict], valda: set[str], fullstandig: bool, dag: str, olast=False,
               trasiga=frozenset()) -> list[dict]:
    """Vad rapporten ändrar. gamla: idnr -> registrerad person. valda: fält som finns i filen."""
    ut = []
    for p in nya:
        g = gamla.get(p["idnr"])
        if not g:
            ut.append({"typ": "Ny", "idnr": p["idnr"], "namn": p["namn"], "person": p, "text": "Anställd " + (
                f"från {p['fran']}" if p["fran"] else "i rapporten") + (f" till {p['slut']}" if p["slut"] else "")})
            continue
        # Ett tomt fält i filen ändrar inget. Undantaget är slutdatum: den som är med i rapporten är anställd.
        ny = {f: p[f] for f in valda if p[f] not in (None, "")} | {"slut": p["slut"]}
        if "slut" not in valda and g["slut"] and g["slut"] > dag:  # känt slutdatum som filen inte säger något om
            del ny["slut"]
        andr = {f: (g[f], x) for f, x in ny.items() if g[f] != x}
        if not andr:
            ut.append({"typ": "Oförändrad", "idnr": p["idnr"], "namn": p["namn"], "person": ny, "text": ""})
            continue
        typ = "Ändrad"
        if "slut" in andr:
            typ = "Slutar" if p["slut"] else "Återanställd"
        ut.append({"typ": typ, "idnr": p["idnr"], "namn": p["namn"], "person": ny, "text": ", ".join(
            _andring(f, *x) for f, x in sorted(andr.items(), key=lambda y: list(FALT).index(y[0])))})
    if fullstandig:
        med = {p["idnr"] for p in nya} | set(trasiga)
        for idnr, g in gamla.items():
            if idnr in med or (g["slut"] and g["slut"] <= dag):
                continue
            if olast:  # personen kan finnas på en rad som inte gick att läsa
                ut.append({"typ": "Oklar", "idnr": idnr, "namn": g["namn"], "person": {},
                           "text": "Saknas i rapporten, men alla rader gick inte att läsa"})
            else:
                ut.append({"typ": "Slutar", "idnr": idnr, "namn": g["namn"], "person": {"slut": dag},
                           "text": f"Finns inte med i rapporten. Slutdatum sätts till {dag}"})
    ordning = ["Ny", "Återanställd", "Slutar", "Ändrad", "Oklar", "Oförändrad"]
    return sorted(ut, key=lambda x: (ordning.index(x["typ"]), x["namn"]))


def _andring(f, a, b) -> str:
    if f == "slut" and not b:
        return "Slutdatum tas bort"
    visa = {"lon": kr, "premie": kr, "grad": lambda x: "–" if x is None else f"{x:g} %".replace(".", ",")}.get(
        f, lambda x: x or "–")
    return f"{FALT[f].replace(' (%)', '')} {visa(a)} till {visa(b)}"


# --- Avstämning ---------------------------------------------------------------------
TOM_REGEL = {"under": 0.0, "over": 0.0, "fran_alder": 0, "till_alder": 0}


def vantad_premie(p: dict, regel: dict, dag: date) -> int | None:
    """Månadspremie i öre. Arbetsgivarens egen uppgift går före regeln. None när inget går att räkna ut."""
    if p["premie"] is not None:
        return p["premie"]
    if p["lon"] is None or not (regel["under"] or regel["over"]):
        return None
    ar = min(max(dag.year, min(prognos.BASBELOPP)), max(prognos.BASBELOPP))
    tak = prognos.BASBELOPP[ar]["Inkomstbasbelopp"] * 100 * 7.5 / 12
    return round(min(p["lon"], tak) * regel["under"] / 100 + max(0, p["lon"] - tak) * regel["over"] / 100)


def avvikelser(personer: list[dict], fors: list[dict], regel: dict, dag: date) -> list[dict]:
    """Jämför anställda med försäkringarna från bolagen. Ger en rad per person och slag av avvikelse."""
    idag, ut = dag.isoformat(), []
    per: dict[str, list] = {}
    for f in fors:
        if nr := f["detaljer"].get("forsakrad_idnr"):
            per.setdefault(nr, []).append(f)

    def lagg(typ, idnr, namn, text, varde):
        ut.append({"typ": typ, "idnr": idnr, "namn": namn, "text": text, "varde": str(varde)})

    kanda = set()
    for p in personer:
        kanda.add(p["idnr"])
        mina = per.get(p["idnr"], [])
        nummer = ", ".join(prognos.namn(f) for f in mina)
        betalas = sum(f["detaljer"].get("arspremie") or 0 for f in mina)
        okand = any(f["detaljer"].get("arspremie") is None for f in mina)
        if p["slut"] and p["slut"] <= idag:
            if betalas:
                lagg("Slutat, men premien betalas", p["idnr"], p["namn"],
                     f"Slutade {p['slut']}. {kr(round(betalas / 12))} per månad i {nummer}", p["slut"])
            continue
        if p["fran"] and p["fran"] > idag:
            continue
        f_dag = prognos.fodd(p["idnr"])
        ar = prognos.alder(f_dag, dag) // 12
        utanfor = ar < regel["fran_alder"] or (regel["till_alder"] and ar >= regel["till_alder"])
        if not mina:
            if not utanfor:
                lagg("Saknar försäkring", p["idnr"], p["namn"],
                     f"Anställd från {p['fran']}" if p["fran"] else "Ingen försäkring från bolagen", p["fran"] or "")
            continue
        vantad = None if utanfor else vantad_premie(p, regel, dag)
        if vantad is None or okand:
            continue
        faktisk = round(betalas / 12)
        if abs(faktisk - vantad) > max(5000, vantad * 0.02):
            kalla = "enligt arbetsgivaren" if p["premie"] is not None else f"enligt premieregeln på lönen {kr(p['lon'])}"
            lagg("Premien avviker", p["idnr"], p["namn"], f"{kr(faktisk)} per månad i {nummer}, men {kr(vantad)} {kalla}",
                 f"{faktisk}/{vantad}")
    for idnr, mina in per.items():
        betalas = sum(f["detaljer"].get("arspremie") or 0 for f in mina)
        if idnr not in kanda and betalas:
            lagg("Finns inte i personalrapporten", idnr, mina[0]["detaljer"]["forsakrad"],
                 f"{kr(round(betalas / 12))} per månad i " + ", ".join(prognos.namn(f) for f in mina), betalas)
    return sorted(ut, key=lambda x: (x["typ"], x["namn"]))


def mall() -> bytes:
    """Excel-mall att skicka till arbetsgivaren."""
    import openpyxl
    from openpyxl.styles import Font
    bok = openpyxl.Workbook()
    blad = bok.active
    blad.title = "Personal"
    blad.append(["Personnummer", "Förnamn", "Efternamn", "Anställningsnummer", "Kategori", "Anställningsdatum",
                 "Slutdatum", "Månadslön", "Sysselsättningsgrad", "Pensionspremie"])
    for c in blad[1]:
        c.font = Font(bold=True)
        blad.column_dimensions[c.column_letter].width = 20
    for r in range(2, 502):  # annars tappar Excel nollor och bindestreck
        blad.cell(r, 1).number_format = "@"
    blad.freeze_panes = "A2"
    ut = io.BytesIO()
    bok.save(ut)
    return ut.getvalue()
