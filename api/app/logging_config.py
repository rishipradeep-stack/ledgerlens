"""Structured JSON logging with per-request correlation IDs (X-Request-ID)."""

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON with request_id correlation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get("-"),
            "message": record.getMessage(),
        }
        for field in ("method", "path", "status", "duration_ms", "user_id"):
            val = getattr(record, field, None)
            if val is not None:
                payload[field] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: int = logging.INFO) -> None:
    """Configures structured JSON logging once (idempotent across module reloads)."""
    root = logging.getLogger("ledgerlens")
    root.setLevel(level)
    if not any(getattr(h, "_ledgerlens_json", False) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler._ledgerlens_json = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.propagate = "pytest" in sys.modules
