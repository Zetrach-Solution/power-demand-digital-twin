"""The shared role list (governance/role_probes.py) states decision 0003 and nothing else.

Both checkers read this list, the superuser side and the agent's own session,
so a mistake here would be asserted twice. These tests pin it to the decision.
"""
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
from role_probes import (  # noqa: E402
    DIRECT_HOLDERS,
    DIRECT_READS,
    ENGINE,
    ENGINE_PRESENT_SQL,
    EST,
    ESTIMATES,
    EXTRACT_READS,
    GATES,
    GRID_PROBES,
    INGEST_STRAY_SEQUENCES_SQL,
    KEY_NUMBERS_READS,
    LAYERS,
    OPS_RO,
    PLAT,
    PROBE,
    PROBES,
    PROJECTION,
    READS,
    VERIFY_RO,
    needs,
    stray_writes_sql,
)

# the schema may be a quoted identifier: the engine's probes compose the estimates schema with psycopg.sql
_WRITE = re.compile(r"^\s*(INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE)\s+\"?([a-z_]+)\"?\.([a-z_]+)", re.I)
RUN_LOGS = ("lab_data.run_registration", "lab_data.run_input")         # retired with decision 0082 point 2: read, never written
REGISTRY = (*RUN_LOGS, "lab_data.champion")


def _probes(role, expect):
    return [sql for _, e, sql in PROBES[role] if e == expect]


def test_estimation_reads_validation_truth():
    assert any("validation." in sql for sql in _probes(EST, "ok") if sql.lstrip().startswith("SELECT"))


def test_no_estimation_probe_expects_a_validation_read_refused():
    assert not [sql for sql in _probes(EST, "denied")
                if sql.lstrip().startswith("SELECT") and "validation." in sql]


def test_every_estimation_write_allowed_is_inside_exp_estimation():
    # decision 0082 point 2 retired the one exception, appending run registrations (migrate_202612242113)
    for sql in _probes(EST, "ok"):
        m = _WRITE.match(sql)
        assert not m or m.group(2) == "exp_estimation", sql


def test_estimation_writes_nothing_outside_exp_estimation_and_the_retired_appends_wait_for_one_gate():
    denied = _probes(EST, "denied")
    for t in RUN_LOGS:
        assert f"INSERT INTO {t} SELECT * FROM {t} WHERE false;" in denied, t
    pattern, query, why = GATES["registry"]
    assert "obj_description(c.oid, 'pg_class')" in query and "'migrate_202612242113'" in query and "to_regclass" not in query
    assert "migrate_202612242113" in why
    gated = {(role, what) for role in PROBES for what, _, sql in PROBES[role] if needs("registry", sql)}
    assert {role for role, _ in gated} == {EST, ENGINE, PLAT} and all(what.startswith("cannot append") for _, what in gated)
    assert not [sql for role in PROBES for _, e, sql in PROBES[role] if needs("registry", sql) and e != "denied"]


def test_estimation_cannot_rewrite_the_logs_or_promote():
    denied = _probes(EST, "denied")
    for t in RUN_LOGS:
        assert any(sql.startswith(f"UPDATE {t} ") for sql in denied), t
        assert f"DELETE FROM {t} WHERE false;" in denied
    assert any(sql.startswith("INSERT INTO lab_data.champion ") for sql in denied)
    assert any(sql.startswith("UPDATE lab_data.champion ") for sql in denied)


def test_platform_reads_the_run_registry_and_cannot_promote():
    ok = " ".join(_probes(PLAT, "ok"))
    for t in REGISTRY:
        assert f"FROM {t} " in ok, t
    assert any(sql.startswith("INSERT INTO lab_data.champion ") for sql in _probes(PLAT, "denied"))


def test_the_stray_write_query_exempts_nothing():
    for role in (EST, PLAT):
        sql = stray_writes_sql(role)
        assert "has_any_column_privilege" in sql and "<> ALL(" not in sql and "lab_data.run_" not in sql
        assert "CASE WHEN has_any_column_privilege('" + role + "', c.oid, 'INSERT') THEN 'INSERT' END," in sql


