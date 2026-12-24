import hashlib
import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from samfakturering import importer
from samfakturering.documents import invoice_pdf, settlement_xlsx
from samfakturering.importer import DATES, FIELDS, FileError
from samfakturering.store import RuleError, Store
from samfakturering.values import is_blank, kr, to_ore, valid_bankgiro, valid_orgnr

st.set_page_config(page_title="Samfakturering", page_icon="🧾", layout="wide")
store = Store()
SAMPLES = Path(__file__).parent / "samples"
NUMERIC = ("amount", "vat_rate", "commission_pct", "commission_amount")


def flash(msg: str):
    st.session_state["flash"] = msg


def show_flash():
    if msg := st.session_state.pop("flash", None):
        st.success(msg)


def money_table(rows: list[dict], columns: dict[str, str], money: tuple = ()):
    df = pd.DataFrame([{label: (kr(r[k]) if k in money else r[k]) for k, label in columns.items()} for r in rows])
    st.dataframe(df, hide_index=True, width="stretch",
                 column_config={columns[k]: st.column_config.TextColumn(alignment="right") for k in money})


@st.cache_data(show_spinner="Läser filen …", max_entries=50)
def parse(name: str, data: bytes):
    return importer.read_file(name, data)


# ---------- Importera ----------

def rows_from_upload(name: str, data: bytes) -> list[dict]:
    """Visar en fils tolkning och returnerar dess rader."""
    key = hashlib.sha256(name.encode() + data).hexdigest()[:16]
    try:
        parsed = parse(name, data)
    except FileError as e:
        st.error(f"**{name}**: {e}")
        return []
    rows, skipped, incomplete = [dict(r) for r in parsed.rows], 0, False
    with st.expander(f"Tolkning av {name}", expanded=False):
        fallback = st.text_input("Försäkringsbolag när uppgiften saknas i filen", key=f"ins{key}")
        for ti, table in enumerate(parsed.tables):
            auto = importer.refine_mapping(importer.suggest_mapping(table.headers), table.headers, table.rows)
            st.caption(f"Kolumner i {table.name}. Ändra om något har kopplats fel.")
            mapping, cols = {}, st.columns(4)
            options = [None, *range(len(table.headers))]
            for fi, (f, label) in enumerate(FIELDS.items()):
                choice = cols[fi % 4].selectbox(
                    label, options, index=options.index(auto.get(f)), key=f"map{key}{ti}{f}",
                    format_func=lambda i, t=table: "–" if i is None else t.headers[i])
                if choice is not None:
                    mapping[f] = choice
            incomplete |= "amount" not in mapping
            got, n = importer.rows_from_table(table, mapping)
            rows += got
            skipped += n
    if incomplete:
        st.warning(f"**{name}**: ingen beloppskolumn hittades. Öppna tolkningen ovan och välj kolumn.")
    if skipped:
        st.caption(f"{name}: {skipped} summeringsrad(er) hoppades över.")
    if parsed.total is not None:
        total = sum(r["amount"] or 0 for r in rows)
        if total != parsed.total:
            st.warning(f"**{name}**: raderna summerar till {kr(to_ore(total))} kr men dokumentet anger "
                       f"{kr(to_ore(parsed.total))} kr att betala. Kontrollera raderna.")
    for r in rows:
        r["insurer"] = r["insurer"] or fallback
        r["source"] = name
    return rows


