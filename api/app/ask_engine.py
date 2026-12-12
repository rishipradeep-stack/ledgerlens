"""Ask Your Money: fixed rules, no AI model, so an answer is either exact or refused.

Every word of the question must be understood (a period, a merchant from your own data, a category, or a
known keyword). One unknown word and nothing is answered: guessing is how totals go quietly wrong.
"""

import calendar
import difflib
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal

from app.ml.training_data import CATEGORIES

EXAMPLES = "Try: \"How much did I spend on Swiggy last month?\", \"Top 5 merchants\", \"Spending by category in March\"."
MONTHS = {name.lower(): i for names in (calendar.month_name, calendar.month_abbr) for i, name in enumerate(names) if i}
CATEGORY_WORDS = {
    **{c.lower(): c for c in CATEGORIES},
    "food": "Food & Dining", "dining": "Food & Dining", "travel": "Travel & Commute", "commute": "Travel & Commute",
    "shopping": "Shopping", "bills": "Bills & Utilities", "utilities": "Bills & Utilities",
    "transfers": "Transfers & UPI", "salary": "Salary & Income", "subscriptions": "Subscriptions",
}
# keyword -> what it asks for; phrases are matched before single words
KEYWORDS = {
    "how many": "count", "number of": "count", "count": "count", "average": "average",
    "by category": "by_category", "category breakdown": "by_category", "categories": "by_category",
    "merchants": "by_merchant", "merchant": "by_merchant", "top": "top",
    "largest": "largest", "biggest": "largest", "highest": "largest",
    "anomalies": "flagged", "anomaly": "flagged", "unusual": "flagged", "flagged": "flagged",
    "spend": "DEBIT", "spent": "DEBIT", "spending": "DEBIT", "paid": "DEBIT", "pay": "DEBIT", "expenses": "DEBIT",
    "expense": "DEBIT", "debits": "DEBIT", "income": "CREDIT", "received": "CREDIT", "earned": "CREDIT",
    "earn": "CREDIT", "credits": "CREDIT",
}
FILLER = {
    "a", "all", "amount", "and", "are", "at", "by", "did", "do", "does", "for", "from", "give", "have", "how", "i", "in", "is",
    "list", "me", "money", "much", "my", "of", "on", "or", "please", "show", "so", "far", "the", "to", "total",
    "transaction", "transactions", "was", "were", "what", "category", "time",
}
# everyday words -> the merchants they mean, matched as whole words in the user's merchant names
GROUPS = {
    phrase: brands
    for phrases, brands in [
        (("grocery shopping", "groceries", "grocery"), ("bigbasket", "blinkit", "zepto", "dmart", "jiomart", "instamart")),
        (("food delivery",), ("swiggy", "zomato")),
        (("cabs", "cab", "taxi"), ("uber", "ola", "rapido")),
        (("fuel", "petrol"), ("indian oil", "iocl", "hpcl", "bharat petroleum", "bpcl", "shell")),
    ]
    for phrase in phrases
}
# words one typo away from a known one that would change the meaning; so would any un-/non- word
NEVER_CORRECT = {"least", "debt", "expensive", "over", "under", "above", "below", "except", "without", "before", "after"}


def inr(amount: float) -> str:
    """12345678.5 -> '₹1,23,45,678.50' (Indian digit grouping)."""
    whole, paise = f"{abs(amount):.2f}".split(".")
    head = re.sub(r"\B(?=(\d{2})+$)", ",", whole[:-3])
    return f"{'-' if amount < 0 else ''}₹{head + ',' if head else ''}{whole[-3:]}.{paise}"


class NotUnderstood(ValueError):
    pass


def _take(text: str, phrase: str) -> tuple[bool, str]:
    text, n = re.subn(rf"(?<![\w&]){re.escape(phrase)}(?![\w&])", " ", text)
    return n > 0, text


