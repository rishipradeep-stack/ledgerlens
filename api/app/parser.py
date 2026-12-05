"""Parse Indian bank statements (CSV or PDF) into one standard shape.

Every transaction becomes:
    {txn_date, raw_narration, clean_merchant, payment_mode, txn_type, amount, balance, occurrence_index}

PDFs run through a 4-tier extraction pipeline:
  1. Tier 1: Flexible multi-page table + coordinate word-line extraction
  2. Tier 2: Headerless date-anchor state machine (1-3 line cards, yearless dates, whole/decimal INR)
  3. Tier 3: Optional local Ollama LLM structured JSON fallback
  4. Tier 4: Clean scanned-PDF / no-transactions ValueError with zero PII leakage
"""

import csv
import io
import json
import os
import re
from collections import Counter
from datetime import date, datetime
from typing import Literal

import httpx
import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfplumber.utils.exceptions import PdfminerException
from pydantic import BaseModel, Field, ValidationError

from app.ml.normalizer import match_brand


class UnprocessableStatementError(ValueError):
    """Raised when a readable PDF cannot be turned into transactions (HTTP 422 classification)."""


class ScannedPdfError(UnprocessableStatementError):
    """Raised when a PDF has no selectable text (scanned image PDF needing OCR)."""


# Header names differ by bank. Headers are normalized to lowercase words/letters before matching.
COLUMN_ALIASES = {
    "date": [
        "date", "dt", "txndate", "txndt", "transactiondate", "trandate", "trandt",
        "transdate", "postdate", "postingdate", "valuedate", "valuedt", "entrydate",
        "bookingdate", "datetime", "dateandtime", "time",
    ],
    "narration": [
        "narration", "description", "desc", "particulars", "particular", "remarks", "remark",
        "transactiondetails", "transactionremarks", "transactionparticulars", "tranparticular",
        "tranparticulars", "details", "detail", "memo", "merchant", "payee", "txninfo",
        "transactioninfo", "transaction", "transactions", "summary", "activity",
    ],
    "drcr": ["drcr", "crdr", "debitcredit", "creditdebit", "txntype", "transactiontype", "type", "indicator"],
    "withdrawal": [
        "withdrawalamt", "withdrawalamount", "withdrawal", "withdrawals", "wdl", "withdr",
        "debitamount", "debitamt", "debit", "debits", "dramt", "dramount", "wdlamt",
        "moneyout", "paidout", "outflow", "dr",
    ],
    "deposit": [
        "depositamt", "depositamount", "deposit", "deposits", "dep",
        "creditamount", "creditamt", "credit", "credits", "cramt", "cramount", "depamt",
        "moneyin", "paidin", "inflow", "cr",
    ],
    "amount": ["amount", "txnamount", "transactionamount", "tranamount", "txnamt", "amt", "inr", "rs", "value"],
    "balance": [
        "closingbalance", "closingbal", "clbalance", "clbal", "balance",
        "runningbalance", "runningbal", "availablebalance", "availablebal", "netbalance", "bal",
    ],
}

DATE_FORMATS = [
    "%d/%m/%y", "%d/%m/%Y", "%d-%m-%y", "%d-%m-%Y", "%d.%m.%Y", "%d.%m.%y",
    "%d %b %Y", "%d-%b-%Y", "%d/%b/%Y", "%d %b %y", "%d-%b-%y", "%d/%b/%y",
    "%d %B %Y", "%d-%B-%Y", "%b %d %Y", "%b %d %y", "%Y-%m-%d", "%Y/%m/%d",
]
YEARLESS_DATE_FORMATS = ["%d %b", "%d-%b", "%d %B", "%b %d"]

