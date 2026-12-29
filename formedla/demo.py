"""Påhittad byrå att prova systemet med. Bolag, personer och villkor finns inte på riktigt."""
from datetime import date, timedelta

from . import testbolag, tjanst as t
from .regler import ett_ar_till, forvantad_provision, manader

LOSEN = "demo-formedla-2026"
ADMIN, FORMEDLARE = "karin@demo.example", "elias@demo.example"


def _kontroll(nio: str) -> str:
    for c in "0123456789":
        s = nio + c
        if sum((int(x) * (2 - i % 2)) // 10 + (int(x) * (2 - i % 2)) % 10 for i, x in enumerate(s)) % 10 == 0:
            return s
    raise AssertionError


def pnr(datum: str, nr: int = 238) -> str:
    """Födelsenummer 238–239 är reserverade för testpersoner."""
    s = _kontroll(datum[2:] + str(nr))
    return f"{datum[:2]}{s[:6]}-{s[6:]}"


def org(n: int) -> str:
    s = _kontroll(f"559999{n:03d}")
    return f"{s[:6]}-{s[6:]}"


def testbestand() -> dict[str, list]:
    """Vad låtsasbolaget svarar: ändrat värde på en känd försäkring och en som kunden inte har berättat om."""
    asa, johan = pnr("19810412"), pnr("19660923")
    bygg, kod = "16" + org(101), "16" + org(102)
    return {
        asa: [dict(nr="NL-204118", forsakrad=(asa, "Åsa Testholm"), tagare=(asa, "Åsa Testholm"), premie=2000,
                   kapital=431250, produkt="Privat pension fond", tjanst=False),
              dict(nr="NL-311906", forsakrad=(asa, "Åsa Testholm"), tagare=(kod, "Fiktiva Kodverket AB"), premie=0,
                   kapital=186400, produkt="Tjänstepension från tidigare arbetsgivare", tjanst=True)],
        johan: [dict(nr="NL-204377", forsakrad=(johan, "Johan Provberg"), tagare=(johan, "Johan Provberg"), premie=390,
                     kapital=0, produkt="Livförsäkring", tjanst=False)],
        bygg: [dict(nr=f"NL-4400{i}", forsakrad=(pnr(d), n), tagare=(bygg, "Exempelbyggarna i Umeå AB"), premie=p,
                    kapital=k, produkt="Tjänstepension", tjanst=True)
               for i, (d, n, p, k) in enumerate([("19870611", "Sam Testberg", 2450, 214000),
                                                 ("19790228", "Kim Provstedt", 3100, 398500)], 1)],
    }


def ladda() -> None:
    idag = date.today()

    def dag(n):
        return (idag + timedelta(days=n)).isoformat()

    t.skapa_byra("Demobyrån Försäkringsförmedling", org(900), "Karin Demo", ADMIN, LOSEN, demo=True)
    a = t.logga_in(ADMIN, LOSEN)
    t.spara_byra(a, namn="Demobyrån Försäkringsförmedling", orgnr=org(900), adress="Exempelgatan 1, 111 11 Stockholm",
                 epost="info@demo.example", telefon="08-000 00 00",
                 klagomal="Kontakta i första hand din förmedlare. Du kan också vända dig till vår klagomålsansvarige på "
                          "klagomal@demo.example. Klagomål är kostnadsfria.")
    eid = t.ny_anvandare(a, "Elias Demo", FORMEDLARE, LOSEN, "formedlare")
    e = t.logga_in(FORMEDLARE, LOSEN)
    B = {n: t.nytt_bolag(a, n) for n in ("Nordlinjen Liv", "Tallvik Pension", "Kustskydd Sak", "Granit Försäkring")}
    for i, n in enumerate(B):
        t.nytt_bolag(a, n, org(910 + i))
    t.spara_anslutning(a, B[testbolag.NAMN], org(910), testbolag.FUNKTION, "", org(910), False)

    def kund(vem, typ, namn, idnr, profil, **v):
        return t.ny_kund(vem, typ=typ, namn=namn, idnr=idnr, profil=profil, telefon="070-000 00 00",
                         epost=namn.split()[0].lower().replace("ö", "o").replace("å", "a") + "@kund.example", **v)

    k1 = kund(e, "privat", "Åsa Testholm", pnr("19810412"),
              {"civilstand": "Gift", "barn": 2, "inkomst": 624000, "sparande": 310000, "skulder": 2850000})
    k2 = kund(e, "privat", "Johan Provberg", pnr("19660923"),
              {"civilstand": "Sambo", "barn": 0, "inkomst": 811000, "sparande": 1450000, "skulder": 600000})
    k3 = kund(e, "foretag", "Exempelbyggarna i Umeå AB", org(101),
              {"anstallda": 14, "omsattning": 38500000, "kollektivavtal": True, "styrelse": False},
              foretradare="Mona Testlund, vd")
    k4 = kund(a, "foretag", "Fiktiva Kodverket AB", org(102),
              {"anstallda": 32, "omsattning": 61000000, "kollektivavtal": False, "styrelse": True},
              foretradare="Amir Provsson, vd")
    k5 = kund(a, "privat", "Örjan Exempelström", pnr("19540117", 239),
              {"civilstand": "Änkling", "barn": 0, "inkomst": 288000, "sparande": 2100000, "skulder": 0})

    def fors(vem, k, bolag, nr, gren, start, premie, prov, per_ar=12, tillsvidare=True, **v):
        f = dag(start)
        return t.ny_forsakring(vem, kund_id=k, bolag_id=B[bolag], nummer=nr, gren=gren, fran=f,
                               till=None if tillsvidare else ett_ar_till(f), premie=premie * 100,
                               provision_bps=prov, per_ar=per_ar, **v)

    fors(e, k1, "Nordlinjen Liv", "NL-204 118", "Privat pension", -800, 24000, 300, kapital=41200000, kapital_bps=40)
    fors(e, k1, "Kustskydd Sak", "KS 88-1021", "Villa", -340, 7850, 1200, 1, False)
    fors(e, k2, "Tallvik Pension", "TP-550921", "Privat pension", -1200, 36000, 250, kapital=128000000, kapital_bps=35)
    fors(e, k2, "Nordlinjen Liv", "NL-204 377", "Livförsäkring", -400, 4680, 1000)
    f3 = fors(e, k3, "Tallvik Pension", "TP-771300", "Tjänstepension", -700, 612000, 300,
              kapital=340000000, kapital_bps=30)
    f4 = fors(e, k3, "Granit Försäkring", "GF-3301", "Företagspaket", -290, 148000, 1100, 1, False)
    fors(a, k4, "Tallvik Pension", "TP-771844", "Tjänstepension", -500, 1485000, 275, kapital=510000000, kapital_bps=30)
    fors(a, k4, "Kustskydd Sak", "KS 90-4410", "Cyber", -353, 42000, 1250, 1, False)
    fors(a, k5, "Nordlinjen Liv", "NL-198 002", "Privat pension", -2000, 0, 0, kapital=189000000, kapital_bps=45)

    for vem, k, fr, ti in [(e, k1, -330, 35), (e, k2, -200, 165), (e, k3, -400, -35), (a, k4, -90, 275)]:
        t.ny_fullmakt(vem, k, "Inhämta uppgifter om pension och försäkring", dag(fr), dag(ti))

    # En klar rådgivning och ett utkast
    r = t.ny_radgivning(e, k2)
    d = t.radgivning(e, r)
    t.spara_radgivning(e, r, d["data"] | {
        "motesdag": dag(-6), "forkop_dag": dag(-9), "analys": "Rådgivning på ett begränsat urval av försäkringsgivare",
        "ersattning": "Provision från försäkringsgivaren: 2,5 % av inbetald premie och 0,35 % av kapitalet per år.",
        "bakgrund": "Johan planerar pension vid 65 och vill se över risken i sitt pensionssparande.",
        "placering": True, "syfte": "Komplettera allmän pension från 65 års ålder.",
        "kunskap": "Har sparat i aktiefonder i över 15 år och förstår att värdet kan minska.", "risk": "Medel",
        "horisont": "5–10 år", "hallbarhet": "Vill undvika fossil energi, i övrigt inga krav.",
        "behov": [{"omrade": "Privat pension", "beskrivning": "Lägre risk när pensionen närmar sig."},
                  {"omrade": "Livförsäkring", "beskrivning": "Sambon ska kunna bo kvar vid dödsfall."}],
        "rad": [{"atgard": "Ändra", "omrade": "Privat pension", "bolag": "Tallvik Pension",
                 "produkt": "Generationsfond", "premie": 36000,
                 "motivering": "Trappar ned aktieandelen stegvis och passar risktolerans och tidshorisont."},
                {"atgard": "Behåll", "omrade": "Livförsäkring", "bolag": "Nordlinjen Liv", "produkt": "", "premie": 4680,
                 "motivering": "Beloppet täcker bolånet och ger sambon ekonomiskt utrymme."}],
        "kundens_beslut": "Följer rådet"}, d["version"])
    t.las_radgivning(e, r)
    t.ny_radgivning(e, k1)

    # Pågående upphandling
    u = t.ny_upphandling(e, k3, "Företagspaket", "Bygg med egen maskinpark och 14 anställda.",
                         ["Ansvar 20 mkr", "Maskiner på arbetsplats", "Avbrott 24 månader", "Rättsskydd"])
    t.ny_offert(e, u, B["Granit Försäkring"], 15450000, 2000000, 1100,
                ["Ansvar 20 mkr", "Maskiner på arbetsplats", "Rättsskydd"], "Avbrott begränsat till 12 månader", dag(30))
    t.ny_offert(e, u, B["Kustskydd Sak"], 13980000, 1500000, 900,
                ["Ansvar 20 mkr", "Maskiner på arbetsplats", "Avbrott 24 månader", "Rättsskydd"],
                "Stöldskydd kräver låst uppställning", dag(21))

    # Avräkningar för tre månader, med ett saknat, ett för lågt och ett okänt belopp
    man = manader(dag(-92), idag.isoformat())[-4:-1]
    alla = t.forsakringar(a)
    for bolag, bid in B.items():
        for i, m in enumerate(man):
            rader = []
            for f in alla:
                if f["bolag"] != bolag:
                    continue
                b = forvantad_provision([f], None, m)
                if not b or f["nummer"] == "NL-204 377":
                    continue
                if f["nummer"] == "TP-771300" and i:
                    b = b * 70 // 100
                rader.append(f"{f['nummer'].replace(' ', '')};{b / 100:.2f}".replace(".", ","))
            if bolag == "Tallvik Pension" and i == 2:
                rader.append("TP-999105;412,00")
            if rader:
                t.importera_provision(a, bid, m, f"{bolag.split()[0].lower()}-{m}.csv",
                                      ("Försäkringsnr;Belopp\n" + "\n".join(rader)).encode(), "Försäkringsnr", "Belopp")

    t.nytt_klagomal(e, k3, dag(-11), "Kunden anser att förändringen av premien inte förklarades vid förnyelsen.")
    t.ny_skada(e, f4, dag(-24), "Vattenskada i förråd efter läckande ledning.", "GF-SK-1180", 8500000)
    t.ny_utbildning(a, a["id"], f"{idag.year}-01-08", "Penningtvätt och kundkännedom", 240)
    t.ny_utbildning(a, eid, f"{idag.year}-01-08", "Nyheter inom tjänstepension", 390)
    t.ny_uppgift(e, "Ring om flytt av gammal tjänstepension", dag(2), k1)
