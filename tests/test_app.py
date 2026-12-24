import io
import random
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import openpyxl
import pdfplumber
import pytest

from samfakturering import importer as imp
from samfakturering.documents import invoice_pdf, settlement_xlsx
from samfakturering.store import RuleError, Store, split
from samfakturering.values import (format_orgnr, kr, luhn_ok, make_ocr, parse_date, parse_number, valid_bankgiro)

SAMPLES = Path(__file__).parent.parent / "samples"
DAY, DUE = date(2027, 1, 2), date(2027, 1, 28)


def load(name, data=None):
    p = imp.read_file(name, data if data is not None else (SAMPLES / name).read_bytes())
    rows = list(p.rows)
    for t in p.tables:
        m = imp.refine_mapping(imp.suggest_mapping(t.headers), t.headers, t.rows)
        rows += imp.rows_from_table(t, m)[0]
    return p, rows


def row(**kw):
    return {**imp.empty_row(), "customer": "Kund AB", "customer_orgnr": "559000-0005", "insurer": "A",
            "amount": D(100), **kw}


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "t.db"))
    s.save_settings({**s.settings(), "name": "Mäklaren <&> AB", "bankgiro": "991-2346"})
    return s


def invoice(s, **settings):
    s.save_settings({**s.settings(), **settings})
    g = s.open_groups()[0]
    return s.create_invoice(g, [i["id"] for i in g["items"]], DAY, DUE)


@pytest.mark.parametrize("raw,want", [
    ("12 345,50 kr", "12345.50"), ("1.234,50", "1234.50"), ("1,234.50", "1234.50"), ("1.234", "1234"),
    ("1 234:-", "1234"), ("−100,5", "-100.5"), ("(100)", "-100"), ("250-", "-250"), (12.5, "12.5"),
    ("1.234.567", "1234567"), ("0", "0")])
def test_numbers(raw, want):
    assert parse_number(raw) == D(want)


@pytest.mark.parametrize("raw", ["abc", "", None, "12-34", float("nan"), "1.23.4"])
def test_bad_numbers(raw):
    assert parse_number(raw) is None


def test_values():
    assert parse_number("12,375%", thousands=False) == D("12.375")
    assert parse_date("31/1/2027") == parse_date("20270131") == parse_date("31 januari 2027") == date(2027, 1, 31)
    assert parse_date("2027-02-30") is None
    assert format_orgnr(5590000005.0) == format_orgnr("165590000005") == "559000-0005"
    assert valid_bankgiro("991-2346") and not valid_bankgiro("991-2345")
    ocr = make_ocr(1001)
    assert luhn_ok(ocr) and int(ocr[-2]) == len(ocr) % 10
    assert kr(-123456789) == "-1\u00a0234\u00a0567,89"


def test_sample_files():
    _, rows = load("nordpremie.csv")
    assert [r["amount"] for r in rows] == [D("24850"), D("13420.5"), D("9640")]     # summaraden är borta
    assert rows[2]["customer"] == "Café Påhittet HB"
    _, rows = load("trafikskyddet.xlsx")
    assert rows[0]["commission_pct"] == 8 and rows[0]["customer_orgnr"] == "559000-0005"
    p, rows = load("liv_halsa_faktura.pdf")
    assert sum(r["amount"] for r in rows) == p.total == D("22425.75")
    assert rows[0]["customer"] == "Exempel Bygg AB" and rows[0]["due_date"] == date(2027, 1, 30)
    _, rows = load("ansvar_direkt_avi.pdf")
    assert rows[0]["amount"] == 3890 and rows[0]["customer_orgnr"] == "969700-0009"


def test_csv_variants():
    for data in ("Kund,Belopp\nÅ AB,\"1,234.50\"\n".encode(), "Kund\tBelopp\nÅ AB\t1234,50\n".encode("utf-16"),
                 "Kund;Belopp\r\nÅ AB;1 234,50\r\n".encode("utf-8-sig")):
        assert [(r["customer"], r["amount"]) for r in load("x.csv", data)[1]] == [("Å AB", D("1234.5"))]
    _, rows = load("x.csv", b"Kund;Belopp;Period fr\xe5n\nX;abc;2027-13-01\n")
    assert "abc" in rows[0]["note"] and "2027-13-01" in rows[0]["note"]


@pytest.mark.parametrize("name,data", [("a.csv", b""), ("a.xlsx", b"junk"), ("a.pdf", b"junk"),
                                       ("a.docx", b"x"), ("a.csv", b"Kund;Belopp\n")])
def test_unreadable_files(name, data):
    with pytest.raises(imp.FileError):
        load(name, data)


def test_scanned_pdf_is_reported():
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.rect(10, 10, 100, 100)
    c.save()
    with pytest.raises(imp.FileError, match="inskannad"):
        load("scan.pdf", buf.getvalue())


def test_validate():
    assert imp.validate(row())[0] == []
    for bad in (dict(amount=None), dict(insurer=""), dict(currency="EUR"), dict(vat_rate=7), dict(commission_pct=101),
                dict(commission_amount=101), dict(commission_amount=-1)):
        assert imp.validate(row(**bad))[0], bad
    assert imp.validate(row(amount=D(-100), commission_amount=D(-10)))[0] == []


