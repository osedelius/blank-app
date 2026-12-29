"""Personalregister och veckovis avstämning mot försäkringarna. Samma behörighet som i tjanst.py."""
import csv
import hashlib
import io
import json
import re
from datetime import date, timedelta

from . import personal, tjanst as t
from .db import infoga, las, rad, rader, tx
from .regler import Fel

STATUS = ["Öppen", "Hos kunden", "Hos bolaget", "Godkänd"]
RAPPORT_DAGAR, BOLAG_DAGAR = 35, 10
_FALT = ("namn", "anstnr", "kategori", "fran", "slut", "lon", "premie", "grad")


def vecka(dag: date | None = None) -> str:
    ar, v, _ = (dag or date.today()).isocalendar()
    return f"{ar}-V{v:02d}"


def _foretag(con, anv, kund_id) -> dict:
    k = t._kund(con, anv, kund_id)
    if k["typ"] != "foretag":
        raise Fel("Personalrapporter hör till företagskunder.")
    return k


def installning(anv, kund_id) -> dict:
    """Kundens sparade kolumnval och premieregel."""
    with las() as con:
        _foretag(con, anv, kund_id)
        r = rad(con, "SELECT * FROM personalinstallning WHERE kund_id = ?", kund_id)
    return {"kolumner": json.loads(r["kolumner"]) if r else {},
            "regel": personal.TOM_REGEL | (json.loads(r["regel"]) if r else {})}


def spara_regel(anv, kund_id, under, over, fran_alder, till_alder) -> None:
    if not (0 <= under <= 100 and 0 <= over <= 100):
        raise Fel("Premien ska vara mellan 0 och 100 procent.")
    if till_alder and till_alder <= fran_alder:
        raise Fel("Den övre åldern måste vara högre än den lägre.")
    with tx() as con:
        _foretag(con, anv, kund_id)
        regel = json.dumps({"under": under, "over": over, "fran_alder": fran_alder, "till_alder": till_alder})
        con.execute("INSERT INTO personalinstallning (kund_id, regel) VALUES (?, ?) "
                    "ON CONFLICT (kund_id) DO UPDATE SET regel = excluded.regel", (kund_id, regel))
        t._logg(con, anv, "Personal", "Ändrade premieregeln för avstämning", kund_id)


def anstallda(anv, kund_id, slutade=False) -> list[dict]:
    with las() as con:
        _foretag(con, anv, kund_id)
        return rader(con, "SELECT * FROM anstalld WHERE kund_id = ? AND (? OR slut IS NULL OR slut > ?) "
                          "ORDER BY namn COLLATE NOCASE", kund_id, int(slutade), t.idag())


def rapporter(anv, kund_id) -> list[dict]:
    with las() as con:
        _foretag(con, anv, kund_id)
        return rader(con, "SELECT p.*, a.namn vem FROM personalrapport p JOIN anvandare a ON a.id = p.anvandare_id "
                          "WHERE p.kund_id = ? ORDER BY p.dag DESC, p.id DESC", kund_id)


def handelser(anv, kund_id) -> list[dict]:
    with las() as con:
        _foretag(con, anv, kund_id)
        return rader(con, """SELECT h.typ, h.text, p.dag, a.namn FROM anstalld_handelse h
            JOIN personalrapport p ON p.id = h.rapport_id JOIN anstalld a ON a.id = h.anstalld_id
            WHERE p.kund_id = ? ORDER BY p.dag DESC, h.id DESC LIMIT 500""", kund_id)


