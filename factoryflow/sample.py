"""Fictional sample data for FactoryFlow ERP.

Everything here is invented for learning/portfolio demonstration.  The sample
journey is created through the same business functions a user would call, so
loading it also exercises PO -> GRN -> QC -> production/jobwork -> dispatch.
"""
from __future__ import annotations

from datetime import date, timedelta

from .core import ERP

DEMO_USERS = [
    ("admin", "Demo Admin", "Admin", "admin123"),
    ("purchase", "Demo Purchase", "Purchase", "purchase123"),
    ("store", "Demo Store", "Store", "store123"),
    ("quality", "Demo Quality", "Quality", "quality123"),
    ("production", "Demo Production", "Production", "production123"),
    ("sales", "Demo Sales", "Sales", "sales123"),
    ("accounts", "Demo Accounts", "Accounts", "accounts123"),
    ("hr", "Demo HR", "HR", "hr123456"),
    ("maintenance", "Demo Maintenance", "Maintenance", "maintenance123"),
    ("manager", "Demo Manager", "Management", "manager123"),
]


def _id(erp: ERP, table: str, code: str) -> int:
    row = erp.one(f"SELECT id FROM {table} WHERE code=?", (code,))
    if not row:
        raise RuntimeError(f"Sample master missing: {table}.{code}")
    return int(row["id"])


def sample_counts(erp: ERP) -> dict[str, int]:
    tables = ["users", "suppliers", "customers", "items", "purchase_orders", "grns",
              "inspections", "production_orders", "jobwork_challans", "sales_orders",
              "dispatches", "stock_ledger", "purchase_bills", "sales_invoices",
              "supplier_payments", "customer_receipts", "order_costing", "employees",
              "attendance", "approval_requests", "stock_labels", "import_history",
              "document_extractions", "mtc_records", "alerts", "machines",
              "maintenance_plans", "maintenance_orders"]
    return {t: int(erp.scalar(f"SELECT COUNT(*) FROM {t}")) for t in tables}


