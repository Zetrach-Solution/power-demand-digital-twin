"""Token verification: what is refused, and what resolves (Lead's list for the dt/api PR, 2026-10-22).

The keys are generated here and the tokens signed here; no network. A valid token for the API with a one-value audience claim resolves; a wrong aud, a
wrong issuer, an expired token, alg none, an HS256 token signed with the public key, a missing or many-valued audience claim, a bad signature and an
unknown key id are all refused (nobody resolves).
"""
import base64
import hashlib
import hmac
import json
import pathlib
import sys
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.api import sessions, tokens  # noqa: E402

ISSUER = "https://localhost:18443/auth/realms/pgdt"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC = KEY.public_key()
PUBLIC_PEM = PUBLIC.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def make(claims=None, key=KEY, kid="k1", **override):
    now = int(time.time())
    body = {"iss": ISSUER, "aud": ["account", "pgdt-api"], "sub": "u1", "exp": now + 300, "iat": now, "audience": "partner", "typ": "Bearer",
            "auth_time": now}
    body.update(claims or {})
    for k in override.get("drop", []):
        body.pop(k, None)
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": kid})


def key_for(token):
    kid = jwt.get_unverified_header(token).get("kid")
    if kid != "k1":
        raise LookupError(kid)
    return PUBLIC


VERIFIER = tokens.Verifier(ISSUER, key_for)
resolve = tokens.resolver(VERIFIER)


def scope(token=None, header=None):
    headers = []
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    if header is not None:
        headers.append((b"authorization", header))
    return {"type": "http", "headers": headers}


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


@pytest.mark.parametrize("value", ["internal", "authenticated", "partner"])
def test_a_valid_token_for_this_api_resolves_to_its_one_value_audience(value):
    assert resolve(scope(make({"audience": value}))) == value


def test_a_wrong_audience_is_refused():
    assert resolve(scope(make({"aud": ["account"]}))) is None
    assert resolve(scope(make({"aud": "pgdt-web"}))) is None


def test_a_wrong_issuer_is_refused():
    assert resolve(scope(make({"iss": "https://evil.example/auth/realms/pgdt"}))) is None


def test_an_expired_token_is_refused_and_a_token_without_an_expiry_is_refused():
    assert resolve(scope(make({"exp": int(time.time()) - 3600}))) is None
    assert resolve(scope(make(drop=["exp"]))) is None


def test_algorithm_none_is_refused():
    now = int(time.time())
    unsigned = jwt.encode({"iss": ISSUER, "aud": "pgdt-api", "exp": now + 300, "audience": "internal"}, None, algorithm="none", headers={"kid": "k1"})
    assert resolve(scope(unsigned)) is None
    handmade = b".".join([b64(json.dumps({"alg": "none", "kid": "k1"}).encode()),
                          b64(json.dumps({"iss": ISSUER, "aud": "pgdt-api", "exp": now + 300, "audience": "internal"}).encode()), b""]).decode()
    assert resolve(scope(handmade)) is None


def test_an_hs256_token_signed_with_the_public_key_is_refused():
    now = int(time.time())
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
    payload = b64(json.dumps({"iss": ISSUER, "aud": "pgdt-api", "exp": now + 300, "audience": "internal"}).encode())
    signature = b64(hmac.new(PUBLIC_PEM, header + b"." + payload, hashlib.sha256).digest())
    forged = (header + b"." + payload + b"." + signature).decode()
    assert resolve(scope(forged)) is None


def test_a_missing_or_many_valued_audience_claim_is_refused():
    assert resolve(scope(make(drop=["audience"]))) is None
    assert resolve(scope(make({"audience": ["internal", "partner"]}))) is None
    assert resolve(scope(make({"audience": "internal partner"}))) is None
    assert resolve(scope(make({"audience": "public"}))) is None
    assert resolve(scope(make({"audience": ""}))) is None


def test_a_token_signed_by_another_key_or_with_an_unknown_key_id_or_tampered_is_refused():
    assert resolve(scope(make(key=OTHER))) is None
    assert resolve(scope(make(kid="unknown"))) is None
    good = make({"audience": "partner"})
    head, payload, sig = good.split(".")
    swapped = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    swapped["audience"] = "internal"
    tampered = ".".join([head, b64(json.dumps(swapped).encode()).decode(), sig])
    assert resolve(scope(tampered)) is None


