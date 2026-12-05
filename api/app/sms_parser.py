"""Parse pasted Indian bank / UPI SMS alerts (HDFC, SBI, ICICI, Axis and similar wording) into the same
transaction shape as parser.parse_statement, so they go through the same categorizer, anomaly detector
and import_statement().

Banks word alerts differently, so this reads the parts every alert has rather than one template per bank:
direction (debited/credited...), amount, date, counterparty (VPA, "to X", "at X", "from X"), reference and
balance. Each alert becomes a statement-style narration such as "UPI/418293841/SWIGGY/OKICICI", which is
the format the categorizer was trained on. Messages that aren't debit/credit alerts (OTPs, offers) are
skipped with a warning, never guessed.
"""

import re
from collections import Counter
from datetime import date, datetime

from app.parser import DATE_FORMATS, clean_merchant, payment_mode

MAX_MESSAGES = 200
AMOUNT = r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)"
NON_ALERT = re.compile(r"\b(otp|one[\s-]?time\s+password|verification\s+code|do\s+not\s+share)\b", re.IGNORECASE)
DIRECTION = re.compile(
    r"(?:"
    r"\b(debited|spent|sent|paid|withdrawn|deducted|purchase|charged|credited|received|deposited|refunded)\b"
    r"|\b(?:has|had|with|a|is|was)\s+(debit|credit)\b(?!\s*(?:card|limit|lmt|score|line)\b)"
    r"|\b(debit|credit)\s+(?:of|for|by|alert|in|to|from)\b"
    r"|\b(dr|cr)\b(?=\s+(?:from|to|in|by|with|of|for)\b)"
    r")",
    re.IGNORECASE,
)
CREDIT_WORDS = {"credited", "received", "deposited", "refunded", "credit", "cr"}
BALANCE = re.compile(r"(?:avl|avbl|available)\.?\s*bal(?:ance)?\.?\s*(?:is\s*)?[:\-]?\s*" + AMOUNT, re.IGNORECASE)
NUMERIC_DATE = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b")
NAMED_DATE = re.compile(r"\b(\d{1,2})[- ]?([a-z]{3})[- ,]?(\d{2,4})\b", re.IGNORECASE)
REF = re.compile(
    r"(?:ref(?:erence)?\.?\s*(?:no|number)?|refno|rrn|upi)[\s:.#-]*([a-z]{0,6}\d{6,})"
    r"|upi/(?:p2[ma]|drc|dr|cr)/([a-z0-9]{4,})",
    re.IGNORECASE,
)
VPA = re.compile(r"\b([a-z0-9][a-z0-9._\-]*)@([a-z][a-z0-9]*)\b", re.IGNORECASE)
STOP = r"(?=\s+(?:on|ref|refno|upi|via|not|avl|avbl|bal|info|txn|dt|date|-)\b|\s*[.,;(]|\s*$)"
SLASH_STOP = r"(?=/|\s+(?:on|of|for|ref|refno|upi|via|not|avl|avbl|bal|info|txn|dt|date|-)\b|\s*[.,;(]|\s*$)"
# Where the counterparty sits, most specific first. Each captures the name.
PAYEE_PATTERNS = [
    re.compile(r"upi/(?:p2[ma]|drc|dr|cr)/[a-z0-9]+/([^/\s][^/]*?)" + SLASH_STOP, re.IGNORECASE),
    re.compile(r";\s*([a-z0-9&.' ]+?)\s+credited", re.IGNORECASE),  # ICICI: debited for Rs 450.00 on 04-Dec-26; SWIGGY credited
    re.compile(r"\bat\s+([a-z0-9&.'* ]+?)" + STOP, re.IGNORECASE),  # card: Spent Rs.1299 at AMAZON on ...
    re.compile(r"\bist\s+([a-z0-9&.'* ]+?)(?=\s+avl|\s*$)", re.IGNORECASE),  # Axis card: 18:22:10 IST AMAZON Avl Limit
    re.compile(r"\b(?:trf\s+)?to\s+(?!a/?c\b|acc|acct|your\b|you\b)([a-z0-9&.' ]+?)" + STOP, re.IGNORECASE),
    re.compile(r"\btowards\s+(?!a/?c\b|acc|acct|your\b)([a-z0-9&.' ]+?)" + STOP, re.IGNORECASE),
    re.compile(r"\bfrom\s+(?!a/?c\b|acc|acct|your\b)([a-z0-9&.' ]+?)" + STOP, re.IGNORECASE),
]


def split_messages(text: str) -> list[str]:
    """Blank lines separate messages when there are any; otherwise each line is one message."""
    text = text.replace("\r\n", "\n").strip()
    chunks = re.split(r"\n\s*\n", text) if re.search(r"\n\s*\n", text) else text.split("\n")
    return [" ".join(c.split()) for c in chunks if c.strip()]


