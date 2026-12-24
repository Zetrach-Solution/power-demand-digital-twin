"""The two keys the ESI phase-4 script quotes (Zetrach-Solution/power-grid-dt-history#799 item 10): headroom.share_of_hours, headroom.n_no_value.

Each is computed by dt/publish/gen_key_numbers.py and none is typed. The percentile position the map value is read at is the same constant the key quotes, so the
text "reached in at least 90 percent of the hours" cannot drift from the arithmetic.
"""
import json
import math
import pathlib
import types

import numpy as np
import psycopg
import pytest

from dt.core import disclosure_rules
from dt.core.fiscal_calendar import fiscal_year_hours
from dt.publish import key_numbers as gen
from dt.publish import headroom

REPO = pathlib.Path(__file__).resolve().parents[2]
GEN = REPO / "dt" / "publish" / "key_numbers.py"  # the generator's code; dt/publish/gen_key_numbers.py runs its main()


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


def pub_no_value_function(connect, year=2024):
    """The generator's function for year `year` (importing the generator reads no database). `connect` stands in for psycopg.connect."""
    psycopg.connect = connect  # only the connection is faked: dt.db.bind needs the real driver's adapters
    return lambda run=None: gen.pub_no_value(year, run)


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
    assert "WHERE i.run_id = 'fill1.2026-10-28' AND i.fiscal_year = 2024" in sql and "run_sealed" not in sql and "NOT s.reverse_eligible" in sql   # the named run of the year, with no seal condition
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
    assert "run_sealed" in sql and "NOT s.reverse_eligible" in sql and "WHERE i.fiscal_year = 2024 ORDER BY i.fiscal_year DESC, i.built_at DESC, i.run_id DESC LIMIT 1" in sql
    assert "default_transaction_read_only=on" in args[0][1]["options"]
    pub_no_value_function(connect, 2025)()
    assert "WHERE i.fiscal_year = 2025 ORDER BY" in seen[-1]                                       # the newest sealed build of the year asked for, not of any year


def test_the_default_year_is_the_newest_sealed_builds_and_none_without_the_database(monkeypatch):
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "postgresql://x")
    seen = []
    psycopg.connect = lambda dsn, **kw: FakeConn([(2025,)], seen=seen)
    assert gen.pub_year() == 2025
    assert seen[-1].startswith("SELECT max(i.fiscal_year) FROM metadata.build_info i JOIN metadata.build_definition d") and "d.name = 'run_sealed'" in seen[-1]
    psycopg.connect = lambda dsn, **kw: FakeConn([(None,)])
    assert gen.pub_year() is None                                                                  # no sealed build: no year from the database
    monkeypatch.delenv("PGDT_PUB_DSN_RO")
    assert gen.pub_year() is None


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
    assert 'if pub is None and not check and not without_pub:' in text and "--without-pub" in text
    assert 'elif cur_h["n_no_value"] != pub[0]:' in text        # a stale count is drift when the sealed run can be read


# ── the year, the layout, the check and the promotion, on a temporary docs folder: the figures are faked, no database is read ──
def _kn(year):
    return {**dict.fromkeys(gen.compared_keys(year), 1), "stations": dict.fromkeys(("registry_daicho", "estimated", "daicho_covered", "headline"), 1),
            "valid_tiers": {"T1_measured": 1}, "measured_share_pct": 1, "model_share_pct": 1, "headroom": {"share_of_hours": headroom.SHARE_OF_HOURS_PCT}}


def _write(path, year):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(_kn(year)), encoding="utf-8")


@pytest.fixture
def docs(tmp_path, monkeypatch):
    """A docs folder whose key_numbers.json is FY2024; `asked` records each (year, check) the generator computed figures for."""
    _write(tmp_path / "key_numbers.json", 2024)
    monkeypatch.setattr(gen, "DOCS", tmp_path)
    monkeypatch.setattr(gen, "OUT", tmp_path / "key_numbers.json")
    asked = []

    def figures(year, check, pub_run=None, without_pub=False):
        asked.append((year, check))
        return _kn(year), {}, {}, None

    monkeypatch.setattr(gen, "figures", figures)
    monkeypatch.setattr(gen, "pub_year", lambda: None)
    return types.SimpleNamespace(path=tmp_path, asked=asked)


def _exit(argv):
    with pytest.raises(SystemExit) as e:
        gen.main(argv)
    return e.value.code


