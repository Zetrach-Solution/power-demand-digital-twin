"""GET /v1/frames/columns and GET /v1/frames/file: the column order, and the frame file read by range. The fake database answers the statements the way the database
would, including substring() of a bytea (one-based), so an off-by-one in a range shows."""
import json
import pathlib
import sys

import numpy as np

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

COLUMNS = ["HOKKAIDO/a", "TEPCO/b", "KANSAI/c"]
FRAME = (np.arange(HOURS * len(COLUMNS)) % 251).astype("<u2").tobytes()                 # distinct bytes by position
SIZE = len(FRAME)
SHA = "ab" * 32
DEFS = {"frames_sha256": SHA, "legend_scale_mw": "12.5"}


class FrameDB:
    def __init__(self, frame=FRAME, has_frame=True, defs=None, others=None, fiscal_year=2024):
        self.frame, self.has_frame, self.defs, self.calls = frame, has_frame, dict(DEFS if defs is None else defs), []
        self.others = others or {}                                                     # {variable: frame bytes} for the frames besides net
        self.fiscal_year = fiscal_year                                                 # the build record's year (metadata.build_info, #1924)

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql, params))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": self.fiscal_year}]
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}] if params[0] == "r1" else []
        if "length(frame) AS size" in sql:
            assert "variable = %s" in sql, "every read of pub.frames names the variable"
            if params[1] != "net":
                return [{"column_order": COLUMNS, "size": len(self.others[params[1]])}] if params[1] in self.others else []
            return [{"column_order": COLUMNS, "size": len(self.frame)}] if self.has_frame else []
        if "FROM metadata.build_definition" in sql:
            return [{"name": n, "value": v} for n, v in self.defs.items() if len(params) < 2 or n == params[1] or (isinstance(params[1], list) and n in params[1])]       # one definition by name, as the SQL does
        if "substring(frame FROM %s FOR %s)" in sql:
            start, length, _, variable = params                                          # one-based, as SQL substring
            assert "variable = %s" in sql, "every read of pub.frames names the variable"
            data = self.frame if variable == "net" else self.others[variable]
            return [{"part": data[start - 1:start - 1 + length]}]
        raise AssertionError(sql)


def make(**kwargs):
    db = FrameDB(**kwargs)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def get(app, path, audience="authenticated", headers=None, method="GET", query=""):
    return call(app, path, audience=audience, headers=headers, method=method, query=query)


def test_the_columns_route_gives_the_order_and_what_a_range_needs_and_is_the_same_for_member_and_internal():
    _, app = make()
    bodies = []
    for audience in ("authenticated", "partner", "internal"):
        got = get(app, "/v1/frames/columns", audience)
        assert got["status"] == 200
        bodies.append(json.loads(got["body"]))
    member = {"columns": COLUMNS, "hours": HOURS, "bytesPerHour": 6, "bytes": SIZE}
    assert bodies[0] == bodies[1] == member, "a member receives no run id"
    assert bodies[2] == member | {"runId": "r1"}                                        # internal is the same body, with the run it was built on


def test_a_fy2027_run_serves_its_8784_hours_and_its_last_hour_and_a_frame_of_the_other_years_length_fails_loudly():
    """#1924: the hours are the run's own (its build record's year), never FY2024's: the columns route says 8,784 and the file holds them all. The contract's
    hour parameters reach 8783 (dt/api/openapi.yaml) and the route bounds them by the run's own last hour, so hour 8783 is served and 8784 is the one 400."""
    leap = fiscal_year_hours(2027)
    frame = (np.arange(leap * len(COLUMNS)) % 251).astype("<u2").tobytes()
    db, app = make(frame=frame, fiscal_year=2027)
    assert leap == 8784 and json.loads(get(app, "/v1/frames/columns")["body"])["hours"] == leap
    assert get(app, "/v1/frames/file")["body"] == frame
    last = np.frombuffer(frame, dtype="<f2").reshape(leap, len(COLUMNS))[leap - 1].astype(np.float64)
    want = [None if not np.isfinite(v) else round(float(v), 4) for v in last]
    got, run, _ = pubstore.PubStore(db, "0.4.1").frame(leap - 1, leap - 1, None)
    assert run == "r1" and got["values"] == want
    served = get(app, "/v1/frames", query=f"hour={leap - 1}")                            # the last leap hour through the route and its contract
    assert served["status"] == 200 and [None if v is None else round(v, 4) for v in json.loads(served["body"])["values"]] == want
    assert get(app, "/v1/frames", query=f"from={leap - 24}&to={leap - 1}")["status"] == 200
    assert get(app, "/v1/frames", query=f"hour={leap}")["status"] == 400                 # past the contract's bound
    _, short = make(frame=FRAME, fiscal_year=2027)                                       # FY2024's length under a FY2027 record: an incomplete build
    assert get(short, "/v1/frames/columns")["status"] == 500
    _, app = make()
    assert get(app, "/v1/frames", query=f"hour={HOURS}")["status"] == 400                  # FY2024 stops at hour 8759, as before


