"""Local Ollama model: tier 3 of the categorizer, and the SQL writer behind Ask Your Money (routes/ask.py).

The categorizer asks it about narrations the ML model is unsure of.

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


# What a failed or garbled Ollama call can raise; callers catch these and carry on without the LLM.
LLM_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError)


def model() -> str:
    """The Ollama model to use, or "" when the LLM tier is off."""
    return os.getenv("OLLAMA_MODEL", "").strip()


def chat_json(system: str, user: str, schema: dict, name: str) -> dict:
    """One chat completion whose reply must match `schema`. Raises one of LLM_ERRORS on any failure."""
    url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/") + "/chat/completions"
    res = httpx.post(url, timeout=TIMEOUT, json={
        "model": model(),
        "temperature": 0,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": name, "schema": schema}},
    })
    res.raise_for_status()
    content = res.json()["choices"][0]["message"]["content"]
    reply = json.loads(content.split("</think>")[-1])  # thinking models may prefix their reasoning
    if not isinstance(reply, dict):
        raise TypeError("the reply is not a JSON object")
    return reply


def classify(rows: list[dict]) -> list[str | None]:
    """rows need raw_narration and txn_type. One category (or None) per row, in order."""
    answers: list[str | None] = [None] * len(rows)
    if not model():
        return answers
    for start in range(0, len(rows), BATCH):
        batch = rows[start:start + BATCH]
        try:
            answers[start:start + len(batch)] = _ask(batch)
        except LLM_ERRORS as e:
            log.warning("Local LLM unavailable (%s: %s); keeping the ML model's guesses", type(e).__name__, e)
            break  # Ollama is down or confused: don't make the user wait for every remaining batch
    return answers


def _ask(batch: list[dict]) -> list[str | None]:
    lines = "\n".join(f"{i}. [{r['txn_type']}] {r['raw_narration'][:200]}" for i, r in enumerate(batch, 1))
    schema = {
        "type": "object",
        "properties": {"categories": {
            "type": "array", "items": {"type": "string", "enum": CATEGORIES},
            "minItems": len(batch), "maxItems": len(batch),
        }},
        "required": ["categories"],
    }
    categories = chat_json(PROMPT, lines, schema, "categories")["categories"]
    if len(categories) != len(batch):
        raise ValueError(f"expected {len(batch)} categories, got {len(categories)}")
    # The schema should guarantee this, but the reply is still untrusted input: keep only real category names.
    return [c if c in CATEGORIES else None for c in categories]
