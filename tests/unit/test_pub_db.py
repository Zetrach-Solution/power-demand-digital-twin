"""The publication database (decision 0033): what needs no database.

The database side is rehearsed in a throwaway container and recorded in the pull request: the three migrations apply in order (a planted failure rolls
back cleanly and the re-run is clean), each role holds exactly what db/pub/grants.yml declares, the member role is refused every table, column and
schema that can single out a held-back station, and db/pub/restore_check.py restores a dump onto a second port and re-applies the grants there.
These tests keep the files equal to the declaration and keep the refusals first. migrate_pub_003 is applied history below Flyway's baseline: a sha256 pin
holds it, and grants.yml describes the state after the latest migration.
"""
import copy
import hashlib
import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
import apply_pub  # noqa: E402
import restore_check as rc  # noqa: E402

SQL1 = (PUB / "migrate_pub_001_schemas_roles.sql").read_text(encoding="utf-8")
SQL2 = (PUB / "migrate_pub_002_read_models.sql").read_text(encoding="utf-8")
SQL3 = (PUB / "migrate_pub_003_grants.sql").read_text(encoding="utf-8")
SQL4 = (PUB / "migrate_pub_004_station_search.sql").read_text(encoding="utf-8")
SQL5 = (PUB / "migrate_pub_005_no_covariates.sql").read_text(encoding="utf-8")
SQL6 = (PUB / "migrate_pub_006_member_headroom.sql").read_text(encoding="utf-8")
SQL10 = (PUB / "migrate_pub_010_station_municipality_code.sql").read_text(encoding="utf-8")
GRANTS = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))
NL = chr(10)
MOVED = GRANTS["moved"]["tables"]                      # created by 002 in pub_internal, moved to pub by 006 (decision 0038 point 2)
ADDED = GRANTS["added"]["tables"] + GRANTS["added_area_price"]["tables"]   # created later in pub by pub_009 (the lenses) and pub_202612242301 (#2082)
ADDED_METADATA = GRANTS["added_metadata"]["tables"]    # created later in metadata by pub_011 (the check-result table)
IN_PUB_BY_002 = [t for t in GRANTS["pub_tables"] if t not in MOVED and t not in ADDED]
IN_INTERNAL_BY_002 = GRANTS["pub_internal_tables"] + MOVED

# Everything that can single out a held-back station. None of it may exist in schema pub; all of it lives in pub_internal.
T1_DERIVED_COLUMNS = {"validation_tier", "series_basis", "ineligible_reason", "rank_eligible_strict", "load_eligible", "layer"}

