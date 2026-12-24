"""The API's disclosure layer: what a member is never shown, and the guards on it (decision 0033, design note section 14; widened by decision 0038).

No database and no HTTP client: the application is called as an ASGI app, so no dependency is added. The store is a fixture with a z1 station, a z2
station and a station with no capacity; the audience resolver reads a test-only header, which the production resolver must never do.
"""
import asyncio
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.api import app as api  # noqa: E402
from dt.api import disclose  # noqa: E402

Z1, Z2, NOCAP, SMALL = "AREA_A/S01", "AREA_C/S02", "AREA_C/S03", "AREA_A/S09"


class FixtureStore:
    capacities = {Z1: 40.0, Z2: 30.0, NOCAP: None, SMALL: 5.0}
    layers = {Z1: "z1", Z2: "z2", NOCAP: "z2", SMALL: "z1"}

    def version(self):
        return {"buildId": "b1", "contractVersion": "0.2.1"}

    def headroom(self, key, kind, run_id, view=None):
        if self.capacities.get(key) is None or (kind == "load" and self.layers[key] != "z1"):
            return None
        return {"unitKey": key, "kind": kind, "layer": self.layers[key], "capacity": self.capacities[key], "capacitySource": "opcap_mva",
                "reached90": 12.5, "aboveCapacity": False, "exceedsCapacity": False, "median": 20.0, "hoursAbove": 0,
                "lowest": {"hour": 5, "value": 1.0}, "duration": [1.0] * 8760, "gridlines": [10.0], "runId": "r1", "asOf": "2026-10-22",
                "claimId": "c1", "basis": "model estimate"}

    def no_record(self, key, kind, view=None):
        if key not in self.capacities:
            return {"code": "not-found", "message": "not found"}
        return {"code": "no-record", "message": "no value", "memberReason": "noOwnSeries", "reason": "no-capacity"}

    def headroom_map(self, kind, run_id, view=None):
        return {"kind": kind, "values": [1.0, None], "reasons": [None, "series-shared"], "memberReasons": [None, "noOwnSeries"], "scale": 30.0,
                "runId": "r1", "asOf": "2026-10-22", "units": [{"key": Z1, "loadHeadroomEligible": True, "flagReason": "compared", "layer": "z1"}]}


def resolve(scope):
    for k, v in scope["headers"]:
        if k == b"x-test-audience":
            return v.decode()
    return None