def las_in_rapport(anv, kund_id, filnamn, innehall: bytes, kolumner: dict, dag: str, fullstandig=True, arslon=False,
                   skarpt=False, bekraftat=False) -> dict:
    """Granskar (skarpt=False) eller läser in en rapport. Filen sparas inte, bara de valda uppgifterna."""
    _, poster = personal.las_fil(filnamn, innehall)
    tolkat = personal.tolka(poster, kolumner, arslon)
    if dag > t.idag():
        raise Fel("Rapportens datum ligger i framtiden.")
    h = hashlib.sha256(innehall).hexdigest()
    with tx() as con:
        _foretag(con, anv, kund_id)
        senast = rad(con, "SELECT MAX(dag) d FROM personalrapport WHERE kund_id = ?", kund_id)["d"]
        if senast and dag < senast:
            raise Fel(f"En nyare rapport från {senast} är redan inläst.")
        if rad(con, "SELECT 1 x FROM personalrapport WHERE kund_id = ? AND filhash = ? AND dag = ?", kund_id, h, dag):
            raise Fel("Rapporten är redan inläst.")
        gamla = {r["idnr"]: r for r in rader(con, "SELECT * FROM anstalld WHERE kund_id = ?", kund_id)}
        valda = {f for f, k in kolumner.items() if k} & set(_FALT)
        if kolumner.get("fornamn"):
            valda.add("namn")
        andr = personal.skillnader(gamla, tolkat["personer"], valda, fullstandig, dag, tolkat["olast"],
                                   tolkat["trasiga"])
        aktiva = sum(not g["slut"] or g["slut"] > dag for g in gamla.values())
        bort = sum(x["typ"] == "Slutar" and set(x["person"]) == {"slut"} for x in andr)
        ut = {"rader": andr, "fel": tolkat["fel"], "manga_slutar": bort > 3 and bort > aktiva * 0.25, "bort": bort,
              "aktiva": aktiva}
        if not skarpt:
            return ut
        if not tolkat["personer"]:
            raise Fel("Ingen rad gick att läsa in.")
        if ut["manga_slutar"] and not bekraftat:
            raise Fel(f"{bort} av {aktiva} anställda saknas i rapporten. Bekräfta att de har slutat.")
        rid = infoga(con, "personalrapport", kund_id=kund_id, dag=dag, filnamn=filnamn, filhash=h, tid=t.nu(),
                     anvandare_id=anv["id"], antal=len(tolkat["personer"]), fullstandig=int(fullstandig))
        for x in andr:
            if x["typ"] == "Oklar":
                continue
            p = x["person"]
            if x["typ"] == "Ny":
                aid = infoga(con, "anstalld", kund_id=kund_id, **p)
            else:
                aid = gamla[x["idnr"]]["id"]
                con.execute(f"UPDATE anstalld SET {', '.join(f'{f} = ?' for f in p)} WHERE id = ?", (*p.values(), aid))
            if x["typ"] != "Oförändrad":
                infoga(con, "anstalld_handelse", anstalld_id=aid, rapport_id=rid, typ=x["typ"], text=x["text"])
        con.execute("INSERT INTO personalinstallning (kund_id, kolumner) VALUES (?, ?) "
                    "ON CONFLICT (kund_id) DO UPDATE SET kolumner = excluded.kolumner",
                    (kund_id, json.dumps({f: k for f, k in kolumner.items() if k}, ensure_ascii=False)))
        t._logg(con, anv, "Personal", f"Läste in personalrapport per {dag} med {len(tolkat['personer'])} personer", kund_id)
    stam_av(anv, kund_id)
    return ut


# --- Avstämning -----------------------------------------------------------------------
def _forsakringar(con, k: dict) -> list[dict]:
    """Försäkringar som företaget står för. De kan ligga på den anställda, även hos en annan förmedlare."""
    alla = rader(con, """SELECT f.id, f.kund_id, f.nummer, f.gren, f.detaljer, b.namn bolag FROM forsakring f
        JOIN bolag b ON b.id = f.bolag_id WHERE f.avslutad IS NULL
        AND (f.kund_id = ? OR json_extract(f.detaljer, '$.tagare_idnr') = ?)""", k["id"], k["idnr"])
    for f in alla:
        f["detaljer"] = json.loads(f["detaljer"])
    return alla


