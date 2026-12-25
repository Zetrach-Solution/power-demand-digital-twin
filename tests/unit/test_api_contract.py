"""The implemented routes sit inside the contract: dt/api/openapi.yaml is the file under contract (the draft of PGDT_state/platform/openapi_draft.yaml).

Every route the application serves is a path of the contract, GET only but the write routes (POST /v1/scenarios/runs, PATCH /v1/scenarios/runs/{run_id}), and every operation id is unique. The reverse (every contract path implemented)
is not asserted yet: the endpoints land in slices, and the list below says which are still to come, so a forgotten one cannot hide.
Every route also has the shape `api.route` gives a new one (its grain and the tables it reads declared) and a description in the contract, or is a known gap.
"""
import json
import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import FixtureStore  # noqa: E402

from dt.api import app as api  # noqa: E402

SPEC = yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8"))


def _implemented():
    app = api.create_app(FixtureStore())
    out = {}
    for route in app.routes:
        if getattr(route, "path", "") in ("/v1/openapi.json", "/openapi.json"):
            continue
        path = re.sub(r"[{]key:path[}]", "{key}", route.path)
        out[path] = sorted(set(out.get(path, [])) | (route.methods - {"HEAD"}))
    return out


WRITE_PATH = "/v1/scenarios/runs"   # the submit (dt/api/app.py WRITE_ROUTES): POST, beside the GET that lists the caller's runs (#1478)
RENAME_PATH = "/v1/scenarios/runs/{run_id}"   # the rename (#1727): PATCH, beside the GET of the run's status
LOGOUT_PATH = api.BACKCHANNEL_LOGOUT_PATH   # Keycloak's back-channel logout (#1866): POST only, reads and serves no data
CANCEL_PATH = "/v1/scenarios/runs/{run_id}:cancel"   # the cancel (#2189): an AIP-136 custom method, POST alone
WRITES = {WRITE_PATH: {"get", "post"}, RENAME_PATH: {"get", "patch"}, CANCEL_PATH: {"post"}, LOGOUT_PATH: {"post"}}


def test_every_implemented_route_is_a_path_of_the_contract_and_get_only_but_the_write_routes():
    impl = _implemented()
    assert impl and set(impl) <= set(SPEC["paths"]), sorted(set(impl) - set(SPEC["paths"]))
    for path, methods in impl.items():
        want = WRITES.get(path, {"get"})
        assert methods == sorted(m.upper() for m in want) and set(SPEC["paths"][path]) == want, path
    assert {(m, p) for p, ms in impl.items() for m in ms if m != "GET"} == set(api.WRITE_ROUTES)


def test_the_contract_has_only_get_operations_but_the_write_routes_with_unique_operation_ids_and_a_security_story():
    ids = [op["operationId"] for item in SPEC["paths"].values() for op in item.values()]
    assert len(ids) == len(set(ids)) >= 18
    assert all(set(item) == WRITES.get(path, {"get"}) for path, item in SPEC["paths"].items())
    assert SPEC["paths"][WRITE_PATH]["post"]["operationId"] == "submitScenarioRun"
    assert SPEC["paths"][RENAME_PATH]["patch"]["operationId"] == "updateScenarioRun"
    assert SPEC["paths"][CANCEL_PATH]["post"]["operationId"] == "cancelScenarioRun" and "requestBody" not in SPEC["paths"][CANCEL_PATH]["post"]
    assert SPEC["openapi"].startswith("3.1") and SPEC["security"] == [{"bearer": []}]


