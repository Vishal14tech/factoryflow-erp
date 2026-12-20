"""Local, rule-based document field extraction for FactoryFlow ERP Phase 3.

Honest scope: this is deterministic pattern matching (regular expressions and
labelled-field parsing) over *text-based* documents.  It is not a hosted AI
model, uses no external API or API key, and does not OCR scanned images.
Extracted values are only a review draft: nothing is posted to the ERP until
a user reviews/edits the fields and explicitly confirms in the UI/core.
"""
from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Any, Optional

# Fields the review form understands.  Values are strings/numbers or None.
EXTRACT_FIELDS = [
    "document_type", "supplier", "customer", "document_number", "document_date",
    "due_date", "po_number", "item_code", "item_description", "grade", "size",
    "heat_batch", "quantity", "unit", "rate", "taxable_amount", "tax_percent",
    "tax_amount", "total_amount", "chemical_values", "mechanical_values",
    "certificate_number",
]

_NUMBER = r"[-+]?\d[\d,]*\.?\d*"


def _num(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    cleaned = str(value).replace(",", "").replace("₹", "").strip()
    cleaned = re.sub(r"(?i)\b(rs\.?|inr|kg|pcs|%)\b", "", cleaned).strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _search(text: str, patterns: list[str]) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if match:
            value = match.group(1).strip(" \t:-|")
            if value:
                return value
    return None


def _date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
                "%d %b %Y", "%d %B %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract_fields(text: str, source_name: str = "") -> dict[str, Any]:
    """Extract likely invoice/MTC fields from plain text.

    Returns {"fields": {...}, "confidence": 0-100, "warnings": [...],
    "method": "..."}; missing fields stay None and are named in warnings.
    """
    text = (text or "").replace("\r\n", "\n")
    fields: dict[str, Any] = {name: None for name in EXTRACT_FIELDS}
    lowered = text.lower()
    if any(word in lowered for word in ("mill test", "test certificate", "mtc",
                                        "inspection certificate", "en 10204")):
        fields["document_type"] = "MTC"
    elif "invoice" in lowered or "tax bill" in lowered:
        fields["document_type"] = "Invoice"
    else:
        fields["document_type"] = "Unknown"

    fields["supplier"] = _search(text, [
        r"^\s*supplier(?:\s*name)?\s*[:\-]\s*(.+)$",
        r"^\s*sold by\s*[:\-]\s*(.+)$",
        r"^\s*from\s*[:\-]\s*(.+)$",
    ])
    fields["customer"] = _search(text, [
        r"^\s*customer(?:\s*name)?\s*[:\-]\s*(.+)$",
        r"^\s*bill(?:ed)? to\s*[:\-]\s*(.+)$",
        r"^\s*buyer\s*[:\-]\s*(.+)$",
    ])
    fields["document_number"] = _search(text, [
        r"(?:invoice|bill)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
        r"(?:certificate|mtc|tc)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
        r"document\s*(?:no\.?|number)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
    ])
    fields["certificate_number"] = _search(text, [
        r"(?:certificate|mtc|tc)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
    ]) or (fields["document_number"] if fields["document_type"] == "MTC" else None)
    date_pattern = r"(\d{4}-\d{2}-\d{2}|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})"
    fields["document_date"] = _date(_search(text, [
        r"(?:invoice|bill|certificate|document)\s*date\s*[:\-]?\s*" + date_pattern,
        r"^\s*date\s*[:\-]\s*" + date_pattern,
    ]))
    fields["due_date"] = _date(_search(text, [
        r"due\s*date\s*[:\-]?\s*" + date_pattern,
        r"payment due\s*[:\-]?\s*" + date_pattern,
    ]))
    fields["po_number"] = _search(text, [
        r"(?:purchase order|po)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
    ])
    fields["item_code"] = _search(text, [
        r"item\s*code\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9\-]*)",
        r"material\s*code\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9\-]*)",
    ])
    fields["item_description"] = _search(text, [
        r"^\s*(?:item|material|description|product)\s*[:\-]\s*(.+)$",
    ])
    fields["grade"] = _search(text, [
        r"grade\s*[:\-]?\s*((?:SS[-\s]?)?\d{3}[A-Za-z]?|EN\s?[\d.]+)",
        r"\b(SS[-\s]?(?:304L?|316L?|303|410|420|202))\b",
        r"\bgrade\s+([A-Za-z0-9\-]+)",
    ])
    if fields["grade"]:
        fields["grade"] = fields["grade"].replace(" ", "-").upper()
        if re.fullmatch(r"\d{3}[A-Z]?", fields["grade"]):
            fields["grade"] = "SS-" + fields["grade"]
    fields["size"] = _search(text, [
        r"size\s*[:\-]?\s*(\d+(?:\.\d+)?\s*(?:mm|inch|in))",
        r"(\d+(?:\.\d+)?\s*mm)\b",
    ])
    fields["heat_batch"] = _search(text, [
        r"(?:heat|batch|lot)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
    ])
    qty = _search(text, [
        r"(?:quantity|qty|weight)\s*[:\-]?\s*(" + _NUMBER + r")\s*(kg|pcs|pieces|tonnes?|mt)?",
    ])
    fields["quantity"] = _num(qty)
    unit = _search(text, [
        r"(?:quantity|qty|weight)\s*[:\-]?\s*" + _NUMBER + r"\s*(kg|pcs|pieces|tonnes?|mt)\b",
    ])
    fields["unit"] = (unit or "").upper().replace("PIECES", "PCS") or None
    fields["rate"] = _num(_search(text, [
        r"rate\s*(?:per\s*(?:kg|pc|unit))?\s*[:\-]?\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
        r"unit price\s*[:\-]?\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
    ]))
    fields["taxable_amount"] = _num(_search(text, [
        r"(?:taxable amount|taxable value|subtotal|sub total|basic amount)\s*[:\-]?\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
    ]))
    fields["tax_percent"] = _num(_search(text, [
        r"(?:gst|tax|vat)\s*(?:%|percent|rate)?\s*[:\-]?\s*(" + _NUMBER + r")\s*%",
        r"tax percent\s*[:\-]?\s*(" + _NUMBER + r")",
    ]))
    fields["tax_amount"] = _num(_search(text, [
        r"(?:gst|tax|vat)\s*amount\s*[:\-]?\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
    ]))
    fields["total_amount"] = _num(_search(text, [
        r"(?:grand total|total amount|invoice total|net amount|amount payable)\s*[:\-]?\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
        r"^\s*total\s*[:\-]\s*(?:₹|rs\.?)?\s*(" + _NUMBER + r")",
    ]))
    fields["chemical_values"] = _search(text, [
        r"chemical(?:\s*(?:analysis|composition|values))?\s*[:\-]\s*(.+)$",
    ])
    fields["mechanical_values"] = _search(text, [
        r"mechanical(?:\s*(?:properties|values|test))?\s*[:\-]\s*(.+)$",
    ])

    # Fill obvious arithmetic gaps, but mark them as derived in warnings.
    warnings: list[str] = []
    if fields["taxable_amount"] is None and fields["quantity"] and fields["rate"]:
        fields["taxable_amount"] = round(fields["quantity"] * fields["rate"], 2)
        warnings.append("Taxable amount was calculated from quantity x rate. Please check it.")
    if (fields["taxable_amount"] is None and fields["total_amount"]
            and fields["tax_percent"] is not None):
        fields["taxable_amount"] = round(
            fields["total_amount"] / (1 + fields["tax_percent"] / 100), 2)
        warnings.append("Taxable amount was calculated back from total and tax %. Please check it.")
    if fields["tax_amount"] is None and fields["taxable_amount"] and fields["tax_percent"] is not None:
        fields["tax_amount"] = round(fields["taxable_amount"] * fields["tax_percent"] / 100, 2)
    if fields["total_amount"] is None and fields["taxable_amount"]:
        fields["total_amount"] = round(
            fields["taxable_amount"] + (fields["tax_amount"] or 0), 2)
        warnings.append("Total amount was calculated from taxable amount + tax. Please check it.")
    if (fields["total_amount"] and fields["taxable_amount"]
            and fields["tax_amount"] is not None
            and abs(fields["taxable_amount"] + fields["tax_amount"] - fields["total_amount"]) > 1.0):
        warnings.append("Taxable amount + tax does not match the document total. Please correct it in review.")

    if fields["document_type"] == "Invoice":
        required = ["supplier", "document_number", "document_date", "taxable_amount"]
    elif fields["document_type"] == "MTC":
        required = ["certificate_number", "heat_batch", "grade"]
    else:
        required = ["document_number", "document_date"]
        warnings.append("Document type could not be detected. Select Invoice or MTC in review.")
    missing = [name for name in required if fields.get(name) in (None, "")]
    if missing:
        warnings.append("Missing important fields: " + ", ".join(missing) + ".")
    found = sum(1 for name in EXTRACT_FIELDS
                if name != "document_type" and fields.get(name) not in (None, ""))
    confidence = round(found / (len(EXTRACT_FIELDS) - 1) * 100)
    if missing:
        confidence = min(confidence, 55)
    return {
        "fields": fields,
        "confidence": confidence,
        "warnings": warnings,
        "missing_fields": missing,
        "source_name": source_name,
        "method": "Local rule-based extraction from text (no external AI/API, no OCR)",
    }


def text_from_upload(filename: str, data: bytes) -> str:
    """Turn an uploaded TXT/CSV/XLSX/text-PDF into plain text for parsing.

    Raises ValueError with a simple message for unsupported files, including
    images (scanned-image OCR is not implemented).
    """
    name = (filename or "").lower()
    if name.endswith((".txt", ".md", ".csv", ".tsv")):
        return data.decode("utf-8", errors="replace")
    if name.endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover
            raise ValueError("Excel reading needs openpyxl. Install requirements.txt first.") from exc
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines: list[str] = []
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows(values_only=True):
                cells = [str(cell).strip() for cell in row if cell not in (None, "")]
                if cells:
                    lines.append(": ".join(cells) if len(cells) == 2 else " | ".join(cells))
        return "\n".join(lines)
    if name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise ValueError("PDF reading needs pypdf. Install requirements.txt first.") from exc
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        if not text:
            raise ValueError(
                "No text was found in this PDF. It may be a scanned image; "
                "scanned-image OCR is not supported. Please upload a text-based "
                "PDF/TXT/CSV/Excel file or paste the text.")
        return text
    if name.endswith((".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".webp")):
        raise ValueError(
            "Image OCR is not supported. Please upload a text-based PDF, TXT, "
            "CSV or Excel file, or paste the document text.")
    raise ValueError("Unsupported file. Please upload TXT, CSV, Excel (.xlsx) or a text-based PDF.")
