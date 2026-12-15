"""The registry update of decision 0004, point 4 (IWA-81): it refuses before it writes.

No test here reaches a database. The database layer is replaced by a recorder, and
subprocess.run by a function that fails the test, so a leak would show up as a
failure rather than as a write. The write gate is exercised by handing `main` the
environment as a mapping; the process environment is never given ALLOW_DB_WRITE.
"""
import csv
import json
import pathlib
import re
import subprocess
import sys

import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.db import bind  # noqa: E402
from dt.validate import apply_h0_registry as A  # noqa: E402

AREAS = ["CHUBU", "CHUGOKU", "HOKKAIDO", "HOKURIKU", "KANSAI",
         "KYUSHU", "OKINAWA", "SHIKOKU", "TEPCO", "TOHOKU"]
OLD = {"monthly_blind_cv": "0.135", "monthly_blind_ratio_med": "0.949",
       "monthly_blind_min": "0.797", "monthly_blind_max": "1.239"}
NEW_COLS = {"month_cv": "0.099", "ratio_med": "1.071", "ratio_min": "0.905", "ratio_max": "1.28"}
NEW = {k: NEW_COLS[c] for k, c in A.KEYS.items()}
OPEN = {"ALLOW_DB_WRITE": "1"}       # handed to main() only, with the database stubbed


def _rid(u):
    return A.RUN_PREFIX + u.lower()


def _registry(areas=AREAS, values=OLD):
    return [dict(run_id=_rid(u), utility=u, **values) for u in areas]


class FakeDB:
    """Stands in for dt.db.client: serves rows, records every statement, writes nothing."""

    def __init__(self, rows, after=None):
        self.rows, self.after = rows, after
        self.reads, self.writes = [], []

    def frame(self, sql, names, num=(), options=None, *, params=None):
        self.reads.append(bind(sql, params))  # the statement as dt.db sends it
        return pd.DataFrame(self.rows, columns=list(names), dtype=str)

    def execute(self, sql):
        self.writes.append(sql)
        if self.after is not None:
            self.rows = self.after
        return str(len(self.rows))


@pytest.fixture(autouse=True)
def _sealed(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError(f"a test tried to start a process: {a[:1]}")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)


@pytest.fixture
def h0(tmp_path):
    p = tmp_path / "monthly_blind.csv"
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["utility", "run_id", "n_stations", "n_months", *NEW_COLS])
        for u in AREAS:
            w.writerow([u, _rid(u), 100, 12, *NEW_COLS.values()])
    return p


def _run(monkeypatch, tmp_path, h0, fake, argv=(), environ=None):
    monkeypatch.setattr(A, "db", fake)
    return A.main(list(argv), environ=environ or {}, today="2026-09-11",
                  h0_file=h0, backup_dir=tmp_path / "backup")


def _backup(tmp_path):
    return tmp_path / "backup" / "registry_superseded_2026-09-11.csv"


def test_the_dry_run_is_the_default_and_writes_nothing_to_the_database(monkeypatch, tmp_path, h0):
    for argv in ([], ["--dry-run"]):
        fake = FakeDB(_registry())
        assert _run(monkeypatch, tmp_path, h0, fake, argv) == 0
        assert fake.writes == []
        assert fake.reads and all(re.match(r"\s*SELECT\b", s, re.I) for s in fake.reads)
    with open(_backup(tmp_path), encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 10 * 4 and list(rows[0]) == A.BACKUP_FIELDS
    cv = next(r for r in rows if r["run_id"] == _rid("TEPCO") and r["key"] == "monthly_blind_cv")
    assert (cv["old_value"], cv["new_value"], cv["date"], cv["decision"]) == \
        ("0.135", "0.099", "2026-09-11", "decision 0004")


@pytest.mark.parametrize("env", [{}, {"ALLOW_DB_WRITE": "0"}, {"ALLOW_DB_WRITE": "true"},
                                 {"ALLOW_DB_WRITE": ""}])
def test_apply_without_allow_db_write_refuses(monkeypatch, tmp_path, h0, env, capsys):
    fake = FakeDB(_registry())
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], env) == 2
    assert fake.reads == [] and fake.writes == []        # refused before reading anything
    assert not (tmp_path / "backup").exists()
    assert "ALLOW_DB_WRITE=1" in capsys.readouterr().err