def page_import():
    st.title("Importera underlag")
    show_flash()
    nonce = st.session_state.setdefault("upload_nonce", 0)
    uploads = st.file_uploader("Premieunderlag från försäkringsbolagen", type=["pdf", "csv", "xlsx"],
                               accept_multiple_files=True, key=f"up{nonce}")
    a, b = st.columns(2)
    demo = a.toggle("Använd exempelfiler", key=f"demo{nonce}", help="Fyra påhittade filer: CSV, XLSX och två PDF.")
    manual = b.toggle("Lägg in rader för hand", key=f"man{nonce}")
    files = [(u.name, u.getvalue()) for u in uploads or []]
    if demo:
        files += [(p.name, p.read_bytes()) for p in sorted(SAMPLES.iterdir())]
    if not files and not manual:
        st.info("Ladda upp en eller flera filer. Du får granska och rätta alla rader innan de sparas.")
        return

    rows = [r for name, data in files for r in rows_from_upload(name, data)]
    dup = store.find_duplicates(rows)
    base = pd.DataFrame([{"include": not d, **{f: r[f] for f in FIELDS},
                          "note": "; ".join(x for x in ("Dubblett" if d else "", r["note"]) if x),
                          "source": r["source"]} for r, d in zip(rows, dup)],
                        columns=["include", *FIELDS, "note", "source"])
    for f in NUMERIC:
        base[f] = pd.to_numeric(base[f]).astype(float)
    for f in DATES:
        base[f] = pd.to_datetime(base[f])

    st.subheader("Granska rader")
    config = {f: st.column_config.TextColumn(label) for f, label in FIELDS.items()}
    config |= {f: st.column_config.DateColumn(FIELDS[f], format="YYYY-MM-DD") for f in DATES}
    config |= {f: st.column_config.NumberColumn(FIELDS[f], format="%.2f") for f in NUMERIC}
    config |= {"include": st.column_config.CheckboxColumn("Ta med", default=True),
               "amount": st.column_config.NumberColumn("Belopp", format="%.2f", help="Inklusive eventuell moms"),
               "note": st.column_config.TextColumn("Anmärkning", disabled=True),
               "source": st.column_config.TextColumn("Fil", disabled=True)}
    order = ["include", "note", "customer", "customer_orgnr", "insurer", "policy_no", "insurance_type", "amount",
             "commission_pct", "commission_amount", "vat_rate", "period_start", "period_end", "due_date",
             "reference", "address", "postal", "email", "currency", "source"]
    # Ny nyckel när underlaget ändras, så att gamla ändringar inte hamnar på fel rad
    digest = hashlib.sha256(base.to_csv().encode()).hexdigest()[:16]
    edited = st.data_editor(base, key=f"ed{nonce}{digest}", column_config=config, column_order=order,
                            num_rows="dynamic", hide_index=True, width="stretch")
    st.caption("Saknas provision används bolagets standardprovision från Inställningar. Saknas moms används 0 %.")

    chosen = [r for r in edited.to_dict("records") if r["include"] is True]
    errors, warnings, repeats = [], [], []
    dup_now = store.find_duplicates(chosen)     # kontrolleras om, eftersom raderna kan ha ändrats
    for n, r in enumerate(chosen, 1):
        who = "Rad utan kund" if is_blank(r["customer"]) else r["customer"]
        label = f"{who}, {r['policy_no']}" if not is_blank(r["policy_no"]) else f"{who} (vald rad {n})"
        errs, warns = importer.validate(r)
        if dup_now[n - 1]:
            repeats.append(label)
        errors += [f"{label}: {e}" for e in errs]
        warnings += [f"{label}: {w}" for w in warns]
    if errors:
        st.error("Rätta innan du sparar:\n\n" + "\n".join(f"- {e}" for e in errors))
    if repeats:
        st.warning("Finns redan i underlaget eller upprepas här. Bocka ur dem om de inte ska faktureras igen:\n\n"
                   + "\n".join(f"- {x}" for x in repeats))
    if warnings:
        with st.expander(f"{len(warnings)} att kontrollera"):
            st.markdown("\n".join(f"- {w}" for w in warnings))
    total = sum(to_ore(r["amount"]) for r in chosen if not is_blank(r["amount"]))
    st.markdown(f"**{len(chosen)} rader valda, {kr(total)} kr**")
    if st.button("Spara underlag", type="primary", disabled=bool(errors) or not chosen):
        n = store.add_items(chosen)
        st.session_state["upload_nonce"] += 1
        flash(f"{n} rader sparades. Gå till Fakturera för att skapa samfakturor.")
        st.rerun()


