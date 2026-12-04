"""Tier 3 of the categorizer: ask a local Ollama model about narrations the ML model is unsure of.

Off unless OLLAMA_MODEL names a model you have pulled (e.g. `ollama pull qwen3:8b`). Uses Ollama's
OpenAI-compatible endpoint with a JSON schema, so the reply can only contain our 7 category names.
Any failure (Ollama not running, slow, odd reply) returns None for those rows and the caller keeps
the ML guess: an import never fails because of the LLM.
"""

import json
import logging
import os

import httpx

from app.ml.training_data import CATEGORIES

log = logging.getLogger("ledgerlens.llm")
BATCH = 20  # narrations per request: one call per batch, not per row
TIMEOUT = httpx.Timeout(60.0, connect=2.0)  # refuse fast when Ollama is off; give a CPU-only model time to answer

PROMPT = (
    "You categorize Indian bank statement narrations. Each line is [DEBIT] (money out) or [CREDIT] (money in) "
    "followed by the narration the bank printed, which may be a truncated UPI string or a company's legal name. "
    "Pick exactly one category per line, in the same order, from: " + ", ".join(CATEGORIES) + ". "
    "Money to a person is Transfers & UPI. Reply with JSON only."
)


def classify(rows: list[dict]) -> list[str | None]:
    """rows need raw_narration and txn_type. One category (or None) per row, in order."""
    model = os.getenv("OLLAMA_MODEL", "").strip()
    answers: list[str | None] = [None] * len(rows)
    if not model:
        return answers
    url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/") + "/chat/completions"
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        try:
            answers[start:start + len(batch)] = _ask(url, model, batch)
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as e:
            log.warning("Local LLM unavailable (%s: %s); keeping the ML model's guesses", type(e).__name__, e)
            break  # Ollama is down or confused: don't make the user wait for every remaining batch
    return answers


def _ask(url: str, model: str, batch: list[dict]) -> list[str | None]:
    lines = "\n".join(f"{i}. [{r['txn_type']}] {r['raw_narration'][:200]}" for i, r in enumerate(batch, 1))
    schema = {
        "type": "object",
        "properties": {"categories": {
            "type": "array", "items": {"type": "string", "enum": CATEGORIES},
            "minItems": len(batch), "maxItems": len(batch),
        }},
        "required": ["categories"],
    }
    res = httpx.post(url, timeout=TIMEOUT, json={
        "model": model,
        "temperature": 0,
        "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": lines}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "categories", "schema": schema}},
    })
    res.raise_for_status()
    content = res.json()["choices"][0]["message"]["content"]
    categories = json.loads(content.split("</think>")[-1])["categories"]  # thinking models may prefix their reasoning
    if len(categories) != len(batch):
        raise ValueError(f"expected {len(batch)} categories, got {len(categories)}")
    # The schema should guarantee this, but the reply is still untrusted input: keep only real category names.
    return [c if c in CATEGORIES else None for c in categories]
