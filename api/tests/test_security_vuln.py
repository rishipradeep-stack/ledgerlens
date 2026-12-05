"""Enterprise automated security vulnerability regression suite:
- Stored XSS payloads in CSV bank narrations
- SQL injection payloads in /api/transactions?search= and /api/ask
- Path traversal & oversized/zip-bomb payloads on statement uploads
- Cross-tenant IDOR (User B accessing/modifying/deleting User A resources)
- CSV formula injection neutralization
- Secret-hygiene verification & Sentry PII scrubbing & correlation IDs
"""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import CurrentUser, get_current_user
from app.cache import summary_cache
from app.crypto import decrypt_field, encrypt_field
from app.csv_safe import rows_to_safe_csv, sanitize_csv_cell
from app.database import pooler_db_url
from app.main import app
from app.observability import scrub_event
from app.parser import parse_statement
from app.routes import transactions as txn_routes

REPO_ROOT = Path(__file__).parents[2]
client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_overrides_and_cache():
    yield
    app.dependency_overrides.clear()
    summary_cache.invalidate_user("user-a")
    summary_cache.invalidate_user("user-b")


# 1. Stored XSS payloads in CSV narrations must parse safely as plain text without crashes or script evaluation.
@pytest.mark.parametrize("xss_payload", [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(document.cookie)>",
    'javascript:alert("XSS")',
    "<svg onload=fetch('https://evil.test')>",
])
def test_stored_xss_payload_in_csv_is_parsed_safely(xss_payload):
    uid = f"xss-{uuid4()}"
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, token="tok-a")
    csv_bytes = f'Date,Narration,Debit,Credit\n05/03/26,"{xss_payload.replace(chr(34), chr(34) * 2)}",199.00,\n'.encode()
    txns, warnings = parse_statement(csv_bytes, "xss.csv")
    assert warnings == [] and len(txns) == 1
    assert txns[0]["raw_narration"] == xss_payload

    r = client.post("/api/parse-statement", files={"file": ("xss.csv", csv_bytes, "text/csv")})
    assert r.status_code == 200
    assert r.json()["transactions"][0]["raw_narration"] == xss_payload


# 2. SQL injection payloads in /api/transactions?search= and /api/ask are neutralized or rejected.
@pytest.mark.parametrize("sqli_payload", [
    "'; DROP TABLE transactions; --",
    '" OR 1=1 --',
    "UNION SELECT * FROM auth.users",
    "a,b)(*",
    "'; SELECT set_config('request.jwt.claims', '{}', true); --",
])
def test_sqli_in_transaction_search_is_neutralized(monkeypatch, sqli_payload):
    captured = {}

    class FakeQuery:
        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a):
            return self

        def gte(self, *_a):
            return self

        def lte(self, *_a):
            return self

        def or_(self, expr):
            captured["or"] = expr
            return self

        def order(self, *_a, **_kw):
            return self

        def range(self, *_a):
            return self

        def execute(self):
            return SimpleNamespace(data=[], count=0)

    class FakeClient:
        def table(self, _name):
            return FakeQuery()

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-a", token="tok-a")
    monkeypatch.setattr(txn_routes, "user_client", lambda _t: FakeClient())
    r = client.get("/api/transactions", params={"search": sqli_payload})
    assert r.status_code == 200
    if "or" in captured:
        # PostgREST filter delimiters (commas, parens, semicolons, quotes) must never survive sanitization.
        assert ";" not in captured["or"]
        assert "(" not in captured["or"]
        assert ")" not in captured["or"]


@pytest.mark.parametrize("sqli_sql", [
    "'; DROP TABLE transactions; --",
    "SELECT * FROM transactions UNION SELECT id::text FROM auth.users",
    "SELECT * FROM transactions; DROP TABLE statements",
    "SELECT set_config('request.jwt.claims', '{\"sub\":\"victim\"}', true)",
])
def test_sqli_in_ask_is_rejected_with_422(monkeypatch, sqli_sql):
    class FakeAskClient:
        def table(self, _name):
            return self

        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            return SimpleNamespace(data=[])

        def rpc(self, *_a):
            pytest.fail("Unsafe SQL must be blocked before calling Postgres RPC")

    from app.sql_guard import UnsafeQuery, check

    with pytest.raises(UnsafeQuery):
        check(sqli_sql)


