"""GET /v1/export/series: the member series file (docs/proposals/2026-11-08_member_station_export.md).

A byte route skips the JSON member disclosure, so what the file holds is proved here: the columns are fixed, nothing a member may not see is in the header or the cells, a
missing hour is an empty cell and is counted, a station with no series is left out and counted (never replaced), every delivery is recorded with the audit module, and the route stays off until the audit location is fit and a size limit is defined.
"""
import csv
import datetime
import io
import json
import pathlib
import re
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt import disclosure  # noqa: E402
from dt.api import app as api  # noqa: E402
from dt.api import disclose, series_export  # noqa: E402
from dt.api import store as pubstore  # noqa: E402

HOURS = 8760
NET = np.linspace(-5, 5, HOURS).astype("<f2")
GROSS = np.linspace(10, 20, HOURS).astype("<f2")
PV = np.linspace(0, 3, HOURS).astype("<f2")
NAN_NET = NET.copy()
NAN_NET[[3, 4]] = np.nan                      # two hours with no value in the net series of A/4
STATIONS = {
    "A/1": {"operating_capacity_mw": 40.0, "has_series": True, "basis": "model estimate", "net": NET, "gross": GROSS, "pv": PV},
    "A/2": {"operating_capacity_mw": 5.0, "has_series": True, "basis": "built on a published flow", "net": NET, "gross": GROSS, "pv": PV},         # a small station
    "A/3": {"operating_capacity_mw": 25.0, "has_series": False, "basis": None},                                                                   # no series
    "A/4": {"operating_capacity_mw": 30.0, "has_series": True, "basis": "built on a published flow", "net": NAN_NET, "gross": GROSS, "pv": PV},
    "A/5": {"operating_capacity_mw": None, "has_series": True, "basis": None, "net": NET, "gross": GROSS, "pv": PV},                              # no filed capacity
}
COPY = {"Series export, title": "Estimated hourly values, built {built}.", "Series export, columns": "One row for each substation and hour.",
        "Series export, sign": "A negative net flow is reverse flow.", "Series export, empty hours": "Empty cells: net flow {net}, total demand {demand}, PV {pv}.",
        "Series export, model estimate": "Model estimate stations rest on capacity.", "Series export, counts": "Substations: {stations}. Rows: {rows}.",
        "Series export, left out": "Left out: {count}. No series: {no_series}.",
        "Series export, terms": "For the member's own use.", "Footer, caveat": "Estimates by this project."}


def f16(a):
    return a.astype("<f2").tobytes()


class Fake:
    def __init__(self, copy=COPY):
        self.calls, self.copy = [], copy

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if "FROM pub.station s LEFT JOIN pub.station_series" in sql:
            scope_key = params[2]
            rows = [dict(station_key=k, operating_capacity_mw=v["operating_capacity_mw"], has_series=v["has_series"], basis=v["basis"]) for k, v in sorted(STATIONS.items())
                    if k == scope_key or k.split("/")[0] == scope_key]
            return rows
        if "FROM pub.station_series WHERE run_id = %s AND station_key = ANY" in sql:
            return [{"station_key": k, "net": f16(STATIONS[k]["net"]), "gross": f16(STATIONS[k]["gross"]), "pv": f16(STATIONS[k]["pv"])} for k in sorted(params[1])]
        if "FROM pub.product_copy WHERE run_id = %s AND lang = %s AND key = ANY" in sql:
            return [{"key": k, "text": self.copy[k.partition(".")[2]]} for k in params[2] if k.partition(".")[2] in self.copy]
        if "(built_at AT TIME ZONE" in sql:
            return [{"built": datetime.date(2026, 10, 22)}]
        raise AssertionError(sql)


@pytest.fixture
def on(tmp_path, monkeypatch):
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(tmp_path / "kept" / "audit.jsonl"))
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 10}))
    return tmp_path / "kept" / "audit.jsonl"