# The sha256 of migrate_pub_003_grants.sql as the databases record it (LF line ends). The file is frozen: Flyway never runs it again (baseline 011).
PUB_003_SHA256 = "1b4edde05d4b9c62e691642c231d4724fd96416f58134e94c3f027205b9d4671"
SCHEMAS = ("pub", "pub_internal", "metadata", "tenancy", "scenario")
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def end_state(g=GRANTS):
    """grants.yml resolved to the state after the latest migration: (pub tables, pub_internal tables, {role: {"usage", "select", "insert"}}), with
    pub.* and pub_internal.* expanded. It refuses what no pub role may hold: a privilege but SELECT or INSERT, a relation outside this database's
    schemas, the access log for an API role, any member access to pub_internal."""
    tables, internal = g["pub_tables"], g["pub_internal_tables"]
    moved = g["moved"]["tables"]
    assert moved and set(moved) <= set(tables) and not set(moved) & set(internal) and set(g["added"]["tables"]) <= set(tables)
    for names in (tables, internal):
        assert names and len(names) == len(set(names)) and all(NAME.match(t) for t in names), names
    assert set(g["roles"]) == {"pub_owner", "pub_api_ro", "pub_api_internal", "pub_log_w", "pub_log_r", "pub_scenario_w", "pub_scenario_runner", "pub_retention",
                               "pub_build_w"}, sorted(g["roles"])
    expand = {"pub.*": [f"pub.{t}" for t in tables], "pub_internal.*": [f"pub_internal.{t}" for t in internal]}
    out = {}
    for role, spec in g["roles"].items():
        # column-level UPDATE is the scenario runner's, of a run's progress (migrate_pub_202612152230), the scenario writer's, of a run's name
        # (migrate_pub_202612231700), and the build role's, of the station roster's columns (migrate_pub_202612221500 and 202612222000); DELETE is the
        # build role's and retention's alone (migrate_pub_202612242100)
        allowed = ({"login", "usage", "select", "insert"} | ({"update"} if role in ("pub_scenario_runner", "pub_scenario_w", "pub_build_w") else set())
                   | ({"delete"} if role in ("pub_build_w", "pub_retention") else set()))
        assert not set(spec) - allowed, role
        # column-level SELECT, {table: [columns]} as `update` takes it, is the scenario runner's (migrate_pub_202612211300) and retention's (202612242100)
        # alone: the table is listed, its columns kept apart
        columns = {t: cs for rel in spec.get("select", []) if isinstance(rel, dict) for t, cs in rel.items()}
        assert not columns or role in ("pub_scenario_runner", "pub_retention"), role
        sel = [r for rel in spec.get("select", []) for r in (list(rel) if isinstance(rel, dict) else expand.get(rel, [rel]))]
        ins = list(spec.get("insert", []))
        assert all(r.split(".")[0] in SCHEMAS and NAME.match(r.split(".")[1]) for r in sel + ins) and set(spec.get("usage", [])) <= set(SCHEMAS), role
        out[role] = {"usage": list(spec.get("usage", [])), "select": sel, "insert": ins} | ({"columns": columns} if columns else {})
    assert not out["pub_owner"]["select"] and not out["pub_owner"]["insert"]
    for api in ("pub_api_ro", "pub_api_internal"):
        assert not out[api]["insert"] and "metadata.access_log" not in out[api]["select"], api
    assert "pub_internal" not in out["pub_api_ro"]["usage"] and not [r for r in out["pub_api_ro"]["select"] if r.startswith("pub_internal.")]
    assert all("pub_internal" not in out[r]["usage"] for r in ("pub_log_w", "pub_log_r"))
    assert out["pub_log_w"]["insert"] == ["metadata.access_log"] and not out["pub_log_w"]["select"]
    # the scenario write role: reads and inserts runs, reads their served KPIs, and no schema of the read models; no other role touches schema scenario
    assert out["pub_scenario_w"] == {"usage": ["scenario"], "select": ["scenario.scenario_run", "scenario.scenario_result_kpi", "scenario.scenario_result_hourly"],
                                     "insert": ["scenario.scenario_run"]}
    # a run's name (migrate_pub_202612231700) and its cancel (migrate_pub_202612251200, a trigger holds the status to queued or running -> cancelled)
    assert g["roles"]["pub_scenario_w"]["update"] == {"scenario.scenario_run": ["display_name", "status", "updated_at"]}
    # the scenario runner: reads the runs and updates the four columns of a run's progress, appends their served KPIs, reads a build's base case and its
    # headroom's inputs, nothing else
    assert out["pub_scenario_runner"] == {"usage": ["scenario", "pub", "metadata", "pub_internal"],
                                          "select": ["scenario.scenario_run", "pub.station", "pub.station_series", "metadata.build_info",
                                                     "pub.area_price",                    # a build's area prices, read only (migrate_pub_202612242301)
                                                     "metadata.build_definition",
                                                     "pub_internal.station_internal", "scenario.scenario_result_kpi", "scenario.scenario_result_hourly"],
                                          "insert": ["scenario.scenario_result_kpi", "scenario.scenario_result_hourly"],
                                          "columns": {"pub_internal.station_internal": ["run_id", "station_key", "load_eligible", "layer", "series_basis", "ineligible_reason",
                                                                                        "radius_km"]}}
    assert not {"validation_tier", "rank_eligible_strict"} & set(out["pub_scenario_runner"]["columns"]["pub_internal.station_internal"])
    assert g["roles"]["pub_scenario_runner"]["update"] == {"scenario.scenario_run": ["status", "updated_at", "dag_run_id", "error", "base_build"]}   # base_build: 202612231900
    assert all("scenario" not in out[r]["usage"] for r in out if r not in ("pub_scenario_w", "pub_scenario_runner"))
    # retention (migrate_pub_202612242100): reads the two columns its rule needs and deletes the log's rows; inserts and updates nothing
    assert out["pub_retention"] == {"usage": ["metadata"], "select": ["metadata.access_log"], "insert": [],
                                    "columns": {"metadata.access_log": ["entry_id", "at"]}}
    assert "update" not in g["roles"]["pub_retention"] and g["roles"]["pub_retention"]["delete"] == ["metadata.access_log"]
    # the publication build (migrate_pub_202612212000): replaces a run's rows of the tables dbt builds, merges a run's station roster (202612222000)
    # and areas (202612222201), inserts a run's legend scale from its series (202612222300), merges a run's typical days (202612230100), service areas (202612230300) and
    # frames (202612230400), both sets' ranks (202612230500), both sets' findings (202612230600), both lenses (202612230800) and the series and means
    # (202612230900) and the headroom from the lake (202612231301), reads the run's record and seal, nothing else; the roster, the areas, the series, the
    # means, the typical days, the service areas, the frames, the ranks, the findings, the lenses and the headroom are never deleted, nor their keys updated
    # (unit_key among them), and a build definition is never updated or deleted
    ranks = ["pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame"]
    headroom = ["pub.station_headroom", "pub.headroom_load", "pub.headroom_flags"]
    values = ["operating_capacity_mw", "operating_capacity_source", "reached90", "exceeds_capacity", "long_feeder_likely", "median", "hours_above", "lowest_hour",
              "lowest_value", "duration_curve"]
    assert out["pub_build_w"] == {"usage": ["pub", "metadata", "pub_internal"],
                                  "select": ["pub.key_number", "pub.product_copy", "pub.station", "pub_internal.station_internal", "pub.area", "metadata.build_info",
                                             "metadata.build_definition", "pub.station_series", "pub.station_typical", "pub.service_area", "pub.frames", *ranks,
                                             "pub.station_mean", *headroom, "pub.area_price"],
                                  "insert": ["pub.key_number", "pub.product_copy", "pub.station", "pub_internal.station_internal", "pub.area",
                                             "metadata.build_definition", "pub.station_typical", "pub.service_area", "pub.frames", *ranks, "pub.station_series",
                                             "pub.station_mean", *headroom, "metadata.build_info", "pub.area_price"]}   # the record: insert alone (202612232330)
    assert g["roles"]["pub_build_w"]["delete"] == ["pub.key_number", "pub.product_copy", "pub.area_price"]   # the area prices: replaced per run (202612242301)
    assert g["roles"]["pub_build_w"]["update"] == {
        "pub.station": ["utility", "name", "municipality", "municipality_code", "operating_capacity_mw", "operating_capacity_source", "rank_eligible_member",
                        "reverse_eligible", "primary_kv"],
        "pub_internal.station_internal": ["validation_tier", "layer", "series_basis", "ineligible_reason", "rank_eligible_strict", "load_eligible", "radius_km"],
        "pub.area": ["name_en", "name_ja", "north_south"], "pub.station_series": ["net", "gross", "pv"], "pub.station_mean": ["mean_net_mw", "mean_pv_mw"],
        "pub.station_typical": ["net", "gross", "pv"],
        "pub.service_area": ["geometry", "label_lon", "label_lat", "frame_col"], "pub.frames": ["frame", "column_order"],
        "pub.station_rank": ["rank"], "pub_internal.station_rank_strict": ["rank"], "pub.finding": ["body"], "pub_internal.finding": ["body"],
        "pub.lens_unit": ["name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry"], "pub.lens_frame": ["frame"],
        "pub.station_headroom": [*values, "member_reason", "as_of", "claim_id"], "pub.headroom_load": [*values, "as_of", "claim_id"],
        "pub.headroom_flags": ["basis", "reason"]}
    return tables, internal, out


