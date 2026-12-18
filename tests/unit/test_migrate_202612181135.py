"""migrate_202612181135 (the catalogue row of the legacy truth series says it is deprecated and superseded, #1249): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal and the preconditions before the change, keep the change to one catalogue row (its usage untouched), and
keep the reversal the exact inverse of the note.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

VERSION = "202612181135"
FILE = REPO / "db" / f"migrate_{VERSION}_catalogue_lt_truth_ts_deprecated.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WHERE = "schema_name = 'validation' AND table_name = 'lt_truth_ts'"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. A later migration's pull request
    # changes max(numbers) here to the greatest version below its own.
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612181400)
    assert max(n for n in numbers if n != int(VERSION)) == 202612181130


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nUPDATE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in ("validation.lt_truth_ts does not exist", "has no row for validation.lt_truth_ts", "already carries the deprecation note"):
        assert code.index(message) < change, message
    assert "to_regclass" not in code                     # pgdt_migrator holds no USAGE on validation: the table is found in pg_class


def test_it_changes_one_catalogue_row_and_nothing_else():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "INSERT", "DELETE", "TRUNCATE", "COPY", "COMMENT"}
    updates = re.findall(r"UPDATE ([\w.]+)\s+SET ([^;]*?)\s+WHERE ([^;]*);", code)
    assert len(updates) == 1
    table, sets, where = updates[0]
    assert table == "metadata.table_catalog" and where == WHERE
    assert sets.startswith("description = 'Deprecated, legacy (#1249): superseded by public_data.flow_measured")
    assert sets.endswith(" Was: ' || coalesce(description, '')") and "usage" not in sets and "source" not in sets


def test_the_reversal_strips_exactly_the_note():
    note = re.search(r"SET description = '((?:[^']|'')*)' \|\|", _code(SQL)).group(1)
    assert note.count(" Was: ") == 1 and note.endswith(" Was: ")
    header = SQL[: SQL.index("-- 0. the refusal")]
    reversal = " ".join(line.removeprefix("--").strip() for line in header[header.index("-- Reversal:"):].splitlines())
    assert f"SET description = substr(description, strpos(description, ' Was: ') + 6) WHERE {WHERE};" in reversal
    assert len(" Was: ") == 6
    before = "the description migrate_028 wrote"
    assert (note + before)[(note + before).index(" Was: ") + 6 :] == before
    assert re.findall(r"history row for\s*(\d+)", reversal) == [VERSION]


def test_the_closing_assertion_holds_the_old_description_and_the_usage():
    before = _code(SQL.split("-- 2. the change")[0])
    assert "set_config('pgdt.m202612181135_description', coalesce(description, ''), true)" in before     # transaction-local, read before the change
    assert "set_config('pgdt.m202612181135_usage', coalesce(usage, ''), true)" in before
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert "substr(c.description, strpos(c.description, ' Was: ') + 6) = current_setting('pgdt.m202612181135_description')" in code
    assert "coalesce(c.usage, '') = current_setting('pgdt.m202612181135_usage')" in code
