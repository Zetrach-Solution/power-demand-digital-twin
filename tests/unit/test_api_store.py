"""The store over a fake `query`: what it asks, as which view, and what it returns (no database; the rehearsal runs the same SQL against a real one).

The rule under test: a member statement names only tables pub_api_ro may select (grants.yml; headroom_load and headroom_flags are in schema pub since migrate_pub_006,
decision 0038 point 2) and nothing in pub_internal, which holds the engine layer and the strict ranking, so the database role is a second wall behind the
middleware. The byte-route rule of the app is tested here too, with a planted route.
"""
import datetime
import pathlib
import sys

import numpy as np
import pytest
from fastapi import FastAPI, Response

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402

DAY = datetime.date(2026, 10, 22)
CURVE = np.linspace(20, 0, 8760).astype("<f2").tobytes()
HEAD = {"operating_capacity_mw": 40.0, "operating_capacity_source": "opcap_mva", "reached90": 12.5, "exceeds_capacity": False, "long_feeder_likely": True, "median": 20.0,
        "hours_above": 0, "lowest_hour": 5, "lowest_value": 1.0, "duration_curve": CURVE, "as_of": DAY, "claim_id": "c1", "member_reason": None}
KEYS = ("A/1", "A/2")


class FakeDB:
    def __init__(self):
        self.calls = []
        self.copy_gaps = set()  # copy rows a test removes from the build
        self.fiscal_year = 2024  # the build record's year (metadata.build_info.fiscal_year, #1924)

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": self.fiscal_year}] if self.fiscal_year is not None else []
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.SEALED_BUILDS:
            return [{"run_id": "r1", "fiscal_year": self.fiscal_year, "built_at": datetime.datetime(2026, 10, 22, 1, 2, 3), "estimate_version": "unreleased (after estimate-0.6.5)"}]
        if sql.startswith("SELECT run_id, main_sha"):
            return [{"run_id": "r1", "main_sha": "abc", "estimate_version": "unreleased (after estimate-0.6.5)", "built_at": datetime.datetime(2026, 10, 22, 1, 2, 3),
                     "tier_notes_sha256": "t"}]
        if "h.claim_id, f.basis" in sql:
            return [{"station_key": "A/1", "utility": "A", "name": "Alpha", "operating_capacity_mw": 40.0, "operating_capacity_source": "opcap_mva", "reached90": 12.5, "long_feeder_likely": True,
                     "as_of": DAY, "claim_id": "c1", "basis": "model estimate"},
                    {"station_key": "B/7", "utility": "B", "name": "=cmd|' /c calc'!A1", "operating_capacity_mw": 25.0, "operating_capacity_source": "opcap_mva", "reached90": 3.0,
                     "long_feeder_likely": None, "as_of": DAY, "claim_id": "c2", "basis": "built on a published flow"}]
        if "(built_at AT TIME ZONE" in sql:
            return [{"built": datetime.date(2026, 10, 22)}]
        if "FROM pub.product_copy WHERE run_id = %s AND key = %s" in sql:
            notes = {("headroom.Download, file note, member", "en"): "Indicative headroom, built {built}, as of {date}.",
                     ("headroom.Download, file note, member", "ja"): "Indicative ja, {built}, {date}.",
                     ("headroom.Download, file note", "en"): "Indicative headroom, estimate {run}, as of {date}."}
            return [{"text": notes[(params[1], params[2])]}] if (params[1], params[2]) in notes else []
        if "FROM metadata.build_definition" in sql:
            return [{"value": {"headroom_map_scale_mw": "30", "legend_scale_mw": "11.5", "service_area_content_hash": "3f9c2a1b4d5e"}.get(params[1], "10,20")}]
        if sql.startswith("SELECT s.station_key, s.utility, s.name, s.municipality"):
            base = {"municipality": "M", "operating_capacity_source": "opcap_mva", "rank_eligible_member": True, "reverse_eligible": True, "has_series": True, "load_eligible": False,
                    "flag_reason": None, "basis": "model estimate", "placed": True}
            return [dict(base, station_key="A/1", utility="A", name="Alpha", operating_capacity_mw=40.0, frame_col=0, label_lon=139.5, label_lat=35.5, load_eligible=True, municipality_code="20213"),
                    dict(base, station_key="A/2", utility="A", name="Beta", operating_capacity_mw=None, frame_col=1, label_lon=None, label_lat=None, rank_eligible_member=False,
                         reverse_eligible=False, has_series=False, flag_reason="no-capacity", basis=None)]
        if sql.startswith("SELECT station_key, layer FROM pub_internal.station_internal"):
            return [{"station_key": "A/1", "layer": "z1"}]
        if sql.startswith("SELECT utility, name_en, name_ja FROM pub.area"):
            return [{"utility": "A", "name_en": "Area A", "name_ja": "A"}, {"utility": "B", "name_en": "Area B", "name_ja": "B"}]
        if "(built_at AT TIME ZONE" in sql:
            return [{"built": datetime.date(2026, 10, 22)}]
        if "key = 'opening_finding'" in sql:
            return [{"body": {"hour": {"index": 3, "label_key": "opening.hourLabel"}, "areas": [{"area": "A", "share": 0.5}], "station": {"key": "A/1", "net_mw": -4.5},
                              "margin_pp": 2, "agreed": True, "build_id": "r1", "rule_code": "x", "station_rule": "y", "eligible": 2}}]
        if sql.startswith("SELECT 1 FROM pub.service_area"):
            return [{"?column?": 1}]
        if "FROM pub.station_headroom h JOIN pub.station" in sql:
            return [dict(HEAD)] if params[1] == "A/1" else []
        if "FROM pub.headroom_load" in sql:
            return [dict(HEAD, reached90=7.0)] if params[1] == "A/1" else []
        if "SELECT layer FROM pub_internal.station_internal" in sql:
            return [{"layer": "z1"}]
        if "SELECT basis FROM pub.headroom_flags" in sql:
            return [{"basis": "model estimate"}]
        if "SELECT 1 FROM pub.station" in sql:
            return [{"?column?": 1}] if params[1] in KEYS else []
        if "SELECT member_reason FROM" in sql:
            return [{"member_reason": "noOwnSeries"}] if params[1] == "A/2" else []
        if "SELECT reason FROM pub.headroom_flags" in sql:
            return [{"reason": "no-published-flow"}]
        if "FROM pub.station s LEFT JOIN" in sql:
            return [{"station_key": "A/1", "reached90": 12.5, "long_feeder_likely": True, "as_of": DAY},
                    {"station_key": "A/2", "reached90": None, "long_feeder_likely": None, "as_of": None}]
        if "SELECT station_key, member_reason" in sql:
            return [{"station_key": "A/2", "member_reason": "noOwnSeries"}]
        if "SELECT station_key, reason FROM pub.headroom_flags" in sql:
            return [{"station_key": "A/2", "reason": "no-published-flow"}]
        if "FROM pub.product_copy WHERE run_id = %s AND key = ANY(%s)" in sql:
            words = {"headroom.Headroom, side, reverse flow": "ja reverse", "headroom.Headroom, side, load": "ja load",  # stand-ins: the language rule keeps Japanese out
                     "headroom.Basis marker, model estimate": "ja model", "headroom.Basis marker, published flow": "ja published",
                     "workbench-controls.Map, area label, A": "ja area A", "workbench-controls.Map, area label, B": "ja area B"}
            return [{"key": k, "lang": "ja", "text": words[k]} for k in params[1] if k in words and k not in self.copy_gaps]
        if "FROM pub.product_copy" in sql:
            rows = [("shell.Title", "en", "Grid"), ("shell.Title", "ja", "G"), ("grid-web.Opening, short", "en", "Opened at the hour"), ("grid-web.Opening, short", "ja", "O"),
                    ("headroom.Note. Long", "en", "A note.")]
            return [{"key": k, "lang": l, "text": t} for k, l, t in rows if l in params[1]]
        if "FROM pub.key_number" in sql:
            return [{"key": "capture.tolerance_lower_pct", "value": "-8.5", "file_sha256": "s" * 64}, {"key": "hours_fy2024", "value": "8760", "file_sha256": "s" * 64},
                    {"key": "regions", "value": "10", "file_sha256": "s" * 64}, {"key": "stations.headline", "value": "5968", "file_sha256": "s" * 64},
                    {"key": "tiers.register.flag", "value": "True", "file_sha256": "s" * 64}]
        raise AssertionError(sql)


