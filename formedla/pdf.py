"""PDF av en låst rådgivning. Byggs bara från ögonblicksbilden, aldrig från registret."""
import json
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from .regler import kr

TYPSNITT = Path(__file__).parent / "typsnitt"


class _Dok(FPDF):
    fot = ""

    def footer(self):
        self.set_y(-14)
        self.set_font("D", size=7)
        self.set_text_color(90)
        self.cell(0, 5, self.fot)
        self.set_x(-30)
        self.cell(0, 5, f"{self.page_no()} ({{nb}})", align="R")


def radgivning_pdf(r: dict) -> bytes:
    if r["status"] != "last":
        raise ValueError("Bara låsta rådgivningar kan skrivas ut")
    b = json.loads(r["ogonblick"])
    d, k, byra = b["data"], b["kund"], b["byra"]
    p = _Dok()
    p.add_font("D", "", TYPSNITT / "DejaVuSans.ttf")
    p.add_font("D", "B", TYPSNITT / "DejaVuSans-Bold.ttf")
    p.set_margins(20, 18, 20)
    p.set_auto_page_break(True, 20)
    p.fot = f"Dokument {b['id']} · låst {b['last'][:16].replace('T', ' ')} UTC · kontrollsumma {r['hash'][:16]}"
    p.add_page()

    def stycke(text, fet=False, storlek=9.5, luft=1.5):
        p.set_font("D", "B" if fet else "", storlek)
        p.set_text_color(27, 38, 34)
        p.multi_cell(0, storlek * 0.52, str(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        p.ln(luft)

    def rubrik(text):
        if p.will_page_break(25):
            p.add_page()
        p.ln(3)
        stycke(text, True, 12, 1)

    def falt(namn, varde):
        if str(varde or "").strip():
            if p.will_page_break(14):
                p.add_page()
            stycke(namn, True, 8.5, 0)
            stycke(varde)

    if byra.get("demo"):
        stycke("DEMO – PÅHITTADE UPPGIFTER", True, 9)
    stycke("Dokumentation av rådgivning", True, 18, 2)
    if b["ersatter"]:
        stycke(f"Ersätter dokument {b['ersatter']}.")
    falt("Kund", f"{k['namn']}, {k['idnr']}")
    if k["typ"] == "foretag":
        falt("Företrädare", k["foretradare"])
    falt("Förmedlare", "\n".join(x for x in [f"{b['formedlare']}, {byra['namn']} ({byra['orgnr']})", byra["adress"],
                                              " · ".join(x for x in (byra["epost"], byra["telefon"]) if x)] if x))
    falt("Möte", f"{d['motesdag']}, {d['motesform']}. Deltagare: {d['deltagare']}")

    rubrik("Förutsättningar")
    falt("Förköpsinformation lämnad", d["forkop_dag"])
    falt("Urval av försäkringsgivare", d["analys"])
    falt("Ersättning", d["ersattning"])

    rubrik("Kundens situation")
    for namn, n in [("Bakgrund och önskemål", "bakgrund"), ("Ekonomi", "ekonomi"), ("Familj", "familj")]:
        falt(namn, d[n])
    if d["placering"]:
        for namn, n in [("Syfte", "syfte"), ("Kunskap och erfarenhet", "kunskap"), ("Risktolerans", "risk"),
                        ("Placeringshorisont", "horisont"), ("Hållbarhetspreferenser", "hallbarhet")]:
            falt(namn, d[n])

    rubrik("Krav och behov")
    for x in d["behov"]:
        falt(x["omrade"], x["beskrivning"])
    rubrik("Råd")
    for x in d["rad"]:
        prod = " · ".join(str(y) for y in (x.get("bolag"), x.get("produkt"),
                          f"{kr(round(x['premie'] * 100))} per år" if x.get("premie") else "") if y)
        falt(f"{x['atgard']}: {x['omrade']}", "\n".join(y for y in (prod, x["motivering"]) if y))
    rubrik("Kundens beslut")
    stycke(d["kundens_beslut"])
    falt("Avvikelse från rådet", d["avvikelse"])
    if byra["klagomal"]:
        rubrik("Om du inte är nöjd")
        stycke(byra["klagomal"])
    return bytes(p.output())
