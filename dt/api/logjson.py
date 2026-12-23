"""JSON log lines for the API: one object per line on stderr, so a log reader can parse them without a pattern.

    {"ts": "2026-11-22T07:41:02.123Z", "level": "WARNING", "logger": "dt.api.store", "msg": "publication database connect failed (OperationalError); trying once more", "request_id": "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c"}

A line written while the API answers a request carries "request_id", the server-made UUID of that request (REQUEST_ID, set by the disclosure middleware):
the same value is the request's access log row key (`entry_id`) and its `X-Request-ID` response header. A line written outside a request has none.

A record that carries an exception adds "exc" with the exception's type and its message cut at 200 characters, never a traceback: a message may quote caller input (a key id from a token), so
it is cut and has its line breaks escaped by JSON itself. Fields given as `extra={"fields": {...}}` are added under their own names. Standard library only.
"""

from __future__ import annotations

import contextvars
import datetime
import json
import logging
import os
import sys
from collections.abc import Mapping
from typing import TextIO

LEVEL_ENV = "PGDT_LOG_LEVEL"
REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pgdt_request_id", default=None
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        when = datetime.datetime.fromtimestamp(record.created, datetime.UTC)
        out: dict[str, object] = {
            "ts": when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = REQUEST_ID.get()
        if request_id is not None:  # before `fields`, so an extra cannot overwrite it
            out["request_id"] = request_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for k, v in fields.items():
                out.setdefault(str(k), v)
        if record.exc_info and record.exc_info[0] is not None:
            out["exc"] = record.exc_info[0].__name__ + ": " + str(record.exc_info[1])[:200]
        return json.dumps(out, ensure_ascii=False, default=str)


def configure(env: Mapping[str, str] = os.environ, stream: TextIO | None = None) -> logging.Handler:
    """Send every log record of the process to stderr as JSON, at the level PGDT_LOG_LEVEL names (default INFO). Calling it again changes nothing."""
    root = logging.getLogger()
    for h in root.handlers:
        if getattr(h, "_pgdt_json", False):
            return h
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._pgdt_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    level = (env.get(LEVEL_ENV) or "INFO").upper()
    root.setLevel(level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO")
    return handler