def make_store():
    db = FakeDB()
    return db, pubstore.PubStore(db, "0.4.1")


# Three builds (#1935): FY2024 and FY2025 sealed, FY2026 built but unsealed, which no route may see. (run id, fiscal year, built at, sealed)
BUILDS = (("r24", 2024, datetime.datetime(2026, 10, 22, 1, 2, 3), True), ("r25", 2025, datetime.datetime(2026, 12, 20, 9, 0, 0), True),
          ("r26", 2026, datetime.datetime(2026, 12, 23, 9, 0, 0), False))


class YearsDB(FakeDB):
    """FakeDB over BUILDS: the run statements answer as the seal and the fiscal year say, in NEWEST_FIRST's order; every other statement as FakeDB."""

    def sealed(self):
        return sorted((b for b in BUILDS if b[3]), key=lambda b: (b[1], b[2], b[0]), reverse=True)

    def __call__(self, view, sql, params=()):
        if sql == pubstore.RUN_YEAR:
            self.calls.append((view, sql))
            return [{"fiscal_year": b[1]} for b in BUILDS if b[0] == params[0]]
        if sql == pubstore.LATEST_RUN:
            self.calls.append((view, sql))
            return [{"run_id": b[0]} for b in self.sealed()[:1]]
        if sql == pubstore.KNOWN_RUN:
            self.calls.append((view, sql))
            return [{"run_id": b[0]} for b in self.sealed() if b[0] == params[0]]
        if sql == pubstore.YEAR_RUN:
            self.calls.append((view, sql))
            return [{"run_id": b[0]} for b in self.sealed() if b[1] == params[0]][:1]
        if sql == pubstore.SEALED_BUILDS:
            self.calls.append((view, sql))
            return [{"run_id": r, "fiscal_year": y, "built_at": t, "estimate_version": f"estimate-fy{y}"} for r, y, t, _ in self.sealed()]
        return super().__call__(view, sql, params)


