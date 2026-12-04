import os
from datetime import date
from typing import Literal

import httpx
from fastapi import FastAPI, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.parser import parse_statement

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # statements are small; this stops huge uploads eating memory

app = FastAPI(title="LedgerLens API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("WEB_ORIGIN", "http://localhost:3000")],
    allow_methods=["*"],
    allow_headers=["*"],
)


class Transaction(BaseModel):
    date: date
    raw_narration: str
    clean_merchant: str
    payment_mode: str
    type: Literal["DEBIT", "CREDIT"]
    amount: float
    balance: float | None


class ParseResult(BaseModel):
    count: int
    transactions: list[Transaction]
    warnings: list[str]


@app.get("/health")
def health():
    return {"status": "ok"}


# shortcut: no login needed and nothing is stored, so it's easy to try in /docs. Require auth before deploying it.
@app.post("/api/parse-statement", response_model=ParseResult)
async def parse_statement_endpoint(
    file: UploadFile,
    password: str | None = Form(default=None, description="Only for password-protected PDF statements"),
):
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 5 MB)")
    try:
        transactions, warnings = parse_statement(content, file.filename or "", password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"count": len(transactions), "transactions": transactions, "warnings": warnings}


@app.get("/api/transactions")
async def list_transactions(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    # Forward the user's own JWT: Postgres row-level security decides what they see.
    # The API never uses the service-role key, so it cannot bypass RLS by accident.
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(
            f"{os.environ['SUPABASE_URL']}/rest/v1/transactions",
            params={
                "select": "id,date,raw_narration,clean_merchant,payment_mode,type,amount,balance,category:categories(name)",
                "order": "date.desc",
                "limit": "100",
            },
            headers={"apikey": os.environ["SUPABASE_ANON_KEY"], "Authorization": authorization},
        )
    if r.status_code == 401:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    r.raise_for_status()
    return r.json()
