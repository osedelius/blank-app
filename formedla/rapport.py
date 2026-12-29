"""Rapporter: byggaren, körning och sparade rapporter.

Varje rapport körs mot en tillfällig databas i minnet. Den innehåller bara områdena i frågan, bara det användaren
får se, och kan inte ändras. Det gäller även SQL som någon har skrivit själv eller fått från Claude.
"""
import csv
import io
import json
import re
import sqlite3
import time
from datetime import date, timedelta

import openpyxl

from . import tjanst as t
from .db import infoga, las, rad, rader, tx
from .rapportdata import TABELLER, Kalla, natbara, omraden
from .regler import Fel

MAX_RADER = 20_000
MAX_SEKUNDER = 5
# Belopp som inte går att lägga ihop: samma belopp står på flera rader eller gäller olika tider.
EJ_SUMMA = {"villkor", "pensionsformaner", "forsakringsbelopp"}
SQLTYP = {"id": "INTEGER", "text": "TEXT", "datum": "TEXT", "ja": "TEXT"}
_TILLATET = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

# Vad som går att filtrera på: namn -> (kolumntyper, SQL-villkor, vad användaren fyller i)
FILTER = {
    "är": ("text ja", "{k} IN ({v})", "val"),
    "är inte": ("text ja", "({k} IS NULL OR {k} NOT IN ({v}))", "val"),
    "innehåller": ("text", "instr(gemener({k}), gemener({v})) > 0", "text"),
    "är minst": ("kr antal tal procent", "{k} >= {v}", "tal"),
    "är högst": ("kr antal tal procent", "{k} <= {v}", "tal"),
    "är från och med": ("datum", "{k} >= {v}", "datum"),
    "är till och med": ("datum", "substr({k}, 1, 10) <= {v}", "datum"),
    "infaller inom så här många dagar": ("datum", "substr({k}, 1, 10) BETWEEN {v} AND {v}", "framat"),
    "infaller de senaste så här många dagarna": ("datum", "substr({k}, 1, 10) BETWEEN {v} AND {v}", "bakat"),
    "är ifyllt": ("text ja kr antal tal procent datum", "({k} IS NOT NULL AND {k} <> '')", ""),
    "saknas": ("text ja kr antal tal procent datum", "({k} IS NULL OR {k} = '')", ""),
}


def _def(omrade, kolumner, filter=(), sortera=None, fallande=False, summera=()):
    return {"omrade": omrade, "kolumner": kolumner.split(), "filter": list(filter), "sortera": sortera,
            "fallande": fallande, "summera": list(summera)}


_AKTIV = {"kolumn": "forsakringar.status", "op": "är", "varde": ["Aktiv"]}
STANDARD = {
    "Försäkringsrapport": _def("forsakringar", """kunder.namn kunder.personnummer forsakringar.bolag forsakringar.nummer
        forsakringar.gren forsakringar.forsakrad forsakringar.arspremie forsakringar.kapital forsakringar.fran
        forsakringar.till kunder.formedlare""", [_AKTIV], "kunder.namn"),
    "Kunder": _def("kunder", """kunder.namn kunder.personnummer kunder.kundtyp kunder.epost kunder.telefon
        kunder.antal_forsakringar kunder.total_arspremie kunder.totalt_kapital kunder.senaste_radgivning
        kunder.fullmakt_till kunder.formedlare""", [{"kolumn": "kunder.arkiverad", "op": "är", "varde": ["Nej"]}],
                   "kunder.namn"),
    "Försäkringsskydd": _def("forsakringar", """kunder.namn forsakringar.forsakrad forsakringar.bolag forsakringar.nummer
        forsakringar.pension_fran forsakringar.pension_per_manad forsakringar.sjukersattning forsakringar.karens_dagar
        forsakringar.dodsfallskapital forsakringar.efterlevande_per_manad forsakringar.aterbetalningsskydd""",
                             [_AKTIV], "forsakringar.forsakrad"),
    "Kapital och innehav": _def("innehav", """kunder.namn forsakringar.bolag forsakringar.nummer innehav.innehav
        innehav.isin innehav.varde innehav.vardeforandring innehav.avgift innehav.vardedatum""", [_AKTIV],
                                "innehav.varde", True),
    "Bestånd per bolag": _def("forsakringar", "forsakringar.arspremie forsakringar.kapital forsakringar.provision_per_ar",
                              [_AKTIV], "forsakringar.kapital", True, ["forsakringar.bolag"]),
    "Förfaller inom 90 dagar": _def("forsakringar", """forsakringar.till kunder.namn forsakringar.bolag forsakringar.nummer
        forsakringar.gren forsakringar.arspremie kunder.formedlare""", [_AKTIV, {
            "kolumn": "forsakringar.till", "op": "infaller inom så här många dagar", "varde": 90}], "forsakringar.till"),
    "Anställda": _def("anstallda", """anstallda.arbetsgivare anstallda.anstalld anstallda.personnummer
        anstallda.anstalld_fran anstallda.manadslon anstallda.anmald_premie anstallda.kategori""",
                      [{"kolumn": "anstallda.anstallningsstatus", "op": "är", "varde": ["Anställd"]}],
                      "anstallda.anstalld"),
    "Provision per bolag och månad": _def("provision", "provision.vantad provision.utbetald provision.skillnad", [
        {"kolumn": "provision.fil_inlast", "op": "är", "varde": ["Ja"]}], "provision.manad", True,
        ["provision.manad", "provision.provision_bolag"]),
}


