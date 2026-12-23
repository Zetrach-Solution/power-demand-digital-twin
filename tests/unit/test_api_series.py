"""GET /v1/frames (JSON) and the four per-station series routes: series, series.bin, typical, duration (checklist items 2 and 4).

The fake database answers the statements the way the database would. The numbers are chosen so that an index error shows: the typical days are distinct per month, daytype
and hour, the frame has a NaN column and a small column, and the series are a known ramp.
"""
import json
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

COLUMNS = ["A/1", "A/2", "A/3"]
SHA = "cd" * 32
DEFS = {"frames_sha256": SHA, "legend_scale_mw": "12.5"}
CAPACITY = {"A/1": 40.0, "A/2": 5.0}
RAMP = np.linspace(-10, 30, HOURS).astype("<f2")
GROSS = (RAMP + 50).astype("<f2")
PV = np.linspace(0, 8, HOURS).astype("<f2")


def frame_bytes():
    grid = np.full((HOURS, 3), np.nan, dtype="<f2")
    grid[:, 0] = np.arange(HOURS) % 10                                  # unit 0: hour h holds h mod 10
    grid[:, 1] = -3.0                                                   # unit 1: constant
    return grid.tobytes()                                               # unit 2 stays NaN


FRAME = frame_bytes()


class SeriesDB:
    def __init__(self, typical_rows=None, without=()):
        self.calls, self.typical_rows, self.without = [], typical_rows, set(without)

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}] if params[0] == "r1" else []
        if "JOIN pub.station_series q" in sql:                                                   # a headroom record joined to the stored net series: params (run, key)
            key = params[1]
            if key not in ("A/1", "A/2", "N/1"):
                return []
            return [{"operating_capacity_mw": CAPACITY.get(key, 40.0), "reached90": None if key == "N/1" else 5.0, "net": RAMP.tobytes()}]
        if "AS v FROM pub.station s" in sql:                                                     # the year statistics: one column of every register station in bundle order
            column = sql.split("SELECT ss.")[1].split(" ")[0]
            data = {"net": RAMP, "gross": GROSS, "pv": PV}[column]
            return [{"v": data.tobytes()}, {"v": None}, {"v": data[::-1].copy().tobytes()}]       # a ramp up, a station with no series, the same ramp down
        if "FROM pub.station_series" in sql:
            return [{"net": RAMP.tobytes(), "gross": GROSS.tobytes(), "pv": PV.tobytes()}] if params[1] in ("A/1", "A/2") else []
        if "FROM pub.station_typical" in sql:
            if params[1] != "A/1":
                return []
            rows = self.typical_rows
            if rows is None:
                rows = [{"month": m, "daytype": d, "net": [m * 100 + (1 if d == "weekend" else 0) * 50 + h for h in range(24)]} for m in range(1, 13) for d in ("weekday", "weekend")]
            return rows
        if "SELECT operating_capacity_mw FROM pub.station" in sql:
            return [{"operating_capacity_mw": CAPACITY[params[1]]}] if params[1] in CAPACITY else []
        if "length(frame) AS size" in sql:
            return [{"column_order": COLUMNS, "size": len(FRAME)}]
        if "FROM metadata.build_definition" in sql:
            if "AND name = %s" in sql:                                                       # one definition by name
                return [{"value": DEFS[params[1]]}] if params[1] in DEFS and params[1] not in self.without else []
            return [{"name": n, "value": v} for n, v in DEFS.items()]
        if "substring(frame FROM %s FOR %s)" in sql:
            start, length, _, _variable = params
            return [{"part": FRAME[start - 1:start - 1 + length]}]
        raise AssertionError(sql)


def make(**kw):
    db = SeriesDB(**kw)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def get(audience, path, query="", app=None, headers=None):
    app = app or make()[1]
    return call(app, path, audience=audience, query=query, headers=headers)


def body(reply):
    return json.loads(reply["body"])


# ---- the station routes -------------------------------------------------------------------------------------------------------------------

def test_the_year_is_the_stored_float16_values_for_the_station_and_a_member_gets_no_run_id():
    member, internal = body(get("partner", "/v1/stations/A/1/series")), body(get("internal", "/v1/stations/A/1/series"))
    assert set(member) == {"net", "gross", "pv"} and len(member["net"]) == len(member["gross"]) == len(member["pv"]) == HOURS
    assert member["net"] == [float(v) for v in RAMP.astype(np.float32)] and member["gross"][0] == float(GROSS[0])
    assert internal == member | {"runId": "r1"}