FOOTER_ROW = re.compile(
    r"^(?:page\s+\d+(?:\s+of\s+\d+)?|generated\s+on|printed\s+on|opening\s+balance|"
    r"closing\s+balance|total(?:\s+balance)?|grand\s+total|carried\s+forward|"
    r"brought\s+forward|end\s+of\s+statement|statement\s+summary|continued)\b",
    re.IGNORECASE,
)
BANNER_SKIP_RE = re.compile(
    r"^(?:statement\s+(?:period|summary|for|date)|period\s*:|generated\s+on|printed\s+on|"
    r"opening\s+balance|closing\s+balance|available\s+balance|total\s+balance|page\s+\d+|"
    r"customer\s+id|account\s+(?:no|number|holder|type)|ifsc|micr|branch)\b",
    re.IGNORECASE,
)
DATE_RANGE_RE = re.compile(
    r"\b\d{1,2}\s+[A-Za-z]{3}\s+'?\d{2,4}\s*[-–to]+\s*\d{1,2}\s+[A-Za-z]{3}(?:\s+'?\d{2,4})?\b",
    re.IGNORECASE,
)

# Full or yearless date patterns anchored anywhere on a line (for Tier 2 headerless extraction).
_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
FULL_DATE_RE = re.compile(
    rf"(?<!\d)("
    rf"\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}"
    rf"|\d{{4}}[-/]\d{{1,2}}[-/]\d{{1,2}}"
    rf"|\d{{1,2}}[-\s/]+{_MONTHS}[-\s/,’'`]+\d{{2,4}}"
    rf"|{_MONTHS}\s+\d{{1,2}},?\s+'?\d{{2,4}}"
    rf")(?:[\s,]+\d{{1,2}}:\d{{2}}(?::\d{{2}})?(?:\s*[AP]M)?)?\b",
    re.IGNORECASE,
)
YEARLESS_DATE_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}}[-\s]+{_MONTHS}|{_MONTHS}\s+\d{{1,2}})(?:\s*,?\s*\d{{1,2}}:\d{{2}}(?:\s*[AP]M)?)?\b",
    re.IGNORECASE,
)
AMOUNT_TOKEN_RE = re.compile(
    r"(?:^|(?<=\s))([+-]\s*)?(?:(₹|Rs\.?|INR)\s*)?(\d{1,3}(?:,\d{2,3})*|\d+)(?:\.(\d{1,2}))?(?:\s*(Dr|Cr|DR|CR|\(Dr\)|\(Cr\)))?(?=\s|$|[|,;])",
)
CREDIT_HINT_RE = re.compile(r"\b(received|credited|refund|cashback|deposit|salary|interest)\b", re.IGNORECASE)
DEBIT_HINT_RE = re.compile(r"\b(paid\s+to|sent\s+to|debited|withdrawal|spent|purchased|transfer\s+to)\b", re.IGNORECASE)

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


class _LlmTxn(BaseModel):
    date: date
    raw_narration: str = Field(min_length=1, max_length=300)
    amount: float = Field(gt=0)
    type: Literal["DEBIT", "CREDIT"]


class _LlmTxnList(BaseModel):
    transactions: list[_LlmTxn]


def parse_statement(content: bytes, filename: str, password: str | None = None) -> tuple[list[dict], list[str]]:
    """Returns (transactions, warnings). Raises ValueError / ScannedPdfError for unreadable files."""
    name = filename.lower()
    if name.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        for delim in (",", ";", "\t"):
            rows = list(csv.reader(io.StringIO(text), delimiter=delim))
            if _find_header(rows) is not None:
                return _rows_to_transactions(rows)
        rows = list(csv.reader(io.StringIO(text)))
        return _rows_to_transactions(rows)
    if name.endswith(".pdf"):
        return _parse_pdf(content, password)
    raise ValueError("Only .csv and .pdf statements are supported")


def _pdf_error_message(err: Exception, password: str | None) -> str:
    inner = err.args[0] if isinstance(err, PdfminerException) and err.args else err
    if isinstance(inner, PDFPasswordIncorrect):
        if password:
            return "Incorrect PDF password. Please check the password and try again."
        return "This PDF is password-protected. Please enter its password."
    if isinstance(inner, PDFEncryptionError):
        return "Could not open PDF: unsupported encryption or wrong password."
    return "Could not open PDF: wrong or missing password, or the file is damaged"


EMPTY_STATEMENT_PHRASES = (
    "no transactions found",
    "no transactions during",
    "no transaction history",
    "nil transactions",
)
STATEMENT_CONTEXT_RE = re.compile(
    r"\b(?:account|statement|balance|ifsc|debit|credit|withdrawal|deposit|transactions?)\b",
    re.IGNORECASE,
)


