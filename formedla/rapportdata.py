"""Allt som går att ta ut i rapporter: områden, kolumner och kopplingar mellan dem.

Varje område fylls bara med det användaren får se. Lösenord, certifikat och innehållet i dokument ingår inte.
Pengar är kronor, datum är ISO-text och ja/nej är texten Ja eller Nej.
"""
import json
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from typing import Callable

from . import prognos, regler, tjanst as t
from .db import rader

# Kolumntyper: text, datum, ja, kr, antal (går att summera), tal och procent (medelvärde), id (visas inte i byggaren)


@dataclass
class Tabell:
    namn: str
    rubrik: str
    beskrivning: str
    kolumner: dict[str, tuple[str, str, str]]  # fält -> (rubrik, typ, förklaring)
    hamta: Callable
    kopplingar: dict[str, str] = field(default_factory=dict)  # område -> villkor
    admin: bool = False


TABELLER: dict[str, Tabell] = {}
KUND = {"kunder": "{t}.kund_id = kunder.kund_id"}
FORS = {"forsakringar": "{t}.forsakring_id = forsakringar.forsakring_id"}


def tabell(namn, rubrik, beskrivning, kolumner, kopplingar=None, admin=False):
    kol = {}
    for r in kolumner.strip().splitlines():
        falt, rub, typ, *mer = (x.strip() for x in r.split("|"))
        kol[falt] = (rub, typ, mer[0] if mer else "")

    def spara(f):
        TABELLER[namn] = Tabell(namn, rubrik, beskrivning, kol, f, kopplingar or {}, admin)
        return f
    return spara


def _ja(v) -> str | None:
    return None if v is None else "Ja" if v else "Nej"


def _kr(ore):
    return None if ore is None else ore / 100


def _dag(tid):
    return tid[:10] if tid else None


class Kalla:
    """Läser registret med användarens behörighet. Samma uppgifter hämtas bara en gång."""

    def __init__(self, con, anv):
        self.con, self.anv, self.dag = con, anv, date.today()
        self.villkor, self.arg = t._filter(anv)
        self.admin = anv["roll"] == "admin"

    def egna(self, sql: str) -> list[dict]:
        """Frågan ska koppla in kunden som k och ha platsen {v} för behörighetsvillkoret."""
        return rader(self.con, sql.replace("{v}", self.villkor), *self.arg)

    @cached_property
    def forsakringar(self) -> list[dict]:
        ut = self.egna("""SELECT f.*, k.namn kund, k.idnr kundnr, k.typ kundtyp, b.namn bolag FROM forsakring f
            JOIN kund k ON k.id = f.kund_id JOIN bolag b ON b.id = f.bolag_id WHERE {v} ORDER BY f.id""")
        perioder: dict[int, list] = {}
        for p in rader(self.con, "SELECT * FROM period ORDER BY fran"):
            perioder.setdefault(p["forsakring_id"], []).append(p)
        for f in ut:
            f["detaljer"] = {"moment": [], "premiestatus": ""} | json.loads(f["detaljer"])
            f["perioder"] = perioder.get(f["id"], [])
            f |= {n: v for n, v in f["perioder"][-1].items() if n not in ("id", "forsakring_id")}
            f["fodd"] = prognos.fodd(f["detaljer"].get("forsakrad_idnr") or
                                     (f["kundnr"] if f["kundtyp"] == "privat" else ""), f["detaljer"].get("fodd"))
        return ut

    @cached_property
    def utbetalt(self) -> dict:
        return {(r["bolag_id"], r["nummer_norm"], r["manad"]): r for r in rader(self.con, """
            SELECT v.bolag_id, b.namn bolag, p.nummer_norm, MIN(p.nummer) nummer, v.manad, SUM(p.belopp) summa
            FROM provisionsrad p JOIN avrakning v ON v.id = p.avrakning_id JOIN bolag b ON b.id = v.bolag_id
            GROUP BY v.bolag_id, p.nummer_norm, v.manad""")}