def test_the_binary_year_is_net_then_gross_then_pv_as_float16_little_endian():
    reply = get("partner", "/v1/stations/A/1/series.bin")
    assert reply["status"] == 200 and reply["headers"][b"content-type"] == b"application/octet-stream"
    assert reply["body"] == RAMP.tobytes() + GROSS.tobytes() + PV.tobytes() and len(reply["body"]) == 3 * HOURS * 2


def test_a_small_station_is_served_hourly_to_a_member_like_any_other():
    for suffix, query in (("series", ""), ("series.bin", ""), ("duration", "variable=net")):
        assert get("partner", f"/v1/stations/A/2/{suffix}", query)["status"] == 200, suffix
    typical_rows = [{"month": m, "daytype": d, "net": [0.0] * 24} for m in range(1, 13) for d in ("weekday", "weekend")]
    small = pubstore.PubStore(SeriesDB(), "0.4.1")
    small.query = (lambda real: lambda view, sql, params=(): typical_rows if "FROM pub.station_typical" in sql else real(view, sql, params))(small.query)
    assert call(api.create_app(small, resolve=resolve), "/v1/stations/A/2/typical", audience="partner")["status"] == 200


def test_an_unknown_station_or_a_station_without_a_series_is_the_one_404():
    for suffix, query in (("series", ""), ("series.bin", ""), ("typical", ""), ("duration", "variable=net")):
        assert get("partner", f"/v1/stations/NOPE/{suffix}", query)["status"] == 404, suffix


def test_the_duration_curve_is_sorted_highest_to_lowest_and_demand_reads_the_gross_column():
    net = body(get("partner", "/v1/stations/A/1/duration", "variable=net"))["values"]
    assert len(net) == HOURS and net == sorted(net, reverse=True) and net[0] == pytest.approx(30, abs=0.05) and net[-1] == pytest.approx(-10, abs=0.05)
    demand = body(get("partner", "/v1/stations/A/1/duration", "variable=demand"))["values"]
    assert demand[0] == pytest.approx(80, abs=0.1)
    assert body(get("partner", "/v1/stations/A/1/duration", "variable=pv"))["values"][0] == pytest.approx(8, abs=0.01)
    for bad in ("", "variable=gross", "variable=net&variable=pv", "variable="):
        assert get("partner", "/v1/stations/A/1/duration", bad)["status"] == 400, bad


# ---- the year statistics: one value per register station in the bundle's order -----------------------------------------------------------

def widened(array):
    return array.astype(np.float64)


def stat(query, audience="partner", app=None):
    return get(audience, "/v1/station-statistics", query, app=app)


def reads(db):
    return len([c for c in db.calls if "AS v FROM pub.station s" in c[1]])


@pytest.mark.parametrize("variable, source", [("net", RAMP), ("demand", GROSS), ("pv", PV)])
def test_the_statistics_are_taken_over_the_stored_float16_values_and_null_marks_the_station_without_a_series(variable, source):
    up, down = widened(source), widened(source[::-1].copy())
    asks = (("max", "stat=max"), ("min", "stat=min"), ("p50", "stat=percentile&p=50"), ("p1", "stat=percentile&p=1"), ("p99", "stat=percentile&p=99"), ("above", "stat=hours_above&x=2.5"))
    got = {name: body(stat(f"variable={variable}&{q}"))["values"] for name, q in asks}
    assert got["max"] == [round(float(up.max()), 4), None, round(float(down.max()), 4)]
    assert got["min"] == [round(float(up.min()), 4), None, round(float(down.min()), 4)]
    for name, p in (("p50", 50), ("p1", 1), ("p99", 99)):
        assert got[name] == [round(float(np.percentile(up, p, method="linear")), 4), None, round(float(np.percentile(down, p, method="linear")), 4)], name
    assert got["above"] == [int((up > 2.5).sum()), None, int((down > 2.5).sum())] and all(isinstance(v, int) for v in got["above"] if v is not None)