def _classify_zero_transaction_pdf(extracted_text: str) -> UnprocessableStatementError:
    """Classifies readable PDFs that yielded 0 transactions into actionable, PII-free 422 messages."""
    lowered = " ".join(extracted_text.lower().split())
    if any(phrase in lowered for phrase in EMPTY_STATEMENT_PHRASES) or (
        "opening balance" in lowered and "closing balance" in lowered
    ):
        return UnprocessableStatementError(
            "This looks like a valid bank statement, but it contains 0 transactions for the selected period.",
        )
    if not STATEMENT_CONTEXT_RE.search(lowered):
        return UnprocessableStatementError(
            "This PDF does not appear to be a bank or card statement. Please upload a bank statement (PDF/CSV) or use 'Paste bank SMS'.",
        )
    return UnprocessableStatementError(
        "We recognized this as a statement, but could not automatically extract the transaction rows. "
        "Try downloading the CSV version from your bank or using 'Paste bank SMS'.",
    )


def _parse_pdf(content: bytes, password: str | None) -> tuple[list[dict], list[str]]:
    try:
        pdf = pdfplumber.open(io.BytesIO(content), password=password or "")
        with pdf:
            layout_pages = [p.extract_text(layout=True) or "" for p in pdf.pages]
            plain_pages = [p.extract_text() or "" for p in pdf.pages]
            extracted_text = "\n".join(plain_pages).strip() or "\n".join(layout_pages).strip()

            # Tier 4 early check: scanned image PDF without selectable text.
            if sum(c.isalnum() for c in extracted_text) < 30:
                raise ScannedPdfError(
                    "This PDF appears to be a scanned image without selectable text. Please upload a digital PDF statement or CSV.",
                )

            # Tier 1: Flexible Table & Coordinate Word-Line Extraction (never fails on missing headers).
            if result := _tier1_extract(pdf):
                return result

            # Tier 2: Headerless Date-Anchor State Machine (1-3 line cards, yearless dates, whole/decimal INR).
            full_layout = "\n".join(layout_pages)
            full_plain = "\n".join(plain_pages)
            if result := (_tier2_date_anchor(full_layout) or _tier2_date_anchor(full_plain)):
                return result

            # Tier 3: Optional Local Ollama LLM Structured JSON Fallback.
            if result := _tier3_ollama_fallback(extracted_text):
                return result
    except UnprocessableStatementError:
        raise
    except Exception as e:  # pdfminer wraps PDFPasswordIncorrect / PDFEncryptionError in PdfminerException
        raise ValueError(_pdf_error_message(e, password)) from e

    # Tier 4: Smart classification when 0 transactions were extracted, with zero PII leakage.
    raise _classify_zero_transaction_pdf(extracted_text)


# --- Tier 1: Multi-table + coordinate word-line extraction ---

def _clean_table_rows(table: list[list[str | None]]) -> list[list[str]]:
    out: list[list[str]] = []
    for row in table or ():
        cleaned = [" ".join((cell or "").split()) for cell in row]
        if any(cleaned):
            out.append(cleaned)
    return out


def _extract_pdf_table_candidates(pdf, settings: dict | None) -> list[list[list[str]]]:
    per_table: list[list[list[str]]] = []
    combined: list[list[str]] = []
    for page in pdf.pages:
        tables = page.extract_tables(settings) if settings else page.extract_tables()
        for table in tables or ():
            cleaned = _clean_table_rows(table)
            if cleaned:
                per_table.append(cleaned)
                combined.extend(cleaned)
    if not per_table:
        return []
    candidates = [combined]
    for idx in range(len(per_table)):
        if _find_header(per_table[idx]) is not None:
            merged_from_here: list[list[str]] = []
            expected_cols = len(per_table[idx][0])
            for tbl in per_table[idx:]:
                if len(tbl[0]) == expected_cols or _find_header(tbl) is not None:
                    merged_from_here.extend(tbl)
            candidates.append(merged_from_here)
    return candidates


def _group_words_by_line(words: list[dict], y_tol: float = 3.5) -> list[list[dict]]:
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda x: (round(x["top"], 1), x["x0"])):
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= y_tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    for line in lines:
        line.sort(key=lambda x: x["x0"])
    return lines


