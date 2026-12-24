"""Skapar påhittade exempelfiler i samples/. Kör: python scripts/make_samples.py"""
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.platypus import Table

OUT = Path(__file__).parent.parent / "samples"

(OUT / "nordpremie.csv").write_bytes("""Försäkringstagare;Org.nr;Adress;Postadress;Försäkringsbolag;Försäkringsnummer;Försäkring;Period från;Period till;Premie (SEK);Provision %;Förfallodatum;Fakturanr
Exempel Bygg AB;559000-0005;Provgatan 1;111 11 Teststad;Nordpremie Försäkring;NP-10021;Företagsförsäkring;2027-01-01;2027-12-31;24 850,00;12;2027-01-31;880123
Exempel Bygg AB;559000-0005;Provgatan 1;111 11 Teststad;Nordpremie Försäkring;NP-10022;Entreprenadförsäkring;2027-01-01;2027-12-31;13 420,50;12;2027-01-31;880123
Café Påhittet HB;969700-0009;Fikavägen 7;222 22 Provköping;Nordpremie Försäkring;NP-10090;Restaurangförsäkring;2027-01-01;2027-12-31;9 640,00;10;2027-01-31;880124
Summa;;;;;;;;;47 910,50;;;
""".encode("cp1252"))

wb = Workbook()
ws = wb.active
ws.title = "Fordon"
ws.append(["Premieunderlag januari 2027"])
ws.append([])
ws.append(["Kund", "Organisationsnummer", "Bolag", "Policynr", "Produkt", "From", "Tom", "Belopp", "Provision", "Förfallodag"])
for r in [("Exempel Bygg AB", 5590000005, "Trafikskyddet Exempel", "TS-551", "Vagnpark, 6 fordon", 38200, 0.08),
          ("Café Påhittet HB", 9697000009, "Trafikskyddet Exempel", "TS-552", "Personbil", 5475.25, 0.08)]:
    ws.append([*r[:5], date(2027, 1, 1), date(2027, 12, 31), r[5], r[6], date(2027, 1, 28)])
    ws.cell(ws.max_row, 9).number_format = "0%"
wb.save(OUT / "trafikskyddet.xlsx")

c = canvas.Canvas(str(OUT / "liv_halsa_faktura.pdf"), pagesize=A4, invariant=1)
c.setFont("Helvetica-Bold", 16)
c.drawString(50, 780, "Liv & Hälsa Exempel - Premiefaktura")
c.setFont("Helvetica", 10)
for i, line in enumerate(["Försäkringstagare: Exempel Bygg AB", "Org.nr: 559000-0005", "Fakturanummer: 7004411",
                          "Försäkringsperiod: 2027-01-01 - 2027-12-31", "Förfallodatum: 2027-01-30"]):
    c.drawString(50, 745 - 16 * i, line)
t = Table([["Försäkringsnummer", "Försäkring", "Belopp"], ["LH-3001", "Gruppsjukförsäkring", "18 300,00"],
           ["LH-3002", "Gruppolycksfall", "4 125,75"], ["Summa", "", "22 425,75"]], colWidths=[130, 200, 100],
          style=[("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
t.wrapOn(c, 500, 300)
t.drawOn(c, 50, 570)
c.drawString(50, 530, "Summa att betala: 22 425,75 kr")
c.drawString(50, 60, "Liv & Hälsa Exempel, Org.nr 516000-0005")
c.save()

c = canvas.Canvas(str(OUT / "ansvar_direkt_avi.pdf"), pagesize=A4, invariant=1)
c.setFont("Helvetica", 11)
for i, line in enumerate(["Ansvar Direkt Exempel", "Premieavi", "Kund: Café Påhittet HB", "Org.nr: 969700-0009",
                          "Försäkringsnummer: AD-77120", "Avser: Ansvarsförsäkring", "Period: 2027-01-01 - 2027-12-31",
                          "Avinummer: 55018", "Betalas senast: 2027-01-31", "Att betala: 3 890,00 kr"]):
    c.drawString(50, 780 - 18 * i, line)
c.save()