# --- Kunder ------------------------------------------------------------------------------
@tabell("kunder", "Kund", "En rad per kund, privatpersoner och företag", """
kund_id|Kund-id|id
namn|Kund|text|Kundens namn
personnummer|Person-/orgnr|text
kundtyp|Kundtyp|text|Privat eller Företag
epost|E-post|text
telefon|Telefon|text
adress|Adress|text
foretradare|Företrädare|text
formedlare|Förmedlare|text|Ansvarig förmedlare hos oss
arkiverad|Arkiverad|ja
upplagd|Upplagd|datum
alder|Kundens ålder|tal
civilstand|Civilstånd|text
barn|Antal barn|antal
arsinkomst|Årsinkomst|kr
sparande|Sparande|kr
skulder|Skulder|kr
antal_anstallda|Antal anställda|antal|Enligt kundkortet
omsattning|Omsättning|kr
kollektivavtal|Kollektivavtal|ja
extern_styrelse|Extern styrelse|ja
antal_forsakringar|Antal försäkringar|antal|Aktiva försäkringar
total_arspremie|Total årspremie|kr|Alla aktiva försäkringar
totalt_kapital|Totalt kapital|kr|Alla aktiva försäkringar
senaste_radgivning|Senaste rådgivning|datum|Senast låsta rådgivning
fullmakt_till|Fullmakt till|datum|Slutdag för gällande fullmakt
senaste_personalrapport|Senaste personalrapport|datum
""")
def _kunder(q):
    summor: dict[int, list] = {}
    for f in q.forsakringar:
        if not f["avslutad"]:
            s = summor.setdefault(f["kund_id"], [0, 0, 0])
            s[0], s[1], s[2] = s[0] + 1, s[1] + f["premie"], s[2] + f["kapital"]
    for k in q.egna("""SELECT k.*, a.namn formedlare,
          (SELECT MAX(last_tid) FROM radgivning r WHERE r.kund_id = k.id AND r.status = 'last') senaste,
          (SELECT MAX(till) FROM fullmakt m WHERE m.kund_id = k.id AND m.aterkallad IS NULL
             AND date('now', 'localtime') BETWEEN m.fran AND m.till) fullmakt,
          (SELECT MAX(dag) FROM personalrapport p WHERE p.kund_id = k.id) rapport
          FROM kund k JOIN anvandare a ON a.id = k.ansvarig_id WHERE {v} ORDER BY k.namn COLLATE NOCASE"""):
        p, privat = json.loads(k["profil"]), k["typ"] == "privat"
        n, premie, kapital = summor.get(k["id"], [0, 0, 0])
        fodd = prognos.fodd(k["idnr"]) if privat else None
        yield {"kund_id": k["id"], "personnummer": k["idnr"], "kundtyp": "Privat" if privat else "Företag",
               **{x: k[x] for x in ("namn", "epost", "telefon", "adress", "foretradare", "formedlare")},
               "arkiverad": _ja(k["arkiverad"]), "upplagd": _dag(k["skapad"]),
               "alder": prognos.alder(fodd, q.dag) // 12 if fodd else None, "civilstand": p.get("civilstand"),
               "barn": p.get("barn"), "arsinkomst": p.get("inkomst"), "sparande": p.get("sparande"),
               "skulder": p.get("skulder"), "antal_anstallda": p.get("anstallda"), "omsattning": p.get("omsattning"),
               "kollektivavtal": _ja(p.get("kollektivavtal")), "extern_styrelse": _ja(p.get("styrelse")),
               "antal_forsakringar": n, "total_arspremie": _kr(premie), "totalt_kapital": _kr(kapital),
               "senaste_radgivning": _dag(k["senaste"]), "fullmakt_till": k["fullmakt"],
               "senaste_personalrapport": k["rapport"]}


# --- Försäkringar --------------------------------------------------------------------------
BETALAS = {12: "Månad", 4: "Kvartal", 2: "Halvår", 1: "År"}


@tabell("forsakringar", "Försäkring", "En rad per försäkring med nu gällande villkor", """
forsakring_id|Försäkrings-id|id
kund_id|Kund-id|id
bolag|Försäkringsbolag|text
nummer|Försäkringsnummer|text
gren|Försäkringsgren|text|Till exempel Tjänstepension, Privat pension, Livförsäkring, Sjuk- och inkomst
beskrivning|Produkt|text
status|Status|text|Aktiv eller Avslutad
avslutad|Avslutad|datum
tecknad|Tecknad|datum|Första kända startdag
fran|Villkor från|datum
till|Förfaller|datum|Tom om försäkringen löper tills vidare
arspremie|Årspremie|kr
manadspremie|Månadspremie|kr
kapital|Kapital|kr
premiestatus|Premiestatus|text|Enligt bolaget
forsakrad|Försäkrad|text
forsakrad_personnummer|Försäkrads personnummer|text
forsakrad_alder|Försäkrads ålder|tal
forsakringstagare|Försäkringstagare, person-/orgnr|text
teckningstyp|Teckningstyp|text|Till exempel Tjänst eller Privat
skattekategori|Skattekategori|text
forvaltning|Förvaltning|text|Fond, Trad och så vidare
innehav|Innehav|text|Fonder och andra placeringar
fondavgift|Genomsnittlig fondavgift|procent
flyttbart|Flyttbart kapital|kr
pension_fran|Pension från|datum
pension_per_manad|Pension per månad|kr|Bolagets prognos vid pensionens start, före skatt
garanterad_pension|Varav garanterat|kr
sjukersattning|Sjukersättning per månad|kr|Högsta månadsbelopp under tio års sjukdom, före skatt
karens_dagar|Karens (dagar)|tal|Dagar innan första sjukersättningen
dodsfallskapital|Dödsfallskapital|kr|Engångsbelopp
efterlevande_per_manad|Efterlevandepension per månad|kr
aterbetalningsskydd|Återbetalningsskydd|ja
formanstagare|Förmånstagare|text
premiebefrielse|Premiebefrielse|ja
pantsatt|Pantsatt|ja
provision_procent|Provision på premie|procent
kapitalprovision_procent|Provision på kapital|procent
provision_per_ar|Avtalad provision per år|kr|Beräknad på nuvarande premie och kapital
provision_betalas|Provision betalas|text
provision_utbetald_12_man|Utbetald provision, 12 månader|kr
uppdaterad|Uppdaterad från bolaget|datum|Datum för uppgifterna i MIS Life
att_kontrollera|Att kontrollera|text|Uppgifter från bolaget som inte gick att tolka
""", KUND | {"anstallda": "anstallda.arbetsgivare_orgnr = forsakringar.forsakringstagare "
                          "AND anstallda.personnummer = forsakringar.forsakrad_personnummer"})
