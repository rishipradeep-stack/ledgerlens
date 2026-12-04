"""Loads the categorizer once and runs the 3-tier cascade: rules -> ML model -> optional local LLM."""

import threading

import joblib
import sklearn

from app.ml import llm
from app.ml.normalizer import RULE_CONFIDENCE, rule_category
from app.ml.train_categorizer import model_input, model_path, save, train

LLM_BELOW = 0.65  # ML guesses less sure than this go to the local LLM (same bar as the UI's review queue)

_lock = threading.Lock()
_loaded: dict = {"mtime": None, "artifact": None}


def get_artifact() -> dict:
    """The current model. Called at server startup, which trains one if no file exists (about 5 s). Reloads
    when the file changes, so a retrain is picked up without restarting the server."""
    with _lock:
        path = model_path()
        mtime = path.stat().st_mtime if path.exists() else None
        if mtime is None or mtime != _loaded["mtime"]:
            # Only ever load a file this app wrote itself: unpickling runs code.
            artifact = joblib.load(path) if mtime is not None else None
            # Also rebuild a pre-metrics model, unless it learned from user corrections (kept; metrics show as null).
            stale = artifact is not None and "per_category_f1" not in artifact and not artifact["n_feedback"]
            if artifact is None or stale or artifact["sklearn_version"] != sklearn.__version__:
                artifact = train()
                save(artifact)
            _loaded.update(mtime=path.stat().st_mtime, artifact=artifact)
        return _loaded["artifact"]


def categorize(rows: list[dict]) -> list[tuple[str, float | None, str]]:
    """rows need raw_narration and txn_type. Returns (category, confidence, source) per row, source being
    'rule', 'ml' or 'llm'. LLM answers carry no confidence: a chat model's self-rating isn't calibrated,
    so they stay in the review queue for the user to confirm."""
    results: list = [None] * len(rows)
    to_model = []
    for i, r in enumerate(rows):
        category = rule_category(r["raw_narration"], r["txn_type"])
        if category:
            results[i] = (category, RULE_CONFIDENCE, "rule")
        else:
            to_model.append(i)
    if not to_model:
        return results

    pipeline = get_artifact()["pipeline"]
    proba = pipeline.predict_proba([model_input(rows[i]["raw_narration"], rows[i]["txn_type"]) for i in to_model])
    for i, p in zip(to_model, proba, strict=True):
        best = p.argmax()
        results[i] = (str(pipeline.classes_[best]), round(float(p[best]), 3), "ml")

    unsure = [i for i in to_model if results[i][1] < LLM_BELOW]
    for i, category in zip(unsure, llm.classify([rows[i] for i in unsure]), strict=True):
        if category:  # None: LLM off, unreachable or unsure -> keep the ML guess
            results[i] = (category, None, "llm")
    return results