def make_years_store():
    db = YearsDB()
    return db, pubstore.PubStore(db, "0.4.1")


def test_a_run_is_the_named_years_newest_sealed_build_and_the_latest_published_year_when_none_is_named():
    _, store = make_years_store()
    assert store.run(None, "internal") == "r25" and store.run(None, "internal", fy=2024) == "r24"
    assert store.run("r24", "internal") == "r24" and store.run("r24", "internal", fy=2024) == "r24" and store.run("r26", "internal") is None
    for year in (2026, 2031):                                                           # unsealed, and never built: alike
        with pytest.raises(pubstore.FiscalYearUnknown):
            store.run(None, "member", fy=year)
    with pytest.raises(pubstore.FiscalYearUnknown):
        store.run("r24", "internal", fy=2025)                                           # a known run of another year
    token = pubstore.SELECTED_YEAR.set(2024)                                            # the request's year, as the routes' dependency sets it
    try:
        assert store.run(None, "member") == "r24" and pubstore.with_year("/v1/x?variable=pv") == "/v1/x?variable=pv&fy=2024"
    finally:
        pubstore.SELECTED_YEAR.reset(token)
    assert pubstore.with_year("/v1/x") == "/v1/x"
    assert pubstore.LATEST_RUN.endswith(f"{pubstore.NEWEST_FIRST} LIMIT 1") and pubstore.NEWEST_FIRST.startswith("ORDER BY i.fiscal_year DESC")


