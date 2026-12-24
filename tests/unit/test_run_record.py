"""dt/registry/run_record.py, persist's record and the generator's `--check`'s use of it (migrate_056, 2026-11-23): what a run's rows contain is recorded when they are written,
The generator's `--check` reads the record, and the full tier compares it with a fresh count of the rows."""
import importlib.util
import json
import pathlib
import types

REPO = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("run_record_under_test", REPO / "dt" / "registry" / "run_record.py")
rr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rr)
SQL = (REPO / "db" / "migrate_056_estimation_run_persist_record.sql").read_text(encoding="utf-8")


class Db:
    """psql answers by query text: FY2024's load_sql gets the records, its fresh_sql the groups."""
    def __init__(self, records, groups):
        self.records, self.groups, self.sql = records, groups, []

    def psql(self, args, **kw):
        sql = args[args.index("-c") + 1]
        self.sql.append(sql)
        assert sql in (rr.load_sql(2024), rr.fresh_sql(2024)), sql                                 # FY2024's reads bind 2024
        out = self.records if sql == rr.load_sql(2024) else self.groups
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(out).encode(), stderr=b"")


def _groups(run_id="r1", utility="U", rows=8760, n=3):
    return [dict(run_id=run_id, utility=utility, station_id=f"s{i}", src="z1" if i == 0 else "z2", n=rows) for i in range(n)]


def test_build_counts_stations_rows_and_layers_and_sorts_the_lists():
    rec = rr.build(["b", "a", "c"], ["z2", "z1", "z2"], 8760, "U")
    assert rec["stations"] == 3 and rec["rows"] == 3 * 8760 and rec["fiscal_year"] == 2024
    assert rec["by_src"] == {"z1": [["U", "a"]], "z2": [["U", "b"], ["U", "c"]]}


def test_what_persist_builds_equals_what_a_fresh_count_of_the_rows_gives_run_by_run():
    built = rr.build(["s0", "s1", "s2"], ["z1", "z2", "z2"], 8760, "U")
    assert rr.canonical(built) == rr.from_groups(_groups(), 2024)["r1"]
    assert rr.from_groups(_groups(), 2025)["r1"]["fiscal_year"] == 2025 == rr.build(["s0"], ["z1"], 8760, "U", fiscal_year=2025)["fiscal_year"]


def test_the_published_run_pattern_follows_the_year():
    assert rr.published_run_pattern(2024) == "stage2_pvaware_fy2024_%"                         # the pattern FY2024 has always been read by
    assert rr.published_run_pattern(2025) == "stage2_pvaware_fy2025_%"


def test_summarise_gives_what_c15_published_from_the_scan():
    recs = {"r1": rr.build(["a", "b"], ["z1", "z2"], 1, "U"), "r2": rr.build(["a", "c"], ["z1s", "z2"], 1, "V")}
    n, srcs, run_ids, pairs = rr.summarise(recs)
    assert n == 4 and run_ids == ["r1", "r2"] and pairs == [("U", "a"), ("U", "b"), ("V", "a"), ("V", "c")]    # the same id under another utility is another station
    assert srcs == {"z1": 1, "z2": 2, "z1s": 1}
    twice = {"r1": rr.build(["a"], ["z1"], 1, "U"), "r2": rr.build(["a"], ["z2"], 1, "U")}                      # one station in two runs: one station, max(src) as before
    assert rr.summarise(twice)[:2] == (1, {"z2": 1})


def test_no_record_at_all_is_a_failure_that_names_the_way_out():
    why = rr.problem({}, 2024)
    assert why and "persist_record" in why and "persist_stage2_fy2024" in why and "migrate_056" in why and "fiscal year 2024" in why
    assert rr.problem({"r1": {}}, 2024) is None and "fiscal year 2025" in rr.problem({}, 2025)


def test_compare_is_none_when_the_record_equals_the_rows_and_names_each_difference_otherwise():
    rec = rr.build(["s0", "s1", "s2"], ["z1", "z2", "z2"], 8760, "U")
    assert rr.compare(Db({"r1": rec}, _groups()), 2024) is None                            # the order the database sorted the lists in does not matter
    assert rr.compare(Db({"r1": dict(rec, by_src={k: v[::-1] for k, v in rec["by_src"].items()}, recorded_by="x")}, _groups()), 2024) is None
    moved = rr.compare(Db({"r1": rec}, _groups(n=4)), 2024)
    assert moved and "r1" in moved and "3 stations" in moved and "4 /" in moved and "migrate_056" in moved
    swapped = rr.compare(Db({"r1": dict(rec, by_src={"z1": [["U", "s1"]], "z2": [["U", "s0"], ["U", "s2"]]})}, _groups()), 2024)
    assert swapped and "source mix or station list differs" in swapped
    assert "r2: rows but no record" in rr.compare(Db({"r1": rec}, _groups() + _groups("r2")), 2024)
    assert "r3: a record but no rows" in rr.compare(Db({"r1": rec, "r3": rec}, _groups()), 2024)


