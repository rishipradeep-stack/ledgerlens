"""Optional Sentry error monitoring with strict scrubbing of financial PII and auth headers."""

import os
from typing import Any

import sentry_sdk

SENSITIVE_KEYS = frozenset({
    "authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "apikey",
    "password",
    "raw_narration",
    "raw_narration_enc",
    "account_ref",
    "account_ref_enc",
    "text",
})

_initialized_dsn: str | None = None


def scrub_event(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Removes bearer tokens, cookies, and raw financial narrations before sending to Sentry."""
    req = event.get("request")
    if isinstance(req, dict):
        headers = req.get("headers")
        if isinstance(headers, dict):
            for key in list(headers):
                if key.lower() in SENSITIVE_KEYS:
                    headers[key] = "[Filtered]"
        data = req.get("data")
        if isinstance(data, dict):
            _scrub_dict(data)
    extra = event.get("extra")
    if isinstance(extra, dict):
        _scrub_dict(extra)
    return event


def _scrub_dict(obj: dict[str, Any]) -> None:
    for key in list(obj):
        if key.lower() in SENSITIVE_KEYS:
            obj[key] = "[Filtered]"
        elif isinstance(obj[key], dict):
            _scrub_dict(obj[key])
        elif isinstance(obj[key], list):
            for item in obj[key]:
                if isinstance(item, dict):
                    _scrub_dict(item)


def init_sentry() -> bool:
    """Initializes Sentry only when SENTRY_DSN is set (safe no-op offline)."""
    global _initialized_dsn
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn or dsn == _initialized_dsn:
        return bool(dsn)
    sentry_sdk.init(
        dsn=dsn,
        environment=os.getenv("ENVIRONMENT", "production"),
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1")),
        send_default_pii=False,
        before_send=scrub_event,
    )
    _initialized_dsn = dsn
    return True