def test_only_one_well_formed_bearer_header_counts():
    token = make()
    assert resolve(scope()) is None
    assert resolve(scope(header=b"Basic abc")) is None
    assert resolve(scope(header=b"Bearer")) is None
    assert resolve(scope(header=b"Bearer a b")) is None
    assert resolve({"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode()), (b"authorization", f"Bearer {token}".encode())]}) is None
    assert resolve(scope(token)) == "partner"


def test_the_algorithms_accepted_are_rs256_only():
    assert tokens.ALGORITHMS == ["RS256"] and set(tokens.REQUIRED) == {"exp", "iss", "aud", "auth_time"}


def test_a_key_lookup_that_raises_refuses_the_token_instead_of_failing_the_request():
    def broken(token):
        raise OSError("jwks unreachable")
    assert tokens.Verifier(ISSUER, broken).claims(make()) is None


def test_only_an_access_token_resolves_an_id_or_refresh_token_or_one_without_typ_is_refused():
    """The Reviewer's Zetrach-Solution/power-grid-dt-history#812 should-fix: an ID token that carries aud pgdt-api and the audience claim must not resolve."""
    for typ in ("ID", "Refresh", "Offline", "bearer", ""):
        assert resolve(scope(make({"typ": typ}))) is None, typ
    assert resolve(scope(make(drop=["typ"]))) is None
    assert resolve(scope(make({"typ": "Bearer"}))) == "partner"


def test_a_token_the_verifier_cannot_decide_on_is_logged_with_its_cause_and_never_silent(monkeypatch, caplog):
    """Control Plane's walk of the API image: PyJWT without cryptography raised MissingCryptographyError, claims() swallowed it, and every valid token answered 401 with nothing in the log."""
    def cannot(*args, **kw):
        raise jwt.exceptions.MissingCryptographyError("RS256 requires 'cryptography' to be installed")
    monkeypatch.setattr(tokens.jwt, "decode", cannot)
    with caplog.at_level("INFO", logger="dt.api.tokens"):
        assert VERIFIER.claims(make()) is None
    assert any(r.levelname == "WARNING" and "MissingCryptographyError" in r.getMessage() for r in caplog.records)


def test_a_wrong_token_is_logged_by_kind_and_the_token_never_appears_in_the_log(caplog):
    token = make()
    with caplog.at_level("INFO", logger="dt.api.tokens"):
        assert VERIFIER.claims(make({"exp": int(time.time()) - 3600})) is None
        assert VERIFIER.claims(make({"typ": "ID"})) is None
    messages = " | ".join(r.getMessage() for r in caplog.records)
    assert "ExpiredSignatureError" in messages and "not-access" in messages
    assert all(r.levelname == "INFO" for r in caplog.records), "an ordinary refusal is not a warning"
    assert token not in messages and token.split(".")[1] not in messages


def forged_hs256():
    now = int(time.time())
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
    payload = b64(json.dumps({"iss": ISSUER, "aud": "pgdt-api", "exp": now + 300, "audience": "internal"}).encode())
    return (header + b"." + payload + b"." + b64(hmac.new(PUBLIC_PEM, header + b"." + payload, hashlib.sha256).digest())).decode()


@pytest.mark.parametrize("token, word", [
    (lambda: None, "missing"),
    (lambda: make({"exp": int(time.time()) - 3600}), "expired"),
    (lambda: make({"nbf": int(time.time()) + 3600}), "not-yet-valid"),
    (lambda: make(key=OTHER), "signature"),
    (forged_hs256, "algorithm"),
    (lambda: make({"iss": "https://evil.example/auth/realms/pgdt"}), "issuer"),
    (lambda: make({"aud": ["account"]}), "audience"),
    (lambda: make(drop=["exp"]), "claims"),
    (lambda: make({"auth_time": int(time.time()) - 86_400 - 31}), "session-max-age"),
    (lambda: make({"auth_time": int(time.time()) - 86_399}), None),
    (lambda: make(drop=["auth_time"]), "claims"),
    (lambda: make({"auth_time": str(int(time.time()))}), "claims"),
    (lambda: make({"auth_time": True}), "claims"),
    (lambda: make({"auth_time": int(time.time()) + 3600}), "claims"),
    (lambda: "not.a.token", "malformed"),
    (lambda: make({"typ": "ID"}), "not-access"),
    (lambda: make({"audience": "public"}), "audience-claim"),
    (lambda: make(kid="unknown"), "verifier-unavailable"),
    (lambda: make(), None),
])
def test_the_resolver_names_why_a_token_is_refused_for_the_access_log(token, word):
    """ASVS 5.0 V16.3.1: every failed authentication is named in the scope, and the middleware's 401 row says `unauthorised:<word>`."""
    from dt.api import app as api
    s = scope(token())
    resolve(s)
    assert s["auth_refusal"] == word and (word is None or f"unauthorised:{word}" in api.REFUSALS)


def test_an_offline_refreshed_token_is_refused_once_its_sign_in_is_older_than_the_session_lifetime():
    """ASVS 5.0 V7.3.2: a token refreshed with offline_access is fresh (iat, exp) but keeps the first sign-in's auth_time."""
    t0 = int(time.time())
    clock = Clock(t0)
    verifier = tokens.Verifier(ISSUER, key_for, clock=clock)
    clock.now = t0 + 3600
    assert verifier.verify(make({"auth_time": t0}))[1] is None
    clock.now = t0 + 86_431
    assert verifier.verify(make({"auth_time": t0})) == (None, "session-max-age")


def test_the_session_lifetime_is_the_realms_and_no_client_overrides_it():
    realm = json.loads((REPO / "conf" / "gateway" / "realm-pgdt.json").read_text(encoding="utf-8"))
    assert tokens.SESSION_MAX_LIFESPAN_SECONDS == realm["ssoSessionMaxLifespan"]
    assert all("client.session.max.lifespan" not in (c.get("attributes") or {}) for c in realm["clients"])


def test_no_log_and_no_access_log_row_holds_the_token_or_a_claim_but_sub(caplog):
    """ASVS 5.0 V16.2.5: a token with a canary claim and an email, sent expired, badly signed and valid, leaves neither the token, any of its three
    segments, the canary nor the email in any log record (every logger at DEBUG, also as logjson renders it) or access-log row; only sub reaches a row."""
    sys.path.insert(0, str(REPO / "tests" / "unit"))
    from test_api_disclosure import Z1, FixtureStore, call

    from dt.api import app as api
    from dt.api import logjson
    canary, email = "canary-7f3a9c41e2", "someone@example.org"
    claims = {"x_canary": canary, "email": email, "sub": "pseudonym-1"}
    sent = [make({**claims, "exp": int(time.time()) - 3600}), make(claims, key=OTHER), make(claims)]
    rows = []
    app = api.create_app(FixtureStore(), resolve=resolve, log=rows.append)
    with caplog.at_level("DEBUG"):
        got = [call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse", headers={"authorization": f"Bearer {t}"})["status"] for t in sent]
    assert got == [401, 401, 200]
    assert [(r["refusal"], r["subject"]) for r in rows] == [("unauthorised:expired", None), ("unauthorised:signature", None), (None, "pseudonym-1")]
    formatter = logjson.JsonFormatter()
    text = " | ".join([r.getMessage() for r in caplog.records] + [formatter.format(r) for r in caplog.records] + [json.dumps(r) for r in rows])
    secrets = [canary, email] + [part for t in sent for part in [t, *t.split(".")]]
    assert caplog.records and not [s for s in secrets if s in text]


def test_a_key_id_with_a_line_break_cannot_split_a_log_line(caplog):
    bad = tokens.Verifier(ISSUER, lambda t: (_ for _ in ()).throw(LookupError("k1" + chr(10) + "forged line")))
    with caplog.at_level("INFO", logger="dt.api.tokens"):
        assert bad.claims(make()) is None
    assert caplog.records and all(chr(10) not in r.getMessage() for r in caplog.records)


# ---- ended sessions (OpenID Connect Back-Channel Logout 1.0, #1866): dt/api/sessions.py -------------------------------------------------------------
class Clock:
    def __init__(self, now=None):
        self.now = float(now if now is not None else time.time())

    def __call__(self):
        return self.now


def logout_token(claims=None, key=KEY, drop=(), headers=None, age=0):
    body = {"iss": ISSUER, "aud": sessions.LOGOUT_AUDIENCE, "iat": int(time.time()) - age, "jti": "j1", "sid": "s1", "sub": "u1",
            "events": {sessions.LOGOUT_EVENT: {}}}
    body.update(claims or {})
    for k in drop:
        body.pop(k, None)
    return jwt.encode(body, key, algorithm="RS256", headers=headers if headers is not None else {"kid": "k1", "typ": "logout+jwt"})


def ended_verifier(clock=None):
    ended = sessions.EndedSessions(clock=clock or time.time)
    return ended, tokens.Verifier(ISSUER, key_for, ended=ended), sessions.LogoutTokens(ISSUER, key_for, ended)


def test_after_a_logout_every_token_of_that_session_is_refused_and_another_session_still_passes():
    ended, verifier, logout = ended_verifier()
    first, second, other = make({"sid": "s1"}), make({"sid": "s1", "jti": "a2"}), make({"sid": "s2"})
    assert verifier.verify(first)[1] is None
    assert logout.accept(logout_token()) is None
    assert verifier.verify(first) == (None, "session-ended") and verifier.verify(second) == (None, "session-ended")
    assert verifier.verify(other)[1] is None and verifier.verify(make({"sid": "s2", "sub": "u2"}))[1] is None
    s = scope(first)
    tokens.resolver(verifier)(s)
    assert s["auth_refusal"] == "session-ended" and "unauthorised:session-ended" in api_refusals()


def api_refusals():
    from dt.api import app as api
    return api.REFUSALS


def test_a_logout_token_naming_only_the_subject_ends_the_tokens_issued_before_it_and_not_after():
    clock = Clock()
    ended, verifier, logout = ended_verifier(clock)
    assert logout.accept(logout_token(drop=["sid"])) is None
    assert verifier.verify(make({"sid": "s9", "iat": int(clock.now) - 10}))[1] == "session-ended"
    assert verifier.verify(make({"sid": "s9", "sub": "u2"}))[1] is None
    ended._entries[("sub", "u1")] = (clock.now - 20, ended._entries[("sub", "u1")][1])     # the logout lies 20 s back: a later sign-in passes
    assert verifier.verify(make({"sid": "s10", "iat": int(clock.now)}))[1] is None


@pytest.mark.parametrize("token, why", [
    (lambda: logout_token(key=OTHER), "invalid"),
    (lambda: logout_token({"iss": "https://evil.example/auth/realms/pgdt"}), "invalid"),
    (lambda: logout_token({"aud": "pgdt-api"}), "invalid"),
    (lambda: logout_token(drop=["iat"]), "invalid"),
    (lambda: logout_token(drop=["jti"]), "invalid"),
    (lambda: logout_token({"iat": int(time.time()) + 3600}), "invalid"),
    (lambda: logout_token(drop=["events"]), "invalid"),
    (lambda: logout_token({"events": {"http://schemas.openid.net/event/other": {}}}), "events"),
    (lambda: logout_token({"events": {sessions.LOGOUT_EVENT: "yes"}}), "events"),
    (lambda: logout_token({"nonce": "n"}), "nonce"),
    (lambda: logout_token(drop=["sid", "sub"]), "subject"),
    (lambda: make({"sid": "s1"}), "invalid"),            # an access token is not a logout token: aud is the API, and it has no events
    (lambda: "not.a.token", "invalid"),
    (lambda: logout_token(headers={"kid": "k1"}), "typ"),                                      # ASVS 5.0 V10.5.5: an untyped token
    (lambda: logout_token(headers={"kid": "k1", "typ": "JWT"}), "typ"),
    (lambda: logout_token({"aud": "pgdt-web"}, drop=["events"], headers={"kid": "k1", "typ": "JWT"}), "invalid"),   # Keycloak's ID-token shape
    (lambda: logout_token(age=121 + int(tokens.LEEWAY_SECONDS)), "stale"),
])
def test_a_logout_token_is_validated_as_section_2_6_requires_and_a_refused_one_records_nothing(token, why):
    ended, verifier, logout = ended_verifier()
    assert logout.accept(token()) == why and len(ended) == 0
    assert verifier.verify(make({"sid": "s1"}))[1] is None


@pytest.mark.parametrize("token", [
    lambda: logout_token(headers={"kid": "k1", "typ": "application/logout+jwt"}),
    lambda: logout_token(headers={"kid": "k1", "typ": "LOGOUT+JWT"}),
    lambda: logout_token(age=119),
])
def test_a_logout_token_typed_either_way_in_any_case_and_younger_than_two_minutes_is_accepted(token):
    ended, _, logout = ended_verifier()
    assert logout.accept(token()) is None and len(ended) == 1


def test_a_replayed_logout_token_is_refused_stale_and_records_nothing_new():
    clock = Clock(int(time.time()))
    ended, _, logout = ended_verifier(clock)
    token = logout_token(drop=["sid"], claims={"iat": int(clock.now)})
    assert logout.accept(token) is None
    before = dict(ended._entries)
    clock.now += 200
    assert logout.accept(token) == "stale" and ended._entries == before


def test_the_age_bound_is_two_minutes_plus_the_leeway_to_the_second():
    clock = Clock(int(time.time()))
    _, _, logout = ended_verifier(clock)
    token = logout_token(claims={"iat": int(clock.now)})
    clock.now += 120 + tokens.LEEWAY_SECONDS
    assert logout.accept(token) is None and sessions.LOGOUT_TOKEN_MAX_AGE_SECONDS == 120
    clock.now += 1
    assert logout.accept(token) == "stale"


def test_an_entry_is_purged_after_the_access_token_lifespan_and_the_leeway():
    clock = Clock()
    ended = sessions.EndedSessions(clock=clock)
    ended.end("s1")
    keep = sessions.ACCESS_TOKEN_LIFESPAN_SECONDS + tokens.LEEWAY_SECONDS
    clock.now += keep
    assert ended.holds({"sid": "s1"})
    clock.now += 1
    assert not ended.holds({"sid": "s1"})
    ended.end("s2")
    assert set(ended._entries) == {("sid", "s2")}


def test_the_bound_drops_the_entry_nearest_its_expiry_and_warns_without_naming_a_session(caplog):
    clock = Clock()
    ended = sessions.EndedSessions(clock=clock, limit=3)
    for sid in ("s1", "s2", "s3"):
        ended.end(sid)
        clock.now += 1
    with caplog.at_level("WARNING", logger="dt.api.sessions"):
        ended.end("s4")
    assert len(ended) == 3 and not ended.holds({"sid": "s1"}) and all(ended.holds({"sid": s}) for s in ("s2", "s3", "s4"))
    assert caplog.records and not any(s in r.getMessage() for r in caplog.records for s in ("s1", "s4"))
    assert sessions.ENDED_SESSIONS_MAX == 10_000


def test_the_lifespan_the_list_keeps_entries_for_is_the_realms_access_token_lifespan():
    realm = json.loads((REPO / "conf" / "gateway" / "realm-pgdt.json").read_text(encoding="utf-8"))
    assert sessions.ACCESS_TOKEN_LIFESPAN_SECONDS == realm["accessTokenLifespan"]
    assert all("access.token.lifespan" not in (c.get("attributes") or {}) for c in realm["clients"])   # no client overrides it
    assert sessions.LOGOUT_AUDIENCE in {c["clientId"] for c in realm["clients"]}


def test_a_logout_logs_neither_the_token_nor_the_session_nor_the_subject(caplog):
    _, _, logout = ended_verifier()
    token = logout_token({"sid": "sid-canary-41", "sub": "sub-canary-42", "jti": "jti-canary-43"})
    with caplog.at_level("DEBUG"):
        assert logout.accept(token) is None and logout.accept(logout_token(key=OTHER)) == "invalid"
    text = " | ".join(r.getMessage() for r in caplog.records)
    assert caplog.records and not [s for s in ("sid-canary-41", "sub-canary-42", "jti-canary-43", token, *token.split(".")) if s in text]