def _code(sql):
    return NL.join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _tables(sql, schema):
    return re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?" + schema + r"[.]([a-z_0-9]+) [(]", _code(sql))


def _body(sql, schema, table):
    code = _code(sql)
    start = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{schema}[.]{table} [(]", code).start()
    return code[start:code.index(NL + ");", start)]


def _columns(sql, schema, table):
    return re.findall(r"^  ([a-z_0-9]+) +[a-z]", _body(sql, schema, table), re.M)


def _migrated_columns(schema, table):
    """The columns the pub migrations leave the table with, in order: its CREATE TABLE body (`_columns`), then every later ALTER TABLE ... ADD COLUMN
    and DROP COLUMN of the table, migration by migration. Read from the files' text, comments stripped; no database."""
    cols = None
    for path in sorted(PUB.glob("migrate_pub_*.sql")):
        sql = path.read_text(encoding="utf-8")
        if cols is None and re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{schema}[.]{table} [(]", _code(sql)):
            cols = _columns(sql, schema, table)
        for statement in re.findall(rf"ALTER TABLE (?:IF EXISTS )?{schema}[.]{table}\b([^;]*);", _code(sql)):
            for action, name in re.findall(r"\b(ADD|DROP) COLUMN (?:IF (?:NOT )?EXISTS )?([a-z_0-9]+)", statement):
                assert cols is not None, (path.name, name)
                cols = cols + [name] if action == "ADD" else [c for c in cols if c != name]
    assert cols, f"no pub migration creates {schema}.{table}"
    return cols


def test_the_member_tables_declared_columns_are_the_columns_their_migrations_create():
    """Column-level classification (#1780): each of pgdt_pub's member tables declares, in dbt/models/published/metadata.yml, exactly the columns the
    pub migrations give it, each with a personal-data class, so a column a later migration adds fails here until it is declared and classified."""
    doc = yaml.safe_load((REPO / "dbt" / "models" / "published" / "metadata.yml").read_text(encoding="utf-8"))
    declared = {f"{s['schema']}.{t['name']}": t["columns"] for s in doc["sources"] for t in s["tables"]}
    for rel in ("metadata.access_log", "scenario.scenario_run", "tenancy.tenant"):
        assert [c["name"] for c in declared[rel]] == _migrated_columns(*rel.split(".")), rel
        assert all(c["config"]["meta"]["personal_data"] for c in declared[rel]), rel
    assert _migrated_columns("metadata", "access_log")[-2:] == ["subject", "response_bytes"]            # migrate_pub_007's ADD COLUMN was read
    assert _migrated_columns("scenario", "scenario_run")[-2:] == ["display_name", "base_build"]         # and the two later ones of scenario_run


def test_the_frozen_grants_migration_is_the_one_the_databases_record():
    # the bytes on disk, or the same content with LF or CRLF line ends (a Windows checkout's core.autocrlf)
    lf = (PUB / "migrate_pub_003_grants.sql").read_bytes().replace(b"\r\n", b"\n")
    forms = {hashlib.sha256(lf).hexdigest(), hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()}
    assert PUB_003_SHA256 in forms, "migrate_pub_003 is applied history: restore it, never edit it"


@pytest.mark.parametrize("sql, name", [(SQL1, "001"), (SQL2, "002"), (SQL3, "pub_003"), (SQL4, "004"), (SQL5, "005"), (SQL6, "006"), (SQL10, "010")])
def test_every_migration_refuses_any_database_but_pgdt_pub_before_it_changes_anything(sql, name):
    code = _code(sql)
    first = code.index("DO $$")
    assert "current_database() <> 'pgdt_pub'" in code[first:first + 300]
    assert "RAISE EXCEPTION" in code[first:first + 500]
    assert code[:first].strip() == ""


def test_001_also_refuses_a_database_that_holds_a_schema_of_the_development_database():
    for s in GRANTS["absent_schemas"]:
        assert f"'{s}'" in _code(SQL1).split("END IF;")[1]


def test_no_migration_has_transaction_control_because_the_apply_tool_wraps_each_file_and_its_record_in_one_transaction():
    for sql in (SQL1, SQL2, SQL3, SQL4, SQL5):
        assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK|START TRANSACTION) *;", _code(sql))        # a statement; the BEGIN of a DO block has no semicolon


def test_the_tables_created_are_exactly_the_ones_grants_yml_lists_in_each_schema():
    assert sorted(_tables(SQL2, "pub")) == sorted(IN_PUB_BY_002)                       # 002 creates what pub held before the move; 006 moves the rest
    assert sorted(_tables(SQL2, "pub_internal")) == sorted(IN_INTERNAL_BY_002)
    for key in ("pub_tables", "pub_internal_tables"):
        assert len(GRANTS[key]) == len(set(GRANTS[key]))


def test_every_table_of_both_schemas_carries_run_id_and_has_it_in_its_primary_key():
    for schema, names in (("pub", IN_PUB_BY_002), ("pub_internal", IN_INTERNAL_BY_002)):
        for t in names:
            body = _body(SQL2, schema, t)
            assert re.search(r"^  run_id +text", body, re.M), (schema, t)
            pk = re.search(r"PRIMARY KEY [(]([^)]*)[)]", body)
            inline = re.search(r"^  run_id +text +PRIMARY KEY", body, re.M)            # frames has one row per run
            assert inline or (pk and "run_id" in [c.strip() for c in pk.group(1).split(",")]), (schema, t)


def test_the_hourly_values_are_float16_bytea_of_exactly_8760_hours_stored_external():
    code = " ".join(_code(SQL2).split())                                       # alignment spaces do not matter
    for table, col in (("pub.station_series", "net"), ("pub.station_series", "gross"), ("pub.station_series", "pv"), ("pub.area_series", "net_mw"),
                       ("pub.station_rank", "rank"), ("pub.station_headroom", "duration_curve"), ("pub.frames", "frame"),
                       ("pub_internal.station_rank_strict", "rank"), ("pub_internal.headroom_load", "duration_curve")):
        assert f"ALTER TABLE {table} ALTER COLUMN {col} SET STORAGE EXTERNAL;" in code, (table, col)
    body = _body(SQL2, "pub", "station_series")
    for col in ("net", "gross", "pv"):
        assert f"length({col})" in body and "8760 * 2" in body


def test_the_member_headroom_table_is_reverse_only_with_no_maximum_no_rank_and_no_basis_or_reason():
    cols = _columns(SQL2, "pub", "station_headroom")
    assert not [c for c in cols if "max" in c or "rank" in c or c in ("basis", "reason")], cols
    for c in ("reached90", "exceeds_capacity", "long_feeder_likely", "median", "hours_above", "lowest_hour", "lowest_value", "duration_curve",
              "run_id", "as_of", "claim_id", "member_reason"):
        assert c in cols, c
    assert "CHECK (kind = 'reverse')" in _body(SQL2, "pub", "station_headroom")
    assert "CHECK (member_reason IN ('noOwnSeries', 'negativeDemand'))" in _body(SQL2, "pub", "station_headroom")
    internal = _columns(SQL2, "pub_internal", "headroom_load")
    assert not [c for c in internal if "max" in c or "rank" in c], internal


def test_nothing_derived_from_the_validation_tier_exists_in_schema_pub_and_all_of_it_is_in_pub_internal():
    for t in IN_PUB_BY_002:
        cols = set(_columns(SQL2, "pub", t))
        assert not cols & T1_DERIVED_COLUMNS, (t, cols & T1_DERIVED_COLUMNS)
        assert not {"basis", "reason", "flag_reason", "rank_eligible"} & cols, (t, cols)
    for t in MOVED:                                    # the two tables decision 0038 point 2 opened carry the basis and the reason, and nothing of the tier
        assert not set(_columns(SQL2, "pub_internal", t)) & T1_DERIVED_COLUMNS, t
    internal = set(_columns(SQL2, "pub_internal", "station_internal"))
    assert T1_DERIVED_COLUMNS <= internal
    assert {"basis", "reason"} <= set(_columns(SQL2, "pub_internal", "headroom_flags"))


def test_the_ranks_are_split_so_that_which_stations_have_a_row_cannot_separate_the_validated_ones():
    assert "rank_eligible_member" in _columns(SQL2, "pub", "station")
    assert "rank_eligible_strict" in _columns(SQL2, "pub_internal", "station_internal")
    assert "station_rank_strict" in GRANTS["pub_internal_tables"] and "station_rank" in GRANTS["pub_tables"]
    assert "pub_internal.finding" in " ".join(f"pub_internal.{t}" for t in GRANTS["pub_internal_tables"])
    assert set(GRANTS["pub_internal_tables"]) == {"finding", "station_internal", "station_rank_strict"}       # what stays internal after 006: the tier, the layer, the strict side


def test_the_member_role_has_no_usage_and_no_relation_in_pub_internal_and_only_the_internal_role_has_both():
    roles = GRANTS["roles"]
    assert "pub_internal" not in roles["pub_api_ro"]["usage"]
    assert not [r for r in roles["pub_api_ro"]["select"] if r.startswith("pub_internal")]
    assert "pub_internal" in roles["pub_api_internal"]["usage"] and "pub_internal.*" in roles["pub_api_internal"]["select"]
    for role in ("pub_owner", "pub_log_w", "pub_log_r"):
        assert "pub_internal" not in roles[role].get("usage", [])
    _, internal, resolved = end_state()
    assert set(f"pub_internal.{t}" for t in internal) <= set(resolved["pub_api_internal"]["select"])
    assert not set(f"pub_internal.{t}" for t in internal) & set(resolved["pub_api_ro"]["select"])


def test_the_closing_assertions_count_column_level_privileges_so_a_column_grant_cannot_hide():
    code = _code(SQL3)
    assert "has_any_column_privilege(r, c.oid, 'SELECT')" in code and "has_any_column_privilege(r, c.oid, 'INSERT')" in code
    assert "has_any_column_privilege(r, c.oid, 'UPDATE,REFERENCES')" in code
    assert code.count("'pub', 'pub_internal', 'metadata', 'tenancy'") >= 4


def test_every_table_is_classified_in_the_catalogue_public_for_pub_and_lab_for_pub_internal():
    code = " ".join(_code(SQL2).split())
    assert "INSERT INTO metadata.table_catalog" in code and "WHERE n.nspname IN ('pub', 'pub_internal') AND c.relkind = 'r'" in code
    assert "CASE n.nspname WHEN 'pub' THEN 'public' ELSE 'lab' END" in code
    assert "CHECK (sensitivity IN ('public', 'lab'))" in " ".join(_code(SQL1).split())
    assert "table_catalog" in " ".join(_code(SQL3).split())                      # the preconditions list it among the tables that must exist


def test_the_build_definitions_have_a_table_the_api_may_read_and_nobody_may_write_through_the_api():
    assert "CREATE TABLE IF NOT EXISTS metadata.build_definition" in SQL1
    for api in ("pub_api_ro", "pub_api_internal"):
        assert "metadata.build_definition" in GRANTS["roles"][api]["select"]


def test_no_password_is_written_anywhere_in_the_migrations_or_the_declaration():
    for text in (SQL1, SQL2, SQL3, (PUB / "grants.yml").read_text(encoding="utf-8")):
        assert not re.search(r"(?i)password +'", _code(text))
        assert not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD", text)


def test_the_tenancy_seam_has_row_level_security_forced_on_and_one_policy_that_allows_everything_today():
    code = _code(SQL1)
    assert "ALTER TABLE tenancy.tenant ENABLE ROW LEVEL SECURITY;" in code and "ALTER TABLE tenancy.tenant FORCE ROW LEVEL SECURITY;" in code
    assert code.count("CREATE POLICY") == 1 and "USING (true) WITH CHECK (true)" in code


def test_the_access_log_is_insert_only_for_the_gate_and_has_no_sequence_to_grant():
    spec = GRANTS["roles"]
    assert spec["pub_log_w"] == {"login": True, "usage": ["metadata"], "insert": ["metadata.access_log"]}
    assert spec["pub_log_r"]["select"] == ["metadata.access_log"] and "insert" not in spec["pub_log_r"]
    assert "metadata.access_log" not in spec["pub_api_ro"]["select"] and "metadata.access_log" not in spec["pub_api_internal"]["select"]
    assert "gen_random_uuid()" in SQL1 and "serial" not in _code(SQL1).lower()


def test_only_select_insert_usage_and_connect_are_ever_granted_and_never_to_public():
    grants = re.findall(r"GRANT +([A-Z]+) +ON +[^;]*? +TO +([a-z_, ]+);", _code(SQL3))
    assert grants and {g[0] for g in grants} <= {"SELECT", "INSERT", "USAGE", "CONNECT"}
    assert all("public" not in g[1].lower().split(", ") for g in grants)
    assert "REVOKE ALL ON SCHEMA public FROM PUBLIC;" in _code(SQL3)         # a restored copy does not carry this one; re-applying 003 closes it


def test_the_declaration_refuses_any_privilege_but_select_and_insert_and_any_schema_of_the_development_database_and_any_member_access_to_pub_internal():
    cases = {
        "update.yml": lambda s: s["roles"]["pub_api_ro"].__setitem__("update", ["pub.station"]),
        "delete.yml": lambda s: s["roles"]["pub_api_ro"].__setitem__("delete", ["pub.station"]),
        "truncate.yml": lambda s: s["roles"]["pub_api_ro"].__setitem__("truncate", ["pub.station"]),
        "schema.yml": lambda s: s["roles"]["pub_api_ro"]["select"].append("validation.station_key_map"),
        "log.yml": lambda s: s["roles"]["pub_api_ro"]["select"].append("metadata.access_log"),
        "member_internal_table.yml": lambda s: s["roles"]["pub_api_ro"]["select"].append("pub_internal.station_internal"),
        "member_internal_usage.yml": lambda s: s["roles"]["pub_api_ro"]["usage"].append("pub_internal"),
        "logger_internal_usage.yml": lambda s: s["roles"]["pub_log_w"]["usage"].append("pub_internal"),
        "writer_update.yml": lambda s: s["roles"]["pub_scenario_w"].__setitem__("update", {"scenario.scenario_run": ["display_name", "status", "updated_at", "error"]}),
        "runner_spec_update.yml": lambda s: s["roles"]["pub_scenario_runner"]["update"]["scenario.scenario_run"].append("spec_json"),
        "runner_insert.yml": lambda s: s["roles"]["pub_scenario_runner"].__setitem__("insert", ["scenario.scenario_run"]),
    }
    for name, mutate in cases.items():
        spec = copy.deepcopy(GRANTS)
        mutate(spec)
        with pytest.raises(AssertionError):
            end_state(spec)
            pytest.fail(name)


def test_the_closing_assertions_read_the_privileges_back_for_each_service_role_and_the_absent_schemas():
    code = _code(SQL3)
    for role in ("pub_api_ro", "pub_api_internal", "pub_log_w", "pub_log_r"):
        assert f"PERFORM pg_temp.pub_assert_role('{role}'" in code
    for fragment in ("UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER", "tenancy", "has_schema_privilege(r, nspname, 'CREATE')"):
        assert fragment in code
    for s in GRANTS["absent_schemas"]:
        assert f"'{s}'" in code


def test_the_apply_tool_serves_only_a_container_named_pgdt_pub_and_orders_the_versions(monkeypatch):
    for name in ("pgdt-db", "frozen_baseline", "something_else"):
        monkeypatch.setenv("DT_PUB_CONTAINER", name)
        with pytest.raises(SystemExit):
            apply_pub.container()
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    assert apply_pub.container() == "pgdt_pub_rehearsal"
    assert [apply_pub.version_of(p) for p in apply_pub.files()] == ["pub_001", "pub_002", "pub_003", "pub_004", "pub_005", "pub_006", "pub_007", "pub_008", "pub_009", "pub_010", "pub_011", "pub_012", "pub_202612152201",
                                                                      "pub_202612152230", "pub_202612181611", "pub_202612211300", "pub_202612211600",
                                                                      "pub_202612212000", "pub_202612212359", "pub_202612221200", "pub_202612221500", "pub_202612221801", "pub_202612222000",
                                                                      "pub_202612222201", "pub_202612222300", "pub_202612230100", "pub_202612230200",
                                                                      "pub_202612230300", "pub_202612230400", "pub_202612230500", "pub_202612230600",
                                                                      "pub_202612230800", "pub_202612230900", "pub_202612231301", "pub_202612231500",
                                                                      "pub_202612231700", "pub_202612231900", "pub_202612232100", "pub_202612232330",
                                                                      "pub_202612241500", "pub_202612241700", "pub_202612242100", "pub_202612242112",
                                                                      "pub_202612242301", "pub_202612251200"]


def test_the_library_applies_lists_and_validates_nothing_flyway_does():
    # #553 retired --apply; #876 retired --status and --verify: Flyway's migrate, info and validate (db/flyway/migrate.py --target pub)
    assert not any(hasattr(apply_pub, n) for n in ("main", "migration_input"))
    assert "__main__" not in pathlib.Path(apply_pub.__file__).read_text(encoding="utf-8")


def test_the_history_reader_returns_flyways_successful_rows_in_order_the_baseline_included(monkeypatch):
    # #2011: Flyway's history is the one record; the BASELINE row has no checksum, which the reader coalesces so the row is not lost to a null
    seen = []
    answers = iter(["t\n", "011|BASELINE|\n202612152201|SQL|-1234\n"])
    monkeypatch.setattr(apply_pub, "psql", lambda name, sql, **k: seen.append((sql, k)) or next(answers))
    assert apply_pub.history("pgdt_pub", read_only=True) == ["011|BASELINE|", "202612152201|SQL|-1234"]
    assert seen[1][0] == apply_pub.HISTORY_SQL and "coalesce(checksum::text, '')" in seen[1][0] and "WHERE success ORDER BY installed_rank" in seen[1][0]
    assert all(k == {"read_only": True} for _, k in seen) and "flyway_schema_history" in seen[0][0]
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: "f\n")                       # a database Flyway has not baselined records nothing
    assert apply_pub.history("pgdt_pub") == []


def test_psql_runs_stdin_in_one_transaction_only_when_asked(monkeypatch):
    seen = []

    class Done:
        returncode, stdout, stderr = 0, b"", b""

    monkeypatch.setattr(apply_pub.subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw)) or Done())
    apply_pub.psql("c", data=b"x", single_transaction=True)
    cmd = seen[0][0]
    assert "-1" in cmd and cmd[cmd.index("-f") + 1] == "-" and seen[0][1]["input"] == b"x"
    apply_pub.psql("c", sql="select 1")
    assert "-1" not in seen[1][0] and "-c" in seen[1][0]


