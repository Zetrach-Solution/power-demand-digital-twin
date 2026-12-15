"""migrate_088 (the eight views migrate_087 dropped are created again over the residential PV models a manual pgdt_dbt run rebuilt with the pinned
feed-in-tariff month, with the grants and comments migrate_087 recorded and the same rows): what needs no database.

The database side is not run here: the Lead's rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the refusal, the lock timeout and every precondition before the first CREATE VIEW; tie the relations, columns and exact columns to migrate_087 and the
view statements to migrate_066, 067, 069 and 070; tie the month the stored definition must read to dbt/dbt_project.yml, deparsed with every schema named
as migrate_084 does; keep the record read the way migrate_087 writes it; keep the grants made again by the owner of each relation, the running role's USAGE
on dbt_prod for this transaction alone; and keep the closing assertions (ACLs grantor by grantor, comments, rows and fingerprint).
"""

import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_088_fit_month_pv_views.sql"
SQL = FILE.read_text(encoding="utf-8")
DROP_FILE = REPO / "db" / "migrate_087_fit_month_drop_pv_models.sql"
DROP_SQL = DROP_FILE.read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
VIEW_MIGRATION = {"staging.fit_pv_city_solar": "066", "public_data.pv_mesh_1km": "066", "grid.pv_capacity_cell": "067",
                  "canonical.substation_pv": "070", "grid.pv_rollup_movement": "067", "grid.substation_pv_area_weighted": "067",
                  "grid.pv_cell_weight": "069", "grid.pv_rollup_report": "067"}
RECORD_KEYS = ["model", "owner", "rows", "fingerprint", "exact", "view_acl", "model_acl", "comment"]
READ_RECORD = "substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb"
FINGERPRINT = "coalesce(sum((''x'' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) FROM (SELECT %s FROM %s) q'"
NEW_TEXT = "for the pinned data month (the dbt project variable fit_data_month)"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _array(block, name):
    m = re.search(rf"{name} constant text\[\] := ARRAY\[(.*?)\];", block, re.S)
    return re.findall(r"'([^']*)'", m.group(1)) if m else None


def _migration(number):
    (path,) = (REPO / "db").glob(f"migrate_{number}_*.sql")
    return path.read_text(encoding="utf-8")


def _month():
    return yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["fit_data_month"]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_no_other_file_claims_the_number_and_it_follows_087():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(88) == 1 and 87 in numbers


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes().replace(b"\r\n", b"\n")
    assert "{" not in SQL and "}" not in SQL                                               # Flyway's placeholders, and no regular expression with braces


def test_the_header_names_why_the_host_sequence_the_rehearsal_and_the_reversal():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "#376" in header and "#1004" in header and "migrate_087" in header and "dbt/README.md" in header
    assert "-- Reversal: DROP VIEW of the eight names in the reverse order (grid.pv_rollup_report first, staging.fit_pv_city_solar last), as pgdt_migrator" in header
    assert header.index("1. the release that carries migrate_087") < header.index("2. a manual run of the DAG pgdt_dbt") < header.index("3. the Lead verifies")
    assert header.index("3. the Lead verifies") < header.index("4. deploy the release that carries this file") < header.index("5. governance/verify.py")
    assert "under Flyway's search_path (metadata), inside BEGIN ... ROLLBACK" in header
    for stored, number in VIEW_MIGRATION.items():
        assert re.search(rf"--     {re.escape(stored)}\s+over dbt_prod\.\w+\s+\(migrate_{number}", header), stored


def test_the_relations_columns_and_exact_columns_are_migrate_087s_in_every_block():
    drop_block = _code(DROP_SQL).split("DO $$")[2]
    blocks = _code(SQL).split("DO $$")[2:]
    assert len(blocks) == 4                                                                  # preconditions, models' grants, views' grants, assertions
    for block in blocks:
        assert _array(block, "stored") == _array(drop_block, "stored")
        assert _array(block, "model") == _array(drop_block, "model")
    for block in (blocks[0], blocks[3]):
        assert _array(block, "typed") == _array(drop_block, "typed")
    assert _array(blocks[0], "exact") == _array(drop_block, "exact")


