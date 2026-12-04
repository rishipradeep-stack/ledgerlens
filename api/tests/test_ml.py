import sys
from datetime import date
from pathlib import Path

import pytest

from app.ml.anomaly import detect
from app.ml.predictor import categorize, get_artifact
from app.parser import parse_statement

sys.path.insert(0, str(Path(__file__).parents[2] / "ml"))  # the demo statement's generator and labels
from generate_sample import generate

DEMO = (Path(__file__).parents[1] / "app" / "demo" / "demo_statement.csv").read_bytes()


@pytest.fixture(scope="module")
def demo():
    txns, _ = parse_statement(DEMO, "demo.csv")
    labels = generate(150, 3, 42)  # same seed that produced demo_statement.csv
    assert len(txns) == len(labels)
    for t, (category, _, _) in zip(txns, categorize(txns), strict=True):
        t["category"] = category
    return txns, labels


def test_model_scores_on_unseen_merchants():
    artifact = get_artifact()
    assert artifact["macro_f1"] >= 0.6  # honest score: merchants held out; random splits score ~0.95


@pytest.mark.parametrize("narration, txn_type, category", [
    ("UPI/418293841/SWIGGYINSTAMART/OKICICI", "DEBIT", "Food & Dining"),
    ("UPI-ZOMATOPAY-zomato.order@hdfcbank-HDFC0000240-1234-PAYMENT", "DEBIT", "Food & Dining"),
    ("ACH-DR-NETFLIX-99812", "DEBIT", "Subscriptions"),
    ("POS 4312XXXXXXXX1234 AMAZON PRIME", "DEBIT", "Subscriptions"),
    ("POS 4312XXXXXXXX1234 AMAZON PAY", "DEBIT", "Shopping"),
    ("NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY JAN2026", "CREDIT", "Salary & Income"),
    ("ATW-4312XXXXXXXX1234-S1AW2231-BANGALORE", "DEBIT", "Transfers & UPI"),
    ("IMPS-55512-RAMESH KUMAR-SBIN-XXXXXXX4821-RENT JAN2026", "DEBIT", "Bills & Utilities"),
    ("UPI/77123/OLACABS/YBL", "DEBIT", "Travel & Commute"),
])
def test_known_patterns(narration, txn_type, category):
    [(predicted, confidence, source)] = categorize([{"raw_narration": narration, "txn_type": txn_type}])
    assert predicted == category
    assert 0 < confidence <= 1 and source in ("rule", "ml")


def test_demo_statement_categories(demo):
    txns, labels = demo
    correct = sum(t["category"] == label[6] for t, label in zip(txns, labels, strict=True))
    assert correct >= 145  # 150 rows of merchants the model knows


def test_demo_anomalies_all_found_no_false_alarms(demo):
    txns, labels = demo
    flags = detect([], txns)
    assert [f for f, _ in flags] == [bool(label[8]) for label in labels]
    reasons = [r for f, r in flags if f]
    assert "Charged twice on the same day by Netflix" in reasons
    assert any("x higher than your typical Shopping spend" in r for r in reasons)  # exact ratio shifts after retraining


def _debit(amount, merchant="Shop", category="Shopping", day=1, txn_type="DEBIT"):
    return {"txn_date": date(2026, 1, day), "clean_merchant": merchant, "txn_type": txn_type, "amount": amount, "category": category}


def test_small_history_uses_zscore():
    history = [_debit(a, merchant=f"M{i}", day=i + 1) for i, a in enumerate([300, 450, 500, 350, 400, 420, 380, 500])]
    [(flag, reason)] = detect(history, [_debit(5000, merchant="Big", day=20)])
    assert flag and reason == "11.9x higher than your typical Shopping spend (₹420)"
    assert detect(history, [_debit(600, merchant="Normal", day=20)]) == [(False, None)]


def test_recurring_rent_and_credits_are_never_spikes():
    history = [_debit(a, merchant=f"M{i}", category="Bills & Utilities", day=i + 1) for i, a in enumerate([500, 700, 600, 800, 650])]
    history += [_debit(22000, merchant="Landlord", category="Bills & Utilities", day=d) for d in (3, 13)]
    rent = _debit(22000, merchant="Landlord", category="Bills & Utilities", day=23)
    bonus = _debit(500000, merchant="Employer", category="Salary & Income", day=25, txn_type="CREDIT")
    assert detect(history, [rent, bonus]) == [(False, None), (False, None)]


def test_rows_without_a_category_use_the_overall_baseline():
    # transactions saved before Phase 3 have no category; the reason must not say "None"
    history = [_debit(a, merchant=f"M{i}", category=None, day=i + 1) for i, a in enumerate([300, 450, 500, 350, 400, 420, 380, 500])]
    [(flag, reason)] = detect(history, [_debit(5000, merchant="Big", category=None, day=20)])
    assert flag and reason.startswith("11.9x higher than your typical spend")
