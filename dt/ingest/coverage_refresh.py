#!/usr/bin/env python3
"""Check the freshness of public_data.input_coverage, the view over the dbt model input_coverage (migrate_058, 2026-11-27). It only reads.

    python dt/ingest/coverage_refresh.py --check    # exit 0 when the stored summary is fresh, 1 (and the reason) when it is stale, 2 when it cannot be read

input_coverage is stored: the freshness figures of the key numbers (the generator's `--check`) read it instead of scanning every loaded row on every run. A stored summary that
went stale would let a wrong figure pass, so it carries `refreshed_at`, and it is stale when that is older than the newest successful public_data.flow_measured batch
in metadata.raw_ingestion (or when it holds no row at all). `stale()` is that test. The rows are dbt's (dbt/models/input_coverage.sql, a materialized view in dbt_prod, the prod target's schema, migrate_062),
and `refreshed_at` is the time of the build that made them. The rebuild is Airflow's: the DAG pgdt_dbt builds the model after each flow load that Airflow runs
(the asset event of public_data.flow_measured, orchestration/pgdt_loaders.py) and runs `--check` after the build (orchestration/dags/pgdt_dbt.py). No loader and
nothing here rebuilds it; a load run by hand, outside Airflow, leaves it stale until a manual run of that DAG.

A load that changes what the input holds without a flow_measured batch (a change of public_data.flow_input_hold or of the answer-key membership) is not seen by this test;
the nightly full tier compares the stored rows with a fresh aggregate: dt/publish/gen_key_numbers.py --check calls `drift()` whenever `live_compare_due()`
holds (on every run but a pull request's run in CI, unless PGDT_CONTRACTS_FULL=1), so such a drift is caught within a day.
"""

import sys

FRESH, STALE, UNREADABLE = 0, 1, 2  # the exit codes of --check; the DAG's run ends red unless FRESH
REBUILD = (
    "the Airflow DAG pgdt_dbt rebuilds it: after each flow load that Airflow runs (pgdt_load_flow) it builds the dbt model while the database lock is free, "
    "and a manual run of that DAG always builds (a load run by hand needs one)"
)
STALE_SQL = (
    "WITH c AS (SELECT count(*) AS n, max(refreshed_at) AS r FROM public_data.input_coverage), "
    "l AS (SELECT max(loaded_at) AS t FROM metadata.raw_ingestion "
    "WHERE target_schema = 'public_data' AND target_table = 'flow_measured' AND status = 'success') "
    "SELECT c.n, coalesce(c.r::text, ''), coalesce(l.t::text, ''), coalesce(c.r >= l.t, true) FROM c, l"
)


def _db():
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
    from dt import db

    return db


def check(db=None):
    """(FRESH, None), (STALE, why) or (UNREADABLE, why). Reads only."""
    db = db or _db()
    p = db.psql(["-v", "ON_ERROR_STOP=1", "-tA", "-F", "|", "-c", STALE_SQL], capture_output=True)
    if p.returncode:
        return UNREADABLE, (
            f"public_data.input_coverage could not be read ({p.stderr.decode('utf-8', 'replace').strip()[:160]}); it is the view over "
            f"dbt_prod.input_coverage (migrate_058, migrate_062), and a dbt build does not create the view"
        )
    return _judge(p.stdout.decode("utf-8", "replace").strip())


def stale(db=None):
    """None when the stored summary is fresh; otherwise the reason. Reads only."""
    return check(db)[1]


def judge(line):
    """The reason, or None, from the one line STALE_SQL answers: rows | refreshed_at | newest successful flow_measured load | refreshed >= load (t, f, or empty)."""
    return _judge(line)[1]


def _judge(line):
    try:
        rows, refreshed, loaded, ok = (line.split("|") + [""] * 4)[:4]
        n = int(rows)
    except ValueError:
        return (
            UNREADABLE,
            f"the freshness query answered {line!r}, which is not a row count: public_data.input_coverage cannot be judged",
        )
    if n == 0 or not refreshed:
        return STALE, f"public_data.input_coverage holds no row: {REBUILD}"
    if not loaded:
        return (
            FRESH,
            None,
        )  # nothing was ever loaded through a recorded batch: there is nothing newer than the summary
    if ok != "t":
        return STALE, (
            f"public_data.input_coverage is stale: built {refreshed}, but a flow_measured batch loaded {loaded} is newer: "
            f"{REBUILD} (this check never rebuilds)"
        )
    return FRESH, None


# The stored rows against a fresh aggregate of the input, both ways; each side is written out twice, no text spliced in.
DRIFT_SQL = (
    "SELECT count(*) FROM (("
    "SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at FROM public_data.input_coverage"
    " EXCEPT "
    "SELECT utility, fiscal_year, count(*), count(DISTINCT equipment_id), min(ts), max(ts), max(ingested_at) "
    "FROM public_data.flow_estimation_input GROUP BY utility, fiscal_year"
    ") UNION ALL ("
    "SELECT utility, fiscal_year, count(*), count(DISTINCT equipment_id), min(ts), max(ts), max(ingested_at) "
    "FROM public_data.flow_estimation_input GROUP BY utility, fiscal_year"
    " EXCEPT "
    "SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at FROM public_data.input_coverage"
    ")) d"
)


def live_compare_due(env):
    """The full recomputation runs where the state contracts run: not on a pull request in CI (contract_scope.state_off's rule), always under PGDT_CONTRACTS_FULL=1 (verify.py, the
    nightly and post-merge runs)."""
    if env.get("PGDT_CONTRACTS_FULL") == "1":
        return True
    return not (
        env.get("GITHUB_EVENT_NAME") == "pull_request" and env.get("GITHUB_ACTIONS") == "true"
    )


def drift(db=None):
    """None when the stored rows equal a fresh aggregate over public_data.flow_estimation_input (one full scan, about 2 minutes); otherwise the reason. Reads only.
    The rows are still a snapshot taken at the last build, so a change of the input without a flow_measured batch is seen here and nowhere else; the DAG does not
    see it (its check reads the load record), so the remedy is a manual run of the DAG."""
    db = db or _db()
    p = db.psql(["-v", "ON_ERROR_STOP=1", "-tA", "-c", DRIFT_SQL], capture_output=True)
    if p.returncode:
        return f"the stored coverage could not be compared with the input ({p.stderr.decode('utf-8', 'replace').strip()[:160]})"
    n = p.stdout.decode("utf-8", "replace").strip()
    return (
        None
        if n == "0"
        else (
            f"public_data.input_coverage differs from a fresh aggregate of public_data.flow_estimation_input in {n} row(s): "
            f"something changed the input without a flow_measured batch (a hold or the answer-key membership); "
            f"run the Airflow DAG pgdt_dbt by hand, which always builds"
        )
    )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv != ["--check"]:
        print(f"usage: python dt/ingest/coverage_refresh.py --check (it only reads; {REBUILD})")
        return UNREADABLE
    code, why = check()
    print(why or "public_data.input_coverage is fresh")
    return code


if __name__ == "__main__":
    sys.exit(main())