def _cluster_line_cells(line: list[dict], gap: float = 8.0) -> list[tuple[float, float, str]]:
    cells: list[tuple[float, float, str]] = []
    for w in line:
        if cells and w["x0"] - cells[-1][1] <= gap:
            x0, _, text = cells[-1]
            cells[-1] = (x0, max(cells[-1][1], w["x1"]), f"{text} {w['text']}")
        else:
            cells.append((w["x0"], w["x1"], w["text"]))
    return cells


def _merge_header_cells(
    upper: list[tuple[float, float, str]],
    lower: list[tuple[float, float, str]],
) -> list[tuple[float, float, str]]:
    merged = list(upper)
    for nx0, nx1, ntxt in lower:
        overlap = next((j for j, (bx0, bx1, _) in enumerate(merged) if nx0 <= bx1 + 4 and bx0 <= nx1 + 4), None)
        if overlap is not None:
            bx0, bx1, btxt = merged[overlap]
            merged[overlap] = (min(bx0, nx0), max(bx1, nx1), f"{btxt} {ntxt}".strip())
        else:
            merged.append((nx0, nx1, ntxt))
    merged.sort(key=lambda c: c[0])
    return merged


def _bin_line_to_columns(line: list[dict], col_bounds: list[tuple[float, float]], narr_col: int | None) -> list[str]:
    binned = [""] * len(col_bounds)
    next_after_narr_x0 = col_bounds[narr_col + 1][0] if narr_col is not None and narr_col + 1 < len(col_bounds) else None
    narr_x0 = col_bounds[narr_col][0] if narr_col is not None else None

    for w in line:
        wx = (w["x0"] + w["x1"]) / 2
        if (
            narr_col is not None
            and narr_x0 is not None
            and next_after_narr_x0 is not None
            and narr_x0 - 6 <= w["x0"]
            and w["x1"] <= next_after_narr_x0 - 8
            and not _looks_like_money(w["text"])
        ):
            idx = narr_col
        else:
            idx = next((j for j, (bx0, bx1) in enumerate(col_bounds) if bx0 - 6 <= wx <= bx1 + 6), None)
            if idx is None:
                idx = min(
                    range(len(col_bounds)),
                    key=lambda j: min(
                        abs(w["x0"] - col_bounds[j][0]),
                        abs(w["x1"] - col_bounds[j][1]),
                        abs(wx - (col_bounds[j][0] + col_bounds[j][1]) / 2),
                    ),
                )
        binned[idx] = f"{binned[idx]} {w['text']}".strip() if binned[idx] else w["text"]
    return binned


def _extract_pdf_word_rows(pdf, gap: float = 8.0, y_tol: float = 3.5) -> list[list[str]]:
    page_lines = [_group_words_by_line(page.extract_words() or [], y_tol=y_tol) for page in pdf.pages]
    page_cells = [[_cluster_line_cells(line, gap=gap) for line in lines] for lines in page_lines]

    header_hits: list[tuple[int, int, list[tuple[float, float]], int | None, list[str]]] = []
    for p_idx, line_cells in enumerate(page_cells):
        for i, cells in enumerate(line_cells):
            texts = [c[2] for c in cells]
            if cols := _map_columns(texts):
                header_hits.append((p_idx, i + 1, [(c[0], c[1]) for c in cells], cols.get("narration"), texts))
            if i + 1 < len(line_cells):
                merged2 = _merge_header_cells(cells, line_cells[i + 1])
                texts2 = [m[2] for m in merged2]
                if len(texts2) >= 3 and (cols := _map_columns(texts2)):
                    header_hits.append((p_idx, i + 2, [(m[0], m[1]) for m in merged2], cols.get("narration"), texts2))
            if i + 2 < len(line_cells):
                merged3 = _merge_header_cells(_merge_header_cells(cells, line_cells[i + 1]), line_cells[i + 2])
                texts3 = [m[2] for m in merged3]
                if len(texts3) >= 3 and (cols := _map_columns(texts3)):
                    header_hits.append((p_idx, i + 3, [(m[0], m[1]) for m in merged3], cols.get("narration"), texts3))

    for p_start, row_start, col_bounds, narr_col, header_texts in header_hits:
        rows: list[list[str]] = [header_texts]
        for p_idx in range(p_start, len(page_lines)):
            s_idx = row_start if p_idx == p_start else 0
            for line in page_lines[p_idx][s_idx:]:
                binned = _bin_line_to_columns(line, col_bounds, narr_col)
                if any(binned):
                    rows.append(binned)
        try:
            txns, warnings = _rows_to_transactions(rows)
            if txns:
                return rows
            if warnings:
                continue
        except ValueError:
            continue
    return []