def test_the_fiscal_years_list_the_sealed_builds_newest_first_with_the_default_marked_and_a_member_sees_no_build_id():
    _, store = make_years_store()
    app = api.create_app(store, resolve=resolve)
    import json
    internal = json.loads(call(app, "/v1/fiscal-years", audience="internal")["body"])["fiscalYears"]
    assert [(r["fiscalYear"], r["buildId"], r["default"]) for r in internal] == [(2025, "r25", True), (2024, "r24", False)]   # never r26: unsealed
    assert internal[1] == {"fiscalYear": 2024, "buildId": "r24", "builtAt": "2026-10-22T01:02:03", "estimateVersion": "estimate-fy2024", "default": False}
    member = json.loads(call(app, "/v1/fiscal-years", audience="partner")["body"])["fiscalYears"]
    assert member == [{"fiscalYear": 2025, "builtAt": "2026-12-20T09:00:00", "default": True}, {"fiscalYear": 2024, "builtAt": "2026-10-22T01:02:03", "default": False}]
    assert call(app, "/v1/fiscal-years")["status"] == 401                                # signed-in callers only
    assert call(app, "/v1/fiscal-years", audience="partner", query="fy=2024")["status"] == 400   # it takes no parameter


def test_every_table_a_member_statement_names_is_one_pub_api_ro_may_select_and_none_is_in_pub_internal_whatever_the_route():
    import re

    import yaml
    grants = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))
    allowed = {f"pub.{t}" for t in grants["pub_tables"]} | {e for e in grants["roles"]["pub_api_ro"]["select"] if not e.endswith(".*")}
    assert "pub.headroom_load" in allowed and "pub.headroom_flags" in allowed
    db, store = make_store()
    app = api.create_app(store, resolve=resolve)
    for path, q in (("/v1/stations/A/1/headroom", "kind=reverse"), ("/v1/stations/A/2/headroom", "kind=reverse"),
                    ("/v1/stations/NOPE/headroom", "kind=reverse"), ("/v1/headroom/map", "kind=reverse"),
                    ("/v1/stations/A/1/headroom", "kind=load"), ("/v1/headroom/map", "kind=load"), ("/v1/copy", ""), ("/v1/copy", "lang=ja"), ("/v1/key-numbers", ""),
                    ("/v1/bundle", ""), ("/v1/findings/opening", ""), ("/v1/headroom/export", "kind=reverse"), ("/v1/headroom/export", "kind=load&lang=ja")):
        call(app, path, audience="partner", query=q)
    assert db.calls and all(view == "member" for view, _ in db.calls)
    named = {m for _, sql in db.calls for m in re.findall(r"\b((?:pub|pub_internal|metadata)\.\w+)", sql)}
    assert named and not {n for n in named if n.startswith("pub_internal.")}, named     # never station_internal (the engine layer), station_rank_strict or finding
    assert named <= allowed, sorted(named - allowed)                                    # and every table named is in pub_api_ro's select list in grants.yml


def test_both_views_read_both_kinds_with_the_basis_marker_and_only_the_internal_one_adds_the_layer():
    db, store = make_store()
    member = store.headroom("A/1", "reverse", None, "member")
    assert member["reached90"] == 12.5 and member["aboveCapacity"] is False and member["longFeederLikely"] is True
    assert member["lowest"] == {"hour": 5, "value": 1.0} and len(member["duration"]) == 8760 and member["gridlines"] == [10.0, 20.0]
    assert member["basis"] == "model estimate" and "layer" not in member
    internal = store.headroom("A/1", "reverse", None, "internal")
    assert internal["layer"] == "z1" and internal["basis"] == "model estimate"
    assert store.headroom("A/1", "load", None, "member")["reached90"] == 7.0 and store.headroom("A/1", "load", None, "member")["basis"] == "model estimate"
    assert "layer" not in store.headroom("A/1", "load", None, "member")
    assert store.headroom("A/1", "load", None, "internal")["reached90"] == 7.0
    assert store.headroom("A/9", "reverse", None, "member") is None


def test_no_record_tells_a_missing_station_from_a_station_with_no_value_and_both_views_get_the_full_reason():
    _, store = make_store()
    assert store.no_record("NOPE", "reverse", "member") == {"code": "not-found", "message": "not found"}
    assert store.no_record("A/2", "reverse", "member") == {"code": "no-record", "message": "no value", "memberReason": "noOwnSeries", "reason": "no-published-flow"}
    assert store.no_record("A/2", "reverse", "internal")["reason"] == "no-published-flow"


