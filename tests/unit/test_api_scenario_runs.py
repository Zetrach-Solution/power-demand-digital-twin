"""The scenario run routes: the status, GET /v1/scenarios/runs/{run_id} (#1123, slice 1b-read), the submit, POST /v1/scenarios/runs (#1303), and the
organisation the token names.

Tokens are signed here with a test key and verified by the real resolver (dt/api/tokens.py); the store is a fake `ScenarioRuns` that hides another
organisation's run as row-level security does, or the real one with no DSN; Airflow is a fake of its REST API behind the real `DagRuns`. No database,
no Keycloak, no Airflow, no container.
"""

import asyncio
import csv
import datetime
import hashlib
import json
import math
import pathlib
import subprocess
import sys
import tomllib
import uuid

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import Z1, FixtureStore, assert_security_headers, call  # noqa: E402
from test_api_station_list_export import AREA_ORDER, HIDDEN, STATIONS  # noqa: E402
from test_api_station_list_export import Fake as ListDb  # noqa: E402
from test_api_tokens import ISSUER, key_for  # noqa: E402
from test_api_tokens import make as token  # noqa: E402

from dt import disclosure  # noqa: E402
from dt.api import app as api  # noqa: E402
from dt.api import (
    dag_runs,  # noqa: E402
    export,  # noqa: E402
    scenario_export,  # noqa: E402
    tokens,  # noqa: E402
)
from dt.api import store as pubstore  # noqa: E402
from dt.api.routes import scenarios  # noqa: E402
from dt.api.routes.scenarios import NOT_READY as NOT_READY_BODY  # noqa: E402
from dt.core import disclosure_rules  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import product_text  # noqa: E402
from pddt_scenarios.limits import MODIFICATIONS_MAX, RUN_COST_MAX, SPEC_JSON_BYTES_MAX  # noqa: E402
from pddt_scenarios.limits import PARAMETER_NAME_PATTERN as NAME_PATTERN  # noqa: E402
from pddt_scenarios.spec import PUBLISHED_WEATHER_YEAR, ScenarioSpec, model_name_of, spec_hash  # noqa: E402

PATH = "/v1/scenarios/runs/{run_id}"
ORG, OTHER = "org-a", "org-b"
MINE, THEIRS, UNKNOWN, DONE, THEIRS_DONE = (str(uuid.UUID(int=n)) for n in (1, 2, 3, 4, 5))
KPI_ROWS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (("A/1", "curtailed_kwh", 3.5), ("A/1", "reverse_flow_hours", 12.0),
                                                                    ("A/1", "storage_hint.energy_kwh", 80.0), ("A/1", "storage_hint.power_kw", 20.0),
                                                                    ("A/2", "curtailed_kwh", 0.0), ("B/1", "peak_kw", 41.25), ("B/1", "x", -1.0))]
HOURLY_ROWS = [{"hour": h, "net_flow_kw": 5000.0 + h, "demand_kw": 5000.0, "pv_kw": -0.5 * h} for h in range(8760)]
EXPORT_SPEC = {"base_case": {"model_name": "estimate", "alias": "champion", "weather_year": 2024},
               "modifications": [{"type": "add_load", "station_id": "A/1", "size_kw": 5000.0, "profile": "flat"}]}
WHEN = datetime.datetime(2026, 12, 15, 1, 2, 3, 4, tzinfo=datetime.UTC)
LATER = datetime.datetime(2026, 12, 15, 10, 2, 3, tzinfo=datetime.timezone(datetime.timedelta(hours=9)))  # 01:02:03Z, written in JST
RESOLVE = tokens.resolver(tokens.Verifier(ISSUER, key_for))


class FakeRuns:
    """`ScenarioRuns.status` over rows in memory: a run of another organisation reads as None, as row-level security makes it."""

    def __init__(self):
        self.rows = {
            MINE: {"run_id": uuid.UUID(MINE), "organisation": ORG, "status": "running", "spec_hash": "h1", "created_at": WHEN, "updated_at": LATER},
            THEIRS: {"run_id": uuid.UUID(THEIRS), "organisation": OTHER, "status": "queued", "spec_hash": "h2", "created_at": WHEN, "updated_at": WHEN},
            DONE: {"run_id": uuid.UUID(DONE), "organisation": ORG, "status": "succeeded", "spec_hash": "h3", "created_at": WHEN, "updated_at": WHEN},
            THEIRS_DONE: {"run_id": uuid.UUID(THEIRS_DONE), "organisation": OTHER, "status": "succeeded", "spec_hash": "h4", "created_at": WHEN,
                          "updated_at": WHEN},
        }
        self.kpi_rows = {DONE: KPI_ROWS, THEIRS_DONE: KPI_ROWS[:1]}
        self.specs = {DONE: EXPORT_SPEC, THEIRS_DONE: EXPORT_SPEC}
        self.hourly_rows = {DONE: {"A/1": HOURLY_ROWS}, THEIRS_DONE: {"A/1": HOURLY_ROWS}}
        self.subjects = {}  # run id: the subject that submitted it; "u1", the tokens' default, when not named
        self.names = {}  # run id: its display name (#1727)
        self.calls = []

    def status(self, organisation, run_id):
        self.calls.append((organisation, run_id))
        try:
            key = str(uuid.UUID(run_id))
        except ValueError:
            return None
        row = self.rows.get(key)
        if not row or row["organisation"] != organisation:
            return None
        spec = self.specs.get(key) or {}  # the columns SCENARIO_READ takes from spec_json, as JSON text the way the driver may hand them over
        return {**{k: v for k, v in row.items() if k != "organisation"}, "display_name": self.names.get(key), "subject": self.subjects.get(key, "u1"),
                "modifications": json.dumps(spec["modifications"]) if "modifications" in spec else None, "base_case": spec.get("base_case")}

    def rename(self, organisation, subject, run_id, display_name):
        """`ScenarioRuns.rename`: the subject's own run of the organisation, named; NOT_OWNER for a colleague's; None for any other, as RLS makes it."""
        self.calls.append((organisation, subject, run_id, display_name))
        row = self.status(organisation, run_id)
        if row is None:
            return None
        if self.subjects.get(str(row["run_id"]), "u1") != subject:
            return pubstore.NOT_OWNER
        self.names[str(row["run_id"])] = display_name
        return self.status(organisation, run_id)

    def kpis(self, organisation, run_id, limit, after=("", "")):
        """`ScenarioRuns.kpis`: the status row, and a succeeded run's rows after the keyset, in order, `limit` at most."""
        row = self.status(organisation, run_id)
        if row is None:
            return None
        if row["status"] != "succeeded":
            return row, []
        rows = sorted(self.kpi_rows.get(str(row["run_id"]), []), key=lambda r: (r["station_id"], r["kpi"]))
        return row, [r for r in rows if (r["station_id"], r["kpi"]) > after][:limit]

    def hourly(self, organisation, run_id, station_id):
        """`ScenarioRuns.hourly`: the status row, a succeeded run's hours at the station (None: every station's, by station and hour), and whether the
        run has any hour served."""
        self.calls.append((organisation, run_id, station_id))
        row = self.status(organisation, run_id)
        if row is None:
            return None
        if row["status"] != "succeeded":
            return row, [], False
        held = self.hourly_rows.get(str(row["run_id"]), {})
        if station_id is None:
            return row, [{"station_id": s, **r} for s in sorted(held) for r in held[s]], bool(held)
        return row, held.get(station_id, []), bool(held)

    def spec(self, organisation, run_id):
        """`ScenarioRuns.spec`: the run's spec_json, hidden as the status hides the run."""
        row = self.status(organisation, run_id)
        return None if row is None else self.specs.get(str(row["run_id"]))

    def list(self, organisation, subject, limit, after=None):
        """`ScenarioRuns.list`: the subject's runs of the organisation (row-level security), newest first after the keyset, with every column the
        table holds, so the route is seen to pick its fields."""
        self.calls.append((organisation, subject))
        rows = sorted((r for r in self.rows.values() if r["organisation"] == organisation and self.subjects.get(str(r["run_id"]), "u1") == subject),
                      key=lambda r: (r["created_at"], r["run_id"]), reverse=True)
        rows = [r for r in rows if after is None or (r["created_at"], r["run_id"]) < after][:limit]
        return [{**r, "subject": subject, "dag_run_id": "scenario__x", "error": "boom", "display_name": self.names.get(str(r["run_id"])),
                 "modifications": (self.specs.get(str(r["run_id"])) or {}).get("modifications"),
                 "base_case": (self.specs.get(str(r["run_id"])) or {}).get("base_case")} for r in rows]


def make_app(runs=None, log=None, factory=None):
    runs = FakeRuns() if runs is None and factory is None else runs
    return api.create_app(FixtureStore(), resolve=RESOLVE, log=log, scenario_runs=factory or (lambda: runs))


def bearer(organization=..., audience="partner", sub="u1"):
    claims = {"audience": audience, "sub": sub}
    if organization is not ...:
        claims["organization"] = organization
    return {"authorization": f"Bearer {token(claims)}"}


def get(app, run_id, method="GET", **claims):
    return call(app, PATH.format(run_id=run_id), method=method, headers=bearer(**({"organization": [ORG]} | claims)))


def answered(got):
    """An answer's body and headers to compare byte for byte: all but the X-Request-ID, which is new on every request (#1792)."""
    return got["body"], tuple(sorted((k, v) for k, v in got["headers"].items() if k != b"x-request-id"))


# ---- the claim -----------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "claim, want",
    [
        ([ORG], ORG),                                                   # the mapper's default: the aliases
        ({ORG: {"id": "0f3c-uuid"}}, ORG),                               # with the organisation id: a map keyed by alias
        ({ORG: {"region": ["kanto"]}}, ORG),                             # with the organisation's attributes
        ([], None), ({}, None),                                         # none
        ([ORG, OTHER], None), ({ORG: {}, OTHER: {}}, None), ([ORG, ORG], None),  # more than one
        (ORG, None), (None, None), (7, None), ([7], None), ([""], None), ([" org-a"], None), (["org\na"], None), (["x" * 256], None),
    ],
)
def test_the_claim_parser_reads_both_shapes_and_takes_exactly_one_organisation(claim, want):
    assert tokens.organisation_from_claims({"organization": claim}) == want


def test_the_resolver_sets_the_organisation_of_a_verified_token_only():
    def resolved(token_text):
        scope = {"type": "http", "headers": [(b"authorization", f"Bearer {token_text}".encode())]}
        return RESOLVE(scope), scope

    name, scope = resolved(token({"organization": [ORG]}))
    assert name == "partner" and scope["organisation"] == ORG and scope["subject"] == "u1"
    assert resolved(token({}))[1]["organisation"] is None                                         # no claim
    assert resolved(token({"organization": [ORG], "audience": "public"}))[1]["organisation"] is None   # no valid audience
    assert resolved(token({"organization": [ORG], "aud": ["account"]}))[1]["organisation"] is None     # not a token for this API


# ---- the route -----------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("audience", ["partner", "authenticated", "internal"])
def test_a_member_reads_their_own_run_as_the_list_names_it_never_stored(audience):
    got = get(make_app(), MINE, audience=audience)
    assert got["status"] == 200 and got["headers"][b"cache-control"] == b"no-store"
    assert json.loads(got["body"]) == {
        "run_id": MINE, "status": "running", "spec_hash": "h1",
        "created_at": "2026-12-15T01:02:03.000004Z", "updated_at": "2026-12-15T01:02:03.000000Z",
        "modifications": [], "base_case": None,                      # a spec that names neither
        "display_name": None,                                        # a run its member has not named (#1727)
        "base_case_current": None, "base_built_on": None,            # no build recorded (#1742)
        "own": True,                                                 # the caller's own run (#2091)
    }


@pytest.mark.parametrize("sub", ["u1", "u2"])
def test_the_status_answers_a_runs_project_to_its_member_and_to_a_colleague_as_the_list_does(sub):
    """#1726: the run's modifications and base case, for the member who submitted it and for a colleague of the organisation whose list does not hold it
    (a re-submit of the same spec answers the organisation's run); another organisation's run is the one 404, byte for byte."""
    runs = FakeRuns()
    app = make_app(runs)
    got = get(app, DONE, sub=sub)
    assert got["status"] == 200
    answer = json.loads(got["body"])
    assert answer["modifications"] == EXPORT_SPEC["modifications"] and answer["base_case"] == EXPORT_SPEC["base_case"]
    listed = call(app, "/v1/scenarios/runs", headers=bearer(organization=[ORG], sub="u1"))
    assert answer["own"] is (sub == "u1")                                                # a colleague's run is not theirs (#2091)
    assert {**answer, "own": True} in json.loads(listed["body"])["runs"]                    # one representation of a run
    if sub == "u2":
        theirs = call(app, "/v1/scenarios/runs", headers=bearer(organization=[ORG], sub="u2"))
        assert json.loads(theirs["body"])["runs"] == []                                     # the list keeps its subject filter
    other, unknown = get(app, THEIRS_DONE, sub=sub), get(app, UNKNOWN, sub=sub)
    assert other["status"] == 404 and answered(other) == answered(unknown)


def test_another_organisations_run_an_unknown_run_and_a_malformed_id_answer_the_same_bytes():
    runs = FakeRuns()
    app = make_app(runs)
    answers = [get(app, run_id) for run_id in (THEIRS, UNKNOWN, "not-a-uuid", "1")]
    assert {a["status"] for a in answers} == {404}
    assert len({answered(a) for a in answers}) == 1
    assert json.loads(answers[0]["body"]) == {"code": "not-found", "message": "not found"}
    assert {o for o, _ in runs.calls} == {ORG}                          # asked as the token's organisation, and nothing else
    assert get(app, THEIRS, organization=[OTHER])["status"] == 200     # the run is there, for its own organisation


def test_the_status_says_whether_the_run_is_the_callers_own_and_never_whose_it_is(audit):
    """#2091, share by link within the organisation: the member's own run is own, a colleague's of the same organisation is not, another organisation's
    run is still the one 404; no answer of the status, the list or the rename carries the subject."""
    runs = FakeRuns()
    runs.subjects[DONE] = "u2"
    app = make_app(runs)
    mine, colleague = get(app, MINE, sub="u1"), get(app, DONE, sub="u1")
    assert json.loads(mine["body"])["own"] is True and json.loads(colleague["body"])["own"] is False
    assert json.loads(get(app, DONE, sub="u2")["body"])["own"] is True                       # the colleague who ran it
    other, unknown = get(app, THEIRS_DONE, sub="u1"), get(app, UNKNOWN, sub="u1")
    assert other["status"] == 404 and answered(other) == answered(unknown)
    listed = call(app, "/v1/scenarios/runs", headers=bearer(organization=[ORG], sub="u2"))
    status, renamed = rename(app, DONE, {"display_name": "x"}, sub="u2")
    answers = [json.loads(a["body"]) for a in (mine, colleague)] + json.loads(listed["body"])["runs"] + [renamed]
    assert status == 200 and len(answers) == 4 and all("subject" not in a for a in answers)
    assert [a["own"] for a in answers[2:]] == [True, True]                                   # the list and the rename hold the caller's own runs


def test_the_organisation_comes_from_the_token_never_from_a_header_or_a_parameter():
    runs = FakeRuns()
    app = make_app(runs)
    headers = bearer(organization=[ORG]) | {"x-organisation": OTHER, "organization": OTHER}
    got = call(app, PATH.format(run_id=THEIRS), headers=headers)
    assert got["status"] == 404 and runs.calls == [(ORG, THEIRS)]
    named = call(app, PATH.format(run_id=THEIRS), headers=headers, query=f"organisation={OTHER}&organization={OTHER}")
    assert named["status"] == 400 and runs.calls == [(ORG, THEIRS)]        # a parameter the contract does not declare never reaches the store (#1672)


@pytest.mark.parametrize("organization", [..., [], {}, [ORG, OTHER], {ORG: {}, OTHER: {}}])
def test_a_token_with_no_organisation_or_two_is_403_and_the_store_is_never_asked(organization):
    runs = FakeRuns()
    got = get(make_app(runs), MINE, organization=organization)
    assert got["status"] == 403 and json.loads(got["body"])["refusedBy"] == "organisation"
    assert runs.calls == []


def test_no_token_is_401_as_on_every_other_data_route():
    app = make_app()
    assert call(app, PATH.format(run_id=MINE))["status"] == 401
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 401


def test_without_the_dsn_the_route_is_503_and_a_data_route_still_answers_200():
    for factory in (None, lambda: pubstore.ScenarioRuns(env={})):
        app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=factory)
        got = get(app, MINE)
        assert got["status"] == 503 and json.loads(got["body"]) == {"code": "unavailable", "message": "unavailable"}
        data = call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse", headers=bearer())
        assert data["status"] == 200


def test_a_dsn_of_another_role_is_503():
    class Conn:
        def execute(self, sql, params=()):
            return self

        def fetchall(self):
            return [{"who": "pub_api_ro"}]

        def close(self):
            pass

    runs = pubstore.ScenarioRuns(env={pubstore.SCENARIO_ENV: "postgresql://x"}, connect=lambda dsn: Conn())
    assert get(make_app(runs), MINE)["status"] == 503


def test_the_store_is_made_on_the_first_request_of_this_route_and_once():
    made = []

    def factory():
        made.append(1)
        return FakeRuns()

    app = make_app(factory=factory)
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse", headers=bearer())["status"] == 200 and made == []
    assert get(app, MINE)["status"] == 200 and get(app, MINE)["status"] == 200 and made == [1]


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_writing_methods_on_a_run_but_the_rename_are_405(method):
    runs = FakeRuns()
    got = get(make_app(runs), MINE, method=method)
    assert got["status"] == 405 and got["headers"][b"allow"] == b"GET, HEAD" and runs.calls == []


def test_the_access_log_records_the_read_with_its_subject():
    seen = []
    app = make_app(log=seen.append)
    get(app, MINE, sub="pseudonym-7")
    get(app, THEIRS, sub="pseudonym-7")
    get(app, MINE, organization=[], sub="pseudonym-8")
    get(app, UNKNOWN, sub="pseudonym-7")
    rows = [{k: e[k] for k in ("audience", "method", "path", "status", "refusal", "subject")} for e in seen]
    assert rows == [
        {"audience": "partner", "method": "GET", "path": PATH.format(run_id=MINE), "status": 200, "refusal": None, "subject": "pseudonym-7"},
        {"audience": "partner", "method": "GET", "path": PATH.format(run_id=THEIRS), "status": 404, "refusal": "run-not-found", "subject": "pseudonym-7"},
        {"audience": "partner", "method": "GET", "path": PATH.format(run_id=MINE), "status": 403, "refusal": "refused:no-organisation",
         "subject": "pseudonym-8"},
        {"audience": "partner", "method": "GET", "path": PATH.format(run_id=UNKNOWN), "status": 404, "refusal": "run-not-found", "subject": "pseudonym-7"},
    ]  # another organisation's run and an unknown one: the same row, as they are the same answer


def test_a_station_the_run_does_not_hold_is_a_404_not_found_and_the_run_is_named():
    seen = []
    app = make_app(log=seen.append)
    for run_id in (DONE, THEIRS_DONE):
        call(app, f"{PATH.format(run_id=run_id)}/stations/Z/9/hourly", headers=bearer(organization=[ORG]))
    assert [(e["status"], e["refusal"]) for e in seen] == [(404, "not-found"), (404, "run-not-found")]


# ---- the declaration -----------------------------------------------------------------------------------------------------------------------------
def test_the_route_declares_its_organisation_scoped_read_and_the_newest_build_it_compares_with():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == PATH)
    assert route.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: ["metadata.build_info", "metadata.build_definition"],
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_run"]}
    assert scenarios.BASE_READS == ["metadata.build_info", "metadata.build_definition"]


def test_schema_scenario_is_declared_only_in_its_organisation_scoped_form():
    assert api.route("area_hourly", [], organisation_reads=["scenario.scenario_run"])["openapi_extra"][api.READS_ORGANISATION_KEY] == ["scenario.scenario_run"]
    for reads, internal, files, scoped in (
        (["scenario.scenario_run"], (), (), ()),
        (["pub.station"], ["scenario.scenario_run"], (), ()),
        (["pub.station"], (), ["scenario.runs"], ()),
        ([], (), (), ["pub.station"]),
        ([], (), (), ["scenario.scenario_run; drop"]),
    ):
        with pytest.raises(ValueError):
            api.route("area_hourly", reads, internal_reads=internal, files=files, organisation_reads=scoped)


