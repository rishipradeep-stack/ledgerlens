import hashlib
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field

from app.auth import CurrentUser, get_current_user, statement_limit
from app.cache import summary_cache
from app.csv_safe import rows_to_safe_csv
from app.database import user_client
from app.ml.anomaly import detect
from app.ml.predictor import categorize
from app.ml.subscriptions import detect_subscriptions
from app.parser import UnprocessableStatementError, parse_statement
from app.sms_parser import parse_sms, split_messages

router = APIRouter(prefix="/api", tags=["statements & transactions"])

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # statements are small; this stops huge uploads eating memory
DEMO_STATEMENT = Path(__file__).parent.parent / "demo" / "demo_statement.csv"  # from ml/generate_sample.py
COLUMNS = (
    "id,statement_id,txn_date,raw_narration,clean_merchant,payment_mode,txn_type,amount,balance,"
    "category,confidence_score,prediction_source,user_corrected_category,effective_category,is_anomaly,anomaly_reason,created_at"
)


class StatementSummary(BaseModel):
    statement_id: UUID
    filename: str
    bank_name: str | None
    uploaded_at: datetime
    total_credits: float
    total_debits: float
    parsed: int
    inserted: int
    duplicates_skipped: int  # already saved from an overlapping statement
    anomalies: int
    warnings: list[str]  # rows the parser couldn't read, so nothing is silently lost


class TransactionOut(BaseModel):
    id: UUID
    statement_id: UUID
    txn_date: date
    raw_narration: str
    clean_merchant: str
    payment_mode: str
    txn_type: Literal["DEBIT", "CREDIT"]
    amount: float  # stored as exact numeric(12,2) in Postgres
    balance: float | None
    category: str | None  # the model's prediction
    confidence_score: float | None
    prediction_source: Literal["rule", "ml", "llm"] | None  # which tier of the cascade chose `category`
    user_corrected_category: str | None
    effective_category: str | None
    is_anomaly: bool
    anomaly_reason: str | None
    created_at: datetime


class TransactionPage(BaseModel):
    items: list[TransactionOut]
    total: int
    limit: int
    offset: int


class Subscription(BaseModel):
    merchant: str
    category: str | None
    cadence: Literal["monthly", "yearly"]
    amount: float  # a typical charge
    monthly_amount: float
    annual_amount: float
    charges: int  # charges seen on schedule
    last_charge: date
    next_expected: date


class SubscriptionSummary(BaseModel):
    subscriptions: list[Subscription]
    monthly_total: float
    annual_total: float
    as_of: date | None  # newest debit in your data: detection is relative to it, not to today


class SmsPaste(BaseModel):
    text: str = Field(min_length=1, max_length=50_000, description="One alert per line, or alerts separated by blank lines")
    bank_name: str | None = Field(default=None, max_length=100)


class CategoryUpdate(BaseModel):
    category: str = Field(min_length=1, max_length=50, examples=["Food & Dining"])


def safe_filename(raw: str | None) -> str:
    """Rejects path-traversal segments, slashes, and null bytes in uploaded filenames."""
    name = (raw or "").strip()
    if not name or ".." in name or "/" in name or "\\" in name or "\x00" in name:
        raise HTTPException(400, "Invalid filename")
    return name