def test_the_map_lists_every_station_in_a_fixed_order_with_the_member_reason_and_the_full_reason_for_both_views():
    _, store = make_store()
    member = store.headroom_map("reverse", None, "member")
    assert member["values"] == [12.5, None] and member["memberReasons"] == [None, "noOwnSeries"] and member["longFeederLikely"] == [True, None]
    assert member["scale"] == 30.0 and member["runId"] == "r1" and member["asOf"] == "2026-10-22" and member["reasons"] == [None, "no-published-flow"]
    assert store.headroom_map("reverse", None, "internal")["reasons"] == [None, "no-published-flow"]
    assert store.headroom_map("load", None, "member")["kind"] == "load"
    assert store.headroom_map("other", None, "member") is None


def test_the_map_counts_its_own_units_without_a_value_by_reason_from_the_lists_it_returns():
    _, store = make_store()
    got = store.headroom_map("reverse", None, "member")
    assert got["counts"] == {"units": 2, "withValue": 1, "withoutValue": 1, "byReason": {"no-published-flow": 1}}
    assert got["counts"]["withValue"] == sum(v is not None for v in got["values"]) and got["counts"]["units"] == len(got["values"])
    assert store.headroom_map("reverse", None, "internal")["counts"] == got["counts"]            # the same for both audiences


def test_map_counts_sum_to_the_units_name_every_reason_and_call_a_unit_with_no_reason_unexplained():
    got = pubstore.PubStore.map_counts([1.0, None, None, None, 0.0, None], [None, "no-capacity", "no-capacity", None, None, "series-shared"])
    assert got == {"units": 6, "withValue": 2, "withoutValue": 4, "byReason": {"no-capacity": 2, "series-shared": 1, "unexplained": 1}}
    assert got["withValue"] + got["withoutValue"] == got["units"] and sum(got["byReason"].values()) == got["withoutValue"]
    assert pubstore.PubStore.map_counts([0.0, 3.0], [None, None]) == {"units": 2, "withValue": 2, "withoutValue": 0, "byReason": {}}         # zero is a value


def test_the_version_comes_from_the_latest_build_and_the_contract():
    _, store = make_store()
    assert store.version() == {"buildId": "r1", "mainSha": "abc", "estimateVersion": "unreleased (after estimate-0.6.5)", "builtAt": "2026-10-22T01:02:03",
                               "tierNotesSha256": "t", "contractVersion": "0.4.1"}


class Conn:
    def __init__(self, who):
        self.who = who

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def execute(self, sql, params=()):
        rows = [{"who": self.who}] if "current_user" in sql else [{"x": 1}]

        class Result:
            def fetchall(self_inner):
                return rows
        return Result()


def test_a_dsn_that_connects_as_the_wrong_role_is_refused_for_the_view():
    env = {"PGDT_PUB_DSN_RO": "ro", "PGDT_PUB_DSN_INTERNAL": "int"}
    swapped = pubstore.pg_query(env, connect=lambda dsn: Conn("pub_api_internal"))
    with pytest.raises(RuntimeError, match="connects as pub_api_internal, not pub_api_ro"):
        swapped("member", "SELECT 1")
    with pytest.raises(RuntimeError, match="not pub_api_internal"):
        pubstore.pg_query(env, connect=lambda dsn: Conn("pub_api_ro"))("internal", "SELECT 1")
    assert pubstore.pg_query(env, connect=lambda dsn: Conn("pub_api_ro"))("member", "SELECT 1") == [{"x": 1}]
    assert pubstore.pg_query(env, connect=lambda dsn: Conn("pub_api_internal"))("internal", "SELECT 1") == [{"x": 1}]


