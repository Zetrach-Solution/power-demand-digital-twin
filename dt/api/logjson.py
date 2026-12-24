"""JSON log lines for the API: one object per line on stderr, so a log reader can parse them without a pattern.

    {"ts": "2026-11-22T07:41:02.123Z", "level": "WARNING", "logger": "dt.api.store", "msg": "publication database connect failed (OperationalError); trying once more", "request_id": "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c"}

A line written while the API answers a request carries "request_id", the server-made UUID of that request (REQUEST_ID, set by the disclosure middleware):
the same value is the request's access log row key (`entry_id`) and its `X-Request-ID` response header. A line written outside a request has none.

A record that carries an exception adds "exc" with the exception's type and its message cut at 200 characters, never a traceback: a message may quote caller input (a key id from a token), so
it is cut and has its line breaks escaped by JSON itself. Fields given as `extra={"fields": {...}}` are added under their own names. Standard library only.

No line holds a database password (ASVS 5.0.0 V16.2.5): `msg`, `exc` (before its cut) and every string value of `fields` are masked to `***`, first by value, for the
password of every `PGDT_PUB_DSN_*` setting as written and percent-decoded (`secrets_of`; a value under 4 characters is not masked by value), then by pattern, for a
connection string's `user:<password>@` and a `password=<value>`. psycopg quotes the text of a DSN it cannot parse in its error, so the value rule is what masks a
malformed one; the pattern rules mask a password that no setting names.
"""

from __future__ import annotations

import contextvars
import datetime
import json
import logging
import os
import re
import sys
from collections.abc import Iterable, Mapping
from typing import TextIO
from urllib.parse import unquote

LEVEL_ENV = "PGDT_LOG_LEVEL"
DSN_PREFIX = "PGDT_PUB_DSN_"
MASK = "***"
MIN_SECRET = 4
REQUEST_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "pgdt_request_id", default=None
)
_URI_PASSWORD = re.compile(r"(\b[A-Za-z][A-Za-z0-9+.-]*://[^\s:/@]*:)[^\s@]+(?=@)")
_KV_PASSWORD = re.compile(
    r"(\bpassword\s*=\s*)(?:'(?:[^'\\]|\\.)*'|\"[^\"]*\"|[^\s'\"&,;)]+)", re.I
)
_KV_VALUE = re.compile(r"\bpassword\s*=\s*('(?:[^'\\]|\\.)*'|[^\s'&]+)", re.I)


def secrets_of(env: Mapping[str, str]) -> tuple[str, ...]:
    """The password of every `PGDT_PUB_DSN_*` value, read by a tolerant pattern (never psycopg: a malformed DSN is the case that matters), longest first."""
    found: set[str] = set()
    for name, value in env.items():
        if not name.startswith(DSN_PREFIX) or not value:
            continue
        _, scheme, rest = value.partition("://")
        userinfo = rest.rpartition("@")[0] if scheme else ""
        if ":" in userinfo:
            password = userinfo.partition(":")[2]
            found.update((password, unquote(password)))
        for m in _KV_VALUE.finditer(value):
            word = m.group(1)
            found.add(re.sub(r"\\(.)", r"\1", word[1:-1]) if word.startswith("'") else word)
    return tuple(sorted((s for s in found if len(s) >= MIN_SECRET), key=len, reverse=True))


class JsonFormatter(logging.Formatter):
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self.secrets = tuple(secrets)

    def mask(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, MASK)
        text = _URI_PASSWORD.sub(r"\1" + MASK, text)
        return _KV_PASSWORD.sub(r"\1" + MASK, text)

    def format(self, record: logging.LogRecord) -> str:
        when = datetime.datetime.fromtimestamp(record.created, datetime.UTC)
        out: dict[str, object] = {
            "ts": when.strftime("%Y-%m-%dT%H:%M:%S.") + f"{when.microsecond // 1000:03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": self.mask(record.getMessage()),
        }
        request_id = REQUEST_ID.get()
        if request_id is not None:  # before `fields`, so an extra cannot overwrite it
            out["request_id"] = request_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for k, v in fields.items():
                out.setdefault(str(k), self.mask(v) if isinstance(v, str) else v)
        if record.exc_info and record.exc_info[0] is not None:
            out["exc"] = (
                record.exc_info[0].__name__ + ": " + self.mask(str(record.exc_info[1]))[:200]
            )  # masked before the cut, so a cut cannot leave part of a secret
        return json.dumps(out, ensure_ascii=False, default=str)


def configure(env: Mapping[str, str] = os.environ, stream: TextIO | None = None) -> logging.Handler:
    """Send every log record of the process to stderr as JSON, at the level PGDT_LOG_LEVEL names (default INFO), with the passwords of env's `PGDT_PUB_DSN_*`
    values masked (`secrets_of`). Calling it again changes nothing."""
    root = logging.getLogger()
    for h in root.handlers:
        if getattr(h, "_pgdt_json", False):
            return h
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter(secrets_of(env)))
    handler._pgdt_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    level = (env.get(LEVEL_ENV) or "INFO").upper()
    root.setLevel(level if level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO")
    return handler
