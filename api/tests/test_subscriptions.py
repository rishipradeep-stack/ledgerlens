"""Phase 6: recurring charge detection."""

from datetime import date, timedelta

from app.ml.subscriptions import detect_subscriptions
from app.parser import parse_statement
from tests.test_ml import DEMO


def _charges(merchant, amounts_and_dates):
    return [{"txn_date": d, "clean_merchant": merchant, "amount": a, "category": "Subscriptions"} for a, d in amounts_and_dates]


def test_demo_statement():
    txns, _ = parse_statement(DEMO, "demo.csv")
    subs = detect_subscriptions([t for t in txns if t["txn_type"] == "DEBIT"])
    assert [(s["merchant"], s["amount"]) for s in subs] == [
        ("Ramesh Kumar", 22000), ("Netflix", 649), ("YouTube Premium", 149), ("Spotify", 139),
    ]  # Netflix's planted double charge doesn't hide it; random Airtel and Apollo bills aren't subscriptions
    netflix = subs[1]
    assert (netflix["charges"], netflix["last_charge"], netflix["next_expected"]) == (3, date(2026, 3, 7), date(2026, 4, 7))
    assert (netflix["monthly_amount"], netflix["annual_amount"]) == (649, 7788)


def test_monthly_with_small_price_changes_and_date_jitter():
    subs = detect_subscriptions(_charges("Spotify", [
        (119, date(2026, 1, 5)), (119, date(2026, 2, 7)), (129, date(2026, 3, 4)), (129, date(2026, 4, 6)),
    ]))
    assert [(s["merchant"], s["cadence"], s["charges"]) for s in subs] == [("Spotify", "monthly", 4)]


def test_yearly():
    [sub] = detect_subscriptions(_charges("Amazon Prime", [
        (1499, date(2024, 2, 10)), (1499, date(2025, 2, 11)), (1499, date(2026, 2, 9)),
    ]))
    assert (sub["cadence"], sub["monthly_amount"], sub["annual_amount"]) == ("yearly", 124.92, 1499)
    assert sub["next_expected"] == date(2027, 2, 10)


def test_two_charges_are_not_enough():
    assert detect_subscriptions(_charges("Netflix", [(649, date(2026, 1, 6)), (649, date(2026, 2, 6))])) == []


def test_amount_outside_10_percent_breaks_the_chain():
    assert detect_subscriptions(_charges("Gym", [
        (1000, date(2026, 1, 1)), (1000, date(2026, 2, 1)), (1200, date(2026, 3, 1)),
    ])) == []


def test_frequent_same_price_orders_are_not_a_subscription():
    orders = [(300, date(2026, 1, 1) + timedelta(days=d)) for d in range(0, 90, 3)]
    assert detect_subscriptions(_charges("Swiggy", orders)) == []


def test_same_amount_on_drifting_dates_is_not_a_subscription():
    assert detect_subscriptions(_charges("Apollo Pharmacy", [
        (964.52, date(2026, 1, 13)), (982.95, date(2026, 2, 15)), (983.48, date(2026, 3, 20)),
    ])) == []


def test_cancelled_subscription_is_dropped():
    old = _charges("Netflix", [(649, date(2026, 1, 6)), (649, date(2026, 2, 6)), (649, date(2026, 3, 6))])
    assert detect_subscriptions(old, as_of=date(2026, 3, 30))[0]["merchant"] == "Netflix"
    assert detect_subscriptions(old, as_of=date(2026, 6, 1)) == []


def test_atm_and_unknown_are_skipped():
    monthly = [(5000, date(2026, m, 1)) for m in (1, 2, 3)]
    assert detect_subscriptions(_charges("ATM Cash", monthly) + _charges("Unknown", monthly)) == []