def test_the_etag_carries_the_run_and_the_files_hash_and_a_matching_request_gets_304():
    _, app = make()
    got = get(app, "/v1/frames/columns")
    etag = got["headers"][b"etag"].decode()
    assert etag == f'"{SHA}"' and "r1" not in etag, "a member's validator carries the file's hash and no run id"
    internal = get(app, "/v1/frames/columns", "internal")["headers"][b"etag"].decode()
    assert internal == f'"r1-{SHA}"'
    again = get(app, "/v1/frames/columns", headers={"if-none-match": etag})
    assert again["status"] == 304 and again["body"] == b""
    assert get(app, "/v1/frames/file", headers={"if-none-match": etag})["status"] == 304


def test_the_whole_file_is_served_with_accept_ranges_and_the_pointer_to_the_columns():
    _, app = make()
    got = get(app, "/v1/frames/file")
    assert got["status"] == 200 and got["body"] == FRAME and got["headers"][b"accept-ranges"] == b"bytes"
    assert got["headers"][b"x-frame-columns"] == b"/v1/frames/columns" and got["headers"][b"content-type"] == b"application/octet-stream"
    assert b"r1" not in b" ".join(got["headers"].values()), "no header of a member's response holds the run id"
    assert get(app, "/v1/frames/file", "internal", query="run_id=r1")["headers"][b"x-frame-columns"] == b"/v1/frames/columns?run_id=r1"


def test_a_range_returns_206_with_exactly_those_bytes_and_a_content_range():
    _, app = make()
    for header, first, last in (("bytes=0-5", 0, 5), ("bytes=6-11", 6, 11), ("bytes=17-17", 17, 17), (f"bytes={SIZE - 4}-", SIZE - 4, SIZE - 1), ("bytes=-10", SIZE - 10, SIZE - 1),
                                (f"bytes={SIZE - 3}-{SIZE + 99}", SIZE - 3, SIZE - 1)):
        got = get(app, "/v1/frames/file", headers={"range": header})
        assert got["status"] == 206 and got["body"] == FRAME[first:last + 1], header
        assert got["headers"][b"content-range"] == f"bytes {first}-{last}/{SIZE}".encode()
    hour = 123
    got = get(app, "/v1/frames/file", headers={"range": f"bytes={hour * 6}-{hour * 6 + 5}"})                      # one hour: h x bytesPerHour
    assert np.frombuffer(got["body"], dtype="<u2").tolist() == [(hour * 3 + i) % 251 for i in range(3)]


def test_a_range_outside_the_file_is_416_and_a_range_the_api_does_not_serve_gets_the_whole_file():
    _, app = make()
    for header in (f"bytes={SIZE}-", f"bytes={SIZE + 5}-{SIZE + 9}", "bytes=-0"):
        got = get(app, "/v1/frames/file", headers={"range": header})
        assert got["status"] == 416 and got["headers"][b"content-range"] == f"bytes */{SIZE}".encode(), header
    for header in ("bytes=0-1,4-5", "items=0-3", "bytes=5-2", "bytes=a-b", "bytes=", "bytes=-"):
        got = get(app, "/v1/frames/file", headers={"range": header})
        assert got["status"] == 200 and got["body"] == FRAME, header


def test_head_sends_no_body_and_a_run_without_a_frame_is_the_one_404():
    _, app = make()
    head = get(app, "/v1/frames/file", method="HEAD")
    assert head["status"] == 200 and head["body"] == b"" and head["headers"][b"accept-ranges"] == b"bytes"
    _, empty = make(has_frame=False)
    for path in ("/v1/frames/columns", "/v1/frames/file"):
        got = get(empty, path)
        assert got["status"] == 404 and json.loads(got["body"]) == {"code": "not-found", "message": "not found"}
    assert get(app, "/v1/frames/columns", "internal", query="run_id=other")["status"] == 404