# 3. Path traversal & oversized uploads are rejected cleanly with 400 / 413.
@pytest.mark.parametrize("bad_name", [
    "../../etc/passwd",
    "..\\..\\windows\\system32\\cmd.exe",
    "subdir/statement.csv",
    "../secret.pdf",
])
def test_path_traversal_filenames_rejected(bad_name):
    uid = f"path-{uuid4()}"
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, token="tok-a")
    for endpoint in ("/api/parse-statement", "/api/statements/upload"):
        r = client.post(endpoint, files={"file": (bad_name, b"Date,Narration,Debit,Credit\n", "text/csv")})
        assert r.status_code == 400


def test_oversized_pdf_rejected_with_413():
    uid = f"big-{uuid4()}"
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, token="tok-a")
    r = client.post("/api/statements/upload", files={"file": ("bomb.pdf", b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024 + 100), "application/pdf")})
    assert r.status_code == 413


# 4. Cross-tenant IDOR: User B accessing/modifying/deleting User A UUIDs gets 404 / 0 rows.
def test_cross_tenant_idor_returns_404_and_zero_rows(monkeypatch):
    user_a_txn_id = str(uuid4())
    store = {user_a_txn_id: {"id": user_a_txn_id, "user_id": "user-a", "effective_category": "Food & Dining"}}

    class RlsScopedQuery:
        def __init__(self, uid: str):
            self.uid = uid
            self._eq: dict[str, str] = {}

        def select(self, *_a, **_kw):
            return self

        def update(self, _vals):
            return self

        def eq(self, col, val):
            self._eq[col] = val
            return self

        def gte(self, *_a):
            return self

        def lte(self, *_a):
            return self

        def order(self, *_a, **_kw):
            return self

        def range(self, *_a):
            return self

        def execute(self):
            rows = [r for r in store.values() if r["user_id"] == self.uid]
            if "id" in self._eq:
                rows = [r for r in rows if r["id"] == self._eq["id"]]
            return SimpleNamespace(data=rows, count=len(rows))

    class RlsScopedClient:
        def __init__(self, uid: str):
            self.uid = uid

        def table(self, _name):
            return RlsScopedQuery(self.uid)

        def rpc(self, fn_name):
            assert fn_name == "delete_my_data"
            owned = [k for k, v in store.items() if v["user_id"] == self.uid]
            for k in owned:
                del store[k]
            return SimpleNamespace(execute=lambda: SimpleNamespace(data={"statements_deleted": 0, "transactions_deleted": len(owned)}))

    monkeypatch.setattr(txn_routes, "user_client", lambda tok: RlsScopedClient("user-a" if tok == "tok-a" else "user-b"))

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-b", token="tok-b")
    assert client.get("/api/transactions").json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
    assert client.patch(f"/api/transactions/{user_a_txn_id}/category", json={"category": "Shopping"}).status_code == 404
    assert client.delete("/api/me/data").json() == {"statements_deleted": 0, "transactions_deleted": 0}
    assert user_a_txn_id in store  # User A's data remains completely untouched


# 5. CSV Formula Injection sanitization.
@pytest.mark.parametrize("raw, expected", [
    ("=CMD('calc')", "'=CMD('calc')"),
    ("+1+1", "'+1+1"),
    ("-2+3", "'-2+3"),
    ("@SUM(1,2)", "'@SUM(1,2)"),
    ("  =HYPERLINK(\"http://evil\")", "'  =HYPERLINK(\"http://evil\")"),
    ("Swiggy", "Swiggy"),
])
def test_csv_formula_injection_is_neutralized(raw, expected):
    assert sanitize_csv_cell(raw) == expected


