"""The estimation-input digest, scoped to the run's fiscal year (dt/registry/runs.py collect_inputs, register).

Without a year the digest is the whole view's, as before. With one, only that year's rows count, the digest names the year, and
nothing else about the other tables changes. No database: a recording stand-in answers the few questions collect_inputs asks."""
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.db import bind  # noqa: E402
from dt.registry import fingerprint, runs  # noqa: E402

VIEW = "public_data.flow_estimation_input"


class FakeDB:
    """Answers collect_inputs from a table of per-year facts; keeps every statement it was given."""

    def __init__(self, by_year, whole_extra=0):
        self.by_year = by_year            # {year: (rows, latest ts, latest ingested_at)}
        self.whole_extra = whole_extra    # rows of other tables, to keep them out of the picture
        self.sql = []

    def text(self, sql, params=None):
        sql = sql if params is None else bind(sql, params)     # as dt.db binds: the statement the server receives
        self.sql.append(sql)
        if "to_regclass" in sql:
            return "t"
        if "information_schema.columns" in sql:
            return "1" if "'ts'" in sql else "0"
        if sql.startswith("SELECT count(*) FROM"):
            return str(sum(v[0] for v in self.by_year.values()) + self.whole_extra)
        if sql.startswith("SELECT max(ts)::text FROM"):
            return max(v[1] for v in self.by_year.values())
        return ""

    def rows(self, sql, params=None):
        sql = sql if params is None else bind(sql, params)
        self.sql.append(sql)
        if "WHERE fiscal_year =" in sql:
            y = int(sql.rsplit("=", 1)[1])
            v = self.by_year.get(y)
            return [[str(v[0]), v[1], v[2]]] if v else [["0", None, None]]
        if "lab_data.latest_ingestion" in sql:
            return [["src", "2026-10-01 00:00:00"]]
        if "pg_rewrite" in sql:
            return [["public_data.flow_measured"]]
        return []


def _row(inputs, name=VIEW):
    return next(i for i in inputs if i["kind"] == "table" and i["name"] == name)


def _inputs(db, year):
    return runs.collect_inputs("v6_5", db, year)


Y24 = (89_200_838, "2025-03-31 23:00:00+09", "2026-09-01 00:00:00+00")


def test_the_scope_names_the_view_and_nothing_else():
    assert runs.FISCAL_YEAR_SCOPED == (VIEW,)
    assert VIEW in fingerprint.ENGINE_TABLES


def test_scoped_digest_counts_only_that_year_and_names_it():
    db = FakeDB({2024: Y24, 2025: (1897, "2026-03-31 23:00:00+09", "2026-10-20 00:00:00+00")})
    r = _row(_inputs(db, 2024))
    assert r["rows"] == 89_200_838
    assert r["digest"] == "coarse-fy:fy=2024,rows=89200838,latest=2025-03-31 23:00:00+09,ingested=2026-09-01 00:00:00+00"
    assert r["latest"] == "2025-03-31 23:00:00+09" and r["loaded_at"] == "2026-09-01 00:00:00+00"


def test_loading_or_holding_another_year_does_not_move_the_digest():
    before = _row(_inputs(FakeDB({2024: Y24, 2025: (1897, "2026-03-31 23:00:00+09", "2026-10-20 00:00:00+00")}), 2024))
    after = _row(_inputs(FakeDB({2024: Y24}), 2024))                                      # 2025 left the view (held)
    more = _row(_inputs(FakeDB({2024: Y24, 2025: (5, "2026-04-01 00:00:00+09", "2026-10-27 00:00:00+00"), 2026: (9, "2027-01-01", "2026-10-28")}), 2024))
    assert before["digest"] == after["digest"] == more["digest"]
    assert runs.diff_inputs([before], [after]) == [] and runs.diff_inputs([before], [more]) == []


def test_a_change_in_that_year_does_move_it():
    a = _row(_inputs(FakeDB({2024: Y24}), 2024))
    rows = _row(_inputs(FakeDB({2024: (Y24[0] + 1, Y24[1], Y24[2])}), 2024))
    late = _row(_inputs(FakeDB({2024: (Y24[0], "2025-04-01 00:00:00+09", Y24[2])}), 2024))
    reload_ = _row(_inputs(FakeDB({2024: (Y24[0], Y24[1], "2026-10-27 00:00:00+00")}), 2024))
    for changed in (rows, late, reload_):
        assert runs.diff_inputs([a], [changed])


def test_without_a_year_the_digest_is_the_whole_views_as_before():
    db = FakeDB({2024: Y24, 2025: (1897, "2026-03-31 23:00:00+09", "2026-10-20 00:00:00+00")})
    r = _row(_inputs(db, None))
    assert r["digest"].startswith("coarse:rows=") and r["rows"] == 89_200_838 + 1897
    assert not any("WHERE fiscal_year =" in s for s in db.sql)


def test_a_scoped_digest_never_equals_a_whole_view_one():
    db = FakeDB({2024: Y24})
    assert _row(_inputs(db, 2024))["digest"] != _row(_inputs(db, None))["digest"]
    assert runs.diff_inputs([_row(_inputs(db, None))], [_row(_inputs(db, 2024))])       # the first scoped registration is one visible change


def test_other_tables_are_digested_the_same_with_or_without_a_year():
    a, b = _inputs(FakeDB({2024: Y24}), 2024), _inputs(FakeDB({2024: Y24}), None)
    for t in fingerprint.ENGINE_TABLES:
        if t != VIEW:
            assert _row(a, t) == _row(b, t)


def test_the_year_is_an_integer_in_the_statement():
    db = FakeDB({2024: Y24})
    runs.collect_inputs("v6_5", db, "2024")
    scoped = [s for s in db.sql if "WHERE fiscal_year =" in s]
    assert len(scoped) == 1 and scoped[0].endswith("fiscal_year = 2024")


def test_a_run_is_scoped_to_the_year_in_its_own_parameters_unless_one_is_named():
    assert runs.run_fiscal_year({"fiscal_year": 2024}) == 2024 and runs.run_fiscal_year({"fiscal_year": "2024"}) == 2024
    assert runs.run_fiscal_year({"fiscal_year": 2024}, 2025) == 2025              # a named year wins
    assert runs.run_fiscal_year({}) is None and runs.run_fiscal_year(None) is None   # no year anywhere: the whole view, as before


def test_register_scopes_by_the_runs_year_and_the_fy2024_persist_is_not_touched():
    src = (REPO / "dt" / "registry" / "runs.py").read_text(encoding="utf-8")
    assert "inputs = collect_inputs(model_version, db, run_fiscal_year(params, fiscal_year))" in src
    persist = (REPO / "pipelines" / "persist_stage2_fy2024.py").read_text(encoding="utf-8")
    assert '"fiscal_year": FY' in persist and "fiscal_year=FY" not in persist       # the year comes from the parameters it already records


def test_a_year_that_is_not_a_number_is_refused_before_any_statement_names_it():
    import pytest
    db = FakeDB({2024: Y24})
    with pytest.raises(ValueError):
        runs.collect_inputs("v6_5", db, "2024; DROP TABLE x")
    assert not any("DROP" in s for s in db.sql)
