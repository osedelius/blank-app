"""Rena affärsregler utan databas eller gränssnitt."""
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

GRENAR = {
    "privat": ["Hem", "Villa", "Fritidshus", "Motor", "Olycksfall", "Sjukvård", "Livförsäkring",
               "Sjuk- och inkomst", "Privat pension", "Tjänstepension", "Kapitalförsäkring", "Barn", "Övrigt"],
    "foretag": ["Företagspaket", "Egendom och avbrott", "Ansvar", "VD- och styrelseansvar", "Cyber",
                "Transport", "Motor", "Tjänstepension", "Grupplivförsäkring", "Sjukvård",
                "Nyckelperson", "Livförsäkring", "Sjuk- och inkomst", "Olycksfall", "Kapitalförsäkring", "Entreprenad",
                "Övrigt"],
}
ALLA_GRENAR = list(dict.fromkeys(GRENAR["privat"] + GRENAR["foretag"]))
ATGARDER = ["Teckna", "Ändra", "Behåll", "Avsluta", "Avråd"]
KLAGOMAL_DAGAR = 14
UTBILDNING_MINUTER = 15 * 60
RADGIVNING_MAX_ALDER = 365


class Fel(Exception):
    """Fel som kan visas för användaren."""


# --- Identitetsnummer -----------------------------------------------------
def _luhn(siffror: str) -> bool:
    s = 0
    for i, c in enumerate(reversed(siffror)):
        n = int(c) * (2 if i % 2 else 1)
        s += n - 9 if n > 9 else n
    return s % 10 == 0


def personnummer(text: str, idag: date | None = None) -> str:
    """Kontrollerar person- eller samordningsnummer. Ger ÅÅÅÅMMDD-NNNN."""
    idag = idag or date.today()
    m = re.fullmatch(r"(\d{2})?(\d{2})(\d{2})(\d{2})([-+]?)(\d{4})", text.strip().replace(" ", ""))
    if not m:
        raise Fel("Personnummer skrivs ÅÅÅÅMMDD-NNNN.")
    sekel, ar, man, dag, tecken, slut = m.groups()
    d = int(dag) - 60 if int(dag) > 60 else int(dag)

    def fodd(helar):
        try:
            return date(helar, int(man), d)
        except ValueError:
            raise Fel("Personnumret innehåller ett ogiltigt datum.") from None

    if sekel:
        helar = int(sekel + ar)
    else:
        helar = idag.year // 100 * 100 + int(ar)
        if (helar, int(man), d) > (idag.year, idag.month, idag.day):
            helar -= 100
        if tecken == "+":
            helar -= 100
    if fodd(helar) > idag:
        raise Fel("Personnumret ligger i framtiden.")
    if not _luhn(ar + man + dag + slut):
        raise Fel("Personnumrets kontrollsiffra stämmer inte.")
    return f"{helar:04d}{man}{dag}-{slut}"


def orgnummer(text: str) -> str:
    s = re.sub(r"[\s-]", "", text)
    if re.fullmatch(r"16\d{10}", s):
        s = s[2:]
    if not re.fullmatch(r"\d{10}", s):
        raise Fel("Organisationsnummer skrivs NNNNNN-NNNN.")
    if int(s[2]) < 2:
        raise Fel("Det ser ut som ett personnummer. Lägg upp enskild firma som privatkund.")
    if not _luhn(s):
        raise Fel("Organisationsnumrets kontrollsiffra stämmer inte.")
    return f"{s[:6]}-{s[6:]}"


def norm_nummer(text: str) -> str:
    return re.sub(r"[\W_]", "", str(text)).upper()


# --- Belopp och datum -----------------------------------------------------
def till_ore(text) -> int:
    """Tolkar svenska och tekniska belopp: '1 234,50', '1.234,50', '-12.5', '300 kr'."""
    s = re.sub(r"(?i)\s|kr|sek", "", str(text)).replace("\u2212", "-")
    if s.endswith("-"):
        s = "-" + s[:-1]
    if "," in s and "." in s:
        tusental = "." if s.rfind(",") > s.rfind(".") else ","
        s = s.replace(tusental, "")
    elif re.fullmatch(r"-?\d{1,3}([.,]\d{3})+", s):
        # "1.234" kan betyda två saker. Gissa aldrig om pengar.
        raise Fel(f"Beloppet ”{text}” är tvetydigt. Skriv det utan tusentalsavgränsare.")
    s = s.replace(",", ".")
    try:
        d = Decimal(s)
        if not d.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise Fel(f"”{text}” är inget giltigt belopp.") from None
    return int((d * 100).quantize(Decimal(1), ROUND_HALF_UP))


