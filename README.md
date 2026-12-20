# FactoryFlow ERP — Manufacturing ERP System

**Purchase to dispatch to payment, in one connected system.**

FactoryFlow ERP is a Phase 1 + Phase 2 + Phase 3 manufacturing ERP built with
**Python, Streamlit, SQLite/SQL, Pandas, Plotly and OpenPyXL** (plus `qrcode`,
`pypdf` and `zxing-cpp` for QR labels/scanning and text-PDF reading). It is
inspired by common ERP module structure and business logic
(MM, QM, PP, SD, FI, CO, HR, PM). It is an
independent
learning/portfolio project: it is **not SAP software**, is not affiliated with
SAP, and has not been deployed in a real company.

> **Demo / Sample:** The company **Demo Steel Industries**, all people,
> suppliers, customers, orders, heat numbers and values are fictional sample
> data. Do not enter real company data into a public demo or commit a database
> containing real data to GitHub.

## Screenshots

### Dashboard

![FactoryFlow dashboard](docs/screenshots/dashboard.png)

### Stock and heat traceability

![Stock and traceability](docs/screenshots/stock-traceability.png)

### Production and jobwork flow

![Production flow](docs/screenshots/production-flow.png)

### FI — Finance and ageing

![Finance and ageing](docs/screenshots/finance-ageing.png)

### CO — Order costing and margin

![Costing and margin](docs/screenshots/costing-margin.png)

### HR — Attendance summary

![HR attendance](docs/screenshots/hr-attendance.png)

### Approvals and audit

![Approvals](docs/screenshots/approvals-audit.png)

### Labels & Scan (QR)

![Labels and QR scan](docs/screenshots/labels-qr.png)

### Import Centre

![Import Centre](docs/screenshots/import-centre.png)

### Document Extraction review

![Document extraction](docs/screenshots/document-extraction.png)

### Alerts

![Alerts](docs/screenshots/alerts.png)

### Analytics

![Analytics](docs/screenshots/analytics.png)

### PM — Plant Maintenance

![PM maintenance](docs/screenshots/pm-maintenance.png)

## Problem

Small factories often manage purchase, inward, quality, stock, production,
jobwork and dispatch in separate Excel files and registers. The same quantity
is typed many times, pending work is hard to see, and heat/batch traceability
breaks between departments.

FactoryFlow connects the flow so every document updates the next step:

```text
Masters
  -> Purchase Request -> Purchase Order
  -> GRN / Material Inward (stock = QC Pending)
  -> Quality Inspection (Accepted -> Available, Rejected -> Blocked)
  -> Production Order / Jobwork Challan
  -> Finished Goods (+ scrap + process loss)
  -> Sales Order -> Reservation -> Dispatch
  -> Purchase Bill -> Supplier Payment | Sales Invoice -> Customer Receipt
  -> Order Costing & Margin | HR Attendance | Approvals & Audit
  -> QR Labels & Scan | Excel Import | Document Extraction Review
  -> Alerts | Analytics | PM Maintenance -> Dashboard and Reports
```

Golden rules:

1. **No stock change without a document.** Every movement is a stock-ledger row.
2. **Posted documents are not silently deleted.** Cancel/reverse logic is used where practical.
3. **Status tells the next action.** Pending PO, QC, production, jobwork and dispatch are visible.

## Modules (Phase 1 + Phase 2 + Phase 3)