def test_the_queries_read_only_and_the_fresh_one_is_the_old_scans_grouping():
    load, fresh = rr.load_sql(2024), rr.fresh_sql(2024)
    assert "UPDATE" not in load and "INSERT" not in fresh
    assert f"FROM {rr.TABLE} WHERE fiscal_year = 2024 GROUP BY" in fresh and rr.TABLE.endswith(".estimated_demand") and "estimated_demand" not in load   # the table with its year predicate; a pull request never scans the rows
    assert "GROUP BY run_id, utility, station_id" in fresh and "max(src)" in fresh
    assert load.endswith("::int = 2024") and rr.load_sql(2025).endswith("::int = 2025") and "fiscal_year = 2025 GROUP BY" in rr.fresh_sql(2025)


def test_c15_reads_the_record_and_scans_the_rows_only_in_the_full_tier():
    src = (REPO / "dt" / "publish" / "gen_key_numbers.py").read_text(encoding="utf-8")
    code = "\n".join(l for l in src.splitlines() if not l.strip().startswith("#"))
    assert "FROM lab_data.estimated_demand_fy2024" not in code                                                       # no scan of the rows is left in the generator's `--check`'s own queries
    assert "_rr.load(_db, year)" in src and "_rr.summarise(records)" in src and "persist_record" in src
    gate = src[src.index("if check and _cov.live_compare_due"):src.index("_fresh.load(year)")]
    assert "_rr.compare(_db, year)" in gate and 'print(f"FAIL: {rec_drift}")' in gate                                 # the full tier: the record must equal the rows
    assert src.index("no_record = _rr.problem(records, year)") < src.index("_cov.stale(_db)")                        # no record is red before anything else is read


def test_persist_writes_the_record_in_the_rows_transaction():
    src = (REPO / "pipelines" / "persist_stage2_fy2024.py").read_text(encoding="utf-8")
    assert "persist_record(st, src, len(IDX), u)" in src
    sql = src[src.index("SLOT_SQL = "):src.index("def target_for")]
    assert "persist_record" in sql.split("VALUES")[0] and "persist_record = EXCLUDED.persist_record" in sql               # a re-run replaces the record with the rows
    assert "import run_record" not in src and "estimated_demand_fy2024" not in src   # persist imports no new module


def test_migrate_056_adds_the_column_backfills_once_and_stops_on_a_run_without_a_row():
    assert "ADD COLUMN IF NOT EXISTS persist_record jsonb" in SQL and "e.persist_record IS NULL" in SQL                     # idempotent: only a missing record is filled
    assert "pg_control_system()" in SQL and "'7652183840304943142'" in SQL and SQL.index("pg_control_system()") < SQL.index("ALTER TABLE lab_data.estimation_run ADD")
    assert "coalesce(max(src), '')" in SQL and "GROUP BY run_id, utility, station_id" in SQL                                  # the grouping the generator's `--check`'s old queries used
    assert "'migrate_056 backfill'" in SQL and "RAISE EXCEPTION" in SQL and "Reversal:" in SQL
    assert "metrics" not in SQL.split("UPDATE lab_data.estimation_run")[1].split("FROM _persist_rec")[0]                                # an estimate's scores are not touched


def test_migrate_056_does_the_slow_scan_before_it_takes_the_lock_and_gives_up_rather_than_queue():
    alter = SQL.index("ALTER TABLE lab_data.estimation_run ADD")
    assert SQL.index("CREATE TEMP TABLE _persist_g") < SQL.index("CREATE TEMP TABLE _persist_rec") < SQL.index("SET LOCAL lock_timeout") < alter   # the scan and the records before the ACCESS EXCLUSIVE lock
    assert "estimated_demand_fy2024" not in SQL[alter:].replace("lab_data.estimated_demand_fy2024 have no", "")          # nothing after the lock reads the estimate again
    assert "lock_timeout = '10s'" in SQL


def test_persists_own_builder_equals_run_records_build_and_a_fresh_count():
    import numpy as np
    spec = importlib.util.spec_from_file_location("persist_under_test", REPO / "pipelines" / "persist_stage2_fy2024.py")
    persist = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(persist)
    st, src = np.array(["s2", "s0", "s1", "\u5c403"]), np.array(["z2", "z1", "z1s", "z2"])
    mine = persist.persist_record(st, src, 8760, "U")
    assert rr.canonical(mine) == rr.canonical(rr.build(st, src, 8760, "U"))
    groups = [dict(run_id="r", utility="U", station_id=str(a), src=str(b), n=8760) for a, b in zip(st, src, strict=False)]
    assert rr.canonical(mine) == rr.from_groups(groups, 2024)["r"] and mine["fiscal_year"] == 2024

