"""migrate_202612231600 (pgdt_transform may read each area's champion run through canonical.v_champion_run, for dbt's model champion_run; #1715):
what needs no database.

The database side is not run here: Flyway's apply on the warehouse of record proves the migration, and the deploy's `dbt build` the model. These
tests keep the file tied to what dbt/grants.yml says (the view's table, columns and filter), keep the refusal, the lock timeout and the preconditions
first, grant the view to the layer role alone, keep the champion table itself out of dbt's reach, and keep the closing RESET ROLE last. The table's
schema is dt/db's ESTIMATES_SCHEMA, named once (a retired spelling: docs/architecture/model.yaml, `names`).
"""

import pathlib
import re

import yaml

from dt.db.client import ESTIMATES_SCHEMA

REPO = pathlib.Path(__file__).resolve().parents[2]
CHAMPION = f"{ESTIMATES_SCHEMA}.champion"

ID = "202612231600"
FILE = REPO / "db" / f"migrate_{ID}_champion_dbt_read.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
VIEW = "canonical.v_champion_run"
(SPEC,) = GRANTS["views_by_migration"][ID].values()


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _before_assertions():
    return _code(SQL.split("-- 3. the assertions")[0])


def test_its_version_is_unique_and_after_every_migration_of_both_databases():
    # One version sequence covers the warehouse and pgdt_pub (RUNBOOK.md, "Migrations through Flyway"); Flyway runs with outOfOrder off.
    numbers = [int(re.match(r"migrate_(?:pub_)?(\d+)_", p.name)[1]) for p in [*(REPO / "db").glob("migrate_*.sql"), *(REPO / "db" / "pub").glob("migrate_pub_*.sql")]]
    assert numbers.count(int(ID)) == 1 and max(n for n in numbers if n < int(ID)) == 202612231500


def test_the_committed_file_is_lf_and_names_its_reversal():
    assert b"\r" not in FILE.read_bytes() and "{" not in SQL
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert f"-- Reversal: REVOKE SELECT ON {VIEW} FROM pgdt_transform; DROP VIEW {VIEW};" in header and "#1715" in header


def test_grants_yml_declares_the_view_under_the_migration_and_nothing_else():
    assert GRANTS["select_by_migration"][ID] == [VIEW]
    assert GRANTS["views_by_migration"][ID] == {VIEW: {"from": CHAMPION, "columns": ["utility", "run_id", "promoted_at"],
                                                       "where": "retired_at IS NULL"}}
    for key in ("usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key
    assert CHAMPION not in GRANTS["select"] and not any(CHAMPION in r for r in GRANTS["select_by_migration"].values())


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    create = code.index("CREATE VIEW")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < create
    for message in ("these roles do not exist", "is not an inheriting member of pgdt_transform", "pgdt_transform lacks USAGE on canonical",
                    "these relations do not exist yet", f"does not have the columns the view {VIEW} is written for",
                    "already exists; this migration never replaces a view", f"PERFORM 1 FROM {SPEC['from']} LIMIT 1;"):
        assert code.index(message) < create, message
    cols = ", ".join(f"'{c}'" for c in [*SPEC["columns"], SPEC["where"].split()[0]])
    assert f"ARRAY[{cols}]" in code[:create]


def test_the_view_is_the_grants_block_exactly():
    code = _code(SQL)
    created = re.findall(r"CREATE VIEW (\S+) WITH [(]security_barrier = true[)] AS\s+SELECT ([^;]*?)\s+FROM (\S+)\s+WHERE ([^;]*);", code)
    assert created == [(VIEW, ", ".join(SPEC["columns"]), SPEC["from"], SPEC["where"])]
    assert len(re.findall(r"CREATE VIEW", code)) == 1
    stmt = re.search(r"CREATE VIEW[^;]*;", code)[0]
    assert not re.search(r"JOIN|UNION|LIMIT|GROUP|reason|promoted_by|decision_ref|reg_id|SELECT \*", stmt, re.I)


def test_it_grants_select_on_the_view_to_the_layer_role_alone_and_strips_the_default_privileges():
    code = _before_assertions()
    assert re.findall(r"^\s*GRANT ([^;]*);", code, re.M) == [f"SELECT ON {VIEW} TO {GRANTS['layer_role']}"]
    assert "pgdt_read" not in code and "PUBLIC" not in code
    statements = set(re.findall(r"^\s*([A-Z]+)\b", code, re.M))
    assert not statements & {"ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "COPY"}
    assert "NOT IN (0, c.relowner, 'pgdt_transform'::regrole)" in code and f"REVOKE ALL ON {VIEW} FROM %s" in code
    assert code.index("GRANT SELECT") < code.index("aclexplode")


def test_the_assertions_check_the_columns_barrier_rows_grant_and_the_closed_table():
    tail = _code(SQL.split("-- 3. the assertions")[1])
    assert f"IS DISTINCT FROM '{','.join(SPEC['columns'])}'" in tail and "security_barrier=true" in tail
    assert f"(SELECT count(*) FROM {VIEW}) <> (SELECT count(*) FROM {SPEC['from']} WHERE {SPEC['where']})" in tail
    assert "the view must grant SELECT alone, to pgdt_transform alone" in tail
    assert f"has_any_column_privilege(r, '{SPEC['from']}', 'SELECT')" in tail and "ARRAY['dbt_runner', 'dbt_dev_runner', 'pgdt_transform']" in tail


def test_the_reset_role_closes_the_file():
    code = _code(SQL)
    tail = code[code.index("RESET ROLE;"):]
    assert code.count("RESET ROLE") == 1 and "SET LOCAL ROLE dbt_runner" in code
    assert re.fullmatch(r"RESET ROLE;\s+IF owner_seen AND NOT seen THEN\s+RAISE EXCEPTION '[^']*';\s+END IF;\s+END \$\$;\s*", tail)


def test_the_source_rides_the_migration_and_only_the_model_champion_run_reads_it():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (owning,) = [s for s in inputs if s["name"] == "canonical_champion"]
    assert owning["schema"] == "canonical" and owning["meta"] == {"grant_migration": ID}
    assert {t["name"]: [c["name"] for c in t["columns"]] for t in owning["tables"]} == {"v_champion_run": SPEC["columns"]}
    dbt = REPO / "dbt"
    readers = sorted(p.relative_to(dbt).as_posix() for d in ("models", "tests", "macros") for p in (dbt / d).rglob("*.sql")
                     if "'canonical_champion'" in p.read_text(encoding="utf-8"))
    assert readers == ["models/champion_run.sql"]
