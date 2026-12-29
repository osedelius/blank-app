"""Rapporter ur frågor med egna ord. Claude skriver SQL, och frågan körs sedan här.

Till Claude går frågan och beskrivningen av tabellerna, aldrig uppgifter ur registret. Kända namn, personnummer,
försäkringsnummer och e-postadresser i frågan byts mot platshållare innan den skickas.
"""
import json
import os
import re
from datetime import date

from . import rapport, regler, tjanst as t
from .db import las, rader, tx
from .rapportdata import omraden
from .regler import Fel

MODELL = "claude-opus-5-6"
FORMAT = {"type": "json_schema", "schema": {
    "type": "object", "additionalProperties": False,
    "required": ["kan_besvaras", "titel", "forklaring", "sql", "diagram", "diagram_etikett", "diagram_varde"],
    "properties": {
        "kan_besvaras": {"type": "boolean"}, "titel": {"type": "string"}, "forklaring": {"type": "string"},
        "sql": {"type": "string"}, "diagram": {"type": "string", "enum": ["inget", "staplar", "linje"]},
        "diagram_etikett": {"type": "string"}, "diagram_varde": {"type": "string"}}}}

_REGLER = """Du skriver SQL för rapporter hos en svensk försäkringsförmedlare. Användaren ställer en fråga på svenska och får svaret som en tabell. Du ser inte själv några uppgifter ur registret.

Svara med:
- kan_besvaras: false om uppgifterna inte finns i tabellerna eller om frågan inte gäller registret. Skriv då i forklaring vad som saknas och lämna övriga fält tomma, med diagram "inget".
- titel: en kort rubrik på svenska.
- forklaring: en eller två meningar på enkel svenska om hur du har tolkat frågan, till exempel vilka rader som räknas och vilken period som gäller. Nämn inte SQL eller tabellnamn.
- sql: en enda SELECT-sats för SQLite, gärna med WITH. Inget semikolon.
- diagram: "staplar" för jämförelse mellan högst 20 grupper, "linje" för utveckling över tid, annars "inget". diagram_etikett och diagram_varde är då rubrikerna på kolumnerna som ska visas, exakt som i SQL-satsen.

Regler för SQL:
- Ge varje kolumn en svensk rubrik med AS "...". Sluta rubriken med (kr) för belopp och (%) för procent.
- Belopp är i kronor. Datum är text på formen ÅÅÅÅ-MM-DD. Ja/nej-kolumner har texten 'Ja' eller 'Nej'.
- Tomma uppgifter är NULL.
- Jämför text med gemener(kolumn) LIKE '%...%' och skriv sökordet med små bokstäver. gemener() klarar å, ä och ö, vilket LOWER inte gör. Sortera text med COLLATE SV.
- Räkna bara aktiva försäkringar (status = 'Aktiv') och kunder som inte är arkiverade, om frågan inte säger något annat.
- När ett område med flera rader per försäkring kopplas in upprepas försäkringens belopp. Summera då i en egen delfråga.
- Ta bara med person- och organisationsnummer när användaren ber om dem.
- Ord som :namn_1, :nummer_1 och :epost_1 i frågan står för uppgifter som är dolda för dig. Använd dem som parametrar i SQL. Ett :namn kan vara hela eller en del av namnet på en kund, en försäkrad, en anställd eller en förmedlare. Välj kolumn efter sammanhanget och jämför med gemener(kolumn) LIKE '%' || gemener(:namn_1) || '%'. Ett :nummer kan vara ett personnummer, ett organisationsnummer eller ett försäkringsnummer.

Tabeller:
"""


def aktiv() -> bool:
    """Finns det en nyckel till Claude API?"""
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def tabellbeskrivning(anv) -> str:
    ut = []
    for n, x in omraden(anv).items():
        ut.append(f"\n{n}: {x.beskrivning}")
        ut += [f"  {k} {typ}" + (f" - {m}" if (m := besk or (rub if typ != "id" else "")) else "")
               for k, (rub, typ, besk) in x.kolumner.items()]
        ut += [f"  koppling till {m}: {v.format(t=n)}" for m, v in x.kopplingar.items()]
    return "\n".join(ut)


# --- Dölj personuppgifter i frågan --------------------------------------------------------------
def _kanda(anv) -> tuple[list[str], list[str], list[str]]:
    """Hela namn, delar av personnamn och försäkringsnummer i hela registret."""
    with las() as con:
        personer = {r["n"] for r in rader(con, """SELECT namn n FROM kund WHERE typ = 'privat' UNION
            SELECT foretradare FROM kund UNION SELECT namn FROM anvandare UNION SELECT namn FROM anstalld UNION
            SELECT namn FROM avvikelse UNION SELECT json_extract(detaljer, '$.forsakrad') FROM forsakring""") if r["n"]}
        foretag = {r["namn"] for r in rader(con, "SELECT namn FROM kund WHERE typ = 'foretag'")}
        nummer = {r["nummer"] for r in rader(con, "SELECT nummer FROM forsakring") if len(r["nummer"]) > 3}
    kort = {re.sub(r"\s+(AB|HB|KB|Aktiebolag|Handelsbolag)\b.*$|^(AB|HB)\s+", "", n, flags=re.I) for n in foretag}
    delar = {d for n in personer for d in re.split(r"[\s,]+", n)} | {n.split()[0] for n in kort if len(n.split()[0]) > 4}
    # Ord som också står i tabellbeskrivningen behövs för att förstå frågan.
    vanliga = set(re.findall(r"\w+", (_REGLER + tabellbeskrivning(anv | {"roll": "admin"})).casefold()))
    hela = {n for n in personer | foretag | kort if n.casefold() not in vanliga}
    return (sorted(hela, key=len, reverse=True),
            sorted((d for d in delar if len(d) > 1 and d.casefold() not in vanliga), key=len, reverse=True),
            sorted(nummer, key=len, reverse=True))


