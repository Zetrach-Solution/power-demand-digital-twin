"""The publication tools bind their run ids and names (#345, slice 4 of docs/proposals/2026-12-15_db_client_psycopg.md, first part): level 1 of the plan's proof.

For every statement this part converted, the text sent (dt.db.bind, as apply_pub.psql binds) is compared with the text the old code built by
interpolation, for recorded-looking run ids. The old builders are copied below from the code before the change. Where the text changes on purpose,
the test names the change:
- a hand-joined `IN ('a', 'b')` list is now `= ANY('{a,b}')` (make_snapshot's privileges and discovery, restore_drill's table list), and
  load_build_record's committed read-back passes its names as `'{a,b}'::text[]` instead of `ARRAY['a', 'b']::text[]`;
- a table name read from the catalogue is now a quoted identifier, `"pub"."station"` for pub.station (make_snapshot's fingerprints, other-run counts and
  COPY, restore_drill's row count, load_build_record's rollback guard).
Those statements are the ones the pull request lists for the Lead's level-2 and level-3 proof. No database."""
import io
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db" / "pub"))
import apply_pub  # noqa: E402
import archive_pub  # noqa: E402
import hash_fill1 as hf  # noqa: E402
import load_build_record as lbr  # noqa: E402
import make_snapshot as ms  # noqa: E402
import restore_drill as rd  # noqa: E402

from dt.core import seal  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.publish import build_record as br  # noqa: E402

PUB_RUNS = ["grid-0.5.2_fy2024", "fill1.2026-12-01"]
SHA, H64 = "0123456789abcdef0123456789abcdef01234567", "ab" * 32


def quoted(table):
    """schema.table as psycopg's sql.Identifier renders it."""
    return '"' + table.replace(".", '"."') + '"'


def in_list(values):
    return "IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def any_of(values):
    return "= ANY('{" + ",".join(values) + "}')"


class Pub:
    """apply_pub.psql: binds as it does, records each statement and each script, answers from a list."""

    def __init__(self, *answers):
        self.answers, self.sql, self.data = list(answers), [], []

    def __call__(self, name, sql=None, data=None, single_transaction=False, read_only=None, params=None):
        if data is not None:
            self.data.append(data.decode("utf-8"))
            return ""
        self.sql.append(sql if params is None else bind(sql, params))
        return self.answers.pop(0) if self.answers else ""


@pytest.fixture
def pub(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "refuse_if_sealed", lambda run, name=None: None)

    def use(*answers):
        p = Pub(*answers)
        monkeypatch.setattr(apply_pub, "psql", p)
        return p
    return use


# ---- db/pub/hash_fill1.py ------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_fill_1_fingerprints_are_the_old_text(run):
    for table in seal.FILL_1_TABLES:
        row = f"(to_jsonb(t) - '{hf.BUILD_INFO_MOVES}')::text" if table == hf.BUILD_INFO else "t::text"
        assert hf.table_sql(table, run) == (f"SELECT count(*) || chr(9) || coalesce(md5(string_agg(md5({row}), '' ORDER BY md5({row}))), '') FROM {table} t "
                                            f"WHERE t.run_id = '{run}'")
    for table in hf.ROW_LEVEL:
        digest = "md5(t.key || chr(9) || t.value || chr(9) || coalesce(t.unit, ''))" if table == "pub.key_number" else "md5(t::text)"
        assert hf.rows_sql(table, run) == f"SELECT {digest} || chr(9) || t.{hf.ROW_LEVEL[table]} FROM {table} t WHERE t.run_id = '{run}' ORDER BY 1"
    assert hf.build_info_sha_sql(run) == f"SELECT t.{hf.BUILD_INFO_MOVES} FROM {hf.BUILD_INFO} t WHERE t.run_id = '{run}' ORDER BY 1"
    assert hf.key_shas_sql(run) == f"SELECT DISTINCT t.file_sha256 FROM pub.key_number t WHERE t.run_id = '{run}' ORDER BY 1"