def test_estimation_is_refused_writes_to_the_estimate_and_outside_its_schema():
    schemas = {_WRITE.match(sql).group(2) for sql in _probes(EST, "denied") if _WRITE.match(sql)}
    assert {"lab_data", "validation", "public_data", "staging"} <= schemas
    assert "DELETE FROM lab_data.estimated_demand WHERE false;" in _probes(EST, "denied")


def test_both_roles_read_the_grid_and_neither_writes_it():
    for role in (EST, PLAT):
        ok = [sql for _, e, sql in PROBES[role] if e == "ok" and needs("grid", sql)]
        denied = [sql for _, e, sql in PROBES[role] if e == "denied" and needs("grid", sql)]
        assert any("grid.cell_500m" in sql for sql in ok), role
        assert any("grid.crosswalk_substation" in sql for sql in ok), role
        assert any(sql.startswith("DELETE FROM grid.cell_500m") for sql in denied), role
        assert any(sql.startswith("DELETE FROM grid.crosswalk_substation") for sql in denied), role


def test_a_grid_probe_never_selects_star():
    # after an h3-pg rollback SELECT * on grid.cell_500m fails outright (db/Dockerfile)
    assert GRID_PROBES and not [sql for _, _, sql in GRID_PROBES if "SELECT *" in sql.upper()]


# ---- pgdt_engine, the published estimate's login (db/migrate_080) ----------------------------------------------------------------------

ENGINE_WRITES = {f"{ESTIMATES}.{t}" for t in ("estimated_demand", "estimation_run")}
Q = f'"{ESTIMATES}"'                                                 # the estimates schema as the engine's probes write it


def test_the_engine_reads_an_input_and_writes_the_estimate_but_no_registration():
    ok = _probes(ENGINE, "ok")
    assert any(sql.startswith("SELECT") and ("canonical." in sql or "public_data." in sql) for sql in ok)
    assert f"SELECT count(*) FROM (SELECT 1 FROM {Q}.substation_master LIMIT 1) s;" in ok
    assert f"DELETE FROM {Q}.estimated_demand WHERE false;" in ok
    assert f"INSERT INTO {Q}.estimated_demand SELECT * FROM {Q}.estimated_demand WHERE false;" in ok
    assert f"INSERT INTO {Q}.run_registration SELECT * FROM {Q}.run_registration WHERE false;" in _probes(ENGINE, "denied")   # migrate_202612242113
    assert f"UPDATE {Q}.estimation_run SET notes = notes WHERE false;" in ok
    for sql in ok:                                                   # every write it may make is one of migrate_080's two left
        m = _WRITE.match(sql)
        if m:
            assert f"{m.group(2)}.{m.group(3)}" in ENGINE_WRITES, sql


def test_the_engine_is_refused_canonical_public_data_ddl_and_a_comment():
    denied = _probes(ENGINE, "denied")
    schemas = {_WRITE.match(sql).group(2) for sql in denied if _WRITE.match(sql)}
    assert {"canonical", "public_data"} <= schemas
    assert any(sql.startswith("INSERT INTO canonical.") for sql in denied)
    assert any(sql.startswith("INSERT INTO public_data.") for sql in denied)
    assert f"CREATE TABLE {Q}.{PROBE}(x int);" in denied
    assert f"COMMENT ON TABLE {Q}.estimated_demand IS 'probe';" in denied
    assert f"INSERT INTO {Q}.champion SELECT * FROM {Q}.champion WHERE false;" in denied
    assert any(sql.startswith("SELECT") and "validation." in sql for sql in denied)       # the answer key is closed to it (migrate_080)


def test_the_engine_joins_no_layer_writes_no_append_and_its_probes_need_the_role():
    assert ENGINE not in LAYERS                                                 # decision 0065 point 4; its writes are its own grants
    assert READS[ENGINE] == (ESTIMATES, "validation")                           # its two row-secured tables, and TEPCO's truth (migrate_202612181410)
    assert ENGINE_PRESENT_SQL == "SELECT to_regrole('pgdt_engine') IS NOT NULL"
    assert not [sql for _, _, sql in PROBES[ENGINE] if needs("grid", sql)]