def dolj(anv, fraga: str, par: dict | None = None) -> tuple[str, dict]:
    """Byter personuppgifter mot platshållare. Ger (text att skicka, platshållare -> uppgift)."""
    par = dict(par or {})
    hela, delar, nummer = _kanda(anv)

    def byt(slag, varde):
        for k, v in par.items():
            if k.startswith(slag) and v == varde:
                return f":{k}"
        k = f"{slag}_{sum(x.startswith(slag) for x in par) + 1}"
        par[k] = varde
        return f":{k}"

    def idnr(m):
        for f in (regler.personnummer, regler.orgnummer):
            try:
                return byt("nummer", f(m[0]))
            except Fel:
                pass
        return byt("nummer", m[0])
    fraga = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]*\w", lambda m: byt("epost", m[0]), fraga)
    for lista, slag, flagga in ((nummer, "nummer", re.I), (hela, "namn", re.I)):
        for v in lista:
            fraga = re.sub(rf"(?<![\w:]){re.escape(v)}(?:s\b|(?!\w))", lambda m, v=v: byt(slag, v), fraga, flags=flagga)
    fraga = re.sub(r"(?<!\w)(?:\d{6}|\d{8})[-+ ]?\d{4}(?!\w)", idnr, fraga)
    for v in delar:  # för- och efternamn var för sig. Korta namn bara med stor bokstav, för Per och Bo är också ord.
        if len(v) < 4 and re.match(rf"{re.escape(v)}\s+[a-zåäö]", fraga):
            continue
        fraga = re.sub(rf"(?<![\w:]){re.escape(v)}(?:s\b|(?!\w))", lambda m, v=v: byt("namn", v), fraga,
                       flags=re.I if len(v) > 4 else 0)
    return fraga, par


def visa_namn(text: str, par: dict) -> str:
    for k in sorted(par, key=len, reverse=True):
        text = text.replace(f":{k}", str(par[k]))
    return text


# --- Fråga Claude ----------------------------------------------------------------------------------
def _klient():
    import anthropic
    return anthropic.Anthropic(timeout=90)


def _anropa(klient, system, meddelanden) -> tuple[dict, list]:
    import anthropic
    try:
        r = klient.beta.messages.create(
            model=MODELL, max_tokens=16000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "medium", "format": FORMAT},
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}], messages=meddelanden)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise Fel("Nyckeln till Claude API fungerar inte. Be administratören kontrollera den.") from None
    except anthropic.RateLimitError:
        raise Fel("Claude tar inte emot fler frågor just nu. Försök igen om en stund.") from None
    except anthropic.APIConnectionError:
        raise Fel("Claude svarar inte. Försök igen om en stund.") from None
    except anthropic.APIStatusError as e:
        raise Fel(f"Claude kunde inte ta emot frågan (fel {e.status_code}). Försök igen om en stund.") from None
    if r.stop_reason == "refusal":
        raise Fel("Claude ville inte svara på frågan. Formulera om den.")
    text = next((b.text for b in reversed(r.content) if b.type == "text"), "")
    try:
        if r.stop_reason != "end_turn":
            raise ValueError
        svar = json.loads(text)
        if not set(FORMAT["schema"]["required"]) <= set(svar):
            raise ValueError
    except ValueError:
        raise Fel("Claude gav inget användbart svar. Försök igen eller formulera om frågan.") from None
    return svar, r.content


def fraga(anv, text: str, tidigare: dict | None = None, klient=None) -> tuple[dict, dict]:
    """Ger (rapportens definition, svaret). tidigare: rapporten som frågan bygger vidare på."""
    text = t._text(text, "Frågan")
    if len(text) > 2000:
        raise Fel("Frågan är för lång. Skriv högst 2 000 tecken.")
    dold, par = dolj(anv, text, (tidigare or {}).get("parametrar"))
    skickat = f"Dagens datum: {date.today().isoformat()}\n\nFråga: {dold}"
    if tidigare:
        skickat = (f"Tidigare fråga: {tidigare['skickad_fraga']}\nTidigare SQL:\n{tidigare['sql']}\n\n"
                   f"Användaren vill nu ändra den rapporten.\n{skickat}")
    with tx() as con:
        t._logg(con, anv, "Rapport", f"Frågade Claude: {dold}")
    klient, system = klient or _klient(), _REGLER + tabellbeskrivning(anv)
    medd = [{"role": "user", "content": skickat}]
    for forsok in range(2):
        svar, innehall = _anropa(klient, system, medd)
        if not svar["kan_besvaras"]:
            raise Fel(visa_namn(svar["forklaring"], par) or "Frågan går inte att besvara med uppgifterna i registret.")
        d = {"sql": svar["sql"].strip().rstrip(";"), "parametrar": par, "titel": visa_namn(svar["titel"], par),
             "forklaring": visa_namn(svar["forklaring"], par), "fraga": text, "skickad_fraga": dold, "skickat": skickat,
             "diagram": {"typ": svar["diagram"], "etikett": svar["diagram_etikett"], "varde": svar["diagram_varde"]}}
        try:
            return d, rapport.kor(anv, d["sql"], par)
        except rapport.SqlFel as e:
            if forsok:
                raise Fel("Frågan gick inte att göra om till en rapport. Formulera om den.") from None
            medd += [{"role": "assistant", "content": innehall},
                     {"role": "user", "content": f"SQL-satsen gick inte att köra. {e} Rätta den och svara på samma sätt."}]