def stam_av(anv, kund_id) -> int:
    """Jämför registret med försäkringarna och uppdaterar avvikelserna. Ger antalet öppna."""
    idag = t.idag()
    regel = installning(anv, kund_id)["regel"]
    with tx() as con:
        k = _foretag(con, anv, kund_id)
        folk = rader(con, "SELECT * FROM anstalld WHERE kund_id = ?", kund_id)
        if not folk:
            raise Fel("Läs in en personalrapport först.")
        nya = personal.avvikelser(folk, _forsakringar(con, k), regel, date.fromisoformat(idag))
        finns = {(a["typ"], a["idnr"]): a for a in rader(
            con, "SELECT * FROM avvikelse WHERE kund_id = ? AND lost IS NULL", kund_id)}
        for a in nya:
            g = finns.pop((a["typ"], a["idnr"]), None)
            if not g:
                infoga(con, "avvikelse", kund_id=kund_id, forst=idag, **a)
                continue
            # Ett godkännande gäller bara det läge som godkändes.
            status = "Öppen" if g["status"] == "Godkänd" and g["varde"] != a["varde"] else g["status"]
            con.execute("UPDATE avvikelse SET text = ?, varde = ?, namn = ?, status = ? WHERE id = ?",
                        (a["text"], a["varde"], a["namn"], status, g["id"]))
        for g in finns.values():
            con.execute("UPDATE avvikelse SET lost = ? WHERE id = ?", (idag, g["id"]))
        oppna = rad(con, "SELECT COUNT(*) n FROM avvikelse WHERE kund_id = ? AND lost IS NULL AND status <> 'Godkänd'",
                    kund_id)["n"]
        aktiva = sum(not p["slut"] or p["slut"] > idag for p in folk)
        con.execute("INSERT INTO avstamning (kund_id, vecka, tid, anvandare_id, anstallda, oppna, losta) VALUES "
                    "(?,?,?,?,?,?,?) ON CONFLICT (kund_id, vecka) DO UPDATE SET tid = excluded.tid, "
                    "anvandare_id = excluded.anvandare_id, anstallda = excluded.anstallda, oppna = excluded.oppna, "
                    "losta = avstamning.losta + excluded.losta",
                    (kund_id, vecka(date.fromisoformat(idag)), t.nu(), anv["id"], aktiva, oppna, len(finns)))
        t._logg(con, anv, "Avstämning", f"Stämde av personalen. {oppna} öppna avvikelser", kund_id)
    return oppna


def avstamningar(anv, kund_id) -> list[dict]:
    with las() as con:
        _foretag(con, anv, kund_id)
        return rader(con, "SELECT * FROM avstamning WHERE kund_id = ? ORDER BY vecka DESC", kund_id)


def avvikelser(anv, kund_id, losta=False) -> list[dict]:
    with las() as con:
        _foretag(con, anv, kund_id)
        return rader(con, f"SELECT * FROM avvikelse WHERE kund_id = ? AND lost IS {'NOT ' if losta else ''}NULL "
                          "ORDER BY typ, namn COLLATE NOCASE", kund_id)


def spara_avvikelse(anv, aid, status, kommentar) -> None:
    if status not in STATUS:
        raise Fel("Okänd status.")
    if status == "Godkänd" and not kommentar.strip():
        raise Fel("Skriv varför avvikelsen är i sin ordning.")
    with tx() as con:
        a = rad(con, "SELECT * FROM avvikelse WHERE id = ? AND lost IS NULL", aid)
        if not a:
            raise Fel("Avvikelsen är redan löst.")
        _foretag(con, anv, a["kund_id"])
        con.execute("UPDATE avvikelse SET status = ?, kommentar = ? WHERE id = ?", (status, kommentar.strip(), aid))
        t._logg(con, anv, "Avstämning", f"{a['typ']}: {status}", a["kund_id"])


def lage(anv, kund_id) -> list[str]:
    """Vad som gör avstämningen osäker."""
    ut = []
    with las() as con:
        k = _foretag(con, anv, kund_id)
        fors = _forsakringar(con, k)
        dag = rad(con, "SELECT MAX(dag) d FROM personalrapport WHERE kund_id = ?", kund_id)["d"]
    if dag and dag < t.om_dagar(-RAPPORT_DAGAR):
        ut.append(f"Personalrapporten är från {dag}. Be kunden om en ny.")
    med = [f for f in fors if f["detaljer"].get("forsakrad_idnr")]
    gamla = [f for f in med if f["detaljer"]["uppdaterad"] < t.om_dagar(-BOLAG_DAGAR)]
    if gamla:
        ut.append(f"{len(gamla)} av {len(med)} försäkringar har uppgifter från bolaget som är äldre än {BOLAG_DAGAR} dagar.")
    utan = [f for f in fors if not f["detaljer"].get("forsakrad_idnr") and f["gren"] in ("Tjänstepension", "Sjuk- och inkomst")]
    if utan:
        ut.append("Går inte att stämma av, eftersom försäkrad person saknas: " +
                  ", ".join(f"{f['bolag']} {f['nummer']}" for f in utan) + ".")
    if not med:
        ut.append("Inga försäkringar är inlästa från bolagen, så alla anställda visas som oförsäkrade.")
    return ut