def test_the_views_are_the_statements_of_066_067_069_and_070_in_dependency_order():
    code = _code(SQL)
    made = re.findall(r"^CREATE VIEW (\S+) AS\s+SELECT ([^;]*?)\s+FROM (\S+);", code, re.M)
    assert [v for v, _, _ in made] == list(VIEW_MIGRATION)
    for view, columns, model in made:
        original = re.search(rf"CREATE VIEW {re.escape(view)} AS\s+SELECT ([^;]*?)\s+FROM (\S+);", _migration(VIEW_MIGRATION[view]))
        assert (columns, model) == original.groups(), view
    assert len(re.findall(r"CREATE VIEW", code)) == 8
    assert not re.search(r"CREATE OR REPLACE|security_invoker\s*=\s*true|WITH \(", code)


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_every_precondition_comes_before_the_first_change():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and RECORD_ID in code[first:first + 400] and WINDOWS_ID not in SQL
    change = code.index("SET LOCAL ROLE dbt_runner;")
    assert code.index("SET LOCAL lock_timeout = '10s';") < change < code.index("CREATE VIEW")
    for precondition in ("is not the session''s login", "cannot SET ROLE dbt_runner", "dbt_prod does not exist or is not owned by dbt_runner",
                         "already holds a line of migrate_088", "never replaces a relation", "apply migrate_087 first", "lacks a key",
                         "names the model % over (%), expected % over (%)", "the view would change owner",
                         "does not exist: trigger the DAG pgdt_dbt by hand once after migrate_087 was applied", "is not a materialized view (relkind",
                         "not by dbt_runner", "is not populated", "has the columns (%), expected (%)', model[i]", "does not read the pinned month"):
        assert code.index(precondition) < change, precondition


def test_the_record_is_read_the_way_migrate_087_writes_it():
    assert "; record %s'" in DROP_SQL and READ_RECORD in _code(DROP_SQL)
    code = _code(SQL)
    assert code.count(READ_RECORD) == 4                                                       # preconditions, models' grants, views' grants, assertions
    assert "rec ?& ARRAY[" + ", ".join(f"'{k}'" for k in RECORD_KEYS) + "]" in code
    for key in RECORD_KEYS:
        assert f"'{key}'," in _code(DROP_SQL), key


