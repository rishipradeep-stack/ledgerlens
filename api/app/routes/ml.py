import logging
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.auth import CurrentUser, get_current_user, predict_limit, require_admin
from app.database import user_client
from app.ml.predictor import categorize, get_artifact
from app.ml.train_categorizer import model_path, save, train
from app.model_store import upload_model

router = APIRouter(prefix="/api/ml", tags=["ml"])
log = logging.getLogger("ledgerlens.ml")
_retrain_lock = threading.Lock()


class NarrationIn(BaseModel):
    raw_narration: str = Field(min_length=1, max_length=300, examples=["UPI/418293841/SWIGGYINSTAMART/OKICICI"])
    txn_type: Literal["DEBIT", "CREDIT"] = "DEBIT"


class PredictRequest(BaseModel):
    transactions: list[NarrationIn] = Field(min_length=1, max_length=100)


class Prediction(BaseModel):
    raw_narration: str
    category: str
    confidence: float | None  # None for LLM answers, which have no calibrated score
    source: Literal["rule", "ml", "llm"]


class ModelInfo(BaseModel):
    kind: str
    macro_f1: float  # on merchants the model never saw (grouped cross-validation)
    random_split_f1: float | None = None  # same model on a random split: inflated, shown for comparison
    per_category_f1: dict[str, float] | None = None  # grouped-CV F1 per category
    n_train: int
    n_feedback: int
    trained_at: str


class RetrainResult(BaseModel):
    feedback_rows: int
    previous: ModelInfo
    candidate: ModelInfo
    promoted: bool
    forced: bool


def _info(artifact: dict) -> dict:
    return {k: artifact.get(k) for k in ModelInfo.model_fields}


@router.post("/predict", response_model=list[Prediction])
async def predict(body: PredictRequest, _user: CurrentUser = Depends(predict_limit)):
    """Try the categorizer on any narration without saving anything."""
    rows = [t.model_dump() for t in body.transactions]
    preds = await run_in_threadpool(categorize, rows)
    return [
        {"raw_narration": r["raw_narration"], "category": c, "confidence": p, "source": s}
        for r, (c, p, s) in zip(rows, preds, strict=True)
    ]


@router.get("/model", response_model=ModelInfo)
async def model_info(_user: CurrentUser = Depends(get_current_user)):
    return _info(await run_in_threadpool(get_artifact))


@router.post("/retrain-from-feedback", response_model=RetrainResult)
async def retrain_from_feedback(
    force: bool = Query(False, description="Promote even if the new model scores lower"),
    user: CurrentUser = Depends(require_admin),
):
    """Admin only: retrain on synthetic data + every user's category corrections.
    Admin-only because one shared model serves everyone: an open endpoint would let any user
    poison it with wrong labels (and burn CPU). Noisy labels can still hurt, so the new model
    replaces the current one only if its macro F1 is at least as high, unless force=true."""
    if not _retrain_lock.acquire(blocking=False):
        raise HTTPException(409, "A retrain is already running")
    try:
        # shortcut: capped at Supabase's 1000-row default; page through when feedback grows past that.
        feedback = await run_in_threadpool(lambda: user_client(user.token).rpc("category_feedback").execute().data)
        previous = await run_in_threadpool(get_artifact)
        candidate = await run_in_threadpool(train, feedback)
        diff = candidate["macro_f1"] - previous["macro_f1"]
        promoted = force or diff >= 0
        if promoted:
            await run_in_threadpool(save, candidate)  # the predictor notices the new file and reloads it
            await run_in_threadpool(upload_model, model_path(), user.token)  # survives redeploys; Storage RLS checks admin
        log.warning(  # warning so it shows in default server logs
            "retrain: %d feedback rows, macro F1 %.4f -> %.4f (%+.4f), %s",
            len(feedback), previous["macro_f1"], candidate["macro_f1"], diff,
            ("promoted (forced)" if force else "promoted") if promoted else "kept previous model",
        )
        return {
            "feedback_rows": len(feedback), "previous": _info(previous), "candidate": _info(candidate),
            "promoted": promoted, "forced": force,
        }
    finally:
        _retrain_lock.release()