| Module | Working features |
|---|---|
| Dashboard | Stock value/quantity, QC pending, low stock, pending/overdue PO, production/jobwork pending, pending dispatch, payable/receivable, pending approvals, employees/attendance %, recent movements, Plotly stock chart |
| Masters | Company/plant, warehouse/location, unit, grade/specification, supplier, customer, item/material, BOM, work centre/machine, employee |
| MM — Purchase | Purchase Request, approval, Purchase Order, simple tax %, PO balance, printable PO |
| MM — GRN / Inward | GRN linked to PO, supplier invoice duplicate check, vehicle, heat/batch, stock enters QC Pending, printable GRN |
| QM — Quality | Pending inspection, accept/partial/reject, chemical/mechanical demo fields, certificate reference, accepted becomes Available and rejected becomes Blocked, printable MTC-style demo certificate (not a legal certificate) |
| Stock | Stock ledger engine, QC Pending/Available/Reserved/Blocked/With Jobworker/Scrap, stock list, ledger, low stock, heat/batch trace, negative-stock prevention |
| PP — Production | BOM, production order, release with BOM stock reservation, material issue, confirmation, finished goods, scrap and process-loss validation |
| PP — Jobwork | Jobwork challan send/receive, stock With Jobworker, pending jobwork, scrap/loss handling, printable challan |
| SD — Sales & Dispatch | Sales Order, finished-stock reservation, dispatch by heat/batch, dispatch register, dispatch reversal, printable dispatch note |
| FI — Finance | Purchase bills linked to supplier/PO/GRN, duplicate supplier-bill prevention, sales invoices linked to customer/SO/dispatch, partial payments/receipts, overpayment prevention, payable/receivable ageing (Current, 1–30, 31–60, 61–90, 90+ days), finance KPIs, printable invoice/bill/payment & receipt vouchers, cancel/reverse without deleting posted records |
| CO — Costing | Order costing linked to production/sales order: material + jobwork + labour + overhead − scrap recovery, total cost, cost per kg/unit, sales value, gross margin ₹ and %; shows **Incomplete** when a cost is missing instead of a fake margin; CSV/Excel export |
| HR — Attendance | Employee master with department/designation/joining date/status, daily attendance (Present/Absent/Late/Half Day/Leave) with check-in/out and duplicate prevention, monthly summary by employee with attendance %, CSV/Excel export. Attendance summary only — no payroll |
| Approvals & Audit | Payments/receipts above the approval limit (default ₹50,000, Admin-configurable) and stock adjustments requested by operations roles need Manager/Admin approval; requester cannot approve their own request; approver/reason/time recorded; audit log with action/user/document filters |
| Labels & Scan | Unique QR bundle/stock labels linked to item, grade, size, heat/batch, quantity, location, stock status and source document; printable label HTML with QR + human-readable code; scan by USB scanner (types the code), QR photo upload/camera (zxing-cpp decoding), or manual code entry; lookup opens the lot, current stock and movement/traceability history; duplicate codes blocked; reprint count and cancel status |
| Import Centre | Downloadable CSV/Excel templates for Suppliers, Customers, Items, Employees, Attendance and Opening Stock; upload, row-wise preview with exact errors, good rows import even when other rows fail, duplicate handling = skip or update; opening stock is Admin-only and posts through the stock ledger (never direct balance editing); import history with file name, user and success/skip/error counts |
| Document Extraction | **Local rule-based** field extraction from text-based TXT/CSV/Excel/PDF (no external AI/API key, no scanned-image OCR): document type, party, invoice/certificate number, dates, PO, item/grade/size, heat/batch, quantity, rate, taxable/tax/total, chemical/mechanical values; confidence + missing-field warnings; editable human-review form; values are **never auto-posted** — confirmation creates only a **Draft** purchase bill (invoice) or Draft MTC record, with duplicate checks |
| Alerts | Alert centre for low stock, pending QC, overdue PO, overdue payable/receivable, pending dispatch, pending approval, maintenance due and open breakdowns; generated from live data and deduplicated (one alert per pending item, auto-resolves when the condition clears); acknowledge/snooze/resolve; severity and due date; role visibility (Admin/Manager see all); dashboard count matches the alert centre |
| Analytics | Stock by grade/status/location, stock ageing, purchase vs consumption, production yield/scrap/loss, jobwork pending ageing, sales/dispatch trend, payable/receivable ageing, margin by order/customer, attendance trend, maintenance downtime/cost; date-range filters for trend tables; charts and CSV/Excel export; totals reconcile with documents/ledger |
| PM — Maintenance | Machine master linked to work centres (location, status, last/next maintenance), preventive maintenance plans, breakdown/work orders with priority, assignment, start/end, downtime hours and spare/labour/other cost; completing a plan-based order updates the next due date; overdue/due-soon list, history and downtime/cost report |
| Reports | Stock, ledger, low stock, pending PO/QC/jobwork/sales, dispatch register, purchase bills, sales invoices, payable/receivable ageing, payment/receipt registers, order costing & margin, attendance summary/register, approval requests, audit log, stock labels, import history, document extractions, alerts, maintenance orders/plans, machine master; CSV and Excel export |
| Admin | Demo users/roles, hashed passwords, approval-limit setting, audit log, Admin opening stock/adjustment, fictional sample-data reset |

