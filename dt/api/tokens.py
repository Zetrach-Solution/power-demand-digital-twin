"""Verifying the access token (decision 0033; Control Plane's gateway): signature, issuer, audience, expiry. PyJWT does the cryptography.

The key is looked up by the token's key id from the issuer's JWKS (`jwks_keys`), or injected in tests. Only RS256 is accepted, so a token whose header
says `none`, or says HS256 and is signed with the public key (the algorithm-confusion attack), is refused before any claim is read. Every failure
resolves nobody: the middleware answers 401 and the reason is not given to the caller.

The claim `audience` is read afterwards by `dt.api.audience.audience_from_claims`, which accepts exactly one of internal, authenticated, partner.

The caller's organisation (decision 0081, the scenario runs' tenancy) is read from the verified claim `organization` of Keycloak 26 Organizations
(`organisation_from_claims`). The claim's shape depends on the settings of the client scope's Organization Membership mapper (Keycloak Server
Administration Guide, "Managing organizations", "Mapping organization claims"): by default a list of the organisations' aliases, `["acme"]`; with
"Add organization attributes" or "Add organization id" on, a map keyed by alias, `{"acme": {"id": "..."}}`. Both are read; exactly one organisation
is an organisation, and none or several is none. The organisation comes from the verified token only, never from a header, a parameter or the path.
"""

import logging
import ssl
from collections.abc import Callable
from typing import Any

import jwt
from starlette.types import Scope

from dt.api import audience as claim_audience

ALGORITHMS = ["RS256"]
REQUIRED = ["exp", "iss", "aud"]
ACCESS_TYPE = "Bearer"  # Keycloak's `typ` claim of an access token (an ID token says ID)
LEEWAY_SECONDS = 30
ORGANISATION_CLAIM = "organization"  # Keycloak's spelling of the claim; the project writes "organisation" everywhere else
ORGANISATION_ALIAS_MAX = 255  # the length of Keycloak's alias column
log = logging.getLogger(__name__)


def organisation_from_claims(claims: dict[str, Any] | None) -> str | None:
    """The one organisation alias of the verified claims, or None: no claim, a claim of another shape, none or several organisations, or an alias
    that is empty, too long, padded or holds a control character."""
    value = claims.get(ORGANISATION_CLAIM) if claims else None
    if isinstance(value, list):  # the mapper's default: the aliases
        aliases = list(value)
    elif isinstance(value, dict):  # with the organisation's attributes or id: a map keyed by alias
        aliases = list(value.keys())
    else:
        return None
    if len(aliases) != 1:
        return None
    alias = aliases[0]
    if (
        not isinstance(alias, str)
        or not 0 < len(alias) <= ORGANISATION_ALIAS_MAX
        or alias.strip() != alias
        or not alias.isprintable()
    ):
        return None
    return alias


class Verifier:
    """`key_for(token)` returns the public key for the token (by its `kid`); it may raise, which refuses the token."""

    def __init__(
        self,
        issuer: str,
        key_for: Callable[[str], Any],
        audience: str = claim_audience.API_AUDIENCE,
        leeway: float = LEEWAY_SECONDS,
    ) -> None:
        self.issuer, self.key_for, self.audience, self.leeway = issuer, key_for, audience, leeway

    def claims(self, token: str) -> dict[str, Any] | None:
        """The verified claims, or None for anything wrong with the token (signature, algorithm, issuer, audience, expiry, a missing required claim)."""
        try:
            key = self.key_for(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": REQUIRED},
            )
            if (
                claims.get("typ") != ACCESS_TYPE
            ):  # an ID or refresh token carrying aud pgdt-api is not an access token
                log.info("token refused: not an access token")
                return None
            return claims
        except jwt.InvalidTokenError as e:  # a token that is wrong: expired, another issuer, a bad signature. The caller is told nothing; the log says which
            log.info("token refused: %s", type(e).__name__)
            return None
        except Exception as e:  # anything the key lookup raises, or a verifier that cannot work (no cryptography, an unreachable JWKS): never silent
            log.warning(
                "token refused, the verifier could not decide: %s", repr(e)[:200]
            )  # repr and cut: a key id comes from the caller's token and may hold a line break
            return None


def jwks_keys(
    jwks_url: str, timeout: float = 5, ca_file: str | None = None
) -> Callable[[str], Any]:
    """A `key_for` that reads the issuer's JWKS (cached by PyJWT, refetched when a new key id appears). Network is touched only when a token is verified.
    `ca_file` is a CA the fetch trusts instead of the system's (the dry-run gateway signs with its own CA)."""
    ctx = ssl.create_default_context(cafile=ca_file) if ca_file else None
    extra: dict[str, Any] = {"ssl_context": ctx} if ctx else {}
    client = jwt.PyJWKClient(jwks_url, timeout=timeout, **extra)

    def key_for(token: str) -> Any:
        return client.get_signing_key_from_jwt(token).key

    return key_for


def bearer_token(scope: Scope) -> str | None:
    """The token in `Authorization: Bearer <token>`, or None. Exactly one such header; any other form is no token."""
    values = [v for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
    if len(values) != 1:
        return None
    parts = values[0].decode("latin-1").split(" ")
    return parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1] else None


def resolver(verifier: Verifier) -> Callable[[Scope], str | None]:
    """The production `resolve(scope)` for the middleware: bearer token, verified, then the one-value audience claim."""

    def resolve(scope: Scope) -> str | None:
        token = bearer_token(scope)
        claims = verifier.claims(token) if token else None
        name = claim_audience.audience_from_claims(claims)
        sub = claims.get("sub") if name and claims else None
        scope["subject"] = (
            sub if isinstance(sub, str) and sub else None
        )  # the access log's pseudonymous caller: set only for a verified token with a valid audience
        scope["organisation"] = (
            organisation_from_claims(claims) if name and claims else None
        )  # the scenario routes' tenancy: set only for a verified token with a valid audience; no other route reads it
        return name

    return resolve