# --- Byggaren ------------------------------------------------------------------------------
def valbara(anv, omrade: str) -> dict[str, tuple[str, str, str]]:
    """Kolumner som går att välja: 'område.fält' -> (rubrik, typ, område i klartext)."""
    if omrade not in omraden(anv):
        raise Fel("Rapporten bygger på uppgifter som du saknar behörighet till.")
    return {f"{n}.{f}": (rub, typ, TABELLER[n].rubrik) for n in natbara(omrade)
            for f, (rub, typ, _) in TABELLER[n].kolumner.items() if typ != "id"}


def _enhet(rubrik: str, typ: str) -> str:
    return rubrik + {"kr": " (kr)", "procent": " (%)"}.get(typ, "")


def _citera(namn: str) -> str:
    return '"' + namn.replace('"', '""') + '"'


def bygg(anv, d: dict) -> tuple[str, dict]:
    """Gör en byggd rapport till SQL och parametrar. Alla namn kontrolleras mot kolumnlistan."""
    kol = valbara(anv, d["omrade"])
    okanda = {x for x in [*d["kolumner"], *d["summera"], *(f["kolumn"] for f in d["filter"])] if x not in kol}
    if okanda:
        raise Fel(f"Kolumner som inte längre finns: {', '.join(sorted(okanda))}.")
    if not d["kolumner"] and not d["summera"]:
        raise Fel("Välj minst en kolumn.")
    grupp, uttryck = d["summera"], {}
    for k in [*grupp, *(k for k in d["kolumner"] if k not in grupp)]:
        rub, typ, omr = kol[k]
        ut = f"{k}"
        if grupp and k not in grupp:
            # Värden från ett kopplat område upprepas på flera rader. Summan skulle bli fel, så de tas inte med.
            if typ not in ("kr", "antal", "tal", "procent") or k.split(".")[0] != d["omrade"]:
                continue
            summa = typ in ("kr", "antal") and d["omrade"] not in EJ_SUMMA
            ut = f"SUM({k})" if summa else f"AVG({k})"
            rub += "" if summa else ", medel"
        rubrik = _enhet(rub, typ)
        if rubrik in (r for _, r in uttryck.values()):
            rubrik = _enhet(f"{omr}: {rub[0].lower()}{rub[1:]}", typ)
        uttryck[k] = (ut, rubrik)
    val = [f"{u} AS {_citera(r)}" for u, r in uttryck.values()]
    if grupp:
        val.insert(len(grupp), 'COUNT(*) AS "Antal"')
    behov = {k.split(".")[0] for k in [*uttryck, *(f["kolumn"] for f in d["filter"])]}
    koppla, kvar = [], [d["omrade"]]
    for n in kvar:  # bara de områden som behövs, och de på vägen dit
        for m, villkor in TABELLER[n].kopplingar.items():
            if m not in kvar and behov & set(natbara(m)):
                kvar.append(m)
                koppla.append(f"LEFT JOIN {m} ON {villkor.format(t=n)}")
    par, var = {}, []
    for i, f in enumerate(d["filter"]):
        if f["op"] not in FILTER or kol[f["kolumn"]][1] not in FILTER[f["op"]][0].split():
            raise Fel("Filtret passar inte kolumnen.")
        _, sql, fyll = FILTER[f["op"]]
        v = f.get("varde")
        if fyll and v in (None, "", []):
            continue  # inte ifyllt än
        if fyll == "framat":
            v = [date.today().isoformat(), (date.today() + timedelta(days=int(v))).isoformat()]
        elif fyll == "bakat":
            v = [(date.today() - timedelta(days=int(v))).isoformat(), date.today().isoformat()]
        v = v if isinstance(v, list) else [v]
        namn = [f"f{i}_{j}" for j in range(len(v))] if fyll else []
        par |= dict(zip(namn, v))
        if "{v} AND {v}" in sql:
            sql = sql.replace("{v} AND {v}", f":{namn[0]} AND :{namn[1]}")
        var.append(sql.format(k=f["kolumn"], v=", ".join(f":{n}" for n in namn)))
    sql = f"SELECT {', '.join(val)}\nFROM {d['omrade']}" + "".join(f"\n{k}" for k in koppla)
    if var:
        sql += "\nWHERE " + "\n  AND ".join(var)
    if grupp:
        sql += "\nGROUP BY " + ", ".join(grupp)
    s = d.get("sortera")
    if s in uttryck:
        u, sv = uttryck[s][0], " COLLATE SV" if kol[s][1] == "text" else ""
        sql += f"\nORDER BY {u} IS NULL, {u}{sv}{' DESC' if d['fallande'] else ''}"
    return sql, par