@pytest.mark.parametrize(
    "extra",
    [
        {api.READS_KEY: ["scenario.scenario_run"]},
        {api.READS_INTERNAL_KEY: ["scenario.scenario_run"]},
        {api.READS_FILES_KEY: ["scenario.runs"]},
        {api.READS_ORGANISATION_KEY: ["pub.station"]},
        {api.READS_ORGANISATION_KEY: ["scenario.scenario_run"], api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.station"]},
        {api.READS_ORGANISATION_KEY: ["scenario.scenario_run"], api.MEDIA_KEY: "bytes"},      # a byte route still names its member-safe reads
    ],
)
def test_check_routes_refuses_schema_scenario_outside_the_organisation_scope(extra):
    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/v1/x", openapi_extra={api.GRAIN_KEY: "area_hourly", **extra})
    def x():
        return {}

    with pytest.raises(RuntimeError):
        api.check_routes(app)


def test_the_methods_stay_read_only_but_the_write_routes():
    assert api.ALLOWED_METHODS == ("GET", "HEAD")
    assert api.WRITE_ROUTES == frozenset({("POST", "/v1/scenarios/runs"), ("PATCH", "/v1/scenarios/runs/{run_id}"),
                                          ("POST", "/v1/scenarios/runs/{run_id}:cancel"), ("POST", "/v1/session/backchannel-logout")})
    assert ("POST", scenarios.CANCEL_PATH) not in api.WRITE_MEDIA_TYPES                   # the cancel takes no body (#2189)
    assert api.is_write_route("POST", f"{PATH.format(run_id=MINE)}:cancel") and not api.is_write_route("PUT", f"{PATH.format(run_id=MINE)}:cancel")
    assert not api.is_write_route("POST", f"{PATH.format(run_id=MINE)}/kpis:cancel") and not api.is_write_route("POST", f"{PATH.format(run_id=MINE)}:cancelled")
    assert api.is_write_route("PATCH", PATH.format(run_id=MINE)) and api.is_write_route("PATCH", "/v1/scenarios/runs/x")
    for method, path in (("PATCH", "/v1/scenarios/runs"), ("PATCH", f"{PATH.format(run_id=MINE)}/kpis"), ("PATCH", "/v1/scenarios/runs/"),
                         ("PUT", PATH.format(run_id=MINE)), ("POST", PATH.format(run_id=MINE)), ("PATCH", "/v1/stations/x")):
        assert not api.is_write_route(method, path), (method, path)                      # one segment, that path, that method


# ---- the rename: PATCH /v1/scenarios/runs/{run_id} (#1727) ---------------------------------------------------------------------------------------
NAME = "Storage 2 h at the east bank"


def rename(app, run_id, body, **claims):
    got = post(app, body, path=PATH.format(run_id=run_id), method="PATCH", **claims)
    return got["status"], json.loads(got["body"])


def test_a_member_names_their_own_run_and_the_status_and_the_list_answer_it(audit):
    runs = FakeRuns()
    app = make_app(runs)
    status, body = rename(app, DONE, {"display_name": f"  {NAME}\t"})
    assert status == 200 and body["display_name"] == NAME and body["run_id"] == DONE                # surrounding whitespace stripped
    assert body == json.loads(get(app, DONE)["body"]) and body in json.loads(call(app, "/v1/scenarios/runs", headers=bearer(organization=[ORG]))["body"])["runs"]
    assert runs.calls[0] == (ORG, "u1", DONE, NAME)                                                 # the token's organisation and subject
    assert rename(app, DONE, {"display_name": "  "}) == (200, {**body, "display_name": None})        # an empty name is stored as null
    assert rename(app, DONE, {"display_name": None})[1]["display_name"] is None
    assert [line["decision"] for line in audit()] == ["renamed", "cleared", "cleared"]
    assert all(line["run_id"] == DONE and line["spec_hash"] is None for line in audit())
    assert rename(app, DONE, {"display_name": "x" * 80})[0] == 200                                   # the column's bound, in characters
    assert rename(app, DONE, {"display_name": (chr(0x8A66) + chr(0x7B97)) * 40})[0] == 200  # a Japanese name of 80 characters
    patched = post(app, {"display_name": NAME}, path=PATH.format(run_id=DONE), method="PATCH")
    assert patched["status"] == 200
    assert_security_headers(patched, "PATCH 200")


def test_a_run_that_is_not_the_members_own_is_the_one_404(audit):
    runs = FakeRuns()
    runs.subjects[MINE] = "u2"
    seen = []
    app = make_app(runs, log=seen.append)
    answers = [post(app, {"display_name": NAME}, path=PATH.format(run_id=run_id), method="PATCH") for run_id in (MINE, THEIRS, UNKNOWN, "not-a-uuid")]
    assert json.loads(answers[0]["body"]) == {"code": "not-found", "message": "not found"}        # a colleague's, another organisation's, none, malformed
    same = [(a["status"], a["body"], [h for h in a["raw"] if h[0].lower() != b"x-request-id"]) for a in answers]
    assert same == [same[0]] * 4 and same[0][0] == 404                                              # one answer, byte for byte, but its request id
    assert runs.names == {} and [line["decision"] for line in audit()] == ["not-owner", "not-found", "not-found"]
    assert [e["refusal"] for e in seen] == ["run-not-owned", "run-not-found", "run-not-found", "run-not-found"]   # OWASP authz_fail, ASVS V16.3.2
    assert [c[2] for c in runs.calls if len(c) == 4] == [MINE, THEIRS, UNKNOWN]                     # a malformed id: the contract's 404 before the route


@pytest.mark.parametrize("body", [
    {"display_name": "x" * 81}, {"display_name": "a\nb"}, {"display_name": "a\u0007"}, {"display_name": "a\u0085b"},
    {"display_name": NAME, "spec": {}}, {}, {"name": NAME}, {"display_name": 7}, {"display_name": ["x"]}, [NAME], NAME, None,
    b"{", b"\xff", b"{\"display_name\": \"" + b"x" * 2000 + b"\"}", b'{"display_name": "a", "display_name": "b"}',
])
def test_a_body_that_is_not_a_valid_display_name_is_422_and_the_store_is_never_asked(body, audit):
    runs = FakeRuns()
    status, answer = rename(make_app(runs), DONE, body)
    assert status == 422 and answer == {"code": "invalid", "message": "the body is not a valid display name"}
    assert runs.calls == [] and [line["decision"] for line in audit()] == ["invalid"]


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_a_rename_without_one_organisation_is_403_and_the_store_is_never_asked(organization, audit):
    runs = FakeRuns()
    assert rename(make_app(runs), DONE, {"display_name": NAME}, organization=organization)[0] == 403
    assert runs.calls == [] and [line["decision"] for line in audit()] == ["no-organisation"]


def test_no_audit_line_holds_the_name_and_without_an_audit_location_nothing_is_written(audit, monkeypatch):
    runs = FakeRuns()
    app = make_app(runs)
    for run_id, body in ((DONE, {"display_name": NAME}), (UNKNOWN, {"display_name": NAME}), (DONE, {"display_name": NAME + "\n"})):
        rename(app, run_id, body)
    lines = audit()
    assert len(lines) == 3 and not [line for line in lines if "Storage" in json.dumps(line, ensure_ascii=False)]
    monkeypatch.delenv(disclosure.AUDIT_ENV)
    monkeypatch.setattr(disclosure, "audit_problem", lambda: "no audit location")
    assert rename(app, DONE, {"display_name": "other"})[0] == 503 and runs.names[DONE] == NAME


def test_the_rename_declares_its_organisation_scoped_write_and_a_store_that_fails_is_503(audit):
    route = next(r for r in make_app().routes if getattr(r, "path", "") == PATH and "PATCH" in r.methods)
    assert route.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: [], api.WRITES_ORGANISATION_KEY: ["scenario.scenario_run"]}
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert rename(app, DONE, {"display_name": NAME})[0] == 503 and [line["decision"] for line in audit()] == ["unavailable"]


# ---- the KPIs: GET /v1/scenarios/runs/{run_id}/kpis (#1410) --------------------------------------------------------------------------------------
KPIS = "/v1/scenarios/runs/{run_id}/kpis"


def kpis(app, run_id, query="", **claims):
    got = call(app, KPIS.format(run_id=run_id), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
    return got["status"], json.loads(got["body"]) if got["body"] else None


def test_a_succeeded_run_of_the_callers_answers_its_rows_in_order():
    status, body = kpis(make_app(), DONE)
    assert status == 200 and body == {"run_id": DONE, "spec_hash": "h3", "rows": KPI_ROWS, "limit": 1000, "truncated": False, "next": None}


def test_pages_return_every_row_once_in_order_and_the_last_has_no_next():
    app, seen, query = make_app(), [], "limit=2"
    while True:
        status, body = kpis(app, DONE, query=query)
        assert status == 200 and body["limit"] == 2 and len(body["rows"]) <= 2
        seen += body["rows"]
        if not body["truncated"]:
            assert body["next"] is None
            break
        query = f"limit=2&cursor={body['next']}"
    assert seen == KPI_ROWS
    assert kpis(app, DONE, query="limit=7")[1]["truncated"] is False and kpis(app, DONE, query="limit=6")[1]["truncated"] is True


def test_another_organisations_run_an_unknown_run_and_a_malformed_id_answer_the_status_routes_one_404():
    runs = FakeRuns()
    app = make_app(runs)
    answers = [call(app, KPIS.format(run_id=r), headers=bearer(organization=[ORG])) for r in (THEIRS_DONE, THEIRS, UNKNOWN, "not-a-uuid")]
    answers.append(get(app, UNKNOWN))
    assert {a["status"] for a in answers} == {404} and len({answered(a) for a in answers}) == 1
    assert {o for o, _ in runs.calls} == {ORG}
    assert kpis(app, THEIRS_DONE, organization=[OTHER])[0] == 200                       # there, for its own organisation


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_a_run_that_has_not_succeeded_is_409_not_ready_with_its_status(status):
    runs = FakeRuns()
    runs.rows[MINE]["status"] = status
    assert kpis(make_app(runs), MINE) == (409, {"code": "not_ready", "message": "the run has not succeeded; poll its status route", "status": status})


@pytest.mark.parametrize("query", ["limit=0", "limit=5001", "limit=x", "limit=-1", "limit=1&limit=2", "cursor=abc", "cursor=WyJhIl0",
                                   "organisation=org-b", "cursor=" + "WyJhIiwgIiJd"])  # ["a"]; ["a", ""]
def test_a_bad_parameter_is_the_one_fixed_400_and_the_store_is_never_asked(query):
    runs = FakeRuns()
    assert kpis(make_app(runs), DONE, query=query) == (400, {"code": "bad-request", "message": "invalid request"}) and runs.calls == []
    assert kpis(make_app(runs), DONE, query="run_id=x")[0] == 400 and runs.calls == []      # the member rule on run_id answers first


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_the_kpis_need_one_organisation_and_an_unusable_store_is_503(organization):
    runs = FakeRuns()
    assert kpis(make_app(runs), DONE, organization=organization)[0] == 403 and runs.calls == []
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert kpis(app, DONE) == (503, {"code": "unavailable", "message": "unavailable"})


def test_the_kpi_route_declares_its_station_grain_and_organisation_scoped_read():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == KPIS)
    assert route.openapi_extra == {api.GRAIN_KEY: "station_summary", api.READS_KEY: [],
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_result_kpi"]}


# ---- one station's hours: GET /v1/scenarios/runs/{run_id}/stations/{key}/hourly (#1564) -----------------------------------------------------------
HOURLY = "/v1/scenarios/runs/{run_id}/stations/{key}/hourly"


def hourly(app, run_id, key="A/1", query="", **claims):   # the ASGI path is the decoded one: A%2F1 on the wire
    got = call(app, HOURLY.format(run_id=run_id, key=key), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
    return got["status"], json.loads(got["body"]) if got["body"] else None


def test_a_succeeded_runs_station_answers_its_three_series_in_hour_order():
    runs = FakeRuns()
    status, body = hourly(make_app(runs), DONE)
    assert status == 200 and set(body) == {"run_id", "spec_hash", "station_id", "net_flow_kw", "demand_kw", "pv_kw", "pv_curtailed_kw",
                                           "load_curtailed_kw", "operating_margin"}
    assert (body["run_id"], body["spec_hash"], body["station_id"]) == (DONE, "h3", "A/1") and runs.calls[0] == (ORG, DONE, "A/1")
    assert body["net_flow_kw"] == [r["net_flow_kw"] for r in HOURLY_ROWS] and len(body["demand_kw"]) == len(body["pv_kw"]) == 8760


def test_the_curtailment_profiles_are_served_in_hour_order_and_a_run_stored_before_them_answers_null():
    runs = FakeRuns()
    body = hourly(make_app(runs), DONE)[1]                                          # HOURLY_ROWS predate them: null, never zeros
    assert body["pv_curtailed_kw"] is None and body["load_curtailed_kw"] is None
    curtailed = [r | {"pv_curtailed_kw": float(h % 7), "load_curtailed_kw": 0.25 * h} for h, r in enumerate(HOURLY_ROWS)]
    runs.hourly_rows[DONE] = {"A/1": curtailed}
    status, body = hourly(make_app(runs), DONE)
    assert status == 200 and body["pv_curtailed_kw"] == [float(h % 7) for h in range(8760)]
    assert body["load_curtailed_kw"] == [0.25 * h for h in range(8760)]
    runs.hourly_rows[DONE] = {"A/1": [r | {"load_curtailed_kw": None} if r["hour"] == 9 else r for r in curtailed]}
    body = hourly(make_app(runs), DONE)[1]                                          # one null row: the whole series is null
    assert body["load_curtailed_kw"] is None and body["pv_curtailed_kw"] == [float(h % 7) for h in range(8760)]


def test_the_storage_operating_profile_is_read_but_the_json_hourly_answer_keeps_its_keys_and_values():
    """#1832: the projection reads storage_kw and storage_soc_kwh for the hourly file; the JSON route builds its keys explicitly and adds neither."""
    assert pubstore.SCENARIO_HOURLY_COLUMNS.endswith("load_curtailed_kw, storage_kw, storage_soc_kwh")
    runs = FakeRuns()
    before = hourly(make_app(runs), DONE)
    runs.hourly_rows[DONE] = {"A/1": [r | {"storage_kw": 1.0 - h % 3, "storage_soc_kwh": float(h % 5)} for h, r in enumerate(HOURLY_ROWS)]}
    assert hourly(make_app(runs), DONE) == before


def test_the_hourly_answer_carries_the_engines_operating_margin_read_from_its_module():
    """The web draws the margin from this field (#1571), so it is the engine's own constant, never a second copy."""
    from pddt_scenarios import base_case

    assert hourly(make_app(FakeRuns()), DONE)[1]["operating_margin"] == base_case.OPERATING_MARGIN


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_the_hours_of_a_run_that_has_not_succeeded_are_409_not_ready(status):
    runs = FakeRuns()
    runs.rows[MINE]["status"] = status
    assert hourly(make_app(runs), MINE) == (409, {**NOT_READY_BODY, "status": status})


def test_a_station_the_run_does_not_hold_is_the_one_404_and_a_run_over_the_bound_is_404_not_served():
    runs = FakeRuns()
    app = make_app(runs)
    answers = [call(app, HOURLY.format(run_id=r, key=k), headers=bearer(organization=[ORG]))
               for r, k in ((DONE, "B/1"), (THEIRS_DONE, "A/1"), (UNKNOWN, "A/1"), ("not-a-uuid", "A/1"))]
    assert {a["status"] for a in answers} == {404} and len({a["body"] for a in answers}) == 1 and json.loads(answers[0]["body"]) == scenarios.NOT_FOUND
    runs.hourly_rows[DONE] = {}                                                       # the run's hours were not served: none of its stations has one
    assert hourly(app, DONE) == (404, scenarios.NOT_SERVED) and scenarios.NOT_SERVED["code"] == "not_served"


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_the_hours_need_one_organisation_no_parameter_and_a_usable_store(organization):
    runs = FakeRuns()
    assert hourly(make_app(runs), DONE, organization=organization)[0] == 403 and runs.calls == []
    assert hourly(make_app(runs), DONE, query="limit=1") == (400, {"code": "bad-request", "message": "invalid request"}) and runs.calls == []
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert hourly(app, DONE) == (503, {"code": "unavailable", "message": "unavailable"})


def test_the_hourly_route_declares_the_series_grain_and_its_organisation_scoped_read():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == HOURLY.replace("{key}", "{key:path}"))
    assert route.openapi_extra == {api.GRAIN_KEY: "station_hourly", api.READS_KEY: [],
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_result_hourly"]}
    # bound parameters, no organisation WHERE: row-level security is the only organisation filter
    for sql in (pubstore.SCENARIO_HOURLY, pubstore.SCENARIO_HOURLY_SERVED):
        assert "organisation" not in sql and "%s" in sql and "'" not in sql
    # the route and the file read one projection (#1713)
    for sql in (pubstore.SCENARIO_HOURLY, pubstore.SCENARIO_HOURLY_ALL):
        assert pubstore.SCENARIO_HOURLY_COLUMNS in sql and all(c in sql for c in scenarios.CURTAILED)


# ---- my scenarios: GET /v1/scenarios/runs (#1478) -----------------------------------------------------------------------------------------------
def listed(app, query="", **claims):
    got = call(app, "/v1/scenarios/runs", headers=bearer(**({"organization": [ORG]} | claims)), query=query)
    return got["status"], json.loads(got["body"]) if got["body"] else None


def many_runs():
    """FakeRuns with seven more runs of u1 in ORG, three of them sharing one created_at, and one of another subject of ORG."""
    runs = FakeRuns()
    for n, hours in ((10, 1), (11, 2), (12, 2), (13, 2), (14, 3), (15, 4), (16, 5), (17, 9)):
        key = str(uuid.UUID(int=n))
        runs.rows[key] = {"run_id": uuid.UUID(key), "organisation": ORG, "status": "queued", "spec_hash": f"h{n}",
                          "created_at": WHEN + datetime.timedelta(hours=hours), "updated_at": WHEN}
    runs.subjects[str(uuid.UUID(int=17))] = "u2"
    return runs


def test_a_member_lists_their_own_runs_newest_first_with_the_project_and_nothing_else():
    status, body = listed(make_app())
    assert status == 200 and body["next_page_token"] is None
    assert [r["run_id"] for r in body["runs"]] == [DONE, MINE]                                # the same created_at: run_id descending
    assert body["runs"][0] == {"run_id": DONE, "status": "succeeded", "spec_hash": "h3", "created_at": "2026-12-15T01:02:03.000004Z",
                               "updated_at": "2026-12-15T01:02:03.000004Z", "modifications": EXPORT_SPEC["modifications"],
                               "base_case": EXPORT_SPEC["base_case"], "display_name": None, "base_case_current": None, "base_built_on": None,
                               "own": True}
    assert body["runs"][1]["modifications"] == [] and body["runs"][1]["base_case"] is None   # no spec held: no project, no base case, never an error
    for run in body["runs"]:
        assert "base_case" in run and not {"subject", "organisation", "dag_run_id", "error"} & set(run)


def test_every_listed_row_carries_its_base_case_whether_the_store_gives_it_as_json_text_or_an_object():
    runs = many_runs()
    texts = {str(uuid.UUID(int=n)): json.dumps(EXPORT_SPEC) for n in (10, 11)}
    runs.specs.update({k: json.loads(v) for k, v in texts.items()})
    listing = runs.list
    runs.list = lambda *a: [{**r, "base_case": json.dumps(r["base_case"])} if str(r["run_id"]) in texts else r for r in listing(*a)]
    body = listed(make_app(runs), "page_size=100")[1]
    assert len(body["runs"]) == 9
    for run in body["runs"]:
        want = EXPORT_SPEC["base_case"] if run["run_id"] in texts or run["run_id"] == DONE else None
        assert run["base_case"] == want, run["run_id"]
    assert scenarios.base_case_of({"base_case": "[]"}) is None and scenarios.base_case_of({}) is None   # not an object: null, never an error


def test_pages_list_every_run_once_in_order_when_runs_share_a_created_at_and_the_last_page_has_no_token():
    runs = many_runs()
    app, seen, query = make_app(runs), [], "page_size=2"
    while True:
        status, body = listed(app, query)
        assert status == 200 and len(body["runs"]) <= 2
        seen += [r["run_id"] for r in body["runs"]]
        if body["next_page_token"] is None:
            break
        query = f"page_size=2&page_token={body['next_page_token']}"
    mine = sorted((r for k, r in runs.rows.items() if r["organisation"] == ORG and runs.subjects.get(k, "u1") == "u1"),
                  key=lambda r: (r["created_at"], r["run_id"]), reverse=True)
    assert seen == [str(r["run_id"]) for r in mine] and len(seen) == len(set(seen)) == 9
    assert listed(app, "page_size=9")[1]["next_page_token"] is None and listed(app, "page_size=8")[1]["next_page_token"] is not None
    assert len(listed(app)[1]["runs"]) == 9                                                   # the default page holds them all


def test_another_subjects_run_and_another_organisations_run_are_not_listed():
    runs = many_runs()
    app = make_app(runs)
    ids = [r["run_id"] for r in listed(app, "page_size=100")[1]["runs"]]
    assert str(uuid.UUID(int=17)) not in ids and THEIRS not in ids and THEIRS_DONE not in ids
    assert [r["run_id"] for r in listed(app, sub="u2")[1]["runs"]] == [str(uuid.UUID(int=17))]
    assert [r["run_id"] for r in listed(app, organization=[OTHER])[1]["runs"]] == [THEIRS_DONE, THEIRS]
    assert set(runs.calls) == {(ORG, "u1"), (ORG, "u2"), (OTHER, "u1")}                     # the organisation and the subject are the token's


def test_the_subject_and_the_organisation_come_from_the_token_never_from_a_parameter():
    runs = FakeRuns()
    assert listed(make_app(runs), query="subject=u2")[0] == 400 and runs.calls == []
    got = call(make_app(runs), "/v1/scenarios/runs", headers=bearer(organization=[ORG]) | {"x-organisation": OTHER, "x-subject": "u2"})
    assert got["status"] == 200 and runs.calls == [(ORG, "u1")]


@pytest.mark.parametrize("query", ["page_size=0", "page_size=101", "page_size=x", "page_size=-1", "page_size=1&page_size=2", "page_size=%EF%BC%91",
                                   "page_token=abc", "page_token=WyJhIl0", "page_token=1&page_token=1", "limit=2", "cursor=x", "organisation=org-b",
                                   "page_token=" + scenarios.cursor_of("A/1", "kpi"),                                      # the KPI route's cursor
                                   "page_token=" + scenarios.page_token_of({"created_at": WHEN, "run_id": "not-a-uuid"}),
                                   "page_token=" + scenarios.page_token_of({"created_at": WHEN, "run_id": MINE}) + "%3D"])    # padded: not as given
def test_a_bad_parameter_or_page_token_is_the_one_fixed_400_and_the_store_is_never_asked(query):
    runs = FakeRuns()
    assert listed(make_app(runs), query=query) == (400, {"code": "bad-request", "message": "invalid request"}) and runs.calls == []


def test_a_page_token_names_the_keyset_of_the_last_row_and_reads_back_as_it():
    from starlette.datastructures import QueryParams

    token = scenarios.page_token_of({"created_at": LATER, "run_id": uuid.UUID(MINE)})   # written in JST, read back as the same instant in UTC
    assert "=" not in token and MINE not in token                                          # unpadded base64url: opaque to the client
    assert scenarios.runs_page(QueryParams(f"page_token={token}")) == (20, (WHEN.replace(microsecond=0), uuid.UUID(MINE)))
    assert scenarios.runs_page(QueryParams("")) == (20, None) and scenarios.runs_page(QueryParams("page_size=100")) == (100, None)


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_the_list_needs_one_organisation_and_an_unusable_store_is_503(organization):
    runs = FakeRuns()
    assert listed(make_app(runs), organization=organization)[0] == 403 and runs.calls == []
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert listed(app) == (503, {"code": "unavailable", "message": "unavailable"})


def test_the_list_route_declares_the_status_routes_grain_and_organisation_scoped_read():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == "/v1/scenarios/runs" and r.methods == {"GET"})
    assert route.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: scenarios.BASE_READS, api.READS_ORGANISATION_KEY: ["scenario.scenario_run"]}


# ---- the build a run was screened on (#1742) -------------------------------------------------------------------------------------------------------
class BuiltStore(FixtureStore):
    """The fixture store whose newest sealed build is b1, built 2026-12-20; b0, an earlier build, 2026-10-22. It counts the dates asked."""

    dates = {"b1": "2026-12-20", "b0": "2026-10-22"}

    def __init__(self):
        self.asked = []

    def built_on(self, run, view=None):
        self.asked.append(run)
        return self.dates.get(run)


def screened_runs():
    """FakeRuns whose DONE was screened on b0, MINE on b1, and ten more of u1 on b0, b1 or none."""
    runs = many_runs()
    runs.rows[DONE]["base_build"], runs.rows[MINE]["base_build"] = "b0", "b1"
    for n in (10, 11, 12):
        runs.rows[str(uuid.UUID(int=n))]["base_build"] = "b0"
    return runs


