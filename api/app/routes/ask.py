"""POST /api/ask: a question -> rules (ask_engine) -> exact figures from the signed-in user's own rows."""

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app import ask_engine
from app.auth import CurrentUser, ask_limit
from app.database import user_client

router = APIRouter(prefix="/api", tags=["ask your money"])

PAGE = 1000  # PostgREST's row cap; a total over a truncated list would be wrong, so read every page
COLUMNS = "txn_date,clean_merchant,txn_type,amount,effective_category,is_anomaly"


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=300, examples=["How much did I spend on Food & Dining this month?"])


class Answer(BaseModel):
    question: str
    answer: str
    title: str
    basis: str  # what was counted, so the figure can be checked
    chart_type: Literal["metric", "bar_chart", "table"]
    unit: Literal["inr", "count"]
    rows: list[dict[str, Any]]


def _ask(question: str, user: CurrentUser) -> dict:
    db = user_client(user.token)
    rows: list[dict] = []
    while True:
        page = (db.table("transactions").select(COLUMNS).eq("user_id", user.id).order("txn_date", desc=True)
                .order("id").range(len(rows), len(rows) + PAGE - 1).execute().data)
        rows += page
        if len(page) < PAGE:
            break
    # "This month" means the month of your newest transaction, so an old statement still answers sensibly.
    ref = date.fromisoformat(rows[0]["txn_date"]) if rows else date.today()
    q = ask_engine.parse(question, [r["clean_merchant"] for r in rows], ref)
    if q["start"]:
        rows = [r for r in rows if q["start"].isoformat() <= r["txn_date"] <= q["end"].isoformat()]
    return {"question": question, **ask_engine.answer(q, rows)}


@router.post("/ask", response_model=Answer)
async def ask(body: Question, user: CurrentUser = Depends(ask_limit)):
    """Exact answers about your own transactions. 422 when the question isn't fully understood."""
    try:
        return await run_in_threadpool(_ask, body.question, user)
    except ask_engine.NotUnderstood as e:
        raise HTTPException(422, {"message": str(e)}) from e
