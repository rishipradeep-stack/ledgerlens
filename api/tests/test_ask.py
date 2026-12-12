from datetime import date

import pytest

from app.ask_engine import NotUnderstood, answer, closest, inr, parse, suggestions

REF = date(2026, 3, 27)


def row(day, merchant, amount, category="Food & Dining", txn_type="DEBIT", flag=False):
    return {"txn_date": day, "clean_merchant": merchant, "amount": amount, "effective_category": category,
            "txn_type": txn_type, "is_anomaly": flag}


ROWS = [
    row("2026-03-01", "Swiggy", 0.1), row("2026-03-02", "Swiggy", 0.2), row("2026-03-03", "Zomato", 300),
    row("2026-03-04", "Amazon", 999, "Shopping", flag=True),
    row("2026-03-05", "Acme", 85000, "Salary & Income", "CREDIT"),
]
MERCHANTS = [r["clean_merchant"] for r in ROWS]


def ask(question):
    return answer(parse(question, MERCHANTS, REF), ROWS)


@pytest.mark.parametrize("question, rows", [
    ("How much did I spend on Swiggy?", [{"total": 0.3}]),  # exact, not 0.30000000000000004
    ("How much did I spend on Swiggy and Zomato?", [{"total": 300.3}]),
    ("How much did I spend on Food & Dining this month?", [{"total": 300.3}]),
    ("What is my income?", [{"total": 85000.0}]),
    ("How many transactions at Swiggy?", [{"count": 2}]),
    ("How many transactions?", [{"count": 5}]),  # money in and out
    ("Top 1 merchants by total spend", [{"merchant": "Amazon", "total": 999.0}]),
])
def test_exact_answers(question, rows):
    assert ask(question)["rows"] == rows


def test_flagged_and_largest():
    assert [r["merchant"] for r in ask("Show all flagged anomalies")["rows"]] == ["Amazon"]
    assert ask("largest spend")["rows"][0]["merchant"] == "Amazon"


@pytest.mark.parametrize("question, start, end", [
    ("spend last month", date(2026, 2, 1), date(2026, 2, 28)),
    ("spend in december", date(2025, 12, 1), date(2025, 12, 31)),
    ("spend in may 2025", date(2025, 5, 1), date(2025, 5, 31)),
    ("spend in the last 7 days", date(2026, 3, 21), REF),
])
def test_periods(question, start, end):
    q = parse(question, MERCHANTS, REF)
    assert (q["start"], q["end"]) == (start, end)


@pytest.mark.parametrize("question", [
    "How much did I not spend on Swiggy?",
    "spend excluding Swiggy",
    "spend on Flipkart",  # not one of your merchants
    "spend over 500",
    "compare January and February spend",
    "spend and income",
    "tell me a joke",
    "which category did I spend on",
    "top 0 merchants",
    "drop table transactions",
])
def test_refuses_instead_of_guessing(question):
    with pytest.raises(NotUnderstood):
        parse(question, MERCHANTS, REF)


@pytest.mark.parametrize("question, total", [
    ("how much did i spend on grocerries", 120.0),
    ("spnd on swigy", 0.3),
    ("how much on cab", 80.0),
])
def test_spelling_and_everyday_words(question, total):
    rows = [*ROWS, row("2026-03-06", "Blinkit", 120), row("2026-03-07", "Ola", 80), row("2026-03-08", "Motorola", 9000, "Shopping")]
    q = parse(question, [r["clean_merchant"] for r in rows], REF)
    assert answer(q, rows)["rows"] == [{"total": total}]


@pytest.mark.parametrize("question", ["unflagged transactions", "least spend", "how much debt"])
def test_near_misses_that_change_meaning_are_not_corrected(question):
    with pytest.raises(NotUnderstood):
        parse(question, MERCHANTS, REF)


def test_cab_is_a_whole_word():
    rows = [row("2026-03-01", "Olacabs", 80), row("2026-03-02", "Olay", 500, "Shopping")]
    assert answer(parse("spend on cab", ["Olacabs", "Olay"], REF), rows)["rows"] == [{"total": 80.0}]


def test_spend_on_salary_is_not_income():
    assert ask("how much did I spend on salary")["rows"] == []


def test_indian_grouping():
    assert inr(12345678.5) == "₹1,23,45,678.50"


def test_suggestions_are_all_answerable():
    offered = suggestions(MERCHANTS, REF)
    assert "How much did I spend on Swiggy?" in offered
    assert "How much did I spend on food delivery?" in offered
    assert "How much did I spend on cab?" not in offered  # no cab merchant in this data
    assert not any("Unknown" in q for q in suggestions([*MERCHANTS, "Unknown"], REF))
    for question in offered:
        parse(question, MERCHANTS, REF)


def test_closest_suggestions_follow_the_question():
    offered = suggestions(MERCHANTS, REF)
    assert "How much did I spend on Swiggy?" in closest("why is swigy so costly", offered)
    assert closest("tell me a joke", offered) == offered[:3]