def _tier1_extract(pdf) -> tuple[list[dict], list[str]] | None:
    strategies: list[dict | None] = [
        None,
        {"vertical_strategy": "text", "horizontal_strategy": "text"},
        {"vertical_strategy": "lines", "horizontal_strategy": "text"},
        {"vertical_strategy": "text", "horizontal_strategy": "lines"},
    ]
    for settings in strategies:
        for candidate in _extract_pdf_table_candidates(pdf, settings):
            if _find_header(candidate) is not None:
                try:
                    txns, warnings = _rows_to_transactions(candidate)
                    if txns:
                        return txns, warnings
                except ValueError:
                    pass

    for gap, y_tol in ((8.0, 3.5), (4.0, 3.5), (12.0, 3.5), (6.0, 4.5)):
        word_rows = _extract_pdf_word_rows(pdf, gap=gap, y_tol=y_tol)
        if word_rows:
            try:
                txns, warnings = _rows_to_transactions(word_rows)
                if txns:
                    return txns, warnings
            except ValueError:
                pass
    return None


# --- Tier 2: Headerless Date-Anchor State Machine ---

def _infer_statement_year(text: str) -> int:
    if m := re.search(r"(?:20\d{2}|'\d{2})\b", text):
        raw = m.group(0).lstrip("'")
        return int(raw) if len(raw) == 4 else 2000 + int(raw)
    return date.today().year


def _find_line_date(line: str, default_year: int) -> tuple[date, tuple[int, int]] | None:
    if DATE_RANGE_RE.search(line):
        return None
    if (m := FULL_DATE_RE.search(line)) and (parsed := _parse_date(m.group(0))):
        return parsed, m.span()
    if (m := YEARLESS_DATE_RE.search(line)) and (parsed := _parse_date_with_year(m.group(1), default_year)):
        return parsed, m.span()
    return None


def _extract_block_amounts(block_text: str) -> list[tuple[float, str, str]]:
    """Extracts (value, sign_or_drcr, matched_substring) monetary amounts, ignoring bare IDs/years."""
    found: list[tuple[float, str, str]] = []
    for m in AMOUNT_TOKEN_RE.finditer(block_text):
        sign, curr, whole, frac, drcr = m.groups()
        has_comma = "," in whole
        has_decimal = frac is not None
        has_currency = bool(curr)
        has_flag = bool(sign or drcr)
        # Skip bare integers (years like 2026, UPI ref numbers, dates) unless marked as currency/decimal/comma.
        if not (has_currency or has_decimal or has_comma or has_flag):
            continue
        if not has_currency and not has_decimal and len(whole.replace(",", "")) >= 6:
            continue
        val_str = whole.replace(",", "") + (f".{frac}" if frac else "")
        val = float(val_str)
        if val <= 0:
            continue
        tag = ""
        if drcr:
            tag = "CR" if "cr" in drcr.lower() else "DR"
        elif sign:
            tag = "CR" if "+" in sign else "DR"
        found.append((val, tag, m.group(0).strip()))
    return found


