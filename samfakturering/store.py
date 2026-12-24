"""Databas och affärsregler: underlag -> samfaktura -> inbetalning -> redovisning.

Alla belopp är heltal i öre. Utställda fakturor ändras aldrig; de krediteras.
"""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path

from .values import format_orgnr, is_blank, make_ocr, parse_date, round_int, text, to_ore

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS insurers (
  name TEXT PRIMARY KEY COLLATE NOCASE, bankgiro TEXT NOT NULL DEFAULT '', commission_pct TEXT NOT NULL DEFAULT '0');
CREATE TABLE IF NOT EXISTS invoices (
  number INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('invoice','credit')),
  ref_number INTEGER REFERENCES invoices(number), credited_by INTEGER REFERENCES invoices(number),
  issue_date TEXT NOT NULL, due_date TEXT NOT NULL, ocr TEXT NOT NULL,
  customer TEXT NOT NULL, customer_orgnr TEXT NOT NULL, address TEXT NOT NULL, postal TEXT NOT NULL,
  email TEXT NOT NULL, seller TEXT NOT NULL, total INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY, customer TEXT NOT NULL, customer_orgnr TEXT NOT NULL, address TEXT NOT NULL,
  postal TEXT NOT NULL, email TEXT NOT NULL, insurer TEXT NOT NULL, policy_no TEXT NOT NULL,
  insurance_type TEXT NOT NULL, period_start TEXT, period_end TEXT, amount INTEGER NOT NULL,
  vat_rate INTEGER NOT NULL, commission INTEGER NOT NULL, due_date TEXT, reference TEXT NOT NULL,
  source TEXT NOT NULL, invoice_number INTEGER REFERENCES invoices(number));