def test_grouping_and_duplicates(store):
    rows = [row(), row(insurer="B", customer_orgnr=""), row()]
    assert store.find_duplicates(rows) == [False, False, True]
    store.add_items(rows[:2])
    assert store.find_duplicates(rows) == [True, True, True]
    assert [len(g["items"]) for g in store.open_groups()] == [2]


def test_full_flow(store):
    store.save_insurer("B", "", 10)
    store.add_items([row(amount=D("1000"), commission_pct=12.5), row(insurer="b", amount=D("333.33")),
                     row(insurer="C", amount=D("125"), vat_rate=25, commission_pct=10)])
    n = invoice(store, fee=2500)
    inv = store.invoices(DAY)[0]
    assert (n, inv["total"], inv["status"]) == (1001, 148333, "Obetald")
    assert store.invoices(date(2027, 2, 1))[0]["status"] == "Förfallen"
    with pytest.raises(RuleError):
        store.add_payment(n, DAY, 148334)
    store.add_payment(n, DAY, 50001)
    assert store.invoices(DAY)[0]["status"] == "Delbetald"
    first = [r for r in store.unsettled() if r["insurer"] == "A"]
    sid = store.settle("A", [r["allocation_id"] for r in first], DAY)
    with pytest.raises(RuleError):          # samma pengar kan inte redovisas två gånger
        store.settle("A", [r["allocation_id"] for r in first], DAY)
    with pytest.raises(RuleError):
        store.delete_payment(1)
    store.add_payment(n, DAY, 98332)
    second = [r for r in store.unsettled() if r["insurer"] == "A"]
    store.settle("A", [r["allocation_id"] for r in second], DAY)
    done = store.settlements()
    assert sum(d["gross"] for d in done) == 100000 and sum(d["commission"] for d in done) == 12500
    rest = store.unsettled()
    assert {r["insurer"] for r in rest} == {"B", "C"}       # avgiften redovisas inte
    assert sum(r["commission"] for r in rest if r["insurer"] == "B") == 3333
    assert sum(r["commission"] for r in rest if r["insurer"] == "C") == 1000    # på belopp exkl. moms
    assert store.invoices(DAY)[0]["status"] == "Betald"
    wb = openpyxl.load_workbook(io.BytesIO(settlement_xlsx("A", "x", store.settlement_spec(sid))))
    assert wb.active["B5"].value == "Kund AB"


def test_credit_releases_items(store):
    store.add_items([row(commission_pct=10)])
    n = invoice(store)
    c = store.credit_invoice(n, DAY)
    assert c == n + 1 and store.invoices()[0]["total"] == -10000
    with pytest.raises(RuleError):
        store.credit_invoice(n, DAY)
    with pytest.raises(RuleError):
        store.add_payment(n, DAY, 100)
    assert invoice(store) == n + 2
    store.add_payment(n + 2, DAY, 100)
    with pytest.raises(RuleError):
        store.credit_invoice(n + 2, DAY)
    store.delete_payment(1)
    assert store.unsettled() == []
    store.credit_invoice(n + 2, DAY)


def test_item_cannot_be_invoiced_twice(store):
    store.add_items([row()])
    g = store.open_groups()[0]
    ids = [i["id"] for i in g["items"]]
    store.create_invoice(g, ids, DAY, DUE)
    with pytest.raises(RuleError):
        store.create_invoice(g, ids, DAY, DUE)


def test_split_is_exact():
    rnd = random.Random(1)
    for _ in range(300):
        w = [rnd.randint(1, 10**6) for _ in range(rnd.randint(1, 8))] + [-rnd.randint(1, 1000)]
        if sum(w) <= 0:
            continue
        part = rnd.randint(1, sum(w))
        assert sum(split(part, w)) == part and split(sum(w), w) == w


def test_invoice_pdf(store):
    store.add_items([row(customer="A & B <AB>", insurer=f"Bolag {i % 5}", policy_no=f"P-{i}", vat_rate=25 * (i % 2))
                     for i in range(80)])
    invoice(store)
    inv = store.invoices()[0]
    with pdfplumber.open(io.BytesIO(invoice_pdf(inv, store.invoice_lines(inv["number"])))) as pdf:
        txt = "\n".join(p.extract_text() for p in pdf.pages)
    for want in ("A & B <AB>", "P-79", "991-2346", inv["ocr"], "8 000,00 kr", "Moms 25 %"):
        assert want in txt.replace("\u00a0", " ")


def test_formula_text_stays_text():
    spec = [dict(number=1, customer="=1+1", customer_orgnr="", policy_no="=X", description="", reference="",
                 paid_date="2027-01-01", amount=100, commission=10, net=90)]
    ws = openpyxl.load_workbook(io.BytesIO(settlement_xlsx("A", "x", spec))).active
    assert ws["B5"].data_type == "s" and ws["H6"].data_type == "f"
