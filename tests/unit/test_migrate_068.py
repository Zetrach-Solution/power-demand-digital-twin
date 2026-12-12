"""migrate_068 (ten Chubu 275 kV backbone lines held out of the estimation input, migrate_029's default) and its rollback file: what needs no database.

The database side is not run here: the pull request carries the read-only pre-check of the ids, and governance/migration_engine_reads.py rehearses the file.
These tests keep the refusal and the preconditions first, the identity check of every id before anything is written, exactly the ten columns with their
pins and migrate_029's decider, a reason on every row, no change to the view or the membership, the closing assertions and the correction_log line, the
rollback limited to the rows this file wrote; and they hold what the file says of its readers: both residuals read the line flows through the view that
applies the hold, and each held line has an end that both key functions turn into one of the six distribution keys.
No CJK character is written here (the language rule): names are given as escapes.
"""

import hashlib
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db"))
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
import migration_txn  # noqa: E402

from dt.core.naming import norm2, norm2_blend  # noqa: E402

FILE = REPO / "db" / "migrate_068_hold_chubu_backbone_lines.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "068_hold_chubu_backbone_lines_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
M029 = (REPO / "db" / "migrate_029_flow_input_hold.sql").read_text(encoding="utf-8")
DEFAULT = "default: fail closed, pending the project lead"
PIN = "7652183840304943142"              # the Windows warehouse the migration ran on; an applied migration is not edited
RECORD = "7715257019992313899"           # the warehouse of record, where the rollback now runs
SHEET = "275kV" + "".join(chr(c) for c in (0x4EE5, 0x4E0A, 0x9001, 0x96FB, 0x7DDA, 0x516C, 0x8868, 0x7528))   # the rule_79.xlsm sheet of the lines
ESCAPED = "'chubu_kikan_line#275kV' || U&'\\4EE5\\4E0A\\9001\\96FB\\7DDA\\516C\\8868\\7528' || '#'"
# column, equipment_name, flow_positive_dir, the distribution key of an end, md5(name || '|' || direction) as the file pins it
LINES = [
    (36, "\u6d77\u90e8\u725b\u5cf6\u753a\u7dda", "\u725b\u5cf6\u753a\u5909\u96fb\u6240\u2192\u6d77\u90e8\u958b\u9589\u6240", "\u725b\u5cf6\u753a",
     "5d5c2800af1d99921de9d641ec2cf18d"),
    (64, "\u6885\u68ee\u91d1\u5c71\u7dda", "\u91d1\u5c71\u5909\u96fb\u6240\u2192\u6885\u68ee\u958b\u9589\u6240", "\u91d1\u5c71",
     "3d09774ac5dee6c5cecb5f207f7ab503"),
    (65, "\u91d1\u5c71\u677e\u30b1\u679d\u7dda", "\u677e\u30b1\u679d\u5909\u96fb\u6240\u2192\u91d1\u5c71\u5909\u96fb\u6240", "\u91d1\u5c71",
     "6aa41ad32596f7bd6e3685648be94453"),
    (66, "\u5357\u6b66\u5e73\u753a\u677e\u30b1\u679d\u7dda", "\u5357\u6b66\u5e73\u753a\u5909\u96fb\u6240\u2192\u677e\u30b1\u679d\u5909\u96fb\u6240",
     "\u5357\u6b66\u5e73\u753a", "db0a38f41bb5cc2aeaf85e7c5f9e764d"),
    (67, "\u4e0b\u5e83\u4e95\u5357\u6b66\u5e73\u753a\u7dda", "\u4e0b\u5e83\u4e95\u5909\u96fb\u6240\u2192\u5357\u6b66\u5e73\u753a\u5909\u96fb\u6240",
     "\u5357\u6b66\u5e73\u753a", "e3e237fc42c98c487ba564005db0a327"),
    (74, "\u4e09\u597d\u5206\u5c90\u7dda", "25T\uff08\u6771\u540d\u53e4\u5c4b\u6771\u90e8\u7dda\uff09\u2192\u4e09\u597d\u5909\u96fb\u6240", "\u4e09\u597d",
     "b8c348ec9561d1a5588bdfb151aa9b03"),
    (92, "\u5b89\u500d\u5206\u5c90\u7dda", "76T\uff08\u99ff\u9060\u99ff\u6cb3\u7dda\uff09\u2192\u5b89\u500d\u5909\u96fb\u6240", "\u5b89\u500d",
     "e0b3ffd81d9fc8e18965b55e242f6ac4"),
    (95, "\u725b\u5cf6\u753a\u540d\u57ce\u7dda", "\u540d\u57ce\u5909\u96fb\u6240\u2192\u725b\u5cf6\u753a\u5909\u96fb\u6240", "\u725b\u5cf6\u753a",
     "6d0d3b1ed28721e9a354018e99e70ad1"),
    (106, "\u95a2\u5206\u5c90\u7dda", "22T\u306e2\uff08\u4e2d\u6fc3\u72ac\u5c71\u7dda\uff09\u2192\u95a2\u958b\u9589\u6240", "\u95a2",
     "35ecc00a8daa845e23dcd86e909f5a5b"),
    (109, "\u9001\u96fb\u7dda", "\u767a\u96fb\u6240\u2192\u95a2\u958b\u9589\u6240", "\u95a2", "756e3440c5663e8edc570470ba518ba1"),
]
COLUMNS = [n for n, *_ in LINES]


