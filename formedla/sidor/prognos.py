"""Prognoser och kapital. Allt räknas ur de uppgifter bolagen har lämnat i MIS Life."""
import math
from collections import Counter
from datetime import date

import streamlit as st

from .. import diagram, prognos as p, tjanst as t, ui
from ..regler import kr

LIVGRENAR = {"Livförsäkring", "Sjuk- och inkomst", "Privat pension", "Tjänstepension", "Kapitalförsäkring",
             "Grupplivförsäkring", "Olycksfall"}


def visa(anv):
    st.title("Prognoser")
    alla = {k["id"]: k for k in t.kunder(anv)}
    if not alla:
        return st.info("Lägg till en kund och hämta försäkringarna under Administration först.")
    val = st.session_state.get("prognos_kund")
    a, b = st.columns(2)
    kid = a.selectbox("Kund", alla, list(alla).index(val) if val in alla else None,
                      lambda i: f"{alla[i]['namn']} ({alla[i]['idnr']})", placeholder="Välj kund")
    st.session_state["prognos_kund"] = kid
    if not kid:
        return st.info("Välj en kund för att se pension, ersättning vid sjukdom, skydd för efterlevande och kapital.")
    u = t.prognosunderlag(anv, kid)
    if u["kund"]["typ"] == "foretag" and u["personer"]:
        person = b.selectbox("Försäkrad", u["personer"], format_func=u["personer"].get, key=f"pperson{kid}")
        u = t.prognosunderlag(anv, kid, person)

    fors = [f for f in u["forsakringar"] if p.har_underlag(f)]
    _om_underlaget(u, fors)
    egna = [f for f in (u["egna"] if u["kund"]["typ"] == "foretag" else
                        {f["id"]: f for f in [*u["forsakringar"], *u["egna"]]}.values()) if p.har_underlag(f)]
    if not egna and not fors:
        st.info("Det finns inga uppgifter från bolagen att räkna på. Fråga bolagen eller läs in en MIS Life-fil.")
        if st.button("Hämta uppgifter", type="primary"):
            st.switch_page(ui.SIDOR["administration"])
        return
    flikar = st.tabs(["Pension", "Sjukdom", "Efterlevande", "Kapital"])
    with flikar[3]:
        _kapital(egna, u["kund"]["typ"] == "foretag")
    for flik, visa_del in zip(flikar, (_pension, _sjuk, _efterlevande)):
        with flik:
            if not fors:
                st.info("Ingen försäkrad person framgår av uppgifterna.")
            elif not u["fodd"]:
                st.info("Födelsedatum saknas, så prognosen går inte att räkna fram.")
            else:
                visa_del(u, fors)


def _om_underlaget(u, fors):
    if fors:
        dagar = sorted(f["detaljer"]["uppdaterad"] for f in fors)
        st.caption(f"Bygger på {len(fors)} {'försäkring' if len(fors) == 1 else 'försäkringar'} från MIS Life, "
                   f"uppdaterade {dagar[0]}" + (f" till {dagar[-1]}" if dagar[-1] != dagar[0] else "") +
                   ". Belopp före skatt. Allmän pension och ersättning från Försäkringskassan ingår inte.")
    alla = {f["id"]: f for f in [*u["forsakringar"], *u["egna"]]}.values()
    utan = [f for f in alla if not p.har_underlag(f) and f["gren"] in LIVGRENAR]
    if utan:
        st.warning("Räknas inte med, eftersom uppgifter från bolaget saknas eller är för gamla: " +
                   ", ".join(p.namn(f) for f in utan) + ".", icon=":material/info:")
    if u["andras"]:
        st.caption("Gäller någon annan försäkrad och ingår bara under Kapital: " +
                   ", ".join(f"{p.namn(f)} ({f['detaljer']['forsakrad']})" for f in u["andras"]) + ".")


def _noter(noter, fors):
    alla = [*noter, *(f"{p.namn(f)}: {v}." for f in fors for v in f["detaljer"].get("varningar", []))]
    if alla:
        with st.expander(f"Att kontrollera ({len(alla)})", icon=":material/info:", expanded=True):
            for n in alla:
                st.markdown(f"- {n}")


