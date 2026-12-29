from datetime import date

import streamlit as st

from .. import regler, tjanst as t, ui


def visa(anv):
    st.title("Att göra")
    alla = t.att_gora(anv)
    d = t.idag()
    sena = [x for x in alla if x["senast"] < d]
    vecka = [x for x in alla if d <= x["senast"] <= t.om_dagar(7)]
    senare = [x for x in alla if x["senast"] > t.om_dagar(7)]
    fornyas = t.fornyelser(anv)

    a, b, c, e = st.columns(4)
    a.metric("Försenat", len(sena), border=True)
    b.metric("Inom 7 dagar", len(vecka), border=True)
    c.metric("Förnyelser inom 90 dagar", len(fornyas), border=True)
    e.metric("Premie som ska förnyas", regler.kr(sum(f["premie"] for f in fornyas)), border=True)

    typer = sorted({x["typ"] for x in alla})
    val = st.pills("Visa", typer, selection_mode="multi", label_visibility="collapsed") if typer else []
    if not alla:
        st.info("Inget väntar på dig. Nya förnyelser, frister och uppgifter visas här automatiskt.")
    for rubrik, grupp in [("Försenat", sena), ("Inom 7 dagar", vecka), ("Senare", senare)]:
        grupp = [x for x in grupp if not val or x["typ"] in val]
        if grupp:
            st.subheader(rubrik)
        for i, x in enumerate(grupp):
            with st.container(border=True):
                a, b, c, k = st.columns([1.3, 5, 1.6, 1.5], vertical_alignment="center")
                a.markdown(f"**{x['typ']}**")
                b.markdown((f"**{x['kund']}**  \n" if x["kund"] else "") + x["text"])
                c.markdown(ui.frist(x["senast"]), help=x["senast"])
                nyckel = f"{rubrik}{i}{x['typ']}{x['kund_id']}"
                if x.get("uppgift_id"):
                    if k.button("Markera klar", key=nyckel, width="stretch"):
                        t.klar_uppgift(anv, x["uppgift_id"])
                        ui.klart("Uppgiften är klar")
                elif x.get("radgivning_id"):
                    if k.button("Öppna", key=nyckel, width="stretch"):
                        ui.oppna_radgivning(x["radgivning_id"])
                elif x.get("personal"):
                    if k.button("Öppna", key=nyckel, width="stretch"):
                        ui.oppna_personal(x["kund_id"])
                elif k.button("Öppna kund", key=nyckel, width="stretch"):
                    ui.oppna_kund(x["kund_id"])

    with st.expander("Lägg till en egen uppgift", icon=":material/add:"):
        with st.form("ny_uppgift", clear_on_submit=True, border=False):
            text = st.text_input("Vad ska göras?")
            a, b = st.columns(2)
            with a:
                kid = ui.kundval(anv, "uppg_kund")
            senast = b.date_input("Senast", date.today())
            if st.form_submit_button("Spara uppgift", type="primary"):
                with ui.fangar_fel():
                    t.ny_uppgift(anv, text, senast.isoformat(), kid)
                    ui.klart("Uppgiften är sparad")