Phase 3 (QR labels, import centre, local document extraction with human
review, alerts, analytics, PM maintenance) is implemented and tested with
fictional data. Extraction is honestly labelled in the app as local
rule-based parsing, not a hosted AI model.

## Architecture

```text
factoryflow-erp/
├── app.py                    # Streamlit UI and module navigation
├── factoryflow/
│   ├── core.py               # SQLite schema, auth/roles, stock ledger, business rules
│   ├── extraction.py         # Local rule-based invoice/MTC field extraction
│   └── sample.py             # Fictional sample-data loader and complete demo journey
├── samples/                  # Fictional sample invoice/MTC text + import CSV
├── tests/
│   └── test_factoryflow.py   # Automated workflow and validation tests
├── docs/screenshots/         # README screenshots using fictional data
├── START_FACTORYFLOW.bat     # One-click Windows start file
├── requirements.txt
└── README.md
```

The stock ledger is the source of truth. Current stock is calculated as
`SUM(qty_in - qty_out)` grouped by item, heat/batch, location and stock type.
Issue and dispatch check available/reserved stock inside the database
transaction, so stock cannot silently go negative through normal posting.

## Setup and run on Windows

1. Extract the ZIP.
2. Open the extracted `factoryflow-erp` folder in VS Code.
3. Open **Terminal → New Terminal**.
4. Run these commands one by one:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m streamlit run app.py
```

5. Open `http://localhost:8501` in Chrome if the browser does not open automatically.

After the first installation, simply double-click:

```text
START_FACTORYFLOW.bat
```

