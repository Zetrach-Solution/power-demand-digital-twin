"""The one place the API reads a request body: `read_bounded`, a request-body size limit enforced in the application below the edge proxy
(ASVS 5.0 V15.2.2), as nginx `client_max_body_size` or ASP.NET Core `MaxRequestBodySize` do. A body is refused from its `Content-Length` before
anything is read, or at the first chunk that takes the count past the bound; it is never buffered whole and never drained."""

from fastapi import Request

from dt.api.app import _ascii_digits


async def read_bounded(request: Request, limit: int) -> bytes | None:
    """The request's body, or None without reading when `Content-Length` is repeated, is not plain ASCII digits or is over `limit`, and None as
    soon as the bytes counted from the stream pass `limit`, whatever the header said; the rest is never read."""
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
