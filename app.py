"""FactoryFlow ERP Phase 1 + 2 + 3 Streamlit UI.

Run:  streamlit run app.py
Demo data is fictional.  Business rules live in factoryflow/core.py; this file
only collects input and displays results.
"""
from __future__ import annotations

import io
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from factoryflow.core import ERP, ERPError, ROLES, STOCK_TYPES
from factoryflow.extraction import text_from_upload
from factoryflow.sample import DEMO_USERS, load_sample

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("FACTORYFLOW_DB", ROOT / "data" / "factoryflow.db"))

st.set_page_config(page_title="FactoryFlow ERP", page_icon="🏭", layout="wide")
st.markdown(
    """
    <style>
      .block-container {padding-top: 1.4rem; max-width: 1450px;}
      [data-testid="stMetric"] {background:#f4f7fa;border:1px solid #dbe4ec;
        border-radius:12px;padding:12px;}
      .demo-note {background:#fff7e6;border:1px solid #f0c36d;border-radius:10px;
        padding:10px 14px;margin-bottom:12px;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def get_erp() -> ERP:
    erp = ERP(DB_PATH)
    load_sample(erp)  # fictional demo data on first run only
    return erp


erp = get_erp()


def flash(message: str) -> None:
    st.session_state["flash"] = message


def run_action(fn, success: str) -> None:
    try:
        result = fn()
        flash(success.format(result=result) if "{result}" in success else success)
        st.rerun()
    except (ERPError, ValueError) as exc:
        st.error(str(exc))


def df(rows) -> pd.DataFrame:
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def show_table(rows, columns=None) -> pd.DataFrame:
    frame = df(rows)
    if frame.empty:
        st.info("No records found.")
        return frame
    if columns:
        frame = frame[[c for c in columns if c in frame.columns]]
    st.dataframe(frame, use_container_width=True, hide_index=True)
    return frame


def download_report(frame: pd.DataFrame, name: str) -> None:
    if frame.empty:
        return
    c1, c2 = st.columns(2)
    c1.download_button("Download CSV", frame.to_csv(index=False).encode(),
                       f"{name}.csv", "text/csv", key=f"csv-{name}")
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name="Report")
    c2.download_button("Download Excel", buffer.getvalue(), f"{name}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       key=f"xlsx-{name}")


def options(rows, label_keys=("code", "name")):
    result = {}
    for row in rows:
        label = " — ".join(str(row.get(k, "")) for k in label_keys if row.get(k) not in (None, ""))
        result[label or str(row["id"])] = row["id"]
    return result


def select(label, rows, label_keys=("code", "name"), key=None):
    opts = options(rows, label_keys)
    if not opts:
        st.warning(f"No {label} master found. Add it in Masters first.")
        return None
    chosen = st.selectbox(label, list(opts), key=key)
    return opts[chosen]


def printable(kind: str, docs, key: str) -> None:
    if not docs:
        return
    opts = {f"{d['number']} — {d.get('status','')}": d["id"] for d in docs}
    chosen = st.selectbox("Printable document", list(opts), key=f"print-{key}")
    try:
        filename, html = erp.printable_html(kind, opts[chosen])
        st.download_button("Download printable HTML", html.encode(), filename,
                           "text/html", key=f"download-{key}")
        with st.expander("Preview printable document"):
            st.components.v1.html(html, height=520, scrolling=True)
    except ERPError as exc:
        st.error(str(exc))


def login_screen() -> None:
    st.title("🏭 FactoryFlow ERP")
    st.caption("Manufacturing ERP System — Purchase to dispatch to payment, in one connected system.")
    st.markdown("<div class='demo-note'><b>Demo / Sample:</b> Demo Steel Industries and all "
                "data are fictional. This is an independent learning project inspired by common "
                "ERP module structure; it is not SAP software.</div>", unsafe_allow_html=True)
    left, right = st.columns([1, 1])
    with left:
        with st.form("login"):
            username = st.text_input("Username", value="admin")
            password = st.text_input("Password", type="password", value="admin123")
            submitted = st.form_submit_button("Log in", type="primary")
        if submitted:
            user = erp.authenticate(username, password)
            if user:
                st.session_state["user"] = user
                st.rerun()
            else:
                st.error("Wrong username or password.")
    with right:
        st.subheader("Demo logins")
        st.dataframe(pd.DataFrame(
            [{"Username": u, "Role": r, "Password": p} for u, _n, r, p in DEMO_USERS]),
            use_container_width=True, hide_index=True)
        st.caption("Fictional demo users only. Change/remove them before any real use.")


if "user" not in st.session_state:
    login_screen()
    st.stop()

user = st.session_state["user"]
company = erp.company()
st.sidebar.title("🏭 FactoryFlow ERP")
st.sidebar.caption(f"{company['name']} • {company['demo_label']}")
st.sidebar.write(f"**{user['display_name']}**  \nRole: {user['role']}")

PAGE_ACCESS = {
    "Dashboard": ROLES,
    "Masters": ["Admin", "Purchase", "Store", "Production", "Sales", "Management"],
    "MM — Purchase": ["Admin", "Purchase", "Store", "Accounts", "Management"],
    "MM — GRN / Inward": ["Admin", "Store", "Purchase", "Management"],
    "QM — Quality": ["Admin", "Quality", "Store", "Production", "Management"],
    "Stock & Traceability": ROLES,
    "PP — Production": ["Admin", "Production", "Store", "Management"],
    "PP — Jobwork": ["Admin", "Production", "Store", "Management"],
    "SD — Sales & Dispatch": ["Admin", "Sales", "Accounts", "Management"],
    "FI — Finance": ["Admin", "Accounts", "Management"],
    "CO — Costing": ["Admin", "Accounts", "Production", "Management"],
    "HR — Attendance": ["Admin", "HR", "Management"],
    "Approvals & Audit": ROLES,
    "Labels & Scan": ROLES,
    "Import Centre": ["Admin", "Purchase", "Store", "Sales", "Accounts", "HR"],
    "Document Extraction": ["Admin", "Purchase", "Quality", "Accounts", "Management"],
    "Alerts": ROLES,
    "Analytics": ["Admin", "Accounts", "Production", "Sales", "Management"],
    "PM — Maintenance": ["Admin", "Maintenance", "Production", "Management"],
    "Reports": ROLES,
    "Admin": ["Admin"],
}
pages = [p for p, roles in PAGE_ACCESS.items() if user["role"] in roles]
page = st.sidebar.radio("Module", pages)
if st.sidebar.button("Log out"):
    del st.session_state["user"]
    st.rerun()
st.sidebar.info("Golden rule: no stock change without a document.")

if st.session_state.get("flash"):
    st.success(st.session_state.pop("flash"))

items = erp.list_masters("items")
suppliers = erp.list_masters("suppliers")
customers = erp.list_masters("customers")
locations = erp.list_masters("locations")


def page_dashboard() -> None:
    st.title("Dashboard")
    st.caption("What needs attention today? Every number comes from the same documents and stock ledger used in detail screens.")
    data = erp.dashboard(user)
    c = st.columns(4)
    c[0].metric("Stock value (demo ₹)", f"{data['stock_value']:,.0f}")
    c[1].metric("Available quantity", f"{data['available_qty']:g}")
    c[2].metric("QC pending", f"{data['qc_pending_qty']:g} ({data['pending_qc_count']} lots)")
    c[3].metric("Low-stock items", data["low_stock_count"])
    c = st.columns(4)
    c[0].metric("Pending PO", data["pending_po_count"], f"{data['overdue_po_count']} overdue")
    c[1].metric("Production pending", data["production_pending_count"])
    c[2].metric("Jobwork pending qty", f"{data['jobwork_pending_qty']:g}")
    c[3].metric("Pending dispatch", data["pending_dispatch_count"],
                f"{data['dispatches_this_month']} dispatched this month")
    c = st.columns(4)
    c[0].metric("Payable (demo ₹)", f"{data['total_payable']:,.0f}",
                f"₹{data['overdue_payable']:,.0f} overdue")
    c[1].metric("Receivable (demo ₹)", f"{data['total_receivable']:,.0f}",
                f"₹{data['overdue_receivable']:,.0f} overdue")
    c[2].metric("Pending approvals", data["pending_approvals"])
    c[3].metric("Employees / attendance %",
                f"{data['active_employees']} / {data['average_attendance_percent'] or 0:g}%")
    c = st.columns(4)
    c[0].metric("Active alerts (your role)", data["active_alerts"],
                f"{data['high_alerts']} high severity")
    c[1].metric("Maintenance due (7 days)", data["maintenance_due"])
    c[2].metric("Open maintenance orders", data["open_maintenance"])
    c[3].metric("Active QR labels", data["active_labels"])
    if data["alerts"]:
        st.subheader("Top alerts")
        show_table(data["alerts"], ["severity", "alert_type", "title", "message",
                                     "document_number", "due_date", "status"])
    left, right = st.columns([1, 1.4])
    with left:
        st.subheader("Stock by type")
        frame = df(data["stock_by_type"])
        if not frame.empty:
            st.plotly_chart(px.bar(frame, x="stock_type", y="qty", text="qty",
                                   labels={"stock_type": "Stock type", "qty": "Quantity"}),
                            use_container_width=True)
    with right:
        st.subheader("Low stock")
        show_table(erp.low_stock())
    st.subheader("Recent stock movements")
    show_table(data["recent_movements"],
               ["entry_date", "document_type", "document_number", "item_code",
                "heat_batch", "location", "stock_type", "qty_in", "qty_out", "reference"])


def page_masters() -> None:
    st.title("Masters")
    st.caption("Create masters first. Transactions select from masters, so names and codes stay clean.")
    tabs = st.tabs(["Items", "Suppliers", "Customers", "Locations", "Grades & Units",
                    "Work Centres", "Employees", "BOM"])
    with tabs[0]:
        show_table(items, ["code", "name", "item_type", "grade", "size", "unit",
                           "reorder_level", "standard_rate", "active"])
        if erp.can(user, "masters"):
            with st.form("add-item"):
                st.subheader("Add item")
                code = st.text_input("Item code")
                name = st.text_input("Item name")
                item_type = st.selectbox("Item type", ["Raw Material", "WIP", "Finished Goods", "Scrap", "Consumable", "Spare"])
                unit_id = select("Unit", erp.list_masters("units"))
                grade_rows = [{"id": None, "code": "—", "description": "No grade"}] + erp.list_masters("grades")
                grade_id = select("Grade", grade_rows, ("code", "description"))
                size = st.text_input("Size")
                reorder = st.number_input("Reorder level", min_value=0.0)
                rate = st.number_input("Standard rate", min_value=0.0)
                heat = st.checkbox("Heat/batch required", value=True)
                if st.form_submit_button("Add item"):
                    run_action(lambda: erp.add_item(user, code, name, item_type, unit_id, grade_id,
                                                    size, reorder, rate, heat), "Item added.")
    with tabs[1]:
        show_table(suppliers)
        if erp.can(user, "masters"):
            with st.form("add-supplier"):
                code = st.text_input("Supplier code"); name = st.text_input("Supplier name")
                stype = st.selectbox("Supplier type", ["Material", "Jobworker", "Service"])
                city = st.text_input("City"); terms = st.text_input("Payment terms", value="30 days")
                if st.form_submit_button("Add supplier"):
                    run_action(lambda: erp.add_supplier(user, code, name, stype, city=city, payment_terms=terms),
                               "Supplier added.")
    with tabs[2]:
        show_table(customers)
        if erp.can(user, "masters"):
            with st.form("add-customer"):
                code = st.text_input("Customer code"); name = st.text_input("Customer name")
                city = st.text_input("City"); terms = st.text_input("Payment terms", value="30 days")
                credit = st.number_input("Credit days", min_value=0, value=30)
                if st.form_submit_button("Add customer"):
                    run_action(lambda: erp.add_customer(user, code, name, city=city,
                                                        payment_terms=terms, credit_days=int(credit)),
                               "Customer added.")
    with tabs[3]:
        show_table(locations)
        if erp.can(user, "masters"):
            with st.form("add-location"):
                warehouse_id = select("Warehouse", erp.list_masters("warehouses"))
                code = st.text_input("Location code"); name = st.text_input("Location name")
                ltype = st.selectbox("Location type", ["Raw", "QC", "Finished", "Blocked", "General"])
                if st.form_submit_button("Add location"):
                    run_action(lambda: erp.add_location(user, warehouse_id, code, name, ltype),
                               "Location added.")
            with st.form("add-warehouse"):
                code = st.text_input("Warehouse code"); name = st.text_input("Warehouse name")
                if st.form_submit_button("Add warehouse"):
                    run_action(lambda: erp.add_warehouse(user, code, name), "Warehouse added.")
    with tabs[4]:
        st.subheader("Grades"); show_table(erp.list_masters("grades"))
        st.subheader("Units"); show_table(erp.list_masters("units"))
        if erp.can(user, "masters"):
            with st.form("add-grade"):
                code = st.text_input("Grade code"); desc = st.text_input("Description")
                if st.form_submit_button("Add grade"):
                    run_action(lambda: erp.add_grade(user, code, desc), "Grade added.")
            with st.form("add-unit"):
                code = st.text_input("Unit code"); name = st.text_input("Unit name")
                if st.form_submit_button("Add unit"):
                    run_action(lambda: erp.add_unit(user, code, name), "Unit added.")
    with tabs[5]:
        show_table(erp.list_masters("work_centres"))
        if erp.can(user, "masters"):
            with st.form("add-wc"):
                code = st.text_input("Work centre code"); name = st.text_input("Work centre name")
                dept = st.text_input("Department", value="Production")
                if st.form_submit_button("Add work centre"):
                    run_action(lambda: erp.add_work_centre(user, code, name, dept), "Work centre added.")
    with tabs[6]:
        show_table(erp.list_masters("employees"),
                   ["code", "name", "department", "designation", "joining_date", "status"])
        if erp.can(user, "masters") or erp.can(user, "hr"):
            with st.form("add-employee"):
                code = st.text_input("Employee code"); name = st.text_input("Employee name")
                dept = st.text_input("Department"); designation = st.text_input("Designation")
                joining = st.date_input("Joining date", value=date.today())
                if st.form_submit_button("Add employee"):
                    run_action(lambda: erp.add_employee(user, code, name, dept, designation,
                                                        joining.isoformat()), "Employee added.")
    with tabs[7]:
        boms = erp.list_masters("boms")
        show_table(boms)
        for bom in boms:
            st.caption(f"BOM {bom['finished_code']} v{bom['version']}")
            show_table(erp.rows(
                """SELECT i.code component_code,i.name component_name,bl.qty_per_unit,bl.scrap_percent
                   FROM bom_lines bl JOIN items i ON i.id=bl.component_item_id WHERE bl.bom_id=?""", (bom["id"],)))
        if erp.can(user, "production"):
            with st.form("add-bom"):
                finished_id = select("Finished item", items)
                component_id = select("Component item", items, key="bom-component")
                qty_per = st.number_input("Component qty per 1 finished unit", min_value=0.001, value=1.05)
                scrap_pct = st.number_input("Scrap %", min_value=0.0, value=3.0)
                if st.form_submit_button("Add BOM"):
                    run_action(lambda: erp.create_bom(user, finished_id,
                               [{"component_item_id": component_id, "qty_per_unit": qty_per,
                                 "scrap_percent": scrap_pct}]), "BOM added.")


def page_purchase() -> None:
    st.title("MM — Purchase")
    tab1, tab2 = st.tabs(["Purchase Requests", "Purchase Orders"])
    with tab1:
        prs = erp.purchase_requests()
        show_table(prs)
        if erp.can(user, "purchase"):
            with st.form("create-pr"):
                st.subheader("Create Purchase Request")
                item_id = select("Item", items, key="pr-item")
                qty = st.number_input("Quantity", min_value=0.001, value=100.0)
                rate = st.number_input("Estimated rate", min_value=0.0)
                needed = st.date_input("Needed date", value=date.today() + timedelta(days=7))
                remarks = st.text_input("Remarks")
                if st.form_submit_button("Create PR"):
                    run_action(lambda: erp.create_pr(user, [{"item_id": item_id, "qty": qty,
                               "estimated_rate": rate}], needed.isoformat(), remarks),
                               "Purchase Request {result} created.")
            draft = [p for p in prs if p["status"] == "Draft"]
            if draft:
                opts = {p["number"]: p["id"] for p in draft}
                chosen = st.selectbox("Draft PR to approve", list(opts))
                if st.button("Approve PR"):
                    run_action(lambda: erp.approve_pr(user, opts[chosen]), "PR approved.")
    with tab2:
        pos = erp.purchase_orders()
        show_table(pos, ["number", "supplier", "status", "order_date", "expected_date",
                         "subtotal", "balance_qty", "tax_percent"])
        if erp.can(user, "purchase"):
            with st.form("create-po"):
                st.subheader("Create Purchase Order")
                supplier_id = select("Supplier", [s for s in suppliers if s["supplier_type"] == "Material"] or suppliers)
                item_id = select("Item", items, key="po-item")
                qty = st.number_input("Quantity", min_value=0.001, value=100.0)
                rate = st.number_input("Rate", min_value=0.0)
                expected = st.date_input("Expected date", value=date.today() + timedelta(days=7))
                tax = st.number_input("Simple tax %", min_value=0.0, value=18.0)
                if st.form_submit_button("Create PO"):
                    run_action(lambda: erp.create_po(user, supplier_id,
                               [{"item_id": item_id, "qty": qty, "rate": rate}],
                               expected.isoformat(), tax), "Purchase Order {result} created.")
        if pos:
            chosen = st.selectbox("PO lines", [p["number"] for p in pos])
            po = next(p for p in pos if p["number"] == chosen)
            show_table(erp.po_lines(po["id"]))
            printable("PO", pos, "po")


def page_grn() -> None:
    st.title("MM — GRN / Material Inward")
    st.caption("GRN stock first enters QC Pending. It becomes Available only after Quality accepts it.")
    pos = [p for p in erp.purchase_orders() if p["status"] in ("Approved", "Partially Received")]
    if erp.can(user, "grn") and pos:
        with st.form("create-grn"):
            po_opts = {f"{p['number']} — {p['supplier']} ({p['status']})": p["id"] for p in pos}
            po_label = st.selectbox("Purchase Order", list(po_opts))
            po_id = po_opts[po_label]
            lines = [l for l in erp.po_lines(po_id) if l["balance_qty"] > 0]
            line_opts = {f"{l['item_code']} — balance {l['balance_qty']:g} {l['unit']}": l for l in lines}
            line_label = st.selectbox("PO line", list(line_opts)) if line_opts else None
            qty = st.number_input("Received quantity", min_value=0.001, value=100.0)
            heat = st.text_input("Heat / batch number")
            location_id = select("Location", locations, ("code", "name"))
            invoice = st.text_input("Supplier invoice number")
            vehicle = st.text_input("Vehicle number")
            if st.form_submit_button("Post GRN"):
                line = line_opts[line_label]
                run_action(lambda: erp.create_grn(user, po_id,
                           [{"po_line_id": line["id"], "qty": qty, "heat_batch": heat,
                             "location_id": location_id, "rate": line["rate"]}],
                           supplier_invoice=invoice, vehicle=vehicle),
                           "GRN {result} posted. Stock is now QC Pending.")
    grns = erp.grns()
    show_table(grns, ["number", "po_number", "supplier", "grn_date", "supplier_invoice", "vehicle", "status"])
    printable("GRN", grns, "grn")


def page_quality() -> None:
    st.title("QM — Quality")
    pending = erp.inspections("Pending")
    st.subheader("Pending inspections")
    show_table(pending, ["number", "grn_number", "item_code", "heat_batch", "grn_qty", "unit", "supplier", "status"])
    if erp.can(user, "quality") and pending:
        with st.form("inspect"):
            opts = {f"{p['number']} — {p['item_code']} heat {p['heat_batch']} qty {p['grn_qty']:g}": p for p in pending}
            chosen = st.selectbox("Inspection", list(opts))
            insp = opts[chosen]
            accepted = st.number_input("Accepted quantity", min_value=0.0, value=float(insp["grn_qty"]))
            rejected = st.number_input("Rejected quantity", min_value=0.0, value=0.0)
            chemical = st.text_input("Chemical values (demo text)")
            mechanical = st.text_input("Mechanical values (demo text)")
            cert = st.text_input("Certificate / MTC-style reference")
            remarks = st.text_input("Remarks")
            if st.form_submit_button("Post inspection"):
                run_action(lambda: erp.inspect(user, insp["id"], accepted, rejected, chemical,
                                               mechanical, cert, remarks),
                           "Inspection posted: {result}.")
    st.subheader("All inspections")
    all_insp = erp.inspections()
    show_table(all_insp,
               ["number", "grn_number", "item_code", "heat_batch", "status", "accepted_qty",
                "rejected_qty", "certificate_ref", "inspector", "remarks"])
    st.subheader("MTC-style quality certificate (demo)")
    st.caption("Sample format only — clearly marked DEMO/FICTIONAL, not a legal test certificate.")
    completed = [i for i in all_insp if i["status"] != "Pending"]
    printable("CERT", completed, "cert")


def page_stock() -> None:
    st.title("Stock & Traceability")
    tab1, tab2, tab3, tab4 = st.tabs(["Stock list", "Stock ledger", "Low stock", "Heat/batch trace"])
    with tab1:
        frame = show_table(erp.stock_list(),
                           ["item_code", "item_name", "grade", "size", "unit", "heat_batch",
                            "location", "stock_type", "qty", "value"])
        download_report(frame, "stock-summary")
    with tab2:
        frame = show_table(erp.ledger_rows(limit=300))
        download_report(frame, "stock-ledger")
    with tab3:
        show_table(erp.low_stock())
    with tab4:
        heat = st.text_input("Search heat / batch", value="H-DEMO-101")
        if heat:
            st.caption("Trace from GRN to QC, production/jobwork, finished goods and dispatch.")
            show_table(erp.trace_heat(heat))


def page_production() -> None:
    st.title("PP — Production")
    orders = erp.production_orders()
    show_table(orders, ["number", "finished_code", "planned_qty", "produced_qty", "issued_qty",
                        "scrap_qty", "loss_qty", "status", "due_date", "heat_batch", "unit"])
    if not erp.can(user, "production"):
        st.info("Your role can view production but cannot post production documents.")
        return
    boms = erp.list_masters("boms")
    with st.form("create-production"):
        st.subheader("Create Production Order")
        finished_id = select("Finished item", items, key="pro-finished")
        bom_opts = {"No BOM": None} | {f"{b['finished_code']} v{b['version']}": b["id"] for b in boms}
        bom_label = st.selectbox("BOM", list(bom_opts), index=1 if boms else 0)
        planned = st.number_input("Planned quantity", min_value=0.001, value=100.0)
        wc_id = select("Work centre", erp.list_masters("work_centres"))
        due = st.date_input("Due date", value=date.today() + timedelta(days=5))
        heat = st.text_input("Finished heat/batch")
        if st.form_submit_button("Create Production Order"):
            run_action(lambda: erp.create_production_order(user, finished_id, planned,
                       bom_opts[bom_label], wc_id, due.isoformat(), heat),
                       "Production Order {result} created.")
    if orders:
        opts = {f"{o['number']} — {o['finished_code']} ({o['status']})": o for o in orders}
        chosen = st.selectbox("Production Order action", list(opts))
        order = opts[chosen]
        c1, c2 = st.columns(2)
        with c1:
            location_id = select("Reserve / issue location", locations, ("code", "name"), key="pro-location")
            if st.button("Release order + reserve BOM stock"):
                run_action(lambda: erp.release_production(user, order["id"], location_id),
                           "Production Order released.")
        with c2:
            st.caption(f"Planned {order['planned_qty']:g} • Produced {order['produced_qty']:g} • "
                       f"Issued {order['issued_qty']:g}")
        with st.form("issue-material"):
            st.subheader("Issue material")
            item_id = select("Raw item", items, key="issue-item")
            heat = st.text_input("Heat/batch to issue")
            qty = st.number_input("Issue quantity", min_value=0.001, value=100.0)
            if st.form_submit_button("Issue material"):
                run_action(lambda: erp.issue_material(user, order["id"], item_id, heat,
                                                      location_id, qty),
                           "Material issue {result} posted.")
        with st.form("confirm-production"):
            st.subheader("Confirm production")
            finished_qty = st.number_input("Finished quantity", min_value=0.0, value=0.0)
            scrap_qty = st.number_input("Scrap quantity", min_value=0.0, value=0.0)
            loss_qty = st.number_input("Process loss quantity", min_value=0.0, value=0.0)
            heat = st.text_input("Finished heat/batch", value=order.get("heat_batch") or "")
            fg_location = select("Finished-goods location", locations, ("code", "name"), key="confirm-location")
            scrap_opts = {"Same as finished item": None} | options(items)
            scrap_label = st.selectbox("Scrap item", list(scrap_opts))
            if st.form_submit_button("Confirm production"):
                run_action(lambda: erp.confirm_production(user, order["id"], finished_qty,
                           scrap_qty, loss_qty, heat, fg_location, scrap_opts[scrap_label]),
                           "Production confirmation {result} posted.")


def page_jobwork() -> None:
    st.title("PP — Jobwork")
    challans = erp.jobwork_challans()
    show_table(challans, ["number", "jobworker", "process", "status", "send_date",
                          "expected_date", "pending_qty"])
    st.subheader("Jobwork lines / pending")
    show_table(erp.jobwork_lines(),
               ["challan_number", "jobworker", "sent_code", "receive_code", "heat_batch",
                "qty_sent", "qty_received", "qty_scrap", "qty_loss", "pending_qty", "unit"])
    if not erp.can(user, "jobwork"):
        st.info("Your role can view jobwork but cannot post jobwork documents.")
        printable("JW", challans, "jw-view")
        return
    jobworkers = [s for s in suppliers if s["supplier_type"] == "Jobworker"] or suppliers
    with st.form("create-jobwork"):
        st.subheader("Send jobwork challan")
        jobworker_id = select("Jobworker", jobworkers)
        sent_id = select("Sent item", items, key="jw-sent")
        receive_id = select("Receive item", items, key="jw-receive")
        heat = st.text_input("Heat/batch")
        location_id = select("From location", locations, ("code", "name"), key="jw-location")
        qty = st.number_input("Quantity sent", min_value=0.001, value=100.0)
        process = st.text_input("Process", value="Demo processing")
        expected = st.date_input("Expected return", value=date.today() + timedelta(days=4))
        if st.form_submit_button("Send jobwork"):
            run_action(lambda: erp.create_jobwork(user, jobworker_id,
                       [{"sent_item_id": sent_id, "receive_item_id": receive_id,
                         "heat_batch": heat, "location_id": location_id, "qty_sent": qty}],
                       process=process, expected_date=expected.isoformat()),
                       "Jobwork challan {result} sent. Stock is With Jobworker.")
    pending = [l for l in erp.jobwork_lines() if float(l["pending_qty"]) > 0]
    if pending:
        with st.form("receive-jobwork"):
            st.subheader("Receive jobwork")
            opts = {f"{l['challan_number']} — {l['sent_code']} heat {l['heat_batch']} pending {l['pending_qty']:g}": l
                    for l in pending}
            chosen = st.selectbox("Pending jobwork line", list(opts))
            line = opts[chosen]
            received = st.number_input("Received finished quantity", min_value=0.0, value=0.0)
            scrap = st.number_input("Scrap quantity", min_value=0.0, value=0.0)
            loss = st.number_input("Loss quantity", min_value=0.0, value=0.0)
            location_id = select("Receive location", locations, ("code", "name"), key="jwr-location")
            if st.form_submit_button("Receive jobwork"):
                run_action(lambda: erp.receive_jobwork(user, line["challan_id"], line["id"],
                           received, scrap, loss, location_id),
                           "Jobwork receipt {result} posted.")
    printable("JW", challans, "jw")


def page_sales() -> None:
    st.title("SD — Sales & Dispatch")
    orders = erp.sales_orders()
    show_table(orders, ["number", "customer", "status", "order_date", "delivery_date",
                        "subtotal", "balance_qty", "tax_percent"])
    if erp.can(user, "sales"):
        with st.form("create-so"):
            st.subheader("Create Sales Order")
            customer_id = select("Customer", customers)
            item_id = select("Finished item", items, key="so-item")
            qty = st.number_input("Quantity", min_value=0.001, value=100.0)
            rate = st.number_input("Rate", min_value=0.0)
            delivery = st.date_input("Delivery date", value=date.today() + timedelta(days=7))
            tax = st.number_input("Simple tax %", min_value=0.0, value=18.0)
            if st.form_submit_button("Create Sales Order"):
                run_action(lambda: erp.create_sales_order(user, customer_id,
                           [{"item_id": item_id, "qty": qty, "rate": rate}],
                           delivery.isoformat(), tax), "Sales Order {result} created.")
    if orders:
        opts = {f"{o['number']} — {o['customer']} ({o['status']})": o for o in orders}
        chosen = st.selectbox("Sales Order lines / dispatch", list(opts))
        order = opts[chosen]
        lines = erp.so_lines(order["id"])
        show_table(lines)
        if erp.can(user, "sales"):
            location_id = select("Finished-goods location", locations, ("code", "name"), key="so-location")
            preferred_heat = st.text_input("Preferred heat/batch for reservation (optional)")
            if st.button("Reserve available stock for this SO"):
                run_action(lambda: erp.reserve_for_sales_order(user, order["id"], location_id,
                                                               preferred_heat or None),
                           "Reserved {result} quantity for Sales Order.")
            open_lines = [l for l in lines if float(l["balance_qty"]) > 0]
            if open_lines:
                with st.form("create-dispatch"):
                    line_opts = {f"{l['item_code']} — balance {l['balance_qty']:g} {l['unit']}": l for l in open_lines}
                    line_label = st.selectbox("SO line", list(line_opts))
                    qty = st.number_input("Dispatch quantity", min_value=0.001, value=100.0)
                    heat = st.text_input("Heat/batch dispatched")
                    vehicle = st.text_input("Vehicle number")
                    transporter = st.text_input("Transporter")
                    if st.form_submit_button("Post dispatch"):
                        line = line_opts[line_label]
                        run_action(lambda: erp.create_dispatch(user, order["id"],
                                   [{"so_line_id": line["id"], "qty": qty, "heat_batch": heat,
                                     "location_id": location_id}],
                                   vehicle=vehicle, transporter=transporter),
                                   "Dispatch {result} posted. Stock reduced through ledger.")
    dispatches = erp.dispatches()
    st.subheader("Dispatch register")
    show_table(dispatches)
    if erp.can(user, "sales"):
        posted = [d for d in dispatches if d["status"] == "Posted"]
        if posted:
            opts = {d["number"]: d["id"] for d in posted}
            chosen = st.selectbox("Posted dispatch to reverse", list(opts))
            if st.button("Reverse dispatch"):
                run_action(lambda: erp.reverse_dispatch(user, opts[chosen]),
                           "Dispatch reversed by {result}; stock returned.")
    printable("DC", dispatches, "dc")


def page_finance() -> None:
    st.title("FI — Finance")
    st.caption("Purchase bills, sales invoices, payments, receipts and ageing. "
               "Simple tax % only — no GST return filing. All values are fictional demo data.")
    fin = erp.finance_dashboard()
    c = st.columns(4)
    c[0].metric("Total payable (demo ₹)", f"{fin['total_payable']:,.0f}")
    c[1].metric("Overdue payable", f"{fin['overdue_payable']:,.0f}")
    c[2].metric("Total receivable (demo ₹)", f"{fin['total_receivable']:,.0f}")
    c[3].metric("Overdue receivable", f"{fin['overdue_receivable']:,.0f}")
    c = st.columns(3)
    c[0].metric("Payments this month", f"₹{fin['payments_this_month']:,.0f}")
    c[1].metric("Receipts this month", f"₹{fin['receipts_this_month']:,.0f}")
    c[2].metric("Pending approvals", fin["pending_approvals"])
    st.info(f"Approval rule: payments/receipts above ₹{erp.approval_threshold():,.0f} "
            "need Manager/Admin approval by a second user before they affect balances.")

    tab1, tab2, tab3, tab4 = st.tabs(
        ["Purchase Bills & Payments", "Sales Invoices & Receipts", "Ageing", "Registers"])
    bills = erp.purchase_bills()
    invoices = erp.sales_invoices()
    with tab1:
        show_table(bills, ["number", "supplier", "supplier_bill_number", "po_number",
                           "grn_number", "bill_date", "due_date", "taxable_amount",
                           "tax_percent", "total_amount", "paid_amount", "balance",
                           "display_status"])
        if erp.can(user, "finance"):
            with st.form("create-bill"):
                st.subheader("Create purchase bill")
                supplier_id = select("Supplier", [x for x in suppliers if x["supplier_type"] == "Material"] or suppliers, key="bill-supplier")
                supplier_bill = st.text_input("Supplier bill number")
                bill_date = st.date_input("Bill date", value=date.today())
                due_date = st.date_input("Due date", value=date.today() + timedelta(days=30))
                taxable = st.number_input("Taxable amount (₹)", min_value=0.0, value=0.0)
                tax = st.number_input("Simple tax %", min_value=0.0, value=18.0)
                po_opts = {"No PO link": None} | {f"{p['number']} — {p['supplier']}": p["id"]
                                                  for p in erp.purchase_orders()}
                po_label = st.selectbox("Linked PO (optional)", list(po_opts))
                grn_opts = {"No GRN link": None} | {f"{g['number']} — {g['supplier']}": g["id"]
                                                    for g in erp.grns()}
                grn_label = st.selectbox("Linked GRN (optional)", list(grn_opts))
                if st.form_submit_button("Post purchase bill"):
                    run_action(lambda: erp.create_purchase_bill(
                        user, supplier_id, supplier_bill, bill_date.isoformat(),
                        due_date.isoformat(), taxable, tax, po_opts[po_label],
                        grn_opts[grn_label]), "Purchase bill {result} posted.")
            open_bills = [b for b in bills if b["status"] == "Posted" and b["balance"] > 0]
            if open_bills:
                with st.form("create-payment"):
                    st.subheader("Pay supplier (partial payment allowed)")
                    opts = {f"{b['number']} — {b['supplier']} balance ₹{b['balance']:,.0f}": b
                            for b in open_bills}
                    chosen = st.selectbox("Purchase bill", list(opts))
                    bill = opts[chosen]
                    amount = st.number_input("Payment amount (₹)", min_value=0.01,
                                             value=float(bill["balance"]))
                    mode = st.selectbox("Mode", ["Bank Transfer", "UPI", "Cheque", "Cash"])
                    reference = st.text_input("Reference")
                    if st.form_submit_button("Post / request payment"):
                        run_action(lambda: erp.create_supplier_payment(
                            user, bill["id"], amount, mode=mode, reference=reference),
                            "Payment {result} saved. Above-limit payments wait for approval.")
            posted_payments = [p for p in erp.supplier_payments() if p["status"] == "Posted"]
            if posted_payments:
                opts = {f"{p['number']} — ₹{p['amount']:,.0f} to {p['supplier']}": p["id"]
                        for p in posted_payments}
                chosen = st.selectbox("Posted payment to reverse", list(opts))
                if st.button("Reverse payment"):
                    run_action(lambda: erp.reverse_supplier_payment(user, opts[chosen]),
                               "Payment reversed; bill balance restored.")
        printable("PB", bills, "pb")
        printable("PAY", erp.supplier_payments(), "pay")
    with tab2:
        show_table(invoices, ["number", "customer", "so_number", "dispatch_number",
                              "invoice_date", "due_date", "taxable_amount", "tax_percent",
                              "total_amount", "received_amount", "balance", "display_status"])
        if erp.can(user, "finance"):
            with st.form("create-invoice"):
                st.subheader("Create sales invoice")
                customer_id = select("Customer", customers, key="inv-customer")
                invoice_date = st.date_input("Invoice date", value=date.today())
                due_date = st.date_input("Due date", value=date.today() + timedelta(days=30),
                                         key="inv-due")
                taxable = st.number_input("Taxable amount (₹)", min_value=0.0, value=0.0,
                                          key="inv-taxable")
                tax = st.number_input("Simple tax %", min_value=0.0, value=18.0, key="inv-tax")
                so_opts = {"No SO link": None} | {f"{o['number']} — {o['customer']}": o["id"]
                                                  for o in erp.sales_orders()}
                so_label = st.selectbox("Linked Sales Order (optional)", list(so_opts))
                dc_opts = {"No dispatch link": None} | {f"{d['number']} — {d['customer']}": d["id"]
                                                        for d in erp.dispatches()}
                dc_label = st.selectbox("Linked dispatch (optional)", list(dc_opts))
                if st.form_submit_button("Post sales invoice"):
                    run_action(lambda: erp.create_sales_invoice(
                        user, customer_id, invoice_date.isoformat(), due_date.isoformat(),
                        taxable, tax, so_opts[so_label], dc_opts[dc_label]),
                        "Sales invoice {result} posted.")
            open_invoices = [i for i in invoices if i["status"] == "Posted" and i["balance"] > 0]
            if open_invoices:
                with st.form("create-receipt"):
                    st.subheader("Receive from customer (partial receipt allowed)")
                    opts = {f"{i['number']} — {i['customer']} balance ₹{i['balance']:,.0f}": i
                            for i in open_invoices}
                    chosen = st.selectbox("Sales invoice", list(opts))
                    invoice = opts[chosen]
                    amount = st.number_input("Receipt amount (₹)", min_value=0.01,
                                             value=float(invoice["balance"]))
                    mode = st.selectbox("Mode", ["Bank Transfer", "UPI", "Cheque", "Cash"],
                                        key="rec-mode")
                    reference = st.text_input("Reference", key="rec-ref")
                    if st.form_submit_button("Post / request receipt"):
                        run_action(lambda: erp.create_customer_receipt(
                            user, invoice["id"], amount, mode=mode, reference=reference),
                            "Receipt {result} saved. Above-limit receipts wait for approval.")
            posted_receipts = [r for r in erp.customer_receipts() if r["status"] == "Posted"]
            if posted_receipts:
                opts = {f"{r['number']} — ₹{r['amount']:,.0f} from {r['customer']}": r["id"]
                        for r in posted_receipts}
                chosen = st.selectbox("Posted receipt to reverse", list(opts))
                if st.button("Reverse receipt"):
                    run_action(lambda: erp.reverse_customer_receipt(user, opts[chosen]),
                               "Receipt reversed; invoice balance restored.")
        printable("INV", invoices, "inv")
        printable("REC", erp.customer_receipts(), "rec")
    with tab3:
        st.subheader("Payable ageing (supplier bills)")
        show_table(fin["payable_ageing"])
        frame = show_table(erp.ageing_report("payable"))
        download_report(frame, "payable-ageing")
        st.subheader("Receivable ageing (customer invoices)")
        show_table(fin["receivable_ageing"])
        frame = show_table(erp.ageing_report("receivable"))
        download_report(frame, "receivable-ageing")
    with tab4:
        st.subheader("Payment register")
        frame = show_table(erp.supplier_payments())
        download_report(frame, "payment-register")
        st.subheader("Receipt register")
        frame = show_table(erp.customer_receipts())
        download_report(frame, "receipt-register")


def page_costing() -> None:
    st.title("CO — Order Costing & Margin")
    st.caption("Material + jobwork + labour + overhead − scrap recovery. "
               "If any cost is missing, margin shows Incomplete — never a fake number.")
    rows = erp.order_costing()
    frame = show_table(rows, ["number", "production_order", "sales_order", "finished_code",
                              "material_cost", "jobwork_cost", "labour_cost", "overhead_cost",
                              "scrap_recovery", "total_cost", "finished_qty", "cost_per_unit",
                              "sales_value", "gross_margin", "margin_percent",
                              "costing_status", "missing_fields"])
    download_report(frame, "order-costing-margin")
    complete = [r for r in rows if r["costing_status"] == "Complete"]
    if complete:
        chart = df([{"order": r["production_order"] or r["sales_order"] or r["number"],
                     "Total cost": r["total_cost"], "Sales value": r["sales_value"]}
                    for r in complete])
        st.plotly_chart(px.bar(chart, x="order", y=["Total cost", "Sales value"],
                               barmode="group", labels={"value": "Demo ₹", "order": "Order"}),
                        use_container_width=True)
    if erp.can(user, "costing"):
        with st.form("save-costing"):
            st.subheader("Create / update order costing")
            pro_opts = {"No Production Order": None} | {
                f"{o['number']} — {o['finished_code']} ({o['status']})": o["id"]
                for o in erp.production_orders()}
            pro_label = st.selectbox("Production Order", list(pro_opts),
                                     index=1 if len(pro_opts) > 1 else 0)
            so_opts = {"No Sales Order": None} | {
                f"{o['number']} — {o['customer']}": o["id"]
                for o in reversed(erp.sales_orders())}
            so_label = st.selectbox("Sales Order", list(so_opts),
                                    index=1 if len(so_opts) > 1 else 0)
            st.caption("Leave a cost blank (untick 'entered') to see Incomplete margin logic.")
            fields = {}
            for key, label in [("material_cost", "Material cost (₹)"),
                               ("jobwork_cost", "Jobwork cost (₹)"),
                               ("labour_cost", "Labour cost (₹)"),
                               ("overhead_cost", "Machine / overhead cost (₹)"),
                               ("scrap_recovery", "Scrap recovery (₹)"),
                               ("finished_qty", "Finished quantity (kg/unit)"),
                               ("sales_value", "Sales value (₹, without tax)")]:
                entered = st.checkbox(f"{label} entered", value=True, key=f"cost-entered-{key}")
                value = st.number_input(label, min_value=0.0, value=0.0, key=f"cost-{key}")
                fields[key] = value if entered else None
            remarks = st.text_input("Remarks")
            if st.form_submit_button("Save costing"):
                run_action(lambda: erp.save_order_costing(
                    user, pro_opts[pro_label], so_opts[so_label], remarks=remarks, **fields),
                    "Order costing {result} saved.")


def page_hr() -> None:
    st.title("HR — Employee Attendance Summary")
    st.caption("Fictional employees only. Attendance summary only — no payroll or salary calculation.")
    month = st.text_input("Month (YYYY-MM)", value=date.today().strftime("%Y-%m"))
    hr = erp.hr_dashboard(month)
    c = st.columns(4)
    c[0].metric("Active employees", hr["active_employees"])
    c[1].metric("Attendance records (month)", hr["attendance_records"])
    c[2].metric("Present today", hr["present_today"])
    c[3].metric("Average attendance %", hr["average_attendance_percent"] or 0)
    tab1, tab2, tab3 = st.tabs(["Monthly summary", "Attendance register", "Employees"])
    with tab1:
        frame = show_table(hr["summary"])
        download_report(frame, f"attendance-summary-{month}")
    with tab2:
        frame = show_table(erp.attendance_rows(month))
        download_report(frame, f"attendance-register-{month}")
        if erp.can(user, "hr"):
            employees = erp.list_masters("employees")
            with st.form("record-attendance"):
                st.subheader("Record daily attendance")
                employee_id = select("Employee", employees)
                att_date = st.date_input("Date", value=date.today())
                status = st.selectbox("Status", ["Present", "Absent", "Late", "Half Day", "Leave"])
                check_in = st.text_input("Check-in (HH:MM)", value="09:00")
                check_out = st.text_input("Check-out (HH:MM)", value="17:30")
                remarks = st.text_input("Remarks")
                if st.form_submit_button("Save attendance"):
                    run_action(lambda: erp.record_attendance(
                        user, employee_id, att_date.isoformat(), status,
                        check_in, check_out, remarks=remarks), "Attendance saved.")
    with tab3:
        show_table(erp.list_masters("employees"),
                   ["code", "name", "department", "designation", "joining_date", "status"])
        if erp.can(user, "hr"):
            with st.form("hr-add-employee"):
                code = st.text_input("Employee code"); name = st.text_input("Employee name")
                dept = st.text_input("Department"); designation = st.text_input("Designation")
                joining = st.date_input("Joining date", value=date.today(), key="hr-joining")
                if st.form_submit_button("Add employee"):
                    run_action(lambda: erp.add_employee(user, code, name, dept, designation,
                                                        joining.isoformat()), "Employee added.")


def page_approvals() -> None:
    st.title("Approvals & Audit")
    st.caption(f"Payments/receipts above ₹{erp.approval_threshold():,.0f} and stock adjustments "
               "requested by operations roles need Manager/Admin approval. "
               "The requester cannot approve their own request.")
    tab1, tab2, tab3 = st.tabs(["Approval inbox", "Request stock adjustment", "Audit log"])
    with tab1:
        pending = erp.approval_requests("Pending Approval")
        show_table(pending, ["number", "request_type", "document_number", "amount",
                             "requested_by", "requested_at", "status"])
        if pending and user["role"] in ("Admin", "Management"):
            opts = {f"{a['number']} — {a['request_type']} {a['document_number']} "
                    f"(by {a['requested_by']})": a for a in pending}
            chosen = st.selectbox("Pending request", list(opts))
            req = opts[chosen]
            reason = st.text_input("Decision reason")
            c1, c2 = st.columns(2)
            if c1.button("Approve", type="primary"):
                run_action(lambda: erp.decide_approval(user, req["id"], True, reason),
                           "Request approved and posted.")
            if c2.button("Reject"):
                run_action(lambda: erp.decide_approval(user, req["id"], False, reason),
                           "Request rejected. Nothing was posted.")
        elif pending:
            st.info("Your role can view pending requests. Manager/Admin approves them.")
        st.subheader("All approval requests")
        frame = show_table(erp.approval_requests())
        download_report(frame, "approval-requests")
    with tab2:
        if user["role"] != "Management":
            with st.form("request-adjustment"):
                item_id = select("Item", items, key="req-adj-item")
                heat = st.text_input("Heat/batch", key="req-adj-heat")
                location_id = select("Location", locations, ("code", "name"),
                                     key="req-adj-location")
                stock_type = st.selectbox("Stock type", ["Available", "QC Pending", "Blocked", "Scrap"])
                qty_change = st.number_input("Quantity change (+ add / − remove)", value=0.0)
                rate = st.number_input("Rate", min_value=0.0, key="req-adj-rate")
                reason = st.text_input("Reason (required)", key="req-adj-reason")
                if st.form_submit_button("Request adjustment approval"):
                    run_action(lambda: erp.request_stock_adjustment(
                        user, item_id, heat, location_id, stock_type, qty_change, reason, rate),
                        "Adjustment {result} requested. Stock changes only after approval.")
    with tab3:
        c1, c2, c3 = st.columns(3)
        action = c1.text_input("Filter action contains")
        username = c2.text_input("Filter username")
        doc_type = c3.text_input("Filter document type contains")
        frame = show_table(erp.audit_log(action or None, username or None, doc_type or None))
        download_report(frame, "audit-log")


def page_reports() -> None:
    st.title("Reports")
    names = ["Stock Summary", "Stock Ledger", "Low Stock", "Pending Purchase Orders",
             "Pending QC", "QC / Rejection Report", "Production Plan vs Actual",
             "Pending Jobwork", "Pending Sales Orders", "Dispatch Register",
             "Purchase Bills", "Sales Invoices", "Payable Ageing", "Receivable Ageing",
             "Payment Register", "Receipt Register", "Order Costing & Margin",
             "Attendance Summary", "Attendance Register", "Approval Requests", "Audit Log",
             "Stock Labels", "Import History", "Document Extractions", "Alerts",
             "Maintenance Orders", "Maintenance Plans", "Machine Master"]
    name = st.selectbox("Report", names)
    rows = erp.report(name)
    frame = show_table(rows)
    if not frame.empty:
        st.caption(f"{len(frame)} rows. Totals in this report come from the same ledger/documents as the dashboard.")
        download_report(frame, name.lower().replace(" ", "-").replace("/", "-"))


def page_admin() -> None:
    st.title("Admin")
    st.subheader("Company")
    st.json(company)
    st.subheader("Users (passwords are hashed; hashes are not shown)")
    show_table(erp.rows("SELECT id,username,display_name,role,active FROM users ORDER BY role,username"))
    with st.form("create-user"):
        username = st.text_input("New username")
        display = st.text_input("Display name")
        role = st.selectbox("Role", ROLES)
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Create user"):
            run_action(lambda: erp.create_user(username, display, role, password, actor=user),
                       "User created.")
    st.subheader("Approval limit")
    st.caption(f"Payments/receipts above ₹{erp.approval_threshold():,.0f} need Manager/Admin "
               "approval by a second user. Stock adjustments requested by other roles also need approval.")
    with st.form("approval-limit"):
        limit = st.number_input("Approval limit (₹)", min_value=0.0, value=erp.approval_threshold())
        if st.form_submit_button("Save approval limit"):
            run_action(lambda: erp.set_approval_threshold(user, limit), "Approval limit saved.")
    st.subheader("Opening stock / adjustment (Admin direct posting)")
    with st.form("adjustment"):
        item_id = select("Item", items, key="adj-item")
        heat = st.text_input("Heat/batch")
        location_id = select("Location", locations, ("code", "name"), key="adj-location")
        stock_type = st.selectbox("Stock type", ["Available", "QC Pending", "Blocked", "Scrap"])
        qty_change = st.number_input("Quantity change (+ add / − remove)", value=0.0)
        rate = st.number_input("Rate", min_value=0.0)
        reason = st.text_input("Reason (required)")
        adj_type = st.selectbox("Type", ["Opening Stock", "Adjustment"])
        if st.form_submit_button("Post adjustment"):
            run_action(lambda: erp.post_adjustment(user, item_id, heat, location_id, stock_type,
                                                   qty_change, reason, rate, adj_type),
                       "Adjustment {result} posted through stock ledger.")
    st.subheader("Demo data")
    st.warning("Reset deletes the local demo database contents and reloads fictional sample data. "
               "Never use this with real company data.")
    confirm = st.checkbox("I understand this resets local demo data")
    if st.button("Reset fictional sample data", disabled=not confirm):
        run_action(lambda: load_sample(erp, reset=True), "Fictional sample data reloaded.")
    st.subheader("Audit log")
    show_table(erp.report("Audit Log"))


def page_labels() -> None:
    st.title("Labels & Scan — Barcode / QR")
    st.caption("Print a QR label for a stock bundle/lot. Scan it with a USB scanner "
               "(it types the code), upload/camera-scan the QR photo, or type the code.")
    tabs = st.tabs(["Scan / Lookup", "Generate label", "All labels"])
    with tabs[0]:
        code = st.text_input("Label code (USB scanner or type here)",
                             placeholder="LBL-2026-0001", key="scan-code")
        uploaded = st.file_uploader("Or upload a QR photo", type=["png", "jpg", "jpeg"],
                                    key="scan-upload")
        with st.expander("Or take a QR photo with the camera"):
            camera = st.camera_input("QR camera", key="scan-camera",
                                     label_visibility="collapsed")
        if st.button("Look up label", type="primary"):
            try:
                scanned = code.strip()
                image = camera or uploaded
                if image is not None:
                    scanned = ERP.decode_qr_image(image.getvalue())
                st.session_state["label_lookup"] = erp.lookup_label(scanned)
            except ERPError as exc:
                st.error(str(exc))
        result = st.session_state.get("label_lookup")
        if result:
            label = result["label"]
            if label["status"] != "Active":
                st.warning(f"This label is {label['status']}. Do not use it for dispatch.")
            c = st.columns(4)
            c[0].metric("Label", label["code"])
            c[1].metric("Item", label["item_code"])
            c[2].metric("Heat / Batch", label["heat_batch"] or "—")
            c[3].metric("Current lot stock", f"{label['current_stock_qty']:g} {label['unit']}")
            show_table([label], ["item_name", "grade", "size", "qty", "unit", "location",
                                 "stock_type", "status", "source_document_type",
                                 "source_document_number", "reprint_count"])
            left, right = st.columns([1, 2])
            with left:
                try:
                    st.image(erp.label_qr_png(label["id"]), caption=label["code"], width=220)
                except ERPError as exc:
                    st.info(str(exc))
                filename, html = erp.printable_label_html(label["id"])
                st.download_button("Download printable label", html.encode(), filename,
                                   "text/html", key="label-print")
                if erp.can(user, "labels") and label["status"] == "Active":
                    if st.button("Reprint (count +1)"):
                        run_action(lambda: erp.reprint_label(user, label["id"]),
                                   "Label reprint recorded.")
                    if st.button("Cancel label"):
                        run_action(lambda: erp.cancel_label(user, label["id"], "Cancelled in UI"),
                                   "Label cancelled.")
            with right:
                st.subheader("Movement / traceability history")
                show_table(result["history"])
    with tabs[1]:
        lots = erp.stock_list()
        if not lots:
            st.info("No stock lots found. Receive material first.")
        elif erp.can(user, "labels"):
            lot_opts = {f"{r['item_code']} | {r['heat_batch'] or '-'} | {r['location']} | "
                        f"{r['stock_type']} | {r['qty']:g} {r['unit']}": r for r in lots}
            chosen = st.selectbox("Stock lot", list(lot_opts))
            lot = lot_opts[chosen]
            with st.form("create-label"):
                qty = st.number_input("Label quantity", min_value=0.0, value=float(lot["qty"]))
                source_type = st.text_input("Source document type", value="Stock Lot")
                source_number = st.text_input("Source document number")
                remarks = st.text_input("Remarks")
                if st.form_submit_button("Generate QR label", type="primary"):
                    location_id = next((loc["id"] for loc in locations
                                        if loc["code"] == lot["location"]), None)
                    run_action(lambda: erp.create_label(
                        user, lot["item_id"], lot["heat_batch"], location_id,
                        lot["stock_type"], qty, source_type, source_number, remarks),
                        "Label {result} generated. Open All labels to print it.")
        else:
            st.info("Your role can scan/lookup labels. Store/Production/Quality/Admin generates them.")
    with tabs[2]:
        labels = erp.stock_labels()
        frame = show_table(labels, ["code", "item_code", "item_name", "grade", "size",
                                    "heat_batch", "qty", "unit", "location", "stock_type",
                                    "current_stock_qty", "status", "reprint_count",
                                    "source_document_type", "source_document_number"])
        download_report(frame, "stock-labels")
        if labels:
            opts = {f"{l['code']} — {l['item_code']} {l['heat_batch'] or ''}": l for l in labels}
            chosen = st.selectbox("Print label", list(opts), key="print-label-select")
            label = opts[chosen]
            left, right = st.columns([1, 2])
            with left:
                try:
                    st.image(erp.label_qr_png(label["id"]), caption=label["code"], width=220)
                except ERPError as exc:
                    st.info(str(exc))
            with right:
                filename, html = erp.printable_label_html(label["id"])
                st.download_button("Download printable label HTML", html.encode(), filename,
                                   "text/html", key="label-print-all")
                st.caption("Open the downloaded file and press Print. The QR contains the "
                           "label code, item, heat/batch, quantity, location and stock type.")


def page_import() -> None:
    st.title("Import Centre — Excel / CSV")
    st.caption("Download a template, fill it, upload it, check the row-wise preview, "
               "then import. Good rows import even if some rows have errors. "
               "Opening stock posts through the stock ledger (Admin only).")
    import_type = st.selectbox("Import type", list(ERP.IMPORT_TEMPLATES))
    template = pd.DataFrame(erp.import_template(import_type))
    st.subheader("1. Template (fictional example row)")
    st.dataframe(template, use_container_width=True, hide_index=True)
    c1, c2 = st.columns(2)
    c1.download_button("Download CSV template", template.to_csv(index=False).encode(),
                       f"{import_type.lower().replace(' ', '-')}-template.csv", "text/csv")
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        template.to_excel(writer, index=False, sheet_name="Template")
    c2.download_button("Download Excel template", buffer.getvalue(),
                       f"{import_type.lower().replace(' ', '-')}-template.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.subheader("2. Upload and preview")
    duplicate_mode = st.radio("If a code already exists", ["skip", "update"], horizontal=True,
                              help="skip = keep existing master; update = overwrite with file values")
    uploaded = st.file_uploader("Upload CSV or Excel file", type=["csv", "xlsx", "xlsm"],
                                key=f"import-upload-{import_type}")
    if uploaded is not None:
        try:
            if uploaded.name.lower().endswith(".csv"):
                frame = pd.read_csv(uploaded, dtype=str).fillna("")
            else:
                frame = pd.read_excel(uploaded, dtype=str).fillna("")
            rows = frame.to_dict("records")
            st.write(f"**{uploaded.name}** — {len(rows)} rows")
            preview = erp.validate_import(user, import_type, rows, duplicate_mode)
            preview_frame = show_table(preview)
            counts = pd.Series([p["action"] for p in preview]).value_counts().to_dict() \
                if preview else {}
            st.info(f"Preview: {counts.get('insert', 0)} new, {counts.get('update', 0)} update, "
                    f"{counts.get('skip', 0)} skip, {counts.get('error', 0)} error. "
                    "Nothing is imported yet.")
            if st.button("Import good rows now", type="primary"):
                result = erp.import_rows(user, import_type, rows, uploaded.name, duplicate_mode)
                st.session_state["import_result"] = result
                st.rerun()
        except (ERPError, ValueError) as exc:
            st.error(str(exc))
    result = st.session_state.get("import_result")
    if result:
        st.success(f"Import {result['number']}: {result['success']} imported, "
                   f"{result['skipped']} skipped, {result['errors']} errors "
                   f"out of {result['total']} rows.")
        show_table(result["results"])
    st.subheader("Import history")
    frame = show_table(erp.import_history())
    download_report(frame, "import-history")


def page_extraction() -> None:
    st.title("Document Extraction — Invoice / MTC Review")
    st.markdown("<div class='demo-note'><b>Honest scope:</b> local rule-based extraction "
                "from text-based TXT/CSV/Excel/PDF files. No external AI/API key and "
                "no scanned-image OCR. Extracted values are <b>never posted "
                "automatically</b> — you review, edit and confirm, and only a "
                "<b>Draft</b> purchase bill / MTC record is created.</div>",
                unsafe_allow_html=True)
    tabs = st.tabs(["New extraction", "Review drafts", "MTC records"])
    with tabs[0]:
        if erp.can(user, "extraction"):
            c1, c2 = st.columns(2)
            if c1.button("Load fictional sample invoice"):
                sample = ROOT / "samples" / "sample_invoice.txt"
                st.session_state["extract-text"] = sample.read_text() if sample.exists() else ""
                st.session_state["extract-name"] = "sample_invoice.txt"
            if c2.button("Load fictional sample MTC"):
                sample = ROOT / "samples" / "sample_mtc.txt"
                st.session_state["extract-text"] = sample.read_text() if sample.exists() else ""
                st.session_state["extract-name"] = "sample_mtc.txt"
            uploaded = st.file_uploader(
                "Upload TXT / CSV / Excel / text-based PDF",
                type=["txt", "csv", "xlsx", "xlsm", "pdf"], key="extract-upload")
            if uploaded is not None and st.button("Read uploaded file into text box"):
                try:
                    st.session_state["extract-text"] = text_from_upload(
                        uploaded.name, uploaded.getvalue())
                    st.session_state["extract-name"] = uploaded.name
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
            text = st.text_area("Document text", height=260, key="extract-text")
            source_name = st.text_input("Source name",
                                        value=st.session_state.get("extract-name", "pasted-text"))
            if st.button("Extract fields for review", type="primary"):
                try:
                    record = erp.create_extraction(user, text, source_name)
                    flash(f"Extraction {record['number']} created for review "
                          f"(confidence {record['confidence']}%). Nothing was posted.")
                    st.rerun()
                except ERPError as exc:
                    st.error(str(exc))
        else:
            st.info("Your role can view extraction drafts. Accounts/Quality/Purchase/Admin creates them.")
    with tabs[1]:
        drafts = erp.document_extractions()
        if not drafts:
            st.info("No extraction records yet.")
        else:
            show_table([{k: d[k] for k in ("number", "document_type", "source_name",
                                           "status", "confidence", "target_type",
                                           "target_number", "created_by", "created_at")}
                        for d in drafts])
            opts = {f"{d['number']} — {d['document_type']} — {d['status']}": d for d in drafts}
            chosen = st.selectbox("Extraction record", list(opts))
            record = erp.document_extraction(opts[chosen]["id"])
            st.write(f"**Confidence:** {record['confidence']}%  •  **Status:** {record['status']}")
            for warning in record["warning_list"]:
                st.warning(warning)
            fields = record["reviewed_fields"] or record["fields"]
            if record["status"] == "Review" and erp.can(user, "extraction"):
                with st.form("review-extraction"):
                    st.subheader("Review and correct every field before confirming")
                    doc_type = st.selectbox(
                        "Document type", ["Invoice", "MTC"],
                        index=0 if fields.get("document_type") != "MTC" else 1)
                    c1, c2 = st.columns(2)
                    supplier_name = c1.text_input("Supplier (as extracted)",
                                                  value=fields.get("supplier") or "")
                    customer_name = c2.text_input("Customer", value=fields.get("customer") or "")
                    supplier_opts = {"Auto-match by name": None,
                                     **{f"{s['code']} — {s['name']}": s["id"] for s in suppliers}}
                    supplier_choice = st.selectbox("Supplier master (for draft bill/MTC)",
                                                   list(supplier_opts))
                    c1, c2, c3 = st.columns(3)
                    document_number = c1.text_input(
                        "Invoice / certificate number",
                        value=fields.get("document_number") or "")
                    document_date = c2.text_input("Document date (YYYY-MM-DD)",
                                                  value=fields.get("document_date") or "")
                    due_date = c3.text_input("Due date (YYYY-MM-DD)",
                                             value=fields.get("due_date") or "")
                    c1, c2, c3 = st.columns(3)
                    po_number = c1.text_input("PO number", value=fields.get("po_number") or "")
                    item_code = c2.text_input("Item code", value=fields.get("item_code") or "")
                    heat = c3.text_input("Heat / batch", value=fields.get("heat_batch") or "")
                    c1, c2, c3 = st.columns(3)
                    grade = c1.text_input("Grade", value=fields.get("grade") or "")
                    size = c2.text_input("Size", value=fields.get("size") or "")
                    quantity = c3.number_input("Quantity", min_value=0.0,
                                               value=float(fields.get("quantity") or 0))
                    c1, c2, c3 = st.columns(3)
                    rate = c1.number_input("Rate", min_value=0.0,
                                           value=float(fields.get("rate") or 0))
                    taxable = c2.number_input("Taxable amount", min_value=0.0,
                                              value=float(fields.get("taxable_amount") or 0))
                    tax_percent = c3.number_input("Tax %", min_value=0.0,
                                                  value=float(fields.get("tax_percent") or 0))
                    total = st.number_input("Total amount (check only)", min_value=0.0,
                                            value=float(fields.get("total_amount") or 0))
                    chemical = st.text_input("Chemical values",
                                             value=fields.get("chemical_values") or "")
                    mechanical = st.text_input("Mechanical values",
                                               value=fields.get("mechanical_values") or "")
                    confirm = st.form_submit_button(
                        "Confirm review and create DRAFT", type="primary")
                    reject = st.form_submit_button("Reject extraction")
                    reviewed = {
                        "document_type": doc_type, "supplier": supplier_name,
                        "customer": customer_name, "document_number": document_number,
                        "certificate_number": document_number,
                        "document_date": document_date or None, "due_date": due_date or None,
                        "po_number": po_number, "item_code": item_code,
                        "heat_batch": heat, "grade": grade, "size": size,
                        "quantity": quantity or None, "rate": rate or None,
                        "taxable_amount": taxable or None, "tax_percent": tax_percent,
                        "total_amount": total or None, "chemical_values": chemical,
                        "mechanical_values": mechanical,
                    }
                    if confirm:
                        run_action(lambda: erp.confirm_extraction(
                            user, record["id"], reviewed, supplier_opts[supplier_choice]),
                            "Draft created after human review: {result}")
                    if reject:
                        run_action(lambda: erp.reject_extraction(user, record["id"]),
                                   "Extraction rejected. Nothing was posted.")
            else:
                st.json(fields)
    with tabs[2]:
        frame = show_table(erp.mtc_records())
        download_report(frame, "mtc-records")


def page_alerts() -> None:
    st.title("Alerts")
    st.caption("Alerts are generated from live ERP data and deduplicated: the same "
               "pending item keeps one alert instead of creating a new one on every refresh.")
    if st.button("Refresh alerts from live data"):
        result = erp.sync_alerts()
        flash(f"Alerts refreshed: {result['live']} live conditions, "
              f"{result['created']} new, {result['resolved']} auto-resolved.")
        st.rerun()
    erp.sync_alerts()
    alerts = erp.alerts(user=user)
    c = st.columns(3)
    c[0].metric("Active alerts (your role)", len(alerts))
    c[1].metric("High severity", sum(1 for a in alerts if a["severity"] == "High"))
    c[2].metric("Acknowledged", sum(1 for a in alerts if a["status"] == "Acknowledged"))
    severity = st.selectbox("Severity filter", ["All", "High", "Medium", "Low"])
    shown = alerts if severity == "All" else [a for a in alerts if a["severity"] == severity]
    frame = show_table(shown, ["severity", "alert_type", "title", "message",
                               "document_type", "document_number", "due_date",
                               "status", "snooze_until", "acknowledged_by"])
    download_report(frame, "alerts")
    if shown:
        opts = {f"{a['severity']} — {a['title']} ({a['status']})": a for a in shown}
        chosen = st.selectbox("Alert action", list(opts))
        alert = opts[chosen]
        c1, c2, c3 = st.columns(3)
        if c1.button("Acknowledge"):
            run_action(lambda: erp.acknowledge_alert(user, alert["id"]),
                       "Alert acknowledged.")
        if c2.button("Snooze 3 days"):
            run_action(lambda: erp.snooze_alert(user, alert["id"], 3),
                       "Alert snoozed until {result}.")
        if c3.button("Resolve"):
            run_action(lambda: erp.resolve_alert(user, alert["id"]),
                       "Alert resolved. It will not repeat while the same condition is open.")


def page_analytics() -> None:
    st.title("Analytics")
    st.caption("Fictional demo data. Stock tables are the current snapshot; trend tables "
               "use the selected date range. Totals reconcile with documents and the stock ledger.")
    c1, c2 = st.columns(2)
    date_from = c1.date_input("From date", value=date.today() - timedelta(days=365))
    date_to = c2.date_input("To date", value=date.today())
    tables = erp.analytics(date_from.isoformat(), date_to.isoformat())
    name = st.selectbox("Analytics table", list(tables))
    rows = tables[name]
    frame = show_table(rows)
    if not frame.empty:
        numeric = [c for c in frame.columns
                   if pd.api.types.is_numeric_dtype(frame[c]) and c not in ("lots",)]
        label_col = frame.columns[0]
        if numeric and len(frame) > 1:
            chart_col = st.selectbox("Chart value", numeric)
            st.plotly_chart(px.bar(frame, x=label_col, y=chart_col,
                                   title=f"{name} — {chart_col}"),
                            use_container_width=True)
        download_report(frame, "analytics-" + name.lower().replace(" ", "-"))


def page_maintenance() -> None:
    st.title("PM — Plant Maintenance")
    data = erp.maintenance_dashboard()
    c = st.columns(5)
    c[0].metric("Machines", data["machines"])
    c[1].metric("Open orders", data["open_orders"])
    c[2].metric("Breakdowns open", data["breakdowns_open"])
    c[3].metric("Plans due in 7 days", data["due_7_days"])
    c[4].metric("Downtime / cost (completed)",
                f"{data['total_downtime_hours']:g} h / ₹{data['total_cost']:,.0f}")
    tabs = st.tabs(["Work orders", "Preventive plans", "Machines", "History & report"])
    employees = erp.list_masters("employees")
    machines = erp.machines()
    with tabs[0]:
        frame = show_table(erp.maintenance_orders(),
                           ["number", "machine_code", "machine_name", "order_type",
                            "priority", "title", "assigned_name", "scheduled_date",
                            "status", "downtime_hours", "total_cost"])
        download_report(frame, "maintenance-orders")
        if erp.can(user, "maintenance"):
            with st.form("create-maintenance-order"):
                st.subheader("Create work order / report breakdown")
                machine_id = select("Machine", machines, ("code", "name"),
                                    key="pm-order-machine")
                title = st.text_input("Title")
                order_type = st.selectbox("Type", ["Preventive", "Breakdown", "Inspection"])
                priority = st.selectbox("Priority", ["Low", "Medium", "High", "Critical"])
                description = st.text_area("Description")
                assigned_to = select("Assigned to", employees, ("code", "name"),
                                     key="pm-order-employee")
                scheduled = st.date_input("Scheduled date", value=date.today(),
                                          key="pm-order-date")
                if st.form_submit_button("Create work order", type="primary"):
                    run_action(lambda: erp.create_maintenance_order(
                        user, machine_id, title, order_type, priority, description,
                        assigned_to=assigned_to, scheduled_date=scheduled.isoformat()),
                        "Maintenance order {result} created.")
            open_orders = [o for o in erp.maintenance_orders()
                           if o["status"] in ("Open", "In Progress")]
            if open_orders:
                opts = {f"{o['number']} — {o['machine_code']} — {o['title']} "
                        f"({o['status']})": o for o in open_orders}
                chosen = st.selectbox("Open order action", list(opts))
                order = opts[chosen]
                if order["status"] == "Open" and st.button("Start work"):
                    run_action(lambda: erp.start_maintenance_order(user, order["id"]),
                               "Maintenance work started.")
                with st.form("complete-maintenance-order"):
                    st.subheader("Complete selected order")
                    downtime = st.number_input("Downtime hours", min_value=0.0, value=0.0)
                    spare = st.number_input("Spare/material cost (₹)", min_value=0.0)
                    labour = st.number_input("Labour cost (₹)", min_value=0.0)
                    other = st.number_input("Other cost (₹)", min_value=0.0)
                    remarks = st.text_input("Completion remarks")
                    if st.form_submit_button("Complete order", type="primary"):
                        run_action(lambda: erp.complete_maintenance_order(
                            user, order["id"], downtime_hours=downtime or None,
                            spare_cost=spare, labour_cost=labour, other_cost=other,
                            remarks=remarks), "Maintenance order completed: {result}")
                if st.button("Cancel selected order"):
                    run_action(lambda: erp.cancel_maintenance_order(user, order["id"]),
                               "Maintenance order cancelled.")
    with tabs[1]:
        frame = show_table(erp.maintenance_plans(),
                           ["number", "machine_code", "machine_name", "task",
                            "frequency_days", "next_due_date", "days_to_due",
                            "assigned_name", "status"])
        download_report(frame, "maintenance-plans")
        if erp.can(user, "maintenance"):
            with st.form("create-maintenance-plan"):
                st.subheader("Create preventive plan")
                machine_id = select("Machine", machines, ("code", "name"),
                                    key="pm-plan-machine")
                task = st.text_input("Task")
                frequency = st.number_input("Frequency (days)", min_value=1, value=90)
                next_due = st.date_input("Next due date", value=date.today(),
                                         key="pm-plan-date")
                assigned_to = select("Assigned to", employees, ("code", "name"),
                                     key="pm-plan-employee")
                remarks = st.text_input("Remarks", key="pm-plan-remarks")
                if st.form_submit_button("Create plan", type="primary"):
                    run_action(lambda: erp.create_maintenance_plan(
                        user, machine_id, task, int(frequency), next_due.isoformat(),
                        assigned_to, remarks), "Maintenance plan {result} created.")
    with tabs[2]:
        frame = show_table(machines, ["code", "name", "work_centre", "location", "status",
                                      "manufacturer", "model", "serial_number",
                                      "last_maintenance_date", "next_maintenance_date"])
        download_report(frame, "machines")
        if erp.can(user, "maintenance") or erp.can(user, "masters"):
            with st.form("add-machine"):
                st.subheader("Add machine")
                code = st.text_input("Machine code")
                name = st.text_input("Machine name")
                work_centre_id = select("Work centre", erp.list_masters("work_centres"),
                                        ("code", "name"), key="pm-machine-wc")
                location = st.text_input("Location")
                manufacturer = st.text_input("Manufacturer")
                model = st.text_input("Model")
                serial = st.text_input("Serial number")
                if st.form_submit_button("Add machine", type="primary"):
                    run_action(lambda: erp.add_machine(
                        user, code, name, work_centre_id, location,
                        manufacturer=manufacturer, model=model, serial_number=serial),
                        "Machine added.")
    with tabs[3]:
        st.subheader("Maintenance history")
        frame = show_table([o for o in erp.maintenance_orders()
                            if o["status"] in ("Completed", "Cancelled")])
        download_report(frame, "maintenance-history")
        st.subheader("Downtime and cost by machine")
        frame = show_table(erp.analytics()["Maintenance Downtime & Cost"])
        download_report(frame, "maintenance-downtime-cost")


ROUTES = {
    "Dashboard": page_dashboard,
    "Masters": page_masters,
    "MM — Purchase": page_purchase,
    "MM — GRN / Inward": page_grn,
    "QM — Quality": page_quality,
    "Stock & Traceability": page_stock,
    "PP — Production": page_production,
    "PP — Jobwork": page_jobwork,
    "SD — Sales & Dispatch": page_sales,
    "FI — Finance": page_finance,
    "CO — Costing": page_costing,
    "HR — Attendance": page_hr,
    "Approvals & Audit": page_approvals,
    "Reports": page_reports,
    "Admin": page_admin,
    "Labels & Scan": page_labels,
    "Import Centre": page_import,
    "Document Extraction": page_extraction,
    "Alerts": page_alerts,
    "Analytics": page_analytics,
    "PM — Maintenance": page_maintenance,
}
ROUTES[page]()
