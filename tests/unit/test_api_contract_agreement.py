"""The application and the hand contract (dt/api/openapi.yaml) agree: the contract is the one API document, and the web application's typed client is generated from it.

Three things are checked against `app.openapi()` read live, never against a committed copy:
  1. the routes: the app serves exactly the contract's paths except the ones on the to-come list of test_api_contract;
  2. the parameters: the same names and locations, and the same required flag (a required query parameter that the handler itself refuses with the fixed
     400, so that FastAPI's own 422 never appears, is proved by calling the route without it);
  3. the response bodies: what each implemented route answers a member and an internal caller, in the unit tests' fixtures, validates against that route's 200 schema,
     and holds no field that schema does not declare (#316: an object schema that lists its properties and sets no additionalProperties is closed).
A changed parameter, a renamed field or an undeclared one makes the mutant tests at the end fail, so the checks are shown to bite.
"""
import copy
import json
import pathlib
import re
import sys

import yaml
from jsonschema import Draft202012Validator, ValidationError, validators

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))


def test_the_reasons_the_contract_names_are_the_reasons_the_loader_can_write():
    """#277: the enum lacked no-covariates, which 50 units of the real run carry. The contract's two reason enums are the loader's own constants (dt/publish/headroom.py), which the
    database CHECK of migrate_pub_005 repeats; a reason added in one place and not the others fails here."""
    from dt.publish import headroom
    written = {headroom.NO_CAPACITY, headroom.SERIES_SHARED, headroom.NO_COVARIATES, headroom.NEGATIVE_DEMAND, headroom.NO_PUBLISHED_FLOW}
    spec = yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8"))["components"]["schemas"]
    assert set(spec["HeadroomMap"]["properties"]["reasons"]["items"]["enum"]) == written | {None}
    assert set(spec["Error"]["properties"]["reason"]["enum"]) == written
    check = (REPO / "db" / "pub" / "migrate_pub_005_no_covariates.sql").read_text(encoding="utf-8")
    assert all(f"'{r}'" in check.split("headroom_flags_reason_check CHECK")[-1] for r in written)
import test_api_aggregate as agg  # noqa: E402
import test_api_area_frame as frame  # noqa: E402
import test_api_checks as checks  # noqa: E402
import test_api_files as files  # noqa: E402
import test_api_frames as frames  # noqa: E402
import test_api_lens as lens  # noqa: E402
import test_api_series as series  # noqa: E402
import test_api_station_search as search  # noqa: E402
import test_api_store as store  # noqa: E402
import test_service_areas as geo  # noqa: E402
from test_api_contract import CANCEL_PATH, RENAME_PATH, SPEC, TO_COME, WRITE_PATH  # noqa: E402
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402

AUDIENCES = ("partner", "internal")
# every required query parameter with a valid value, per route that refuses a missing one with its own 400
BASELINE = {"/v1/areas/frame": "hour=0&variable=net", "/v1/aggregate": "variable=net", "/v1/stations": "q=a"}


def document():
    """The document the application produces, with FastAPI's `{key:path}` written as the contract writes it."""
    return api.create_app(object()).openapi()


# An operation is named by its path when it is a GET, and as "POST <path>" and "PATCH <path>" for the write routes (test_api_contract.WRITE_PATH, whose
# path also has a GET, the caller's runs, #1478; and RENAME_PATH, the run's own, #1727).
WRITE = f"POST {WRITE_PATH}"
RENAME = f"PATCH {RENAME_PATH}"
CANCEL = f"POST {CANCEL_PATH}"
LOGOUT = "POST /v1/session/backchannel-logout"


def keys(doc):
    """The name of every operation of the document."""
    return [path if method == "get" else f"{method.upper()} {path}" for path, item in doc["paths"].items() for method in item]


def operation(doc, key):
    """The operation a key names: the path's GET, or the method of `POST <path>` and `PATCH <path>`."""
    method, _, path = key.partition(" ") if key.startswith(("POST ", "PATCH ")) else ("get", "", key)
    return doc["paths"][path][method.lower()]


def contract_parameters(spec, path):
    out = {}
    for p in operation(spec, path).get("parameters", []):
        if "$ref" in p:
            p = spec["components"]["parameters"][p["$ref"].rsplit("/", 1)[1]]
        out[(p["name"], p["in"])] = bool(p.get("required"))
    return out


