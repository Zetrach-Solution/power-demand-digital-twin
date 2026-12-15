"""The platform's readers of slice 5 bind their values (#345, slice 5 of docs/proposals/2026-12-15_db_client_psycopg.md, first part): level 1 of the plan's proof.

For every statement converted, the text sent (dt.db.bind, what `text`, `rows` and psql receive) is compared with the text the old code built by interpolation, for the
values the code passes in production. The old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names
the change: the hourly export's hand-quoted run-id list is now `= ANY('{...}')`, and db/tuning.py's ALTER SYSTEM names the setting as a quoted identifier. The freshness
statement (dt/publish/freshness_rows.py and orchestration/freshness.py) had only a module constant formatted in; it is now one literal, pinned to the same text. No database."""

import ast
import pathlib
import sys
import types

import psycopg
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db"))
import tuning  # noqa: E402

from dt import db  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  named once: the naming registry retires it
from dt.publish import freshness_rows  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402

RUNS = ["fill1.2026-10-28", "v6_5.KANSAI.2026-11-02", "v6_5.TEPCO.2026-11-02"]
UTILITIES = ["CHUBU", "KANSAI", "TEPCO"]


# ── db/tuning.py ──────────────────────────────────────────────────────────────────
def old_current(k):
    return f"SELECT setting||coalesce(unit,'') FROM pg_settings WHERE name='{k}'"


def old_alter(k, v):
    return f"ALTER SYSTEM SET {k} = '{v}'"


@pytest.mark.parametrize("name", list(tuning.RULES))
def test_tuning_reads_each_setting_with_the_same_text(name):
    assert tuning.current_sql(name) == old_current(name)


def test_tuning_alter_system_binds_the_value_and_quotes_the_setting_name_on_purpose():
    for k, v in tuning.compute(125.6, 24).items():
        got = tuning.alter_sql(k, v)
        # the one change: the setting name, from RULES, is an identifier now ("shared_buffers"), which ALTER SYSTEM accepts as the same name
        assert got == old_alter(f'"{k}"', v)
        assert got.replace(f'"{k}"', k, 1) == old_alter(k, v)


def test_tuning_a_value_with_an_apostrophe_is_one_literal():
    assert tuning.alter_sql("work_mem", "6'4MB") == """ALTER SYSTEM SET "work_mem" = '6''4MB'"""


# ── dt/publish/hourly_export.py ──────────────────────────────────────────────────
def old_found():
    return f"SELECT DISTINCT utility, run_id FROM {E}.estimated_demand WHERE fiscal_year={he.FISCAL_YEAR} ORDER BY 1, 2"


def old_series(u, run_ids):
    quoted = ",".join("'" + r.replace("'", "''") + "'" for r in sorted(run_ids))
    return (
        "SELECT station_id, "
        "array_to_string(array_agg(demand_net_mw ORDER BY ts), ','), "
        "array_to_string(array_agg(demand_gross_mw ORDER BY ts), ','), "
        "array_to_string(array_agg(pv_mw ORDER BY ts), ',') "
        f"FROM {E}.estimated_demand WHERE fiscal_year={he.FISCAL_YEAR} AND utility='{u}' AND run_id IN ({quoted}) "
        "GROUP BY station_id ORDER BY station_id"
    )


def test_hourly_export_binds_the_year_utility_and_run_ids(monkeypatch):
    sent = []

    def rows(q, sep="|", options=None, *, params=None):
        sent.append(bind(q, params))
        return [(u, r) for u in UTILITIES for r in RUNS if r.startswith("fill") or u in r]

    def text(q, options=None, *, params=None):
        sent.append(bind(q, params))
        return ""

    monkeypatch.setattr(db, "rows", rows)
    monkeypatch.setattr(db, "text", text)
    monkeypatch.setattr(he, "check_runs", lambda found, allowed: None)
    stations, found = he.read_stations(set(RUNS))
    assert stations == [] and sorted(found) == UTILITIES
    assert sent[0] == old_found()  # the same text
    assert len(sent) == 1 + len(UTILITIES)
    for u, got in zip(UTILITIES, sent[1:], strict=True):
        before = old_series(u, RUNS)
        # the one change: the hand-quoted IN list is now = ANY('{...}'), the same set of run ids, sorted as before
        listed = "IN (" + ",".join(f"'{r}'" for r in sorted(RUNS)) + ")"
        assert got == before.replace(listed, "= ANY('{" + ",".join(sorted(RUNS)) + "}')")
        assert f"utility='{u}'" in got and f"fiscal_year={he.FISCAL_YEAR} " in got


# ── the freshness statement: dt/publish/freshness_rows.py and orchestration/freshness.py ──
def old_freshness_select(view):
    return f"SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at FROM {view} ORDER BY utility, fiscal_year"


def test_the_freshness_statement_is_one_literal_with_the_same_text():
    sys.path.insert(0, str(ROOT / "orchestration"))
    import freshness as page

    assert freshness_rows.SELECT == old_freshness_select(freshness_rows.VIEW)
    assert page.SELECT == old_freshness_select(page.VIEW) == freshness_rows.SELECT


# ── dt/publish/gen_key_numbers.py: the newest sealed run, or a named run, on the publication database ──
GEN = ROOT / "dt" / "publish" / "gen_key_numbers.py"
SEAL = "run_sealed"


def old_pub_sql(run):
    chosen = (
        f"SELECT i.run_id FROM metadata.build_info i WHERE i.run_id = '{run}'"
        if run is not None
        else f"SELECT i.run_id FROM metadata.build_info i JOIN metadata.build_definition d ON d.run_id = i.run_id AND d.name = '{SEAL}' AND d.value = i.run_id "
        f"ORDER BY i.built_at DESC, i.run_id DESC LIMIT 1"
    )
    return (
        f"WITH r AS ({chosen}) "
        f"SELECT r.run_id, count(*) FILTER (WHERE NOT s.reverse_eligible), count(*) FROM r JOIN pub.station s ON s.run_id = r.run_id GROUP BY r.run_id"
    )


class Conn:
    def __init__(self, seen):
        self.seen = seen

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql):
        self.seen.append(sql)
        out = [("pub_api_ro",)] if sql == "SELECT current_user" else [("r", 1, 2)]
        return types.SimpleNamespace(fetchone=lambda: out[0], fetchall=lambda: out)


@pytest.mark.parametrize("run", [None, *RUNS])
def test_gen_key_numbers_binds_the_run_or_the_seal_name_with_the_same_text(monkeypatch, run):
    """The function compiled alone (the script queries the database on import), with only the driver's connection faked."""
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://pub_api_ro@127.0.0.1:55433/pgdt_pub")
    tree = ast.parse(GEN.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "pub_no_value")
    ns = {"os": __import__("os"), "_SEAL_NAME": SEAL, "_db": db}
    exec(compile(ast.Module([node], []), str(GEN), "exec"), ns)
    seen = []
    monkeypatch.setattr(psycopg, "connect", lambda dsn, **kw: Conn(seen))
    assert ns["pub_no_value"](run) == (1, "r", 2)
    assert seen[-1] == old_pub_sql(run)