# ---- db/pub/make_snapshot.py ---------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_snapshot_statements_are_the_old_text_with_the_table_quoted_and_the_schemas_as_an_array(run, monkeypatch):
    for table, mode in (("pub.station", "run"), ("metadata.table_catalog", "whole")):
        where = f" WHERE t.run_id = '{run}'" if mode == "run" else ""
        old = f"SELECT '{table}' || chr(9) || count(*) || chr(9) || coalesce(md5(string_agg(md5(t::text), '' ORDER BY md5(t::text))), '') FROM {table} t{where}"
        assert ms.fingerprint_sql(table, mode, run) == old.replace(f"FROM {table} t", f"FROM {quoted(table)} t")
    assert ms.seal_sql(run) == (f"SELECT 'seal' || chr(9) || count(*) || chr(9) || coalesce(max(value), '') FROM metadata.build_definition "
                                f"WHERE run_id = '{run}' AND name = '{seal.SEAL_NAME}' AND value = '{run}'")
    assert ms.extra_sql([("pub.station", "run"), ("tenancy.tenant", "none")], run) == f"SELECT 'pub.station' || chr(9) || count(*) FROM {quoted('pub.station')} WHERE run_id <> '{run}';\n"
    schemas = ", ".join(f"'{s}'" for s in ms.SCHEMAS)
    old = ("SELECT 'privileges' || chr(9) || count(*) || chr(9) || coalesce(md5(string_agg(x, ',' ORDER BY x)), '') FROM ("
           "SELECT n.nspname || '.' || c.relname || '|' || pg_get_userbyid(a.grantee) || '|' || a.privilege_type x FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, "
           f"aclexplode(c.relacl) a WHERE n.nspname IN ({schemas}) AND c.relkind IN ('r', 'p', 'v', 'm', 'S') "
           "UNION ALL "
           "SELECT 'schema ' || n.nspname || '|' || pg_get_userbyid(a.grantee) || '|' || a.privilege_type FROM pg_namespace n, "
           f"aclexplode(n.nspacl) a WHERE n.nspname IN ({schemas})) s")
    assert ms.privileges_sql() == old.replace(in_list(ms.SCHEMAS), any_of(ms.SCHEMAS))
    seen = []
    monkeypatch.setattr(ms, "read", lambda name, sql: seen.append(sql) or "pub.station\n")
    ms.discover("pgdt_pub")
    assert seen == [s.replace(in_list(ms.SCHEMAS), any_of(ms.SCHEMAS)) for s in (
        f"SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ({schemas}) AND c.relkind IN ('r', 'p') ORDER BY 1",
        f"SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid WHERE n.nspname IN ({schemas}) "
        "AND c.relkind IN ('r', 'p') AND a.attname = 'run_id' AND NOT a.attisdropped")]


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_snapshot_copy_quotes_the_table_and_binds_the_run(run, monkeypatch, tmp_path):
    cmds = []

    class Proc:
        def __init__(self, cmd, **kw):
            cmds.append(cmd)
            self.stdout, self.stderr, self.returncode = io.BytesIO(b""), io.BytesIO(b""), 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(ms.subprocess, "Popen", Proc)
    ms.dump_rows("pgdt_pub", "pub.station", "run", run, tmp_path / "a.gz")
    ms.dump_rows("pgdt_pub", "metadata.table_catalog", "whole", run, tmp_path / "b.gz")
    assert [c[-1] for c in cmds] == [f"COPY (SELECT * FROM {quoted('pub.station')} WHERE run_id = '{run}') TO STDOUT", f"COPY (SELECT * FROM {quoted('metadata.table_catalog')}) TO STDOUT"]


def test_the_snapshot_schemas_are_the_archives():
    assert ms.SCHEMAS == archive_pub.SCHEMAS


# ---- db/pub/restore_drill.py ---------------------------------------------------------------------------------------------------------------------
def test_the_drill_lists_its_tables_with_an_array_and_counts_a_quoted_table(monkeypatch):
    seen = []
    monkeypatch.setattr(rd, "psql_in", lambda container, sql=None, **kw: seen.append(sql) or "5\n")
    rd.tables("pgdt_pub_drill")
    rd.count("pgdt_pub_drill", "pub.station")
    old = f"SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname {in_list(rd.SCHEMAS)} ORDER BY 1"
    assert seen == [old.replace(in_list(rd.SCHEMAS), any_of(rd.SCHEMAS)), f"SELECT count(*) FROM {quoted('pub.station')}"]


