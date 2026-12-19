"""dt/ingest/coverage_refresh.py, migrate_054 and 055: the stored input_coverage can never be stale without the generator's `--check` saying so (2026-11-23). Since migrate_058 the rows are
the dbt model's and Airflow rebuilds them (orchestration/dags/pgdt_dbt.py); this module only reads, and no loader rebuilds anything."""
import importlib.util
import pathlib
import types

REPO = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("coverage_refresh_under_test", REPO / "dt" / "ingest" / "coverage_refresh.py")
cr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cr)
SQL = (REPO / "db" / "migrate_054_input_coverage_stored.sql").read_text(encoding="utf-8")


class FakeDb:
    def __init__(self, out="", rc=0, err="", boom=False):
        self.out, self.rc, self.err, self.boom, self.calls = out, rc, err, boom, []

    def psql(self, args, **kw):
        if self.boom:
            raise OSError("docker is not answering")
        self.calls.append(args)
        return types.SimpleNamespace(returncode=self.rc, stdout=self.out.encode(), stderr=self.err.encode())


def test_judge_fresh_stale_empty_and_never_loaded():
    assert cr.judge("30|2026-11-23 10:00:00+09|2026-11-23 09:00:00+09|t") is None                        # built at or after the newest load
    stale = cr.judge("30|2026-11-23 08:00:00+09|2026-11-23 09:00:00+09|f")
    assert stale and cr.REBUILD in stale and "never rebuilds" in stale and "09:00:00" in stale              # stale: red, naming what rebuilds it
    assert "holds no row" in cr.judge("0||2026-11-23 09:00:00+09|t") and cr.REBUILD in cr.judge("0||2026-11-23 09:00:00+09|t")
    assert cr.judge("12|2026-11-23 08:00:00+09||t") is None                                                # no recorded batch at all: nothing newer than the summary
    assert cr.judge("garbage") and "cannot be judged" in cr.judge("garbage")                                 # an unreadable answer is not fresh
    assert "the Airflow DAG pgdt_dbt " in cr.REBUILD and "after each flow load that Airflow runs" in cr.REBUILD and "every 15 minutes" not in cr.REBUILD


def test_check_gives_the_exit_code_the_dag_builds_on_and_reads_only():
    ok = FakeDb("30|2026-11-23 10:00:00+09|2026-11-23 09:00:00+09|t")
    assert cr.check(ok) == (cr.FRESH, None)
    assert len(ok.calls) == 1 and "REFRESH" not in ok.calls[0][-1] and "SELECT" in ok.calls[0][-1]       # one read, no refresh
    assert cr.stale(ok) is None
    assert cr.check(FakeDb("30|2026-11-23 08:00:00+09|2026-11-23 09:00:00+09|f"))[0] == cr.STALE
    assert cr.check(FakeDb("0||2026-11-23 09:00:00+09|t"))[0] == cr.STALE                                 # no row: a build makes them
    assert cr.check(FakeDb("garbage"))[0] == cr.UNREADABLE                                                 # an answer that is not a count: no build on a guess
    code, why = cr.check(FakeDb(rc=1, err='relation "public_data.input_coverage" does not exist'))
    assert code == cr.UNREADABLE and "could not be read" in why and "migrate_058" in why                   # a build does not create the view: red, not a build
    assert (cr.FRESH, cr.STALE, cr.UNREADABLE) == (0, 1, 2)                                                # the exit codes orchestration/dags/pgdt_dbt.py reads


def test_main_only_checks_and_exits_with_the_code(monkeypatch, capsys):
    monkeypatch.setattr(cr, "check", lambda db=None: (cr.STALE, "stale: why"))
    assert cr.main(["--check"]) == cr.STALE and "stale: why" in capsys.readouterr().out
    monkeypatch.setattr(cr, "check", lambda db=None: (cr.FRESH, None))
    assert cr.main(["--check"]) == cr.FRESH and "is fresh" in capsys.readouterr().out
    assert cr.main([]) == cr.UNREADABLE and "only reads" in capsys.readouterr().out                       # it no longer refreshes: no flag is not a refresh
    for gone in ("refresh", "refresh_after_load", "REFRESH_SQL", "REFRESH_COMMAND"):
        assert not hasattr(cr, gone), gone


