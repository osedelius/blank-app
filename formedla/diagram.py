"""Diagram. Färgordningen är kontrollerad för färgblindhet och ska inte kastas om."""
import altair as alt
import pandas as pd

from .regler import kr

FARGER = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"]
YTA, TEXT, SVAG, NAT = "#FFFFFF", "#1B2622", "#5C6964", "#E3E8E4"
_KR = 'replace(format(datum.value, ",.0f"), /,/g, "\u00a0")'


def _stil(d, hojd):
    return (d.properties(height=hojd).configure_view(stroke=None)
            .configure_axis(labelColor=SVAG, titleColor=SVAG, gridColor=NAT, domainColor=NAT, tickColor=NAT,
                            titleFontWeight="normal", labelFontSize=12, titleFontSize=12)
            .configure_legend(orient="top", title=None, labelColor=TEXT, labelFontSize=12, labelLimit=320, columns=1))


def _y(titel="Kronor per månad"):
    return alt.Axis(labelExpr=_KR, title=titel, tickCount=5, domain=False, ticks=False)


def staplat(rader: list[dict], xtitel: str, xgrans: tuple, linje: tuple[str, int] | None = None, hojd=300):
    """Belopp över tid. rader: namn, x0, x1, manad (öre), nar (text till rutan). linje: (namn, öre)."""
    ordning = list(dict.fromkeys(r["namn"] for r in rader))
    if len(ordning) > len(FARGER):  # fler färger går inte att skilja åt
        kvar = set(ordning[:len(FARGER) - 1])
        rader = [r | {"namn": r["namn"] if r["namn"] in kvar else "Övriga"} for r in rader]
        ordning = [n for n in ordning if n in kvar] + ["Övriga"]
    lo, hi = xgrans
    brytpunkter = sorted({lo, hi} | {x for r in rader for x in (r["x0"], r["x1"]) if lo < x < hi})
    ut = []
    for a, b in zip(brytpunkter, brytpunkter[1:]):
        bas = 0
        delar = [(n, sum(r["manad"] for r in rader if r["namn"] == n and r["x0"] <= a and r["x1"] >= b))
                 for n in ordning]
        total = sum(v for _, v in delar)
        for n, v in delar:
            if v:
                ut.append({"Försäkring": n, "x0": a, "x1": b, "y0": bas / 100, "y1": (bas + v) / 100,
                           "Per månad": kr(v), "Totalt": kr(total), "Period": next(
                               r["nar"] for r in rader if r["namn"] == n and r["x0"] <= a and r["x1"] >= b)})
                bas += v
    d = alt.Chart(pd.DataFrame(ut)).mark_rect(stroke=YTA, strokeWidth=1.5).encode(
        x=alt.X("x0:Q", scale=alt.Scale(domain=[lo, hi], nice=False),
                axis=alt.Axis(title=xtitel, grid=False, format="d", tickMinStep=1)),
        x2="x1:Q", y=alt.Y("y0:Q", axis=_y(), scale=alt.Scale(zero=True)), y2="y1:Q",
        color=alt.Color("Försäkring:N", sort=ordning, scale=alt.Scale(domain=ordning, range=FARGER[:len(ordning)]),
                        legend=alt.Legend() if len(ordning) > 1 else None),
        tooltip=["Försäkring", "Period", "Per månad", "Totalt"])
    if linje:
        data = pd.DataFrame([{"y": linje[1] / 100, "x": hi, "text": f"{linje[0]} {kr(linje[1])}"}])
        d += alt.Chart(data).mark_rule(strokeDash=[6, 4], strokeWidth=1.5, color=SVAG).encode(y="y:Q")
        d += alt.Chart(data).mark_text(align="right", baseline="bottom", dy=-4, color=TEXT, fontSize=12).encode(
            x="x:Q", y="y:Q", text="text:N")
    return _stil(d, hojd)