def foretag(anv) -> list[dict]:
    """Företagskunder med läget för personal och avstämning."""
    egna = {k["id"]: k for k in t.kunder(anv) if k["typ"] == "foretag"}
    with las() as con:
        for r in rader(con, """SELECT k.id, (SELECT MAX(dag) FROM personalrapport p WHERE p.kund_id = k.id) rapport,
              (SELECT MAX(vecka) FROM avstamning s WHERE s.kund_id = k.id) vecka,
              (SELECT COUNT(*) FROM avvikelse a WHERE a.kund_id = k.id AND a.lost IS NULL AND a.status = 'Öppen') oppna,
              (SELECT MIN(forst) FROM avvikelse a WHERE a.kund_id = k.id AND a.lost IS NULL AND a.status = 'Öppen') forst
              FROM kund k WHERE k.typ = 'foretag'"""):
            if r["id"] in egna:
                egna[r["id"]] |= r
    return list(egna.values())


def veckans(anv) -> int:
    """Stämmer av de företag som inte är avstämda den här veckan."""
    n = 0
    for k in foretag(anv):
        if k["rapport"] and (k["vecka"] or "") < vecka():
            stam_av(anv, k["id"])
            n += 1
    return n


def hamta(anv, kund_id) -> list[str]:
    """Hämtar färska uppgifter från alla anslutna bolag och läser in dem. Ger en rad per bolag."""
    installning(anv, kund_id)  # stoppar den som saknar behörighet
    ut = []
    for a in t.anslutningar(anv):
        try:
            xml, bara = t.hamta_fran_bolag(anv, a["bolag_id"], [kund_id])
            r = t.las_in_mis(anv, xml, skarpt=True, bara=bara)["rader"]
            med = sum(x["status"] in ("Ny", "Ändrad", "Oförändrad") for x in r)
            ut.append(f"{a['bolag']}: {med} av {len(r)} försäkringar inlästa")
        except Fel as e:
            ut.append(f"{a['bolag']}: {e}")
    if not ut:
        raise Fel("Inget bolag är anslutet. Läs in en MIS Life-fil i stället.")
    return ut


def som_csv(poster: list[dict]) -> bytes:
    def ren(v):
        v = str(v or "")
        return "'" + v if v[:1] in "=+-@\t\r" and v else v
    ut = io.StringIO()
    w = csv.writer(ut, delimiter=";")
    w.writerow(["Avvikelse", "Personnummer", "Namn", "Detalj", "Upptäckt", "Status", "Kommentar"])
    for a in poster:
        w.writerow([a["typ"], a["idnr"], ren(a["namn"]), ren(re.sub("\u00a0", " ", a["text"])), a["forst"], a["status"],
                    ren(a["kommentar"])])
    return ut.getvalue().encode("utf-8-sig")


def att_gora(anv) -> list[dict]:
    ut = []
    for k in foretag(anv):
        if not k["rapport"]:
            continue
        nasta = (date.fromisoformat(k["rapport"]) + timedelta(days=RAPPORT_DAGAR)).isoformat()
        if nasta <= t.om_dagar(7):
            ut.append({"typ": "Personalrapport", "senast": nasta, "text": "Be kunden om en ny personalrapport",
                       "kund_id": k["id"], "kund": k["namn"], "personal": True})
        if k["oppna"]:
            ut.append({"typ": "Avstämning", "senast": (date.fromisoformat(k["forst"]) + timedelta(days=7)).isoformat(),
                       "text": f"{k['oppna']} {'avvikelse' if k['oppna'] == 1 else 'avvikelser'} mellan personal och "
                               "försäkringar", "kund_id": k["id"], "kund": k["namn"], "personal": True})
    return ut