def _period(text: str, ref: date) -> tuple[date | None, date | None, str, str]:
    """(start, end, label, question without the period). "This month" is the month of `ref`."""
    found: list[tuple[date, date, str]] = []

    def month(y: int, m: int):
        found.append((date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), f"{calendar.month_abbr[m]} {y}"))

    def cut(pattern, handle):
        nonlocal text
        for match in list(re.finditer(pattern, text)):
            handle(match)
        text = re.sub(pattern, " ", text)

    prev = ref.replace(day=1) - timedelta(days=1)
    cut(r"\bthis month\b", lambda _: month(ref.year, ref.month))
    cut(r"\blast month\b", lambda _: month(prev.year, prev.month))
    cut(r"\bthis year\b", lambda _: found.append((date(ref.year, 1, 1), date(ref.year, 12, 31), str(ref.year))))
    cut(r"\blast year\b", lambda _: found.append((date(ref.year - 1, 1, 1), date(ref.year - 1, 12, 31), str(ref.year - 1))))
    cut(r"\b(?:last|past) (\d{1,3}) days?\b",
        lambda m: found.append((ref - timedelta(days=max(int(m[1]), 1) - 1), ref, f"the {m[1]} days to {ref:%d %b %Y}")))
    names = "|".join(n for n in sorted(MONTHS, key=len, reverse=True) if n != "may")
    # "may" is also a verb, so it only counts as a month after "in"/"for" or before a year
    cut(rf"\b({names}|(?<=in )may|(?<=for )may|may(?= 20\d\d))\b(?: (20\d\d))?",
        lambda m: month(int(m[2]) if m[2] else ref.year - (MONTHS[m[1]] > ref.month), MONTHS[m[1]]))
    if len(found) > 1:
        raise NotUnderstood("Ask about one period at a time.")
    return (*found[0], text) if found else (None, None, "all time", text)


def _clean(text: str) -> str:
    return " ".join(re.sub(r"[?!,.\"]", " ", text.lower()).split())


def _correct(text: str, merchants: list[str]) -> tuple[str, list[str]]:
    """Fix near-miss spellings against the words this module knows, and say what was assumed."""
    phrases = [*KEYWORDS, *CATEGORY_WORDS, *GROUPS, *MONTHS, *FILLER, *map(_clean, merchants)]
    vocab = {w for p in phrases for w in p.split()} | {"this", "last", "past", "month", "year", "days", "top"}
    words, assumed = text.split(), []
    for i, w in enumerate(words):
        if len(w) < 4 or not w.isalpha() or w in vocab or w in NEVER_CORRECT or w.startswith(("un", "non")):
            continue
        if close := difflib.get_close_matches(w, sorted(vocab), n=1, cutoff=0.8):
            assumed.append(f'"{w}" as "{close[0]}"')
            words[i] = close[0]
    return " ".join(words), assumed


def parse(question: str, merchants: list[str], ref: date) -> dict:
    """The question as filters and an operation. Raises NotUnderstood rather than ignoring any word."""
    text, assumed = _correct(_clean(question), merchants)
    start, end, period, text = _period(text, ref)
    named = []
    for m in sorted(set(merchants), key=len, reverse=True):
        hit, text = _take(text, _clean(m))
        if hit:
            named.append(m)
    for phrase in sorted(GROUPS, key=len, reverse=True):
        hit, text = _take(text, phrase)
        if hit:
            found = [m for m in sorted(set(merchants)) if any(re.search(rf"\b{b}(?:cabs)?\b", m.lower()) for b in GROUPS[phrase])]
            if not found:
                raise NotUnderstood(f"I don't see any {phrase} merchants in your transactions.")
            named += [m for m in found if m not in named]
    ops, limit, categories = set(), None, set()
    if m := re.search(r"\btop (\d{1,2})\b", text):
        limit, text = int(m[1]), text.replace(m[0], "top")
        if not limit:
            raise NotUnderstood("Top 0 would be an empty list. Try \"Top 5 merchants\".")
    for phrase in sorted(KEYWORDS, key=len, reverse=True):
        hit, text = _take(text, phrase)
        if hit:
            ops.add(KEYWORDS[phrase])
    for phrase in sorted(CATEGORY_WORDS, key=len, reverse=True):
        hit, text = _take(text, phrase)
        if hit:
            categories.add(CATEGORY_WORDS[phrase])
    unknown = [w for w in text.split() if w not in FILLER]
    if unknown:
        raise NotUnderstood(f"I don't understand \"{' '.join(unknown)}\", so I won't guess. {EXAMPLES}")
    if not (ops or named or categories):
        raise NotUnderstood(f"I couldn't tell what to count. {EXAMPLES}")
    if {"DEBIT", "CREDIT"} <= ops:
        raise NotUnderstood("Ask about spending or income, one at a time.")
    shapes = ops & {"count", "average", "by_category", "by_merchant", "largest", "flagged"}
    if len(shapes) > 1 and shapes != {"count", "flagged"}:
        raise NotUnderstood(f"Ask one thing at a time. {EXAMPLES}")
    if "top" in ops and "by_merchant" not in ops and "largest" not in ops:
        raise NotUnderstood(f"Top what? {EXAMPLES}")
    income = "DEBIT" not in ops and ("CREDIT" in ops or categories == {"Salary & Income"})
    return {
        "start": start, "end": end, "period": period, "merchants": named, "categories": categories,
        "ops": ops, "limit": limit, "assumed": assumed, "txn_type": "CREDIT" if income else "DEBIT",
    }


