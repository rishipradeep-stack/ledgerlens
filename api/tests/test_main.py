from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_transactions_requires_token():
    assert client.get("/api/transactions").status_code == 401


def test_model_is_ready_before_the_first_request():
    from app.ml import predictor

    predictor._loaded.update(mtime=None, artifact=None)
    with TestClient(app):  # entering runs the startup hook
        assert predictor._loaded["artifact"] is not None