def test_the_status_says_whether_a_runs_base_case_is_current_and_the_date_of_the_build_it_read():
    runs, store = screened_runs(), BuiltStore()
    app = api.create_app(store, resolve=RESOLVE, scenario_runs=lambda: runs)
    done, mine, none = (json.loads(get(app, r)["body"]) for r in (DONE, MINE, str(uuid.UUID(int=13))))
    assert (done["base_case_current"], done["base_built_on"]) == (False, "2026-10-22")           # screened on an earlier build
    assert (mine["base_case_current"], mine["base_built_on"]) == (True, "2026-12-20")
    assert (none["base_case_current"], none["base_built_on"]) == (None, None)                    # none recorded: never guessed
    assert {"base_build"} & (set(done) | set(mine)) == set()


def test_the_list_carries_both_fields_and_reads_each_distinct_build_once_per_page():
    runs, store = screened_runs(), BuiltStore()
    app = api.create_app(store, resolve=RESOLVE, scenario_runs=lambda: runs)
    body = listed(app, "page_size=100")[1]
    states = {r["run_id"]: (r["base_case_current"], r["base_built_on"]) for r in body["runs"]}
    assert states[DONE] == states[str(uuid.UUID(int=10))] == (False, "2026-10-22") and states[MINE] == (True, "2026-12-20")
    assert states[str(uuid.UUID(int=14))] == (None, None)
    assert sorted(store.asked) == ["b0", "b1"]                                                   # once per distinct build of the page


def test_a_store_that_cannot_read_the_newest_build_answers_the_runs_with_their_base_case_not_known():
    class Down(BuiltStore):
        def version(self):
            raise OSError("no database")

    runs = screened_runs()
    got = get(api.create_app(Down(), resolve=RESOLVE, scenario_runs=lambda: runs), DONE)
    assert got["status"] == 200 and json.loads(got["body"])["base_case_current"] is None


def test_no_answer_or_header_holds_the_build_a_run_read(audit):
    runs, store = screened_runs(), BuiltStore()
    store.dates = {"b1": "2026-12-20", "build-0-secret": "2026-10-22"}
    runs.rows[DONE]["base_build"] = "build-0-secret"
    app = api.create_app(store, resolve=RESOLVE, scenario_runs=lambda: runs)
    one, listing = get(app, DONE), call(app, "/v1/scenarios/runs", headers=bearer(organization=[ORG]))
    texts = [got["body"] + b"".join(k + v for k, v in got["headers"].items()) for got in (one, listing)]
    code, body = rename(app, DONE, {"display_name": "x"})
    texts.append(json.dumps(body).encode())
    assert code == 200 and body["base_case_current"] is False and body["base_built_on"] == "2026-10-22"
    for text in texts:
        assert b"build-0-secret" not in text and b"base_build" not in text
    assert "build-0-secret" not in json.dumps(audit())


# ---- the result as a file: GET /v1/scenarios/runs/{run_id}/export (#1467) -----------------------------------------------------------------------
EXPORT = "/v1/scenarios/runs/{run_id}/export"
EXPORT_KPIS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
    ("A/1", "overload_hours_base", 2.0), ("A/1", "overload_hours", 5.0), ("A/1", "0.add_load.added_energy_kwh", 100.0),
    ("B/1", "overload_hours", 1.0), ("B/1", "overload_hours_base", 1.0), ("Z/9", "overload_hours", 3.0))]
# The run's assumption lines (#1897): the shared vectors, and the register the export routes read in these tests, the first case's two sources.
ASSUMPTION_CASES = json.loads((REPO / "tests" / "fixtures" / "scenario_assumption_cases.json").read_text(encoding="utf-8"))["cases"]
EXPORT_SOURCES = {"rows": ASSUMPTION_CASES[0]["sources"]}


def assumed(year):
    """The header's assumption lines of an en file whose run is on `year`, the operating margin and the two sources being the first case's."""
    assert ASSUMPTION_CASES[0]["margin"] == scenarios.OPERATING_MARGIN
    return [f"# Weather year: {year} (the published estimate)", *("# " + w for w in ASSUMPTION_CASES[0]["want"][1:])]


def unvintaged(text):
    """A file's lowered text without the published vintage row's own words, "dates of the files held": its "held" is plain English, never the
    held-back flag HIDDEN looks for. Every other word of the file is still read."""
    words = ASSUMPTION_CASES[0]["copy"][scenario_export.VINTAGE].split("{dates}")[0].split("{provides}. ")[1].lower()
    assert words == "dates of the files held: "
    return text.replace(words, "")


EXPORT_COPY = {"What-if, file, title": "What-if screening result, data as of {built}.", "What-if, file, project": "Project as entered: {kind} at {station}, {size} {unit}.",
               "What-if, file, spec": "Scenario spec {hash}.", "What-if, caveat": "A screening result on an estimate.", "What-if, unit, power": "kW",
               "What-if, kind, demand": "Added load", "What-if, kind, storage": "Storage", "What-if, kind, pv": "Added PV",
               "Footer, caveat": "Estimates by this project.", "Series export, terms": "For the member's own use.",
               "What-if, connection": "Connection", "What-if, connection, firm": "Firm", "What-if, connection, flexible": "Flexible",
               "What-if, connection, share": "Non-firm share (%)", scenario_export.FIRST_RUN: "First run {hash}.", scenario_export.SECOND_RUN: "Second run {hash}.",
               "What-if, dispatch": "Dispatch", **{row: f"dispatch {mode}" for mode, row in scenario_export.DISPATCH_ROW.items()},
               scenario_export.PRICE_CURVE: "Price curve: the member's own.",
               **{f"What-if, kpi, {k}": f"label {k}" for k in scenario_export.PART_ORDER},
               **{row: f"label pv {k}" for k, row in scenario_export.PV_ROWS.items()}, **{row: f"label {k}" for k, row in scenario_export.CONNECTION_KPIS.items()},
               scenario_export.ORDER_ROW: "In the table's order, by {kpi}.", scenario_export.SCOPE: "{counted} of {n} counted.",
               scenario_export.ORDER_FIRM: "In the table's order, by firm size, the largest first.",
               scenario_export.SCOPE_FIRM: "{counted} of {n} counted, the largest firm size first.",
               scenario_export.ORDER_REVENUE: "In the table's order, by revenue, the largest first.",
               scenario_export.SCOPE_REVENUE: "{counted} of {n} counted, the largest revenue first.",
               scenario_export.PRICE_SHARED: "Price curve: one, the member's own, for every substation.",
               scenario_export.PRICE_MARKET: "Price curve: each substation's JEPX area price. Source: JEPX",
               scenario_export.SCOPE_REST: "{rest} not counted follow.", scenario_export.SITES_CAVEAT: "Thermal screening only.",
               "memberReason.noOwnSeries": "No series of its own.", "memberReason.negativeDemand": "Below zero in an hour.",
               **ASSUMPTION_CASES[0]["copy"]}


class ExportDb(ListDb):
    """The station list's fake publication database, with the scope "keys" and the copy rows of every language."""

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if "s.station_key = ANY(%s)" in sql:
            rows = sorted((r for r in STATIONS if r["station_key"] in params[1]), key=lambda r: (AREA_ORDER[r["utility"]], r["station_key"]))
            return [{k: v for k, v in r.items() if k != "frame_col" and ("g.geometry" in sql or k not in ("geometry", "label_lon", "label_lat"))} for r in rows]
        if sql.startswith("SELECT key, lang, text FROM pub.product_copy"):
            stems = {r: "workbench" for r in scenario_export.WORKBENCH_ROWS}
            return [{"key": f"{stems.get(r, 'headroom')}.{r}", "lang": "en", "text": t} for r, t in EXPORT_COPY.items()
                    if f"{stems.get(r, 'headroom')}.{r}" in params[1]]
        return super().__call__(view, sql, params)


def export_app(runs):
    """(the app, its fake publication database) over `runs`, DONE's KPIs being EXPORT_KPIS."""
    db = ExportDb()
    runs.kpi_rows[DONE] = EXPORT_KPIS
    return api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=RESOLVE, scenario_runs=lambda: runs), db


@pytest.fixture
def exported(audit, monkeypatch):
    """GET the export of a run with EXPORT_KPIS: (status, headers, body), with the runs and the database to look at; the register's sources are
    EXPORT_SOURCES."""
    monkeypatch.setattr(api, "_register_sources", lambda: EXPORT_SOURCES)
    runs = FakeRuns()
    app, db = export_app(runs)

    def go(run_id=DONE, query="", **claims):
        got = call(app, EXPORT.format(run_id=run_id), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
        return got["status"], got["headers"], got["body"]

    go.runs, go.db = runs, db
    return go


def test_a_succeeded_run_is_a_csv_of_base_scenario_and_change_per_station_and_kpi_in_register_order(exported, audit):
    status, headers, body = exported(query="format=csv&lang=en")
    assert status == 200 and headers[b"content-type"] == b"text/csv; charset=utf-8"
    assert headers[b"content-disposition"] == b'attachment; filename="pddt_whatif_A_1_2026-10-22_h3.csv"'
    assert_security_headers({"headers": headers}, "csv export")  # an attachment, and a policy too (ASVS 5.0 V3.2.1)
    text = body.decode("utf-8")
    assert text.startswith(chr(0xFEFF))
    lines = text[1:].split("\r\n")
    assert [line for line in lines if line.startswith("# ")] == [
        "# What-if screening result, data as of 2026-10-22.", "# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Firm",
        "# Scenario spec h3.", *assumed(2024), "# A screening result on an estimate.", "# Estimates by this project.", "# For the member's own use."]
    rows = list(csv.reader(line for line in lines if line and not line.startswith("# ")))
    assert tuple(rows[0]) == scenario_export.COLUMNS
    # A run from before #1681 (no firm size): exactly its rows of #1467, no connection row; only the header names the connection.
    assert rows[1:] == [                                                                         # register order (area B, then A), then a key the register lacks
        ["B/1", "Bee", "B", "overload_hours", "label overload_hours", "1", "1", "0"],
        ["A/1", "Alpha", "A", "overload_hours", "label overload_hours", "2", "5", "3"],
        ["A/1", "Alpha", "A", "added_energy_kwh", "label added_energy_kwh", "", "100", ""],      # no base: empty cells, never zero
        ["Z/9", "", "", "overload_hours", "label overload_hours", "", "3", ""],
    ]
    [line] = audit()
    assert line["grain"] == "station_summary" and line["allowed"] and line["actor"] == "u1"
    assert line["what"] == f"scenario result export csv: organisation {ORG}, spec h3, 4 rows, sha256 {hashlib.sha256(body).hexdigest()}"


def test_a_succeeded_run_is_geojson_one_feature_per_station_with_the_station_lists_geometry(exported, audit):
    status, headers, body = exported(query="format=geojson")
    assert status == 200 and headers[b"content-type"] == b"application/geo+json" and headers[b"content-disposition"].endswith(b'_h3.geojson"')
    doc = json.loads(body)
    assert [f["properties"]["station_key"] for f in doc["features"]] == ["B/1", "A/1", "Z/9"]
    a1 = doc["features"][1]
    assert a1["geometry"] == {"type": "Point", "coordinates": [141.0, 37.0]} and doc["features"][2]["geometry"] is None
    assert a1["properties"]["overload_hours.without_project"] == 2.0 and a1["properties"]["overload_hours.change"] == 3.0
    assert a1["properties"]["added_energy_kwh.without_project"] is None and a1["properties"]["added_energy_kwh.with_project"] == 100.0
    assert doc["pgdt"]["builtOn"] == "2026-10-22" and doc["pgdt"]["title"] == "What-if screening result, data as of 2026-10-22."
    keys = list(doc["pgdt"])                                                                     # the assumptions between the spec line and the caveat
    assert keys[keys.index("spec") + 1:keys.index("caveat")] == ["weather_year", "margin", "source0", "source1"]
    assert ["# " + doc["pgdt"][k] for k in ("weather_year", "margin", "source0", "source1")] == assumed(2024)
    assert "3 rows" in audit()[0]["what"]


def test_no_hidden_name_is_in_either_file_or_its_name(exported):
    for fmt in ("csv", "geojson"):
        status, headers, body = exported(query=f"format={fmt}")
        text = unvintaged((body + headers[b"content-disposition"]).decode("utf-8").lower())
        assert status == 200 and DONE not in text and "champion" not in text      # no run id, no model reference
        for word in HIDDEN:
            assert word not in text, (fmt, word)


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_a_run_that_has_not_succeeded_is_409_not_ready_and_no_file_is_recorded(exported, audit, status):
    exported.runs.rows[MINE]["status"] = status
    got = exported(MINE)
    assert got[0] == 409 and json.loads(got[2]) == {**NOT_READY_BODY, "status": status} and audit() == []


def test_another_organisations_run_is_the_same_bytes_as_an_unknown_one_and_the_status_routes_404(exported, audit):
    answers = [exported(r)[::2] for r in (THEIRS_DONE, UNKNOWN, "not-a-uuid")]
    assert {a[0] for a in answers} == {404} and len(set(answers)) == 1
    assert answers[0][1] == get(make_app(), UNKNOWN)["body"] and audit() == []
    assert exported(THEIRS_DONE, organization=[OTHER])[0] == 200                       # there, for its own organisation


@pytest.mark.parametrize("query", ["x=1", "format=csv&format=csv", "format=xml", "lang=fr", "cursor=abc", "limit=5"])
def test_any_other_parameter_or_a_repeat_is_the_fixed_400_and_the_store_is_never_asked(exported, query):
    status, _, body = exported(query=query)
    assert status == 400 and exported.runs.calls == [] and json.loads(body)["code"] == "bad-request"


def test_the_export_needs_one_organisation_and_an_incomplete_build_is_503_with_nothing_recorded(exported, audit):
    assert exported(organization=[])[0] == 403 and exported.runs.calls == []
    assert exported(query="lang=ja")[0] == 503 and audit() == []                       # the build holds no ja copy rows here: no file
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert call(app, EXPORT.format(run_id=DONE), headers=bearer(organization=[ORG]))["status"] == 503


def test_without_an_audit_location_no_file_is_made(exported, monkeypatch):
    monkeypatch.delenv(disclosure.AUDIT_ENV)
    assert exported()[0] == 503 and not any("pub.station s" in sql for _, sql in exported.db.calls)


def test_the_export_route_declares_its_reads_the_station_lists_and_the_organisation_scoped_ones():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == EXPORT)
    assert route.openapi_extra == {api.GRAIN_KEY: "station_summary", api.READS_KEY: scenarios.EXPORT_READS, api.MEDIA_KEY: "bytes",
                                   api.READS_FILES_KEY: [scenarios.REGISTER_SOURCES],
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_run", "scenario.scenario_result_kpi"]}


# ---- a multi-site screening's stations: GET /v1/scenarios/runs/{run_id}/stations (#1940) ---------------------------------------------------------
STATIONS_PATH = "/v1/scenarios/runs/{run_id}/stations"
# A/1 and B/1 tie on overload hours; A/3 has no base, no reverse flow and no firm size; A/2 is not counted; Z/9 is a key the register does not
# hold. The firm sizes (#2022): B/1's above A/1's, A/2's above both though it is not counted.
SCREEN_KPIS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
    ("A/1", "overload_hours_base", 2.0), ("A/1", "overload_hours", 5.0), ("A/1", "reverse_flow_hours", 1.0), ("A/1", "reverse_flow_hours_base", 1.0),
    ("B/1", "overload_hours_base", 1.0), ("B/1", "overload_hours", 5.0), ("B/1", "reverse_flow_hours", 0.0), ("A/3", "overload_hours", 3.0),
    ("A/2", "overload_hours", 0.0), ("Z/9", "overload_hours", 1.0),
    ("A/1", "firm_size_kw", 50.0), ("B/1", "firm_size_kw", 70.0), ("A/2", "firm_size_kw", 900.0))]
COUNTED = {"B/1": True, "A/1": True, "A/3": True, "A/2": False}


class ScreenDb(ExportDb):
    """The result file's fake publication database, its register rows with the counted flag."""

    def __call__(self, view, sql, params=()):
        rows = super().__call__(view, sql, params)
        if "s.station_key = ANY(%s)" in sql:
            assert "s.rank_eligible_member" in sql
            rows = [{**r, "rank_eligible_member": COUNTED[r["station_key"]]} for r in rows]
        return rows


def screen_app(runs):
    """The app over `runs`, DONE's KPIs being SCREEN_KPIS, and a register that says which stations are counted."""
    runs.kpi_rows[DONE] = SCREEN_KPIS
    return api.create_app(pubstore.PubStore(ScreenDb(), "0.4.1"), resolve=RESOLVE, scenario_runs=lambda: runs)


def screened(app, run_id=DONE, query="", **claims):
    got = call(app, STATIONS_PATH.format(run_id=run_id), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
    return got["status"], json.loads(got["body"]) if got["body"] else None


def test_counted_stations_come_first_by_the_kpi_ties_by_key_and_each_kpi_is_paired_as_the_file_pairs_it():
    status, body = screened(screen_app(FakeRuns()))
    assert status == 200 and (body["run_id"], body["spec_hash"], body["order"]) == (DONE, "h3", "overload_hours")
    assert [(s["station_id"], s["counted"]) for s in body["stations"]] == [("A/3", True), ("A/1", True), ("B/1", True), ("A/2", False), ("Z/9", False)]
    a1 = body["stations"][1]["kpis"]
    assert a1["overload_hours"] == {"base": 2.0, "scenario": 5.0, "change": 3.0} and a1["reverse_flow_hours"] == {"base": 1.0, "scenario": 1.0, "change": 0.0}
    assert a1["curtailed_energy_kwh"] == {"base": None, "scenario": None, "change": None}            # none served: null, never zero
    assert body["stations"][0]["kpis"]["overload_hours"] == {"base": None, "scenario": 3.0, "change": None}
    # by another KPI: a counted station without it after the counted ones with it, the stations not counted still last
    _, body = screened(screen_app(FakeRuns()), query="order=reverse_flow_hours")
    assert body["order"] == "reverse_flow_hours" and [s["station_id"] for s in body["stations"]] == ["B/1", "A/1", "A/3", "A/2", "Z/9"]


def test_by_firm_size_counted_stations_come_largest_first_one_without_it_after_them_and_those_not_counted_last_by_key():
    """Area screening (#2022): `order=firm_size_kw` ranks the counted substations by the first part's firm size, descending."""
    _, body = screened(screen_app(FakeRuns()), query="order=firm_size_kw")
    assert body["order"] == "firm_size_kw"
    assert [(s["station_id"], s["firm_size_kw"]) for s in body["stations"]] == [
        ("B/1", 70.0), ("A/1", 50.0), ("A/3", None), ("A/2", 900.0), ("Z/9", None)]   # A/2's 900 does not lift a station not counted


def test_by_firm_size_a_tie_goes_by_key_and_the_figure_is_the_first_parts_own():
    rows = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
        ("C/2", "firm_size_kw", 40.0), ("C/1", "firm_size_kw", 40.0),                        # a run of one part: the bare name
        ("C/3", "0.add_pv.firm_size_kw", 40.0), ("C/3", "1.add_load.firm_size_kw", 99.0),  # combined: the first part's own
        ("C/4", "0.add_storage.charged_energy_kwh", 1.0), ("C/4", "1.add_load.firm_size_kw", 99.0))]   # storage first: none
    register = {k: {"rank_eligible_member": True} for k in ("C/1", "C/2", "C/3", "C/4")}
    found = scenario_export.screened(rows, register, "firm_size_kw")
    assert [(s["station_id"], s["firm_size_kw"]) for s in found] == [("C/1", 40.0), ("C/2", 40.0), ("C/3", 40.0), ("C/4", None)]
    assert all(s["firm_size_kw"] is not None for s in scenario_export.screened(rows, register, "overload_hours")[:3])


# Battery siting (#2073): the first arbitrage store's revenue and what the margin takes from it, by station. D/1 and D/2 tie; D/3 is combined, its
# first arbitrage store at position 1; D/4 has no arbitrage store; D/5 earns most but is not counted.
REVENUE_ROWS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
    ("D/2", "0.add_storage.arbitrage_revenue_yen", 800.0), ("D/2", "0.add_storage.arbitrage_revenue_lost_to_margin_yen", 20.0),
    ("D/1", "0.add_storage.arbitrage_revenue_yen", 800.0), ("D/1", "0.add_storage.arbitrage_revenue_lost_to_margin_yen", 0.0),
    ("D/3", "0.add_pv.firm_size_kw", 10.0), ("D/3", "1.add_storage.arbitrage_revenue_yen", 1200.0),
    ("D/3", "1.add_storage.arbitrage_revenue_lost_to_margin_yen", 300.0), ("D/3", "2.add_storage.arbitrage_revenue_yen", 9e9),
    ("D/4", "0.add_storage.charged_energy_kwh", 5.0), ("D/5", "0.add_storage.arbitrage_revenue_yen", 5000.0))]
REVENUE_COUNTED = {k: {"rank_eligible_member": k != "D/5"} for k in ("D/1", "D/2", "D/3", "D/4", "D/5")}


def test_by_revenue_counted_stations_come_largest_first_ties_by_key_one_without_it_and_those_not_counted_last():
    found = scenario_export.screened(REVENUE_ROWS, REVENUE_COUNTED, "arbitrage_revenue_yen")
    assert [(s["station_id"], s["arbitrage_revenue_yen"], s["arbitrage_revenue_lost_to_margin_yen"]) for s in found] == [
        ("D/3", 1200.0, 300.0),    # the first arbitrage store's, never a later one's
        ("D/1", 800.0, 0.0), ("D/2", 800.0, 20.0),   # a tie, by key
        ("D/4", None, None),       # no arbitrage store: null, never zero, after the counted ones with it
        ("D/5", 5000.0, None),     # not counted: last, its revenue lifts nothing
    ]
    # Any other order still carries the two figures.
    assert {s["station_id"]: s["arbitrage_revenue_yen"] for s in scenario_export.screened(REVENUE_ROWS, REVENUE_COUNTED, "overload_hours")}[
        "D/3"] == 1200.0


def test_the_screening_file_by_revenue_names_that_order_its_scope_and_the_runs_one_price_curve(screen_exported):
    screen_exported.runs.kpi_rows[DONE] = [*SCREEN_KPIS, *({**r, "station_id": s} for s, r in zip(
        ("A/1", "B/1"), ({"kpi": "0.add_storage.arbitrage_revenue_yen", "value": 100.0}, {"kpi": "0.add_storage.arbitrage_revenue_yen", "value": 400.0}),
        strict=True))]
    _, headers, body = screen_exported(query="order=arbitrage_revenue_yen")
    notes, rows = hourly_file(body)
    assert "# In the table's order, by revenue, the largest first." in notes and "# 3 of 5 counted, the largest revenue first." in notes
    assert [r[:2] for r in rows[1:]] == [["1", "B/1"], ["2", "A/1"], ["3", "A/3"], ["", "A/2"], ["", "Z/9"]]
    assert [r[-4:-2] for r in rows[1:3]] == [["400", ""], ["100", ""]]
    assert headers[b"content-disposition"].startswith(b'attachment; filename="pddt_whatif_screening_revenue_yen_')