def _forsakringar(q):
    man = regler.manader(date(q.dag.year - 1, q.dag.month, 1).isoformat(), q.dag.isoformat())[-12:]
    fick: dict[tuple, int] = {}
    for (b, n, m), r in q.utbetalt.items():
        if m in man:
            fick[b, n] = fick.get((b, n), 0) + r["summa"]
    for f in q.forsakringar:
        d, mis = f["detaljer"], bool(f["detaljer"]["moment"])
        m = d["moment"]
        ut = {n: None for n in TABELLER["forsakringar"].kolumner}
        aktiv = not f["avslutad"] or f["avslutad"] > q.dag.isoformat()
        nr = d.get("forsakrad_idnr") or (f["kundnr"] if f["kundtyp"] == "privat" else None)

        def olika(falt):
            return ", ".join(dict.fromkeys(x[falt] for x in m if x[falt])) or None
        ut |= {"forsakring_id": f["id"], "kund_id": f["kund_id"], "bolag": f["bolag"], "nummer": f["nummer"],
               "gren": f["gren"], "beskrivning": f["objekt"], "status": "Aktiv" if aktiv else "Avslutad",
               "avslutad": f["avslutad"], "tecknad": f["perioder"][0]["fran"], "fran": f["fran"], "till": f["till"],
               "arspremie": _kr(f["premie"]), "manadspremie": _kr(f["premie"] / 12), "kapital": _kr(f["kapital"]),
               "premiestatus": d["premiestatus"] or None, "forsakrad_personnummer": nr,
               "forsakrad": d.get("forsakrad") or (f["kund"] if f["kundtyp"] == "privat" else None),
               "forsakrad_alder": prognos.alder(f["fodd"], q.dag) // 12 if f["fodd"] else None,
               "forsakringstagare": d.get("tagare_idnr") or f["kundnr"],
               "provision_procent": f["provision_bps"] / 100, "kapitalprovision_procent": f["kapital_bps"] / 100,
               "provision_per_ar": round(f["premie"] * f["provision_bps"] + f["kapital"] * f["kapital_bps"]) / 1e6,
               "provision_betalas": BETALAS[f["per_ar"]],
               "provision_utbetald_12_man": _kr(fick.get((f["bolag_id"], f["nummer_norm"]))),
               "pantsatt": _ja(d.get("pantsatt")), "uppdaterad": d.get("uppdaterad")}
        if mis:
            kap = prognos.kapital([f])
            ut |= {"teckningstyp": olika("teckningstyp"), "skattekategori": olika("skatt"),
                   "forvaltning": olika("forvaltning"), "formanstagare": olika("formanstagare"),
                   "innehav": ", ".join(dict.fromkeys(r["namn"] for r in kap["rader"])) or None,
                   "fondavgift": kap["avgift"], "flyttbart": _kr(kap["flyttbart"]),
                   "aterbetalningsskydd": _ja(any(x["aterbetalningsskydd"] for x in m)),
                   "premiebefrielse": _ja(any(x["premiebefrielse"] for x in m))}
            noter = list(d.get("varningar", []))
            if f["fodd"] and aktiv:
                pen = prognos.pension([f], f["fodd"], prognos.FORTSATT, q.dag)
                sjuk = prognos.sjuk([f], f["fodd"], q.dag)
                dod = prognos.efterlevande([f], f["fodd"], q.dag)
                noter += pen["noter"] + sjuk["noter"] + dod["noter"]
                if pen["lopande"]:
                    start = max(min(x["fran"] for x in pen["lopande"]), q.dag)
                    ut |= {"pension_fran": start.isoformat(), "pension_per_manad": _kr(prognos.summa(pen["lopande"], start)),
                           "garanterad_pension": _kr(sum(x["garanterat"] or 0 for x in pen["lopande"]
                                                         if x["fran"] <= start and (not x["till"] or start < x["till"])))}
                if sjuk["lopande"]:
                    dagar = sorted({x["fran"] for x in sjuk["lopande"]})
                    ut |= {"sjukersattning": _kr(max(prognos.summa(sjuk["lopande"], x) for x in dagar)),
                           "karens_dagar": (dagar[0] - q.dag).days}
                if dod["engang"]:
                    ut["dodsfallskapital"] = _kr(sum(x["belopp"] for x in dod["engang"]))
                if dod["lopande"]:
                    ut["efterlevande_per_manad"] = _kr(prognos.summa(dod["lopande"], min(
                        x["fran"] for x in dod["lopande"])))
            ut["att_kontrollera"] = " ".join(dict.fromkeys(noter)) or None
        yield ut


@tabell("villkor", "Villkorsperiod", "Alla villkorsperioder över tid, en rad per period och försäkring", """
forsakring_id|Försäkrings-id|id
period_fran|Period från|datum
period_till|Period till|datum
period_arspremie|Årspremie i perioden|kr
period_kapital|Kapital i perioden|kr
period_provision|Provision på premie i perioden|procent
period_kapitalprovision|Provision på kapital i perioden|procent
""", FORS)
def _villkor(q):
    for f in q.forsakringar:
        for p in f["perioder"]:
            yield {"forsakring_id": f["id"], "period_fran": p["fran"], "period_till": p["till"],
                   "period_arspremie": _kr(p["premie"]), "period_kapital": _kr(p["kapital"]),
                   "period_provision": p["provision_bps"] / 100, "period_kapitalprovision": p["kapital_bps"] / 100}