def load_sample(erp: ERP, reset: bool = False) -> dict:
    if erp.scalar("SELECT COUNT(*) FROM users") and not reset:
        # Older demo database upgrade: add Phase 2, then Phase 3 sample once.
        upgraded = ensure_phase2_sample(erp)
        upgraded3 = ensure_phase3_sample(erp)
        return {"loaded": False, "phase2_upgraded": upgraded,
                "phase3_upgraded": upgraded3, "counts": sample_counts(erp)}
    if reset:
        erp.reset_all()
    erp.ensure_company()
    today = date.today()
    d = lambda days: (today + timedelta(days=days)).isoformat()  # noqa: E731

    users = {}
    for username, display, role, password in DEMO_USERS:
        erp.create_user(username, display, role, password)
        users[username] = erp.authenticate(username, password)
    admin, purchase, store = users["admin"], users["purchase"], users["store"]
    quality, production, sales = users["quality"], users["production"], users["sales"]

    erp.add_unit(admin, "KG", "Kilogram")
    erp.add_unit(admin, "PCS", "Pieces")
    erp.add_grade(admin, "SS-304", "Stainless steel 304 (sample)", "Demo standard")
    erp.add_grade(admin, "SS-316L", "Stainless steel 316L (sample)", "Demo standard")
    erp.add_warehouse(admin, "WH-01", "Main Warehouse (Demo)")
    wh = _id(erp, "warehouses", "WH-01")
    erp.add_location(admin, wh, "RAW-01", "Raw Material Area", "Raw")
    erp.add_location(admin, wh, "QC-01", "Quality Area", "QC")
    erp.add_location(admin, wh, "FG-01", "Finished Goods Area", "Finished")
    kg, pcs = _id(erp, "units", "KG"), _id(erp, "units", "PCS")
    g304, g316 = _id(erp, "grades", "SS-304"), _id(erp, "grades", "SS-316L")
    raw_loc, fg_loc = _id(erp, "locations", "RAW-01"), _id(erp, "locations", "FG-01")

    erp.add_supplier(purchase, "SUP-001", "Sample Metal Traders", "Material", "demo@example.com", "Vadodara (Demo)", "30 days")
    erp.add_supplier(purchase, "JOB-001", "Sample Jobworks", "Jobworker", "jobwork@example.com", "Vadodara (Demo)", "15 days")
    erp.add_supplier(purchase, "SUP-002", "Late Delivery Metals (Demo)", "Material", "", "Ahmedabad (Demo)", "30 days")
    erp.add_customer(sales, "CUS-001", "Sample Auto Components", "buyer@example.com", "Pune (Demo)", "30 days", 30)
    erp.add_customer(sales, "CUS-002", "Demo Engineering Works", "", "Surat (Demo)", "15 days", 15)

    erp.add_item(admin, "RAW-SS304-25", "Raw Bar SS-304 25 mm (Sample)", "Raw Material", kg, g304, "25 mm", 200, 150)
    erp.add_item(admin, "RAW-SS316-20", "Raw Bar SS-316L 20 mm (Sample)", "Raw Material", kg, g316, "20 mm", 100, 210)
    erp.add_item(admin, "FG-SS304-25", "Finished Bright Bar SS-304 25 mm (Sample)", "Finished Goods", kg, g304, "25 mm", 100, 260)
    erp.add_item(admin, "SCRAP-SS", "Stainless Scrap (Sample)", "Scrap", kg, g304, "", 0, 60)
    erp.add_item(admin, "PACK-BOX", "Packing Box (Sample)", "Consumable", pcs, None, "", 100, 45, heat_required=False)
    erp.add_work_centre(production, "WC-01", "Bright Bar Line 1 (Demo)", "Production", 1500)
    erp.add_employee(admin, "EMP-001", "Demo Operator One", "Production", "Operator",
                     joining_date=d(-400))
    erp.add_employee(admin, "EMP-002", "Demo Inspector One", "Quality", "Inspector",
                     joining_date=d(-320))

    raw = _id(erp, "items", "RAW-SS304-25")
    raw316 = _id(erp, "items", "RAW-SS316-20")
    finished = _id(erp, "items", "FG-SS304-25")
    scrap = _id(erp, "items", "SCRAP-SS")
    pack = _id(erp, "items", "PACK-BOX")
    supplier = _id(erp, "suppliers", "SUP-001")
    jobworker = _id(erp, "suppliers", "JOB-001")
    late_supplier = _id(erp, "suppliers", "SUP-002")
    customer = _id(erp, "customers", "CUS-001")
    customer2 = _id(erp, "customers", "CUS-002")
    wc = _id(erp, "work_centres", "WC-01")

    bom_id = erp.create_bom(production, finished,
                            [{"component_item_id": raw, "qty_per_unit": 1.05, "scrap_percent": 3}])

    # Opening demo stock (Admin adjustment document, ledger-backed).
    erp.post_adjustment(admin, finished, "H-DEMO-090", fg_loc, "Available", 200,
                        "Fictional opening stock for demo", rate=180, adjustment_type="Opening Stock")
    erp.post_adjustment(admin, pack, "", raw_loc, "Available", 40,
                        "Fictional opening stock for demo (low-stock example)", rate=45,
                        adjustment_type="Opening Stock")

    # ---- Complete Section 11 journey ----
    so_number = erp.create_sales_order(
        sales, customer, [{"item_id": finished, "qty": 1000, "rate": 260}],
        delivery_date=d(7), tax_percent=18, remarks="Fictional sample order")
    so_id = erp.one("SELECT id FROM sales_orders WHERE number=?", (so_number,))["id"]

    pr_number = erp.create_pr(purchase, [{"item_id": raw, "qty": 1200, "estimated_rate": 150}],
                              needed_date=d(2), remarks="Fictional sample requirement")
    pr_id = erp.one("SELECT id FROM purchase_requests WHERE number=?", (pr_number,))["id"]
    erp.approve_pr(purchase, pr_id)
    po_number = erp.create_po(purchase, supplier, [{"item_id": raw, "qty": 1200, "rate": 150}],
                              expected_date=d(1), tax_percent=18, pr_id=pr_id)
    po_id = erp.one("SELECT id FROM purchase_orders WHERE number=?", (po_number,))["id"]
    po_line = erp.po_lines(po_id)[0]
    grn_number = erp.create_grn(store, po_id,
                                [{"po_line_id": po_line["id"], "qty": 1200,
                                  "heat_batch": "H-DEMO-101", "location_id": raw_loc, "rate": 150}],
                                supplier_invoice="DEMO-INV-101", vehicle="DEMO-VEH-01")
    inspection = erp.inspections("Pending")[0]
    erp.inspect(quality, inspection["id"], accepted_qty=1150, rejected_qty=50,
                chemical_values="Demo values only: C 0.06, Cr 18.2, Ni 8.1",
                mechanical_values="Demo values only: UTS 620 MPa, hardness 210 HB",
                certificate_ref="DEMO-MTC-101", remarks="50 kg rejected in fictional sample")

    pro_number = erp.create_production_order(production, finished, 1000, bom_id=bom_id,
                                             work_centre_id=wc, due_date=d(5), heat_batch="H-DEMO-101")
    pro_id = erp.one("SELECT id FROM production_orders WHERE number=?", (pro_number,))["id"]
    erp.release_production(production, pro_id, reserve_location_id=raw_loc)
    erp.issue_material(production, pro_id, raw, "H-DEMO-101", raw_loc, 650)
    jw_number = erp.create_jobwork(
        production, jobworker,
        [{"sent_item_id": raw, "receive_item_id": finished, "heat_batch": "H-DEMO-101",
          "location_id": raw_loc, "qty_sent": 400, "rate": 18}],
        process="Demo peeling and polishing", production_order_id=pro_id, expected_date=d(4))
    jw_id = erp.one("SELECT id FROM jobwork_challans WHERE number=?", (jw_number,))["id"]
    jw_line = erp.jobwork_lines(jw_id)[0]
    erp.receive_jobwork(production, jw_id, jw_line["id"], received_qty=380,
                        scrap_qty=10, loss_qty=10, location_id=fg_loc)
    erp.confirm_production(production, pro_id, finished_qty=620, scrap_qty=20, loss_qty=10,
                           heat_batch="H-DEMO-101", location_id=fg_loc, scrap_item_id=scrap)

    erp.reserve_for_sales_order(sales, so_id, fg_loc, preferred_heat="H-DEMO-101")
    so_line = erp.so_lines(so_id)[0]
    dispatch_number = erp.create_dispatch(
        sales, so_id,
        [{"so_line_id": so_line["id"], "qty": 1000, "heat_batch": "H-DEMO-101", "location_id": fg_loc}],
        vehicle="DEMO-VEH-02", transporter="Demo Transport")

    # ---- Extra pending examples so the dashboard is alive ----
    overdue_po = erp.create_po(purchase, late_supplier, [{"item_id": raw316, "qty": 500, "rate": 210}],
                               expected_date=d(-2), tax_percent=18,
                               remarks="Fictional overdue delivery example")
    qc_po = erp.create_po(purchase, supplier, [{"item_id": raw316, "qty": 300, "rate": 210}],
                          expected_date=d(3), tax_percent=18)
    qc_po_id = erp.one("SELECT id FROM purchase_orders WHERE number=?", (qc_po,))["id"]
    qc_line = erp.po_lines(qc_po_id)[0]
    pending_grn = erp.create_grn(store, qc_po_id,
                                 [{"po_line_id": qc_line["id"], "qty": 250,
                                   "heat_batch": "H-DEMO-202", "location_id": raw_loc, "rate": 210}],
                                 supplier_invoice="DEMO-INV-202", vehicle="DEMO-VEH-03")
    pending_so = erp.create_sales_order(
        sales, customer2, [{"item_id": finished, "qty": 150, "rate": 265}],
        delivery_date=d(3), tax_percent=18, remarks="Fictional pending dispatch example")

    phase2 = ensure_phase2_sample(erp, {
        "purchase_order": po_number, "grn": grn_number, "sales_order": so_number,
        "dispatch": dispatch_number, "production_order": pro_number,
        "pending_sales_order": pending_so,
    })

    journey = {
        "sales_order": so_number, "purchase_request": pr_number, "purchase_order": po_number,
        "grn": grn_number, "production_order": pro_number, "jobwork_challan": jw_number,
        "dispatch": dispatch_number, "overdue_po": overdue_po,
        "pending_qc_grn": pending_grn, "pending_sales_order": pending_so,
        "heat_batch": "H-DEMO-101",
        "result": ("1,200 kg received; 1,150 accepted / 50 blocked; 1,050 kg used in "
                   "production+jobwork; 1,000 kg finished, 30 kg scrap, 20 kg loss; "
                   "1,000 kg dispatched with heat traceability."),
    }
    journey.update(phase2)
    journey.update(ensure_phase3_sample(erp))
    return {"loaded": True, "counts": sample_counts(erp), "journey": journey,
            "dashboard": erp.dashboard(), "finance": erp.finance_dashboard()}


