"""The API application: GET and HEAD only but the write routes, one disclosure middleware in front of every route, one declared grain on every route.

The middleware runs on every request, before and after the handler, so nothing depends on a route remembering to ask:
  1. any method but GET or HEAD is 405, but the methods and paths of WRITE_ROUTES, each of which takes only its WRITE_MEDIA_TYPES media type (dt/api/body.py);
  2. the audience comes from the verified token (`resolve`, injected; the default refuses everything), never from a header on its own;
  3. a request on a headroom path is answered with one fixed 404 before any handler or lookup runs unless its `kind` is exactly one of the two values
     `reverse` or `load` (an allow-list: any other spelling, a repeat or a missing kind is the same 404; decision 0038 lets a signed-in member ask for both);
  4. the handler's JSON body is passed through `disclose.for_audience`, so a member never receives a field the audience may not see (the run id, the
     estimate version, the build id, the engine layer, the series basis, the provenance block) whatever the route returned;
  5. the request is written to the access log, refused ones too (a 401 is logged with audience "public", the log's word for a caller with no valid
     audience, with refusal `unauthorised:<reason>`; every refusal word is a key of REFUSALS; the token is never logged); if the write of an answered request fails the request is refused (fail closed);
  6. every answer carries SECURITY_HEADERS (a deny-all Content-Security-Policy with frame-ancestors 'none', and nosniff), replacing any a route set;
  7. every request gets a server-made UUID, never one a client sent: the access log row's `entry_id`, the `request_id` of every JSON log line written
     while answering it, and the `X-Request-ID` response header (ASVS 5.0 V16.2.1, V16.2.4);
  8. a read the publication database cannot answer within its statement_timeout (dt/api/store.py, READ_STATEMENT_TIMEOUT_MS), or a database that
     cannot be reached, is `503 unavailable` with Retry-After, never the generic 500; a file route (FILE_ROUTE) reads without that bound
     (ASVS 5.0 V15.1.3, V15.2.2, V16.5.2).
HEAD is served as GET with the same disclosure path and an empty body.
Every file answer names itself through `attachment`, one allow-listed ASCII filename rule; no route builds a Content-Disposition of its own.
`check_routes` fails at startup if a route has no declared grain and is not on the open list, or if a parameter of its contract has no bound.
Inside the middleware, each route's ParameterValidator holds its path and query parameters to the contract before the handler runs.
The routes themselves are feature routers in dt/api/routes/, included by `create_app` in their matching order.
"""

import functools
import inspect
import json
import logging
import pathlib
import re
import uuid
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from http import HTTPStatus
from typing import Any, Literal
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from dt import disclosure
from dt.api import audience as claim_audience
from dt.api import disclose
from dt.api.logjson import REQUEST_ID
from dt.api.store import (
    SELECTED_YEAR,
    SERIES_COLUMN,
    UNBOUNDED_READ,
    FiscalYearUnknown,
    StoreUnavailable,
)
from dt.core import disclosure_rules as rules

FRAME_VARIABLES = tuple(
    SERIES_COLUMN
)  # net, pv, demand: the variables /v1/frames serves, the same as the aggregate and area-frame routes

OPEN_PATHS = frozenset(
    {"/healthz", "/v1/openapi.json", "/docs", "/openapi.json"}
)  # serve no data, need no audience, and are the only requests the access log does not record (a 405 on them is logged)
HEADROOM_PATHS = (
    "/headroom",
    "/headroom/series",
    "/headroom/map",
    "/headroom/export",
)  # a path ending in one of these takes a `kind`, and only reverse or load
ALLOWED_METHODS = ("GET", "HEAD")
# The exceptions to read-only: a member submits a scenario run (decision 0081 point 5.3), names a run of their own (#1727) and cancels it (#2189). Every other method and
# path stays 405. A path is the contract's template; a `{name}` segment is one path segment. The identity provider posts a logout token to
# BACKCHANNEL_LOGOUT_PATH (OpenID Connect Back-Channel Logout 1.0, dt/api/sessions.py): it carries no bearer token, so the middleware asks no audience of it,
# and the route trusts nothing but the logout token's own signature.
BACKCHANNEL_LOGOUT_PATH = "/v1/session/backchannel-logout"
# Each write route's one request media type, as its contract's requestBody declares it; `read_bounded` (dt/api/body.py) refuses any other.
WRITE_MEDIA_TYPES: dict[tuple[str, str], str] = {
    ("POST", "/v1/scenarios/runs"): "application/json",
    ("PATCH", "/v1/scenarios/runs/{run_id}"): "application/json",
    ("POST", BACKCHANNEL_LOGOUT_PATH): "application/x-www-form-urlencoded",
}
# A write route that takes no body has no media type (#2189: a member cancels a run of their own, an AIP-136 custom method).
WRITE_ROUTES = frozenset(WRITE_MEDIA_TYPES) | {("POST", "/v1/scenarios/runs/{run_id}:cancel")}
WRITE_ROUTE_PATTERNS = tuple(
    (m, re.compile(re.sub(r"\\\{\w+\\\}", "[^/]+", re.escape(p)))) for m, p in sorted(WRITE_ROUTES)
)


def is_write_route(method: str, path: str) -> bool:
    """Whether the method and the request's path are one of WRITE_ROUTES."""
    return any(m == method and rx.fullmatch(path) for m, rx in WRITE_ROUTE_PATTERNS)