def app_parameters(doc, path):
    return {(p["name"], p["in"]): bool(p.get("required")) for p in operation(doc, path).get("parameters", [])}


def refuses_missing_with_400(path, name):
    """The route, called without the parameter, answers the fixed 400 itself (so the 422 of FastAPI is never what a caller sees)."""
    query = "&".join(part for part in BASELINE[path].split("&") if not part.startswith(name + "="))
    got = call(api.create_app(object(), resolve=resolve), path, audience="partner", query=query)
    return got["status"] == 400 and json.loads(got["body"])["code"] == "bad-request"


def parameter_problems(spec, doc, proves_missing_400=refuses_missing_with_400):
    problems = []
    for path in sorted(keys(doc)):
        want, have = contract_parameters(spec, path), app_parameters(doc, path)
        for key in sorted(set(have) - set(want)):
            problems.append(f"{path}: the app takes {key[0]} ({key[1]}), the contract does not name it")
        for key in sorted(set(want) - set(have)):
            problems.append(f"{path}: the contract names {key[0]} ({key[1]}), the app does not take it")
        for key in sorted(set(want) & set(have)):
            if have[key] and not want[key]:
                problems.append(f"{path}: {key[0]} is required in the app and optional in the contract")
            if want[key] and not have[key] and not proves_missing_400(path, key[0]):
                problems.append(f"{path}: {key[0]} is required in the contract and the app neither requires it nor answers its absence with the fixed 400")
    return problems


def schema_of(spec, path, status="200"):
    response = operation(spec, path)["responses"].get(status)
    if response is None or "$ref" in response:
        return None
    return ((response.get("content") or {}).get("application/json") or {}).get("schema")


def closed_properties(validator, properties, instance, schema):
    """JSON Schema's own `properties`, then an error for each key the object holds that `properties` does not list, unless the schema says what other keys may
    be (additionalProperties, unevaluatedProperties, patternProperties). An object schema with no `properties` stays a free map (GeoJSON features, key numbers)."""
    yield from Draft202012Validator.VALIDATORS["properties"](validator, properties, instance, schema)
    if validator.is_type(instance, "object") and not {"additionalProperties", "unevaluatedProperties", "patternProperties"} & schema.keys():
        for name in sorted(set(instance) - set(properties)):
            yield ValidationError("undeclared field (the schema lists its properties and sets no additionalProperties)", validator="undeclared", path=(name,))


# The validator the body check uses: Draft 2020-12 with closed objects, through jsonschema's own extension point.
ClosedValidator = validators.extend(Draft202012Validator, {"properties": closed_properties})

# Fields a route answered on main that its 200 schema does not declare, when the check began (#316). Each is decided later: declared in dt/api/openapi.yaml
# or removed from the response. The list only shrinks: a field not on it fails the agreement test, and an entry no longer answered must leave it.
KNOWN_UNDECLARED: set[str] = set()


def body_problems(spec, path, status, body):
    """Why `body`, answered with `status` by `path`, is not what the contract promises (empty when it is)."""
    responses = operation(spec, path)["responses"]
    if str(status) not in responses and "default" not in responses:
        return [f"{path}: status {status} is not in the contract"]
    schema = schema_of(spec, path, str(status))
    if schema is None:
        return []
    root = {"components": spec["components"], "allOf": [schema]}
    return [f"{path}: {'/'.join(map(str, e.absolute_path)) or 'body'}: {e.message}" for e in ClosedValidator(root).iter_errors(body)]


def export_app():
    import test_api_series_export as ex

    from dt.api import store as pubstore
    return api.create_app(pubstore.PubStore(ex.Fake(), "0.4.1"), resolve=resolve)


def switched_on_export():
    """The series export is off until the deployment gives it a kept audit location and a size limit; the agreement case switches it on for one call."""
    import contextlib
    import tempfile
    from unittest import mock

    from dt import disclosure

    @contextlib.contextmanager
    def cm():
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {disclosure.AUDIT_ENV: str(pathlib.Path(d) / "audit.jsonl")}):
            real = disclosure.policy()
            with mock.patch.object(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 10}, station_list_export={"max_stations": 10})):
                yield
    return cm()