def ensure_phase2_sample(erp: ERP, journey: dict | None = None) -> dict:
    """Add fictional Phase 2 finance/costing/HR sample once.

    Safe on a fresh Phase 1+2 load and on an old Phase 1 demo database:
    if the demo purchase bill already exists, nothing is duplicated.
    Only runs for the fictional Demo Steel Industries database.
    """
    if erp.company().get("name") != "Demo Steel Industries":
        return {}
    if erp.one("SELECT id FROM purchase_bills WHERE supplier_bill_number='DEMO-INV-101'"):
        return {}
    if not erp.one("SELECT id FROM users WHERE username='admin'"):
        return {}
    today = date.today()
    d = lambda days: (today + timedelta(days=days)).isoformat()  # noqa: E731

    # HR demo user may be missing in a Phase 1 database.
    if not erp.one("SELECT id FROM users WHERE username='hr'"):
        erp.create_user("hr", "Demo HR", "HR", "hr123456")
    admin = erp.authenticate("admin", "admin123")
    accounts = erp.authenticate("accounts", "accounts123")
    manager = erp.authenticate("manager", "manager123")
    hr = erp.authenticate("hr", "hr123456")
    store = erp.authenticate("store", "store123")
    if not all([admin, accounts, manager, hr, store]):
        return {}

    journey = journey or {}
    def doc_id(table, number):
        if not number:
            return None
        row = erp.one(f"SELECT id FROM {table} WHERE number=?", (number,))
        return row["id"] if row else None

    po_id = doc_id("purchase_orders", journey.get("purchase_order"))
    grn_id = doc_id("grns", journey.get("grn"))
    so_id = doc_id("sales_orders", journey.get("sales_order"))
    dispatch_id = doc_id("dispatches", journey.get("dispatch"))
    pro_id = doc_id("production_orders", journey.get("production_order"))
    pending_so_id = doc_id("sales_orders", journey.get("pending_sales_order"))
    if po_id is None:  # old Phase 1 DB: find the main journey documents
        grn = erp.one("SELECT * FROM grns WHERE supplier_invoice='DEMO-INV-101'")
        if grn:
            grn_id, po_id = grn["id"], grn["po_id"]
        disp = erp.one("SELECT * FROM dispatches WHERE status='Posted' ORDER BY id LIMIT 1")
        if disp:
            dispatch_id, so_id = disp["id"], disp["so_id"]
        pro = erp.one("SELECT id FROM production_orders ORDER BY id LIMIT 1")
        pro_id = pro["id"] if pro else None
        pending = erp.one(
            "SELECT id FROM sales_orders WHERE status='Confirmed' ORDER BY id DESC LIMIT 1")
        pending_so_id = pending["id"] if pending else None

    supplier = _id(erp, "suppliers", "SUP-001")
    late_supplier = _id(erp, "suppliers", "SUP-002")
    customer = _id(erp, "customers", "CUS-001")
    customer2 = _id(erp, "customers", "CUS-002")

    # FI: main bill (1,200 kg x ₹150 = ₹180,000 + 18% tax) + partial payment.
    bill_number = erp.create_purchase_bill(
        accounts, supplier, "DEMO-INV-101", d(0), d(30), 180000, 18,
        po_id=po_id, grn_id=grn_id, remarks="Fictional sample purchase bill")
    bill_id = erp.one("SELECT id FROM purchase_bills WHERE number=?", (bill_number,))["id"]
    payment_number = erp.create_supplier_payment(
        accounts, bill_id, 100000, payment_date=d(0), mode="Bank Transfer",
        reference="DEMO-PAY-REF-01")
    pending = [a for a in erp.approval_requests("Pending Approval")
               if a["document_number"] == payment_number]
    if pending:
        erp.decide_approval(manager, pending[0]["id"], True,
                            "Demo approval: amount above ₹50,000 limit")

    # FI: overdue payable example (31-60 day ageing bucket).
    overdue_bill = erp.create_purchase_bill(
        accounts, late_supplier, "DEMO-OLD-501", d(-75), d(-45), 50000, 18,
        remarks="Fictional overdue payable example")

    # FI: main sales invoice (1,000 kg x ₹260 = ₹260,000 + 18% tax) + partial receipt.
    invoice_number = erp.create_sales_invoice(
        accounts, customer, d(0), d(30), 260000, 18, so_id=so_id,
        dispatch_id=dispatch_id, remarks="Fictional sample sales invoice")
    invoice_id = erp.one("SELECT id FROM sales_invoices WHERE number=?", (invoice_number,))["id"]
    receipt_number = erp.create_customer_receipt(
        accounts, invoice_id, 150000, receipt_date=d(0), mode="Bank Transfer",
        reference="DEMO-REC-REF-01")
    pending = [a for a in erp.approval_requests("Pending Approval")
               if a["document_number"] == receipt_number]
    if pending:
        erp.decide_approval(manager, pending[0]["id"], True,
                            "Demo approval: amount above ₹50,000 limit")

    # FI: overdue receivable example (90+ day ageing bucket), linked to pending SO.
    overdue_invoice = erp.create_sales_invoice(
        accounts, customer2, d(-130), d(-100), 20000, 18, so_id=pending_so_id,
        remarks="Fictional overdue receivable example")

    # CO: costing for the sample journey.
    costing_number = erp.save_order_costing(
        accounts, production_order_id=pro_id, sales_order_id=so_id,
        material_cost=157500, jobwork_cost=7200, labour_cost=12000,
        overhead_cost=8000, scrap_recovery=1800, finished_qty=1000,
        sales_value=260000,
        remarks="Fictional sample costing: material 1,050 kg x ₹150, jobwork 400 kg x ₹18")

    # HR: fictional employees + last 5 days attendance.
    extra_employees = [
        ("EMP-003", "Demo Store Assistant", "Store", "Assistant", -210),
        ("EMP-004", "Demo Accounts Executive", "Accounts", "Executive", -180),
        ("EMP-005", "Demo Sales Executive", "Sales", "Executive", -150),
        ("EMP-006", "Demo Production Supervisor", "Production", "Supervisor", -500),
    ]
    for code, name, dept, designation, joined in extra_employees:
        if not erp.one("SELECT id FROM employees WHERE code=?", (code,)):
            erp.add_employee(hr, code, name, dept, designation, joining_date=d(joined))
    # Backfill joining dates for Phase 1 employees.
    erp.conn.execute("UPDATE employees SET joining_date=? WHERE code='EMP-001' AND joining_date IS NULL", (d(-400),))
    erp.conn.execute("UPDATE employees SET joining_date=? WHERE code='EMP-002' AND joining_date IS NULL", (d(-320),))
    erp.conn.commit()

    statuses = {
        "EMP-001": ["Present", "Present", "Late", "Present", "Present"],
        "EMP-002": ["Present", "Present", "Present", "Leave", "Present"],
        "EMP-003": ["Present", "Absent", "Present", "Present", "Half Day"],
        "EMP-004": ["Present", "Present", "Present", "Present", "Late"],
        "EMP-005": ["Late", "Present", "Present", "Present", "Present"],
        "EMP-006": ["Present", "Present", "Present", "Present", "Present"],
    }
    attendance_count = 0
    for code, days in statuses.items():
        emp_id = _id(erp, "employees", code)
        for offset, status in zip(range(-4, 1), days):
            if erp.one("SELECT id FROM attendance WHERE employee_id=? AND attendance_date=?",
                       (emp_id, d(offset))):
                continue
            check_in, check_out = ("09:00", "17:30") if status in ("Present", "Late") else ("", "")
            if status == "Late":
                check_in = "09:25"
            if status == "Half Day":
                check_in, check_out = "09:00", "13:00"
            erp.record_attendance(hr, emp_id, d(offset), status, check_in, check_out,
                                  remarks="Fictional sample attendance")
            attendance_count += 1

    # Approvals: one pending stock-adjustment request for the demo inbox.
    pack = _id(erp, "items", "PACK-BOX")
    raw_loc = _id(erp, "locations", "RAW-01")
    pending_adjustment = erp.request_stock_adjustment(
        store, pack, "", raw_loc, "Available", 10,
        "Fictional demo request: packing boxes found in store count", rate=45)

    return {
        "purchase_bill": bill_number, "supplier_payment": payment_number,
        "overdue_purchase_bill": overdue_bill, "sales_invoice": invoice_number,
        "customer_receipt": receipt_number, "overdue_sales_invoice": overdue_invoice,
        "order_costing": costing_number, "attendance_records": attendance_count,
        "pending_adjustment": pending_adjustment,
        "finance_result": ("Bill ₹212,400, paid ₹100,000, balance ₹112,400; "
                           "invoice ₹306,800, received ₹150,000, balance ₹156,800; "
                           "plus overdue payable ₹59,000 and overdue receivable ₹23,600."),
    }