def _import(user: CurrentUser, content: bytes, filename: str, bank_name: str | None, password: str | None = None) -> dict:
    try:
        transactions, warnings = parse_statement(content, filename, password)
    except UnprocessableStatementError as e:
        raise HTTPException(422, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not transactions:
        raise HTTPException(422, {"message": "No transactions found in this file", "warnings": warnings})
    return _save(user, transactions, warnings, filename, bank_name, hashlib.sha256(content).hexdigest())


def _save(user: CurrentUser, transactions: list[dict], warnings: list[str], filename: str, bank_name: str | None,
          file_hash: str, already: str = "This statement has already been uploaded") -> dict:
    """Categorizes, flags anomalies and saves parsed rows as one statement, all as the signed-in user."""
    db = user_client(user.token)

    for t, (category, confidence, source) in zip(transactions, categorize(transactions), strict=True):
        t.update(category=category, confidence_score=confidence, prediction_source=source)
    # Anomalies are judged against this user's own history, not other people's spending.
    # shortcut: last 1000 debits (Supabase's default row cap); page through if users keep years of data.
    history = (
        db.table("transactions").select("txn_date,clean_merchant,txn_type,amount,category:effective_category")
        .eq("user_id", user.id).eq("txn_type", "DEBIT").order("txn_date", desc=True).limit(1000).execute().data
    )
    for t, (flag, reason) in zip(transactions, detect(history, transactions), strict=True):
        t.update(is_anomaly=flag, anomaly_reason=reason)

    try:
        saved = db.rpc("import_statement", {
            "p_filename": filename,
            "p_bank_name": bank_name,
            "p_file_hash": file_hash,
            "p_transactions": jsonable_encoder(transactions),  # dates -> "YYYY-MM-DD"
        }).execute()
    except APIError as e:
        if e.code == "23505":
            raise HTTPException(409, already) from e
        raise
    summary_cache.invalidate_user(user.id)
    return {**saved.data, "warnings": warnings}


@router.post("/statements/upload", response_model=StatementSummary, status_code=201)
async def upload_statement(
    file: UploadFile,
    bank_name: str | None = Form(default=None, max_length=100, examples=["HDFC Bank"]),
    password: str | None = Form(default=None, description="Only for password-protected PDF statements"),
    user: CurrentUser = Depends(statement_limit),
):
    name = safe_filename(file.filename)
    content = await run_in_threadpool(file.file.read, MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (max 5 MB)")
    return await run_in_threadpool(_import, user, content, name, bank_name, password)


@router.post("/statements/import-sms", response_model=StatementSummary, status_code=201)
async def import_sms(body: SmsPaste, user: CurrentUser = Depends(statement_limit)):
    """Saves pasted bank SMS alerts as one statement, through the same categorizer and anomaly checks as a file.
    Pasting the exact same alerts again returns 409; alerts already saved from an overlapping paste are skipped."""
    try:
        transactions_out, warnings = await run_in_threadpool(parse_sms, body.text)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not transactions_out:
        raise HTTPException(422, {"message": "None of these messages is a debit or credit alert", "warnings": warnings})
    # Hash the messages, not the raw text, so the same paste with different spacing is still a repeat.
    file_hash = hashlib.sha256("\n".join(split_messages(body.text)).encode()).hexdigest()
    filename = f"Bank SMS ({len(transactions_out)} alert{'s' if len(transactions_out) != 1 else ''})"
    return await run_in_threadpool(
        _save, user, transactions_out, warnings, filename, body.bank_name, file_hash, "These messages have already been imported",
    )


@router.post("/demo/seed", response_model=StatementSummary, status_code=201)
async def seed_demo(user: CurrentUser = Depends(get_current_user)):
    """Loads a synthetic 3-month HDFC-style statement (150 rows, 5 planted anomalies) into your account."""
    try:
        return await run_in_threadpool(_import, user, DEMO_STATEMENT.read_bytes(), "demo_statement.csv", "LedgerLens Demo Bank")
    except HTTPException as e:
        if e.status_code == 409:
            raise HTTPException(409, "Demo data is already loaded in your account") from e
        raise


@router.get("/transactions", response_model=TransactionPage)
async def list_transactions(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    category: str | None = Query(None, max_length=50),
    txn_type: Literal["DEBIT", "CREDIT"] | None = None,
    is_anomaly: bool | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    search: str | None = Query(None, max_length=100, description="Matches merchant or narration"),
    user: CurrentUser = Depends(get_current_user),
):
    # RLS already limits rows to this user; the explicit filter lets Postgres use the (user_id, txn_date) index.
    q = user_client(user.token).table("transactions").select(COLUMNS, count="exact").eq("user_id", user.id)
    if category:
        q = q.eq("effective_category", category)
    if txn_type:
        q = q.eq("txn_type", txn_type)
    if is_anomaly is not None:
        q = q.eq("is_anomaly", is_anomaly)
    if start_date:
        q = q.gte("txn_date", start_date.isoformat())
    if end_date:
        q = q.lte("txn_date", end_date.isoformat())
    # Keep only plain characters: commas, brackets and quotes would change the meaning of PostgREST's or=(...) filter.
    term = re.sub(r"[^\w\s&.@'-]", "", search or "").strip()
    if term:
        q = q.or_(f'clean_merchant.ilike."*{term}*",raw_narration.ilike."*{term}*"')
    # id as the last sort key gives a stable order, so pages never repeat or skip rows.
    q = q.order("txn_date", desc=True).order("id").range(offset, offset + limit - 1)
    try:
        res = await run_in_threadpool(q.execute)
    except APIError as e:
        if e.code == "PGRST103":  # offset past the last row; the message says how many rows exist
            raise HTTPException(416, e.details) from e
        raise
    return {"items": res.data, "total": res.count or 0, "limit": limit, "offset": offset}


@router.get("/transactions/export")
async def export_transactions_csv(user: CurrentUser = Depends(get_current_user)):
    """Exports the caller's transactions as a formula-injection-safe CSV download."""
    export_cols = ["txn_date", "clean_merchant", "raw_narration", "payment_mode", "txn_type", "amount", "effective_category", "is_anomaly"]
    rows = await run_in_threadpool(
        lambda: user_client(user.token).table("transactions").select(",".join(export_cols))
        .eq("user_id", user.id).order("txn_date", desc=True).limit(1000).execute().data,
    )
    csv_body = rows_to_safe_csv(rows, export_cols)
    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="ledgerlens-transactions.csv"'},
    )


@router.get("/subscriptions", response_model=SubscriptionSummary)
async def list_subscriptions(response: Response, user: CurrentUser = Depends(get_current_user)):
    """Recurring charges found in your debits: same merchant, amount within 10%, monthly or yearly, 3+ charges."""
    response.headers["Cache-Control"] = "private, max-age=15"
    cached = summary_cache.get(user.id, "subscriptions")
    if cached is not None:
        return cached

    def _compute():
        rows = (
            user_client(user.token).table("transactions")
            .select("txn_date,clean_merchant,amount,category:effective_category")
            .eq("user_id", user.id).eq("txn_type", "DEBIT").order("txn_date", desc=True).limit(1000).execute().data
        )
        debits = [{**r, "txn_date": date.fromisoformat(r["txn_date"]), "amount": float(r["amount"])} for r in rows]
        subs = detect_subscriptions(debits)
        return {
            "subscriptions": subs,
            "monthly_total": round(sum(s["monthly_amount"] for s in subs), 2),
            "annual_total": round(sum(s["annual_amount"] for s in subs), 2),
            "as_of": max((d["txn_date"] for d in debits), default=None),
        }

    result = await run_in_threadpool(_compute)
    summary_cache.set(user.id, "subscriptions", result)
    return result


@router.patch("/transactions/{txn_id}/category", response_model=TransactionOut)
async def update_category(txn_id: UUID, body: CategoryUpdate, user: CurrentUser = Depends(get_current_user)):
    """Stores the user's choice in user_corrected_category; the model's original guess stays for training."""
    try:
        res = await run_in_threadpool(
            lambda: user_client(user.token).table("transactions")
            .update({"user_corrected_category": body.category})
            .eq("id", str(txn_id))
            .execute(),
        )
    except APIError as e:
        if e.code == "23503":
            raise HTTPException(422, f"Unknown category: {body.category}") from e
        raise
    if not res.data:
        # Someone else's id looks exactly like a missing one: no hint that it exists.
        raise HTTPException(404, "Transaction not found")
    summary_cache.invalidate_user(user.id)
    return res.data[0]


class DeletedData(BaseModel):
    statements_deleted: int
    transactions_deleted: int  # category corrections live on these rows, so they go too


@router.delete("/me/data", response_model=DeletedData)
async def delete_my_data(user: CurrentUser = Depends(get_current_user)):
    """Deletes every statement and transaction you own, with your category corrections (DPDP right to erasure).
    Runs as you, so row-level security limits it to your own rows. Your account itself stays, so you can sign
    in and start again. A shared model already retrained on your corrections keeps what it learned until the
    next retrain, which no longer sees them."""
    data = await run_in_threadpool(lambda: user_client(user.token).rpc("delete_my_data").execute().data)
    summary_cache.invalidate_user(user.id)
    return data
