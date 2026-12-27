from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

REDACTED_KEYS = {
    "address",
    "delivery_address",
    "street",
    "postcode",
    "zip",
    "token",
    "access_token",
    "secret",
    "password",
    "authorization",
    "body",
    "message_body",
    "raw_body",
    "confirmation_token",
    "cookie",
    "session_token",
    "api_key",
}


def redact_dict(data: Any) -> Any:
    """Recursively redact sensitive fields (addresses, tokens, message bodies) from routine logs."""
    if isinstance(data, dict):
        sanitized: dict[str, Any] = {}
        for k, v in data.items():
            key_lower = str(k).lower()
            if any(rk in key_lower for rk in REDACTED_KEYS):
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_dict(v)
        return sanitized
    if isinstance(data, list):
        return [redact_dict(item) for item in data]
    return data


class RedactingJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_data", None)
        if isinstance(extra, dict):
            payload["data"] = redact_dict(extra)
        if record.exc_info:
            payload["exc_type"] = str(record.exc_info[0].__name__) if record.exc_info[0] else None
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    root = logging.getLogger("commercepilot")
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(RedactingJsonFormatter())
        root.addHandler(handler)
    root.setLevel(logging.INFO)


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(f"commercepilot.{name}")