def answers():
    """(path, audience, status, body) for every implemented route, in the fixtures of the route's own unit tests."""
    out = []
    real = api.create_app(store.make_store()[1], resolve=resolve)                             # the real PubStore over the store tests' fake database
    stores = [("/v1/version", "/v1/version", "", real), ("/v1/fiscal-years", "/v1/fiscal-years", "", real),("/v1/headroom/map", "/v1/headroom/map", "kind=reverse", real),
              ("/v1/stations/{key}/headroom", "/v1/stations/A/1/headroom", "kind=reverse", real),
              ("/v1/areas/frame", "/v1/areas/frame", "hour=0&variable=net", frame.make()[1]),
              ("/v1/aggregate", "/v1/aggregate", "variable=net&from=0&to=1", agg.make()[1]),
              ("/v1/stations", "/v1/stations", "q=TEPCO", search.make()[1]),
              ("/v1/frames", "/v1/frames", "hour=3", series.make()[1]), ("/v1/stations/{key}/series", "/v1/stations/A/1/series", "", series.make()[1]),
              ("/v1/stations/{key}/typical", "/v1/stations/A/1/typical", "", series.make()[1]),
              ("/v1/station-statistics", "/v1/station-statistics", "variable=net&stat=max", series.make()[1]),
              ("/v1/stations/{key}/duration", "/v1/stations/A/1/duration", "variable=net", series.make()[1]),
              ("/v1/stations/{key}/headroom/series", "/v1/stations/A/1/headroom/series", "kind=reverse", series.make()[1]),
              ("/v1/copy", "/v1/copy", "", real), ("/v1/key-numbers", "/v1/key-numbers", "", real),
              ("/v1/bundle", "/v1/bundle", "", real), ("/v1/findings/opening", "/v1/findings/opening", "", real),
              ("/v1/register-sources", "/v1/register-sources", "", real)]
    for audience in AUDIENCES:
        got = call(real, "/v1/stations/A/2/headroom", audience=audience, query="kind=reverse")                  # a station with no value: the no-record answer
        out.append(("/v1/stations/{key}/headroom", audience, got["status"], json.loads(got["body"])))
        for path, url, query, app in stores:
            got = call(app, url, audience=audience, query=query)
            out.append((path, audience, got["status"], json.loads(got["body"])))
        _, app = geo.geo_app()
        where = geo.current(app, audience)[1]
        out.append(("/v1/service-areas", audience, 307, None))
        got = call(app, where, audience=audience)
        out.append(("/v1/service-areas/{buildHash}", audience, got["status"], json.loads(got["body"])))
    for audience in AUDIENCES:
        app = frames.make()[1]
        got = call(app, "/v1/frames/columns", audience=audience)
        out.append(("/v1/frames/columns", audience, got["status"], json.loads(got["body"])))
        got = call(app, "/v1/frames/file", audience=audience, headers={"range": "bytes=0-5"})                  # bytes: no JSON schema to hold it to
        out.append(("/v1/frames/file", audience, 200 if got["status"] == 206 else got["status"], None))
    for audience in AUDIENCES:
        app = lens.make()[1]
        for path, url in (("/v1/lens/{lens}", "/v1/lens/municipality"), ("/v1/lens/{lens}/geometry", "/v1/lens/municipality/geometry")):
            got = call(app, url, audience=audience)
            out.append((path, audience, got["status"], json.loads(got["body"])))
        got = call(app, "/v1/lens/municipality/frame", audience=audience, headers={"range": "bytes=0-5"})          # bytes: no JSON schema to hold it to
        out.append(("/v1/lens/{lens}/frame", audience, 200 if got["status"] == 206 else got["status"], None))
    for audience in AUDIENCES:
        got = call(checks.make()[1], "/v1/checks", audience=audience)
        out.append(("/v1/checks", audience, got["status"], json.loads(got["body"])))
        got = call(files.make()[1], "/v1/files", audience=audience)
        out.append(("/v1/files", audience, got["status"], json.loads(got["body"])))
    for audience in AUDIENCES:
        got = call(series.make()[1], "/v1/stations/A/1/series.bin", audience=audience)                          # bytes: no JSON schema to hold it to
        out.append(("/v1/stations/{key}/series.bin", audience, got["status"], None))
        got = call(real, "/v1/headroom/export", audience=audience, query="kind=reverse")                       # a CSV file: no JSON schema to hold it to
        out.append(("/v1/headroom/export", audience, got["status"], None))
    with switched_on_export():
        for audience in AUDIENCES:
            got = call(export_app(), "/v1/export/series", audience=audience, query="scope=station&key=A/1")           # a CSV file: no JSON schema to hold it to
            out.append(("/v1/export/series", audience, got["status"], None))
    with switched_on_export():
        import test_api_station_list_export as sl

        from dt.api import store as pubstore
        listing = api.create_app(pubstore.PubStore(sl.Fake(), "0.4.1"), resolve=resolve)
        for audience in AUDIENCES:
            got = call(listing, "/v1/export/stations", audience=audience, query="scope=area&area=A")                        # a CSV file: no JSON schema to hold it to
            out.append(("/v1/export/stations", audience, got["status"], None))
            got = call(listing, "/v1/export/stations/count", audience=audience, query="scope=area&area=A")
            out.append(("/v1/export/stations/count", audience, got["status"], json.loads(got["body"])))
    with switched_on_datasets() as datasets_app:
        for audience in AUDIENCES:
            got = call(datasets_app, "/v1/datasets", audience=audience)
            out.append(("/v1/datasets", audience, got["status"], json.loads(got["body"])))
            got = call(datasets_app, "/v1/export/dataset", audience=audience, query="dataset=station_register&format=csv")      # a file: no JSON schema to hold it to
            out.append(("/v1/export/dataset", audience, got["status"], None))
    import tempfile
    from unittest import mock

    import test_api_scenario_runs as scenarios

    from dt import disclosure
    for audience in AUDIENCES:
        app = scenarios.make_app()
        for run_id in (scenarios.MINE, scenarios.THEIRS):                                                        # 200, and the one 404
            got = call(app, f"/v1/scenarios/runs/{run_id}", headers=scenarios.bearer([scenarios.ORG], audience=audience))
            out.append(("/v1/scenarios/runs/{run_id}", audience, got["status"], json.loads(got["body"])))
        got = call(app, f"/v1/scenarios/runs/{scenarios.MINE}", headers=scenarios.bearer([], audience=audience))     # 403: no organisation
        out.append(("/v1/scenarios/runs/{run_id}", audience, got["status"], json.loads(got["body"])))
        for run_id, organisation, query in ((scenarios.DONE, [scenarios.ORG], "limit=2"), (scenarios.MINE, [scenarios.ORG], ""),   # 200, 409
                                            (scenarios.THEIRS, [scenarios.ORG], ""), (scenarios.DONE, [], ""), (scenarios.DONE, [scenarios.ORG], "limit=0")):  # 404, 403, 400
            got = call(app, f"/v1/scenarios/runs/{run_id}/kpis", headers=scenarios.bearer(organisation, audience=audience), query=query)
            out.append(("/v1/scenarios/runs/{run_id}/kpis", audience, got["status"], json.loads(got["body"])))
        for run_id, key, organisation in ((scenarios.DONE, "A/1", [scenarios.ORG]), (scenarios.MINE, "A/1", [scenarios.ORG]),     # 200, 409
                                          (scenarios.DONE, "B/1", [scenarios.ORG]), (scenarios.DONE, "A/1", [])):                   # 404, 403
            got = call(app, f"/v1/scenarios/runs/{run_id}/stations/{key}/hourly", headers=scenarios.bearer(organisation, audience=audience))
            out.append(("/v1/scenarios/runs/{run_id}/stations/{key}/hourly", audience, got["status"], json.loads(got["body"])))
        screen = scenarios.screen_app(scenarios.FakeRuns())
        for run_id, organisation, query in ((scenarios.DONE, [scenarios.ORG], "order=reverse_flow_hours"), (scenarios.MINE, [scenarios.ORG], ""),   # 200, 409
                                            (scenarios.THEIRS, [scenarios.ORG], ""), (scenarios.DONE, [], ""), (scenarios.DONE, [scenarios.ORG], "order=x")):  # 404, 403, 400
            got = call(screen, f"/v1/scenarios/runs/{run_id}/stations", headers=scenarios.bearer(organisation, audience=audience), query=query)
            out.append(("/v1/scenarios/runs/{run_id}/stations", audience, got["status"], json.loads(got["body"])))
        for sealed, organisation in ((scenarios.SealedStore(), [scenarios.ORG]), (scenarios.SealedStore(), []), (scenarios.SealedStore(None), [scenarios.ORG])):  # 200, 403, 503
            got = call(api.create_app(sealed, resolve=scenarios.RESOLVE), "/v1/scenarios/base-case", headers=scenarios.bearer(organisation, audience=audience))
            out.append(("/v1/scenarios/base-case", audience, got["status"], json.loads(got["body"])))
        for organisation, query in (([scenarios.ORG], "page_size=1"), ([scenarios.ORG], ""), ([], ""), ([scenarios.ORG], "page_size=0")):  # 200 x2, 403, 400
            got = call(app, WRITE_PATH, headers=scenarios.bearer(organisation, audience=audience), query=query)
            out.append((WRITE_PATH, audience, got["status"], json.loads(got["body"])))
    with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {disclosure.AUDIT_ENV: str(pathlib.Path(d) / "audit.jsonl")}):
        for audience in AUDIENCES:
            app = scenarios.write_app(pathlib.Path(d))
            for body, organisation in ((scenarios.SPEC, [scenarios.ORG]), ({"base_case": {}}, [scenarios.ORG]), (scenarios.SPEC, [])):  # 202, 422, 403
                got = scenarios.post(app, body, organization=organisation, audience=audience)
                out.append((WRITE, audience, got["status"], json.loads(got["body"])))
        app = scenarios.write_app(pathlib.Path(d), store=scenarios.FakeStore(quota=0))
        got = scenarios.post(app, {**scenarios.SPEC, "parameters": {"x": 1}})                                       # 429
        out.append((WRITE, "partner", got["status"], json.loads(got["body"])))
        got = scenarios.post(scenarios.write_app(pathlib.Path(d), env={}), scenarios.SPEC)                          # 503
        out.append((WRITE, "partner", got["status"], json.loads(got["body"])))
        for audience in AUDIENCES:                                                                                   # the rename (#1727): 200, 404, 422, 403
            app = scenarios.make_app()
            for run_id, body, organisation in ((scenarios.DONE, {"display_name": "a"}, [scenarios.ORG]), (scenarios.THEIRS, {"display_name": "a"}, [scenarios.ORG]),
                                               (scenarios.DONE, {"display_name": "a\nb"}, [scenarios.ORG]), (scenarios.DONE, {"display_name": "a"}, [])):
                got = scenarios.post(app, body, path=f"/v1/scenarios/runs/{run_id}", method="PATCH", organization=organisation, audience=audience)
                out.append((RENAME, audience, got["status"], json.loads(got["body"])))
        for audience in AUDIENCES:                                                                                   # the cancel (#2189): 200, 403, 409, 404
            held = scenarios.held_runs((scenarios.MINE, scenarios.ORG, "u1", "queued"), (scenarios.UNKNOWN, scenarios.ORG, "u2", "queued"),
                                       (scenarios.DONE, scenarios.ORG, "u1", "succeeded"))
            app = scenarios.write_app(pathlib.Path(d), held)
            for run_id in (scenarios.MINE, scenarios.UNKNOWN, scenarios.DONE, scenarios.THEIRS):
                got = scenarios.post(app, b"", path=f"/v1/scenarios/runs/{run_id}:cancel", audience=audience)
                out.append((CANCEL, audience, got["status"], json.loads(got["body"])))
        for audience in AUDIENCES:
            app = scenarios.export_app(scenarios.FakeRuns())[0]
            for run_id in (scenarios.DONE, scenarios.MINE, scenarios.THEIRS):                                          # a file (no JSON schema to hold it to), 409, 404
                got = call(app, f"/v1/scenarios/runs/{run_id}/export", headers=scenarios.bearer([scenarios.ORG], audience=audience))
                out.append(("/v1/scenarios/runs/{run_id}/export", audience, got["status"], None if got["status"] == 200 else json.loads(got["body"])))
            app = scenarios.hourly_export_app(scenarios.FakeRuns())[0]
            for run_id in (scenarios.DONE, scenarios.MINE, scenarios.THEIRS):                                          # a file (no JSON schema to hold it to), 409, 404
                got = call(app, f"/v1/scenarios/runs/{run_id}/hourly/export", headers=scenarios.bearer([scenarios.ORG], audience=audience))
                out.append(("/v1/scenarios/runs/{run_id}/hourly/export", audience, got["status"], None if got["status"] == 200 else json.loads(got["body"])))
            runs = scenarios.FakeRuns()                                                                          # the hourly comparison (#2168)
            app = scenarios.hourly_export_app(runs)[0]
            runs.rows[scenarios.SECOND] = runs.rows[scenarios.DONE] | {"spec_hash": "h6"}
            runs.hourly_rows[scenarios.SECOND] = {"A/1": scenarios.HOURLY_ROWS}
            for other, base in ((scenarios.SECOND, scenarios.SERVED_BASE), (scenarios.SECOND, None), (scenarios.MINE, None)):  # a file, 409 x2
                runs.specs[scenarios.SECOND] = scenarios.EXPORT_SPEC | {"base_case": base}
                got = call(app, f"/v1/scenarios/runs/{scenarios.DONE}/hourly/export", headers=scenarios.bearer([scenarios.ORG], audience=audience),
                           query=f"compare={other}")
                out.append(("/v1/scenarios/runs/{run_id}/hourly/export", audience, got["status"], None if got["status"] == 200 else json.loads(got["body"])))
    got = call(real, "/healthz")
    out.append(("/healthz", "none", got["status"], json.loads(got["body"])))
    from urllib.parse import urlencode

    from test_api_tokens import ISSUER, key_for, logout_token

    from dt.api import sessions
    logout = api.create_app(store.make_store()[1], resolve=resolve, logout=sessions.LogoutTokens(ISSUER, key_for, sessions.EndedSessions()).accept)
    for app, token in ((logout, logout_token()), (logout, "not.a.token"), (real, logout_token())):                  # 200 with no body, 400, 503
        got = call(app, api.BACKCHANNEL_LOGOUT_PATH, method="POST", headers={"content-type": "application/x-www-form-urlencoded"},
                   body=urlencode({"logout_token": token}).encode())
        out.append((LOGOUT, "none", got["status"], json.loads(got["body"]) if got["body"] else None))
    return out


