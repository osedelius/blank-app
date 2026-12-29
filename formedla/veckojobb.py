"""Veckovis avstämning från schemaläggare: python -m formedla.veckojobb [--hamta]

--hamta frågar först de anslutna bolagen. Det kräver giltig fullmakt för varje företag.
Skriver aldrig ut personuppgifter. Slutar med felkod 1 om något företag inte gick att stämma av.
"""
import sys

from . import avstamning, tjanst as t
from .db import las, rad, rader
from .regler import Fel


def kor(hamta: bool) -> int:
    with las() as con:
        reserv = rad(con, "SELECT id FROM anvandare WHERE roll = 'admin' AND aktiv = 1 ORDER BY id LIMIT 1")
        ansvarig = {r["id"]: r["ansvarig_id"] for r in rader(con, "SELECT id, ansvarig_id FROM kund")}
    if not reserv:
        print("Ingen aktiv administratör finns.")
        return 1
    fel = 0
    for k in avstamning.foretag(t.aktuell(reserv["id"])):
        if not k["rapport"]:
            continue
        anv = t.aktuell(ansvarig[k["id"]]) or t.aktuell(reserv["id"])
        try:
            if hamta:
                for rad_ in avstamning.hamta(anv, k["id"]):
                    print(f"Kund {k['id']}: {rad_}")
                    fel |= "inlästa" not in rad_
            print(f"Kund {k['id']}: {avstamning.stam_av(anv, k['id'])} öppna avvikelser")
        except Fel as e:
            fel = 1
            print(f"Kund {k['id']}: {e}")
    return int(fel)


if __name__ == "__main__":
    sys.exit(kor("--hamta" in sys.argv[1:]))
