"""GET /v1/bundle and GET /v1/findings/opening (checklist items 2 to 4: the call every screen opens with)."""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402
from test_api_store import make_store  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import disclose  # noqa: E402
from dt.api import store as pubstore  # noqa: E402


def get(audience, path="/v1/bundle", query=""):
    _, store = make_store()
    reply = call(api.create_app(store, resolve=resolve), path, audience=audience, query=query)
    return reply["status"], json.loads(reply["body"])


def test_the_member_bundle_is_the_contract_shape_with_nothing_internal():
    status, b = get("partner")
    assert status == 200 and b["audience"] == "member" and b["headroomKinds"] == ["reverse", "load"]
    assert [u["key"] for u in b["units"]] == ["A/1", "A/2"] and b["areas"] == ["A", "B"]
    assert b["areaNames"]["A"] == {"en": "Area A", "ja": "A"} and b["serviceAreasHref"] == "/v1/service-areas/3f9c2a1b4d5e"
    assert b["legendScale"] == 11.5 and b["asOf"] == "2026-10-22"
    assert b["year"] == {"fiscalYear": 2024, "start": "2024-04-01", "hours": 24 * 365}  # FY2024, April 2024 to March 2025
    assert "runId" not in b and "runId" not in b["opening"] and all("layer" not in u for u in b["units"])
    assert not disclose.hidden_paths(b)


def test_the_bundle_year_is_the_served_runs_own_from_its_build_record_read_once_per_run():
    """#1924: a FY2027 run (a leap February) serves its own year and 8,784 hours, in the same shape; the year is read from metadata.build_info once and kept."""
    db, store = make_store()
    db.fiscal_year = 2027
    app = api.create_app(store, resolve=resolve)
    for _ in range(2):
        reply = call(app, "/v1/bundle", audience="partner")
        assert reply["status"] == 200 and json.loads(reply["body"])["year"] == {"fiscalYear": 2027, "start": "2027-04-01", "hours": 8784}
    assert [sql for _, sql in db.calls].count(pubstore.RUN_YEAR) == 1  # a sealed run's year never changes
    db, store = make_store()
    db.fiscal_year = None
    assert call(api.create_app(store, resolve=resolve), "/v1/bundle", audience="partner")["status"] == 500  # a record without a year is an incomplete build


def test_fy_pins_the_bundle_to_a_published_year_and_its_service_areas_href_carries_it():
    """#1935: omitted, the latest published year (FY2025); fy=2024 the FY2024 build, its follow-up href pinned to it; a year without a sealed build the 404 problem."""
    from test_api_store import make_years_store
    seen = []
    app = api.create_app(make_years_store()[1], resolve=resolve, log=seen.append)
    latest = json.loads(call(app, "/v1/bundle", audience="internal")["body"])
    assert latest["runId"] == "r25" and latest["year"]["fiscalYear"] == 2025 and latest["serviceAreasHref"] == "/v1/service-areas/3f9c2a1b4d5e"
    for audience in ("partner", "internal"):
        pinned = json.loads(call(app, "/v1/bundle", audience=audience, query="fy=2024")["body"])
        assert pinned["year"]["fiscalYear"] == 2024 and pinned["serviceAreasHref"] == "/v1/service-areas/3f9c2a1b4d5e?fy=2024"
        assert pinned.get("runId", "r24") == "r24" and not (audience == "partner" and disclose.hidden_paths(pinned))
    redirect = call(app, "/v1/service-areas", audience="partner", query="fy=2024")
    assert redirect["status"] == 307 and redirect["headers"][b"location"] == b"/v1/service-areas/3f9c2a1b4d5e?fy=2024"
    problem = {"code": "fiscal-year-unknown", "message": api.YEAR_UNKNOWN["message"], "type": "about:blank", "title": "Not Found", "status": 404}
    del seen[:]
    for path, audience, query in (("/v1/bundle", "partner", "fy=2026"), ("/v1/bundle", "partner", "fy=2031"), ("/v1/findings/opening", "partner", "fy=2026"),
                                  ("/v1/bundle", "internal", "run_id=r24&fy=2025")):
        got = call(app, path, audience=audience, query=query)
        assert got["status"] == 404 and got["headers"][b"content-type"] == b"application/problem+json" and json.loads(got["body"]) == problem, (path, query)
    assert [e["refusal"] for e in seen] == ["fiscal-year-unknown"] * 4 and "fiscal-year-unknown" in api.REFUSALS
    del seen[:]
    for query in ("fy=abc", "fy=1999", "fy=2024&fy=2025"):
        assert call(app, "/v1/bundle", audience="partner", query=query)["status"] == 400, query
    assert [e["refusal"] for e in seen] == ["parameter-invalid"] * 3


def test_the_bundle_carries_the_export_limits_from_the_policy_and_null_where_the_policy_defines_none(monkeypatch):
    from dt import disclosure
    real = disclosure.policy()
    status, b = get("partner")
    assert status == 200 and b["exportLimits"] == {"series": real["series_export"]["max_stations"], "list": (real.get("station_list_export") or {}).get("max_stations")}
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 7}, station_list_export={"max_stations": 11}))
    assert get("authenticated")[1]["exportLimits"] == {"series": 7, "list": 11} and get("internal")[1]["exportLimits"] == {"series": 7, "list": 11}
    monkeypatch.setattr(disclosure, "policy", lambda: {k: v for k, v in real.items() if k not in ("series_export", "station_list_export")})
    assert get("partner")[1]["exportLimits"] == {"series": None, "list": None}