def call(app, path, audience=None, method="GET", query="", headers=None, body=b""):
    headers = ([(b"x-test-audience", audience.encode())] if audience else []) + [(k.encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": method, "path": path, "query_string": query.encode(), "headers": headers, "http_version": "1.1",
             "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": ""}
    out = {"body": b""}

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"], out["headers"], out["raw"] = message["status"], dict(message["headers"]), list(message["headers"])
        else:
            out["body"] += message.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out


def make(log=None):
    return api.create_app(FixtureStore(), resolve=resolve, log=log)


def test_only_get_and_head_are_served_and_every_other_method_is_405_before_anything_else():
    app = make()
    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        r = call(app, "/healthz", method=method)
        assert r["status"] == 405 and r["headers"][b"allow"] == b"GET, HEAD", method
    assert call(app, "/healthz")["status"] == 200


def test_a_request_with_no_resolved_audience_is_refused_except_on_the_open_paths():
    app = make()
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 401
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="nobody", query="kind=reverse")["status"] == 401
    assert call(app, "/healthz")["status"] == 200 and call(app, "/v1/version")["status"] == 401
    assert api.create_app(FixtureStore())                                          # the default resolver exists and refuses everyone
    assert call(api.create_app(FixtureStore()), f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=reverse")["status"] == 401


def test_a_resolver_that_raises_resolves_nobody():
    app = api.create_app(FixtureStore(), resolve=lambda scope: 1 / 0)
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 401


def test_a_member_sees_the_basis_marker_and_the_reasons_but_never_the_engine_layer_at_any_depth_and_internal_still_gets_all():
    app = make()
    member = json.loads(call(app, f"/v1/stations/{Z1}/headroom", audience="authenticated", query="kind=reverse")["body"])
    assert member["reached90"] == 12.5 and member["basis"] == "model estimate" and "layer" not in member
    assert disclose.hidden_paths(member) == []
    internal = json.loads(call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=reverse")["body"])
    assert internal["basis"] == "model estimate" and internal["layer"] == "z1"
    mapm = json.loads(call(app, "/v1/headroom/map", audience="partner", query="kind=reverse")["body"])
    assert disclose.hidden_paths(mapm) == [] and mapm["memberReasons"] == [None, "noOwnSeries"] and mapm["reasons"] == [None, "series-shared"]
    assert mapm["units"][0]["loadHeadroomEligible"] is True and mapm["units"][0]["flagReason"] == "compared" and "layer" not in mapm["units"][0]
    mapi = json.loads(call(app, "/v1/headroom/map", audience="internal", query="kind=reverse")["body"])
    assert mapi["reasons"] == [None, "series-shared"] and mapi["units"][0]["flagReason"] == "compared" and mapi["units"][0]["layer"] == "z1"


def test_a_member_gets_the_two_word_reason_and_the_full_reason_and_none_of_the_forbidden_keys():
    r = call(make(), f"/v1/stations/{NOCAP}/headroom", audience="partner", query="kind=reverse")
    body = json.loads(r["body"])
    assert r["status"] == 404 and body["memberReason"] == "noOwnSeries" and body["reason"] == "no-capacity"
    assert disclose.hidden_paths(body) == [] and "layer" not in body
    internal = json.loads(call(make(), f"/v1/stations/{NOCAP}/headroom", audience="internal", query="kind=reverse")["body"])
    assert internal["reason"] == "no-capacity" and internal["memberReason"] == "noOwnSeries"


def test_a_member_may_ask_for_the_load_side_of_headroom_and_gets_the_record_with_the_basis_marker_and_no_layer():
    app = make()
    r = call(app, f"/v1/stations/{Z1}/headroom", audience="authenticated", query="kind=load")
    body = json.loads(r["body"])
    assert r["status"] == 200 and body["kind"] == "load" and body["reached90"] == 12.5 and body["basis"] == "model estimate"
    assert "layer" not in body and disclose.hidden_paths(body) == []
    no_load = call(app, f"/v1/stations/{Z2}/headroom", audience="authenticated", query="kind=load")          # a z2 station has no load record
    assert no_load["status"] == 404 and json.loads(no_load["body"])["reason"] == "no-capacity"
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=load")["status"] == 200
    mapm = call(app, "/v1/headroom/map", audience="partner", query="kind=load")
    assert mapm["status"] == 200 and json.loads(mapm["body"])["kind"] == "load"


def test_a_member_body_loses_only_the_hidden_keys_and_keeps_the_load_kind_and_the_eligibility_flags():
    body = {"headroomKinds": ["load", "reverse"], "units": [{"loadHeadroomEligible": True, "reverseHeadroomEligible": True, "x": 1, "layer": "z1"}],
            "items": [{"kind": "load", "v": 1, "basis": "model estimate"}, {"kind": "reverse", "v": 2, "runId": "r1"}]}
    assert disclose.for_audience(body, "member") == {"headroomKinds": ["load", "reverse"], "units": [{"loadHeadroomEligible": True, "reverseHeadroomEligible": True, "x": 1}],
                                                     "items": [{"kind": "load", "v": 1, "basis": "model estimate"}, {"kind": "reverse", "v": 2}]}
    assert disclose.for_audience(body, "internal") is body
    assert disclose.for_audience(body, "something-else") != body                       # an unknown audience gets the member view


def test_decision_0038_widens_the_member_view_by_exactly_these_keys_and_keeps_the_rest_hidden():
    widened = {"flagReason", "basis", "reasons", "reason", "tier", "validationTier", "ineligibleReason", "load"}
    kept = {"seriesBasis", "layer", "mainSha", "tierNotesSha256", "runId", "estimateVersion", "buildId", "_provenance", api.READS_INTERNAL_KEY}
    assert disclose.MEMBER_HIDDEN == kept and not (widened & disclose.MEMBER_HIDDEN)
    body = {k: 1 for k in widened | kept}
    assert set(disclose.for_audience(body, "member")) == widened
    assert set(disclose.for_audience({"a": [{"b": {k: 1 for k in kept}}]}, "member")["a"][0]["b"]) == set()           # at every depth


def test_the_served_openapi_document_names_what_the_member_view_reads_and_never_what_only_the_internal_view_reads():
    """/v1/openapi.json is an open path, so every caller gets the member view: x-reads stays, x-reads-internal is removed at every depth."""
    app = make()
    whole = json.dumps(app.openapi())
    assert api.READS_INTERNAL_KEY in whole and "pub_internal." in whole                  # the application declares it (the route snapshot pins it)
    for audience in (None, "partner", "internal"):
        r = call(app, "/v1/openapi.json", audience=audience)
        body = r["body"].decode("utf-8")
        assert r["status"] == 200 and api.READS_KEY in body and api.READS_INTERNAL_KEY not in body and "pub_internal" not in body, audience


def test_a_declared_read_outside_its_schemas_stops_startup():
    from fastapi import FastAPI

    def planted(extra):
        a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

        @a.get("/v1/x", openapi_extra={api.GRAIN_KEY: "area_hourly", **extra})
        def x():
            return {}
        return a

    for extra in ({api.READS_KEY: ["pub_internal.finding"]}, {api.READS_KEY: ["pub.finding"], api.READS_INTERNAL_KEY: ["pub.finding"]},
                  {api.READS_KEY: ["validation.truth"]}):
        with pytest.raises(RuntimeError, match="pub_internal"):
            api.check_routes(planted(extra))
    with pytest.raises(RuntimeError, match="immutable routes"):                         # a body cached for every audience reads nothing internal
        api.check_routes(planted({api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.area"], api.READS_INTERNAL_KEY: ["pub_internal.finding"]}))
    api.check_routes(planted({api.READS_KEY: ["pub.finding"], api.READS_INTERNAL_KEY: ["pub_internal.finding"]}))


def test_the_helper_that_checks_for_leaks_finds_each_forbidden_key():
    assert disclose.hidden_paths({"a": [{"layer": 1}], "b": {"runId": "x"}, "c": [{"kind": "load"}]}) == ["/a/0/layer", "/b/runId"]
    assert disclose.hidden_paths({"a": [{"kind": "reverse", "basis": "model estimate"}]}) == []


def test_every_route_has_a_declared_grain_or_is_open_and_a_route_added_without_one_stops_startup():
    app = make()
    api.check_routes(app)
    from fastapi import FastAPI
    bare = FastAPI()

    @bare.get("/v1/new-thing")
    def new_thing():
        return {}

    with pytest.raises(RuntimeError, match="new-thing"):
        api.check_routes(bare)


def test_the_small_station_is_served_to_an_external_audience_like_any_other():
    app = make()
    assert call(app, f"/v1/stations/{SMALL}/headroom", audience="partner", query="kind=reverse")["status"] == 200
    assert call(app, f"/v1/stations/{SMALL}/headroom", audience="internal", query="kind=reverse")["status"] == 200


def test_the_access_log_is_written_for_allowed_and_refused_requests_and_a_failing_log_refuses_the_request():
    seen = []
    app = make(log=seen.append)
    call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")
    call(app, f"/v1/stations/{Z1}/headroom", audience="nobody", query="kind=reverse")
    call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=load")
    assert [(e["status"], e["refusal"]) for e in seen] == [(200, None), (401, "unauthorised:unresolved"), (200, None)]

    def broken(entry):
        raise OSError("log database unreachable")

    assert call(make(log=broken), f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")["status"] == 503
    assert call(make(log=broken), f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=load")["status"] == 503


def test_the_audience_is_the_one_value_claim_of_a_token_meant_for_this_api_and_nothing_else_resolves():
    from dt.api import audience as a
    for value in ("internal", "authenticated", "partner"):
        assert a.audience_from_claims({"aud": ["account", "pgdt-api"], "audience": value}) == value
        assert a.audience_from_claims({"aud": "pgdt-api", "audience": value}) == value
    for bad in ({"aud": "pgdt-api", "audience": "public"}, {"aud": "pgdt-api", "audience": ["internal"]}, {"aud": "pgdt-api"},
                {"aud": "other", "audience": "internal"}, {"audience": "internal"}, {"aud": [], "audience": "internal"}, None, "internal"):
        assert a.audience_from_claims(bad) is None, bad
    resolve_it = a.resolver_from_verified_claims(lambda scope: {"aud": "pgdt-api", "audience": "partner"})
    assert resolve_it({}) == "partner"
    app = api.create_app(FixtureStore(), resolve=resolve_it)
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 200
    assert call(api.create_app(FixtureStore(), resolve=lambda s: "public"), f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 401


class NormalisingStore(FixtureStore):
    """A store that normalises the kind (case, spaces), as a real one may: the guard must not rely on the spelling."""

    def headroom(self, key, kind, run_id, view=None):
        return super().headroom(key, kind.strip().lower(), run_id)

    def headroom_map(self, kind, run_id, view=None):
        return super().headroom_map(kind.strip().lower(), run_id)


@pytest.mark.parametrize("query", ["kind=Load", "kind=LOAD", "kind=load%20", "kind=reverse&kind=Load", "kind=reverse&kind=reverse", "kind=reverse&kind=load", "kind=", "kind=other", ""])
def test_a_member_gets_the_fixed_404_for_any_kind_that_is_not_exactly_reverse_or_load(query):
    app = api.create_app(NormalisingStore(), resolve=resolve)
    fixed = disclose.FIXED_404
    for path in (f"/v1/stations/{Z1}/headroom", f"/v1/stations/{Z2}/headroom", f"/v1/stations/{NOCAP}/headroom", "/v1/stations/NOPE/headroom", "/v1/headroom/map"):
        r = call(app, path, audience="authenticated", query=query)
        assert (r["status"], r["body"]) == (404, fixed), (path, query)
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=Load")["status"] == 400   # outside the contract's enum (#1672)


def test_a_store_that_leaks_the_layer_the_run_id_or_the_series_basis_is_stripped_by_the_middleware_itself():
    class Leaky(FixtureStore):
        def headroom(self, key, kind, run_id, view=None):
            got = super().headroom(key, kind, run_id)
            return {**got, "seriesBasis": "own", "estimateVersion": "e", "buildId": "b", "nested": {"layer": "z2", "runId": "r"}}

    body = json.loads(call(api.create_app(Leaky(), resolve=resolve), f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=load")["body"])
    assert disclose.hidden_paths(body) == [] and body["nested"] == {} and "layer" not in body and body["basis"] == "model estimate"


def test_head_is_served_on_the_same_path_with_the_same_disclosure_and_an_empty_body():
    app = make()
    path = f"/v1/stations/{Z1}/headroom"
    got = call(app, path, audience="partner", method="HEAD", query="kind=reverse")
    assert got["status"] == 200 and got["body"] == b""
    assert call(app, path, audience="partner", method="HEAD", query="kind=load")["status"] == 200
    assert call(app, path, audience="partner", method="HEAD", query="kind=Load")["status"] == 404
    assert call(app, path, audience="partner", method="HEAD", query="kind=Load")["body"] == b""      # the status carries it, no body at all
    assert call(app, path, method="HEAD", query="kind=reverse")["status"] == 401


def test_the_log_carries_the_real_audience_name_and_a_401_is_logged_without_the_token():
    seen = []
    app = make(log=seen.append)
    call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")
    call(app, f"/v1/stations/{Z1}/headroom", audience="authenticated", query="kind=Load")
    call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=load")
    call(app, f"/v1/stations/{Z1}/headroom", audience="nobody", query="kind=reverse")
    assert [(e["audience"], e["status"], e["refusal"]) for e in seen] == [
        ("partner", 200, None), ("authenticated", 404, "headroom-kind"), ("internal", 200, None), ("public", 401, "unauthorised:unresolved")]
    assert all(e["audience"] in ("internal", "authenticated", "partner", "public") for e in seen)          # what metadata.access_log accepts
    assert all(set(e) == {"audience", "method", "path", "status", "refusal", "subject", "bytes", "request_id"} for e in seen)
    assert all(e["subject"] is None for e in seen) and all(isinstance(e["bytes"], int) and e["bytes"] > 0 for e in seen)      # this test resolver names no caller; every row says how much was sent


def test_every_refused_request_names_its_word_and_a_routes_own_word_is_never_replaced_by_the_status_table():
    """ASVS 5.0 V16.3.3: a 4xx row always names its refusal (the OWASP Logging Vocabulary's malicious_excess_404 counts the not-found rows);
    the caller is told nothing new."""
    seen = []
    app = make(log=seen.append)

    def typed(n: int) -> dict:
        return {"n": n}

    app.router.add_api_route("/v1/typed", typed, methods=["GET"])
    unmatched = call(app, "/v1/no-such-route", audience="internal")
    unknown = call(app, "/v1/stations/NOPE/headroom", audience="internal", query="kind=reverse")
    malformed = call(app, "/v1/typed", audience="internal", query="n=x")
    call(app, f"/v1/stations/{Z1}/headroom", audience="authenticated", query="kind=Load")
    call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=Load")
    assert (unmatched["status"], unmatched["body"]) == (404, disclose.FIXED_404) == (unknown["status"], unknown["body"])
    assert (malformed["status"], json.loads(malformed["body"])) == (400, {"code": "bad-request", "message": "a parameter is missing or malformed"})
    assert [(e["status"], e["refusal"]) for e in seen] == [
        (404, "not-found"), (404, "not-found"), (400, "request-invalid"), (404, "headroom-kind"), (400, "parameter-invalid")]
    assert set(api.STATUS_REFUSALS.values()) | {api.OTHER_4XX_REFUSAL} <= set(api.REFUSALS)


def test_a_framework_405_and_any_other_unnamed_4xx_carry_a_word():
    """A GET to a path the router holds for another method only is Starlette's 405, and a 4xx outside STATUS_REFUSALS (a 415) takes the
    catch-all word: no 4xx row is left without one, and the bodies stay the status's `{code, message}`."""
    from fastapi import HTTPException

    seen = []
    app = make(log=seen.append)

    def posted() -> dict:
        return {}

    def unsupported() -> dict:
        raise HTTPException(status_code=415)

    app.router.add_api_route("/v1/posted-only", posted, methods=["POST"])
    app.router.add_api_route("/v1/unsupported", unsupported, methods=["GET"])
    wrong_method = call(app, "/v1/posted-only", audience="internal")
    media = call(app, "/v1/unsupported", audience="internal")
    assert (wrong_method["status"], json.loads(wrong_method["body"])) == (405, {"code": "method-not-allowed", "message": "method not allowed"})
    assert (media["status"], json.loads(media["body"])) == (415, {"code": "unsupported-media-type", "message": "unsupported media type"})
    assert [(e["status"], e["refusal"]) for e in seen] == [(405, "method-not-allowed"), (415, "request-refused")]
    assert api.status_refusal(200) is None and api.status_refusal(500) is None and api.status_refusal(418) == "request-refused"


def test_a_401_row_never_carries_any_part_of_the_token():
    token = "eyJhbGciOiJSUzI1NiJ9.eyJhdWRpZW5jZSI6ImludGVybmFsIn0.c2lnbmF0dXJlLXNlY3JldA"
    seen = []

    def scope_resolver(scope):
        return None                                                    # an invalid token resolves nobody

    app = api.create_app(FixtureStore(), resolve=scope_resolver, log=seen.append)
    scope = {"type": "http", "method": "GET", "path": f"/v1/stations/{Z1}/headroom", "query_string": b"kind=reverse", "http_version": "1.1",
             "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": "",
             "headers": [(b"authorization", f"Bearer {token}".encode())]}
    out = {}

    async def send(message):
        out.setdefault("status", message.get("status"))

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    asyncio.run(app(scope, receive, send))
    assert out["status"] == 401 and len(seen) == 1 and seen[0]["audience"] == "public" and seen[0]["status"] == 401
    flat = json.dumps(seen[0])
    parts = token.split(".")
    assert not any(p in flat for p in parts + [token[:12], "Bearer"]), flat


def test_the_version_needs_a_valid_audience_and_a_member_never_sees_the_main_sha_or_the_tier_notes_hash():
    class Versioned(FixtureStore):
        def version(self):
            return {"buildId": "b1", "mainSha": "abc", "estimateVersion": "e", "tierNotesSha256": "t", "contractVersion": "0.4.1"}

    app = api.create_app(Versioned(), resolve=resolve)
    assert call(app, "/v1/version")["status"] == 401
    member = json.loads(call(app, "/v1/version", audience="partner")["body"])
    assert member == {"contractVersion": "0.4.1"}
    internal = json.loads(call(app, "/v1/version", audience="internal")["body"])
    assert internal["tierNotesSha256"] == "t" and internal["estimateVersion"] == "e" and internal["buildId"] == "b1"


def test_a_member_is_listed_the_fiscal_years_without_any_build_id_or_estimate_version():
    class Years(FixtureStore):
        def fiscal_years(self, view=None):
            return {"fiscalYears": [{"fiscalYear": 2025, "buildId": "b2", "builtAt": "2026-12-20T09:00:00", "estimateVersion": "e2", "default": True}]}

    app = api.create_app(Years(), resolve=resolve)
    assert call(app, "/v1/fiscal-years")["status"] == 401
    member = json.loads(call(app, "/v1/fiscal-years", audience="partner")["body"])
    assert member == {"fiscalYears": [{"fiscalYear": 2025, "builtAt": "2026-12-20T09:00:00", "default": True}]} and not disclose.hidden_paths(member)
    assert json.loads(call(app, "/v1/fiscal-years", audience="internal")["body"])["fiscalYears"][0]["buildId"] == "b2"


def test_one_caching_rule_for_every_route_and_audience_nothing_is_public_and_every_answer_varies_by_credential():
    app = make()
    paths = [("/healthz", ""), ("/v1/version", ""), (f"/v1/stations/{Z1}/headroom", "kind=reverse"), (f"/v1/stations/{Z1}/headroom", "kind=load"),
             (f"/v1/stations/{SMALL}/headroom", "kind=reverse"), ("/v1/stations/NOPE/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse"),
             ("/v1/headroom/map", "kind=Load"), ("/v1/openapi.json", "")]
    for audience in (None, "nobody", "authenticated", "partner", "internal"):
        for path, query in paths:
            got = call(app, path, audience=audience, query=query)
            cache = got["headers"][b"cache-control"].decode()
            assert "public" not in cache and cache == "no-store", (audience, path, query, cache)
            assert got["headers"][b"vary"] == b"Authorization", (audience, path)
    assert call(app, "/healthz", method="POST")["headers"][b"cache-control"] == b"no-store"          # a refused method too


POLICY = b"default-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; sandbox"


def assert_security_headers(got, label=None):
    """The API's one security rule (ASVS 5.0 V3.4.3, V3.4.4, V3.4.6, V3.2.1): exactly one deny-all policy and nosniff, and no X-Frame-Options."""
    names = [k.lower() for k, _ in got.get("raw", got["headers"].items())]
    assert names.count(b"content-security-policy") == 1 and names.count(b"x-content-type-options") == 1, (label, names)
    assert got["headers"][b"content-security-policy"] == POLICY and got["headers"][b"x-content-type-options"] == b"nosniff", label
    assert b"x-frame-options" not in names, label


def test_one_security_rule_for_every_route_and_audience_and_a_route_cannot_set_its_own_policy():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    app = make()
    paths = [("/healthz", ""), ("/v1/version", ""), (f"/v1/stations/{Z1}/headroom", "kind=reverse"), (f"/v1/stations/{Z1}/headroom", "kind=load"),
             (f"/v1/stations/{SMALL}/headroom", "kind=reverse"), ("/v1/stations/NOPE/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse"),
             ("/v1/headroom/map", "kind=Load"), ("/v1/openapi.json", "")]
    for audience in (None, "nobody", "authenticated", "partner", "internal"):
        for path, query in paths:
            for method in ("GET", "HEAD"):
                assert_security_headers(call(app, path, audience=audience, query=query, method=method), (audience, path, query, method))
    assert_security_headers(call(app, "/healthz", method="POST"), "405")
    assert_security_headers(call(make(log=lambda e: 1 / 0), "/v1/version", audience="partner"), "503")

    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/own", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def own():
        return JSONResponse({"x": 1}, headers={"Content-Security-Policy": "default-src *", "X-Content-Type-Options": "sniff"})

    got = call(api.finish_app(a, resolve, None), "/v1/own", audience="partner")
    assert got["status"] == 200 and json.loads(got["body"]) == {"x": 1}
    assert_security_headers(got, "planted")


def test_only_app_py_builds_a_content_disposition_so_every_file_name_passes_one_rule():
    builders = [p.relative_to(REPO).as_posix() for p in sorted((REPO / "dt" / "api").rglob("*.py")) if "content-disposition" in p.read_text(encoding="utf-8").lower()]
    assert builders == ["dt/api/app.py"]


@pytest.mark.parametrize("name", ["../../etc/passwd.csv", "a\r\nSet-Cookie: x=1.csv", "a\nb.csv", 'a".csv', "a;b=c.csv", "\N{CJK UNIFIED IDEOGRAPH-6771}\N{CJK UNIFIED IDEOGRAPH-4EAC}.csv", "\N{CJK UNIFIED IDEOGRAPH-6771}\N{CJK UNIFIED IDEOGRAPH-4EAC}_A.csv", ".csv",
                                  "x" * 300 + ".csv", "x.html", "", "a\\b.csv", "a\x00.csv", "pgdt_list_list_2026-10-22.geojson"])
def test_the_attachment_rule_refuses_a_hostile_name_or_makes_it_a_plain_ascii_one(name):
    try:
        got = api.attachment(name)
    except ValueError:
        return
    value = got["Content-Disposition"]
    assert list(got) == ["Content-Disposition"] and value.isascii() and value.startswith('attachment; filename="') and value.endswith('"')
    filename = value[len('attachment; filename="'):-1]
    assert api.DOWNLOAD_NAME.fullmatch(filename) and not any(c in filename for c in '/\\";') and all(32 < ord(c) < 127 for c in filename)


def test_the_attachment_rule_keeps_a_good_name_byte_for_byte_and_refuses_the_rest():
    assert api.attachment("pddt_whatif_A_1_2026-10-22_h3.csv") == {"Content-Disposition": 'attachment; filename="pddt_whatif_A_1_2026-10-22_h3.csv"'}
    assert api.attachment("../../etc/passwd.csv") == {"Content-Disposition": 'attachment; filename="etc_passwd.csv"'}
    for bad in (".csv", "", "x" * 300 + ".csv", "x.html", "\N{CJK UNIFIED IDEOGRAPH-6771}\N{CJK UNIFIED IDEOGRAPH-4EAC}.csv"):
        with pytest.raises(ValueError):
            api.attachment(bad)


def test_a_route_that_raises_on_its_file_name_gets_the_generic_500():
    from fastapi import FastAPI
    from fastapi.responses import Response

    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/own", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def own():
        return Response(b"x", headers=api.attachment("x.html"))

    got = call(api.finish_app(a, resolve, None), "/v1/own", audience="partner")
    assert got["status"] == 500 and b"content-disposition" not in got["headers"]


def test_a_route_that_declares_x_cache_immutable_is_kept_privately_and_a_route_cannot_set_its_own_cache_control():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    def planted(extra, header):
        a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

        @a.get("/v1/same", openapi_extra={api.GRAIN_KEY: "area_hourly", **extra})
        def same():
            return JSONResponse({"x": 1}, headers={"Cache-Control": header, "Vary": "Accept"})
        return api.finish_app(a, resolve, None)

    own = call(planted({}, "public, max-age=600"), "/v1/same", audience="partner")
    assert own["headers"][b"cache-control"] == b"no-store" and own["headers"][b"vary"] == b"Authorization"
    kept = call(planted({api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.service_area"]}, "public, max-age=600"), "/v1/same", audience="partner")
    assert kept["headers"][b"cache-control"] == b"private, max-age=31536000, immutable" and kept["headers"][b"vary"] == b"Authorization"


def test_an_immutable_route_must_read_only_what_the_member_role_may_read_and_its_body_must_not_change_under_member_disclosure():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    def planted(extra, content):
        a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

        @a.get("/v1/same", openapi_extra={api.GRAIN_KEY: "area_hourly", **extra})
        def same():
            return JSONResponse(content)
        return a

    for extra in ({api.CACHE_KEY: "immutable"}, {api.CACHE_KEY: "immutable", api.READS_KEY: []},
                  {api.CACHE_KEY: "immutable", api.READS_KEY: ["pub_internal.station_internal"]},
                  {api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.service_area", "pub_internal.station_rank_strict"]}):
        with pytest.raises(RuntimeError, match="immutable routes"):
            api.finish_app(planted(extra, {"x": 1}), resolve, None)
    ok = {api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.service_area", "metadata.build_definition"]}
    same = api.finish_app(planted(ok, {"x": 1}), resolve, None)
    for audience in ("partner", "internal"):
        got = call(same, "/v1/same", audience=audience)
        assert got["status"] == 200 and got["headers"][b"cache-control"] == b"private, max-age=31536000, immutable"
    # a body that member disclosure would change holds something audience-specific: it is neither cached nor served, to anyone
    leaky = api.finish_app(planted(ok, {"x": 1, "layer": "z1"}), resolve, None)
    for audience in ("partner", "internal"):
        got = call(leaky, "/v1/same", audience=audience)
        assert got["status"] == 500 and got["headers"][b"cache-control"] == b"no-store" and b"z1" not in got["body"]


def test_a_handler_that_raises_leaves_exactly_one_audit_row_with_status_500():
    """Issue 842. The row is written in the middleware's finally, so an exception the handler did not catch cannot skip it. The middleware answers the
    generic 500 (its traceback goes to the log, not to the server or the client) and the row says 500, refusal internal."""
    from fastapi import FastAPI

    seen = []
    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/boom", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def boom():
        raise RuntimeError("the store went away")

    app = api.finish_app(a, resolve, seen.append)
    for audience in ("partner", "internal"):
        seen.clear()
        got = call(app, "/v1/boom", audience=audience)
        assert got["status"] == 500 and got["body"] == api.INTERNAL, audience
        assert [(e["status"], e["method"], e["path"], e["refusal"]) for e in seen] == [(500, "GET", "/v1/boom", "internal")], audience
    seen.clear()
    assert call(app, "/v1/boom", audience="nobody")["status"] == 401 and [e["status"] for e in seen] == [401]          # a failed sign-in is still one row, and the handler never ran


def _request_id(got):
    """The answer's one X-Request-ID, checked to be a server-made UUID4."""
    import uuid
    values = [v for k, v in got["raw"] if k.lower() == b"x-request-id"]
    assert len(values) == 1, got["raw"]
    assert uuid.UUID(values[0].decode()).version == 4
    return values[0].decode()


def test_every_answer_carries_exactly_one_server_made_request_id_and_it_is_the_access_rows_key():
    """ASVS 5.0 V16.2.1, V16.2.4: one id per request, on the response, the access row and (below) every JSON log line; a client's id is never used."""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    seen = []
    app = make(log=seen.append)
    answers = [call(app, "/healthz"), call(app, "/v1/version"), call(app, "/v1/version", audience="partner"),
               call(app, "/v1/version", audience="partner", method="HEAD"), call(app, "/v1/stations/NOPE/headroom", audience="partner", query="kind=reverse"),
               call(app, "/healthz", method="POST"), call(make(log=lambda e: 1 / 0), "/v1/version", audience="partner")]
    assert [a["status"] for a in answers] == [200, 401, 200, 200, 404, 405, 503]
    ids = [_request_id(a) for a in answers]
    assert len(set(ids)) == len(ids)                                                          # two requests never share an id
    assert [e["request_id"] for e in seen] == ids[1:6]                                        # /healthz is open and unlogged; the 503's log raised

    planted = call(app, "/v1/version", audience="partner", headers={"X-Request-ID": "chosen-by-caller"})
    assert _request_id(planted) != "chosen-by-caller" and seen[-1]["request_id"] == _request_id(planted)

    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/own", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def own():
        return JSONResponse({"x": 1}, headers={"X-Request-ID": "set-by-route"})

    got = call(api.finish_app(a, resolve, None), "/v1/own", audience="partner")
    assert got["status"] == 200 and _request_id(got) != "set-by-route"


def test_a_500_leaves_one_json_line_and_one_access_row_with_the_id_the_client_sees_and_a_sync_route_logs_it_too():
    import io
    import logging

    from fastapi import FastAPI

    from dt.api import logjson

    seen = []
    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/boom", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def boom():                                                                               # sync: runs in AnyIO's worker thread
        logging.getLogger("dt.api.test_boom").warning("about to fail")
        raise RuntimeError("the store went away")

    app = api.finish_app(a, resolve, seen.append)
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(logjson.JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        got = call(app, "/v1/boom", audience="partner")
    finally:
        root.removeHandler(handler)
    lines = [json.loads(x) for x in buf.getvalue().splitlines()]
    rid = _request_id(got)
    assert got["status"] == 500 and got["body"] == api.INTERNAL and rid.encode() not in got["body"]
    assert [x["msg"] for x in lines if x["logger"] == "dt.api.test_boom"] == ["about to fail"]
    unhandled = [x for x in lines if x["msg"].startswith("unhandled exception")]
    assert len(unhandled) == 1 and {x["request_id"] for x in lines} == {rid}
    assert [(e["status"], e["request_id"]) for e in seen] == [(500, rid)]
    assert logjson.REQUEST_ID.get() is None                                                  # reset when the request ends


def test_the_row_carries_the_status_the_client_received_on_the_two_500_paths_of_the_middleware():
    """The immutable-body and the member-bytes refusals are decided after the handler returned 200; the row must say 500, once."""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse, Response

    seen = []
    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    ok = {api.CACHE_KEY: "immutable", api.READS_KEY: ["pub.service_area"]}

    @a.get("/v1/leaky", openapi_extra={api.GRAIN_KEY: "area_hourly", **ok})
    def leaky():
        return JSONResponse({"x": 1, "layer": "z1"})                                  # member disclosure would change it

    @a.get("/v1/raw", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def raw():
        return Response(b"\x00\x01", media_type="application/octet-stream")           # bytes on a route that did not declare byte reads

    @a.get("/v1/fine", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def fine():
        return JSONResponse({"x": 1})

    app = api.finish_app(a, resolve, seen.append)
    for path, want in (("/v1/leaky", 500), ("/v1/raw", 500), ("/v1/fine", 200)):
        seen.clear()
        got = call(app, path, audience="partner")
        assert got["status"] == want and [e["status"] for e in seen] == [want], path


def test_a_refused_method_is_logged_once_as_405_by_a_caller_nobody_resolved_open_paths_included():
    """The 405 is decided before the audience, so its row carries 'public' (the value metadata.access_log accepts for a caller with no audience) and the refusal word."""
    seen = []
    app = make(log=seen.append)
    for method, path in (("POST", "/v1/stations/x/headroom"), ("DELETE", "/healthz"), ("OPTIONS", "/v1/openapi.json")):
        seen.clear()
        got = call(app, path, method=method, audience="internal")
        assert got["status"] == 405 and got["headers"][b"allow"] == b"GET, HEAD"
        assert [{k: v for k, v in e.items() if k not in ("bytes", "request_id")} for e in seen] == [{"audience": "public", "method": method, "path": path, "status": 405, "refusal": "method-not-allowed", "subject": None}], (method, path)
    seen.clear()
    assert call(app, "/healthz")["status"] == 200 and call(app, "/healthz", method="HEAD")["status"] == 200 and seen == []             # an open path that is served is not logged

    def broken(entry):
        raise OSError("log database unreachable")

    assert call(make(log=broken), "/healthz", method="POST")["status"] == 503                                                           # no row, no answer: the same fail-closed rule


def test_the_open_paths_are_exactly_these_and_none_of_them_is_a_data_route():
    """Adding a path to OPEN_PATHS takes it out of the audit log and out of the grain check; this test makes that a visible edit."""
    assert api.OPEN_PATHS == frozenset({"/healthz", "/v1/openapi.json", "/docs", "/openapi.json"})
    app = make()
    for route in app.routes:
        if getattr(route, "path", "") in api.OPEN_PATHS:
            declared = getattr(route, "openapi_extra", None) or {}
            assert not {api.GRAIN_KEY, api.READS_KEY, api.MEDIA_KEY, api.CACHE_KEY} & set(declared), route.path                         # a route that declares any of these serves data


def test_a_member_response_has_no_run_id_at_any_depth_and_an_internal_one_still_has_it():
    app = make()
    for path, query in ((f"/v1/stations/{Z1}/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse")):
        member = json.loads(call(app, path, audience="partner", query=query)["body"])
        internal = json.loads(call(app, path, audience="internal", query=query)["body"])
        assert internal["runId"] == "r1", path
        assert "runId" not in member and disclose.hidden_paths(member) == [], path
        assert "runId" in disclose.MEMBER_HIDDEN


def test_a_member_that_sends_run_id_gets_one_fixed_400_whatever_the_value_and_internal_keeps_the_parameter():
    seen = []
    app = make(log=seen.append)
    answers = set()
    for audience in ("partner", "authenticated"):
        for query in ("kind=reverse&run_id=r1", "kind=reverse&run_id=", "kind=reverse&run_id=nope", "kind=reverse&run_id=a&run_id=b", "run_id=%72%31&kind=reverse"):
            got = call(app, f"/v1/stations/{Z1}/headroom", audience=audience, query=query)
            assert got["status"] == 400, (audience, query)
            answers.add((got["status"], got["body"], tuple(sorted((k, v) for k, v in got["headers"].items() if k != b"x-request-id"))))
    assert len(answers) == 1                                                                   # byte-identical, whatever the value, the spelling or the audience class
    (status, body, _), = answers
    assert body == b'{"code":"parameter-not-allowed","message":"parameter not allowed"}'
    assert {(e["status"], e["refusal"]) for e in seen} == {(400, "parameter-not-allowed")}   # and it is logged as such
    for path, query in (("/v1/stations", "q=a&run_id=r1"), ("/v1/aggregate", "variable=net&run_id=r1"), ("/v1/headroom/map", "kind=reverse&run_id=r1")):
        assert call(app, path, audience="partner", query=query)["body"] == body, path
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="internal", query="kind=reverse&run_id=r1")["status"] == 200
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")["status"] == 200
    assert call(app, "/v1/openapi.json", query="run_id=r1")["status"] == 200                 # an open path is not a data endpoint
    # load headroom is open to a member (decision 0038), so the run-id rule applies to it like to any other member request
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=load&run_id=r1")["body"] == body


def test_the_401_stands_when_the_log_is_down():
    def broken(entry):
        raise OSError("log database unreachable")

    app = make(log=broken)
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="nobody", query="kind=reverse")["status"] == 401
    assert call(app, f"/v1/stations/{Z1}/headroom", query="kind=reverse")["status"] == 401
    assert call(app, f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")["status"] == 503          # while a served request is refused


def test_a_load_body_is_an_ordinary_member_body_and_is_not_replaced_or_logged_as_a_refusal():
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    seen = []
    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/sneaky", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    def sneaky():
        return JSONResponse({"kind": "load", "reached90": 1.0, "layer": "z1"})

    app = api.finish_app(a, resolve, seen.append)
    got = call(app, "/v1/sneaky", audience="partner")
    assert got["status"] == 200 and json.loads(got["body"]) == {"kind": "load", "reached90": 1.0}          # the layer goes, the load record stays
    assert [(e["status"], e["refusal"]) for e in seen] == [(200, None)]


def test_a_cancelled_request_is_logged_as_aborted_and_the_cancellation_is_not_swallowed():
    from fastapi import FastAPI

    seen = []
    a = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @a.get("/v1/slow", openapi_extra={api.GRAIN_KEY: "area_hourly"})
    async def slow():
        raise asyncio.CancelledError()

    app = api.finish_app(a, resolve, seen.append)
    with pytest.raises(asyncio.CancelledError):
        call(app, "/v1/slow", audience="partner")
    assert [(e["status"], e["refusal"]) for e in seen] == [(500, "aborted")]


def test_a_log_writer_that_returns_an_awaitable_is_a_failed_write_not_a_written_row():
    """An async writer returns before it has written anything. The probe that found this got a 200 and no row; the rule is fail closed: 503, the fixed body."""
    import warnings

    calls = []

    async def async_writer(entry):
        calls.append(entry)

    with warnings.catch_warnings():
        warnings.simplefilter("error")                                                 # a coroutine left un-awaited would be a RuntimeWarning
        got = call(make(log=async_writer), f"/v1/stations/{Z1}/headroom", audience="partner", query="kind=reverse")
        import gc
        gc.collect()
    assert got["status"] == 503 and json.loads(got["body"]) == {"code": "unavailable", "message": "unavailable"} and b"reached90" not in got["body"]
    assert calls == []                                                                  # closed, never run
    assert call(make(log=async_writer), f"/v1/stations/{Z1}/headroom", audience="nobody", query="kind=reverse")["status"] == 401        # a 401 stands, as with a failing log
    assert call(make(log=lambda entry: asyncio.sleep(0)), "/healthz")["status"] == 200   # an open path is not logged, so an awaitable there is never made


def test_no_route_is_a_websocket():
    """The middleware handles http only and passes any other scope through unlogged and undisclosed. This test is the rule: a websocket route may be added only together
    with its own logging and disclosure, and then this test is changed on purpose."""
    from starlette.routing import WebSocketRoute

    assert not [r for r in make().routes if isinstance(r, WebSocketRoute)]


def test_a_member_response_has_no_estimate_version_at_any_depth_and_an_internal_one_still_has_it():
    assert "estimateVersion" in disclose.MEMBER_HIDDEN
    nested = {"estimateVersion": "e", "a": [{"b": {"estimateVersion": "e", "keep": 1}}], "builtAt": "2026-10-22T01:02:03"}
    member = disclose.for_audience(nested, disclose.MEMBER)
    assert "estimateVersion" not in json.dumps(member) and member["a"][0]["b"] == {"keep": 1} and member["builtAt"] == nested["builtAt"]
    assert disclose.for_audience(nested, disclose.INTERNAL) == nested


def strings_of(obj):
    """Every key and every string value at any depth."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from strings_of(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings_of(v)
    elif isinstance(obj, str):
        yield obj


def test_a_member_response_has_no_build_id_at_any_depth_and_an_internal_one_still_has_it():
    assert "buildId" in disclose.MEMBER_HIDDEN
    nested = {"buildId": "b1", "a": [{"b": {"buildId": "b1", "keep": 1}}], "builtAt": "2026-10-22T01:02:03"}
    member = disclose.for_audience(nested, disclose.MEMBER)
    assert "buildId" not in json.dumps(member) and member["a"][0]["b"] == {"keep": 1} and member["builtAt"] == nested["builtAt"]
    assert disclose.for_audience(nested, disclose.INTERNAL) == nested


def test_no_member_body_holds_the_run_id_as_a_value_whatever_the_field_is_called():
    app = make()
    for path, query in ((f"/v1/stations/{Z1}/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse"), ("/v1/version", "")):
        internal = list(strings_of(json.loads(call(app, path, audience="internal", query=query)["body"])))
        member = list(strings_of(json.loads(call(app, path, audience="partner", query=query)["body"])))
        assert "r1" in internal or "b1" in internal, path                                  # the fixture's run id is really in the internal body
        assert not {"r1", "b1"} & set(member), path


def test_a_member_response_has_no_provenance_block_at_any_depth_and_an_internal_one_still_has_it():
    """key_numbers.json carries `_provenance` with the table and the ten estimate run ids (the Reviewer, on Zetrach-Solution/power-grid-dt-history#867)."""
    assert "_provenance" in disclose.MEMBER_HIDDEN
    body = {"values": {"_provenance": {"ssot_run_ids": ["stage2_pvaware_fy2024_chubu"], "generated": "2026-10-16 13:59"}, "stations": {"headline": 5968}}, "fileSha256": "f"}
    member = disclose.for_audience(body, disclose.MEMBER)
    assert member == {"values": {"stations": {"headline": 5968}}, "fileSha256": "f"} and "stage2_pvaware" not in json.dumps(member)
    assert disclose.for_audience(body, disclose.INTERNAL) == body


def test_a_back_channel_logout_ends_the_session_at_the_api_and_its_next_request_is_401_session_ended():
    """ASVS 5.0 V7.4.1 (#1866): Keycloak posts the logout token with no bearer token; 200 no-store, then the session's access token is refused and logged."""
    from urllib.parse import urlencode

    sys.path.insert(0, str(REPO / "tests" / "unit"))
    from test_api_tokens import ISSUER, key_for, logout_token
    from test_api_tokens import make as access_token

    from dt.api import sessions, tokens
    ended = sessions.EndedSessions()
    rows = []
    app = api.create_app(FixtureStore(), resolve=tokens.resolver(tokens.Verifier(ISSUER, key_for, ended=ended)), log=rows.append,
                         logout=sessions.LogoutTokens(ISSUER, key_for, ended).accept)
    bearer = {"authorization": "Bearer " + access_token({"sid": "s1"})}
    form = {"content-type": "application/x-www-form-urlencoded"}
    path, logout = f"/v1/stations/{Z1}/headroom", api.BACKCHANNEL_LOGOUT_PATH
    assert call(app, path, query="kind=reverse", headers=bearer)["status"] == 200
    for body, headers in ((urlencode({"logout_token": "not.a.token"}), form), (urlencode({"logout_token": logout_token()}), {}),
                          (urlencode([("logout_token", logout_token())] * 2), form), (b"", form),
                          (urlencode({"logout_token": logout_token(headers={"kid": "k1"})}), form)):
        got = call(app, logout, method="POST", headers=headers, body=body.encode() if isinstance(body, str) else body)
        assert got["status"] == 400 and rows[-1]["refusal"] == "logout-token-invalid" and len(ended) == 0
    got = call(app, logout, method="POST", headers=form, body=urlencode({"logout_token": logout_token()}).encode())
    assert got["status"] == 200 and got["body"] == b"" and got["headers"][b"cache-control"] == b"no-store"
    assert rows[-1] | {"request_id": None} == {"audience": "public", "method": "POST", "path": logout, "status": 200, "refusal": None, "subject": None,
                                               "bytes": 0, "request_id": None}
    again = call(app, path, query="kind=reverse", headers=bearer)
    assert again["status"] == 401 and rows[-1]["refusal"] == "unauthorised:session-ended"
    assert call(app, path, query="kind=reverse", headers={"authorization": "Bearer " + access_token({"sid": "s2"})})["status"] == 200
    assert call(app, logout, method="GET")["status"] == 401                         # only the POST asks no bearer token
    unwired = call(make(), logout, method="POST", headers=form, body=urlencode({"logout_token": logout_token()}).encode())
    assert unwired["status"] == 503
