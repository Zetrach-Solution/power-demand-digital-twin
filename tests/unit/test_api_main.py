"""dt/api/main.py: the servable application. The environment builds it; a signed-in member reaches /v1/version and nobody else does.

The keys are generated here, the tokens signed here, and the database is a fake connection; no network, no real database.
"""
import json
import pathlib
import sys
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from test_api_disclosure import call  # noqa: E402

from dt.api import main  # noqa: E402

ISSUER = "https://localhost:18443/auth/realms/pgdt"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ENV = {"PGDT_PUB_DSN_RO": "postgresql://fake/ro", "PGDT_PUB_DSN_LOG": "postgresql://fake/log", "PGDT_ISSUER": ISSUER}


class FakeConn:
    def __init__(self, role="pub_api_ro", fail_inserts=0):
        self.role, self.statements, self.inserts, self.closed, self.fail_inserts = role, [], [], False, fail_inserts
        self.columns = ["entry_id", "at", "audience", "tenant_id", "method", "path", "status", "run_id", "refusal", "subject", "response_bytes"]

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if sql.startswith("INSERT"):
            if self.fail_inserts:
                self.fail_inserts -= 1
                raise OSError("connection lost")
            self.inserts.append(params)
        rows = [{"who": self.role}] if "current_user" in sql else ([{"column_name": c} for c in self.columns] if "information_schema" in sql else [])
        return type("R", (), {"fetchall": lambda s: rows})()

    def close(self):
        self.closed = True


def token(**claims):
    now = int(time.time())
    body = {"iss": ISSUER, "aud": ["account", "pgdt-api"], "sub": "u1", "exp": now + 300, "iat": now, "audience": "authenticated", "typ": "Bearer",
            "auth_time": now}
    body.update(claims)
    return jwt.encode(body, KEY, algorithm="RS256", headers={"kid": "k1"})


def client(env=ENV, conn=None):
    conn = conn or FakeConn()
    conn.log = FakeConn("pub_log_w")                                      # the access log's own connection, a different role
    app = main.build_app(env, connect=lambda dsn: conn.log if dsn.endswith("/log") else conn, key_for=lambda t: KEY.public_key())
    return app, conn


def get(app, path, tok=None):
    return call(app, path, headers={"Authorization": "Bearer " + tok} if tok else None)


def test_a_signed_in_member_reaches_version_and_it_reads_the_member_database():
    app, conn = client()
    r = get(app, "/v1/version", token())
    assert r["status"] == 200 and json.loads(r["body"])["contractVersion"] == main.contract_version()
    assert any("current_user" in s for s in conn.statements)             # the connection was checked against the view's role


def test_no_token_a_wrong_issuer_and_an_expired_token_are_refused_with_401():
    app, _ = client()
    assert get(app, "/v1/version")["status"] == 401
    assert get(app, "/v1/version", token(iss="https://evil.example/auth/realms/pgdt"))["status"] == 401
    assert get(app, "/v1/version", token(exp=int(time.time()) - 600))["status"] == 401


def test_the_health_check_is_open():
    app, _ = client()
    assert get(app, "/healthz")["status"] == 200


def test_a_missing_issuer_or_member_dsn_stops_the_start_naming_the_setting(capsys):
    for drop, word in (("PGDT_ISSUER", "PGDT_ISSUER"), ("PGDT_PUB_DSN_RO", "PGDT_PUB_DSN_RO"), ("PGDT_PUB_DSN_LOG", "PGDT_PUB_DSN_LOG")):
        env = {k: v for k, v in ENV.items() if k != drop}
        with pytest.raises(SystemExit) as e:
            main.build_app(env)
        assert word in str(e.value)


def test_the_jwks_url_defaults_to_the_realm_certs_and_can_be_overridden():
    assert main.settings(ENV) == (ISSUER, ISSUER + "/protocol/openid-connect/certs", None)
    assert main.settings({**ENV, "PGDT_ISSUER": ISSUER + "/", "PGDT_JWKS_URL": "http://keycloak:8080/x", "PGDT_JWKS_CA": "ca.pem"}) == (ISSUER, "http://keycloak:8080/x", "ca.pem")


def test_the_server_binds_to_loopback_and_no_setting_moves_it():
    assert main.HOST == "127.0.0.1"
    source = pathlib.Path(main.__file__).read_text(encoding="utf-8")
    assert "0.0.0.0" not in source and 'env.get("PGDT_API_HOST' not in source and "HOST" in source.split("def main")[1]


def test_building_the_app_touches_no_network(monkeypatch):
    import socket

    def refuse(*a, **k):
        raise AssertionError("network used at build")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    main.build_app(ENV, connect=lambda dsn: FakeConn())                  # the default key lookup is lazy: nothing is fetched until a token is verified


def test_the_port_is_read_and_a_bad_one_stops(monkeypatch):
    assert main.port({}) == 8000 and main.port({"PGDT_API_PORT": "18000"}) == 18000
    with pytest.raises(SystemExit):
        main.port({"PGDT_API_PORT": "x"})


def test_a_missing_variable_is_named_and_a_value_is_never_printed():
    env = {"PGDT_PUB_DSN_RO": "postgresql://user:SECRET-PW@fake/ro"}
    with pytest.raises(SystemExit) as e:
        main.build_app(env)
    assert "PGDT_ISSUER" in str(e.value) and "SECRET-PW" not in str(e.value)