def kr(ore: int | None, decimaler: bool = False) -> str:
    if ore is None:
        return "–"
    v = Decimal(ore) / 100
    s = f"{v:,.2f}" if decimaler else f"{v.quantize(Decimal(1), ROUND_HALF_UP):,}"
    return s.replace(",", "\u00a0").replace(".", ",").replace("-", "\u2212") + "\u00a0kr"


def datum(text: str) -> str:
    s = str(text).strip()
    if re.fullmatch(r"\d{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        raise Fel(f"”{text}” är inget giltigt datum. Skriv ÅÅÅÅ-MM-DD.") from None


def ett_ar_till(d: str) -> str:
    x = date.fromisoformat(d)
    try:
        return x.replace(year=x.year + 1).isoformat()
    except ValueError:  # 29 februari
        return date(x.year + 1, 3, 1).isoformat()


def manader(fran: str, till: str) -> list[str]:
    """Alla månader ÅÅÅÅ-MM från och med fran till och med till."""
    a, b = (int(x[:4]) * 12 + int(x[5:7]) - 1 for x in (fran, till))
    return [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(a, b + 1)]


# --- Provision ------------------------------------------------------------
def forvantad_provision(perioder: list[dict], avslutad: str | None, manad: str) -> int:
    """Provision i öre som ska betalas en viss månad, enligt de villkor som gällde då."""
    if avslutad and manad >= avslutad[:7]:
        return 0
    n = int(manad[:4]) * 12 + int(manad[5:7])
    for p in sorted(perioder, key=lambda p: p["fran"], reverse=True):
        start = int(p["fran"][:4]) * 12 + int(p["fran"][5:7])
        if start > n:
            continue
        if p["till"] and manad >= p["till"][:7]:
            return 0
        # Betalningsmånaderna räknas från avtalets ankare, så att en uppdatering mitt i året inte flyttar dem.
        a = p.get("ankare") or p["fran"]
        ankare = int(a[:4]) * 12 + int(a[5:7])
        if (n - ankare) % (12 // p["per_ar"]):
            return 0
        per_ar = p["premie"] * p["provision_bps"] + p.get("kapital", 0) * p.get("kapital_bps", 0)
        belopp = Decimal(per_ar) / 10000 / p["per_ar"]
        return int(belopp.quantize(Decimal(1), ROUND_HALF_UP))
    return 0


# --- Klagomål -------------------------------------------------------------
def klagomal_frist(inkom: str) -> str:
    return (date.fromisoformat(inkom) + timedelta(days=KLAGOMAL_DAGAR)).isoformat()


# --- Samtalsstöd: möjliga luckor i skyddet ---------------------------------
def luckor(typ: str, profil: dict, grenar: set[str]) -> list[dict]:
    """Frågor att ta upp. Bygger bara på registrerade uppgifter och är inte ett råd."""
    ut = []

    def fraga(villkor, saknar, omrade, varfor):
        if villkor and not grenar & set(saknar):
            ut.append({"omrade": omrade, "varfor": varfor})

    p = profil
    if typ == "privat":
        fraga(p.get("barn", 0) > 0, ["Livförsäkring"], "Livförsäkring",
              f"Kunden har {p.get('barn')} barn och ingen livförsäkring är registrerad.")
        fraga(p.get("barn", 0) > 0, ["Barn"], "Barn", "Ingen barnförsäkring är registrerad.")
        fraga(p.get("skulder", 0) > 0, ["Livförsäkring", "Sjuk- och inkomst"], "Sjuk- och inkomst",
              f"Kunden har lån på {kr(p.get('skulder', 0) * 100)} utan registrerat skydd vid sjukdom eller dödsfall.")
        fraga(True, ["Hem", "Villa"], "Hem", "Ingen hem- eller villaförsäkring är registrerad.")
    else:
        fraga(True, ["Ansvar", "Företagspaket"], "Ansvar", "Ingen ansvarsförsäkring är registrerad.")
        fraga(True, ["Cyber"], "Cyber", "Ingen cyberförsäkring är registrerad.")
        fraga(p.get("styrelse"), ["VD- och styrelseansvar"], "VD- och styrelseansvar",
              "Bolaget har extern styrelse och inget styrelseansvar är registrerat.")
        fraga(p.get("anstallda", 0) > 0, ["Tjänstepension"], "Tjänstepension",
              f"Bolaget har {p.get('anstallda')} anställda och ingen tjänstepension är registrerad.")
        fraga(p.get("anstallda", 0) > 0, ["Grupplivförsäkring"], "Grupplivförsäkring",
              "Det finns anställda och ingen grupplivförsäkring är registrerad.")
        fraga(p.get("kollektivavtal") and p.get("anstallda", 0) > 0, ["Tjänstepension"], "Kollektivavtal",
              "Kontrollera att försäkringarna uppfyller kollektivavtalets krav.")
    return ut


# --- Rådgivning -----------------------------------------------------------
TOM_RADGIVNING = {
    "motesdag": "", "motesform": "Fysiskt möte", "deltagare": "", "forkop_dag": "",
    "analys": "", "ersattning": "", "bakgrund": "", "ekonomi": "", "familj": "", "syfte": "",
    "kunskap": "", "risk": "", "horisont": "", "hallbarhet": "", "placering": False,
    "behov": [], "rad": [], "kundens_beslut": "", "avvikelse": "",
}


def brister(d: dict, kundtyp: str) -> list[str]:
    """Vad som återstår innan dokumentationen kan låsas."""
    ut = []

    def krav(ok, text):
        if not ok:
            ut.append(text)

    def fylld(nyckel):
        return bool(str(d.get(nyckel) or "").strip())

    krav(fylld("motesdag"), "Mötesdatum saknas.")
    krav(fylld("deltagare"), "Ange vilka som deltog.")
    krav(fylld("forkop_dag"), "Ange när kunden fick förköpsinformationen.")
    if fylld("motesdag") and fylld("forkop_dag"):
        krav(d["forkop_dag"] <= d["motesdag"], "Förköpsinformationen är daterad efter mötet.")
    krav(fylld("analys"), "Ange vilket urval av försäkringsgivare rådet bygger på.")
    krav(fylld("ersattning"), "Beskriv ersättningen för uppdraget.")
    krav(fylld("bakgrund"), "Beskriv kundens situation och önskemål.")
    krav(fylld("ekonomi"), "Beskriv kundens ekonomiska förhållanden.")
    if kundtyp == "privat":
        krav(fylld("familj"), "Beskriv kundens familjesituation.")
    if d.get("placering"):
        for nyckel, namn in [("kunskap", "kunskap och erfarenhet"), ("risk", "risktolerans"),
                             ("horisont", "placeringshorisont"), ("syfte", "syfte med placeringen"),
                             ("hallbarhet", "hållbarhetspreferenser")]:
            krav(fylld(nyckel), f"Placeringsinslag: {namn} saknas.")
    behov = d.get("behov") or []
    rad = d.get("rad") or []
    krav(behov, "Minst ett behov måste dokumenteras.")
    krav(rad, "Minst ett råd måste dokumenteras.")
    krav(all(b.get("omrade") and b.get("beskrivning") for b in behov), "Alla behov ska ha område och beskrivning.")
    krav(all(r.get("omrade") and r.get("atgard") and r.get("motivering") for r in rad),
         "Alla råd ska ha område, åtgärd och motivering.")
    for omr in sorted({b["omrade"] for b in behov if b.get("omrade")} - {r.get("omrade") for r in rad}):
        ut.append(f"Behovet ”{omr}” har inget råd.")
    krav(fylld("kundens_beslut"), "Dokumentera kundens beslut.")
    if d.get("kundens_beslut") in ("Följer rådet delvis", "Följer inte rådet"):
        krav(fylld("avvikelse"), "Beskriv hur och varför kunden avviker från rådet.")
    return ut
