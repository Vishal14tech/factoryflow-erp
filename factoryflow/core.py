"""Business logic and SQLite persistence for FactoryFlow ERP Phase 1 + 2 + 3.

Design rules:
* Stock is never edited directly.  Every stock change is a ledger row created
  by a business document (GRN, QC, issue, jobwork, dispatch, adjustment...).
* Posted documents are cancelled/reversed, not silently deleted.
* All sample data is fictional.  This is a learning/portfolio ERP inspired by
  common ERP module structure; it is not SAP software and is not affiliated
  with SAP.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

ROLES = [
    "Admin", "Purchase", "Store", "Quality", "Production",
    "Sales", "Accounts", "HR", "Maintenance", "Management",
]

# What each role may *post*.  Admin can post everything.  Management is
# view-only apart from approvals/alert acknowledgement.  The UI also uses
# this map to hide screens a role cannot use; core methods re-check it.
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "Admin": {"*"},
    "Purchase": {"masters", "purchase", "labels", "import", "extraction", "alerts"},
    "Store": {"masters", "grn", "stock", "labels", "import", "alerts"},
    "Quality": {"quality", "labels", "extraction", "alerts"},
    "Production": {"masters", "production", "jobwork", "labels", "maintenance",
                   "analytics", "alerts"},
    "Sales": {"masters", "sales", "labels", "import", "alerts"},
    "Accounts": {"reports", "finance", "costing", "extraction", "analytics",
                 "import", "alerts"},
    "HR": {"hr", "import", "alerts"},
    "Maintenance": {"maintenance", "labels", "alerts"},
    "Management": {"approvals", "analytics", "alerts"},
}

STOCK_TYPES = ["QC Pending", "Available", "Reserved", "Blocked", "With Jobworker", "Scrap"]


class ERPError(ValueError):
    """A clear, user-facing validation error."""


def _today() -> str:
    return date.today().isoformat()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return f"pbkdf2_sha256$120000${salt.hex()}${digest.hex()}"


def _check_password(password: str, stored: str) -> bool:
    try:
        _algo, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS company_settings(
  id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL, plant_code TEXT,
  address TEXT, demo_label TEXT NOT NULL DEFAULT 'Demo / Sample — fictional data');
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL,
  role TEXT NOT NULL, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, username TEXT, action TEXT NOT NULL,
  document_type TEXT, document_number TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS document_sequences(
  prefix TEXT NOT NULL, year INTEGER NOT NULL, last_number INTEGER NOT NULL,
  PRIMARY KEY(prefix, year));
CREATE TABLE IF NOT EXISTS units(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS grades(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, description TEXT, standard TEXT);
CREATE TABLE IF NOT EXISTS warehouses(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS locations(
  id INTEGER PRIMARY KEY, warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
  code TEXT NOT NULL, name TEXT NOT NULL, location_type TEXT NOT NULL DEFAULT 'General',
  UNIQUE(warehouse_id, code));
CREATE TABLE IF NOT EXISTS suppliers(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  supplier_type TEXT NOT NULL DEFAULT 'Material', contact TEXT, city TEXT,
  payment_terms TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS customers(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  contact TEXT, city TEXT, payment_terms TEXT, credit_days INTEGER DEFAULT 30,
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  item_type TEXT NOT NULL, grade_id INTEGER REFERENCES grades(id),
  unit_id INTEGER NOT NULL REFERENCES units(id), size TEXT,
  reorder_level REAL NOT NULL DEFAULT 0, standard_rate REAL NOT NULL DEFAULT 0,
  heat_required INTEGER NOT NULL DEFAULT 1, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS work_centres(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  department TEXT, capacity_per_day REAL);
CREATE TABLE IF NOT EXISTS employees(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  department TEXT, designation TEXT, joining_date TEXT, status TEXT NOT NULL DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS boms(
  id INTEGER PRIMARY KEY, finished_item_id INTEGER NOT NULL REFERENCES items(id),
  version TEXT NOT NULL DEFAULT '1', active INTEGER NOT NULL DEFAULT 1,
  UNIQUE(finished_item_id, version));
CREATE TABLE IF NOT EXISTS bom_lines(
  id INTEGER PRIMARY KEY, bom_id INTEGER NOT NULL REFERENCES boms(id),
  component_item_id INTEGER NOT NULL REFERENCES items(id),
  qty_per_unit REAL NOT NULL CHECK(qty_per_unit>0), scrap_percent REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS purchase_requests(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
  needed_date TEXT, remarks TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS purchase_request_lines(
  id INTEGER PRIMARY KEY, pr_id INTEGER NOT NULL REFERENCES purchase_requests(id),
  item_id INTEGER NOT NULL REFERENCES items(id), qty REAL NOT NULL CHECK(qty>0),
  estimated_rate REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS purchase_orders(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id), pr_id INTEGER REFERENCES purchase_requests(id),
  status TEXT NOT NULL, order_date TEXT NOT NULL, expected_date TEXT,
  tax_percent REAL NOT NULL DEFAULT 0, remarks TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS purchase_order_lines(
  id INTEGER PRIMARY KEY, po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
  item_id INTEGER NOT NULL REFERENCES items(id), qty REAL NOT NULL CHECK(qty>0),
  rate REAL NOT NULL DEFAULT 0, received_qty REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS grns(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id), grn_date TEXT NOT NULL,
  supplier_invoice TEXT, vehicle TEXT, status TEXT NOT NULL,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS grn_lines(
  id INTEGER PRIMARY KEY, grn_id INTEGER NOT NULL REFERENCES grns(id),
  po_line_id INTEGER NOT NULL REFERENCES purchase_order_lines(id),
  item_id INTEGER NOT NULL REFERENCES items(id), qty REAL NOT NULL CHECK(qty>0),
  heat_batch TEXT, location_id INTEGER NOT NULL REFERENCES locations(id), rate REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS inspections(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  grn_line_id INTEGER UNIQUE NOT NULL REFERENCES grn_lines(id),
  status TEXT NOT NULL, inspected_qty REAL, accepted_qty REAL, rejected_qty REAL,
  chemical_values TEXT, mechanical_values TEXT, certificate_ref TEXT,
  inspector TEXT, remarks TEXT, inspected_at TEXT);
CREATE TABLE IF NOT EXISTS stock_ledger(
  id INTEGER PRIMARY KEY, entry_date TEXT NOT NULL, document_type TEXT NOT NULL,
  document_number TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES items(id),
  heat_batch TEXT, location_id INTEGER REFERENCES locations(id),
  stock_type TEXT NOT NULL, qty_in REAL NOT NULL DEFAULT 0, qty_out REAL NOT NULL DEFAULT 0,
  rate REAL NOT NULL DEFAULT 0, reference TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_reservations(
  id INTEGER PRIMARY KEY, document_type TEXT NOT NULL, document_id INTEGER NOT NULL,
  item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER REFERENCES locations(id), qty REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'Active', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock_adjustments(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, adjustment_type TEXT NOT NULL,
  item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER NOT NULL REFERENCES locations(id), stock_type TEXT NOT NULL,
  qty_change REAL NOT NULL, rate REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Posted', created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS production_orders(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  finished_item_id INTEGER NOT NULL REFERENCES items(id),
  bom_id INTEGER REFERENCES boms(id), planned_qty REAL NOT NULL CHECK(planned_qty>0),
  produced_qty REAL NOT NULL DEFAULT 0, scrap_qty REAL NOT NULL DEFAULT 0,
  loss_qty REAL NOT NULL DEFAULT 0, issued_qty REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL, work_centre_id INTEGER REFERENCES work_centres(id),
  due_date TEXT, heat_batch TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS production_issues(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  production_order_id INTEGER NOT NULL REFERENCES production_orders(id),
  item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER NOT NULL REFERENCES locations(id), qty REAL NOT NULL CHECK(qty>0),
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS production_confirmations(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  production_order_id INTEGER NOT NULL REFERENCES production_orders(id),
  finished_qty REAL NOT NULL DEFAULT 0, scrap_qty REAL NOT NULL DEFAULT 0,
  loss_qty REAL NOT NULL DEFAULT 0, heat_batch TEXT,
  location_id INTEGER NOT NULL REFERENCES locations(id),
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobwork_challans(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  jobworker_id INTEGER NOT NULL REFERENCES suppliers(id),
  production_order_id INTEGER REFERENCES production_orders(id),
  process TEXT, status TEXT NOT NULL, send_date TEXT NOT NULL, expected_date TEXT,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobwork_lines(
  id INTEGER PRIMARY KEY, challan_id INTEGER NOT NULL REFERENCES jobwork_challans(id),
  sent_item_id INTEGER NOT NULL REFERENCES items(id),
  receive_item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER NOT NULL REFERENCES locations(id),
  qty_sent REAL NOT NULL CHECK(qty_sent>0), qty_received REAL NOT NULL DEFAULT 0,
  qty_scrap REAL NOT NULL DEFAULT 0, qty_loss REAL NOT NULL DEFAULT 0, rate REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS jobwork_receipts(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  challan_id INTEGER NOT NULL REFERENCES jobwork_challans(id),
  jobwork_line_id INTEGER NOT NULL REFERENCES jobwork_lines(id),
  received_qty REAL NOT NULL DEFAULT 0, scrap_qty REAL NOT NULL DEFAULT 0,
  loss_qty REAL NOT NULL DEFAULT 0, location_id INTEGER NOT NULL REFERENCES locations(id),
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sales_orders(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  customer_id INTEGER NOT NULL REFERENCES customers(id), status TEXT NOT NULL,
  order_date TEXT NOT NULL, delivery_date TEXT, tax_percent REAL NOT NULL DEFAULT 0,
  remarks TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sales_order_lines(
  id INTEGER PRIMARY KEY, so_id INTEGER NOT NULL REFERENCES sales_orders(id),
  item_id INTEGER NOT NULL REFERENCES items(id), qty REAL NOT NULL CHECK(qty>0),
  rate REAL NOT NULL DEFAULT 0, dispatched_qty REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS dispatches(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  so_id INTEGER NOT NULL REFERENCES sales_orders(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id), dispatch_date TEXT NOT NULL,
  vehicle TEXT, transporter TEXT, status TEXT NOT NULL,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dispatch_lines(
  id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL REFERENCES dispatches(id),
  so_line_id INTEGER NOT NULL REFERENCES sales_order_lines(id),
  item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER NOT NULL REFERENCES locations(id), qty REAL NOT NULL CHECK(qty>0),
  rate REAL NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS purchase_bills(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  po_id INTEGER REFERENCES purchase_orders(id), grn_id INTEGER REFERENCES grns(id),
  supplier_bill_number TEXT NOT NULL, bill_date TEXT NOT NULL, due_date TEXT NOT NULL,
  taxable_amount REAL NOT NULL CHECK(taxable_amount>=0), tax_percent REAL NOT NULL DEFAULT 0,
  tax_amount REAL NOT NULL DEFAULT 0, total_amount REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'Posted', remarks TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sales_invoices(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  so_id INTEGER REFERENCES sales_orders(id), dispatch_id INTEGER REFERENCES dispatches(id),
  invoice_date TEXT NOT NULL, due_date TEXT NOT NULL,
  taxable_amount REAL NOT NULL CHECK(taxable_amount>=0), tax_percent REAL NOT NULL DEFAULT 0,
  tax_amount REAL NOT NULL DEFAULT 0, total_amount REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'Posted', remarks TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS supplier_payments(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  bill_id INTEGER NOT NULL REFERENCES purchase_bills(id),
  payment_date TEXT NOT NULL, amount REAL NOT NULL CHECK(amount>0),
  mode TEXT NOT NULL DEFAULT 'Bank Transfer', reference TEXT,
  status TEXT NOT NULL DEFAULT 'Posted', created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS customer_receipts(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  invoice_id INTEGER NOT NULL REFERENCES sales_invoices(id),
  receipt_date TEXT NOT NULL, amount REAL NOT NULL CHECK(amount>0),
  mode TEXT NOT NULL DEFAULT 'Bank Transfer', reference TEXT,
  status TEXT NOT NULL DEFAULT 'Posted', created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS order_costing(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  production_order_id INTEGER REFERENCES production_orders(id),
  sales_order_id INTEGER REFERENCES sales_orders(id),
  material_cost REAL, jobwork_cost REAL, labour_cost REAL, overhead_cost REAL,
  scrap_recovery REAL, finished_qty REAL, sales_value REAL, remarks TEXT,
  created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attendance(
  id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
  attendance_date TEXT NOT NULL, status TEXT NOT NULL,
  check_in TEXT, check_out TEXT, hours REAL, remarks TEXT,
  created_by TEXT, created_at TEXT NOT NULL,
  UNIQUE(employee_id, attendance_date));
CREATE TABLE IF NOT EXISTS approval_requests(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, request_type TEXT NOT NULL,
  document_type TEXT NOT NULL, document_id INTEGER, document_number TEXT,
  amount REAL, payload TEXT, requested_by TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Pending Approval',
  approver TEXT, decision_reason TEXT, requested_at TEXT NOT NULL, decided_at TEXT);
CREATE INDEX IF NOT EXISTS idx_bills_supplier ON purchase_bills(supplier_id,status,due_date);
CREATE INDEX IF NOT EXISTS idx_invoices_customer ON sales_invoices(customer_id,status,due_date);
CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance(attendance_date,employee_id);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approval_requests(status,requested_at);
CREATE INDEX IF NOT EXISTS idx_ledger_item_heat ON stock_ledger(item_id, heat_batch, stock_type);
CREATE INDEX IF NOT EXISTS idx_ledger_doc ON stock_ledger(document_type, document_number);
CREATE INDEX IF NOT EXISTS idx_po_status ON purchase_orders(status, expected_date);
CREATE INDEX IF NOT EXISTS idx_so_status ON sales_orders(status, delivery_date);

-- Phase 3: labels, import, extraction review, alerts, PM maintenance.
CREATE TABLE IF NOT EXISTS stock_labels(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL,
  item_id INTEGER NOT NULL REFERENCES items(id), heat_batch TEXT,
  location_id INTEGER REFERENCES locations(id), stock_type TEXT NOT NULL,
  qty REAL NOT NULL CHECK(qty>0), source_document_type TEXT,
  source_document_number TEXT, status TEXT NOT NULL DEFAULT 'Active',
  reprint_count INTEGER NOT NULL DEFAULT 0, remarks TEXT,
  created_by TEXT, created_at TEXT NOT NULL, cancelled_by TEXT, cancelled_at TEXT);
CREATE TABLE IF NOT EXISTS import_history(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, import_type TEXT NOT NULL,
  file_name TEXT, duplicate_mode TEXT NOT NULL DEFAULT 'skip',
  total_rows INTEGER NOT NULL DEFAULT 0, success_rows INTEGER NOT NULL DEFAULT 0,
  skipped_rows INTEGER NOT NULL DEFAULT 0, error_rows INTEGER NOT NULL DEFAULT 0,
  details TEXT, created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS document_extractions(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL, document_type TEXT NOT NULL,
  source_name TEXT, status TEXT NOT NULL DEFAULT 'Review',
  extracted_json TEXT NOT NULL, reviewed_json TEXT, confidence INTEGER,
  warnings TEXT, target_type TEXT, target_number TEXT,
  created_by TEXT, created_at TEXT NOT NULL, confirmed_by TEXT, confirmed_at TEXT);
CREATE TABLE IF NOT EXISTS mtc_records(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  certificate_number TEXT, supplier_id INTEGER REFERENCES suppliers(id),
  item_id INTEGER REFERENCES items(id), grade TEXT, size TEXT, heat_batch TEXT,
  quantity REAL, chemical_values TEXT, mechanical_values TEXT,
  status TEXT NOT NULL DEFAULT 'Draft', source_extraction TEXT,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY, alert_key TEXT UNIQUE NOT NULL, alert_type TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'Medium', title TEXT NOT NULL, message TEXT,
  document_type TEXT, document_number TEXT, due_date TEXT,
  status TEXT NOT NULL DEFAULT 'Active', roles TEXT,
  snooze_until TEXT, acknowledged_by TEXT, acknowledged_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS machines(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
  work_centre_id INTEGER REFERENCES work_centres(id), location TEXT,
  status TEXT NOT NULL DEFAULT 'Running', manufacturer TEXT, model TEXT,
  serial_number TEXT, last_maintenance_date TEXT, next_maintenance_date TEXT,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maintenance_plans(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  machine_id INTEGER NOT NULL REFERENCES machines(id), task TEXT NOT NULL,
  frequency_days INTEGER NOT NULL CHECK(frequency_days>0),
  next_due_date TEXT NOT NULL, assigned_to INTEGER REFERENCES employees(id),
  status TEXT NOT NULL DEFAULT 'Active', remarks TEXT,
  created_by TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maintenance_orders(
  id INTEGER PRIMARY KEY, number TEXT UNIQUE NOT NULL,
  machine_id INTEGER NOT NULL REFERENCES machines(id),
  plan_id INTEGER REFERENCES maintenance_plans(id),
  order_type TEXT NOT NULL DEFAULT 'Preventive', priority TEXT NOT NULL DEFAULT 'Medium',
  title TEXT NOT NULL, description TEXT, reported_by TEXT,
  assigned_to INTEGER REFERENCES employees(id), scheduled_date TEXT,
  start_at TEXT, end_at TEXT, downtime_hours REAL,
  spare_cost REAL NOT NULL DEFAULT 0, labour_cost REAL NOT NULL DEFAULT 0,
  other_cost REAL NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'Open',
  remarks TEXT, created_by TEXT, created_at TEXT NOT NULL, completed_at TEXT);
CREATE INDEX IF NOT EXISTS idx_labels_item_heat ON stock_labels(item_id,heat_batch,status);
CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status,severity,due_date);
CREATE INDEX IF NOT EXISTS idx_maint_orders_status ON maintenance_orders(status,scheduled_date);
CREATE INDEX IF NOT EXISTS idx_maint_plans_due ON maintenance_plans(status,next_due_date);
"""