def switched_on_datasets():
    """The dataset catalogue and files over test_api_datasets' fixture manifest and fake store, with the files already built, in a folder of their own."""
    import contextlib
    import tempfile
    from unittest import mock

    import test_api_datasets as ds

    from dt import disclosure
    from dt.api import dataset_export, datasets

    @contextlib.contextmanager
    def cm():
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d)
            settings = {datasets.MANIFEST_ENV: str(ds.write_manifest(folder / "manifest.json", ds.NET, ds.REGISTER, ds.HEADROOM)),
                        dataset_export.EXPORT_ENV: str(folder / "exports"), disclosure.AUDIT_ENV: str(folder / "audit.jsonl")}
            with mock.patch.dict("os.environ", settings):
                app = api.create_app(ds.FakeStore(), resolve=resolve)
                for found in datasets.load():
                    app.state.dataset_files.ensure(ds.RUN, found)
                yield app
    return cm()


def test_the_app_serves_exactly_the_contract_paths_that_are_not_on_the_to_come_list():
    assert set(document()["paths"]) == set(SPEC["paths"]) - TO_COME


def test_every_route_takes_the_parameters_the_contract_names_with_the_required_flag_it_gives():
    problems = parameter_problems(SPEC, document())
    assert not problems, problems


def test_the_required_parameters_the_handlers_check_themselves_are_all_in_the_baseline():
    """A route whose contract-required parameter is optional in FastAPI's eyes must be in BASELINE, or refuses_missing_with_400 cannot prove it."""
    doc = document()
    for path in keys(doc):
        for key, required in contract_parameters(SPEC, path).items():
            if required and not app_parameters(doc, path).get(key, True):
                assert path in BASELINE and re.search(rf"(^|&){key[0]}=", BASELINE[path]), (path, key)