def test_the_runs_one_price_curve_is_named_once_and_a_stores_own_curve_by_its_store():
    copy = {**EXPORT_COPY, scenario_export.PRICE_CURVE: "own", scenario_export.PRICE_SHARED: "shared"}
    store = {"type": "add_storage", "power_kw": 1, "duration_h": 1, "dispatch": "arbitrage"}
    shared = {"modifications": [{**store, "station_id": s} for s in ("A/1", "B/1")], "price_yen_per_kwh": [1.0]}
    lines = [v for k, v in scenario_export.header(copy, shared, "2026-10-22", "h3") if v in ("own", "shared")]
    assert lines == ["shared"]
    own = {"modifications": [{**store, "station_id": "A/1", "price_yen_per_kwh": [1.0]}]}
    assert [v for _, v in scenario_export.header(copy, own, "2026-10-22", "h3") if v in ("own", "shared")] == ["own"]
    # With neither (#2102), the area price is named once, however many stores trade it; never beside the run's one curve.
    copy |= {scenario_export.PRICE_MARKET: "market"}
    market = {"modifications": shared["modifications"]}
    assert [v for _, v in scenario_export.header(copy, market, "2026-10-22", "h3") if v in ("own", "shared", "market")] == ["market"]
    assert [v for _, v in scenario_export.header(copy, shared, "2026-10-22", "h3") if v in ("own", "shared", "market")] == ["shared"]


# Battery siting on the area price (#2102): a TEPCO and a KANSAI store trade their areas' JEPX price; an OKINAWA store has none, so the engine
# flagged it and it has no revenue.
AREA_SPEC = {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": [
    {"type": "add_storage", "station_id": s, "power_kw": 1, "duration_h": 1, "dispatch": "arbitrage"}
    for s in ("TEPCO/1", "KANSAI/1", "OKINAWA/1")]}
AREA_ROWS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
    ("TEPCO/1", "arbitrage_revenue_yen", 300.0), ("KANSAI/1", "arbitrage_revenue_yen", 500.0),
    ("OKINAWA/1", "arbitrage_no_market_price", 1.0))]
AREA_COUNTED = {k: {"rank_eligible_member": True, "utility": k.partition("/")[0]} for k in ("TEPCO/1", "KANSAI/1", "OKINAWA/1")}


def test_each_station_names_the_curve_that_priced_it_and_one_with_no_market_price_ranks_last():
    found = scenario_export.screened(AREA_ROWS, AREA_COUNTED, "arbitrage_revenue_yen", AREA_SPEC)
    assert [(s["station_id"], s["price_curve"], s["price_area"], s["fiscal_year"], s["arbitrage_revenue_yen"]) for s in found] == [
        ("KANSAI/1", "jepx", "kansai", 2024, 500.0),
        ("TEPCO/1", "jepx", "tokyo", 2024, 300.0),            # JEPX's name for TEPCO's area, from price_areas.utilities()
        ("OKINAWA/1", "no_market_price_area", None, None, None),   # no revenue: after every station with one
    ]
    uploaded = {**AREA_SPEC, "price_yen_per_kwh": [1.0]}
    assert {s["price_curve"] for s in scenario_export.screened(AREA_ROWS, AREA_COUNTED, "overload_hours", uploaded)} == {"uploaded"}
    own = {**AREA_SPEC, "modifications": [{**AREA_SPEC["modifications"][0], "price_yen_per_kwh": [1.0]}]}
    assert scenario_export.price_curve(AREA_ROWS, "TEPCO/1", own)["price_curve"] == "uploaded"
    # no arbitrage store at the station: no curve at all
    assert scenario_export.price_curve(AREA_ROWS, "A/1", AREA_SPEC) == {"price_curve": None, "price_area": None, "fiscal_year": None}


def test_the_screening_file_carries_each_stations_curve_and_area_and_names_the_market_price_once():
    copy = {**EXPORT_COPY, "What-if, kind, storage": "Storage"}
    register = [{"station_key": k, "name": k, "utility": v["utility"], "rank_eligible_member": True} for k, v in AREA_COUNTED.items()]
    body, count = scenario_export.render_screening(copy, AREA_SPEC, built="2026-12-24", digest="h9", kpi_rows=AREA_ROWS, register=register,
                                                   order="arbitrage_revenue_yen")
    notes, rows = hourly_file(body)
    assert count == 3 and rows[0][-2:] == ["price_curve", "price_area"]
    assert [(r[1], r[-2], r[-1]) for r in rows[1:]] == [
        ("KANSAI/1", "jepx", "kansai"), ("TEPCO/1", "jepx", "tokyo"), ("OKINAWA/1", "no_market_price_area", "")]
    assert notes.count("# Price curve: each substation's JEPX area price. Source: JEPX") == 1
    assert not any(n.startswith("# Price curve: the member's own") for n in notes)


def test_a_station_not_counted_comes_last_with_its_reason_and_a_key_the_register_lacks_has_none():
    _, body = screened(screen_app(FakeRuns()))
    assert [(s["station_id"], s["reason"]) for s in body["stations"] if not s["counted"]] == [("A/2", "negative-demand"), ("Z/9", None)]
    assert all(s["reason"] is None for s in body["stations"] if s["counted"])                         # A/1's flag is served only when not counted


def test_another_organisations_run_is_the_unknown_runs_one_404_and_a_run_not_succeeded_is_409_not_ready():
    app = screen_app(FakeRuns())
    answers = [call(app, STATIONS_PATH.format(run_id=r), headers=bearer(organization=[ORG])) for r in (THEIRS_DONE, UNKNOWN, "not-a-uuid")]
    assert {a["status"] for a in answers} == {404} and len({answered(a) for a in answers}) == 1
    assert answers[0]["body"] == get(make_app(), UNKNOWN)["body"]
    assert screened(app, MINE) == (409, {**NOT_READY_BODY, "status": "running"})


@pytest.mark.parametrize("query", ["order=added_energy_kwh", "order=x", "order=overload_hours&order=overload_hours", "limit=5", "lang=en"])
def test_an_unknown_order_another_parameter_or_a_repeat_is_the_fixed_400_and_the_store_is_never_asked(query):
    runs = FakeRuns()
    assert screened(screen_app(runs), query=query) == (400, {"code": "bad-request", "message": "invalid request"}) and runs.calls == []


def test_the_stations_need_one_organisation_an_unusable_store_is_503_and_the_route_declares_the_kpi_grain():
    runs = FakeRuns()
    assert screened(screen_app(runs), organization=[])[0] == 403 and runs.calls == []
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert screened(app) == (503, {"code": "unavailable", "message": "unavailable"})
    route = next(r for r in make_app().routes if getattr(r, "path", "") == STATIONS_PATH)
    assert route.openapi_extra == {api.GRAIN_KEY: "station_summary", api.READS_KEY: scenarios.STATIONS_READS,
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_result_kpi"]}


def test_a_multi_site_runs_connection_rows_count_each_stations_own_parts_as_the_engine_runs_them():
    mods = [{"type": "add_load", "station_id": s, "size_kw": 10.0} for s in ("A/1", "B/1")]
    rows = [{"station_id": s, "kpi": "firm_size_kw", "value": 7.0} for s in ("A/1", "B/1")]
    found = [(s, c["position"]) for s in ("A/1", "B/1") for c in scenario_export.connection_rows(rows, s, mods)]
    assert found == [("A/1", 0), ("B/1", 0)]


def test_the_screening_bound_is_the_hourly_serving_bound_and_the_custom_profiles_one_spec_carries():
    """The form's bounds (#1940), declared once in the contract: the stations a project is screened at, each still served its hours, and the custom
    load profiles a spec carries."""
    import yaml

    from pddt_scenarios.limits import CUSTOM_PROFILES_MAX
    bound = api.contract()["paths"]["/v1/scenarios/runs"]["post"]["x-screening"]
    lake = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["lake_target"]
    assert bound == {"stations_max": lake["hourly_stations_max"], "custom_profiles_max": CUSTOM_PROFILES_MAX}


# ---- a multi-site screening as a file: the export with order (#1957) ---------------------------------------------------------------------------
@pytest.fixture
def screen_exported(audit, monkeypatch):
    """GET the export of a run with SCREEN_KPIS on the counted register: (status, headers, body), the app and the runs to look at."""
    monkeypatch.setattr(api, "_register_sources", lambda: EXPORT_SOURCES)
    runs = FakeRuns()
    app = screen_app(runs)

    def go(run_id=DONE, query="", **claims):
        got = call(app, EXPORT.format(run_id=run_id), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
        return got["status"], got["headers"], got["body"]

    go.runs, go.app = runs, app
    return go


@pytest.mark.parametrize("order", scenario_export.SCREEN_ORDERS)
def test_the_screening_files_stations_are_the_stations_routes_in_its_order(screen_exported, audit, order):
    status, headers, body = screen_exported(query=f"order={order}&lang=en")
    assert status == 200 and headers[b"content-type"] == b"text/csv; charset=utf-8"
    name = f"pddt_whatif_screening_{scenario_export.SCREEN_NAME[order]}_A_1_2026-10-22_h3.csv"
    assert headers[b"content-disposition"] == f'attachment; filename="{name}"'.encode("ascii")
    _, rows = hourly_file(body)
    _, served = screened(screen_exported.app, query=f"order={order}")
    assert tuple(rows[0]) == scenario_export.SCREEN_COLUMNS and [r[1] for r in rows[1:]] == [s["station_id"] for s in served["stations"]]
    # the firm size and revenue columns are the route's figures (#2022, #2073), an empty cell where one is null
    for column in ("firm_size_kw", "arbitrage_revenue_yen", "arbitrage_revenue_lost_to_margin_yen"):
        at = scenario_export.SCREEN_COLUMNS.index(column)
        assert [r[at] for r in rows[1:]] == ["" if s[column] is None else f"{s[column]:g}" for s in served["stations"]]
    [line] = audit()
    assert line["what"] == (f"scenario screening export csv by {order}: organisation {ORG}, spec h3, 5 rows, "
                            f"sha256 {hashlib.sha256(body).hexdigest()}")


def test_the_screening_file_counts_positions_over_counted_substations_and_names_the_order_scope_and_caveat(screen_exported):
    _, _, body = screen_exported(query="order=overload_hours")
    notes, rows = hourly_file(body)
    assert notes == ["# What-if screening result, data as of 2026-10-22.", "# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Firm",
                     "# Scenario spec h3.", *assumed(2024), "# In the table's order, by label overload_hours.", "# 3 of 5 counted.",
                     "# 2 not counted follow.", "# Thermal screening only.", "# A screening result on an estimate.", "# Estimates by this project.",
                     "# For the member's own use."]
    empty = [""] * 3
    assert rows[1:] == [                                    # A/3 has no base: empty, never zero; no curtailment served: empty
        ["1", "A/3", "Unplaced", "A", "true", "", "", "3", "", *empty, *empty, *empty, "", "", "", "", ""],
        ["2", "A/1", "Alpha", "A", "true", "", "2", "5", "3", *empty, "1", "1", "0", *empty, "50", "", "", "", ""],
        ["3", "B/1", "Bee", "B", "true", "", "1", "5", "4", *empty, "", "0", "", *empty, "70", "", "", "", ""],
        ["", "A/2", "'=Aye", "A", "false", "Below zero in an hour.", "", "0", "", *empty, *empty, *empty, "900", "", "", "", ""],
        ["", "Z/9", "", "", "false", "", "", "1", "", *empty, *empty, *empty, "", "", "", "", ""],   # a key the register lacks: not counted, no sentence
    ]                                                       # no arbitrage store: the revenue and curve columns are empty, never zero
    text = unvintaged((body + screen_exported(query="order=overload_hours")[1][b"content-disposition"]).decode("utf-8").lower())
    for word in HIDDEN:                                     # the member sentence, never the flag code
        assert word not in text, word


def test_the_screening_file_by_firm_size_names_that_order_and_its_own_scope_line(screen_exported):
    _, headers, body = screen_exported(query="order=firm_size_kw")
    notes, rows = hourly_file(body)
    assert "# In the table's order, by firm size, the largest first." in notes and "# 3 of 5 counted, the largest firm size first." in notes
    assert [r[:2] for r in rows[1:]] == [["1", "B/1"], ["2", "A/1"], ["3", "A/3"], ["", "A/2"], ["", "Z/9"]]
    assert headers[b"content-disposition"].startswith(b'attachment; filename="pddt_whatif_screening_firm_kw_')


def test_a_one_station_run_is_a_screening_file_of_one_row(screen_exported):
    screen_exported.runs.kpi_rows[DONE] = [r for r in SCREEN_KPIS if r["station_id"] == "A/1"]
    _, rows = hourly_file(screen_exported(query="order=reverse_flow_hours")[2])
    assert [r[:2] for r in rows[1:]] == [["1", "A/1"]]


@pytest.mark.parametrize("order", ["firm_size_kw", "overload_hours"])
def test_the_screening_geojson_is_the_csvs_rows_in_the_stations_routes_order_one_feature_each_a_null_kept(screen_exported, audit, order):
    """The screening file for the developer's GIS (#2034): one Feature per station in the stations route's order, the station list's geometry, the
    CSV's columns as properties with the same values, a null kept as null, never 0; the header block as the result GeoJSON's `pgdt` member."""
    status, headers, body = screen_exported(query=f"order={order}&format=geojson")
    assert status == 200 and headers[b"content-type"] == b"application/geo+json"
    name = f"pddt_whatif_screening_{scenario_export.SCREEN_NAME[order]}_A_1_2026-10-22_h3.geojson"
    assert headers[b"content-disposition"] == f'attachment; filename="{name}"'.encode("ascii")
    doc = json.loads(body)
    _, served = screened(screen_exported.app, query=f"order={order}")
    features = doc["features"]
    assert [f["properties"]["station_key"] for f in features] == [s["station_id"] for s in served["stations"]]
    assert all(tuple(f["properties"]) == scenario_export.SCREEN_COLUMNS for f in features)
    assert [f["properties"]["firm_size_kw"] for f in features] == [s["firm_size_kw"] for s in served["stations"]]
    by_key = {f["properties"]["station_key"]: f for f in features}
    assert by_key["A/1"]["geometry"] == {"type": "Point", "coordinates": [141.0, 37.0]} and by_key["Z/9"]["geometry"] is None
    assert by_key["A/3"]["properties"]["overload_hours_without_project"] is None and by_key["A/3"]["properties"]["firm_size_kw"] is None
    assert doc["pgdt"]["builtOn"] == "2026-10-22" and doc["pgdt"]["columns"] == list(scenario_export.SCREEN_COLUMNS)
    assert doc["pgdt"]["scope"] and doc["pgdt"]["sites caveat"] == "Thermal screening only."
    # every property is the CSV's cell as the one cell writer writes it (a name's formula guard included)
    _, rows = hourly_file(screen_exported(query=f"order={order}")[2])
    cells = [[export.cell(v) for v in f["properties"].values()] for f in features]
    assert cells == rows[1:]
    [line, _] = audit()
    assert line["what"] == (f"scenario screening export geojson by {order}: organisation {ORG}, spec h3, 5 rows, "
                            f"sha256 {hashlib.sha256(body).hexdigest()}")


@pytest.mark.parametrize("query", [f"order=overload_hours&compare={MINE}", f"order=firm_size_kw&format=geojson&compare={MINE}",
                                   "order=added_energy_kwh", "order=overload_hours&order=overload_hours"])
def test_order_with_compare_or_outside_the_five_is_the_fixed_400(screen_exported, audit, query):
    status, _, body = screen_exported(query=query)
    assert status == 400 and screen_exported.runs.calls == [] and json.loads(body)["code"] == "bad-request" and audit() == []


def test_the_screening_file_answers_the_one_404_and_409_not_ready_and_records_nothing(screen_exported, audit):
    answers = [screen_exported(r, query="order=overload_hours")[::2] for r in (THEIRS_DONE, UNKNOWN)]
    assert {a[0] for a in answers} == {404} and len(set(answers)) == 1 and json.loads(answers[0][1]) == scenarios.NOT_FOUND
    status, _, body = screen_exported(MINE, query="order=overload_hours")
    assert status == 409 and json.loads(body) == {**NOT_READY_BODY, "status": "running"} and audit() == []


# ---- two runs side by side as a file: the export with compare (#1767) --------------------------------------------------------------------------
SECOND = str(uuid.UUID(int=6))
SECOND_KPIS = [{"station_id": s, "kpi": k, "value": v} for s, k, v in (
    ("A/1", "overload_hours_base", 2.0), ("A/1", "overload_hours", 7.0), ("A/1", "0.add_load.added_energy_kwh", 300.0),
    ("B/1", "overload_hours_base", 1.0), ("B/1", "overload_hours", 4.0))]


@pytest.fixture
def compared(exported):
    """`exported` with SECOND, another succeeded run of ORG on DONE's base case, 2000 kW at A/1."""
    runs = exported.runs
    runs.rows[SECOND] = runs.rows[DONE] | {"run_id": uuid.UUID(SECOND), "spec_hash": "h6"}
    runs.kpi_rows[SECOND] = SECOND_KPIS
    runs.specs[SECOND] = EXPORT_SPEC | {"modifications": [EXPORT_SPEC["modifications"][0] | {"size_kw": 2000.0}]}
    return exported


def test_the_longest_station_id_a_spec_accepts_still_names_every_scenario_file_by_the_one_attachment_rule(compared, hourly_exported, audit):
    longest = "A" * 31 + "/" + "B" * 32
    spec = EXPORT_SPEC | {"modifications": [EXPORT_SPEC["modifications"][0] | {"station_id": longest}]}
    ScenarioSpec.model_validate(spec)                                                           # the member could submit it
    assert ScenarioSpec.model_json_schema()["$defs"]["AddLoad"]["properties"]["station_id"]["maxLength"] == len(longest)
    compared.runs.specs[DONE] = spec
    hourly_exported.runs.specs[DONE] = spec | {"base_case": SERVED_BASE}
    got = [compared(query="format=csv&lang=en"), compared(query=f"compare={SECOND}&lang=en"), hourly_exported(query="lang=en"),
           compared(query="order=curtailed_energy_kwh")]
    stem = "A" * 31 + "_" + "B" * 32
    want = [f"pddt_whatif_{stem}_2026-10-22_h3.csv", f"pddt_whatif_compare_{stem}_2026-10-22_h3_h6.csv", f"pddt_whatif_hourly_{stem}_2026-10-22_h3.csv",
            f"pddt_whatif_screening_curtailed_kwh_{stem}_2026-10-22_h3.csv"]
    for (status, headers, _), name in zip(got, want, strict=True):
        assert status == 200 and headers[b"content-disposition"] == f'attachment; filename="{name}"'.encode("ascii")
        assert api.DOWNLOAD_NAME.fullmatch(name)


def test_the_comparison_pairs_as_the_tab_does_on_the_shared_pairs():
    pairs = json.loads((REPO / "tests" / "fixtures" / "scenario_compare_cases.json").read_text(encoding="utf-8"))["pairs"]
    assert len(pairs) >= 4
    for p in pairs:
        first, second = ({"kpis": [{"station_id": s, "kpi": k, "value": v} for s, k, v in p[side]["rows"]], "base_case": p[side]["base_case"]}
                         for side in ("first", "second"))
        assert scenario_export.compare_runs(first, second, p["station"]) == p["want"], p["name"]
        assert scenario_export.compare_run_parts(first, second, p["station"]) == p["parts"], p["name"]


def test_two_runs_on_one_base_case_are_one_csv_of_the_comparisons_rows_in_register_order(compared, audit):
    status, headers, body = compared(query=f"compare={SECOND}&lang=en")
    assert status == 200 and headers[b"content-type"] == b"text/csv; charset=utf-8"
    assert headers[b"content-disposition"] == b'attachment; filename="pddt_whatif_compare_A_1_2026-10-22_h3_h6.csv"'
    notes, rows = hourly_file(body)
    assert notes == ["# What-if screening result, data as of 2026-10-22.",
                     "# First run h3.", "# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Firm",
                     "# Second run h6.", "# Project as entered: Added load at A/1, 2000 kW.", "# Connection: Firm", *assumed(2024),
                     "# A screening result on an estimate.", "# Estimates by this project.", "# For the member's own use."]
    assert tuple(rows[0]) == scenario_export.COMPARE_COLUMNS
    assert rows[1:] == [                                                                         # register order, then a key the register lacks
        ["B/1", "Bee", "B", "overload_hours", "label overload_hours", "1", "1", "4", "3"],
        ["A/1", "Alpha", "A", "overload_hours", "label overload_hours", "2", "5", "7", "2"],
        ["A/1", "Alpha", "A", "added_energy_kwh", "label added_energy_kwh", "", "100", "300", "200"],
        ["Z/9", "", "", "overload_hours", "label overload_hours", "", "3", "", ""],                # the second run lacks it: empty, never zero
    ]
    base = EXPORT_SPEC["base_case"]
    for station in ("B/1", "A/1", "Z/9"):                                                         # exactly compare_runs' rows
        want = scenario_export.compare_runs({"kpis": EXPORT_KPIS, "base_case": base}, {"kpis": SECOND_KPIS, "base_case": base}, station)
        got = [r[3:] for r in rows[1:] if r[0] == station]
        assert got == [[w["kpi"], f"label {w['kpi']}", *("" if w[f] is None else f"{w[f]:g}" for f in ("base", "first", "second", "difference"))]
                       for w in want]
    [line] = audit()
    assert line["grain"] == "station_summary" and line["allowed"] and line["actor"] == "u1"
    assert line["what"] == (f"scenario comparison export csv: organisation {ORG}, specs h3 and h6, 4 rows, "
                            f"sha256 {hashlib.sha256(body).hexdigest()}")


def test_the_comparison_answers_the_one_404_409_not_ready_and_409_different_base_case_and_records_nothing(compared, audit):
    answers = [compared(query=f"compare={r}")[::2] for r in (THEIRS_DONE, UNKNOWN)] + [compared(UNKNOWN, query=f"compare={SECOND}")[::2]]
    assert {a[0] for a in answers} == {404} and len(set(answers)) == 1 and json.loads(answers[0][1]) == scenarios.NOT_FOUND
    status, _, body = compared(query=f"compare={MINE}")                                         # MINE is running
    assert status == 409 and json.loads(body) == {**NOT_READY_BODY, "status": "running"}
    compared.runs.specs[SECOND] = compared.runs.specs[SECOND] | {"base_case": EXPORT_SPEC["base_case"] | {"alias": "challenger"}}
    status, _, body = compared(query=f"compare={SECOND}")
    assert status == 409 and json.loads(body) == scenarios.DIFFERENT_BASE_CASE and json.loads(body)["code"] == "different_base_case"
    assert audit() == []


@pytest.mark.parametrize("query", [f"compare={SECOND}&format=geojson", f"compare={SECOND}&compare={SECOND}", "compare=not-a-uuid", "compare="])
def test_compare_with_geojson_a_repeat_or_a_malformed_id_is_the_fixed_400_and_the_store_is_never_asked(compared, audit, query):
    status, _, body = compared(query=query)
    assert status == 400 and compared.runs.calls == [] and json.loads(body)["code"] == "bad-request" and audit() == []


# ---- the hours as a file: GET /v1/scenarios/runs/{run_id}/hourly/export (#1650) ---------------------------------------------------------------
HOURLY_EXPORT = "/v1/scenarios/runs/{run_id}/hourly/export"
SEALED_VERSION = "pgdt-estimate.7"
SERVED_BASE = {"model_name": model_name_of(SEALED_VERSION), "alias": "champion", "weather_year": PUBLISHED_WEATHER_YEAR}
HOURLY_COPY = EXPORT_COPY | {"Series export, sign": "Net flow is demand less PV.",
                             scenario_export.DIFFERENT_BASE_CASE: "Screened on an earlier estimate: no year without or with the project.",
                             scenario_export.CURTAILED: "The curtailed columns: what curtailment takes, in kW.",
                             scenario_export.STORAGE: "The storage columns: the store's flow and what it holds."}
SERVED_NET_MW = np.full(8760, 1.5, dtype="<f2")
SERVED_NET_MW[5] = np.nan                                                            # an hour the served year holds no value for


class HourlyDb(ExportDb):
    """ExportDb with the newest sealed build's version, the served year's net flow at A/1 only, and the hourly file's copy rows."""

    def __call__(self, view, sql, params=()):
        if sql == pubstore.VERSION:
            self.calls.append((view, sql))
            return [{"run_id": "r1", "main_sha": "c0ffee", "estimate_version": SEALED_VERSION, "tier_notes_sha256": "x",
                     "built_at": datetime.datetime(2026, 10, 22, tzinfo=datetime.UTC)}]
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if "FROM pub.station_series" in sql:
            self.calls.append((view, sql))
            return [{"station_key": "A/1", "net": SERVED_NET_MW.tobytes()}] if "A/1" in params[1] else []
        if sql.startswith("SELECT key, lang, text FROM pub.product_copy"):
            self.calls.append((view, sql))
            stems = {r: "workbench" for r in (*scenario_export.WORKBENCH_ROWS, "Series export, sign")}
            return [{"key": f"{stems.get(r, 'headroom')}.{r}", "lang": "en", "text": t} for r, t in HOURLY_COPY.items()
                    if f"{stems.get(r, 'headroom')}.{r}" in params[1]]
        return super().__call__(view, sql, params)


def hourly_export_app(runs):
    """(the app, its fake publication database) over `runs`: DONE is on the served base case and holds A/1's full year, B/1 without hour 3, and Z/9,
    a key the register lacks."""
    runs.specs[DONE] = EXPORT_SPEC | {"base_case": SERVED_BASE}
    runs.hourly_rows[DONE] = {"A/1": HOURLY_ROWS, "B/1": [r for r in HOURLY_ROWS if r["hour"] != 3], "Z/9": HOURLY_ROWS[:1]}
    db = HourlyDb()
    return api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=RESOLVE, scenario_runs=lambda: runs), db


@pytest.fixture
def hourly_exported(audit, monkeypatch):
    """GET the hourly file of a run (`hourly_export_app`): (status, headers, body); the register's sources are EXPORT_SOURCES."""
    monkeypatch.setattr(api, "_register_sources", lambda: EXPORT_SOURCES)
    runs = FakeRuns()
    app, db = hourly_export_app(runs)

    def go(run_id=DONE, query="", **claims):
        got = call(app, HOURLY_EXPORT.format(run_id=run_id), headers=bearer(**({"organization": [ORG]} | claims)), query=query)
        return got["status"], got["headers"], got["body"]

    go.runs, go.db = runs, db
    return go


def hourly_file(body):
    """(the `#` lines, the CSV rows) of an hourly file."""
    text = body.decode("utf-8")
    assert text.startswith(chr(0xFEFF))
    lines = text[1:].split("\r\n")
    return [line for line in lines if line.startswith("# ")], list(csv.reader(line for line in lines if line and not line.startswith("# ")))


def test_the_hourly_file_is_every_served_stations_year_in_register_order_with_empty_cells_never_zero(hourly_exported, audit):
    status, headers, body = hourly_exported(query="lang=en")
    assert status == 200 and headers[b"content-type"] == b"text/csv; charset=utf-8"
    assert headers[b"content-disposition"] == b'attachment; filename="pddt_whatif_hourly_A_1_2026-10-22_h3.csv"'
    notes, rows = hourly_file(body)
    assert notes == ["# What-if screening result, data as of 2026-10-22.", "# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Firm",
                     "# Scenario spec h3.", *assumed(PUBLISHED_WEATHER_YEAR),
                     "# A screening result on an estimate.", "# Net flow is demand less PV.", "# The curtailed columns: what curtailment takes, in kW.",
                     "# The storage columns: the store's flow and what it holds.", "# Estimates by this project.", "# For the member's own use."]
    assert tuple(rows[0]) == scenario_export.HOURLY_COLUMNS and len(rows) == 1 + 3 * 8760
    assert scenario_export.HOURLY_COLUMNS[5:] == ("demand_change_kw", "pv_change_kw", "pv_curtailed_kw", "load_curtailed_kw", "storage_kw", "storage_soc_kwh")
    assert [r[0] for r in rows[1::8760]] == ["B/1", "A/1", "Z/9"]                         # register order (area B, then A), then a key it lacks
    b1, a1, z9 = rows[1:8761], rows[8761:17521], rows[17521:]
    # HOURLY_ROWS were served before the curtailment and storage profiles: their four cells are empty, never zero, and the others are as before them
    assert a1[0] == ["A/1", "2024-04-01T00:00:00+09:00", "1500", "6500", "5000", "5000", "-0", "", "", "", ""]
    assert a1[5] == ["A/1", "2024-04-01T05:00:00+09:00", "", "", "5005", "5000", "-2.5", "", "", "", ""]   # the served year has no value: empty, the change stays
    assert b1[3] == ["B/1", "2024-04-01T03:00:00+09:00"] + [""] * 9                      # a missing hour: every value empty, never zero
    assert b1[0][2:4] == ["", ""] and b1[0][4] == "5000"                                  # no served year at the station: no without, no with
    assert z9[1][2:] == [""] * 9 and z9[-1][1] == "2025-03-31T23:00:00+09:00"
    [line] = audit()
    assert line["grain"] == "station_hourly" and line["allowed"] and line["actor"] == "u1"
    assert line["what"] == f"scenario hourly export csv: organisation {ORG}, spec h3, {3 * 8760} rows, sha256 {hashlib.sha256(body).hexdigest()}"


def test_a_run_on_another_base_case_has_its_change_alone_and_the_header_says_so(hourly_exported, audit):
    hourly_exported.runs.specs[DONE] = EXPORT_SPEC | {"base_case": SERVED_BASE | {"weather_year": PUBLISHED_WEATHER_YEAR - 1}}
    status, _, body = hourly_exported()
    notes, rows = hourly_file(body)
    assert status == 200 and "# Screened on an earlier estimate: no year without or with the project." in notes
    assert all(r[2] == r[3] == "" for r in rows[1:]) and rows[8761][4] == "5000"
    assert not any("pub.station_series" in sql for _, sql in hourly_exported.db.calls)    # the served year is not read
    assert len(audit()) == 1


@pytest.mark.parametrize("screened, added", [("r0", False), ("r1", True), (None, True)])
def test_a_run_screened_on_an_earlier_build_has_its_change_alone_and_the_header_says_so(hourly_exported, audit, screened, added):
    """#1742: the same model, alias and year, but an earlier build than the served year's (r1): its delta is not added to the new year. A run that
    records no build is a run from before base_build, read as before."""
    hourly_exported.runs.rows[DONE]["base_build"] = screened
    status, _, body = hourly_exported()
    notes, rows = hourly_file(body)
    assert status == 200 and ("# Screened on an earlier estimate: no year without or with the project." in notes) is not added
    assert any("pub.station_series" in sql for _, sql in hourly_exported.db.calls) is added
    assert (rows[8761][2] == "") is not added and b"r0" not in body


@pytest.mark.parametrize("a, b, same", [
    (SERVED_BASE, SERVED_BASE, True), ({k: v for k, v in SERVED_BASE.items() if k != "alias"}, SERVED_BASE, True),
    (SERVED_BASE | {"alias": None}, SERVED_BASE, True), (SERVED_BASE | {"alias": "challenger"}, SERVED_BASE, False),
    (SERVED_BASE | {"model_name": "other"}, SERVED_BASE, False), (None, SERVED_BASE, False), (SERVED_BASE, None, False)])
def test_the_base_case_match_is_the_webs_same_base_case(a, b, same):
    assert scenarios.same_base_case(a, b) is same


def test_no_hidden_name_is_in_the_hourly_file_or_its_name(hourly_exported):
    status, headers, body = hourly_exported()
    text = unvintaged((body + headers[b"content-disposition"]).decode("utf-8").lower())
    assert status == 200 and DONE not in text and "champion" not in text and SEALED_VERSION not in text and "c0ffee" not in text
    for word in HIDDEN:
        assert word not in text, word


def test_another_organisations_run_is_the_unknown_runs_bytes_and_none_is_recorded(hourly_exported, audit):
    answers = [hourly_exported(r)[::2] for r in (THEIRS_DONE, UNKNOWN, "not-a-uuid")]
    assert {a[0] for a in answers} == {404} and len(set(answers)) == 1 and json.loads(answers[0][1]) == scenarios.NOT_FOUND and audit() == []
    assert hourly_exported(THEIRS_DONE, organization=[OTHER])[0] == 200                # there, for its own organisation
    assert len(audit()) == 1


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_the_hourly_file_of_a_run_that_has_not_succeeded_is_409_not_ready_and_nothing_is_recorded(hourly_exported, audit, status):
    hourly_exported.runs.rows[MINE]["status"] = status
    got = hourly_exported(MINE)
    assert got[0] == 409 and json.loads(got[2]) == {**NOT_READY_BODY, "status": status} and audit() == []


def test_a_run_whose_hours_were_not_served_is_404_not_served_and_nothing_is_recorded(hourly_exported, audit):
    hourly_exported.runs.hourly_rows[DONE] = {}
    got = hourly_exported()
    assert got[0] == 404 and json.loads(got[2]) == scenarios.NOT_SERVED and audit() == []


@pytest.mark.parametrize("query", ["x=1", "lang=en&lang=en", "lang=fr", "format=csv", "format=geojson", "limit=5"])
def test_any_parameter_but_lang_or_a_repeat_is_the_fixed_400_and_the_store_is_never_asked(hourly_exported, audit, query):
    status, _, body = hourly_exported(query=query)
    assert status == 400 and hourly_exported.runs.calls == [] and json.loads(body)["code"] == "bad-request" and audit() == []


def test_the_hourly_file_needs_one_organisation_and_an_incomplete_build_is_503_with_nothing_recorded(hourly_exported, audit):
    assert hourly_exported(organization=[])[0] == 403 and hourly_exported.runs.calls == []
    assert hourly_exported(query="lang=ja")[0] == 503 and audit() == []                # the build holds no ja copy rows here: no file
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert call(app, HOURLY_EXPORT.format(run_id=DONE), headers=bearer(organization=[ORG]))["status"] == 503


def test_without_an_audit_location_no_hourly_file_is_made(hourly_exported, monkeypatch):
    monkeypatch.delenv(disclosure.AUDIT_ENV)
    assert hourly_exported()[0] == 503 and not any("pub.station" in sql for _, sql in hourly_exported.db.calls)


def test_an_audit_line_that_cannot_be_written_is_503_and_no_file(hourly_exported, monkeypatch):
    def refused(*args, **kwargs):
        raise OSError("the audit location is full")

    monkeypatch.setattr(disclosure, "release", refused)
    status, headers, body = hourly_exported()
    assert status == 503 and json.loads(body) == scenarios.UNAVAILABLE and b"content-disposition" not in headers


def test_the_hourly_export_route_declares_the_series_grain_its_reads_and_the_organisation_scoped_ones():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == HOURLY_EXPORT)
    assert route.openapi_extra == {api.GRAIN_KEY: "station_hourly", api.READS_KEY: scenarios.HOURLY_EXPORT_READS, api.MEDIA_KEY: "bytes",
                                   api.READS_FILES_KEY: [scenarios.REGISTER_SOURCES],
                                   api.READS_ORGANISATION_KEY: ["scenario.scenario_run", "scenario.scenario_result_hourly"]}
    sql = pubstore.SCENARIO_HOURLY_ALL
    assert "organisation" not in sql and "%s" in sql and "'" not in sql                 # row-level security is the only organisation filter