def test_an_unknown_flag_stays_unknown_and_is_not_turned_into_false():
    class Unknown(FakeDB):
        def __call__(self, view, sql, params=()):
            rows = super().__call__(view, sql, params)
            if "FROM pub.station_headroom h JOIN pub.station" in sql:
                return [dict(rows[0], long_feeder_likely=None, exceeds_capacity=None)]
            return rows

    record = pubstore.PubStore(Unknown(), "0.4.1").headroom("A/1", "reverse", None, "member")
    assert record["longFeederLikely"] is None and record["exceedsCapacity"] is None


def test_the_production_query_needs_its_dsn_and_never_reads_a_password_from_the_repository():
    with pytest.raises(RuntimeError, match="PGDT_PUB_DSN_RO"):
        pubstore.pg_query({})("member", "SELECT 1")
    assert pubstore.DSN_ENV == {"member": "PGDT_PUB_DSN_RO", "internal": "PGDT_PUB_DSN_INTERNAL"}


# ---- the byte-route rule --------------------------------------------------------------------------------------------------------------------
def planted(extra):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.get("/v1/blob", openapi_extra={api.GRAIN_KEY: "area_hourly", **extra})
    def blob():
        return Response(content=b"\x00\x01", media_type="application/octet-stream")

    return app


def test_a_byte_route_must_declare_member_safe_sources_or_startup_fails():
    for extra in ({api.MEDIA_KEY: "bytes"}, {api.MEDIA_KEY: "bytes", api.READS_KEY: []}, {api.MEDIA_KEY: "bytes", api.READS_KEY: ["pub_internal.station_internal"]},
                  {api.MEDIA_KEY: "bytes", api.READS_KEY: ["pub.frames", "pub_internal.station_rank_strict"]}):
        with pytest.raises(RuntimeError, match="byte routes"):
            api.finish_app(planted(extra), resolve, None)


def test_bytes_reach_a_member_only_from_a_declared_byte_route():
    declared = api.finish_app(planted({api.MEDIA_KEY: "bytes", api.READS_KEY: ["pub.frames"]}), resolve, None)
    assert call(declared, "/v1/blob", audience="partner")["body"] == b"\x00\x01"
    undeclared = api.finish_app(planted({}), resolve, None)                       # a route that forgot: a member's bytes would skip for_audience
    got = call(undeclared, "/v1/blob", audience="partner")
    assert got["status"] == 500 and b"\x00" not in got["body"]
    assert call(undeclared, "/v1/blob", audience="internal")["body"] == b"\x00\x01"


def test_a_record_with_no_capacity_is_not_a_500_and_above_capacity_is_not_available():
    class NoCap(FakeDB):
        def __call__(self, view, sql, params=()):
            rows = super().__call__(view, sql, params)
            if "FROM pub.station_headroom h JOIN pub.station" in sql:
                return [dict(rows[0], operating_capacity_mw=None)]
            return rows

    record = pubstore.PubStore(NoCap(), "0.4.1").headroom("A/1", "reverse", None, "member")
    assert record["aboveCapacity"] is None and record["capacity"] is None
    app = api.create_app(pubstore.PubStore(NoCap(), "0.4.1"), resolve=resolve)
    assert call(app, "/v1/stations/A/1/headroom", audience="partner", query="kind=reverse")["status"] == 200


class CountingConn(Conn):
    opened = 0
    closed = 0

    def __init__(self, who):
        super().__init__(who)
        CountingConn.opened += 1

    def close(self):
        CountingConn.closed += 1


def test_connections_are_reused_the_role_is_checked_once_per_connection_and_a_failed_one_is_dropped():
    CountingConn.opened = CountingConn.closed = 0
    env = {"PGDT_PUB_DSN_RO": "ro", "PGDT_PUB_DSN_INTERNAL": "int"}
    query = pubstore.pg_query(env, connect=lambda dsn: CountingConn("pub_api_ro"))
    for _ in range(5):
        query("member", "SELECT 1")
    assert CountingConn.opened == 1 and CountingConn.closed == 0

    class Failing(CountingConn):
        def execute(self, sql, params=()):
            if "current_user" in sql:
                return super().execute(sql, params)
            raise OSError("connection lost")

    CountingConn.opened = CountingConn.closed = 0
    failing = pubstore.pg_query(env, connect=lambda dsn: Failing("pub_api_ro"))
    for _ in range(2):
        with pytest.raises(OSError):
            failing("member", "SELECT 1")
    assert CountingConn.opened == 2 and CountingConn.closed == 2                   # each failure closed its connection; none was pooled
    CountingConn.opened = CountingConn.closed = 0
    with pytest.raises(RuntimeError, match="not pub_api_ro"):
        pubstore.pg_query(env, connect=lambda dsn: CountingConn("pub_api_internal"))("member", "SELECT 1")
    assert CountingConn.closed == 1                                                # a wrong-role connection is closed, not kept