def test_what_each_implemented_route_answers_a_member_and_an_internal_caller_is_what_its_200_schema_says():
    seen = answers()
    assert {path for path, *_ in seen} == set(keys(document()))                                      # every implemented operation has a case
    problems = {p for path, _, status, body in seen for p in body_problems(SPEC, path, status, body)}
    assert not problems - KNOWN_UNDECLARED, sorted(problems - KNOWN_UNDECLARED)
    assert KNOWN_UNDECLARED <= problems, sorted(KNOWN_UNDECLARED - problems)                       # a known field no longer answered leaves the list
    assert all(schema_of(SPEC, path) is not None for path in keys(document()) if path not in ("/v1/service-areas", "/v1/frames/file", "/v1/lens/{lens}/frame", "/v1/stations/{key}/series.bin", "/v1/headroom/export", "/v1/export/series", "/v1/export/stations", "/v1/export/dataset", "/v1/scenarios/runs/{run_id}/export", "/v1/scenarios/runs/{run_id}/hourly/export", WRITE, LOGOUT))      # no 200 is passed for want of a schema
    assert {(path, status) for path, _, status, _ in seen if status == 200} >= {(p, 200) for p in keys(document()) if p not in ("/v1/service-areas", WRITE)}
    assert schema_of(SPEC, WRITE, "202") is not None and {s for p, _, s, _ in seen if p == WRITE} == {202, 403, 422, 429, 503}      # the write route answers 202
    assert {s for p, _, s, _ in seen if p == WRITE_PATH} == {200, 400, 403}                         # the list of the caller's runs (#1478)
    assert {s for p, _, s, _ in seen if p == RENAME} == {200, 403, 404, 422}                        # the rename (#1727)
    assert {s for p, _, s, _ in seen if p == CANCEL} == {200, 403, 404, 409}                        # the cancel (#2189)
    assert {s for p, _, s, _ in seen if p == LOGOUT} == {200, 400, 503}                             # Keycloak's back-channel logout (#1866)


