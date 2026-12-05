from datetime import date
from pathlib import Path

import pytest

from app.ml.predictor import categorize
from app.sms_parser import MAX_MESSAGES, parse_one, parse_sms, split_messages

SAMPLES = (Path(__file__).parent / "sample_sms.txt").read_text(encoding="utf-8")  # HDFC, SBI, ICICI, Axis + OTP + promo


def test_sample_alerts_from_four_banks():
    txns, warnings = parse_sms(SAMPLES)
    got = [(t["txn_date"], t["txn_type"], t["amount"], t["payment_mode"], t["clean_merchant"], t["balance"]) for t in txns]
    assert got == [
        (date(2026, 12, 4), "DEBIT", 450.0, "UPI", "Swiggy", None),  # HDFC UPI
        (date(2026, 12, 5), "DEBIT", 649.0, "UPI", "Netflix", None),  # HDFC "Sent ... To"
        (date(2026, 12, 4), "DEBIT", 120.0, "UPI", "Rapido", None),  # SBI "debited by 120.0", no currency
        (date(2026, 12, 1), "CREDIT", 85000.0, "OTHER", "Acme Tech", 123456.0),  # SBI salary credit
        (date(2026, 12, 3), "DEBIT", 1299.0, "UPI", "Croma", None),  # ICICI "; X credited"
        (date(2026, 12, 2), "DEBIT", 299.0, "UPI", "Zomato", None),  # Axis UPI/P2M
        (date(2026, 12, 2), "DEBIT", 2499.0, "CARD", "Amazon", None),  # Axis card; the card limit is not the amount
        (date(2026, 12, 1), "DEBIT", 5000.0, "ATM", "ATM Cash", 118456.0),
        (date(2026, 12, 3), "CREDIT", 10000.0, "NEFT", "Rahul Sharma", 128456.0),
    ]
    assert [w.split(":")[0] for w in warnings] == ["Skipped (not a debit or credit alert)"] * 2  # OTP and promo


def test_alerts_categorize_like_statement_rows():
    txns, _ = parse_sms(SAMPLES)
    categories = [c for c, _, _ in categorize(txns)]
    assert categories == [
        "Food & Dining", "Subscriptions", "Travel & Commute", "Salary & Income", "Shopping", "Food & Dining",
        "Shopping", "Transfers & UPI", "Transfers & UPI",
    ]


def test_one_alert_per_line_without_blank_lines():
    assert len(split_messages("Rs 1 debited on 01-12-26 to A\nRs 2 debited on 01-12-26 to B\n")) == 2
    assert len(split_messages("Rs 1 debited\non 01-12-26\n\nRs 2 debited on 01-12-26")) == 2  # blank lines win


def test_identical_alerts_are_both_kept():
    txns, _ = parse_sms("Rs.100.00 debited on 01-12-26 to VPA chai@ybl UPI Ref 123456\n" * 2)
    assert [t["occurrence_index"] for t in txns] == [1, 2]  # two real ₹100 payments, not a duplicate


@pytest.mark.parametrize("sms, reason", [
    ("Your OTP is 123456", "not a debit or credit alert"),
    ("Your OTP for debit card transaction of Rs 500.00 on 04/12/26 is 123456. Do not share.", "not a debit or credit alert"),
    ("Apply for a credit card of Rs 50000 limit on 04/12/26", "not a debit or credit alert"),
    ("Your a/c was debited on 01-12-26", "no amount"),
    ("Rs 500 debited from a/c XX12", "no date"),
])
def test_skip_reasons(sms, reason):
    assert parse_one(sms) == reason


def test_sbi_has_credit_and_debit_upi_drc_alerts():
    text = (
        "Your A/C XXXXXXXXXX has credit for UPI/DRC/418293841012/ of Rs 500.00 on 04/12/26. Avl Bal Rs 1234.50.-SBI\n"
        "Your A/C XXXXXXXXXX has debit for UPI/DRC/ABCDEFGHIJK/ of Rs 250.50 on 04/12/26. Avl Bal Rs 1000.-SBI\n"
        "Your A/C XXXXXXXXXX has debit for UPI/DRC/418293841012/SWIGGY/ of Rs 199.00 on 04/12/26. Avl Bal Rs 801.-SBI\n"
        "Your Credit Card XX1234 was charged Rs 799.00 at AMAZON on 04/12/26."
    )
    txns, warnings = parse_sms(text)
    assert warnings == []
    assert [(t["txn_type"], t["amount"], t["txn_date"], t["payment_mode"], t["clean_merchant"], t["balance"]) for t in txns] == [
        ("CREDIT", 500.0, date(2026, 12, 4), "UPI", "Unknown", 1234.5),
        ("DEBIT", 250.5, date(2026, 12, 4), "UPI", "Abcdefghijk", 1000.0),
        ("DEBIT", 199.0, date(2026, 12, 4), "UPI", "Swiggy", 801.0),
        ("DEBIT", 799.0, date(2026, 12, 4), "CARD", "Amazon", None),
    ]


def test_wrapped_single_sms_without_blank_lines():
    wrapped = "Your A/C XXXXXXXXXX has credit for UPI/DRC/418293841012/\nof Rs 500.00 on 04/12/26. Avl Bal Rs 1234.50.-SBI"
    txns, warnings = parse_sms(wrapped)
    assert warnings == []
    assert len(txns) == 1
    assert (txns[0]["txn_type"], txns[0]["amount"], txns[0]["balance"]) == ("CREDIT", 500.0, 1234.5)


def test_limits():
    with pytest.raises(ValueError):
        parse_sms("   \n  ")
    with pytest.raises(ValueError):
        parse_sms("\n".join(["Rs 1 debited on 01-12-26"] * (MAX_MESSAGES + 1)))