# Set in the scope of a HEAD request, which the handler sees as GET: a byte route may then answer with its headers alone, its Content-Length the length the
# GET would send, without reading, hashing or recording a delivery (the dataset files).
HEAD_KEY = "pgdt.head"
GRAIN_KEY = "x-grain"
SEARCH_MAX_LIMIT, SEARCH_DEFAULT_LIMIT, SEARCH_MAX_QUERY = 20, 10, 40
MEMBER_REFUSED = {
    "code": "bad-request",
    "message": "invalid request",
}  # the one answer for every refused query parameter
PARAMETER_REFUSED = json.dumps(MEMBER_REFUSED, separators=(",", ":")).encode("utf-8")
PARAMETER_INVALID = "parameter-invalid"  # the access log's word for a parameter outside the contract (ParameterValidator)
SCENARIO_RUN = "run_id"  # the path parameter of the scenario run routes, whose 404 keeps the word run-not-found
# ASCII digits only (int() also reads other Unicode digits), and a number as a plain decimal, as STATISTIC_X
INTEGER_TEXT, NUMBER_TEXT = (
    re.compile(r"-?[0-9]{1,18}"),
    re.compile(r"-?[0-9]{1,18}(\.[0-9]{1,18})?"),
)
PARAMETER_NOT_ALLOWED = json.dumps(
    {"code": "parameter-not-allowed", "message": "parameter not allowed"}, separators=(",", ":")
).encode("utf-8")  # a member's run_id, whatever its value
INTERNAL = json.dumps(
    {"code": "internal", "message": "internal error"}, separators=(",", ":")
).encode(
    "utf-8"
)  # the one answer to an unexpected error: no exception text, query, key or token reaches the client
UNAVAILABLE = json.dumps({"code": "unavailable", "message": "unavailable"}).encode()
RETRY_AFTER_SECONDS = 5  # the Retry-After of the 503 for a publication database that did not answer (RFC 9110 §10.2.3)
RETRY_AFTER = (b"retry-after", str(RETRY_AFTER_SECONDS).encode())
# The file routes, whose reads run without the read bound (UNBOUNDED_READ): every path under /v1/export/, and every path ending in /export
# (the headroom file and a scenario run's two files). A test holds every route that answers through `attachment` to it.
FILE_ROUTE = re.compile(r"/v1/export/.+|/v1/.+/export")
log = logging.getLogger(__name__)
CACHE_KEY = "x-cache"  # "immutable" for a body that is the same for every audience and never changes within a run
NO_STORE = (b"cache-control", b"no-store")
PRIVATE_IMMUTABLE = (b"cache-control", b"private, max-age=31536000, immutable")
VARY = (b"vary", b"Authorization")
# Sent on every answer, whatever its route, audience, method or status: no API answer renders or frames in a browser (W3C CSP Level 3). No X-Frame-Options:
# ASVS 5.0 V3.4.6 calls it obsolete, and frame-ancestors replaces it.
SECURITY_HEADERS = (
    (
        b"content-security-policy",
        b"default-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; sandbox",
    ),
    (b"x-content-type-options", b"nosniff"),
)
SECURITY_HEADER_NAMES = frozenset(k for k, _ in SECURITY_HEADERS)
# the request's id, made here; a route's or a client's value is never passed on
REQUEST_ID_HEADER = b"x-request-id"
DOWNLOAD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(csv|geojson|parquet|zip)")


def attachment(name: str) -> dict[str, str]:
    """The one Content-Disposition of every file the API serves (RFC 6266; ASVS 5.0 V5.4.1): every character outside [A-Za-z0-9._-] becomes `_`,
    leading characters that are not alphanumeric go, and what is left must be a DOWNLOAD_NAME. Anything else raises ValueError, the generic 500."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name).lstrip("._-")
    if not DOWNLOAD_NAME.fullmatch(safe):
        raise ValueError("a download name outside the allow-list")
    return {"Content-Disposition": f'attachment; filename="{safe}"'}


PROBLEM_MEDIA_TYPE = "application/problem+json"
# The 404 of a fiscal year with no sealed build (#1935): its fixed problem fields, beside the word the access log takes
YEAR_UNKNOWN = {"code": "fiscal-year-unknown", "message": "no published build of that fiscal year"}


def problem(
    request: Request,
    status: int,
    title: str,
    content: Mapping[str, Any],
    word: str,
    errors: list[dict[str, str]] | None = None,
) -> JSONResponse:
    """The API's one RFC 9457 problem answer: `content`'s code and message, the problem's type, title and status, and the `errors` extension when given. Its
    word (a key of REFUSALS) is named for the access log's row (ASVS 5.0 V16.3.2)."""
    request.scope["refusal"] = word
    body = {**content, "type": "about:blank", "title": title, "status": status}
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(status_code=status, content=body, media_type=PROBLEM_MEDIA_TYPE)


async def select_year(fy: int | None = None) -> None:
    """The dependency of every run-scoped read route (FISCAL_YEAR): the request's `fy`, held to the contract by the ParameterValidator, for `PubStore.run`
    to read (SELECTED_YEAR). Async, so it sets the request's own context, which the route's thread then runs in."""
    SELECTED_YEAR.set(fy)


FISCAL_YEAR = [Depends(select_year)]  # `dependencies=api.FISCAL_YEAR` on a route that takes `fy`


