"""SQLite-lager: schema och transaktioner. Belopp lagras i öre, datum som ISO-text."""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS byra (
  id INTEGER PRIMARY KEY CHECK (id = 1), namn TEXT NOT NULL, orgnr TEXT NOT NULL,
  adress TEXT NOT NULL DEFAULT '', epost TEXT NOT NULL DEFAULT '', telefon TEXT NOT NULL DEFAULT '',
  klagomal TEXT NOT NULL DEFAULT '', demo INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS anvandare (
  id INTEGER PRIMARY KEY, namn TEXT NOT NULL, epost TEXT NOT NULL UNIQUE COLLATE NOCASE,
  roll TEXT NOT NULL CHECK (roll IN ('admin','formedlare')), losen TEXT NOT NULL,
  aktiv INTEGER NOT NULL DEFAULT 1, misslyckade INTEGER NOT NULL DEFAULT 0, last_till TEXT);
CREATE TABLE IF NOT EXISTS bolag (
  id INTEGER PRIMARY KEY, namn TEXT NOT NULL UNIQUE COLLATE NOCASE, orgnr TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS anslutning (
  bolag_id INTEGER PRIMARY KEY REFERENCES bolag(id), url TEXT NOT NULL, soap_action TEXT NOT NULL DEFAULT '',
  idtyp TEXT NOT NULL CHECK (idtyp IN ('CN','ORGNR')), mottagare TEXT NOT NULL, signera INTEGER NOT NULL,
  cert TEXT NOT NULL DEFAULT '', nyckel TEXT NOT NULL DEFAULT '', bolagets_cert TEXT NOT NULL DEFAULT '',
  klientcert INTEGER NOT NULL DEFAULT 0, ca TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS meddelande (
  id INTEGER PRIMARY KEY, tid TEXT NOT NULL, bolag_id INTEGER NOT NULL REFERENCES bolag(id),
  anvandare_id INTEGER NOT NULL REFERENCES anvandare(id), txid TEXT NOT NULL, antal INTEGER NOT NULL,
  resultat TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kund (
  id INTEGER PRIMARY KEY, typ TEXT NOT NULL CHECK (typ IN ('privat','foretag')),
  namn TEXT NOT NULL, idnr TEXT NOT NULL UNIQUE, epost TEXT NOT NULL DEFAULT '',
  telefon TEXT NOT NULL DEFAULT '', adress TEXT NOT NULL DEFAULT '',
  foretradare TEXT NOT NULL DEFAULT '', profil TEXT NOT NULL DEFAULT '{}',
  ansvarig_id INTEGER NOT NULL REFERENCES anvandare(id),
  arkiverad INTEGER NOT NULL DEFAULT 0, skapad TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS forsakring (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id),
  bolag_id INTEGER NOT NULL REFERENCES bolag(id), nummer TEXT NOT NULL, nummer_norm TEXT NOT NULL,
  gren TEXT NOT NULL, objekt TEXT NOT NULL DEFAULT '', avslutad TEXT,
  detaljer TEXT NOT NULL DEFAULT '{}',
  UNIQUE (bolag_id, nummer_norm));
CREATE TABLE IF NOT EXISTS period (
  id INTEGER PRIMARY KEY, forsakring_id INTEGER NOT NULL REFERENCES forsakring(id),
  fran TEXT NOT NULL, till TEXT, premie INTEGER NOT NULL CHECK (premie >= 0),
  provision_bps INTEGER NOT NULL CHECK (provision_bps BETWEEN 0 AND 10000),
  per_ar INTEGER NOT NULL CHECK (per_ar IN (1,2,4,12)),
  kapital INTEGER NOT NULL DEFAULT 0 CHECK (kapital >= 0),
  kapital_bps INTEGER NOT NULL DEFAULT 0 CHECK (kapital_bps BETWEEN 0 AND 10000),
  ankare TEXT, CHECK (till IS NULL OR till > fran), UNIQUE (forsakring_id, fran));
CREATE TABLE IF NOT EXISTS radgivning (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id),
  formedlare_id INTEGER NOT NULL REFERENCES anvandare(id),
  status TEXT NOT NULL DEFAULT 'utkast' CHECK (status IN ('utkast','last')),
  data TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, skapad TEXT NOT NULL,
  ersatter_id INTEGER REFERENCES radgivning(id),
  lopnr INTEGER UNIQUE, last_tid TEXT, ogonblick TEXT, foregaende TEXT, hash TEXT, utlamnad TEXT);
CREATE TRIGGER IF NOT EXISTS radgivning_last_andra BEFORE UPDATE ON radgivning
  WHEN OLD.status = 'last' AND (NEW.status IS NOT OLD.status OR NEW.data IS NOT OLD.data
    OR NEW.ogonblick IS NOT OLD.ogonblick OR NEW.hash IS NOT OLD.hash OR NEW.lopnr IS NOT OLD.lopnr
    OR NEW.foregaende IS NOT OLD.foregaende OR NEW.last_tid IS NOT OLD.last_tid
    OR NEW.kund_id IS NOT OLD.kund_id)
  BEGIN SELECT RAISE(ABORT, 'Låst rådgivning kan inte ändras'); END;
CREATE TRIGGER IF NOT EXISTS radgivning_last_ta_bort BEFORE DELETE ON radgivning
  WHEN OLD.status = 'last' BEGIN SELECT RAISE(ABORT, 'Låst rådgivning kan inte tas bort'); END;
CREATE TABLE IF NOT EXISTS upphandling (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), gren TEXT NOT NULL,
  behov TEXT NOT NULL DEFAULT '', moment TEXT NOT NULL DEFAULT '[]', skapad TEXT NOT NULL,
  vald_offert_id INTEGER, motivering TEXT NOT NULL DEFAULT '', avgjord TEXT);
CREATE TABLE IF NOT EXISTS offert (
  id INTEGER PRIMARY KEY, upphandling_id INTEGER NOT NULL REFERENCES upphandling(id),
  bolag_id INTEGER NOT NULL REFERENCES bolag(id), premie INTEGER NOT NULL CHECK (premie >= 0),
  sjalvrisk INTEGER NOT NULL CHECK (sjalvrisk >= 0),
  provision_bps INTEGER NOT NULL CHECK (provision_bps BETWEEN 0 AND 10000),
  uppfyller TEXT NOT NULL DEFAULT '[]', undantag TEXT NOT NULL DEFAULT '', giltig_till TEXT);
CREATE TABLE IF NOT EXISTS avrakning (
  id INTEGER PRIMARY KEY, bolag_id INTEGER NOT NULL REFERENCES bolag(id), manad TEXT NOT NULL,
  filnamn TEXT NOT NULL, filhash TEXT NOT NULL, tid TEXT NOT NULL, UNIQUE (bolag_id, manad, filhash));
CREATE TABLE IF NOT EXISTS provisionsrad (
  id INTEGER PRIMARY KEY, avrakning_id INTEGER NOT NULL REFERENCES avrakning(id) ON DELETE CASCADE,
  nummer TEXT NOT NULL, nummer_norm TEXT NOT NULL, belopp INTEGER NOT NULL,
  extern_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS fullmakt (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), omfattning TEXT NOT NULL,
  fran TEXT NOT NULL, till TEXT NOT NULL, aterkallad TEXT);
CREATE TABLE IF NOT EXISTS skada (
  id INTEGER PRIMARY KEY, forsakring_id INTEGER NOT NULL REFERENCES forsakring(id),
  intraffad TEXT NOT NULL, beskrivning TEXT NOT NULL, bolagets_ref TEXT NOT NULL DEFAULT '',
  reserv INTEGER NOT NULL DEFAULT 0, utbetalt INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'Öppen' CHECK (status IN ('Öppen','Reglerad','Avböjd')));
CREATE TABLE IF NOT EXISTS klagomal (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), inkom TEXT NOT NULL,
  beskrivning TEXT NOT NULL, forsenat_meddelat TEXT, nytt_svarsdatum TEXT, besvarat TEXT,
  svar TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS utbildning (
  id INTEGER PRIMARY KEY, anvandare_id INTEGER NOT NULL REFERENCES anvandare(id),
  dag TEXT NOT NULL, amne TEXT NOT NULL, minuter INTEGER NOT NULL CHECK (minuter > 0));
CREATE TABLE IF NOT EXISTS uppgift (
  id INTEGER PRIMARY KEY, kund_id INTEGER REFERENCES kund(id),
  ansvarig_id INTEGER NOT NULL REFERENCES anvandare(id), text TEXT NOT NULL,
  senast TEXT NOT NULL, klar TEXT);
CREATE TABLE IF NOT EXISTS dokument (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), namn TEXT NOT NULL,
  kategori TEXT NOT NULL, innehall BLOB NOT NULL, tid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS anstalld (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), idnr TEXT NOT NULL, namn TEXT NOT NULL,
  anstnr TEXT NOT NULL DEFAULT '', kategori TEXT NOT NULL DEFAULT '', fran TEXT, slut TEXT,
  lon INTEGER, premie INTEGER, grad REAL, UNIQUE (kund_id, idnr));
CREATE TABLE IF NOT EXISTS personalrapport (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), dag TEXT NOT NULL, filnamn TEXT NOT NULL,
  filhash TEXT NOT NULL, tid TEXT NOT NULL, anvandare_id INTEGER NOT NULL REFERENCES anvandare(id),
  antal INTEGER NOT NULL, fullstandig INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS anstalld_handelse (
  id INTEGER PRIMARY KEY, anstalld_id INTEGER NOT NULL REFERENCES anstalld(id),
  rapport_id INTEGER NOT NULL REFERENCES personalrapport(id), typ TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS personalinstallning (
  kund_id INTEGER PRIMARY KEY REFERENCES kund(id), kolumner TEXT NOT NULL DEFAULT '{}', regel TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS avstamning (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), vecka TEXT NOT NULL, tid TEXT NOT NULL,
  anvandare_id INTEGER NOT NULL REFERENCES anvandare(id), anstallda INTEGER NOT NULL, oppna INTEGER NOT NULL,
  losta INTEGER NOT NULL, UNIQUE (kund_id, vecka));
CREATE TABLE IF NOT EXISTS avvikelse (
  id INTEGER PRIMARY KEY, kund_id INTEGER NOT NULL REFERENCES kund(id), typ TEXT NOT NULL, idnr TEXT NOT NULL,
  namn TEXT NOT NULL, text TEXT NOT NULL, varde TEXT NOT NULL, forst TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Öppen' CHECK (status IN ('Öppen','Hos kunden','Hos bolaget','Godkänd')),
  kommentar TEXT NOT NULL DEFAULT '', lost TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS ix_avvikelse_oppen ON avvikelse(kund_id, typ, idnr) WHERE lost IS NULL;
CREATE TABLE IF NOT EXISTS rapport (
  id INTEGER PRIMARY KEY, agare_id INTEGER NOT NULL REFERENCES anvandare(id), namn TEXT NOT NULL,
  definition TEXT NOT NULL, delad INTEGER NOT NULL DEFAULT 0, andrad TEXT NOT NULL, UNIQUE (agare_id, namn));
CREATE TABLE IF NOT EXISTS logg (
  id INTEGER PRIMARY KEY, tid TEXT NOT NULL, anvandare_id INTEGER REFERENCES anvandare(id),
  kund_id INTEGER REFERENCES kund(id), typ TEXT NOT NULL, text TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS logg_andra BEFORE UPDATE ON logg
  BEGIN SELECT RAISE(ABORT, 'Loggen kan inte ändras'); END;
CREATE TRIGGER IF NOT EXISTS logg_ta_bort BEFORE DELETE ON logg
  BEGIN SELECT RAISE(ABORT, 'Loggen kan inte tas bort'); END;
CREATE INDEX IF NOT EXISTS ix_kund_ansvarig ON kund(ansvarig_id);
CREATE INDEX IF NOT EXISTS ix_fors_kund ON forsakring(kund_id);
CREATE INDEX IF NOT EXISTS ix_prov_norm ON provisionsrad(nummer_norm);
CREATE INDEX IF NOT EXISTS ix_logg_kund ON logg(kund_id);
"""

_klara: set[str] = set()


def sokvag() -> Path:
    return Path(os.environ.get("FORMEDLA_DB", "data/formedla.db"))


def _anslut() -> sqlite3.Connection:
    fil = sokvag()
    nyckel = str(fil.resolve())
    if nyckel not in _klara or not fil.exists():
        fil.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(fil, timeout=10)
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)
        con.close()
        os.chmod(fil, 0o600)
        _klara.add(nyckel)
    con = sqlite3.connect(fil, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def las():
    con = _anslut()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def tx():
    """Skrivtransaktion. Allt sparas, eller inget."""
    con = _anslut()
    try:
        con.execute("BEGIN IMMEDIATE")
        yield con
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def rader(con, sql, *arg) -> list[dict]:
    return [dict(r) for r in con.execute(sql, arg)]


def rad(con, sql, *arg) -> dict | None:
    r = con.execute(sql, arg).fetchone()
    return dict(r) if r else None


def infoga(con, tabell: str, **varden) -> int:
    kol = ", ".join(varden)
    return con.execute(
        f"INSERT INTO {tabell} ({kol}) VALUES ({', '.join('?' * len(varden))})", tuple(varden.values())
    ).lastrowid