# ---------- Fakturera ----------

def page_invoice():
    st.title("Fakturera")
    show_flash()
    groups = store.open_groups()
    if not groups:
        st.info("Det finns inget ofakturerat underlag. Importera filer först.")
        return
    s = store.settings()
    ready = bool(s["name"] and s["bankgiro"])
    if not ready:
        st.warning("Fyll i företagsnamn och bankgiro under Inställningar innan du skapar fakturor.")
    a, b, _ = st.columns([1, 1, 2])
    issue = a.date_input("Fakturadatum", date.today(), format="YYYY-MM-DD")
    due = b.date_input("Förfallodatum", issue + timedelta(days=int(s["terms_days"])), format="YYYY-MM-DD")

    selected = []
    for g in groups:
        with st.container(border=True):
            c1, c2 = st.columns([3, 1])
            pick = c1.checkbox(f"**{g['customer']}** {g['customer_orgnr']}", value=g["total"] > 0,
                               disabled=g["total"] <= 0, key=f"g{g['key']}")
            c2.markdown(f"**{kr(g['total'])} kr**")
            n = len({i["insurer"] for i in g["items"]})
            st.caption(f"{len(g['items'])} rader från {n} försäkringsbolag")
            if g["total"] <= 0:
                st.warning("Summan är inte större än noll och kan inte faktureras.")
            if g["earliest_due"] and due.isoformat() > g["earliest_due"]:
                st.warning(f"Ett försäkringsbolag vill ha betalt redan {g['earliest_due']}, före fakturans förfallodag.")
            with st.expander("Rader och fakturaadress"):
                money_table(g["items"], {"insurer": "Försäkringsbolag", "policy_no": "Försäkringsnr",
                                         "insurance_type": "Försäkring", "period_start": "Från", "period_end": "Till",
                                         "amount": "Belopp", "commission": "Provision", "source": "Fil"},
                            ("amount", "commission"))
                d = st.columns(3)
                head = {"customer": g["customer"], "customer_orgnr": g["customer_orgnr"]}
                for col, f in zip(d, ("address", "postal", "email")):
                    head[f] = col.text_input(FIELDS[f], g[f], key=f"{f}{g['key']}")
                gone = st.multiselect("Ta bort rader ur underlaget", [i["id"] for i in g["items"]], key=f"del{g['key']}",
                                      format_func=lambda i, its=g["items"]: next(
                                          f"{x['insurer']} {x['policy_no']} {kr(x['amount'])}" for x in its if x["id"] == i))
                if gone and st.button("Ta bort valda rader", key=f"delb{g['key']}"):
                    store.delete_items(gone)
                    flash(f"{len(gone)} rader togs bort.")
                    st.rerun()
            if pick and g["total"] > 0:
                selected.append((head, [i["id"] for i in g["items"]]))
    if s["fee"]:
        st.caption(f"Administrationsavgift {kr(s['fee'])} kr läggs till på varje faktura.")
    if st.button(f"Skapa {len(selected)} fakturor" if len(selected) != 1 else "Skapa 1 faktura",
                 type="primary", disabled=not selected or not ready):
        made, failed = [], []
        for head, ids in selected:
            try:
                made.append(store.create_invoice(head, ids, issue, due))
            except RuleError as e:
                failed.append(str(e))
        if made:
            flash(f"Skapade faktura {', '.join(map(str, made))}. PDF:erna finns under Fakturor.")
        if failed:
            st.error("\n\n".join(dict.fromkeys(failed)))
        else:
            st.rerun()


# ---------- Fakturor ----------