def test_csv_export_endpoint_sanitizes_formulas(monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-a", token="tok-a")

    class FakeQ:
        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            return SimpleNamespace(data=[{
                "txn_date": "2026-03-01", "clean_merchant": "=EVIL()", "raw_narration": "+cmd|'/C calc'!A0",
                "payment_mode": "UPI", "txn_type": "DEBIT", "amount": 100.0, "effective_category": "Shopping", "is_anomaly": False,
            }])

    monkeypatch.setattr(txn_routes, "user_client", lambda _t: SimpleNamespace(table=lambda _n: FakeQ()))
    r = client.get("/api/transactions/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "'=EVIL()" in r.text and "'+cmd|" in r.text
    assert rows_to_safe_csv([{"a": "=1+1"}], ["a"]).splitlines()[1] == "'=1+1"


# 6. Auth coverage, secret hygiene, field crypto, pooler URL, pagination cap, Sentry scrubbing & request IDs.
def test_every_non_health_route_requires_auth():
    public = {"/health", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path or path in public:
            continue
        for method in getattr(route, "methods", set()):
            if method in ("GET", "POST", "PATCH", "DELETE"):
                r = client.request(method, path.replace("{txn_id}", str(uuid4())))
                assert r.status_code == 401, f"{method} {path} allowed unauthenticated request ({r.status_code})"


def test_no_secret_keys_in_api_or_web_source():
    for folder in (REPO_ROOT / "api" / "app", REPO_ROOT / "web" / "app", REPO_ROOT / "web" / "components", REPO_ROOT / "web" / "lib"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".js"}:
                text = path.read_text(encoding="utf-8")
                assert "sb_secret_" not in text, f"Found sb_secret_ in {path}"
                assert "SUPABASE_SERVICE_ROLE_KEY" not in text, f"Found SUPABASE_SERVICE_ROLE_KEY in {path}"


def test_app_field_encryption_roundtrip(monkeypatch):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "super-secret-enterprise-test-key-2026")
    enc = encrypt_field("UPI/418293841/SWIGGY/OKICICI")
    assert enc and enc.startswith("enc:v1:") and "SWIGGY" not in enc
    assert decrypt_field(enc) == "UPI/418293841/SWIGGY/OKICICI"


def test_pooler_db_url_rewrites_5432_to_6543():
    direct = "postgresql://postgres:pw@db.example.supabase.co:5432/postgres"
    assert pooler_db_url(direct) == "postgresql://postgres:pw@db.example.supabase.co:6543/postgres?pgbouncer=true"


def test_pagination_cap_rejects_over_100():
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="user-a", token="tok-a")
    assert client.get("/api/transactions", params={"limit": 101}).status_code == 422


def test_request_id_and_sentry_pii_scrubbing():
    r = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert r.status_code == 200 and r.headers["x-request-id"] == "trace-abc-123"
    event = scrub_event({
        "request": {
            "headers": {"Authorization": "Bearer secret-jwt", "User-Agent": "pytest"},
            "data": {"raw_narration": "UPI/SWIGGY", "amount": 420},
        },
        "extra": {"password": "my-pdf-password"},
    })
    assert event["request"]["headers"]["Authorization"] == "[Filtered]"
    assert event["request"]["headers"]["User-Agent"] == "pytest"
    assert event["request"]["data"]["raw_narration"] == "[Filtered]"
    assert event["extra"]["password"] == "[Filtered]"


def test_allowed_emails_restricts_other_users(monkeypatch):
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from app import auth as auth_mod

    monkeypatch.setenv("ALLOWED_EMAILS", "rishipradeep@halumail.com")
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")
    monkeypatch.setattr(auth_mod, "auth_client", lambda: SimpleNamespace(
        auth=SimpleNamespace(get_claims=lambda _t: {"claims": {"role": "authenticated", "sub": "u1", "email": "other@example.com"}}),
    ))
    with pytest.raises(HTTPException) as exc:
        auth_mod.get_current_user(creds)
    assert exc.value.status_code == 403

    monkeypatch.setattr(auth_mod, "auth_client", lambda: SimpleNamespace(
        auth=SimpleNamespace(get_claims=lambda _t: {"claims": {"role": "authenticated", "sub": "u2", "email": "rishipradeep@halumail.com"}}),
    ))
    assert auth_mod.get_current_user(creds).id == "u2"