def test_the_engine_reads_tepcos_truth_through_the_view_and_no_other_truth():
    """#479 slice 1: the calibration step reads TEPCO's banks and the TEPCO-only view; the bridge and the whole answer key are refused."""
    ok, denied = _probes(ENGINE, "ok"), _probes(ENGINE, "denied")
    assert "SELECT count(*) FROM (SELECT 1 FROM validation.tepco_bank_fy2024_full LIMIT 1) s;" in ok
    assert "SELECT count(*) FROM (SELECT 1 FROM validation.v_tepco_truth_key LIMIT 1) s;" in ok
    assert "SELECT 1 FROM validation.station_key_map LIMIT 1;" in denied
    assert "SELECT count(*) FROM (SELECT 1 FROM validation.flow_lt_truth LIMIT 1) s;" in denied   # the whole answer key (#1249)
    assert not [sql for sql in ok if "validation.station_key_map" in sql]
    assert not [sql for role in PROBES for _, _, sql in PROBES[role] if "proprietary." in sql]
    # migrate_202612181410 grants both reads: they, and no other probe of any role, wait for it (check_role_grants.skip_reason)
    assert [sql for sql in ok if needs("calib", sql)] == [s for s in ok if "tepco_bank_fy2024_full" in s or "v_tepco_truth_key" in s]
    assert len([sql for sql in ok if needs("calib", sql)]) == 2
    assert not [sql for role in PROBES for _, _, sql in PROBES[role] if needs("calib", sql) and (role != ENGINE or sql not in ok)]


def test_the_direct_holders_are_the_five_of_their_decisions_and_join_no_layer():
    assert set(DIRECT_HOLDERS) == {ENGINE, EST, PROJECTION, "pgdt_migrator", "postgres"}
    assert not set(DIRECT_HOLDERS) & set(LAYERS)                                # a login is a layer member or a holder, never both
    assert DIRECT_READS == {PROJECTION: "pgdt_read"}                            # the projection inherits the read layer, for its reads alone
    assert set(DIRECT_READS) <= set(DIRECT_HOLDERS) and set(DIRECT_READS.values()) <= set(LAYERS.values())


# ---- pgdt_projection, the canonical projection's login (db/migrate_202612181600, decision 0083) -------------------------------------------

PROJECTION_WRITES = {"canonical.demand", "canonical.node", "validation.station_key_map", f"{ESTIMATES}.estimation_run"}


def test_the_projection_writes_its_relations_and_is_refused_the_rest():
    ok, denied = _probes(PROJECTION, "ok"), _probes(PROJECTION, "denied")
    assert "DELETE FROM canonical.demand WHERE false;" in ok
    assert f"UPDATE {Q}.estimation_run SET t2_capture_pct = t2_capture_pct WHERE false;" in ok
    assert f"UPDATE {Q}.estimation_run SET run_id = run_id WHERE false;" in denied
    assert "DELETE FROM public_data.area_demand_by_voltage WHERE false;" in denied
    assert f"DELETE FROM {Q}.estimated_demand WHERE false;" in denied
    assert f"CREATE TABLE canonical.{PROBE}(x int);" in denied
    for sql in ok:
        m = _WRITE.match(sql)
        assert m and f"{m.group(2)}.{m.group(3)}" in PROJECTION_WRITES, sql


def test_the_platform_no_longer_writes_the_projection_and_still_appends_to_the_audit_trail():
    ok, denied = _probes(PLAT, "ok"), _probes(PLAT, "denied")
    assert "DELETE FROM canonical.demand WHERE false;" in denied
    assert "UPDATE lab_data.estimation_run SET t2_capture_pct = t2_capture_pct WHERE false;" in denied
    assert not [sql for sql in ok if "canonical.demand" in sql or "station_key_map" in sql or "t2_capture_pct" in sql]
    assert "INSERT INTO canonical.correction_log SELECT * FROM canonical.correction_log WHERE false;" in ok


def test_the_projections_probes_wait_for_its_role_through_one_gate():
    pattern, query, why = GATES["projection"]
    assert query == "SELECT to_regrole('pgdt_projection') IS NOT NULL" and "migrate_202612181600" in why
    assert needs("projection", 'SET ROLE "pgdt_projection"; DELETE FROM canonical.demand WHERE false;')
    assert not [sql for role in PROBES for _, _, sql in PROBES[role] if needs("projection", sql)]     # the raw probes: the agent side never skips