def test_the_percentile_is_linear_between_the_sorted_values_not_the_nearest_rank():
    values = (np.arange(HOURS) % 7).astype("<f2")                                                      # 0..6, repeated: many ties and a position that falls between two values
    ordered = np.sort(widened(values))
    pos = 0.25 * (HOURS - 1)
    lo, frac = int(pos), pos - int(pos)
    by_hand = ordered[lo] + (ordered[lo + 1] - ordered[lo]) * frac                                      # the definition of type 7
    store = pubstore.PubStore(SeriesDB(), "0.4.1")
    store.query = lambda view, sql, params=(): [{"run_id": "r1"}] if sql == pubstore.LATEST_RUN else [{"fiscal_year": 2024}] if sql == pubstore.RUN_YEAR else [{"v": values.tobytes()}]
    assert store.station_statistics("net", "percentile", 25, None, None)[1] == [round(float(by_hand), 4)]
    ramp = np.array([1, 2, 3, 4] * 2190, dtype="<f2")
    store = pubstore.PubStore(SeriesDB(), "0.4.1")                                                       # a new store: the first one kept its matrix
    store.query = lambda view, sql, params=(): [{"run_id": "r1"}] if sql == pubstore.LATEST_RUN else [{"fiscal_year": 2024}] if sql == pubstore.RUN_YEAR else [{"v": ramp.tobytes()}]
    assert store.station_statistics("net", "percentile", 50, None, None)[1] == [2.5]                    # between the 2 and the 3: the nearest rank would give 2 or 3


def test_hours_above_counts_strictly_greater_and_a_decimal_threshold_is_read_exactly():
    exact = float(RAMP[4380])                                                                          # a stored value: equal to it is not above it
    base = int((widened(RAMP) > exact).sum())
    assert body(stat(f"variable=net&stat=hours_above&x={exact!r}"))["values"][0] == base
    assert int((widened(RAMP) >= exact).sum()) > base                                                # the strictness matters: some hours sit exactly on it
    assert body(stat("variable=net&stat=hours_above&x=-1000000"))["values"][0] == HOURS and body(stat("variable=net&stat=hours_above&x=1000000"))["values"][0] == 0
    assert body(stat("variable=net&stat=hours_above&x=0.5"))["values"][0] == int((widened(RAMP) > 0.5).sum())


def test_the_order_is_the_bundles_and_the_query_names_the_same_clause():
    db, app = make()
    stat("variable=net&stat=max", app=app)
    ((_, sql),) = [c for c in db.calls if "AS v FROM pub.station s" in c[1]]
    assert pubstore.BUNDLE_ORDER_BY in sql and pubstore.BUNDLE_ORDER_BY in pubstore.BUNDLE_UNITS
    assert "LEFT JOIN pub.station_series ss" in sql and "ss.net AS v" in sql                         # every register station, with or without a series


BAD = ["", "variable=net", "stat=max", "variable=net&stat=median", "variable=gross&stat=max", "variable=net&variable=pv&stat=max", "variable=net&stat=max&stat=min",
       "variable=net&stat=max&p=50", "variable=net&stat=max&x=1", "variable=net&stat=percentile", "variable=net&stat=percentile&x=1", "variable=net&stat=percentile&p=50&x=1",
       "variable=net&stat=hours_above", "variable=net&stat=hours_above&p=5", "variable=net&stat=hours_above&x=1&p=5", "variable=net&stat=max&run_id=r1", "variable=net&stat=max&other=1",
       "variable=net&stat=percentile&p=0", "variable=net&stat=percentile&p=100", "variable=net&stat=percentile&p=5.5", "variable=net&stat=percentile&p=-5",
       "variable=net&stat=percentile&p=%205", "variable=net&stat=percentile&p=%2B5", "variable=net&stat=percentile&p=", "variable=net&stat=percentile&p=%D9%A5",
       "variable=net&stat=percentile&p=5&p=6", "variable=net&stat=hours_above&x=1e3", "variable=net&stat=hours_above&x=nan", "variable=net&stat=hours_above&x=inf",
       "variable=net&stat=hours_above&x=1000001", "variable=net&stat=hours_above&x=-1000001", "variable=net&stat=hours_above&x=1%2C5", "variable=net&stat=hours_above&x=",
       "variable=net&stat=hours_above&x=%201", "variable=net&stat=hours_above&x=.5", "variable=net&stat=hours_above&x=1.", "variable=net&stat=hours_above&x=1.1234567",
       "variable=net&stat=hours_above&x=1&x=2"]