def _tier2_date_anchor(text: str) -> tuple[list[dict], list[str]] | None:
    if not text.strip():
        return None
    default_year = _infer_statement_year(text)
    lines = [" ".join(ln.split()) for ln in text.splitlines()]

    # Group each dated line + up to 3 non-date continuation lines into a transaction block.
    blocks: list[tuple[date, list[str]]] = []
    cur_date: date | None = None
    cur_lines: list[str] = []

    def _flush():
        nonlocal cur_date, cur_lines
        if cur_date is not None and cur_lines:
            blocks.append((cur_date, cur_lines))
        cur_date = None
        cur_lines = []

    for line in lines:
        if not line or FOOTER_ROW.match(line) or BANNER_SKIP_RE.match(line):
            _flush()
            continue
        hit = _find_line_date(line, default_year)
        if hit:
            _flush()
            d, span = hit
            cleaned_line = (line[:span[0]] + " " + line[span[1]:]).strip()
            cur_date = d
            cur_lines = [cleaned_line] if cleaned_line else []
        elif cur_date is not None and len(cur_lines) < 4:
            cur_lines.append(line)
        else:
            _flush()
    _flush()

    raw_txns: list[tuple[date, str, float, str, float | None]] = []
    for d, blk_lines in blocks:
        blk_text = " ".join(blk_lines).strip()
        amounts = _extract_block_amounts(blk_text)
        if not amounts:
            continue
        amt, tag, amt_raw = amounts[0]
        balance = amounts[1][0] if len(amounts) >= 2 else None

        # Strip matched amount tokens (and any trailing balance token) from narration text.
        narr = blk_text.replace(amt_raw, " ", 1)
        if balance is not None:
            narr = narr.replace(amounts[1][2], " ", 1)
        narr = " ".join(re.sub(r"^[\s|•\-:]+|[\s|•\-:]+$", "", narr).split())
        if not narr:
            narr = "Bank Transaction"

        if not tag:
            if CREDIT_HINT_RE.search(blk_text) and not DEBIT_HINT_RE.search(blk_text):
                tag = "CR"
            else:
                tag = "DR"
        txn_type = "CREDIT" if tag == "CR" else "DEBIT"
        raw_txns.append((d, narr, amt, txn_type, balance))

    if not raw_txns:
        return None
    return _finalize_transactions(raw_txns), []


# --- Tier 3: Optional Local Ollama LLM Structured JSON Fallback ---

def _tier3_ollama_fallback(text: str) -> tuple[list[dict], list[str]] | None:
    model_name = os.getenv("OLLAMA_MODEL", "").strip()
    if not model_name or not text.strip():
        return None
    url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/") + "/chat/completions"
    prompt = (
        "Extract bank transactions from this statement text. Return JSON matching the schema with "
        "date (YYYY-MM-DD), raw_narration, amount (positive number), and type (DEBIT or CREDIT)."
    )
    schema = _LlmTxnList.model_json_schema()
    extracted: list[tuple[date, str, float, str, float | None]] = []

    for start in range(0, len(text), 3000):
        chunk = text[start:start + 3000]
        try:
            res = httpx.post(
                url,
                timeout=httpx.Timeout(30.0, connect=2.0),
                json={
                    "model": model_name,
                    "temperature": 0,
                    "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": chunk}],
                    "response_format": {"type": "json_schema", "json_schema": {"name": "transactions", "schema": schema}},
                },
            )
            res.raise_for_status()
            content = res.json()["choices"][0]["message"]["content"].split("</think>")[-1]
            parsed = json.loads(content)
            items = _LlmTxnList.model_validate({"transactions": parsed} if isinstance(parsed, list) else parsed)
            for item in items.transactions:
                extracted.append((item.date, " ".join(item.raw_narration.split()), round(float(item.amount), 2), item.type, None))
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, ValidationError):
            continue

    if not extracted:
        return None
    return _finalize_transactions(extracted), []


# --- Shared Column Mapping & Finalization ---