def get(audience, query, db=None):
    db = db or Fake()
    return db, call(api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve), "/v1/export/series", audience=audience, query=query)


def parse(reply):
    text = reply["body"].decode("utf-8")
    assert text.startswith(chr(0xFEFF))
    lines = text[1:].split("\r\n")
    header = [l for l in lines if l.startswith("# ")]
    body = [l for l in lines if l and not l.startswith("# ")]
    return header, list(csv.reader(io.StringIO("\r\n".join(body))))


def audit_lines(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_the_bundles_per_area_count_is_what_the_route_writes_for_an_area_under_the_limit_and_one_over_it(on, monkeypatch):
    """Area A holds 4 stations the route writes out of 5; area T holds 15 out of 16, over the limit of 10 (a 413) until the limit is raised. The bundle counts with the route's own
    selection: every station that has a series, whatever its size or its filed capacity."""
    stations = dict(STATIONS)
    for i in range(1, 13):
        stations[f"T/{i}"] = {"operating_capacity_mw": 30.0, "has_series": True, "basis": "model estimate", "net": NET, "gross": GROSS, "pv": PV}
    stations["T/13"] = {"operating_capacity_mw": 5.0, "has_series": True, "basis": None, "net": NET, "gross": GROSS, "pv": PV}                  # a small station
    stations["T/14"] = {"operating_capacity_mw": 25.0, "has_series": False, "basis": None}                                                         # no series
    stations["T/15"] = {"operating_capacity_mw": None, "has_series": True, "basis": None, "net": NET, "gross": GROSS, "pv": PV}                   # no filed capacity
    stations["T/16"] = {"operating_capacity_mw": 19.99, "has_series": True, "basis": None, "net": NET, "gross": GROSS, "pv": PV}
    monkeypatch.setattr(sys.modules[__name__], "STATIONS", stations)
    found = {"areas": ["A", "T"], "units": [{"area": k.split("/")[0], "hasSeries": v["has_series"]} for k, v in sorted(stations.items())]}
    counted = api.bundle_with_export(found)["seriesExportableByArea"]
    assert counted == {"A": 4, "T": 15}

    def written(audience, area):
        _, reply = get(audience, f"scope=area&area={area}")
        return reply["status"], (int(re.search(r"# Substations: (\d+)\.", reply["body"].decode("utf-8")).group(1)) if reply["status"] == 200 else None)
    assert written("partner", "A") == (200, counted["A"]) and written("partner", "T")[0] == 413              # under the limit it equals the file; over it the count is what is refused
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 20}))
    assert written("partner", "T") == (200, counted["T"]) and written("internal", "T") == (200, counted["T"])


def test_a_key_sent_with_an_encoded_slash_is_named_by_the_one_attachment_rule(on):
    for query in ("scope=station&key=A%2F1", "scope=station&key=A/1"):
        _, reply = get("partner", query)
        assert reply["status"] == 200 and reply["headers"][b"content-disposition"] == b'attachment; filename="series-A-1.csv"'


def test_one_station_file_has_the_fixed_columns_and_an_hour_in_japan_time(on):
    _, reply = get("partner", "scope=station&key=A/1")
    assert reply["status"] == 200 and reply["headers"][b"content-type"] == b"text/csv; charset=utf-8"
    header, rows = parse(reply)
    assert tuple(rows[0]) == series_export.columns(("net", "demand", "pv")) == ("station_key", "hour_jst", "estimated_net_mw", "estimated_total_demand_mw", "estimated_pv_mw", "basis")
    assert len(rows) == 1 + HOURS and rows[1][0] == "A/1" and rows[1][1] == "2024-04-01T00:00:00+09:00" and rows[-1][1] == "2025-03-31T23:00:00+09:00"
    assert rows[1][5] == "model estimate" and float(rows[1][2]) == pytest.approx(-5, abs=0.01)
    assert header[0] == "# Estimated hourly values, built 2026-10-22." and "# Substations: 1. Rows: 8760." in header
    assert any("Model estimate stations rest on capacity." in h for h in header)