@pytest.mark.parametrize("areas", [AREAS[:9], AREAS + ["TEPCO"], []], ids=["9", "11", "0"])
@pytest.mark.parametrize("argv, env", [([], {}), (["--apply"], OPEN)], ids=["dry-run", "apply"])
def test_a_row_count_other_than_ten_refuses(monkeypatch, tmp_path, h0, areas, argv, env, capsys):
    fake = FakeDB(_registry(areas))
    assert _run(monkeypatch, tmp_path, h0, fake, argv, env) == 2
    assert fake.writes == []
    assert not (tmp_path / "backup").exists()
    assert "expected exactly 10 published rows" in capsys.readouterr().err


def test_the_statement_recounts_inside_itself_and_sets_only_the_four_keys(monkeypatch, tmp_path, h0):
    fake = FakeDB(_registry(), after=_registry(values=NEW))
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], OPEN) == 0
    assert len(fake.writes) == 1
    sql = fake.writes[0]
    assert sql.startswith("DO $apply$") and "IF n_rows <> 10 THEN" in sql and "IF n_set <> 10 THEN" in sql
    assert re.search(r"SET metrics = r\.metrics \|\| v\.new\n", sql)
    assert "r.metrics @> v.old" in sql                    # rows still holding the backed-up values
    patches = [json.loads(m) for m in re.findall(r"'(\{[^']*\})'::jsonb", sql) if m != "{}"]
    assert len(patches) == 30 and all(set(p) == set(A.KEYS) for p in patches)
    assert _backup(tmp_path).exists()                     # the audit record precedes the write


def test_the_re_attach_predicate_also_accepts_a_metrics_cleared_to_empty(monkeypatch, tmp_path, h0):
    """IWA-125: a published re-persist backs up the stored metrics and sets the column to
    '{}' rather than 'superseded'. The re-attach predicate must widen to admit that case
    without weakening the existing '@> v.old' check for a row that still holds the values."""
    fake = FakeDB(_registry(), after=_registry(values=NEW))
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], OPEN) == 0
    sql = fake.writes[0]
    where = re.search(r"WHERE r\.run_id = v\.run_id AND .*?;\n", sql, re.S).group()
    assert "r.metrics @> v.old" in where
    assert "r.metrics = '{}'::jsonb" in where
    # the two conditions are disjuncts, never a substitute for the containment check: a
    # non-empty metrics that does not contain v.old satisfies neither and stays untouched.
    assert re.search(r"\(r\.metrics @> v\.old OR r\.metrics = '\{\}'::jsonb\)", where)


@pytest.mark.parametrize("metrics, old, expect_match", [
    ({}, {"a": 1}, True),                        # cleared by a published re-persist: re-attach
    ({"a": 1, "b": 2}, {"a": 1}, True),           # still holds the backed-up values: re-attach
    ({"c": 9}, {"a": 1}, False),                  # non-empty and missing the backed-up values: refuse
    ({"a": 2}, {"a": 1}, False),                  # non-empty and holds a different value: refuse
])
def test_the_predicate_reproduced_in_python_matches_postgres_jsonb_semantics(metrics, old, expect_match):
    """A pure-Python restatement of `r.metrics @> v.old OR r.metrics = '{}'::jsonb`, for the
    flat, scalar-valued metrics this script ever handles, so the three cases the ticket asks
    for are checked without a database: empty, a genuine superset, and neither."""
    contains = old.items() <= metrics.items()
    cleared = metrics == {}
    assert (contains or cleared) == expect_match


def test_a_run_the_h0_file_did_not_score_refuses(monkeypatch, tmp_path, h0, capsys):
    rows = _registry()
    rows[0]["run_id"] += "_v2"
    fake = FakeDB(rows)
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], OPEN) == 2
    assert fake.writes == [] and "the H0 file scored" in capsys.readouterr().err


def test_the_audit_record_is_never_overwritten_with_different_values(monkeypatch, tmp_path, h0):
    _backup(tmp_path).parent.mkdir(parents=True)
    _backup(tmp_path).write_text("something else\n", encoding="utf-8")
    fake = FakeDB(_registry())
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], OPEN) == 2
    assert fake.writes == [] and _backup(tmp_path).read_text(encoding="utf-8") == "something else\n"


def test_a_registry_that_already_holds_the_values_is_left_alone(monkeypatch, tmp_path, h0):
    fake = FakeDB(_registry(values=NEW))
    assert _run(monkeypatch, tmp_path, h0, fake, ["--apply"], OPEN) == 0
    assert fake.writes == [] and not (tmp_path / "backup").exists()
