"""100% local, zero-API-key 'Ask Your Money' engine using sentence-transformers (all-MiniLM-L6-v2 on CPU)."""

from __future__ import annotations

import calendar
import os
import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

import httpx
import numpy as np

from app.sql_guard import check as check_sql

_EMBEDDER: Any = None
_ANCHOR_EMBEDDINGS: np.ndarray | None = None

INTENT_ANCHORS: dict[str, str] = {
    "spending": "total money spent debits expenses outgoing payments",
    "income": "total money received income salary credits deposits refunds",
    "category_breakdown": "spending breakdown by category grouped expenses",
    "top_merchants": "top merchants stores vendors where I spent the most",
    "largest_unusual": "largest biggest unusual flagged anomaly transactions",
    "recurring": "recurring subscriptions monthly bills autopay",
}
_INTENT_KEYS = list(INTENT_ANCHORS.keys())

_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def get_embedder():
    """Lazy-load all-MiniLM-L6-v2 singleton on CPU."""
    global _EMBEDDER
    if _EMBEDDER is None:
        from sentence_transformers import SentenceTransformer

        _EMBEDDER = SentenceTransformer("all-MiniLM-L6-v2", device="cpu")
    return _EMBEDDER


def encode_texts(texts: list[str]) -> np.ndarray:
    """Encode texts into L2-normalized embeddings for fast cosine similarity."""
    if not texts:
        return np.zeros((0, 384), dtype=np.float32)
    embedder = get_embedder()
    vecs = embedder.encode(texts, normalize_embeddings=True, convert_to_numpy=True)
    return np.asarray(vecs, dtype=np.float32)


def _inr(amount: float) -> str:
    whole, paise = f"{abs(amount):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"\B(?=(\d{2})+$)", ",", head)
    return f"{'-' if amount < 0 else ''}₹{head + ',' if head else ''}{tail}.{paise}"


def parse_date_window(question: str, anchor: date | None = None) -> tuple[date | None, date | None, str]:
    """Parse relative date windows (this month, last month, last N days, month names) from question."""
    ref = anchor or date.today()
    q = question.lower()

    if "this month" in q:
        start = ref.replace(day=1)
        return start, ref, f"{ref.strftime('%b %Y')}"
    if "last month" in q:
        first_this = ref.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        return last_prev.replace(day=1), last_prev, f"{last_prev.strftime('%b %Y')}"
    if m := re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", q):
        days = max(1, min(int(m.group(1)), 3650))
        return ref - timedelta(days=days - 1), ref, f"last {days} days"
    if "this year" in q:
        return date(ref.year, 1, 1), ref, str(ref.year)
    if "last year" in q:
        return date(ref.year - 1, 1, 1), date(ref.year - 1, 12, 31), str(ref.year - 1)

    for name, month_num in _MONTH_MAP.items():
        if m := re.search(rf"\b{name}\b(?:\s+(20\d{{2}}))?", q):
            year = int(m.group(1)) if m.group(1) else (ref.year if month_num <= ref.month else ref.year - 1)
            last_day = calendar.monthrange(year, month_num)[1]
            return date(year, month_num, 1), date(year, month_num, last_day), f"{calendar.month_abbr[month_num]} {year}"

    return None, None, "all time"


def classify_intent(question: str) -> tuple[str, np.ndarray]:
    """Return (best_intent, question_embedding) via cosine similarity against semantic anchors."""
    global _ANCHOR_EMBEDDINGS
    q_emb = encode_texts([question])[0]
    if _ANCHOR_EMBEDDINGS is None:
        _ANCHOR_EMBEDDINGS = encode_texts([INTENT_ANCHORS[k] for k in _INTENT_KEYS])
    scores = _ANCHOR_EMBEDDINGS @ q_emb
    best_idx = int(np.argmax(scores))
    return _INTENT_KEYS[best_idx], q_emb


def _optional_ollama_phrase(question: str, summary: str) -> str:
    """Optionally polish the answer via local Ollama if configured and responds within 3s."""
    model = os.getenv("OLLAMA_MODEL", "").strip()
    if not model:
        return summary
    host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    try:
        r = httpx.post(
            f"{host}/api/chat",
            json={
                "model": model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": "Rephrase this verified financial summary in one concise sentence without changing any numbers."},
                    {"role": "user", "content": f"Question: {question}\nSummary: {summary}"},
                ],
            },
            timeout=3.0,
        )
        r.raise_for_status()
        text = (r.json().get("message") or {}).get("content", "").strip()
        return text or summary
    except (httpx.HTTPError, ValueError):
        return summary


def _build_readonly_sql(intent: str, start: date | None, end: date | None) -> str:
    """Build a read-only SELECT representing the aggregation (checked by sql_guard)."""
    where = []
    if intent in ("spending", "category_breakdown", "top_merchants"):
        where.append("txn_type = 'DEBIT'")
    elif intent == "income":
        where.append("txn_type = 'CREDIT'")
    elif intent == "largest_unusual":
        where.append("(is_anomaly = true OR txn_type = 'DEBIT')")
    if start is not None:
        where.append(f"txn_date >= date '{start.isoformat()}'")
    if end is not None:
        where.append(f"txn_date <= date '{end.isoformat()}'")
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    if intent == "category_breakdown":
        raw = f"SELECT effective_category AS label, SUM(amount) AS total FROM transactions{clause} GROUP BY effective_category ORDER BY total DESC"
    elif intent == "top_merchants":
        raw = f"SELECT clean_merchant AS label, SUM(amount) AS total FROM transactions{clause} GROUP BY clean_merchant ORDER BY total DESC"
    elif intent == "largest_unusual":
        raw = f"SELECT txn_date, clean_merchant, amount, effective_category FROM transactions{clause} ORDER BY amount DESC LIMIT 10"
    else:
        raw = f"SELECT COALESCE(SUM(amount), 0) AS total, COUNT(*) AS count FROM transactions{clause}"
    return check_sql(raw)


