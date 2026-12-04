"""The retrain guardrail, without a database: feedback, training and saving are stubbed."""

import logging

import pytest
from fastapi.testclient import TestClient

from app.auth import CurrentUser, require_admin
from app.main import app
from app.routes import ml

client = TestClient(app)


@pytest.fixture
def retrain(monkeypatch):
    """Returns a function: retrain(candidate_f1, force) -> (response json, whether the model was saved)."""
    saved = []
    app.dependency_overrides[require_admin] = lambda: CurrentUser(id="admin", token="t", is_admin=True)

    class FakeClient:
        def rpc(self, _name):
            return self

        def execute(self):
            return type("R", (), {"data": [{"raw_narration": "x", "txn_type": "DEBIT", "category": "Shopping"}]})

    monkeypatch.setattr(ml, "user_client", lambda _token: FakeClient())
    monkeypatch.setattr(ml, "save", saved.append)
    current = {**ml.get_artifact(), "macro_f1": 0.70}
    monkeypatch.setattr(ml, "get_artifact", lambda: current)

    def run(candidate_f1: float, force: bool = False):
        monkeypatch.setattr(ml, "train", lambda _feedback: {**current, "macro_f1": candidate_f1, "n_feedback": 1})
        saved.clear()
        r = client.post("/api/ml/retrain-from-feedback", params={"force": force})
        assert r.status_code == 200, r.text
        return r.json(), bool(saved)

    yield run
    app.dependency_overrides.clear()


def test_worse_model_is_rejected(retrain, caplog):
    with caplog.at_level(logging.WARNING, logger="ledgerlens.ml"):
        body, saved = retrain(0.69)
    assert (body["promoted"], body["forced"], saved) == (False, False, False)
    assert "0.7000 -> 0.6900 (-0.0100), kept previous model" in caplog.text


def test_equal_or_better_model_is_promoted(retrain):
    assert retrain(0.70)[1] and retrain(0.75)[1]


def test_force_promotes_a_worse_model(retrain, caplog):
    with caplog.at_level(logging.WARNING, logger="ledgerlens.ml"):
        body, saved = retrain(0.60, force=True)
    assert (body["promoted"], body["forced"], saved) == (True, True, True)
    assert "(-0.1000), promoted (forced)" in caplog.text


def test_only_a_promoted_model_is_uploaded_with_the_admins_token(retrain, monkeypatch):
    uploads = []
    monkeypatch.setattr(ml, "upload_model", lambda _path, token: uploads.append(token))
    retrain(0.69)  # kept previous model: nothing to persist
    retrain(0.75)
    assert uploads == ["t"]