def test_the_full_comparison_runs_where_the_state_contracts_run():
    assert cr.live_compare_due({}) is True                                                                    # a developer's run, the nightly, a push to main
    assert cr.live_compare_due({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true"}) is False     # a pull request in CI
    assert cr.live_compare_due({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true", "PGDT_CONTRACTS_FULL": "1"}) is True
    assert cr.drift(FakeDb("0")) is None
    d = cr.drift(FakeDb("3"))
    assert d and "3 row(s)" in d and "pgdt_dbt by hand" in d
    assert "EXCEPT" in cr.DRIFT_SQL and cr.DRIFT_SQL.count("flow_estimation_input") == 2 and cr.DRIFT_SQL.count("input_coverage") == 2   # both directions


def test_no_loader_rebuilds_the_coverage_airflow_does():
    src = (REPO / "dt" / "ingest" / "flow_reload.py").read_text(encoding="utf-8")
    body = src[src.index("def run_reload("):src.index("_open_batches = {}")]
    assert "coverage_refresh" not in body and "refresh_input_coverage" not in src                         # migrate_058 removed the function and the call
    assert "pgdt_dbt" in body                                                                              # the comment says who rebuilds it
    for loader in ("ingest_flow_measured_fy2024", "ingest_flow_measured_rest", "ingest_flow_measured_tepco"):
        text = (REPO / "dt" / "ingest" / f"{loader}.py").read_text(encoding="utf-8")
        assert "flow_reload.run_reload(" in text and "coverage_refresh" not in text
    dag = (REPO / "orchestration" / "dags" / "pgdt_dbt.py").read_text(encoding="utf-8")
    assert 'COVERAGE_CHECK = "dt/ingest/coverage_refresh.py --check"' in dag                               # the DAG reads the same check the generator's `--check` reads


def test_c15_checks_freshness_before_it_reads_and_a_stale_summary_stops_it():
    src = (REPO / "dt" / "publish" / "gen_key_numbers.py").read_text(encoding="utf-8")
    assert src.index("_cov.stale(_db)") < src.index("_fresh.load()")
    gate = src[src.index("_stale = _cov.stale(_db)"):src.index("from dt.publish import freshness_rows")]
    assert 'print(f"FAIL: {_stale}")' in gate and "sys.exit(1)" in gate and "refresh" not in gate.replace("refresh command", "")   # read-only: it never calls refresh
    assert "_cov.live_compare_due(os.environ)" in gate and "_cov.drift(_db)" in gate


def test_migrate_054_keeps_the_name_the_columns_and_the_grants_and_is_idempotent():
    assert "CREATE MATERIALIZED VIEW public_data.input_coverage AS" in SQL and "DROP VIEW public_data.input_coverage;" in SQL
    assert "now()                          AS refreshed_at" in SQL                                            # the refresh time is stored with the rows
    body = SQL[SQL.index("CREATE MATERIALIZED VIEW"):SQL.index("WITH DATA")]
    assert [c for c in ("utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at") if f"AS {c}" in body or c in ("utility", "fiscal_year")] ==         ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at"]
    assert body.index("AS n_rows") < body.index("AS n_devices") < body.index("AS min_ts") < body.index("AS max_ts") < body.index("AS loaded_at") < body.index("AS refreshed_at")   # the old seven first, in order
    assert "'utility,fiscal_year,n_rows,n_devices,min_ts,max_ts,loaded_at,refreshed_at'" in SQL                  # the column list is asserted in the migration itself
    assert "IF kind = 'm' THEN" in SQL and "RETURN;" in SQL and "kind <> 'v'" in SQL                            # a second run stops; anything else stops loudly
    assert "REVOKE ALL ON public_data.input_coverage FROM PUBLIC" in SQL and "researcher_rw" in SQL and "pi_admin" in SQL
    assert "GRANT SELECT ON public_data.input_coverage TO %I" in SQL                                            # the readers are kept by role
    assert "public_data.flow_estimation_input" in SQL and "estimated_demand" not in SQL   # counts and times over the estimation input only
    assert "Reversal:" in SQL and "UPDATE metadata.table_catalog" in SQL
    assert "pg_control_system()" in SQL and "'7652183840304943142'" in SQL and SQL.index("pg_control_system()") < SQL.index("DROP VIEW")      # pgdt-db only
    # the refresh function: REFRESH needs the owner on PostgreSQL 16 and the loaders are pgdt_platform, so a SECURITY DEFINER function does that one thing
    assert "CREATE OR REPLACE FUNCTION public_data.refresh_input_coverage() RETURNS void" in SQL and "SECURITY DEFINER SET search_path = pg_catalog, public_data" in SQL
    assert "REFRESH MATERIALIZED VIEW public_data.input_coverage; END" in SQL and "OWNER TO %I" in SQL
    assert "REVOKE ALL ON FUNCTION public_data.refresh_input_coverage() FROM PUBLIC" in SQL and "GRANT EXECUTE ON FUNCTION public_data.refresh_input_coverage() TO pgdt_platform" in SQL
    for asserted in ("NOT f.prosecdef", "NOT f.same_owner", "no pinned search_path", "executable by PUBLIC"):      # the assert block checks it all after the swap
        assert asserted in SQL


SQL55 = (REPO / "db" / "migrate_055_refresh_function_search_path.sql").read_text(encoding="utf-8")


def test_migrate_055_pins_the_documented_search_path_and_asserts_the_acl():
    assert "SECURITY DEFINER SET search_path = pg_catalog, pg_temp" in SQL55                                 # pg_temp last: the PostgreSQL-documented form
    assert "search_path = pg_catalog, public_data" not in SQL55.split("\nCREATE OR REPLACE FUNCTION")[1]     # the old path is gone from the function itself
    assert "REFRESH MATERIALIZED VIEW public_data.input_coverage; END" in SQL55                              # the body qualifies its one relation
    assert "pg_control_system()" in SQL55 and "'7652183840304943142'" in SQL55 and SQL55.index("pg_control_system()") < SQL55.index("\nCREATE OR REPLACE FUNCTION")
    assert "ARRAY['search_path=pg_catalog, pg_temp']" in SQL55                                               # exact, not merely present
    assert "aclexplode(f.proacl)" in SQL55 and "'pgdt_platform'" in SQL55 and "f.proacl IS NULL" in SQL55    # the ACL is read grantee by grantee; the default ACL is refused
    assert "Reversal:" in SQL55