def test_the_year_of_a_file_is_its_one_hours_key_and_the_year_bearing_keys_follow_the_year(docs):
    assert gen.file_year(docs.path / "key_numbers.json") == 2024
    for keys in ({}, {"hours_fy2024": 1, "hours_fy2025": 1}):
        (docs.path / "bad.json").write_text(json.dumps(keys), encoding="utf-8")
        with pytest.raises(SystemExit, match="exactly one hours_fy<YYYY> key"):
            gen.file_year(docs.path / "bad.json")
    assert gen.path_for(2024, docs.path) == docs.path / "key_numbers.json"                       # the current year: the file every consumer reads
    assert gen.path_for(2025, docs.path) == docs.path / "key_numbers" / "fy2025.json"            # any other year: its history file
    assert {"hours_fy2025", "capture_fy2025"} <= set(gen.compared_keys(2025)) and not any("2024" in k for k in gen.compared_keys(2025))


def test_check_without_a_year_checks_every_file_against_its_own_year(docs, capsys):
    _write(docs.path / "key_numbers" / "fy2023.json", 2023)
    assert _exit(["--check"]) == 0 and docs.asked == [(2024, True), (2023, True)]
    assert capsys.readouterr().out.splitlines()[-1] == "PASS: key_numbers.json, key_numbers/fy2023.json agree with the database"
    (docs.path / "key_numbers" / "fy2023.json").write_text(json.dumps({**_kn(2023), "regions": 9}), encoding="utf-8")
    assert _exit(["--check"]) == 1 and "key_numbers/fy2023.json:\n  regions:" in capsys.readouterr().out
    docs.asked.clear()
    assert _exit(["--check", "--fiscal-year", "2024"]) == 0 and docs.asked == [(2024, True)]   # one year: that file alone
    assert capsys.readouterr().out.splitlines()[-1] == "PASS: key_numbers.json agrees with the database"
    assert _exit(["--check", "--fiscal-year", "2026"]) == 1 and "key_numbers/fy2026.json is missing" in capsys.readouterr().out


def test_generation_takes_the_newest_sealed_years_or_the_current_one_and_never_writes_the_current_year_twice(docs, monkeypatch):
    gen.main([])                                                                                  # no publication database: the current year
    assert docs.asked == [(2024, False)] and not (docs.path / "key_numbers").exists()
    current = (docs.path / "key_numbers.json").read_bytes()
    monkeypatch.setattr(gen, "pub_year", lambda: 2025)
    gen.main([])                                                                                  # the newest sealed build is FY2025: its history file
    assert docs.asked[-1] == (2025, False) and json.loads((docs.path / "key_numbers" / "fy2025.json").read_text(encoding="utf-8")) == _kn(2025)
    assert (docs.path / "key_numbers.json").read_bytes() == current                              # the published year did not move
    gen.main(["--fiscal-year", "current"])
    assert docs.asked[-1] == (2024, False)                                                        # the nightly refresh's form: the current year, whatever is sealed
    monkeypatch.setattr(gen, "pub_year", lambda: pytest.fail("--without-pub reads no publication database"))
    gen.main(["--without-pub"])
    assert docs.asked[-1] == (2024, False)
    assert _exit(["--fiscal-year", "24"]) == 2


def test_promotion_moves_the_current_file_to_the_history_and_writes_the_new_year_from_its_figures(docs):
    old = (docs.path / "key_numbers.json").read_bytes()
    _write(docs.path / "key_numbers" / "fy2025.json", 2025)
    gen.main(["--promote", "2025"])
    assert docs.asked == [(2025, False)]                                                          # generated, never copied from the history file
    assert (docs.path / "key_numbers" / "fy2024.json").read_bytes() == old                       # the old year, byte for byte
    assert gen.file_year(docs.path / "key_numbers.json") == 2025 and not (docs.path / "key_numbers" / "fy2025.json").exists()
    with pytest.raises(SystemExit, match="already the current year"):
        gen.promote(2025, _kn(2025), docs.path)


def test_a_key_left_out_of_a_year_is_named_and_a_file_that_carries_it_is_drift(docs, capsys):
    path = docs.path / "key_numbers" / "fy2025.json"
    _write(path, 2025)
    left = {"validation_entries": "the accuracy panel describes fiscal year 2024, not 2025"}
    assert gen.check_file(path, 2025, _kn(2025), {}, left, None) == ["  validation_entries: in the file, but left out of FY2025's figures"]
    assert "NOTE: validation_entries is left out of FY2025's figures (the accuracy panel describes" in capsys.readouterr().out
