"""Per-user spending anomalies: flags debits that are unusual FOR THIS USER, with a reason a person can read.

1. Duplicate charge: same merchant, same amount, same day.
2. Spike: unusually large compared with the user's typical spend in that category.
   - 20+ debits: Isolation Forest decides what's unusual.
   - fewer: a z-score on log(amount) (too little data to fit a forest).
   Either way a spike must also be >= 3x the typical amount, so every flag has a plain explanation.
Recurring payments (rent, EMIs: same merchant at a similar amount on other days) are never spikes.
"""

from collections import defaultdict
from statistics import median

import numpy as np
from sklearn.ensemble import IsolationForest

MIN_FOR_FOREST = 20
MIN_BASELINE = 5  # need this many debits before a "typical" amount means anything
RATIO_GATE = 3.0
Z_GATE = 2.5


def _is_recurring(i: int, debits: list[dict]) -> bool:
    d = debits[i]
    similar = [o for j, o in enumerate(debits) if j != i and o["clean_merchant"] == d["clean_merchant"]
               and str(o["txn_date"]) != str(d["txn_date"]) and abs(o["amount"] - d["amount"]) <= 0.25 * d["amount"]]
    return len(similar) >= 2


def detect(history: list[dict], new: list[dict]) -> list[tuple[bool, str | None]]:
    """history: the user's saved transactions; new: this upload. Each needs txn_date, clean_merchant,
    txn_type, amount, category. Returns (is_anomaly, reason) for each row of `new`, in order."""
    result: list[tuple[bool, str | None]] = [(False, None)] * len(new)
    past = [r for r in history if r["txn_type"] == "DEBIT"]
    new_debits = [i for i, r in enumerate(new) if r["txn_type"] == "DEBIT"]
    rows = past + [new[i] for i in new_debits]
    new_pos = {len(past) + k: i for k, i in enumerate(new_debits)}  # position in rows -> index in new
    if not new_pos:
        return result

    # 1. duplicate charges
    same_day = defaultdict(list)
    for p, r in enumerate(rows):
        same_day[(str(r["txn_date"]), r["clean_merchant"], round(r["amount"], 2))].append(p)
    for p, i in new_pos.items():
        r = rows[p]
        if len(same_day[(str(r["txn_date"]), r["clean_merchant"], round(r["amount"], 2))]) > 1:
            result[i] = (True, f"Charged twice on the same day by {r['clean_merchant']}")

    # 2. spikes: median, not mean, so one huge purchase can't hide itself by inflating the "typical" amount
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r["amount"])
    overall = median(r["amount"] for r in rows)
    baselines = []
    for r in rows:
        cat_amounts = by_cat[r["category"]]
        if r["category"] and len(cat_amounts) >= MIN_BASELINE:  # rows saved before Phase 3 have no category
            baselines.append((median(cat_amounts), f"your typical {r['category']} spend"))
        elif len(rows) >= MIN_BASELINE:
            baselines.append((overall, "your typical spend"))
        else:
            baselines.append((None, ""))
    ratios = np.array([r["amount"] / b if b else 1.0 for r, (b, _) in zip(rows, baselines, strict=True)])
    log_amounts = np.log1p([r["amount"] for r in rows])

    if len(rows) >= MIN_FOR_FOREST:
        forest = IsolationForest(n_estimators=200, random_state=0)
        unusual = forest.fit_predict(np.column_stack([log_amounts, np.log(ratios)])) == -1
    else:
        std = log_amounts.std()
        unusual = (log_amounts - log_amounts.mean()) / std >= Z_GATE if std > 0 else np.zeros(len(rows), bool)

    for p, i in new_pos.items():
        if result[i][0] or not unusual[p] or ratios[p] < RATIO_GATE or _is_recurring(p, rows):
            continue
        base, label = baselines[p]
        result[i] = (True, f"{ratios[p]:.1f}x higher than {label} (₹{base:,.0f})")
    return result

