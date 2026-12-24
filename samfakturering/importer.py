"""Läser premieunderlag från PDF, CSV och XLSX till ett gemensamt radformat."""
import csv
import io
import re
from dataclasses import dataclass, field

import openpyxl
import pdfplumber

from .values import format_orgnr, is_blank, parse_date, parse_number, text, to_ore, valid_orgnr

FIELDS = {
    "customer": "Kund",
    "customer_orgnr": "Org.nr",
    "address": "Adress",
    "postal": "Postadress",
    "email": "E-post",
    "insurer": "Försäkringsbolag",
    "policy_no": "Försäkringsnr",
    "insurance_type": "Försäkring",
    "period_start": "Period från",
    "period_end": "Period till",
    "amount": "Belopp",
    "vat_rate": "Moms %",
    "commission_pct": "Provision %",
    "commission_amount": "Provision kr",
    "due_date": "Bolagets förfallodag",
    "reference": "Bolagets fakturanr",
    "currency": "Valuta",
}
DATES = ("period_start", "period_end", "due_date")

# Kolumnrubriker som känns igen. Tidigare alias går före senare.
ALIASES = {
    "customer": ["försäkringstagare", "kundnamn", "kund", "företagsnamn", "företag", "klient",
                 "policyholder", "customer", "customername", "client", "namn", "name"],
    "customer_orgnr": ["organisationsnummer", "orgnr", "orgnummer", "kundorgnr", "personnummer",
                       "persorgnr", "orgpersnr", "personorgnr", "orgno", "registrationnumber"],
    "address": ["adress", "gatuadress", "fakturaadress", "address", "street"],
    "postal": ["postadress", "postnummerort", "postnrort", "ort", "city"],
    "email": ["epost", "epostadress", "mail", "email", "fakturaepost"],
    "insurer": ["försäkringsbolag", "försäkringsgivare", "bolag", "insurer", "insurancecompany", "carrier"],
    "policy_no": ["försäkringsnummer", "försäkringsnr", "försnr", "policynummer", "policynr", "avtalsnummer",
                  "avtalsnr", "policynumber", "policyno", "policy"],
    "insurance_type": ["försäkringstyp", "försäkring", "produkt", "försäkringsslag", "beskrivning",
                       "benämning", "avser", "product", "insurancetype", "description"],
    "period_start": ["periodfrån", "periodfrom", "startdatum", "from", "från", "fom", "begynnelsedag",
                     "gällerfrån", "periodstart", "startdate"],
    "period_end": ["periodtill", "periodtom", "slutdatum", "tom", "till", "to", "gällertill",
                   "periodslut", "periodend", "enddate"],
    "amount": ["attbetala", "beloppinklmoms", "belopp", "bruttopremie", "premie", "premiebelopp", "totalpremie",
               "summa", "totalt", "årspremie", "amount", "premium", "grosspremium", "total"],
    "vat_rate": ["momssats", "moms%", "vatrate", "vat%"],
    "commission_pct": ["provision%", "provisionsprocent", "provisionssats", "courtage%", "commission%",
                       "commissionrate"],
    "commission_amount": ["provisionsbelopp", "provisionkr", "courtage", "provision", "commission",
                          "commissionamount"],
    "due_date": ["förfallodatum", "förfallodag", "förfaller", "betalasenast", "duedate"],
    "reference": ["fakturanummer", "fakturanr", "avinummer", "avinr", "faktura", "invoicenumber", "invoiceno",
                  "referens"],
    "currency": ["valuta", "currency"],
}
INSURERS = ["If Skadeförsäkring", "Trygg-Hansa", "Länsförsäkringar", "Folksam", "Moderna Försäkringar",
            "Gjensidige", "Dina Försäkringar", "Protector Försäkring", "Svedea", "Euro Accident", "Zurich",
            "Chubb", "AIG", "Allianz", "Brandkontoret", "Skandia", "HDI", "QBE"]
SUM_ROW = re.compile(r"^(summa|delsumma|total|totalt|att betala)\b", re.I)


class FileError(ValueError):
    """Filen kunde inte läsas; meddelandet visas för användaren."""


@dataclass
class Table:
    name: str
    headers: list[str]
    rows: list[list]
    defaults: dict = field(default_factory=dict)   # dokumentgemensamma uppgifter (PDF)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ParsedFile:
    tables: list[Table] = field(default_factory=list)  # kräver kolumnmappning
    rows: list[dict] = field(default_factory=list)     # färdiga rader (PDF utan tabell)
    total: object = None                               # PDF: dokumentets "att betala"


