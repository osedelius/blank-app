"""Påhittad byrå att prova systemet med. Bolag, personer och villkor finns inte på riktigt."""
from datetime import date, timedelta

from . import avstamning, mislife, personal, testbolag, tjanst as t, xmlbas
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


# Påhittade fonder. ISIN-koderna börjar på XX, som inte är något land.
GLOBAL = ("Nordlinjen Global Index", "Fond", "XX0000000101", 0.6, 0.2, 0.34)
SVERIGE = ("Nordlinjen Sverige", "Fond", "XX0000000119", 0.25, 0.85, 0.21)
RANTA = ("Nordlinjen Kort ränta", "Fond", "XX0000000127", 0.15, 0.3, 0.04)
MAKE, SAMBO = "Make/Maka/Registrerad partner", "Sambo"


def testbestand() -> dict[str, list]:
    """Vad låtsasbolaget svarar: ändrat värde på en känd försäkring och en som kunden inte har berättat om."""
    asa, johan = (pnr("19810412"), "Åsa Testholm"), (pnr("19660923"), "Johan Provberg")
    bygg, kod = ("16" + org(101), "Exempelbyggarna i Umeå AB"), ("16" + org(102), "Fiktiva Kodverket AB")
    konsult = ("16" + org(103), "Påhittade Konsulterna AB")
    return {
        asa[0]: [dict(nr="NL-204118", forsakrad=asa, tagare=asa, premie=2000, kapital=431250,
                      produkt="Privat pension fond", tjanst=False,
                      pension={"ar": 10, "till": MAKE, "innehav": [GLOBAL, SVERIGE, RANTA]}),
                 dict(nr="NL-311906", forsakrad=asa, tagare=kod, premie=0, kapital=186400,
                      produkt="Tjänstepension från tidigare arbetsgivare", tjanst=True,
                      pension={"ar": 20, "innehav": [], "garanti": 0.7})],
        johan[0]: [dict(nr="NL-204377", forsakrad=johan, tagare=johan, premie=390, kapital=0, produkt="Livförsäkring",
                        tjanst=False, dod={"namn": "Livförsäkring", "kapital": 600000, "till": SAMBO}),
                   dict(nr="NL-310550", forsakrad=johan, tagare=konsult, premie=5400, kapital=1640000,
                        produkt="Tjänstepension med sjukförsäkring", tjanst=True,
                        pension={"ar": 20, "till": SAMBO, "innehav": [GLOBAL, SVERIGE, RANTA]},
                        sjuk=[(90, 270, 9500), (360, None, 21500)],
                        dod={"namn": "Familjeskydd", "basbelopp": 6, "manad": 9800, "ar": 5, "till": SAMBO})],
        konsult[0]: [dict(nr=nr, forsakrad=(pnr(d), n), tagare=konsult, premie=p, kapital=k, tjanst=True,
                          produkt="Tjänstepension", pension={"ar": 20, "till": MAKE, "innehav": [GLOBAL, RANTA]},
                          sjuk=[(90, None, s)])
                     for nr, d, n, p, k, s in [
                         ("NL-311201", "19750820", "Vera Provlind", 2340, 512000, 5400),
                         ("NL-311202", "19830314", "Nils Exempelsson", 1890, 268000, 4300),
                         ("NL-311203", "19900702", "Maja Testdal", 1710, 121000, 3900),
                         ("NL-311204", "19690505", "Olle Fiktivberg", 2070, 640000, 4800),
                         ("NL-311205", "19881121", "Tuva Modellgren", 1845, 154000, 4200)]],
        bygg[0]: [dict(nr=f"NL-4400{i}", forsakrad=(pnr(d), n), tagare=bygg, premie=p, kapital=k,
                       produkt="Tjänstepension", tjanst=True,
                       pension={"ar": 15, "till": MAKE, "innehav": [GLOBAL, RANTA]}, sjuk=[(90, None, s)])
                  for i, (d, n, p, k, s) in enumerate([("19870611", "Sam Testberg", 2450, 214000, 4100),
                                                       ("19790228", "Kim Provstedt", 3100, 398500, 5200)], 1)],
    }


def _tallvik() -> dict[str, list]:
    johan = (pnr("19660923"), "Johan Provberg")
    fonder = [("Tallvik Generation 1965", "Fond", "XX0000000205", 0.7, 0.45, 0.52),
              ("Tallvik Tillväxtmarknad", "Fond", "XX0000000213", 0.3, 1.25, -0.06)]
    return {johan[0]: [dict(nr="TP-550921", forsakrad=johan, tagare=johan, premie=3000, kapital=1280000,
                            produkt="Privat pension", tjanst=False, pension={"ar": 10, "till": SAMBO, "innehav": fonder})]}


def _las_in(anv, bolag: str, orgnr: str, bestand: dict, idnr: str) -> None:
    fraga = xmlbas.las(mislife.fraga(org(900), orgnr, [idnr]))
    t.las_in_mis(anv, mislife.som_xml(testbolag.bestand(fraga, orgnr, bestand, bolag)), skarpt=True, bara={idnr})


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

    k6 = kund(e, "foretag", "Påhittade Konsulterna AB", org(103),
              {"anstallda": 7, "omsattning": 14200000, "kollektivavtal": False, "styrelse": False},
              foretradare="Vera Provlind, vd")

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

    for vem, k, fr, ti in [(e, k1, -330, 35), (e, k2, -200, 165), (e, k3, -400, -35), (a, k4, -90, 275), (e, k6, -60, 305)]:
        t.ny_fullmakt(vem, k, "Inhämta uppgifter om pension och försäkring", dag(fr), dag(ti))

    # Johans uppgifter är redan hämtade från bolagen, så att prognoserna har något att visa
    _las_in(e, testbolag.NAMN, org(910), testbestand(), pnr("19660923"))
    _las_in(e, "Tallvik Pension", org(911), _tallvik(), pnr("19660923"))

    # Konsulterna har skickat två personalrapporter. Den senaste avviker från bolagets uppgifter på fyra sätt.
    _las_in(e, testbolag.NAMN, org(910), testbestand(), org(103))
    avstamning.spara_regel(e, k6, 4.5, 30, 25, 66)
    folk = [("19660923", "Johan", "Provberg", "2009-02-01", 58250), ("19750820", "Vera", "Provlind", "2015-01-01", 52000),
            ("19830314", "Nils", "Exempelsson", "2018-08-15", 42000), ("19900702", "Maja", "Testdal", "2021-03-01", 38000),
            ("19690505", "Olle", "Fiktivberg", "2012-05-01", 46000)]
    senare = [x if x[1] != "Nils" else (*x[:4], 47500) for x in folk if x[1] != "Olle"] + [
        ("19950227", "Ines", "Påhittsson", dag(-20), 39500)]
    for n, lista in [(-36, folk), (-3, senare)]:
        rader = ["Personnummer;Förnamn;Efternamn;Anställningsdatum;Månadslön"] + [
            f"{pnr(d)};{f};{s};{fr};{lon}" for d, f, s, fr, lon in lista]
        fil = "\n".join(rader).encode()
        avstamning.las_in_rapport(e, k6, f"personal-{dag(n)}.csv", fil,
                                  personal.gissa(rader[0].split(";")), dag(n), skarpt=True)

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
