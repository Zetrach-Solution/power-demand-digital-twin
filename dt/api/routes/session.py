"""The back-channel logout route (OpenID Connect Back-Channel Logout 1.0, section 2.5 and 2.8): Keycloak posts `logout_token=<JWT>`, form-encoded,
when a session ends, and the API records the session so that its access tokens are refused from then on (dt/api/sessions.py).

The request carries no bearer token and the middleware asks no audience of it (app.BACKCHANNEL_LOGOUT_PATH): the logout token's signature by the realm's
key is the only credential. 200 with no body when the session is recorded; 400, logged `logout-token-invalid`, for a body that is not exactly one
`logout_token` or a token that fails validation; 503 when the API was built without the logout validator. The route reads no table and answers no data.
"""

from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from dt.api import app as api
from dt.api.body import UnsupportedMediaType, read_bounded

LOGOUT_BODY_MAX = 16_384  # bytes: a logout token is well under 2 KiB


def logout_token(raw: bytes | None) -> str | None:
    """The one `logout_token` of a form body, or None: no body (another media type, or over its bound), not ASCII, another field or a repeat."""
    if raw is None:
        return None
    try:
        pairs = parse_qsl(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True)
    except (UnicodeDecodeError, ValueError):
        return None
    return (
        pairs[0][1] if len(pairs) == 1 and pairs[0][0] == "logout_token" and pairs[0][1] else None
    )


def add_routes(router: APIRouter, logout: Callable[[str], str | None] | None) -> None:
    @router.post(
        api.BACKCHANNEL_LOGOUT_PATH,
        response_model=None,
        openapi_extra={api.GRAIN_KEY: "area_hourly", api.READS_KEY: []},
    )  # no data read or served: the coarsest grain
    async def backchannel_logout(request: Request) -> Any:
        if logout is None:
            return JSONResponse(
                status_code=503, content={"code": "unavailable", "message": "unavailable"}
            )
        try:
            raw = await read_bounded(
                request,
                LOGOUT_BODY_MAX,
                api.WRITE_MEDIA_TYPES[("POST", api.BACKCHANNEL_LOGOUT_PATH)],
            )
        except UnsupportedMediaType:  # section 2.8: any request the route cannot accept is a 400
            raw = None
        token = logout_token(raw)
        if token is None or await run_in_threadpool(logout, token) is not None:
            request.scope["refusal"] = "logout-token-invalid"
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        return Response(status_code=200)