def _code(sql):
    """The statements without comments; string literals and DO bodies kept (mer.code_only blanks them, which would hide a DO block's writes)."""
    return migration_txn.code_only(sql)


def _rows(sql):
    """(column, pin, station) of the VALUES list of step 2."""
    return [(int(n), pin, st) for n, pin, st in re.findall(r"\(\s*(\d+), '([0-9a-f]{32})', '([^']+)'\)", sql)]


def test_it_can_be_rehearsed_and_runs_in_one_transaction_with_its_ledger_row():
    assert mer.refusals(SQL) == []
    assert migration_txn.plan(SQL) == "single"


def test_the_refusal_comes_first_and_pins_the_warehouse():
    first = SQL.index("DO $$")
    assert SQL[first:SQL.index("END $$;", first)].count(PIN) == 2
    assert first < SQL.index("public_data.flow_input_hold (utility")
    assert "pg_control_system()" in SQL[first:SQL.index("END $$;", first)]


def test_the_preconditions_need_the_table_and_a_view_that_applies_it():
    pre = SQL[SQL.index("-- 1. the preconditions"):SQL.index("-- 2. the ten lines")]
    assert "to_regclass('public_data.flow_input_hold') IS NULL" in pre
    assert "d.refobjid = to_regclass('public_data.flow_input_hold')" in pre        # the input view depends on the hold table
    assert "version = '041'" in pre


def test_exactly_the_ten_columns_with_their_pins_and_one_station_each():
    rows = _rows(SQL)
    assert [n for n, _, _ in rows] == COLUMNS
    assert {n: pin for n, pin, _ in rows} == {n: pin for n, _, _, _, pin in LINES}
    assert all(re.fullmatch(r"(register CB_[A-Z]{2}-\d{4} \(roster national_id \d{5}\)|roster national_id \d{5})", st) for _, _, st in rows)
    assert "<> 10 THEN" in SQL
    assert "columns 36, 64, 65, 66, 67, 74, 92, 95, 106 and 109 of rule_79.xlsm" in SQL      # the correction_log line names the same ten


def test_the_ids_are_built_from_the_sheet_name_by_escape_and_the_file_has_no_cjk():
    assert SQL.count(ESCAPED) == 1 and ROLLBACK.count(ESCAPED) == 1
    escaped = re.search(r"U&'((?:\\[0-9A-F]{4})+)'", SQL).group(1)
    assert "275kV" + "".join(chr(int(h, 16)) for h in escaped.split("\\")[1:]) == SHEET
    cjk = re.compile("[" + chr(0x3040) + "-" + chr(0x30FF) + chr(0x3400) + "-" + chr(0x9FFF) + chr(0xFF66) + "-" + chr(0xFF9F) + "]")
    assert not cjk.search(SQL) and not cjk.search(ROLLBACK)


def test_the_pins_are_the_lines_each_end_names_a_distribution_key():
    for n, name, direction, key, pin in LINES:
        assert hashlib.md5((name + "|" + direction).encode("utf-8")).hexdigest() == pin, n
        a, b = direction.split("\u2192")[0], direction.split("\u2192")[-1]
        for f in (norm2, norm2_blend):                           # the engine's key function and the blend's
            assert key in {f(a), f(b)}, (n, f.__name__)
    assert len({key for *_, key, _ in LINES}) == 6


def test_every_id_is_checked_before_anything_is_written():
    check = SQL.index("-- 3. the identity check")
    write = SQL.index("INSERT INTO public_data.flow_input_hold")
    assert check < write and SQL.index("INSERT INTO canonical.correction_log") > write
    block = SQL[check:write]
    for why in ("matches no measured row", "more than one name or direction", "another line", "not a 275 kV line from rule_79.xlsm"):
        assert why in block
    assert "md5(m.equipment_name || '|' || m.flow_positive_dir)" in block
    assert "FROM public_data.flow_measured m" in block and "RAISE EXCEPTION" in block