def ask_your_money(db: Any, user_id: str, question: str, sim_threshold: float = 0.36) -> dict[str, Any]:
    """Answer a natural-language question using local embeddings + parameterized user-scoped queries."""
    newest_res = (
        db.table("transactions")
        .select("txn_date")
        .eq("user_id", user_id)
        .order("txn_date", desc=True)
        .limit(1)
        .execute()
        .data
    )
    anchor_date = date.fromisoformat(newest_res[0]["txn_date"]) if newest_res else date.today()
    start, end, period_label = parse_date_window(question, anchor_date)
    intent, q_emb = classify_intent(question)

    q = (
        db.table("transactions")
        .select("id,txn_date,raw_narration,clean_merchant,txn_type,amount,effective_category,is_anomaly")
        .eq("user_id", user_id)
    )
    if start is not None:
        q = q.gte("txn_date", start.isoformat())
    if end is not None:
        q = q.lte("txn_date", end.isoformat())
    txns: list[dict[str, Any]] = q.order("txn_date", desc=True).limit(1000).execute().data or []

    # Filter by intent polarity where appropriate
    if intent in ("spending", "category_breakdown", "top_merchants"):
        pool = [t for t in txns if t.get("txn_type") == "DEBIT"]
    elif intent == "income":
        pool = [t for t in txns if t.get("txn_type") == "CREDIT"]
    else:
        pool = txns

    # Semantic match against (raw_narration + effective_category)
    matched = pool
    if pool and intent not in ("category_breakdown", "top_merchants"):
        corpus = [f"{t.get('raw_narration', '')} {t.get('effective_category', '')}".strip() for t in pool]
        sims = encode_texts(corpus) @ q_emb
        if float(np.max(sims)) >= sim_threshold:
            matched = [t for t, s in zip(pool, sims, strict=True) if float(s) >= sim_threshold]

    total_amount = round(sum(float(t.get("amount") or 0) for t in matched), 2)
    txn_count = len(matched)
    sql = _build_readonly_sql(intent, start, end)

    if intent == "category_breakdown":
        by_cat: dict[str, float] = defaultdict(float)
        for t in matched:
            by_cat[t.get("effective_category") or "Other"] += float(t.get("amount") or 0)
        ranked = sorted(by_cat.items(), key=lambda x: x[1], reverse=True)[:8]
        rows = [{"category": k, "total": round(v, 2)} for k, v in ranked]
        highlights = [f"{k}: {_inr(v)}" for k, v in ranked[:3]]
        summary = f"Category breakdown ({period_label}): { _inr(total_amount) } across {txn_count} transactions."
        chart_type, unit = "pie_chart", "inr"
    elif intent == "top_merchants":
        by_m: dict[str, float] = defaultdict(float)
        for t in matched:
            by_m[t.get("clean_merchant") or "Unknown"] += float(t.get("amount") or 0)
        ranked = sorted(by_m.items(), key=lambda x: x[1], reverse=True)[:10]
        rows = [{"merchant": k, "total": round(v, 2)} for k, v in ranked]
        highlights = [f"{k}: {_inr(v)}" for k, v in ranked[:3]]
        summary = f"Top merchants ({period_label}): { _inr(total_amount) } across {txn_count} transactions."
        chart_type, unit = "bar_chart", "inr"
    elif intent == "largest_unusual":
        top = sorted(matched, key=lambda t: float(t.get("amount") or 0), reverse=True)[:10]
        rows = [
            {
                "txn_date": t.get("txn_date"),
                "merchant": t.get("clean_merchant"),
                "amount": round(float(t.get("amount") or 0), 2),
                "category": t.get("effective_category"),
            }
            for t in top
        ]
        highlights = [f"{r['merchant']} ({_inr(r['amount'])})" for r in rows[:3]]
        summary = f"Largest transactions ({period_label}): {txn_count} matching items totaling {_inr(total_amount)}."
        chart_type, unit = "table", "inr"
    else:
        rows = [{"total_amount": total_amount, "transaction_count": txn_count}]
        top_m = sorted(matched, key=lambda t: float(t.get("amount") or 0), reverse=True)[:3]
        highlights = [f"{t.get('clean_merchant') or 'Item'}: {_inr(float(t.get('amount') or 0))}" for t in top_m]
        label = "Income" if intent == "income" else "Spending"
        summary = f"{label} ({period_label}): {_inr(total_amount)} across {txn_count} transaction{'s' if txn_count != 1 else ''}."
        chart_type, unit = "metric", "inr"

    return {
        "question": question,
        "answer": _optional_ollama_phrase(question, summary),
        "title": f"{intent.replace('_', ' ').title()} ({period_label})",
        "sql": sql,
        "chart_type": chart_type,
        "unit": unit,
        "rows": rows,
        "total_amount": total_amount,
        "transaction_count": txn_count,
        "highlights": highlights,
    }