def suggestions(merchants: list[str], ref: date) -> list[str]:
    """Ready-made questions for the user's own data. Only ones parse() accepts are returned."""
    top = [m for m, _ in Counter(m for m in merchants if m != "Unknown").most_common(30)]  # keeps the list short enough to scroll
    asks = [
        "How much did I spend this month?", "How much did I spend last month?", "What is my income?",
        "Spending by category", "Spending by category last month", "Top 5 merchants", "Largest spend this month",
        "How many transactions this month?", "Show all flagged anomalies",
        *(f"How much did I spend on {c}?" for c in CATEGORIES if c != "Salary & Income"),
        *(f"How much did I spend on {g}?" for g in ("groceries", "food delivery", "cab", "fuel")),
        *(f"How much did I spend on {m}?" for m in top),
        *(f"How many transactions at {m}?" for m in top),
    ]

    def understood(question: str) -> bool:
        try:
            parse(question, merchants, ref)
        except NotUnderstood:
            return False
        return True

    return [a for a in asks if understood(a)]


def closest(question: str, options: list[str], n: int = 3) -> list[str]:
    """The options sharing the most words with a question that wasn't understood, typos allowed."""
    words = [w for w in _clean(question).split() if len(w) >= 3 and w not in FILLER]

    def score(option: str) -> int:
        theirs = _clean(option).split()
        return sum(bool(difflib.get_close_matches(w, theirs, n=1, cutoff=0.75)) for w in words)

    return sorted(options, key=score, reverse=True)[:n]  # stable: no match leaves the general ones first


def answer(q: dict, rows: list[dict]) -> dict:
    """rows: the user's transactions inside q's period. All arithmetic is exact decimal."""
    ops = q["ops"]
    flagged = "flagged" in ops
    # anomalies and counts cover money in and out unless one was asked for
    both = bool(ops & {"flagged", "count"}) and not ops & {"DEBIT", "CREDIT"}
    picked = [
        r for r in rows
        if (both or r["txn_type"] == q["txn_type"])
        and (not flagged or r["is_anomaly"])
        and (not q["merchants"] or r["clean_merchant"] in q["merchants"])
        and (not q["categories"] or r["effective_category"] in q["categories"])
    ]
    total = float(sum((Decimal(str(r["amount"])) for r in picked), Decimal(0)))
    what = "Flagged transactions" if flagged else "Transactions" if both else "Income" if q["txn_type"] == "CREDIT" else "Spending"
    scope = [*sorted(q["categories"]), *q["merchants"], q["period"]]
    title = f"{what} · {' · '.join(scope)}"
    basis = f"{len(picked)} matching transaction{'s' if len(picked) != 1 else ''}, {inr(total)} in all"
    if both:
        basis = basis.split(",")[0]  # adding money in to money out would mean nothing
    unit, chart = "inr", "table"

    def listing(items: list[dict]) -> list[dict]:
        return [{"date": r["txn_date"], "merchant": r["clean_merchant"], "amount": float(r["amount"]),
                 "category": r["effective_category"]} for r in items]

    if not picked:
        out, text = [], f"{title}: no matching transactions."
    elif "by_category" in ops or "by_merchant" in ops:
        field, label = ("effective_category", "category") if "by_category" in ops else ("clean_merchant", "merchant")
        groups: dict[str, Decimal] = defaultdict(Decimal)
        for r in picked:
            groups[r[field] or "Uncategorised"] += Decimal(str(r["amount"]))
        ranked = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))[: q["limit"] or 100]
        out = [{label: k, "total": float(v)} for k, v in ranked]
        chart = "bar_chart"
        text = f"{title}: {ranked[0][0]} is highest at {inr(float(ranked[0][1]))}."
    elif "largest" in ops:
        out = listing(sorted(picked, key=lambda r: -float(r["amount"]))[: q["limit"] or 10])
        text = f"{title}: the largest is {inr(out[0]['amount'])} at {out[0]['merchant']}."
    elif "count" in ops:
        out, unit, chart = [{"count": len(picked)}], "count", "metric"
        text = f"{title}: {len(picked)} transaction{'s' if len(picked) != 1 else ''}."
    elif "average" in ops:
        mean = round(total / len(picked), 2)
        out, chart = [{"average": mean}], "metric"
        text = f"{title}: {inr(mean)} per transaction."
    elif flagged:
        out = listing(picked[:100])
        text = f"{title}: {len(picked)} found, {inr(total)}."
    else:
        out, chart = [{"total": total}], "metric"
        text = f"{title}: {inr(total)}."
    if q["assumed"]:
        text += f" I read {', '.join(q['assumed'])}."
    return {"answer": text, "title": title, "basis": basis, "chart_type": chart, "unit": unit, "rows": out}
