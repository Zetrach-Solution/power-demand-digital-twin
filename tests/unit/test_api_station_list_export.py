"""GET /v1/export/stations and /count: the substation grid's rows as one CSV or GeoJSON file (docs/design/spec-station-grid.md, Export; decision 0027 class 6, Zetrach-Solution/power-grid-dt-history#1190).

A byte route skips the JSON member disclosure, so what the file holds is proved here: the columns are fixed, the rows are the scope's in the register's order, an empty headroom is an
empty cell (never zero) with the grid's own member-safe sentence and nothing of the held-back designation, no run id or build id is in the file or its name, a stale or shifted list
is refused, every file made is recorded with the audit module, and the route stays off until the audit location is fit and a size limit is defined. The list rides in the URL as a
fixed-size bitmask, and the worst case is sent through the real server (uvicorn on h11) and not only through the application.
"""
import csv
import datetime
import io
import json
import pathlib
import socket
import sys
import threading
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt import disclosure  # noqa: E402
from dt.api import app as api  # noqa: E402
from dt.api import station_list_export as sle  # noqa: E402
from dt.api import store as pubstore  # noqa: E402

HASH = "abcdef012345"
POLY = {"type": "MultiPolygon", "coordinates": [[[[139.0, 35.0], [139.1, 35.0], [139.1, 35.1], [139.0, 35.0]]]]}
# frame_col order is the bundle's order; the file's order is the area's place (north_south), then the key
STATIONS = [
    dict(frame_col=0, station_key="B/1", utility="B", name="Bee", municipality="Mb", operating_capacity_mw=30.0, load_mw=12.5, generation_mw=7.0, member_reason=None, flag_reason=None,
         geometry=POLY, label_lon=139.0, label_lat=35.0),
    dict(frame_col=1, station_key="A/2", utility="A", name="=Aye", municipality="Ma", operating_capacity_mw=45.0, load_mw=None, generation_mw=None, member_reason="negativeDemand", flag_reason="negative-demand",
         geometry=None, label_lon=140.0, label_lat=36.0),
    dict(frame_col=2, station_key="A/1", utility="A", name="Alpha", municipality="Ma", operating_capacity_mw=20.0, load_mw=3.0, generation_mw=None, member_reason=None, flag_reason="held-back",
         geometry={"type": "Point", "coordinates": [141.0, 37.0]}, label_lon=141.0, label_lat=37.0),
    dict(frame_col=3, station_key="A/3", utility="A", name="Unplaced", municipality=None, operating_capacity_mw=None, load_mw=None, generation_mw=None, member_reason=None, flag_reason="no-covariates",
         geometry=None, label_lon=None, label_lat=None),
]
AREA_ORDER = {"B": 0, "A": 1}
# what no member file holds, in its bytes or its name (the scenario result's file is held to it too: test_api_scenario_runs.py)
HIDDEN = ("r1", "run_id", "runid", "buildid", "build id", "held", "tier", "basis", "layer", "estimateversion", "no-covariates", "negative-demand", "reason", "flag", HASH)
COPY = {"Export file, list, title": "The list as shown, built {built}.", "Export file, filters": "Filters in force: {filters}.", "Export file, filters, none": "Filters in force: none.",
        "Export file, list, units": "Each value is reached in {share}% of hours. No value is an empty cell.", "Export file, counts": "Substations in this file: {stations}.",
        "Headroom, caveat, member": "A screening value, built {built}.", "Headroom, caveat, member, lead": "Screening value only.", "Series export, terms": "For the member's own use.",
        "memberReason.noOwnSeries": "No series of its own.", "memberReason.negativeDemand": "Total demand is below zero in some hour."}


class Fake:
    def __init__(self, copy=COPY, build=HASH, no_date=False):
        self.calls, self.copy, self.build, self.no_date = [], copy, build, no_date

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}]
        if sql == "SELECT 1 FROM pub.service_area WHERE run_id = %s LIMIT 1":
            return [{"?column?": 1}]
        if "FROM metadata.build_definition" in sql and "service_area_content_hash" in str(params):
            return [{"value": self.build}]
        if "FROM pub.station s JOIN pub.area ar" in sql:
            where = sql.split("WHERE s.run_id = %s AND ")[1].split(" ORDER BY")[0]
            want = params[1]
            rows = [r for r in STATIONS if (r["frame_col"] in want if "frame_col" in where else r["utility"] == want if "s.utility" in where else r["station_key"] == want)]
            rows = sorted(rows, key=lambda r: (AREA_ORDER[r["utility"]], r["station_key"]))
            return [{k: v for k, v in r.items() if k != "frame_col" and (k in ("geometry", "label_lon", "label_lat") and "g.geometry" in sql or k not in ("geometry", "label_lon", "label_lat"))}
                    for r in rows]
        if "FROM pub.product_copy WHERE run_id = %s AND lang = %s AND key = ANY" in sql:
            return [{"key": k, "text": self.copy[k.partition(".")[2]]} for k in params[2] if k.partition(".")[2] in self.copy]
        if "FROM pub.key_number" in sql:
            return [{"key": "headroom.share_of_hours", "value": "90", "file_sha256": "x"}]
        if "(built_at AT TIME ZONE" in sql:
            return [] if self.no_date else [{"built": datetime.date(2026, 10, 22)}]
        raise AssertionError(sql)