@tabell("moment", "Moment", "Försäkringens delar enligt MIS Life, till exempel ålderspension och sjukförsäkring", """
forsakring_id|Försäkrings-id|id
moment|Moment|text
handelse|Försäkringshändelse|text|LIVSFALL, SJUKFALL, DÖDSFALL med flera
momentstatus|Momentstatus|text
moment_teckningstyp|Momentets teckningstyp|text
moment_skattekategori|Momentets skattekategori|text
momentkapital|Momentets kapital|kr
moment_forvaltning|Momentets förvaltning|text
moment_flyttbart|Momentets flyttbara kapital|kr
kapitaldatum|Kapitalet gäller per|datum
slutdatum|Momentet slutar|datum
formansbestamd|Förmånsbestämd|ja
moment_premiebefrielse|Momentet har premiebefrielse|ja
moment_aterbetalningsskydd|Momentet har återbetalningsskydd|ja
moment_formanstagare|Momentets förmånstagare|text
huvudforsakrad|Gäller huvudförsäkrad|ja
inklusive_loneskatt|Belopp inklusive löneskatt|ja
""", FORS)
def _moment(q):
    for f in q.forsakringar:
        for m in f["detaljer"]["moment"]:
            fl = [k["flyttbart"] for k in m["kapitaldelar"] if k["flyttbart"] is not None]
            yield {"forsakring_id": f["id"], "moment": m["namn"] or m["handelse"].capitalize(), "handelse": m["handelse"],
                   "momentstatus": m["status"] or None, "moment_teckningstyp": m["teckningstyp"] or None,
                   "moment_skattekategori": m["skatt"] or None, "momentkapital": _kr(m["kapital"]),
                   "moment_forvaltning": m["forvaltning"] or None, "moment_flyttbart": _kr(sum(fl)) if fl else None,
                   "kapitaldatum": max((k["datum"] for k in m["kapitaldelar"]), default=None) or None,
                   "slutdatum": m["slutdatum"], "formansbestamd": _ja(m["formansbestamd"]),
                   "moment_premiebefrielse": _ja(m["premiebefrielse"]),
                   "moment_aterbetalningsskydd": _ja(m["aterbetalningsskydd"]),
                   "moment_formanstagare": m["formanstagare"] or None, "huvudforsakrad": _ja(m["huvudforsakrad"]),
                   "inklusive_loneskatt": _ja(m["loneskatt"])}


@tabell("innehav", "Innehav", "Fonder och annat kapital, en rad per innehav och försäkring", """
forsakring_id|Försäkrings-id|id
innehav|Innehavets namn|text
innehavstyp|Typ av innehav|text
isin|ISIN|text
antal_andelar|Antal andelar|text
innehav_forvaltning|Innehavets förvaltning|text
varde|Värde|kr
vardeforandring|Värdeförändring|kr|Värde minus anskaffningsvärde
avgift|Innehavets avgift|procent
premieandel|Andel av premien|procent
vardedatum|Värdet gäller per|datum
""", FORS)
def _innehav(q):
    for f in q.forsakringar:
        for r in prognos.kapital([f])["rader"]:
            yield {"forsakring_id": f["id"], "innehav": r["namn"], "innehavstyp": r["typ"] or None, "isin": r["isin"] or None,
                   "antal_andelar": r["antal"] or None, "innehav_forvaltning": r["forvaltning"], "varde": _kr(r["varde"]),
                   "vardeforandring": _kr(r["utveckling"]), "avgift": r["avgift"], "premieandel": r["premieandel"],
                   "vardedatum": r["datum"] or None}


def _tidstext(x) -> str | None:
    return None if not x else "Rörlig karens" if x == "R" else f"{x['n']} {x['enhet'].lower()}"


def _termin(engang, termin) -> str | None:
    return "Engång" if engang else {1: "Varje månad", 3: "Varje kvartal", 6: "Varje halvår", 12: "Varje år"}.get(termin)


@tabell("pensionsformaner", "Pensionsförmån", "Bolagens pensionsprognoser, en rad per förmån, period och underlag", """
forsakring_id|Försäkrings-id|id
forman|Förmån|text
underlag|Underlag|text|Fortsatt premieinbetalning, Utan fortsatt premieinbetalning eller Hittills intjänat
utbetalning_start|Utbetalning startar|datum
utbetalning_alder|Utbetalning från ålder|tal
utbetalas|Utbetalas|text
utbetalningstyp|Typ av utbetalningstid|text|Temporär eller Livsvarig
utbetalningstid|Utbetalningstid|text
formansbelopp|Belopp per utbetalning|kr
garanterat_belopp|Garanterat per utbetalning|kr
""", FORS)
def _pensionsformaner(q):
    for f in q.forsakringar:
        for m in f["detaljer"]["moment"]:
            for x in m["formaner"]:
                for p in x["perioder"]:
                    for b in p["belopp"]:
                        yield {"forsakring_id": f["id"], "forman": x["namn"] or m["namn"], "underlag": b["typ"],
                               "utbetalning_start": x["start"], "utbetalning_alder": x["alder"] and x["alder"] / 12,
                               "utbetalas": _termin(x["engang"], x["termin"]), "utbetalningstyp": p["typ"],
                               "utbetalningstid": _tidstext(p["tid"]), "formansbelopp": _kr(b["belopp"]),
                               "garanterat_belopp": _kr(b["garanterat"])}


@tabell("forsakringsbelopp", "Försäkringsbelopp", "Belopp vid sjukdom, dödsfall och annat, en rad per belopp", """
forsakring_id|Försäkrings-id|id
belopp_moment|Moment för beloppet|text
belopp_handelse|Betalas vid|text|LIVSFALL, SJUKFALL, DÖDSFALL med flera
beloppstyp|Typ av belopp|text
belopp_utbetalas|Beloppet betalas|text
karens|Karens|text
ersattningstid|Ersättningstid|text
forsakringsbelopp|Försäkringsbelopp|kr
belopp_i_basbelopp|Belopp i basbelopp|text
aldersvillkor|Åldersvillkor|text
galler_utan_premie|Gäller om premien upphör|ja
""", FORS)
def _belopp(q):
    for f in q.forsakringar:
        for m in f["detaljer"]["moment"]:
            for b in m["belopp"]:
                villkor = ", ".join(f"{v['typ']} {v['alder'] / 12:g}" if v["alder"] is not None else
                                    f"{v['typ']} {v['datum'] or ''}" for v in b["villkor"])
                for x in b["tider"]:
                    yield {"forsakring_id": f["id"], "belopp_moment": m["namn"], "belopp_handelse": m["handelse"],
                           "beloppstyp": b["typ"] or None, "karens": _tidstext(x["karens"]),
                           "belopp_utbetalas": _termin("Engång" in (b["utbetalning"], x["typ"]), b["termin"]),
                           "ersattningstid": _tidstext(x["tid"]) or x["typ"] or None, "forsakringsbelopp": _kr(x["belopp"]),
                           "belopp_i_basbelopp": f"{x['basbelopp']} {x['basbeloppstyp'].lower()}" if x["basbelopp"] else None,
                           "aldersvillkor": villkor or None, "galler_utan_premie": _ja(x["utan_premie"])}


