"""The one place the API reads a request body: `read_bounded`, a request-body size limit enforced in the application below the edge proxy
(ASVS 5.0 V15.2.2), as nginx `client_max_body_size` or ASP.NET Core `MaxRequestBodySize` do. A body is refused from its `Content-Length` before
anything is read, or at the first chunk that takes the count past the bound; it is never buffered whole and never drained. It is also the one
place a write's media type is checked (ASVS 5.0 V3.5.2, V2.2.1): a body of another type than the route's is refused before it is read."""

import json
from typing import Any

from fastapi import Request

from dt.api.app import _ascii_digits


def _no_repeat(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("a member name is repeated")
    return dict(pairs)


def loads_unique(raw: bytes) -> Any:
    """`raw` parsed as JSON, or ValueError when it is not JSON, nests deeper than the parser's recursion limit, or repeats a member name in any
    object at any depth (I-JSON, RFC 7493 §2.3: names MUST be unique)."""
    try:
        return json.loads(raw, object_pairs_hook=_no_repeat)
    except RecursionError as too_deep:
        raise ValueError("the body nests too deep") from too_deep


JSON = "application/json"
# the 415's code and message: RFC 9110 §15.5.16, the OWASP REST Security Cheat Sheet's "Validate content types"
UNSUPPORTED = {
    "code": "unsupported-media-type",
    "message": "the request body's media type is not the one this route accepts",
}


class UnsupportedMediaType(Exception):
    """A write whose `Content-Type` is missing, repeated or not its route's media type; raised before a byte of the body is read."""


def check_media_type(request: Request, media_type: str) -> None:
    """Raise UnsupportedMediaType unless the request has exactly one `Content-Type` whose type, parameters dropped and lower-cased, is `media_type`;
    for JSON, a `charset` other than utf-8 is refused too (RFC 8259 §8.1)."""
    declared = request.headers.getlist("content-type")
    if len(declared) != 1:
        raise UnsupportedMediaType
    kind, *parameters = declared[0].split(";")
    if kind.strip().lower() != media_type:
        raise UnsupportedMediaType
    for parameter in parameters:
        name, _, value = parameter.partition("=")
        if (
            media_type == JSON
            and name.strip().lower() == "charset"
            and value.strip().strip('"').lower() != "utf-8"
        ):
            raise UnsupportedMediaType


async def read_bounded(request: Request, limit: int, media_type: str) -> bytes | None:
    """The request's body, or None without reading when `Content-Length` is repeated, is not plain ASCII digits or is over `limit`, and None as
    soon as the bytes counted from the stream pass `limit`, whatever the header said; the rest is never read. UnsupportedMediaType, before
    anything is read, when the request is not of `media_type` (check_media_type), the route's row of dt.api.app.WRITE_MEDIA_TYPES."""
    check_media_type(request, media_type)
    declared = request.headers.getlist("content-length")
    if declared:
        # leading zeros are stripped before the length check and int() parses the stripped form, so it never meets a digit string longer than
        # the limit's own (CPython refuses int() of more than 4,300 digits)
        digits = declared[0].lstrip("0") or "0"
        if (
            len(declared) > 1
            or not _ascii_digits(declared[0])
            or len(digits) > len(str(limit))
            or int(digits) > limit
        ):
            return None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)