def page_invoices():
    st.title("Fakturor")
    show_flash()
    invoices = store.invoices()
    if not invoices:
        st.info("Inga fakturor har skapats än.")
        return
    a, b, c = st.columns(3)
    a.metric("Utestående", f"{kr(sum(i['outstanding'] for i in invoices))} kr")
    b.metric("Varav förfallet", f"{kr(sum(i['outstanding'] for i in invoices if i['status'] == 'Förfallen'))} kr")
    c.metric("Inbetalt", f"{kr(sum(i['paid'] for i in invoices))} kr")
    money_table(invoices, {"number": "Nr", "customer": "Kund", "issue_date": "Datum", "due_date": "Förfaller",
                           "ocr": "OCR", "total": "Belopp", "outstanding": "Återstår", "status": "Status"},
                ("total", "outstanding"))

    by_no = {i["number"]: i for i in invoices}
    label = lambda n: f"{n} · {by_no[n]['customer']} · {kr(by_no[n]['total'])} kr · {by_no[n]['status']}"
    no = st.selectbox("Välj faktura", list(by_no), format_func=label)
    inv = by_no[no]
    x, y, z = st.columns(3)
    x.download_button("Ladda ner PDF", lambda: invoice_pdf(inv, store.invoice_lines(no)), f"faktura_{no}.pdf",
                      "application/pdf", type="primary", on_click="ignore")

    def all_pdfs() -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in invoices:
                zf.writestr(f"faktura_{i['number']}.pdf", invoice_pdf(i, store.invoice_lines(i["number"])))
        return buf.getvalue()
    y.download_button("Ladda ner alla som ZIP", all_pdfs, "fakturor.zip", "application/zip", on_click="ignore")
    if inv["kind"] == "invoice" and not inv["credited_by"]:
        with z.popover("Kreditera"):
            st.write(f"Faktura {no} krediteras i sin helhet. Underlaget kan sedan faktureras på nytt.")
            if st.button("Skapa kreditfaktura"):
                try:
                    flash(f"Kreditfaktura {store.credit_invoice(no, date.today())} skapades.")
                    st.rerun()
                except RuleError as e:
                    st.error(str(e))
    money_table(store.invoice_lines(no), {
        "insurer": "Försäkringsbolag", "policy_no": "Försäkringsnr", "description": "Beskrivning",
        "amount": "Belopp", "commission": "Provision"}, ("amount", "commission"))


# ---------- Inbetalningar ----------

def page_payments():
    st.title("Inbetalningar")
    show_flash()
    unpaid = {i["number"]: i for i in reversed(store.invoices()) if i["outstanding"] > 0}
    if unpaid:
        no = st.selectbox("Faktura (sök på nummer, OCR eller kund)", list(unpaid), format_func=lambda n: (
            f"{n} · OCR {unpaid[n]['ocr']} · {unpaid[n]['customer']} · återstår {kr(unpaid[n]['outstanding'])} kr"))
        rest = unpaid[no]["outstanding"]
        with st.form(f"pay{no}-{rest}"):
            a, b, c = st.columns(3)
            amount = a.number_input("Belopp (kr)", min_value=0.01, value=rest / 100, step=100.0, format="%.2f")
            paid = b.date_input("Betalningsdag", date.today(), format="YYYY-MM-DD")
            note = c.text_input("Notering")
            if st.form_submit_button("Registrera inbetalning", type="primary"):
                try:
                    store.add_payment(no, paid, to_ore(amount), note)
                    flash(f"{kr(to_ore(amount))} kr registrerades på faktura {no} och fördelades per försäkringsbolag.")
                    st.rerun()
                except RuleError as e:
                    st.error(str(e))
    else:
        st.info("Det finns inga obetalda fakturor.")
    payments = store.payments()
    if payments:
        st.subheader("Registrerade")
        money_table(payments, {"paid_date": "Datum", "invoice_number": "Faktura", "customer": "Kund",
                               "amount": "Belopp", "note": "Notering"}, ("amount",))
        with st.popover("Ta bort en felregistrering"):
            by_id = {p["id"]: p for p in payments}
            pid = st.selectbox("Inbetalning", list(by_id), format_func=lambda i: (
                f"{by_id[i]['paid_date']} · faktura {by_id[i]['invoice_number']} · {kr(by_id[i]['amount'])} kr"))
            if st.button("Ta bort"):
                try:
                    store.delete_payment(pid)
                    flash("Inbetalningen togs bort.")
                    st.rerun()
                except RuleError as e:
                    st.error(str(e))


