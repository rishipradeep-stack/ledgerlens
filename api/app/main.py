import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import Depends, FastAPI, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import Headers

from app.auth import CurrentUser, statement_limit
from app.logging_config import configure_logging, request_id_var
from app.ml.predictor import get_artifact
from app.ml.train_categorizer import model_path
from app.model_store import download_model
from app.observability import init_sentry
from app.parser import UnprocessableStatementError, parse_statement
from app.routes import ask, ml, transactions
from app.routes.transactions import MAX_UPLOAD_BYTES, SmsPaste, safe_filename
from app.sms_parser import parse_sms

configure_logging()
init_sentry()
log = logging.getLogger("ledgerlens.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    download_model(model_path())  # a retrained model from Supabase Storage, if persistence is on
    # Load (or train, ~5 s) the model before serving, so a cold start never makes the first user's request time out.
    get_artifact()
    yield


app = FastAPI(title="LedgerLens API", lifespan=lifespan)

TOO_LARGE = "File too large (max 5 MB)"
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024  # the file plus multipart framing and the small form fields


class BodySizeLimit:
    """Stops a request body at MAX_BODY_BYTES while it streams in, before multipart parsing spools it to disk:
    a too-large Content-Length is refused unread, and a chunked upload is cut off as soon as it passes the cap."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return await JSONResponse({"detail": TOO_LARGE}, 413)(scope, receive, send)
        seen = 0

        async def counted_receive():
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > MAX_BODY_BYTES:
                raise HTTPException(413, TOO_LARGE)  # FastAPI re-raises a middleware's HTTPException unchanged
            return message

        await self.app(scope, counted_receive, send)


app.add_middleware(BodySizeLimit)  # added before CORS so CORS wraps it: browsers can read the 413

# Exact origins, comma-separated. Trailing slashes are stripped because browsers never send them.
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
if "*" in ALLOWED_ORIGINS:
    raise RuntimeError("ALLOWED_ORIGINS must list exact origins, not '*'")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,  # the token travels in the Authorization header, never in cookies
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")  # registered last, so it is outermost and also covers CORS and 413 responses
async def security_headers(request, call_next):
    incoming = (request.headers.get("x-request-id") or "").strip()
    rid = incoming if SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
    token = request_id_var.set(rid)
    start = time.perf_counter()
    try:
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers.update(SECURITY_HEADERS)
        response.headers["X-Request-ID"] = rid
        log.info(
            "http_request",
            extra={"method": request.method, "path": request.url.path, "status": response.status_code, "duration_ms": duration_ms},
        )
        return response
    finally:
        request_id_var.reset(token)

app.include_router(transactions.router)
app.include_router(ml.router)
app.include_router(ask.router)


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
@app.head("/health", include_in_schema=False)  # some uptime monitors ping with HEAD; hidden so /docs has one entry
def health():
    return {"status": "ok"}


@app.post("/api/parse-statement", response_model=ParseResult, tags=["statements & transactions"])
async def parse_statement_endpoint(
    file: UploadFile,
    password: str | None = Form(default=None, description="Only for password-protected PDF statements"),
    _user: CurrentUser = Depends(statement_limit),  # parsing costs CPU: signed-in users only, rate-limited
):
    """Preview only: parses the file and returns the rows without saving anything."""
    name = safe_filename(file.filename)
    content = await run_in_threadpool(file.file.read, MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=TOO_LARGE)
    try:
        transactions_out, warnings = await run_in_threadpool(parse_statement, content, name, password)
    except UnprocessableStatementError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"count": len(transactions_out), "transactions": transactions_out, "warnings": warnings}


@app.post("/api/statements/parse-sms", response_model=ParseResult, tags=["statements & transactions"])
async def parse_sms_endpoint(body: SmsPaste, _user: CurrentUser = Depends(statement_limit)):
    """Preview only: reads pasted bank SMS alerts (HDFC, SBI, ICICI, Axis...) and returns the rows without saving.
    OTPs, offers and anything else that isn't a debit/credit alert come back as warnings."""
    try:
        transactions_out, warnings = await run_in_threadpool(parse_sms, body.text)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"count": len(transactions_out), "transactions": transactions_out, "warnings": warnings}