# ---- two runs' hours as one file: GET .../hourly/export?compare= (#2168) -----------------------------------------------------------------------
@pytest.fixture
def hourly_compared(hourly_exported):
    """`hourly_exported` with SECOND, another succeeded run of ORG on DONE's base case, 2000 kW at A/1 alone, its PV curtailed in hour 0."""
    runs = hourly_exported.runs
    runs.rows[SECOND] = runs.rows[DONE] | {"run_id": uuid.UUID(SECOND), "spec_hash": "h6"}
    runs.specs[SECOND] = runs.specs[DONE] | {"modifications": [EXPORT_SPEC["modifications"][0] | {"size_kw": 2000.0}]}
    runs.hourly_rows[SECOND] = {"A/1": [{"hour": h, "net_flow_kw": 2000.0 + 2 * h, "pv_curtailed_kw": 1.0 if h == 0 else 0.0} for h in range(8760)]}
    return hourly_exported


def test_two_runs_hours_are_one_long_file_in_register_order_and_the_difference_is_the_second_change_less_the_first(hourly_compared, audit):
    status, headers, body = hourly_compared(query=f"compare={SECOND}&lang=en")
    assert status == 200 and headers[b"content-type"] == b"text/csv; charset=utf-8"
    assert headers[b"content-disposition"] == b'attachment; filename="pddt_whatif_hourly_compare_A_1_2026-10-22_h3_h6.csv"'
    notes, rows = hourly_file(body)
    assert notes == ["# What-if screening result, data as of 2026-10-22.",
                     "# First run h3.", "# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Firm",
                     "# Second run h6.", "# Project as entered: Added load at A/1, 2000 kW.", "# Connection: Firm", *assumed(PUBLISHED_WEATHER_YEAR),
                     "# A screening result on an estimate.", "# Net flow is demand less PV.", "# The curtailed columns: what curtailment takes, in kW.",
                     "# Estimates by this project.", "# For the member's own use."]
    assert rows[0] == ["station_key", "hour_jst", "net_flow_without_project_kw", "net_flow_with_first_run_kw", "net_flow_with_second_run_kw",
                       "net_flow_change_first_run_kw", "net_flow_change_second_run_kw", "net_flow_difference_kw", "pv_curtailed_first_run_kw",
                       "pv_curtailed_second_run_kw", "load_curtailed_first_run_kw", "load_curtailed_second_run_kw"]
    assert len(rows) == 1 + 3 * 8760 and [r[0] for r in rows[1::8760]] == ["B/1", "A/1", "Z/9"]  # every station either run holds, register order
    b1, a1 = rows[1:8761], rows[8761:17521]
    assert a1[0] == ["A/1", "2024-04-01T00:00:00+09:00", "1500", "6500", "3500", "5000", "2000", "-3000", "", "1", "", ""]
    assert a1[5][2:5] == ["", "", ""] and a1[5][5:8] == ["5005", "2010", "-2995"]       # no served value: the changes and difference stay
    assert all(float(r[7]) == float(r[6]) - float(r[5]) for r in a1)                    # the difference in every hour
    assert b1[0][5:8] == ["5000", "", ""] and b1[3][5:] == [""] * 7                     # a run lacks the station or the hour: empty, never zero
    [line] = audit()
    assert line["grain"] == "station_hourly" and line["allowed"] and line["actor"] == "u1"
    assert line["what"] == (f"scenario hourly comparison export csv: organisation {ORG}, specs h3 and h6, {3 * 8760} rows, "
                            f"sha256 {hashlib.sha256(body).hexdigest()}")


def test_the_hourly_file_without_compare_is_byte_identical_whether_or_not_a_second_run_exists(hourly_compared):
    _, named, body = hourly_compared()
    del hourly_compared.runs.rows[SECOND]
    _, alone, same = hourly_compared()
    assert same == body and alone[b"content-disposition"] == named[b"content-disposition"]
    assert tuple(hourly_file(body)[1][0]) == scenario_export.HOURLY_COLUMNS


def test_two_runs_off_the_served_build_have_no_without_or_with_and_the_header_says_so(hourly_compared, audit):
    hourly_compared.runs.rows[SECOND]["base_build"] = "r0"                              # the second run screened on an earlier build
    status, _, body = hourly_compared(query=f"compare={SECOND}")
    notes, rows = hourly_file(body)
    assert status == 200 and "# Screened on an earlier estimate: no year without or with the project." in notes
    assert all(r[2] == r[3] == r[4] == "" for r in rows[1:]) and rows[8761][5:8] == ["5000", "2000", "-3000"]
    assert not any("pub.station_series" in sql for _, sql in hourly_compared.db.calls) and len(audit()) == 1


def test_the_hourly_comparison_answers_the_one_404_409_not_ready_404_not_served_and_409_different_base_case_and_records_nothing(hourly_compared, audit):
    answers = [hourly_compared(query=f"compare={r}")[::2] for r in (THEIRS_DONE, UNKNOWN)] + [hourly_compared(UNKNOWN, query=f"compare={SECOND}")[::2]]
    assert {a[0] for a in answers} == {404} and len(set(answers)) == 1 and json.loads(answers[0][1]) == scenarios.NOT_FOUND
    status, _, body = hourly_compared(query=f"compare={MINE}")                          # MINE is running
    assert status == 409 and json.loads(body) == {**NOT_READY_BODY, "status": "running"}
    hourly_compared.runs.hourly_rows[SECOND] = {}
    status, _, body = hourly_compared(query=f"compare={SECOND}")
    assert status == 404 and json.loads(body) == scenarios.NOT_SERVED
    hourly_compared.runs.hourly_rows[SECOND] = {"A/1": HOURLY_ROWS}
    hourly_compared.runs.specs[SECOND] = hourly_compared.runs.specs[SECOND] | {"base_case": SERVED_BASE | {"alias": "challenger"}}
    status, _, body = hourly_compared(query=f"compare={SECOND}")
    assert status == 409 and json.loads(body) == scenarios.DIFFERENT_BASE_CASE
    assert audit() == []


@pytest.mark.parametrize("query", [f"compare={SECOND}&compare={SECOND}", "compare=not-a-uuid", "compare=", f"compare={SECOND}&format=csv"])
def test_a_repeated_malformed_or_extra_compare_is_the_fixed_400_and_the_store_is_never_asked(hourly_compared, audit, query):
    status, _, body = hourly_compared(query=query)
    assert status == 400 and hourly_compared.runs.calls == [] and json.loads(body)["code"] == "bad-request" and audit() == []


def test_the_route_check_passes_compare_and_leaves_its_name_and_form_to_the_contract():
    # the ParameterValidator holds compare's name, repeat and UUID form; the route's own check refuses only a lang outside en|ja (#2176)
    assert not scenario_export.hourly_request_problem({"compare": SECOND})
    assert not scenario_export.hourly_request_problem({"compare": SECOND, "lang": "ja"})
    assert scenario_export.hourly_request_problem({"compare": SECOND, "lang": "fr"})


def test_the_longest_station_id_still_names_the_hourly_comparison_by_the_one_attachment_rule():
    spec = {"modifications": [{"station_id": "A" * 31 + "/" + "B" * 32}]}
    name = scenario_export.file_name(spec, "2026-10-22", "a" * 64, "csv", stem="whatif_hourly_compare", second="b" * 64)
    assert api.DOWNLOAD_NAME.fullmatch(name)


@pytest.mark.parametrize("case", ASSUMPTION_CASES, ids=[c["name"] for c in ASSUMPTION_CASES])
def test_the_assumption_lines_are_the_panels_on_the_shared_vectors(case):
    base = None if case["weather_year"] is None else {"model_name": "m", "alias": "champion", "weather_year": case["weather_year"]}
    got = scenario_export.assumptions(case["copy"], base, case["margin"], case["sources"], case["lang"])
    assert [line for _, line in got] == case["want"]
    assert len({k for k, _ in got}) == len(got) and ("weather_year" in dict(got)) is (base is not None)


def test_every_copy_row_the_four_files_read_is_published_in_en_and_ja():
    rows, _ = product_text.published_rows(REPO / "docs" / "product" / "copy", disclosure_rules)
    published = {(r["key"], r["lang"]) for r in rows}
    wanted = {*scenario_export.COPY_KEYS, *scenario_export.HOURLY_COPY_KEYS, *scenario_export.COMPARE_COPY_KEYS, *scenario_export.SCREEN_COPY_KEYS}
    assert [(k, lang) for k in sorted(wanted) for lang in ("en", "ja") if (k, lang) not in published] == []


CASES = json.loads((REPO / "tests" / "fixtures" / "scenario_compare_cases.json").read_text(encoding="utf-8"))["cases"]


def _case(name_start):
    case = next(c for c in CASES if c["name"].startswith(name_start))
    return case, [{"station_id": s, "kpi": k, "value": v} for s, k, v in case["rows"]]


def _mods(case):
    """A case's modifications as a spec holds them: the fixture leaves out their station_id, the case's station, so C16b's sniff reads no
    station key beside a number."""
    return [m | {"station_id": case["station"]} for m in case.get("modifications", [])]


def test_the_file_pairs_the_kpis_as_the_tab_does_on_the_shared_cases():
    for case in CASES:
        rows = [{"station_id": s, "kpi": k, "value": v} for s, k, v in case["rows"]]
        assert scenario_export.compare_rows(rows, case["station"]) == case["want"], case["name"]
        assert scenario_export.part_rows(rows, case["station"]) == case["parts"], case["name"]
        assert scenario_export.connection_rows(rows, case["station"], _mods(case)) == case.get("connections", []), case["name"]


@pytest.mark.parametrize("name_start, kinds", [("two parts, PV then storage", ("pv", "storage")), ("the same two parts, storage then PV", ("storage", "pv")),
                                               ("load then PV", ("load", "pv")), ("a flexible load", ("flexible",)), ("a firm load alone", ("load",)),
                                               ("two loads, firm then flexible", ("half", "half flexible")), ("a PV alone", ("pv",)),
                                               ("a PV with storage", ("pv", "storage")), ("a load with storage", ("load", "storage")),
                                               ("a PV then a capture store", ("pv", "capture")), ("a schedule store alone", ("schedule",)),
                                               ("a PV then the same schedule store", ("pv", "schedule")),
                                               ("an arbitrage store alone", ("arbitrage",)),
                                               ("a load then the same arbitrage store", ("near", "arbitrage"))])
