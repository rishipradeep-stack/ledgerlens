"""Train the transaction categorizer and save it to app/ml/models/categorizer.joblib.

    cd api
    python -m app.ml.train_categorizer

TF-IDF over word AND character n-grams, then a linear classifier. Two candidates
(Logistic Regression, calibrated LinearSVC) are compared and the better one is kept.
"""

import os
import re
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, f1_score
from sklearn.model_selection import StratifiedGroupKFold, train_test_split
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC

from app.ml.training_data import CATEGORIES, generate

SEED = 42


def model_path() -> Path:
    return Path(os.getenv("MODEL_PATH") or Path(__file__).parent / "models" / "categorizer.joblib")


def model_input(raw_narration: str, txn_type: str) -> str:
    # Digits become "0": reference numbers are unique per transaction, so they'd only teach the model noise.
    # The direction matters: an IMPS from a friend is a transfer, NEFT from an employer is salary.
    return re.sub(r"\d+", "0", f"{txn_type} {raw_narration}".lower())


def build_pipeline(kind: str) -> Pipeline:
    features = FeatureUnion([
        # whole words: "salary", "rent", "pharmacy", "electricity"
        ("words", TfidfVectorizer(token_pattern=r"[a-z]{2,}", ngram_range=(1, 2), sublinear_tf=True)),
        # character pieces inside word boundaries: "swiggyinstamart" still contains "swig", "wigg", "insta";
        # truncated "apollo pha" still shares "apol", "poll"; vpa "zomato.order@hdfcbank" shares "zoma"
        ("chars", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2)),
    ])
    if kind == "logreg":
        clf = LogisticRegression(C=10, max_iter=3000, class_weight="balanced")
    else:  # LinearSVC has no probabilities; calibration turns its scores into a usable confidence
        clf = CalibratedClassifierCV(LinearSVC(C=0.5, class_weight="balanced"), cv=3)
    return Pipeline([("features", features), ("clf", clf)])


def _xy(rows: list[dict]) -> tuple[list[str], list[str]]:
    return [model_input(r["raw_narration"], r["txn_type"]) for r in rows], [r["category"] for r in rows]


def merchant_folds(rows: list[dict]):
    """4 train/test splits where every merchant is wholly in train OR test. A random split would put
    "SWIGGY" on both sides and measure memorisation; this measures merchants the model has never seen."""
    groups = [r["merchant"] or f"row{i}" for i, r in enumerate(rows)]
    folds = StratifiedGroupKFold(n_splits=4, shuffle=True, random_state=SEED)
    return folds.split(rows, [r["category"] for r in rows], groups)


def evaluate(kind: str, base: list[dict], feedback: list[dict]) -> np.ndarray:
    """Out-of-fold predictions: every synthetic row is predicted once, by a model that never saw its merchant.
    Feedback rows only ever go into training, so scores before and after retraining are comparable."""
    pred = np.empty(len(base), dtype=object)
    for train_idx, test_idx in merchant_folds(base):
        pipe = build_pipeline(kind).fit(*_xy([base[i] for i in train_idx] + feedback))
        pred[test_idx] = pipe.predict(_xy([base[i] for i in test_idx])[0])
    return pred


def train(feedback: list[dict] | None = None) -> dict:
    """feedback: user corrections, dicts with raw_narration, txn_type, category."""
    feedback = [f for f in feedback or [] if f["category"] in CATEGORIES]
    base = generate(seed=SEED)
    y = [r["category"] for r in base]

    preds = {kind: evaluate(kind, base, feedback) for kind in ("logreg", "linear_svc_calibrated")}
    scores = {kind: f1_score(y, p, average="macro") for kind, p in preds.items()}
    best = max(scores, key=scores.get)

    # Why the merchant split matters: a random split puts the same merchants in train and test, so the model
    # "recognises" them and scores far higher than it will on merchants it has never seen.
    tr, te = train_test_split(base, test_size=0.25, random_state=SEED, stratify=y)
    random_f1 = f1_score(_xy(te)[1], build_pipeline(best).fit(*_xy(tr + feedback)).predict(_xy(te)[0]), average="macro")
    per_category = f1_score(y, preds[best], average=None, labels=CATEGORIES, zero_division=0)

    # Final model learns from everything.
    final = build_pipeline(best).fit(*_xy(base + feedback))
    return {
        "pipeline": final,
        "kind": best,
        "macro_f1": round(float(scores[best]), 4),
        "random_split_f1": round(float(random_f1), 4),
        "per_category_f1": {c: round(float(f), 4) for c, f in zip(CATEGORIES, per_category, strict=True)},
        "candidates": {k: round(float(v), 4) for k, v in scores.items()},
        "report": classification_report(y, preds[best], digits=3, zero_division=0),
        "n_train": len(base) + len(feedback),
        "n_feedback": len(feedback),
        "sklearn_version": sklearn.__version__,  # a pickle only loads safely in the same version
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def save(artifact: dict) -> None:
    path = model_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")  # per process: two workers saving at once can't mix bytes
    joblib.dump(artifact, tmp)
    os.replace(tmp, path)  # atomic: a request never loads a half-written file


def main():
    artifact = train()
    save(artifact)
    print(f"Candidates (macro F1 on unseen merchants, 4-fold grouped CV): {artifact['candidates']}")
    print(f"Kept: {artifact['kind']}\n")
    print(artifact["report"])
    print(f"Same model on a RANDOM split: macro F1 {artifact['random_split_f1']:.3f}  <- inflated by merchants seen in training\n")
    proba = artifact["pipeline"].predict_proba(_xy(generate(seed=SEED)[:5])[0])
    assert np.allclose(proba.sum(axis=1), 1)  # self-check: confidences are probabilities
    print(f"Saved {model_path()}")


if __name__ == "__main__":
    main()
