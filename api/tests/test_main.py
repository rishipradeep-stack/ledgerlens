from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_transactions_requires_token():
    assert client.get("/api/transactions").status_code == 401