@pytest.mark.parametrize("query", BAD)
def test_every_bad_request_is_the_one_fixed_400(query):
    got = stat(query)
    assert got["status"] == 400 and body(got)["code"] in ("bad-request", "parameter-not-allowed"), query              # the fixed answer of the route, of a missing parameter, or of the refused run_id
    assert not [c for c in [got["body"]] if b"values" in c]                                                          # and never a value


def test_a_member_gets_no_run_id_an_internal_caller_does_and_there_is_no_other_field():
    member, internal = body(stat("variable=net&stat=max")), body(stat("variable=net&stat=max", "internal"))
    assert set(member) == {"values"} and internal == member | {"runId": "r1"}
    assert len(member["values"]) == 3


def test_no_sealed_run_is_the_one_404():
    class NoRun(SeriesDB):
        def __call__(self, view, sql, params=()):
            return [] if sql == pubstore.LATEST_RUN else super().__call__(view, sql, params)
    app = api.create_app(pubstore.PubStore(NoRun(), "0.4.1"), resolve=resolve)
    assert stat("variable=net&stat=max", app=app)["status"] == 404


def test_the_year_matrix_is_kept_for_at_most_two_variables_and_a_repeat_does_not_read_again():
    db, app = make()
    stat("variable=net&stat=max", app=app)
    stat("variable=net&stat=min", app=app)
    stat("variable=net&stat=percentile&p=10", app=app)
    assert reads(db) == 1                                                                                # three statistics of one variable read the table once
    stat("variable=pv&stat=max", app=app)
    stat("variable=net&stat=max", app=app)
    stat("variable=pv&stat=max", app=app)
    assert reads(db) == 2                                                                                # two variables are kept
    stat("variable=demand&stat=max", app=app)
    assert reads(db) == 3
    stat("variable=net&stat=max", app=app)                                                             # net was the least recently used of the three: it is read again
    assert reads(db) == 4
    stat("variable=demand&stat=max", app=app)
    assert reads(db) == 4                                                                                # demand and net are the two kept


def test_the_kept_matrix_is_per_view_and_a_series_of_the_wrong_length_fails_loudly():
    db, app = make()
    stat("variable=net&stat=max", app=app)
    stat("variable=net&stat=max", "internal", app=app)
    assert reads(db) == 2                                                                                # a matrix read as one view is never served to the other
    short = pubstore.PubStore(SeriesDB(), "0.4.1")
    short.query = lambda view, sql, params=(): [{"run_id": "r1"}] if sql == pubstore.LATEST_RUN else [{"fiscal_year": 2024}] if sql == pubstore.RUN_YEAR else [{"v": RAMP[:10].tobytes()}]
    with pytest.raises(RuntimeError, match="expected 8760"):
        short.station_statistics("net", "max", None, None, None)


def test_a_statistic_that_is_not_a_finite_number_is_null_not_nan():
    values = RAMP.copy()
    values[7] = np.nan
    nan = pubstore.PubStore(SeriesDB(), "0.4.1")
    nan.query = lambda view, sql, params=(): [{"run_id": "r1"}] if sql == pubstore.LATEST_RUN else [{"fiscal_year": 2024}] if sql == pubstore.RUN_YEAR else [{"v": values.tobytes()}]
    assert nan.station_statistics("net", "max", None, None, None) == ("r1", [None])
    assert nan.station_statistics("net", "percentile", 50, None, None) == ("r1", [None])


def test_typical_days_are_flattened_from_april_weekday_then_weekend_then_hour():
    values = body(get("partner", "/v1/stations/A/1/typical"))["values"]
    assert len(values) == 576
    assert values[0] == 400 and values[24] == 450 + 0 and values[23] == 423                        # April weekday hour 0, April weekend hour 0, April weekday hour 23
    assert values[9 * 48] == 100 and values[11 * 48 + 47] == 300 + 50 + 23                         # January weekday hour 0 is the tenth month; March weekend hour 23 is last


def test_a_station_with_a_month_missing_from_its_typical_days_fails_loudly():
    rows = [{"month": m, "daytype": d, "net": [0.0] * 24} for m in range(1, 13) for d in ("weekday", "weekend") if (m, d) != (7, "weekend")]
    store = pubstore.PubStore(SeriesDB(typical_rows=rows), "0.4.1")
    with pytest.raises(RuntimeError, match="lack 1 of 24"):
        store.typical_days("A/1", None, "member")