def test_nothing_a_member_may_not_see_is_in_the_header_or_the_cells(on):
    _, reply = get("authenticated", "scope=area&area=A")
    header, rows = parse(reply)
    hidden = {h.lower() for h in disclose.MEMBER_HIDDEN} | {"run_id", "runid", "tier", "validation_tier", "held_back", "reason", "series_basis", "layer", "z1", "z1s", "z2"}
    assert not [h for h in rows[0] if h.lower() in hidden], rows[0]
    assert "r1" not in {c for r in rows[1:] for c in r} and not any("r1" in h for h in header)
    text = reply["body"].decode("utf-8").lower()
    assert "validation_tier" not in text and "layer" not in text


def test_an_area_file_holds_every_station_with_a_series_and_leaves_out_and_counts_the_ones_with_none(on):
    _, reply = get("partner", "scope=area&area=A&vars=net")
    header, rows = parse(reply)
    assert sorted({r[0] for r in rows[1:]}) == ["A/1", "A/2", "A/4", "A/5"]                 # a small station and one with no filed capacity are in
    assert "# Left out: 1. No series: 1." in header
    assert "# Substations: 4. Rows: 35040." in header
    assert tuple(rows[0]) == ("station_key", "hour_jst", "estimated_net_mw", "basis")
    assert "A/3" not in reply["body"].decode("utf-8")


def test_a_missing_hour_is_an_empty_cell_never_zero_and_the_header_counts_it(on):
    _, reply = get("partner", "scope=station&key=A/4&vars=net,pv")
    header, rows = parse(reply)
    assert rows[4][2] == "" and rows[5][2] == "" and rows[3][2] != "" and rows[4][3] != ""
    assert "# Empty cells: net flow 2, total demand 0, PV 0." in header


def test_the_internal_audience_gets_the_same_columns_and_no_run_id(on):
    member = parse(get("partner", "scope=station&key=A/1")[1])[1][0]
    internal = parse(get("internal", "scope=station&key=A/1")[1])[1][0]
    assert member == internal and "run_id" not in internal


def test_a_small_station_is_served_hourly_like_any_other_and_the_delivery_is_recorded(on):
    _, reply = get("partner", "scope=station&key=A/2")                                         # 5 MW
    header, rows = parse(reply)
    assert reply["status"] == 200 and len(rows) == 1 + HOURS and rows[1][0] == "A/2" and float(rows[1][2]) == pytest.approx(-5, abs=0.01) and float(rows[-1][2]) == pytest.approx(5, abs=0.01)
    lines = audit_lines(on)
    assert len(lines) == 1 and lines[0]["allowed"] is True and lines[0]["grain"] == "station_hourly" and lines[0]["audience"] == "partner"


def test_every_served_request_writes_one_audit_line_with_the_estimated_class(on):
    get("partner", "scope=station&key=A/1")
    get("authenticated", "scope=area&area=A")
    lines = audit_lines(on)
    assert [l["audience"] for l in lines] == ["partner", "authenticated"] and all(l["allowed"] and l["grain"] == "station_hourly" for l in lines)
    assert lines[1]["what"].startswith("series export area A")


def test_the_route_is_off_until_the_audit_location_is_fit_and_a_limit_is_defined(tmp_path, monkeypatch):
    real = disclosure.policy()
    monkeypatch.delenv(disclosure.AUDIT_ENV, raising=False)
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 10}))
    db, reply = get("partner", "scope=station&key=A/1")
    assert reply["status"] == 503 and not [c for c in db.calls if "station_series" in c[1]]       # no row is read while it is off
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(disclosure, "policy", lambda: {k: v for k, v in real.items() if k != "series_export"})
    assert get("partner", "scope=station&key=A/1")[1]["status"] == 503                             # no limit defined
    assert not (tmp_path / "audit.jsonl").read_text(encoding="utf-8")                              # and nothing was recorded as delivered