# ---- the checks bite --------------------------------------------------------------------------------------------------------------------------
def test_an_extra_parameter_in_the_app_a_missing_one_and_a_flipped_required_flag_are_each_a_problem():
    doc = document()
    extra = copy.deepcopy(doc)
    extra["paths"]["/v1/stations"]["get"]["parameters"].append({"name": "prefecture", "in": "query", "required": False, "schema": {"type": "string"}})
    assert any("prefecture" in p for p in parameter_problems(SPEC, extra))
    short = copy.deepcopy(SPEC)
    short["paths"]["/v1/aggregate"]["get"]["parameters"].append({"name": "areaGroup", "in": "query", "schema": {"type": "string"}})
    assert any("areaGroup" in p for p in parameter_problems(short, doc))
    strict = copy.deepcopy(doc)
    for p in strict["paths"]["/v1/aggregate"]["get"]["parameters"]:
        if p["name"] == "areas":
            p["required"] = True
    assert any("areas is required in the app and optional" in p for p in parameter_problems(SPEC, strict))
    assert any("variable" in p for p in parameter_problems(SPEC, doc, proves_missing_400=lambda path, name: False))      # no proof, no pass


def test_a_renamed_field_a_dropped_field_and_a_wrong_type_are_each_caught_in_a_body():
    status, body = next((s, b) for path, aud, s, b in answers() if path == "/v1/stations" and aud == "partner")
    assert status == 200 and body_problems(SPEC, "/v1/stations", status, body) == []
    renamed = copy.deepcopy(body)
    renamed["results"][0]["primaryKV"] = renamed["results"][0].pop("primaryKv")
    assert body_problems(SPEC, "/v1/stations", 200, renamed)
    dropped = copy.deepcopy(body)
    del dropped["truncated"]
    assert any("truncated" in p for p in body_problems(SPEC, "/v1/stations", 200, dropped))
    wrong = copy.deepcopy(body)
    wrong["limit"] = "ten"
    assert body_problems(SPEC, "/v1/stations", 200, wrong)
    assert body_problems(SPEC, "/v1/stations", 500, body) == ["/v1/stations: status 500 is not in the contract"]