@pytest.fixture
def on(tmp_path, monkeypatch):
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(tmp_path / "kept" / "audit.jsonl"))
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, station_list_export={"max_stations": 10}))
    return tmp_path / "kept" / "audit.jsonl"


def get(audience, query, path="/v1/export/stations", db=None):
    db = db or Fake()
    return db, call(api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve), path, audience=audience, query=query)


def parse(reply):
    text = reply["body"].decode("utf-8")
    assert text.startswith(chr(0xFEFF))
    lines = text[1:].split("\r\n")
    return [l for l in lines if l.startswith("# ")], list(csv.reader(io.StringIO("\r\n".join(l for l in lines if l and not l.startswith("# ")))))


def audit_lines(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_the_bitmask_is_fixed_in_size_and_round_trips_whatever_the_list():
    assert len(sle.mask(list(range(5968)))) == 995 and len(sle.mask([5967])) == 995 and len(sle.mask([0])) == 2
    for chosen in ([0], [5967], list(range(0, 5968, 2)), list(range(1, 5968, 2)), [3, 4, 9, 4000], list(range(5968))):
        assert sle.parse_units(sle.mask(chosen)) == sorted(set(chosen))
    for bad in ("", "!!", "A", "AAAA", "a" * 1101, "A=", None, 5):
        assert sle.parse_units(bad) is None


def test_a_list_file_holds_the_grids_columns_in_the_registers_order_with_empty_cells_not_zeros(on):
    _, reply = get("partner", f"scope=list&units={sle.mask([0, 1, 2, 3])}&build={HASH}&filters=Area%3A+A")
    assert reply["status"] == 200 and reply["headers"][b"content-type"] == b"text/csv; charset=utf-8"
    assert reply["headers"][b"content-disposition"] == b'attachment; filename="pgdt_list_list_2026-10-22.csv"'
    header, rows = parse(reply)
    assert tuple(rows[0]) == sle.COLUMNS == ("station_key", "station_name", "area", "municipality", "operating_capacity_mw", "headroom_load_mw", "headroom_generation_mw", "headroom_note", "caveat")
    assert [r[0] for r in rows[1:]] == ["B/1", "A/1", "A/2", "A/3"]                                          # area order, then key: not the grid's sort and not the bundle's index order
    by = {r[0]: r for r in rows[1:]}
    assert by["B/1"][4:] == ["30", "12.5", "7", "", "Screening value only."]
    assert by["A/2"][1] == "'=Aye" and by["A/2"][5:7] == ["", ""] and by["A/2"][7] == "Total demand is below zero in some hour." and by["A/2"][8] == ""
    assert by["A/1"][5:8] == ["3", "", ""] and by["A/1"][8] == "Screening value only."                      # a held-back flag is no note, and a load value alone still carries the caveat
    assert by["A/3"][3:] == ["", "", "", "", "No series of its own.", ""]                                       # no municipality, capacity or value: empty, never zero; the grid's own sentence for no-covariates
    assert header == ["# The list as shown, built 2026-10-22.", "# Filters in force: Area: A.", "# Each value is reached in 90% of hours. No value is an empty cell.",
                      "# Substations in this file: 4.", "# A screening value, built 2026-10-22.", "# For the member's own use."]


def test_no_filters_says_none_and_the_count_is_the_files_rows(on):
    _, reply = get("authenticated", f"scope=list&units={sle.mask([0, 2])}&build={HASH}")
    header, rows = parse(reply)
    assert "# Filters in force: none." in header and "# Substations in this file: 2." in header and len(rows) == 3
    _, counted = get("authenticated", f"scope=list&units={sle.mask([0, 2])}&build={HASH}", "/v1/export/stations/count")
    assert counted["status"] == 200 and json.loads(counted["body"]) == {"scope": "list", "stations": 2, "limit": 10, "fits": True, "builtOn": "2026-10-22"}


def test_area_and_station_scopes_and_the_file_names(on):
    _, reply = get("partner", "scope=area&area=A&lang=en")
    assert [r[0] for r in parse(reply)[1][1:]] == ["A/1", "A/2", "A/3"]
    assert reply["headers"][b"content-disposition"] == b'attachment; filename="pgdt_list_area_2026-10-22.csv"'
    _, one = get("partner", "scope=station&key=B/1&format=csv")
    assert [r[0] for r in parse(one)[1][1:]] == ["B/1"] and b"pgdt_list_station_2026-10-22.csv" in one["headers"][b"content-disposition"]


def test_nothing_hidden_is_in_the_file_or_its_name_and_the_held_back_designation_is_nowhere(on):
    for fmt in ("csv", "geojson"):
        _, reply = get("partner", f"scope=area&area=A&format={fmt}")
        text = (reply["body"] + reply["headers"][b"content-disposition"]).decode("utf-8").lower()
        for word in HIDDEN:
            assert word not in text, (fmt, word)


def test_geojson_carries_the_columns_the_service_area_the_point_and_the_header_member(on):
    _, reply = get("partner", f"scope=list&units={sle.mask([0, 1, 2, 3])}&build={HASH}&format=geojson")
    assert reply["status"] == 200 and reply["headers"][b"content-type"] == b"application/geo+json"
    assert reply["headers"][b"content-disposition"] == b'attachment; filename="pgdt_list_list_2026-10-22.geojson"'
    doc = json.loads(reply["body"])
    assert doc["type"] == "FeatureCollection" and [f["properties"]["station_key"] for f in doc["features"]] == ["B/1", "A/1", "A/2", "A/3"]
    geometry = {f["properties"]["station_key"]: f["geometry"] for f in doc["features"]}
    assert geometry["B/1"] == POLY and geometry["A/1"] == {"type": "Point", "coordinates": [141.0, 37.0]}
    assert geometry["A/2"] == {"type": "Point", "coordinates": [140.0, 36.0]} and geometry["A/3"] is None
    assert tuple(doc["features"][0]["properties"]) == sle.COLUMNS and doc["pgdt"]["builtOn"] == "2026-10-22" and doc["pgdt"]["counts"] == "Substations in this file: 4."


def test_a_stale_build_a_shifted_index_and_a_wrong_shape_are_refused(on):
    assert get("partner", f"scope=list&units={sle.mask([0])}&build=000000000000")[1]["status"] == 409
    assert get("partner", f"scope=list&units={sle.mask([0, 40])}&build={HASH}")[1]["status"] == 400            # unit 40 is not in the build
    for query in ("", "scope=other", "scope=list", f"scope=list&units={sle.mask([0])}", f"scope=list&units=!!&build={HASH}", f"scope=list&units={sle.mask([0])}&build=short",
                  "scope=area", "scope=area&area=A&key=A/1", "scope=area&area=A&area=B", "scope=area&area=A&format=xml", "scope=area&area=A&lang=fr", "scope=area&area=A&run_id=r1",
                  f"scope=list&units={sle.mask([0])}&build={HASH}&filters=" + "x" * 301, f"scope=list&units={sle.mask([0])}&build={HASH}&filters=a%0Ab"):
        assert get("partner", query)[1]["status"] == 400, query
    assert get("partner", "scope=area&area=ZZ")[1]["status"] == 404 and get("partner", "scope=station&key=ZZ/1")[1]["status"] == 404


def test_only_signed_in_callers_and_nothing_is_read_before_the_audience_answers(on):
    db, reply = get(None, "scope=area&area=A")
    assert reply["status"] == 401 and db.calls == []
    db, reply = get("nobody", "scope=area&area=A")
    assert reply["status"] in (401, 403) and not any("pub.station s" in sql for _, sql in db.calls)
    for audience in ("partner", "authenticated", "internal"):
        assert get(audience, "scope=area&area=A")[1]["status"] == 200


def test_it_stays_off_without_a_kept_audit_location_or_a_limit(tmp_path, monkeypatch):
    monkeypatch.delenv(disclosure.AUDIT_ENV, raising=False)
    db, reply = get("partner", "scope=area&area=A")
    assert reply["status"] == 503 and json.loads(reply["body"])["code"] == "not-available" and not any("pub.station s" in sql for _, sql in db.calls)
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(tmp_path / "kept" / "audit.jsonl"))
    assert get("partner", "scope=area&area=A")[1]["status"] == 200                                              # a location and the policy's limit: on
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: {k: v for k, v in real.items() if k != "station_list_export"})
    assert get("partner", "scope=area&area=A")[1]["status"] == 503 and real["station_list_export"]["max_stations"] == 6000     # the limit as measured, and no limit defined: off