def test_a_request_above_the_limit_is_refused_naming_the_limit(on, monkeypatch):
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 1}))
    _, reply = get("partner", "scope=area&area=A")
    assert reply["status"] == 413 and json.loads(reply["body"])["limit"] == 1
    assert audit_lines(on) == []


def test_bad_requests_are_400_and_an_unknown_key_or_a_station_with_no_series_is_404(on):
    for q in ("", "scope=area", "scope=station", "scope=station&key=A/1&area=A", "scope=area&area=A&key=A/1", "scope=other&key=A/1", "scope=station&key=A/1&vars=net,net",
              "scope=station&key=A/1&vars=run_id", "scope=station&key=A/1&lang=fr", "scope=station&key=A/1&run_id=r1", "scope=station&key=A/1&key=A/4"):
        assert get("partner", q)[1]["status"] == 400, q
    assert get("partner", "scope=station&key=NOPE")[1]["status"] == 404
    assert get("partner", "scope=station&key=A/3")[1]["status"] == 404


def test_without_a_token_the_answer_is_401_and_no_query_runs(on):
    db, reply = get(None, "scope=station&key=A/1")
    assert reply["status"] == 401 and db.calls == []


def test_a_copy_row_missing_from_the_build_stops_the_export_loudly(on, caplog):
    copy = {k: v for k, v in COPY.items() if k != "Series export, terms"}
    _, reply = get("partner", "scope=station&key=A/1", db=Fake(copy))
    assert reply["status"] == 500 and "RuntimeError" in caplog.text and "Series export, terms" in caplog.text     # the generic 500; the reason is logged


def test_a_header_row_with_a_placeholder_nobody_filled_stops_the_export(on, caplog):
    copy = dict(COPY, **{"Series export, sign": "Unfilled {thing}."})
    _, reply = get("partner", "scope=station&key=A/1", db=Fake(copy))
    assert reply["status"] == 500 and "ValueError" in caplog.text and "placeholder" in caplog.text


def test_a_station_name_never_appears_so_no_cell_can_run_as_a_formula(on):
    _, reply = get("partner", "scope=area&area=A")
    _, rows = parse(reply)
    assert all(not c.startswith(series_export.export.FORMULA_STARTS[:4]) for r in rows[1:] for c in r[:2] + r[5:])         # key, hour and basis never start as a formula
    assert series_export.export.cell("=1") == "'=1"


def test_the_audit_line_names_the_members_subject(on):
    def with_subject(scope):
        scope["subject"] = "sub-123"                                   # what dt/api/tokens.py sets for a verified token
        return resolve(scope)
    app = api.create_app(pubstore.PubStore(Fake(), "0.4.1"), resolve=with_subject)
    call(app, "/v1/export/series", audience="partner", query="scope=station&key=A/1")
    call(app, "/v1/export/series", audience="partner", query="scope=station&key=A/4")
    assert [l["actor"] for l in audit_lines(on)] == ["sub-123", "sub-123"]          # two deliveries


def test_a_build_that_cannot_make_the_file_records_no_delivery(on):
    copy = {k: v for k, v in COPY.items() if k != "Series export, terms"}
    assert get("partner", "scope=station&key=A/1", db=Fake(copy))[1]["status"] == 500
    assert audit_lines(on) == []


def test_an_unwritable_audit_location_is_503_not_500(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    real = disclosure.policy()
    monkeypatch.setattr(disclosure, "policy", lambda: dict(real, series_export={"max_stations": 10}))
    monkeypatch.setattr(disclosure, "audit_problem", lambda env=None: None)                       # fit when checked, then fails when written
    monkeypatch.setenv(disclosure.AUDIT_ENV, str(blocker / "audit.jsonl"))
    assert get("partner", "scope=station&key=A/1")[1]["status"] == 503


def test_the_policy_defines_the_size_limit_the_route_reads():
    limit = disclosure.policy()["series_export"]["max_stations"]
    assert isinstance(limit, int) and limit >= 1
