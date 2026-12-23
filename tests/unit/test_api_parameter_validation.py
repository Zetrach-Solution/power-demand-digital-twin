"""Every path and query parameter of every implemented operation is held to its contract schema before the route runs (ASVS 5.0 V2.2.1, V2.2.2; #1672).

For each operation the app serves, each parameter is sent too long, outside its pattern, enum or range, and (a query parameter) repeated with a value the
schema accepts; and one name the operation does not declare is sent. A query parameter is the one 400 `MEMBER_REFUSED`, a path parameter the fixed 404,
and the access log names the event `parameter-invalid` (a scenario run's id keeps `run-not-found`).
"""
import pathlib
import re
import sys
from urllib.parse import quote

import pytest
from jsonschema import Draft202012Validator

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import Z1, FixtureStore, call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import disclose  # noqa: E402

SPEC = api.contract()
# a value each named string parameter's schema accepts, for the repeat
GOOD = {"key": Z1, "area": "AREA_A", "areas": "AREA_A", "run_id": "r1", "q": "a", "subject": "s", "check_id": "c", "dataset": "d", "vars": "net",
        "units": "AQ", "build": "0" * 12, "buildHash": "0" * 12, "filters": "f", "page_token": "t", "cursor": "c",
        "compare": "00000000-0000-0000-0000-000000000006"}
PATH_GOOD = {"key": Z1, "run_id": "00000000-0000-0000-0000-000000000001", "lens": "municipality", "buildHash": "0" * 12}


def operations():
    seen = []
    for route in api.create_app(FixtureStore(), resolve=resolve).routes:
        methods = getattr(route, "methods", None) or set()
        if len(methods) != 1 or route.path in api.OPEN_PATHS:
            continue
        method = next(iter(methods))
        params = api.contract_parameters(SPEC, route.path, method)
        if params is not None:
            seen.append((method, re.sub(r"\{(\w+):\w+\}", r"{\1}", route.path), params))
    return seen


OPERATIONS = operations()


def bad_values(schema):
    """Values outside the schema: too long, outside the pattern, the enum or the range."""
    s = api.resolve_ref(SPEC, schema)
    if "enum" in s:
        return ["not-in-enum", "x" * 300]
    if s.get("type") in ("integer", "number"):
        return [str(int(s["maximum"]) + 1), str(int(s["minimum"]) - 1), "ten", "1e3"]
    if s.get("type") == "boolean":
        return ["yes", "1"]
    if s.get("type") == "array":
        return [",".join(["AREA_A"] * (s["maxItems"] + 1)), "%00"]
    return ["a" * (s["maxLength"] + 1), "%00"]


def good_value(p):
    s = api.resolve_ref(SPEC, p["schema"])
    if "enum" in s:
        return s["enum"][0]
    if s.get("type") in ("integer", "number"):
        return str(int(s["minimum"]))
    return "true" if s.get("type") == "boolean" else GOOD[p["name"]]


def path_of(template, **values):
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), PATH_GOOD[m.group(1)]), template)


def refused(method, path, query, status, body, word):
    seen = []
    app = api.create_app(FixtureStore(), resolve=resolve, log=seen.append)
    got = call(app, path, audience="internal", method=method, query=query)
    assert (got["status"], got["body"], seen[-1]["refusal"]) == (status, body, word), (method, path, query)


def test_every_operation_is_checked_and_every_parameter_has_a_value_to_break():
    assert len(OPERATIONS) >= 35
    for _, _, params in OPERATIONS:
        for p in params:
            assert bad_values(p["schema"]), p["name"]
            if p["in"] == "query" and api.resolve_ref(SPEC, p["schema"]).get("type") not in ("integer", "number", "boolean", "array"):
                assert Draft202012Validator({**api.resolve_ref(SPEC, p["schema"]), "components": SPEC["components"]}).is_valid(good_value(p)), p


@pytest.mark.parametrize("method,template,params", OPERATIONS, ids=[f"{m} {t}" for m, t, _ in OPERATIONS])
def test_each_query_parameter_too_long_outside_its_schema_or_repeated_is_the_one_400(method, template, params):
    path = path_of(template)
    for p in (p for p in params if p["in"] == "query"):
        # a public path serves the member view, so the middleware answers any run_id first with its own 400
        answer = (api.PARAMETER_NOT_ALLOWED, "parameter-not-allowed") if (path in api.PUBLIC_PATHS and p["name"] == "run_id") else (
            api.PARAMETER_REFUSED, "parameter-invalid")
        for value in bad_values(p["schema"]):
            refused(method, path, f"{p['name']}={value}", 400, *answer)
        good = quote(str(good_value(p)), safe=",")
        refused(method, path, f"{p['name']}={good}&{p['name']}={good}", 400, *answer)
    refused(method, path, "undeclared=1", 400, api.PARAMETER_REFUSED, "parameter-invalid")


@pytest.mark.parametrize("method,template,params", [o for o in OPERATIONS if any(p["in"] == "path" for p in o[2])],
                         ids=[f"{m} {t}" for m, t, ps in OPERATIONS if any(p["in"] == "path" for p in ps)])
def test_each_path_parameter_outside_its_schema_is_the_fixed_404(method, template, params):
    for p in (p for p in params if p["in"] == "path"):
        word = "run-not-found" if p["name"] == api.SCENARIO_RUN else "parameter-invalid"
        for value in bad_values(p["schema"]):
            refused(method, path_of(template, **{p["name"]: value.replace("%00", "\x00")}), "", 404, disclose.FIXED_404, word)


def test_the_middleware_answers_first_and_keeps_its_bytes():
    """The validator runs inside the disclosure middleware: a member's run_id, a headroom kind and a 401 are answered as before."""
    app = api.create_app(FixtureStore(), resolve=resolve)
    assert call(app, "/v1/bundle", audience="partner", query="run_id=" + "x" * 300)["body"] == api.PARAMETER_NOT_ALLOWED
    assert call(app, "/v1/headroom/map", audience="partner", query="kind=load&kind=load")["body"] == disclose.FIXED_404
    assert call(app, "/v1/bundle", query="undeclared=1")["status"] == 401
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=load")["status"] == 200
