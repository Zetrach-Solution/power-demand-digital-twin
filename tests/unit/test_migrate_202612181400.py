"""migrate_202612181400 (the estimates schema's estimation_run gains mlflow_run_id, decision 0082 point 2, #1241): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal and the preconditions before the change, keep the change to one nullable column and its comment (no
existing row rewritten), and keep the reversal the exact inverse.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.db.client import ESTIMATES_SCHEMA as S  # noqa: E402  (the estimates schema's physical name, written once)

VERSION = "202612181400"
FILE = REPO / "db" / f"migrate_{VERSION}_estimation_run_mlflow_run_id.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"  # the warehouse of record on ESI
PERSIST = REPO / "pipelines" / "persist_stage2_fy2024.py"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. A later migration's pull request
    # changes max(numbers) here to the greatest version below its own: migrate_202612181410 follows it.
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612181410)
    assert max(n for n in numbers if n < int(VERSION)) == 202612181135


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_preconditions_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("\nALTER TABLE ")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < change
    for message in (f"{S}.estimation_run does not exist", "already has mlflow_run_id"):
        assert code.index(message) < change, message


def test_it_adds_one_nullable_column_and_rewrites_no_row():
    code = _code(SQL)
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"CREATE", "DROP", "GRANT", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY"}
    assert re.findall(r"^ALTER TABLE .*;$", code, re.M) == [f"ALTER TABLE {S}.estimation_run ADD COLUMN mlflow_run_id text;"]
    assert "NOT NULL" not in _code(SQL.split("-- 3.")[0]) and "DEFAULT" not in code
    assert f"COMMENT ON COLUMN {S}.estimation_run.mlflow_run_id IS" in code


def test_the_closing_assertions_hold_the_column_and_its_emptiness():
    code = _code(SQL.split("-- 3. the assertion")[1])
    assert "data_type = 'text' AND is_nullable = 'YES'" in code
    assert "WHERE mlflow_run_id IS NOT NULL" in code


def test_the_reversal_drops_exactly_the_column():
    header = SQL[: SQL.index("-- 0. the refusal")]
    reversal = " ".join(line.removeprefix("--").strip() for line in header[header.index("-- Reversal:") :].splitlines())
    assert f"ALTER TABLE {S}.estimation_run DROP COLUMN mlflow_run_id;" in reversal
    assert re.findall(r"history row for\s*(\d+)", reversal) == [VERSION]


def test_persist_fills_the_column_with_the_run_record():
    text = PERSIST.read_text(encoding="utf-8")
    assert "mlflow_run_id" in text and "mlflow_run_id = EXCLUDED.mlflow_run_id" in text