# --- Provision -------------------------------------------------------------------------------
@tabell("provision", "Provision", "Avtalad och utbetald provision per försäkring och månad, de senaste 24 månaderna", """
forsakring_id|Försäkrings-id|id
manad|Månad|text|ÅÅÅÅ-MM
provision_bolag|Bolag i avräkningen|text
provision_nummer|Nummer i avräkningen|text
vantad|Väntad provision|kr|Enligt avtalade villkor
utbetald|Utbetald provision|kr
skillnad|Skillnad|kr|Utbetald minus väntad. Tom om bolagets fil för månaden inte är inläst
fil_inlast|Bolagets fil inläst|ja
""", FORS)
def _provision(q):
    man = regler.manader(date(q.dag.year - 2, q.dag.month, 1).isoformat(), q.dag.isoformat())
    inlasta = {(r["bolag_id"], r["manad"]) for r in rader(q.con, "SELECT bolag_id, manad FROM avrakning")}
    for f in q.forsakringar:
        for m in man:
            v = regler.forvantad_provision(f["perioder"], f["avslutad"], m)
            r = q.utbetalt.get((f["bolag_id"], f["nummer_norm"], m))
            if v or r:
                fil, fick = (f["bolag_id"], m) in inlasta, r["summa"] if r else 0
                yield {"forsakring_id": f["id"], "manad": m, "provision_bolag": f["bolag"], "provision_nummer": f["nummer"],
                       "vantad": _kr(v), "utbetald": _kr(fick), "skillnad": _kr(fick - v) if fil else None,
                       "fil_inlast": _ja(fil)}
    if q.admin:  # utbetalningar på nummer som saknas i registret
        kanda = {(f["bolag_id"], f["nummer_norm"]) for f in q.forsakringar}
        for (b, n, m), r in q.utbetalt.items():
            if (b, n) not in kanda and m in man:
                yield {"manad": m, "provision_bolag": r["bolag"], "provision_nummer": r["nummer"], "vantad": 0,
                       "utbetald": _kr(r["summa"]), "skillnad": _kr(r["summa"]), "fil_inlast": "Ja"}


@tabell("avrakningar", "Avräkningsfil", "Inlästa provisionsfiler från bolagen", """
avrakning_bolag|Bolag|text
avrakning_manad|Månad|text
filnamn|Filnamn|text
inlast|Inläst|datum
antal_rader|Antal rader|antal
summa|Utbetalt i filen|kr
""", admin=True)
def _avrakningar(q):
    for r in t.avrakningar(q.anv):
        yield {"avrakning_bolag": r["bolag"], "avrakning_manad": r["manad"], "filnamn": r["filnamn"],
               "inlast": _dag(r["tid"]), "antal_rader": r["antal"], "summa": _kr(r["summa"])}


# --- Rådgivning och offerter -------------------------------------------------------------------
@tabell("radgivningar", "Rådgivning", "En rad per rådgivningsdokument", """
radgivning_id|Rådgivnings-id|id
kund_id|Kund-id|id
dokumentnummer|Dokumentnummer|text|Finns när rådgivningen är låst
radgivningsstatus|Rådgivningens status|text|Utkast eller Låst
radgivare|Rådgivare|text
paborjad|Påbörjad|datum
last|Låst|datum
utlamnad|Utlämnad till kunden|datum
motesdag|Mötesdag|datum
motesform|Mötesform|text
deltagare|Deltagare|text
forkopsinformation|Förköpsinformation lämnad|datum
urval|Rådets urval|text
ersattning|Ersättning för uppdraget|text
bakgrund|Bakgrund|text
ekonomi|Ekonomi|text
familj|Familj|text
syfte|Syfte|text
kunskap|Kunskap och erfarenhet|text
risk|Risktolerans|text
horisont|Placeringshorisont|text
hallbarhet|Hållbarhet|text
placeringsinslag|Placeringsinslag|ja
behov|Behov|text
kundens_beslut|Kundens beslut|text
avvikelse_fran_rad|Avvikelse från rådet|text
""", KUND)
def _radgivningar(q):
    for r in q.egna("""SELECT r.*, a.namn vem FROM radgivning r JOIN kund k ON k.id = r.kund_id
                       JOIN anvandare a ON a.id = r.formedlare_id WHERE {v} ORDER BY r.id DESC"""):
        d = json.loads(r["data"])
        yield {"radgivning_id": r["id"], "kund_id": r["kund_id"], "dokumentnummer": r["lopnr"] and str(r["lopnr"]),
               "radgivningsstatus": "Låst" if r["status"] == "last" else "Utkast", "radgivare": r["vem"],
               "paborjad": _dag(r["skapad"]), "last": _dag(r["last_tid"]), "utlamnad": _dag(r["utlamnad"]),
               "forkopsinformation": d.get("forkop_dag") or None, "urval": d.get("analys") or None,
               "placeringsinslag": _ja(d.get("placering")), "avvikelse_fran_rad": d.get("avvikelse") or None,
               "behov": "; ".join(f"{b.get('omrade')}: {b.get('beskrivning')}" for b in d.get("behov") or []) or None,
               **{n: d.get(n) or None for n in ("motesdag", "motesform", "deltagare", "ersattning", "bakgrund", "ekonomi",
                                               "familj", "syfte", "kunskap", "risk", "horisont", "hallbarhet",
                                               "kundens_beslut")}}