def test_an_undeclared_field_is_caught_at_the_top_and_inside_a_referenced_schema_and_a_declared_free_map_is_not():
    bodies = {path: body for path, aud, status, body in answers() if aud == "partner" and status == 200 and path in ("/v1/version", "/v1/bundle")}
    assert body_problems(SPEC, "/v1/version", 200, bodies["/v1/version"]) == []
    planted = dict(bodies["/v1/version"], buildHost="x")
    assert body_problems(SPEC, "/v1/version", 200, planted) == ["/v1/version: buildHost: undeclared field (the schema lists its properties and sets no additionalProperties)"]
    bundle = copy.deepcopy(bodies["/v1/bundle"])
    assert body_problems(SPEC, "/v1/bundle", 200, bundle) == []
    bundle["units"][0]["tier"] = "T1"                                                                   # Unit, reached through $ref
    bundle["areaNames"]["XX"] = {"en": "X", "ja": "X"}                                                  # a map its schema opens with additionalProperties
    assert body_problems(SPEC, "/v1/bundle", 200, bundle) == ["/v1/bundle: units/0/tier: undeclared field (the schema lists its properties and sets no additionalProperties)"]


def test_the_contract_file_is_the_one_document_and_there_is_no_second_committed_copy():
    assert not (REPO / "dt" / "api" / "openapi.json").exists()
    assert yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8")) == SPEC
    assert pathlib.Path(__file__).exists()
