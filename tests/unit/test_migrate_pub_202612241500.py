"""db/pub/migrate_pub_202612241500_series_fiscal_year_length.sql: the hourly series' length follows the calendar, not FY2024 (#1914). Read as text;
nothing runs against a database.

What is held here: the version is the newest of both databases and Flyway takes it; the file refuses any database but pgdt_pub and one without the series
tables, with no transaction control; it drops exactly the six fixed-length checks migrate_pub_002 created and adds one check per column in their place,
as the owner and nothing else; each new check, evaluated as written, admits an FY2024 series (8,760 hours) and an FY2027 one (8,784 hours) and refuses
an 8,700-hour one; the closing assertions read the six back; the reversal is written; the old file is unedited.
"""

import math
import pathlib
import re
import sys

from dt.core.fiscal_calendar import fiscal_year_hours

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402

FILE = PUB / "migrate_pub_202612241500_series_fiscal_year_length.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
COLUMNS = {   # table: the columns migrate_pub_002 held to 8,760 hours
    "pub.station_series": ("net", "gross", "pv"),
    "pub.area_series": ("net_mw",),
    "pub.station_rank": ("rank",),
    "pub_internal.station_rank_strict": ("rank",),
}


def _checks() -> dict[tuple[str, str], tuple[str, str]]:
    """(table, column) -> (constraint name, the IN list as written), from the file's ALTER TABLE statements."""
    found = {}
    for table, body in re.findall(r"ALTER TABLE ([a-z_]+\.[a-z_]+) (.*?);", FLAT):
        for name, column, values in re.findall(r"ADD CONSTRAINT (\w+) CHECK \(length\((\w+)\) IN \(([^()]*)\)\)", body):
            found[(table, column)] = (name, values)
    return found


def _admits(values: str, n_bytes: int) -> bool:
    """The check, evaluated as written: the length is one of the listed products of integers."""
    assert re.fullmatch(r"\d+(?: \* \d+)*(?:, \d+(?: \* \d+)*)*", values), values
    return n_bytes in {math.prod(int(f) for f in term.split("*")) for term in values.split(",")}


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612241700 (#1924) came after it
    assert apply_pub.version_of(FILE) == "pub_202612241500" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612241700"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612241500) == 1 and max(v for v in versions if v < 202612241500) == 202612241200   # migrate_202612241200, the newest on main when written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612241700_build_info_fiscal_year.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_with_the_series_tables_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert all(f"to_regclass('{t}') IS NULL" in FLAT for t in COLUMNS)
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)


def test_it_drops_the_six_fixed_length_checks_of_migrate_pub_002_and_adds_one_per_column_as_the_owner():
    old = (PUB / "migrate_pub_002_read_models.sql").read_text(encoding="utf-8")
    fixed = re.findall(r"CREATE TABLE ([a-z_]+\.[a-z_]+) \((.*?)\n\);", old, re.S)
    held = {(t, c) for t, body in fixed for c in re.findall(r"CHECK \(length\((\w+)\)\s+= 8760 \* 2\)", body)}
    assert held == {(t, c) for t, cs in COLUMNS.items() for c in cs}             # the six, and the old file still holds them as written
    dropped = {(t, n) for t, body in re.findall(r"ALTER TABLE ([a-z_]+\.[a-z_]+) (.*?);", FLAT) for n in re.findall(r"DROP CONSTRAINT (\w+)", body)}
    assert dropped == {(t, f"{t.split('.')[1]}_{c}_check") for t, c in held}    # PostgreSQL's name for an inline column check
    checks = _checks()
    assert set(checks) == held and {n for n, _ in checks.values()} == {f"{t.split('.')[1]}_{c}_hours" for t, c in held}
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR", "DECLARE", "SELECT", "WHERE", "AND", "FROM")] == [
        "DO", "SET ROLE", "ALTER TABLE", "ALTER TABLE", "ALTER TABLE", "ALTER TABLE", "RESET ROLE", "DO"]
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("RESET ROLE;")
    head = CODE[CODE.index("SET ROLE pub_owner;"):CODE.index("RESET ROLE;")]
    assert "NOT VALID" not in head and "8760" not in head and "8784" not in head      # the lengths are the calendar's days, not a typed hour count


def test_each_check_admits_a_fiscal_year_of_365_or_366_days_and_refuses_any_other_length():
    assert (fiscal_year_hours(2024), fiscal_year_hours(2027)) == (8760, 8784)   # FY2027 holds 29 February 2028
    for (table, column), (_, values) in _checks().items():
        assert _admits(values, 2 * fiscal_year_hours(2024)), (table, column)
        assert _admits(values, 2 * fiscal_year_hours(2027)), (table, column)
        assert not _admits(values, 2 * 8700), (table, column)
        assert all(_admits(values, 2 * fiscal_year_hours(fy)) for fy in range(2000, 2101)), (table, column)
        assert not any(_admits(values, n) for n in (0, 2 * 8760 - 1, 2 * 8760 + 1, 8760, 8784, 2 * 8784 + 2)), (table, column)


def test_the_closing_assertions_read_the_six_back_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    named = set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '(\w+)'\)", tail))
    assert named == {(t, n) for (t, _), (n, _) in _checks().items()}
    assert "k.convalidated" in tail and "pg_get_constraintdef(k.oid) ~ '8760'" in tail
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    assert "DROP CONSTRAINT <table>_<column>_hours" in reversal and "ADD CONSTRAINT <table>_<column>_check CHECK (length(<column>) = 8760 * 2);" in reversal


def test_the_committed_file_is_lf_and_ascii():
    assert b"\r" not in FILE.read_bytes() and SQL.isascii()