@tabell("rad", "Råd", "En rad per råd i rådgivningarna", """
radgivning_id|Rådgivnings-id|id
atgard|Rådets åtgärd|text|Teckna, Ändra, Behåll, Avsluta eller Avråd
omrade|Rådets område|text
rad_bolag|Rådets bolag|text
produkt|Rådets produkt|text
rad_premie|Rådets årspremie|kr
motivering|Rådets motivering|text
""", {"radgivningar": "{t}.radgivning_id = radgivningar.radgivning_id"})
def _rad(q):
    for r in q.egna("SELECT r.id, r.data FROM radgivning r JOIN kund k ON k.id = r.kund_id WHERE {v}"):
        for x in json.loads(r["data"]).get("rad") or []:
            yield {"radgivning_id": r["id"], "atgard": x.get("atgard"), "omrade": x.get("omrade"),
                   "rad_bolag": x.get("bolag") or None, "produkt": x.get("produkt") or None,
                   "rad_premie": x.get("premie"), "motivering": x.get("motivering")}


@tabell("offerter", "Offert", "Upphandlingar och offerter, en rad per offert", """
kund_id|Kund-id|id
upphandling_gren|Upphandlad gren|text
upphandling_behov|Upphandlingens behov|text
upphandling_startad|Upphandling startad|datum
avgjord|Upphandling avgjord|datum
offert_bolag|Offert från|text
offert_premie|Offererad årspremie|kr
sjalvrisk|Självrisk|kr
offert_provision_procent|Provision i offerten|procent
offert_provision|Provision per år i offerten|kr
uppfyller|Uppfyllda moment|text
undantag|Undantag|text
giltig_till|Offert giltig till|datum
vald|Vald offert|ja
val_motivering|Motivering till valet|text
""", KUND)
def _offerter(q):
    for r in q.egna("""SELECT u.*, o.id oid, b.namn bolag, o.premie, o.sjalvrisk, o.provision_bps, o.uppfyller, o.undantag,
                       o.giltig_till FROM upphandling u JOIN kund k ON k.id = u.kund_id LEFT JOIN offert o
                       ON o.upphandling_id = u.id LEFT JOIN bolag b ON b.id = o.bolag_id WHERE {v} ORDER BY u.id DESC"""):
        ut = {"kund_id": r["kund_id"], "upphandling_gren": r["gren"], "upphandling_behov": r["behov"] or None,
              "upphandling_startad": r["skapad"], "avgjord": _dag(r["avgjord"])}
        if r["oid"]:
            vald = r["oid"] == r["vald_offert_id"]
            ut |= {"offert_bolag": r["bolag"], "offert_premie": _kr(r["premie"]), "sjalvrisk": _kr(r["sjalvrisk"]),
                   "offert_provision_procent": r["provision_bps"] / 100,
                   "offert_provision": round(r["premie"] * r["provision_bps"] / 10000) / 100,
                   "uppfyller": ", ".join(json.loads(r["uppfyller"])) or None, "undantag": r["undantag"] or None,
                   "giltig_till": r["giltig_till"], "vald": _ja(vald), "val_motivering": r["motivering"] if vald else None}
        yield ut


# --- Administration ----------------------------------------------------------------------------
@tabell("fullmakter", "Fullmakt", "En rad per fullmakt", """
kund_id|Kund-id|id
omfattning|Fullmaktens omfattning|text
fullmakt_fran|Fullmakt från|datum
fullmakt_slut|Fullmakt gäller till|datum
aterkallad|Fullmakt återkallad|datum
fullmakt_giltig|Fullmakt gäller i dag|ja
""", KUND)
def _fullmakter(q):
    i = q.dag.isoformat()
    for r in t.fullmakter(q.anv):
        yield {"kund_id": r["kund_id"], "omfattning": r["omfattning"], "fullmakt_fran": r["fran"],
               "fullmakt_slut": r["till"], "aterkallad": r["aterkallad"],
               "fullmakt_giltig": _ja(not r["aterkallad"] and r["fran"] <= i <= r["till"])}


@tabell("skador", "Skada", "En rad per skada", """
forsakring_id|Försäkrings-id|id
intraffad|Skada inträffade|datum
skadebeskrivning|Skadebeskrivning|text
bolagets_ref|Bolagets skadereferens|text
skadestatus|Skadestatus|text|Öppen, Reglerad eller Avböjd
reserv|Reserverat|kr
skada_utbetalt|Utbetalt för skadan|kr
""", FORS)
def _skador(q):
    for r in t.skador(q.anv):
        yield {"forsakring_id": r["forsakring_id"], "intraffad": r["intraffad"], "skadebeskrivning": r["beskrivning"],
               "bolagets_ref": r["bolagets_ref"] or None, "skadestatus": r["status"], "reserv": _kr(r["reserv"]),
               "skada_utbetalt": _kr(r["utbetalt"])}


@tabell("klagomal", "Klagomål", "En rad per klagomål", """
kund_id|Kund-id|id
inkom|Klagomål inkom|datum
klagomal_beskrivning|Klagomålet gäller|text
svar_senast|Svar senast|datum
besvarat|Klagomål besvarat|datum
klagomal_svar|Svar på klagomålet|text
klagomal_oppet|Klagomål öppet|ja
""", KUND)
def _klagomal(q):
    for r in t.klagomal(q.anv):
        yield {"kund_id": r["kund_id"], "inkom": r["inkom"], "klagomal_beskrivning": r["beskrivning"],
               "svar_senast": r["frist"], "besvarat": r["besvarat"], "klagomal_svar": r["svar"] or None,
               "klagomal_oppet": _ja(not r["besvarat"])}