def test_openapi_lists_version_and_the_app_serves_v1_not_api_v1():
    app, _ = client()
    doc = json.loads(get(app, "/v1/openapi.json", token())["body"])
    assert "/v1/version" in doc["paths"] and not any(path.startswith("/api/") for path in doc["paths"])
    assert get(app, "/api/v1/version", token())["status"] in (404, 401)


def test_dt_api_main_app_is_built_on_first_use_not_at_import(monkeypatch):
    monkeypatch.setattr(main, "_built", [])
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit):
        main.app  # noqa: B018  (the attribute uvicorn asks for builds from the environment, and stops naming what is missing)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    first = main.app
    assert main.app is first and first is not None                      # built once and kept


def test_the_ca_file_reaches_the_key_fetch(monkeypatch):
    from dt.api import tokens
    seen = {}
    monkeypatch.setattr(tokens.jwt, "PyJWKClient", lambda url, **kw: seen.update(url=url, **kw) or object())
    monkeypatch.setattr(tokens.ssl, "create_default_context", lambda cafile=None: ("ctx", cafile))
    tokens.jwks_keys("https://x/certs", ca_file="ca.pem")
    assert seen["ssl_context"] == ("ctx", "ca.pem") and seen["url"] == "https://x/certs"
    seen.clear()
    tokens.jwks_keys("https://x/certs")
    assert "ssl_context" not in seen


def test_every_request_writes_one_access_log_row_as_the_log_role_and_a_refused_one_is_logged_as_public():
    app, conn = client()
    assert get(app, "/v1/version", token())["status"] == 200
    assert get(app, "/v1/version")["status"] == 401
    first, second = conn.log.inserts
    assert first[:5] == ("authenticated", "GET", "/v1/version", 200, None) and first[5] == "u1" and first[6] > 0          # the verified token's sub, and the body size
    audience, method, path, status, refusal, subject, sent, entry_id = second
    assert (audience, method, path, status, subject) == ("public", "GET", "/v1/version", 401, None) and sent > 0     # no token, no caller
    assert refusal == "unauthorised:missing"                                                                     # the refusal names why: no bearer token
    assert entry_id and entry_id != first[7]                                                                     # each row's key is its own request id
    assert not any(s.startswith("INSERT") for s in conn.statements)                                              # the member connection never writes


def test_the_log_connection_must_be_the_log_role_and_a_wrong_one_writes_nothing():
    app, conn = client()
    conn.log.role = "pub_api_internal"                                    # a swapped DSN: a role that can read data
    r = get(app, "/v1/version", token())
    assert r["status"] == 503 and conn.log.inserts == [] and conn.log.closed


def test_a_log_write_that_fails_refuses_the_answered_request_and_one_dropped_connection_is_retried_once():
    app, conn = client()
    conn.log.fail_inserts = 1                                             # the kept connection has dropped: one retry on a fresh connection succeeds
    assert get(app, "/v1/version", token())["status"] == 200 and len(conn.log.inserts) == 1
    conn.log.fail_inserts = 2                                             # the retry fails as well: fail closed
    assert get(app, "/v1/version", token())["status"] == 503 and len(conn.log.inserts) == 1


def test_a_very_long_path_is_cut_before_it_is_written():
    app, conn = client()
    get(app, "/v1/stations/" + "a" * 5000, token())
    assert all(len(row[2]) <= 2048 for row in conn.log.inserts) and conn.log.inserts


def test_the_log_refuses_to_start_when_the_columns_of_migrate_pub_007_are_missing():
    app, conn = client()
    conn.log.columns = ["entry_id", "at", "audience", "method", "path", "status"]          # a database that has not had migrate_pub_007
    r = get(app, "/v1/version", token())
    assert r["status"] == 503 and conn.log.inserts == [] and conn.log.closed               # fail closed, before any row is attempted


def test_the_subject_is_the_sub_claim_only_and_never_an_email_or_a_name():
    app, conn = client()
    get(app, "/v1/version", token(sub="3f2a-uuid", email="someone@example.com", name="Some One"))
    assert conn.log.inserts[0][5] == "3f2a-uuid" and "someone@example.com" not in repr(conn.log.inserts)


def test_the_back_channel_logout_and_the_verifier_share_one_list_of_ended_sessions():
    from urllib.parse import urlencode

    from dt.api import app as api
    from dt.api import sessions
    app, _ = client()
    member = token(sid="s1")
    assert get(app, "/v1/version", member)["status"] == 200
    logout = jwt.encode({"iss": ISSUER, "aud": sessions.LOGOUT_AUDIENCE, "iat": int(time.time()), "jti": "j1", "sid": "s1",
                         "events": {sessions.LOGOUT_EVENT: {}}}, KEY, algorithm="RS256", headers={"kid": "k1", "typ": "logout+jwt"})
    got = call(app, api.BACKCHANNEL_LOGOUT_PATH, method="POST", headers={"content-type": "application/x-www-form-urlencoded"},
               body=urlencode({"logout_token": logout}).encode())
    assert got["status"] == 200
    assert get(app, "/v1/version", member)["status"] == 401 and get(app, "/v1/version", token(sid="s2"))["status"] == 200