class EmptyRunDB:
    """A sealed run with a build_info row and nothing else: what the X7 rehearsal source holds (2026-10-28)."""

    def __init__(self, definitions=None, stations=()):
        self.definitions, self.stations = definitions or {}, stations

    def __call__(self, view, sql, params=()):
        if sql == pubstore.LATEST_RUN or sql == pubstore.KNOWN_RUN:
            return [{"run_id": "r1"}]
        if "FROM metadata.build_definition" in sql:
            return [{"value": self.definitions[params[1]]}] if params[1] in self.definitions else []
        if "FROM pub.station s LEFT JOIN" in sql:
            return [{"station_key": k, "reached90": None, "long_feeder_likely": None, "as_of": None} for k in self.stations]
        return []


@pytest.mark.parametrize("audience, path, query", [("partner", "/v1/aggregate", "variable=net"), ("partner", "/v1/headroom/map", "kind=reverse"),
                                                   ("internal", "/v1/aggregate", "variable=net"), ("internal", "/v1/headroom/map", "kind=reverse"),
                                                   ("internal", "/v1/headroom/map", "kind=load")])
def test_a_sealed_run_with_no_rows_answers_404_and_never_500_on_the_aggregate_and_the_map(audience, path, query):
    app = api.create_app(pubstore.PubStore(EmptyRunDB(), "0.4.1"), resolve=resolve)
    status = call(app, path, audience=audience, query=query)["status"]
    assert status == 404, status


def test_a_run_with_stations_but_no_recorded_scale_still_fails_loudly():
    """The loud failure is for an incomplete build, not for an empty one: with stations and no definition the store raises."""
    with pytest.raises(RuntimeError, match="headroom_map_scale_mw"):
        pubstore.PubStore(EmptyRunDB(stations=("A/1",)), "0.4.1").headroom_map("reverse", None, "member")


# ---- a connect that fails in transit is tried once more; connects in flight are capped; the pool can be warmed ----------------------------------------------------------------------


def _flaky_connect(failures, counter):
    def connect(dsn):
        counter["calls"] += 1
        if counter["calls"] <= failures:
            raise OSError("connect timeout")
        return CountingConn("pub_api_ro")
    return connect


def test_a_connect_that_fails_once_in_transit_is_retried_and_the_call_succeeds(monkeypatch):
    monkeypatch.setattr(pubstore, "CONNECT_RETRY_PAUSE", 0)
    CountingConn.opened = CountingConn.closed = 0
    counter = {"calls": 0}
    query = pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=_flaky_connect(1, counter), transient=(OSError,))
    assert query("member", "SELECT 1") == [{"x": 1}]
    assert counter["calls"] == 2


def test_a_connect_that_fails_twice_raises_and_one_that_is_not_transient_is_not_retried(monkeypatch):
    monkeypatch.setattr(pubstore, "CONNECT_RETRY_PAUSE", 0)
    counter = {"calls": 0}
    query = pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=_flaky_connect(5, counter), transient=(OSError,))
    with pytest.raises(pubstore.StoreUnavailable) as raised:                       # an outage, which the app answers 503
        query("member", "SELECT 1")
    assert isinstance(raised.value.__cause__, OSError)
    assert counter["calls"] == 2                                                   # the first try and one retry, no more
    counter["calls"] = 0
    other = pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=_flaky_connect(5, counter), transient=(KeyError,))
    with pytest.raises(OSError):
        other("member", "SELECT 1")
    assert counter["calls"] == 1


