"""The write routes accept only the media type their contract declares (ASVS 5.0 V3.5.2, V2.2.1, V16.3.3; #2057): a scenario submit or rename sent
without `application/json` is refused 415 before a byte of its body is read, and the back-channel logout keeps its 400. The cancel takes no body,
so it has no media type (#2189). No database, no container.
"""

import asyncio
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_scenario_runs import (  # noqa: E402
    DONE,
    ORG,
    PATH,
    RUNS,
    SPEC,
    FakeRuns,
    FakeStore,
    audit,  # noqa: F401  (the fixture)
    bearer,
    make_app,
    write_app,
)

from dt.api import app as api  # noqa: E402

REFUSED_TYPES = [[b"text/plain"], [], [b"application/json; charset=utf-16"], [b"application/json", b"application/json"]]
ACCEPTED_TYPES = [[b"application/json"], [b"Application/JSON"], [b"application/json; charset=UTF-8"]]


def send(app, body, content_types, path=RUNS, method="POST", receive_raises=False):
    """One request through the ASGI app with exactly the `Content-Type` headers given; `receive_raises` makes reading the body an error."""
    raw = json.dumps(body).encode()
    headers = [(k.encode(), v.encode()) for k, v in bearer(organization=[ORG]).items()]
    headers += [(b"content-type", t) for t in content_types]
    scope = {"type": "http", "method": method, "path": path, "query_string": b"", "headers": headers, "http_version": "1.1",
             "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": ""}
    out = {"body": b"", "receives": 0}

    async def receive():
        out["receives"] += 1
        if receive_raises:
            raise AssertionError("the body was read")
        if out["receives"] > 1:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send_(message):
        if message["type"] == "http.response.start":
            out["status"], out["headers"] = message["status"], dict(message["headers"])
        else:
            out["body"] += message.get("body", b"")

    asyncio.run(app(scope, receive, send_))
    return out


def assert_unsupported(got):
    assert got["status"] == 415
    assert got["headers"][b"content-type"] == b"application/problem+json"
    assert json.loads(got["body"])["code"] == "unsupported-media-type"


@pytest.mark.parametrize("types", REFUSED_TYPES)
def test_a_submit_without_the_json_media_type_is_415_before_its_body_is_read(tmp_path, audit, types):  # noqa: F811
    store, seen = FakeStore(), []
    got = send(write_app(tmp_path, store, log=seen.append), SPEC, types, receive_raises=True)
    assert_unsupported(got)
    assert store.calls == [] and got["receives"] == 0
    assert [(e["status"], e["refusal"]) for e in seen] == [(415, "unsupported-media-type")]
    assert [line["decision"] for line in audit()] == ["invalid"]


@pytest.mark.parametrize("types", REFUSED_TYPES)
def test_a_rename_without_the_json_media_type_is_415_and_names_its_accepted_patch_type(audit, types):  # noqa: F811
    runs, seen = FakeRuns(), []
    got = send(make_app(runs, log=seen.append), {"display_name": "x"}, types, path=PATH.format(run_id=DONE), method="PATCH",
               receive_raises=True)
    assert_unsupported(got)
    assert got["headers"][b"accept-patch"] == b"application/json"
    assert runs.calls == [] and got["receives"] == 0
    assert [(e["status"], e["refusal"]) for e in seen] == [(415, "unsupported-media-type")]


@pytest.mark.parametrize("types", ACCEPTED_TYPES)
def test_the_json_media_type_in_any_case_and_with_a_utf_8_charset_is_accepted(tmp_path, audit, types):  # noqa: F811
    store = FakeStore()
    assert send(write_app(tmp_path, store), SPEC, types)["status"] == 202 and len(store.calls) == 1
    assert send(make_app(FakeRuns()), {"display_name": "x"}, types, path=PATH.format(run_id=DONE), method="PATCH")["status"] == 200


def test_each_write_route_media_type_is_the_one_its_contract_declares():
    spec = api.contract()
    declared = {(m, p): list(spec["paths"][p][m.lower()]["requestBody"]["content"]) for m, p in api.WRITE_MEDIA_TYPES}
    assert {k: [v] for k, v in api.WRITE_MEDIA_TYPES.items()} == declared
    bodiless = {(m, p) for m, p in api.WRITE_ROUTES if "requestBody" not in spec["paths"][p][m.lower()]}
    assert bodiless == {("POST", "/v1/scenarios/runs/{run_id}:cancel")}   # the cancel takes no body (#2189)
    assert set(api.WRITE_MEDIA_TYPES) == api.WRITE_ROUTES - bodiless