# --- Körning ---------------------------------------------------------------------------------
def _sv(a, b):
    def nyckel(x):
        return x.casefold().translate(str.maketrans("åäöéü", "{|}eu"))
    a, b = nyckel(a), nyckel(b)
    return (a > b) - (a < b)


def _kopia(anv, sql: str) -> sqlite3.Connection:
    mem = sqlite3.connect(":memory:")
    mem.create_function("gemener", 1, lambda x: None if x is None else str(x).casefold(), deterministic=True)
    mem.create_collation("SV", _sv)
    ord_ = set(re.findall(r"\w+", sql.lower()))
    with las() as con:
        con.execute("BEGIN")
        q = Kalla(con, anv)
        for n, tab in omraden(anv).items():
            falt = list(tab.kolumner)
            typer = ", ".join(f"{k} {SQLTYP.get(v[1], 'REAL')}" for k, v in tab.kolumner.items())
            mem.execute(f"CREATE TABLE {n} ({typer})")
            if n in ord_:
                mem.executemany(f"INSERT INTO {n} VALUES ({', '.join('?' * len(falt))})",
                                ([(None if (v := r.get(k)) == "" else v) for k in falt] for r in tab.hamta(q)))
        con.execute("COMMIT")
    mem.commit()
    if "anstallda" in ord_ and "forsakringar" in ord_:
        mem.execute("CREATE INDEX ix1 ON anstallda(personnummer)")
    for n in {"kunder": "kund_id", "forsakringar": "forsakring_id", "radgivningar": "radgivning_id"}.items():
        if n[0] in ord_:
            mem.execute(f"CREATE INDEX ix_{n[0]} ON {n[0]}({n[1]})")
    mem.commit()
    return mem


class SqlFel(Fel):
    """Frågan gick inte att köra. Texten kommer från SQLite och innehåller inga kunduppgifter."""


def kor(anv, sql: str, par: dict | None = None) -> dict:
    """Kör en fråga. Ger {'kolumner': [...], 'rader': [[...]], 'avkortad': bool}."""
    mem = _kopia(anv, sql)
    try:
        mem.execute("PRAGMA query_only = ON")
        mem.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        mem.set_authorizer(lambda kod, a, b, *_: sqlite3.SQLITE_OK if kod in _TILLATET and b != "load_extension"
                           else sqlite3.SQLITE_DENY)
        slut = time.monotonic() + MAX_SEKUNDER
        mem.set_progress_handler(lambda: time.monotonic() > slut, 10_000)
        try:
            c = mem.execute(sql, par or {})
            if not c.description:
                raise SqlFel("Bara frågor som läser uppgifter går att köra.")
            svar = c.fetchmany(MAX_RADER + 1)
        except (sqlite3.Error, sqlite3.Warning) as e:
            text = str(e)
            if "interrupted" in text:
                raise Fel("Rapporten tog för lång tid. Välj färre uppgifter.") from None
            if "not authorized" in text or "prohibited" in text:
                raise SqlFel("Bara frågor som läser uppgifter går att köra.") from None
            raise SqlFel(f"Frågan gick inte att köra: {text}") from None
        namn = []
        for x in c.description:
            n, i = x[0], 2
            while n in namn:
                n, i = f"{x[0]} {i}", i + 1
            namn.append(n)
    finally:
        mem.close()
    return {"kolumner": namn, "rader": [list(r) for r in svar[:MAX_RADER]], "avkortad": len(svar) > MAX_RADER}


def kor_definition(anv, d: dict) -> dict:
    return kor(anv, d["sql"], d.get("parametrar")) if "sql" in d else kor(anv, *bygg(anv, d))


def varden(anv, omrade: str, kolumn: str) -> list[str]:
    """Värden att välja bland i ett filter."""
    if kolumn not in valbara(anv, omrade):
        return []
    tab = kolumn.split(".")[0]
    return [r[0] for r in kor(anv, f"SELECT DISTINCT {kolumn} FROM {tab} WHERE {kolumn} IS NOT NULL "
                                   f"ORDER BY {kolumn} COLLATE SV")["rader"]]