@tabell("uppgifter", "Uppgift", "Egna uppgifter att göra", """
kund_id|Kund-id|id
uppgift|Uppgift|text
uppgift_ansvarig|Uppgiftens ansvariga|text
uppgift_senast|Uppgift senast|datum
uppgift_klar|Uppgift klar|datum
""", KUND)
def _uppgifter(q):
    for r in rader(q.con, """SELECT u.*, a.namn FROM uppgift u JOIN anvandare a ON a.id = u.ansvarig_id
                             WHERE ? OR u.ansvarig_id = ? ORDER BY u.senast""", int(q.admin), q.anv["id"]):
        yield {"kund_id": r["kund_id"], "uppgift": r["text"], "uppgift_ansvarig": r["namn"],
               "uppgift_senast": r["senast"], "uppgift_klar": _dag(r["klar"])}


@tabell("dokument", "Dokument", "Förteckning över kundernas dokument, utan innehåll", """
kund_id|Kund-id|id
dokumentnamn|Dokumentets namn|text
dokumentkategori|Dokumentets kategori|text
dokument_sparat|Dokumentet sparat|datum
storlek_kb|Storlek i kB|tal
""", KUND)
def _dokument(q):
    for r in q.egna("""SELECT d.kund_id, d.namn, d.kategori, d.tid, LENGTH(d.innehall) n FROM dokument d
                       JOIN kund k ON k.id = d.kund_id WHERE {v} ORDER BY d.id DESC"""):
        yield {"kund_id": r["kund_id"], "dokumentnamn": r["namn"], "dokumentkategori": r["kategori"],
               "dokument_sparat": _dag(r["tid"]), "storlek_kb": round(r["n"] / 1024, 1)}


@tabell("historik", "Händelse", "Loggen: anteckningar, ändringar och inläsningar", """
kund_id|Kund-id|id
tidpunkt|Tidpunkt|datum
anvandare|Utförd av|text
handelsetyp|Typ av händelse|text
handelse_text|Händelse|text
""", KUND)
def _historik(q):
    for r in rader(q.con, f"""SELECT l.*, a.namn FROM logg l LEFT JOIN kund k ON k.id = l.kund_id LEFT JOIN anvandare a
                              ON a.id = l.anvandare_id WHERE {q.villkor} ORDER BY l.id DESC""", *q.arg):
        yield {"kund_id": r["kund_id"], "tidpunkt": r["tid"][:16].replace("T", " "), "anvandare": r["namn"],
               "handelsetyp": r["typ"], "handelse_text": r["text"]}


# --- Personal --------------------------------------------------------------------------------------
@tabell("anstallda", "Anställd", "Anställda hos företagskunder enligt personalrapporterna", """
kund_id|Kund-id|id
arbetsgivare_orgnr|Arbetsgivarens orgnr|text
arbetsgivare|Arbetsgivare|text
anstalld|Anställd|text|Den anställdas namn
personnummer|Den anställdas personnummer|text
anstallningsnummer|Anställningsnummer|text
kategori|Personalkategori|text
anstalld_fran|Anställd från|datum
anstalld_till|Anställd till|datum
anstallningsstatus|Anställningsstatus|text|Anställd eller Slutat
manadslon|Månadslön|kr
anmald_premie|Månadspremie enligt arbetsgivaren|kr
grad|Tjänstgöringsgrad|procent
""", KUND)
def _anstallda(q):
    i = q.dag.isoformat()
    for r in q.egna("""SELECT x.*, k.namn arbetsgivare, k.idnr orgnr FROM anstalld x JOIN kund k ON k.id = x.kund_id
                       WHERE {v} ORDER BY x.namn COLLATE NOCASE"""):
        yield {"kund_id": r["kund_id"], "arbetsgivare_orgnr": r["orgnr"], "arbetsgivare": r["arbetsgivare"],
               "anstalld": r["namn"], "personnummer": r["idnr"], "anstallningsnummer": r["anstnr"] or None,
               "kategori": r["kategori"] or None, "anstalld_fran": r["fran"], "anstalld_till": r["slut"],
               "anstallningsstatus": "Slutat" if r["slut"] and r["slut"] <= i else "Anställd",
               "manadslon": _kr(r["lon"]), "anmald_premie": _kr(r["premie"]), "grad": r["grad"]}


@tabell("avvikelser", "Avvikelse", "Avvikelser mellan personalrapporterna och MIS Life", """
kund_id|Kund-id|id
avvikelsetyp|Typ av avvikelse|text
avvikelse_person|Person|text
avvikelse_personnummer|Personens personnummer|text
avvikelse_text|Avvikelse|text
upptackt|Upptäckt|datum
avvikelsestatus|Avvikelsens status|text|Öppen, Hos kunden, Hos bolaget eller Godkänd
kommentar|Kommentar till avvikelsen|text
lost|Löst|datum
""", KUND)
def _avvikelser(q):
    for r in q.egna("SELECT x.* FROM avvikelse x JOIN kund k ON k.id = x.kund_id WHERE {v} ORDER BY x.id DESC"):
        yield {"kund_id": r["kund_id"], "avvikelsetyp": r["typ"], "avvikelse_person": r["namn"],
               "avvikelse_personnummer": r["idnr"], "avvikelse_text": r["text"], "upptackt": _dag(r["forst"]),
               "avvikelsestatus": r["status"], "kommentar": r["kommentar"] or None, "lost": _dag(r["lost"])}


