"""Tolkning och formatering av svenska belopp, datum och identiteter.

Belopp hanteras som Decimal vid import och som heltal i öre i databasen.
"""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MONTHS = {m: i for i, names in enumerate(
    [("januari", "jan"), ("februari", "feb"), ("mars", "mar"), ("april", "apr"), ("maj",),
     ("juni", "jun"), ("juli", "jul"), ("augusti", "aug"), ("september", "sep", "sept"),
     ("oktober", "okt"), ("november", "nov"), ("december", "dec")], 1) for m in names}


def is_blank(v) -> bool:
    return v is None or v != v or str(v).strip() in ("", "NaT", "None", "nan")


def parse_number(v, thousands=True) -> Decimal | None:
    """Tolka ett tal. Med thousands=True läses "1.234" och "1,234" som 1234
    (belopp har högst två decimaler); för procentsatser används False."""
    if is_blank(v) or isinstance(v, (bool, date)):
        return None
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
        return d if d.is_finite() else None
    s = str(v).strip().lower().replace("−", "-").replace("–", "-")
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"(sek|kr\.?|%|:-)", "", s)
    s = re.sub(r"[\s']", "", s)
    if s.endswith("-"):
        s = "-" + s[:-1]
    if not re.fullmatch(r"[-+]?[\d.,]*\d[.,]?", s):
        return None
    s = s.rstrip(".,")
    if "," in s and "." in s:
        dec = max(",", ".", key=s.rfind)
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        grouped = all(len(p) == 3 for p in parts[1:])
        if len(parts) > 2 or (thousands and grouped):
            if not grouped:
                return None
            s = "".join(parts)
        else:
            s = ".".join(parts)
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if negative else d


def parse_date(v) -> date | None:
    if is_blank(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = re.sub(r"\.0$", "", str(v).strip().lower())
    s = re.sub(r"[t ]\d\d:\d\d(:\d\d(\.\d+)?)?$", "", s)
    try:
        if m := re.fullmatch(r"(\d{4})[-/.]?(\d{2})[-/.]?(\d{2})", s):
            return date(*map(int, m.groups()))
        if m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s):
            return date(int(m[3]), int(m[2]), int(m[1]))
        if (m := re.fullmatch(r"(\d{1,2})\s+([a-zåäö]+)\.?\s+(\d{4})", s)) and m[2] in MONTHS:
            return date(int(m[3]), MONTHS[m[2]], int(m[1]))
    except ValueError:
        pass
    return None


def text(v) -> str:
    if is_blank(v):
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, datetime):
        v = v.date()
    return re.sub(r"\s+", " ", str(v)).strip()


def format_orgnr(v) -> str:
    """Normalisera till NNNNNN-NNNN; okända format lämnas orörda."""
    s = text(v)
    digits = re.sub(r"\D", "", s)
    if len(digits) == 12 and digits[:2] in ("16", "18", "19", "20"):
        digits = digits[2:]
    return f"{digits[:6]}-{digits[6:]}" if len(digits) == 10 else s


def luhn_digit(digits: str) -> str:
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (2 if i % 2 == 0 else 1)
        total += n // 10 + n % 10
    return str(-total % 10)


def luhn_ok(s: str) -> bool:
    digits = re.sub(r"\D", "", s)
    return len(digits) > 1 and luhn_digit(digits[:-1]) == digits[-1]


def valid_orgnr(s: str) -> bool:
    return bool(re.fullmatch(r"\d{6}-\d{4}", s)) and luhn_ok(s)


def valid_bankgiro(s: str) -> bool:
    return bool(re.fullmatch(r"\d{3,4}-?\d{4}", s.strip())) and luhn_ok(s)


def make_ocr(number: int) -> str:
    """OCR-nummer med längdsiffra och kontrollsiffra (Luhn, modulus 10)."""
    base = str(number)
    base += str((len(base) + 2) % 10)
    return base + luhn_digit(base)


def round_int(d: Decimal) -> int:
    return int(d.quantize(Decimal(1), ROUND_HALF_UP))


def to_ore(d) -> int:
    return round_int(Decimal(str(d)) * 100)


def kr(ore: int) -> str:
    sign = "-" if ore < 0 else ""
    whole, rest = divmod(abs(ore), 100)
    return f"{sign}{whole:,}".replace(",", "\u00a0") + f",{rest:02d}"