CREATE TABLE IF NOT EXISTS lines (
  id INTEGER PRIMARY KEY, invoice_number INTEGER NOT NULL REFERENCES invoices(number),
  insurer TEXT, policy_no TEXT NOT NULL, description TEXT NOT NULL, period_start TEXT, period_end TEXT,
  reference TEXT NOT NULL, amount INTEGER NOT NULL, vat_rate INTEGER NOT NULL, commission INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY, invoice_number INTEGER NOT NULL REFERENCES invoices(number),
  paid_date TEXT NOT NULL, amount INTEGER NOT NULL CHECK (amount > 0), note TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settlements (
  id INTEGER PRIMARY KEY, insurer TEXT NOT NULL, settle_date TEXT NOT NULL,
  gross INTEGER NOT NULL, commission INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS allocations (
  id INTEGER PRIMARY KEY, payment_id INTEGER NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
  line_id INTEGER NOT NULL REFERENCES lines(id), amount INTEGER NOT NULL, commission INTEGER NOT NULL,
  settlement_id INTEGER REFERENCES settlements(id));
"""

DEFAULT_SETTINGS = {
    "name": "", "orgnr": "", "vat_no": "", "address": "", "postal": "", "email": "", "phone": "",
    "bankgiro": "", "terms_days": 30, "interest": "8", "fee": 0, "fee_vat": 0, "first_number": 1001,
}


class RuleError(ValueError):
    """Affärsregel bröts; meddelandet visas för användaren."""


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("SAMFAKTURERING_DB", "data/samfakturering.db")
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as c:
            for stmt in SCHEMA.split(";"):
                c.execute(stmt)

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        finally:
            c.close()

    def query(self, sql: str, *args) -> list[dict]:
        with self.tx() as c:
            return [dict(r) for r in c.execute(sql, args)]

    # ---------- Inställningar ----------
    def settings(self) -> dict:
        rows = self.query("SELECT data FROM settings")
        return {**DEFAULT_SETTINGS, **(json.loads(rows[0]["data"]) if rows else {})}

    def save_settings(self, data: dict):
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES (1, ?)", (json.dumps(data, ensure_ascii=False),))

    def insurers(self) -> list[dict]:
        return self.query("SELECT * FROM insurers ORDER BY name")

    def save_insurer(self, name: str, bankgiro: str, commission_pct):
        with self.tx() as c:
            c.execute("INSERT INTO insurers VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET "
                      "bankgiro=excluded.bankgiro, commission_pct=excluded.commission_pct",
                      (name.strip(), bankgiro.strip(), str(commission_pct)))

    # ---------- Underlag ----------
    @staticmethod
    def _fingerprint(r: dict) -> tuple:
        iso = lambda v: d.isoformat() if (d := parse_date(v)) else ""
        who = format_orgnr(r["customer_orgnr"]) or text(r["customer"]).casefold()
        return (who, text(r["insurer"]).casefold(), text(r["policy_no"]).casefold(),
                text(r["reference"]).casefold(), iso(r["period_start"]), r["amount"])

    def find_duplicates(self, rows: list[dict]) -> list[bool]:
        """Markerar rader som redan är importerade eller upprepas i samma import."""
        seen = {self._fingerprint(r) for r in self.query("SELECT * FROM items")}
        out = []
        for r in rows:
            amount = None if is_blank(r["amount"]) else to_ore(r["amount"])
            fp = self._fingerprint({**r, "amount": amount})
            out.append(fp in seen)
            seen.add(fp)
        return out

    def add_items(self, rows: list[dict]) -> int:
        """Sparar redan validerade rader. Beloppet är inklusive eventuell moms."""
        with self.tx() as c:
            for r in rows:
                name = text(r["insurer"])
                c.execute("INSERT OR IGNORE INTO insurers (name) VALUES (?)", (name,))
                ins = c.execute("SELECT * FROM insurers WHERE name = ?", (name,)).fetchone()
                amount = to_ore(r["amount"])
                vat = 0 if is_blank(r["vat_rate"]) else int(float(r["vat_rate"]))
                if not is_blank(r["commission_amount"]):
                    commission = to_ore(r["commission_amount"])
                else:
                    pct = ins["commission_pct"] if is_blank(r["commission_pct"]) else r["commission_pct"]
                    commission = round_int((amount - vat_part(amount, vat)) * Decimal(str(pct)) / 100)
                iso = lambda v: d.isoformat() if (d := parse_date(v)) else None
                c.execute(
                    "INSERT INTO items (customer,customer_orgnr,address,postal,email,insurer,policy_no,insurance_type,"
                    "period_start,period_end,amount,vat_rate,commission,due_date,reference,source) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (text(r["customer"]), format_orgnr(r["customer_orgnr"]), text(r["address"]), text(r["postal"]),
                     text(r["email"]), ins["name"], text(r["policy_no"]), text(r["insurance_type"]),
                     iso(r["period_start"]), iso(r["period_end"]), amount, vat, commission, iso(r["due_date"]),
                     text(r["reference"]), text(r.get("source"))))
        return len(rows)

    def delete_items(self, ids: list[int]):
        with self.tx() as c:
            c.executemany("DELETE FROM items WHERE id = ? AND invoice_number IS NULL", [(i,) for i in ids])

    def open_groups(self) -> list[dict]:
        """Ofakturerade underlag grupperade per kund. Rader utan org.nr förs till
        kunden med samma namn om det finns exakt en sådan."""
        items = self.query("SELECT * FROM items WHERE invoice_number IS NULL ORDER BY customer, insurer, id")
        by_name: dict[str, set] = {}
        for i in items:
            if i["customer_orgnr"]:
                by_name.setdefault(i["customer"].casefold(), set()).add(i["customer_orgnr"])
        groups: dict[str, list] = {}
        for i in items:
            matches = by_name.get(i["customer"].casefold(), set())
            key = i["customer_orgnr"] or (next(iter(matches)) if len(matches) == 1 else i["customer"].casefold())
            groups.setdefault(key, []).append(i)
        out = []
        for key, its in groups.items():
            pick = lambda f: next((i[f] for i in its if i[f]), "")
            dues = [i["due_date"] for i in its if i["due_date"]]
            out.append({"key": key, **{f: pick(f) for f in ("customer", "customer_orgnr", "address", "postal", "email")},
                        "items": its, "total": sum(i["amount"] for i in its), "earliest_due": min(dues, default=None)})
        return out

    # ---------- Fakturor ----------
    def _insert_invoice(self, c, seller, head, kind, issue, due, lines, ref=None) -> int:
        number = c.execute("SELECT MAX(number) FROM invoices").fetchone()[0]
        number = number + 1 if number else int(seller["first_number"])
        c.execute("INSERT INTO invoices VALUES (?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)",
                  (number, kind, ref, issue.isoformat(), due.isoformat(), make_ocr(number), head["customer"],
                   head["customer_orgnr"], head["address"], head["postal"], head["email"],
                   json.dumps(seller, ensure_ascii=False), sum(x["amount"] for x in lines)))
        c.executemany(
            "INSERT INTO lines (invoice_number,insurer,policy_no,description,period_start,period_end,reference,"
            "amount,vat_rate,commission) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(number, x["insurer"], x["policy_no"], x["description"], x["period_start"], x["period_end"],
              x["reference"], x["amount"], x["vat_rate"], x["commission"]) for x in lines])
        return number

    def create_invoice(self, head: dict, item_ids: list[int], issue: date, due: date) -> int:
        seller = self.settings()
        if not seller["name"] or not seller["bankgiro"]:
            raise RuleError("Fyll i företagsnamn och bankgiro under Inställningar först.")
        if due < issue:
            raise RuleError("Förfallodagen kan inte ligga före fakturadagen.")
        with self.tx() as c:
            marks = ",".join("?" * len(item_ids))
            items = [dict(r) for r in c.execute(
                f"SELECT *, insurance_type AS description FROM items WHERE id IN ({marks}) "
                "AND invoice_number IS NULL ORDER BY insurer, id", item_ids)]
            if not items or len(items) != len(item_ids):
                raise RuleError("Underlaget har ändrats eller redan fakturerats. Ladda om sidan.")
            if sum(i["amount"] for i in items) <= 0:
                raise RuleError(f"{head['customer']}: summan måste vara större än noll.")
            if seller["fee"]:
                items.append(dict(insurer=None, policy_no="", description="Administrationsavgift", period_start=None,
                                  period_end=None, reference="", amount=seller["fee"], vat_rate=seller["fee_vat"],
                                  commission=0))
            number = self._insert_invoice(c, seller, head, "invoice", issue, due, items)
            c.execute(f"UPDATE items SET invoice_number = ? WHERE id IN ({marks})", (number, *item_ids))
        return number

    def credit_invoice(self, number: int, issue: date) -> int:
        """Krediterar hela fakturan och släpper underlaget så att det kan faktureras på nytt."""
        seller = self.settings()
        with self.tx() as c:
            inv = c.execute("SELECT * FROM invoices WHERE number = ?", (number,)).fetchone()
            if inv["kind"] == "credit" or inv["credited_by"]:
                raise RuleError("Fakturan är redan krediterad.")
            if c.execute("SELECT 1 FROM payments WHERE invoice_number = ?", (number,)).fetchone():
                raise RuleError("Fakturan har inbetalningar och kan inte krediteras. Ta bort dem först.")
            lines = [dict(r) for r in c.execute("SELECT * FROM lines WHERE invoice_number = ? ORDER BY id", (number,))]
            for x in lines:
                x["amount"], x["commission"] = -x["amount"], -x["commission"]
            credit = self._insert_invoice(c, seller, inv, "credit", issue, issue, lines, ref=number)
            c.execute("UPDATE invoices SET credited_by = ? WHERE number = ?", (credit, number))
            c.execute("UPDATE items SET invoice_number = NULL WHERE invoice_number = ?", (number,))
        return credit

    def invoices(self, today: date | None = None) -> list[dict]:
        today = (today or date.today()).isoformat()
        rows = self.query("SELECT i.*, COALESCE((SELECT SUM(amount) FROM payments p WHERE p.invoice_number = i.number),0)"
                          " AS paid FROM invoices i ORDER BY number DESC")
        for r in rows:
            open_ = r["kind"] == "invoice" and not r["credited_by"]
            r["outstanding"] = r["total"] - r["paid"] if open_ else 0
            r["status"] = ("Kreditfaktura" if r["kind"] == "credit" else "Krediterad" if r["credited_by"]
                           else "Betald" if r["outstanding"] == 0 else "Förfallen" if r["due_date"] < today
                           else "Delbetald" if r["paid"] else "Obetald")
        return rows

    def invoice_lines(self, number: int) -> list[dict]:
        return self.query("SELECT * FROM lines WHERE invoice_number = ? ORDER BY id", number)

    # ---------- Inbetalningar ----------
    def add_payment(self, number: int, paid: date, amount: int, note: str = "") -> int:
        with self.tx() as c:
            inv = c.execute("SELECT * FROM invoices WHERE number = ?", (number,)).fetchone()
            if inv is None or inv["kind"] == "credit" or inv["credited_by"]:
                raise RuleError("Fakturan kan inte ta emot betalning.")
            before = c.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE invoice_number = ?",
                               (number,)).fetchone()[0]
            if amount <= 0:
                raise RuleError("Beloppet måste vara större än noll.")
            if before + amount > inv["total"]:
                raise RuleError("Beloppet är större än det som återstår att betala. Överbetalning får hanteras separat.")
            pid = c.execute("INSERT INTO payments (invoice_number,paid_date,amount,note) VALUES (?,?,?,?)",
                            (number, paid.isoformat(), amount, note)).lastrowid
            # Fördela mot ackumulerat mål per rad, så att delbetalningar alltid summerar exakt
            lines = c.execute(
                "SELECT l.*, COALESCE((SELECT SUM(a.amount) FROM allocations a WHERE a.line_id = l.id),0) AS done,"
                " COALESCE((SELECT SUM(a.commission) FROM allocations a WHERE a.line_id = l.id),0) AS done_c"
                " FROM lines l WHERE invoice_number = ? ORDER BY id", (number,)).fetchall()
            cum = before + amount
            targets = split(cum, [x["amount"] for x in lines])
            for x, target in zip(lines, targets):
                target_c = round_int(Decimal(x["commission"]) * target / x["amount"])
                c.execute("INSERT INTO allocations (payment_id,line_id,amount,commission) VALUES (?,?,?,?)",
                          (pid, x["id"], target - x["done"], target_c - x["done_c"]))
        return pid

    def payments(self) -> list[dict]:
        return self.query("SELECT p.*, i.customer FROM payments p JOIN invoices i ON i.number = p.invoice_number "
                          "ORDER BY p.id DESC")

    def delete_payment(self, pid: int):
        with self.tx() as c:
            p = c.execute("SELECT * FROM payments WHERE id = ?", (pid,)).fetchone()
            if p is None:
                raise RuleError("Inbetalningen finns inte längre.")
            if c.execute("SELECT 1 FROM payments WHERE invoice_number = ? AND id > ?",
                         (p["invoice_number"], pid)).fetchone():
                raise RuleError("Ta bort fakturans senaste inbetalning först.")
            if c.execute("SELECT 1 FROM allocations WHERE payment_id = ? AND settlement_id IS NOT NULL",
                         (pid,)).fetchone():
                raise RuleError("Inbetalningen är redan redovisad till försäkringsbolag och kan inte tas bort.")
            c.execute("DELETE FROM payments WHERE id = ?", (pid,))

    # ---------- Redovisning ----------
    SPEC = ("SELECT l.insurer, i.number, i.customer, i.customer_orgnr, l.policy_no, l.description, l.reference,"
            " p.paid_date, a.id AS allocation_id, a.amount, a.commission, a.amount - a.commission AS net"
            " FROM allocations a JOIN lines l ON l.id = a.line_id JOIN payments p ON p.id = a.payment_id"
            " JOIN invoices i ON i.number = l.invoice_number WHERE l.insurer IS NOT NULL AND ")

    def unsettled(self) -> list[dict]:
        return self.query(self.SPEC + "a.settlement_id IS NULL ORDER BY l.insurer, i.number, a.id")

    def settlement_spec(self, sid: int) -> list[dict]:
        return self.query(self.SPEC + "a.settlement_id = ? ORDER BY i.number, a.id", sid)

    def settlements(self) -> list[dict]:
        return self.query("SELECT *, gross - commission AS net FROM settlements ORDER BY id DESC")

    def settle(self, insurer: str, allocation_ids: list[int], when: date) -> int:
        """Bokför utbetalning av exakt de poster som användaren har sett."""
        with self.tx() as c:
            marks = ",".join("?" * len(allocation_ids))
            rows = c.execute(self.SPEC + f"a.settlement_id IS NULL AND l.insurer = ? AND a.id IN ({marks})",
                             (insurer, *allocation_ids)).fetchall()
            if not rows or len(rows) != len(allocation_ids):
                raise RuleError("Posterna har ändrats. Ladda om sidan.")
            gross, comm = sum(r["amount"] for r in rows), sum(r["commission"] for r in rows)
            if gross - comm < 0:
                raise RuleError("Nettot är negativt. Vänta tills nya inbetalningar täcker det.")
            sid = c.execute("INSERT INTO settlements (insurer,settle_date,gross,commission) VALUES (?,?,?,?)",
                            (insurer, when.isoformat(), gross, comm)).lastrowid
            c.execute(f"UPDATE allocations SET settlement_id = ? WHERE id IN ({marks})", (sid, *allocation_ids))
        return sid


def vat_part(amount: int, rate: int) -> int:
    return round_int(Decimal(amount) * rate / (100 + rate))


def split(amount: int, weights: list[int]) -> list[int]:
    """Fördela amount proportionellt i hela ören så att summan stämmer exakt."""
    total = sum(weights)
    floors = [amount * w // total for w in weights]
    order = sorted(range(len(weights)), key=lambda i: (-(amount * weights[i] % total), i))
    for i in order[:amount - sum(floors)]:
        floors[i] += 1
    return floors
