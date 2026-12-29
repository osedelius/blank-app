"""S4I:s standard för ersättningsrapportering (provisionsfil i XML)."""
from decimal import Decimal

from . import xmlbas
from .mislife import fran_mis
from .regler import Fel


def ar_provisionsfil(innehall: bytes) -> bool:
    return innehall.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<")


def las(xml: bytes) -> dict:
    rot = xmlbas.las(xml)
    if rot.tag != "provision":
        raise Fel("Det här är ingen provisionsfil enligt S4I:s standard.")
    # Äldre utgåvor (1.0.x) har samma struktur. Schemat godtar bara den senaste versionsmärkningen.
    if (rot.get("implementation") or "").startswith("1.0."):
        del rot.attrib["implementation"]
    xmlbas.kontrollera(rot, "provisionsfil.xsd", "S4I:s standard för ersättningsrapportering")
    m = rot.find("metadata")
    if m.findtext("anvandning") == "Aggregering":
        raise Fel("Filen innehåller summerad provision och kan inte stämmas av per försäkring. "
                  "Be bolaget om en betalspecifikation eller provisionslista.")
    rader = []
    for p in rot.iterfind("provision/avserPeriod"):
        givare = fran_mis(p.findtext("forsakringsgivare"))
        for d in p.iter("detaljrad"):
            rader.append({"id": d.findtext("id").strip().lower(), "nummer": d.findtext("forsakringsnummer").strip(),
                          "givare": givare, "belopp": round(Decimal(d.findtext("belopp")) * 100),
                          "dag": d.findtext("datumForBetalning") or m.findtext("datumForBetalning")})
    if not rader:
        raise Fel("Filen innehåller inga provisionsrader.")
    if len({r["id"] for r in rader}) != len(rader):
        raise Fel("Filen innehåller samma rad-id flera gånger.")
    total = round(Decimal(m.findtext("totalbelopp")) * 100)
    if (summa := sum(r["belopp"] for r in rader)) != total:
        raise Fel(f"Raderna summerar till {summa / 100:.2f} kr men filen anger {total / 100:.2f} kr. "
                  "Filen kan vara ofullständig.".replace(".", ",", 2))
    if len({r["givare"] for r in rader}) != 1:
        raise Fel("Filen gäller flera försäkringsgivare. Be om en fil per bolag.")
    dagar = sorted(r["dag"] for r in rader if r["dag"])
    return {"givare": rader[0]["givare"], "mottagare": fran_mis(m.findtext("mottagare")), "summa": total,
            "manad": dagar[-1][:7] if dagar else None, "rader": rader}