def test_a_burst_on_an_empty_pool_never_has_more_than_the_slot_count_connecting():
    import threading
    import time
    state = {"now": 0, "peak": 0}
    guard = threading.Lock()

    def connect(dsn):
        with guard:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.05)
        with guard:
            state["now"] -= 1
        return CountingConn("pub_api_ro")

    query = pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=connect)
    threads = [threading.Thread(target=query, args=("member", "SELECT 1")) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert 1 <= state["peak"] <= pubstore.CONNECT_SLOTS


def test_warm_opens_one_connection_for_each_view_whose_dsn_is_set_and_logs_a_failure():
    CountingConn.opened = CountingConn.closed = 0
    query = pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=lambda dsn: CountingConn("pub_api_ro"))
    query.warm()
    assert CountingConn.opened == 1
    query("member", "SELECT 1")
    assert CountingConn.opened == 1                                                # the warmed connection served the call

    def refuse(dsn):
        raise OSError("down")

    pubstore.pg_query({"PGDT_PUB_DSN_RO": "ro"}, connect=refuse).warm()           # a failed warm is logged, never raised

    import psycopg
    from test_api_logjson import DSN, configured

    def misparse(dsn):
        raise psycopg.ProgrammingError('invalid percent-encoded token: "s3cr%zzet"')

    with configured({"PGDT_PUB_DSN_RO": DSN}) as buf:                               # the logged failure has its password masked (V16.2.5)
        pubstore.pg_query({"PGDT_PUB_DSN_RO": DSN}, connect=misparse).warm()
    logged = buf.getvalue()
    assert "warming the member connection failed" in logged and "s3cr" not in logged and "***" in logged


class LogConn:
    """A pub_log_w connection: `script` lists what each INSERT does in turn (None writes, an exception raises)."""

    def __init__(self, script):
        self.script, self.inserts = script, []

    def execute(self, sql, params=()):
        if sql.startswith("INSERT"):
            step = self.script.pop(0)
            if step is not None:
                raise step
            self.inserts.append((sql, params))
        rows = ([{"who": "pub_log_w"}] if "current_user" in sql
                else [{"column_name": c} for c in ("entry_id", "subject", "response_bytes")] if "information_schema" in sql else [])
        return type("R", (), {"fetchall": lambda s: rows})()

    def close(self):
        pass


ROW = {"audience": "partner", "method": "GET", "path": "/v1/version", "status": 200, "refusal": None, "subject": "u1", "bytes": 10}


class UniqueViolation(Exception):
    sqlstate = "23505"


def test_the_access_row_binds_the_request_id_as_its_entry_id_and_a_row_without_one_keeps_the_database_default():
    script = [None, None]
    conn = LogConn(script)
    log = pubstore.pg_access_log({pubstore.LOG_ENV: "postgresql://fake/log"}, connect=lambda dsn: conn)
    assert log({**ROW, "request_id": "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c"}) and log(ROW)
    (sql, first), (_, second) = conn.inserts
    assert "entry_id" in sql and "gen_random_uuid()" in sql and first[-1] == "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c" and second[-1] is None


def test_a_duplicate_entry_id_on_the_retry_means_the_first_insert_committed_and_is_written_not_refused():
    conns = [LogConn([OSError("connection lost")]), LogConn([UniqueViolation("duplicate key value violates unique constraint")])]
    log = pubstore.pg_access_log({pubstore.LOG_ENV: "postgresql://fake/log"}, connect=lambda dsn: conns.pop(0))
    assert log({**ROW, "request_id": "6f1c0e8a-3b5d-4f2e-9a7c-1d2e3f4a5b6c"}) is True
    conns = [LogConn([OSError("connection lost")]), LogConn([UniqueViolation("duplicate")])]
    log = pubstore.pg_access_log({pubstore.LOG_ENV: "postgresql://fake/log"}, connect=lambda dsn: conns.pop(0))
    with pytest.raises(UniqueViolation):                                                    # a row without an id cannot be matched: still refused
        log(ROW)
