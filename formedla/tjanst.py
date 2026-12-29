"""Affärslogik. Varje funktion tar inloggad användare först och kontrollerar behörighet.

En förmedlare når bara sina egna kunder. En administratör når hela byrån.
"""
import csv
import hashlib
import hmac
import io
import json
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone

from . import mislife, prognos, provisionsfil, regler, ssek, testbolag, xmlbas
from .db import infoga, las, rad, rader, tx
from .regler import Fel


def nu() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def idag() -> str:
    return date.today().isoformat()


def om_dagar(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def _text(v, namn: str) -> str:
    v = str(v or "").strip()
    if not v:
        raise Fel(f"{namn} måste fyllas i.")
    return v


def _logg(con, anv, typ, text, kund_id=None):
    infoga(con, "logg", tid=nu(), anvandare_id=anv["id"] if anv else None, kund_id=kund_id, typ=typ, text=text)


def _admin(anv):
    if anv["roll"] != "admin":
        raise Fel("Det här kräver administratörsbehörighet.")


def _filter(anv) -> tuple[str, list]:
    return ("1=1", []) if anv["roll"] == "admin" else ("k.ansvarig_id = ?", [anv["id"]])


def _kund(con, anv, kund_id) -> dict:
    villkor, arg = _filter(anv)
    k = rad(con, f"SELECT k.*, a.namn ansvarig FROM kund k JOIN anvandare a ON a.id = k.ansvarig_id "
                 f"WHERE k.id = ? AND {villkor}", kund_id, *arg)
    if not k:
        raise Fel("Kunden finns inte, eller så saknar du behörighet.")
    k["profil"] = json.loads(k["profil"])
    return k


# --- Byrå, konton och inloggning --------------------------------------------
def _hasha(losen: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(losen.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return f"{salt.hex()}${h.hex()}"


_FALSK = _hasha(secrets.token_hex(8))


def _nytt_konto(con, namn, epost, losen, roll) -> int:
    if len(losen) < 12:
        raise Fel("Lösenordet måste ha minst 12 tecken.")
    epost = _text(epost, "E-post").lower()
    if "@" not in epost:
        raise Fel("Ange en giltig e-postadress.")
    if rad(con, "SELECT 1 x FROM anvandare WHERE epost = ?", epost):
        raise Fel("E-postadressen används redan.")
    return infoga(con, "anvandare", namn=_text(namn, "Namn"), epost=epost, losen=_hasha(losen), roll=roll)


def byra() -> dict | None:
    with las() as con:
        return rad(con, "SELECT * FROM byra")


def skapa_byra(namn, orgnr, admin_namn, epost, losen, demo=False) -> None:
    with tx() as con:
        if rad(con, "SELECT 1 x FROM byra"):
            raise Fel("Byrån är redan upplagd.")
        infoga(con, "byra", id=1, namn=_text(namn, "Byråns namn"), orgnr=regler.orgnummer(orgnr), demo=int(demo))
        _nytt_konto(con, admin_namn, epost, losen, "admin")


def spara_byra(anv, **v) -> None:
    _admin(anv)
    with tx() as con:
        con.execute("UPDATE byra SET namn=?, orgnr=?, adress=?, epost=?, telefon=?, klagomal=?",
                    (_text(v["namn"], "Namn"), regler.orgnummer(v["orgnr"]), v["adress"], v["epost"],
                     v["telefon"], v["klagomal"]))
        _logg(con, anv, "Byrå", "Ändrade byråns uppgifter")


def logga_in(epost: str, losen: str) -> dict:
    fel = Fel("Fel e-post eller lösenord, eller tillfälligt låst konto.")
    with tx() as con:
        a = rad(con, "SELECT * FROM anvandare WHERE epost = ? AND aktiv = 1", epost.strip())
        last = bool(a and a["last_till"] and a["last_till"] > nu())
        salt, facit = (a["losen"] if a else _FALSK).split("$")
        ratt = hmac.compare_digest(_hasha(losen, bytes.fromhex(salt)).split("$")[1], facit)
        ok = bool(a and ratt and not last)
        if ok:
            con.execute("UPDATE anvandare SET misslyckade = 0, last_till = NULL WHERE id = ?", (a["id"],))
            _logg(con, a, "Inloggning", "Loggade in")
        elif a and not last:
            n = a["misslyckade"] + 1
            till = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(timespec="seconds")
            con.execute("UPDATE anvandare SET misslyckade = ?, last_till = ? WHERE id = ?",
                        (0 if n >= 5 else n, till if n >= 5 else None, a["id"]))
    if not ok:  # efter transaktionen, så att räknaren sparas
        raise fel
    return {n: a[n] for n in ("id", "namn", "epost", "roll")}


def aktuell(anv_id: int) -> dict | None:
    """Läser om kontot, så att avstängning och ändrad roll slår igenom direkt."""
    with las() as con:
        return rad(con, "SELECT id, namn, epost, roll FROM anvandare WHERE id = ? AND aktiv = 1", anv_id)


def anvandare(anv) -> list[dict]:
    with las() as con:
        return rader(con, "SELECT id, namn, epost, roll, aktiv FROM anvandare ORDER BY namn")


def ny_anvandare(anv, namn, epost, losen, roll) -> int:
    _admin(anv)
    with tx() as con:
        i = _nytt_konto(con, namn, epost, losen, roll)
        _logg(con, anv, "Konto", f"Lade upp {namn}")
        return i


def satt_aktiv(anv, anv_id, aktiv: bool) -> None:
    _admin(anv)
    if anv_id == anv["id"]:
        raise Fel("Du kan inte stänga av ditt eget konto.")
    with tx() as con:
        con.execute("UPDATE anvandare SET aktiv = ? WHERE id = ?", (int(aktiv), anv_id))
        _logg(con, anv, "Konto", f"{'Aktiverade' if aktiv else 'Stängde av'} konto {anv_id}")


def bolag() -> list[dict]:
    with las() as con:
        return rader(con, "SELECT * FROM bolag ORDER BY namn")


def _bolag_id(con, namn) -> int:
    namn = _text(namn, "Försäkringsbolag")
    b = rad(con, "SELECT id FROM bolag WHERE namn = ?", namn)
    return b["id"] if b else infoga(con, "bolag", namn=namn)


def nytt_bolag(anv, namn, orgnr="") -> int:
    with tx() as con:
        i = _bolag_id(con, namn)
        if orgnr:
            _satt_orgnr(con, i, regler.orgnummer(orgnr))
        return i


def _satt_orgnr(con, bolag_id, orgnr) -> None:
    b = rad(con, "SELECT namn FROM bolag WHERE orgnr = ? AND id <> ?", orgnr, bolag_id)
    if b:
        raise Fel(f"Organisationsnumret tillhör redan {b['namn']}.")
    con.execute("UPDATE bolag SET orgnr = ? WHERE id = ?", (orgnr, bolag_id))


# --- Kunder -----------------------------------------------------------------
def kunder(anv, sok="", arkiverade=False) -> list[dict]:
    villkor, arg = _filter(anv)
    with las() as con:
        alla = rader(con, f"""
            SELECT k.id, k.typ, k.namn, k.idnr, k.epost, k.telefon, k.ansvarig_id, a.namn ansvarig,
              (SELECT COUNT(*) FROM forsakring f WHERE f.kund_id = k.id AND f.avslutad IS NULL) antal,
              (SELECT MAX(last_tid) FROM radgivning r WHERE r.kund_id = k.id AND r.status = 'last') senaste_rad
            FROM kund k JOIN anvandare a ON a.id = k.ansvarig_id
            WHERE {villkor} AND k.arkiverad = ? ORDER BY k.namn COLLATE NOCASE""", *arg, int(arkiverade))
    # I Python, eftersom LIKE i SQLite inte skiljer rätt på Å/å, Ä/ä och Ö/ö.
    s = sok.strip().casefold()
    siffror = s.replace("-", "")
    return [k for k in alla if not s or s in k["namn"].casefold() or s in k["epost"].casefold()
            or (siffror and siffror in k["idnr"].replace("-", ""))]


def kund(anv, kund_id) -> dict:
    with las() as con:
        return _kund(con, anv, kund_id)


def _ny_kund(con, anv, typ, namn, idnr, ansvarig_id=None, **v) -> int:
    idnr = regler.personnummer(idnr) if typ == "privat" else regler.orgnummer(idnr)
    if rad(con, "SELECT 1 x FROM kund WHERE idnr = ?", idnr):
        raise Fel("Det finns redan en kund med det numret i byråns register.")
    if anv["roll"] != "admin":
        ansvarig_id = anv["id"]
    i = infoga(con, "kund", typ=typ, namn=_text(namn, "Namn"), idnr=idnr, epost=v.get("epost", ""),
               telefon=v.get("telefon", ""), adress=v.get("adress", ""), foretradare=v.get("foretradare", ""),
               profil=json.dumps(v.get("profil", {}), ensure_ascii=False),
               ansvarig_id=ansvarig_id or anv["id"], skapad=nu())
    _logg(con, anv, "Kund", "Lade upp kunden", i)
    return i


def ny_kund(anv, **v) -> int:
    with tx() as con:
        return _ny_kund(con, anv, **v)


def spara_kund(anv, kund_id, **v) -> None:
    with tx() as con:
        k = _kund(con, anv, kund_id)
        ansvarig = v.get("ansvarig_id", k["ansvarig_id"])
        if ansvarig != k["ansvarig_id"]:
            _admin(anv)
        con.execute("UPDATE kund SET namn=?, epost=?, telefon=?, adress=?, foretradare=?, profil=?, ansvarig_id=? "
                    "WHERE id=?", (_text(v["namn"], "Namn"), v["epost"], v["telefon"], v["adress"],
                                   v["foretradare"], json.dumps(v["profil"], ensure_ascii=False), ansvarig, kund_id))
        _logg(con, anv, "Kund", "Ändrade kunduppgifter", kund_id)


def arkivera(anv, kund_id, arkiverad: bool) -> None:
    with tx() as con:
        _kund(con, anv, kund_id)
        con.execute("UPDATE kund SET arkiverad = ? WHERE id = ?", (int(arkiverad), kund_id))
        _logg(con, anv, "Kund", "Arkiverade kunden" if arkiverad else "Återställde kunden", kund_id)


def historik(anv, kund_id) -> list[dict]:
    with las() as con:
        _kund(con, anv, kund_id)
        return rader(con, "SELECT l.tid, a.namn vem, l.typ, l.text FROM logg l LEFT JOIN anvandare a "
                          "ON a.id = l.anvandare_id WHERE l.kund_id = ? ORDER BY l.id DESC", kund_id)


def anteckna(anv, kund_id, typ, text) -> None:
    with tx() as con:
        _kund(con, anv, kund_id)
        _logg(con, anv, typ, _text(text, "Anteckning"), kund_id)


def registerutdrag(anv, kund_id) -> str:
    """Allt som finns registrerat om en kund, som JSON."""
    with tx() as con:
        ut = {"kund": _kund(con, anv, kund_id)}
        for t in ("radgivning", "upphandling", "fullmakt", "klagomal", "uppgift", "forsakring", "anstalld", "personalrapport",
                  "avvikelse"):
            ut[t] = rader(con, f"SELECT * FROM {t} WHERE kund_id = ?", kund_id)
        for t in ("period", "skada"):
            ut[t] = rader(con, f"SELECT t.* FROM {t} t JOIN forsakring f ON f.id = t.forsakring_id "
                               "WHERE f.kund_id = ?", kund_id)
        ut["offert"] = rader(con, "SELECT o.* FROM offert o JOIN upphandling u ON u.id = o.upphandling_id "
                                  "WHERE u.kund_id = ?", kund_id)
        ut["provision"] = rader(con, """SELECT v.manad, p.nummer, p.belopp FROM provisionsrad p
            JOIN avrakning v ON v.id = p.avrakning_id JOIN forsakring f
            ON f.bolag_id = v.bolag_id AND f.nummer_norm = p.nummer_norm WHERE f.kund_id = ?""", kund_id)
        ut["dokument"] = rader(con, "SELECT id, namn, kategori, tid FROM dokument WHERE kund_id = ?", kund_id)
        ut["logg"] = rader(con, "SELECT tid, typ, text FROM logg WHERE kund_id = ?", kund_id)
        if ut["kund"]["typ"] == "privat":  # personen kan också vara anställd hos en företagskund
            ut["anstalld"] = rader(con, "SELECT a.*, k.namn arbetsgivare FROM anstalld a JOIN kund k ON k.id = a.kund_id "
                                        "WHERE a.idnr = ?", ut["kund"]["idnr"])
            ut["anstalld_handelse"] = rader(con, "SELECT h.typ, h.text FROM anstalld_handelse h JOIN anstalld a "
                                                 "ON a.id = h.anstalld_id WHERE a.idnr = ?", ut["kund"]["idnr"])
            ut["avvikelse"] = rader(con, "SELECT * FROM avvikelse WHERE idnr = ?", ut["kund"]["idnr"])
        _logg(con, anv, "Kund", "Hämtade registerutdrag", kund_id)
    return json.dumps(ut, ensure_ascii=False, indent=2)


# --- Försäkringar -------------------------------------------------------------
def forsakringar(anv, kund_id=None, avslutade=False) -> list[dict]:
    villkor, arg = _filter(anv)
    with las() as con:
        if kund_id:
            _kund(con, anv, kund_id)
            villkor, arg = "k.id = ?", [kund_id]
        else:
            villkor += " AND k.arkiverad = 0"
        ut = rader(con, f"""
            SELECT f.id, f.kund_id, k.namn kund, k.typ kundtyp, b.namn bolag, f.bolag_id, f.nummer, f.gren,
              f.objekt, f.avslutad, f.detaljer, p.fran, p.till, p.premie, p.provision_bps, p.per_ar,
              p.kapital, p.kapital_bps
            FROM forsakring f JOIN kund k ON k.id = f.kund_id JOIN bolag b ON b.id = f.bolag_id
            JOIN period p ON p.id = (SELECT id FROM period WHERE forsakring_id = f.id ORDER BY fran DESC LIMIT 1)
            WHERE {villkor} {'' if avslutade else 'AND f.avslutad IS NULL'}
            ORDER BY k.namn COLLATE NOCASE, f.gren""", *arg)
    for f in ut:
        f["detaljer"] = json.loads(f["detaljer"])
    return ut


def _forsakring(con, anv, fid) -> dict:
    f = rad(con, "SELECT * FROM forsakring WHERE id = ?", fid)
    if not f:
        raise Fel("Försäkringen finns inte.")
    _kund(con, anv, f["kund_id"])
    return f


def _period(con, fid, fran, till, premie, provision_bps, per_ar, kapital=0, kapital_bps=0, ankare=None):
    if till and till <= fran:
        raise Fel("Förfallodagen måste ligga efter startdagen.")
    infoga(con, "period", forsakring_id=fid, fran=fran, till=till, premie=premie, provision_bps=provision_bps,
           per_ar=per_ar, kapital=kapital, kapital_bps=kapital_bps, ankare=ankare)


def _ny_forsakring(con, anv, kund_id, bolag_id, nummer, gren, fran, till, premie, provision_bps, per_ar=1,
                   objekt="", kapital=0, kapital_bps=0, detaljer=None) -> int:
    _kund(con, anv, kund_id)
    n = regler.norm_nummer(nummer)
    if not n:
        raise Fel("Försäkringsnummer måste fyllas i.")
    if rad(con, "SELECT 1 x FROM forsakring WHERE bolag_id = ? AND nummer_norm = ?", bolag_id, n):
        raise Fel(f"Försäkring {nummer} finns redan registrerad hos bolaget.")
    fid = infoga(con, "forsakring", kund_id=kund_id, bolag_id=bolag_id, nummer=str(nummer).strip(), nummer_norm=n,
                 gren=gren, objekt=objekt, detaljer=json.dumps(detaljer or {}, ensure_ascii=False))
    _period(con, fid, fran, till, premie, provision_bps, per_ar, kapital, kapital_bps)
    _logg(con, anv, "Försäkring", f"Registrerade {gren} {nummer}", kund_id)
    return fid


def ny_forsakring(anv, **v) -> int:
    with tx() as con:
        return _ny_forsakring(con, anv, **v)


def fornya(anv, fid, fran, till, premie, provision_bps, per_ar, kapital=0, kapital_bps=0) -> None:
    """Ny period. Tidigare villkor ligger kvar, så att gammal provision kan kontrolleras."""
    with tx() as con:
        f = _forsakring(con, anv, fid)
        if f["avslutad"]:
            raise Fel("Försäkringen är avslutad.")
        g = rad(con, "SELECT * FROM period WHERE forsakring_id = ? ORDER BY fran DESC LIMIT 1", fid)
        if fran <= g["fran"]:
            raise Fel("Den nya perioden måste börja efter den nuvarande.")
        if g["till"] is None or g["till"] > fran:
            con.execute("UPDATE period SET till = ? WHERE id = ?", (fran, g["id"]))
        _period(con, fid, fran, till, premie, provision_bps, per_ar, kapital, kapital_bps)
        _logg(con, anv, "Försäkring", f"Förnyade {f['nummer']} från {fran}: "
              f"{regler.kr(g['premie'])} till {regler.kr(premie)}", f["kund_id"])


def avsluta(anv, fid, dag, orsak) -> None:
    with tx() as con:
        f = _forsakring(con, anv, fid)
        con.execute("UPDATE forsakring SET avslutad = ? WHERE id = ?", (dag, fid))
        _logg(con, anv, "Försäkring", f"Avslutade {f['nummer']} per {dag}. {_text(orsak, 'Orsak')}", f["kund_id"])


def fornyelser(anv, dagar=90) -> list[dict]:
    grans = om_dagar(dagar)
    return sorted((f for f in forsakringar(anv) if f["till"] and f["till"] <= grans), key=lambda f: f["till"])


# --- Rådgivning -----------------------------------------------------------------
def radgivningar(anv, kund_id=None) -> list[dict]:
    villkor, arg = _filter(anv)
    with las() as con:
        if kund_id:
            villkor, arg = villkor + " AND k.id = ?", arg + [kund_id]
        return rader(con, f"""SELECT r.id, r.kund_id, k.namn kund, a.namn formedlare, r.status, r.skapad, r.last_tid,
            r.utlamnad, r.ersatter_id, r.lopnr FROM radgivning r JOIN kund k ON k.id = r.kund_id
            JOIN anvandare a ON a.id = r.formedlare_id WHERE {villkor} ORDER BY r.id DESC""", *arg)


def _radgivning(con, anv, rid) -> dict:
    r = rad(con, "SELECT * FROM radgivning WHERE id = ?", rid)
    if not r:
        raise Fel("Rådgivningen finns inte.")
    _kund(con, anv, r["kund_id"])
    r["data"] = json.loads(r["data"])
    return r


def radgivning(anv, rid) -> dict:
    with las() as con:
        return _radgivning(con, anv, rid)


def ny_radgivning(anv, kund_id, ersatter_id=None) -> int:
    with tx() as con:
        k = _kund(con, anv, kund_id)
        data = json.loads(json.dumps(regler.TOM_RADGIVNING))
        if ersatter_id:
            g = _radgivning(con, anv, ersatter_id)
            if g["kund_id"] != kund_id or g["status"] != "last":
                raise Fel("Bara en låst rådgivning för samma kund kan ersättas.")
            data |= g["data"]
        else:
            p = k["profil"]
            data["motesdag"] = idag()
            data["deltagare"] = k["foretradare"] or k["namn"]
            if k["typ"] == "privat":
                ek = [("Årsinkomst", "inkomst"), ("Sparande", "sparande"), ("Skulder", "skulder")]
                data["ekonomi"] = "\n".join(f"{t}: {regler.kr(p[n] * 100)}" for t, n in ek if p.get(n))
                if "barn" in p:
                    data["familj"] = f"{p.get('civilstand') or 'Civilstånd ej angivet'}, {p['barn']} barn."
            else:
                data["ekonomi"] = "\n".join(
                    f"{t}: {v}" for t, v in [("Omsättning", regler.kr(p["omsattning"] * 100) if p.get("omsattning")
                                              else ""), ("Anställda", p.get("anstallda"))] if v)
        i = infoga(con, "radgivning", kund_id=kund_id, formedlare_id=anv["id"], skapad=nu(),
                   data=json.dumps(data, ensure_ascii=False), ersatter_id=ersatter_id)
        _logg(con, anv, "Rådgivning", f"Påbörjade rådgivning {i}"
              + (f" som ersätter {ersatter_id}" if ersatter_id else ""), kund_id)
        return i


def spara_radgivning(anv, rid, data: dict, version: int) -> int:
    with tx() as con:
        r = _radgivning(con, anv, rid)
        if r["status"] == "last":
            raise Fel("Rådgivningen är låst. Skapa en ny version i stället.")
        if r["version"] != version:
            raise Fel("Någon annan har ändrat utkastet. Öppna det på nytt.")
        con.execute("UPDATE radgivning SET data = ?, version = version + 1 WHERE id = ?",
                    (json.dumps(data, ensure_ascii=False), rid))
        return version + 1


def _kedjehash(foregaende: str, ogonblick: str) -> str:
    return hashlib.sha256((foregaende + "\n" + ogonblick).encode()).hexdigest()


def las_radgivning(anv, rid) -> None:
    with tx() as con:
        r = _radgivning(con, anv, rid)
        if r["status"] == "last":
            raise Fel("Rådgivningen är redan låst.")
        k = _kund(con, anv, r["kund_id"])
        kvar = regler.brister(r["data"], k["typ"])
        if kvar:
            raise Fel("Dokumentationen är inte komplett: " + " ".join(kvar))
        sist = rad(con, "SELECT lopnr, hash FROM radgivning WHERE status = 'last' ORDER BY lopnr DESC LIMIT 1")
        fg, nr, tid = (sist["hash"], sist["lopnr"] + 1, nu()) if sist else ("", 1, nu())
        formedlare = rad(con, "SELECT namn FROM anvandare WHERE id = ?", r["formedlare_id"])["namn"]
        b = rad(con, "SELECT namn, orgnr, adress, epost, telefon, klagomal, demo FROM byra")
        # Ögonblicksbilden gör att dokumentet aldrig påverkas av senare ändringar i registret.
        bild = json.dumps({
            "id": rid, "lopnr": nr, "last": tid, "ersatter": r["ersatter_id"], "byra": b, "formedlare": formedlare,
            "last_av": anv["namn"], "kund": {n: k[n] for n in ("typ", "namn", "idnr", "foretradare", "adress")},
            "data": r["data"]}, ensure_ascii=False, sort_keys=True)
        con.execute("UPDATE radgivning SET status='last', lopnr=?, last_tid=?, ogonblick=?, foregaende=?, hash=? "
                    "WHERE id=?", (nr, tid, bild, fg, _kedjehash(fg, bild), rid))
        _logg(con, anv, "Rådgivning", f"Låste rådgivning {rid}", r["kund_id"])


def slang_utkast(anv, rid) -> None:
    with tx() as con:
        r = _radgivning(con, anv, rid)
        if r["status"] == "last":
            raise Fel("En låst rådgivning kan inte tas bort.")
        con.execute("DELETE FROM radgivning WHERE id = ?", (rid,))
        _logg(con, anv, "Rådgivning", f"Tog bort utkast {rid}", r["kund_id"])


def registrera_utlamnad(anv, rid, dag) -> None:
    with tx() as con:
        r = _radgivning(con, anv, rid)
        if r["status"] != "last":
            raise Fel("Lås rådgivningen innan den lämnas ut.")
        con.execute("UPDATE radgivning SET utlamnad = ? WHERE id = ?", (dag, rid))
        _logg(con, anv, "Rådgivning", f"Dokumentation {rid} utlämnad till kunden {dag}", r["kund_id"])


def kontrollera_kedja(anv) -> tuple[int, list[int]]:
    """Räknar om kedjan. Ger antal låsta dokument och de som inte stämmer."""
    _admin(anv)
    fel, fg = [], ""
    with las() as con:
        alla = rader(con, "SELECT * FROM radgivning WHERE status = 'last' ORDER BY lopnr")
    for i, r in enumerate(alla, 1):
        bild = json.loads(r["ogonblick"])
        if (r["lopnr"] != i or r["foregaende"] != fg or r["hash"] != _kedjehash(fg, r["ogonblick"])
                or bild["data"] != json.loads(r["data"])):
            fel.append(r["id"])
        fg = r["hash"]
    return len(alla), fel


# --- Upphandling och offerter ------------------------------------------------------
def upphandlingar(anv) -> list[dict]:
    villkor, arg = _filter(anv)
    with las() as con:
        ut = rader(con, f"""SELECT u.*, k.namn kund, (SELECT COUNT(*) FROM offert o WHERE o.upphandling_id = u.id) antal
            FROM upphandling u JOIN kund k ON k.id = u.kund_id WHERE {villkor} ORDER BY u.avgjord IS NOT NULL, u.id DESC""",
                   *arg)
    for u in ut:
        u["moment"] = json.loads(u["moment"])
    return ut


def ny_upphandling(anv, kund_id, gren, behov, moment: list[str]) -> int:
    moment = list(dict.fromkeys(m.strip() for m in moment if m.strip()))
    if not moment:
        raise Fel("Ange minst ett moment att jämföra.")
    with tx() as con:
        _kund(con, anv, kund_id)
        i = infoga(con, "upphandling", kund_id=kund_id, gren=gren, behov=behov, skapad=idag(),
                   moment=json.dumps(moment, ensure_ascii=False))
        _logg(con, anv, "Upphandling", f"Startade upphandling av {gren}", kund_id)
        return i


def _upphandling(con, anv, uid) -> dict:
    u = rad(con, "SELECT * FROM upphandling WHERE id = ?", uid)
    if not u:
        raise Fel("Upphandlingen finns inte.")
    _kund(con, anv, u["kund_id"])
    return u


def offerter(anv, uid) -> list[dict]:
    with las() as con:
        _upphandling(con, anv, uid)
        ut = rader(con, "SELECT o.*, b.namn bolag FROM offert o JOIN bolag b ON b.id = o.bolag_id "
                        "WHERE upphandling_id = ? ORDER BY premie", uid)
    for o in ut:
        o["uppfyller"] = json.loads(o["uppfyller"])
        o["provision"] = round(o["premie"] * o["provision_bps"] / 10000)
    return ut


def ny_offert(anv, uid, bolag_id, premie, sjalvrisk, provision_bps, uppfyller, undantag="", giltig_till=None) -> int:
    with tx() as con:
        u = _upphandling(con, anv, uid)
        if u["avgjord"]:
            raise Fel("Upphandlingen är avgjord.")
        return infoga(con, "offert", upphandling_id=uid, bolag_id=bolag_id, premie=premie, sjalvrisk=sjalvrisk,
                      provision_bps=provision_bps, uppfyller=json.dumps(uppfyller, ensure_ascii=False),
                      undantag=undantag, giltig_till=giltig_till)


def intressekonflikt(vald: dict, alla: list[dict]) -> str | None:
    """Säger till när valet ger byrån mer provision än ett minst lika bra och billigare alternativ."""
    for o in sorted(alla, key=lambda o: o["premie"]):
        if (o["id"] != vald["id"] and o["premie"] < vald["premie"] and o["provision"] < vald["provision"]
                and set(vald["uppfyller"]) <= set(o["uppfyller"]) and o["sjalvrisk"] <= vald["sjalvrisk"]):
            return (f"{o['bolag']} är billigare, uppfyller samma moment och har inte högre självrisk, men ger byrån "
                    f"lägre provision. Motivera varför valet ändå är bäst för kunden.")
    return None


def valj_offert(anv, uid, offert_id, motivering) -> None:
    motivering = _text(motivering, "Motivering")
    alla = offerter(anv, uid)
    vald = next((o for o in alla if o["id"] == offert_id), None)
    if not vald:
        raise Fel("Offerten hör inte till upphandlingen.")
    if vald["giltig_till"] and vald["giltig_till"] < idag():
        raise Fel("Offertens giltighetstid har gått ut.")
    if intressekonflikt(vald, alla) and len(motivering) < 40:
        raise Fel("Möjlig intressekonflikt: skriv en utförligare motivering.")
    with tx() as con:
        u = _upphandling(con, anv, uid)
        if u["avgjord"]:
            raise Fel("Upphandlingen är redan avgjord.")
        con.execute("UPDATE upphandling SET vald_offert_id=?, motivering=?, avgjord=? WHERE id=?",
                    (offert_id, motivering, idag(), uid))
        _logg(con, anv, "Upphandling", f"Valde {vald['bolag']} för {u['gren']}: {motivering}", u["kund_id"])


# --- Provision ------------------------------------------------------------------
def las_csv(innehall: bytes) -> list[dict]:
    """Läser CSV från svenska system: UTF-8 eller Windows-1252, semikolon, komma eller tabb."""
    try:
        text = innehall.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = innehall.decode("cp1252", errors="replace")
    forsta = text.split("\n", 1)[0]
    avgr = max(";\t,", key=forsta.count)
    ut = [{(k or "").strip(): (v or "").strip() if isinstance(v, str) else "" for k, v in r.items()}
          for r in csv.DictReader(io.StringIO(text), delimiter=avgr)]
    ut = [r for r in ut if any(r.values())]
    if not ut or len(ut[0]) < 2:
        raise Fel("Filen saknar rader, eller så gick kolumnerna inte att läsa.")
    return ut


def importera_provision(anv, bolag_id, manad, filnamn, innehall: bytes, kol_nummer, kol_belopp) -> int:
    _admin(anv)
    poster, fel = [], []
    for nr, r in enumerate(las_csv(innehall), 2):
        try:
            if not regler.norm_nummer(r[kol_nummer]):
                raise Fel("Försäkringsnummer saknas (summarader ska tas bort).")
            poster.append((r[kol_nummer], regler.norm_nummer(r[kol_nummer]), regler.till_ore(r[kol_belopp])))
        except Fel as e:
            fel.append(f"Rad {nr}: {e}")
    if fel:
        raise Fel("Inget lästes in. " + " ".join(fel[:5]) + (f" Och {len(fel) - 5} fel till." if len(fel) > 5 else ""))
    h = hashlib.sha256(innehall).hexdigest()
    with tx() as con:
        if rad(con, "SELECT 1 x FROM avrakning WHERE bolag_id=? AND manad=? AND filhash=?", bolag_id, manad, h):
            raise Fel("Filen är redan inläst för den här månaden.")
        i = infoga(con, "avrakning", bolag_id=bolag_id, manad=manad, filnamn=filnamn, filhash=h, tid=nu())
        con.executemany("INSERT INTO provisionsrad (avrakning_id, nummer, nummer_norm, belopp) VALUES (?,?,?,?)",
                        [(i, *p) for p in poster])
        _logg(con, anv, "Provision", f"Läste in {filnamn} med {len(poster)} rader för {manad}")
    return len(poster)


def importera_provisionsfil(anv, filnamn, innehall: bytes, bolag_id=None, manad=None) -> tuple[int, int]:
    """Läser S4I:s provisionsfil. Rader som redan är inlästa hoppas över. Ger (nya, överhoppade)."""
    _admin(anv)
    fil = provisionsfil.las(innehall)
    manad = fil["manad"] or manad
    if not manad:
        raise Fel("Filen saknar betalningsdatum. Välj utbetalningsmånad.")
    with tx() as con:
        b = rad(con, "SELECT orgnr FROM byra")
        if fil["mottagare"] != b["orgnr"]:
            raise Fel(f"Filen är ställd till {fil['mottagare'] or 'okänd mottagare'}, inte till er byrå.")
        kand = rad(con, "SELECT id FROM bolag WHERE orgnr = ?", fil["givare"])
        if not kand:
            if not bolag_id:
                raise Fel(f"Bolaget {fil['givare']} är okänt. Välj vilket bolag filen kommer från.")
            if rad(con, "SELECT orgnr FROM bolag WHERE id = ?", bolag_id)["orgnr"]:
                raise Fel("Det valda bolaget har ett annat organisationsnummer än filen.")
            _satt_orgnr(con, bolag_id, fil["givare"])
        bid = kand["id"] if kand else bolag_id
        nya = [r for r in fil["rader"]
               if not rad(con, "SELECT 1 x FROM provisionsrad WHERE extern_id = ?", f"{bid}:{r['id']}")]
        if nya:
            i = infoga(con, "avrakning", bolag_id=bid, manad=manad, filnamn=filnamn, tid=nu(),
                       filhash=hashlib.sha256(innehall).hexdigest())
            for r in nya:
                infoga(con, "provisionsrad", avrakning_id=i, nummer=r["nummer"], belopp=r["belopp"],
                       nummer_norm=regler.norm_nummer(r["nummer"]), extern_id=f"{bid}:{r['id']}")
            _logg(con, anv, "Provision", f"Läste in {filnamn} med {len(nya)} rader för {manad}")
    return len(nya), len(fil["rader"]) - len(nya)


def avrakningar(anv) -> list[dict]:
    _admin(anv)
    with las() as con:
        return rader(con, """SELECT v.id, b.namn bolag, v.manad, v.filnamn, v.tid, COUNT(p.id) antal,
            SUM(p.belopp) summa FROM avrakning v JOIN bolag b ON b.id = v.bolag_id
            LEFT JOIN provisionsrad p ON p.avrakning_id = v.id GROUP BY v.id ORDER BY v.manad DESC, v.id DESC""")


def angra_avrakning(anv, aid) -> None:
    _admin(anv)
    with tx() as con:
        con.execute("DELETE FROM avrakning WHERE id = ?", (aid,))
        _logg(con, anv, "Provision", f"Ångrade inläsning {aid}")


def stam_av(anv, fran: str, till: str) -> dict:
    """Jämför utbetald provision med vad villkoren säger, summerat per försäkring.

    Bara månader där bolagets fil är inläst räknas. Övriga listas i 'saknade_filer'.
    """
    villkor, arg = _filter(anv)
    man = regler.manader(fran, till)
    with las() as con:
        fors = rader(con, f"""SELECT f.id, f.kund_id, k.namn kund, b.namn bolag, f.bolag_id, f.nummer, f.nummer_norm,
            f.avslutad FROM forsakring f JOIN kund k ON k.id = f.kund_id JOIN bolag b ON b.id = f.bolag_id
            WHERE {villkor}""", *arg)
        perioder: dict[int, list] = {}
        for p in rader(con, "SELECT * FROM period"):
            perioder.setdefault(p["forsakring_id"], []).append(p)
        inlasta = {(r["bolag_id"], r["manad"]) for r in rader(con, "SELECT bolag_id, manad FROM avrakning")}
        utbetalt = {(r["bolag_id"], r["nummer_norm"]): r for r in rader(con, """
            SELECT v.bolag_id, b.namn bolag, p.nummer_norm, MIN(p.nummer) nummer, SUM(p.belopp) summa
            FROM provisionsrad p JOIN avrakning v ON v.id = p.avrakning_id JOIN bolag b ON b.id = v.bolag_id
            WHERE v.manad BETWEEN ? AND ? GROUP BY v.bolag_id, p.nummer_norm""", fran, till)}
        kanda = {(r["bolag_id"], r["nummer_norm"]) for r in rader(con, "SELECT bolag_id, nummer_norm FROM forsakring")}
    ut, saknade = [], set()
    for f in fors:
        vantat = 0
        for m in man:
            b = regler.forvantad_provision(perioder.get(f["id"], []), f["avslutad"], m)
            if (f["bolag_id"], m) in inlasta:
                vantat += b
            elif b:
                saknade.add((f["bolag"], m))
        rad_ = utbetalt.get((f["bolag_id"], f["nummer_norm"]))
        fick = rad_["summa"] if rad_ else 0
        if not vantat and not rad_:
            continue
        diff = fick - vantat
        # Små avvikelser är öresavrundning eller ändrat fondvärde.
        villkor_finns = any(p["provision_bps"] or p["kapital_bps"] for p in perioder.get(f["id"], []))
        if rad_ and not villkor_finns:
            status = "Villkor saknas"
        elif abs(diff) <= max(100, abs(vantat) * 5 // 100):
            status = "Stämmer"
        elif not rad_:
            status = "Saknas"
        else:
            status = "För lågt" if diff < 0 else "För högt"
        ut.append({"kund_id": f["kund_id"], "kund": f["kund"], "bolag": f["bolag"], "nummer": f["nummer"],
                   "vantat": vantat, "utbetalt": fick, "diff": diff, "status": status})
    if anv["roll"] == "admin":
        for nyckel, r in utbetalt.items():
            if nyckel not in kanda:
                ut.append({"kund_id": None, "kund": "", "bolag": r["bolag"], "nummer": r["nummer"], "vantat": 0,
                           "utbetalt": r["summa"], "diff": r["summa"], "status": "Okänd försäkring"})
    ordning = ["Saknas", "För lågt", "Okänd försäkring", "Villkor saknas", "För högt", "Stämmer"]
    ut.sort(key=lambda r: (ordning.index(r["status"]), r["diff"]))
    return {"rader": ut, "saknade_filer": sorted(saknade)}


# --- Fullmakter, skador, klagomål, utbildning, uppgifter, dokument -------------------
def _lista(anv, tabell, kund_id=None, ordning="t.id DESC") -> list[dict]:
    villkor, arg = _filter(anv)
    if kund_id:
        villkor, arg = villkor + " AND k.id = ?", arg + [kund_id]
    with las() as con:
        return rader(con, f"SELECT t.*, k.namn kund FROM {tabell} t JOIN kund k ON k.id = t.kund_id "
                          f"WHERE {villkor} ORDER BY {ordning}", *arg)


def fullmakter(anv, kund_id=None):
    return _lista(anv, "fullmakt", kund_id, "t.till DESC")


def ny_fullmakt(anv, kund_id, omfattning, fran, till) -> int:
    if till <= fran:
        raise Fel("Slutdagen måste ligga efter startdagen.")
    with tx() as con:
        _kund(con, anv, kund_id)
        i = infoga(con, "fullmakt", kund_id=kund_id, omfattning=_text(omfattning, "Omfattning"), fran=fran, till=till)
        _logg(con, anv, "Fullmakt", f"Registrerade fullmakt till {till}", kund_id)
        return i


def aterkalla_fullmakt(anv, fid) -> None:
    with tx() as con:
        f = rad(con, "SELECT * FROM fullmakt WHERE id = ?", fid)
        _kund(con, anv, f["kund_id"] if f else None)
        con.execute("UPDATE fullmakt SET aterkallad = ? WHERE id = ?", (idag(), fid))
        _logg(con, anv, "Fullmakt", "Fullmakten återkallad", f["kund_id"])


def giltig_fullmakt(anv, kund_id) -> dict | None:
    d = idag()
    return next((f for f in fullmakter(anv, kund_id) if not f["aterkallad"] and f["fran"] <= d <= f["till"]), None)


def skador(anv, kund_id=None) -> list[dict]:
    villkor, arg = _filter(anv)
    if kund_id:
        villkor, arg = villkor + " AND k.id = ?", arg + [kund_id]
    with las() as con:
        return rader(con, f"""SELECT s.*, f.nummer, f.gren, b.namn bolag, k.namn kund, k.id kund_id FROM skada s
            JOIN forsakring f ON f.id = s.forsakring_id JOIN bolag b ON b.id = f.bolag_id
            JOIN kund k ON k.id = f.kund_id WHERE {villkor} ORDER BY s.status <> 'Öppen', s.intraffad DESC""", *arg)


def ny_skada(anv, forsakring_id, intraffad, beskrivning, bolagets_ref="", reserv=0) -> int:
    with tx() as con:
        f = _forsakring(con, anv, forsakring_id)
        i = infoga(con, "skada", forsakring_id=forsakring_id, intraffad=intraffad,
                   beskrivning=_text(beskrivning, "Beskrivning"), bolagets_ref=bolagets_ref, reserv=reserv)
        _logg(con, anv, "Skada", f"Registrerade skada på {f['nummer']}", f["kund_id"])
        return i


def spara_skada(anv, sid, status, utbetalt) -> None:
    with tx() as con:
        s = rad(con, "SELECT * FROM skada WHERE id = ?", sid)
        if not s:
            raise Fel("Skadan finns inte.")
        f = _forsakring(con, anv, s["forsakring_id"])
        con.execute("UPDATE skada SET status=?, utbetalt=? WHERE id=?", (status, utbetalt, sid))
        _logg(con, anv, "Skada", f"Skada {sid}: {status}, utbetalt {regler.kr(utbetalt)}", f["kund_id"])


def klagomal(anv, kund_id=None):
    ut = _lista(anv, "klagomal", kund_id, "t.besvarat IS NOT NULL, t.inkom")
    for k in ut:
        k["frist"] = k["nytt_svarsdatum"] or regler.klagomal_frist(k["inkom"])
    return ut


def nytt_klagomal(anv, kund_id, inkom, beskrivning) -> int:
    with tx() as con:
        _kund(con, anv, kund_id)
        i = infoga(con, "klagomal", kund_id=kund_id, inkom=inkom, beskrivning=_text(beskrivning, "Beskrivning"))
        _logg(con, anv, "Klagomål", "Registrerade klagomål", kund_id)
        return i


def _klagomal(con, anv, kid):
    k = rad(con, "SELECT * FROM klagomal WHERE id = ?", kid)
    _kund(con, anv, k["kund_id"] if k else None)
    if k["besvarat"]:
        raise Fel("Klagomålet är redan besvarat.")
    return k


def skjut_upp_klagomal(anv, kid, nytt_datum, orsak) -> None:
    with tx() as con:
        k = _klagomal(con, anv, kid)
        if nytt_datum <= idag():
            raise Fel("Det nya svarsdatumet måste ligga framåt i tiden.")
        con.execute("UPDATE klagomal SET forsenat_meddelat=?, nytt_svarsdatum=? WHERE id=?", (idag(), nytt_datum, kid))
        _logg(con, anv, "Klagomål", f"Meddelade kunden att svar lämnas {nytt_datum}. {_text(orsak, 'Orsak')}",
              k["kund_id"])


def besvara_klagomal(anv, kid, svar) -> None:
    with tx() as con:
        k = _klagomal(con, anv, kid)
        con.execute("UPDATE klagomal SET besvarat=?, svar=? WHERE id=?", (idag(), _text(svar, "Svar"), kid))
        _logg(con, anv, "Klagomål", "Besvarade klagomålet", k["kund_id"])


def utbildning(anv, ar: int) -> list[dict]:
    """Summerade minuter per aktiv person. En förmedlare ser bara sig själv."""
    with las() as con:
        return rader(con, """SELECT a.id, a.namn, COALESCE(SUM(u.minuter), 0) minuter FROM anvandare a
            LEFT JOIN utbildning u ON u.anvandare_id = a.id AND u.dag LIKE ? WHERE a.aktiv = 1 AND (? OR a.id = ?)
            GROUP BY a.id ORDER BY a.namn""", f"{ar}-%", int(anv["roll"] == "admin"), anv["id"])


def utbildningspass(anv, ar: int) -> list[dict]:
    with las() as con:
        return rader(con, """SELECT u.*, a.namn FROM utbildning u JOIN anvandare a ON a.id = u.anvandare_id
            WHERE u.dag LIKE ? AND (? OR a.id = ?) ORDER BY u.dag DESC""", f"{ar}-%",
                     int(anv["roll"] == "admin"), anv["id"])


def ny_utbildning(anv, anv_id, dag, amne, minuter) -> None:
    if anv_id != anv["id"]:
        _admin(anv)
    with tx() as con:
        infoga(con, "utbildning", anvandare_id=anv_id, dag=dag, amne=_text(amne, "Ämne"), minuter=minuter)
        _logg(con, anv, "Utbildning", f"Registrerade {minuter} minuter: {amne}")


def ny_uppgift(anv, text, senast, kund_id=None) -> int:
    with tx() as con:
        if kund_id:
            _kund(con, anv, kund_id)
        return infoga(con, "uppgift", kund_id=kund_id, ansvarig_id=anv["id"], text=_text(text, "Uppgift"), senast=senast)


def klar_uppgift(anv, uid) -> None:
    with tx() as con:
        u = rad(con, "SELECT * FROM uppgift WHERE id = ? AND ansvarig_id = ?", uid, anv["id"])
        if not u:
            raise Fel("Uppgiften finns inte.")
        con.execute("UPDATE uppgift SET klar = ? WHERE id = ?", (idag(), uid))
        if u["kund_id"]:
            _logg(con, anv, "Uppgift", f"Klar: {u['text']}", u["kund_id"])


def dokument(anv, kund_id) -> list[dict]:
    with las() as con:
        _kund(con, anv, kund_id)
        return rader(con, "SELECT id, namn, kategori, tid FROM dokument WHERE kund_id = ? ORDER BY id DESC", kund_id)


def nytt_dokument(anv, kund_id, namn, kategori, innehall: bytes) -> int:
    if len(innehall) > 10_000_000:
        raise Fel("Filen får vara högst 10 MB.")
    with tx() as con:
        _kund(con, anv, kund_id)
        i = infoga(con, "dokument", kund_id=kund_id, namn=namn, kategori=kategori, innehall=innehall, tid=nu())
        _logg(con, anv, "Dokument", f"Lade till {namn}", kund_id)
        return i


def dokument_innehall(anv, did) -> bytes:
    with las() as con:
        d = rad(con, "SELECT * FROM dokument WHERE id = ?", did)
        _kund(con, anv, d["kund_id"] if d else None)
        return d["innehall"]


# --- Import av bestånd ----------------------------------------------------------------
BESTAND = ["kundtyp", "namn", "idnr", "epost", "telefon", "bolag", "nummer", "gren", "fran", "till", "premie",
           "provision_procent", "per_ar"]


def importera_bestand(anv, innehall: bytes, skarpt=False) -> dict:
    """Provkör (skarpt=False) eller läs in. Ett enda fel stoppar hela inläsningen."""
    _admin(anv)
    poster = las_csv(innehall)
    saknas = [k for k in BESTAND if k not in poster[0]]
    if saknas:
        raise Fel("Kolumner saknas: " + ", ".join(saknas))
    ut = {"kunder": 0, "forsakringar": 0, "fel": []}

    class Provkorning(Exception):
        pass

    try:
        with tx() as con:
            for nr, r in enumerate(poster, 2):
                try:
                    typ = {"p": "privat", "f": "foretag"}.get(r["kundtyp"][:1].lower())
                    if not typ:
                        raise Fel("kundtyp ska vara privat eller företag.")
                    idnr = regler.personnummer(r["idnr"]) if typ == "privat" else regler.orgnummer(r["idnr"])
                    k = rad(con, "SELECT id FROM kund WHERE idnr = ?", idnr)
                    kid = k["id"] if k else _ny_kund(con, anv, typ, r["namn"], idnr, epost=r["epost"],
                                                     telefon=r["telefon"])
                    ut["kunder"] += not k
                    if not r["nummer"]:
                        continue
                    if r["gren"] not in regler.ALLA_GRENAR:
                        raise Fel(f"Okänd gren ”{r['gren']}”.")
                    per_ar = r["per_ar"] or "1"
                    bps = regler.till_ore(r["provision_procent"] or "0")
                    premie = regler.till_ore(r["premie"])
                    if per_ar not in ("1", "2", "4", "12") or not 0 <= bps <= 10000 or premie < 0:
                        raise Fel("Kontrollera premie, provision och betalningar per år (1, 2, 4 eller 12).")
                    _ny_forsakring(con, anv, kid, _bolag_id(con, r["bolag"]), r["nummer"], r["gren"],
                                   regler.datum(r["fran"]), regler.datum(r["till"]) if r["till"] else None,
                                   premie, bps, int(per_ar))
                    ut["forsakringar"] += 1
                except Fel as e:
                    ut["fel"].append(f"Rad {nr}: {e}")
            if ut["fel"] or not skarpt:
                raise Provkorning
            _logg(con, anv, "Import", f"Läste in {ut['kunder']} kunder och {ut['forsakringar']} försäkringar")
    except Provkorning:
        pass
    return ut


# --- MIS Life och SSEK ------------------------------------------------------------------
def _mis_villkor(con, fid, p, premie, kapital, dag) -> None:
    """Nya belopp gäller från informationsdagen. Provisionssatser och betalningsmånader behålls."""
    nytt = dict(premie=premie, provision_bps=p["provision_bps"], per_ar=p["per_ar"], kapital=kapital,
                kapital_bps=p["kapital_bps"])
    if dag <= p["fran"] or dag[:7] == p["fran"][:7]:
        con.execute("UPDATE period SET premie = ?, kapital = ? WHERE id = ?", (premie, kapital, p["id"]))
        return
    till = p["till"]
    if till and till <= dag:  # förfallen: fortsätt från förfallodagen
        dag, till = till, None
    con.execute("UPDATE period SET till = ? WHERE id = ?", (dag, p["id"]))
    _period(con, fid, dag, till, ankare=p["ankare"] or p["fran"], **nytt)


def las_in_mis(anv, xml: bytes, skapa_kunder=False, skarpt=False, bara: set[str] | None = None) -> dict:
    """Granskar (skarpt=False) eller läser in ett bestånd. 'bara' begränsar till de kunder man frågat om."""
    fil = mislife.las_bestand(xml)
    ut = []

    class Provkorning(Exception):
        pass

    try:
        with tx() as con:
            def klar_rad():
                if ut[-1]["status"] not in ("Ny", "Ändrad", "Oförändrad"):
                    con.execute("ROLLBACK TO rad")
                con.execute("RELEASE rad")

            for m in fil["forsakringar"]:
                # En rad som hoppas över får inte lämna kvar halva ändringar.
                if ut:
                    klar_rad()
                con.execute("SAVEPOINT rad")
                parter = [p for p in (m["tagare"], m["forsakrad"]) if p and p["idnr"]]
                givare = m["givare"] or fil["avsandare"] or {"idnr": m["avsandare"], "namn": ""}
                agare = parter[0] if parter else None
                r = {"nummer": m["nummer"] or "", "bolag": givare["namn"], "gren": m["gren"],
                     "kund": agare["namn"] if agare else "", "premie": m["arspremie"], "kapital": m["kapital"],
                     "info": "; ".join(m["varningar"])}
                ut.append(r)

                def hoppa(status, info=""):
                    r["status"], r["info"] = status, "; ".join(x for x in (info, r["info"]) if x)

                if not m["nummer"] or not agare:
                    hoppa("Hoppas över", "Försäkringsnummer eller kund saknas i filen")
                    continue
                if bara is not None and not {p["idnr"] for p in parter} & bara:
                    hoppa("Hoppas över", "Gäller någon som frågan inte omfattade")
                    continue
                b = rad(con, "SELECT id FROM bolag WHERE orgnr = ?", givare["idnr"]) if givare["idnr"] else None
                if not b and givare["namn"]:
                    b = rad(con, "SELECT id, orgnr FROM bolag WHERE namn = ?", givare["namn"])
                    if b and b["orgnr"] and givare["idnr"]:
                        hoppa("Hoppas över", "Bolaget finns med ett annat organisationsnummer")
                        continue
                    b = b or {"id": _bolag_id(con, givare["namn"])}
                    if givare["idnr"]:
                        _satt_orgnr(con, b["id"], givare["idnr"])
                if not b:
                    hoppa("Hoppas över", "Försäkringsbolaget framgår inte av filen")
                    continue
                f = rad(con, "SELECT * FROM forsakring WHERE bolag_id = ? AND nummer_norm = ?", b["id"],
                        regler.norm_nummer(m["nummer"]))
                # Arbetsgivare och försäkrad kan båda vara kunder. Välj den som redan har försäkringen, sedan
                # den som frågan gällde, sedan försäkringstagaren. Bara egna kunder kommer i fråga.
                villkor, arg = _filter(anv)
                kunder_ = [k for p in sorted(parter, key=lambda p: p["idnr"] not in (bara or ()))
                           if (k := rad(con, f"SELECT k.id, k.namn FROM kund k WHERE k.idnr = ? AND {villkor}",
                                        p["idnr"], *arg))]
                kand = next((k for k in kunder_ if f and k["id"] == f["kund_id"]), kunder_[0] if kunder_ else None)
                try:
                    if kand:
                        r["kund"] = kand["namn"]
                    elif skapa_kunder and not f:
                        kand = {"id": _ny_kund(con, anv, agare["typ"], agare["namn"], agare["idnr"])}
                    else:
                        hoppa("Okänd kund", "Finns inte i kundregistret")
                        continue
                    if f and f["kund_id"] != kand["id"]:
                        hoppa("Hoppas över", "Försäkringsnumret är registrerat på en annan kund")
                        continue
                    dag = min(m["informationsdag"] or idag(), idag())
                    detaljer = {"uppdaterad": dag, "produkt": m["beskrivning"], "pantsatt": m["pantsatt"],
                                "premiestatus": m["premiestatus"], "moment": m["moment"],
                                "forsakrad": (m["forsakrad"] or {}).get("namn", ""),
                                "tagare_idnr": (m["tagare"] or {}).get("idnr") or "",
                                "forsakrad_idnr": (m["forsakrad"] or {}).get("idnr") or "",
                                "fodd": (m["forsakrad"] or {}).get("fodd") or "", "arspremie": m["arspremie"],
                                "varningar": m["varningar"]}
                    if not f:
                        _ny_forsakring(con, anv, kand["id"], b["id"], m["nummer"], m["gren"],
                                       min(m["fran"] or dag, dag), None, m["arspremie"] or 0, 0, 12,
                                       objekt=m["beskrivning"], kapital=m["kapital"] or 0, detaljer=detaljer)
                        hoppa("Ny", "Lägg in provisionsvillkor")
                        continue
                    if f["avslutad"]:
                        hoppa("Hoppas över", "Försäkringen är avslutad här men finns kvar hos bolaget")
                        continue
                    if json.loads(f["detaljer"]).get("uppdaterad", "") > dag:
                        hoppa("Hoppas över", "Nyare uppgifter är redan inlästa")
                        continue
                    p = rad(con, "SELECT * FROM period WHERE forsakring_id = ? ORDER BY fran DESC LIMIT 1", f["id"])
                    premie = p["premie"] if m["arspremie"] is None else m["arspremie"]
                    kapital = p["kapital"] if m["kapital"] is None else m["kapital"]
                    andrat = [f"{n} {regler.kr(g)} till {regler.kr(v)}" for n, g, v in
                              [("Premie", p["premie"], premie), ("Kapital", p["kapital"], kapital)] if g != v]
                    if andrat:
                        _mis_villkor(con, f["id"], p, premie, kapital, dag)
                        _logg(con, anv, "Försäkring", f"{f['nummer']} uppdaterad via MIS Life. {', '.join(andrat)}",
                              f["kund_id"])
                    con.execute("UPDATE forsakring SET detaljer = ? WHERE id = ?",
                                (json.dumps(detaljer, ensure_ascii=False), f["id"]))
                    hoppa("Ändrad" if andrat else "Oförändrad", ", ".join(andrat))
                except Fel as e:
                    hoppa("Hoppas över", str(e))
            if ut:
                klar_rad()
            if not skarpt:
                raise Provkorning
            _logg(con, anv, "Import", f"Läste in MIS Life-fil med {len(ut)} försäkringar")
    except Provkorning:
        pass
    return {"rader": ut, "utelamnade": fil["utelamnade"]}


def anslutningar(anv) -> list[dict]:
    with las() as con:
        return rader(con, "SELECT a.*, b.namn bolag, b.orgnr FROM anslutning a JOIN bolag b ON b.id = a.bolag_id "
                          "ORDER BY b.namn")


def spara_anslutning(anv, bolag_id, orgnr, url, soap_action, mottagare, signera, cert="", nyckel="",
                     bolagets_cert="", klientcert=False, ca="") -> None:
    _admin(anv)
    demo_url = url == testbolag.FUNKTION and byra()["demo"]
    if not demo_url and not url.lower().startswith("https://"):
        raise Fel("Adressen måste börja med https.")
    if signera or klientcert:
        c, n = ssek.las_cert(cert), ssek.las_nyckel(nyckel)
        if c.public_key().public_numbers() != n.public_key().public_numbers():
            raise Fel("Den privata nyckeln hör inte till certifikatet.")
    if signera:
        # TX004: bolagets identitet är namnet i det certifikat som bolaget signerar med
        mottagare = ssek.cn(ssek.las_cert(bolagets_cert))
    if ca:
        ssek.las_cert(ca)
    with tx() as con:
        _satt_orgnr(con, bolag_id, regler.orgnummer(orgnr))
        con.execute("DELETE FROM anslutning WHERE bolag_id = ?", (bolag_id,))
        infoga(con, "anslutning", bolag_id=bolag_id, url=url, soap_action=soap_action,
               idtyp="CN" if signera else "ORGNR", mottagare=_text(mottagare or orgnr, "Bolagets identitet"),
               signera=int(signera), cert=cert, nyckel=nyckel, bolagets_cert=bolagets_cert,
               klientcert=int(klientcert), ca=ca)
        _logg(con, anv, "Anslutning", f"Sparade SSEK-anslutning för bolag {bolag_id}")


def ta_bort_anslutning(anv, bolag_id) -> None:
    _admin(anv)
    with tx() as con:
        con.execute("DELETE FROM anslutning WHERE bolag_id = ?", (bolag_id,))
        _logg(con, anv, "Anslutning", f"Tog bort SSEK-anslutning för bolag {bolag_id}")


def mis_fraga(anv, bolag_orgnr, kund_ids: list[int], txid=None) -> tuple[bytes, set[str]]:
    """Kundfråga i MIS Life. Varje kund måste ha en giltig fullmakt."""
    if not kund_ids:
        raise Fel("Välj minst en kund.")
    k = [kund(anv, i) for i in kund_ids]
    utan = [x["namn"] for x in k if not giltig_fullmakt(anv, x["id"])]
    if utan:
        raise Fel("Giltig fullmakt saknas för " + ", ".join(utan) + ".")
    nr = [x["idnr"] for x in k]
    return mislife.fraga(byra()["orgnr"], bolag_orgnr, nr, txid), set(nr)


def hamta_fran_bolag(anv, bolag_id, kund_ids: list[int]) -> tuple[bytes, set[str]]:
    """Ställer en kundfråga över SSEK. Ger svaret som MIS Life-XML och vilka kunder frågan gällde."""
    a = next((x for x in anslutningar(anv) if x["bolag_id"] == bolag_id), None)
    if not a:
        raise Fel("Bolaget har ingen SSEK-anslutning.")
    txid = str(uuid.uuid4())
    q, nr = mis_fraga(anv, a["orgnr"], kund_ids, txid)
    cert = nyckel = betrodd = None
    avsandare = byra()["orgnr"]
    if a["signera"]:
        cert, nyckel, betrodd = ssek.las_cert(a["cert"]), ssek.las_nyckel(a["nyckel"]), ssek.las_cert(a["bolagets_cert"])
        avsandare = ssek.cn(cert)
    resultat = "Avbrutet"
    try:
        xml = ssek.kuvert(xmlbas.las(q), avsandare, a["mottagare"], a["idtyp"], txid, nyckel, cert)
        if a["url"] == testbolag.FUNKTION:
            from . import demo
            svar = testbolag.svara(xml, a["orgnr"], demo.testbestand())
        else:
            kc = (a["cert"], a["nyckel"]) if a["klientcert"] else ("", "")
            svar = ssek.skicka(a["url"], a["soap_action"], xml, *kc, ca_fil=a["ca"])
        rot = ssek.oppna(svar, a["mottagare"], avsandare, txid, betrodd)
        # Vissa bolag lägger ett eget element runt MIS-dokumentet.
        mis = rot if rot.tag == f"{{{mislife.NS}}}mislife" else rot.find(f".//{{{mislife.NS}}}mislife")
        if mis is None:
            raise Fel("Svaret innehåller inget bestånd i MIS Life 2.0.")
        ut = mislife.som_xml(mis)
        n = len(mislife.las_bestand(ut)["forsakringar"])
        resultat = f"{n} {'försäkring' if n == 1 else 'försäkringar'}"
        return ut, nr
    except Fel as e:
        resultat = str(e)
        raise
    finally:
        with tx() as con:
            infoga(con, "meddelande", tid=nu(), bolag_id=bolag_id, anvandare_id=anv["id"], txid=txid,
                   antal=len(kund_ids), resultat=resultat)
            for i in kund_ids:
                _logg(con, anv, "Bolagsfråga", f"Frågade {a['bolag']} om försäkringar. {resultat}", i)


def meddelanden(anv) -> list[dict]:
    with las() as con:
        return rader(con, """SELECT m.*, b.namn bolag, a.namn vem FROM meddelande m JOIN bolag b ON b.id = m.bolag_id
            JOIN anvandare a ON a.id = m.anvandare_id WHERE (? OR m.anvandare_id = ?) ORDER BY m.id DESC LIMIT 200""",
                     int(anv["roll"] == "admin"), anv["id"])


def bestand_csv(anv, rader_: list[dict]) -> bytes:
    """Export till Excel. Text som börjar som en formel görs ofarlig."""
    def ren(v):
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in "=+-@\t\r" and v else v
    ut = io.StringIO()
    w = csv.writer(ut, delimiter=";")
    w.writerow(["Kund", "Gren", "Bolag", "Nummer", "Årspremie", "Kapital", "Från", "Till"])
    for f in rader_:
        w.writerow([ren(f["kund"]), f["gren"], ren(f["bolag"]), ren(f["nummer"]),
                    f"{f['premie'] / 100:.2f}".replace(".", ","), f"{f['kapital'] / 100:.2f}".replace(".", ","),
                    f["fran"], f["till"] or ""])
    return ut.getvalue().encode("utf-8-sig")


# --- Prognoser -------------------------------------------------------------------------
def prognosunderlag(anv, kund_id, person: str | None = None) -> dict:
    """Försäkringar till prognoserna. Ett företag har flera försäkrade, och då väljs en av dem med 'person'.

    En persons försäkringar kan ligga både på personen och på arbetsgivaren. Bara egna kunder kommer med.
    """
    k = kund(anv, kund_id)
    egna = forsakringar(anv, kund_id)
    alla = {f["id"]: f for f in [*forsakringar(anv), *egna]}.values()

    def nr(f):
        return f["detaljer"].get("forsakrad_idnr", "")

    if k["typ"] == "privat":
        personer = {k["idnr"]: k["namn"]}
        person = k["idnr"]
    else:
        personer = dict(sorted(((nr(f), f["detaljer"]["forsakrad"]) for f in egna if nr(f)), key=lambda x: x[1]))
        person = person if person in personer else next(iter(personer), None)
    valda = [f for f in alla if person and (nr(f) == person or (
        k["typ"] == "privat" and f["kund_id"] == kund_id and not nr(f)))]
    privat = kund_id if k["typ"] == "privat" else next((x["id"] for x in kunder(anv) if x["idnr"] == person), None)
    profil = kund(anv, privat)["profil"] if privat else {}
    if k["typ"] == "foretag" and person:
        with las() as con:
            a = rad(con, "SELECT lon FROM anstalld WHERE kund_id = ? AND idnr = ?", kund_id, person)
        if a and a["lon"]:
            profil = profil | {"inkomst": a["lon"] * 12 // 100}
    fodd = next((f["detaljer"]["fodd"] for f in valda if f["detaljer"].get("fodd")), None)
    return {"kund": k, "personer": personer, "person": person, "profil": profil,
            "fodd": prognos.fodd(person, fodd) if person else None, "forsakringar": valda, "egna": egna,
            "andras": [f for f in egna if k["typ"] == "privat" and nr(f) not in ("", person)]}


# --- Att göra --------------------------------------------------------------------------
def att_gora(anv) -> list[dict]:
    """Allt som kräver handling, sorterat på datum. Räknas fram från registret varje gång."""
    d, ut = idag(), []

    def lagg(typ, senast, text, kund_id=None, kund="", **mer):
        ut.append({"typ": typ, "senast": senast, "text": text, "kund_id": kund_id, "kund": kund, **mer})

    for k in klagomal(anv):
        if not k["besvarat"]:
            lagg("Klagomål", k["frist"], "Besvara klagomålet, eller meddela kunden varför svaret dröjer",
                 k["kund_id"], k["kund"])
    fors = forsakringar(anv)
    for f in fors:
        if f["till"] and f["till"] <= om_dagar(90):
            lagg("Förnyelse", f["till"], f"{f['gren']} hos {f['bolag']}, {regler.kr(f['premie'])} per år",
                 f["kund_id"], f["kund"], forsakring_id=f["id"])
    aktiva = {k["id"]: k for k in kunder(anv)}
    sist: dict[int, dict] = {}
    for f in fullmakter(anv):  # senaste slutdag först
        if not f["aterkallad"]:
            sist.setdefault(f["kund_id"], f)
    for kid, f in sist.items():
        if kid in aktiva and f["till"] <= om_dagar(60):
            lagg("Fullmakt", f["till"], "Fullmakten har gått ut" if f["till"] < d else "Fullmakten går ut",
                 kid, f["kund"])
    for r in radgivningar(anv):
        if r["status"] == "utkast":
            klar = (date.fromisoformat(r["skapad"][:10]) + timedelta(days=7)).isoformat()
            lagg("Rådgivning", klar, "Slutför och lås påbörjad dokumentation", r["kund_id"], r["kund"],
                 radgivning_id=r["id"])
        elif not r["utlamnad"]:
            lagg("Rådgivning", r["last_tid"][:10], "Lämna ut dokumentationen till kunden", r["kund_id"], r["kund"],
                 radgivning_id=r["id"])
    pagar = {x["kund_id"] for x in ut if x["typ"] == "Rådgivning"}
    for k in aktiva.values():
        if k["antal"] and k["id"] not in pagar and k["senaste_rad"]:
            nasta = (date.fromisoformat(k["senaste_rad"][:10]) + timedelta(days=regler.RADGIVNING_MAX_ALDER)).isoformat()
            if nasta <= om_dagar(30):
                lagg("Uppföljning", nasta, "Årlig genomgång av kundens skydd", k["id"], k["namn"])
    with las() as con:
        for u in rader(con, "SELECT u.*, k.namn kund FROM uppgift u LEFT JOIN kund k ON k.id = u.kund_id "
                            "WHERE u.klar IS NULL AND u.ansvarig_id = ?", anv["id"]):
            lagg("Uppgift", u["senast"], u["text"], u["kund_id"], u["kund"] or "", uppgift_id=u["id"])
    from . import avstamning
    ut += avstamning.att_gora(anv)
    return sorted(ut, key=lambda x: (x["senast"], x["typ"]))