MEDIA_KEY, READS_KEY = (
    "x-media",
    "x-reads",
)  # a route that returns bytes, or is cached immutably, declares its reads; see check_routes
# What only the internal view reads (schema pub_internal; a member is not served this key, dt/api/disclose.py), and the generated files of the
# repository a route reads in place of a table. `api.route` writes both beside x-reads, which names what the member view reads.
READS_INTERNAL_KEY, READS_FILES_KEY = disclose.READS_INTERNAL_KEY, "x-reads-files"
# The UI copy and the published key numbers are public by design (the Lead's ruling of 2026-11-02): the sign-in page needs them before there is a token. These two GET
# paths, and no other, answer a request with no token, and always with the member view of schema pub, whatever credential the request carries. Every other path keeps
# refusing a request without a valid token.
REGISTER_SOURCES_FILE = (
    pathlib.Path(__file__).resolve().parent / "register_sources.json"
)  # generated by dt/publish/register_sources_json.py; a test holds it to the copy file
PUBLIC_PATHS = frozenset({"/v1/copy", "/v1/key-numbers"})
# Versioned deprecation (OpenAPI `deprecated`, RFC 9745 Deprecation, RFC 8594 Sunset): a 200 whose schema in the contract still reaches a property
# marked `deprecated` carries these two headers, set in the middleware and nowhere else. The contract decides the routes (`deprecated_paths`), so the
# headers leave with the contract's last deprecated property. Today: Unit and Headroom's capacity and capacitySource (#1452).
SPEC_FILE = pathlib.Path(__file__).resolve().parent / "openapi.yaml"
DEPRECATION = (b"deprecation", b"@1797897600")  # 2026-12-22T00:00:00Z
SUNSET = (
    b"sunset",
    b"Tue, 29 Dec 2026 00:00:00 GMT",
)  # the date the deprecated properties' descriptions name
SCHEMA_REF = "#/components/schemas/"
STATISTIC_X = re.compile(
    r"-?[0-9]{1,7}(\.[0-9]{1,6})?"
)  # a plain decimal: no exponent, no sign other than a minus, no space
STATISTIC_X_MAX = (
    1e6  # MW: far above any station, so a threshold is never a way to send a huge number
)
MEMBER_SAFE_SCHEMAS = (
    "pub.",
    "metadata.",
)  # what the member role may read: schema pub and the metadata tables
# The access log's refusal vocabulary (ASVS 5.0 V16.3.1 to V16.3.3; the OWASP Logging Vocabulary's authn and authz events), the one registry:
# every word the middleware or a route writes to a row's `refusal` is a key here, and its meaning is the documentation of the event. A 401's
# reason comes from the resolver (`scope["auth_refusal"]`, dt/api/tokens.py); a route names its denial in `scope["refusal"]`. The caller is
# never told the word: the status, body and headers stay as they were. A 4xx answer is a refused request and always carries a word: a route's own
# word wins, and a status without one takes status_refusal's word (the OWASP Logging Vocabulary's input_validation_fail, and the 404s its
# malicious_excess_404 counts). A row of an answered request has no refusal.
REFUSALS: dict[str, str] = {
    "unauthorised:missing": "no bearer token, or an Authorization header of another form",
    "unauthorised:expired": "the token's exp has passed",
    "unauthorised:not-yet-valid": "the token's nbf or iat is in the future",
    "unauthorised:signature": "the token's signature does not verify against the issuer's key",
    "unauthorised:algorithm": "the token is signed with an algorithm other than RS256 (none, or the HS256 confusion)",
    "unauthorised:issuer": "the token was issued by another issuer",
    "unauthorised:audience": "the token's aud does not name this API",
    "unauthorised:claims": "the token lacks a required claim (exp, iss, aud or auth_time), or its auth_time is not an integer or lies in the future",
    "unauthorised:session-max-age": "the token's auth_time is older than the realm's maximum session lifetime (ssoSessionMaxLifespan)",
    "unauthorised:malformed": "the token cannot be decoded",
    "unauthorised:invalid": "PyJWT refused the token for another reason",
    "unauthorised:not-access": "a verified token that is not an access token (an ID or refresh token)",
    "unauthorised:audience-claim": "a verified access token whose audience claim names none of the API's audiences",
    "unauthorised:session-ended": "a verified access token of a session the identity provider has ended (back-channel logout, dt/api/sessions.py)",
    "unauthorised:verifier-unavailable": "the verifier could not decide (the key lookup failed or the JWKS is unreachable)",
    "unauthorised:unresolved": "the resolver resolved nobody and named no reason (a resolver that raised, or the default deny_all)",
    "method-not-allowed": "a method other than GET or HEAD, but the one write route; or a method the matched route does not register (405)",
    "headroom-kind": "a headroom request without exactly one kind, reverse or load (the fixed 404)",
    "parameter-not-allowed": "a member named a run_id (400)",
    "fiscal-year-unknown": "a fiscal year with no sealed build, or an internal run_id whose build is of another year (the 404 problem)",
    "parameter-invalid": "a query name the contract does not declare, a repeat or a value outside its schema (400); a path value outside it (the fixed 404)",
    "refused": "a route refused the caller (403)",
    "logout-token-invalid": "a back-channel logout request whose logout token is missing, repeated or fails validation (400)",
    "refused:no-organisation": "a scenario route: the token names no single organisation (403)",
    "quota": "a scenario submit over the organisation's quota of open runs (429)",
    "run-not-found": "a scenario run id the caller's organisation does not hold: unknown, malformed or another organisation's, which read alike, never a colleague's (404)",
    "run-not-owned": "a scenario run of the caller's organisation that another member submitted: an object-level authorisation failure (OWASP authz_fail), answered as the one 404 by the rename and 403 by the cancel",
    "run-not-cancellable": "a cancel of the caller's own scenario run that has already succeeded or failed (409 not_cancellable)",
    "body-invalid": "a write body the route refused: over its byte bound, not strict JSON of its schema, a repeated member name, or outside its bounds or cost cap (422)",
    "unsupported-media-type": "a write whose Content-Type is missing, repeated or not its route's media type (415)",
    "request-invalid": "a request the framework or a route could not read, where no more specific word applies (400)",
    "not-found": "a path no route matches, or a key the route does not hold (the fixed 404)",
    "request-refused": "any other 4xx no route named and STATUS_REFUSALS has no row for (a framework 413 or 415, say)",
    "store-unavailable": "the publication database did not answer within the read deadline or could not be reached (503)",
    "internal": "the handler raised; the generic 500",
    "aborted": "the request was cancelled before an answer",
}
# the word of a refused request whose route named none, by status: the one fallback, every value a key of REFUSALS; any other 4xx takes
# OTHER_4XX_REFUSAL, so no 4xx row is ever left without a word
STATUS_REFUSALS: dict[int, str] = {
    400: "request-invalid",
    403: "refused",
    404: "not-found",
    405: "method-not-allowed",
    422: "body-invalid",
}
OTHER_4XX_REFUSAL = "request-refused"


def status_refusal(status: int) -> str | None:
    """The fallback word for a status no route named: its row of STATUS_REFUSALS, OTHER_4XX_REFUSAL for any other 4xx, None otherwise."""
    return STATUS_REFUSALS.get(status, OTHER_4XX_REFUSAL if 400 <= status < 500 else None)


# A resolver maps a request to its audience claim value, or None. The access log takes one row per request and may return anything: an awaitable
# counts as a failed write (DisclosureMiddleware._record).
Resolver = Callable[[Scope], str | None]
AccessLog = Callable[[dict[str, Any]], object]


def deprecated_paths(spec: Mapping[str, Any]) -> frozenset[str]:
    """The contract's GET paths whose 200 schema reaches a property marked `deprecated`, through any $ref."""
    schemas = (spec.get("components") or {}).get("schemas") or {}
    seen: set[str] = set()

    def carries(node: Any) -> bool:
        if isinstance(node, list):
            return any(carries(v) for v in node)
        if not isinstance(node, dict):
            return False
        properties = node.get("properties") or {}
        if any(isinstance(p, dict) and p.get("deprecated") is True for p in properties.values()):
            return True
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(SCHEMA_REF):
            name = ref[len(SCHEMA_REF) :].split("/")[0]
            if name not in seen:
                seen.add(name)
                if carries(schemas.get(name)):
                    return True
        return any(carries(v) for k, v in node.items() if k != "$ref")

    found = set()
    for path, operations in (spec.get("paths") or {}).items():
        seen.clear()
        if carries((((operations or {}).get("get") or {}).get("responses") or {}).get("200")):
            found.add(path)
    return frozenset(found)


@functools.cache
def contract() -> dict[str, Any]:
    """The contract, read once: the one API document (dt/api/openapi.yaml)."""
    import yaml

    return yaml.safe_load(SPEC_FILE.read_text(encoding="utf-8"))


@functools.cache
def contract_deprecated_paths() -> frozenset[str]:
    return deprecated_paths(contract())


def resolve_ref(spec: Mapping[str, Any], node: Any) -> Any:
    """`node` with its own `$ref` into the document followed, as often as it takes."""
    while isinstance(node, dict) and str(node.get("$ref", "")).startswith("#/"):
        node = functools.reduce(lambda n, k: n[k], node["$ref"][2:].split("/"), spec)
    return node