class ERP:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def _migrate(self) -> None:
        """Upgrade a Phase 1 database in place without deleting demo data."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(employees)").fetchall()}
        if "joining_date" not in cols:
            self.conn.execute("ALTER TABLE employees ADD COLUMN joining_date TEXT")
        self.conn.execute(
            "INSERT OR IGNORE INTO app_settings(key,value) VALUES('approval_threshold','50000')")

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---------- generic helpers ----------
    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict[str, Any]]:
        row = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, params: Iterable[Any] = (), default: float = 0.0) -> float:
        row = self.conn.execute(sql, tuple(params)).fetchone()
        if not row or row[0] is None:
            return default
        return float(row[0])

    def audit(self, user: Optional[dict], action: str, doc_type: str = "",
              doc_number: str = "", details: str = "") -> None:
        self.conn.execute(
            "INSERT INTO audit_log(created_at,username,action,document_type,document_number,details) VALUES(?,?,?,?,?,?)",
            (_now(), (user or {}).get("username", "system"), action, doc_type, doc_number, details),
        )

    def next_number(self, prefix: str, when: Optional[str] = None) -> str:
        year = int((when or _today())[:4])
        row = self.one("SELECT last_number FROM document_sequences WHERE prefix=? AND year=?", (prefix, year))
        nxt = (row["last_number"] + 1) if row else 1
        self.conn.execute(
            "INSERT INTO document_sequences(prefix,year,last_number) VALUES(?,?,?) "
            "ON CONFLICT(prefix,year) DO UPDATE SET last_number=excluded.last_number",
            (prefix, year, nxt),
        )
        return f"{prefix}-{year}-{nxt:04d}"

    @staticmethod
    def require(user: Optional[dict], permission: str) -> None:
        if not user:
            raise ERPError("Please log in first.")
        allowed = ROLE_PERMISSIONS.get(user.get("role", ""), set())
        if "*" not in allowed and permission not in allowed:
            raise ERPError(f"Your role ({user.get('role')}) cannot post in this module.")

    @staticmethod
    def can(user: Optional[dict], permission: str) -> bool:
        if not user:
            return False
        allowed = ROLE_PERMISSIONS.get(user.get("role", ""), set())
        return "*" in allowed or permission in allowed

    # ---------- users / company ----------
    def ensure_company(self) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO company_settings(id,name,plant_code,address) VALUES(1,?,?,?)",
            ("Demo Steel Industries", "DEMO-01", "Fictional sample plant, India"),
        )
        self.conn.commit()

    def create_user(self, username: str, display_name: str, role: str, password: str,
                    actor: Optional[dict] = None) -> int:
        if actor is not None:
            self.require(actor, "admin")
        if role not in ROLES:
            raise ERPError(f"Unknown role: {role}")
        if len(password) < 6:
            raise ERPError("Password must be at least 6 characters.")
        with self.tx():
            cur = self.conn.execute(
                "INSERT INTO users(username,display_name,role,password_hash) VALUES(?,?,?,?)",
                (username.strip().lower(), display_name.strip(), role, _hash_password(password)),
            )
            self.audit(actor, "Create user", "User", username, role)
            return int(cur.lastrowid)

    def authenticate(self, username: str, password: str) -> Optional[dict]:
        user = self.one("SELECT * FROM users WHERE username=? AND active=1", (username.strip().lower(),))
        if user and _check_password(password, user["password_hash"]):
            return {k: user[k] for k in ("id", "username", "display_name", "role")}
        return None

    def company(self) -> dict:
        self.ensure_company()
        return self.one("SELECT * FROM company_settings WHERE id=1") or {}

    # ---------- masters ----------
    def _insert_master(self, user: dict, table: str, values: dict[str, Any]) -> int:
        self.require(user, "masters")
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        try:
            with self.tx():
                cur = self.conn.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(values.values()))
                self.audit(user, f"Create {table}", table, str(values.get("code", cur.lastrowid)))
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ERPError(f"Could not save master. Code may already exist or a linked master is missing. ({exc})") from exc

    def add_unit(self, user, code, name): return self._insert_master(user, "units", {"code": code.strip().upper(), "name": name.strip()})
    def add_grade(self, user, code, description="", standard=""):
        return self._insert_master(user, "grades", {"code": code.strip(), "description": description, "standard": standard})
    def add_warehouse(self, user, code, name): return self._insert_master(user, "warehouses", {"code": code.strip().upper(), "name": name.strip()})
    def add_location(self, user, warehouse_id, code, name, location_type="General"):
        return self._insert_master(user, "locations", {"warehouse_id": warehouse_id, "code": code.strip().upper(), "name": name.strip(), "location_type": location_type})
    def add_supplier(self, user, code, name, supplier_type="Material", contact="", city="", payment_terms=""):
        return self._insert_master(user, "suppliers", {"code": code.strip().upper(), "name": name.strip(), "supplier_type": supplier_type, "contact": contact, "city": city, "payment_terms": payment_terms})
    def add_customer(self, user, code, name, contact="", city="", payment_terms="", credit_days=30):
        return self._insert_master(user, "customers", {"code": code.strip().upper(), "name": name.strip(), "contact": contact, "city": city, "payment_terms": payment_terms, "credit_days": credit_days})
    def add_item(self, user, code, name, item_type, unit_id, grade_id=None, size="", reorder_level=0, standard_rate=0, heat_required=True):
        return self._insert_master(user, "items", {
            "code": code.strip().upper(), "name": name.strip(), "item_type": item_type,
            "grade_id": grade_id, "unit_id": unit_id, "size": size,
            "reorder_level": float(reorder_level), "standard_rate": float(standard_rate),
            "heat_required": 1 if heat_required else 0})
    def add_work_centre(self, user, code, name, department="", capacity_per_day=None):
        return self._insert_master(user, "work_centres", {"code": code.strip().upper(), "name": name.strip(), "department": department, "capacity_per_day": capacity_per_day})
    def add_employee(self, user, code, name, department="", designation="",
                     joining_date=None, status="Active"):
        if not (self.can(user, "masters") or self.can(user, "hr")):
            raise ERPError("Your role cannot add employees. HR or Admin can do this.")
        # _insert_master checks masters; temporarily route HR through direct insert.
        if self.can(user, "masters"):
            return self._insert_master(user, "employees", {
                "code": code.strip().upper(), "name": name.strip(), "department": department,
                "designation": designation, "joining_date": joining_date, "status": status})
        try:
            with self.tx():
                cur = self.conn.execute(
                    "INSERT INTO employees(code,name,department,designation,joining_date,status) VALUES(?,?,?,?,?,?)",
                    (code.strip().upper(), name.strip(), department, designation, joining_date, status))
                self.audit(user, "Create employee", "Employee", code.strip().upper())
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ERPError(f"Employee code may already exist. ({exc})") from exc

    def create_bom(self, user, finished_item_id, lines: list[dict], version="1") -> int:
        self.require(user, "production")
        if not lines:
            raise ERPError("BOM needs at least one component.")
        with self.tx():
            cur = self.conn.execute("INSERT INTO boms(finished_item_id,version) VALUES(?,?)", (finished_item_id, version))
            bom_id = int(cur.lastrowid)
            for line in lines:
                if float(line["qty_per_unit"]) <= 0:
                    raise ERPError("BOM quantity per unit must be more than zero.")
                self.conn.execute(
                    "INSERT INTO bom_lines(bom_id,component_item_id,qty_per_unit,scrap_percent) VALUES(?,?,?,?)",
                    (bom_id, line["component_item_id"], float(line["qty_per_unit"]), float(line.get("scrap_percent", 0))))
            self.audit(user, "Create BOM", "BOM", str(bom_id))
            return bom_id

    # ---------- stock ledger ----------
    def ledger(self, user, document_type, document_number, item_id, heat_batch,
               location_id, stock_type, qty_in=0.0, qty_out=0.0, rate=0.0,
               reference="", entry_date=None) -> None:
        if stock_type not in STOCK_TYPES:
            raise ERPError(f"Unknown stock type: {stock_type}")
        if qty_in < 0 or qty_out < 0 or (qty_in == 0 and qty_out == 0):
            raise ERPError("Ledger quantity must be more than zero.")
        item = self.one("SELECT * FROM items WHERE id=?", (item_id,))
        if not item:
            raise ERPError("Item not found.")
        if item["heat_required"] and not (heat_batch or "").strip():
            raise ERPError(f"Heat/batch number is required for {item['code']}.")
        self.conn.execute(
            """INSERT INTO stock_ledger(entry_date,document_type,document_number,item_id,
               heat_batch,location_id,stock_type,qty_in,qty_out,rate,reference,created_by,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (entry_date or _today(), document_type, document_number, item_id,
             (heat_batch or "").strip() or None, location_id, stock_type,
             float(qty_in), float(qty_out), float(rate), reference,
             (user or {}).get("username", "system"), _now()))

    def stock_qty(self, item_id, stock_type="Available", heat_batch=None, location_id=None) -> float:
        sql = "SELECT COALESCE(SUM(qty_in-qty_out),0) FROM stock_ledger WHERE item_id=? AND stock_type=?"
        params: list[Any] = [item_id, stock_type]
        if heat_batch is not None:
            sql += " AND COALESCE(heat_batch,'')=?"
            params.append(heat_batch)
        if location_id is not None:
            sql += " AND location_id=?"
            params.append(location_id)
        return round(self.scalar(sql, params), 6)

    def _check_stock(self, item_id, qty, stock_type="Available", heat_batch=None, location_id=None):
        available = self.stock_qty(item_id, stock_type, heat_batch, location_id)
        if qty > available + 1e-9:
            item = self.one("SELECT code FROM items WHERE id=?", (item_id,))
            raise ERPError(
                f"Not enough {stock_type} stock for {item['code'] if item else item_id}. "
                f"Available: {available:g}, requested: {qty:g}.")
        return available

    def _move_stock(self, user, doc_type, doc_number, item_id, heat, location_id,
                    from_type, to_type, qty, rate=0, reference=""):
        self._check_stock(item_id, qty, from_type, heat, location_id)
        self.ledger(user, doc_type, doc_number, item_id, heat, location_id, from_type,
                    qty_out=qty, rate=rate, reference=reference)
        self.ledger(user, doc_type, doc_number, item_id, heat, location_id, to_type,
                    qty_in=qty, rate=rate, reference=reference)

    def reserve_stock(self, user, document_type, document_id, item_id, heat, location_id, qty, doc_number="", rate=0):
        """Move Available -> Reserved and remember which document reserved it."""
        if qty <= 0:
            raise ERPError("Reservation quantity must be more than zero.")
        self._move_stock(user, "Reservation", doc_number or f"{document_type}-{document_id}",
                         item_id, heat, location_id, "Available", "Reserved", qty, rate=rate)
        cur = self.conn.execute(
            """INSERT INTO stock_reservations(document_type,document_id,item_id,heat_batch,location_id,qty,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (document_type, document_id, item_id, heat, location_id, qty, _now()))
        return int(cur.lastrowid)

    def _consume_stock(self, user, doc_type, doc_number, item_id, heat, location_id, qty,
                       reservation_doc_type=None, reservation_doc_id=None, rate=0):
        """Consume Reserved first (for this document), then Available. Ledger out."""
        remaining = float(qty)
        if reservation_doc_type and reservation_doc_id:
            reservations = self.rows(
                """SELECT * FROM stock_reservations WHERE document_type=? AND document_id=?
                   AND item_id=? AND COALESCE(heat_batch,'')=COALESCE(?,'') AND location_id=?
                   AND status='Active' AND qty>0 ORDER BY id""",
                (reservation_doc_type, reservation_doc_id, item_id, heat, location_id))
            for res in reservations:
                if remaining <= 1e-9:
                    break
                use = min(remaining, float(res["qty"]))
                self._check_stock(item_id, use, "Reserved", heat, location_id)
                self.ledger(user, doc_type, doc_number, item_id, heat, location_id,
                            "Reserved", qty_out=use, rate=rate)
                new_qty = float(res["qty"]) - use
                self.conn.execute("UPDATE stock_reservations SET qty=?, status=? WHERE id=?",
                                  (new_qty, "Active" if new_qty > 1e-9 else "Consumed", res["id"]))
                remaining -= use
        if remaining > 1e-9:
            self._check_stock(item_id, remaining, "Available", heat, location_id)
            self.ledger(user, doc_type, doc_number, item_id, heat, location_id,
                        "Available", qty_out=remaining, rate=rate)

    def stock_list(self, include_zero=False) -> list[dict]:
        rows = self.rows(
            """SELECT i.id item_id,i.code item_code,i.name item_name,i.item_type,
                      COALESCE(g.code,'') grade,COALESCE(i.size,'') size,u.code unit,
                      COALESCE(l.heat_batch,'') heat_batch,loc.code location,w.code warehouse,
                      l.stock_type,SUM(l.qty_in-l.qty_out) qty,
                      CASE WHEN SUM(l.qty_in)>0 THEN SUM(l.qty_in*l.rate)/SUM(l.qty_in) ELSE i.standard_rate END rate
               FROM stock_ledger l JOIN items i ON i.id=l.item_id
               JOIN units u ON u.id=i.unit_id LEFT JOIN grades g ON g.id=i.grade_id
               LEFT JOIN locations loc ON loc.id=l.location_id
               LEFT JOIN warehouses w ON w.id=loc.warehouse_id
               GROUP BY i.id,l.heat_batch,l.location_id,l.stock_type
               ORDER BY i.code,l.stock_type,l.heat_batch""")
        for r in rows:
            r["qty"] = round(float(r["qty"]), 6)
            r["value"] = round(r["qty"] * float(r["rate"] or 0), 2)
        return rows if include_zero else [r for r in rows if abs(r["qty"]) > 1e-9]

    def low_stock(self) -> list[dict]:
        rows = self.rows(
            """SELECT i.code item_code,i.name item_name,u.code unit,i.reorder_level,
                      COALESCE((SELECT SUM(qty_in-qty_out) FROM stock_ledger
                                WHERE item_id=i.id AND stock_type='Available'),0) available_qty
               FROM items i JOIN units u ON u.id=i.unit_id
               WHERE i.active=1 AND i.reorder_level>0 ORDER BY i.code""")
        return [r for r in rows if float(r["available_qty"]) <= float(r["reorder_level"])]

    def trace_heat(self, heat_batch: str) -> list[dict]:
        return self.rows(
            """SELECT l.entry_date,l.document_type,l.document_number,i.code item_code,
                      i.name item_name,l.heat_batch,loc.code location,l.stock_type,
                      l.qty_in,l.qty_out,l.reference
               FROM stock_ledger l JOIN items i ON i.id=l.item_id
               LEFT JOIN locations loc ON loc.id=l.location_id
               WHERE l.heat_batch LIKE ? ORDER BY l.id""", (f"%{heat_batch.strip()}%",))

    def post_adjustment(self, user, item_id, heat, location_id, stock_type, qty_change,
                        reason, rate=0, adjustment_type="Adjustment") -> str:
        # Opening stock / adjustments are Admin-only (basic Phase 1 approval).
        if not user or user.get("role") != "Admin":
            raise ERPError("Only Admin can post opening stock or stock adjustments.")
        if not reason.strip():
            raise ERPError("Reason is required for a stock adjustment.")
        if qty_change == 0:
            raise ERPError("Adjustment quantity cannot be zero.")
        with self.tx():
            number = self.next_number("ADJ")
            if qty_change < 0:
                self._check_stock(item_id, abs(qty_change), stock_type, heat, location_id)
                self.ledger(user, adjustment_type, number, item_id, heat, location_id,
                            stock_type, qty_out=abs(qty_change), rate=rate, reference=reason)
            else:
                self.ledger(user, adjustment_type, number, item_id, heat, location_id,
                            stock_type, qty_in=qty_change, rate=rate, reference=reason)
            self.conn.execute(
                """INSERT INTO stock_adjustments(number,adjustment_type,item_id,heat_batch,location_id,
                   stock_type,qty_change,rate,reason,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (number, adjustment_type, item_id, heat, location_id, stock_type,
                 qty_change, rate, reason, user["username"], _now()))
            self.audit(user, "Post adjustment", adjustment_type, number, reason)
            return number

    # ---------- purchase ----------
    def create_pr(self, user, lines, needed_date=None, remarks="") -> str:
        self.require(user, "purchase")
        if not lines:
            raise ERPError("Purchase Request needs at least one line.")
        with self.tx():
            number = self.next_number("PR", needed_date)
            cur = self.conn.execute(
                "INSERT INTO purchase_requests(number,status,needed_date,remarks,created_by,created_at) VALUES(?,?,?,?,?,?)",
                (number, "Draft", needed_date, remarks, user["username"], _now()))
            pr_id = int(cur.lastrowid)
            for line in lines:
                if float(line["qty"]) <= 0:
                    raise ERPError("PR quantity must be more than zero.")
                self.conn.execute(
                    "INSERT INTO purchase_request_lines(pr_id,item_id,qty,estimated_rate) VALUES(?,?,?,?)",
                    (pr_id, line["item_id"], float(line["qty"]), float(line.get("estimated_rate", 0))))
            self.audit(user, "Create PR", "Purchase Request", number)
            return number

    def approve_pr(self, user, pr_id) -> None:
        self.require(user, "purchase")
        with self.tx():
            pr = self.one("SELECT * FROM purchase_requests WHERE id=?", (pr_id,))
            if not pr or pr["status"] != "Draft":
                raise ERPError("Only a Draft Purchase Request can be approved.")
            self.conn.execute("UPDATE purchase_requests SET status='Approved' WHERE id=?", (pr_id,))
            self.audit(user, "Approve PR", "Purchase Request", pr["number"])

    def cancel_document(self, user, kind: str, doc_id: int) -> None:
        """Cancel PR/PO/SO/Production only when no downstream posting exists."""
        table = {"PR": "purchase_requests", "PO": "purchase_orders",
                 "SO": "sales_orders", "PRO": "production_orders"}.get(kind)
        if not table:
            raise ERPError("This document cannot be cancelled here; use reversal where available.")
        perm = {"PR": "purchase", "PO": "purchase", "SO": "sales", "PRO": "production"}[kind]
        self.require(user, perm)
        with self.tx():
            doc = self.one(f"SELECT * FROM {table} WHERE id=?", (doc_id,))
            if not doc:
                raise ERPError("Document not found.")
            if kind == "PO" and self.scalar("SELECT COUNT(*) FROM grns WHERE po_id=? AND status!='Cancelled'", (doc_id,)):
                raise ERPError("PO already has a GRN. Reverse the GRN first; PO cannot be cancelled.")
            if kind == "SO" and self.scalar("SELECT COUNT(*) FROM dispatches WHERE so_id=? AND status!='Cancelled'", (doc_id,)):
                raise ERPError("Sales Order already has a dispatch. Reverse the dispatch first.")
            if kind == "PRO" and float(doc.get("issued_qty") or 0) > 0:
                raise ERPError("Production Order already has material issued; it cannot be cancelled.")
            self.conn.execute(f"UPDATE {table} SET status='Cancelled' WHERE id=?", (doc_id,))
            self.audit(user, f"Cancel {kind}", kind, doc["number"])

    def create_po(self, user, supplier_id, lines, expected_date=None, tax_percent=0,
                  pr_id=None, remarks="", order_date=None, approve=True) -> str:
        self.require(user, "purchase")
        if not lines:
            raise ERPError("Purchase Order needs at least one line.")
        with self.tx():
            number = self.next_number("PO", order_date)
            cur = self.conn.execute(
                """INSERT INTO purchase_orders(number,supplier_id,pr_id,status,order_date,expected_date,
                   tax_percent,remarks,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (number, supplier_id, pr_id, "Approved" if approve else "Draft",
                 order_date or _today(), expected_date, float(tax_percent), remarks,
                 user["username"], _now()))
            po_id = int(cur.lastrowid)
            for line in lines:
                if float(line["qty"]) <= 0:
                    raise ERPError("PO quantity must be more than zero.")
                self.conn.execute(
                    "INSERT INTO purchase_order_lines(po_id,item_id,qty,rate) VALUES(?,?,?,?)",
                    (po_id, line["item_id"], float(line["qty"]), float(line.get("rate", 0))))
            if pr_id:
                self.conn.execute("UPDATE purchase_requests SET status='Converted' WHERE id=?", (pr_id,))
            self.audit(user, "Create PO", "Purchase Order", number)
            return number

    def po_lines(self, po_id) -> list[dict]:
        return self.rows(
            """SELECT pol.*,i.code item_code,i.name item_name,u.code unit,
                      pol.qty-pol.received_qty balance_qty
               FROM purchase_order_lines pol JOIN items i ON i.id=pol.item_id
               JOIN units u ON u.id=i.unit_id WHERE pol.po_id=? ORDER BY pol.id""", (po_id,))

    def document_total(self, lines, tax_percent=0) -> dict:
        subtotal = round(sum(float(l["qty"]) * float(l.get("rate", 0)) for l in lines), 2)
        tax = round(subtotal * float(tax_percent) / 100.0, 2)
        return {"subtotal": subtotal, "tax": tax, "total": round(subtotal + tax, 2)}

    # ---------- GRN + QC ----------
    def create_grn(self, user, po_id, lines, supplier_invoice="", vehicle="",
                   grn_date=None) -> str:
        self.require(user, "grn")
        if not lines:
            raise ERPError("GRN needs at least one line.")
        with self.tx():
            po = self.one("SELECT * FROM purchase_orders WHERE id=?", (po_id,))
            if not po:
                raise ERPError("Purchase Order not found.")
            if po["status"] in ("Cancelled", "Closed", "Draft"):
                raise ERPError(f"GRN cannot be posted against a {po['status']} Purchase Order.")
            if supplier_invoice.strip():
                dup = self.one(
                    "SELECT number FROM grns WHERE supplier_id=? AND supplier_invoice=? AND status!='Cancelled'",
                    (po["supplier_id"], supplier_invoice.strip()))
                if dup:
                    raise ERPError(f"Supplier invoice {supplier_invoice} is already used in {dup['number']}. Please check.")
            number = self.next_number("GRN", grn_date)
            cur = self.conn.execute(
                """INSERT INTO grns(number,po_id,supplier_id,grn_date,supplier_invoice,vehicle,status,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, po_id, po["supplier_id"], grn_date or _today(),
                 supplier_invoice.strip() or None, vehicle, "QC Pending", user["username"], _now()))
            grn_id = int(cur.lastrowid)
            for line in lines:
                po_line = self.one("SELECT * FROM purchase_order_lines WHERE id=? AND po_id=?",
                                   (line["po_line_id"], po_id))
                if not po_line:
                    raise ERPError("PO line not found for this GRN.")
                qty = float(line["qty"])
                balance = float(po_line["qty"]) - float(po_line["received_qty"])
                if qty <= 0:
                    raise ERPError("GRN quantity must be more than zero.")
                if qty > balance + 1e-9:
                    raise ERPError(f"GRN quantity {qty:g} is more than PO balance {balance:g}.")
                cur2 = self.conn.execute(
                    """INSERT INTO grn_lines(grn_id,po_line_id,item_id,qty,heat_batch,location_id,rate)
                       VALUES(?,?,?,?,?,?,?)""",
                    (grn_id, po_line["id"], po_line["item_id"], qty,
                     (line.get("heat_batch") or "").strip() or None, line["location_id"],
                     float(line.get("rate", po_line["rate"]))))
                grn_line_id = int(cur2.lastrowid)
                self.ledger(user, "GRN", number, po_line["item_id"], line.get("heat_batch"),
                            line["location_id"], "QC Pending", qty_in=qty,
                            rate=float(line.get("rate", po_line["rate"])),
                            reference=f"PO {po['number']}", entry_date=grn_date)
                qc_number = self.next_number("QC", grn_date)
                self.conn.execute(
                    "INSERT INTO inspections(number,grn_line_id,status) VALUES(?,?,?)",
                    (qc_number, grn_line_id, "Pending"))
                self.conn.execute(
                    "UPDATE purchase_order_lines SET received_qty=received_qty+? WHERE id=?",
                    (qty, po_line["id"]))
            remaining = self.scalar(
                "SELECT COALESCE(SUM(qty-received_qty),0) FROM purchase_order_lines WHERE po_id=?", (po_id,))
            self.conn.execute("UPDATE purchase_orders SET status=? WHERE id=?",
                              ("Fully Received" if remaining <= 1e-9 else "Partially Received", po_id))
            self.audit(user, "Post GRN", "GRN", number, f"PO {po['number']}")
            return number

    def inspect(self, user, inspection_id, accepted_qty, rejected_qty, chemical_values="",
                mechanical_values="", certificate_ref="", remarks="") -> str:
        self.require(user, "quality")
        accepted, rejected = float(accepted_qty), float(rejected_qty)
        if accepted < 0 or rejected < 0:
            raise ERPError("Accepted/rejected quantity cannot be negative.")
        with self.tx():
            insp = self.one(
                """SELECT ins.*,gl.item_id,gl.qty grn_qty,gl.heat_batch,gl.location_id,gl.rate,
                          g.number grn_number,g.id grn_id
                   FROM inspections ins JOIN grn_lines gl ON gl.id=ins.grn_line_id
                   JOIN grns g ON g.id=gl.grn_id WHERE ins.id=?""", (inspection_id,))
            if not insp:
                raise ERPError("Inspection not found.")
            if insp["status"] != "Pending":
                raise ERPError("This inspection is already completed.")
            inspected = accepted + rejected
            if abs(inspected - float(insp["grn_qty"])) > 1e-9:
                raise ERPError(
                    f"Accepted + Rejected must equal GRN quantity {float(insp['grn_qty']):g}. "
                    f"You entered {inspected:g}.")
            if accepted > 0:
                self._move_stock(user, "QC Inspection", insp["number"], insp["item_id"],
                                 insp["heat_batch"], insp["location_id"],
                                 "QC Pending", "Available", accepted, rate=insp["rate"],
                                 reference=f"GRN {insp['grn_number']}")
            if rejected > 0:
                self._move_stock(user, "QC Inspection", insp["number"], insp["item_id"],
                                 insp["heat_batch"], insp["location_id"],
                                 "QC Pending", "Blocked", rejected, rate=insp["rate"],
                                 reference=f"GRN {insp['grn_number']}")
            status = "Accepted" if rejected == 0 else ("Rejected" if accepted == 0 else "Partially Accepted")
            self.conn.execute(
                """UPDATE inspections SET status=?,inspected_qty=?,accepted_qty=?,rejected_qty=?,
                   chemical_values=?,mechanical_values=?,certificate_ref=?,inspector=?,remarks=?,inspected_at=?
                   WHERE id=?""",
                (status, inspected, accepted, rejected, chemical_values, mechanical_values,
                 certificate_ref, user["display_name"], remarks, _now(), inspection_id))
            pending = self.scalar(
                """SELECT COUNT(*) FROM inspections ins JOIN grn_lines gl ON gl.id=ins.grn_line_id
                   WHERE gl.grn_id=? AND ins.status='Pending'""", (insp["grn_id"],))
            if pending == 0:
                self.conn.execute("UPDATE grns SET status='Completed' WHERE id=?", (insp["grn_id"],))
            self.audit(user, "Post QC", "QC Inspection", insp["number"], status)
            return status

    # ---------- production ----------
    def create_production_order(self, user, finished_item_id, planned_qty, bom_id=None,
                                work_centre_id=None, due_date=None, heat_batch="") -> str:
        self.require(user, "production")
        if float(planned_qty) <= 0:
            raise ERPError("Planned quantity must be more than zero.")
        with self.tx():
            number = self.next_number("PRO")
            self.conn.execute(
                """INSERT INTO production_orders(number,finished_item_id,bom_id,planned_qty,status,
                   work_centre_id,due_date,heat_batch,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (number, finished_item_id, bom_id, float(planned_qty), "Draft",
                 work_centre_id, due_date, heat_batch or None, user["username"], _now()))
            self.audit(user, "Create Production Order", "Production Order", number)
            return number

    def release_production(self, user, production_id, reserve_location_id=None) -> None:
        self.require(user, "production")
        with self.tx():
            order = self.one("SELECT * FROM production_orders WHERE id=?", (production_id,))
            if not order or order["status"] != "Draft":
                raise ERPError("Only a Draft Production Order can be released.")
            self.conn.execute("UPDATE production_orders SET status='Released' WHERE id=?", (production_id,))
            # Reserve BOM components when a location is supplied and stock exists.
            # Shortage does not block release; it stays visible as pending material.
            if order["bom_id"] and reserve_location_id:
                for line in self.rows("SELECT * FROM bom_lines WHERE bom_id=?", (order["bom_id"],)):
                    need = float(order["planned_qty"]) * float(line["qty_per_unit"])
                    # Reserve heat-by-heat from available stock at the location.
                    lots = [r for r in self.stock_list()
                            if r["item_id"] == line["component_item_id"]
                            and r["stock_type"] == "Available"
                            and r["location"] == self.one("SELECT code FROM locations WHERE id=?", (reserve_location_id,))["code"]]
                    for lot in lots:
                        if need <= 1e-9:
                            break
                        take = min(need, float(lot["qty"]))
                        self.reserve_stock(user, "Production Order", production_id,
                                           line["component_item_id"], lot["heat_batch"],
                                           reserve_location_id, take, doc_number=order["number"],
                                           rate=float(lot.get("rate") or 0))
                        need -= take
            self.audit(user, "Release Production Order", "Production Order", order["number"])

    def issue_material(self, user, production_id, item_id, heat, location_id, qty) -> str:
        self.require(user, "production")
        if float(qty) <= 0:
            raise ERPError("Issue quantity must be more than zero.")
        with self.tx():
            order = self.one("SELECT * FROM production_orders WHERE id=?", (production_id,))
            if not order or order["status"] in ("Draft", "Completed", "Cancelled"):
                raise ERPError("Material can be issued only to a Released/In Process Production Order.")
            number = self.next_number("ISS")
            self._consume_stock(user, "Material Issue", number, item_id, heat, location_id,
                                float(qty), "Production Order", production_id)
            self.conn.execute(
                """INSERT INTO production_issues(number,production_order_id,item_id,heat_batch,location_id,qty,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (number, production_id, item_id, heat, location_id, float(qty), user["username"], _now()))
            self.conn.execute(
                "UPDATE production_orders SET issued_qty=issued_qty+?, status='In Process' WHERE id=?",
                (float(qty), production_id))
            self.audit(user, "Issue material", "Material Issue", number, order["number"])
            return number

    def confirm_production(self, user, production_id, finished_qty, scrap_qty=0,
                           loss_qty=0, heat_batch=None, location_id=None,
                           scrap_item_id=None) -> str:
        self.require(user, "production")
        finished, scrap, loss = float(finished_qty), float(scrap_qty), float(loss_qty)
        if min(finished, scrap, loss) < 0 or finished + scrap + loss <= 0:
            raise ERPError("Enter finished, scrap or loss quantity more than zero.")
        with self.tx():
            order = self.one("SELECT * FROM production_orders WHERE id=?", (production_id,))
            if not order or order["status"] not in ("Released", "In Process", "Partially Completed"):
                raise ERPError("Production confirmation needs a Released/In Process order.")
            accounted_before = float(order["produced_qty"]) + float(order["scrap_qty"]) + float(order["loss_qty"])
            # Jobwork receipts also add to produced/scrap/loss, but their input was
            # sent on a challan, not issued in-house.  In-house accounted quantity
            # is therefore tracked from confirmations only for this check.
            inhouse_accounted = self.scalar(
                """SELECT COALESCE(SUM(finished_qty+scrap_qty+loss_qty),0)
                   FROM production_confirmations WHERE production_order_id=?""", (production_id,))
            if inhouse_accounted + finished + scrap + loss > float(order["issued_qty"]) + 1e-9:
                raise ERPError(
                    f"Output + scrap + loss cannot be more than material issued "
                    f"({float(order['issued_qty']):g}). Already accounted: {inhouse_accounted:g}.")
            number = self.next_number("CONF")
            heat = heat_batch or order["heat_batch"]
            if finished > 0:
                finished_item = self.one("SELECT standard_rate FROM items WHERE id=?", (order["finished_item_id"],))
                self.ledger(user, "Production Confirmation", number, order["finished_item_id"],
                            heat, location_id, "Available", qty_in=finished,
                            rate=float(finished_item["standard_rate"] if finished_item else 0),
                            reference=order["number"])
            if scrap > 0:
                scrap_item = self.one("SELECT standard_rate FROM items WHERE id=?",
                                      (scrap_item_id or order["finished_item_id"],))
                self.ledger(user, "Production Confirmation", number,
                            scrap_item_id or order["finished_item_id"], heat, location_id,
                            "Scrap", qty_in=scrap,
                            rate=float(scrap_item["standard_rate"] if scrap_item else 0),
                            reference=order["number"])
            self.conn.execute(
                """INSERT INTO production_confirmations(number,production_order_id,finished_qty,scrap_qty,
                   loss_qty,heat_batch,location_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, production_id, finished, scrap, loss, heat, location_id,
                 user["username"], _now()))
            produced = float(order["produced_qty"]) + finished
            status = "Completed" if produced >= float(order["planned_qty"]) - 1e-9 else "Partially Completed"
            self.conn.execute(
                """UPDATE production_orders SET produced_qty=?, scrap_qty=scrap_qty+?,
                   loss_qty=loss_qty+?, status=? WHERE id=?""",
                (produced, scrap, loss, status, production_id))
            self.audit(user, "Confirm production", "Production Confirmation", number, order["number"])
            return number

    # ---------- jobwork ----------
    def create_jobwork(self, user, jobworker_id, lines, process="", production_order_id=None,
                       expected_date=None, send_date=None) -> str:
        self.require(user, "jobwork")
        if not lines:
            raise ERPError("Jobwork challan needs at least one line.")
        with self.tx():
            number = self.next_number("JW", send_date)
            cur = self.conn.execute(
                """INSERT INTO jobwork_challans(number,jobworker_id,production_order_id,process,status,
                   send_date,expected_date,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, jobworker_id, production_order_id, process, "Sent",
                 send_date or _today(), expected_date, user["username"], _now()))
            challan_id = int(cur.lastrowid)
            for line in lines:
                qty = float(line["qty_sent"])
                if qty <= 0:
                    raise ERPError("Jobwork quantity must be more than zero.")
                # Consume reservation for the linked production order first.
                self._consume_stock(user, "Jobwork Challan", number, line["sent_item_id"],
                                    line.get("heat_batch"), line["location_id"], qty,
                                    "Production Order", production_order_id)
                self.ledger(user, "Jobwork Challan", number, line["sent_item_id"],
                            line.get("heat_batch"), line["location_id"], "With Jobworker",
                            qty_in=qty, reference=process)
                self.conn.execute(
                    """INSERT INTO jobwork_lines(challan_id,sent_item_id,receive_item_id,heat_batch,
                       location_id,qty_sent,rate) VALUES(?,?,?,?,?,?,?)""",
                    (challan_id, line["sent_item_id"], line["receive_item_id"],
                     line.get("heat_batch"), line["location_id"], qty, float(line.get("rate", 0))))
            self.audit(user, "Send jobwork", "Jobwork Challan", number, process)
            return number

    def receive_jobwork(self, user, challan_id, jobwork_line_id, received_qty,
                        scrap_qty=0, loss_qty=0, location_id=None) -> str:
        self.require(user, "jobwork")
        received, scrap, loss = float(received_qty), float(scrap_qty), float(loss_qty)
        if min(received, scrap, loss) < 0 or received + scrap + loss <= 0:
            raise ERPError("Enter received, scrap or loss quantity more than zero.")
        with self.tx():
            line = self.one(
                """SELECT jl.*,jc.number challan_number,jc.production_order_id,jc.status challan_status
                   FROM jobwork_lines jl JOIN jobwork_challans jc ON jc.id=jl.challan_id
                   WHERE jl.id=? AND jl.challan_id=?""", (jobwork_line_id, challan_id))
            if not line:
                raise ERPError("Jobwork line not found.")
            accounted = float(line["qty_received"]) + float(line["qty_scrap"]) + float(line["qty_loss"])
            balance = float(line["qty_sent"]) - accounted
            total = received + scrap + loss
            if total > balance + 1e-9:
                raise ERPError(f"Received + scrap + loss ({total:g}) cannot be more than pending jobwork quantity ({balance:g}).")
            loc = location_id or line["location_id"]
            number = self.next_number("JWR")
            self._check_stock(line["sent_item_id"], total, "With Jobworker", line["heat_batch"], line["location_id"])
            self.ledger(user, "Jobwork Receipt", number, line["sent_item_id"], line["heat_batch"],
                        line["location_id"], "With Jobworker", qty_out=total,
                        reference=line["challan_number"])
            if received > 0:
                receive_item = self.one("SELECT standard_rate FROM items WHERE id=?", (line["receive_item_id"],))
                self.ledger(user, "Jobwork Receipt", number, line["receive_item_id"], line["heat_batch"],
                            loc, "Available", qty_in=received,
                            rate=float(receive_item["standard_rate"] if receive_item else 0),
                            reference=line["challan_number"])
            if scrap > 0:
                self.ledger(user, "Jobwork Receipt", number, line["receive_item_id"], line["heat_batch"],
                            loc, "Scrap", qty_in=scrap, reference=line["challan_number"])
            self.conn.execute(
                """INSERT INTO jobwork_receipts(number,challan_id,jobwork_line_id,received_qty,scrap_qty,
                   loss_qty,location_id,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, challan_id, jobwork_line_id, received, scrap, loss, loc,
                 user["username"], _now()))
            self.conn.execute(
                """UPDATE jobwork_lines SET qty_received=qty_received+?,qty_scrap=qty_scrap+?,
                   qty_loss=qty_loss+? WHERE id=?""", (received, scrap, loss, jobwork_line_id))
            pending = self.scalar(
                "SELECT COALESCE(SUM(qty_sent-qty_received-qty_scrap-qty_loss),0) FROM jobwork_lines WHERE challan_id=?",
                (challan_id,))
            self.conn.execute("UPDATE jobwork_challans SET status=? WHERE id=?",
                              ("Fully Received" if pending <= 1e-9 else "Partially Received", challan_id))
            if line["production_order_id"]:
                order = self.one("SELECT * FROM production_orders WHERE id=?", (line["production_order_id"],))
                if order:
                    produced = float(order["produced_qty"]) + received
                    status = order["status"]
                    if produced >= float(order["planned_qty"]) - 1e-9:
                        status = "Completed"
                    elif status in ("Released", "In Process"):
                        status = "Partially Completed"
                    self.conn.execute(
                        """UPDATE production_orders SET produced_qty=?,scrap_qty=scrap_qty+?,
                           loss_qty=loss_qty+?,status=? WHERE id=?""",
                        (produced, scrap, loss, status, order["id"]))
            self.audit(user, "Receive jobwork", "Jobwork Receipt", number, line["challan_number"])
            return number

    # ---------- sales / dispatch ----------
    def create_sales_order(self, user, customer_id, lines, delivery_date=None,
                           tax_percent=0, remarks="", order_date=None, confirm=True) -> str:
        self.require(user, "sales")
        if not lines:
            raise ERPError("Sales Order needs at least one line.")
        with self.tx():
            number = self.next_number("SO", order_date)
            cur = self.conn.execute(
                """INSERT INTO sales_orders(number,customer_id,status,order_date,delivery_date,
                   tax_percent,remarks,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, customer_id, "Confirmed" if confirm else "Draft",
                 order_date or _today(), delivery_date, float(tax_percent), remarks,
                 user["username"], _now()))
            so_id = int(cur.lastrowid)
            for line in lines:
                if float(line["qty"]) <= 0:
                    raise ERPError("Sales Order quantity must be more than zero.")
                self.conn.execute(
                    "INSERT INTO sales_order_lines(so_id,item_id,qty,rate) VALUES(?,?,?,?)",
                    (so_id, line["item_id"], float(line["qty"]), float(line.get("rate", 0))))
            self.audit(user, "Create Sales Order", "Sales Order", number)
            return number

    def reserve_for_sales_order(self, user, so_id, location_id, preferred_heat=None) -> float:
        """Reserve available finished stock for confirmed SO lines. Returns reserved qty."""
        self.require(user, "sales")
        reserved_total = 0.0
        with self.tx():
            so = self.one("SELECT * FROM sales_orders WHERE id=?", (so_id,))
            if not so or so["status"] not in ("Confirmed", "Partially Dispatched"):
                raise ERPError("Reservation needs a Confirmed Sales Order.")
            loc_code = self.one("SELECT code FROM locations WHERE id=?", (location_id,))["code"]
            for line in self.rows("SELECT * FROM sales_order_lines WHERE so_id=?", (so_id,)):
                need = float(line["qty"]) - float(line["dispatched_qty"])
                lots = [r for r in self.stock_list()
                        if r["item_id"] == line["item_id"] and r["stock_type"] == "Available"
                        and r["location"] == loc_code]
                if preferred_heat:
                    lots.sort(key=lambda r: 0 if r["heat_batch"] == preferred_heat else 1)
                for lot in lots:
                    if need <= 1e-9:
                        break
                    take = min(need, float(lot["qty"]))
                    self.reserve_stock(user, "Sales Order", so_id, line["item_id"],
                                       lot["heat_batch"], location_id, take, doc_number=so["number"],
                                       rate=float(lot.get("rate") or 0))
                    reserved_total += take
                    need -= take
            self.audit(user, "Reserve stock", "Sales Order", so["number"], f"{reserved_total:g}")
            return reserved_total

    def create_dispatch(self, user, so_id, lines, vehicle="", transporter="",
                        dispatch_date=None) -> str:
        self.require(user, "sales")
        if not lines:
            raise ERPError("Dispatch needs at least one line.")
        with self.tx():
            so = self.one("SELECT * FROM sales_orders WHERE id=?", (so_id,))
            if not so or so["status"] in ("Draft", "Cancelled", "Closed", "Fully Dispatched"):
                raise ERPError("Dispatch needs a Confirmed/Partially Dispatched Sales Order.")
            number = self.next_number("DC", dispatch_date)
            cur = self.conn.execute(
                """INSERT INTO dispatches(number,so_id,customer_id,dispatch_date,vehicle,transporter,
                   status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, so_id, so["customer_id"], dispatch_date or _today(), vehicle,
                 transporter, "Posted", user["username"], _now()))
            dispatch_id = int(cur.lastrowid)
            for line in lines:
                so_line = self.one("SELECT * FROM sales_order_lines WHERE id=? AND so_id=?",
                                   (line["so_line_id"], so_id))
                if not so_line:
                    raise ERPError("Sales Order line not found for this dispatch.")
                qty = float(line["qty"])
                balance = float(so_line["qty"]) - float(so_line["dispatched_qty"])
                if qty <= 0:
                    raise ERPError("Dispatch quantity must be more than zero.")
                if qty > balance + 1e-9:
                    raise ERPError(f"Dispatch quantity {qty:g} is more than Sales Order balance {balance:g}.")
                self._consume_stock(user, "Dispatch", number, so_line["item_id"],
                                    line.get("heat_batch"), line["location_id"], qty,
                                    "Sales Order", so_id, rate=float(so_line["rate"]))
                self.conn.execute(
                    """INSERT INTO dispatch_lines(dispatch_id,so_line_id,item_id,heat_batch,location_id,qty,rate)
                       VALUES(?,?,?,?,?,?,?)""",
                    (dispatch_id, so_line["id"], so_line["item_id"], line.get("heat_batch"),
                     line["location_id"], qty, float(so_line["rate"])))
                self.conn.execute(
                    "UPDATE sales_order_lines SET dispatched_qty=dispatched_qty+? WHERE id=?",
                    (qty, so_line["id"]))
            remaining = self.scalar(
                "SELECT COALESCE(SUM(qty-dispatched_qty),0) FROM sales_order_lines WHERE so_id=?", (so_id,))
            self.conn.execute("UPDATE sales_orders SET status=? WHERE id=?",
                              ("Fully Dispatched" if remaining <= 1e-9 else "Partially Dispatched", so_id))
            self.audit(user, "Post dispatch", "Dispatch", number, so["number"])
            return number

    def reverse_dispatch(self, user, dispatch_id) -> str:
        self.require(user, "sales")
        with self.tx():
            dispatch = self.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
            if not dispatch or dispatch["status"] != "Posted":
                raise ERPError("Only a Posted dispatch can be reversed.")
            number = self.next_number("DCR")
            for line in self.rows("SELECT * FROM dispatch_lines WHERE dispatch_id=?", (dispatch_id,)):
                self.ledger(user, "Dispatch Reversal", number, line["item_id"], line["heat_batch"],
                            line["location_id"], "Available", qty_in=float(line["qty"]),
                            rate=float(line["rate"]), reference=dispatch["number"])
                self.conn.execute(
                    "UPDATE sales_order_lines SET dispatched_qty=dispatched_qty-? WHERE id=?",
                    (float(line["qty"]), line["so_line_id"]))
            self.conn.execute("UPDATE dispatches SET status='Reversed' WHERE id=?", (dispatch_id,))
            remaining = self.scalar(
                "SELECT COALESCE(SUM(qty-dispatched_qty),0) FROM sales_order_lines WHERE so_id=?",
                (dispatch["so_id"],))
            total = self.scalar("SELECT COALESCE(SUM(qty),0) FROM sales_order_lines WHERE so_id=?", (dispatch["so_id"],))
            status = "Confirmed" if remaining >= total - 1e-9 else "Partially Dispatched"
            self.conn.execute("UPDATE sales_orders SET status=? WHERE id=?", (status, dispatch["so_id"]))
            self.audit(user, "Reverse dispatch", "Dispatch Reversal", number, dispatch["number"])
            return number

    # ---------- lists, dashboard, reports ----------
    def list_masters(self, table: str) -> list[dict]:
        allowed = {"units", "grades", "warehouses", "locations", "suppliers", "customers",
                   "items", "work_centres", "employees", "boms"}
        if table not in allowed:
            raise ERPError("Unknown master list.")
        if table == "items":
            return self.rows(
                """SELECT i.*,u.code unit,COALESCE(g.code,'') grade FROM items i
                   JOIN units u ON u.id=i.unit_id LEFT JOIN grades g ON g.id=i.grade_id ORDER BY i.code""")
        if table == "locations":
            return self.rows(
                """SELECT l.*,w.code warehouse FROM locations l JOIN warehouses w ON w.id=l.warehouse_id
                   ORDER BY w.code,l.code""")
        if table == "boms":
            return self.rows(
                """SELECT b.*,i.code finished_code,i.name finished_name FROM boms b
                   JOIN items i ON i.id=b.finished_item_id ORDER BY i.code""")
        return self.rows(f"SELECT * FROM {table} ORDER BY code")

    def purchase_orders(self) -> list[dict]:
        return self.rows(
            """SELECT po.*,s.name supplier,s.code supplier_code,
                      (SELECT COALESCE(SUM(qty*rate),0) FROM purchase_order_lines WHERE po_id=po.id) subtotal,
                      (SELECT COALESCE(SUM(qty-received_qty),0) FROM purchase_order_lines WHERE po_id=po.id) balance_qty
               FROM purchase_orders po JOIN suppliers s ON s.id=po.supplier_id ORDER BY po.id DESC""")

    def purchase_requests(self) -> list[dict]:
        return self.rows("SELECT * FROM purchase_requests ORDER BY id DESC")

    def grns(self) -> list[dict]:
        return self.rows(
            """SELECT g.*,po.number po_number,s.name supplier FROM grns g
               JOIN purchase_orders po ON po.id=g.po_id JOIN suppliers s ON s.id=g.supplier_id
               ORDER BY g.id DESC""")

    def inspections(self, status=None) -> list[dict]:
        sql = """SELECT ins.*,g.number grn_number,i.code item_code,i.name item_name,u.code unit,
                        gl.qty grn_qty,gl.heat_batch,loc.code location,s.name supplier
                 FROM inspections ins JOIN grn_lines gl ON gl.id=ins.grn_line_id
                 JOIN grns g ON g.id=gl.grn_id JOIN items i ON i.id=gl.item_id
                 JOIN units u ON u.id=i.unit_id JOIN locations loc ON loc.id=gl.location_id
                 JOIN suppliers s ON s.id=g.supplier_id"""
        params: list[Any] = []
        if status:
            sql += " WHERE ins.status=?"
            params.append(status)
        return self.rows(sql + " ORDER BY ins.id DESC", params)

    def production_orders(self) -> list[dict]:
        return self.rows(
            """SELECT po.*,i.code finished_code,i.name finished_name,u.code unit,
                      COALESCE(wc.name,'') work_centre
               FROM production_orders po JOIN items i ON i.id=po.finished_item_id
               JOIN units u ON u.id=i.unit_id
               LEFT JOIN work_centres wc ON wc.id=po.work_centre_id ORDER BY po.id DESC""")

    def jobwork_challans(self) -> list[dict]:
        return self.rows(
            """SELECT jc.*,s.name jobworker,
                      (SELECT COALESCE(SUM(qty_sent-qty_received-qty_scrap-qty_loss),0)
                       FROM jobwork_lines WHERE challan_id=jc.id) pending_qty
               FROM jobwork_challans jc JOIN suppliers s ON s.id=jc.jobworker_id ORDER BY jc.id DESC""")

    def jobwork_lines(self, challan_id=None) -> list[dict]:
        sql = """SELECT jl.*,jc.number challan_number,s.name jobworker,
                        si.code sent_code,ri.code receive_code,u.code unit,
                        jl.qty_sent-jl.qty_received-jl.qty_scrap-jl.qty_loss pending_qty
                 FROM jobwork_lines jl JOIN jobwork_challans jc ON jc.id=jl.challan_id
                 JOIN suppliers s ON s.id=jc.jobworker_id
                 JOIN items si ON si.id=jl.sent_item_id JOIN items ri ON ri.id=jl.receive_item_id
                 JOIN units u ON u.id=si.unit_id"""
        params: list[Any] = []
        if challan_id:
            sql += " WHERE jl.challan_id=?"
            params.append(challan_id)
        return self.rows(sql + " ORDER BY jl.id DESC", params)

    def sales_orders(self) -> list[dict]:
        return self.rows(
            """SELECT so.*,c.name customer,c.code customer_code,
                      (SELECT COALESCE(SUM(qty*rate),0) FROM sales_order_lines WHERE so_id=so.id) subtotal,
                      (SELECT COALESCE(SUM(qty-dispatched_qty),0) FROM sales_order_lines WHERE so_id=so.id) balance_qty
               FROM sales_orders so JOIN customers c ON c.id=so.customer_id ORDER BY so.id DESC""")

    def so_lines(self, so_id) -> list[dict]:
        return self.rows(
            """SELECT sol.*,i.code item_code,i.name item_name,u.code unit,
                      sol.qty-sol.dispatched_qty balance_qty
               FROM sales_order_lines sol JOIN items i ON i.id=sol.item_id
               JOIN units u ON u.id=i.unit_id WHERE sol.so_id=? ORDER BY sol.id""", (so_id,))

    def dispatches(self) -> list[dict]:
        return self.rows(
            """SELECT d.*,so.number so_number,c.name customer FROM dispatches d
               JOIN sales_orders so ON so.id=d.so_id JOIN customers c ON c.id=d.customer_id
               ORDER BY d.id DESC""")

    def ledger_rows(self, heat_batch=None, limit=500) -> list[dict]:
        sql = """SELECT l.entry_date,l.document_type,l.document_number,i.code item_code,
                        i.name item_name,l.heat_batch,loc.code location,l.stock_type,
                        l.qty_in,l.qty_out,l.rate,l.reference,l.created_by
                 FROM stock_ledger l JOIN items i ON i.id=l.item_id
                 LEFT JOIN locations loc ON loc.id=l.location_id"""
        params: list[Any] = []
        if heat_batch:
            sql += " WHERE l.heat_batch LIKE ?"
            params.append(f"%{heat_batch}%")
        return self.rows(sql + " ORDER BY l.id DESC LIMIT ?", (*params, limit))

    def dashboard(self, user: Optional[dict] = None) -> dict[str, Any]:
        stock = self.stock_list()
        today = _today()
        finance = self.finance_dashboard(today)
        hr = self.hr_dashboard(today[:7])
        self.sync_alerts()
        alerts = self.alerts(user=user)
        return {
            "active_alerts": len(alerts),
            "high_alerts": sum(1 for a in alerts if a["severity"] == "High"),
            "alerts": alerts[:8],
            "maintenance_due": int(self.scalar(
                """SELECT COUNT(*) FROM maintenance_plans
                   WHERE status='Active' AND next_due_date<=date('now','+7 days')""")),
            "open_maintenance": int(self.scalar(
                "SELECT COUNT(*) FROM maintenance_orders WHERE status IN ('Open','In Progress')")),
            "active_labels": int(self.scalar(
                "SELECT COUNT(*) FROM stock_labels WHERE status='Active'")),
            "total_payable": finance["total_payable"],
            "overdue_payable": finance["overdue_payable"],
            "total_receivable": finance["total_receivable"],
            "overdue_receivable": finance["overdue_receivable"],
            "payments_this_month": finance["payments_this_month"],
            "receipts_this_month": finance["receipts_this_month"],
            "pending_approvals": finance["pending_approvals"],
            "active_employees": hr["active_employees"],
            "average_attendance_percent": hr["average_attendance_percent"],
            "stock_value": round(sum(r["value"] for r in stock if r["stock_type"] in ("Available", "Reserved", "QC Pending")), 2),
            "available_qty": round(sum(r["qty"] for r in stock if r["stock_type"] == "Available"), 3),
            "qc_pending_qty": round(sum(r["qty"] for r in stock if r["stock_type"] == "QC Pending"), 3),
            "blocked_qty": round(sum(r["qty"] for r in stock if r["stock_type"] == "Blocked"), 3),
            "jobworker_qty": round(sum(r["qty"] for r in stock if r["stock_type"] == "With Jobworker"), 3),
            "low_stock_count": len(self.low_stock()),
            "pending_po_count": int(self.scalar(
                "SELECT COUNT(*) FROM purchase_orders WHERE status IN ('Approved','Partially Received')")),
            "overdue_po_count": int(self.scalar(
                """SELECT COUNT(*) FROM purchase_orders WHERE status IN ('Approved','Partially Received')
                   AND expected_date IS NOT NULL AND expected_date<?""", (today,))),
            "pending_qc_count": int(self.scalar("SELECT COUNT(*) FROM inspections WHERE status='Pending'")),
            "production_pending_count": int(self.scalar(
                "SELECT COUNT(*) FROM production_orders WHERE status IN ('Released','In Process','Partially Completed')")),
            "jobwork_pending_qty": round(self.scalar(
                "SELECT COALESCE(SUM(qty_sent-qty_received-qty_scrap-qty_loss),0) FROM jobwork_lines"), 3),
            "pending_dispatch_count": int(self.scalar(
                "SELECT COUNT(*) FROM sales_orders WHERE status IN ('Confirmed','Partially Dispatched')")),
            "dispatches_this_month": int(self.scalar(
                "SELECT COUNT(*) FROM dispatches WHERE status='Posted' AND substr(dispatch_date,1,7)=substr(?,1,7)", (today,))),
            "recent_movements": self.ledger_rows(limit=12),
            "stock_by_type": self.rows(
                """SELECT stock_type,SUM(qty_in-qty_out) qty FROM stock_ledger
                   GROUP BY stock_type HAVING ABS(qty)>0.000001 ORDER BY stock_type"""),
        }

    def report(self, name: str) -> list[dict]:
        if name == "Stock Summary":
            return self.stock_list()
        if name == "Stock Ledger":
            return self.ledger_rows(limit=5000)
        if name == "Low Stock":
            return self.low_stock()
        if name == "Pending Purchase Orders":
            return [r for r in self.purchase_orders() if r["status"] in ("Approved", "Partially Received")]
        if name == "Pending QC":
            return self.inspections("Pending")
        if name == "QC / Rejection Report":
            return self.inspections()
        if name == "Production Plan vs Actual":
            return self.production_orders()
        if name == "Pending Jobwork":
            return [r for r in self.jobwork_lines() if float(r["pending_qty"]) > 1e-9]
        if name == "Pending Sales Orders":
            return [r for r in self.sales_orders() if r["status"] in ("Confirmed", "Partially Dispatched")]
        if name == "Dispatch Register":
            return self.dispatches()
        if name == "Purchase Bills":
            return self.purchase_bills()
        if name == "Sales Invoices":
            return self.sales_invoices()
        if name == "Payable Ageing":
            return self.ageing_report("payable")
        if name == "Receivable Ageing":
            return self.ageing_report("receivable")
        if name == "Payment Register":
            return self.supplier_payments()
        if name == "Receipt Register":
            return self.customer_receipts()
        if name == "Order Costing & Margin":
            return self.order_costing()
        if name == "Attendance Summary":
            return self.attendance_summary()
        if name == "Attendance Register":
            return self.attendance_rows()
        if name == "Approval Requests":
            return self.approval_requests()
        if name == "Audit Log":
            return self.audit_log()
        if name == "Stock Labels":
            return self.stock_labels()
        if name == "Import History":
            return self.import_history()
        if name == "Document Extractions":
            return self.document_extractions()
        if name == "Alerts":
            self.sync_alerts()
            return self.alerts(include_resolved=True)
        if name == "Maintenance Orders":
            return self.maintenance_orders()
        if name == "Maintenance Plans":
            return self.maintenance_plans()
        if name == "Machine Master":
            return self.machines()
        raise ERPError(f"Unknown report: {name}")

    # ---------- printable documents (HTML download / print) ----------
    def printable_html(self, kind: str, doc_id: int) -> tuple[str, str]:
        company = self.company()
        title = ""
        meta: list[tuple[str, Any]] = []
        lines: list[dict] = []
        columns: list[tuple[str, str]] = []
        total = None
        if kind == "PO":
            doc = self.one("SELECT po.*,s.name supplier FROM purchase_orders po JOIN suppliers s ON s.id=po.supplier_id WHERE po.id=?", (doc_id,))
            if not doc: raise ERPError("Purchase Order not found.")
            title = f"Purchase Order {doc['number']}"
            meta = [("Supplier", doc["supplier"]), ("Order date", doc["order_date"]),
                    ("Expected date", doc["expected_date"]), ("Status", doc["status"])]
            lines = self.po_lines(doc_id)
            columns = [("item_code", "Item"), ("item_name", "Description"), ("qty", "Qty"),
                       ("unit", "Unit"), ("rate", "Rate"), ("received_qty", "Received")]
            total = self.document_total(lines, doc["tax_percent"])
        elif kind == "GRN":
            doc = self.one("SELECT g.*,po.number po_number,s.name supplier FROM grns g JOIN purchase_orders po ON po.id=g.po_id JOIN suppliers s ON s.id=g.supplier_id WHERE g.id=?", (doc_id,))
            if not doc: raise ERPError("GRN not found.")
            title = f"GRN / Material Inward {doc['number']}"
            meta = [("Supplier", doc["supplier"]), ("PO", doc["po_number"]),
                    ("Supplier invoice", doc["supplier_invoice"]), ("Vehicle", doc["vehicle"]),
                    ("Date", doc["grn_date"]), ("Status", doc["status"])]
            lines = self.rows(
                """SELECT i.code item_code,i.name item_name,gl.qty,u.code unit,gl.heat_batch,loc.code location,gl.rate
                   FROM grn_lines gl JOIN items i ON i.id=gl.item_id JOIN units u ON u.id=i.unit_id
                   JOIN locations loc ON loc.id=gl.location_id WHERE gl.grn_id=?""", (doc_id,))
            columns = [("item_code", "Item"), ("item_name", "Description"), ("qty", "Qty"),
                       ("unit", "Unit"), ("heat_batch", "Heat/Batch"), ("location", "Location")]
        elif kind == "JW":
            doc = self.one("SELECT jc.*,s.name jobworker FROM jobwork_challans jc JOIN suppliers s ON s.id=jc.jobworker_id WHERE jc.id=?", (doc_id,))
            if not doc: raise ERPError("Jobwork challan not found.")
            title = f"Jobwork Challan {doc['number']}"
            meta = [("Jobworker", doc["jobworker"]), ("Process", doc["process"]),
                    ("Send date", doc["send_date"]), ("Expected date", doc["expected_date"]),
                    ("Status", doc["status"])]
            lines = self.jobwork_lines(doc_id)
            columns = [("sent_code", "Sent item"), ("receive_code", "Receive item"),
                       ("heat_batch", "Heat/Batch"), ("qty_sent", "Sent qty"), ("unit", "Unit"),
                       ("pending_qty", "Pending qty")]
        elif kind == "DC":
            doc = self.one("SELECT d.*,so.number so_number,c.name customer FROM dispatches d JOIN sales_orders so ON so.id=d.so_id JOIN customers c ON c.id=d.customer_id WHERE d.id=?", (doc_id,))
            if not doc: raise ERPError("Dispatch not found.")
            title = f"Dispatch / Delivery Note {doc['number']}"
            meta = [("Customer", doc["customer"]), ("Sales Order", doc["so_number"]),
                    ("Dispatch date", doc["dispatch_date"]), ("Vehicle", doc["vehicle"]),
                    ("Transporter", doc["transporter"]), ("Status", doc["status"])]
            lines = self.rows(
                """SELECT i.code item_code,i.name item_name,dl.qty,u.code unit,dl.heat_batch,loc.code location,dl.rate
                   FROM dispatch_lines dl JOIN items i ON i.id=dl.item_id JOIN units u ON u.id=i.unit_id
                   JOIN locations loc ON loc.id=dl.location_id WHERE dl.dispatch_id=?""", (doc_id,))
            columns = [("item_code", "Item"), ("item_name", "Description"), ("qty", "Qty"),
                       ("unit", "Unit"), ("heat_batch", "Heat/Batch"), ("location", "Location")]
            total = self.document_total(lines, 0)
        elif kind == "PB":
            doc = self._bill_row(doc_id)
            title = f"Purchase Bill {doc['number']}"
            meta = [("Supplier", doc["supplier"]), ("Supplier bill number", doc["supplier_bill_number"]),
                    ("PO", doc.get("po_number")), ("GRN", doc.get("grn_number")),
                    ("Bill date", doc["bill_date"]), ("Due date", doc["due_date"]),
                    ("Status", doc["display_status"]), ("Paid", f"{doc['paid_amount']:,.2f}"),
                    ("Balance payable", f"{doc['balance']:,.2f}")]
            lines = [{"description": "Material / service as per linked PO/GRN (demo)",
                      "taxable": doc["taxable_amount"], "tax_percent": doc["tax_percent"],
                      "tax": doc["tax_amount"], "total": doc["total_amount"]}]
            columns = [("description", "Description"), ("taxable", "Taxable amount"),
                       ("tax_percent", "Tax %"), ("tax", "Tax"), ("total", "Total")]
        elif kind == "INV":
            doc = self._invoice_row(doc_id)
            title = f"Sales Invoice {doc['number']}"
            meta = [("Customer", doc["customer"]), ("Sales Order", doc.get("so_number")),
                    ("Dispatch", doc.get("dispatch_number")), ("Invoice date", doc["invoice_date"]),
                    ("Due date", doc["due_date"]), ("Status", doc["display_status"]),
                    ("Received", f"{doc['received_amount']:,.2f}"),
                    ("Balance receivable", f"{doc['balance']:,.2f}")]
            lines = [{"description": "Finished goods as per linked Sales Order/Dispatch (demo)",
                      "taxable": doc["taxable_amount"], "tax_percent": doc["tax_percent"],
                      "tax": doc["tax_amount"], "total": doc["total_amount"]}]
            columns = [("description", "Description"), ("taxable", "Taxable amount"),
                       ("tax_percent", "Tax %"), ("tax", "Tax"), ("total", "Total")]
        elif kind in ("PAY", "REC"):
            if kind == "PAY":
                doc = self.one(
                    """SELECT sp.*,pb.number bill_number,s.name party FROM supplier_payments sp
                       JOIN purchase_bills pb ON pb.id=sp.bill_id
                       JOIN suppliers s ON s.id=pb.supplier_id WHERE sp.id=?""", (doc_id,))
                title = f"Payment Voucher {doc['number']}" if doc else ""
                date_label, date_value, ref_label, ref_value = "Payment date", doc and doc["payment_date"], "Purchase Bill", doc and doc["bill_number"]
            else:
                doc = self.one(
                    """SELECT cr.*,si.number invoice_number,c.name party FROM customer_receipts cr
                       JOIN sales_invoices si ON si.id=cr.invoice_id
                       JOIN customers c ON c.id=si.customer_id WHERE cr.id=?""", (doc_id,))
                title = f"Receipt Voucher {doc['number']}" if doc else ""
                date_label, date_value, ref_label, ref_value = "Receipt date", doc and doc["receipt_date"], "Sales Invoice", doc and doc["invoice_number"]
            if not doc:
                raise ERPError("Voucher not found.")
            meta = [("Party", doc["party"]), (ref_label, ref_value), (date_label, date_value),
                    ("Mode", doc["mode"]), ("Reference", doc["reference"]), ("Status", doc["status"])]
            lines = [{"description": title, "amount": doc["amount"]}]
            columns = [("description", "Description"), ("amount", "Amount (demo ₹)")]
        elif kind == "CERT":
            doc = self.one(
                """SELECT ins.*,g.number grn_number,i.code item_code,i.name item_name,
                          COALESCE(gr.code,'') grade,gl.heat_batch,s.name supplier
                   FROM inspections ins JOIN grn_lines gl ON gl.id=ins.grn_line_id
                   JOIN grns g ON g.id=gl.grn_id JOIN items i ON i.id=gl.item_id
                   LEFT JOIN grades gr ON gr.id=i.grade_id
                   JOIN suppliers s ON s.id=g.supplier_id WHERE ins.id=?""", (doc_id,))
            if not doc:
                raise ERPError("Inspection not found for certificate.")
            dispatch = self.one(
                """SELECT d.number dispatch_number,c.name customer FROM dispatch_lines dl
                   JOIN dispatches d ON d.id=dl.dispatch_id
                   JOIN customers c ON c.id=d.customer_id
                   WHERE dl.heat_batch=? AND d.status='Posted' ORDER BY d.id DESC LIMIT 1""",
                (doc["heat_batch"],))
            title = f"MTC-Style Quality Certificate (Demo) {doc['certificate_ref'] or doc['number']}"
            meta = [("Certificate reference", doc["certificate_ref"] or doc["number"]),
                    ("Item", f"{doc['item_code']} — {doc['item_name']}"),
                    ("Grade", doc["grade"]), ("Heat / Batch", doc["heat_batch"]),
                    ("Supplier (demo)", doc["supplier"]), ("GRN", doc["grn_number"]),
                    ("QC status", doc["status"]), ("Accepted qty", doc["accepted_qty"]),
                    ("Customer (demo)", dispatch["customer"] if dispatch else "—"),
                    ("Dispatch", dispatch["dispatch_number"] if dispatch else "—"),
                    ("Important", "DEMO / FICTIONAL — sample format only, not a legal test certificate")]
            lines = [{"test": "Chemical values (demo)", "result": doc["chemical_values"] or "—"},
                     {"test": "Mechanical values (demo)", "result": doc["mechanical_values"] or "—"},
                     {"test": "Inspector (demo)", "result": doc["inspector"] or "—"},
                     {"test": "Remarks", "result": doc["remarks"] or "—"}]
            columns = [("test", "Test / Field"), ("result", "Result")]
        else:
            raise ERPError("Unknown printable document.")

        def esc(value: Any) -> str:
            return (str("" if value is None else value)
                    .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

        meta_html = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in meta)
        head = "".join(f"<th>{esc(label)}</th>" for _key, label in columns)
        body = "".join(
            "<tr>" + "".join(f"<td>{esc(line.get(key))}</td>" for key, _label in columns) + "</tr>"
            for line in lines)
        total_html = ""
        if total:
            total_html = (f"<p><b>Subtotal:</b> {total['subtotal']:,.2f} &nbsp; "
                          f"<b>Tax:</b> {total['tax']:,.2f} &nbsp; <b>Total:</b> {total['total']:,.2f}</p>")
        html = f"""<!doctype html><html><head><meta charset='utf-8'><title>{esc(title)}</title>
<style>body{{font-family:Arial,sans-serif;margin:40px;color:#17202a}}h1{{margin-bottom:4px}}
.demo{{color:#9c1c1c;font-weight:bold;border:1px solid #9c1c1c;display:inline-block;padding:4px 8px}}
table{{border-collapse:collapse;width:100%;margin:16px 0}}th,td{{border:1px solid #bbb;padding:7px;text-align:left}}
.meta{{width:55%}}.meta th{{background:#eef3f7;width:35%}}@media print{{button{{display:none}}}}</style></head>
<body><p class='demo'>{esc(company.get('demo_label'))}</p><h1>{esc(company.get('name'))}</h1>
<p>{esc(company.get('address'))}</p><h2>{esc(title)}</h2>
<table class='meta'>{meta_html}</table><table><tr>{head}</tr>{body}</table>{total_html}
<p>Prepared by: __________________ &nbsp;&nbsp; Checked by: __________________ &nbsp;&nbsp; Authorised sign: __________________</p>
<button onclick='window.print()'>Print</button></body></html>"""
        filename = title.lower().replace(" ", "-").replace("/", "-") + ".html"
        return filename, html

    # ---------- Phase 2: settings & approvals ----------
    def approval_threshold(self) -> float:
        row = self.one("SELECT value FROM app_settings WHERE key='approval_threshold'")
        return float(row["value"]) if row else 50000.0

    def set_approval_threshold(self, user, amount) -> None:
        if not user or user.get("role") != "Admin":
            raise ERPError("Only Admin can change the approval limit.")
        if float(amount) < 0:
            raise ERPError("Approval limit cannot be negative.")
        with self.tx():
            self.conn.execute(
                "INSERT INTO app_settings(key,value) VALUES('approval_threshold',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(float(amount)),))
            self.audit(user, "Change approval limit", "Settings", "approval_threshold", str(amount))

    def _request_approval(self, user, request_type, document_type, document_id,
                          document_number, amount=None, payload="") -> str:
        number = self.next_number("APR")
        self.conn.execute(
            """INSERT INTO approval_requests(number,request_type,document_type,document_id,
               document_number,amount,payload,requested_by,requested_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (number, request_type, document_type, document_id, document_number,
             amount, payload, user["username"], _now()))
        self.audit(user, "Request approval", document_type, document_number,
                   f"{request_type} via {number}")
        return number

    def approval_requests(self, status=None) -> list[dict]:
        sql = "SELECT * FROM approval_requests"
        params: list[Any] = []
        if status:
            sql += " WHERE status=?"
            params.append(status)
        return self.rows(sql + " ORDER BY id DESC", params)

    def decide_approval(self, user, approval_id, approve: bool, reason="") -> str:
        if not user or user.get("role") not in ("Admin", "Management"):
            raise ERPError("Only Admin or Manager can approve or reject requests.")
        with self.tx():
            req = self.one("SELECT * FROM approval_requests WHERE id=?", (approval_id,))
            if not req:
                raise ERPError("Approval request not found.")
            if req["status"] != "Pending Approval":
                raise ERPError("This request is already decided.")
            if req["requested_by"] == user["username"]:
                raise ERPError("You cannot approve your own request. A second user must approve it.")
            new_status = "Approved" if approve else "Rejected"
            doc_type, doc_id = req["document_type"], req["document_id"]
            if doc_type == "Supplier Payment":
                pay = self.one("SELECT * FROM supplier_payments WHERE id=?", (doc_id,))
                if approve:
                    bill = self._bill_row(pay["bill_id"])
                    if float(pay["amount"]) > float(bill["balance"]) + 1e-9:
                        raise ERPError("Payment is now more than the bill balance. Reject it and create a correct payment.")
                self.conn.execute("UPDATE supplier_payments SET status=? WHERE id=?",
                                  ("Posted" if approve else "Rejected", doc_id))
            elif doc_type == "Customer Receipt":
                rec = self.one("SELECT * FROM customer_receipts WHERE id=?", (doc_id,))
                if approve:
                    inv = self._invoice_row(rec["invoice_id"])
                    if float(rec["amount"]) > float(inv["balance"]) + 1e-9:
                        raise ERPError("Receipt is now more than the invoice balance. Reject it and create a correct receipt.")
                self.conn.execute("UPDATE customer_receipts SET status=? WHERE id=?",
                                  ("Posted" if approve else "Rejected", doc_id))
            elif doc_type == "Stock Adjustment":
                adj = self.one("SELECT * FROM stock_adjustments WHERE id=?", (doc_id,))
                if approve:
                    qty = float(adj["qty_change"])
                    if qty < 0:
                        self._check_stock(adj["item_id"], abs(qty), adj["stock_type"],
                                          adj["heat_batch"], adj["location_id"])
                        self.ledger(user, adj["adjustment_type"], adj["number"], adj["item_id"],
                                    adj["heat_batch"], adj["location_id"], adj["stock_type"],
                                    qty_out=abs(qty), rate=float(adj["rate"]), reference=adj["reason"])
                    else:
                        self.ledger(user, adj["adjustment_type"], adj["number"], adj["item_id"],
                                    adj["heat_batch"], adj["location_id"], adj["stock_type"],
                                    qty_in=qty, rate=float(adj["rate"]), reference=adj["reason"])
                self.conn.execute("UPDATE stock_adjustments SET status=? WHERE id=?",
                                  ("Posted" if approve else "Rejected", doc_id))
            self.conn.execute(
                """UPDATE approval_requests SET status=?,approver=?,decision_reason=?,decided_at=?
                   WHERE id=?""", (new_status, user["username"], reason, _now(), approval_id))
            self.audit(user, f"{new_status} approval", doc_type, req["document_number"],
                       f"{req['number']}: {reason}".strip())
            return new_status

    def request_stock_adjustment(self, user, item_id, heat, location_id, stock_type,
                                 qty_change, reason, rate=0, adjustment_type="Adjustment") -> str:
        """Any logged-in operations role may request; Manager/Admin approves."""
        if not user or user.get("role") == "Management":
            raise ERPError("Please log in with an operations role to request an adjustment.")
        if not reason.strip():
            raise ERPError("Reason is required for a stock adjustment.")
        if float(qty_change) == 0:
            raise ERPError("Adjustment quantity cannot be zero.")
        with self.tx():
            number = self.next_number("ADJ")
            cur = self.conn.execute(
                """INSERT INTO stock_adjustments(number,adjustment_type,item_id,heat_batch,location_id,
                   stock_type,qty_change,rate,reason,status,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,'Pending Approval',?,?)""",
                (number, adjustment_type, item_id, heat, location_id, stock_type,
                 float(qty_change), float(rate), reason, user["username"], _now()))
            self._request_approval(user, "Stock Adjustment", "Stock Adjustment",
                                   int(cur.lastrowid), number,
                                   amount=abs(float(qty_change)) * float(rate or 0))
            self.audit(user, "Request stock adjustment", adjustment_type, number, reason)
            return number

    def audit_log(self, action=None, username=None, document_type=None, limit=1000) -> list[dict]:
        sql = "SELECT * FROM audit_log WHERE 1=1"
        params: list[Any] = []
        if action:
            sql += " AND action LIKE ?"; params.append(f"%{action}%")
        if username:
            sql += " AND username=?"; params.append(username)
        if document_type:
            sql += " AND document_type LIKE ?"; params.append(f"%{document_type}%")
        return self.rows(sql + " ORDER BY id DESC LIMIT ?", (*params, limit))

    # ---------- Phase 2: FI purchase bills & payments ----------
    @staticmethod
    def _finance_status(base_status, total, settled, due_date, as_of=None) -> str:
        if base_status in ("Draft", "Cancelled", "Pending Approval"):
            return base_status
        balance = round(float(total) - float(settled), 2)
        if balance <= 0.005:
            return "Paid" if settled else "Posted"
        if due_date and due_date < (as_of or _today()):
            return "Overdue"
        return "Partially Paid" if settled > 0 else "Posted"

    def _bill_row(self, bill_id) -> dict:
        row = self.one(
            """SELECT pb.*,s.name supplier,s.code supplier_code,po.number po_number,
                      g.number grn_number,
                      COALESCE((SELECT SUM(amount) FROM supplier_payments
                                WHERE bill_id=pb.id AND status='Posted'),0) paid_amount
               FROM purchase_bills pb JOIN suppliers s ON s.id=pb.supplier_id
               LEFT JOIN purchase_orders po ON po.id=pb.po_id
               LEFT JOIN grns g ON g.id=pb.grn_id WHERE pb.id=?""", (bill_id,))
        if not row:
            raise ERPError("Purchase bill not found.")
        row["paid_amount"] = round(float(row["paid_amount"]), 2)
        row["balance"] = round(float(row["total_amount"]) - row["paid_amount"], 2)
        row["display_status"] = self._finance_status(row["status"], row["total_amount"],
                                                     row["paid_amount"], row["due_date"])
        return row

    def purchase_bills(self) -> list[dict]:
        ids = [r["id"] for r in self.rows("SELECT id FROM purchase_bills ORDER BY id DESC")]
        return [self._bill_row(i) for i in ids]

    def create_purchase_bill(self, user, supplier_id, supplier_bill_number, bill_date,
                             due_date, taxable_amount, tax_percent=18, po_id=None,
                             grn_id=None, remarks="", post=True) -> str:
        self.require(user, "finance")
        if not supplier_bill_number.strip():
            raise ERPError("Supplier bill number is required.")
        if float(taxable_amount) < 0 or float(tax_percent) < 0:
            raise ERPError("Bill amount and tax % cannot be negative.")
        with self.tx():
            dup = self.one(
                """SELECT number FROM purchase_bills WHERE supplier_id=?
                   AND supplier_bill_number=? AND status!='Cancelled'""",
                (supplier_id, supplier_bill_number.strip()))
            if dup:
                raise ERPError(f"Supplier bill {supplier_bill_number} is already entered as {dup['number']}. Duplicate bill is not allowed.")
            if po_id:
                po = self.one("SELECT * FROM purchase_orders WHERE id=?", (po_id,))
                if not po or po["supplier_id"] != supplier_id:
                    raise ERPError("Selected PO does not belong to this supplier.")
            if grn_id:
                grn = self.one("SELECT * FROM grns WHERE id=?", (grn_id,))
                if not grn or grn["supplier_id"] != supplier_id:
                    raise ERPError("Selected GRN does not belong to this supplier.")
                if po_id and grn["po_id"] != po_id:
                    raise ERPError("Selected GRN does not belong to the selected PO.")
            tax = round(float(taxable_amount) * float(tax_percent) / 100.0, 2)
            total = round(float(taxable_amount) + tax, 2)
            number = self.next_number("PB", bill_date)
            self.conn.execute(
                """INSERT INTO purchase_bills(number,supplier_id,po_id,grn_id,supplier_bill_number,
                   bill_date,due_date,taxable_amount,tax_percent,tax_amount,total_amount,status,
                   remarks,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (number, supplier_id, po_id, grn_id, supplier_bill_number.strip(), bill_date,
                 due_date, float(taxable_amount), float(tax_percent), tax, total,
                 "Posted" if post else "Draft", remarks, user["username"], _now()))
            self.audit(user, "Post purchase bill" if post else "Create purchase bill",
                       "Purchase Bill", number, supplier_bill_number.strip())
            return number

    def post_purchase_bill(self, user, bill_id) -> None:
        self.require(user, "finance")
        with self.tx():
            bill = self._bill_row(bill_id)
            if bill["status"] != "Draft":
                raise ERPError("Only a Draft purchase bill can be posted.")
            self.conn.execute("UPDATE purchase_bills SET status='Posted' WHERE id=?", (bill_id,))
            self.audit(user, "Post purchase bill", "Purchase Bill", bill["number"])

    def cancel_purchase_bill(self, user, bill_id) -> None:
        self.require(user, "finance")
        with self.tx():
            bill = self._bill_row(bill_id)
            if bill["status"] == "Cancelled":
                raise ERPError("Purchase bill is already cancelled.")
            if bill["paid_amount"] > 0:
                raise ERPError("Bill has a posted payment. Reverse the payment first, then cancel the bill.")
            self.conn.execute("UPDATE purchase_bills SET status='Cancelled' WHERE id=?", (bill_id,))
            self.audit(user, "Cancel purchase bill", "Purchase Bill", bill["number"])

    def create_supplier_payment(self, user, bill_id, amount, payment_date=None,
                                mode="Bank Transfer", reference="") -> str:
        self.require(user, "finance")
        if float(amount) <= 0:
            raise ERPError("Payment amount must be more than zero.")
        with self.tx():
            bill = self._bill_row(bill_id)
            if bill["status"] in ("Draft", "Cancelled"):
                raise ERPError(f"Payment cannot be made against a {bill['status']} bill.")
            if float(amount) > float(bill["balance"]) + 0.005:
                raise ERPError(f"Payment ₹{float(amount):,.2f} is more than bill balance ₹{bill['balance']:,.2f}. Overpayment is not allowed.")
            needs_approval = float(amount) > self.approval_threshold()
            number = self.next_number("PAY", payment_date)
            cur = self.conn.execute(
                """INSERT INTO supplier_payments(number,bill_id,payment_date,amount,mode,reference,
                   status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, bill_id, payment_date or _today(), float(amount), mode, reference,
                 "Pending Approval" if needs_approval else "Posted", user["username"], _now()))
            if needs_approval:
                self._request_approval(user, "Supplier Payment", "Supplier Payment",
                                       int(cur.lastrowid), number, amount=float(amount))
            self.audit(user, "Request supplier payment" if needs_approval else "Post supplier payment",
                       "Supplier Payment", number, bill["number"])
            return number

    def reverse_supplier_payment(self, user, payment_id) -> None:
        self.require(user, "finance")
        with self.tx():
            pay = self.one("SELECT * FROM supplier_payments WHERE id=?", (payment_id,))
            if not pay or pay["status"] not in ("Posted", "Pending Approval"):
                raise ERPError("Only a Posted or Pending Approval payment can be reversed/cancelled.")
            new = "Reversed" if pay["status"] == "Posted" else "Cancelled"
            self.conn.execute("UPDATE supplier_payments SET status=? WHERE id=?", (new, payment_id))
            self.conn.execute(
                """UPDATE approval_requests SET status='Cancelled',decided_at=?
                   WHERE document_type='Supplier Payment' AND document_id=? AND status='Pending Approval'""",
                (_now(), payment_id))
            self.audit(user, f"{new} supplier payment", "Supplier Payment", pay["number"])

    def supplier_payments(self) -> list[dict]:
        return self.rows(
            """SELECT sp.*,pb.number bill_number,pb.supplier_bill_number,s.name supplier
               FROM supplier_payments sp JOIN purchase_bills pb ON pb.id=sp.bill_id
               JOIN suppliers s ON s.id=pb.supplier_id ORDER BY sp.id DESC""")

    # ---------- Phase 2: FI sales invoices & receipts ----------
    def _invoice_row(self, invoice_id) -> dict:
        row = self.one(
            """SELECT si.*,c.name customer,c.code customer_code,so.number so_number,
                      d.number dispatch_number,
                      COALESCE((SELECT SUM(amount) FROM customer_receipts
                                WHERE invoice_id=si.id AND status='Posted'),0) received_amount
               FROM sales_invoices si JOIN customers c ON c.id=si.customer_id
               LEFT JOIN sales_orders so ON so.id=si.so_id
               LEFT JOIN dispatches d ON d.id=si.dispatch_id WHERE si.id=?""", (invoice_id,))
        if not row:
            raise ERPError("Sales invoice not found.")
        row["received_amount"] = round(float(row["received_amount"]), 2)
        row["balance"] = round(float(row["total_amount"]) - row["received_amount"], 2)
        status = self._finance_status(row["status"], row["total_amount"],
                                      row["received_amount"], row["due_date"])
        row["display_status"] = "Received" if status == "Paid" else (
            "Partially Received" if status == "Partially Paid" else status)
        return row

    def sales_invoices(self) -> list[dict]:
        ids = [r["id"] for r in self.rows("SELECT id FROM sales_invoices ORDER BY id DESC")]
        return [self._invoice_row(i) for i in ids]

    def create_sales_invoice(self, user, customer_id, invoice_date, due_date,
                             taxable_amount, tax_percent=18, so_id=None,
                             dispatch_id=None, remarks="", post=True) -> str:
        self.require(user, "finance")
        if float(taxable_amount) < 0 or float(tax_percent) < 0:
            raise ERPError("Invoice amount and tax % cannot be negative.")
        with self.tx():
            if so_id:
                so = self.one("SELECT * FROM sales_orders WHERE id=?", (so_id,))
                if not so or so["customer_id"] != customer_id:
                    raise ERPError("Selected Sales Order does not belong to this customer.")
            if dispatch_id:
                disp = self.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
                if not disp or disp["customer_id"] != customer_id:
                    raise ERPError("Selected dispatch does not belong to this customer.")
                if so_id and disp["so_id"] != so_id:
                    raise ERPError("Selected dispatch does not belong to the selected Sales Order.")
            tax = round(float(taxable_amount) * float(tax_percent) / 100.0, 2)
            total = round(float(taxable_amount) + tax, 2)
            number = self.next_number("INV", invoice_date)
            self.conn.execute(
                """INSERT INTO sales_invoices(number,customer_id,so_id,dispatch_id,invoice_date,
                   due_date,taxable_amount,tax_percent,tax_amount,total_amount,status,remarks,
                   created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (number, customer_id, so_id, dispatch_id, invoice_date, due_date,
                 float(taxable_amount), float(tax_percent), tax, total,
                 "Posted" if post else "Draft", remarks, user["username"], _now()))
            self.audit(user, "Post sales invoice" if post else "Create sales invoice",
                       "Sales Invoice", number)
            return number

    def post_sales_invoice(self, user, invoice_id) -> None:
        self.require(user, "finance")
        with self.tx():
            inv = self._invoice_row(invoice_id)
            if inv["status"] != "Draft":
                raise ERPError("Only a Draft sales invoice can be posted.")
            self.conn.execute("UPDATE sales_invoices SET status='Posted' WHERE id=?", (invoice_id,))
            self.audit(user, "Post sales invoice", "Sales Invoice", inv["number"])

    def cancel_sales_invoice(self, user, invoice_id) -> None:
        self.require(user, "finance")
        with self.tx():
            inv = self._invoice_row(invoice_id)
            if inv["status"] == "Cancelled":
                raise ERPError("Sales invoice is already cancelled.")
            if inv["received_amount"] > 0:
                raise ERPError("Invoice has a posted receipt. Reverse the receipt first, then cancel the invoice.")
            self.conn.execute("UPDATE sales_invoices SET status='Cancelled' WHERE id=?", (invoice_id,))
            self.audit(user, "Cancel sales invoice", "Sales Invoice", inv["number"])

    def create_customer_receipt(self, user, invoice_id, amount, receipt_date=None,
                                mode="Bank Transfer", reference="") -> str:
        self.require(user, "finance")
        if float(amount) <= 0:
            raise ERPError("Receipt amount must be more than zero.")
        with self.tx():
            inv = self._invoice_row(invoice_id)
            if inv["status"] in ("Draft", "Cancelled"):
                raise ERPError(f"Receipt cannot be entered against a {inv['status']} invoice.")
            if float(amount) > float(inv["balance"]) + 0.005:
                raise ERPError(f"Receipt ₹{float(amount):,.2f} is more than invoice balance ₹{inv['balance']:,.2f}. Overpayment is not allowed.")
            needs_approval = float(amount) > self.approval_threshold()
            number = self.next_number("REC", receipt_date)
            cur = self.conn.execute(
                """INSERT INTO customer_receipts(number,invoice_id,receipt_date,amount,mode,reference,
                   status,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, invoice_id, receipt_date or _today(), float(amount), mode, reference,
                 "Pending Approval" if needs_approval else "Posted", user["username"], _now()))
            if needs_approval:
                self._request_approval(user, "Customer Receipt", "Customer Receipt",
                                       int(cur.lastrowid), number, amount=float(amount))
            self.audit(user, "Request customer receipt" if needs_approval else "Post customer receipt",
                       "Customer Receipt", number, inv["number"])
            return number

    def reverse_customer_receipt(self, user, receipt_id) -> None:
        self.require(user, "finance")
        with self.tx():
            rec = self.one("SELECT * FROM customer_receipts WHERE id=?", (receipt_id,))
            if not rec or rec["status"] not in ("Posted", "Pending Approval"):
                raise ERPError("Only a Posted or Pending Approval receipt can be reversed/cancelled.")
            new = "Reversed" if rec["status"] == "Posted" else "Cancelled"
            self.conn.execute("UPDATE customer_receipts SET status=? WHERE id=?", (new, receipt_id))
            self.conn.execute(
                """UPDATE approval_requests SET status='Cancelled',decided_at=?
                   WHERE document_type='Customer Receipt' AND document_id=? AND status='Pending Approval'""",
                (_now(), receipt_id))
            self.audit(user, f"{new} customer receipt", "Customer Receipt", rec["number"])

    def customer_receipts(self) -> list[dict]:
        return self.rows(
            """SELECT cr.*,si.number invoice_number,c.name customer
               FROM customer_receipts cr JOIN sales_invoices si ON si.id=cr.invoice_id
               JOIN customers c ON c.id=si.customer_id ORDER BY cr.id DESC""")

    # ---------- Phase 2: ageing & finance dashboard ----------
    @staticmethod
    def _age_bucket(due_date: str, as_of: str) -> str:
        days = (date.fromisoformat(as_of) - date.fromisoformat(due_date)).days
        if days <= 0:
            return "Current"
        if days <= 30:
            return "1-30 days overdue"
        if days <= 60:
            return "31-60 days overdue"
        if days <= 90:
            return "61-90 days overdue"
        return "90+ days overdue"

    def ageing_report(self, kind: str, as_of=None) -> list[dict]:
        as_of = as_of or _today()
        if kind == "payable":
            docs = [b for b in self.purchase_bills()
                    if b["status"] == "Posted" and b["balance"] > 0.005]
            party_key, number_key = "supplier", "number"
        elif kind == "receivable":
            docs = [i for i in self.sales_invoices()
                    if i["status"] == "Posted" and i["balance"] > 0.005]
            party_key, number_key = "customer", "number"
        else:
            raise ERPError("Ageing type must be payable or receivable.")
        rows = []
        for doc in docs:
            rows.append({
                "party": doc[party_key], "document": doc[number_key],
                "document_date": doc.get("bill_date") or doc.get("invoice_date"),
                "due_date": doc["due_date"], "total": doc["total_amount"],
                "settled": doc.get("paid_amount", doc.get("received_amount", 0)),
                "balance": doc["balance"], "status": doc["display_status"],
                "ageing_bucket": self._age_bucket(doc["due_date"], as_of),
                "days_overdue": max(0, (date.fromisoformat(as_of) - date.fromisoformat(doc["due_date"])).days),
            })
        return sorted(rows, key=lambda r: (r["due_date"], r["document"]))

    def ageing_summary(self, kind: str, as_of=None) -> list[dict]:
        buckets = ["Current", "1-30 days overdue", "31-60 days overdue",
                   "61-90 days overdue", "90+ days overdue"]
        rows = self.ageing_report(kind, as_of)
        return [{"ageing_bucket": b,
                 "documents": sum(1 for r in rows if r["ageing_bucket"] == b),
                 "balance": round(sum(r["balance"] for r in rows if r["ageing_bucket"] == b), 2)}
                for b in buckets]

    def finance_dashboard(self, as_of=None) -> dict[str, Any]:
        as_of = as_of or _today()
        payables = self.ageing_report("payable", as_of)
        receivables = self.ageing_report("receivable", as_of)
        month = as_of[:7]
        return {
            "total_payable": round(sum(r["balance"] for r in payables), 2),
            "overdue_payable": round(sum(r["balance"] for r in payables if r["days_overdue"] > 0), 2),
            "total_receivable": round(sum(r["balance"] for r in receivables), 2),
            "overdue_receivable": round(sum(r["balance"] for r in receivables if r["days_overdue"] > 0), 2),
            "payments_this_month": round(self.scalar(
                """SELECT COALESCE(SUM(amount),0) FROM supplier_payments
                   WHERE status='Posted' AND substr(payment_date,1,7)=?""", (month,)), 2),
            "receipts_this_month": round(self.scalar(
                """SELECT COALESCE(SUM(amount),0) FROM customer_receipts
                   WHERE status='Posted' AND substr(receipt_date,1,7)=?""", (month,)), 2),
            "pending_approvals": int(self.scalar(
                "SELECT COUNT(*) FROM approval_requests WHERE status='Pending Approval'")),
            "payable_ageing": self.ageing_summary("payable", as_of),
            "receivable_ageing": self.ageing_summary("receivable", as_of),
        }

    # ---------- Phase 2: CO costing ----------
    def save_order_costing(self, user, production_order_id=None, sales_order_id=None,
                           material_cost=None, jobwork_cost=None, labour_cost=None,
                           overhead_cost=None, scrap_recovery=None, finished_qty=None,
                           sales_value=None, remarks="") -> str:
        self.require(user, "costing")
        if not production_order_id and not sales_order_id:
            raise ERPError("Select a Production Order or Sales Order for costing.")
        values = [material_cost, jobwork_cost, labour_cost, overhead_cost,
                  scrap_recovery, finished_qty, sales_value]
        if any(v is not None and float(v) < 0 for v in values):
            raise ERPError("Costing values cannot be negative.")
        with self.tx():
            existing = self.one(
                """SELECT * FROM order_costing WHERE
                   COALESCE(production_order_id,0)=COALESCE(?,0)
                   AND COALESCE(sales_order_id,0)=COALESCE(?,0)""",
                (production_order_id, sales_order_id))
            if existing:
                self.conn.execute(
                    """UPDATE order_costing SET material_cost=?,jobwork_cost=?,labour_cost=?,
                       overhead_cost=?,scrap_recovery=?,finished_qty=?,sales_value=?,remarks=?,
                       updated_at=? WHERE id=?""",
                    (material_cost, jobwork_cost, labour_cost, overhead_cost, scrap_recovery,
                     finished_qty, sales_value, remarks, _now(), existing["id"]))
                number = existing["number"]
                self.audit(user, "Update order costing", "Order Costing", number)
                return number
            number = self.next_number("COST")
            self.conn.execute(
                """INSERT INTO order_costing(number,production_order_id,sales_order_id,material_cost,
                   jobwork_cost,labour_cost,overhead_cost,scrap_recovery,finished_qty,sales_value,
                   remarks,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (number, production_order_id, sales_order_id, material_cost, jobwork_cost,
                 labour_cost, overhead_cost, scrap_recovery, finished_qty, sales_value,
                 remarks, user["username"], _now(), _now()))
            self.audit(user, "Create order costing", "Order Costing", number)
            return number

    @staticmethod
    def _costing_calc(row: dict) -> dict:
        required = ["material_cost", "jobwork_cost", "labour_cost", "overhead_cost",
                    "scrap_recovery", "finished_qty", "sales_value"]
        missing = [k for k in required if row.get(k) is None]
        if not missing and float(row["finished_qty"]) <= 0:
            missing.append("finished_qty")
        row["missing_fields"] = ", ".join(missing)
        if missing:
            row.update({"costing_status": "Incomplete", "total_cost": None,
                        "cost_per_unit": None, "gross_margin": None, "margin_percent": None})
            return row
        total = round(float(row["material_cost"]) + float(row["jobwork_cost"]) +
                      float(row["labour_cost"]) + float(row["overhead_cost"]) -
                      float(row["scrap_recovery"]), 2)
        margin = round(float(row["sales_value"]) - total, 2)
        row.update({
            "costing_status": "Complete", "total_cost": total,
            "cost_per_unit": round(total / float(row["finished_qty"]), 2),
            "gross_margin": margin,
            "margin_percent": round(margin / float(row["sales_value"]) * 100, 2)
            if float(row["sales_value"]) else None,
        })
        return row

    def order_costing(self) -> list[dict]:
        rows = self.rows(
            """SELECT oc.*,po.number production_order,so.number sales_order,
                      i.code finished_code
               FROM order_costing oc
               LEFT JOIN production_orders po ON po.id=oc.production_order_id
               LEFT JOIN sales_orders so ON so.id=oc.sales_order_id
               LEFT JOIN items i ON i.id=po.finished_item_id ORDER BY oc.id DESC""")
        return [self._costing_calc(r) for r in rows]

    # ---------- Phase 2: HR attendance ----------
    ATTENDANCE_STATUSES = ["Present", "Absent", "Late", "Half Day", "Leave"]

    def record_attendance(self, user, employee_id, attendance_date, status,
                          check_in="", check_out="", hours=None, remarks="") -> int:
        self.require(user, "hr")
        if status not in self.ATTENDANCE_STATUSES:
            raise ERPError(f"Attendance status must be one of: {', '.join(self.ATTENDANCE_STATUSES)}.")
        emp = self.one("SELECT * FROM employees WHERE id=?", (employee_id,))
        if not emp:
            raise ERPError("Employee not found.")
        if hours is None and check_in and check_out:
            try:
                start = datetime.strptime(check_in, "%H:%M")
                end = datetime.strptime(check_out, "%H:%M")
                hours = round((end - start).total_seconds() / 3600, 2)
                if hours < 0:
                    raise ERPError("Check-out time cannot be before check-in time.")
            except ValueError as exc:
                raise ERPError("Enter check-in/out time as HH:MM, for example 09:00.") from exc
        try:
            with self.tx():
                cur = self.conn.execute(
                    """INSERT INTO attendance(employee_id,attendance_date,status,check_in,check_out,
                       hours,remarks,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (employee_id, attendance_date, status, check_in or None, check_out or None,
                     hours, remarks, user["username"], _now()))
                self.audit(user, "Record attendance", "Attendance", emp["code"],
                           f"{attendance_date} {status}")
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ERPError(f"Attendance for {emp['code']} on {attendance_date} is already entered. Duplicate entry is not allowed.") from exc

    def attendance_rows(self, month=None) -> list[dict]:
        sql = """SELECT a.*,e.code employee_code,e.name employee_name,e.department,e.designation
                 FROM attendance a JOIN employees e ON e.id=a.employee_id"""
        params: list[Any] = []
        if month:
            sql += " WHERE substr(a.attendance_date,1,7)=?"
            params.append(month)
        return self.rows(sql + " ORDER BY a.attendance_date DESC,e.code", params)

    def attendance_summary(self, month=None) -> list[dict]:
        month = month or _today()[:7]
        rows = self.rows(
            """SELECT e.code employee_code,e.name employee_name,e.department,e.designation,
                      COUNT(a.id) recorded_days,
                      SUM(CASE WHEN a.status='Present' THEN 1 ELSE 0 END) present_days,
                      SUM(CASE WHEN a.status='Late' THEN 1 ELSE 0 END) late_days,
                      SUM(CASE WHEN a.status='Absent' THEN 1 ELSE 0 END) absent_days,
                      SUM(CASE WHEN a.status='Half Day' THEN 1 ELSE 0 END) half_days,
                      SUM(CASE WHEN a.status='Leave' THEN 1 ELSE 0 END) leave_days,
                      COALESCE(SUM(a.hours),0) total_hours
               FROM employees e LEFT JOIN attendance a
                 ON a.employee_id=e.id AND substr(a.attendance_date,1,7)=?
               WHERE e.status='Active'
               GROUP BY e.id ORDER BY e.department,e.code""", (month,))
        for row in rows:
            recorded = int(row["recorded_days"] or 0)
            attended = (int(row["present_days"] or 0) + int(row["late_days"] or 0) +
                        0.5 * int(row["half_days"] or 0))
            row["attendance_percent"] = round(attended / recorded * 100, 1) if recorded else None
            row["month"] = month
        return rows

    def hr_dashboard(self, month=None) -> dict[str, Any]:
        month = month or _today()[:7]
        summary = self.attendance_summary(month)
        recorded = [r for r in summary if r["recorded_days"]]
        return {
            "month": month,
            "active_employees": int(self.scalar(
                "SELECT COUNT(*) FROM employees WHERE status='Active'")),
            "attendance_records": int(self.scalar(
                "SELECT COUNT(*) FROM attendance WHERE substr(attendance_date,1,7)=?", (month,))),
            "present_today": int(self.scalar(
                """SELECT COUNT(*) FROM attendance WHERE attendance_date=?
                   AND status IN ('Present','Late','Half Day')""", (_today(),))),
            "average_attendance_percent": round(
                sum(r["attendance_percent"] for r in recorded) / len(recorded), 1) if recorded else None,
            "summary": summary,
        }

    # ---------- Phase 3: barcode / QR stock labels ----------
    def create_label(self, user, item_id, heat_batch, location_id, stock_type,
                     qty, source_document_type="", source_document_number="",
                     remarks="", code=None) -> str:
        self.require(user, "labels")
        if stock_type not in STOCK_TYPES:
            raise ERPError(f"Unknown stock type: {stock_type}")
        if float(qty) <= 0:
            raise ERPError("Label quantity must be more than zero.")
        item = self.one("SELECT * FROM items WHERE id=?", (item_id,))
        if not item:
            raise ERPError("Item not found for label.")
        if item["heat_required"] and not (heat_batch or "").strip():
            raise ERPError(f"Heat/batch number is required for {item['code']} label.")
        available = self.stock_qty(item_id, stock_type, (heat_batch or "").strip() or None,
                                   location_id)
        if float(qty) > available + 1e-9:
            raise ERPError(
                f"Label quantity {float(qty):g} is more than current {stock_type} stock "
                f"{available:g} for this item/heat/location.")
        with self.tx():
            label_code = (code or "").strip().upper() or self.next_number("LBL")
            if self.one("SELECT id FROM stock_labels WHERE code=?", (label_code,)):
                raise ERPError(f"Label code {label_code} already exists. Duplicate label is not allowed.")
            self.conn.execute(
                """INSERT INTO stock_labels(code,item_id,heat_batch,location_id,stock_type,
                   qty,source_document_type,source_document_number,remarks,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (label_code, item_id, (heat_batch or "").strip() or None, location_id,
                 stock_type, float(qty), source_document_type, source_document_number,
                 remarks, user["username"], _now()))
            self.audit(user, "Create stock label", "Stock Label", label_code,
                       f"{item['code']} {heat_batch or ''} {float(qty):g}")
            return label_code

    def _label_row(self, label_id=None, code=None) -> dict:
        sql = """SELECT l.*,i.code item_code,i.name item_name,i.item_type,
                        COALESCE(g.code,'') grade,COALESCE(i.size,'') size,u.code unit,
                        COALESCE(loc.code,'') location,COALESCE(w.code,'') warehouse
                 FROM stock_labels l JOIN items i ON i.id=l.item_id
                 JOIN units u ON u.id=i.unit_id LEFT JOIN grades g ON g.id=i.grade_id
                 LEFT JOIN locations loc ON loc.id=l.location_id
                 LEFT JOIN warehouses w ON w.id=loc.warehouse_id WHERE """
        row = self.one(sql + ("l.id=?" if label_id else "l.code=?"),
                       (label_id if label_id else code,))
        if not row:
            raise ERPError("Label not found. Please check the scanned/entered code.")
        row["current_stock_qty"] = self.stock_qty(
            row["item_id"], row["stock_type"], row["heat_batch"], row["location_id"])
        return row

    def stock_labels(self, status=None) -> list[dict]:
        sql = "SELECT id FROM stock_labels"
        params: list[Any] = []
        if status:
            sql += " WHERE status=?"
            params.append(status)
        return [self._label_row(label_id=r["id"])
                for r in self.rows(sql + " ORDER BY id DESC", params)]

    @staticmethod
    def label_payload(label: dict) -> str:
        return json.dumps({
            "app": "FactoryFlow ERP", "label": label["code"],
            "item": label["item_code"], "heat_batch": label.get("heat_batch") or "",
            "qty": label["qty"], "unit": label.get("unit", ""),
            "location": label.get("location", ""), "stock_type": label["stock_type"],
        }, separators=(",", ":"))

    @staticmethod
    def _parse_label_code(scanned: str) -> str:
        text = (scanned or "").strip()
        if not text:
            raise ERPError("Enter or scan a label code first.")
        if text.startswith("{"):
            try:
                data = json.loads(text)
                code = str(data.get("label") or data.get("code") or "").strip()
                if code:
                    return code.upper()
            except (ValueError, AttributeError):
                pass
        # USB scanners may send the plain code; also accept a URL containing it.
        match = re.search(r"LBL-\d{4}-\d{4,}", text.upper())
        return match.group(0) if match else text.upper()

    def lookup_label(self, scanned: str) -> dict:
        """Resolve a scanned/typed code to the stock lot + trace history."""
        code = self._parse_label_code(scanned)
        label = self._label_row(code=code)
        history = self.rows(
            """SELECT l.entry_date,l.document_type,l.document_number,i.code item_code,
                      l.heat_batch,loc.code location,l.stock_type,l.qty_in,l.qty_out,
                      l.reference,l.created_by
               FROM stock_ledger l JOIN items i ON i.id=l.item_id
               LEFT JOIN locations loc ON loc.id=l.location_id
               WHERE l.item_id=? AND COALESCE(l.heat_batch,'')=COALESCE(?,'')
               ORDER BY l.id""", (label["item_id"], label["heat_batch"]))
        return {"label": label, "history": history,
                "payload": self.label_payload(label)}

    def reprint_label(self, user, label_id) -> str:
        self.require(user, "labels")
        with self.tx():
            label = self._label_row(label_id=label_id)
            if label["status"] != "Active":
                raise ERPError("Only an Active label can be reprinted.")
            self.conn.execute(
                "UPDATE stock_labels SET reprint_count=reprint_count+1 WHERE id=?", (label_id,))
            self.audit(user, "Reprint stock label", "Stock Label", label["code"])
            return label["code"]

    def cancel_label(self, user, label_id, reason="") -> str:
        self.require(user, "labels")
        with self.tx():
            label = self._label_row(label_id=label_id)
            if label["status"] == "Cancelled":
                raise ERPError("Label is already cancelled.")
            self.conn.execute(
                """UPDATE stock_labels SET status='Cancelled',cancelled_by=?,cancelled_at=?,
                   remarks=? WHERE id=?""",
                (user["username"], _now(), reason or label.get("remarks") or "", label_id))
            self.audit(user, "Cancel stock label", "Stock Label", label["code"], reason)
            return label["code"]

    def label_qr_png(self, label_id) -> bytes:
        """QR PNG bytes for a label (qrcode[pil] dependency)."""
        label = self._label_row(label_id=label_id)
        try:
            import qrcode
        except ImportError as exc:  # pragma: no cover
            raise ERPError("QR generation needs the qrcode package. "
                           "Install requirements.txt first.") from exc
        image = qrcode.make(self.label_payload(label))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    @staticmethod
    def decode_qr_image(data: bytes) -> str:
        """Decode a QR/barcode from an uploaded/camera image, if supported."""
        try:
            import zxingcpp
            from PIL import Image
        except ImportError as exc:
            raise ERPError(
                "Image QR decoding needs zxing-cpp and Pillow. Install "
                "requirements.txt, or type the label code / use a USB scanner.") from exc
        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
            results = zxingcpp.read_barcodes(image)
        except Exception as exc:
            raise ERPError("Could not read that image. Please upload a clear QR photo "
                           "or type the label code.") from exc
        for result in results or []:
            text = getattr(result, "text", "") or ""
            if text.strip():
                return text.strip()
        raise ERPError("No QR/barcode was found in the image. Please try a clearer "
                       "photo or type the label code.")

    def printable_label_html(self, label_id) -> tuple[str, str]:
        label = self._label_row(label_id=label_id)
        company = self.company()
        try:
            qr = base64.b64encode(self.label_qr_png(label_id)).decode()
            qr_html = f"<img src='data:image/png;base64,{qr}' width='220' height='220'>"
        except ERPError:
            qr_html = "<p><b>QR package not installed; use the code below.</b></p>"
        def esc(v):
            return (str("" if v is None else v).replace("&", "&amp;")
                    .replace("<", "&lt;").replace(">", "&gt;"))
        html = f"""<!doctype html><html><head><meta charset='utf-8'>
<title>Stock Label {esc(label['code'])}</title>
<style>body{{font-family:Arial,sans-serif;margin:30px}}.label{{border:2px solid #17202a;
width:420px;padding:18px;text-align:center}}.code{{font-size:26px;font-weight:bold;
letter-spacing:2px}}table{{width:100%;border-collapse:collapse;margin-top:10px}}
th,td{{border:1px solid #bbb;padding:6px;text-align:left}}.demo{{color:#9c1c1c;font-weight:bold}}
@media print{{button{{display:none}}}}</style></head><body>
<div class='label'><p class='demo'>{esc(company.get('demo_label'))}</p>
<h2>{esc(company.get('name'))}</h2>{qr_html}
<p class='code'>{esc(label['code'])}</p>
<table>
<tr><th>Item</th><td>{esc(label['item_code'])} — {esc(label['item_name'])}</td></tr>
<tr><th>Grade / Size</th><td>{esc(label['grade'])} / {esc(label['size'])}</td></tr>
<tr><th>Heat / Batch</th><td>{esc(label['heat_batch'])}</td></tr>
<tr><th>Quantity</th><td>{label['qty']:g} {esc(label['unit'])}</td></tr>
<tr><th>Location</th><td>{esc(label['warehouse'])} / {esc(label['location'])}</td></tr>
<tr><th>Stock type</th><td>{esc(label['stock_type'])} ({esc(label['status'])})</td></tr>
<tr><th>Source document</th><td>{esc(label['source_document_type'])} {esc(label['source_document_number'])}</td></tr>
</table></div><button onclick='window.print()'>Print label</button></body></html>"""
        return f"stock-label-{label['code'].lower()}.html", html

    # ---------- Phase 3: Excel / CSV import centre ----------
    IMPORT_TEMPLATES: dict[str, list[dict[str, Any]]] = {
        "Suppliers": [{"code": "SUP-DEMO-101", "name": "Demo Import Supplier",
                       "supplier_type": "Material", "contact": "demo@example.com",
                       "city": "Vadodara (Demo)", "payment_terms": "30 days"}],
        "Customers": [{"code": "CUS-DEMO-101", "name": "Demo Import Customer",
                       "contact": "buyer@example.com", "city": "Pune (Demo)",
                       "payment_terms": "30 days", "credit_days": 30}],
        "Items": [{"code": "RAW-DEMO-101", "name": "Demo Import Raw Bar",
                   "item_type": "Raw Material", "unit_code": "KG",
                   "grade_code": "SS-304", "size": "25 mm", "reorder_level": 100,
                   "standard_rate": 150, "heat_required": "Yes"}],
        "Employees": [{"code": "EMP-DEMO-101", "name": "Demo Import Employee",
                       "department": "Production", "designation": "Operator",
                       "joining_date": "2026-01-05", "status": "Active"}],
        "Attendance": [{"employee_code": "EMP-001", "attendance_date": "2026-12-20",
                        "status": "Present", "check_in": "09:00",
                        "check_out": "17:30", "remarks": "Demo import row"}],
        "Opening Stock": [{"item_code": "PACK-BOX", "heat_batch": "",
                           "location_code": "RAW-01", "stock_type": "Available",
                           "qty": 25, "rate": 45,
                           "reason": "Fictional opening stock import"}],
    }

    def import_template(self, import_type: str) -> list[dict]:
        if import_type not in self.IMPORT_TEMPLATES:
            raise ERPError(f"Unknown import type: {import_type}")
        return [dict(row) for row in self.IMPORT_TEMPLATES[import_type]]

    @staticmethod
    def _clean_row(row: dict) -> dict[str, str]:
        cleaned = {}
        for key, value in (row or {}).items():
            name = re.sub(r"[^a-z0-9]+", "_", str(key).strip().lower()).strip("_")
            if value is None:
                cleaned[name] = ""
            elif isinstance(value, float) and value.is_integer():
                cleaned[name] = str(int(value))
            else:
                cleaned[name] = str(value).strip()
        return cleaned

    @staticmethod
    def _import_number(value: str, field: str) -> float:
        try:
            return float(str(value).replace(",", ""))
        except (TypeError, ValueError):
            raise ERPError(f"{field} must be a number, got '{value}'.")

    def _check_import_permission(self, user, import_type: str) -> None:
        if not user:
            raise ERPError("Please log in first.")
        if import_type == "Opening Stock":
            if user.get("role") != "Admin":
                raise ERPError("Only Admin can import opening stock.")
            return
        if import_type in ("Employees", "Attendance"):
            if not (self.can(user, "hr") or self.can(user, "masters")):
                raise ERPError("Only HR or Admin can import employees/attendance.")
            return
        self.require(user, "import")

    def _validate_import_row(self, import_type: str, row: dict,
                             seen: set) -> tuple[str, str]:
        """Return (action, message): action = insert/update/skip/error."""
        def need(field):
            if not row.get(field):
                raise ERPError(f"{field} is required.")
            return row[field]
        try:
            if import_type in ("Suppliers", "Customers", "Items", "Employees"):
                code = need("code").upper()
                need("name")
                table = {"Suppliers": "suppliers", "Customers": "customers",
                         "Items": "items", "Employees": "employees"}[import_type]
                if code in seen:
                    return "error", f"Duplicate code {code} inside the file."
                seen.add(code)
                if import_type == "Items":
                    unit = need("unit_code").upper()
                    if not self.one("SELECT id FROM units WHERE code=?", (unit,)):
                        raise ERPError(f"Unit {unit} not found. Add the unit master first.")
                    grade = row.get("grade_code", "").strip()
                    if grade and not self.one("SELECT id FROM grades WHERE code=?", (grade,)):
                        raise ERPError(f"Grade {grade} not found. Add the grade master first.")
                    for field in ("reorder_level", "standard_rate"):
                        if row.get(field):
                            self._import_number(row[field], field)
                if import_type == "Customers" and row.get("credit_days"):
                    self._import_number(row["credit_days"], "credit_days")
                exists = self.one(f"SELECT id FROM {table} WHERE code=?", (code,))
                return ("update" if exists else "insert",
                        f"{code} already exists." if exists else "Ready to import.")
            if import_type == "Attendance":
                emp_code = need("employee_code").upper()
                att_date = need("attendance_date")[:10]
                status = need("status")
                if status not in self.ATTENDANCE_STATUSES:
                    raise ERPError("status must be Present/Absent/Late/Half Day/Leave.")
                try:
                    datetime.strptime(att_date, "%Y-%m-%d")
                except ValueError:
                    raise ERPError("attendance_date must be YYYY-MM-DD.")
                emp = self.one("SELECT id FROM employees WHERE code=?", (emp_code,))
                if not emp:
                    raise ERPError(f"Employee {emp_code} not found.")
                key = f"{emp_code}|{att_date}"
                if key in seen:
                    return "error", f"Duplicate attendance for {emp_code} on {att_date} in file."
                seen.add(key)
                exists = self.one(
                    "SELECT id FROM attendance WHERE employee_id=? AND attendance_date=?",
                    (emp["id"], att_date))
                return ("update" if exists else "insert",
                        "Attendance already exists." if exists else "Ready to import.")
            if import_type == "Opening Stock":
                item_code = need("item_code").upper()
                location_code = need("location_code").upper()
                stock_type = row.get("stock_type") or "Available"
                if stock_type not in STOCK_TYPES:
                    raise ERPError(f"stock_type must be one of: {', '.join(STOCK_TYPES)}.")
                qty = self._import_number(need("qty"), "qty")
                if qty <= 0:
                    raise ERPError("qty must be more than zero for opening stock.")
                if row.get("rate"):
                    self._import_number(row["rate"], "rate")
                item = self.one("SELECT * FROM items WHERE code=?", (item_code,))
                if not item:
                    raise ERPError(f"Item {item_code} not found.")
                if item["heat_required"] and not row.get("heat_batch"):
                    raise ERPError(f"heat_batch is required for {item_code}.")
                if not self.one("SELECT id FROM locations WHERE code=?", (location_code,)):
                    raise ERPError(f"Location {location_code} not found.")
                key = "|".join([item_code, row.get("heat_batch", ""), location_code,
                                stock_type, str(qty)])
                if key in seen:
                    return "error", "Duplicate opening-stock row inside the file."
                seen.add(key)
                return "insert", "Ready to post through stock ledger."
            raise ERPError(f"Unknown import type: {import_type}")
        except ERPError as exc:
            return "error", str(exc)

    def validate_import(self, user, import_type: str, rows: list[dict],
                        duplicate_mode: str = "skip") -> list[dict]:
        """Preview only: validate every row, post nothing."""
        self._check_import_permission(user, import_type)
        if duplicate_mode not in ("skip", "update"):
            raise ERPError("Duplicate handling must be 'skip' or 'update'.")
        seen: set = set()
        preview = []
        for index, raw in enumerate(rows or [], start=2):  # row 1 = header
            row = self._clean_row(raw)
            if not any(row.values()):
                continue
            action, message = self._validate_import_row(import_type, row, seen)
            if action == "update" and duplicate_mode == "skip":
                action, message = "skip", message + " It will be skipped."
            preview.append({"row_number": index, "action": action,
                            "message": message, **row})
        return preview

    def _apply_import_row(self, user, import_type: str, row: dict,
                          action: str, import_number: str) -> str:
        code = row.get("code", "").upper()
        if import_type == "Suppliers":
            values = (row["name"], row.get("supplier_type") or "Material",
                      row.get("contact", ""), row.get("city", ""),
                      row.get("payment_terms", ""))
            if action == "update":
                self.conn.execute(
                    """UPDATE suppliers SET name=?,supplier_type=?,contact=?,city=?,
                       payment_terms=? WHERE code=?""", (*values, code))
            else:
                self.conn.execute(
                    """INSERT INTO suppliers(code,name,supplier_type,contact,city,payment_terms)
                       VALUES(?,?,?,?,?,?)""", (code, *values))
            return code
        if import_type == "Customers":
            values = (row["name"], row.get("contact", ""), row.get("city", ""),
                      row.get("payment_terms", ""),
                      int(float(row["credit_days"])) if row.get("credit_days") else 30)
            if action == "update":
                self.conn.execute(
                    """UPDATE customers SET name=?,contact=?,city=?,payment_terms=?,
                       credit_days=? WHERE code=?""", (*values, code))
            else:
                self.conn.execute(
                    """INSERT INTO customers(code,name,contact,city,payment_terms,credit_days)
                       VALUES(?,?,?,?,?,?)""", (code, *values))
            return code
        if import_type == "Items":
            unit = self.one("SELECT id FROM units WHERE code=?",
                            (row["unit_code"].upper(),))["id"]
            grade_row = (self.one("SELECT id FROM grades WHERE code=?",
                                  (row["grade_code"],)) if row.get("grade_code") else None)
            heat = 0 if row.get("heat_required", "yes").lower() in ("no", "0", "false") else 1
            values = (row["name"], row.get("item_type") or "Raw Material", unit,
                      grade_row["id"] if grade_row else None, row.get("size", ""),
                      float(row["reorder_level"]) if row.get("reorder_level") else 0,
                      float(row["standard_rate"]) if row.get("standard_rate") else 0, heat)
            if action == "update":
                self.conn.execute(
                    """UPDATE items SET name=?,item_type=?,unit_id=?,grade_id=?,size=?,
                       reorder_level=?,standard_rate=?,heat_required=? WHERE code=?""",
                    (*values, code))
            else:
                self.conn.execute(
                    """INSERT INTO items(code,name,item_type,unit_id,grade_id,size,
                       reorder_level,standard_rate,heat_required) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (code, *values))
            return code
        if import_type == "Employees":
            values = (row["name"], row.get("department", ""), row.get("designation", ""),
                      row.get("joining_date") or None, row.get("status") or "Active")
            if action == "update":
                self.conn.execute(
                    """UPDATE employees SET name=?,department=?,designation=?,
                       joining_date=?,status=? WHERE code=?""", (*values, code))
            else:
                self.conn.execute(
                    """INSERT INTO employees(code,name,department,designation,joining_date,status)
                       VALUES(?,?,?,?,?,?)""", (code, *values))
            return code
        if import_type == "Attendance":
            emp = self.one("SELECT id FROM employees WHERE code=?",
                           (row["employee_code"].upper(),))
            att_date = row["attendance_date"][:10]
            hours = None
            if row.get("check_in") and row.get("check_out"):
                start = datetime.strptime(row["check_in"][:5], "%H:%M")
                end = datetime.strptime(row["check_out"][:5], "%H:%M")
                hours = round((end - start).total_seconds() / 3600, 2)
            if action == "update":
                self.conn.execute(
                    """UPDATE attendance SET status=?,check_in=?,check_out=?,hours=?,
                       remarks=? WHERE employee_id=? AND attendance_date=?""",
                    (row["status"], row.get("check_in") or None,
                     row.get("check_out") or None, hours, row.get("remarks", ""),
                     emp["id"], att_date))
            else:
                self.conn.execute(
                    """INSERT INTO attendance(employee_id,attendance_date,status,check_in,
                       check_out,hours,remarks,created_by,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (emp["id"], att_date, row["status"], row.get("check_in") or None,
                     row.get("check_out") or None, hours, row.get("remarks", ""),
                     user["username"], _now()))
            return f"{row['employee_code'].upper()} {att_date}"
        if import_type == "Opening Stock":
            item = self.one("SELECT id FROM items WHERE code=?",
                            (row["item_code"].upper(),))
            location = self.one("SELECT id FROM locations WHERE code=?",
                                (row["location_code"].upper(),))
            # Ledger-backed: never edit a balance directly.
            return self.post_adjustment(
                user, item["id"], row.get("heat_batch", ""), location["id"],
                row.get("stock_type") or "Available", float(row["qty"]),
                (row.get("reason") or "Opening stock import") + f" [{import_number}]",
                rate=float(row["rate"]) if row.get("rate") else 0,
                adjustment_type="Opening Stock")
        raise ERPError(f"Unknown import type: {import_type}")

    def import_rows(self, user, import_type: str, rows: list[dict],
                    file_name: str = "", duplicate_mode: str = "skip") -> dict:
        """Import good rows; bad rows are reported, never block good rows."""
        preview = self.validate_import(user, import_type, rows, duplicate_mode)
        with self.tx():
            number = self.next_number("IMP")
        results, success, skipped, errors = [], 0, 0, 0
        for entry in preview:
            row = {k: v for k, v in entry.items()
                   if k not in ("row_number", "action", "message")}
            if entry["action"] == "skip":
                skipped += 1
                results.append({**entry, "result": "Skipped"})
                continue
            if entry["action"] == "error":
                errors += 1
                results.append({**entry, "result": "Error"})
                continue
            try:
                if import_type == "Opening Stock":
                    reference = self._apply_import_row(
                        user, import_type, row, entry["action"], number)
                else:
                    with self.tx():
                        reference = self._apply_import_row(
                            user, import_type, row, entry["action"], number)
                        self.audit(user, f"Import {import_type}", "Import", number,
                                   f"Row {entry['row_number']}: {reference} ({entry['action']})")
                success += 1
                results.append({**entry, "result": f"Imported ({reference})"})
            except (ERPError, sqlite3.IntegrityError, ValueError) as exc:
                errors += 1
                results.append({**entry, "action": "error", "message": str(exc),
                                "result": "Error"})
        with self.tx():
            self.conn.execute(
                """INSERT INTO import_history(number,import_type,file_name,duplicate_mode,
                   total_rows,success_rows,skipped_rows,error_rows,details,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (number, import_type, file_name, duplicate_mode, len(preview),
                 success, skipped, errors,
                 json.dumps(results, default=str)[:8000], user["username"], _now()))
            self.audit(user, f"Import {import_type}", "Import", number,
                       f"{file_name}: {success} imported, {skipped} skipped, {errors} errors")
        return {"number": number, "import_type": import_type, "total": len(preview),
                "success": success, "skipped": skipped, "errors": errors,
                "results": results}

    def import_history(self, limit: int = 100) -> list[dict]:
        return self.rows(
            """SELECT number,import_type,file_name,duplicate_mode,total_rows,
                      success_rows,skipped_rows,error_rows,created_by,created_at
               FROM import_history ORDER BY id DESC LIMIT ?""", (limit,))

    # ---------- Phase 3: local document extraction + human review ----------
    def create_extraction(self, user, text: str, source_name: str = "") -> dict:
        """Parse text into a Review draft.  Posts NOTHING to the ERP."""
        self.require(user, "extraction")
        if not (text or "").strip():
            raise ERPError("Paste document text or upload a text-based file first.")
        from .extraction import extract_fields
        parsed = extract_fields(text, source_name)
        fields = parsed["fields"]
        with self.tx():
            number = self.next_number("EXT")
            cur = self.conn.execute(
                """INSERT INTO document_extractions(number,document_type,source_name,status,
                   extracted_json,confidence,warnings,created_by,created_at)
                   VALUES(?,?,?,'Review',?,?,?,?,?)""",
                (number, fields["document_type"], source_name,
                 json.dumps(fields), parsed["confidence"],
                 "\n".join(parsed["warnings"]), user["username"], _now()))
            self.audit(user, "Extract document (review draft)", "Document Extraction",
                       number, source_name)
            extraction_id = int(cur.lastrowid)
        return self.document_extraction(extraction_id)

    def document_extraction(self, extraction_id) -> dict:
        row = self.one("SELECT * FROM document_extractions WHERE id=?", (extraction_id,))
        if not row:
            raise ERPError("Extraction record not found.")
        row["fields"] = json.loads(row["extracted_json"] or "{}")
        row["reviewed_fields"] = json.loads(row["reviewed_json"] or "{}")
        row["warning_list"] = [w for w in (row["warnings"] or "").split("\n") if w]
        return row

    def document_extractions(self, status=None) -> list[dict]:
        sql = "SELECT id FROM document_extractions"
        params: list[Any] = []
        if status:
            sql += " WHERE status=?"
            params.append(status)
        return [self.document_extraction(r["id"])
                for r in self.rows(sql + " ORDER BY id DESC", params)]

    def _match_party(self, table: str, text_value) -> Optional[dict]:
        if not text_value:
            return None
        value = str(text_value).strip().lower()
        for row in self.rows(f"SELECT * FROM {table}"):
            if value in (row["code"].lower(), row["name"].lower()):
                return row
        for row in self.rows(f"SELECT * FROM {table}"):
            if value in row["name"].lower() or row["name"].lower() in value:
                return row
        return None

    def confirm_extraction(self, user, extraction_id, reviewed: dict,
                           supplier_id=None) -> dict:
        """Human-confirmed creation of a DRAFT bill / MTC record only."""
        self.require(user, "extraction")
        record = self.document_extraction(extraction_id)
        if record["status"] != "Review":
            raise ERPError(f"This extraction is already {record['status']}.")
        fields = {**record["fields"], **(reviewed or {})}
        doc_type = str(fields.get("document_type") or "Unknown")
        supplier = None
        if supplier_id:
            supplier = self.one("SELECT * FROM suppliers WHERE id=?", (supplier_id,))
            if not supplier:
                raise ERPError("Selected supplier not found.")
        else:
            supplier = self._match_party("suppliers", fields.get("supplier"))

        if doc_type == "Invoice":
            # Creating a bill needs the finance permission in core, not only UI.
            self.require(user, "finance")
            if not supplier:
                raise ERPError("Supplier was not matched. Select the supplier in "
                               "review, or add the supplier master first.")
            if not str(fields.get("document_number") or "").strip():
                raise ERPError("Invoice/bill number is required before confirming.")
            if fields.get("taxable_amount") in (None, ""):
                raise ERPError("Taxable amount is required before confirming.")
            bill_date = fields.get("document_date") or _today()
            due_date = fields.get("due_date") or (
                date.fromisoformat(bill_date) + timedelta(days=30)).isoformat()
            po_id = None
            if fields.get("po_number"):
                po = self.one("SELECT id,supplier_id FROM purchase_orders WHERE number=?",
                              (str(fields["po_number"]).strip(),))
                if po and po["supplier_id"] == supplier["id"]:
                    po_id = po["id"]
            target = self.create_purchase_bill(
                user, supplier["id"], str(fields["document_number"]).strip(),
                bill_date, due_date, float(fields["taxable_amount"]),
                float(fields.get("tax_percent") or 0), po_id=po_id,
                remarks=f"Draft created from extraction {record['number']} after human review",
                post=False)
            target_type = "Draft Purchase Bill"
        elif doc_type == "MTC":
            if not self.can(user, "quality"):
                raise ERPError("Only Quality or Admin can confirm an MTC extraction.")
            heat = str(fields.get("heat_batch") or "").strip()
            if not heat:
                raise ERPError("Heat/batch number is required before confirming an MTC.")
            certificate = str(fields.get("certificate_number")
                              or fields.get("document_number") or "").strip()
            if certificate and self.one(
                    """SELECT id FROM mtc_records WHERE certificate_number=?
                       AND heat_batch=? AND status!='Cancelled'""", (certificate, heat)):
                raise ERPError(f"MTC {certificate} for heat {heat} is already recorded.")
            item = None
            if fields.get("item_code"):
                item = self.one("SELECT id FROM items WHERE code=?",
                                (str(fields["item_code"]).strip().upper(),))
            with self.tx():
                target = self.next_number("MTC")
                self.conn.execute(
                    """INSERT INTO mtc_records(number,certificate_number,supplier_id,item_id,
                       grade,size,heat_batch,quantity,chemical_values,mechanical_values,
                       status,source_extraction,created_by,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,'Draft',?,?,?)""",
                    (target, certificate or None, supplier["id"] if supplier else None,
                     item["id"] if item else None, fields.get("grade"),
                     fields.get("size"), heat,
                     float(fields["quantity"]) if fields.get("quantity") not in (None, "") else None,
                     fields.get("chemical_values"), fields.get("mechanical_values"),
                     record["number"], user["username"], _now()))
                self.audit(user, "Create draft MTC record", "MTC Record", target,
                           f"From extraction {record['number']} after human review")
            target_type = "Draft MTC Record"
        else:
            raise ERPError("Select document type Invoice or MTC in review before confirming.")

        with self.tx():
            self.conn.execute(
                """UPDATE document_extractions SET status='Confirmed',document_type=?,
                   reviewed_json=?,target_type=?,target_number=?,confirmed_by=?,
                   confirmed_at=? WHERE id=?""",
                (doc_type, json.dumps(fields, default=str), target_type, target,
                 user["username"], _now(), extraction_id))
            self.audit(user, "Confirm extraction", "Document Extraction",
                       record["number"], f"Created {target_type} {target}")
        return {"extraction": record["number"], "target_type": target_type,
                "target_number": target, "status": "Confirmed"}

    def reject_extraction(self, user, extraction_id, reason="") -> str:
        self.require(user, "extraction")
        record = self.document_extraction(extraction_id)
        if record["status"] != "Review":
            raise ERPError(f"This extraction is already {record['status']}.")
        with self.tx():
            self.conn.execute(
                """UPDATE document_extractions SET status='Rejected',confirmed_by=?,
                   confirmed_at=? WHERE id=?""",
                (user["username"], _now(), extraction_id))
            self.audit(user, "Reject extraction", "Document Extraction",
                       record["number"], reason)
        return "Rejected"

    def mtc_records(self) -> list[dict]:
        return self.rows(
            """SELECT m.*,s.name supplier,i.code item_code FROM mtc_records m
               LEFT JOIN suppliers s ON s.id=m.supplier_id
               LEFT JOIN items i ON i.id=m.item_id ORDER BY m.id DESC""")

    # ---------- Phase 3: alert centre (deduplicated) ----------
    ALERT_ROLES = {
        "Low Stock": "Admin,Store,Purchase,Production,Management",
        "Pending QC": "Admin,Quality,Store,Management",
        "Overdue PO": "Admin,Purchase,Store,Accounts,Management",
        "Overdue Payable": "Admin,Accounts,Management",
        "Overdue Receivable": "Admin,Accounts,Sales,Management",
        "Pending Dispatch": "Admin,Sales,Store,Management",
        "Pending Approval": "Admin,Management",
        "Maintenance Due": "Admin,Maintenance,Production,Management",
        "Breakdown Open": "Admin,Maintenance,Production,Management",
    }

    def _alert_candidates(self, today: str) -> list[dict]:
        candidates: list[dict] = []

        def add(alert_type, key, severity, title, message, doc_type, doc_number, due=None):
            candidates.append({
                "alert_key": key, "alert_type": alert_type, "severity": severity,
                "title": title, "message": message, "document_type": doc_type,
                "document_number": doc_number, "due_date": due,
                "roles": self.ALERT_ROLES[alert_type]})

        for row in self.low_stock():
            add("Low Stock", f"low-stock:{row['item_code']}", "Medium",
                f"Low stock: {row['item_code']}",
                f"{row['item_name']} available {float(row['available_qty']):g} "
                f"{row['unit']}, reorder level {float(row['reorder_level']):g}.",
                "Item", row["item_code"])
        for row in self.inspections("Pending"):
            add("Pending QC", f"pending-qc:{row['number']}", "Medium",
                f"QC pending: {row['number']}",
                f"{row['item_code']} heat {row['heat_batch'] or '-'} "
                f"qty {float(row['grn_qty']):g} {row['unit']} waiting for inspection.",
                "QC Inspection", row["number"])
        for row in self.purchase_orders():
            if (row["status"] in ("Approved", "Partially Received")
                    and row["expected_date"] and row["expected_date"] < today
                    and float(row["balance_qty"]) > 1e-9):
                add("Overdue PO", f"overdue-po:{row['number']}", "High",
                    f"Overdue PO: {row['number']}",
                    f"{row['supplier']} balance qty {float(row['balance_qty']):g}, "
                    f"expected {row['expected_date']}.",
                    "Purchase Order", row["number"], row["expected_date"])
        for row in self.purchase_bills():
            if row["display_status"] == "Overdue" and row["balance"] > 0:
                add("Overdue Payable", f"overdue-payable:{row['number']}", "High",
                    f"Overdue payable: {row['number']}",
                    f"{row['supplier']} balance ₹{row['balance']:,.2f}, due {row['due_date']}.",
                    "Purchase Bill", row["number"], row["due_date"])
        for row in self.sales_invoices():
            if row["display_status"] == "Overdue" and row["balance"] > 0:
                add("Overdue Receivable", f"overdue-receivable:{row['number']}", "High",
                    f"Overdue receivable: {row['number']}",
                    f"{row['customer']} balance ₹{row['balance']:,.2f}, due {row['due_date']}.",
                    "Sales Invoice", row["number"], row["due_date"])
        for row in self.sales_orders():
            if row["status"] in ("Confirmed", "Partially Dispatched") \
                    and float(row["balance_qty"]) > 1e-9:
                overdue = bool(row["delivery_date"] and row["delivery_date"] < today)
                add("Pending Dispatch", f"pending-dispatch:{row['number']}",
                    "High" if overdue else "Medium",
                    f"Pending dispatch: {row['number']}",
                    f"{row['customer']} balance qty {float(row['balance_qty']):g}, "
                    f"delivery date {row['delivery_date'] or '-'}.",
                    "Sales Order", row["number"], row["delivery_date"])
        for row in self.approval_requests("Pending Approval"):
            add("Pending Approval", f"pending-approval:{row['number']}", "Medium",
                f"Approval pending: {row['number']}",
                f"{row['request_type']} {row['document_number']} requested by "
                f"{row['requested_by']}.",
                "Approval Request", row["number"])
        for row in self.maintenance_plans():
            if row["status"] == "Active" and row["next_due_date"] <= (
                    date.fromisoformat(today) + timedelta(days=7)).isoformat():
                overdue = row["next_due_date"] < today
                add("Maintenance Due", f"maintenance-due:{row['number']}",
                    "High" if overdue else "Medium",
                    f"Maintenance {'overdue' if overdue else 'due soon'}: {row['machine_code']}",
                    f"{row['task']} on {row['machine_name']}, due {row['next_due_date']}.",
                    "Maintenance Plan", row["number"], row["next_due_date"])
        for row in self.maintenance_orders():
            if row["order_type"] == "Breakdown" and row["status"] in ("Open", "In Progress"):
                add("Breakdown Open", f"breakdown:{row['number']}", "High",
                    f"Breakdown open: {row['machine_code']}",
                    f"{row['title']} ({row['priority']} priority) on {row['machine_name']}.",
                    "Maintenance Order", row["number"], row["scheduled_date"])
        return candidates

    def sync_alerts(self, as_of=None) -> dict:
        """Create/update alerts from live data; one alert per pending item."""
        today = as_of or _today()
        candidates = self._alert_candidates(today)
        live_keys = {c["alert_key"] for c in candidates}
        created = resolved = 0
        with self.tx():
            for cand in candidates:
                existing = self.one("SELECT * FROM alerts WHERE alert_key=?",
                                    (cand["alert_key"],))
                if not existing:
                    self.conn.execute(
                        """INSERT INTO alerts(alert_key,alert_type,severity,title,message,
                           document_type,document_number,due_date,status,roles,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,'Active',?,?,?)""",
                        (cand["alert_key"], cand["alert_type"], cand["severity"],
                         cand["title"], cand["message"], cand["document_type"],
                         cand["document_number"], cand["due_date"], cand["roles"],
                         _now(), _now()))
                    created += 1
                else:
                    status = existing["status"]
                    if status == "Snoozed" and existing["snooze_until"] \
                            and existing["snooze_until"] <= today:
                        status = "Active"
                    self.conn.execute(
                        """UPDATE alerts SET severity=?,title=?,message=?,due_date=?,
                           roles=?,status=?,updated_at=? WHERE id=?""",
                        (cand["severity"], cand["title"], cand["message"],
                         cand["due_date"], cand["roles"], status, _now(), existing["id"]))
            for row in self.rows(
                    "SELECT * FROM alerts WHERE status IN ('Active','Acknowledged','Snoozed')"):
                if row["alert_key"] not in live_keys:
                    self.conn.execute(
                        """UPDATE alerts SET status='Resolved',resolved_at=?,updated_at=?
                           WHERE id=?""", (_now(), _now(), row["id"]))
                    resolved += 1
        return {"created": created, "resolved": resolved, "live": len(candidates)}

    def alerts(self, user=None, include_resolved=False, status=None) -> list[dict]:
        sql = "SELECT * FROM alerts WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status=?"
            params.append(status)
        elif not include_resolved:
            sql += " AND status IN ('Active','Acknowledged','Snoozed')"
        rows = self.rows(sql + " ORDER BY CASE severity WHEN 'High' THEN 0 "
                               "WHEN 'Medium' THEN 1 ELSE 2 END, due_date, id", params)
        if user and user.get("role") not in ("Admin", "Management"):
            role = user.get("role")
            rows = [r for r in rows if role in (r.get("roles") or "").split(",")]
        return rows

    def _alert_for_user(self, user, alert_id) -> dict:
        self.require(user, "alerts")
        row = self.one("SELECT * FROM alerts WHERE id=?", (alert_id,))
        if not row:
            raise ERPError("Alert not found.")
        if user.get("role") not in ("Admin", "Management") and \
                user.get("role") not in (row.get("roles") or "").split(","):
            raise ERPError("This alert is not assigned to your role.")
        return row

    def acknowledge_alert(self, user, alert_id) -> str:
        row = self._alert_for_user(user, alert_id)
        with self.tx():
            self.conn.execute(
                """UPDATE alerts SET status='Acknowledged',acknowledged_by=?,
                   acknowledged_at=?,updated_at=? WHERE id=?""",
                (user["username"], _now(), _now(), alert_id))
            self.audit(user, "Acknowledge alert", "Alert", row["document_number"],
                       row["title"])
        return "Acknowledged"

    def snooze_alert(self, user, alert_id, days: int = 3) -> str:
        row = self._alert_for_user(user, alert_id)
        until = (date.today() + timedelta(days=max(1, int(days)))).isoformat()
        with self.tx():
            self.conn.execute(
                """UPDATE alerts SET status='Snoozed',snooze_until=?,acknowledged_by=?,
                   acknowledged_at=?,updated_at=? WHERE id=?""",
                (until, user["username"], _now(), _now(), alert_id))
            self.audit(user, "Snooze alert", "Alert", row["document_number"],
                       f"Until {until}")
        return until

    def resolve_alert(self, user, alert_id) -> str:
        row = self._alert_for_user(user, alert_id)
        with self.tx():
            self.conn.execute(
                """UPDATE alerts SET status='Resolved',resolved_at=?,acknowledged_by=?,
                   acknowledged_at=?,updated_at=? WHERE id=?""",
                (_now(), user["username"], _now(), _now(), alert_id))
            self.audit(user, "Resolve alert", "Alert", row["document_number"],
                       row["title"])
        return "Resolved"

    # ---------- Phase 3: PM plant maintenance ----------
    def add_machine(self, user, code, name, work_centre_id=None, location="",
                    status="Running", manufacturer="", model="", serial_number="",
                    last_maintenance_date=None, next_maintenance_date=None) -> int:
        if not (self.can(user, "maintenance") or self.can(user, "masters")):
            raise ERPError("Only Maintenance, Production or Admin can add machines.")
        if not code.strip() or not name.strip():
            raise ERPError("Machine code and name are required.")
        try:
            with self.tx():
                cur = self.conn.execute(
                    """INSERT INTO machines(code,name,work_centre_id,location,status,
                       manufacturer,model,serial_number,last_maintenance_date,
                       next_maintenance_date,created_by,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (code.strip().upper(), name.strip(), work_centre_id, location, status,
                     manufacturer, model, serial_number, last_maintenance_date,
                     next_maintenance_date, user["username"], _now()))
                self.audit(user, "Create machine", "Machine", code.strip().upper(), name)
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise ERPError(f"Machine code may already exist. ({exc})") from exc

    def machines(self) -> list[dict]:
        return self.rows(
            """SELECT m.*,COALESCE(wc.code,'') work_centre_code,
                      COALESCE(wc.name,'') work_centre
               FROM machines m LEFT JOIN work_centres wc ON wc.id=m.work_centre_id
               ORDER BY m.code""")

    def create_maintenance_plan(self, user, machine_id, task, frequency_days,
                                next_due_date, assigned_to=None, remarks="") -> str:
        self.require(user, "maintenance")
        if int(frequency_days) <= 0:
            raise ERPError("Maintenance frequency must be more than zero days.")
        if not task.strip():
            raise ERPError("Maintenance task is required.")
        if not self.one("SELECT id FROM machines WHERE id=?", (machine_id,)):
            raise ERPError("Machine not found.")
        with self.tx():
            number = self.next_number("PMPLAN", next_due_date)
            self.conn.execute(
                """INSERT INTO maintenance_plans(number,machine_id,task,frequency_days,
                   next_due_date,assigned_to,remarks,created_by,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (number, machine_id, task.strip(), int(frequency_days), next_due_date,
                 assigned_to, remarks, user["username"], _now()))
            self.conn.execute(
                "UPDATE machines SET next_maintenance_date=? WHERE id=?",
                (next_due_date, machine_id))
            self.audit(user, "Create maintenance plan", "Maintenance Plan", number, task)
            return number

    def maintenance_plans(self) -> list[dict]:
        return self.rows(
            """SELECT p.*,m.code machine_code,m.name machine_name,
                      COALESCE(e.name,'') assigned_name,
                      CAST(julianday(p.next_due_date)-julianday('now') AS INTEGER) days_to_due
               FROM maintenance_plans p JOIN machines m ON m.id=p.machine_id
               LEFT JOIN employees e ON e.id=p.assigned_to
               ORDER BY p.next_due_date,p.id""")

    def create_maintenance_order(self, user, machine_id, title,
                                 order_type="Preventive", priority="Medium",
                                 description="", plan_id=None, assigned_to=None,
                                 scheduled_date=None, reported_by="") -> str:
        self.require(user, "maintenance")
        if order_type not in ("Preventive", "Breakdown", "Inspection"):
            raise ERPError("Order type must be Preventive, Breakdown or Inspection.")
        if priority not in ("Low", "Medium", "High", "Critical"):
            raise ERPError("Priority must be Low, Medium, High or Critical.")
        if not title.strip():
            raise ERPError("Maintenance title is required.")
        if not self.one("SELECT id FROM machines WHERE id=?", (machine_id,)):
            raise ERPError("Machine not found.")
        with self.tx():
            number = self.next_number("PM", scheduled_date)
            self.conn.execute(
                """INSERT INTO maintenance_orders(number,machine_id,plan_id,order_type,
                   priority,title,description,reported_by,assigned_to,scheduled_date,
                   created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (number, machine_id, plan_id, order_type, priority, title.strip(),
                 description, reported_by or user["username"], assigned_to,
                 scheduled_date or _today(), user["username"], _now()))
            if order_type == "Breakdown":
                self.conn.execute("UPDATE machines SET status='Breakdown' WHERE id=?",
                                  (machine_id,))
            self.audit(user, "Create maintenance order", "Maintenance Order", number, title)
            return number

    def maintenance_orders(self, status=None) -> list[dict]:
        sql = """SELECT o.*,m.code machine_code,m.name machine_name,
                        COALESCE(e.name,'') assigned_name,
                        o.spare_cost+o.labour_cost+o.other_cost total_cost
                 FROM maintenance_orders o JOIN machines m ON m.id=o.machine_id
                 LEFT JOIN employees e ON e.id=o.assigned_to"""
        params: list[Any] = []
        if status:
            sql += " WHERE o.status=?"
            params.append(status)
        return self.rows(sql + " ORDER BY o.id DESC", params)

    def start_maintenance_order(self, user, order_id, start_at=None) -> str:
        self.require(user, "maintenance")
        with self.tx():
            order = self.one("SELECT * FROM maintenance_orders WHERE id=?", (order_id,))
            if not order or order["status"] != "Open":
                raise ERPError("Only an Open maintenance order can be started.")
            self.conn.execute(
                "UPDATE maintenance_orders SET status='In Progress',start_at=? WHERE id=?",
                (start_at or _now(), order_id))
            self.audit(user, "Start maintenance order", "Maintenance Order", order["number"])
            return "In Progress"

    def complete_maintenance_order(self, user, order_id, end_at=None,
                                   downtime_hours=None, spare_cost=0,
                                   labour_cost=0, other_cost=0, remarks="") -> dict:
        self.require(user, "maintenance")
        if min(float(spare_cost), float(labour_cost), float(other_cost)) < 0:
            raise ERPError("Maintenance costs cannot be negative.")
        with self.tx():
            order = self.one("SELECT * FROM maintenance_orders WHERE id=?", (order_id,))
            if not order or order["status"] not in ("Open", "In Progress"):
                raise ERPError("Only an Open or In Progress order can be completed.")
            end_value = end_at or _now()
            if downtime_hours is None and order["start_at"]:
                try:
                    start = datetime.fromisoformat(order["start_at"])
                    end = datetime.fromisoformat(end_value)
                    downtime_hours = round(max(0.0, (end - start).total_seconds() / 3600), 2)
                except ValueError:
                    downtime_hours = 0
            self.conn.execute(
                """UPDATE maintenance_orders SET status='Completed',end_at=?,
                   downtime_hours=?,spare_cost=?,labour_cost=?,other_cost=?,
                   remarks=?,completed_at=? WHERE id=?""",
                (end_value, float(downtime_hours or 0), float(spare_cost),
                 float(labour_cost), float(other_cost), remarks, _now(), order_id))
            completion_date = str(end_value)[:10]
            next_due = None
            if order["plan_id"]:
                plan = self.one("SELECT * FROM maintenance_plans WHERE id=?",
                                (order["plan_id"],))
                if plan:
                    next_due = (date.fromisoformat(completion_date)
                                + timedelta(days=int(plan["frequency_days"]))).isoformat()
                    self.conn.execute(
                        "UPDATE maintenance_plans SET next_due_date=? WHERE id=?",
                        (next_due, plan["id"]))
            self.conn.execute(
                """UPDATE machines SET status='Running',last_maintenance_date=?,
                   next_maintenance_date=COALESCE(?,next_maintenance_date) WHERE id=?""",
                (completion_date, next_due, order["machine_id"]))
            self.audit(user, "Complete maintenance order", "Maintenance Order",
                       order["number"],
                       f"Downtime {float(downtime_hours or 0):g} h, cost "
                       f"₹{float(spare_cost)+float(labour_cost)+float(other_cost):,.2f}")
            return {"number": order["number"], "status": "Completed",
                    "downtime_hours": float(downtime_hours or 0),
                    "total_cost": round(float(spare_cost) + float(labour_cost)
                                        + float(other_cost), 2),
                    "next_due_date": next_due}

    def cancel_maintenance_order(self, user, order_id, reason="") -> str:
        self.require(user, "maintenance")
        with self.tx():
            order = self.one("SELECT * FROM maintenance_orders WHERE id=?", (order_id,))
            if not order or order["status"] in ("Completed", "Cancelled"):
                raise ERPError("This maintenance order cannot be cancelled now.")
            self.conn.execute(
                "UPDATE maintenance_orders SET status='Cancelled',remarks=? WHERE id=?",
                (reason, order_id))
            self.audit(user, "Cancel maintenance order", "Maintenance Order",
                       order["number"], reason)
            return "Cancelled"

    def maintenance_dashboard(self) -> dict:
        orders = self.maintenance_orders()
        completed = [o for o in orders if o["status"] == "Completed"]
        return {
            "machines": int(self.scalar("SELECT COUNT(*) FROM machines")),
            "open_orders": sum(1 for o in orders if o["status"] in ("Open", "In Progress")),
            "breakdowns_open": sum(1 for o in orders
                                   if o["order_type"] == "Breakdown"
                                   and o["status"] in ("Open", "In Progress")),
            "due_7_days": sum(1 for p in self.maintenance_plans()
                              if p["status"] == "Active" and p["days_to_due"] <= 7),
            "total_downtime_hours": round(sum(float(o["downtime_hours"] or 0)
                                              for o in completed), 2),
            "total_cost": round(sum(float(o["total_cost"] or 0) for o in completed), 2),
        }

    # ---------- Phase 3: advanced analytics ----------
    def analytics(self, date_from=None, date_to=None) -> dict[str, list[dict]]:
        """Reconciled analytics tables from documents + stock ledger.

        Optional date range filters movement/document trends; stock snapshot
        tables always show current stock (labelled as such in the UI).
        """
        date_from = date_from or "0000-01-01"
        date_to = date_to or "9999-12-31"
        stock = self.stock_list()
        def group_stock(key):
            totals: dict[str, dict] = {}
            for row in stock:
                name = str(row.get(key) or "—")
                entry = totals.setdefault(name, {key: name, "qty": 0.0, "value": 0.0,
                                                 "lots": 0})
                entry["qty"] = round(entry["qty"] + float(row["qty"]), 3)
                entry["value"] = round(entry["value"] + float(row["value"]), 2)
                entry["lots"] += 1
            return sorted(totals.values(), key=lambda r: -abs(r["qty"]))

        # Stock ageing: age of each current lot from its first ledger entry.
        ageing_rows = self.rows(
            """SELECT i.code item_code,COALESCE(l.heat_batch,'') heat_batch,
                      l.stock_type,SUM(l.qty_in-l.qty_out) qty,MIN(l.entry_date) first_entry
               FROM stock_ledger l JOIN items i ON i.id=l.item_id
               GROUP BY i.id,l.heat_batch,l.location_id,l.stock_type
               HAVING ABS(qty)>0.000001 ORDER BY first_entry""")
        today = date.today()
        for row in ageing_rows:
            try:
                row["age_days"] = (today - date.fromisoformat(row["first_entry"])).days
            except (TypeError, ValueError):
                row["age_days"] = None
            age = row["age_days"] or 0
            row["age_bucket"] = ("0-30 days" if age <= 30 else
                                 "31-90 days" if age <= 90 else
                                 "91-180 days" if age <= 180 else "180+ days")
            row["qty"] = round(float(row["qty"]), 3)

        purchase_vs_consumption = self.rows(
            """SELECT substr(entry_date,1,7) month,
                      SUM(CASE WHEN document_type='GRN' THEN qty_in ELSE 0 END) purchase_qty,
                      SUM(CASE WHEN document_type IN ('Material Issue','Jobwork Challan')
                               THEN qty_out ELSE 0 END) consumption_qty,
                      SUM(CASE WHEN document_type='Dispatch' THEN qty_out ELSE 0 END) dispatch_qty
               FROM stock_ledger WHERE entry_date BETWEEN ? AND ?
               GROUP BY month ORDER BY month""", (date_from, date_to))
        for row in purchase_vs_consumption:
            for field in ("purchase_qty", "consumption_qty", "dispatch_qty"):
                row[field] = round(float(row[field] or 0), 3)

        production_yield = []
        for order in self.production_orders():
            jobwork_sent = self.scalar(
                """SELECT COALESCE(SUM(jl.qty_sent),0) FROM jobwork_lines jl
                   JOIN jobwork_challans jc ON jc.id=jl.challan_id
                   WHERE jc.production_order_id=?""", (order["id"],))
            issued = float(order["issued_qty"] or 0) + float(jobwork_sent or 0)
            produced = float(order["produced_qty"] or 0)
            production_yield.append({
                "production_order": order["number"], "finished_item": order["finished_code"],
                "status": order["status"], "issued_qty": issued,
                "produced_qty": produced, "scrap_qty": float(order["scrap_qty"] or 0),
                "loss_qty": float(order["loss_qty"] or 0),
                "yield_percent": round(produced / issued * 100, 2) if issued else None,
                "scrap_percent": round(float(order["scrap_qty"] or 0) / issued * 100, 2)
                if issued else None,
            })

        jobwork_ageing = []
        for line in self.jobwork_lines():
            if float(line["pending_qty"]) <= 1e-9:
                continue
            challan = self.one("SELECT send_date,expected_date FROM jobwork_challans WHERE id=?",
                               (line["challan_id"],))
            send_date = challan["send_date"] if challan else None
            jobwork_ageing.append({
                "challan": line["challan_number"], "jobworker": line["jobworker"],
                "item": line["sent_code"], "heat_batch": line["heat_batch"],
                "pending_qty": round(float(line["pending_qty"]), 3),
                "send_date": send_date,
                "expected_date": challan["expected_date"] if challan else None,
                "age_days": (today - date.fromisoformat(send_date)).days
                if send_date else None,
            })

        sales_trend = self.rows(
            """SELECT substr(d.dispatch_date,1,7) month,COUNT(DISTINCT d.id) dispatches,
                      COALESCE(SUM(dl.qty),0) dispatch_qty,
                      COALESCE(SUM(dl.qty*dl.rate),0) dispatch_value
               FROM dispatches d LEFT JOIN dispatch_lines dl ON dl.dispatch_id=d.id
               WHERE d.status='Posted' AND d.dispatch_date BETWEEN ? AND ?
               GROUP BY month ORDER BY month""", (date_from, date_to))
        for row in sales_trend:
            row["dispatch_qty"] = round(float(row["dispatch_qty"]), 3)
            row["dispatch_value"] = round(float(row["dispatch_value"]), 2)

        margin_rows = []
        for costing in self.order_costing():
            customer = ""
            if costing.get("sales_order_id"):
                so = self.one(
                    """SELECT c.name customer FROM sales_orders so
                       JOIN customers c ON c.id=so.customer_id WHERE so.id=?""",
                    (costing["sales_order_id"],))
                customer = so["customer"] if so else ""
            margin_rows.append({
                "costing": costing["number"],
                "production_order": costing.get("production_order"),
                "sales_order": costing.get("sales_order"), "customer": customer,
                "status": costing["costing_status"],
                "total_cost": costing.get("total_cost"),
                "cost_per_unit": costing.get("cost_per_unit"),
                "sales_value": costing.get("sales_value"),
                "gross_margin": costing.get("gross_margin"),
                "margin_percent": costing.get("margin_percent"),
            })

        attendance_trend = self.rows(
            """SELECT substr(attendance_date,1,7) month,COUNT(*) records,
                      SUM(CASE WHEN status='Present' THEN 1 ELSE 0 END) present_days,
                      SUM(CASE WHEN status='Late' THEN 1 ELSE 0 END) late_days,
                      SUM(CASE WHEN status='Absent' THEN 1 ELSE 0 END) absent_days,
                      SUM(CASE WHEN status='Leave' THEN 1 ELSE 0 END) leave_days,
                      COALESCE(SUM(hours),0) total_hours
               FROM attendance WHERE attendance_date BETWEEN ? AND ?
               GROUP BY month ORDER BY month""", (date_from, date_to))
        for row in attendance_trend:
            attended = (int(row["present_days"] or 0) + int(row["late_days"] or 0))
            row["attendance_percent"] = round(attended / row["records"] * 100, 1) \
                if row["records"] else None
            row["total_hours"] = round(float(row["total_hours"]), 2)

        maintenance_rows = self.rows(
            """SELECT m.code machine_code,m.name machine_name,COUNT(o.id) orders,
                      SUM(CASE WHEN o.status='Completed' THEN 1 ELSE 0 END) completed,
                      COALESCE(SUM(CASE WHEN o.status='Completed'
                                        THEN o.downtime_hours ELSE 0 END),0) downtime_hours,
                      COALESCE(SUM(CASE WHEN o.status='Completed'
                                        THEN o.spare_cost+o.labour_cost+o.other_cost
                                        ELSE 0 END),0) maintenance_cost
               FROM machines m LEFT JOIN maintenance_orders o ON o.machine_id=m.id
               GROUP BY m.id ORDER BY m.code""")
        for row in maintenance_rows:
            row["downtime_hours"] = round(float(row["downtime_hours"]), 2)
            row["maintenance_cost"] = round(float(row["maintenance_cost"]), 2)

        return {
            "Stock by Grade": group_stock("grade"),
            "Stock by Status": group_stock("stock_type"),
            "Stock by Location": group_stock("location"),
            "Stock Ageing": ageing_rows,
            "Purchase vs Consumption": purchase_vs_consumption,
            "Production Yield": production_yield,
            "Jobwork Pending Ageing": jobwork_ageing,
            "Sales Dispatch Trend": sales_trend,
            "Payable Ageing": self.ageing_summary("payable"),
            "Receivable Ageing": self.ageing_summary("receivable"),
            "Margin by Order": margin_rows,
            "Attendance Trend": attendance_trend,
            "Maintenance Downtime & Cost": maintenance_rows,
        }

    def reset_all(self) -> None:
        """Delete all rows (demo reset only) and recreate schema."""
        tables = [r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
        with self.tx():
            self.conn.execute("PRAGMA foreign_keys = OFF")
            for table in tables:
                self.conn.execute(f"DELETE FROM {table}")
            self.conn.execute("PRAGMA foreign_keys = ON")
        self.ensure_company()