def test_over_the_limit_the_file_is_refused_with_the_limit_and_the_count_says_it_does_not_fit(on, monkeypatch):
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, station_list_export={"max_stations": 2}))
    _, reply = get("partner", "scope=area&area=A")
    body = json.loads(reply["body"])
    assert reply["status"] == 413 and body["code"] == "too-large" and body["limit"] == 2 and audit_lines(on) == []
    _, counted = get("partner", "scope=area&area=A", "/v1/export/stations/count")
    assert json.loads(counted["body"]) == {"scope": "area", "stations": 3, "limit": 2, "fits": False, "builtOn": "2026-10-22"}


def test_each_file_made_is_recorded_once_and_a_count_or_a_refusal_records_nothing(on):
    get("partner", "scope=area&area=A", "/v1/export/stations/count")
    get("partner", "scope=area&area=ZZ")
    get(None, "scope=area&area=A")
    assert audit_lines(on) == []
    get("partner", "scope=area&area=A")
    got = audit_lines(on)
    assert len(got) == 1 and got[0]["grain"] == "station_summary" and got[0]["audience"] == "partner" and got[0]["allowed"] is True
    assert got[0]["what"] == "station list export area: 3 stations" and "A/1" not in json.dumps(got)


def test_a_build_without_the_copy_rows_gives_no_file_and_no_record(on):
    for dropped in ("Export file, list, units", "memberReason.noOwnSeries", "Headroom, caveat, member"):
        _, reply = get("partner", "scope=area&area=A", db=Fake({k: v for k, v in COPY.items() if k != dropped}))
        assert reply["status"] == 503 and reply["body"].startswith(b"{") and audit_lines(on) == [], dropped


