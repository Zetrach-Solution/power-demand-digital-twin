"""migrate_076 (the publication cadence of each table a scheduled loader writes, in metadata.table_catalog; issue #743): what needs no database.

The database side is not run here: applying the file on pgdt-db proves it. These tests keep the refusal before anything else, the lock timeout, the
absence of transaction control, a write of update_freq alone on a row that exists, and the words in the form the comment names. Which tables it
names, and that a family gets one cadence, is tests/unit/test_pgdt_loaders.py's; that the cadence reader reads every word is
tests/unit/test_cadence.py's.
"""
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_076_loader_cadence.sql"
SQL = FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_the_file_is_lf_ascii():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(76) == 1
    assert b"\r" not in FILE.read_bytes()
    assert not [c for c in SQL if ord(c) > 127]


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_lock_timeout_precedes_the_write():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("INSERT INTO metadata.table_catalog")


def test_there_is_no_transaction_control_and_nothing_is_created_dropped_or_granted():
    code = _code(SQL)
    assert not re.search(r"\b(BEGIN\s*;|COMMIT|ROLLBACK|SAVEPOINT|START\s+TRANSACTION)\b", code, re.I)
    assert not re.search(r"\b(CREATE|DROP|ALTER|GRANT|REVOKE|TRUNCATE|DELETE)\b", code)


def test_an_existing_row_keeps_everything_but_its_cadence():
    code = _code(SQL)
    assert "ON CONFLICT (schema_name, table_name) DO UPDATE SET update_freq = EXCLUDED.update_freq, updated_at = now();" in code
    assert code.count("UPDATE") == 1                                                         # the ON CONFLICT clause alone
    assert "to_regclass(format('%I.%I', w.schema_name, w.table_name)) IS NULL" in code      # no row for a table that does not exist here
    assert "RAISE EXCEPTION 'migrate_076: %.% does not carry its cadence" in code


def test_every_cadence_it_writes_is_one_of_the_words_its_comment_names():
    words = re.findall(r"\('public_data', '\w+',\s*'([^']+)',", SQL)
    assert len(words) == 15
    form = re.compile(r"daily|monthly|quarterly|yearly in (January|February|March|April|May|June|July|August|September|October|November|December)"
                      r"|irregular|once")
    assert [w for w in words if not form.fullmatch(w)] == []
    comment = SQL[SQL.index("COMMENT ON COLUMN metadata.table_catalog.update_freq") :]
    assert "daily, monthly, quarterly, yearly in <Month>, irregular, once" in comment