@tabell("personalandringar", "Personaländring", "Ändringar i de anställdas uppgifter, rapport för rapport", """
kund_id|Kund-id|id
andring_person|Anställd|text
andringstyp|Typ av ändring|text
andring|Ändring|text
andring_dag|Rapportens dag|datum
""", KUND)
def _personalandringar(q):
    for r in q.egna("""SELECT x.kund_id, x.namn, h.typ, h.text, p.dag FROM anstalld_handelse h
                       JOIN anstalld x ON x.id = h.anstalld_id JOIN personalrapport p ON p.id = h.rapport_id
                       JOIN kund k ON k.id = x.kund_id WHERE {v} ORDER BY h.id DESC"""):
        yield {"kund_id": r["kund_id"], "andring_person": r["namn"], "andringstyp": r["typ"], "andring": r["text"],
               "andring_dag": r["dag"]}


@tabell("personalrapporter", "Personalrapport", "Inlästa personalrapporter", """
kund_id|Kund-id|id
rapport_dag|Rapporten gäller per|datum
rapport_filnamn|Rapportens filnamn|text
rapport_inlast|Rapporten inläst|datum
rapport_inlast_av|Rapporten inläst av|text
rapport_antal|Personer i rapporten|antal
fullstandig|Innehåller alla anställda|ja
""", KUND)
def _personalrapporter(q):
    for r in q.egna("""SELECT x.*, a.namn vem FROM personalrapport x JOIN kund k ON k.id = x.kund_id
                       JOIN anvandare a ON a.id = x.anvandare_id WHERE {v} ORDER BY x.id DESC"""):
        yield {"kund_id": r["kund_id"], "rapport_dag": r["dag"], "rapport_filnamn": r["filnamn"],
               "rapport_inlast": _dag(r["tid"]), "rapport_inlast_av": r["vem"], "rapport_antal": r["antal"],
               "fullstandig": _ja(r["fullstandig"])}


@tabell("avstamningar", "Avstämning", "Veckovisa avstämningar mot MIS Life", """
kund_id|Kund-id|id
vecka|Vecka|text
avstamd|Avstämd|datum
avstamda_anstallda|Avstämda anställda|antal
oppna_avvikelser|Öppna avvikelser|antal
losta_avvikelser|Lösta avvikelser|antal
""", KUND)
def _avstamningar(q):
    for r in q.egna("SELECT x.* FROM avstamning x JOIN kund k ON k.id = x.kund_id WHERE {v} ORDER BY x.vecka DESC"):
        yield {"kund_id": r["kund_id"], "vecka": r["vecka"], "avstamd": _dag(r["tid"]), "avstamda_anstallda": r["anstallda"],
               "oppna_avvikelser": r["oppna"], "losta_avvikelser": r["losta"]}


# --- Byrån -------------------------------------------------------------------------------------------
@tabell("medarbetare", "Medarbetare", "Byråns användare", """
medarbetare|Medarbetare|text
medarbetare_epost|Medarbetarens e-post|text
roll|Roll|text
konto_aktivt|Aktivt konto|ja
kunder_ansvar|Antal kunder|antal|Ej arkiverade
utbildning_i_ar|Utbildningstimmar i år|tal
""")
def _medarbetare(q):
    for r in rader(q.con, """SELECT a.*, (SELECT COUNT(*) FROM kund k WHERE k.ansvarig_id = a.id AND k.arkiverad = 0) n,
          (SELECT COALESCE(SUM(minuter), 0) FROM utbildning u WHERE u.anvandare_id = a.id AND u.dag LIKE ?) minuter
          FROM anvandare a WHERE ? OR a.id = ? ORDER BY a.namn""", f"{q.dag.year}-%", int(q.admin), q.anv["id"]):
        yield {"medarbetare": r["namn"], "medarbetare_epost": r["epost"], "konto_aktivt": _ja(r["aktiv"]),
               "roll": "Administratör" if r["roll"] == "admin" else "Förmedlare", "kunder_ansvar": r["n"],
               "utbildning_i_ar": r["minuter"] / 60}


@tabell("utbildning", "Utbildning", "Registrerad utbildning, en rad per tillfälle", """
utbildad|Utbildad person|text
utbildningsdag|Utbildningsdag|datum
amne|Ämne|text
timmar|Timmar|antal
""")
def _utbildning(q):
    for r in rader(q.con, """SELECT u.*, a.namn FROM utbildning u JOIN anvandare a ON a.id = u.anvandare_id
                             WHERE ? OR a.id = ? ORDER BY u.dag DESC""", int(q.admin), q.anv["id"]):
        yield {"utbildad": r["namn"], "utbildningsdag": r["dag"], "amne": r["amne"], "timmar": r["minuter"] / 60}


@tabell("bolagsfragor", "Bolagsfråga", "Frågor som har skickats till bolagen via SSEK", """
fraga_tid|Skickad|datum
fraga_bolag|Skickad till|text
fraga_anvandare|Skickad av|text
fraga_antal|Antal kunder i frågan|antal
fraga_resultat|Resultat|text
""", admin=True)
def _bolagsfragor(q):
    for r in rader(q.con, """SELECT m.*, b.namn bolag, a.namn vem FROM meddelande m JOIN bolag b ON b.id = m.bolag_id
                             JOIN anvandare a ON a.id = m.anvandare_id ORDER BY m.id DESC"""):
        yield {"fraga_tid": r["tid"][:16].replace("T", " "), "fraga_bolag": r["bolag"], "fraga_anvandare": r["vem"],
               "fraga_antal": r["antal"], "fraga_resultat": r["resultat"]}


def omraden(anv) -> dict[str, Tabell]:
    return {n: x for n, x in TABELLER.items() if not x.admin or anv["roll"] == "admin"}


def natbara(bas: str) -> list[str]:
    """Området självt och de områden som går att koppla till utan att raderna blir fler."""
    ut = [bas]
    for n in ut:
        ut += [m for m in TABELLER[n].kopplingar if m not in ut]
    return ut