def _ar(f_dag, d) -> float:
    return p.alder(f_dag, d) / 12


def _aldertext(f_dag, d) -> str:
    ar, man = divmod(p.alder(f_dag, d), 12)
    return f"{ar} år" + (f" {man} mån" if man else "")


def _dec(v) -> str:
    return f"{v:.2f}".replace(".", ",")


# --- Pension ----------------------------------------------------------------------
def _pension(u, fors):
    f_dag, dag = u["fodd"], date.today()
    underlag = st.segmented_control("Underlag", list(p.UNDERLAG), default=p.FORTSATT, required=True, key="punderlag",
                                    help="Finns inte det valda underlaget används ett som bygger på färre premier.")
    r = p.pension(fors, f_dag, underlag, dag)
    if r["lopande"]:
        start = Counter(p.alder(f_dag, x["fran"]) for x in r["lopande"]).most_common(1)[0][0]
        start = max(start, p.alder(f_dag, dag))
        kol = st.columns(4)
        for k, m in zip(kol, (start, start + 120, start + 240)):
            k.metric(f"Per månad vid {m // 12} år", kr(p.summa(r["lopande"], p.plus(f_dag, p.manader(m)))), border=True)
        inkomst = u["profil"].get("inkomst")
        forsta = p.summa(r["lopande"], p.plus(f_dag, p.manader(start)))
        kol[3].metric("Andel av inkomsten", f"{forsta * 12 / inkomst:.0f} %" if inkomst else "–",
                      border=True, help=f"Vid {start // 12} år. Inkomsten hämtas från kundkortet. Allmän pension tillkommer.")
        lo = math.floor(min(_ar(f_dag, max(x["fran"], dag)) for x in r["lopande"]))
        hi = 95 if any(x["till"] is None for x in r["lopande"]) else math.ceil(
            max(_ar(f_dag, x["till"]) for x in r["lopande"])) + 1
        st.altair_chart(diagram.staplat([{
            "namn": x["namn"], "x0": _ar(f_dag, x["fran"]), "x1": _ar(f_dag, x["till"]) if x["till"] else 200,
            "manad": x["manad"], "nar": f"{_aldertext(f_dag, x['fran'])} till " +
            (_aldertext(f_dag, x["till"]) if x["till"] else "livsvarigt")} for x in r["lopande"]], "Ålder", (lo, max(hi, lo + 5))),
            width="stretch")
        ui.tabell([x | {"start": _aldertext(f_dag, x["fran"]),
                        "slut": _aldertext(f_dag, x["till"]) if x["till"] else "Livsvarigt"} for x in r["lopande"]],
                  {"namn": "Försäkring", "start": "Från", "slut": "Till", "manad": "Per månad",
                   "garanterat": "Varav garanterat", "underlag": "Underlag"}, ("manad", "garanterat"))
    else:
        st.info("Bolagen har inte lämnat någon löpande pensionsprognos.")
    if r["engang"]:
        st.markdown("**Engångsbelopp**")
        ui.tabell([x | {"start": _aldertext(f_dag, x["fran"])} for x in r["engang"]],
                  {"namn": "Försäkring", "start": "Vid", "belopp": "Belopp", "underlag": "Underlag"}, ("belopp",))
    _noter(r["noter"], fors)
    _simulering(u, fors, r["lopande"])


