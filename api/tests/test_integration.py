"""End-to-end: real Supabase Auth + Postgres + RLS through the API. Needs a local stack:
`npx supabase start`, then SUPABASE_URL and SUPABASE_ANON_KEY in api/.env (or the environment)."""

import base64
import json
import os
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import load_dotenv  # noqa: F401  (loads api/.env)
from app.main import app

os.environ["ALLOWED_EMAILS"] = ""  # test users have random emails; a personal allowlist in .env must not block them
URL, KEY = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_ANON_KEY")
SERVICE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")  # tests only, to make an admin user; the API never uses it


def _supabase_up() -> bool:
    try:
        return bool(URL and KEY) and httpx.get(f"{URL}/auth/v1/health", headers={"apikey": KEY}, timeout=2).is_success
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _supabase_up(), reason="local Supabase not running")
client = TestClient(app)


def _load(headers):
    csv = Path("app/demo/demo_statement.csv").read_bytes()
    return client.post("/api/statements/upload", headers=headers, files={"file": ("statement.csv", csv, "text/csv")})


def _new_user(admin: bool = False) -> dict:
    credentials = {"email": f"{uuid.uuid4().hex[:12]}@ledgerlens.test", "password": "local-test-password"}
    r = httpx.post(f"{URL}/auth/v1/signup", headers={"apikey": KEY}, json=credentials)
    r.raise_for_status()
    if admin:
        service = {"apikey": SERVICE_KEY, "Authorization": f"Bearer {SERVICE_KEY}"}
        httpx.put(f"{URL}/auth/v1/admin/users/{r.json()['user']['id']}", headers=service,
                  json={"app_metadata": {"role": "admin"}}).raise_for_status()
        # sign in again so the new token carries the admin role
        r = httpx.post(f"{URL}/auth/v1/token?grant_type=password", headers={"apikey": KEY}, json=credentials)
        r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def alice():
    headers = _new_user()
    r = _load(headers)
    assert r.status_code == 201, r.text
    assert (r.json()["parsed"], r.json()["inserted"], r.json()["duplicates_skipped"], r.json()["anomalies"]) == (150, 150, 0, 5)
    return headers


