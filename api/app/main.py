import os
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.auth import CurrentUser, get_current_user
from app.ml.predictor import get_artifact
from app.parser import parse_statement
from app.routes import ml, transactions
from app.routes.transactions import MAX_UPLOAD_BYTES


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load (or train, ~5 s) the model before serving, so a cold start never makes the first user's request time out.
    get_artifact()
    yield


app = FastAPI(title="LedgerLens API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("WEB_ORIGIN", "http://localhost:3000")],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(transactions.router)
app.include_router(ml.router)


class ParsedTransaction(BaseModel):
    txn_date: date
    raw_narration: str
    clean_merchant: str
    payment_mode: str
    txn_type: Literal["DEBIT", "CREDIT"]
    amount: float
    balance: float | None


class ParseResult(BaseModel):
    count: int
    transactions: list[ParsedTransaction]
    warnings: list[str]


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/parse-statement", response_model=ParseResult, tags=["statements & transactions"])
def parse_statement_endpoint(
    file: UploadFile,
    password: str | None = Form(default=None, description="Only for password-protected PDF statements"),
    _user: CurrentUser = Depends(get_current_user),  # parsing costs CPU: signed-in users only
):
    """Preview only: parses the file and returns the rows without saving anything."""
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 5 MB)")
    try:
        transactions, warnings = parse_statement(content, file.filename or "", password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"count": len(transactions), "transactions": transactions, "warnings": warnings}