def _simulering(u, fors, bolagens):
    f_dag, dag, nyckel = u["fodd"], date.today(), u["person"]
    st.subheader("Simulera")
    hinder = {f["id"]: p.simulerbar(f, dag) for f in fors}
    med = [f for f in fors if hinder[f["id"]] is None]
    kvar = [f for f in fors if hinder[f["id"]] and hinder[f["id"]] != "har ingen pensionsdel"]
    if not med:
        return st.info("Ingen försäkring går att simulera. " + " ".join(f"{p.namn(f)} {hinder[f['id']]}." for f in kvar))
    nu_alder = p.alder(f_dag, dag) // 12
    ids = {f["id"] for f in med}
    egna = [x for x in bolagens if x["id"] in ids]
    std_start = Counter(p.alder(f_dag, x["fran"]) // 12 for x in egna).most_common(1)[0][0] if egna else 65
    # Varje försäkring behåller sin egen utbetalningstid tills användaren väljer en gemensam.
    egen_tid = {x["id"]: max(5, round((p.alder(f_dag, x["till"]) - p.alder(f_dag, x["fran"])) / 12))
                for x in egna if x["till"]}
    val = [0, 5, 10, 15, 20, 25, 30]
    lagst = max(55, nu_alder)
    k = p.kapital(med)
    std_avgift = round(k["avgift"], 2) if k["avgift"] is not None else 0.5
    premie = sum(f["detaljer"]["arspremie"] or 0 for f in med)

    a, b, c = st.columns(3)
    uttag = a.slider("Ta ut från ålder", lagst, max(75, lagst + 1), min(max(std_start, lagst), max(75, lagst + 1)),
                     key=f"su{nyckel}")
    ar = b.selectbox("Betala ut under", val, format_func=lambda v: f"{v} år" if v else "Som i bolagens prognos",
                     key=f"sa{nyckel}", help="Saknar bolagets prognos en slutdag räknas utbetalningen på 20 år.")
    fortsatt = c.toggle(f"Fortsätt betala {kr(round(premie / 12))} per månad", premie > 0, disabled=not premie,
                        key=f"sp{nyckel}")
    a, b, c, d = st.columns(4)
    extra = a.number_input("Extra per månad (kr)", 0, 1_000_000, step=500, key=f"se{nyckel}")
    engang = b.number_input("Engångsinsättning (kr)", 0, 100_000_000, step=10_000, key=f"si{nyckel}")
    avk = c.number_input("Avkastning per år (%)", -5.0, 12.0, 1.9, 0.1, key=f"sr{nyckel}",
                         help="Utöver löneökningar. 1,9 % är antagandet i Pensionsmyndighetens standard för "
                              "pensionsprognoser från mars 2022, före avgifter och skatt.")
    avg = d.number_input("Avgift per år (%)", 0.0, 5.0, std_avgift, 0.05, key=f"sf{nyckel}",
                         help="Fondavgift enligt bolagen, viktad efter innehav, om den finns. Annars 0,5 %. "
                              "Lägg till försäkringsavgift och avkastningsskatt om du vill ha med dem.")
    start = p.plus(f_dag, p.manader(uttag * 12))
    delar = [(p.kapital_nu([f], dag), (f["detaljer"]["arspremie"] or 0) if fortsatt else 0,
              ar or egen_tid.get(f["id"], 20)) for f in med]
    if extra or engang:
        delar.append((engang * 100, extra * 1200, ar or 20))

    def sim(diff):
        return [p.simulera(kap, insatt, dag, start, tid, avk + diff, avg) for kap, insatt, tid in delar]

    lag, bas, hog = sim(-2), sim(0), sim(2)
    forst = bas[0]["fran"]
    ovriga = [x for x in bolagens if x["id"] not in ids]

    def totalt(s, d_):
        return p.summa([*ovriga, *s], d_)

    fore = p.summa(bolagens, forst)
    a, b, c = st.columns(3)
    a.metric(f"Per månad vid {uttag} år", kr(totalt(bas, forst)), border=True,
             delta=f"{kr(totalt(bas, forst) - fore)} mot bolagens prognos" if fore else None)
    b.metric("Spann", f"{kr(totalt(lag, forst))[:-3]}–{kr(totalt(hog, forst))}", border=True,
             help="Om avkastningen blir 2 procentenheter lägre eller högre per år.")
    c.metric(f"Kapital vid {uttag} år", kr(sum(x["kapital"] for x in bas)), border=True)

    dagar = [x[n] for x in [*bolagens, *bas] for n in ("fran", "till") if x[n]]
    lo = max(nu_alder, math.floor(min(_ar(f_dag, d_) for d_ in dagar)) - 1)
    hi = 95 if any(x["till"] is None for x in bolagens) else math.ceil(max(_ar(f_dag, d_) for d_ in dagar)) + 1
    st.altair_chart(diagram.jamforelse([{
        "x": x, "sim": totalt(bas, d_), "lag": totalt(lag, d_), "hog": totalt(hog, d_), "bolag": p.summa(bolagens, d_)}
        for x in [lo + i / 4 for i in range((hi - lo) * 4 + 1)] if (d_ := p.plus(f_dag, p.manader(round(x * 12))))],
        (lo, hi)), width="stretch")
    st.caption("Förenklad beräkning i dagens lönenivå. Hela premien antas gå till sparande. Arvsvinster, garantier och "
               "premieavgifter räknas inte med. Det är ingen utfästelse från bolagen.")
    if kvar:
        st.caption("Bolagets prognos används för: " + ", ".join(f"{p.namn(f)} ({hinder[f['id']]})" for f in kvar) + ".")


# --- Sjukdom ----------------------------------------------------------------------
def _sjuk(u, fors):
    dag, inkomst = date.today(), u["profil"].get("inkomst")
    r = p.sjuk(fors, u["fodd"], dag)
    if r["rorlig"]:
        n = st.number_input("Rörlig karens upphör efter (månader)", 1, 60, 12, key="srorlig",
                            help="Vissa försäkringar börjar eller slutar betala när Försäkringskassan ändrar ersättningen.")
        r = p.sjuk(fors, u["fodd"], dag, n)
    st.write("Om kunden blir helt sjukskriven i dag betalar försäkringarna:")
    a, b, c = st.columns(3)
    for kol, m in zip((a, b, c), (4, 12, 24)):
        v = p.summa(r["lopande"], p.plus(dag, p.manader(m)))
        kol.metric(f"Per månad efter {m} månader", kr(v), border=True,
                   delta=f"{v * 12 / inkomst:.0f} % av inkomsten" if inkomst and v else None, delta_color="off",
                   delta_arrow="off")
    if r["lopande"]:
        def man(d):
            return (d - dag).days / 30.4375

        st.altair_chart(diagram.staplat([{
            "namn": x["namn"], "x0": man(x["fran"]), "x1": man(x["till"]) if x["till"] else 9999, "manad": x["manad"],
            "nar": f"{_dagtext(x['fran'], dag)} till {x['till'] or 'tills vidare'}"} for x in r["lopande"]],
            "Månader från första sjukdagen", (0, 36),
            ("Inkomst i dag", round(inkomst * 100 / 12)) if inkomst else None), width="stretch")
        ui.tabell([x | {"start": _dagtext(x["fran"], dag), "slut": x["till"].isoformat() if x["till"] else "Tills vidare"}
                   for x in r["lopande"]],
                  {"namn": "Försäkring", "start": "Börjar", "slut": "Slutar senast", "manad": "Per månad"}, ("manad",))
    else:
        st.info("Ingen av försäkringarna ger månadsersättning vid sjukdom.")
    if r["engang"]:
        st.markdown("**Vid särskilda händelser**")
        ui.tabell(r["engang"], {"namn": "Försäkring", "nar": "När", "vad": "Typ", "belopp": "Högst", "form": "Form"},
                  ("belopp",))
    if r["premiebefrielse"]:
        st.write("Premiebefrielse finns i " + ", ".join(r["premiebefrielse"]) + ".")
    _noter(r["noter"], fors)


def _dagtext(d, dag) -> str:
    return f"Dag {(d - dag).days + 1}"


# --- Efterlevande -----------------------------------------------------------------
def _efterlevande(u, fors):
    dag, skulder = date.today(), u["profil"].get("skulder")
    r = p.efterlevande(fors, u["fodd"], dag)
    ar = 5
    if r["skydd"]:
        ar = st.select_slider("Fördela pensionskapitalet på (år)", [5, 10, 15, 20], 5, key="eskydd",
                              help="MIS Life säger inte hur länge återbetalningsskyddet betalas ut. Kontrollera villkoren.")
    lop = r["lopande"] + [{"namn": f"{x['namn']}, Återbetalningsskydd", "fran": dag, "till": p.plus(dag, p.manader(ar * 12)),
                           "manad": round(x["belopp"] / (ar * 12)), "mottagare": x["till"]} for x in r["skydd"]]
    engang = sum(x["belopp"] for x in r["engang"])
    st.write("Om kunden avlider i dag betalar försäkringarna:")
    a, b, c = st.columns(3)
    a.metric("Engångsbelopp", kr(engang), border=True,
             delta=f"{kr(engang - skulder * 100)} efter lån på {kr(skulder * 100)}" if skulder else None,
             delta_color="off", delta_arrow="off")
    b.metric("Pensionskapital till efterlevande", kr(sum(x["belopp"] for x in r["skydd"])), border=True)
    c.metric("Per månad första året", kr(p.summa(lop, dag)), border=True)
    if lop:
        st.altair_chart(diagram.staplat([{
            "namn": x["namn"], "x0": (x["fran"] - dag).days / 365.25, "x1": (x["till"] - dag).days / 365.25 if x["till"]
            else 999, "manad": x["manad"], "nar": f"Till {x['till'] or 'tills vidare'}"} for x in lop],
            "År efter dödsfallet", (0, 20)), width="stretch")
    tabell = [x | {"form": "Engångsbelopp"} for x in r["engang"]] + [
        {"namn": x["namn"], "vad": "", "belopp": x["manad"], "till": x["mottagare"],
         "form": f"Per månad till {x['till'] or 'tills vidare'}"} for x in lop]
    if tabell:
        ui.tabell(tabell, {"namn": "Försäkring", "vad": "Typ", "belopp": "Belopp", "form": "Betalas ut",
                           "till": "Första förmånstagare"}, ("belopp",))
    else:
        st.info("Ingen av försäkringarna betalar ut något vid dödsfall.")
    if r["utan"]:
        st.warning("Pensionskapital utan återbetalningsskydd går inte till efterlevande: " +
                   ", ".join(f"{x['namn']} ({kr(x['belopp'])})" for x in r["utan"]) + ".", icon=":material/info:")
    _noter(r["noter"], fors)


# --- Kapital ----------------------------------------------------------------------
def _kapital(fors, foretag):
    r = p.kapital(fors)
    if not r["rader"]:
        return st.info("Bolagen har inte redovisat något kapital.")
    if foretag:
        st.write("Allt kapital i företagets försäkringar, för alla försäkrade.")
    a, b, c = st.columns(3)
    a.metric("Kapital", kr(r["total"]), border=True)
    b.metric("Genomsnittlig fondavgift", f"{_dec(r['avgift'])} %" if r["avgift"] is not None else "–", border=True,
             help=f"Viktad efter värde. Avgiften är känd för {r['avgift_tackning']:.0f} % av kapitalet.")
    c.metric("Går att flytta", kr(r["flyttbart"]), border=True,
             help=f"Framgår inte för {r['flytt_okand']} av kapitaldelarna." if r["flytt_okand"] else
             "Enligt bolagen. Flyttavgift kan tillkomma.")
    ihop: dict = {}
    for x in r["rader"]:
        y = ihop.setdefault(x["isin"] or (x["namn"], x["forsakring"]), x | {"varde": 0, "andel": 0})
        y["varde"] += x["varde"]
        y["andel"] += x["andel"]
    topp = sorted(ihop.values(), key=lambda x: -x["varde"])
    for i, x in enumerate(topp):  # samma namn i olika försäkringar ska inte bli en stapel
        if sum(y["namn"] == x["namn"] for y in topp) > 1:
            topp[i] = x | {"namn": f"{x['namn']}, {x['isin'] or x['forsakring']}"}
    if len(topp) > 12:
        topp = topp[:11] + [{"namn": f"Övriga {len(topp) - 11}", "varde": sum(x["varde"] for x in topp[11:]),
                             "andel": sum(x["andel"] for x in topp[11:])}]
    st.altair_chart(diagram.staplar(topp), width="stretch")
    ui.tabell([x | {"andel": f"{x['andel']:.1f} %".replace(".", ","),
                    "avgift": f"{_dec(x['avgift'])} %" if x["avgift"] is not None else ""} for x in r["rader"]],
              {"namn": "Innehav", "forsakring": "Försäkring", "forvaltning": "Förvaltning", "isin": "ISIN",
               "varde": "Värde", "andel": "Andel", "utveckling": "Värdeförändring", "avgift": "Avgift", "datum": "Datum"},
              ("varde", "utveckling"))
    _noter([], fors)
