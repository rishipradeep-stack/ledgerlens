"""Loads the categorizer once and predicts (category, confidence) for parsed transactions."""

import threading

import joblib
import sklearn

from app.ml.train_categorizer import model_input, model_path, save, train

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
            if artifact is None or artifact["sklearn_version"] != sklearn.__version__:
                artifact = train()
                save(artifact)
            _loaded.update(mtime=path.stat().st_mtime, artifact=artifact)
        return _loaded["artifact"]


def categorize(rows: list[dict]) -> list[tuple[str, float]]:
    """rows need raw_narration and txn_type. Returns (category, confidence 0-1) per row."""
    if not rows:
        return []
    pipeline = get_artifact()["pipeline"]
    proba = pipeline.predict_proba([model_input(r["raw_narration"], r["txn_type"]) for r in rows])
    best = proba.argmax(axis=1)
    return [(str(pipeline.classes_[i]), round(float(p[i]), 3)) for i, p in zip(best, proba, strict=True)]