SAMPLE_INVOICE_TEXT = """TAX INVOICE (FICTIONAL SAMPLE)
Supplier: Sample Metal Traders
Customer: Demo Steel Industries
Invoice No: DEMO-EXT-INV-9001
Invoice Date: 2026-12-15
Due Date: 2027-01-14
PO No: PO-DEMO-9001
Item Code: RAW-SS304-25
Grade: SS-304
Size: 25 mm
Heat No: H-DEMO-901
Quantity: 500 kg
Rate: 150
Taxable Amount: 75000
GST: 18%
Tax Amount: 13500
Grand Total: 88500
"""

SAMPLE_MTC_TEXT = """MILL TEST CERTIFICATE / MTC (FICTIONAL SAMPLE, not a legal certificate)
Supplier: Sample Metal Traders
Certificate No: DEMO-MTC-9001
Certificate Date: 2026-12-15
Item Code: RAW-SS304-25
Grade: SS-304
Size: 25 mm
Heat No: H-DEMO-901
Quantity: 500 kg
Chemical Analysis: C 0.06, Cr 18.2, Ni 8.1 (demo values)
Mechanical Properties: UTS 620 MPa, hardness 210 HB (demo values)
"""


def ensure_phase3_sample(erp: ERP) -> dict:
    """Add fictional Phase 3 labels/PM/extraction/alerts sample once.

    Safe on a fresh load and on an old Phase 1/2 demo database: the demo
    machine code is the marker, so reloads never duplicate Phase 3 data.
    """
    if erp.company().get("name") != "Demo Steel Industries":
        return {}
    if not erp.one("SELECT id FROM users WHERE username='admin'"):
        return {}
    if not erp.one("SELECT id FROM users WHERE username='maintenance'"):
        erp.create_user("maintenance", "Demo Maintenance", "Maintenance",
                        "maintenance123")
    if erp.one("SELECT id FROM machines WHERE code='MCH-001'"):
        erp.sync_alerts()
        return {}
    admin = erp.authenticate("admin", "admin123")
    store = erp.authenticate("store", "store123")
    accounts = erp.authenticate("accounts", "accounts123")
    maintenance = erp.authenticate("maintenance", "maintenance123")
    if not all([admin, store, accounts, maintenance]):
        return {}
    today = date.today()
    d = lambda days: (today + timedelta(days=days)).isoformat()  # noqa: E731

    # QR labels for existing fictional stock lots (only where stock exists).
    label_specs = [
        ("FG-SS304-25", "H-DEMO-090", "FG-01", "Available", 200,
         "Opening Stock", "Demo opening lot"),
        ("RAW-SS304-25", "H-DEMO-101", "RAW-01", "Available", 100,
         "QC Inspection", "Accepted demo lot"),
        ("RAW-SS304-25", "H-DEMO-101", "RAW-01", "Blocked", 50,
         "QC Inspection", "Rejected demo lot"),
        ("RAW-SS316-20", "H-DEMO-202", "RAW-01", "QC Pending", 250,
         "GRN", "Pending QC demo lot"),
        ("PACK-BOX", "", "RAW-01", "Available", 40,
         "Opening Stock", "Packing demo lot"),
    ]
    labels = []
    for item_code, heat, location_code, stock_type, qty, source_type, source_no in label_specs:
        item = erp.one("SELECT id FROM items WHERE code=?", (item_code,))
        location = erp.one("SELECT id FROM locations WHERE code=?", (location_code,))
        if not item or not location:
            continue
        if erp.stock_qty(item["id"], stock_type, heat or None, location["id"]) < qty - 1e-9:
            continue
        labels.append(erp.create_label(
            store, item["id"], heat, location["id"], stock_type, qty,
            source_document_type=source_type, source_document_number=source_no,
            remarks="Fictional sample bundle label"))

    # PM: fictional machines, preventive plans and work orders.
    wc_row = erp.one("SELECT id FROM work_centres WHERE code='WC-01'")
    wc = wc_row["id"] if wc_row else None
    supervisor = erp.one("SELECT id FROM employees WHERE code='EMP-006'")
    assigned = supervisor["id"] if supervisor else None
    m1 = erp.add_machine(maintenance, "MCH-001", "Peeling Machine 1 (Demo)", wc,
                         "Production Bay A (Demo)", "Running", "Demo Machines",
                         "PM-100", "DEMO-SN-001", d(-87), d(3))
    m2 = erp.add_machine(maintenance, "MCH-002", "Polishing Machine 1 (Demo)", wc,
                         "Production Bay B (Demo)", "Running", "Demo Machines",
                         "PL-200", "DEMO-SN-002", d(-10), d(80))
    m3 = erp.add_machine(maintenance, "MCH-003", "Cutting Saw 1 (Demo)", wc,
                         "Cutting Area (Demo)", "Running", "Demo Machines",
                         "CS-50", "DEMO-SN-003", d(-40), d(-2))
    plan1 = erp.create_maintenance_plan(
        maintenance, m1, "Lubrication and belt check (demo)", 90, d(3),
        assigned_to=assigned, remarks="Fictional preventive plan")
    plan2 = erp.create_maintenance_plan(
        maintenance, m3, "Blade guard and calibration check (demo)", 30, d(-2),
        assigned_to=assigned, remarks="Fictional overdue preventive plan")
    completed = erp.create_maintenance_order(
        maintenance, m2, "Monthly polishing machine service (demo)",
        order_type="Preventive", priority="Medium",
        description="Fictional completed preventive service",
        assigned_to=assigned, scheduled_date=d(-10))
    completed_id = erp.one("SELECT id FROM maintenance_orders WHERE number=?",
                           (completed,))["id"]
    erp.start_maintenance_order(maintenance, completed_id,
                                start_at=f"{d(-10)}T09:00:00")
    erp.complete_maintenance_order(
        maintenance, completed_id, end_at=f"{d(-10)}T11:30:00",
        spare_cost=2500, labour_cost=1500, other_cost=500,
        remarks="Fictional sample service completed")
    breakdown = erp.create_maintenance_order(
        maintenance, m3, "Saw blade vibration reported (demo)",
        order_type="Breakdown", priority="High",
        description="Fictional breakdown example for alert demo",
        assigned_to=assigned, scheduled_date=d(0),
        reported_by="Demo Production Supervisor")

    # Extraction review drafts (nothing posted; human review still required).
    extractions = []
    if not erp.one("SELECT id FROM document_extractions WHERE source_name='sample_invoice.txt'"):
        extractions.append(erp.create_extraction(
            accounts, SAMPLE_INVOICE_TEXT, "sample_invoice.txt")["number"])
    if not erp.one("SELECT id FROM document_extractions WHERE source_name='sample_mtc.txt'"):
        extractions.append(erp.create_extraction(
            admin, SAMPLE_MTC_TEXT, "sample_mtc.txt")["number"])

    alerts = erp.sync_alerts()
    return {
        "labels": labels, "machines": ["MCH-001", "MCH-002", "MCH-003"],
        "maintenance_plans": [plan1, plan2],
        "completed_maintenance": completed, "breakdown_order": breakdown,
        "extraction_drafts": extractions, "alerts_created": alerts["created"],
        "phase3_result": (
            f"{len(labels)} QR labels, 3 demo machines, 2 preventive plans "
            "(1 due soon, 1 overdue), 1 completed service (2.5 h downtime, "
            "₹4,500 cost), 1 open breakdown and 2 extraction review drafts."),
    }
