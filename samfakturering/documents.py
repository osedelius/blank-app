"""Skapar faktura-PDF och redovisningsfil i Excel."""
import io
import json
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .store import vat_part
from .values import kr

ACCENT = colors.HexColor("#1F5F5B")
GREY = colors.HexColor("#5F6B6A")
BODY = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=12)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=8, leading=10.5, textColor=GREY)
BOLD = ParagraphStyle("bold", parent=BODY, fontName="Helvetica-Bold")
RIGHT = ParagraphStyle("r", parent=BODY, alignment=2)
RIGHTB = ParagraphStyle("rb", parent=BOLD, alignment=2)
TITLE = ParagraphStyle("t", parent=BOLD, fontSize=20, leading=24, textColor=ACCENT)


def P(s, style=BODY):
    return Paragraph(escape(str(s)).replace("\n", "<br/>"), style)


def _lines(*parts) -> str:
    return "\n".join(p for p in parts if p)


def invoice_pdf(inv: dict, lines: list[dict]) -> bytes:
    seller = json.loads(inv["seller"])
    credit = inv["kind"] == "credit"
    title = "Kreditfaktura" if credit else "Samfaktura"
    width = A4[0] - 36 * mm

    meta = [("Fakturanummer", inv["number"]), ("Fakturadatum", inv["issue_date"])]
    if credit:
        meta.append(("Krediterar faktura", inv["ref_number"]))
    else:
        meta += [("Förfallodatum", inv["due_date"]), ("OCR-nummer", inv["ocr"])]
    head = Table([[P(seller["name"], BOLD), P(title, TITLE)],
                  [P(_lines(inv["customer"], inv["address"], inv["postal"],
                            inv["customer_orgnr"] and f"Org.nr {inv['customer_orgnr']}")),
                   Table([[P(k, SMALL), P(v, BOLD)] for k, v in meta], colWidths=[38 * mm, width / 2 - 38 * mm],
                         style=[("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 1),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])]],
                 colWidths=[width / 2] * 2,
                 style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("BOTTOMPADDING", (0, 0), (-1, 0), 14)])

    rows = [[P("Försäkring", SMALL), P("Försäkringsnr", SMALL), P("Period", SMALL), P("Moms", SMALL),
             P("Belopp (kr)", ParagraphStyle("sr", parent=SMALL, alignment=2))]]
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.8, ACCENT),
             ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (-1, 0), (-1, -1), 0)]
    groups: dict = {}
    for x in lines:
        groups.setdefault(x["insurer"], []).append(x)
    for insurer, group in groups.items():
        rows.append([P(insurer or seller["name"], BOLD), "", "", "", P(kr(sum(x["amount"] for x in group)), RIGHTB)])
        style.append(("LINEABOVE", (0, len(rows) - 1), (-1, len(rows) - 1), 0.3, colors.lightgrey))
        for x in group:
            desc = _lines(x["description"] or "Försäkringspremie", x["reference"] and f"Bolagets ref. {x['reference']}")
            period = " –\n".join(d for d in (x["period_start"], x["period_end"]) if d)
            rows.append([P(desc), P(x["policy_no"]), P(period), P(f"{x['vat_rate']} %"), P(kr(x["amount"]), RIGHT)])
    spec = Table(rows, colWidths=[width - 119 * mm, 37 * mm, 30 * mm, 17 * mm, 35 * mm], repeatRows=1, style=TableStyle(style))

    totals = []
    for rate in sorted({x["vat_rate"] for x in lines}):
        # Momsen räknas per rad, precis som i underlaget
        same = [x["amount"] for x in lines if x["vat_rate"] == rate]
        amount = sum(same)
        vat = sum(vat_part(a, rate) for a in same)
        if rate:
            totals += [[P(f"Underlag moms {rate} %"), P(kr(amount - vat), RIGHT)], [P(f"Moms {rate} %"), P(kr(vat), RIGHT)]]
        else:
            totals.append([P("Momsfritt"), P(kr(amount), RIGHT)])
    big = ParagraphStyle("big", parent=BOLD, fontSize=13, leading=16)
    totals.append([P("Att kreditera" if credit else "Att betala", big),
                   P(f"{kr(inv['total'])} kr", ParagraphStyle("bigr", parent=big, alignment=2))])
    sums = Table(totals, colWidths=[45 * mm, 45 * mm], hAlign="RIGHT",
                 style=[("LINEABOVE", (0, -1), (-1, -1), 0.8, ACCENT), ("RIGHTPADDING", (-1, 0), (-1, -1), 0)])

    closing = [Spacer(1, 6 * mm), sums, Spacer(1, 8 * mm)]
    if not credit:
        pay = Table([[P("Bankgiro", SMALL), P("OCR-nummer", SMALL), P("Betalas senast", SMALL), P("Belopp", SMALL)],
                     [P(seller["bankgiro"], BOLD), P(inv["ocr"], BOLD), P(inv["due_date"], BOLD),
                      P(f"{kr(inv['total'])} kr", BOLD)]], colWidths=[width / 4] * 4,
                    style=[("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EDF3F2")),
                           ("LEFTPADDING", (0, 0), (-1, -1), 8)])
        closing += [pay, Spacer(1, 3 * mm), P(
            "Fakturan samlar premier från flera försäkringsgivare. Betala hela beloppet med angivet OCR-nummer, "
            "så fördelar vi betalningen till respektive försäkringsgivare."
            + (f" Vid sen betalning debiteras dröjsmålsränta med {seller['interest']} % per år."
               if seller["interest"] not in ("", "0") else ""), SMALL)]

    footer = [" · ".join(x for x in (seller["name"], seller["address"], seller["postal"]) if x),
              " · ".join(x for x in (seller["orgnr"] and f"Org.nr {seller['orgnr']}",
                                     seller["vat_no"] and f"Momsreg.nr {seller['vat_no']}", seller["phone"],
                                     seller["email"]) if x)]

    def on_page(canvas, doc):
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(GREY)
        for i, line in enumerate(footer):
            canvas.drawString(18 * mm, (14 - 4 * i) * mm, line)
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Sida {doc.page}")

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=22 * mm, title=f"{title} {inv['number']}", author=seller["name"]).build(
        [head, Spacer(1, 10 * mm), spec, KeepTogether(closing)], onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


def settlement_xlsx(insurer: str, label: str, spec: list[dict]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Redovisning"
    ws.append([])
    ws["A1"], ws["A2"] = f"Premieredovisning {insurer}", label
    ws.append([])
    ws.append(["Faktura", "Kund", "Org.nr", "Försäkringsnr", "Försäkring", "Bolagets ref.", "Betald",
               "Inbetalt", "Provision", "Att redovisa"])
    first = ws.max_row + 1
    for r in spec:
        ws.append([r["number"], None, None, None, None, None, r["paid_date"], r["amount"] / 100,
                   r["commission"] / 100, r["net"] / 100])
        for col, key in enumerate(("customer", "customer_orgnr", "policy_no", "description", "reference"), 2):
            cell = ws.cell(ws.max_row, col, r[key])
            cell.data_type = "s"     # importerad text får aldrig bli en formel
    last = ws.max_row
    ws.append(["Summa"] + [None] * 6 + [f"=SUM({c}{first}:{c}{last})" for c in "HIJ"])
    for row in (1, first - 1, ws.max_row):
        for cell in ws[row]:
            cell.font = Font(bold=True)
    for row in ws.iter_rows(min_row=first, min_col=8, max_col=10):
        for cell in row:
            cell.number_format = "#,##0.00"
    for i, w in enumerate((10, 30, 14, 18, 26, 16, 12, 14, 14, 14), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