def norm(header) -> str:
    s = re.sub(r"[^a-zåäö0-9%]", "", text(header).lower().replace("procent)", "%)"))
    return re.sub(r"(?<=.)sek$", "", s)


def suggest_mapping(headers: list[str]) -> dict[str, int]:
    normed = [norm(h) for h in headers]
    mapping, used = {}, set()
    for fld, aliases in ALIASES.items():
        for a in aliases:
            idx = next((i for i, h in enumerate(normed) if h == a and i not in used), None)
            if idx is not None:
                mapping[fld] = idx
                used.add(idx)
                break
    return mapping


def refine_mapping(mapping: dict, headers: list, rows: list) -> dict:
    """En kolumn som bara heter "Provision" kan vara procent eller kronor."""
    i = mapping.get("commission_amount")
    if i is not None and "commission_pct" not in mapping and norm(headers[i]) in (
            "provision", "courtage", "commission"):
        cells = [r[i] for r in rows if i < len(r) and not is_blank(r[i])]
        nums = [parse_number(c, thousands=False) for c in cells]
        if cells and (any("%" in str(c) for c in cells) or all(n is not None and 0 <= n <= 100 for n in nums)):
            mapping = {**mapping, "commission_pct": i}
            del mapping["commission_amount"]
    return mapping


def _find_header(grid: list[list]) -> int | None:
    best, best_score = None, 1
    for i, row in enumerate(grid[:30]):
        score = len(suggest_mapping([text(c) for c in row]))
        if score > best_score:
            best, best_score = i, score
    return best


def _table_from_grid(name: str, grid: list[list]) -> Table | None:
    grid = [r for r in grid if any(not is_blank(c) for c in r)]
    if len(grid) < 2:
        return None
    h = _find_header(grid) or 0     # okända rubriker: anta första raden, användaren mappar själv
    headers = [text(c) or f"Kolumn {i + 1}" for i, c in enumerate(grid[h])]
    return Table(name, headers, grid[h + 1:])


# ---------- CSV / XLSX ----------

def read_csv(data: bytes, name: str) -> ParsedFile:
    encodings = ["utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig", "cp1252", "latin-1"]
    for enc in encodings:
        try:
            content = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise FileError("Filens teckenkodning kunde inte läsas.")
    best = None
    for delim in ";\t,|":           # välj den avgränsare som ger flest igenkända rubriker
        try:
            grid = list(csv.reader(io.StringIO(content, newline=""), delimiter=delim))
        except csv.Error:
            continue
        h = _find_header(grid)
        score = (len(suggest_mapping([text(c) for c in grid[h]])) if h is not None else 0,
                 max((len(r) for r in grid[:10]), default=0))
        if best is None or score > best[0]:
            best = (score, grid)
    table = _table_from_grid(name, best[1]) if best else None
    if not table:
        raise FileError("Filen innehåller inga datarader.")
    return ParsedFile(tables=[table])


def read_xlsx(data: bytes, name: str) -> ParsedFile:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as e:
        raise FileError("Filen är inte en giltig XLSX-fil (eller är lösenordsskyddad).") from e
    tables = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        grid = [[f"{c.value * 100:.10g}%" if isinstance(c.value, (int, float)) and "%" in (c.number_format or "")
                 else c.value for c in row] for row in ws.iter_rows()]
        if t := _table_from_grid(f"{name} – {ws.title}", grid):
            tables.append(t)
    recognised = [t for t in tables if len(suggest_mapping(t.headers)) >= 2]
    if not tables:
        raise FileError("Arbetsboken innehåller inga datarader.")
    return ParsedFile(tables=recognised or tables[:1])


# ---------- PDF ----------

DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4}|\d{1,2} [a-zåäö]{3,9} \d{4})"
AMOUNT = r"[-−]?(?:\d{1,3}(?:[ \u00a0.]\d{3})+|\d+)(?:[,.]\d{2})?(?!\d)"
NEXT_LABEL = r"(?=\s+(?:org\.?\s?n|person|försäkringsn|försnr|period|adress|kundn|faktura|ocr|förfallo|bankgiro)|$)"


def _labelled(txt: str, labels: str, value: str) -> str:
    m = re.search(rf"(?im)^.*?\b(?:{labels})\b\.?[ \t]*:?[ \t]*\n?[ \t]*({value})", txt)
    return m[1].strip() if m else ""


