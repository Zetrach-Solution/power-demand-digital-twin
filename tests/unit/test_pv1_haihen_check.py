"""The check mode of pv1's per-station port (IWA-119 row 7b). No database.

The check itself needs the database, so it is proved by running it. These tests pin its
wiring: HOKURIKU is left out of the row comparison and checked by its pin and its area
totals instead, the tolerance stays at 1e-12, outputs are full paths, and nothing is
written to the database."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
HAIHEN = ROOT / "dt" / "foundation" / "pv1_haihen_alloc.py"


def _txt():
    return HAIHEN.read_text(encoding="utf-8")


def test_wired_to_the_check_with_a_full_output_path():
    txt = _txt()
    assert '"--check" in sys.argv' in txt
    assert "_check.output_paths(CHECK" in txt
    assert txt.count('"pv1_haihen_capacity_fy2024.csv"') == 1
    assert 'ROOT / "artifacts" / "fit" / "out" / "pv1_haihen_capacity_fy2024.csv"' in txt
    assert "to_csv(OUT[HAIHEN]" in txt and "makedirs" not in txt


def test_hokuriku_is_frozen_by_pin_and_totals_not_compared_row_by_row():
    txt = _txt()
    assert 'FROZEN = "HOKURIKU"' in txt
    pin = re.search(r'HOKURIKU_PIN = \{\s*"rows": (\d+),\s*"sha256": "([0-9a-f]+)",?\s*\}', txt)
    assert pin and pin.group(1) == "174" and len(pin.group(2)) == 64
    # The row comparison leaves the frozen area out on both sides.
    assert 'x["utility"] != FROZEN' in txt and "utility <> %s" in txt
    # The frozen rows are checked by their pin, and the rebuilt area totals against the stored ones.
    assert "pin_problems(_frozen_rows(), HOKURIKU_PIN)" in txt
    assert "totals]" in txt and "sum({})::text" in txt
    # FROZEN is bound into the three statements that name it (#345, slice 6a), never formatted in.
    assert txt.count("[FROZEN],") == 3
    # The pin is taken in byte order of station_id, so it does not depend on the server's collation.
    assert 'ORDER BY station_id COLLATE \\"C\\"' in txt


def test_every_tolerance_is_1e_12():
    tols = re.findall(r"rel_tol=\{c: ([0-9e.-]+) for c in VALUE_COLS\}", _txt())
    assert tols == ["1e-12", "1e-12"]
    assert _txt().count("rel_tol=") == 2


def test_writes_nothing_to_the_database():
    txt = _txt()
    writes = re.findall(r"(?i)\b(INSERT\s+INTO|UPDATE\s+\w+\.\w+|DELETE\s+FROM|TRUNCATE\s+|DROP\s+TABLE|"
                        r"CREATE\s+TABLE|ALTER\s+TABLE|FROM\s+STDIN|\\copy)", txt)
    assert writes == []
    assert txt.count("_db.psql(") == 1 and "TO STDOUT" in txt