def _looks_like_money(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    if not re.match(r"^[+-]?\s*(?:rs\.?|inr|₹)?\s*[\d,]+(?:\.\d{1,2})?\s*(?:cr\.?|dr\.?|\(cr\)|\(dr\))?$", t, re.IGNORECASE):
        return False
    digits_only = re.sub(r"\D", "", t)
    return not (t.isdigit() and len(digits_only) >= 7)


def _key(header: str) -> str:
    return re.sub(r"[^a-z]", "", " ".join(str(header).split()).lower())


def _words(header: str) -> list[str]:
    return re.findall(r"[a-z]+", " ".join(str(header).split()).lower())


def _alias_matches(key: str, words: list[str], alias: str) -> bool:
    if key == alias or alias in words:
        return True
    if len(alias) >= 4 and key.startswith(alias):
        return True
    return bool(alias in ("dr", "cr") and re.match(rf"^{alias}(?:amt|amount|inr|rs)?$", key))


def _map_columns(header: list[str]) -> dict[str, int] | None:
    keys = [_key(h) for h in header]
    word_lists = [_words(h) for h in header]
    found: dict[str, int] = {}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            idx = next(
                (i for i, (k, w) in enumerate(zip(keys, word_lists, strict=True)) if i not in found.values() and _alias_matches(k, w, alias)),
                None,
            )
            if idx is not None:
                found[field] = idx
                break
    has_split = all(f in found for f in ("date", "narration", "withdrawal", "deposit"))
    has_single = all(f in found for f in ("date", "narration", "amount"))
    return found if (has_split or has_single) else None


def _repair_split_row(row: list[str]) -> tuple[list[str], list[int]]:
    repaired: list[str] = []
    merged_at: list[int] = []
    for idx, cell in enumerate(row):
        text = cell.strip()
        if repaired and text and repaired[-1] and repaired[-1][-1].isalpha() and text[0].islower():
            repaired[-1] = f"{repaired[-1]}{text}"
            merged_at.append(idx)
        else:
            repaired.append(text)
    return repaired, merged_at


def _apply_merge_indices(rows: list[list[str]], merged_at: list[int]) -> list[list[str]]:
    if not merged_at:
        return rows
    merge_set = set(merged_at)
    out: list[list[str]] = []
    for r in rows:
        rebuilt: list[str] = []
        for idx, cell in enumerate(r):
            if idx in merge_set and rebuilt:
                rebuilt[-1] = (
                    f"{rebuilt[-1]}{cell}"
                    if (rebuilt[-1] and cell and rebuilt[-1][-1].isalpha() and cell[0].islower())
                    else f"{rebuilt[-1]} {cell}".strip()
                )
            else:
                rebuilt.append(cell)
        out.append(rebuilt)
    return out


def _find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    for i, r in enumerate(rows):
        repaired, merged_at = _repair_split_row(r)
        if merged_at and (cols := _map_columns(repaired)):
            return i, cols
        if cols := _map_columns(r):
            return i, cols
        if i + 1 < len(rows) and len(r) == len(rows[i + 1]):
            merged = [f"{a or ''} {b or ''}".strip() for a, b in zip(r, rows[i + 1], strict=True)]
            if cols := _map_columns(merged):
                return i + 1, cols
        if i + 2 < len(rows) and len(r) == len(rows[i + 1]) == len(rows[i + 2]):
            merged3 = [f"{a or ''} {b or ''} {c or ''}".strip() for a, b, c in zip(r, rows[i + 1], rows[i + 2], strict=True)]
            if cols := _map_columns(merged3):
                return i + 2, cols
    return None


def _is_footer_or_summary(row_dict: dict[str, str]) -> bool:
    for val in (row_dict.get("date", ""), row_dict.get("narration", "")):
        if val and FOOTER_ROW.match(val.strip()):
            return True
    return False


def _finalize_transactions(raw_items: list[tuple[date, str, float, str, float | None]]) -> list[dict]:
    transactions: list[dict] = []
    seen: Counter = Counter()
    for d, narration, amount, txn_type, balance in raw_items:
        mode = payment_mode(narration)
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
    return transactions


def _rows_to_transactions(rows: list[list[str]]) -> tuple[list[dict], list[str]]:
    found_header = _find_header(rows)
    if found_header is None:
        raise ValueError("Could not find a header row with Date, Narration, Withdrawal and Deposit columns")
    header_at, cols = found_header
    repaired, merged_at = _repair_split_row(rows[header_at])
    if merged_at and (repaired_cols := _map_columns(repaired)):
        rows = _apply_merge_indices(rows, merged_at)
        cols = repaired_cols
    single_amount_mode = "withdrawal" not in cols or "deposit" not in cols

    def cell(row, field):
        i = cols.get(field)
        return row[i].strip() if i is not None and i < len(row) and row[i] else ""

    raw = []
    for row in rows[header_at + 1:]:
        if _map_columns(row) is not None:
            continue
        r = {f: cell(row, f) for f in cols}
        if _is_footer_or_summary(r):
            continue
        if not r["date"]:
            has_amt = bool(r.get("amount") or r.get("withdrawal") or r.get("deposit"))
            if raw and r["narration"] and not has_amt:
                raw[-1]["narration"] += " " + r["narration"]
            continue
        raw.append(r)

    parsed_items: list[tuple[date, str, float, str, float | None]] = []
    warnings: list[str] = []
    for r in raw:
        d = _parse_date(r["date"])
        if d is None:
            if _map_columns(list(r.values())) is None and not _is_footer_or_summary(r):
                warnings.append(f"Skipped row with unreadable date: {r['date']!r} {r['narration'][:40]!r}")
            continue
        try:
            if single_amount_mode:
                withdrawal, deposit = _parse_single_amount(r.get("amount", ""), r.get("drcr", ""))
            else:
                withdrawal, deposit = _parse_amount(r["withdrawal"]), _parse_amount(r["deposit"])
            balance = _parse_amount(r["balance"]) if r.get("balance") else None
        except ValueError:
            warnings.append(f"Skipped row with unreadable amount on {d}: {r['narration'][:40]!r}")
            continue
        if not withdrawal and not deposit:
            warnings.append(f"Skipped zero-amount row on {d}: {r['narration'][:40]!r}")
            continue
        narration = " ".join(r["narration"].split())
        txn_type, amount = ("DEBIT", withdrawal) if withdrawal else ("CREDIT", deposit)
        parsed_items.append((d, narration, amount, txn_type, balance))
    return _finalize_transactions(parsed_items), warnings


def _normalize_date_str(text: str) -> str:
    cleaned = " ".join(str(text).replace("\u2019", "'").replace("`", "'").split())
    cleaned = re.sub(r"[\s,]+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"'(\d{2})\b", r"\1", cleaned).replace(",", " ")
    return " ".join(cleaned.split())


def _parse_date(text: str) -> date | None:
    cleaned = _normalize_date_str(text)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            pass
    return None


def _parse_date_with_year(text: str, year: int) -> date | None:
    cleaned = _normalize_date_str(text)
    for fmt in YEARLESS_DATE_FORMATS:
        try:
            return datetime.strptime(f"{cleaned} {year}", f"{fmt} %Y").date()
        except ValueError:
            pass
    return None


def _parse_single_amount(amount_text: str, drcr_text: str) -> tuple[float, float]:
    val = _parse_amount(amount_text)
    if not val:
        return 0.0, 0.0
    flag = (drcr_text or "").strip().lower()
    is_credit = bool(
        re.search(r"\b(cr|credit)\b", flag)
        or re.search(r"(?:\bcr\b|\(cr\))$", amount_text.strip(), re.IGNORECASE)
        or amount_text.strip().startswith("+")
    )
    is_debit = bool(
        re.search(r"\b(dr|debit)\b", flag)
        or re.search(r"(?:\bdr\b|\(dr\))$", amount_text.strip(), re.IGNORECASE)
        or amount_text.strip().startswith("-")
    )
    if is_credit and not is_debit:
        return 0.0, val
    return val, 0.0


def _parse_amount(text: str) -> float:
    cleaned = text.strip()
    if cleaned.lower() in ("", "-", "--", "nil", "na", "n/a"):
        return 0.0
    t = re.sub(r"(?i)(inr|rs\.?|₹|,|\s|\(cr\)|\(dr\)|cr\.?$|dr\.?$)", "", cleaned)
    return abs(float(t)) if t not in ("", "-", "+") else 0.0


def payment_mode(narration: str) -> str:
    upper = narration.upper()
    return next((mode for mode, pattern in PAYMENT_MODES if re.search(pattern, upper)), "OTHER")


def clean_merchant(narration: str, mode: str) -> str:
    text = narration.upper()
    if mode == "ATM":
        return "ATM Cash"
    brand = match_brand(narration)
    if brand:
        return brand.name
    if mode == "CARD":
        name = CARD_MASK.sub("", re.sub(r"^\S+\s+", "", text))
    else:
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
        and sum(c.isdigit() for c in token) < 4
    )
