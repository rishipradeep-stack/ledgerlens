"""Phase 5: CORS read from ALLOWED_ORIGINS on the real app, and model persistence with Storage stubbed."""

import hashlib
import hmac
import importlib
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from storage3.exceptions import StorageApiError

from app import model_store

PROD = "https://ledgerlens.vercel.app"


def _app_with_origins(monkeypatch, origins: str):
    monkeypatch.setenv("ALLOWED_ORIGINS", origins)
    import app.main

    return importlib.reload(app.main).app


def _preflight(app, origin: str):
    return TestClient(app).options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})


def test_cors_allows_each_listed_origin(monkeypatch):
    app = _app_with_origins(monkeypatch, f"http://localhost:3000, {PROD}/")  # spaces and a trailing slash are fine
    for origin in ("http://localhost:3000", PROD):
        assert _preflight(app, origin).headers.get("access-control-allow-origin") == origin


def test_cors_rejects_other_origins(monkeypatch):
    r = _preflight(_app_with_origins(monkeypatch, PROD), "https://evil.example")
    assert r.status_code == 400 and "access-control-allow-origin" not in r.headers


def test_cors_refuses_a_wildcard(monkeypatch):
    try:
        with pytest.raises(RuntimeError):
            _app_with_origins(monkeypatch, "*")
    finally:
        _app_with_origins(monkeypatch, "http://localhost:3000")  # leave app.main importable for other tests


def test_health_answers_head_for_uptime_monitors(monkeypatch):
    assert TestClient(_app_with_origins(monkeypatch, PROD)).head("/health").status_code == 200


def test_openapi_schema_builds_without_warnings(monkeypatch, recwarn):
    _app_with_origins(monkeypatch, PROD).openapi()  # /docs builds this; duplicate operation IDs only warn
    assert not [w for w in recwarn if "Duplicate Operation ID" in str(w.message)]


class FakeStorage:
    def __init__(self):
        self.error, self.calls, self.objects = None, [], {}

    def from_(self, bucket):
        self.calls.append(("bucket", bucket))
        return self

    def download(self, path):
        self.calls.append(("download", path))
        if self.error:
            raise self.error
        if path not in self.objects:
            raise StorageApiError("Object not found", "not_found", 400)
        return self.objects[path]

    def upload(self, path, file, options):
        self.calls.append(("upload", path, options))
        self.objects[path] = file


def _signed(blob: bytes, key: str = "pw") -> dict:
    """The model plus its HMAC-SHA256, keyed with MODEL_SYNC_PASSWORD ("pw" in the store fixture)."""
    return {model_store.OBJECT: blob, model_store.SIGNATURE: hmac.new(key.encode(), blob, hashlib.sha256).hexdigest().encode()}


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("MODEL_SYNC_EMAIL", "model-sync@test.local")
    monkeypatch.setenv("MODEL_SYNC_PASSWORD", "pw")
    fake = SimpleNamespace(storage=FakeStorage(), tokens=[], sign_ins=[])
    auth = SimpleNamespace(sign_in_with_password=lambda creds: fake.sign_ins.append(creds) or SimpleNamespace(
        session=SimpleNamespace(access_token="reader-token")))
    monkeypatch.setattr(model_store, "_settings", lambda: ("http://supabase.test", "anon-key"))
    monkeypatch.setattr(model_store, "create_client", lambda *_: SimpleNamespace(auth=auth))
    monkeypatch.setattr(model_store, "user_client", lambda token: fake.tokens.append(token) or fake)
    return fake


def test_store_is_off_without_model_sync_email(monkeypatch, tmp_path):
    monkeypatch.setattr(model_store, "create_client", lambda *_: pytest.fail("must not call Supabase"))
    monkeypatch.setattr(model_store, "user_client", lambda _t: pytest.fail("must not call Supabase"))
    assert model_store.download_model(tmp_path / "m.joblib") is False
    model_store.upload_model(tmp_path / "missing.joblib", "admin-token")


def test_download_signs_in_as_model_reader_and_replaces_the_file(store, tmp_path):
    store.storage.objects = _signed(b"STORED")
    dest = tmp_path / "models" / "categorizer.joblib"  # folder doesn't exist yet, as on a fresh Render deploy
    assert model_store.download_model(dest) is True
    assert dest.read_bytes() == b"STORED"
    assert store.sign_ins == [{"email": "model-sync@test.local", "password": "pw"}]
    assert store.tokens == ["reader-token"]
    assert store.storage.calls == [
        ("bucket", "models"), ("download", "categorizer.joblib"), ("download", "categorizer.joblib.sha256"),
    ]


@pytest.mark.parametrize("objects", [
    {**_signed(b"STORED"), model_store.OBJECT: b"SWAPPED"},  # model replaced, signature left alone
    _signed(b"STORED", key="someone-elses-key"),  # re-signed without the API's secret
    {model_store.OBJECT: b"STORED"},  # unsigned, e.g. uploaded before signatures existed
])
def test_a_model_failing_its_integrity_check_is_never_written(store, tmp_path, objects):
    store.storage.objects = objects
    dest = tmp_path / "categorizer.joblib"
    dest.write_bytes(b"LOCAL")
    assert model_store.download_model(dest) is False and dest.read_bytes() == b"LOCAL"


def test_missing_object_keeps_the_local_model(store, tmp_path):
    store.storage.error = StorageApiError("Object not found", "not_found", 400)
    dest = tmp_path / "categorizer.joblib"
    dest.write_bytes(b"LOCAL")
    assert model_store.download_model(dest) is False and dest.read_bytes() == b"LOCAL"


def test_other_storage_errors_stop_startup(store, tmp_path):
    store.storage.error = StorageApiError("new row violates row-level security policy", "Unauthorized", 403)
    with pytest.raises(StorageApiError):
        model_store.download_model(tmp_path / "categorizer.joblib")


def test_upload_runs_as_the_admin_and_signs_the_model(store, tmp_path):
    src = tmp_path / "categorizer.joblib"
    src.write_bytes(b"RETRAINED")
    model_store.upload_model(src, "admin-token")
    assert store.tokens == ["admin-token"]
    assert store.storage.objects == _signed(b"RETRAINED")
    assert ("upload", "categorizer.joblib", {"upsert": "true", "content-type": "application/octet-stream"}) in store.storage.calls
    dest = tmp_path / "downloaded.joblib"  # and the next deploy accepts it
    assert model_store.download_model(dest) is True and dest.read_bytes() == b"RETRAINED"
