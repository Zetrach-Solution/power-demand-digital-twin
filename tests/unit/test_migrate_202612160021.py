"""migrate_202612160021 (grid.mesh_code_sql takes the lattice rule of dt/grid/jis_mesh.py, #1213): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction, Flyway's apply on the warehouse of record and
tests/unit/test_grid_mesh_sql.py (the SQL against the Python module, with a database) prove it. These tests keep the file in the form
both run, keep the refusal and the precondition before the change, keep the change to the one function, and keep its closing assertions
in step with the Python module.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

from dt.grid.jis_mesh import mesh_code  # noqa: E402

VERSION = "202612160021"
FILE = REPO / "db" / f"migrate_{VERSION}_grid_mesh_code_edges.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) > max(n for n in numbers if n < int(VERSION))


def test_the_committed_file_is_lf():
    assert b"\r" not in FILE.read_bytes()


def test_the_refusal_and_the_precondition_come_before_the_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    change = code.index("CREATE OR REPLACE FUNCTION")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("migrate_026 has not been applied") < change


def test_it_redefines_grid_mesh_code_sql_and_nothing_else():
    code = _code(SQL)
    assert re.findall(r"CREATE OR REPLACE FUNCTION ([\w.]+)\(", code) == ["grid.mesh_code_sql"]
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"ALTER", "DROP", "GRANT", "REVOKE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY"}
    assert "grid.mesh_code_from_index(floor(lat * 240 + 1e-9::float8)::int, floor(lon * 160 + 1e-9::float8)::int)" in code


def test_the_closing_assertions_agree_with_the_python_module():
    code = _code(SQL.split("-- 3. the assertions")[1])
    assert f"grid.mesh_code_sql(36.0, 139.0) IS DISTINCT FROM '{mesh_code(36.0, 139.0)}'" in code
    edge = mesh_code(36.0, 139 + 3 * 0.0125)
    assert f"grid.mesh_code_sql(36.0, 139::float8 + 3 * 0.0125::float8) IS DISTINCT FROM '{edge}'" in code


def test_the_header_names_its_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: rerun migrate_026's CREATE OR REPLACE FUNCTION grid.mesh_code_sql" in header
    assert re.findall(r"history row for\s*(?:--\s*)?(\d+)", header) == [VERSION]