def parse_sms(text: str) -> tuple[list[dict], list[str]]:
    """Returns (transactions, warnings) like parse_statement. Raises ValueError if nothing could be read."""
    messages = split_messages(text)
    if not messages:
        raise ValueError("Paste at least one bank SMS alert")
    if len(messages) > MAX_MESSAGES:
        raise ValueError(f"Paste at most {MAX_MESSAGES} messages at a time")
    transactions, warnings, seen = [], [], Counter()
    for sms in messages:
        txn = parse_one(sms)
        if isinstance(txn, str):
            warnings.append(f"Skipped ({txn}): {sms[:60]!r}")
            continue
        key = (txn["txn_date"], txn["raw_narration"], txn["txn_type"], txn["amount"], txn["balance"])
        seen[key] += 1
        transactions.append({**txn, "occurrence_index": seen[key]})
    # Fallback: a single wrapped SMS pasted without blank lines won't match line-by-line.
    if not transactions and len(messages) > 1 and not re.search(r"\n\s*\n", text.strip()):
        joined = " ".join(messages)
        txn = parse_one(joined)
        if not isinstance(txn, str):
            return [{**txn, "occurrence_index": 1}], []
    return transactions, warnings


def parse_one(sms: str) -> dict | str:
    """One alert -> a transaction dict, or a short reason why it isn't one."""
    if NON_ALERT.search(sms):
        return "not a debit or credit alert"
    direction = DIRECTION.search(sms)
    if not direction:
        return "not a debit or credit alert"
    dir_word = next(g for g in direction.groups() if g).lower()
    txn_type = "CREDIT" if dir_word in CREDIT_WORDS else "DEBIT"
    amount = _amount(sms)
    if not amount:
        return "no amount"
    txn_date = _date(sms)
    if not txn_date:
        return "no date"
    balance = BALANCE.search(sms)
    ref = REF.search(sms)
    narration = _narration(sms, next(g for g in ref.groups() if g) if ref else "")
    mode = payment_mode(narration)
    return {
        "txn_date": txn_date,
        "raw_narration": narration,
        "clean_merchant": clean_merchant(narration, mode),
        "payment_mode": mode,
        "txn_type": txn_type,
        "amount": amount,
        "balance": _number(balance.group(1)) if balance else None,
    }


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def _amount(sms: str) -> float | None:
    for m in re.finditer(AMOUNT, sms, re.IGNORECASE):
        before = sms[max(0, m.start() - 25):m.start()].lower()
        if not re.search(r"bal|limit|lmt", before) and _number(m.group(1)) > 0:
            return _number(m.group(1))
    m = re.search(
        r"\b(?:debited|credited|debit|credit)\s+(?:by|for|with|of)\s+(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d{1,2})?)",
        sms,
        re.IGNORECASE,
    )  # SBI: debited by 450.0
    return _number(m.group(1)) if m and _number(m.group(1)) > 0 else None


def _date(sms: str) -> date | None:
    candidates = [f"{d}-{m}-{y}" for d, m, y in NUMERIC_DATE.findall(sms)]
    candidates += [f"{d}{mon.title()}{y}" for d, mon, y in NAMED_DATE.findall(sms)]
    for text in candidates:
        for fmt in [*DATE_FORMATS, "%d%b%y", "%d%b%Y"]:
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                pass
    return None


def _narration(sms: str, ref: str) -> str:
    """A statement-style narration the categorizer and merchant cleaner already understand."""
    lower = sms.lower()
    vpa = VPA.search(sms) if re.search(r"\b(upi|vpa)\b", lower) else None
    payee = vpa.group(1) if vpa else next((m.group(1) for p in PAYEE_PATTERNS if (m := p.search(sms))), "")
    payee = re.sub(r"[^A-Z0-9&.' ]", " ", re.sub(r"(?i)\bsal(ary)?\b.*", "", payee).upper())
    payee = " ".join(payee.replace(".", " ").split())[:40] or "UNKNOWN"
    salary = "-SALARY" if re.search(r"\bsal(ary)?\b", lower) else ""
    if re.search(r"\b(atm|cash\s+withdrawal|withdrawn)\b", lower):
        return f"ATM CASH WDL {ref}".strip()
    if vpa or re.search(r"\bupi\b", lower):
        handle = f"/{vpa.group(2).upper()}" if vpa else ""
        return f"UPI/{ref or 0}/{payee}{handle}{salary}"
    for mode in ("NEFT", "IMPS", "RTGS"):
        if re.search(rf"\b{mode}\b", sms, re.IGNORECASE):
            return f"{mode}-{ref or 0}-{payee}{salary}"
    if re.search(r"\b(card|spent|pos)\b", lower):
        return f"POS {payee}"
    return f"{payee}{salary}"
