"""Ask Your Money: a question in plain English -> one read-only SELECT -> rows, run as the signed-in user.

The LLM only ever sees the table layout, the category names and the question; never any rows. Its SQL then
passes sql_guard.check, and runs through execute_readonly_user_query over the user's own PostgREST session,
where Postgres re-checks it, forces read-only, applies RLS and a 3 s timeout. The answer sentence is built
here from the returned rows, so numbers on screen come from the database, never from the model.
"""

import re
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field

from app.auth import CurrentUser, ask_limit
from app.database import user_client
from app.ml import llm
from app.ml.training_data import CATEGORIES
from app.sql_guard import UnsafeQuery, check

router = APIRouter(prefix="/api", tags=["ask your money"])

CHART_TYPES = ("metric", "bar_chart", "pie_chart", "table")
UNITS = ("inr", "count", "none")
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string"},
        "chart_type": {"type": "string", "enum": list(CHART_TYPES)},
        "unit": {"type": "string", "enum": list(UNITS)},
        "title": {"type": "string"},
    },
    "required": ["sql", "chart_type", "unit", "title"],
}
PROMPT = """You write one PostgreSQL SELECT query that answers a question about the user's own bank account.

Tables (rows are already limited to this user, so never filter by user_id):
transactions(id uuid, statement_id uuid, txn_date date, raw_narration text, clean_merchant text,
  payment_mode text -- UPI, NEFT, RTGS, IMPS, ACH, ATM, CARD, CHEQUE or OTHER,
  txn_type text -- 'DEBIT' = money spent, 'CREDIT' = money received,
  amount numeric -- always positive, balance numeric,
  effective_category text -- one of: {categories},
  is_anomaly boolean, anomaly_reason text)
statements(id uuid, filename text, bank_name text, uploaded_at timestamptz, total_credits numeric, total_debits numeric)

Rules:
- A single SELECT. No WITH, no semicolon, no comments, no double quotes. Only the two tables above.
- Functions: count, sum, avg, min, max, round, coalesce, date_trunc, extract, to_char, lower, upper.
- Spending means txn_type = 'DEBIT'; income means txn_type = 'CREDIT'. Categories use effective_category.
- Today is {today}. Write dates as date '{today}', never current_date. "This month" means
  txn_date >= date_trunc('month', date '{today}').
- Name columns in snake_case. For a chart, put the label column first and one number column second.

chart_type: metric for one number; bar_chart to compare up to about 12 labels; pie_chart for shares of a
total (up to 8 slices); table for lists of transactions or anything else.
unit: inr if the main number is rupees, count if it counts transactions, none otherwise.
title: a short description of the result, such as "Food & Dining spend in March 2026"."""


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=300, examples=["How much did I spend on Food & Dining this month?"])


class Answer(BaseModel):
    question: str
    answer: str  # built from the rows, not written by the LLM
    title: str
    sql: str  # exactly what ran
    chart_type: Literal["metric", "bar_chart", "pie_chart", "table"]
    unit: Literal["inr", "count", "none"]
    rows: list[dict[str, Any]]  # at most 100


def inr(amount: float) -> str:
    """12345678.5 -> '₹1,23,45,678.50' (Indian digit grouping)."""
    whole, paise = f"{abs(amount):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"\B(?=(\d{2})+$)", ",", head)
    return f"{'-' if amount < 0 else ''}₹{head + ',' if head else ''}{tail}.{paise}"


def _answer(title: str, unit: str, rows: list[dict]) -> str:
    if not rows:
        return f"{title}: nothing found."
    if len(rows) == 1 and len(rows[0]) == 1:
        value = next(iter(rows[0].values()))
        if value is None:
            return f"{title}: nothing found."
        if isinstance(value, int | float) and not isinstance(value, bool):
            return f"{title}: {inr(value) if unit == 'inr' else f'{value:,}'}"
        return f"{title}: {value}"
    return f"{title}: {len(rows)} row{'s' if len(rows) != 1 else ''}."


def _blocked(reason: str, sql: str) -> HTTPException:
    return HTTPException(422, {"message": f"Blocked: {reason}", "sql": sql})


@router.post("/ask", response_model=Answer)
def ask(body: Question, user: CurrentUser = Depends(ask_limit)):
    """Answers a question about your own transactions with one read-only SQL query. Needs a local Ollama
    model (OLLAMA_MODEL). 422 when the generated query is blocked or fails; the detail includes the SQL."""
    if not llm.model():
        raise HTTPException(503, "Ask Your Money needs a local LLM: install Ollama, pull a model and set OLLAMA_MODEL in api/.env")
    db = user_client(user.token)
    newest = db.table("transactions").select("txn_date").eq("user_id", user.id).order("txn_date", desc=True).limit(1).execute().data
    # "This month" means the month of your newest statement, so an old statement still answers sensibly.
    today = newest[0]["txn_date"] if newest else date.today().isoformat()

    try:
        reply = llm.chat_json(PROMPT.format(categories=", ".join(CATEGORIES), today=today), body.question, REPLY_SCHEMA, "query")
        generated = str(reply["sql"])
    except llm.LLM_ERRORS as e:
        raise HTTPException(503, f"The local LLM ({llm.model()}) didn't answer: is Ollama running?") from e
    chart_type = reply.get("chart_type") if reply.get("chart_type") in CHART_TYPES else "table"
    unit = reply.get("unit") if reply.get("unit") in UNITS else "none"
    title = str(reply.get("title") or body.question)[:120]

    try:
        sql = check(generated)
    except UnsafeQuery as e:
        raise _blocked(str(e), generated) from e
    try:
        rows = db.rpc("execute_readonly_user_query", {"query_text": sql}).execute().data
    except APIError as e:
        if e.code == "42501":  # the database's own guardrails (their message starts with "Blocked:")
            raise HTTPException(422, {"message": e.message, "sql": sql}) from e
        if e.code == "57014":
            raise HTTPException(422, {"message": "The query took longer than 3 seconds and was stopped", "sql": sql}) from e
        raise HTTPException(422, {"message": f"The generated query didn't run: {e.message}", "sql": sql}) from e

    return {
        "question": body.question, "answer": _answer(title, unit, rows), "title": title, "sql": sql,
        "chart_type": chart_type, "unit": unit, "rows": rows,
    }
