"""Phase 7: the Python SQL guard, answer formatting, and the LLM being optional. Database-backed tests
(RLS isolation, the database's own guardrails, the timeout) are in test_integration.py."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.routes.ask import _answer, inr
from app.sql_guard import ALLOWED_CALLS, UnsafeQuery, check

MIGRATION = Path(__file__).parents[2] / "supabase" / "migrations" / "20261209000000_ask_your_money.sql"


@pytest.mark.parametrize("sql, reason", [
    ("DROP TABLE transactions", "single SELECT"),
    ("UPDATE transactions SET amount = 0", "single SELECT"),
    ("DELETE FROM transactions", "single SELECT"),
    ("SELECT * FROM pg_catalog.pg_tables", "transactions and statements"),
    ("select * from information_schema.tables", "transactions and statements"),
    ("select 1; drop table transactions", "one statement"),
    ("select 1; select 2", "one statement"),
    ("select * from transactions -- and more", "comments"),
    ("select * /* hidden */ from transactions", "comments"),
    ("with gone as (delete from transactions returning *) select * from gone", "single SELECT"),
    ("select * from transactions for update", "only reading"),
    ("select * into backup from transactions", "only reading"),
    ("select set_config('request.jwt.claims', '{}', true)", "set_config() is not an allowed function"),
    ("select pg_sleep(10)", "transactions and statements"),
    ("select query_to_xml('select 1', true, true, '')", "query_to_xml() is not an allowed"),
    ("select * from categories", "not categories"),
    ("select * from auth.users", "not auth"),
    ('select "amount" from transactions', "quoted identifiers"),
    ("select $$x$$", "dollar quotes"),
    ("", "empty"),
    ("select 1" + " " * 2000 + ", 2", "longer than"),
])
def test_guard_blocks(sql, reason):
    with pytest.raises(UnsafeQuery, match=re.escape(reason)):
        check(sql)


@pytest.mark.parametrize("sql", [
    "select sum(amount) as total from transactions where effective_category = 'Food & Dining' and txn_type = 'DEBIT'",
    "SELECT clean_merchant, SUM(amount) AS total FROM transactions WHERE txn_type = 'DEBIT' GROUP BY clean_merchant ORDER BY total DESC",
    "select t.txn_date, s.filename from transactions t left join statements s on s.id = t.statement_id",
    "select extract(month from txn_date) as m, count(*) filter (where is_anomaly) as n from transactions group by 1",
    "select to_char(date_trunc('month', txn_date), 'Mon YYYY') as month, sum(amount) from transactions group by 1",
    "select * from transactions where amount > (select avg(amount) * 3 from transactions) and txn_type in ('DEBIT')",
])
def test_guard_allows_ordinary_questions(sql):
    assert check(sql) == f"{sql}\nLIMIT 100"


def test_guard_keeps_an_existing_limit_and_drops_a_trailing_semicolon():
    assert check("select * from transactions order by amount desc limit 5;") == "select * from transactions order by amount desc limit 5"


def test_allowlist_matches_the_database():
    """The database function is the real gate; the two lists drifting apart would only confuse users."""
    body = MIGRATION.read_text(encoding="utf-8")
    sql_list = re.search(r"allowed_calls constant text\[\] := array\[(.*?)\];", body, re.DOTALL).group(1)
    assert set(re.findall(r"'(\w+)'", sql_list)) == ALLOWED_CALLS


@pytest.mark.parametrize("amount, text", [
    (0, "₹0.00"), (649, "₹649.00"), (1234.5, "₹1,234.50"), (255000, "₹2,55,000.00"), (12345678.9, "₹1,23,45,678.90"),
    (-1500, "-₹1,500.00"),
])
def test_inr_uses_indian_grouping(amount, text):
    assert inr(amount) == text


def test_answer_comes_from_the_rows():
    assert _answer("Food spend", "inr", [{"total": 4321.5}]) == "Food spend: ₹4,321.50"
    assert _answer("Anomalies", "count", [{"n": 5}]) == "Anomalies: 5"
    assert _answer("Food spend", "inr", [{"total": None}]) == "Food spend: nothing found."
    assert _answer("Top merchants", "inr", [{"m": "Swiggy", "t": 1}, {"m": "Zomato", "t": 2}]) == "Top merchants: 2 rows."
    assert _answer("Anything", "none", []) == "Anything: nothing found."


def test_ask_works_without_ollama_using_local_engine(monkeypatch):
    import numpy as np

    from app import ask_engine
    from app.routes import ask as ask_route

    monkeypatch.setenv("OLLAMA_MODEL", "")
    monkeypatch.setattr(ask_engine, "_ANCHOR_EMBEDDINGS", None)

    def fake_encode(texts):
        out = []
        for t in texts:
            tl = t.lower()
            if "spent" in tl or "debits" in tl or "swiggy" in tl or "food" in tl:
                out.append([1.0, 0.0, 0.0, 0.0])
            elif "income" in tl or "salary" in tl:
                out.append([0.0, 1.0, 0.0, 0.0])
            else:
                out.append([0.0, 0.0, 1.0, 0.0])
        return np.asarray(out, dtype=np.float32)

    monkeypatch.setattr(ask_engine, "encode_texts", fake_encode)

    sample_rows = [
        {
            "id": "1", "txn_date": "2026-10-05", "raw_narration": "UPI/123/SWIGGY",
            "clean_merchant": "Swiggy", "txn_type": "DEBIT", "amount": 450.0,
            "effective_category": "Food & Dining", "is_anomaly": False,
        },
        {
            "id": "2", "txn_date": "2026-10-06", "raw_narration": "NEFT-SALARY",
            "clean_merchant": "Acme", "txn_type": "CREDIT", "amount": 85000.0,
            "effective_category": "Income", "is_anomaly": False,
        },
    ]

    class FakeQuery:
        def __init__(self, rows):
            self._rows = rows

        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def gte(self, *_a):
            return self

        def lte(self, *_a):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            return type("Resp", (), {"data": self._rows})()

    class FakeDB:
        def table(self, _name):
            return FakeQuery(sample_rows)

    monkeypatch.setattr(ask_route, "user_client", lambda _tok: FakeDB())
    app.dependency_overrides[get_current_user] = lambda: type("U", (), {"id": "u1", "token": "t1"})()
    try:
        r = TestClient(app).post("/api/ask", json={"question": "How much did I spend on Swiggy this month?"})
    finally:
        app.dependency_overrides.clear()

    assert r.status_code == 200
    body = r.json()
    assert body["total_amount"] == 450.0
    assert body["transaction_count"] == 1
    assert "₹450.00" in body["answer"]
    assert body["highlights"] and "Swiggy" in body["highlights"][0]


def test_ask_engine_date_windows():
    from datetime import date

    from app.ask_engine import parse_date_window

    anchor = date(2026, 10, 15)
    assert parse_date_window("spent this month", anchor) == (date(2026, 10, 1), date(2026, 10, 15), "Oct 2026")
    assert parse_date_window("spent last month", anchor) == (date(2026, 9, 1), date(2026, 9, 30), "Sep 2026")
    assert parse_date_window("last 7 days", anchor) == (date(2026, 10, 9), date(2026, 10, 15), "last 7 days")
    assert parse_date_window("in aug 2026", anchor) == (date(2026, 8, 1), date(2026, 8, 31), "Aug 2026")


def test_ask_requires_sign_in():
    assert TestClient(app).post("/api/ask", json={"question": "How much did I spend?"}).status_code == 401
