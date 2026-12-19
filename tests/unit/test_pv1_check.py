"""pv1's check mode and the row comparison behind it (IWA-119 row 7). No database.

The check itself needs the database, so it is proved by running it. These tests pin what
can be checked without one:
- compare_rows fails an empty rebuild, duplicate keys and one-sided rows, compares exact
  columns as text, and applies a tolerance only to the columns given one;
- pv1_national is wired to the check, compares both tables, writes nothing to the
  database, and names each output by its full path."""
import ast
import pathlib
import re
import sys

from dt.training import regen_check as rc

ROOT = pathlib.Path(__file__).resolve().parents[2]
PV1 = ROOT / "dt" / "foundation" / "pv1_national.py"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from srcnorm import norm  # noqa: E402


def _row(u, ym, k, rmse):
    return {"utility": u, "ym": ym, "k": k, "rmse": rmse}


def test_equal_rows_pass_in_any_order():
    a = [_row("TEPCO", "2024-04", "0.852", "10.5"), _row("CHUBU", "2024-04", "0.86", "9.1")]
    assert rc.compare_rows("t", a, list(reversed(a)), keys=("utility", "ym"), exact=("k", "rmse")) == []


def test_an_empty_rebuild_fails():
    stored = [_row("TEPCO", "2024-04", "0.852", "10.5")]
    assert rc.compare_rows("t", [], stored, keys=("utility", "ym"), exact=("k",)) == [("t", "nothing rebuilt")]


def test_exact_columns_are_compared_as_text():
    """0.85 and 0.850 are the same number but not the same stored text; the check is on
    the text, so a change of rounding is caught."""
    a = [_row("TEPCO", "2024-04", "0.850", "10.5")]
    b = [_row("TEPCO", "2024-04", "0.85", "10.5")]
    problems = rc.compare_rows("t", a, b, keys=("utility", "ym"), exact=("k",))
    assert [w for w, _ in problems] == ["t.k"] and "1 of 1 rows differ as text" in problems[0][1]


def test_one_sided_and_duplicate_keys_are_reported():
    a = [_row("TEPCO", "2024-04", "0.85", "1"), _row("TEPCO", "2024-04", "0.85", "1"),
         _row("TEPCO", "2024-05", "0.85", "1")]
    b = [_row("TEPCO", "2024-04", "0.85", "1"), _row("CHUBU", "2024-04", "0.85", "1")]
    messages = [m for _, m in rc.compare_rows("t", a, b, keys=("utility", "ym"), exact=("k",))]
    assert any("duplicate key(s) in the rebuilt rows" in m for m in messages)
    assert any("1 row(s) rebuilt but not stored, first ('TEPCO', '2024-05')" in m for m in messages)
    assert any("1 row(s) stored but not rebuilt, first ('CHUBU', '2024-04')" in m for m in messages)


def test_a_tolerance_applies_only_to_its_column():
    """The two rmse values below differ in the last digit, as the rebuilt and stored
    values of 15 of pv1's 120 rows do. Within 1e-12 they pass; a real change does not."""
    a = [_row("TEPCO", "2024-04", "0.852", "192.06092281046517")]
    b = [_row("TEPCO", "2024-04", "0.852", "192.0609228104652")]
    assert rc.compare_rows("t", a, b, keys=("utility", "ym"), exact=("k",), rel_tol={"rmse": 1e-12}) == []
    assert [w for w, _ in rc.compare_rows("t", a, b, keys=("utility", "ym"), exact=("k", "rmse"))] == ["t.rmse"]
    moved = [_row("TEPCO", "2024-04", "0.852", "192.07")]
    assert [w for w, _ in rc.compare_rows("t", moved, b, keys=("utility", "ym"), rel_tol={"rmse": 1e-12})] == ["t.rmse"]


def test_report_names_its_baseline(capsys):
    assert rc.report([], "pv1", against="the two tables") == 0
    assert "identical to the two tables; nothing written" in capsys.readouterr().out
    assert rc.report([], "p0") == 0
    assert "identical to the files committed at HEAD" in capsys.readouterr().out


def test_pv1_is_wired_to_the_check():
    txt = PV1.read_text(encoding="utf-8")
    assert '"--check" in sys.argv' in txt
    assert "_check.output_paths(CHECK" in txt
    # Both tables of record are compared; only rmse carries a tolerance.
    assert txt.count("_check.compare_rows(") == 2
    assert '"lab_data.pv1_k_monthly"' in txt and '"lab_data.pv1_totalgen_regional"' in txt
    assert norm('exact=("k",), rel_tol={"rmse": 1e-12}') in norm(txt)
    assert norm('exact=("totalgen_lowhi_mw", "gen_tokko_mw", "jika_mw"))') in norm(txt)
    assert txt.count("rel_tol=") == 1        # the hourly columns are compared exactly
    # Review of Zetrach-Solution/power-grid-dt-history#71: the stored rows are read in a stated order, never the plan's (read from the parsed string literals, whatever their quotes).
    literals = [n.value for n in ast.walk(ast.parse(txt)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert any('ORDER BY utility COLLATE "C", ym' in s for s in literals)
    assert any('ORDER BY utility COLLATE "C", ts' in s for s in literals)
    # Each output is a full path, written through OUT, never to a bare directory.
    for name in ("pv1_k_monthly_fy2024.csv", "pv1_totalgen_regional_fy2024.csv", "pv1_accuracy_fy2024.csv"):
        assert txt.count(f'"{name}"') == 1, name
        assert f'ROOT / "artifacts" / "fit" / "out" / "{name}"' in txt, name
    assert "makedirs" not in txt


def test_pv1_writes_nothing_to_the_database():
    """No statement that writes: a writing verb followed by its SQL object, or a COPY
    from standard input. Every query goes through q(), which reads with COPY ... TO STDOUT."""
    txt = PV1.read_text(encoding="utf-8")
    writes = re.findall(r"(?i)\b(INSERT\s+INTO|UPDATE\s+\w+\.\w+|DELETE\s+FROM|TRUNCATE\s+|DROP\s+TABLE|"
                        r"CREATE\s+TABLE|ALTER\s+TABLE|FROM\s+STDIN|\\copy)", txt)
    assert writes == []
    assert txt.count("_db.psql(") == 1 and "TO STDOUT" in txt