def test_the_contracts_scenario_spec_is_the_spec_models_own_json_schema():
    """Generated from pddt_scenarios.spec.spec_json_schema(), never typed: the same schema, its references anchored in the document
    (`#/$defs/X` is written `#/components/schemas/ScenarioSpec/$defs/X`, which an OpenAPI tool resolves; the generated web types need it)."""
    from pddt_scenarios.spec import spec_json_schema

    written = json.dumps(SPEC["components"]["schemas"]["ScenarioSpec"]).replace('"#/components/schemas/ScenarioSpec/$defs/', '"#/$defs/')
    assert json.loads(written) == spec_json_schema()
    assert SPEC["paths"][WRITE_PATH]["post"]["requestBody"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ScenarioSpec"}


# Shrink this set as slices land; it must never grow silently. test_api_contract_agreement.py reads it too.
TO_COME = set()


def test_the_contract_paths_not_yet_implemented_are_exactly_these():
    to_come = set(SPEC["paths"]) - set(_implemented())
    assert to_come == TO_COME, sorted(to_come)


# ---- the shape of a route (backlog row 56, slice 3: docs/architecture/backend.md, "Adding a read-only route and its view") -------------------------------
def _gaps(route):
    """What a served route misses of the shape `api.route` gives a new one: the tables (or the generated files) it reads, declared, in the publication
    database, and its words in the contract."""
    extra = route.openapi_extra or {}
    reads, internal = extra.get(api.READS_KEY) or [], extra.get(api.READS_INTERNAL_KEY) or []
    scoped = (extra.get(api.READS_ORGANISATION_KEY) or []) + (extra.get(api.WRITES_ORGANISATION_KEY) or [])
    method = "post" if "POST" in (getattr(route, "methods", None) or ()) else "get"
    op = SPEC["paths"].get(re.sub(r"[{]key:path[}]", "{key}", route.path), {}).get(method, {})
    gaps = []
    if not (reads or extra.get(api.READS_FILES_KEY) or scoped) and route.path != LOGOUT_PATH:
        gaps.append("no reads declared")
    elif any(not api.PUBLICATION_TABLE.fullmatch(str(t)) for t in reads):
        gaps.append("reads outside pub and metadata")
    if any(not api.INTERNAL_TABLE.fullmatch(str(t)) for t in internal):
        gaps.append("internal reads outside pub_internal")
    if any(not api.ORGANISATION_TABLE.fullmatch(str(t)) for t in scoped):   # schema scenario, read only in the organisation-scoped form
        gaps.append("organisation-scoped reads outside scenario")
    if not op.get("description"):
        gaps.append("no description in the contract")
    if not route.endpoint.__module__.startswith("dt.api.routes."):
        gaps.append("not in a feature router")
    return tuple(gaps)


# The routes served before the convention, with what each misses: none is left. A new route uses api.route and is not added here.
KNOWN_GAPS = {}


def test_every_route_holds_the_shape_or_is_a_known_gap():
    app = api.create_app(FixtureStore())
    routes = [r for r in app.routes if hasattr(r, "methods") and r.path not in api.OPEN_PATHS]
    assert len(routes) >= 30
    found = {r.path: gaps for r in routes if (gaps := _gaps(r))}
    assert found == KNOWN_GAPS


def test_the_route_helper_gives_a_route_that_holds_the_shape_and_refuses_the_rest():
    from fastapi import APIRouter

    router = APIRouter()

    @router.get("/v1/example", **api.route("area_hourly", ("pub.station", "metadata.build_info")))
    def example():
        """An example."""

    made = router.routes[0]
    assert made.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: ["pub.station", "metadata.build_info"]} and made.response_model is None
    assert _gaps(made) == ("no description in the contract", "not in a feature router")   # the contract entry and the feature module are the author's
    for grain, reads in (("hourly", ["pub.station"]), ("area_hourly", []), ("area_hourly", ["station"]), ("area_hourly", ["validation.truth"]),
                         ("area_hourly", ["pub.station; drop"]), ("area_hourly", ["pub_internal.finding"])):
        with pytest.raises(ValueError):
            api.route(grain, reads)
    # what the internal view reads beyond the member's is pub_internal and nothing else; a generated file is a path from the repository root
    both = api.route("area_hourly", ["pub.finding"], internal_reads=["pub_internal.finding"])["openapi_extra"]
    assert both == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: ["pub.finding"], api.READS_INTERNAL_KEY: ["pub_internal.finding"]}
    assert api.route("area_hourly", [], files=["dt/api/register_sources.json"])["openapi_extra"][api.READS_FILES_KEY] == ["dt/api/register_sources.json"]
    for internal, files in ((["pub.finding"], ()), (["validation.truth"], ()), ((), ["../secrets.json"]), ((), ["/etc/passwd"]), ((), ["dt/api"])):
        with pytest.raises(ValueError):
            api.route("area_hourly", ["pub.station"], internal_reads=internal, files=files)


def _all_parameters(spec):
    return [(path, method, p) for path, item in spec["paths"].items() for method in item for p in api.contract_parameters(spec, path, method)]


def test_every_contract_parameter_is_bounded_and_a_register_key_is_the_scenario_engines():
    """ASVS 5.0 V2.2.1 (#1672): every path and query parameter has an enum, a range, a boolean type, or a maxLength and a pattern."""
    from pddt_scenarios import limits

    found = _all_parameters(SPEC)
    assert len(found) >= 90 and not [(path, p["name"]) for path, _, p in found if not api.is_bounded(SPEC, p["schema"])]
    key = SPEC["components"]["schemas"]["StationKey"]
    assert (key["pattern"], key["maxLength"]) == (limits.STATION_ID_PATTERN, limits.STATION_ID_MAX)
    keys = [p for path, _, p in found if p["name"] == "key"]
    assert len(keys) >= 9 and all(p["schema"] == {"$ref": "#/components/schemas/StationKey"} for p in keys)


def test_a_parameter_whose_bound_is_removed_stops_startup():
    import copy

    app = api.create_app(FixtureStore())
    api.check_routes(app, spec=SPEC)
    for where, drop in ((("components", "schemas", "StationKey"), "pattern"), (("components", "schemas", "EstimateRunId"), "maxLength"),
                        (("components", "schemas", "HeadroomKind"), "enum")):
        broken = copy.deepcopy(SPEC)
        node = broken
        for k in where:
            node = node[k]
        del node[drop]
        with pytest.raises(RuntimeError, match="no bound"):
            api.check_routes(app, spec=broken)
    frames = copy.deepcopy(SPEC)
    del next(p for p in frames["paths"]["/v1/frames"]["get"]["parameters"] if p.get("name") == "hour")["schema"]["maximum"]
    with pytest.raises(RuntimeError, match="/v1/frames hour"):
        api.check_routes(app, spec=frames)


def test_each_declared_file_exists_in_the_repository():
    app = api.create_app(FixtureStore())
    files = [f for r in app.routes for f in (getattr(r, "openapi_extra", None) or {}).get(api.READS_FILES_KEY, [])]
    assert files and all((REPO / f).is_file() for f in files), files