def test_the_worst_case_request_goes_through_the_real_server_without_a_400_or_431(on):
    """The 995-character mask, the build hash, a 2 KB bearer-sized header and a 300-character filter line, sent to uvicorn on h11: not refused for size before the route."""
    import uvicorn
    app = api.create_app(pubstore.PubStore(Fake(), "0.4.1"), resolve=resolve)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        worst = sle.mask(list(range(5968)))
        target = f"/v1/export/stations/count?scope=list&units={worst}&build={HASH}&filters={'x' * 300}"
        assert len(worst) == 995 and len(target) < 1400
        request = (f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nx-test-audience: partner\r\nAuthorization: Bearer {'t' * 2048}\r\nConnection: close\r\n\r\n").encode()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as conn:
            conn.sendall(request)
            data = b""
            while chunk := conn.recv(65536):
                data += chunk
        status = int(data.split(b" ", 2)[1])
        assert status not in (400, 414, 431) or b"bad-request" in data, data[:200]                               # a 400 from the route's own check is not a size refusal: the unit 5967 is not in the fake build
        assert status != 431 and status != 414
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_a_build_without_a_build_date_answers_503_on_both_routes_never_500(on):
    for path in ("/v1/export/stations", "/v1/export/stations/count"):
        _, reply = get("partner", "scope=area&area=A", path, db=Fake(no_date=True))
        assert reply["status"] == 503 and json.loads(reply["body"])["code"] == "not-available", path
    assert audit_lines(on) == []


def station_list_export_problem(query, file):
    from starlette.datastructures import QueryParams
    return sle.request_problem(QueryParams(query), file)


def test_the_count_route_takes_no_format_and_the_file_route_still_does(on):
    _, counted = get("partner", "scope=area&area=A&format=csv", "/v1/export/stations/count")
    assert counted["status"] == 400 and json.loads(counted["body"])["code"] == "bad-request"
    _, plain = get("partner", "scope=area&area=A", "/v1/export/stations/count")
    assert plain["status"] == 200
    _, geo = get("partner", "scope=area&area=A&format=geojson")
    assert geo["status"] == 200 and json.loads(geo["body"])["type"] == "FeatureCollection"
    assert station_list_export_problem("scope=area&area=A&format=xml", file=True) and station_list_export_problem("scope=area&area=A&format=xml", file=False)


def test_any_other_runtime_error_is_not_taken_for_a_switch_that_is_off(on, caplog):
    class Broken(Fake):
        def __call__(self, view, sql, params=()):
            raise RuntimeError("PGDT_PUB_MEMBER_DSN is not set")
    _, reply = get("partner", "scope=area&area=A", db=Broken())
    assert reply["status"] == 500 and "is not set" in caplog.text           # the generic 500, not a 503 for a switch that is off; the reason is logged


def test_the_register_stays_within_the_limit_the_policy_sets():
    """The limit is a guard just above the register's coverage; the coverage is docs/key_numbers.json `stations.headline`, never a number typed here. If the register outgrows
    the limit this fails, and the answer is to measure the larger file and raise the limit in governance/policies/disclosure.yaml with the new measurement beside it."""
    headline = json.loads((pathlib.Path(__file__).resolve().parents[2] / "docs" / "key_numbers.json").read_text(encoding="utf-8"))["stations"]["headline"]
    limit = disclosure.policy()["station_list_export"]["max_stations"]
    assert isinstance(headline, int) and headline <= limit, f"the register has {headline} stations and one list file may hold {limit}: measure the larger file and raise station_list_export.max_stations"
    assert limit - headline < 0.1 * headline, "the limit is meant to sit just above the register, not far above it: re-measure before keeping a looser guard"