def test_the_holds_carry_migrate_029s_decider_and_a_reason_and_are_idempotent():
    assert f"'{DEFAULT}'" in M029 and _code(SQL).count(f"'{DEFAULT}'") == 2       # the insert and the closing check
    ins = SQL[SQL.index("INSERT INTO public_data.flow_input_hold"):SQL.index("ON CONFLICT DO NOTHING;") + len("ON CONFLICT DO NOTHING;")]
    assert "'CHUBU', 2024" in ins and "undecided" in ins and "bare name" in ins
    assert "WHERE NOT EXISTS (SELECT 1 FROM canonical.correction_log WHERE actor = 'migrate_068'" in SQL


def test_it_writes_only_the_holds_and_one_log_line_and_redefines_nothing():
    code = _code(SQL)
    assert re.findall(r"\bINSERT INTO\s+([\w.]+)", code) == ["public_data.flow_input_hold", "canonical.correction_log"]
    assert not re.search(r"\b(UPDATE|DELETE|ALTER|GRANT|REVOKE|TRUNCATE)\b", code)
    assert re.findall(r"\bCREATE\s+(?:TEMP\s+)?(\w+)\s+([\w.]+)", code) == [("TABLE", "migrate_068_ids")]
    assert re.findall(r"\bDROP\s+\w+\s+([\w.]+)", code) == ["pg_temp.migrate_068_ids"]         # its own list, and only at the end
    assert code.rstrip().endswith("DROP TABLE pg_temp.migrate_068_ids;")
    assert "ON COMMIT" not in code                                       # a rehearsal reads COMMIT as transaction control
    assert "CREATE OR REPLACE VIEW" not in code                          # migrate_041's view already removes every hold


def test_the_closing_assertions():
    close = SQL[SQL.index("-- 5. the closing assertions"):]
    assert "IF n <> 10 THEN" in close and "decided_by = 'default: fail closed, pending the project lead'" in close
    assert "validation.flow_truth_membership" in close and "a hold is not an answer key" in close
    assert "FROM public_data.flow_estimation_input e" in close and "reach the estimation input" in close
    assert "holds match no measured row" in close                     # C34's dangling test, over every hold
    assert "has no line for migrate_068" in close


def test_the_file_reads_nothing_of_the_validation_side_but_the_membership():
    named = set(re.findall(r"\b(validation\.\w+)", _code(SQL)))
    assert named == {"validation.flow_truth_membership"}


def test_both_residuals_read_the_line_flows_through_the_view_that_applies_the_hold():
    m041 = (REPO / "db" / "migrate_041_flow_truth_year.sql").read_text(encoding="utf-8")
    view = m041[m041.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input"):]
    assert "NOT EXISTS (SELECT 1 FROM public_data.flow_input_hold h" in view[:view.index(";")]
    later = sorted(p.name for p in (REPO / "db").glob("migrate_*.sql")
                   if int(p.name[len("migrate_"):][:3]) > 41 and "VIEW public_data.flow_estimation_input" in p.read_text(encoding="utf-8"))
    assert later == []                                                  # nothing after migrate_041 redefines the input view
    for rel in ("dt/engine/estimate/v6_5/engine.py", "dt/validate/stage2_monthly_blend.py"):
        src = (REPO / rel).read_text(encoding="utf-8")
        body = src[src.index("def residuals(U):"):]
        body = body[:body.index("\ndef ")]
        assert "FROM public_data.flow_estimation_input" in body and "equipment_type='line'" in body, rel
        assert "flow_measured" not in body, rel


def test_the_rollback_removes_only_this_files_rows_and_its_ledger_row():
    assert ROLLBACK.count(RECORD) == 2 and PIN not in ROLLBACK and ROLLBACK.index(RECORD) < ROLLBACK.index("DELETE FROM")   # the guard names the record
    assert "ARRAY[36, 64, 65, 66, 67, 74, 92, 95, 106, 109]" in ROLLBACK
    code = _code(ROLLBACK)
    assert re.findall(r"\bDELETE FROM\s+([\w.]+)", code) == ["public_data.flow_input_hold", "metadata.schema_migrations"]
    assert "AND h.decided_by = 'default: fail closed, pending the project lead'" in ROLLBACK
    assert "another decider than migrate_068''s default" in ROLLBACK      # a ruling recorded on a row stops it
    assert "version = '068'" in ROLLBACK and "'rollback of migrate_068'" in ROLLBACK
    assert mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number_and_the_rollback_is_not_a_migration():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(68) == 1
    assert not ROLLBACK_FILE.name.startswith("migrate_")                 # Flyway reads db/migrate_*.sql only (db/flyway/migrate.py)
    assert migration_txn.plan(ROLLBACK) == "single"