def test_the_combined_cases_are_the_engines_own_figures_on_its_hand_built_station(name_start, kinds):
    from test_scenario_engine import _spec, _station

    from pddt_scenarios.d1_added_pv import AddPV
    from pddt_scenarios.d2_added_load import AddLoad
    from pddt_scenarios.d3_added_storage import AddStorage
    from pddt_scenarios.engine import run
    from tests.unit.scenario_fixture_specs import ARBITRAGE_DAY
    from tests.unit.scenario_strategies import tile_day

    plan = tile_day([0.0] * 11 + [1.0] * 3 + [0.0] * 4 + [-1.0] * 3 + [0.0] * 3).tolist()   # the schedule cases' plan, as their names give it
    price = tile_day(ARBITRAGE_DAY).tolist()   # the arbitrage cases' price curve, as the fixture's readers give it
    part = {"pv": AddPV(station_id="S1", size_kw=150), "storage": AddStorage(station_id="S1", power_kw=30, duration_h=2),
            "arbitrage": AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="arbitrage", price_yen_per_kwh=price),
            "near": AddLoad(station_id="S1", size_kw=45),
            "capture": AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="capture"),
            "schedule": AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="schedule", schedule_kw=plan),
            "load": AddLoad(station_id="S1", size_kw=60), "flexible": AddLoad(station_id="S1", size_kw=60, connection="flexible"),
            "half": AddLoad(station_id="S1", size_kw=30), "half flexible": AddLoad(station_id="S1", size_kw=30, connection="flexible")}
    kpis = run(_station(), _spec(*(part[k] for k in kinds))).kpis
    case, rows = _case(name_start)
    assert {r["kpi"]: r["value"] for r in rows} == pytest.approx({r["kpi"]: kpis[r["kpi"]] for r in rows}), case["name"]


def test_a_store_listed_before_the_pv_lowers_the_curtailed_energy_the_scenario_and_the_pvs_part_both_show():
    def curtailed(name_start):
        case, rows = _case(name_start)
        scenario = next(r["scenario"] for r in scenario_export.compare_rows(rows, "S1") if r["kpi"] == "curtailed_energy_kwh")
        part = next(p["scenario"] for p in scenario_export.part_rows(rows, "S1") if (p["type"], p["kpi"]) == ("add_pv", "curtailed_energy_kwh"))
        return scenario, part

    pv_first, storage_first = curtailed("two parts, PV then storage"), curtailed("the same two parts, storage then PV")
    assert storage_first[0] < pv_first[0] and storage_first == (storage_first[0],) * 2 and pv_first == (pv_first[0],) * 2


def test_a_combined_projects_file_adds_its_part_rows_and_a_one_part_file_has_none():
    copy = EXPORT_COPY | {"What-if, file, part": "Part {n}, {kind}: {kpi}"}
    spec = {"modifications": [{"type": "add_pv", "station_id": "S1", "size_kw": 150.0}, {"type": "add_storage", "station_id": "S1", "power_kw": 30.0}]}
    case, rows = _case("two parts, PV then storage")
    common = {"built": "2026-12-22", "digest": "h4", "kpi_rows": rows, "register": []}
    body, count = scenario_export.render("csv", copy, spec, **common)
    lines = list(csv.reader(line for line in body.decode("utf-8")[1:].split("\r\n") if line and not line.startswith("# ")))
    assert [r[3:] for r in lines[1:]] == [
        ["reverse_flow_hours", "label reverse_flow_hours", "1095", "1460", "365"],
        ["curtailed_energy_kwh", "label curtailed_energy_kwh", "", "43800", ""],
        ["part1.added_energy_kwh", "Part 1, Added PV: label added_energy_kwh", "", "131400", ""],
        ["part1.curtailed_energy_kwh", "Part 1, Added PV: label curtailed_energy_kwh", "", "43800", ""],
        ["part2.charged_energy_kwh", "Part 2, Storage: label charged_energy_kwh", "", "21900", ""],
        ["part2.discharged_energy_kwh", "Part 2, Storage: label discharged_energy_kwh", "", "21900", ""],
    ] and count == 6
    doc = json.loads(scenario_export.render("geojson", copy, spec, **common)[0])
    props = doc["features"][0]["properties"]
    assert [k for k in props if k.startswith("part")] == ["part1.added_energy_kwh", "part1.curtailed_energy_kwh", "part2.charged_energy_kwh",
                                                          "part2.discharged_energy_kwh"]
    assert props["part2.charged_energy_kwh"] == 21900 and props["curtailed_energy_kwh.with_project"] == 43800
    # A run of one part: no part row and no part property, so its file is the one #1467 made.
    one = scenario_export.render("geojson", copy, EXPORT_SPEC, **(common | {"kpi_rows": EXPORT_KPIS}))[0]
    assert not any(k.startswith("part") for f in json.loads(one)["features"] for k in f["properties"])
    assert b"part1" not in scenario_export.render("csv", copy, EXPORT_SPEC, **(common | {"kpi_rows": EXPORT_KPIS}))[0]


def test_the_comparison_pairs_each_added_loads_connection_rows_by_position_after_the_kpis():
    """#1767: a firm load against a flexible one at one station: the firm size side by side, the flexible run's curtailment with the first run empty."""
    copy = EXPORT_COPY | {"What-if, file, part": "Part {n}, {kind}: {kpi}"}
    (firm, firm_rows), (flexible, flexible_rows) = _case("a firm load alone"), _case("a flexible load")
    base = EXPORT_SPEC["base_case"]
    runs = [{"spec": {"modifications": _mods(c)}, "digest": d, "kpis": r, "base_case": base}
            for c, r, d in ((firm, firm_rows, "hA"), (flexible, flexible_rows, "hB"))]
    body, count = scenario_export.render_compare(copy, *runs, built="2026-12-22", register=[])
    _, rows = hourly_file(body)
    assert [r[3:] for r in rows[1:]][-4:] == [
        ["part1.firm_size_kw", "Part 1, Added load: label firm_size_kw", "", "50", "50", "0"],
        ["part1.load_curtailed_hours", "Part 1, Added load: label load_curtailed_hours", "", "", "6935", ""],
        ["part1.load_curtailed_energy_kwh", "Part 1, Added load: label load_curtailed_energy_kwh", "", "", "69350", ""],
        ["part1.load_curtailed_share", "Part 1, Added load: label load_curtailed_share", "", "", "0.131944", ""],
    ] and count == len(rows) - 1


def _connection_file(name_start, fmt):
    """(the `#` lines, the CSV rows past the column row) of a shared case's file in CSV, or its first feature's properties in GeoJSON."""
    case, rows = _case(name_start)
    copy = EXPORT_COPY | {"What-if, file, part": "Part {n}, {kind}: {kpi}"}
    body, count = scenario_export.render(fmt, copy, {"modifications": _mods(case)}, built="2026-12-22", digest="h5", kpi_rows=rows,
                                         register=[])
    if fmt == "geojson":
        return json.loads(body)["features"][0]["properties"]
    notes, lines = hourly_file(body)
    assert count == len(lines) - 1
    return notes, lines[1:]


def test_a_flexible_runs_files_carry_its_firm_size_and_curtailment_after_its_kpis_and_name_its_connection():
    notes, lines = _connection_file("a flexible load", "csv")
    assert notes[1:3] == ["# Project as entered: Added load at S1, 60 kW.", "# Connection: Flexible"]
    assert [r[3] for r in lines] == ["overload_hours", "added_energy_kwh", "curtailed_energy_kwh", "part1.firm_size_kw", "part1.load_curtailed_hours",
                                     "part1.load_curtailed_energy_kwh", "part1.load_curtailed_share"]
    assert lines[3][4] == "Part 1, Added load: label firm_size_kw" and lines[5][4] == "Part 1, Added load: label load_curtailed_energy_kwh"
    assert [r[5:] for r in lines[3:]] == [["", "50", ""], ["", "6935", ""], ["", "69350", ""], ["", "0.131944", ""]]   # with_project alone
    props = _connection_file("a flexible load", "geojson")
    assert [k for k in props if k.startswith("part")] == ["part1.firm_size_kw", "part1.load_curtailed_hours", "part1.load_curtailed_energy_kwh",
                                                          "part1.load_curtailed_share"]
    assert props["part1.load_curtailed_energy_kwh"] == 69350 and props["overload_hours.with_project"] == 0


def test_a_firm_runs_files_carry_its_firm_size_alone_and_a_combined_ones_follow_the_part_rows():
    notes, lines = _connection_file("a firm load alone", "csv")
    assert "# Connection: Firm" in notes and [r[3] for r in lines][3:] == ["part1.firm_size_kw"]
    assert [k for k in _connection_file("a firm load alone", "geojson") if k.startswith("part")] == ["part1.firm_size_kw"]
    notes, lines = _connection_file("two loads, firm then flexible", "csv")
    assert [n for n in notes if n.startswith("# Connection")] == ["# Connection: Firm", "# Connection: Flexible"]
    assert [r[3] for r in lines][2:] == ["part1.added_energy_kwh", "part2.added_energy_kwh", "part1.firm_size_kw", "part2.firm_size_kw",
                                         "part2.load_curtailed_hours", "part2.load_curtailed_energy_kwh", "part2.load_curtailed_share"]
    props = _connection_file("two loads, firm then flexible", "geojson")
    assert [k for k in props if k.startswith("part")] == ["part1.added_energy_kwh", "part1.firm_size_kw", "part2.added_energy_kwh", "part2.firm_size_kw",
                                                          "part2.load_curtailed_hours", "part2.load_curtailed_energy_kwh", "part2.load_curtailed_share"]


def test_a_pv_runs_files_carry_its_firm_size_under_its_own_label_and_no_connection_line():
    """#1801: an added PV's firm size is its one connection row, labelled "What-if, pv, firm size", and its header names no connection."""
    notes, lines = _connection_file("a PV alone", "csv")
    assert not any(n.startswith("# Connection") for n in notes)
    assert [r[3:] for r in lines] == [
        ["reverse_flow_hours", "label reverse_flow_hours", "1095", "1825", "730"],
        ["added_energy_kwh", "label added_energy_kwh", "", "131400", ""],
        ["curtailed_energy_kwh", "label curtailed_energy_kwh", "", "43800", ""],
        ["part1.firm_size_kw", "Part 1, Added PV: label pv firm_size_kw", "", "30", ""],
    ]
    assert [k for k in _connection_file("a PV alone", "geojson") if k.startswith("part")] == ["part1.firm_size_kw"]
    # #1840: a run that has them carries the PV's curtailed hours (the flexible load's hours row) and share after its firm size, and its curtailed
    # energy once, as the run's compare row.
    _, lines = _connection_file("a PV curtailed", "csv")
    assert [r[3:7] for r in lines[3:]] == [
        ["part1.firm_size_kw", "Part 1, Added PV: label pv firm_size_kw", "", "30"],
        ["part1.curtailed_hours", "Part 1, Added PV: label load_curtailed_hours", "", "365"],
        ["part1.curtailed_share", "Part 1, Added PV: label pv curtailed_share", "", "0.25"],
    ]
    assert [r[3] for r in lines].count("curtailed_energy_kwh") == 1
    props = _connection_file("a PV curtailed", "geojson")
    assert [k for k in props if k.startswith("part")] == ["part1.firm_size_kw", "part1.curtailed_hours", "part1.curtailed_share"]
    assert props["part1.curtailed_share"] == 0.25


def test_a_capture_runs_files_carry_its_captured_energy_and_share_after_its_storage_rows_and_other_runs_none():
    """#1846: a capture store's captured energy and share are its part rows after its charged and discharged energy, the share a fraction as every
    share in the file; a run without them, the plain PV then storage, has no such row and no such property."""
    _, lines = _connection_file("a PV then a capture store", "csv")
    assert [r[3:6] for r in lines if r[3].startswith("part2.")] == [
        ["part2.charged_energy_kwh", "Part 2, Storage: label charged_energy_kwh", ""],
        ["part2.discharged_energy_kwh", "Part 2, Storage: label discharged_energy_kwh", ""],
        ["part2.captured_energy_kwh", "Part 2, Storage: label captured_energy_kwh", ""],
        ["part2.captured_share", "Part 2, Storage: label captured_share", ""],
    ]
    assert [r[6] for r in lines if r[3].startswith("part2.captured")] == ["10950", "0.25"]
    props = _connection_file("a PV then a capture store", "geojson")
    assert [k for k in props if k.startswith("part2.")][-2:] == ["part2.captured_energy_kwh", "part2.captured_share"]
    assert props["part2.captured_share"] == 0.25
    _, plain = _connection_file("two parts, PV then storage", "csv")
    assert not any("captured" in r[3] for r in plain)
    assert not any("captured" in k for k in _connection_file("two parts, PV then storage", "geojson"))


def test_a_schedule_runs_files_carry_its_clipped_energy_and_name_every_stores_dispatch():
    """#1968: a schedule store's clipped energy is the last station row of a run of one part and its last part row in a combined one; the header names
    each store's dispatch, the default one too; a run without a schedule has no such row."""
    notes, lines = _connection_file("a schedule store alone", "csv")
    assert notes[1:3] == ["# Project as entered: Storage at S1, 30 kW.", "# Dispatch: dispatch schedule"]
    assert lines[-1][3:] == ["schedule_clipped_energy_kwh", "label schedule_clipped_energy_kwh", "", "21900", ""]
    props = _connection_file("a schedule store alone", "geojson")
    assert props["schedule_clipped_energy_kwh.with_project"] == 21900 and props["schedule_clipped_energy_kwh.without_project"] is None
    _, combined = _connection_file("a PV then the same schedule store", "csv")
    assert [r[3:5] for r in combined][-1] == ["part2.schedule_clipped_energy_kwh", "Part 2, Storage: label schedule_clipped_energy_kwh"]
    notes, plain = _connection_file("a PV then a capture store", "csv")
    assert notes[1:3] == ["# Project as entered: Added PV at S1, 150 kW.", "# Project as entered: Storage at S1, 30 kW."]
    assert notes[3] == "# Dispatch: dispatch capture"
    assert not any("schedule" in r[3] for r in plain)
    notes, _ = _connection_file("a load with storage", "csv")
    assert "# Dispatch: dispatch reverse_flow" in notes   # the API leaves the default unwritten; the header names it


@pytest.mark.parametrize("name_start, kind, label", [("a PV with storage", "Added PV", "label pv storage_backed_firm_size_kw"),
                                                     ("a load with storage", "Added load", "label storage_backed_firm_size_kw")])
def test_a_run_with_storage_carries_the_storage_backed_firm_size_after_the_firm_size(name_start, kind, label):
    """#1809: the storage-backed firm size is the connection row after the firm size, labelled by its part's type."""
    _, lines = _connection_file(name_start, "csv")
    assert [r[3:5] for r in lines if r[3].startswith("part")][-1] == ["part1.storage_backed_firm_size_kw", f"Part 1, {kind}: {label}"]
    props = _connection_file(name_start, "geojson")
    assert [k for k in props if k.startswith("part")][-2:] == ["part1.firm_size_kw", "part1.storage_backed_firm_size_kw"]


def test_a_flexible_runs_hourly_file_names_its_connection_and_carries_its_curtailment_profile_beside_the_served_load():
    # d2_added_load stores served = added - curtailed as the delta: 5000 kW added, 4000 kW served and 1000 kW curtailed in the hours curtailed.
    stored = [{"station_id": "A/1", "hour": h, "net_flow_kw": 4000.0, "demand_kw": 5000.0 if h % 24 < 10 else 4000.0, "pv_kw": 0.0,
               "pv_curtailed_kw": 0.0, "load_curtailed_kw": 0.0 if h % 24 < 10 else 1000.0} for h in range(8760)]
    spec = {"modifications": [{"type": "add_load", "station_id": "A/1", "size_kw": 5000.0, "connection": "flexible"}]}
    body, _ = scenario_export.render_hourly(HOURLY_COPY, spec, built="2026-12-22", digest="h6", hourly_rows=stored, base=None, register=[], fiscal_year=2024)
    notes, rows = hourly_file(body)
    assert notes[1:3] == ["# Project as entered: Added load at A/1, 5000 kW.", "# Connection: Flexible"]
    assert tuple(rows[0]) == scenario_export.HOURLY_COLUMNS
    assert [float(r[5]) for r in rows[1:]] == [r["demand_kw"] for r in stored]
    assert [float(r[8]) for r in rows[1:]] == [r["load_curtailed_kw"] for r in stored] and {r[7] for r in rows[1:]} == {"0"}
    assert [float(r[5]) + float(r[8]) for r in rows[1:]] == [5000.0] * 8760                # served plus curtailed is the load added
    assert sum(float(r[8]) for r in rows[1:]) == 14 * 365 * 1000.0                         # the run's load_curtailed_energy_kwh, hour by hour


def test_a_storage_runs_hourly_file_carries_its_operating_profile_summing_to_its_charged_energy_and_an_older_run_has_empty_cells():
    """#1832: the engine's own run on its hand-built station, stored as the lake writes it: storage_kw's positive hours sum to the charged energy KPI,
    every storage_soc_kwh is within the store's capacity, and the same rows without the two columns (a run stored before them) differ only there."""
    from test_scenario_engine import _spec, _station

    from pddt_scenarios.d3_added_storage import AddStorage
    from pddt_scenarios.engine import run

    store = AddStorage(station_id="S1", power_kw=30, duration_h=2)
    delta = run(_station(), _spec(store))
    stored = [{"station_id": "A/1", "hour": h, "net_flow_kw": float(delta.net_flow_kw[h]), "demand_kw": 0.0, "pv_kw": 0.0, "pv_curtailed_kw": 0.0,
               "load_curtailed_kw": 0.0, "storage_kw": float(delta.storage_kw[h]), "storage_soc_kwh": float(delta.storage_soc_kwh[h])} for h in range(8760)]
    spec = {"modifications": [{"type": "add_storage", "station_id": "A/1", "power_kw": 30.0, "duration_h": 2.0}]}
    common = {"built": "2026-12-22", "digest": "h8", "base": None, "register": [], "fiscal_year": 2024}
    notes, rows = hourly_file(scenario_export.render_hourly(HOURLY_COPY, spec, hourly_rows=stored, **common)[0])
    assert "# The storage columns: the store's flow and what it holds." in notes and tuple(rows[0][-2:]) == ("storage_kw", "storage_soc_kwh")
    flow, soc = [float(r[9]) for r in rows[1:]], [float(r[10]) for r in rows[1:]]
    assert sum(max(f, 0.0) for f in flow) == pytest.approx(delta.kpis["0.add_storage.charged_energy_kwh"]) and max(flow) > 0
    assert sum(max(-f, 0.0) for f in flow) == pytest.approx(delta.kpis["0.add_storage.discharged_energy_kwh"]) and min(flow) < 0
    assert all(0 <= s <= store.energy_capacity_kwh for s in soc) and [float(r[4]) for r in rows[1:]] == flow
    older = [{k: v for k, v in r.items() if not k.startswith("storage")} for r in stored]
    _, old_rows = hourly_file(scenario_export.render_hourly(HOURLY_COPY, spec, hourly_rows=older, **common)[0])
    assert all(o[9:] == ["", ""] and o[:9] == r[:9] for o, r in zip(old_rows[1:], rows[1:], strict=True))


def test_the_header_names_a_non_firm_share_under_1_and_a_run_without_one_keeps_its_bytes():
    load = {"type": "add_load", "station_id": "A/1", "size_kw": 5000.0, "connection": "flexible"}

    def notes(spec):
        return [line for _, line in scenario_export.header(EXPORT_COPY, spec, "2026-12-22", "h7")]

    whole = notes({"modifications": [load]})
    assert whole[2] == "Connection: Flexible"
    assert notes({"modifications": [load | {"non_firm_share": 1.0}]}) == whole
    partial = notes({"modifications": [load | {"non_firm_share": 0.3}]})
    assert partial[2] == "Connection: Flexible; Non-firm share (%): 30"
    assert partial[:2] + partial[3:] == whole[:2] + whole[3:]


# ---- the base case: GET /v1/scenarios/base-case -------------------------------------------------------------------------------------------------
BASE = "/v1/scenarios/base-case"


class SealedStore(FixtureStore):
    """The fixture store whose newest sealed build names `estimate_version` (None: no sealed build, as `PubStore.version` answers then)."""

    def __init__(self, estimate_version="pgdt-estimate.7"):
        self.estimate_version = estimate_version

    def version(self):
        if self.estimate_version is None:
            return {"buildId": None, "contractVersion": "0.2.1"}
        return {"buildId": "b1", "mainSha": "a" * 40, "estimateVersion": self.estimate_version, "builtAt": "2026-12-20T00:00:00",
                "tierNotesSha256": "t", "contractVersion": "0.2.1"}


def base_case(store, **claims):
    app = api.create_app(store, resolve=RESOLVE, scenario_runs=lambda: FakeRuns())
    got = call(app, BASE, headers=bearer(**({"organization": [ORG]} | claims)))
    return got["status"], got["body"]


@pytest.mark.parametrize("audience", ["partner", "authenticated", "internal"])
def test_the_base_case_is_the_newest_sealed_builds_model_its_champion_and_the_published_year_never_its_version(audience):
    status, body = base_case(SealedStore("pgdt-estimate.7"), audience=audience)
    assert status == 200 and json.loads(body) == {"model_name": "pgdt-estimate", "alias": "champion", "weather_year": 2024}
    assert b"pgdt-estimate.7" not in body and b"b1" not in body              # the version and the build never leave the server
    ScenarioSpec.model_validate({"base_case": json.loads(body)})              # the answer is a spec's base_case as it stands


def test_a_model_name_holding_dots_keeps_them_and_only_the_registry_version_is_cut():
    status, body = base_case(SealedStore("grid.estimate.v1.12"))
    assert status == 200 and json.loads(body)["model_name"] == "grid.estimate.v1" and b".12" not in body


@pytest.mark.parametrize("version", [None, "unreleased (after estimate-0.6.5)", "pgdt-estimate", "pgdt-estimate.", ".7", "pgdt-estimate.7a"])
def test_no_sealed_build_or_one_that_names_no_registry_version_is_503(version):
    status, body = base_case(SealedStore(version))
    assert status == 503 and json.loads(body) == {"code": "unavailable", "message": "unavailable"}


def test_the_base_case_needs_an_organisation_and_a_store_that_reads():
    status, body = base_case(SealedStore(), organization=[])
    assert status == 403 and json.loads(body)["refusedBy"] == "organisation"

    class Down(SealedStore):
        def version(self):
            raise OSError("no database")

    assert base_case(Down())[0] == 503