# ---------- Redovisning ----------

SPEC_COLS = {"number": "Faktura", "customer": "Kund", "policy_no": "Försäkringsnr", "paid_date": "Betald",
             "amount": "Inbetalt", "commission": "Provision", "net": "Att redovisa"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def page_settle():
    st.title("Redovisning till försäkringsbolag")
    show_flash()
    st.caption("Bara pengar som kunderna har betalat in redovisas, med avdrag för din provision.")
    groups: dict[str, list] = {}
    for r in store.unsettled():
        groups.setdefault(r["insurer"], []).append(r)
    giro = {i["name"]: i["bankgiro"] for i in store.insurers()}
    if not groups:
        st.info("Det finns inget att redovisa just nu.")
    for n, (insurer, spec) in enumerate(groups.items()):
        net = sum(r["net"] for r in spec)
        with st.container(border=True):
            a, b, c = st.columns([2, 1, 1])
            a.markdown(f"**{insurer}**  \nBankgiro {giro.get(insurer) or 'saknas, lägg in under Inställningar'}")
            b.markdown(f"Provision  \n{kr(sum(r['commission'] for r in spec))} kr")
            c.markdown(f"Att betala ut  \n**{kr(net)} kr**")
            with st.expander("Specifikation"):
                money_table(spec, SPEC_COLS, ("amount", "commission", "net"))
            d, e, _ = st.columns([1, 1, 2], vertical_alignment="bottom")
            when = d.date_input("Utbetalningsdag", date.today(), key=f"d{n}", format="YYYY-MM-DD")
            if net < 0:
                st.warning("Nettot är negativt och kvittas mot kommande inbetalningar.")
            if e.button("Markera som utbetald", key=f"s{insurer}", disabled=net < 0):
                try:
                    sid = store.settle(insurer, [r["allocation_id"] for r in spec], when)
                    flash(f"Redovisning {sid} till {insurer} sparades. Ladda ner underlaget nedan.")
                    st.rerun()
                except RuleError as err:
                    st.error(str(err))
    done = store.settlements()
    if done:
        st.subheader("Utbetalda")
        money_table(done, {"id": "Nr", "settle_date": "Datum", "insurer": "Försäkringsbolag", "gross": "Inbetalt",
                           "commission": "Provision", "net": "Utbetalt"}, ("gross", "commission", "net"))
        by_id = {x["id"]: x for x in done}
        a, b = st.columns([3, 1], vertical_alignment="bottom")
        sid = a.selectbox("Redovisning", list(by_id), format_func=lambda i: (
            f"{i} · {by_id[i]['insurer']} · {by_id[i]['settle_date']}"))
        x = by_id[sid]
        b.download_button("Ladda ner Excel", lambda: settlement_xlsx(
            x["insurer"], f"Redovisning {sid}, utbetald {x['settle_date']}", store.settlement_spec(sid)),
            f"redovisning_{sid}.xlsx", XLSX, on_click="ignore")


# ---------- Inställningar ----------

def page_settings():
    st.title("Inställningar")
    show_flash()
    s = store.settings()
    with st.form("settings"):
        st.subheader("Fakturautställare")
        a, b = st.columns(2)
        new = {"name": a.text_input("Företagsnamn", s["name"]), "orgnr": b.text_input("Org.nr", s["orgnr"]),
               "address": a.text_input("Adress", s["address"]), "postal": b.text_input("Postadress", s["postal"]),
               "email": a.text_input("E-post", s["email"]), "phone": b.text_input("Telefon", s["phone"]),
               "bankgiro": a.text_input("Bankgiro", s["bankgiro"], help="Gärna ett separat klientmedelskonto."),
               "vat_no": b.text_input("Momsreg.nr", s["vat_no"])}
        st.subheader("Fakturavillkor")
        a, b, c = st.columns(3)
        new["terms_days"] = a.number_input("Betalningsvillkor (dagar)", 0, 120, int(s["terms_days"]))
        new["interest"] = b.text_input("Dröjsmålsränta (% per år)", s["interest"])
        new["first_number"] = c.number_input("Första fakturanummer", 1, value=int(s["first_number"]),
                                             help="Gäller bara innan den första fakturan har skapats.")
        new["fee"] = to_ore(a.number_input("Administrationsavgift per faktura (kr, inkl. moms)", 0.0,
                                           value=s["fee"] / 100, step=5.0))
        rates = [0, 6, 12, 25]
        new["fee_vat"] = b.selectbox("Moms på avgiften (%)", rates, index=rates.index(s["fee_vat"]))
        if st.form_submit_button("Spara inställningar", type="primary"):
            new = {k: v.strip() if isinstance(v, str) else v for k, v in new.items()}
            if new["bankgiro"] and not valid_bankgiro(new["bankgiro"]):
                st.error("Bankgironumret har fel format eller kontrollsiffra.")
            elif new["orgnr"] and not valid_orgnr(new["orgnr"]):
                st.error("Organisationsnumret ska skrivas NNNNNN-NNNN med rätt kontrollsiffra.")
            else:
                store.save_settings(new)
                flash("Inställningarna sparades.")
                st.rerun()

    st.subheader("Försäkringsbolag")
    st.caption("Bolag läggs till automatiskt vid import. Standardprovisionen används för framtida rader utan provision.")
    insurers = store.insurers()
    df = pd.DataFrame([{"name": i["name"], "bankgiro": i["bankgiro"], "commission_pct": float(i["commission_pct"])}
                       for i in insurers], columns=["name", "bankgiro", "commission_pct"])
    df = df.astype({"name": str, "bankgiro": str, "commission_pct": float})
    edited = st.data_editor(df, num_rows="add", hide_index=True, width="stretch", key="insurers", column_config={
        "name": st.column_config.TextColumn("Namn", required=True),
        "bankgiro": st.column_config.TextColumn("Bankgiro", default=""),
        "commission_pct": st.column_config.NumberColumn("Standardprovision %", min_value=0, max_value=100, default=0)})
    if st.button("Spara försäkringsbolag"):
        recs = [r for r in edited.to_dict("records") if not is_blank(r["name"])]
        bad = [r["name"] for r in recs if not is_blank(r["bankgiro"]) and not valid_bankgiro(r["bankgiro"])]
        if bad:
            st.error("Fel format eller kontrollsiffra i bankgiro för: " + ", ".join(bad))
        else:
            for r in recs:
                store.save_insurer(r["name"], "" if is_blank(r["bankgiro"]) else r["bankgiro"],
                                   0 if is_blank(r["commission_pct"]) else r["commission_pct"])
            flash("Försäkringsbolagen sparades.")
            st.rerun()


st.navigation([
    st.Page(page_import, title="Importera", icon=":material/upload_file:", url_path="importera", default=True),
    st.Page(page_invoice, title="Fakturera", icon=":material/receipt_long:", url_path="fakturera"),
    st.Page(page_invoices, title="Fakturor", icon=":material/folder_open:", url_path="fakturor"),
    st.Page(page_payments, title="Inbetalningar", icon=":material/payments:", url_path="inbetalningar"),
    st.Page(page_settle, title="Redovisning", icon=":material/account_balance:", url_path="redovisning"),
    st.Page(page_settings, title="Inställningar", icon=":material/settings:", url_path="installningar"),
]).run()
