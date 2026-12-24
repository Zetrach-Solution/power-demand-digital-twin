"""The API's error path (#1618, ASVS 5.0.0 V16.5.1, V16.5.3, V14.3.2, V16.3.4, V13.4.2): an unexpected error is answered with the contract's one generic
500, `no-store`, and the detail stays in the server log; an unmatched route is the one fixed 404; no answer carries Starlette's `{"detail": ...}`."""

import json
import logging
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from starlette.exceptions import HTTPException as StarletteHTTPException  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import disclose  # noqa: E402
from dt.api.logjson import JsonFormatter  # noqa: E402
from tests.unit.test_api_disclosure import (  # noqa: E402
    FixtureStore,
    assert_security_headers,
    call,
    resolve,
)

SECRET = "postgresql://u:secret@h/db SELECT 1"


def raising_app(seen):
    from fastapi import FastAPI

    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    def boom():
        raise RuntimeError(SECRET)

    for path in ("/v1/boom", "/v1/copy"):  # /v1/copy is a public path: answered with no token
        a.add_api_route(path, boom, methods=["GET"], openapi_extra={api.GRAIN_KEY: "area_hourly"})
    return api.finish_app(a, resolve, seen.append)


def leaks(got):
    text = got["body"] + b"".join(k + v for k, v in got["headers"].items())
    return b"secret" in text or b"SELECT" in text or b"RuntimeError" in text


def test_an_unhandled_exception_is_the_generic_500_with_no_store_one_row_and_one_logged_error(
    caplog,
):
    seen = []
    app = raising_app(seen)
    for audience, path in (("partner", "/v1/boom"), ("internal", "/v1/boom"), (None, "/v1/copy")):
        seen.clear()
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger=api.__name__):
            got = call(app, path, audience=audience)
        assert got["status"] == 500 and got["body"] == api.INTERNAL, path
        assert json.loads(got["body"]) == {"code": "internal", "message": "internal error"}
        assert (
            got["headers"][b"cache-control"] == b"no-store"
            and got["headers"][b"vary"] == b"Authorization"
        )
        assert not leaks(got), path
        assert_security_headers(got, path)
        assert [(e["status"], e["refusal"]) for e in seen] == [(500, "internal")], path
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1 and errors[0].exc_info is not None
        assert (
            isinstance(errors[0].exc_info[1], RuntimeError) and str(errors[0].exc_info[1]) == SECRET
        )
        assert "secret" not in JsonFormatter().format(errors[0])  # the line on stderr (V16.2.5)


def test_head_on_a_raising_route_is_a_500_with_no_body():
    seen = []
    got = call(raising_app(seen), "/v1/boom", audience="partner", method="HEAD")
    assert (
        got["status"] == 500
        and got["body"] == b""
        and [(e["status"], e["refusal"]) for e in seen] == [(500, "internal")]
    )


def test_an_unmatched_route_is_the_fixed_404_and_no_answer_has_a_detail_key():
    app = api.create_app(FixtureStore(), resolve=resolve)

    def conflict():
        raise StarletteHTTPException(409, detail=SECRET)

    app.router.add_api_route("/v1/conflict", conflict, methods=["GET"])
    for audience in ("partner", "internal"):
        got = call(app, "/v1/no-such-route", audience=audience)
        assert got["status"] == 404 and got["body"] == disclose.FIXED_404, audience
        assert got["headers"][b"cache-control"] == b"no-store"
        assert_security_headers(got, audience)
        other = call(app, "/v1/conflict", audience=audience)
        assert (
            other["status"] == 409
            and json.loads(other["body"]) == {"code": "conflict", "message": "conflict"}
            and not leaks(other)
        )
        for answer in (
            got,
            other,
            call(app, "/v1/no-such-route", audience=audience, method="HEAD"),
        ):
            assert b'"detail"' not in answer["body"]


def test_debug_is_off():
    assert api.create_app(FixtureStore(), resolve=resolve).debug is False
