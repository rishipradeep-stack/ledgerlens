import os
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.auth import CurrentUser, get_current_user
from app.ml.predictor import get_artifact
from app.ml.train_categorizer import model_path
from app.model_store import download_model
from app.parser import parse_statement
from app.routes import ml, transactions
from app.routes.transactions import MAX_UPLOAD_BYTES


@asynccontextmanager
async def lifespan(_app: FastAPI):
    download_model(model_path())  # a retrained model from Supabase Storage, if persistence is on
    # Load (or train, ~5 s) the model before serving, so a cold start never makes the first user's request time out.
    get_artifact()
    yield


app = FastAPI(title="LedgerLens API", lifespan=lifespan)

# Exact origins, comma-separated. Trailing slashes are stripped because browsers never send them.
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
if "*" in ALLOWED_ORIGINS:
    raise RuntimeError("ALLOWED_ORIGINS must list exact origins, not '*'")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,  # the token travels in the Authorization header, never in cookies
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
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


@app.api_route("/health", methods=["GET", "HEAD"])  # HEAD: some uptime monitors ping with it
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
