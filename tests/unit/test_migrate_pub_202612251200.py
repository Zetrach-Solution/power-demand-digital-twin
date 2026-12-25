"""db/pub/migrate_pub_202612251200_scenario_run_cancel.sql: a member cancels a queued or running scenario run of their own (#2189). Read as text;
nothing runs against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the rename's policy and a
second run; it admits 'cancelled' to the status CHECK, grants pub_scenario_w UPDATE of status and updated_at, and adds one BEFORE UPDATE trigger of
pub_scenario_w that admits queued or running -> cancelled alone, as the owner; the reversal is named; the closing assertions read the CHECK, the column
grant and the trigger back; grants.yml declares the same, and the store's cancel is the one statement that sets the status.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402

FILE = PUB / "migrate_pub_202612251200_scenario_run_cancel.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLE = "scenario.scenario_run"
TRIGGER = "scenario_run_writer_cancels_only"


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    assert apply_pub.version_of(FILE) == "pub_202612251200" == [apply_pub.version_of(p) for p in apply_pub.files()][-1]
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *PUB.glob("migrate_pub_*.sql")]]
    assert numbers.count(202612251200) == 1 and max(n for n in numbers if n < 202612251200) == 202612250002   # the newest on main when it was written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[-1] == FILE.name and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_rename_once_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    assert f"IF to_regclass('{TABLE}') IS NULL THEN" in FLAT and "policyname = 'scenario_run_rename_own'" in FLAT
    assert "pg_get_constraintdef(oid) NOT LIKE '%cancelled%'" in FLAT                     # a second run is refused before it changes anything
    assert not re.search(r"(?im)^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)
    assert (f"Reversal (before any run is cancelled): DROP TRIGGER {TRIGGER} ON {TABLE};  DROP FUNCTION scenario.{TRIGGER}();\n"
            f"--   REVOKE UPDATE (status, updated_at) ON {TABLE} FROM pub_scenario_w;") in SQL


def test_it_admits_cancelled_grants_two_columns_and_adds_the_trigger_as_the_owner_and_nothing_else():
    statements = re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE)
    assert [s for s in statements if s not in ("BEGIN", "IF", "END", "RAISE", "END IF", "OR", "DECLARE", "SELECT", "WHERE", "AND", "USING", "RETURN")] == [
        "DO", "SET ROLE", "ALTER TABLE", "GRANT UPDATE", "CREATE FUNCTION", "COMMENT ON", "CREATE TRIGGER", "RESET ROLE", "DO"]
    assert (f"ALTER TABLE {TABLE} DROP CONSTRAINT scenario_run_status_check, ADD CONSTRAINT scenario_run_status_check "
            "CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled'));") in FLAT
    assert re.findall(r"GRANT ([^;]+);", FLAT) == [f"UPDATE (status, updated_at) ON {TABLE} TO pub_scenario_w"]   # the two columns, to the one role
    assert (f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE ON {TABLE} FOR EACH ROW WHEN (current_user = 'pub_scenario_w') "
            f"EXECUTE FUNCTION scenario.{TRIGGER}();") in FLAT
    body = FLAT[FLAT.index("AS $f$") : FLAT.index("$f$;")]
    assert "NEW.status IS DISTINCT FROM OLD.status AND NOT (OLD.status IN ('queued', 'running') AND NEW.status = 'cancelled')" in body
    assert "SET search_path = pg_catalog" in FLAT and "SECURITY DEFINER" not in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("CREATE TRIGGER") < FLAT.index("RESET ROLE;")
    head = CODE[: CODE.index("RESET ROLE;")]
    for word in ("REVOKE", "INSERT INTO", "UPDATE scenario", "DROP POLICY", "ALTER POLICY", "CREATE POLICY", "DROP COLUMN", "ADD COLUMN"):
        assert word not in head, word                                        # no row is written; no other privilege, policy or column changes


def test_the_closing_assertions_read_the_check_the_column_grant_and_the_trigger_back():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert ("IS DISTINCT FROM 'CHECK ((status = ANY (ARRAY[''queued''::text, ''running''::text, ''succeeded''::text, ''failed''::text, "
            "''cancelled''::text])))'") in tail
    assert "IF bad IS DISTINCT FROM 'display_name,status,updated_at'" in tail
    assert "has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE')" in tail
    assert "has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE')" in tail
    assert f"tgname = '{TRIGGER}' AND tgenabled = 'O'" in tail and f"tgfoid = 'scenario.{TRIGGER}()'::regprocedure" in tail


def test_grants_yml_declares_the_columns_and_the_store_cancels_only_an_open_run_of_its_subject():
    grants = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
    assert grants["roles"]["pub_scenario_w"]["update"] == {TABLE: ["display_name", "status", "updated_at"]}
    store = (REPO / "dt" / "api" / "store.py").read_text(encoding="utf-8")
    joined = re.sub(r'"\s*\n\s*f?"', "", store)
    assert re.findall(r"UPDATE scenario\.scenario_run SET (\w+) = ", joined) == ["display_name", "status"]
    assert ("UPDATE scenario.scenario_run SET status = 'cancelled', updated_at = now() WHERE run_id = %s AND subject = %s "
            "AND status IN ('queued', 'running') RETURNING") in joined