def _pdf_total(txt: str):
    lines = txt.splitlines()
    for label in (r"(?:summa|totalt|belopp)\s+att betala", r"att betala", r"(?:total\s*)?(?:brutto)?premie(?:belopp)?",
                  r"totalt|summa"):
        for i, line in enumerate(lines):
            m = re.search(rf"(?i)\b(?:{label})\b(.*)", line)
            if not m:
                continue
            found = re.findall(AMOUNT, re.sub(DATE, " ", m[1], flags=re.I))
            if not found and i + 1 < len(lines):
                nxt = re.sub(DATE, " ", lines[i + 1], flags=re.I)
                # Nästa rad används bara om den enbart består av belopp
                if re.fullmatch(rf"(?i)\s*(?:{AMOUNT}\s*(?:kr|sek)?\s*)+", nxt):
                    found = re.findall(AMOUNT, nxt)
            if found and (n := parse_number(found[-1])) is not None:
                return n
    return None


def _pdf_fields(txt: str) -> dict:
    row = {}
    row["customer"] = _labelled(txt, "försäkringstagare|kundnamn|kund|faktureras", rf"[^\n:]{{2,80}}?{NEXT_LABEL}")
    orgnrs = [format_orgnr(o) for o in re.findall(r"\b(?:16)?\d{6}-\d{4}\b", txt)]
    # Försäkringsbolagens egna org.nr börjar normalt på 502 eller 516
    row["customer_orgnr"] = next((o for o in orgnrs if valid_orgnr(o) and o[:3] not in ("502", "516")), "")
    pol = r"(?=[A-ZÅÄÖ0-9./-]*\d)[A-ZÅÄÖ0-9][A-ZÅÄÖ0-9./-]{3,}"
    row["policy_no"] = _labelled(txt, r"försäkringsnummer|försäkringsnr|försnr|policynummer|avtalsnummer|avtalsnr", pol)
    row["insurance_type"] = _labelled(txt, r"försäkringstyp|försäkringsslag|produkt|avser", r"[^\n:]{2,60}?" + NEXT_LABEL)
    row["reference"] = _labelled(txt, r"fakturanummer|fakturanr|avinummer|avinr", r"[A-Z0-9-]*\d[A-Z0-9-]*")
    row["due_date"] = parse_date(_labelled(txt, r"förfallodatum|förfallodag|betalas senast|att betala senast", DATE))
    if m := re.search(rf"(?i)({DATE})\s*(?:-|–|—|till|t\.?o\.?m\.?)\s*({DATE})", txt):
        row["period_start"], row["period_end"] = parse_date(m[1]), parse_date(m[2])
    hits = [(m.start(), n) for n in INSURERS if (m := re.search(rf"\b{re.escape(n)}\b", txt))]
    row["insurer"] = min(hits)[1] if hits else ""
    return row


def read_pdf(data: bytes, name: str) -> ParsedFile:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            texts, grids = [], []
            for page in pdf.pages:
                texts.append(page.extract_text() or "")
                grids += page.extract_tables()
    except Exception as e:
        raise FileError("PDF-filen kunde inte öppnas (skadad eller lösenordsskyddad).") from e
    txt = "\n".join(texts)
    if len(txt.strip()) < 20:
        raise FileError("PDF-filen saknar läsbar text och är troligen inskannad. "
                           "Be om en digital PDF, eller lägg in raden manuellt nedan.")
    fields, total = _pdf_fields(txt), _pdf_total(txt)
    tables: list[Table] = []
    for grid in grids:
        grid = [r for r in grid if any(not is_blank(c) for c in r)]
        h = _find_header(grid)
        mapping = suggest_mapping([text(c) for c in grid[h]]) if h is not None else {}
        if "amount" in mapping and mapping.keys() & {"policy_no", "insurance_type", "customer"}:
            t = _table_from_grid(name, grid)
            if t and tables and tables[-1].headers == t.headers:
                tables[-1].rows += t.rows
            elif t:
                tables.append(t)
        elif tables and h is None and grid and len(grid[0]) == len(tables[-1].headers):
            tables[-1].rows += grid             # tabellen fortsätter på nästa sida
    if tables:
        for t in tables:
            t.defaults = fields
        return ParsedFile(tables=tables, total=total)
    notes = ["Tolkad från PDF-text – kontrollera"]
    policies = set(re.findall(r"(?i)försäkrings(?:nummer|nr)\.?\s*:?\s*([A-Z0-9-]*\d[A-Z0-9-]*)", txt))
    if len(policies) > 1:
        notes.append("Flera försäkringsnummer i dokumentet, bara totalen lästes")
    return ParsedFile(rows=[{**empty_row(), **fields, "amount": total, "note": "; ".join(notes)}], total=total)