def test_a_build_with_a_frame_of_the_wrong_length_or_a_missing_definition_fails_loudly():
    for kwargs in ({"frame": FRAME[:-2]}, {"defs": {}}):
        _, app = make(**kwargs)
        try:
            got = get(app, "/v1/frames/columns")
        except RuntimeError:
            continue
        assert got["status"] == 500, kwargs


def test_both_routes_read_only_member_safe_tables_and_each_view_asks_as_its_own_role():
    db, app = make()
    get(app, "/v1/frames/columns", "authenticated")
    get(app, "/v1/frames/file", "partner", headers={"range": "bytes=0-1"})
    assert {v for v, _, _ in db.calls} == {"member"}
    text = " ".join(sql for _, sql, _ in db.calls)
    assert "pub_internal" not in text and "pub.frames" in text and "metadata.build_definition" in text
    internal, app2 = make()
    get(app2, "/v1/frames/columns", "internal")
    assert {v for v, _, _ in internal.calls} == {"internal"}


def test_the_range_parser_on_its_own():
    p = api.parse_range
    assert p(None, 100) is None and p("bytes=0-0", 100) == (0, 0) and p("bytes=99-", 100) == (99, 99) and p("bytes=-1", 100) == (99, 99) and p("bytes=-1000", 100) == (0, 99)
    assert p("bytes=100-", 100) == "unsatisfiable" and p("bytes=0-1,3-4", 100) is None and p("bytes=7-3", 100) is None


def test_both_frame_routes_declare_the_finest_grain_the_file_holds_and_the_member_safe_reads():
    _, app = make()
    routes = {r.path: r.openapi_extra for r in app.routes if getattr(r, "path", "") in ("/v1/frames/columns", "/v1/frames/file")}
    assert set(routes) == {"/v1/frames/columns", "/v1/frames/file"}
    assert all(extra[api.GRAIN_KEY] == "station_hourly" for extra in routes.values())                      # the file holds hourly values
    assert routes["/v1/frames/file"][api.MEDIA_KEY] == "bytes" and routes["/v1/frames/file"][api.READS_KEY] == ["pub.frames", "metadata.build_definition"]


def raw_call(app, path, raw_headers):
    """Like call(), with header values as raw bytes: a server decodes header bytes as latin-1, and call() UTF-8-encodes them, which hides what a real client can send."""
    import asyncio
    scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": [(b"x-test-audience", b"authenticated")] + raw_headers, "http_version": "1.1",
             "scheme": "http", "server": ("t", 80), "client": ("c", 1), "root_path": ""}
    out = {"body": b""}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"] = message["status"]
        else:
            out["body"] += message.get("body", b"")

    asyncio.run(app(scope, receive, send))
    return out


def test_a_range_with_non_ascii_digits_is_ignored_and_never_a_500():
    _, app = make()
    sup2, sup3, arabic3 = chr(0xB2), chr(0xB3), chr(0x663)                     # superscripts (a raw header byte 0xB2 read as latin-1) and an Arabic-Indic digit
    for text in (f"bytes={sup2}-{sup3}", f"bytes=0-{sup2}", f"bytes={sup2}-", f"bytes=-{sup2}"):
        got = raw_call(app, "/v1/frames/file", [(b"range", text.encode("latin-1"))])                  # raw bytes, as a server decodes them
        assert got["status"] == 200 and got["body"] == FRAME, text
    assert api.parse_range(f"bytes={sup2}-{sup3}", 100) is None and api.parse_range(f"bytes={arabic3}-5", 100) is None


def test_a_short_read_from_the_database_stops_loudly():
    class Short(FrameDB):
        def __call__(self, view, sql, params=()):
            if "substring(frame FROM %s FOR %s)" in sql:
                return [{"part": b"\x00" * (params[1] - 1)}]
            return super().__call__(view, sql, params)
    app = api.create_app(pubstore.PubStore(Short(), "0.4.1"), resolve=resolve)
    try:
        got = get(app, "/v1/frames/file", headers={"range": "bytes=0-5"})
    except RuntimeError:
        return
    assert got["status"] == 500
    store = pubstore.PubStore(Short(), "0.4.1")
    try:
        store.frame_bytes("r1", 0, 5)
    except RuntimeError as e:
        assert "could not be read" in str(e)
    else:
        raise AssertionError("a short read was served")


