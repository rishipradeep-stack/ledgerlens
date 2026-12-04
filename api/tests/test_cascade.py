"""Phase 6: brand normalization, rule tier, and the optional Ollama tier (always mocked here)."""

import json

import httpx
import pytest

from app.ml import llm, predictor
from app.ml.normalizer import BRANDS, match_brand, rule_category
from app.ml.training_data import CATEGORIES


@pytest.mark.parametrize("narration, brand", [
    ("UPI/77123/BUNDL TECHNOLOGIES/YBL", "Swiggy"),
    ("UPI/418293841/SWIGGYINSTAMART/OKICICI", "Swiggy"),
    ("NEFT-ETERNAL LTD-REFUND", "Zomato"),
    ("UPI-ZOMATOPAY-zomato.order@hdfcbank-HDFC0000240-1234-PAYMENT", "Zomato"),
    ("POS 4312XXXXXXXX1234 APOLLO PHA", "Apollo Pharmacy"),
    ("POS 4312XXXXXXXX1234 CROMA", "Croma"),
    ("UPI-IRCTC-irctc.uts@sbi-ICIC0000011-479355341440-PAYMENT", "IRCTC"),
    ("POS 4312XXXXXXXX1234 AMAZON PRIME", "Amazon Prime"),  # longest alias beats "AMAZON"
    ("UPI/1/AMAZON PAY/APL", "Amazon"),
    ("olacabs@ybl", "Ola"),
    ("ACH-DR-NETFLIX-808153162473", "Netflix"),
    ("JIOCINEMA PREMIUM", "JioHotstar"),  # not the telecom Jio
    ("APPLE.COM BILL", "Apple"),
])
def test_brand_aliases(narration, brand):
    assert match_brand(narration).name == brand


@pytest.mark.parametrize("narration", [
    "POS 4312XXXXXXXX1234 MICROMAX STORE",  # contains "CROMA" mid-word
    "UPI/1/COCA COLA/YBL",  # contains "OLA" mid-word
    "UPI/1/RAHUL SHARMA/OKICICI",
    "IMPS-55512-PRIYA NAIR-SBIN-XXXXXXX4821-GIFT",
])
def test_no_brand_inside_other_words_or_people(narration):
    assert match_brand(narration) is None


def test_every_brand_uses_a_real_category():
    assert {category for category, _ in BRANDS.values()} <= set(CATEGORIES)


@pytest.mark.parametrize("narration, txn_type, category", [
    ("NEFT-CR-HDFC0000123-ACME TECH PVT LTD-SALARY JAN2026", "CREDIT", "Salary & Income"),
    ("ATW-4312XXXXXXXX1234-S1AW2231-BANGALORE", "DEBIT", "Transfers & UPI"),
    ("IMPS-55512-RAMESH KUMAR-SBIN-XXXXXXX4821-RENT JAN2026", "DEBIT", "Bills & Utilities"),
    ("POS 4312XXXXXXXX1234 CROMA", "DEBIT", "Shopping"),
    ("UPI/1/AMAZON PAY/APL", "CREDIT", None),  # money in from a shop is a refund: left to the model
    ("UPI/1/RAHUL SHARMA/OKICICI", "DEBIT", None),
    ("POS 4312XXXXXXXX1234 RENTAL CARS", "DEBIT", None),  # RENT only as a whole word
])
def test_rule_tier(narration, txn_type, category):
    assert rule_category(narration, txn_type) == category


def _cascade(*narrations, txn_type="DEBIT"):
    return predictor.categorize([{"raw_narration": n, "txn_type": txn_type} for n in narrations])


def test_known_brand_is_decided_by_rule():
    assert _cascade("UPI/77123/BUNDL TECHNOLOGIES/YBL") == [("Food & Dining", 0.99, "rule")]


def test_unknown_merchant_goes_to_the_model():
    [(category, confidence, source)] = _cascade("UPI/1/SRI LAKSHMI STORES/YBL")
    assert source == "ml" and category in CATEGORIES and 0 < confidence <= 1


@pytest.fixture
def ollama(monkeypatch):
    """Every ML guess counts as unsure, and httpx.post is replaced. Set fake.reply or fake.error per test."""
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:8b")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test/v1/")
    monkeypatch.setattr(predictor, "LLM_BELOW", 1.01)

    class Fake:
        reply, error, calls = None, None, []

    def post(url, json, timeout):
        Fake.calls.append((url, json))
        if Fake.error:
            raise Fake.error
        n = len(json["messages"][1]["content"].splitlines())
        content = Fake.reply(n) if callable(Fake.reply) else Fake.reply
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]}, request=httpx.Request("POST", url))

    Fake.calls = []
    monkeypatch.setattr(llm.httpx, "post", post)
    return Fake


def test_unsure_rows_go_to_the_llm_in_one_request(ollama):
    ollama.reply = lambda n: json.dumps({"categories": ["Shopping"] * n})
    rows = _cascade("UPI/1/SRI LAKSHMI STORES/YBL", "UPI/1/KAMATH ENTERPRISES/YBL", "POS 4312XXXXXXXX1234 CROMA")
    assert rows[:2] == [("Shopping", None, "llm")] * 2
    assert rows[2] == ("Shopping", 0.99, "rule")  # rules never reach the LLM
    [(url, body)] = ollama.calls
    assert url == "http://ollama.test/v1/chat/completions" and body["model"] == "qwen3:8b"
    assert body["response_format"]["json_schema"]["schema"]["properties"]["categories"]["items"]["enum"] == CATEGORIES
    assert "[DEBIT] UPI/1/SRI LAKSHMI STORES/YBL" in body["messages"][1]["content"]


def test_thinking_prefix_is_ignored(ollama):
    ollama.reply = '<think>a kirana store sells groceries</think>{"categories": ["Food & Dining"]}'
    assert _cascade("UPI/1/SRI LAKSHMI STORES/YBL") == [("Food & Dining", None, "llm")]


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
def test_ollama_offline_falls_back_to_the_model(ollama, error):
    ollama.error = error
    [(_, confidence, source)] = _cascade("UPI/1/SRI LAKSHMI STORES/YBL")
    assert source == "ml" and confidence is not None


def test_failed_batch_stops_further_calls(ollama, monkeypatch):
    monkeypatch.setattr(llm, "BATCH", 1)
    ollama.error = httpx.ConnectError("refused")
    assert [s for _, _, s in _cascade("UPI/1/A STORES/YBL", "UPI/1/B STORES/YBL", "UPI/1/C STORES/YBL")] == ["ml"] * 3
    assert len(ollama.calls) == 1  # no waiting on every remaining batch


@pytest.mark.parametrize("reply", [
    "not json",
    json.dumps({"categories": []}),  # wrong count
    json.dumps({"answer": "Shopping"}),
])
def test_bad_llm_replies_keep_the_model_guess(ollama, reply):
    ollama.reply = reply
    assert _cascade("UPI/1/SRI LAKSHMI STORES/YBL")[0][2] == "ml"


def test_llm_category_outside_the_list_is_ignored(ollama):
    ollama.reply = json.dumps({"categories": ["Groceries", "Shopping"]})
    assert [s for _, _, s in _cascade("UPI/1/A STORES/YBL", "UPI/1/B STORES/YBL")] == ["ml", "llm"]


def test_llm_off_without_ollama_model(ollama, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "")
    assert _cascade("UPI/1/SRI LAKSHMI STORES/YBL")[0][2] == "ml"
    assert ollama.calls == []