# ---- pgdt_ops_ro, the read layer's docker exec login (db/migrate_202612181620, #479 slice 3) -------------------------------------------------

_EXTRACT_REL = re.compile(rf"\b((?:{ESTIMATES}|public_data|canonical|metadata|validation|grid|proprietary)\.[a-z_][a-z0-9_]*)\b")   # test_migrate_080._REL


def test_the_read_login_joins_pgdt_read_and_its_probes_wait_for_it():
    assert LAYERS[OPS_RO] == "pgdt_read" and OPS_RO not in DIRECT_HOLDERS
    pattern, query, why = GATES["ops"]
    assert query == f"SELECT to_regrole('{OPS_RO}') IS NOT NULL" and "migrate_202612181620" in why
    assert needs("ops", f'SET ROLE "{OPS_RO}"; SELECT 1;') and not [sql for role in PROBES for _, _, sql in PROBES[role] if needs("ops", sql)]


def test_the_read_login_reads_each_extract_relation_and_writes_nothing():
    db_pub = pathlib.Path(__file__).resolve().parents[2] / "db" / "pub"
    read = set()
    for path in [db_pub / "build_values.sql", *sorted(db_pub.glob("*_input.sql"))]:
        read |= set(_EXTRACT_REL.findall("\n".join(re.sub(r"--.*$", "", line) for line in path.read_text(encoding="utf-8").splitlines())))
    assert len(read) == 9 and set(EXTRACT_READS) == read
    ok, denied = _probes(OPS_RO, "ok"), _probes(OPS_RO, "denied")
    for rel in EXTRACT_READS:
        assert f"SELECT count(*) FROM (SELECT 1 FROM {rel} LIMIT 1) s;" in ok, rel
    assert f"SELECT count(*) FROM (SELECT 1 FROM {Q}.substation_master LIMIT 1) s;" in ok
    assert not [sql for sql in ok if _WRITE.match(sql)]
    assert {_WRITE.match(sql).group(2) for sql in denied} == {"public_data", "canonical"}
    [read_only] = [sql for what, _, sql in PROBES[OPS_RO] if what == "its session is read-only"]
    assert "'default_transaction_read_only=on' = ANY(rolconfig)" in read_only and read_only.startswith("SELECT 1 / count(*) ")


def test_the_read_login_reads_what_the_published_figures_generator_reads_as_its_lineage_names_it():
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "orchestration"))
    import pgdt_loaders
    reads = pgdt_loaders.SCRIPTS["dt/publish/gen_key_numbers.py"].reads
    warehouse = {pgdt_loaders.asset_name(t) for t in reads if not pgdt_loaders.PUB_TABLE.fullmatch(t)}   # pgdt_pub's are pub_api_ro's
    assert len(KEY_NUMBERS_READS) == len(set(KEY_NUMBERS_READS)) and set(KEY_NUMBERS_READS) == warehouse
    ok = _probes(OPS_RO, "ok")
    for rel in KEY_NUMBERS_READS:
        assert (f"reads {rel}, which the published-figures generator reads", "ok", f"SELECT count(*) FROM (SELECT 1 FROM {rel} LIMIT 1) s;") in PROBES[OPS_RO], rel
    assert not [sql for sql in ok if _WRITE.match(sql)]


# ---- pgdt_verify_ro, the nightly tests' read login (db/migrate_202612241900, #1973) ------------------------------------------------------


def test_the_nightly_login_and_its_layer_are_the_role_and_the_membership_its_migration_creates():
    text = (pathlib.Path(__file__).resolve().parents[2] / "db" / "migrate_202612241900_verify_ro_role.sql").read_text(encoding="utf-8")
    [(layer, role)] = re.findall(r"^GRANT (\w+) TO (\w+) WITH INHERIT TRUE, SET TRUE;$", text, re.M)   # its one membership
    assert re.search(rf"^\s+CREATE ROLE {role} LOGIN ", text, re.M)
    assert (VERIFY_RO, LAYERS[VERIFY_RO]) == (role, layer)
    assert VERIFY_RO not in DIRECT_HOLDERS