def read_file(name: str, data: bytes) -> ParsedFile:
    ext = name.lower().rsplit(".", 1)[-1]
    readers = {"csv": read_csv, "xlsx": read_xlsx, "pdf": read_pdf}
    if ext not in readers:
        raise FileError("Filtypen stöds inte. Använd PDF, CSV eller XLSX.")
    if not data:
        raise FileError("Filen är tom.")
    return readers[ext](data, name)


# ---------- Rader ----------

def empty_row() -> dict:
    row = {f: "" for f in FIELDS}
    row.update({f: None for f in (*DATES, "amount", "vat_rate", "commission_pct", "commission_amount")})
    row.update(currency="SEK", note="")
    return row


def rows_from_table(table: Table, mapping: dict[str, int]) -> tuple[list[dict], int]:
    """Returnerar (rader, antal överhoppade summeringsrader)."""
    out, skipped = [], 0
    for raw in table.rows:
        get = lambda f: raw[mapping[f]] if f in mapping and mapping[f] < len(raw) else None
        ident = [text(get(f)) for f in ("customer", "policy_no", "insurer", "insurance_type")]
        first = next((text(c) for c in raw if not is_blank(c)), "")
        if SUM_ROW.match(first) and sum(bool(x) for x in ident) <= 1:
            skipped += 1
            continue
        row, notes = empty_row(), []
        for f in FIELDS:
            v = get(f)
            if is_blank(v):
                if table.defaults.get(f):
                    row[f] = table.defaults[f]
                continue
            if f in DATES:
                row[f] = parse_date(v)
            elif f == "amount" or f == "commission_amount":
                row[f] = parse_number(v)
            elif f in ("vat_rate", "commission_pct"):
                row[f] = parse_number(v, thousands=False)
            else:
                row[f] = format_orgnr(v) if f == "customer_orgnr" else text(v)
            if row[f] is None:
                notes.append(f"{FIELDS[f]}: kunde inte tolka ”{text(v)}”")
        if row["amount"] is None and not any(ident):
            continue
        row["currency"] = {"KR": "SEK"}.get(row["currency"].upper(), row["currency"].upper())
        row["note"] = "; ".join(notes)
        out.append(row)
    return out, skipped


def validate(row: dict) -> tuple[list[str], list[str]]:
    """Returnerar (fel som stoppar import, varningar)."""
    errors, warnings = [], []
    for f in ("customer", "insurer"):
        if is_blank(row.get(f)):
            errors.append(f"{FIELDS[f]} saknas")
    amount = row.get("amount")
    if is_blank(amount) or to_ore(amount) == 0:
        errors.append("Belopp saknas eller är noll")
    if (text(row.get("currency")) or "SEK").upper() != "SEK":
        errors.append("Endast SEK stöds")
    if not is_blank(row.get("vat_rate")) and float(row["vat_rate"]) not in (0, 6, 12, 25):
        errors.append("Momssatsen måste vara 0, 6, 12 eller 25 %")
    if not is_blank(row.get("commission_pct")) and not 0 <= float(row["commission_pct"]) <= 100:
        errors.append("Provisionen måste vara 0–100 %")
    ca = row.get("commission_amount")
    if not is_blank(ca) and not is_blank(amount) and not (
            abs(float(ca)) <= abs(float(amount)) and float(ca) * float(amount) >= 0):
        errors.append("Provisionen är större än beloppet eller har fel tecken")
    start, end = parse_date(row.get("period_start")), parse_date(row.get("period_end"))
    if start and end and end < start:
        errors.append("Perioden slutar före den börjar")
    orgnr = format_orgnr(row.get("customer_orgnr"))
    if not orgnr:
        warnings.append("Org.nr saknas – kunden matchas på namn")
    elif not valid_orgnr(orgnr):
        warnings.append(f"Org.nr {orgnr} har fel kontrollsiffra eller format")
    if is_blank(row.get("policy_no")):
        warnings.append("Försäkringsnr saknas")
    return errors, warnings
