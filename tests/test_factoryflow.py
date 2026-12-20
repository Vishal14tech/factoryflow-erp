import tempfile
import unittest
from pathlib import Path

from factoryflow.core import ERP, ERPError
from factoryflow.sample import load_sample


class FactoryFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.erp = ERP(Path(self.tmp.name) / "test.db")
        load_sample(self.erp, reset=True)
        self.admin = self.erp.authenticate("admin", "admin123")
        self.purchase = self.erp.authenticate("purchase", "purchase123")
        self.store = self.erp.authenticate("store", "store123")
        self.quality = self.erp.authenticate("quality", "quality123")
        self.production = self.erp.authenticate("production", "production123")
        self.sales = self.erp.authenticate("sales", "sales123")
        self.manager = self.erp.authenticate("manager", "manager123")

    def tearDown(self):
        self.erp.close()
        self.tmp.cleanup()

    def item(self, code):
        return self.erp.one("SELECT id FROM items WHERE code=?", (code,))["id"]

    def location(self, code):
        return self.erp.one("SELECT id FROM locations WHERE code=?", (code,))["id"]

    def test_login_and_password_hash(self):
        self.assertIsNotNone(self.admin)
        self.assertIsNone(self.erp.authenticate("admin", "wrong"))
        stored = self.erp.one("SELECT password_hash FROM users WHERE username='admin'")["password_hash"]
        self.assertNotIn("admin123", stored)
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))

    def test_role_permissions(self):
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        with self.assertRaises(ERPError):
            self.erp.create_po(self.quality, supplier,
                               [{"item_id": self.item("RAW-SS304-25"), "qty": 1, "rate": 1}])
        with self.assertRaises(ERPError):
            self.erp.create_sales_order(self.manager, 1,
                                        [{"item_id": self.item("FG-SS304-25"), "qty": 1, "rate": 1}])
        self.assertTrue(self.erp.can(self.admin, "anything"))

    def test_sample_journey_result_and_traceability(self):
        raw = self.item("RAW-SS304-25")
        finished = self.item("FG-SS304-25")
        self.assertEqual(self.erp.stock_qty(raw, "Available", "H-DEMO-101"), 100)
        self.assertEqual(self.erp.stock_qty(raw, "Blocked", "H-DEMO-101"), 50)
        self.assertEqual(self.erp.stock_qty(finished, "Available", "H-DEMO-090"), 200)
        self.assertEqual(self.erp.stock_qty(finished, "Available", "H-DEMO-101"), 0)
        pro = self.erp.one("SELECT * FROM production_orders WHERE number LIKE 'PRO-%'")
        self.assertEqual((pro["produced_qty"], pro["scrap_qty"], pro["loss_qty"], pro["status"]),
                         (1000, 30, 20, "Completed"))
        trace = self.erp.trace_heat("H-DEMO-101")
        doc_types = {r["document_type"] for r in trace}
        self.assertTrue({"GRN", "QC Inspection", "Material Issue", "Jobwork Challan",
                         "Jobwork Receipt", "Production Confirmation", "Dispatch"} <= doc_types)

    def test_sample_reload_does_not_duplicate(self):
        before = self.erp.scalar("SELECT COUNT(*) FROM purchase_orders")
        result = load_sample(self.erp, reset=False)
        self.assertFalse(result["loaded"])
        self.assertEqual(self.erp.scalar("SELECT COUNT(*) FROM purchase_orders"), before)

    def test_document_numbering(self):
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        number = self.erp.create_po(self.purchase, supplier,
                                    [{"item_id": self.item("PACK-BOX"), "qty": 10, "rate": 45}])
        self.assertRegex(number, r"^PO-\d{4}-\d{4}$")
        number2 = self.erp.create_po(self.purchase, supplier,
                                     [{"item_id": self.item("PACK-BOX"), "qty": 10, "rate": 45}])
        self.assertNotEqual(number, number2)

    def test_grn_qc_split_and_validations(self):
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        raw = self.item("RAW-SS304-25")
        po = self.erp.create_po(self.purchase, supplier, [{"item_id": raw, "qty": 100, "rate": 150}])
        po_id = self.erp.one("SELECT id FROM purchase_orders WHERE number=?", (po,))["id"]
        line = self.erp.po_lines(po_id)[0]
        with self.assertRaises(ERPError):  # more than PO balance
            self.erp.create_grn(self.store, po_id,
                                [{"po_line_id": line["id"], "qty": 101, "heat_batch": "H-T1",
                                  "location_id": self.location("RAW-01")}],
                                supplier_invoice="TEST-1")
        grn = self.erp.create_grn(self.store, po_id,
                                  [{"po_line_id": line["id"], "qty": 100, "heat_batch": "H-T1",
                                    "location_id": self.location("RAW-01")}],
                                  supplier_invoice="TEST-1")
        self.assertEqual(self.erp.stock_qty(raw, "QC Pending", "H-T1"), 100)
        with self.assertRaises(ERPError):  # duplicate supplier invoice
            po2 = self.erp.create_po(self.purchase, supplier, [{"item_id": raw, "qty": 10, "rate": 150}])
            po2_id = self.erp.one("SELECT id FROM purchase_orders WHERE number=?", (po2,))["id"]
            line2 = self.erp.po_lines(po2_id)[0]
            self.erp.create_grn(self.store, po2_id,
                                [{"po_line_id": line2["id"], "qty": 10, "heat_batch": "H-T2",
                                  "location_id": self.location("RAW-01")}],
                                supplier_invoice="TEST-1")
        insp = [i for i in self.erp.inspections("Pending") if i["heat_batch"] == "H-T1"][0]
        with self.assertRaises(ERPError):  # accepted + rejected != GRN qty
            self.erp.inspect(self.quality, insp["id"], 90, 5)
        status = self.erp.inspect(self.quality, insp["id"], 90, 10)
        self.assertEqual(status, "Partially Accepted")
        self.assertEqual(self.erp.stock_qty(raw, "Available", "H-T1"), 90)
        self.assertEqual(self.erp.stock_qty(raw, "Blocked", "H-T1"), 10)
        self.assertEqual(self.erp.stock_qty(raw, "QC Pending", "H-T1"), 0)
        self.assertTrue(grn.startswith("GRN-"))

    def test_negative_stock_blocked(self):
        finished = self.item("FG-SS304-25")
        customer = self.erp.one("SELECT id FROM customers WHERE code='CUS-001'")["id"]
        so = self.erp.create_sales_order(self.sales, customer,
                                         [{"item_id": finished, "qty": 9999, "rate": 260}])
        so_id = self.erp.one("SELECT id FROM sales_orders WHERE number=?", (so,))["id"]
        line = self.erp.so_lines(so_id)[0]
        with self.assertRaises(ERPError):
            self.erp.create_dispatch(self.sales, so_id,
                                     [{"so_line_id": line["id"], "qty": 9999,
                                       "heat_batch": "H-DEMO-090",
                                       "location_id": self.location("FG-01")}])

    def test_production_issue_confirmation_loss_validation(self):
        raw, finished = self.item("RAW-SS304-25"), self.item("FG-SS304-25")
        bom = self.erp.one("SELECT id FROM boms LIMIT 1")["id"]
        pro = self.erp.create_production_order(self.production, finished, 50, bom_id=bom,
                                               heat_batch="H-DEMO-101")
        pro_id = self.erp.one("SELECT id FROM production_orders WHERE number=?", (pro,))["id"]
        self.erp.release_production(self.production, pro_id, self.location("RAW-01"))
        self.erp.issue_material(self.production, pro_id, raw, "H-DEMO-101",
                                self.location("RAW-01"), 50)
        with self.assertRaises(ERPError):  # output+scrap+loss > issued
            self.erp.confirm_production(self.production, pro_id, 49, 1, 1,
                                        "H-DEMO-101", self.location("FG-01"))
        self.erp.confirm_production(self.production, pro_id, 48, 1, 1,
                                    "H-DEMO-101", self.location("FG-01"))
        order = self.erp.one("SELECT * FROM production_orders WHERE id=?", (pro_id,))
        self.assertEqual(order["produced_qty"], 48)

    def test_jobwork_send_receive_pending(self):
        raw, finished = self.item("RAW-SS304-25"), self.item("FG-SS304-25")
        jobworker = self.erp.one("SELECT id FROM suppliers WHERE code='JOB-001'")["id"]
        jw = self.erp.create_jobwork(
            self.production, jobworker,
            [{"sent_item_id": raw, "receive_item_id": finished, "heat_batch": "H-DEMO-101",
              "location_id": self.location("RAW-01"), "qty_sent": 40}],
            process="Demo process")
        jw_id = self.erp.one("SELECT id FROM jobwork_challans WHERE number=?", (jw,))["id"]
        self.assertEqual(self.erp.stock_qty(raw, "With Jobworker", "H-DEMO-101"), 40)
        line = self.erp.jobwork_lines(jw_id)[0]
        with self.assertRaises(ERPError):
            self.erp.receive_jobwork(self.production, jw_id, line["id"], 40, 1, 0,
                                     self.location("FG-01"))
        self.erp.receive_jobwork(self.production, jw_id, line["id"], 38, 1, 1,
                                 self.location("FG-01"))
        self.assertEqual(self.erp.stock_qty(raw, "With Jobworker", "H-DEMO-101"), 0)
        challan = self.erp.one("SELECT * FROM jobwork_challans WHERE id=?", (jw_id,))
        self.assertEqual(challan["status"], "Fully Received")

    def test_sales_reserve_dispatch_and_reverse(self):
        finished = self.item("FG-SS304-25")
        customer = self.erp.one("SELECT id FROM customers WHERE code='CUS-002'")["id"]
        so = self.erp.create_sales_order(self.sales, customer,
                                         [{"item_id": finished, "qty": 50, "rate": 265}])
        so_id = self.erp.one("SELECT id FROM sales_orders WHERE number=?", (so,))["id"]
        reserved = self.erp.reserve_for_sales_order(self.sales, so_id, self.location("FG-01"),
                                                    preferred_heat="H-DEMO-090")
        self.assertEqual(reserved, 50)
        self.assertEqual(self.erp.stock_qty(finished, "Reserved", "H-DEMO-090"), 50)
        line = self.erp.so_lines(so_id)[0]
        dc = self.erp.create_dispatch(self.sales, so_id,
                                      [{"so_line_id": line["id"], "qty": 50,
                                        "heat_batch": "H-DEMO-090",
                                        "location_id": self.location("FG-01")}])
        self.assertEqual(self.erp.stock_qty(finished, "Reserved", "H-DEMO-090"), 0)
        dc_id = self.erp.one("SELECT id FROM dispatches WHERE number=?", (dc,))["id"]
        self.erp.reverse_dispatch(self.sales, dc_id)
        self.assertEqual(self.erp.stock_qty(finished, "Available", "H-DEMO-090"), 200)
        order = self.erp.one("SELECT * FROM sales_orders WHERE id=?", (so_id,))
        self.assertEqual(order["status"], "Confirmed")

    def test_cancel_rules(self):
        pr = self.erp.create_pr(self.purchase,
                                [{"item_id": self.item("PACK-BOX"), "qty": 10, "estimated_rate": 45}])
        pr_id = self.erp.one("SELECT id FROM purchase_requests WHERE number=?", (pr,))["id"]
        self.erp.cancel_document(self.purchase, "PR", pr_id)
        po_with_grn = self.erp.one("SELECT id FROM purchase_orders WHERE number LIKE 'PO-%' ORDER BY id LIMIT 1")["id"]
        with self.assertRaises(ERPError):
            self.erp.cancel_document(self.purchase, "PO", po_with_grn)

    def test_dashboard_and_reports_match_detail(self):
        dash = self.erp.dashboard()
        stock = self.erp.stock_list()
        self.assertAlmostEqual(
            dash["available_qty"],
            sum(r["qty"] for r in stock if r["stock_type"] == "Available"))
        self.assertEqual(dash["pending_qc_count"], len(self.erp.report("Pending QC")))
        self.assertEqual(dash["pending_dispatch_count"], len(self.erp.report("Pending Sales Orders")))
        ledger = self.erp.report("Stock Ledger")
        self.assertEqual(len(ledger), int(self.erp.scalar("SELECT COUNT(*) FROM stock_ledger")))
        # Ledger sum equals stock list total for every stock type.
        for stock_type in {r["stock_type"] for r in stock}:
            self.assertAlmostEqual(
                sum(r["qty"] for r in stock if r["stock_type"] == stock_type),
                self.erp.scalar(
                    "SELECT COALESCE(SUM(qty_in-qty_out),0) FROM stock_ledger WHERE stock_type=?",
                    (stock_type,)))

    def test_adjustment_admin_only_and_reason(self):
        pack = self.item("PACK-BOX")
        with self.assertRaises(ERPError):
            self.erp.post_adjustment(self.store, pack, "", self.location("RAW-01"),
                                     "Available", 10, "test")
        with self.assertRaises(ERPError):
            self.erp.post_adjustment(self.admin, pack, "", self.location("RAW-01"),
                                     "Available", 10, "")
        self.erp.post_adjustment(self.admin, pack, "", self.location("RAW-01"),
                                 "Available", 10, "Fictional test adjustment", rate=45)
        self.assertEqual(self.erp.stock_qty(pack, "Available", ""), 50)

    def test_duplicate_master_code_rejected(self):
        kg = self.erp.one("SELECT id FROM units WHERE code='KG'")["id"]
        with self.assertRaises(ERPError):
            self.erp.add_item(self.admin, "RAW-SS304-25", "Duplicate", "Raw Material", kg)

    def test_printable_documents_have_demo_label(self):
        po_id = self.erp.one("SELECT id FROM purchase_orders ORDER BY id LIMIT 1")["id"]
        filename, html = self.erp.printable_html("PO", po_id)
        self.assertTrue(filename.endswith(".html"))
        self.assertIn("Demo / Sample", html)
        self.assertIn("Demo Steel Industries", html)
        dc_id = self.erp.one("SELECT id FROM dispatches ORDER BY id LIMIT 1")["id"]
        _filename, html = self.erp.printable_html("DC", dc_id)
        self.assertIn("H-DEMO-101", html)

    def test_document_total_tax(self):
        total = self.erp.document_total([{"qty": 100, "rate": 150}], tax_percent=18)
        self.assertEqual(total, {"subtotal": 15000.0, "tax": 2700.0, "total": 17700.0})

    # ---------- Phase 2 ----------
    def setUpPhase2Users(self):
        self.accounts = self.erp.authenticate("accounts", "accounts123")
        self.hr = self.erp.authenticate("hr", "hr123456")

    def test_sample_finance_costing_hr_totals(self):
        fin = self.erp.finance_dashboard()
        self.assertEqual(fin["total_payable"], 171400)
        self.assertEqual(fin["overdue_payable"], 59000)
        self.assertEqual(fin["total_receivable"], 180400)
        self.assertEqual(fin["overdue_receivable"], 23600)
        self.assertEqual(fin["payments_this_month"], 100000)
        self.assertEqual(fin["receipts_this_month"], 150000)
        self.assertEqual(fin["pending_approvals"], 1)
        costing = self.erp.order_costing()[0]
        self.assertEqual(costing["costing_status"], "Complete")
        self.assertEqual(costing["total_cost"], 182900)
        self.assertEqual(costing["cost_per_unit"], 182.9)
        self.assertEqual(costing["gross_margin"], 77100)
        self.assertEqual(costing["margin_percent"], 29.65)
        hr = self.erp.hr_dashboard()
        self.assertEqual(hr["active_employees"], 6)
        self.assertEqual(hr["attendance_records"], 30)
        dash = self.erp.dashboard()
        self.assertEqual(dash["total_payable"], fin["total_payable"])
        self.assertEqual(dash["total_receivable"], fin["total_receivable"])

    def test_purchase_bill_partial_payment_and_overpayment(self):
        self.setUpPhase2Users()
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        bill = self.erp.create_purchase_bill(self.accounts, supplier, "TEST-BILL-1",
                                             "2026-12-01", "2026-12-31", 10000, 18)
        bill_id = self.erp.one("SELECT id FROM purchase_bills WHERE number=?", (bill,))["id"]
        row = [b for b in self.erp.purchase_bills() if b["id"] == bill_id][0]
        self.assertEqual((row["total_amount"], row["balance"], row["display_status"]),
                         (11800, 11800, "Posted"))
        with self.assertRaises(ERPError):  # duplicate supplier bill
            self.erp.create_purchase_bill(self.accounts, supplier, "TEST-BILL-1",
                                          "2026-12-02", "2026-12-31", 5000, 18)
        with self.assertRaises(ERPError):  # overpayment
            self.erp.create_supplier_payment(self.accounts, bill_id, 11801)
        self.erp.create_supplier_payment(self.accounts, bill_id, 5000,
                                         reference="TEST-PAY")
        row = [b for b in self.erp.purchase_bills() if b["id"] == bill_id][0]
        self.assertEqual((row["paid_amount"], row["balance"], row["display_status"]),
                         (5000, 6800, "Partially Paid"))
        with self.assertRaises(ERPError):  # cannot cancel with payment
            self.erp.cancel_purchase_bill(self.accounts, bill_id)
        pay_id = self.erp.supplier_payments()[0]["id"]
        self.erp.reverse_supplier_payment(self.accounts, pay_id)
        row = [b for b in self.erp.purchase_bills() if b["id"] == bill_id][0]
        self.assertEqual(row["balance"], 11800)
        self.erp.cancel_purchase_bill(self.accounts, bill_id)
        row = [b for b in self.erp.purchase_bills() if b["id"] == bill_id][0]
        self.assertEqual(row["display_status"], "Cancelled")

    def test_sales_invoice_partial_receipt_and_overpayment(self):
        self.setUpPhase2Users()
        customer = self.erp.one("SELECT id FROM customers WHERE code='CUS-001'")["id"]
        inv = self.erp.create_sales_invoice(self.accounts, customer,
                                            "2026-12-01", "2026-12-31", 20000, 18)
        inv_id = self.erp.one("SELECT id FROM sales_invoices WHERE number=?", (inv,))["id"]
        with self.assertRaises(ERPError):
            self.erp.create_customer_receipt(self.accounts, inv_id, 23601)
        self.erp.create_customer_receipt(self.accounts, inv_id, 10000,
                                         reference="TEST-REC")
        row = [i for i in self.erp.sales_invoices() if i["id"] == inv_id][0]
        self.assertEqual((row["received_amount"], row["balance"], row["display_status"]),
                         (10000, 13600, "Partially Received"))
        rec_id = self.erp.customer_receipts()[0]["id"]
        self.erp.reverse_customer_receipt(self.accounts, rec_id)
        row = [i for i in self.erp.sales_invoices() if i["id"] == inv_id][0]
        self.assertEqual(row["balance"], 23600)

    def test_ageing_buckets(self):
        self.setUpPhase2Users()
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        # Due dates relative to a fixed as-of date for stable buckets.
        for number, due in [("AGE-CUR", "2027-01-15"), ("AGE-15", "2026-12-20"),
                            ("AGE-45", "2026-11-20"), ("AGE-75", "2026-10-20"),
                            ("AGE-120", "2026-09-01")]:
            self.erp.create_purchase_bill(self.accounts, supplier, number,
                                          "2026-08-01", due, 1000, 0)
        rows = {r["document"]: r for r in self.erp.ageing_report("payable", "2027-01-04")
                if r["party"] == "Sample Metal Traders"}
        buckets = {r["ageing_bucket"] for r in rows.values()}
        self.assertTrue({"Current", "1-30 days overdue", "31-60 days overdue",
                         "61-90 days overdue", "90+ days overdue"} <= buckets)
        summary = self.erp.ageing_summary("payable", "2027-01-04")
        self.assertAlmostEqual(sum(r["balance"] for r in summary),
                               sum(r["balance"] for r in self.erp.ageing_report("payable", "2027-01-04")))

    def test_costing_incomplete_logic(self):
        self.setUpPhase2Users()
        pro_id = self.erp.one("SELECT id FROM production_orders ORDER BY id LIMIT 1")["id"]
        so_id = self.erp.one("SELECT id FROM sales_orders ORDER BY id LIMIT 1")["id"]
        # Update sample costing with labour missing -> Incomplete, no fake margin.
        self.erp.save_order_costing(self.accounts, pro_id, so_id, material_cost=1000,
                                    jobwork_cost=100, labour_cost=None, overhead_cost=50,
                                    scrap_recovery=0, finished_qty=10, sales_value=2000)
        row = self.erp.order_costing()[0]
        self.assertEqual(row["costing_status"], "Incomplete")
        self.assertIsNone(row["gross_margin"])
        self.assertIn("labour_cost", row["missing_fields"])

    def test_attendance_duplicate_and_summary(self):
        self.setUpPhase2Users()
        emp = self.erp.one("SELECT id FROM employees WHERE code='EMP-001'")["id"]
        today = self.erp.one("SELECT MAX(attendance_date) d FROM attendance")["d"]
        with self.assertRaises(ERPError):  # duplicate employee/date
            self.erp.record_attendance(self.hr, emp, today, "Present", "09:00", "17:30")
        summary = {r["employee_code"]: r for r in self.erp.attendance_summary(today[:7])}
        self.assertEqual(summary["EMP-006"]["attendance_percent"], 100.0)
        self.assertEqual(summary["EMP-001"]["present_days"] + summary["EMP-001"]["late_days"], 5)
        with self.assertRaises(ERPError):  # sales role cannot record attendance
            self.erp.record_attendance(self.sales, emp, "2026-01-05", "Present")

    def test_approval_second_user_rule_and_payment_flow(self):
        self.setUpPhase2Users()
        bill = [b for b in self.erp.purchase_bills() if b["balance"] > 60000][0]
        pay = self.erp.create_supplier_payment(self.accounts, bill["id"], 60000,
                                               reference="TEST-BIG-PAY")
        payment = [p for p in self.erp.supplier_payments() if p["number"] == pay][0]
        self.assertEqual(payment["status"], "Pending Approval")
        balance_before = [b for b in self.erp.purchase_bills() if b["id"] == bill["id"]][0]["balance"]
        req = [a for a in self.erp.approval_requests("Pending Approval")
               if a["document_number"] == pay][0]
        # Requester (accounts) is not an approver; admin who requests cannot self-approve.
        with self.assertRaises(ERPError):
            self.erp.decide_approval(self.accounts, req["id"], True)
        self.erp.decide_approval(self.manager, req["id"], True, "Checked")
        payment = [p for p in self.erp.supplier_payments() if p["number"] == pay][0]
        self.assertEqual(payment["status"], "Posted")
        balance_after = [b for b in self.erp.purchase_bills() if b["id"] == bill["id"]][0]["balance"]
        self.assertEqual(balance_before - balance_after, 60000)
        # Self-approval blocked: admin requests adjustment, admin cannot approve it.
        pack = self.item("PACK-BOX")
        adj = self.erp.request_stock_adjustment(self.admin, pack, "",
                                                self.location("RAW-01"), "Available", 5,
                                                "Self approval test", rate=45)
        req2 = [a for a in self.erp.approval_requests("Pending Approval")
                if a["document_number"] == adj][0]
        with self.assertRaises(ERPError):
            self.erp.decide_approval(self.admin, req2["id"], True)
        qty_before = self.erp.stock_qty(pack, "Available", "")
        self.erp.decide_approval(self.manager, req2["id"], True, "Count verified")
        self.assertEqual(self.erp.stock_qty(pack, "Available", ""), qty_before + 5)

    def test_audit_log_and_role_permissions_phase2(self):
        self.setUpPhase2Users()
        actions = {r["action"] for r in self.erp.audit_log(limit=500)}
        self.assertTrue(any("purchase bill" in a for a in actions))
        self.assertTrue(any("approval" in a for a in actions))
        filtered = self.erp.audit_log(username="accounts")
        self.assertTrue(filtered and all(r["username"] == "accounts" for r in filtered))
        supplier = self.erp.one("SELECT id FROM suppliers WHERE code='SUP-001'")["id"]
        with self.assertRaises(ERPError):  # sales cannot post finance
            self.erp.create_purchase_bill(self.sales, supplier, "X-1",
                                          "2026-12-01", "2026-12-31", 100, 18)
        with self.assertRaises(ERPError):  # manager view/approve only, cannot post finance
            self.erp.create_purchase_bill(self.manager, supplier, "X-2",
                                          "2026-12-01", "2026-12-31", 100, 18)
        self.assertTrue(self.erp.can(self.accounts, "finance"))
        self.assertTrue(self.erp.can(self.hr, "hr"))
        self.assertTrue(self.erp.can(self.manager, "approvals"))

    def test_printable_finance_and_certificate_demo_label(self):
        bill_id = self.erp.one("SELECT id FROM purchase_bills ORDER BY id LIMIT 1")["id"]
        _f, html = self.erp.printable_html("PB", bill_id)
        self.assertIn("Demo / Sample", html)
        self.assertIn("DEMO-INV-101", html)
        inv_id = self.erp.one("SELECT id FROM sales_invoices ORDER BY id LIMIT 1")["id"]
        _f, html = self.erp.printable_html("INV", inv_id)
        self.assertIn("Sales Invoice", html)
        pay_id = self.erp.one("SELECT id FROM supplier_payments ORDER BY id LIMIT 1")["id"]
        _f, html = self.erp.printable_html("PAY", pay_id)
        self.assertIn("Payment Voucher", html)
        insp = [i for i in self.erp.inspections() if i["heat_batch"] == "H-DEMO-101"][0]
        _f, html = self.erp.printable_html("CERT", insp["id"])
        self.assertIn("not a legal test certificate", html)
        self.assertIn("H-DEMO-101", html)

    def test_phase1_database_migration(self):
        # Simulate an old Phase 1 DB: drop Phase 2 tables/column, reopen, upgrade.
        import sqlite3
        path = Path(self.tmp.name) / "phase1.db"
        erp1 = ERP(path)
        load_sample(erp1, reset=True)
        erp1.conn.execute("PRAGMA foreign_keys=OFF")
        for table in ["approval_requests", "attendance", "order_costing",
                      "customer_receipts", "supplier_payments", "sales_invoices",
                      "purchase_bills", "app_settings"]:
            erp1.conn.execute(f"DROP TABLE IF EXISTS {table}")
        erp1.conn.execute("DELETE FROM users WHERE username='hr'")
        erp1.conn.commit()
        erp1.close()
        erp2 = ERP(path)  # migration recreates Phase 2 schema
        result = load_sample(erp2)  # adds fictional Phase 2 sample once
        self.assertFalse(result["loaded"])
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM purchase_bills"), 2)
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM attendance"), 30)
        self.assertIsNotNone(erp2.authenticate("hr", "hr123456"))
        load_sample(erp2)  # again: no duplicates
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM purchase_bills"), 2)
        erp2.close()

    # ---------- Phase 3 ----------
    def setUpPhase3Users(self):
        self.accounts = self.erp.authenticate("accounts", "accounts123")
        self.hr = self.erp.authenticate("hr", "hr123456")
        self.maintenance = self.erp.authenticate("maintenance", "maintenance123")

    def test_label_generation_lookup_duplicate_and_qr(self):
        import importlib.util
        labels = self.erp.stock_labels()
        self.assertEqual(len(labels), 5)
        fg_label = [l for l in labels if l["item_code"] == "FG-SS304-25"][0]
        result = self.erp.lookup_label(fg_label["code"])
        self.assertEqual(result["label"]["heat_batch"], "H-DEMO-090")
        self.assertEqual(result["label"]["current_stock_qty"], 200)
        self.assertTrue(result["history"])
        payload_result = self.erp.lookup_label(result["payload"])
        self.assertEqual(payload_result["label"]["code"], fg_label["code"])
        with self.assertRaises(ERPError):  # duplicate active code
            self.erp.create_label(self.store, fg_label["item_id"], "H-DEMO-090",
                                  fg_label["location_id"], "Available", 10,
                                  code=fg_label["code"])
        with self.assertRaises(ERPError):  # more than lot stock
            self.erp.create_label(self.store, fg_label["item_id"], "H-DEMO-090",
                                  fg_label["location_id"], "Available", 9999)
        with self.assertRaises(ERPError):  # sales can scan but HR cannot generate
            self.erp.create_label(self.hr if hasattr(self, "hr") else
                                  self.erp.authenticate("hr", "hr123456"),
                                  fg_label["item_id"], "H-DEMO-090",
                                  fg_label["location_id"], "Available", 10)
        self.erp.reprint_label(self.store, fg_label["id"])
        self.assertEqual(self.erp.lookup_label(fg_label["code"])["label"]["reprint_count"], 1)
        filename, html = self.erp.printable_label_html(fg_label["id"])
        self.assertIn(fg_label["code"], html)
        self.assertIn("Demo / Sample", html)
        if importlib.util.find_spec("qrcode") and importlib.util.find_spec("zxingcpp"):
            png = self.erp.label_qr_png(fg_label["id"])
            self.assertTrue(png.startswith(b"\x89PNG"))
            decoded = self.erp.decode_qr_image(png)
            self.assertEqual(self.erp.lookup_label(decoded)["label"]["code"],
                             fg_label["code"])

    def test_import_validation_good_rows_and_duplicate_modes(self):
        rows = [
            {"code": "SUP-IMP-1", "name": "Imported Supplier One",
             "supplier_type": "Material", "city": "Demo City"},
            {"code": "", "name": "Missing Code Supplier"},
            {"code": "SUP-001", "name": "Sample Metal Traders Updated",
             "supplier_type": "Material", "city": "Updated City"},
        ]
        preview = self.erp.validate_import(self.purchase, "Suppliers", rows, "skip")
        self.assertEqual([p["action"] for p in preview], ["insert", "error", "skip"])
        result = self.erp.import_rows(self.purchase, "Suppliers", rows,
                                      "suppliers.csv", "skip")
        self.assertEqual((result["success"], result["skipped"], result["errors"]), (1, 1, 1))
        self.assertIsNotNone(self.erp.one(
            "SELECT id FROM suppliers WHERE code='SUP-IMP-1'"))
        self.assertEqual(self.erp.one(
            "SELECT city FROM suppliers WHERE code='SUP-001'")["city"], "Vadodara (Demo)")
        result2 = self.erp.import_rows(
            self.purchase, "Suppliers",
            [{"code": "SUP-001", "name": "Sample Metal Traders",
              "supplier_type": "Material", "city": "Updated City"}],
            "suppliers.csv", "update")
        self.assertEqual(result2["success"], 1)
        self.assertEqual(self.erp.one(
            "SELECT city FROM suppliers WHERE code='SUP-001'")["city"], "Updated City")
        history = self.erp.import_history()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["file_name"], "suppliers.csv")
        template = self.erp.import_template("Opening Stock")
        self.assertIn("item_code", template[0])

    def test_import_opening_stock_ledger_and_admin_only(self):
        pack = self.item("PACK-BOX")
        before = self.erp.stock_qty(pack, "Available", None, self.location("RAW-01"))
        rows = [{"item_code": "PACK-BOX", "heat_batch": "", "location_code": "RAW-01",
                 "stock_type": "Available", "qty": "25", "rate": "45",
                 "reason": "Test opening import"},
                {"item_code": "NOPE-404", "location_code": "RAW-01", "qty": "5"}]
        with self.assertRaises(ERPError):  # Store cannot import opening stock
            self.erp.import_rows(self.store, "Opening Stock", rows, "stock.csv")
        result = self.erp.import_rows(self.admin, "Opening Stock", rows, "stock.csv")
        self.assertEqual((result["success"], result["errors"]), (1, 1))
        after = self.erp.stock_qty(pack, "Available", None, self.location("RAW-01"))
        self.assertEqual(after - before, 25)
        ledger = [r for r in self.erp.ledger_rows(limit=50)
                  if r["document_type"] == "Opening Stock" and r["qty_in"] == 25]
        self.assertTrue(ledger)

    def test_extraction_parse_no_autopost_and_confirm_draft(self):
        from factoryflow.extraction import extract_fields, text_from_upload
        from factoryflow.sample import SAMPLE_INVOICE_TEXT, SAMPLE_MTC_TEXT
        self.setUpPhase3Users()
        parsed = extract_fields(SAMPLE_INVOICE_TEXT)
        self.assertEqual(parsed["fields"]["document_type"], "Invoice")
        self.assertEqual(parsed["fields"]["taxable_amount"], 75000)
        self.assertEqual(parsed["fields"]["heat_batch"], "H-DEMO-901")
        missing = extract_fields("Invoice\nTotal: 100")
        self.assertTrue(missing["missing_fields"])
        with self.assertRaises(ValueError):  # image OCR honestly unsupported
            text_from_upload("scan.png", b"not an image")

        bills_before = self.erp.scalar("SELECT COUNT(*) FROM purchase_bills")
        record = self.erp.create_extraction(self.accounts, SAMPLE_INVOICE_TEXT,
                                            "test_invoice.txt")
        self.assertEqual(record["status"], "Review")
        # Nothing posted/created in finance until human confirmation.
        self.assertEqual(self.erp.scalar("SELECT COUNT(*) FROM purchase_bills"),
                         bills_before)
        result = self.erp.confirm_extraction(self.accounts, record["id"],
                                             record["fields"])
        self.assertEqual(result["target_type"], "Draft Purchase Bill")
        bill = self.erp.one("SELECT * FROM purchase_bills WHERE number=?",
                            (result["target_number"],))
        self.assertEqual(bill["status"], "Draft")
        self.assertEqual(bill["supplier_bill_number"], "DEMO-EXT-INV-9001")
        with self.assertRaises(ERPError):  # already confirmed
            self.erp.confirm_extraction(self.accounts, record["id"], record["fields"])

        mtc = self.erp.create_extraction(self.quality, SAMPLE_MTC_TEXT, "test_mtc.txt")
        result = self.erp.confirm_extraction(self.quality, mtc["id"], mtc["fields"])
        self.assertEqual(result["target_type"], "Draft MTC Record")
        self.assertEqual(self.erp.mtc_records()[0]["heat_batch"], "H-DEMO-901")
        rejected = self.erp.create_extraction(self.accounts, SAMPLE_INVOICE_TEXT,
                                              "reject.txt")
        self.assertEqual(self.erp.reject_extraction(self.accounts, rejected["id"]),
                         "Rejected")

    def test_alerts_dedupe_ack_snooze_resolve_and_roles(self):
        self.setUpPhase3Users()
        self.erp.sync_alerts()
        first = self.erp.alerts(user=self.admin)
        self.erp.sync_alerts()
        self.erp.sync_alerts()
        second = self.erp.alerts(user=self.admin)
        self.assertEqual(len(first), len(second))  # no repeated alerts
        keys = [a["alert_key"] for a in second]
        self.assertEqual(len(keys), len(set(keys)))
        types = {a["alert_type"] for a in second}
        self.assertTrue({"Low Stock", "Pending QC", "Overdue PO", "Overdue Payable",
                         "Overdue Receivable", "Pending Dispatch",
                         "Pending Approval", "Maintenance Due",
                         "Breakdown Open"} <= types)
        # Dashboard count matches alert centre for the same user.
        self.assertEqual(self.erp.dashboard(self.admin)["active_alerts"], len(second))
        # Role visibility: HR has no factory alerts; Accounts sees finance alerts.
        self.assertEqual(self.erp.alerts(user=self.hr), [])
        self.assertTrue(any(a["alert_type"] == "Overdue Payable"
                            for a in self.erp.alerts(user=self.accounts)))
        alert = [a for a in second if a["alert_type"] == "Low Stock"][0]
        self.assertEqual(self.erp.acknowledge_alert(self.store, alert["id"]),
                         "Acknowledged")
        self.assertTrue(self.erp.snooze_alert(self.store, alert["id"], 3))
        self.assertEqual(self.erp.resolve_alert(self.store, alert["id"]), "Resolved")
        self.erp.sync_alerts()  # resolved alert does not repeat for same condition
        resolved = [a for a in self.erp.alerts(user=self.admin, include_resolved=True)
                    if a["id"] == alert["id"]][0]
        self.assertEqual(resolved["status"], "Resolved")

    def test_analytics_reconciliation(self):
        tables = self.erp.analytics()
        stock_qty = round(sum(r["qty"] for r in self.erp.stock_list()), 3)
        status_qty = round(sum(r["qty"] for r in tables["Stock by Status"]), 3)
        self.assertEqual(status_qty, stock_qty)
        trend = tables["Purchase vs Consumption"]
        self.assertEqual(sum(r["dispatch_qty"] for r in trend), 1000)
        self.assertEqual(sum(r["purchase_qty"] for r in trend), 1450)
        margin = tables["Margin by Order"][0]
        self.assertEqual(margin["gross_margin"], 77100)
        self.assertEqual(margin["customer"], "Sample Auto Components")
        yield_row = tables["Production Yield"][0]
        self.assertEqual(yield_row["yield_percent"], round(1000 / 1050 * 100, 2))
        maint = tables["Maintenance Downtime & Cost"]
        self.assertEqual(sum(r["downtime_hours"] for r in maint), 2.5)
        self.assertEqual(sum(r["maintenance_cost"] for r in maint), 4500)
        self.assertTrue(tables["Stock Ageing"])
        self.assertTrue(tables["Attendance Trend"])

    def test_maintenance_plan_order_completion_and_permissions(self):
        from datetime import date, timedelta
        self.setUpPhase3Users()
        dashboard = self.erp.maintenance_dashboard()
        self.assertEqual(dashboard["machines"], 3)
        self.assertEqual(dashboard["total_downtime_hours"], 2.5)
        self.assertEqual(dashboard["total_cost"], 4500)
        machine = self.erp.one("SELECT id FROM machines WHERE code='MCH-001'")["id"]
        with self.assertRaises(ERPError):  # Sales cannot post maintenance
            self.erp.create_maintenance_order(self.sales, machine, "No permission")
        plan_number = self.erp.create_maintenance_plan(
            self.maintenance, machine, "Test preventive task", 30,
            date.today().isoformat())
        plan = self.erp.one("SELECT * FROM maintenance_plans WHERE number=?",
                            (plan_number,))
        order_number = self.erp.create_maintenance_order(
            self.maintenance, machine, "Test preventive task",
            order_type="Preventive", plan_id=plan["id"])
        order_id = self.erp.one("SELECT id FROM maintenance_orders WHERE number=?",
                                (order_number,))["id"]
        self.erp.start_maintenance_order(self.maintenance, order_id)
        result = self.erp.complete_maintenance_order(
            self.maintenance, order_id, downtime_hours=1.5,
            spare_cost=1000, labour_cost=500, other_cost=100)
        self.assertEqual(result["total_cost"], 1600)
        expected_next = (date.today() + timedelta(days=30)).isoformat()
        self.assertEqual(result["next_due_date"], expected_next)
        updated_plan = self.erp.one("SELECT * FROM maintenance_plans WHERE id=?",
                                    (plan["id"],))
        self.assertEqual(updated_plan["next_due_date"], expected_next)

    def test_phase3_sample_counts_and_phase2_migration(self):
        counts = {t: self.erp.scalar(f"SELECT COUNT(*) FROM {t}") for t in
                  ("stock_labels", "machines", "maintenance_plans",
                   "maintenance_orders", "document_extractions")}
        self.assertEqual(counts, {"stock_labels": 5, "machines": 3,
                                  "maintenance_plans": 2, "maintenance_orders": 2,
                                  "document_extractions": 2})
        self.assertIsNotNone(self.erp.authenticate("maintenance", "maintenance123"))
        # Simulate an old Phase 2 DB: drop Phase 3 tables/user, reopen, upgrade.
        path = Path(self.tmp.name) / "phase2.db"
        erp1 = ERP(path)
        load_sample(erp1, reset=True)
        erp1.conn.execute("PRAGMA foreign_keys=OFF")
        for table in ["maintenance_orders", "maintenance_plans", "machines",
                      "alerts", "mtc_records", "document_extractions",
                      "import_history", "stock_labels"]:
            erp1.conn.execute(f"DROP TABLE IF EXISTS {table}")
        erp1.conn.execute("DELETE FROM users WHERE username='maintenance'")
        erp1.conn.commit()
        erp1.close()
        erp2 = ERP(path)
        result = load_sample(erp2)
        self.assertFalse(result["loaded"])
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM stock_labels"), 5)
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM machines"), 3)
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM purchase_bills"), 2)
        self.assertIsNotNone(erp2.authenticate("maintenance", "maintenance123"))
        load_sample(erp2)  # again: no duplicates
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM stock_labels"), 5)
        self.assertEqual(erp2.scalar("SELECT COUNT(*) FROM machines"), 3)
        erp2.close()




if __name__ == "__main__":
    unittest.main()