PV = (np.arange(HOURS * len(COLUMNS)) % 241).astype("<u2").tobytes()
DEMAND = (np.arange(HOURS * len(COLUMNS)) % 239).astype("<u2").tobytes()
OTHER_DEFS = DEFS | {"frames_pv_sha256": "cd" * 32, "frames_demand_sha256": "ef" * 32}


def make_three():
    return make(defs=OTHER_DEFS, others={"pv": PV, "demand": DEMAND})


def test_each_variable_serves_its_own_file_and_columns_and_net_is_the_default():
    _, app = make_three()
    for variable, data, sha in (("net", FRAME, SHA), ("pv", PV, "cd" * 32), ("demand", DEMAND, "ef" * 32)):
        query = "" if variable == "net" else f"variable={variable}"
        whole = get(app, "/v1/frames/file", query=query)
        assert whole["status"] == 200 and whole["body"] == data, variable
        assert get(app, "/v1/frames/file", query=f"variable={variable}")["body"] == data, "naming net is the same as leaving it out"
        cols = get(app, "/v1/frames/columns", query=query)
        assert cols["status"] == 200 and json.loads(cols["body"])["columns"] == COLUMNS and cols["headers"][b"etag"].decode() == f'"{sha}"'
        part = get(app, "/v1/frames/file", headers={"range": "bytes=10-19"}, query=query)
        assert part["status"] == 206 and part["body"] == data[10:20]


def test_the_three_frames_have_the_same_units_and_size():
    _, app = make_three()
    bodies = [json.loads(get(app, "/v1/frames/columns", query=f"variable={v}")["body"]) for v in ("net", "pv", "demand")]
    assert bodies[0] == bodies[1] == bodies[2], "the columns, hours and bytes are one for all three"


def test_a_frame_hour_reads_the_variable_asked_and_a_window_is_its_mean():
    _, app = make_three()
    n = len(COLUMNS)
    for variable, data in (("net", FRAME), ("pv", PV), ("demand", DEMAND)):
        grid = np.frombuffer(data, dtype="<u2").reshape(HOURS, n)
        # the frame bytes are not float16 values of a real series here, so the route's decode is checked against the same decode of the same bytes
        got = get(app, "/v1/frames", query="hour=7" + ("" if variable == "net" else f"&variable={variable}"))
        want = np.frombuffer(grid[7].astype("<u2").tobytes(), dtype="<f2").astype(np.float64)
        assert got["status"] == 200 and len(json.loads(got["body"])["values"]) == n, variable
        assert [None if v is None else round(v, 4) for v in json.loads(got["body"])["values"]] == [None if not np.isfinite(v) else round(float(v), 4) for v in want], variable


def test_a_variable_that_is_not_net_pv_or_demand_or_is_repeated_is_the_one_400_and_a_run_without_that_frame_is_404():
    _, app = make_three()
    for path in ("/v1/frames", "/v1/frames/columns", "/v1/frames/file"):
        for query in ("variable=gross", "variable=", "variable=pv&variable=net", "variable=NET"):
            got = get(app, path, query=query + ("&hour=1" if path == "/v1/frames" else ""))
            assert got["status"] == 400 and json.loads(got["body"])["code"] == "bad-request", (path, query)
    _, only_net = make()
    for path in ("/v1/frames/columns", "/v1/frames/file"):
        assert get(only_net, path, query="variable=pv")["status"] == 404
    assert get(only_net, "/v1/frames/columns")["status"] == 200


def test_a_run_with_a_pv_frame_and_no_hash_for_it_stops_loudly_and_the_net_frame_is_still_served():
    _, app = make(others={"pv": PV})                                                       # DEFS holds no frames_pv_sha256
    try:
        got = get(app, "/v1/frames/columns", query="variable=pv")
    except RuntimeError as e:
        assert "frames_pv_sha256" in str(e)
    else:
        assert got["status"] == 500
    assert get(app, "/v1/frames/columns")["status"] == 200


def test_the_pointer_from_the_file_names_the_variable_when_it_is_not_net():
    _, app = make_three()
    assert get(app, "/v1/frames/file")["headers"][b"x-frame-columns"] == b"/v1/frames/columns"
    assert get(app, "/v1/frames/file", query="variable=pv")["headers"][b"x-frame-columns"] == b"/v1/frames/columns?variable=pv"
    assert get(app, "/v1/frames/file", query="variable=pv&run_id=r1", audience="internal")["headers"][b"x-frame-columns"] == b"/v1/frames/columns?run_id=r1&variable=pv"
