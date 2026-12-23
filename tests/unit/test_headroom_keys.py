"""The two keys the ESI phase-4 script quotes (Zetrach-Solution/power-grid-dt-history#799 item 10): headroom.share_of_hours, headroom.n_no_value.

Each is computed by dt/publish/gen_key_numbers.py and none is typed. The percentile position the map value is read at is the same constant the key quotes, so the
text "reached in at least 90 percent of the hours" cannot drift from the arithmetic.
"""
import ast
import math
import pathlib
import types

import numpy as np
import psycopg
import pytest

from dt import db
from dt.core import disclosure_rules
from dt.core.fiscal_calendar import fiscal_year_hours
from dt.publish import headroom

REPO = pathlib.Path(__file__).resolve().parents[2]
GEN = REPO / "dt" / "publish" / "gen_key_numbers.py"


def test_the_share_is_ninety_and_the_position_is_the_one_the_map_value_has_always_been_read_at():
    assert headroom.SHARE_OF_HOURS_PCT == 90
    assert headroom.reached_index(fiscal_year_hours(2024)) == 876 == math.floor(fiscal_year_hours(2024) * 0.1)        # FY2024, as published
    assert headroom.reached_index(fiscal_year_hours(2027)) == math.floor(fiscal_year_hours(2027) * 0.1)               # a year with 29 February


@pytest.mark.parametrize("hours", [fiscal_year_hours(2024), fiscal_year_hours(2027)])
@pytest.mark.parametrize("kind", headroom.KINDS)
def test_the_value_read_at_that_position_equals_the_old_float_expression_for_random_series(kind, hours):
    rng = np.random.default_rng(20261102)
    for _ in range(25):
        net = rng.normal(0, 8, hours).astype(np.float32)
        got = headroom.headroom_of(20.0, "z1", net, kind)["reached90"]
        raw = ((np.float64(20.0) - net.astype(np.float64)) if kind == "load" else (np.float64(20.0) + net.astype(np.float64))).astype(np.float32)
        assert got == max(0.0, float(np.sort(raw)[math.floor(hours * 0.1)]))


def test_the_two_keys_are_published_to_members_and_listed_once():
    for key in ("headroom.share_of_hours", "headroom.n_no_value"):
        assert disclosure_rules.key_number_listed(key, disclosure_rules.KEY_NUMBERS_PUBLISHED)
        assert not disclosure_rules.key_number_listed(key, disclosure_rules.KEY_NUMBERS_HELD_BACK)


def test_no_number_is_typed_for_either_key_and_the_floor_key_is_gone():
    text = GEN.read_text(encoding="utf-8")
    assert '"share_of_hours": _hr.SHARE_OF_HOURS_PCT' in text
    assert "display_floor_mw" not in text and "floor_mw" not in text
    assert not disclosure_rules.key_number_listed("display_floor_mw", disclosure_rules.KEY_NUMBERS_PUBLISHED)


def pub_no_value_function(connect):
    """The function as written in gen_key_numbers.py, compiled alone: the script itself runs its database queries on import. `connect` stands in for psycopg.connect."""
    tree = ast.parse(GEN.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "pub_no_value")
    ns = {"os": __import__("os"), "_SEAL_NAME": "run_sealed", "_db": db}
    exec(compile(ast.Module([node], []), str(GEN), "exec"), ns)
    psycopg.connect = connect  # only the connection is faked: dt.db.bind needs the real driver's adapters
    return ns["pub_no_value"]


class FakeConn:
    def __init__(self, rows, user="pub_api_ro", seen=None):
        self.rows, self.user, self.seen = rows, user, seen

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql):
        if self.seen is not None:
            self.seen.append(sql)
        out = [(self.user,)] if sql.startswith("SELECT current_user") else self.rows
        return types.SimpleNamespace(fetchone=lambda: out[0], fetchall=lambda: out)


@pytest.fixture(autouse=True)
def _restore_psycopg(monkeypatch):
    monkeypatch.setattr(psycopg, "connect", psycopg.connect)  # undone after each test


def test_a_named_run_is_counted_whether_or_not_it_is_sealed_and_a_malformed_name_reads_nothing(monkeypatch):
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://pub_api_ro@127.0.0.1:55433/pgdt_pub")
    seen = []
    fn = pub_no_value_function(lambda dsn, **kw: FakeConn([("fill1.2026-10-28", 1922, 5968)], seen=seen))
    assert fn("fill1.2026-10-28") == (1922, "fill1.2026-10-28", 5968)
    sql = seen[-1]
    assert "WHERE i.run_id = 'fill1.2026-10-28'" in sql and "run_sealed" not in sql and "NOT s.reverse_eligible" in sql           # the named run, with no seal condition
    seen.clear()
    for bad in ("x'; DROP TABLE t; --", "", "a b", "r" * 65):
        assert fn(bad) is None
    assert seen == []                                                                              # nothing was sent to the database for a name that is not a plain run id
    fn(None)
    assert "run_sealed" in seen[-1]                                                                # no name: the newest sealed run, as before


def test_the_count_is_the_newest_sealed_runs_stations_that_are_not_reverse_eligible(monkeypatch):
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://pub_api_ro@127.0.0.1:55433/pgdt_pub")
    seen, args = [], []

    def connect(dsn, **kw):
        args.append((dsn, kw))
        return FakeConn([("run_a", 1922, 5968)], seen=seen)
    assert pub_no_value_function(connect)() == (1922, "run_a", 5968)
    sql = seen[-1]
    assert "run_sealed" in sql and "NOT s.reverse_eligible" in sql and "ORDER BY i.built_at DESC, i.run_id DESC LIMIT 1" in sql
    assert "default_transaction_read_only=on" in args[0][1]["options"]


def test_no_dsn_no_database_or_no_sealed_run_is_none_never_a_number(monkeypatch):
    monkeypatch.delenv("PGDT_PUB_DSN_RO", raising=False)
    assert pub_no_value_function(lambda dsn, **kw: FakeConn([("run_a", 1, 2)]))() is None      # no DSN: no read
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://x")
    assert pub_no_value_function(lambda dsn, **kw: FakeConn([]))() is None

    def gone(dsn, **kw):
        raise OSError("connection refused")
    assert pub_no_value_function(gone)() is None


def test_a_connection_that_is_not_the_member_role_is_refused(monkeypatch):
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://x")
    for user in ("postgres", "pub_api_internal", "dt_ro"):
        assert pub_no_value_function(lambda dsn, u=user, **kw: FakeConn([("run_a", 1, 2)], user=u))() is None


def test_the_script_reads_the_publication_database_with_a_driver_and_not_a_psql_command_line():
    text = GEN.read_text(encoding="utf-8")
    assert "subprocess" not in text and "docker" not in text.lower().replace("dt/db", "")


def test_generation_stops_without_the_count_unless_told_otherwise_and_check_never_stops_for_it():
    text = GEN.read_text(encoding="utf-8")
    assert 'if _pub is None and not CHECK and not WITHOUT_PUB:' in text and "--without-pub" in text
    assert 'elif _cur_h["n_no_value"] != _pub[0]:' in text      # a stale count is drift when the sealed run can be read