def jamforelse(rader: list[dict], xgrans: tuple, hojd=300):
    """Simulering med spann mot bolagens prognos. rader: x, sim, lag, hog, bolag (öre)."""
    df = pd.DataFrame([{"x": r["x"], **{n: r[n] / 100 for n in ("sim", "lag", "hog", "bolag")},
                        "Ålder": f"{r['x']:.0f} år", "Simulering": kr(r["sim"]), "Bolagens prognos": kr(r["bolag"]),
                        "Spann": f"{kr(r['lag'])} till {kr(r['hog'])}"} for r in rader])
    x = alt.X("x:Q", scale=alt.Scale(domain=list(xgrans), nice=False),
              axis=alt.Axis(title="Ålder", grid=False, format="d", tickMinStep=1))
    spann = alt.Chart(df).mark_area(interpolate="step-after", opacity=0.14, color=FARGER[0]).encode(
        x=x, y=alt.Y("lag:Q", axis=_y()), y2="hog:Q")
    lang = pd.concat([df.assign(Serie="Simulering", y=df["sim"]), df.assign(Serie="Bolagens prognos", y=df["bolag"])])
    linjer = alt.Chart(lang).mark_line(interpolate="step-after", strokeWidth=2).encode(
        x=x, y="y:Q", color=alt.Color("Serie:N", sort=["Simulering", "Bolagens prognos"], legend=alt.Legend(),
                                      scale=alt.Scale(domain=["Simulering", "Bolagens prognos"], range=FARGER[:2])))
    nara = alt.selection_point(nearest=True, on="pointerover", encodings=["x"], empty=False)
    peka = alt.Chart(df).mark_rule(color=SVAG, strokeWidth=1).encode(
        x=x, opacity=alt.condition(nara, alt.value(0.6), alt.value(0)),
        tooltip=["Ålder", "Simulering", "Spann", "Bolagens prognos"]).add_params(nara)
    return _stil(spann + linjer + peka, hojd)


def staplar(rader: list[dict]):
    """Liggande staplar. rader: namn, varde (öre), andel (procent)."""
    df = pd.DataFrame([{"Innehav": r["namn"], "v": r["varde"] / 100, "Värde": kr(r["varde"]),
                        "Andel": f"{r['andel']:.1f} %".replace(".", ",")} for r in rader])
    y = alt.Y("Innehav:N", sort=None, axis=alt.Axis(title=None, labelLimit=260, labelColor=TEXT, domain=False, ticks=False))
    topp = max(df["v"].max(), 1)
    bas = alt.Chart(df).encode(y=y, x=alt.X("v:Q", axis=None, scale=alt.Scale(domain=[min(df["v"].min(), 0), topp * 1.2])),
                               tooltip=["Innehav", "Värde", "Andel"])
    return _stil(bas.mark_bar(size=18, cornerRadiusEnd=4, color=FARGER[0]) +
                 bas.mark_text(align="left", dx=6, color=TEXT, fontSize=12).encode(text="Värde:N"), 34 * len(df) + 10)


def rapport(rader: list[tuple], typ: str, etikett: str, varde: str):
    """Diagram till en rapport. rader: (etikett, tal). typ: staplar eller linje."""
    df = pd.DataFrame([{"n": str(n), "v": float(v), "text": f"{v:,.0f}".replace(",", "\u00a0") if abs(v) >= 100
                        else f"{v:g}".replace(".", ",")} for n, v in rader])
    visa = [alt.Tooltip("n:N", title=etikett), alt.Tooltip("text:N", title=varde)]
    if typ == "linje":
        bas = alt.Chart(df).encode(x=alt.X("n:O", sort=None, axis=alt.Axis(title=None, labelAngle=0, labelOverlap=True)),
                                   y=alt.Y("v:Q", axis=_y(varde)), tooltip=visa)
        return _stil(bas.mark_line(strokeWidth=2, color=FARGER[0]) + bas.mark_point(size=70, filled=True, color=FARGER[0],
                                                                                 opacity=1), 280)
    y = alt.Y("n:N", sort=None, axis=alt.Axis(title=None, labelLimit=260, labelColor=TEXT, domain=False, ticks=False))
    lo, hi = min(df["v"].min(), 0), max(df["v"].max(), 0)
    luft = (hi - lo or 1) * 0.2
    bas = alt.Chart(df).encode(y=y, x=alt.X("v:Q", axis=None, scale=alt.Scale(domain=[lo - (luft if lo < 0 else 0),
                                                                                      hi + luft])), tooltip=visa)
    return _stil(bas.mark_bar(size=18, cornerRadiusEnd=4, color=FARGER[0]) +
                 bas.mark_text(align="left", dx=6, color=TEXT, fontSize=12).encode(
                     text="text:N", x=alt.X("etikett:Q")).transform_calculate(etikett="max(datum.v, 0)"),
                 34 * len(df) + 10)