def summor(anv, d: dict, svar: dict) -> dict[str, float]:
    """Summa för de belopp som finns en gång per rad i rapporten."""
    if "sql" in d or d["summera"] or d["omrade"] in EJ_SUMMA:
        return {}
    egna = {_enhet(r, typ) for k, (r, typ, _) in valbara(anv, d["omrade"]).items()
            if typ == "kr" and k in d["kolumner"] and k.startswith(d["omrade"] + ".")}
    return {n: sum(r[i] or 0 for r in svar["rader"]) for i, n in enumerate(svar["kolumner"]) if n in egna}


# --- Export ------------------------------------------------------------------------------------
def _varde(v):
    return round(v, 2) if isinstance(v, float) else v


def som_excel(svar: dict, namn: str) -> bytes:
    bok = openpyxl.Workbook()
    b = bok.active
    b.title = re.sub(r"[\\/*?:\[\]]", " ", namn)[:31].strip() or "Rapport"
    b.append(svar["kolumner"])
    for r in svar["rader"]:
        b.append([None] * len(r))
        for i, v in enumerate(r, 1):
            c = b.cell(b.max_row, i)
            if isinstance(v, str):  # text som börjar med = ska inte bli en formel
                c.value, c.data_type = openpyxl.cell.cell.ILLEGAL_CHARACTERS_RE.sub("", v)[:32767], "s"
            else:
                c.value = _varde(v)
                if svar["kolumner"][i - 1].endswith("(kr)"):
                    c.number_format = "#,##0"
    for i, n in enumerate(svar["kolumner"], 1):
        kol = openpyxl.utils.get_column_letter(i)
        b.column_dimensions[kol].width = min(50, max([len(n)] + [len(str(r[i - 1] or "")) for r in svar["rader"][:200]]) + 2)
        b.cell(1, i).font = openpyxl.styles.Font(bold=True)
        b.cell(1, i).data_type = "s"
    b.freeze_panes = "A2"
    b.auto_filter.ref = b.dimensions
    ut = io.BytesIO()
    bok.save(ut)
    return ut.getvalue()


def som_csv(svar: dict) -> bytes:
    def ren(v):
        if isinstance(v, (int, float)):
            return str(_varde(v)).replace(".", ",")
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    ut = io.StringIO()
    w = csv.writer(ut, delimiter=";")
    w.writerow(map(ren, svar["kolumner"]))
    w.writerows([map(ren, r) for r in svar["rader"]])
    return ut.getvalue().encode("utf-8-sig")


# --- Sparade rapporter ----------------------------------------------------------------------------
def sparade(anv) -> list[dict]:
    """Egna rapporter och de som kollegor har delat. En delad rapport visar bara det läsaren själv får se."""
    with las() as con:
        ut = rader(con, """SELECT r.*, a.namn agare FROM rapport r JOIN anvandare a ON a.id = r.agare_id
                           WHERE r.agare_id = ? OR r.delad = 1 ORDER BY r.agare_id <> ?, r.namn COLLATE NOCASE""",
                   anv["id"], anv["id"])
    return [r | {"definition": json.loads(r["definition"]), "egen": r["agare_id"] == anv["id"]} for r in ut]


def spara(anv, namn: str, definition: dict, delad=False, rapport_id: int | None = None) -> int:
    namn = t._text(namn, "Rapportens namn")
    if "sql" not in definition:
        bygg(anv, definition)
    v = {"namn": namn, "definition": json.dumps(definition, ensure_ascii=False), "delad": int(delad), "andrad": t.nu()}
    with tx() as con:
        fanns = rad(con, "SELECT id FROM rapport WHERE agare_id = ? AND namn = ?", anv["id"], namn)
        if fanns and fanns["id"] != rapport_id:
            raise Fel("Du har redan en rapport med det namnet.")
        if rapport_id is None:
            rapport_id = infoga(con, "rapport", agare_id=anv["id"], **v)
        elif not con.execute("UPDATE rapport SET namn = ?, definition = ?, delad = ?, andrad = ? WHERE id = ? "
                             "AND agare_id = ?", (*v.values(), rapport_id, anv["id"])).rowcount:
            raise Fel("Bara den som äger rapporten kan ändra den. Spara den som en ny.")
        t._logg(con, anv, "Rapport", f"Sparade rapporten {namn}{', delad med byrån' if delad else ''}")
    return rapport_id


def ta_bort(anv, rapport_id: int) -> None:
    with tx() as con:
        r = rad(con, "SELECT * FROM rapport WHERE id = ?", rapport_id)
        if not r or (r["agare_id"] != anv["id"] and not (r["delad"] and anv["roll"] == "admin")):
            raise Fel("Bara den som äger rapporten kan ta bort den.")
        con.execute("DELETE FROM rapport WHERE id = ?", (rapport_id,))
        t._logg(con, anv, "Rapport", f"Tog bort rapporten {r['namn']}")
