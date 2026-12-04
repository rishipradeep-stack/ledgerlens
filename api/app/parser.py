"""Parse Indian bank statements (CSV or PDF) into one standard shape.

Every transaction becomes:
    {txn_date, raw_narration, clean_merchant, payment_mode, txn_type, amount, balance, occurrence_index}
"""

import csv
import io
import re
from collections import Counter
from datetime import date, datetime

import pdfplumber

from app.ml.normalizer import match_brand

# Header names differ by bank. Headers are compared as lowercase letters only:
# "Withdrawal Amt." -> "withdrawalamt", "Withdrawal Amount (INR )" -> "withdrawalamountinr".
COLUMN_ALIASES = {
    "date": ["date", "txndate", "transactiondate", "trandate", "postdate", "valuedate", "valuedt"],
    "narration": ["narration", "description", "particulars", "remarks", "transactiondetails", "transactionremarks", "details"],
    "withdrawal": ["withdrawalamt", "withdrawalamount", "withdrawal", "withdrawals", "debitamount", "debit", "dr"],
    "deposit": ["depositamt", "depositamount", "deposit", "deposits", "creditamount", "credit", "cr"],
    "balance": ["closingbalance", "balance", "runningbalance", "availablebalance"],
}
REQUIRED = ("date", "narration", "withdrawal", "deposit")
# shortcut: statements with one signed "Amount" column + "Dr/Cr" flag aren't handled yet; add when you meet one.

DATE_FORMATS = ["%d/%m/%y", "%d/%m/%Y", "%d-%m-%y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d-%b-%Y", "%d %b %y", "%d-%b-%y", "%Y-%m-%d"]

# Order matters: first match wins. \b so "TO TRANSFER-UPI/..." (SBI style) still matches.
PAYMENT_MODES = [
    ("UPI", r"\bUPI\b"),
    ("NEFT", r"\bNEFT\b"),
    ("RTGS", r"\bRTGS\b"),
    ("IMPS", r"\b(IMPS|MMT)\b"),
    ("ACH", r"\b(ACH|NACH|ECS)\b"),
    ("ATM", r"^(ATW|ATM|NWD|EAW)\b|CASH WDL"),
    ("CARD", r"^(POS|ECOM|VPS|IPS|PCD)\b"),
    ("CHEQUE", r"\b(CHQ|CHEQUE|CLG)\b"),
]

NOISE_TOKENS = {"UPI", "DR", "CR", "NEFT", "RTGS", "IMPS", "MMT", "ACH", "NACH", "ECS", "PAYMENT", "TO TRANSFER", "BY TRANSFER", "P2A", "P2M"}
UPI_APP_HANDLE = re.compile(r"^(OK[A-Z]+|YBL|IBL|AXL|PAYTM|APL|UPI)$")  # e.g. OKICICI = Google Pay on ICICI
IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
CARD_MASK = re.compile(r"\b\d{4}X+\d{4}\b")
LEGAL_SUFFIX = re.compile(r"\s+(PVT\.?\s*LTD\.?|PRIVATE\s+LIMITED|LIMITED|LTD\.?)$")


def parse_statement(content: bytes, filename: str, password: str | None = None) -> tuple[list[dict], list[str]]:
    """Returns (transactions, warnings). Raises ValueError for files it can't read at all."""
    name = filename.lower()
    if name.endswith(".csv"):
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig", errors="replace"))))
    elif name.endswith(".pdf"):
        rows = _pdf_rows(content, password)
    else:
        raise ValueError("Only .csv and .pdf statements are supported")
    return _rows_to_transactions(rows)


def _pdf_rows(content: bytes, password: str | None) -> list[list[str]]:
    try:
        pdf = pdfplumber.open(io.BytesIO(content), password=password or "")
    except Exception as e:  # pdfminer raises several types for bad passwords / corrupt files
        raise ValueError("Could not open PDF: wrong or missing password, or the file is damaged") from e
    rows = []
    with pdf:
        for page in pdf.pages:
            # Ruled tables first; fall back to text alignment for statements without grid lines.
            tables = page.extract_tables() or page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"})
            for table in tables:
                rows.extend([(cell or "").replace("\n", " ") for cell in row] for row in table)
    if not rows:
        raise ValueError("No tables found in PDF (scanned image PDFs need OCR, which isn't supported yet)")
    return rows


def _key(header: str) -> str:
    return re.sub(r"[^a-z]", "", str(header).lower())