def test_a_key_with_a_slash_reaches_the_year_and_the_binary_year_and_not_each_other():
    app = make()[1]
    assert json.loads(call(app, "/v1/stations/A/1/series", audience="partner")["body"])["net"][0] == float(RAMP[0])
    assert call(app, "/v1/stations/A/1/series.bin", audience="partner")["headers"][b"content-type"] == b"application/octet-stream"


# ---- the frame as JSON --------------------------------------------------------------------------------------------------------------------

def test_one_hour_is_a_value_per_unit_in_unit_order_with_none_for_a_unit_without_a_value_and_the_cap_of_the_values_shown():
    got = body(get("partner", "/v1/frames", "hour=7"))
    assert got["values"] == [7.0, -3.0, None] and got["cap"] == 12.5
    small = body(get("partner", "/v1/frames", "hour=0"))
    assert small["values"][0] == 0.0 and small["cap"] == 12.5        # the recorded legend scale, not the 95th percentile of what is shown (2.85 here)
    assert body(get("partner", "/v1/frames", "from=0&to=9"))["cap"] == 12.5


def test_a_run_that_does_not_record_the_legend_scale_has_no_cap_to_serve(caplog):
    app = make(without=("legend_scale_mw",))[1]
    got = call(app, "/v1/frames", audience="partner", query="hour=7")
    assert got["status"] == 500 and "does not record legend_scale_mw" in caplog.text            # the generic 500; the reason is in the log only


def test_a_missing_or_malformed_parameter_is_the_apis_error_shape_on_every_route_not_fastapis_422():
    from fastapi.exceptions import RequestValidationError
    assert RequestValidationError in make()[1].exception_handlers                              # one handler for the whole application
    got = get("partner", "/v1/stations/A/1/duration", "")                                      # `variable` is a required parameter of this route
    assert got["status"] == 400 and json.loads(got["body"]) == {"code": "bad-request", "message": "a parameter is missing or malformed"}, got


def test_a_window_is_the_mean_over_the_inclusive_hours():
    got = body(get("partner", "/v1/frames", "from=0&to=9"))
    assert got["values"] == [4.5, -3.0, None]
    assert body(get("partner", "/v1/frames", "from=5&to=5"))["values"] == body(get("partner", "/v1/frames", "hour=5"))["values"]


def test_member_and_internal_get_the_same_frame_and_a_matching_etag_is_304():
    member, internal = get("partner", "/v1/frames", "hour=7"), get("internal", "/v1/frames", "hour=7")
    assert body(member) == body(internal) and "runId" not in body(internal)
    etag = member["headers"][b"etag"].decode()
    assert "r1" not in etag and etag.startswith(f'"{SHA}') and internal["headers"][b"etag"].decode().startswith('"r1-')
    assert get("partner", "/v1/frames", "hour=7", headers={"if-none-match": etag})["status"] == 304
    assert etag != get("partner", "/v1/frames", "hour=8")["headers"][b"etag"].decode()


@pytest.mark.parametrize("query", ["", "hour=-1", "hour=8760", "hour=x", "from=3", "to=3", "from=5&to=4", "hour=1&from=0&to=3", "from=0&to=8760", "hour=1&to=3"])
def test_anything_but_one_hour_or_a_whole_window_is_the_one_400(query):
    assert get("partner", "/v1/frames", query)["status"] == 400, query


def test_a_member_may_not_name_a_run_for_a_frame_or_a_year():
    assert get("partner", "/v1/frames", "hour=1&run_id=r1")["status"] == 400
    assert get("partner", "/v1/stations/A/1/series", "run_id=r1")["status"] == 400


def test_the_whole_year_window_reads_the_whole_file_once():
    db, app = make()
    got = body(get("partner", "/v1/frames", "from=0&to=8759", app=app))
    assert got["values"][1] == -3.0 and got["values"][2] is None
    assert sum(1 for _, sql in db.calls if "substring(frame" in sql) == 1


def test_the_member_statements_read_only_tables_the_member_role_may_select():
    db, app = make()
    for path, q in (("/v1/frames", "hour=3"), ("/v1/stations/A/1/series", ""), ("/v1/stations/A/1/typical", ""), ("/v1/stations/A/1/duration", "variable=net")):
        call(app, path, audience="partner", query=q)
    assert db.calls and all(view == "member" for view, _ in db.calls) and not [s for _, s in db.calls if "pub_internal." in s]