def is_bounded(spec: Mapping[str, Any], schema: Any) -> bool:
    """A parameter schema with a bound (ASVS V2.2.1): an enum or const, a boolean, a number with a minimum and a maximum, a string with a
    maxLength and a pattern, or an array with a maxItems whose items are bounded."""
    s = resolve_ref(spec, schema) or {}
    kind = s.get("type")
    if "enum" in s or "const" in s or kind == "boolean":
        return True
    if kind in ("integer", "number"):
        return "minimum" in s and "maximum" in s
    if kind == "string":
        return "maxLength" in s and "pattern" in s
    return kind == "array" and "maxItems" in s and is_bounded(spec, s.get("items"))


def contract_parameters(
    spec: Mapping[str, Any], path: str, method: str
) -> list[dict[str, Any]] | None:
    """The parameters the contract declares for a served route (`{key:path}` is the contract's `{key}`), each resolved; None when the contract
    has no such operation (a route a test plants)."""
    item = (spec.get("paths") or {}).get(re.sub(r"\{(\w+):\w+\}", r"{\1}", path)) or {}
    op = item.get(method.lower())
    return None if op is None else [resolve_ref(spec, p) for p in op.get("parameters") or []]


def _typed(schema: Mapping[str, Any], text: str) -> Any:
    """A parameter's text as its schema's type; a text that is not of the type stays text, which the schema then refuses."""
    kind = schema.get("type")
    if kind == "integer" and INTEGER_TEXT.fullmatch(text):
        return int(text)
    if kind == "number" and NUMBER_TEXT.fullmatch(text):
        return float(text)
    if kind == "boolean":
        return {"true": True, "false": False}.get(text, text)
    # an array is style form, explode false: one comma-separated value; an empty item is no item, as the routes read it
    if kind == "array":
        return [v for v in text.split(",") if v]
    return text


class ParameterValidator:
    """Contract-first request validation (ASVS 5.0 V2.2.1, V2.2.2): wraps one route's ASGI app, so it runs after DisclosureMiddleware has made its own
    answers, and refuses before the handler a query name the operation does not declare, a repeated query name, and a value outside its contract
    schema. A query is the one 400 (MEMBER_REFUSED); a path parameter is the fixed 404, which does not tell a malformed id from an unknown one.
    Combination rules (V2.2.3) stay in the routes."""

    def __init__(
        self, app: ASGIApp, spec: Mapping[str, Any], parameters: Iterable[Mapping[str, Any]]
    ) -> None:
        from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

        self.app = app
        self.path: dict[str, tuple[Mapping[str, Any], Any]] = {}
        self.query: dict[str, tuple[Mapping[str, Any], Any]] = {}
        for p in parameters:
            schema = resolve_ref(spec, p["schema"])
            # the document's components ride along, so a nested $ref resolves as in the contract
            check = Draft202012Validator({**schema, "components": spec.get("components") or {}})
            (self.path if p["in"] == "path" else self.query)[p["name"]] = (schema, check)

    @staticmethod
    def _fits(entry: tuple[Mapping[str, Any], Any], text: str) -> bool:
        schema, check = entry
        return bool(check.is_valid(_typed(schema, text)))

    def refusal(self, scope: Scope) -> tuple[int, bytes, str] | None:
        for name, value in (scope.get("path_params") or {}).items():
            if name in self.path and not self._fits(self.path[name], str(value)):
                # a scenario run's id keeps the run's one refusal word: malformed, unknown and another organisation's read alike
                return (
                    404,
                    disclose.FIXED_404,
                    ("run-not-found" if name == SCENARIO_RUN else PARAMETER_INVALID),
                )
        pairs = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
        if len({n for n, _ in pairs}) != len(pairs) or any(
            n not in self.query or not self._fits(self.query[n], v) for n, v in pairs
        ):
            return 400, PARAMETER_REFUSED, PARAMETER_INVALID
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refused = self.refusal(scope) if scope["type"] == "http" else None
        if refused is None:
            return await self.app(scope, receive, send)
        status, body, scope["refusal"] = refused
        await _respond(send, status, body)


def deny_all(scope: Scope) -> None:
    """The default audience resolver: nobody. The deployment injects one that reads the verified token claim `audience`."""
    return None


def _audience_class(name: str | None) -> str | None:
    """The API serves two views. The token's claim has three values (dt/api/audience.py): internal is the internal view, authenticated and partner are
    members; anything else, including public, is refused."""
    if name == "internal":
        return disclose.INTERNAL
    if name in claim_audience.CLAIM_VALUES:
        return disclose.MEMBER
    return None


def _query(scope: Scope, keep_blank: bool = False) -> dict[str, list[str]]:
    from urllib.parse import parse_qs

    return parse_qs(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=keep_blank)


def is_headroom_path(path: str) -> bool:
    return any(path.rstrip("/").endswith(p) for p in HEADROOM_PATHS)


def member_may_ask(scope: Scope) -> bool:
    """The allow-list: on a headroom path the `kind` is exactly one value, `reverse` or `load`. Everything else (Load, LOAD, 'load ', a repeated kind, none)
    is answered with the one fixed 404."""
    return not is_headroom_path(scope["path"]) or _query(scope).get("kind") in (
        ["reverse"],
        ["load"],
    )


async def _respond(
    send: Send, status: int, body: bytes, headers: Iterable[tuple[bytes, bytes]] = ()
) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                NO_STORE,
                VARY,
            ]
            + list(headers),
        }
    )
    await send({"type": "http.response.body", "body": body})


class _Reply:
    """What the client is about to receive: the status it will see, the headers and the body; `refusal` is the word for the access log."""

    def __init__(
        self,
        status: int,
        headers: list[tuple[bytes, bytes]],
        body: bytes,
        refusal: str | None = None,
    ) -> None:
        self.status, self.headers, self.body, self.refusal = status, headers, body, refusal


def _packed(
    status: int,
    body: bytes,
    headers: Iterable[tuple[bytes, bytes]] = (),
    refusal: str | None = None,
) -> _Reply:
    return _Reply(
        status,
        [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            NO_STORE,
            VARY,
        ]
        + list(headers),
        body,
        refusal,
    )


class DisclosureMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        resolve: Resolver = deny_all,
        log: AccessLog | None = None,
        open_paths: AbstractSet[str] = OPEN_PATHS,
        byte_routes: Iterable[re.Pattern[str]] = (),
        immutable_routes: Iterable[re.Pattern[str]] = (),
        deprecated_routes: Iterable[re.Pattern[str]] = (),
    ) -> None:
        self.app, self.resolve, self.log, self.open_paths, self.byte_routes = (
            app,
            resolve,
            log,
            open_paths,
            tuple(byte_routes),
        )
        self.immutable_routes = tuple(immutable_routes)
        self.deprecated_routes = tuple(deprecated_routes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
        ):  # lifespan passes through. No websocket route exists; a future one must be logged and disclosed before it is added (test_no_route_is_a_websocket)
            return await self.app(scope, receive, send)
        # never read from a header: a caller must not choose its own audit key
        request_id = str(uuid.uuid4())
        scope["request_id"] = request_id
        token = REQUEST_ID.set(request_id)
        exempt = UNBOUNDED_READ.set(bool(FILE_ROUTE.fullmatch(scope["path"])))
        try:
            await self._serve(scope, receive, send, request_id)
        finally:
            UNBOUNDED_READ.reset(exempt)
            REQUEST_ID.reset(token)

    async def _serve(self, scope: Scope, receive: Receive, send: Send, request_id: str) -> None:
        method, path = scope["method"], scope["path"]
        if method == "HEAD":  # every answer to HEAD, early refusals included, has no body
            real_send = send

            async def send(message: Message) -> None:
                await real_send(
                    {**message, "body": b""} if message["type"] == "http.response.body" else message
                )

        unsupported = (
            method not in ALLOWED_METHODS and not is_write_route(method, path)
        )  # answered 405 before anything else, and logged like every other request (probing is what the log is for)
        opened = path in self.open_paths and not unsupported
        public = (
            path in PUBLIC_PATHS or (method, path) == ("POST", BACKCHANNEL_LOGOUT_PATH)
        ) and not unsupported
        if (
            method == "HEAD"
        ):  # the router registers GET only; HEAD takes the same path, body dropped. HEAD_KEY tells a byte route it is asked for its headers only
            scope = {**scope, "method": "GET", HEAD_KEY: True}
        try:
            name = (
                None if opened or public or unsupported else self.resolve(scope)
            )  # a public path never asks who the caller is: the answer does not depend on it
        except Exception:  # a resolver that fails resolves nobody
            name, scope["auth_refusal"] = None, None
        audience = disclose.MEMBER if opened or public else _audience_class(name)
        scope["audience_view"] = audience
        scope["audience_name"] = (
            "public"
            if public
            else (
                name
                if name in claim_audience.CLAIM_VALUES
                else ("authenticated" if opened else None)
            )
        )  # the access log's word for a caller with no credential

        reply, aborted = None, False
        try:
            if unsupported:
                reply = _packed(
                    405,
                    json.dumps({"code": "method-not-allowed", "message": "read-only"}).encode(),
                    [(b"allow", b"GET, HEAD")],
                    refusal="method-not-allowed",
                )
            else:
                reply = await self._answer(scope, receive, audience, opened, method, path)
        except StoreUnavailable as e:  # the database is shed as a 503 the client may retry, never a server bug (ASVS 5.0 V16.5.2)
            cause = e.__cause__
            log.warning(
                "publication database unavailable answering %s %s (%s, sqlstate %s)",
                method,
                path,
                type(cause).__name__,
                getattr(cause, "sqlstate", None),
            )
            reply = _packed(503, UNAVAILABLE, [RETRY_AFTER], refusal="store-unavailable")
        except Exception:  # the last-resort handler: a handler that raised is answered with the one generic 500; the traceback goes to the log only
            log.exception("unhandled exception answering %s %s", method, path)
            reply = _packed(500, INTERNAL, refusal="internal")
        except BaseException:  # a cancelled request: logged as aborted
            aborted = True
            raise
        finally:
            # The one place the access log is written, whatever the request ends in. `reply` is what the client is about to receive; it is None only when
            # a request is cancelled, and then nothing is sent (the handler's messages are buffered, so no status of ours has reached the client).
            logged = self._record(scope, method, path, opened, reply, aborted)
        if (
            not logged and reply.status != 401
        ):  # the log write failing refuses the request; a 401 stands, the failed sign-in is not worth a 503
            reply = _packed(503, UNAVAILABLE)
        # one security rule for every answer, beside the caching rule: a route's own policy is replaced by the API's deny-all one
        headers = [
            (k, v)
            for k, v in reply.headers
            if k.lower() not in SECURITY_HEADER_NAMES and k.lower() != REQUEST_ID_HEADER
        ]
        await send(
            {
                "type": "http.response.start",
                "status": reply.status,
                "headers": headers
                + list(SECURITY_HEADERS)
                + [(REQUEST_ID_HEADER, request_id.encode())],
            }
        )
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else reply.body})

    def _record(
        self,
        scope: Scope,
        method: str,
        path: str,
        opened: bool,
        reply: _Reply | None,
        aborted: bool = False,
    ) -> bool:
        if self.log is None or opened:
            return True
        status, refusal = (
            (reply.status, reply.refusal)
            if reply is not None
            else (500, "aborted" if aborted else None)
        )
        try:
            sent = (
                0 if (reply is None or method == "HEAD") else len(reply.body)
            )  # what the client is sent: an export is audited by path and size
            written = self.log(
                {
                    "audience": scope["audience_name"] or "public",
                    "method": method,
                    "path": path,
                    "status": status,
                    "refusal": refusal,
                    "subject": scope.get("subject"),
                    "bytes": sent,
                    "request_id": scope.get("request_id"),
                }
            )
        except Exception:
            return False
        if inspect.isawaitable(
            written
        ):  # an async writer returns before it has written anything: that is not a row, so the write failed (fail closed)
            if inspect.iscoroutine(written):
                written.close()
            return False
        return True

    async def _answer(
        self,
        scope: Scope,
        receive: Receive,
        audience: str | None,
        opened: bool,
        method: str,
        path: str,
    ) -> _Reply:
        """The reply for one request with a resolved audience (or none). Returns a `_Reply`; sends nothing, logs nothing."""
        if audience is None:
            return _packed(
                401,
                json.dumps({"code": "unauthorised", "message": "no valid audience"}).encode(),
                refusal=f"unauthorised:{scope.get('auth_refusal') or 'unresolved'}",
            )

        if audience == disclose.MEMBER and not member_may_ask(scope):
            return _packed(404, disclose.FIXED_404, refusal="headroom-kind")

        if (
            audience == disclose.MEMBER
            and not opened
            and "run_id" in _query(scope, keep_blank=True)
        ):  # a member is served the champion run and is never shown a run id, so it may not name one: one fixed answer, whatever the value
            return _packed(400, PARAMETER_NOT_ALLOWED, refusal="parameter-not-allowed")

        start: dict[str, Any]
        chunks, start = [], {}

        async def capture(message: Message) -> None:
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await self.app(scope, receive, capture)
        status = start.get("status", 500)
        named = scope.get(
            "refusal"
        )  # a route's own word for its denial; a word not in REFUSALS falls back to the status's
        refusal = named if named in REFUSALS else status_refusal(status)
        body = b"".join(chunks)
        # one caching rule for the whole API, set here and nowhere else: nothing is `public`, and every response varies by the credential. A body that
        # differs by audience is `no-store`; a route that declared x-cache immutable (geometry, the same for both audiences) may be kept privately.
        keep_private = status in (200, 304) and any(rx.match(path) for rx in self.immutable_routes)
        headers = [
            (k, v)
            for k, v in start.get("headers", [])
            if k.lower() not in (b"content-length", b"cache-control", b"vary")
        ]
        headers += [PRIVATE_IMMUTABLE if keep_private else NO_STORE, VARY]
        if status == 200 and any(rx.match(path) for rx in self.deprecated_routes):
            headers += [DEPRECATION, SUNSET]
        # JSON, and the submit's RFC 9457 problem (#1911), pass through `for_audience`; a file (GeoJSON is application/geo+json) keeps its bytes
        is_json = any(
            k.lower() == b"content-type"
            and (b"application/json" in v or b"application/problem+json" in v)
            for k, v in headers
        )
        if (
            audience == disclose.MEMBER
            and body
            and not is_json
            and not any(rx.match(path) for rx in self.byte_routes)
        ):
            # only JSON passes through `for_audience`; bytes reach a member only from a route that declared member-safe sources (check_routes)
            return _packed(500, INTERNAL)
        if is_json and body:
            parsed = json.loads(body)
            if (
                keep_private
                and status == 200
                and disclose.for_audience(parsed, disclose.MEMBER) != parsed
            ):
                # an immutable body must be the same for every audience: if member disclosure would change it, it holds something audience-specific
                return _packed(500, INTERNAL)
            body = json.dumps(
                disclose.for_audience(parsed, audience), ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        # A HEAD answer keeps the length the handler declared for the body it did not send; every other answer states the length of what it sends.
        declared = next(
            (v for k, v in start.get("headers", []) if k.lower() == b"content-length"), None
        )
        length = (
            declared
            if method == "HEAD" and declared is not None and not body
            else str(len(body)).encode()
        )
        return _Reply(status, headers + [(b"content-length", length)], body, refusal)


PUBLICATION_TABLE = re.compile(r"(pub|metadata)\.[a-z_][a-z0-9_]*")
INTERNAL_TABLE = re.compile(r"pub_internal\.[a-z_][a-z0-9_]*")
REPOSITORY_FILE = re.compile(
    r"[a-z0-9_]+(/[a-z0-9_]+)*\.[a-z]+"
)  # a path from the repository root: lower case, no `..`, no leading slash
# The scenario runs (decision 0081): schema `scenario`, read as pub_scenario_w under row-level security keyed on the caller's organisation, which comes
# from the verified token alone (dt/api/tokens.py). Such a read is declared in x-reads-organisation and nowhere else.
ORGANISATION_TABLE = re.compile(r"scenario\.[a-z_][a-z0-9_]*")
ORGANISATION_SCHEMA = "scenario."
READS_ORGANISATION_KEY = "x-reads-organisation"
WRITES_ORGANISATION_KEY = "x-writes-organisation"  # what a write route writes, scoped to the caller's organisation: schema scenario only, as reads


def route(
    grain: str,
    reads: Iterable[str],
    internal_reads: Iterable[str] = (),
    files: Iterable[str] = (),
    organisation_reads: Iterable[str] = (),
    organisation_writes: Iterable[str] = (),
) -> dict[str, Any]:
    """The keyword arguments of a new read-only route: `@router.get("/v1/x", **api.route("area_hourly", ["pub.x"]))`. The route declares its grain and the
    tables it reads, as tests/unit/test_api_contract.py holds every route to. `reads` names what the member view reads (pub or metadata); `internal_reads`
    names what the internal view reads beyond it (pub_internal only); `files` names the generated files of the repository the route reads;
    `organisation_reads` names what it reads scoped to the caller's organisation (schema scenario only), and `organisation_writes` what a write route
    writes so (schema scenario only). A grain the disclosure rules do not know, no table and no file, or a name outside its own list's schemas is
    refused, and schema scenario is refused in every list but the two organisation-scoped ones."""
    tables, internal, paths, scoped, writes = (
        list(reads),
        list(internal_reads),
        list(files),
        list(organisation_reads),
        list(organisation_writes),
    )
    if grain not in rules.GRAINS:
        raise ValueError(f"grain {grain!r} is not one of {rules.GRAINS}")
    if any(not ORGANISATION_TABLE.fullmatch(str(t)) for t in writes):
        raise ValueError(f"organisation_writes must name schema.table in scenario: {writes}")
    if not (tables or paths or scoped or writes) or any(
        not PUBLICATION_TABLE.fullmatch(str(t)) for t in tables
    ):
        raise ValueError(f"reads must name schema.table in pub or metadata: {tables}")
    if any(not INTERNAL_TABLE.fullmatch(str(t)) for t in internal):
        raise ValueError(f"internal_reads must name schema.table in pub_internal: {internal}")
    if any(
        not REPOSITORY_FILE.fullmatch(str(f)) or str(f).startswith(ORGANISATION_SCHEMA)
        for f in paths
    ):
        raise ValueError(f"files must name a path from the repository root: {paths}")
    if any(not ORGANISATION_TABLE.fullmatch(str(t)) for t in scoped):
        raise ValueError(f"organisation_reads must name schema.table in scenario: {scoped}")
    extra: dict[str, Any] = {GRAIN_KEY: grain, READS_KEY: tables}
    if internal:
        extra[READS_INTERNAL_KEY] = internal
    if paths:
        extra[READS_FILES_KEY] = paths
    if scoped:
        extra[READS_ORGANISATION_KEY] = scoped
    if writes:
        extra[WRITES_ORGANISATION_KEY] = writes
    return {"response_model": None, "openapi_extra": extra}


def check_routes(
    app: FastAPI, open_paths: AbstractSet[str] = OPEN_PATHS, spec: Mapping[str, Any] | None = None
) -> None:
    """Every route has a declared grain or is on the open list, its declared reads keep to their schemas, and every parameter the contract gives it
    is bounded; raises otherwise (run at startup and in a test)."""
    missing, unsafe, misdeclared = [], [], []
    spec = contract() if spec is None else spec
    unbounded = [
        f"{getattr(route, 'path', '')} {p.get('name')}"
        for route in app.routes
        for method in getattr(route, "methods", None) or ()
        for p in contract_parameters(spec, getattr(route, "path", ""), method) or []
        if not is_bounded(spec, p.get("schema"))
    ]
    if unbounded:
        raise RuntimeError(
            f"parameters whose contract schema has no bound (an enum, a range, or a maxLength and a pattern): {unbounded}"
        )
    for route in app.routes:
        path = getattr(route, "path", "")
        if path in open_paths or not hasattr(route, "methods"):
            continue
        extra = getattr(route, "openapi_extra", None) or {}
        if extra.get(GRAIN_KEY) not in rules.GRAINS:
            missing.append(path)
        if any(
            not str(r).startswith(MEMBER_SAFE_SCHEMAS) for r in extra.get(READS_KEY) or []
        ) or any(
            not INTERNAL_TABLE.fullmatch(str(r)) for r in extra.get(READS_INTERNAL_KEY) or []
        ):  # schema pub_internal is named in x-reads-internal and nowhere else
            misdeclared.append(path)
        scoped = (extra.get(READS_ORGANISATION_KEY) or []) + (
            extra.get(WRITES_ORGANISATION_KEY) or []
        )
        if (
            any(not ORGANISATION_TABLE.fullmatch(str(r)) for r in scoped)
            or any(
                str(r).startswith(ORGANISATION_SCHEMA)
                for key in (READS_KEY, READS_INTERNAL_KEY, READS_FILES_KEY)
                for r in extra.get(key) or []
            )
        ):  # schema scenario is read scoped to the caller's organisation, declared in x-reads-organisation, and named nowhere else
            misdeclared.append(path)
        # an organisation's rows are never kept by a cache; as bytes (a member's own scenario result as a file, #1467) they also obey the byte rule below
        if scoped and extra.get(CACHE_KEY) == "immutable":
            unsafe.append(path)
        if extra.get(MEDIA_KEY) == "bytes" or extra.get(CACHE_KEY) == "immutable":
            # A byte route skips the JSON disclosure; an immutable route is kept by a cache under an address that does not name the audience. Both may read
            # only what the member role may read (schema pub, metadata), which is the static half of "the body is the same for every audience". The runtime
            # half is in the middleware: an immutable body that member disclosure would change is never cached or served.
            reads = extra.get(READS_KEY) or []
            if (
                not reads
                or any(not str(r).startswith(MEMBER_SAFE_SCHEMAS) for r in reads)
                or extra.get(READS_INTERNAL_KEY)
            ):
                unsafe.append(path)
    if unsafe:
        raise RuntimeError(
            f"byte routes and immutable routes must declare {READS_KEY} naming only tables the member role may read (schema pub or metadata), and no {READS_INTERNAL_KEY}; an immutable route no {READS_ORGANISATION_KEY}: {unsafe}"
        )
    if misdeclared:
        raise RuntimeError(
            f"{READS_KEY} may name only schema pub or metadata, {READS_INTERNAL_KEY} only schema pub_internal, and schema scenario is named only in {READS_ORGANISATION_KEY} or {WRITES_ORGANISATION_KEY}: {misdeclared}"
        )
    if missing:
        raise RuntimeError(
            f"routes with no declared grain (add openapi_extra={{'{GRAIN_KEY}': ...}} or put them on the open list): {missing}"
        )


def _ascii_digits(text: str) -> bool:
    """str.isdigit() also accepts superscripts and other Unicode digits (a header byte 0xB2 decodes to one), which int() then rejects: only 0-9 count."""
    return bool(text) and text.isascii() and text.isdigit()


def frame_etag(run: str, sha: str, view: str) -> str:
    """The frame file's validator. Internal readers get the run and the file's hash; a member's carries the hash alone, because a member receives no run id in any header either
    (ruling of 2026-10-23). The hash changes whenever the file does."""
    return f'"{sha}"' if view == disclose.MEMBER else f'"{run}-{sha}"'


def parse_range(header: str | None, size: int) -> tuple[int, int] | Literal["unsatisfiable"] | None:
    """One byte range of a Range header as (first, last) inclusive, 'unsatisfiable' when it lies outside the file, or None when there is no usable range (no header, a
    syntax this API does not serve such as several ranges or another unit): the caller then sends the whole file, which RFC 9110 allows for a range it ignores."""
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first_text, dash, last_text = header[6:].strip().partition("-")
    if (
        not dash
        or not (_ascii_digits(first_text) or (first_text == "" and _ascii_digits(last_text)))
        or (last_text and not _ascii_digits(last_text))
    ):
        return None
    if first_text == "":  # the last n bytes
        n = int(last_text)
        return "unsatisfiable" if n == 0 else (max(0, size - n), size - 1)
    first = int(first_text)
    last = min(int(last_text), size - 1) if last_text else size - 1
    if first >= size or (last_text and int(last_text) < first):
        return "unsatisfiable" if first >= size else None
    return first, last


def series_left_out(station: Mapping[str, Any]) -> str | None:
    """Why the series export leaves a station out of its file, or None when it goes in: `no_series` (no series row). The one selection the series route writes its file by and the
    bundle counts by, so the panel's count of the stations a file will hold cannot disagree with the file. A station's capacity decides nothing here: the public-data estimates are
    open data behind member login (the project lead, 2026-11-13)."""
    return None if station["has_series"] else "no_series"


def bundle_with_export(found: dict[str, Any]) -> dict[str, Any]:
    """The bundle with what the export panel reads before the click: the policy's limits, and for each area how many of its units the series export would write. The count
    comes from `series_left_out` and the policy, never from a copy of them. This function adds no per-unit flag of its own."""
    by_area = {a: 0 for a in found["areas"]}
    for u in found["units"]:
        if series_left_out({"has_series": u["hasSeries"]}) is None:
            by_area[u["area"]] += 1
    return {**found, "seriesExportableByArea": by_area, "exportLimits": export_limits()}


def export_limits() -> dict[str, Any]:
    """The most substations one export file may hold, read from the disclosure policy on every call and never typed: `series` is series_export.max_stations, `list` is
    station_list_export.max_stations. A limit the policy does not define is null (that export is not switched on). The panel reads them from the bundle, so it never has to
    ask a route that would build a file, and record its release, to find out."""
    policy = disclosure.policy()
    return {
        "series": (policy.get("series_export") or {}).get("max_stations"),
        "list": (policy.get("station_list_export") or {}).get("max_stations"),
    }


@functools.lru_cache(maxsize=1)
def _register_sources() -> dict[str, Any]:
    """The rows of Sources and terms, read once from the generated file beside this module."""
    return json.loads(REGISTER_SOURCES_FILE.read_text(encoding="utf-8"))


def create_app(
    store: Any,
    resolve: Resolver = deny_all,
    log: AccessLog | None = None,
    scenario_runs: Callable[[], Any] | None = None,
    dag_runs: Any = None,
    logout: Callable[[str], str | None] | None = None,
) -> FastAPI:
    """The application. `store` reads the publication database (see dt/api/store.py when it lands); `resolve` maps a request to its audience.
    `scenario_runs` makes the scenario runs' store (dt/api/store.py, `ScenarioRuns`), called on the scenario route's first request, so no other route
    depends on it; None, the scenario routes answer 503. `dag_runs` triggers a submitted run in Airflow (dt/api/dag_runs.py, `DagRuns`); None, or
    one that is not configured, the write route answers 503 and writes nothing. `logout` validates a back-channel logout token and records its session
    (dt/api/sessions.py, `LogoutTokens.accept`); None, the back-channel logout route answers 503."""
    app = FastAPI(
        title="PGDT publication API",
        version="0.1.0",
        openapi_url="/v1/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    app.state.store = store
    from dt.api.dataset_export import DatasetFiles

    # the dataset files: one instance, shared by the catalogue and the download route
    files = DatasetFiles(store)
    app.state.dataset_files = files

    @app.exception_handler(RequestValidationError)
    def bad_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        """FastAPI answers a missing or malformed parameter with its own 422 body; the contract has one error shape, and the routes' own checks answer 400, so this does too."""
        request.scope["refusal"] = "request-invalid"
        return JSONResponse(
            status_code=400,
            content={"code": "bad-request", "message": "a parameter is missing or malformed"},
        )

    @app.exception_handler(StarletteHTTPException)
    def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        """Starlette answers an unmatched route, or a framework HTTP error, with `{"detail": ...}`; the contract has one error shape, so a 404 is the
        one fixed 404 and any other status is `{code, message}` named after the status, never the exception's detail."""
        if exc.status_code == 404:
            return Response(disclose.FIXED_404, status_code=404, media_type="application/json")
        phrase = HTTPStatus(exc.status_code).phrase.lower()
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": phrase.replace(" ", "-"), "message": phrase},
            headers=exc.headers,
        )

    @app.exception_handler(FiscalYearUnknown)
    def year_unknown(request: Request, exc: FiscalYearUnknown) -> Response:
        """A named fiscal year that no sealed build answers, from any run-scoped route: one 404 problem."""
        return problem(request, 404, "Not Found", YEAR_UNKNOWN, "fiscal-year-unknown")

    # Imported here, not at the top: the route modules import this module's names, and this module is complete by the time an app is made.
    from dt.api.routes import (
        areas,
        catalogue,
        checks,
        exports,
        frames,
        headroom,
        lens,
        meta,
        scenarios,
        service_areas,
        session,
        stations,
    )

    # Each feature adds its routes to the application's own router, in this order, which is the matching order (Starlette tries the routes in
    # turn): a greedy {key:path} route must come after the more specific paths it would also match. Not include_router: FastAPI keeps an
    # included router as one wrapper entry in app.routes, which check_routes and finish_app would not see into (dt/api/routes/__init__.py).
    # /healthz, /v1/copy, /v1/key-numbers, /v1/version, /v1/files, /v1/register-sources
    meta.add_routes(app.router, store)
    # /v1/stations/{key}/headroom/series, the statistics and the series
    stations.add_routes(app.router, store)
    frames.add_hour_routes(app.router, store)  # /v1/frames
    headroom.add_station_routes(app.router, store)  # /v1/stations/{key}/headroom
    # /v1/datasets, /v1/stations, /v1/bundle, /v1/findings/opening
    catalogue.add_routes(app.router, store, files)
    headroom.add_routes(app.router, store)  # /v1/headroom/map, /v1/headroom/export
    # /v1/export/dataset, /v1/export/series, /v1/export/stations/count, /v1/export/stations
    exports.add_routes(app.router, store, files)
    service_areas.add_routes(app.router, store)  # /v1/service-areas, /v1/service-areas/{buildHash}
    frames.add_file_routes(app.router, store)  # /v1/frames/columns, /v1/frames/file
    lens.add_routes(app.router, store)  # /v1/lens/{lens}, its geometry and its frame
    areas.add_routes(app.router, store)  # /v1/areas/frame, /v1/aggregate
    checks.add_routes(app.router, store)  # /v1/checks
    # /v1/scenarios/base-case, /v1/scenarios/runs, /v1/scenarios/runs/{run_id}
    scenarios.add_routes(app.router, scenario_runs, dag_runs, store)
    session.add_routes(app.router, logout)  # /v1/session/backchannel-logout

    return finish_app(app, resolve, log)


def finish_app(app: FastAPI, resolve: Resolver, log: AccessLog | None) -> FastAPI:
    """Routes are all registered: check them, then put the disclosure middleware in front. Byte routes (declared with x-media bytes) are the only
    ones that may answer a member with a non-JSON body. Each route the contract names is wrapped once in its ParameterValidator."""
    check_routes(app)
    spec = contract()
    for r in app.routes:
        methods = getattr(r, "methods", None) or ()
        params = contract_parameters(spec, getattr(r, "path", ""), next(iter(methods), ""))
        if (
            isinstance(r, APIRoute)
            and len(methods) == 1
            and params is not None
            and r.path not in OPEN_PATHS
        ):
            r.app = ParameterValidator(r.app, spec, params)
    byte_routes = [
        r.path_regex  # type: ignore[attr-defined]  # a route that declares openapi_extra is an APIRoute
        for r in app.routes
        if (getattr(r, "openapi_extra", None) or {}).get(MEDIA_KEY) == "bytes"
    ]
    immutable_routes = [
        r.path_regex  # type: ignore[attr-defined]  # a route that declares openapi_extra is an APIRoute
        for r in app.routes
        if (getattr(r, "openapi_extra", None) or {}).get(CACHE_KEY) == "immutable"
    ]
    deprecated = contract_deprecated_paths()
    deprecated_routes = [
        r.path_regex  # type: ignore[attr-defined]  # a route with a path is a Route
        for r in app.routes
        if re.sub(r"\{(\w+):\w+\}", r"{\1}", getattr(r, "path", "")) in deprecated
    ]
    app.add_middleware(
        DisclosureMiddleware,
        resolve=resolve,
        log=log,
        byte_routes=byte_routes,
        immutable_routes=immutable_routes,
        deprecated_routes=deprecated_routes,
    )
    return app