def test_the_bundle_counts_for_each_area_the_stations_the_series_route_would_write_and_flags_no_unit(monkeypatch):
    status, b = get("partner")
    assert status == 200 and set(b["seriesExportableByArea"]) == set(b["areas"]) and all(isinstance(n, int) for n in b["seriesExportableByArea"].values())
    assert all("seriesExportable" not in u for u in b["units"])
    from dt.api import app as app_module
    expected = {a: 0 for a in b["areas"]}
    for u in b["units"]:
        if app_module.series_left_out({"has_series": u["hasSeries"]}) is None:
            expected[u["area"]] += 1
    assert b["seriesExportableByArea"] == expected                                    # the route's own function, not a copy
    monkeypatch.setattr(app_module, "series_left_out", lambda s: "no_series")
    assert get("partner")[1]["seriesExportableByArea"] == {a: 0 for a in b["areas"]}


def test_a_unit_carries_the_fields_the_screens_read_and_leaves_out_what_it_does_not_have():
    _, b = get("partner")
    first, second = b["units"]
    assert first == {"key": "A/1", "name": "Alpha", "area": "A", "municipality": "M", "municipalityCode": "20213", "centre": [139.5, 35.5], "hasSeries": True, "rankingEligible": True,
                     "loadHeadroomEligible": True, "reverseHeadroomEligible": True, "operatingCapacityMw": 40.0, "operatingCapacitySource": "opcap_mva",
                     "capacity": 40.0, "capacitySource": "opcap_mva", "basis": "model estimate"}
    assert second["centre"] is None and second["operatingCapacityMw"] is None and second["capacity"] is None and second["hasSeries"] is False and second["flagReason"] == "no-capacity"
    assert second["municipalityCode"] is None, "a station with no code (every station of a run loaded before migrate_pub_010) serves null, never a missing key"
    assert second["reverseHeadroomEligible"] is False and "basis" not in second


def test_the_internal_bundle_adds_the_run_id_and_the_engine_layer_only():
    _, member = get("partner")
    _, internal = get("internal")
    assert internal["audience"] == "internal" and internal["runId"] == "r1" and internal["opening"]["runId"] == "r1" and internal["units"][0]["layer"] == "z1"
    stripped = json.loads(json.dumps(internal))
    stripped.pop("runId"), stripped["opening"].pop("runId"), stripped["units"][0].pop("layer"), stripped.pop("audience"), member.pop("audience")
    assert stripped == member


def test_the_opening_finding_is_the_contract_shape_and_the_same_in_the_bundle_and_alone():
    _, b = get("partner")
    status, alone = get("partner", "/v1/findings/opening")
    assert status == 200 and alone == b["opening"]
    assert alone == {"areas": [{"area": "A", "shareBelowZero": 0.5}], "marginPp": 2, "station": {"unitKey": "A/1", "net": -4.5, "hour": 3},
                     "hour": {"hour": 3, "labelKey": "opening.hourLabel"}, "agreed": True, "asOf": "2026-10-22"}


def test_a_member_may_not_name_a_run_for_either_path():
    for path in ("/v1/bundle", "/v1/findings/opening"):
        assert get("partner", path, "run_id=r1")[0] == 400


def test_a_unit_index_that_is_not_the_service_areas_index_stops_the_bundle():
    db, store = make_store()
    real = db.__call__

    def shifted(view, sql, params=()):
        rows = real(view, sql, params)
        return [dict(r, frame_col=r["frame_col"] + 1) for r in rows] if sql.startswith("SELECT s.station_key, s.utility, s.name, s.municipality") else rows
    store.query = shifted
    with pytest.raises(RuntimeError, match="unit index"):
        store.bundle(None, "member")


@pytest.mark.parametrize("missing", ["legend_scale_mw", "service_area_content_hash"])
def test_a_run_without_its_legend_scale_or_geometry_hash_fails_loudly(missing):
    db, store = make_store()
    real = db.__call__

    def without(view, sql, params=()):
        if "FROM metadata.build_definition" in sql and params[1] == missing:
            return []
        return real(view, sql, params)
    store.query = without
    with pytest.raises(RuntimeError, match="incomplete|records no"):
        store.bundle(None, "member")


@pytest.mark.parametrize("body", [{"hour": None, "areas": [], "station": None, "margin_pp": 2, "agreed": True}])
def test_an_opening_finding_with_no_hour_or_station_fails_loudly_and_no_finding_at_all_does_too(body):
    db, store = make_store()
    real = db.__call__
    store.query = lambda view, sql, params=(): [{"body": body}] if "key = 'opening_finding'" in sql else real(view, sql, params)
    with pytest.raises(RuntimeError, match="no hour or no station"):
        store.opening("r1", "2026-10-22", "member")
    store.query = lambda view, sql, params=(): [] if "key = 'opening_finding'" in sql else real(view, sql, params)
    with pytest.raises(RuntimeError, match="no opening finding"):
        store.opening("r1", "2026-10-22", "member")


def test_the_member_statements_read_only_tables_the_member_role_may_select():
    db, store = make_store()
    call(api.create_app(store, resolve=resolve), "/v1/bundle", audience="partner")
    assert db.calls and all(view == "member" for view, _ in db.calls)
    assert not [sql for _, sql in db.calls if "pub_internal." in sql]


def test_the_unit_statement_reads_the_municipality_code_without_naming_a_column_that_may_not_exist_yet():
    """The API is deployed before migrate_pub_010 is applied and a run loaded before it has no code. A plain `s.municipality_code` would fail on a database without the column;
    `to_jsonb(s) ->> 'municipality_code'` gives null there and the value once the column exists. Both halves are held."""
    from dt.api import store as pubstore
    assert "(to_jsonb(s) ->> 'municipality_code') AS municipality_code" in pubstore.BUNDLE_UNITS
    assert "s.municipality_code" not in pubstore.BUNDLE_UNITS