def test_the_nightly_logins_probes_wait_for_it_and_are_ops_ros_but_the_extract_reads():
    pattern, query, why = GATES["verify"]
    assert query == f"SELECT to_regrole('{VERIFY_RO}') IS NOT NULL" and "migrate_202612241900" in why
    assert needs("verify", f'SET ROLE "{VERIFY_RO}"; SELECT 1;') and not [sql for role in PROBES for _, _, sql in PROBES[role] if needs("verify", sql)]
    assert [what for what, _, _ in PROBES[VERIFY_RO]] == ["reads the register through the read layer's policy", "cannot write public_data",
                                                          "cannot write canonical", "its session is read-only"]
    assert all(p in PROBES[OPS_RO] for p in PROBES[VERIFY_RO])
    assert {_WRITE.match(sql).group(2) for sql in _probes(VERIFY_RO, "denied")} == {"public_data", "canonical"}


def test_each_decision_a_direct_holder_cites_exists():
    decisions = pathlib.Path(__file__).resolve().parents[2] / "docs" / "decisions"
    for role, why in DIRECT_HOLDERS.items():
        cited = re.findall(r"\b\d{4}\b", why)
        assert cited and why.startswith("decision "), role
        assert all(list(decisions.glob(f"{n}-*.md")) for n in cited), (role, cited)


# ---- pgdt_ingest's sequences (db/migrate_202612242114, #2058) -----------------------------------------------------------------------------

SEQUENCE_PROBES = {"uses no sequence that none of its inserts draws from (decision 0065)",
                   "cannot draw an id of the retired run registration (decision 0082 point 2)"}


def test_the_ingest_layer_has_the_two_sequence_probes_and_neither_draws_one():
    probes = {what: (expect, sql) for what, expect, sql in PROBES[PLAT]}
    assert SEQUENCE_PROBES <= set(probes) and all(probes[w][0] == "ok" and probes[w][1].startswith("SELECT 1 / ") for w in SEQUENCE_PROBES)
    stray = probes["uses no sequence that none of its inserts draws from (decision 0065)"][1]
    retired = probes["cannot draw an id of the retired run registration (decision 0082 point 2)"][1]
    assert stray == f"SELECT 1 / (count(*) = 0)::int FROM ({INGEST_STRAY_SEQUENCES_SQL}) s;"
    for priv in ("USAGE", "UPDATE"):
        assert f"NOT has_sequence_privilege('pgdt_ingest', 'lab_data.run_registration_reg_id_seq', '{priv}')" in retired, priv
    for sql in (INGEST_STRAY_SEQUENCES_SQL, *(sql for role in PROBES for _, _, sql in PROBES[role])):
        assert not re.search(r"\b(nextval|setval|currval)\b", sql, re.I), sql
    # the keep set, as migrate_202612242114 derives it: a column default (pg_attrdef) or an identity (deptype 'i') of a table it may insert into
    for part in ("has_any_column_privilege('pgdt_ingest', t.oid, 'INSERT')", "pg_attrdef", "d.deptype = 'i'", "t.relkind IN ('r', 'p')"):
        assert part in INGEST_STRAY_SEQUENCES_SQL, part
    for schema in ("canonical", "lab_data", "public_data", "metadata", "raw_data", "validation"):
        assert f"'{schema}'" in INGEST_STRAY_SEQUENCES_SQL, schema


def test_the_two_sequence_probes_and_no_other_wait_for_the_migrations_marker():
    pattern, query, why = GATES["ingest_sequences"]
    gated = {(role, what) for role in PROBES for what, _, sql in PROBES[role] if needs("ingest_sequences", sql)}
    assert gated == {(PLAT, what) for what in SEQUENCE_PROBES}
    assert "obj_description(c.oid, 'pg_class')" in query and "'migrate_202612242114'" in query and "c.relname = 'run_registration_reg_id_seq'" in query
    assert "to_regclass" not in query and query.startswith("SELECT count(*) = 1 FROM pg_catalog.pg_class") and "migrate_202612242114" in why


def test_needs_grid_matches_the_schema_name_only():
    assert needs("grid", "SELECT 1 FROM grid.cell_500m")
    assert not needs("grid", "SELECT 1 FROM lab_data.run_registration")
    assert not needs("grid", "SELECT 1 FROM subgrid.t")