def test_the_base_case_route_declares_what_the_newest_sealed_build_is_read_from():
    """`store.version()` reads metadata.build_info joined to the seal in metadata.build_definition (dt/api/store.py, LATEST_RUN), as /v1/version
    declares; dbt/models/exposures.yml is generated from this declaration (test_api_exposures)."""
    route = next(r for r in make_app().routes if getattr(r, "path", "") == BASE)
    assert route.openapi_extra[api.GRAIN_KEY] == "area_hourly"
    assert route.openapi_extra[api.READS_KEY] == ["metadata.build_info", "metadata.build_definition"]


def test_model_name_of_inverts_build_version():
    from pddt_scenarios.spec import build_version, model_name_of

    for name in ("m", "pgdt-estimate", "a.b.c", "x_1.2"):
        assert model_name_of(build_version(name, "31")) == name
    assert model_name_of("bad name.3") is None and model_name_of("n" * 129 + ".1") is None


# ---- what dt/api imports -------------------------------------------------------------------------------------------------------------------------
# import-linter's dt.api contracts (pyproject.toml), run by tests/unit/test_import_contracts.py, hold the source: `api-no-model-code` (decision 0081
# point 5.2: model code never enters the API image) and `api-no-loader` (#1844: the API never imports dlt). This checks what building and serving
# the API loads at run time, which a static graph cannot see, against the union of their forbidden lists, so a later dt.api contract needs no edit.
def test_building_and_serving_the_api_loads_the_spec_and_nothing_a_dt_api_contract_forbids():
    contracts = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["importlinter"]["contracts"]
    forbidden = sorted({f for c in contracts if c.get("source_modules") == ["dt.api"] for f in c["forbidden_modules"]})
    assert {"dlt", "mlflow", "pyiceberg"} <= set(forbidden), forbidden
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import dt.api.main, dt.api.routes.scenarios; from dt.api import app; app.create_app(object()); "
        "print(sorted(m for m in sys.modules if m.split('.')[0] in sys.argv[2:]))"
    )
    tops = sorted({f.split(".")[0] for f in forbidden})
    out = subprocess.run([sys.executable, "-c", code, str(REPO), *tops], capture_output=True, text=True, check=True, timeout=120)
    loaded = json.loads(out.stdout.strip().replace("'", '"'))
    assert "pddt_scenarios.spec" in loaded and not [m for m in loaded if any(m == f or m.startswith(f + ".") for f in forbidden)], loaded


# ---- the write route: POST /v1/scenarios/runs ----------------------------------------------------------------------------------------------------
RUNS = "/v1/scenarios/runs"
SPEC = {"base_case": {"model_name": "estimate", "weather_year": 2024},
        "modifications": [{"type": "add_pv", "station_id": "A/1", "size_kw": 500}]}


class FakeStore:
    """`ScenarioRuns.submit` in memory: an organisation's open run of the same spec hash, or its succeeded one on the build given (SCENARIO_SAME_SPEC,
    #1742), is returned, else one queued run is inserted."""

    def __init__(self, quota=3):
        self.rows, self.inserts, self.calls, self.quota = [], 0, [], quota
        self.owners = {}  # run id: the subject that submitted it, for the cancel (#2189); "u1" when not named

    def cancel(self, organisation, subject, run_id):
        """`ScenarioRuns.cancel`: the subject's own queued or running run, cancelled; a cancelled one as it is; NOT_CANCELLABLE for one that ended,
        NOT_OWNER for a colleague's; None for any other, as RLS makes it."""
        self.calls.append(("cancel", organisation, subject, run_id))
        try:
            key = uuid.UUID(run_id)
        except ValueError:
            return None
        row = next((r for r in self.rows if r["run_id"] == key and r["organisation"] == organisation), None)
        if row is None:
            return None
        if self.owners.get(key, "u1") != subject:
            return pubstore.NOT_OWNER
        if row["status"] in ("queued", "running"):
            row["status"], row["updated_at"] = "cancelled", LATER
        elif row["status"] != "cancelled":
            return pubstore.NOT_CANCELLABLE
        return {k: row[k] for k in scenarios.RUN_FIELDS}

    def submit(self, organisation, subject, digest, spec_json, stations, modifications, base_build=None):
        self.calls.append((organisation, subject, digest, json.loads(spec_json), stations, modifications, base_build))
        same = [r for r in self.rows if r["organisation"] == organisation and r["spec_hash"] == digest
                and (r["status"] in ("queued", "running") or (r["status"] == "succeeded" and base_build is not None and r.get("base_build") == base_build))]
        if same:
            return {k: v for k, v in same[-1].items() if k not in ("organisation", "base_build")}, False
        if len([r for r in self.rows if r["organisation"] == organisation and r["status"] in ("queued", "running")]) >= self.quota:
            raise pubstore.QuotaSpent("spent")
        self.inserts += 1
        row = {"run_id": uuid.uuid4(), "organisation": organisation, "status": "queued", "spec_hash": digest, "created_at": WHEN, "updated_at": WHEN}
        self.rows.append(row)
        self.owners[row["run_id"]] = subject
        return {k: v for k, v in row.items() if k != "organisation"}, True


class FakeAirflow:
    """The Airflow REST API behind `DagRuns`: a token, then a DAG run per dag_run_id; a second trigger of one id is 409. A PATCH sets a DAG run's
    state, 404 for one it does not have (#2189)."""

    def __init__(self, fail=False):
        self.posts, self.runs, self.fail = [], {}, fail

    def __call__(self, url, body, headers, method="POST"):
        if self.fail:
            raise TimeoutError("timed out")
        self.posts.append((url, body, headers))
        if url.endswith("/auth/token"):
            return 201, {"access_token": "tok"}
        if method == "PATCH":
            found = self.runs.get(url.rpartition("/")[2])
            if found is None:
                return 404, None
            found["state"] = body["state"]
            return 200, {"state": body["state"]}
        if body["dag_run_id"] in self.runs:
            return 409, None
        self.runs[body["dag_run_id"]] = body
        return 200, {"dag_run_id": body["dag_run_id"]}


@pytest.fixture
def audit(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(path))
    return lambda: [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def airflow_env(tmp_path):
    creds = tmp_path / "airflow-credentials"
    creds.write_text("pgdt-api\ns3cret\n", encoding="utf-8")
    return {dag_runs.URL_ENV: "http://airflow:8080/", dag_runs.CREDENTIALS_ENV: str(creds)}


def write_app(tmp_path, store=None, airflow=None, env=..., log=None):
    store = FakeStore() if store is None else store
    client = dag_runs.DagRuns(airflow_env(tmp_path) if env is ... else env, post=airflow or FakeAirflow())
    return api.create_app(FixtureStore(), resolve=RESOLVE, log=log, scenario_runs=lambda: store, dag_runs=client)


def post(app, body, path=RUNS, method="POST", parts=None, length=None, **claims):
    """One request through the ASGI app. The body is sent as one message, or as `parts`, one per `receive`; `length` is sent as `Content-Length`.
    `receives` counts the calls to `receive`; past the last part it answers `http.disconnect`, as a server does."""
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    parts = [raw] if parts is None else parts
    headers = [(k.encode(), v.encode()) for k, v in (bearer(**({"organization": [ORG]} | claims)) | {"content-type": "application/json"}).items()]
    if length is not None:
        headers.append((b"content-length", str(length).encode()))
    scope = {"type": "http", "method": method, "path": path, "query_string": b"", "headers": headers, "http_version": "1.1",
             "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": ""}
    out = {"body": b"", "receives": 0}

    async def receive():
        out["receives"] += 1
        if out["receives"] > len(parts):
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": parts[out["receives"] - 1], "more_body": out["receives"] < len(parts)}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"], out["headers"], out["raw"] = message["status"], dict(message["headers"]), list(message["headers"])
        else:
            out["body"] += message.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out


