"""End-to-end: real Supabase Auth + Postgres + RLS through the API. Needs a local stack:
`npx supabase start`, then SUPABASE_URL and SUPABASE_ANON_KEY in api/.env (or the environment)."""

import os
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import load_dotenv  # noqa: F401  (loads api/.env)
from app.main import app

URL, KEY = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_ANON_KEY")


def _supabase_up() -> bool:
    try:
        return bool(URL and KEY) and httpx.get(f"{URL}/auth/v1/health", headers={"apikey": KEY}, timeout=2).is_success
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _supabase_up(), reason="local Supabase not running")
client = TestClient(app)


def _new_user() -> dict:
    r = httpx.post(
        f"{URL}/auth/v1/signup",
        headers={"apikey": KEY},
        json={"email": f"{uuid.uuid4().hex[:12]}@ledgerlens.test", "password": "local-test-password"},
    )
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def alice():
    headers = _new_user()
    r = client.post("/api/demo/seed", headers=headers)
    assert r.status_code == 201, r.text
    assert (r.json()["parsed"], r.json()["inserted"], r.json()["duplicates_skipped"]) == (150, 150, 0)
    return headers


def test_rejects_missing_and_fake_tokens():
    assert client.get("/api/transactions").status_code == 401
    assert client.get("/api/transactions", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_demo_seed_only_once(alice):
    assert client.post("/api/demo/seed", headers=alice).status_code == 409


def test_overlapping_upload_skips_duplicates(alice):
    csv = open("app/demo/demo_statement.csv", "rb").read() + b"\n"  # different bytes, same rows
    r = client.post("/api/statements/upload", headers=alice, data={"bank_name": "HDFC"},
                    files={"file": ("again.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    assert (r.json()["inserted"], r.json()["duplicates_skipped"]) == (0, 150)


def test_pagination_and_filters(alice):
    page = client.get("/api/transactions", headers=alice, params={"limit": 20}).json()
    assert (page["total"], len(page["items"])) == (150, 20)
    dates = [t["txn_date"] for t in page["items"]]
    assert dates == sorted(dates, reverse=True)

    page2 = client.get("/api/transactions", headers=alice, params={"limit": 20, "offset": 20}).json()
    assert not {t["id"] for t in page["items"]} & {t["id"] for t in page2["items"]}

    credits = client.get("/api/transactions", headers=alice, params={"txn_type": "CREDIT", "limit": 200}).json()
    assert credits["total"] > 0 and all(t["txn_type"] == "CREDIT" for t in credits["items"])

    jan = client.get("/api/transactions", headers=alice,
                     params={"start_date": "2026-01-01", "end_date": "2026-01-31", "limit": 200}).json()
    assert 0 < jan["total"] < 150 and all(t["txn_date"].startswith("2026-01") for t in jan["items"])

    swiggy = client.get("/api/transactions", headers=alice, params={"search": "swiggy"}).json()
    assert swiggy["total"] > 0 and all("swiggy" in t["raw_narration"].lower() for t in swiggy["items"])

    weird = client.get("/api/transactions", headers=alice, params={"search": "a,b)(\"*"})
    assert weird.status_code == 200  # filter syntax characters can't break the query

    past_end = client.get("/api/transactions", headers=alice, params={"offset": 10_000})
    assert past_end.status_code == 416 and "only 150 rows" in past_end.json()["detail"]


def test_category_correction(alice):
    txn = client.get("/api/transactions", headers=alice, params={"search": "swiggy", "limit": 1}).json()["items"][0]
    r = client.patch(f"/api/transactions/{txn['id']}/category", headers=alice, json={"category": "Food & Dining"})
    assert r.status_code == 200, r.text
    assert (r.json()["user_corrected_category"], r.json()["effective_category"]) == ("Food & Dining", "Food & Dining")

    by_cat = client.get("/api/transactions", headers=alice, params={"category": "Food & Dining"}).json()
    assert txn["id"] in {t["id"] for t in by_cat["items"]}

    bad = client.patch(f"/api/transactions/{txn['id']}/category", headers=alice, json={"category": "Nope"})
    assert bad.status_code == 422


def test_other_user_sees_and_changes_nothing(alice):
    bob = _new_user()
    assert client.get("/api/transactions", headers=bob).json()["total"] == 0
    txn_id = client.get("/api/transactions", headers=alice, params={"limit": 1}).json()["items"][0]["id"]
    r = client.patch(f"/api/transactions/{txn_id}/category", headers=bob, json={"category": "Other"})
    assert r.status_code == 404