def test_the_month_comes_from_the_dbt_project_and_the_definition_is_deparsed_with_every_schema_named():
    code = _code(SQL)
    month = _month()
    assert re.fullmatch(r"\d{6}", month)
    (regex,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    assert f"'{month}'" in regex and f"data_month = ''{month}''" in code
    pin, deparse, back = (code.index("set_config('search_path', 'pg_catalog', true)"), code.index("pg_get_viewdef("),
                          code.index("set_config('search_path', path_before, true)"))
    assert pin < deparse < back
    assert "def ~* 'max[(]' OR def !~" in code


@pytest.mark.parametrize("deparsed", [
    "WITH base AS ( SELECT ((x.pref_name || x.city_name)) AS city_key FROM (public_data.fit_b_city f JOIN canonical.v_fit_city_xwalk x ON ((x.fit_name = f.city_name))) "
    "WHERE ((f.energy_type = chr(22826)) AND (f.data_month = 'MONTH'::text) AND (COALESCE(f.sub_class, ''::text) = ''::text)) GROUP BY 1) SELECT city_key FROM base GROUP BY 1;",
    "SELECT 1 FROM public_data.fit_b_city f WHERE ((f.data_month)::text = 'MONTH'::character varying);",
])
def test_the_month_assertion_accepts_the_pinned_definition(deparsed):
    (regex,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    text = deparsed.replace("MONTH", _month())
    assert re.search(regex, text) and not re.search(r"max[(]", text, re.I)


@pytest.mark.parametrize("deparsed", [
    "WITH latest AS ( SELECT max(fit_b_city.data_month) AS m FROM public_data.fit_b_city ), base AS ( SELECT 1 FROM public_data.fit_b_city f "
    "WHERE (f.data_month = ( SELECT latest.m FROM latest)) ) SELECT 1;",
    "SELECT 1 FROM public_data.fit_b_city f WHERE (f.data_month = '202510'::text);",
])
def test_the_month_assertion_refuses_the_old_or_another_definition(deparsed):
    (regex,) = re.findall(r"[$]re[$](.*?)[$]re[$]", SQL, re.S)
    assert re.search(r"max[(]", deparsed, re.I) or not re.search(regex, deparsed)


def test_the_models_grants_are_made_again_by_dbt_runner_and_the_running_roles_usage_lasts_this_transaction_alone():
    block = _code(SQL).split("DO $$")[3]
    as_runner = block[block.index("SET LOCAL ROLE dbt_runner;"):block.index("RESET ROLE;")]
    assert "FROM canonical.correction_log" not in as_runner                                    # dbt_runner reads nothing in canonical's log
    assert "EXECUTE format('REVOKE ALL ON %s FROM %s', model[i]" in as_runner
    assert "EXECUTE format('GRANT %s ON %s TO %s%s', a.privilege_type, model[i]" in as_runner
    assert "EXECUTE format('GRANT USAGE ON SCHEMA dbt_prod TO %I', me);" in as_runner and "IF NOT had THEN" in as_runner
    revoke = _code(SQL).split("DO $$")[4]
    assert "EXECUTE format('REVOKE USAGE ON SCHEMA dbt_prod FROM %I', me);" in revoke
    assert revoke.index("SET LOCAL ROLE dbt_runner;") < revoke.index("REVOKE USAGE ON SCHEMA dbt_prod") < revoke.index("RESET ROLE;")
    assert "has_schema_privilege(current_user, 'dbt_prod', 'USAGE') IS DISTINCT FROM current_setting('pgdt.migrate_088_had_usage')::boolean" in _code(SQL)
    # no static grant: every grant is the record's
    assert not re.search(r"^\s*(GRANT|REVOKE)\b", _code(SQL), re.M)


def test_no_name_in_dbt_prod_is_resolved_as_the_running_role_outside_the_usage_it_holds_for_create_view():
    code = _code(SQL)
    blocks = code.split("DO $$")
    for i in (2, 5):                                                                         # the preconditions and the assertions run without that USAGE
        assert "to_regclass(model" not in blocks[i] and "model[i]::regclass" not in blocks[i], i
        assert not re.search(r"'dbt_prod\.\w+'::regclass", blocks[i]), i
        assert "WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2)" in blocks[i]
    assert blocks[3].index("SET LOCAL ROLE dbt_runner;") < blocks[3].index("to_regclass(model[i])")      # dbt_runner owns dbt_prod: it may name the models


def test_the_views_grants_and_comments_are_the_records_and_the_city_totals_name_the_pinned_month():
    block = _code(SQL).split("DO $$")[4]
    assert "EXECUTE format('REVOKE ALL ON %s FROM %s', stored[i]" in block
    assert "aclexplode((rec ->> 'view_acl')::aclitem[])" in block and "EXECUTE format('GRANT %s ON %s TO %s%s', a.privilege_type, stored[i]" in block
    assert "IF i > 1 AND rec ->> 'comment' IS NOT NULL THEN" in block and "EXECUTE format('COMMENT ON VIEW %s IS %L', stored[i], rec ->> 'comment');" in block
    comment = re.search(r"COMMENT ON VIEW staging\.fit_pv_city_solar IS\s+'([^;]*)';", SQL).group(1)
    assert NEW_TEXT in comment and "latest" not in comment
    old = re.search(r"COMMENT ON VIEW staging\.fit_pv_city_solar IS\s+'([^;]*)';", _migration("066")).group(1)
    assert comment.replace(NEW_TEXT, "for the latest data month").replace(" migrate_066, migrate_088.", " migrate_066.") == old
    assert f"NOT LIKE '%{NEW_TEXT}%'" in _code(SQL)
    catalogue = re.search(r"UPDATE metadata\.table_catalog\s+SET description = '([^']*)',\s+source = 'migrate_088'\s+WHERE schema_name = 'staging' AND table_name = 'fit_pv_city_solar';", SQL)
    assert catalogue and NEW_TEXT in catalogue.group(1)


def test_the_assertions_hold_acls_grantor_by_grantor_comments_rows_and_reads():
    code = _code(SQL.split("-- 5. the assertions")[1])
    assert "(SELECT * FROM aclexplode(v.acl) EXCEPT SELECT * FROM aclexplode((rec ->> 'view_acl')::aclitem[]))" in code
    assert "(SELECT * FROM aclexplode((rec ->> 'view_acl')::aclitem[]) EXCEPT SELECT * FROM aclexplode(v.acl))" in code
    assert "(SELECT * FROM aclexplode(m.acl) EXCEPT SELECT * FROM aclexplode((rec ->> 'model_acl')::aclitem[]))" in code
    assert FINGERPRINT in code and FINGERPRINT in _code(DROP_SQL)                              # the same fingerprint as the record's
    assert "n_rows <> (rec ->> 'rows')::bigint OR fp::text IS DISTINCT FROM rec ->> 'fingerprint'" in code
    for message in ("after RESET ROLE, not the session''s login", "is not a view'", "the record says", "is a security_invoker view",
                    "dbt_runner''s materialized view, alone", "has the columns (%), expected (%)', stored[i]", "the grants on % are %, the record holds %",
                    "does not name the pinned month", "is not the one migrate_087 recorded", "the rebuild moved rows", "reads no row of it",
                    "lines of migrate_088 (expected eight)", "at the end, not the session''s login"):
        assert message in code, message
    assert code.index("SET LOCAL ROLE dbt_runner;") < code.index("RESET ROLE;")


def test_nothing_is_dropped_truncated_or_cascaded():
    code = _strings_out(_code(SQL)).lower()
    assert not re.search(r"\b(drop|truncate|delete\s+from|cascade)\b", code)
    assert re.findall(r"^\s*insert into ([\w.]+)", code, re.M) == ["canonical.correction_log"]