def test_a_member_submits_a_spec_and_gets_202_with_the_status_route_one_trigger_and_one_audit_line(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    got = post(write_app(tmp_path, store, airflow), SPEC, sub="pseudonym-7")
    body = json.loads(got["body"])
    assert got["status"] == 202 and set(body) == {"run_id", "status", "spec_hash"} and body["status"] == "queued"
    assert_security_headers(got, 202)
    assert body["spec_hash"] == spec_hash(ScenarioSpec.model_validate(SPEC))
    # an integer for a number field (size_kw: 500) still parses in strict mode, to the same spec hash as 500.0 (RFC 8785 writes both as 500)
    assert isinstance(SPEC["modifications"][0]["size_kw"], int)
    assert body["spec_hash"] == spec_hash(ScenarioSpec.model_validate({**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": 500.0}]}))
    assert got["headers"][b"location"] == f"/api/v1/scenarios/runs/{uuid.UUID(body['run_id'])}".encode()
    assert store.calls == [(ORG, "pseudonym-7", body["spec_hash"], ScenarioSpec.model_validate(SPEC).model_dump(mode="json"), 1, 1, "b1")]  # the newest build
    tokens_asked, dag = airflow.posts[0], airflow.posts[1:]
    assert tokens_asked == ("http://airflow:8080/auth/token", {"username": "pgdt-api", "password": "s3cret"}, {})
    assert dag == [("http://airflow:8080/api/v2/dags/scenario_run/dagRuns",
                    {"dag_run_id": f"scenario__{body['run_id']}", "logical_date": None, "conf": {"run_id": body["run_id"]}},
                    {"authorization": "Bearer tok"})]
    lines = audit()
    assert [{k: v for k, v in line.items() if k != "at"} for line in lines] == [
        {"actor": "api", "subject": "pseudonym-7", "organisation": ORG, "spec_hash": body["spec_hash"], "decision": "accepted", "run_id": body["run_id"]}]
    assert "s3cret" not in json.dumps(lines)


LOAD = {"type": "add_load", "station_id": "A/1", "size_kw": 500, "connection": "flexible"}


def test_a_flexible_load_with_a_non_firm_share_is_accepted_and_stored_with_it(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    body = {**SPEC, "modifications": [{**LOAD, "non_firm_share": 0.3}]}
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 202 and json.loads(got["body"])["spec_hash"] == spec_hash(ScenarioSpec.model_validate(body))
    assert store.calls[0][3]["modifications"][0]["non_firm_share"] == 0.3


HOURS_FY2024 = fiscal_year_hours(2024)
SHAPE = np.random.default_rng(1910).uniform(0, 1000, HOURS_FY2024).tolist()   # full-precision values: about 160 kB of JSON


def test_a_load_with_a_custom_profile_of_a_whole_year_is_accepted_and_stored_with_it(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    body = {**SPEC, "modifications": [{**LOAD, "profile": "custom", "shape_kw": SHAPE}]}
    assert len(json.dumps(body)) > 100_000
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 202 and json.loads(got["body"])["spec_hash"] == spec_hash(ScenarioSpec.model_validate(body))
    assert store.calls[0][3]["modifications"][0]["shape_kw"] == SHAPE


STORE = {"type": "add_storage", "station_id": "A/1", "power_kw": 500, "duration_h": 2}
PLAN = (np.random.default_rng(1968).uniform(-1000, 1000, HOURS_FY2024)).tolist()   # a whole year's charge and discharge, about 175 kB of JSON


def test_a_store_with_a_schedule_of_a_whole_year_is_accepted_and_stored_with_it(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    body = {**SPEC, "modifications": [{**STORE, "dispatch": "schedule", "schedule_kw": PLAN}]}
    assert len(json.dumps(body)) > 100_000
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 202 and json.loads(got["body"])["spec_hash"] == spec_hash(ScenarioSpec.model_validate(body))
    assert store.calls[0][3]["modifications"][0]["schedule_kw"] == PLAN


def test_a_schedules_refused_hour_is_named_by_its_pointer(tmp_path, audit):
    plan = [*PLAN[:17], 1e9, *PLAN[18:]]
    found, _ = problem(tmp_path, {**SPEC, "modifications": [{**STORE, "dispatch": "schedule", "schedule_kw": plan}]})
    assert [p for p, _ in found] == ["/modifications/0/schedule_kw/17"]
    found, _ = problem(tmp_path, {**SPEC, "modifications": [{**STORE, "dispatch": "schedule", "schedule_kw": PLAN[:-24]}]})
    assert len(found) == 1 and "storage operating schedule" in found[0][1]


PRICE = (np.random.default_rng(2048).uniform(-5, 60, HOURS_FY2024)).tolist()   # a whole year's price curve, in yen per kWh


def test_a_store_with_a_price_curve_of_a_whole_year_is_accepted_and_stored_with_it(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    body = {**SPEC, "modifications": [{**STORE, "dispatch": "arbitrage", "price_yen_per_kwh": PRICE}]}
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 202 and json.loads(got["body"])["spec_hash"] == spec_hash(ScenarioSpec.model_validate(body))
    assert store.calls[0][3]["modifications"][0]["price_yen_per_kwh"] == PRICE


def test_a_price_curves_refused_hour_is_named_by_its_pointer(tmp_path, audit):
    price = [*PRICE[:17], 1e9, *PRICE[18:]]
    found, _ = problem(tmp_path, {**SPEC, "modifications": [{**STORE, "dispatch": "arbitrage", "price_yen_per_kwh": price}]})
    assert [p for p, _ in found] == ["/modifications/0/price_yen_per_kwh/17"]
    found, _ = problem(tmp_path, {**SPEC, "modifications": [{**STORE, "dispatch": "arbitrage", "price_yen_per_kwh": PRICE[:-24]}]})
    assert len(found) == 1 and "price curve" in found[0][1]


def test_an_area_screening_sends_the_runs_one_curve_once_and_its_refused_hour_is_named_at_spec_level(tmp_path, audit):
    # Battery siting (#2073): the curve at spec level, shared by every station's store; the stored spec keeps it once.
    stores = [{**STORE, "station_id": s, "dispatch": "arbitrage"} for s in ("A/1", "A/2", "A/3")]
    store, airflow = FakeStore(), FakeAirflow()
    body = {**SPEC, "modifications": stores, "price_yen_per_kwh": PRICE}
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 202 and json.loads(got["body"])["spec_hash"] == spec_hash(ScenarioSpec.model_validate(body))
    stored = store.calls[0][3]
    assert stored["price_yen_per_kwh"] == PRICE and not any("price_yen_per_kwh" in m for m in stored["modifications"])
    found, _ = problem(tmp_path, {**body, "price_yen_per_kwh": [*PRICE[:17], 1e9, *PRICE[18:]]})
    assert [p for p, _ in found] == ["/price_yen_per_kwh/17"]
    found, _ = problem(tmp_path, {**SPEC, "modifications": stores[:1] + [{**stores[1], "price_yen_per_kwh": PRICE}], "price_yen_per_kwh": PRICE})
    assert len(found) == 1 and "carries its own price_yen_per_kwh" in found[0][1]


def test_an_arbitrage_runs_files_carry_its_revenue_rows_and_say_the_price_curve_is_the_members_own():
    """#2048: an arbitrage store's four rows are the last station rows of a run of one part and its last part rows in a combined one; the header names
    the dispatch and the member's own price curve; a run without an arbitrage store has no such row and no such line."""
    notes, lines = _connection_file("an arbitrage store alone", "csv")
    # The shared case's store carries no curve of its own (#2102): it traded its area's price, named once after the projects.
    assert notes[1:4] == ["# Project as entered: Storage at S1, 30 kW.", "# Dispatch: dispatch arbitrage",
                          "# Price curve: each substation's JEPX area price. Source: JEPX"]
    assert [r[3] for r in lines[-4:]] == list(scenario_export.ARBITRAGE_KPIS)
    assert lines[-4][3:] == ["arbitrage_revenue_yen", "label arbitrage_revenue_yen", "", "547500", ""]
    props = _connection_file("an arbitrage store alone", "geojson")
    assert props["arbitrage_revenue_lost_to_margin_yen.with_project"] == 0
    _, combined = _connection_file("a load then the same arbitrage store", "csv")
    assert [r[3] for r in combined if r[3].startswith("part2.arbitrage")] == [f"part2.{k}" for k in scenario_export.ARBITRAGE_KPIS]
    assert next(r[6] for r in combined if r[3] == "part2.arbitrage_revenue_lost_to_margin_yen") == "456250"
    notes, plain = _connection_file("a schedule store alone", "csv")
    assert not any("Price curve" in n for n in notes) and not any("arbitrage" in r[3] for r in plain)


def test_the_same_spec_again_and_with_a_default_written_out_is_the_same_run_and_the_trigger_is_idempotent(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    app = write_app(tmp_path, store, airflow)
    written_out = {**SPEC, "base_case": {**SPEC["base_case"], "alias": "champion"}}
    answers = [post(app, body) for body in (SPEC, SPEC, written_out)]
    assert {a["status"] for a in answers} == {202} and len({a["body"] for a in answers}) == 1 and store.inserts == 1
    assert len([p for p in airflow.posts if p[0].endswith("/dagRuns")]) == 3 and len(airflow.runs) == 1      # retried, answered 409, one DAG run
    assert [line["decision"] for line in audit()] == ["accepted", "reused", "reused"]


def test_a_reused_run_that_is_no_longer_queued_is_not_triggered_again(tmp_path, audit):
    store, airflow = FakeStore(), FakeAirflow()
    app = write_app(tmp_path, store, airflow)
    first = json.loads(post(app, SPEC)["body"])
    store.rows[0] |= {"status": "succeeded", "base_build": "b1"}                         # screened on the newest sealed build
    again = post(app, SPEC)
    assert again["status"] == 202 and json.loads(again["body"]) == {**first, "status": "succeeded"}
    assert len([p for p in airflow.posts if p[0].endswith("/dagRuns")]) == 1


@pytest.mark.parametrize("screened", ["b0", None])
def test_a_succeeded_run_on_an_earlier_build_or_none_recorded_is_not_reused_and_a_new_run_starts(tmp_path, audit, screened):
    """#1742: the reuse is keyed on the input build as well as the spec. The newest sealed build is FixtureStore's b1."""
    store, airflow = FakeStore(), FakeAirflow()
    app = write_app(tmp_path, store, airflow)
    first = json.loads(post(app, SPEC)["body"])
    store.rows[0] |= {"status": "succeeded", "base_build": screened}
    again = json.loads(post(app, SPEC)["body"])
    assert again["run_id"] != first["run_id"] and again["status"] == "queued" and store.inserts == 2
    assert [line["decision"] for line in audit()] == ["accepted", "accepted"]


def test_no_succeeded_run_is_reused_when_the_newest_build_cannot_be_read(tmp_path, audit):
    class Down(FixtureStore):
        def version(self):
            raise OSError("no database")

    store, airflow = FakeStore(), FakeAirflow()
    client = dag_runs.DagRuns(airflow_env(tmp_path), post=airflow)
    app = api.create_app(Down(), resolve=RESOLVE, scenario_runs=lambda: store, dag_runs=client)
    first = json.loads(post(app, SPEC)["body"])
    assert store.calls[0][-1] is None and json.loads(post(app, SPEC)["body"]) == first   # an open run is still reused
    store.rows[0] |= {"status": "succeeded", "base_build": "b1"}
    assert json.loads(post(app, SPEC)["body"])["run_id"] != first["run_id"] and store.inserts == 2


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_a_token_with_no_organisation_or_two_is_403_and_neither_the_store_nor_airflow_is_called(tmp_path, audit, organization):
    store, airflow = FakeStore(), FakeAirflow()
    got = post(write_app(tmp_path, store, airflow), SPEC, organization=organization)
    assert got["status"] == 403 and json.loads(got["body"])["refusedBy"] == "organisation"
    assert store.calls == [] and airflow.posts == []
    assert [(line["decision"], line["organisation"], line["spec_hash"], line["run_id"]) for line in audit()] == [("no-organisation", None, None, None)]


def _over_the_cost_cap():
    stations = RUN_COST_MAX // MODIFICATIONS_MAX + 1                            # stations x modifications over the cap, within MODIFICATIONS_MAX
    return [{"type": "add_load", "station_id": f"S{i % stations}", "size_kw": 1} for i in range(MODIFICATIONS_MAX)]


@pytest.mark.parametrize("body", [
    {**SPEC, "modifications": [SPEC["modifications"][0]] * (MODIFICATIONS_MAX + 1)},
    {**SPEC, "modifications": _over_the_cost_cap()},
    {**SPEC, "modifications": [{"type": "add_nothing", "station_id": "A/1"}]},
    {"base_case": {"model_name": "estimate"}},
    b"not json",
    # strict at the boundary: no lax coercion of what the published schema types as number or integer
    {**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": "500"}]},
    {**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": True}]},
    {**SPEC, "base_case": {**SPEC["base_case"], "weather_year": 2024.0}},
    {**SPEC, "base_case": {**SPEC["base_case"], "weather_year": "2024"}},
    # a non-firm share: a firm load with one, and one sent as a string (#1770)
    {**SPEC, "modifications": [{**LOAD, "connection": "firm", "non_firm_share": 0.3}]},
    {**SPEC, "modifications": [{**LOAD, "non_firm_share": "0.3"}]},
    # a custom profile: of another length than the weather year's hours, without its shape, or a shape with another profile
    {**SPEC, "modifications": [{**LOAD, "profile": "custom", "shape_kw": SHAPE[:-24]}]},
    {**SPEC, "modifications": [{**LOAD, "profile": "custom", "shape_kw": SHAPE + SHAPE[:24]}]},
    {**SPEC, "modifications": [{**LOAD, "profile": "custom"}]},
    {**SPEC, "modifications": [{**LOAD, "profile": "flat", "shape_kw": SHAPE}]},
    # a storage operating schedule (#1968): without its plan, a plan with another dispatch, of zeros, or of another length
    {**SPEC, "modifications": [{**STORE, "dispatch": "schedule"}]},
    {**SPEC, "modifications": [{**STORE, "schedule_kw": PLAN}]},
    {**SPEC, "modifications": [{**STORE, "dispatch": "schedule", "schedule_kw": [0.0] * HOURS_FY2024}]},
    {**SPEC, "modifications": [{**STORE, "dispatch": "schedule", "schedule_kw": PLAN + PLAN[:24]}]},
    # a price curve (#2048): with another dispatch, past the bound, or of another length; without it the store trades the area price (#2102)
    {**SPEC, "modifications": [{**STORE, "price_yen_per_kwh": PRICE}]},
    {**SPEC, "modifications": [{**STORE, "dispatch": "arbitrage", "price_yen_per_kwh": [1e4] * HOURS_FY2024}]},
    {**SPEC, "modifications": [{**STORE, "dispatch": "arbitrage", "price_yen_per_kwh": PRICE + PRICE[:24]}]},
    # a repeated member name (I-JSON, RFC 7493 §2.3), nested and at the top
    b'{"base_case": {"model_name": "estimate", "weather_year": 2024}, "modifications": '
    b'[{"type": "add_pv", "station_id": "A/1", "size_kw": 0, "size_kw": 500}]}',
    b'{"base_case": {"model_name": "estimate", "weather_year": 2024}, "base_case": {"model_name": "estimate", "weather_year": 2024}, '
    b'"modifications": [{"type": "add_pv", "station_id": "A/1", "size_kw": 500}]}',
])
def test_a_body_out_of_bounds_or_of_the_wrong_shape_is_422_and_nothing_is_stored(tmp_path, audit, body):
    store, airflow = FakeStore(), FakeAirflow()
    got = post(write_app(tmp_path, store, airflow), body)
    assert got["status"] == 422 and store.calls == [] and airflow.posts == []
    assert_security_headers(got, 422)
    assert [(line["decision"], line["spec_hash"], line["organisation"]) for line in audit()] == [("invalid", None, ORG)]


@pytest.mark.parametrize("write, sent, content", [
    ("submit", {"body": b"", "length": SPEC_JSON_BYTES_MAX + 1}, scenarios.INVALID),                                  # over the bound
    ("submit", {"body": {**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": "500"}]}}, scenarios.INVALID),  # a number as a string
    ("submit", {"body": b'{"base_case": {"model_name": "estimate", "weather_year": 2024}, "base_case": {"model_name": "estimate", '
                        b'"weather_year": 2024}, "modifications": [{"type": "add_pv", "station_id": "A/1", "size_kw": 500}]}'},
     scenarios.INVALID),                                                                                                 # a repeated member name
    ("rename", {"body": {"display_name": "a\nb"}}, scenarios.INVALID_NAME),                                              # an invalid run name
])
def test_a_refused_write_body_is_logged_body_invalid_and_answered_as_before(tmp_path, audit, write, sent, content):
    """ASVS 5.0 V16.3.3, the OWASP Logging Vocabulary's input_validation_fail: the row names the refusal; the caller sees the same 422 and its
    code and message (the submit's as an RFC 9457 problem, #1911)."""
    seen = []
    if write == "submit":
        got = post(write_app(tmp_path, log=seen.append), **sent)
        answer = json.loads(got["body"])
        assert got["headers"][b"content-type"] == b"application/problem+json"
        assert {k: answer[k] for k in content} == content and answer["status"] == 422 and len(answer["errors"]) == 1
    else:
        got = post(make_app(FakeRuns(), log=seen.append), path=PATH.format(run_id=DONE), method="PATCH", **sent)
        assert got["body"] == json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    assert got["status"] == 422
    assert [(e["status"], e["refusal"]) for e in seen] == [(422, "body-invalid")]


# ---- the submit's 422 says where (#1911): RFC 9457 problem details, one RFC 6901 pointer per error ---------------------------------------------------
def problem(tmp_path, body):
    """The submit's 422 for `body`: its problem's errors as (pointer, detail), after the problem's fixed members and media type are checked."""
    got = post(write_app(tmp_path), body)
    answer = json.loads(got["body"])
    assert got["status"] == 422 and got["headers"][b"content-type"] == b"application/problem+json"
    assert {k: v for k, v in answer.items() if k != "errors"} == scenarios.PROBLEM and scenarios.PROBLEM["code"] == "invalid"
    assert all(set(e) == {"pointer", "detail"} for e in answer["errors"]) and len(answer["errors"]) <= scenarios.ERRORS_MAX
    return [(e["pointer"], e["detail"]) for e in answer["errors"]], got["body"]


@pytest.mark.parametrize("body, want", [
    ({"base_case": {"model_name": "estimate"}, "modifications": SPEC["modifications"]}, [("/base_case/weather_year", "Field required")]),
    ({**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": "500"}]}, [("/modifications/0/size_kw", "Input should be a valid number")]),
    (b"not json", [("", "Invalid JSON: expected ident at line 1 column 2")]),
    (b'{"base_case": {"model_name": "estimate", "weather_year": 2024}, "base_case": {"model_name": "estimate", "weather_year": 2024}}',
     [("", scenarios.REPEATED)]),
    ({**SPEC, "parameters": {"a/b~c": 1}}, [("/parameters/a~1b~0c", "String should match pattern '" + NAME_PATTERN + "'")]),
])
def test_a_refused_spec_names_each_failing_field_by_a_json_pointer(tmp_path, audit, body, want):
    assert problem(tmp_path, body)[0] == want
    assert [line["decision"] for line in audit()] == ["invalid"]


def test_a_spec_with_more_errors_than_the_cap_answers_the_first_twenty(tmp_path, audit):
    body = {**SPEC, "modifications": [{**LOAD, "profile": "custom", "shape_kw": ["x"] * 25}]}
    found, _ = problem(tmp_path, body)
    assert len(found) == scenarios.ERRORS_MAX == 20
    assert found == [(f"/modifications/0/shape_kw/{i}", "Input should be a valid number") for i in range(20)]


def test_no_submitted_value_is_echoed_in_the_refusal(tmp_path, audit):
    sentinel = "SENTINEL-7f3a"
    for body in (
        {**SPEC, "modifications": [{**SPEC["modifications"][0], "size_kw": sentinel}]},
        {**SPEC, "modifications": [{**SPEC["modifications"][0], "station_id": sentinel + " !"}]},
        {**SPEC, "modifications": [{**SPEC["modifications"][0], "type": sentinel}]},
        {**SPEC, "base_case": {**SPEC["base_case"], "weather_year": sentinel}},
        {**SPEC, "parameters": {"p": {"x": sentinel}}},
    ):
        found, raw = problem(tmp_path, body)
        assert found and sentinel.encode() not in raw, found
    assert problem(tmp_path, {**SPEC, "modifications": [{**SPEC["modifications"][0], "type": sentinel}]})[0] == [
        ("/modifications/0", scenarios.FIXED_DETAIL["union_tag_invalid"])]


def test_the_detail_of_a_specs_own_message_cuts_any_quoted_text():
    error = {"type": "value_error", "msg": "Value error, parameter 'SENTINEL': an integer of magnitude beyond 2**53 - 1"}
    assert scenarios.detail_of(error) == "Value error, parameter '…': an integer of magnitude beyond 2**53 - 1"
    assert scenarios.json_pointer(("modifications", 0, "add_pv", "size_kw"), {"modifications": [{"type": "add_pv"}]}) == "/modifications/0/size_kw"


# ---- the byte bound, read on the wire (ASVS 5.0 V15.2.2) -----------------------------------------------------------------------------------------
CHUNK = 1_000_003                                                       # does not divide the bound: the last chunk read straddles it
OVER_THE_BOUND = [b"x" * CHUNK] * 100                                    # offered: about 100 MB, the same chunk object, so nothing is allocated
READS_AT_MOST = math.ceil(SPEC_JSON_BYTES_MAX / CHUNK) + 1


def _refused(tmp_path, audit, **sent):
    """The over-bound answer: 422, the problem with one error at the body's pointer, one `invalid` audit line, a store and Airflow never asked;
    the `receive` calls made."""
    store, airflow, seen = FakeStore(), FakeAirflow(), []
    got = post(write_app(tmp_path, store, airflow, log=seen.append), b"", **sent)
    over = {**scenarios.PROBLEM, "errors": [{"pointer": "", "detail": scenarios.OVER_THE_BOUND}]}
    assert got["status"] == 422 and json.loads(got["body"]) == over and store.calls == [] and airflow.posts == []
    assert got["body"] == json.dumps(over, separators=(",", ":")).encode()      # byte for byte, in the problem's member order (#1935 shares its builder)
    assert [(line["decision"], line["spec_hash"], line["organisation"]) for line in audit()] == [("invalid", None, ORG)]
    assert [(e["method"], e["status"]) for e in seen] == [("POST", 422)]
    return got


def test_the_over_bound_answer_is_an_invalid_specs_problem_at_the_bodys_pointer(tmp_path, audit):
    over = _refused(tmp_path, audit, length=SPEC_JSON_BYTES_MAX + 1)
    invalid = post(write_app(tmp_path), b"not json")
    headers = [{k: v for k, v in answered(got)[1] if k != b"content-length"} for got in (over, invalid)]
    assert headers[0] == headers[1] and headers[0][b"content-type"] == b"application/problem+json"
    assert [[e["pointer"] for e in json.loads(got["body"])["errors"]] for got in (over, invalid)] == [[""], [""]]


def test_a_content_length_over_the_bound_is_refused_before_any_read_so_no_middleware_drains_the_body(tmp_path, audit):
    # zero calls to receive: neither the disclosure middleware, the access log nor the framework read the body before the route
    assert _refused(tmp_path, audit, length=SPEC_JSON_BYTES_MAX + 1, parts=OVER_THE_BOUND)["receives"] == 0


@pytest.mark.parametrize("length", ["abc", "-1", "1e9", "+5", "", " 5", "5 ", "٥", "1" * 5000,
                                    "0" * 5000 + str(SPEC_JSON_BYTES_MAX + 1)])
def test_a_content_length_that_is_not_plain_digits_is_refused_without_reading(tmp_path, audit, length):
    assert _refused(tmp_path, audit, length=length, parts=[json.dumps(SPEC).encode()])["receives"] == 0


def test_a_content_length_padded_with_thousands_of_zeros_is_parsed_stripped_and_its_body_read(tmp_path, audit):
    # int() of the unstripped 5,000-digit header would raise (CPython's 4,300-digit limit); the stripped form is the declared length
    raw = json.dumps(SPEC).encode()
    got = post(write_app(tmp_path), raw, parts=[raw], length="0" * 5000 + str(len(raw)))
    assert got["status"] == 202 and got["receives"] == 1
    assert [line["decision"] for line in audit()] == ["accepted"]


def test_a_chunked_body_with_no_content_length_is_refused_at_the_first_chunk_past_the_bound(tmp_path, audit):
    assert 0 < _refused(tmp_path, audit, parts=OVER_THE_BOUND)["receives"] <= READS_AT_MOST


def test_a_content_length_smaller_than_the_body_sent_is_refused_once_the_counted_bytes_pass_the_bound(tmp_path, audit):
    assert 0 < _refused(tmp_path, audit, length=10, parts=OVER_THE_BOUND)["receives"] <= READS_AT_MOST


@pytest.mark.parametrize("declared", [False, True])
def test_a_valid_spec_in_many_small_chunks_is_202_and_read_once_through(tmp_path, audit, declared):
    raw = json.dumps(SPEC).encode()
    parts = [raw[i:i + 7] for i in range(0, len(raw), 7)]
    got = post(write_app(tmp_path), raw, parts=parts, length=len(raw) if declared else None)
    assert got["status"] == 202 and got["receives"] == len(parts)
    assert [line["decision"] for line in audit()] == ["accepted"]


def test_a_body_at_the_bound_is_read_and_left_to_the_model(tmp_path, audit):
    store = FakeStore()
    got = post(write_app(tmp_path, store), b"", parts=[b" " * SPEC_JSON_BYTES_MAX], length=SPEC_JSON_BYTES_MAX)
    assert got["status"] == 422 and got["receives"] == 1 and store.calls == []   # read whole, then the model's 422 for a body that is not JSON


def test_the_api_reads_a_request_body_only_through_the_bounded_reader():
    for module in (REPO / "dt" / "api").rglob("*.py"):
        text = module.read_text(encoding="utf-8")
        assert "request.body()" not in text and "request.json()" not in text and "request.form(" not in text, module
        if module.name != "body.py":
            assert ".stream()" not in text, module


def test_over_the_quota_is_429(tmp_path, audit):
    store, seen = FakeStore(quota=0), []
    got = post(write_app(tmp_path, store, log=seen.append), SPEC)
    assert got["status"] == 429 and json.loads(got["body"]) == scenarios.QUOTA and store.inserts == 0
    assert_security_headers(got, 429)
    assert [line["decision"] for line in audit()] == ["quota"]
    assert [(e["status"], e["refusal"]) for e in seen] == [(429, "quota")]  # the denial is a named event in the access log (ASVS 5.0 V16.3.2)


def test_no_audit_location_is_503_and_nothing_is_called(tmp_path, monkeypatch):
    monkeypatch.delenv(disclosure.AUDIT_ENV, raising=False)
    store, airflow = FakeStore(), FakeAirflow()
    got = post(write_app(tmp_path, store, airflow), SPEC)
    assert got["status"] == 503 and store.calls == [] and airflow.posts == []


@pytest.mark.parametrize("env", [{}, {dag_runs.URL_ENV: "http://airflow:8080"}, None])
def test_no_airflow_settings_is_503_and_no_insert(tmp_path, audit, env):
    store = FakeStore()
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: store) if env is None else write_app(tmp_path, store, env=env)
    assert post(app, SPEC)["status"] == 503 and store.calls == []
    assert [line["decision"] for line in audit()] == ["unavailable"]


def test_a_trigger_that_fails_is_503_the_row_stays_queued_and_a_resubmit_triggers_again(tmp_path, audit):
    store, broken = FakeStore(), FakeAirflow(fail=True)
    got = post(write_app(tmp_path, store, broken), SPEC)
    assert got["status"] == 503 and store.inserts == 1 and store.rows[0]["status"] == "queued"
    assert "s3cret" not in got["body"].decode()
    airflow = FakeAirflow()
    again = post(write_app(tmp_path, store, airflow), SPEC)
    assert again["status"] == 202 and store.inserts == 1 and len(airflow.runs) == 1
    run_id = str(store.rows[0]["run_id"])
    assert [(line["decision"], line["run_id"]) for line in audit()] == [("unavailable", run_id), ("reused", run_id)]


@pytest.mark.parametrize("status", [401, 403, 500])
def test_the_client_raises_on_any_other_answer_and_on_a_missing_credentials_file(tmp_path, status):
    def refusing(url, body, headers, method="POST"):
        return (201, {"access_token": "tok"}) if url.endswith("/auth/token") else (status, None)

    with pytest.raises(dag_runs.TriggerFailed, match=str(status)):
        dag_runs.DagRuns(airflow_env(tmp_path), post=refusing).trigger(MINE)
    with pytest.raises(dag_runs.TriggerFailed, match="credentials file") as e:
        dag_runs.DagRuns({dag_runs.URL_ENV: "http://x", dag_runs.CREDENTIALS_ENV: str(tmp_path / "absent")}, post=refusing).trigger(MINE)
    assert "absent" not in str(e.value)


# ---- the cancel: POST /v1/scenarios/runs/{run_id}:cancel (#2189) ----------------------------------------------------------------------------------
def cancel(app, run_id, **claims):
    got = post(app, b"", path=scenarios.CANCEL_PATH.format(run_id=run_id), **claims)
    return got["status"], json.loads(got["body"])


def held_runs(*rows):
    """A FakeStore holding (run id, organisation, subject, status) rows, as the write route sees them."""
    store = FakeStore(quota=1)
    for run_id, organisation, subject, status in rows:
        key = uuid.UUID(run_id)
        store.rows.append({"run_id": key, "organisation": organisation, "status": status, "spec_hash": "h", "created_at": WHEN, "updated_at": WHEN})
        store.owners[key] = subject
    return store


def test_a_member_cancels_their_own_queued_run_a_second_cancel_answers_the_same_and_the_slot_is_free_again(tmp_path, audit):
    store, airflow = FakeStore(quota=1), FakeAirflow()
    app = write_app(tmp_path, store, airflow)
    run_id = json.loads(post(app, SPEC)["body"])["run_id"]
    other = {**SPEC, "modifications": [{"type": "add_pv", "station_id": "A/1", "size_kw": 600}]}
    assert post(app, other)["status"] == 429                                                         # the one slot is held
    status, body = cancel(app, run_id)
    assert status == 200 and body == {"run_id": run_id, "status": "cancelled", "spec_hash": spec_hash(ScenarioSpec.model_validate(SPEC)),
                                      "created_at": "2026-12-15T01:02:03.000004Z", "updated_at": "2026-12-15T01:02:03.000000Z"}
    assert airflow.runs[dag_runs.dag_run_id(run_id)]["state"] == "failed"                            # its DAG run is stopped
    assert airflow.posts[-1][0].endswith(f"/api/v2/dags/scenario_run/dagRuns/scenario__{run_id}")
    assert cancel(app, run_id) == (200, body)                                                       # the same answer again
    again = post(app, SPEC)                                                                          # the slot is free, and the cancelled run is not reused
    assert again["status"] == 202 and json.loads(again["body"])["status"] == "queued" and json.loads(again["body"])["run_id"] != run_id
    assert post(app, other)["status"] == 429                                                         # the new run holds the slot
    new = json.loads(again["body"])["run_id"]
    assert [(line["decision"], line["run_id"]) for line in audit()] == [
        ("accepted", run_id), ("quota", None), ("cancelled", run_id), ("cancelled", run_id), ("accepted", new), ("quota", None)]
    assert all(line["spec_hash"] is None for line in audit() if line["decision"] == "cancelled")
    assert ("cancel", ORG, "u1", run_id) in store.calls                                              # the token's organisation and subject


def test_a_running_run_is_cancelled_and_a_dag_run_airflow_does_not_have_is_200(tmp_path, audit):
    store = held_runs((MINE, ORG, "u1", "running"))
    status, body = cancel(write_app(tmp_path, store), MINE)                                          # Airflow answers 404: no DAG run of that id
    assert (status, body["status"]) == (200, "cancelled") and store.rows[0]["status"] == "cancelled"


def test_a_stop_that_fails_is_logged_and_the_cancel_is_still_200(tmp_path, audit, caplog):
    store = held_runs((MINE, ORG, "u1", "queued"))
    status, body = cancel(write_app(tmp_path, store, FakeAirflow(fail=True)), MINE)
    assert (status, body["status"]) == (200, "cancelled") and [line["decision"] for line in audit()] == ["cancelled"]
    assert "the scenario run's DAG run was not stopped: StopFailed" in caplog.text and "s3cret" not in caplog.text
    status, _ = cancel(write_app(tmp_path, store, env={}), MINE)                                    # no Airflow settings: the row is still the truth
    assert status == 200


def test_a_colleagues_run_is_403_an_ended_run_409_not_cancellable_and_the_rest_the_one_404_each_one_audit_line(tmp_path, audit):
    store = held_runs((MINE, ORG, "u2", "queued"), (DONE, ORG, "u1", "succeeded"), (UNKNOWN, ORG, "u1", "failed"), (THEIRS, OTHER, "u1", "queued"))
    seen, airflow = [], FakeAirflow()
    app = write_app(tmp_path, store, airflow, log=seen.append)
    assert cancel(app, MINE) == (403, scenarios.NOT_YOURS)
    for ended in (DONE, UNKNOWN):
        assert cancel(app, ended) == (409, {"code": "not_cancellable", "message": "the run has ended: only a queued or running run is cancelled"})
    for absent in (THEIRS, str(uuid.UUID(int=99))):
        assert cancel(app, absent) == (404, {"code": "not-found", "message": "not found"})
    assert [row["status"] for row in store.rows] == ["queued", "succeeded", "failed", "queued"] and airflow.posts == []   # nothing changed, nothing stopped
    assert [(line["decision"], line["run_id"]) for line in audit()] == [
        ("not-owner", None), ("not-cancellable", DONE), ("not-cancellable", UNKNOWN), ("not-found", None), ("not-found", None)]
    assert [(e["method"], e["status"], e["refusal"]) for e in seen] == [
        ("POST", 403, "run-not-owned"), ("POST", 409, "run-not-cancellable"), ("POST", 409, "run-not-cancellable"),
        ("POST", 404, "run-not-found"), ("POST", 404, "run-not-found")]
    malformed = post(app, b"", path=scenarios.CANCEL_PATH.format(run_id="not-a-uuid"))              # the contract's 404, before the route
    assert malformed["status"] == 404 and len(audit()) == 5


@pytest.mark.parametrize("organization", [..., [], [ORG, OTHER]])
def test_a_cancel_without_one_organisation_is_403_and_a_store_that_fails_is_503(tmp_path, organization, audit):
    store = held_runs((MINE, ORG, "u1", "queued"))
    assert cancel(write_app(tmp_path, store), MINE, organization=organization) == (403, scenarios.NO_ORGANISATION)
    assert [c for c in store.calls if c[0] == "cancel"] == [] and [line["decision"] for line in audit()] == ["no-organisation"]
    app = api.create_app(FixtureStore(), resolve=RESOLVE, scenario_runs=lambda: pubstore.ScenarioRuns(env={}))
    assert cancel(app, MINE)[0] == 503 and [line["decision"] for line in audit()][-1] == "unavailable"


def test_the_cancel_does_not_collide_with_the_runs_get_and_patch_and_declares_its_organisation_scoped_write(tmp_path, audit):
    store = held_runs((MINE, ORG, "u1", "queued"))
    runs = FakeRuns()
    app = write_app(tmp_path, store)
    cancel_path = scenarios.CANCEL_PATH.format(run_id=MINE)
    assert post(app, b"", path=cancel_path)["status"] == 200
    for method in ("GET", "PATCH", "PUT", "DELETE"):                                                # no other method on the cancel's path
        assert post(app, b"", path=cancel_path, method=method)["status"] in (404, 405)
    assert post(app, b"", path=PATH.format(run_id=MINE))["status"] == 405                            # a POST on the run itself is still no route
    assert get(make_app(runs), MINE)["status"] == 200 and rename(make_app(runs), MINE, {"display_name": NAME})[0] == 200
    assert [c for c in runs.calls if len(c) == 4] == [(ORG, "u1", MINE, NAME)]                       # the PATCH reached the rename, not the cancel
    route = next(r for r in app.routes if getattr(r, "path", "") == scenarios.CANCEL_PATH)
    assert route.methods == {"POST"}
    assert route.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: [], api.WRITES_ORGANISATION_KEY: ["scenario.scenario_run"]}


@pytest.mark.parametrize("method, path", [("PUT", RUNS), ("PATCH", RUNS), ("DELETE", RUNS), ("POST", f"{RUNS}/{MINE}"), ("POST", "/v1/stations"),
                                          ("POST", "/v1/scenarios")])
def test_every_other_writing_method_and_path_is_405_and_logged(tmp_path, audit, method, path):
    seen, store = [], FakeStore()
    got = post(write_app(tmp_path, store, log=seen.append), SPEC, path=path, method=method)
    assert got["status"] == 405 and store.calls == [] and audit() == []
    assert [(e["method"], e["path"], e["status"], e["refusal"]) for e in seen] == [(method, path, 405, "method-not-allowed")]


def test_the_access_log_records_the_post_with_its_subject(tmp_path, audit):
    seen = []
    post(write_app(tmp_path, log=seen.append), SPEC, sub="pseudonym-9")
    assert [(e["method"], e["path"], e["status"], e["subject"]) for e in seen] == [("POST", RUNS, 202, "pseudonym-9")]


def test_the_write_route_declares_its_organisation_scoped_write():
    route = next(r for r in make_app().routes if getattr(r, "path", "") == RUNS and "POST" in r.methods)
    assert route.methods == {"POST"}
    assert route.openapi_extra == {api.GRAIN_KEY: "area_hourly", api.READS_KEY: [], api.WRITES_ORGANISATION_KEY: ["scenario.scenario_run"]}
    for bad in (["pub.station"], ["scenario.scenario_run; drop"]):
        with pytest.raises(ValueError):
            api.route("area_hourly", [], organisation_writes=bad)