def test_rejects_missing_and_fake_tokens():
    assert client.get("/api/transactions").status_code == 401
    assert client.get("/api/transactions", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def _edit_payload(token: str, **changes) -> str:
    """Change a signed token's payload but keep the old signature, like an attacker would."""
    header, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    forged = base64.urlsafe_b64encode(json.dumps({**claims, **changes}).encode()).rstrip(b"=").decode()
    return f"{header}.{forged}.{signature}"


def test_tokens_are_verified_locally(alice):
    token = alice["Authorization"].removeprefix("Bearer ")
    bad = {
        "forged user": _edit_payload(token, sub=str(uuid.uuid4())),
        "forged admin": _edit_payload(token, app_metadata={"role": "admin"}),
        "expired": _edit_payload(token, exp=int(time.time()) - 10),
        "public anon key": KEY,
    }
    for name, t in bad.items():
        assert client.get("/api/ml/model", headers={"Authorization": f"Bearer {t}"}).status_code == 401, name
    assert client.get("/api/ml/model", headers=alice).status_code == 200


def test_demo_seed_only_once(alice):
    assert _load(alice).status_code == 409


def test_overlapping_upload_skips_duplicates(alice):
    csv = Path("app/demo/demo_statement.csv").read_bytes() + b"\n"  # different bytes, same rows
    r = client.post("/api/statements/upload", headers=alice, data={"bank_name": "HDFC"},
                    files={"file": ("again.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    assert (r.json()["inserted"], r.json()["duplicates_skipped"]) == (0, 150)


def test_double_charge_without_balance_column_is_kept():
    user = _new_user()
    chai = b"05/02/26,UPI/1/CHAI POINT,40.00,\n"
    first = b"Date,Narration,Debit,Credit\n" + chai * 2
    overlap = first + b"06/02/26,UPI/1/CHAI POINT,40.00,\n"
    results = [
        client.post("/api/statements/upload", headers=user, files={"file": (name, csv, "text/csv")}).json()
        for name, csv in [("feb-a.csv", first), ("feb-b.csv", overlap)]
    ]
    assert [(r["inserted"], r["duplicates_skipped"]) for r in results] == [(2, 0), (1, 2)]


def test_pagination_and_filters(alice):
    page = client.get("/api/transactions", headers=alice, params={"limit": 20}).json()
    assert (page["total"], len(page["items"])) == (150, 20)
    dates = [t["txn_date"] for t in page["items"]]
    assert dates == sorted(dates, reverse=True)

    page2 = client.get("/api/transactions", headers=alice, params={"limit": 20, "offset": 20}).json()
    assert not {t["id"] for t in page["items"]} & {t["id"] for t in page2["items"]}

    credits = client.get("/api/transactions", headers=alice, params={"txn_type": "CREDIT", "limit": 100}).json()
    assert credits["total"] > 0 and all(t["txn_type"] == "CREDIT" for t in credits["items"])

    jan = client.get("/api/transactions", headers=alice,
                     params={"start_date": "2026-01-01", "end_date": "2026-01-31", "limit": 100}).json()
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


def test_saved_rows_have_predictions_and_anomaly_reasons(alice):
    p1 = client.get("/api/transactions", headers=alice, params={"limit": 100, "offset": 0}).json()["items"]
    p2 = client.get("/api/transactions", headers=alice, params={"limit": 100, "offset": 100}).json()["items"]
    rows = p1 + p2
    assert all(t["category"] and 0 < t["confidence_score"] <= 1 and t["prediction_source"] in ("rule", "ml") for t in rows)
    assert {t["prediction_source"] for t in rows} == {"rule", "ml"}  # known brands skip the model
    flagged = client.get("/api/transactions", headers=alice, params={"is_anomaly": True}).json()
    assert flagged["total"] == 5 and all(t["anomaly_reason"] for t in flagged["items"])


def test_predict_endpoint(alice):
    r = client.post("/api/ml/predict", headers=alice,
                    json={"transactions": [{"raw_narration": "UPI/1/SWIGGYINSTAMART/OKICICI", "txn_type": "DEBIT"}]})
    assert r.status_code == 200 and r.json()[0]["category"] == "Food & Dining" and r.json()[0]["source"] == "rule"
    assert client.get("/api/ml/model", headers=alice).json()["macro_f1"] > 0.5


def test_subscriptions(alice):
    body = client.get("/api/subscriptions", headers=alice).json()
    assert {(s["merchant"], s["amount"], s["cadence"]) for s in body["subscriptions"]} == {
        ("Netflix", 649, "monthly"), ("Spotify", 139, "monthly"), ("YouTube Premium", 149, "monthly"),
        ("Ramesh Kumar", 22000, "monthly"),  # rent paid to the landlord every month
    }
    assert body["monthly_total"] == 649 + 139 + 149 + 22000 and body["as_of"] == "2026-03-27"
    assert client.get("/api/subscriptions", headers=_new_user()).json() == {
        "subscriptions": [], "monthly_total": 0, "annual_total": 0, "as_of": None}


def test_retrain_is_admin_only(alice):
    assert client.post("/api/ml/retrain-from-feedback", headers=alice).status_code == 403


@pytest.mark.skipif(not SERVICE_KEY, reason="needs SUPABASE_SERVICE_ROLE_KEY to create an admin")
def test_admin_retrain_uses_corrections():
    admin = _new_user(admin=True)
    assert _load(admin).status_code == 201
    txn = client.get("/api/transactions", headers=admin, params={"search": "qwerty"}).json()["items"][0]
    client.patch(f"/api/transactions/{txn['id']}/category", headers=admin, json={"category": "Transfers & UPI"})

    r = client.post("/api/ml/retrain-from-feedback", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["feedback_rows"] >= 1 and body["candidate"]["n_feedback"] >= 1
    assert body["promoted"] == (body["candidate"]["macro_f1"] >= body["previous"]["macro_f1"])


# --- Ask Your Money: rules only, real database ---


def test_ask_answers_from_the_users_rows_only(alice):
    r = client.post("/api/ask", headers=alice, json={"question": "How many flagged anomalies?"})
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [{"count": 5}]
    other = client.post("/api/ask", headers=_new_user(), json={"question": "How much did I spend?"})
    assert other.json()["rows"] == []


def test_ask_refuses_what_it_does_not_understand(alice):
    r = client.post("/api/ask", headers=alice, json={"question": "drop table transactions"})
    assert r.status_code == 422 and "won't guess" in r.json()["detail"]["message"]
    assert len(r.json()["detail"]["suggestions"]) == 3


def test_ask_suggestions_need_a_login_and_use_own_merchants(alice):
    assert client.get("/api/ask/suggestions").status_code in (401, 403)
    mine = client.get("/api/ask/suggestions", headers=alice).json()
    theirs = client.get("/api/ask/suggestions", headers=_new_user()).json()
    assert len(mine) > len(theirs)  # a new user gets the general questions only


# --- Phase 8: bank SMS import, model transparency, delete my data ---

SMS = (Path(__file__).parent / "sample_sms.txt").read_text(encoding="utf-8")


def test_sms_preview_saves_nothing_then_import_saves_once():
    user = _new_user()
    preview = client.post("/api/statements/parse-sms", headers=user, json={"text": SMS})
    assert preview.status_code == 200 and preview.json()["count"] == 9 and len(preview.json()["warnings"]) == 2
    assert client.get("/api/transactions", headers=user).json()["total"] == 0

    r = client.post("/api/statements/import-sms", headers=user, json={"text": SMS, "bank_name": "Mixed"})
    assert r.status_code == 201, r.text
    assert (r.json()["inserted"], r.json()["filename"], r.json()["bank_name"]) == (9, "Bank SMS (9 alerts)", "Mixed")
    rows = client.get("/api/transactions", headers=user).json()["items"]
    assert {t["clean_merchant"]: t["effective_category"] for t in rows}["Swiggy"] == "Food & Dining"
    assert all(t["prediction_source"] for t in rows)

    # the same paste again, even re-spaced, is refused; a paste that overlaps skips what's already saved
    again = client.post("/api/statements/import-sms", headers=user, json={"text": SMS.replace("\n\n", "\n\n\n")})
    assert again.status_code == 409 and "already been imported" in again.json()["detail"]
    extra = "Rs.75.00 debited from A/c **1234 on 06-12-26 to VPA chaipoint@ybl (UPI Ref No 418293999)."
    r = client.post("/api/statements/import-sms", headers=user, json={"text": SMS + "\n\n" + extra})
    assert (r.json()["inserted"], r.json()["duplicates_skipped"]) == (1, 9)


def test_sms_with_no_alerts():
    user = _new_user()
    r = client.post("/api/statements/import-sms", headers=user, json={"text": "Your OTP is 123456"})
    assert r.status_code == 422
    assert client.post("/api/statements/parse-sms", headers=user, json={"text": "x" * 50_001}).status_code == 422


def test_model_info_shows_both_scores(alice):
    info = client.get("/api/ml/model", headers=alice).json()
    assert info["random_split_f1"] > info["macro_f1"] + 0.2  # random splits flatter the model
    assert set(info["per_category_f1"]) >= {"Food & Dining", "Salary & Income"}


def test_delete_my_data_removes_only_mine(alice):
    carol = _new_user()
    assert _load(carol).status_code == 201
    txn_id = client.get("/api/transactions", headers=carol, params={"limit": 1}).json()["items"][0]["id"]
    client.patch(f"/api/transactions/{txn_id}/category", headers=carol, json={"category": "Other"})
    alice_total = client.get("/api/transactions", headers=alice).json()["total"]

    r = client.delete("/api/me/data", headers=carol)
    assert r.status_code == 200 and r.json() == {"statements_deleted": 1, "transactions_deleted": 150}
    assert client.get("/api/transactions", headers=carol).json()["total"] == 0
    assert client.get("/api/transactions", headers=alice).json()["total"] == alice_total
    assert client.delete("/api/me/data").status_code == 401
    # the account stays usable: the demo can be loaded again
    assert _load(carol).status_code == 201
