"""migrate_059 (canonical.substation_mesh gains the 25 TEPCO register stations it lacks, from the dbt model) and its rollback file: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the first write, keep the write to an INSERT of the
pinned rows from the model (no DROP, no DELETE, no UPDATE, so the table, its comment and migrate_049's grant stay), keep the closing assertions,
and keep the rollback file deleting exactly the rows the migration adds.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_059_substation_mesh_from_dbt.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = (REPO / "db" / "rollback" / "059_substation_mesh_before.sql").read_text(encoding="utf-8")
MODEL = (REPO / "dbt" / "models" / "substation_mesh.sql").read_text(encoding="utf-8")


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def _arrays(text):
    """Every ARRAY[...] of quoted keys in the code, as lists."""
    return [re.findall(r"'([^']+)'", a) for a in re.findall(r"ARRAY\[([^\]]*)\]", _code(text)) if "'" in a]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    # the ledger (metadata.schema_migrations, up to Flyway's baseline) recorded the file's hash with CRLF read as LF, and .gitattributes keeps *.sql as text, so the committed blob is LF: the hash a GO names
    # (sha256 of the blob) is the ledger's on any checkout. The Windows runner checks *.sql out with CRLF, so the working file is normalised first, as the ledger does.
    for path in (FILE, REPO / "db" / "rollback" / "059_substation_mesh_before.sql"):
        assert b"\r" not in path.read_bytes().replace(b"\r\n", b"\n"), path.name                # a lone CR would survive the ledger's normalisation
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_write():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    write = code.index("INSERT INTO canonical.substation_mesh")
    assert code.index("SET LOCAL lock_timeout = '10s'") < write
    for precondition in ("dbt_dev.substation_mesh does not exist", "is not a table (relkind", "'utility,station_id,mesh_1km,mesh_500m'",
                         "LOCK TABLE canonical.substation_mesh IN SHARE ROW EXCLUSIVE MODE", "PERFORM 1 FROM dbt_dev.substation_mesh",
                         "expected one row per key", "the dbt build is older than the register", "not the diagnosed difference",
                         "not the 25 pinned TEPCO stations"):
        assert code.index(precondition) < write, precondition
    assert code.index("already equals dbt_dev.substation_mesh") < write and "RETURN;" in code[:write]   # a second run skips the write
    assert code.index("IF n <> 25") > write and code.index("INSERT INTO canonical.correction_log") > write


def test_the_register_check_uses_the_model_s_own_filter_both_ways():
    assert "where node_type = 'haihen' and lon is not null" in MODEL
    code = _code(SQL)
    check = code[code.index("SELECT count(*) INTO stale"):code.index("IF stale <> 0")]
    assert check.count("EXCEPT") == 2 and check.count("FROM lab_data.substation_master WHERE node_type = 'haihen' AND lon IS NOT NULL") == 2


def test_the_only_write_is_an_insert_of_the_pinned_rows_from_the_model_and_a_log_line():
    code = _norm(SQL)
    for verb in ("drop ", "delete from", "update canonical", "truncate", "alter table", "create table", "grant ", "revoke ", "comment on", "cascade"):
        assert verb not in code, verb                                                               # the table, its comment and 049's grant stay as they are
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.substation_mesh", "canonical.correction_log"]
    insert = code[code.index("insert into canonical.substation_mesh"):code.index("get diagnostics")]
    assert "from dbt_dev.substation_mesh d" in insert and "d.station_id = any (pinned)" in insert and "d.utility = 'tepco'" in insert
    assert "not exists" in insert                                                                   # never a second row for a key


def test_the_pinned_keys_are_25_distinct_tepco_stations_the_same_in_the_migration_its_assertion_and_the_rollback():
    pinned = _arrays(SQL)
    assert len(pinned) == 2 and pinned[0] == pinned[1]
    keys = pinned[0]
    assert len(keys) == 25 and len(set(keys)) == 25 and all(re.fullmatch(r"HL_\d+", k) for k in keys)
    assert keys == sorted(keys)                                                                     # code-point order, as the comment says
    assert _arrays(ROLLBACK) == [keys]


def test_the_closing_assertions_check_the_identity_the_register_the_grant_and_the_log():
    code = _code(SQL)
    tail = code[code.rindex("DO $$"):]                                                            # the last block: it runs on every apply
    for asserted in ("still differ in", "not a register station with coordinates", "the 25 pinned TEPCO stations are not all in",
                     "dbt_runner cannot read canonical.substation_mesh", "SET LOCAL ROLE dbt_runner", "reads no row of it", "has no line for migrate_059"):
        assert asserted in tail, asserted
    assert tail.count("EXCEPT SELECT utility, station_id, mesh_1km, mesh_500m FROM") == 2
    assert "RESET ROLE" in tail and tail.index("SET LOCAL ROLE") < tail.index("RESET ROLE")


def test_no_nda_data_is_named():
    for text in (_code(SQL), _code(ROLLBACK)):
        assert "proprietary" not in text


def test_the_rollback_deletes_exactly_the_pinned_rows_once_and_names_its_ledger_row():
    code = _code(ROLLBACK)
    assert "pg_control_system()" in code and code.index("pg_control_system()") < code.index("DELETE FROM canonical.substation_mesh")
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "SET LOCAL lock_timeout = '10s'" in code
    assert code.index("has no line for migrate_059: nothing to roll back") < code.index("DELETE FROM canonical.substation_mesh")
    assert "DELETE FROM canonical.substation_mesh WHERE utility = 'TEPCO' AND station_id = ANY (pinned);" in code
    assert "IF n <> 25" in code and "DELETE FROM metadata.schema_migrations WHERE version = '059'" in code
    assert "INSERT INTO canonical.correction_log" in code                                       # the log is append-only: the reversal is a new line
    assert not (REPO / "db" / "rollback" / "059_substation_mesh_before.sql").name.startswith("migrate_")   # Flyway reads db/migrate_*.sql only (db/flyway/migrate.py)
    assert "db/rollback/059_substation_mesh_before.sql" in SQL                                  # the migration names its reversal