def test_the_key_numbers_are_flattened_without_provenance_and_compared_by_value():
    flat = rc.flatten({"_provenance": {"a": 1}, "stations": {"headline": 5968, "ratio": 0.28}, "label": "x"})
    assert flat == {"stations.headline": 5968, "stations.ratio": 0.28, "label": "x"}
    assert rc.compare(flat, {"stations.headline": "5968", "stations.ratio": "0.28", "label": "x"}) == ([], [], [])
    assert rc.compare(flat, {"stations.headline": "5964", "label": "x", "other": "1"}) == (["stations.ratio"], ["stations.headline"], ["other"])


def test_the_real_key_numbers_file_flattens_to_numbers_that_include_the_published_headline():
    import json
    flat = rc.flatten(json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8")))
    assert flat["stations.headline"] == 5968 and len(flat) > 20


def test_the_run_id_reaches_the_database_as_a_psql_variable_and_never_inside_the_sql_text(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append((cmd, kw))
        return b""

    monkeypatch.setattr(rc, "run", fake_run)
    hostile = "r1'; DROP TABLE pub.station; --"
    rc.psql_in("c", "SELECT key FROM pub.key_number WHERE run_id = :'run'", variables={"run": hostile})
    cmd, kw = seen[0]
    assert cmd[cmd.index("-v", cmd.index("ON_ERROR_STOP=1")) + 1] == f"run={hostile}"
    assert b"DROP" not in kw["input"] and kw["input"] == b"SELECT key FROM pub.key_number WHERE run_id = :'run'"
    assert cmd[-2:] == ["-f", "-"]


def test_the_restore_check_throwaway_uses_a_password_and_dumps_every_schema_of_the_content():
    text = (PUB / "restore_check.py").read_text(encoding="utf-8")
    assert "POSTGRES_HOST_AUTH_METHOD" not in text
    assert "POSTGRES_PASSWORD=" in text and "secrets.token_hex" in text
    for schema in ("pub", "pub_internal", "metadata", "tenancy"):
        assert f'"-n", "{schema}"' in text


def test_the_compose_service_is_behind_a_profile_loopback_only_with_its_own_external_volume_and_the_development_service_is_untouched():
    c = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    pub, dev = c["services"]["pgdt_pub"], c["services"]["db"]
    assert pub["profiles"] == ["pub"] and pub["container_name"] == "pgdt_pub"
    assert all(p.startswith("127.0.0.1:") for p in pub["ports"])
    assert pub["volumes"] == ["pgdt_pub_data:/var/lib/postgresql/data"]
    assert c["volumes"]["pgdt_pub_data"]["external"] is True and c["volumes"]["pgdt-db-data"]["external"] is True
    assert pub["environment"]["POSTGRES_DB"] == "pgdt_pub" and "PGDT_PUB_PASSWORD" in pub["environment"]["POSTGRES_PASSWORD"]
    assert dev["container_name"].startswith("${PGDT_DB_CONTAINER_NAME:?") and dev["ports"] == ["127.0.0.1:5432:5432"] and "profiles" not in dev       # loopback since #281; the publication service did not move it


def test_004_adds_only_the_primary_voltage_column_and_two_prefix_indexes_to_pub_station_and_changes_no_grant():
    code = _code(SQL4)
    assert re.findall(r"(?im)^ *(ALTER TABLE|CREATE INDEX|CREATE TABLE|GRANT|REVOKE|DROP)\b[^;]*", code) == [
        "ALTER TABLE", "CREATE INDEX", "CREATE INDEX"]                                     # nothing else changes, in particular no grant
    assert "ALTER TABLE pub.station ADD COLUMN primary_kv integer" in code and "pub_internal" not in code
    for column in ("name", "station_key"):
        assert f"(run_id, {column} text_pattern_ops)" in code                              # LIKE 'prefix%' uses the index whatever the collation


def test_010_adds_only_the_municipality_code_column_to_pub_station_with_its_form_and_changes_no_grant():
    code = _code(SQL10)
    assert re.findall(r"(?im)^ *(ALTER TABLE|CREATE INDEX|CREATE TABLE|GRANT|REVOKE|DROP|INSERT|UPDATE|DELETE)\b[^;]*", code) == ["ALTER TABLE"]     # no grant, no row written
    assert "ALTER TABLE pub.station ADD COLUMN municipality_code text" in code and "DEFAULT" not in code.split("ALTER TABLE", 1)[1].split(";", 1)[0]
    assert "CHECK (municipality_code ~ '^[0-9]{5}$')" in code and "CHECK (municipality_code IS NULL OR municipality IS NOT NULL)" in code
    assert "pub_internal" not in code and "has_column_privilege('pub_api_ro', 'pub.station', 'municipality_code', 'SELECT')" in code


def test_005_only_replaces_the_reason_check_of_the_headroom_flags_with_the_same_words_and_no_covariates_and_changes_no_grant():
    code = _code(SQL5)
    assert re.findall(r"(?im)^ *(ALTER TABLE|CREATE INDEX|CREATE TABLE|GRANT|REVOKE|DROP)\b[^;]*", code) == ["ALTER TABLE", "ALTER TABLE"]
    assert "DROP CONSTRAINT headroom_flags_reason_check" in code and "ADD CONSTRAINT headroom_flags_reason_check" in code
    old = set(re.search(r"reason\s+text CHECK \(reason IN \(([^)]*)\)", _code(SQL2)).group(1).replace("'", "").replace(" ", "").split(","))
    new = set(re.search(r"CHECK \(reason IN \(([^)]*)\)", code.split("ADD CONSTRAINT")[1]).group(1).replace("'", "").replace(" ", "").split(","))
    assert new == old | {"no-covariates"} and len(old) == 4
    assert "pub_internal.headroom_flags" in code and "pub." not in code.replace("pub_internal.", "").replace("pub_owner", "").replace("pgdt_pub", "")     # only the internal table is touched


def test_006_moves_exactly_the_two_headroom_tables_to_pub_and_grants_the_member_role_exactly_those_two():
    code = _code(SQL6)
    assert re.findall(r"(?im)^ *ALTER TABLE ([a-z_.]+) +SET SCHEMA ([a-z_]+);", code) == [("pub_internal.headroom_load", "pub"), ("pub_internal.headroom_flags", "pub")]
    assert sorted(MOVED) == ["headroom_flags", "headroom_load"] and GRANTS["moved"]["version"] == "pub_006" and "0038" in GRANTS["moved"]["decision"]
    assert re.findall(r"(?im)^ *(GRANT|REVOKE) .*", code) == ["GRANT"] and "GRANT SELECT ON pub.headroom_load, pub.headroom_flags TO pub_api_ro;" in code
    assert "pub_internal" not in re.findall(r"GRANT USAGE[^;]*", code).__str__()                # no schema privilege is granted by 006
    assert "SET ROLE pub_owner;" in code and "RESET ROLE;" in code
    assert not re.search(r"(?im)^ *(DROP|DELETE|TRUNCATE|INSERT)\b", code)      # nothing is dropped, deleted or written but the catalogue row update


def test_the_end_state_lists_of_006_are_what_grants_yml_resolves_to_for_both_api_roles():
    _, _, resolved = end_state()
    code = " ".join(_code(SQL6).split())
    for role in ("pub_api_ro", "pub_api_internal"):
        listed = re.search(r"has_any_column_privilege[(]'" + role + r"', c.oid, 'SELECT'[)].*?unnest[(]ARRAY\[(.*?)\]::text", code).group(1)
        assert re.findall(r"'([a-z_.]+)'", listed) == [r for r in resolved[role]["select"] if r.split(".")[-1] not in ADDED and r.split(".")[-1] not in ADDED_METADATA], role       # tables added after 006 (the lenses, pub_009; the check-results check-result table, pub_011) are not in its list
    assert set(f"pub.{t}" for t in MOVED) <= set(resolved["pub_api_ro"]["select"])
    assert not [r for r in resolved["pub_api_ro"]["select"] if r.startswith("pub_internal.")]


def test_006_reclassifies_the_two_tables_as_public_and_cites_the_decision():
    code = " ".join(_code(SQL6).split())
    assert "SET schema_name = 'pub', sensitivity = 'public'" in code and "source = 'migrate_pub_006'" in code
    assert "WHERE schema_name = 'pub_internal' AND table_name IN ('headroom_load', 'headroom_flags')" in code
    assert "decision 0038 point 2" in code


def test_006_moved_tables_carry_no_column_of_the_validation_tier_and_006_asserts_it():
    for t in MOVED:
        cols = set(_columns(SQL2, "pub_internal", t))
        assert not cols & T1_DERIVED_COLUMNS, (t, cols)
        assert not {"rank_eligible_member", "rank_eligible_strict", "member_reason"} & cols, (t, cols)
    code = " ".join(_code(SQL6).split())
    for col in sorted(T1_DERIVED_COLUMNS):
        assert f"'{col}'" in code, col
    assert "has_schema_privilege('pub_api_ro', 'pub_internal', 'USAGE')" in code


def test_no_var_holds_the_pub_targets_year_and_the_stop_tests_read_it_from_the_build_record():
    """A build is of its run's fiscal year, recorded in metadata.build_info (#1924): the pub target has no year var, and every stop test of
    dbt/tests/pub_build/ that holds a series to the year's length reads it through pub_run_fiscal_year. The loaders of hourly_export place
    fiscal_calendar_file first."""
    from dt.core import fiscal_calendar

    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pub_target"]
    assert "fiscal_year" not in project
    assert (REPO / "dbt" / project["fiscal_calendar_file"]).resolve() == pathlib.Path(fiscal_calendar.__file__).resolve()
    for path in (REPO / "dbt" / "tests" / "pub_build").glob("*.sql"):
        text = path.read_text(encoding="utf-8")
        assert "pub.fiscal_year" not in text and "pub_target').fiscal_year" not in text, path.name
        if "fiscal_year_hours(" in text:
            assert "fiscal_year_hours(pub_run_fiscal_year(" in text, path.name


def test_every_pub_build_models_grants_are_the_ones_grants_yml_gives_its_table():
    """dbt's pub target builds pgdt_pub's read models (dbt/models/pub_build/, #1439): each model that writes pgdt_pub declares the grants of its table,
    equal to grants.yml's (pub.* to both API roles), and grants.yml stays the one declaration of the database's privileges; the build role writes the
    tables the models build and no other, the series among them (pub_station_series, #1613). A model of pub_internal
    (pub_target.internal_schema) declares none: the scenario runner reads its table by column (grants.yml), which a model's grants cannot express, or
    the internal API role alone reads it by the schema-wide grant of the migrations."""
    _, _, out = end_state()
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["pub_target"]
    built = {}
    for path in sorted((REPO / "dbt" / "models" / "pub_build").glob("*.yml")):
        for m in yaml.safe_load(path.read_text(encoding="utf-8"))["models"]:
            sql = next(p for p in (path.parent / f"{m['name']}.sql", path.parent / f"{m['name']}.py") if p.exists()).read_text(encoding="utf-8")
            config = m.get("config") or {}
            if "database='memory'" in sql:
                assert not config.get("grants"), m["name"]                          # a stage of the in-memory catalog reaches no database
                continue
            alias = re.search(r"alias='([a-z_]+)'", sql)
            assert alias and "schema=" not in sql and config.get("schema") in (None, project["internal_schema"], project["metadata_schema"]), m["name"]
            table = f"{config.get('schema', project['schema'])}.{alias[1]}"
            readers = sorted(r for r, spec in out.items() if table in spec["select"] and r != project["login"])
            if config.get("schema") == project["internal_schema"]:
                assert "grants" not in config and (("pub_scenario_runner" in readers and table in out["pub_scenario_runner"]["columns"])
                                                   or readers == ["pub_api_internal"]), m["name"]   # pub_internal.*: station_rank_strict (#1598), finding (#1605)
            else:
                assert {k: sorted(v) for k, v in config["grants"].items()} == {"select": readers}, m["name"]
            built[table] = m["name"]
    written = set(out[project["login"]]["insert"]) | set(GRANTS["roles"][project["login"]].get("update", {}))
    assert built and set(built) == written == {t for t in out[project["login"]]["select"] if t.split(".")[0] in ("pub", "pub_internal")} | {
        "metadata.build_definition", "metadata.build_info"}
    assert built["metadata.build_definition"] == "pub_build_definition" and built["pub.station_series"] == "pub_station_series"
    assert built["metadata.build_info"] == "pub_build_info"                                         # the record, no longer a loader's