# ---- db/pub/load_build_record.py -----------------------------------------------------------------------------------------------------------------
def old_build_readback(run_id, with_join):
    tab = "chr(9)"
    info = (f"SELECT 'info' || {tab} || concat_ws({tab}, run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info"
            f" WHERE run_id = '{run_id}';\n")
    if with_join:
        definition = (f"SELECT 'definition' || {tab} || concat_ws({tab}, d.name, d.value, coalesce(d.unit, '\\N')) FROM metadata.build_definition d JOIN bd_in USING (name)"
                      f" WHERE d.run_id = '{run_id}' ORDER BY d.name COLLATE \"C\";\n")
    else:
        definition = (f"SELECT 'definition' || {tab} || concat_ws({tab}, name, value, coalesce(unit, '\\N')) FROM metadata.build_definition"
                      f" WHERE run_id = '{run_id}' AND name = ANY(%NAMES%) ORDER BY name COLLATE \"C\";\n")
    return info + definition


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_build_record_load_is_the_old_text(run, pub):
    info = br.info(run, SHA, "national_estimate.3", H64, H64)
    ic = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")
    definitions = [{"name": "long_feeder_stations", "value": "12", "unit": "stations"}, {"name": "note", "value": "it's a test", "unit": None}]
    for commit in (False, True):
        assert lbr.script(run, info, definitions, commit) == (
            "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
            "CREATE TEMP TABLE bd_in (name text PRIMARY KEY, value text, unit text) ON COMMIT DROP;\n"
            "COPY bd_in (name, value, unit) FROM STDIN;\n" + apply_pub.copy_block(definitions, ("name", "value", "unit")) + "\\.\n"
            f"INSERT INTO metadata.build_info ({', '.join(ic)}, built_at) VALUES ("
            + ", ".join("'" + info[c] + "'" for c in ic) + ", now()) ON CONFLICT (run_id) DO NOTHING;\n"
            f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run}', name, value, unit FROM bd_in\n"
            " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
            + old_build_readback(run, with_join=True) + ("COMMIT;\n" if commit else "ROLLBACK;\n"))
    p = pub("", "", "", "pub\tstation\n", "0", "")
    lbr.committed_lines("pgdt_pub", run, definitions)
    lbr.existing_info("pgdt_pub", run)
    lbr.existing_definitions("pgdt_pub", run)
    lbr.main(["--run-id", run, "--rollback"])
    names = "ARRAY['long_feeder_stations', 'note']::text[]"
    assert p.sql[0] == old_build_readback(run, with_join=False).replace("%NAMES%", names).replace(names, "'{long_feeder_stations,note}'::text[]")
    assert p.sql[1:3] == [f"SELECT concat_ws(chr(9), run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info WHERE run_id = '{run}'",
                          f"SELECT concat_ws(chr(9), name, value, coalesce(unit, '{chr(92)}N')) FROM metadata.build_definition WHERE run_id = '{run}' ORDER BY name COLLATE \"C\""]
    assert p.sql[4] == f"SELECT count(*) FROM {quoted('pub.station')} WHERE run_id = '{run}'"
    assert p.data == [f"BEGIN;\nDELETE FROM pub.station_headroom WHERE run_id = '{run}';\nDELETE FROM pub.headroom_load WHERE run_id = '{run}';\n"  # the retired
                      f"DELETE FROM pub.headroom_flags WHERE run_id = '{run}';\n"                                                           # headroom loader's (#1671)
                      f"DELETE FROM pub.station_rank WHERE run_id = '{run}';\nDELETE FROM pub_internal.station_rank_strict WHERE run_id = '{run}';\n"   # the
                      f"DELETE FROM pub.station_typical WHERE run_id = '{run}';\nDELETE FROM pub.station_mean WHERE run_id = '{run}';\n"   # retired series loader's
                      f"DELETE FROM pub.station_series WHERE run_id = '{run}';\n"                                                         # rollback (#1613)
                      f"DELETE FROM pub.lens_frame WHERE run_id = '{run}';\nDELETE FROM pub.lens_unit WHERE run_id = '{run}';\n"   # dbt's (#1609)
                      f"DELETE FROM pub.finding WHERE run_id = '{run}';\nDELETE FROM pub_internal.finding WHERE run_id = '{run}';\n"   # dbt's (#1605)
                      f"DELETE FROM pub.frames WHERE run_id = '{run}';\nDELETE FROM pub.service_area WHERE run_id = '{run}';\n"   # dbt's (#1591, #1580)
                      f"DELETE FROM pub.area WHERE run_id = '{run}';\nDELETE FROM metadata.build_definition WHERE run_id = '{run}';\n"
                      f"DELETE FROM metadata.build_info WHERE run_id = '{run}';\nCOMMIT;\n"]

