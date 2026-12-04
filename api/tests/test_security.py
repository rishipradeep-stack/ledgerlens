"""Upload size cap enforced while the body streams in, per-user rate limits, and security headers."""

import asyncio
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import auth, main
from app.auth import CurrentUser, get_current_user

MB = 1024 * 1024


@pytest.fixture
def client():
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_oversized_upload_is_refused_without_reading_it(client, monkeypatch):
    monkeypatch.setattr(main, "parse_statement", lambda *_: pytest.fail("must not parse"))
    main.app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="big-file", token="t")
    for path in ("/api/parse-statement", "/api/statements/upload"):
        r = client.post(path, files={"file": ("big.csv", b"0" * 6 * MB, "text/csv")})  # declares Content-Length
        assert r.status_code == 413 and r.json() == {"detail": "File too large (max 5 MB)"}


def test_chunked_upload_is_cut_off_just_past_5_mb():
    """No Content-Length (chunked): the API must stop pulling chunks once past the cap, not buffer the rest."""
    pulled = 0

    async def endless_body():
        nonlocal pulled
        yield b'--x\r\nContent-Disposition: form-data; name="file"; filename="big.csv"\r\n\r\n'
        for _ in range(100):  # 100 MB if nobody stops reading
            pulled += 1
            yield b"0" * MB

    async def post():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://api") as c:
            return await c.post("/api/parse-statement", content=endless_body(),
                                headers={"content-type": "multipart/form-data; boundary=x"})

    r = asyncio.run(post())
    assert r.status_code == 413
    assert pulled <= 6, f"read {pulled} MB before refusing"


def test_rate_limit_is_per_user_and_the_window_slides():
    check = auth.rate_limit(2, per_seconds=0.2)
    alice, bob = CurrentUser(id="alice", token="t"), CurrentUser(id="bob", token="t")
    check(alice), check(alice)
    with pytest.raises(HTTPException) as e:
        check(alice)
    assert e.value.status_code == 429 and int(e.value.headers["Retry-After"]) >= 1
    assert check(bob) == bob  # other users are unaffected
    time.sleep(0.25)
    assert check(alice) == alice  # old calls slid out of the window


def test_statement_endpoints_are_rate_limited(client):
    main.app.dependency_overrides[get_current_user] = lambda: CurrentUser(id="flooder", token="t")
    files = {"file": ("notes.txt", b"hello", "text/plain")}  # rejected cheaply after the limit check
    assert [client.post("/api/parse-statement", files=files).status_code for _ in range(10)] == [400] * 10
    assert client.post("/api/statements/upload", files=files).status_code == 429  # same budget as the preview


def test_security_headers_on_every_response(client):
    for r in (client.get("/health"), client.get("/api/transactions"), client.get("/missing")):
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"
