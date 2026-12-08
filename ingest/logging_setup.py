"""Structured (JSON-lines) logging for the ingest jobs."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any

# Attributes every LogRecord has; anything else was passed via `extra=` and is logged as a field.
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()) | {
    "message",
    "asctime",
    "taskName",
}


class JsonFormatter(logging.Formatter):
    """Format log records as one JSON object per line."""

    def format(self, record: logging.LogRecord) -> str:
        """Render the record, including any `extra=` fields, as JSON."""
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def github_annotation(level: str, title: str, message: str) -> None:
    """Emit a GitHub Actions annotation (shown on the run page) when running in Actions.

    Lets a job that deliberately exits 0 on an OpenSky outage still flag the skipped run.

    Args:
        level: "notice", "warning" or "error".
        title: Short annotation title.
        message: Annotation text (single line).
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    clean = message.replace("\r", " ").replace("\n", " ")
    sys.stdout.write(f"::{level} title={title}::{clean}\n")
    sys.stdout.flush()


def setup_logging(level: str | None = None) -> None:
    """Configure the root logger to emit JSON lines on stderr.

    Args:
        level: Log level name; defaults to the LOG_LEVEL env var, then INFO.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel((level or os.environ.get("LOG_LEVEL") or "INFO").upper())
    # httpx logs every request at INFO; keep our logs readable.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