Keep the black window open while using the ERP. Press `Ctrl+C` in that window to
stop it. If `.venv` is missing, the start file shows the setup commands instead
of failing silently.

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m streamlit run app.py
```

On first run, the app creates `data/factoryflow.db` and loads fictional sample
data. The database file is gitignored and is not included in the ZIP. Opening an
old Phase 1/2 demo database upgrades it in place: new tables are created and
the fictional Phase 2/3 sample is added once, without duplicating data.

## Demo login

These are fictional demo users for local learning only:

| Username | Role | Password |
|---|---|---|
| `admin` | Admin | `admin123` |
| `purchase` | Purchase | `purchase123` |
| `store` | Store | `store123` |
| `quality` | Quality | `quality123` |
| `production` | Production | `production123` |
| `sales` | Sales | `sales123` |
| `accounts` | Accounts (FI/CO) | `accounts123` |
| `hr` | HR (attendance) | `hr123456` |
| `maintenance` | Maintenance (PM) | `maintenance123` |
| `manager` | Management (view + approvals) | `manager123` |

Passwords are stored in SQLite as salted PBKDF2 hashes, never as plaintext.
Change or remove demo users before any real use.

## Sample journey

The fictional sample loader creates the complete journey through the same
business functions used by the UI:

1. Sample Auto Components orders 1,000 kg finished bright bar.
2. Purchase raises a PR and PO for 1,200 kg raw bar.
3. GRN receives 1,200 kg with heat `H-DEMO-101` into QC Pending.
4. Quality accepts 1,150 kg and rejects 50 kg into Blocked stock.
5. Production issues 650 kg in-house and sends 400 kg on a jobwork challan.
6. Jobwork returns 380 kg finished, 10 kg scrap and 10 kg loss.
7. In-house confirmation produces 620 kg finished, 20 kg scrap and 10 kg loss.
8. Total finished goods: 1,000 kg; scrap: 30 kg; process loss: 20 kg.
9. Sales reserves and dispatches 1,000 kg with heat traceability.
10. Extra fictional examples leave one overdue PO, one pending QC lot, one
    pending sales order and low-stock items visible on the dashboard.
11. **FI:** Accounts posts purchase bill `DEMO-INV-101` for ₹212,400
    (₹180,000 + 18% tax) and pays ₹100,000 after Manager approval, leaving
    ₹112,400 payable. Sales invoice for ₹306,800 (₹260,000 + 18% tax) receives
    ₹150,000 after approval, leaving ₹156,800 receivable.
12. Overdue examples: payable ₹59,000 (31–60 day bucket) and receivable
    ₹23,600 (90+ day bucket). Total payable ₹171,400; total receivable ₹180,400.
13. **CO:** Order costing — material ₹157,500 + jobwork ₹7,200 + labour
    ₹12,000 + overhead ₹8,000 − scrap recovery ₹1,800 = **₹182,900 total**,
    **₹182.90/kg**, sales value ₹260,000, gross margin **₹77,100 (29.65%)**.
14. **HR:** 6 fictional employees with 30 attendance records over the last
    5 days. One stock-adjustment request waits in the approval inbox.
15. **Phase 3:** 5 QR stock labels (try scanning/typing `LBL-2026-0001`),
    3 demo machines with 2 preventive plans (1 due soon, 1 overdue),
    1 completed service (2.5 h downtime, ₹4,500 cost), 1 open breakdown,
    2 document-extraction review drafts (sample invoice + MTC, nothing posted)
    and 12 deduplicated alerts (5 high severity) on the dashboard/alert centre.

Search `H-DEMO-101` in **Stock & Traceability** to see the ledger journey from
GRN to dispatch.

## Tests

```bash
python -m unittest discover -s tests -v
```

The automated tests cover login/password hashing, role permissions, document
numbering, GRN/QC split, duplicate supplier invoice, negative stock, production
issue/confirmation/loss, jobwork send/receive, sales reservation/dispatch/
reversal, cancel rules, dashboard/report matching, stock-ledger totals,
Admin-only adjustments, printable demo documents, purchase-bill/payment and
sales-invoice/receipt balances, overpayment and duplicate-bill prevention,
ageing buckets, costing/margin Incomplete logic, attendance duplicate/summary,
approval second-user rule, audit-log entries, sample finance totals,
Phase 1 database migration, label generation/lookup/duplicate prevention and
QR encode/decode, import validation/good-row import/duplicate modes and
opening-stock ledger posting, extraction parsing/missing fields/no-auto-post/
confirm-creates-draft, alert deduplication/acknowledge/snooze/resolve and role
visibility, analytics reconciliation, maintenance plan/work-order/downtime/
cost/next-due logic, and Phase 2 database migration.

## Limitations

- Phase 1 + 2 + 3 is a local, single-database learning system, not a production ERP.
- Simple tax percentage only; no GST return filing, statutory accounting,
  payroll, or legal MTC certification. The certificate is a demo format only.
- Document extraction is local rule-based parsing of text-based files only:
  no external AI model/API and no scanned-image OCR. Every extraction needs
  human review and creates only a draft.
- QR scanning works with a USB scanner, typed code, or QR photo decoding
  (zxing-cpp); camera quality/lighting affects photo decoding.
- Streamlit is suitable for a local demo; multi-user production use would need
  a stronger backend/database, backups, security review and deployment design.
- Demo users and sample data must be removed before any real-data use.
- No real-company deployment, user count, saving or business result is claimed.

## How to try Phase 3

- **Labels & Scan:** type `LBL-2026-0001` (or scan a printed label) to open the
  finished-goods lot, its QR code and traceability history. Generate new labels
  from any current stock lot in the *Generate label* tab.
- **Import Centre:** download a template, fill it, upload it, read the row-wise
  preview, choose skip/update for duplicates, then import good rows.
  `samples/sample_suppliers_import.csv` is a fictional example file.
- **Document Extraction:** load the fictional sample invoice/MTC (or upload a
  text-based file), extract, correct fields in *Review drafts*, and confirm to
  create a Draft purchase bill / Draft MTC record. Sample files are in `samples/`.
- **Alerts / Analytics / PM:** open each module from the sidebar; alerts refresh
  from live data without duplicating, analytics tables export to CSV/Excel, and
  PM shows demo machines, plans, the open breakdown and completed-service cost.

## Roadmap

- **Next:** run Phase 1+2+3 on a real laptop and confirm the flow; then, only
  with permission, publish to GitHub/LinkedIn and add it to the resume.
  Real company data, GST filing, payroll, OCR and multi-user deployment would
  be separate future work with proper security/backup design.
