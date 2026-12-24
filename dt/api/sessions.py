"""Sessions the identity provider has ended, learnt by OpenID Connect Back-Channel Logout 1.0 (ASVS 5.0 V7.4.1; the Lead's ruling on #1866).

Signing out of the web page is RP-initiated logout: the page redirects to Keycloak's end-session endpoint, which ends the session and its refresh token.
Keycloak then posts a logout token to the back-channel logout URL of each client of that session, which is this API's
POST /v1/session/backchannel-logout (dt/api/routes/session.py). `LogoutTokens.accept` validates the token as the specification's section 2.6 requires:
signed by the realm's key (RS256 only), `iss` the issuer, `aud` the web client, `iat` present and not in the future, `jti` present, the header's `typ`
`logout+jwt` (RFC 8725 section 3.11), `iat` at most LOGOUT_TOKEN_MAX_AGE_SECONDS plus the leeway old, `events` holding the back-channel logout event, a
`sid` or a `sub`, and no `nonce` (ASVS 5.0 V10.5.5). It then records the session in `EndedSessions`, and the access token verifier
(dt/api/tokens.py) refuses every token that session holds, with the access log's word `unauthorised:session-ended`.

An entry is kept for ACCESS_TOKEN_LIFESPAN_SECONDS plus tokens.LEEWAY_SECONDS from its logout, by the wall clock PyJWT uses: no access token the
session was given before it ended outlives that, and an ended session is given none after. Expired entries are purged on every write, and the list holds at
most ENDED_SESSIONS_MAX entries: when it is full, the entry nearest its expiry is dropped and a warning is logged.

Residual risk, accepted: the list lives in the one API process of an environment (conf/deploy/api.Dockerfile runs uvicorn without workers) and nothing is
persisted, so an API restart forgets it and reopens, for tokens of sessions already ended, at most the access token lifespan plus the leeway. A second API
process would need a shared store, which is the Lead's call. Retire condition: when the tokens move behind a backend-for-frontend (#1393), its session store
replaces this list, which is deleted in the same change. Nothing here logs a token, a `sid`, a `sub` or a `jti`.
"""

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

import jwt

from dt.api import tokens

ENDED_SESSIONS_MAX = 10_000
ACCESS_TOKEN_LIFESPAN_SECONDS = 300  # the realm's accessTokenLifespan (conf/gateway/realm-pgdt.json); tests/unit/test_api_tokens.py holds the two equal
LOGOUT_AUDIENCE = "pgdt-web"  # the client whose session ends: Keycloak addresses the logout token to the client the back-channel URL is set on
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
LOGOUT_REQUIRED = ["iss", "aud", "iat", "jti", "events"]
# OpenID Connect Back-Channel Logout 1.0 section 2.4, compared case-insensitively
LOGOUT_TYPES = {"logout+jwt", "application/logout+jwt"}
LOGOUT_TOKEN_MAX_AGE_SECONDS = 120  # ASVS 5.0 V10.5.5 recommends a short expiration of two minutes: a replayed token ends nothing after that
log = logging.getLogger(__name__)


class EndedSessions:
    """The sessions ended within the last `keep` seconds, keyed by `sid`, or by `sub` for a logout token that names no session. Thread-safe."""

    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        keep: float = ACCESS_TOKEN_LIFESPAN_SECONDS + tokens.LEEWAY_SECONDS,
        limit: int = ENDED_SESSIONS_MAX,
    ) -> None:
        self.clock, self.keep, self.limit = clock, keep, limit
        self._entries: dict[
            tuple[str, str], tuple[float, float]
        ] = {}  # key: (ended at, kept until)
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._entries)

    def end(self, sid: str | None, sub: str | None = None) -> None:
        """Records one ended session: its `sid`, or its subject's `sub` when the logout token names no session."""
        key = ("sid", sid) if sid else ("sub", sub or "")
        with self._lock:
            now = self.clock()
            self._entries = {k: v for k, v in self._entries.items() if v[1] >= now}
            self._entries[key] = (now, now + self.keep)
            if len(self._entries) > self.limit:
                del self._entries[min(self._entries, key=lambda k: self._entries[k][1])]
                log.warning(
                    "ended sessions: the list is full (%d); the entry nearest its expiry was dropped",
                    self.limit,
                )

    def holds(self, claims: dict[str, Any]) -> bool:
        """Whether the verified access token belongs to an ended session: its `sid` is recorded, or its `sub` is recorded and it was issued at or before that logout."""
        with self._lock:
            now = self.clock()
            by_sid = self._entries.get(("sid", str(claims.get("sid") or "")))
            by_sub = self._entries.get(("sub", str(claims.get("sub") or "")))
        if by_sid is not None and claims.get("sid") and by_sid[1] >= now:
            return True
        iat = claims.get("iat")
        return (
            by_sub is not None
            and bool(claims.get("sub"))
            and by_sub[1] >= now
            and (not isinstance(iat, int | float) or iat <= by_sub[0])
        )


class LogoutTokens:
    """Validates a logout token and records its session. `key_for` is the access token verifier's key lookup (the realm's JWKS)."""

    def __init__(
        self,
        issuer: str,
        key_for: Callable[[str], Any],
        ended: EndedSessions,
        audience: str = LOGOUT_AUDIENCE,
        leeway: float = tokens.LEEWAY_SECONDS,
    ) -> None:
        self.issuer, self.key_for, self.ended, self.audience, self.leeway = (
            issuer,
            key_for,
            ended,
            audience,
            leeway,
        )

    def accept(self, token: str) -> str | None:
        """None when the token is valid and its session is recorded, otherwise the reason it was refused (logged by kind only)."""
        try:
            verified = jwt.decode_complete(
                token,
                self.key_for(token),
                algorithms=tokens.ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": LOGOUT_REQUIRED},
            )
        except Exception as e:  # a token that is wrong, or a key lookup that failed: never a claim or the exception's text in the log
            log.info("logout token refused: %s", type(e).__name__)
            return "invalid"
        header, claims = verified["header"], verified["payload"]
        typ, iat = header.get("typ"), claims.get("iat")
        events, sid, sub = claims.get("events"), claims.get("sid"), claims.get("sub")
        # an access or ID token (typ JWT) is never a logout token
        if not (isinstance(typ, str) and typ.lower() in LOGOUT_TYPES):
            reason = "typ"
        elif not (
            isinstance(iat, int | float)
            and self.ended.clock() - iat <= LOGOUT_TOKEN_MAX_AGE_SECONDS + self.leeway
        ):
            reason = "stale"
        elif not (isinstance(events, dict) and isinstance(events.get(LOGOUT_EVENT), dict)):
            reason = "events"
        elif "nonce" in claims:  # an ID token is never a logout token
            reason = "nonce"
        elif not ((isinstance(sid, str) and sid) or (isinstance(sub, str) and sub)):
            reason = "subject"
        else:
            self.ended.end(
                sid if isinstance(sid, str) and sid else None, sub if isinstance(sub, str) else None
            )
            log.info("session ended by back-channel logout")
            return None
        log.info("logout token refused: %s", reason)
        return reason