def _map_columns(header: list[str]) -> dict[str, int] | None:
    keys = [_key(h) for h in header]
    found = {}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            idx = next((i for i, k in enumerate(keys) if k == alias or (len(alias) > 4 and k.startswith(alias))), None)
            if idx is not None and idx not in found.values():
                found[field] = idx
                break
    return found if all(f in found for f in REQUIRED) else None


def _rows_to_transactions(rows: list[list[str]]) -> tuple[list[dict], list[str]]:
    # Banks put account details above the table, so search for the header row.
    header_at = next((i for i, r in enumerate(rows) if _map_columns(r)), None)
    if header_at is None:
        raise ValueError("Could not find a header row with Date, Narration, Withdrawal and Deposit columns")
    cols = _map_columns(rows[header_at])

    def cell(row, field):
        i = cols.get(field)
        return row[i].strip() if i is not None and i < len(row) and row[i] else ""

    # Pass 1: pick fields; merge wrapped narration lines (no date, no amounts) into the row above.
    raw = []
    for row in rows[header_at + 1:]:
        r = {f: cell(row, f) for f in cols}
        if not r["date"]:
            if raw and r["narration"] and not (r["withdrawal"] or r["deposit"]):
                raw[-1]["narration"] += " " + r["narration"]
            continue
        raw.append(r)

    # Pass 2: convert. Rows we can't convert are reported, never silently dropped.
    transactions, warnings = [], []
    seen = Counter()
    for r in raw:
        d = _parse_date(r["date"])
        if d is None:
            if _map_columns(list(r.values())) is None:  # repeated header on a new PDF page is expected
                warnings.append(f"Skipped row with unreadable date: {r['date']!r} {r['narration'][:40]!r}")
            continue
        try:
            withdrawal, deposit = _parse_amount(r["withdrawal"]), _parse_amount(r["deposit"])
            balance = _parse_amount(r["balance"]) if r.get("balance") else None
        except ValueError:
            warnings.append(f"Skipped row with unreadable amount on {d}: {r['narration'][:40]!r}")
            continue
        if not withdrawal and not deposit:
            warnings.append(f"Skipped zero-amount row on {d}: {r['narration'][:40]!r}")
            continue
        narration = " ".join(r["narration"].split())
        mode = payment_mode(narration)
        txn_type, amount = ("DEBIT", withdrawal) if withdrawal else ("CREDIT", deposit)
        # 1st, 2nd, 3rd identical row in this file. Without a balance column it's the only thing
        # telling two real same-day charges apart (the database puts it in the dedupe hash).
        key = (d, narration, txn_type, amount, balance)
        seen[key] += 1
        transactions.append({
            "txn_date": d,
            "raw_narration": narration,
            "clean_merchant": clean_merchant(narration, mode),
            "payment_mode": mode,
            "txn_type": txn_type,
            "amount": amount,
            "balance": balance,
            "occurrence_index": seen[key],
        })
    return transactions, warnings


def _parse_date(text: str) -> date | None:
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    return None


def _parse_amount(text: str) -> float:
    """'1,23,456.78' / '₹ 500' / '12,000.00 Cr' / '' -> float. Raises ValueError on junk."""
    t = re.sub(r"(?i)(inr|rs\.?|₹|,|\s|cr$|dr$)", "", text)
    return abs(float(t)) if t not in ("", "-") else 0.0


def payment_mode(narration: str) -> str:
    upper = narration.upper()
    return next((mode for mode, pattern in PAYMENT_MODES if re.search(pattern, upper)), "OTHER")


def clean_merchant(narration: str, mode: str) -> str:
    text = narration.upper()
    if mode == "ATM":
        return "ATM Cash"
    brand = match_brand(narration)  # "BUNDL TECHNOLOGIES" -> "Swiggy", so one brand groups as one merchant
    if brand:
        return brand.name
    if mode == "CARD":  # "POS 4312XXXXXXXX1234 AMAZON PAY" -> "AMAZON PAY"
        name = CARD_MASK.sub("", re.sub(r"^\S+\s+", "", text))
    else:  # UPI/NEFT/IMPS/ACH: split on / and -, keep the first token that isn't a ref, handle, IFSC or keyword
        name = next((t for t in (t.strip() for t in re.split(r"[/\-]", text)) if _looks_like_name(t)), "")
    name = LEGAL_SUFFIX.sub("", " ".join(name.split()))
    return name.title() if name else "Unknown"


def _looks_like_name(token: str) -> bool:
    return (
        len(token) > 1
        and token not in NOISE_TOKENS
        and not UPI_APP_HANDLE.match(token)
        and not IFSC.match(token)
        and "@" not in token
        and "XXXX" not in token
        and sum(c.isdigit() for c in token) < 4  # reference numbers, account numbers
    )
