"""The publication tools bind their run ids and names (#345, slice 4 of docs/proposals/2026-12-15_db_client_psycopg.md, first part): level 1 of the plan's proof.

For every statement this part converted, the text sent (dt.db.bind, as apply_pub.psql binds) is compared with the text the old code built by
interpolation, for recorded-looking run ids. The old builders are copied below from the code before the change. Where the text changes on purpose,
the test names the change:
- a hand-joined `IN ('a', 'b')` list is now `= ANY('{a,b}')` (make_snapshot's privileges and discovery, restore_drill's table list, load_lens's and
  load_station_primary_kv's rollback), and load_build_record's committed read-back passes its names as `'{a,b}'::text[]` instead of `ARRAY['a', 'b']::text[]`;
- a table name read from the catalogue is now a quoted identifier, `"pub"."station"` for pub.station (make_snapshot's fingerprints, other-run counts and
  COPY, restore_drill's row count, load_build_record's rollback guard).
Those statements are the ones the pull request lists for the Lead's level-2 and level-3 proof. No database."""
import hashlib
import io
import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db" / "pub"))
import apply_pub  # noqa: E402
import archive_pub  # noqa: E402
import hash_fill1 as hf  # noqa: E402
import load_build_record as lbr  # noqa: E402
import load_key_numbers as lkn  # noqa: E402
import load_lens as llens  # noqa: E402
import load_product_text as lpt  # noqa: E402
import load_station_primary_kv as lkv  # noqa: E402
import load_station_roster as roster_loader  # noqa: E402
import make_snapshot as ms  # noqa: E402
import record_legend_scale as rls  # noqa: E402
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


# ---- db/pub/record_legend_scale.py ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_legend_scale_statements_are_the_old_text(run, pub, monkeypatch):
    seen = []
    line = np.zeros(3, dtype="<f2").tobytes().hex()
    list(rls.eligible_series("pgdt_pub", run, chunk=2, reader=lambda sql: seen.append(sql) or (line + "\n") * (2 if len(seen) == 1 else 1)))
    assert seen == [("SELECT encode(q.net, 'hex') FROM pub.station s JOIN pub.station_series q ON q.run_id = s.run_id AND q.station_key = s.station_key "
                     f"WHERE s.run_id = '{run}' AND s.rank_eligible_member ORDER BY s.station_key COLLATE \"C\" LIMIT 2 OFFSET {offset}") for offset in (0, 2)]
    from dt.publish import legend_scale
    assert rls.script(run, "12.3456") == f"BEGIN;\nINSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES ('{run}', '{legend_scale.NAME}', '12.3456', 'MW');\nCOMMIT;\n"
    monkeypatch.setattr(legend_scale, "legend_scale", lambda series: "12.3456")
    p = pub("1", "0", "12.3456\tMW")
    assert rls.main(["--run-id", run, "--apply"]) == 0
    assert p.sql == [f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{run}'",
                     f"SELECT count(*) FROM metadata.build_definition WHERE run_id = '{run}' AND name = '{legend_scale.NAME}'",
                     f"SELECT value || chr(9) || unit FROM metadata.build_definition WHERE run_id = '{run}' AND name = '{legend_scale.NAME}'"]
    assert p.data == [rls.script(run, "12.3456")]


# ---- db/pub/load_key_numbers.py and load_product_text.py ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_key_number_load_is_the_old_text(run, pub, tmp_path):
    rows = [{"key": "stations.headline", "value": "1", "unit": None, "file_sha256": H64}]
    columns = ("key", "value", "unit", "file_sha256")
    readback = f"SELECT 'stored' || chr(9) || key || chr(9) || value || chr(9) || file_sha256 FROM pub.key_number WHERE run_id = '{run}' ORDER BY key COLLATE \"C\";\n"
    assert lkn.readback_sql(run) == readback
    for commit in (False, True):
        assert lkn.script(run, rows, commit) == (
            "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
            "CREATE TEMP TABLE kn_in (key text PRIMARY KEY, value text NOT NULL, unit text, file_sha256 text NOT NULL) ON COMMIT DROP;\n"
            f"COPY kn_in ({', '.join(columns)}) FROM STDIN;\n" + roster_loader.copy_block(rows, columns) + "\\.\n"
            f"INSERT INTO pub.key_number (run_id, {', '.join(columns)}) SELECT '{run}', {', '.join(columns)} FROM kn_in\n"
            " ON CONFLICT (run_id, key) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit, file_sha256 = EXCLUDED.file_sha256;\n"
            + readback + ("COMMIT;\n" if commit else "ROLLBACK;\n"))
    p = pub()
    lkn.main(["--run-id", run, "--rollback"])
    assert p.data == [f"BEGIN;\nDELETE FROM pub.key_number WHERE run_id = '{run}';\nCOMMIT;\n"]
    p = pub("1", "a.stray.key")
    with pytest.raises(SystemExit, match="not in the file"):
        lkn.main(["--run-id", run])
    assert p.sql == [f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{run}'", f"SELECT key FROM pub.key_number WHERE run_id = '{run}'"]


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_product_text_load_is_the_old_text(run, pub, monkeypatch):
    rows = [{"key": "pub.Headline", "lang": "ja", "text": "it's 5%"}]
    columns = lpt.COLUMNS
    readback = f"SELECT 'stored' || chr(9) || key || chr(9) || lang || chr(9) || text FROM pub.product_copy WHERE run_id = '{run}' ORDER BY key COLLATE \"C\", lang;\n"
    assert lpt.readback_sql(run) == readback
    for commit in (False, True):
        assert lpt.script(run, rows, commit) == (
            "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
            "CREATE TEMP TABLE pc_in (key text, lang text, text text NOT NULL, PRIMARY KEY (key, lang)) ON COMMIT DROP;\n"
            f"COPY pc_in ({', '.join(columns)}) FROM STDIN;\n" + roster_loader.copy_block(rows, columns) + "\\.\n"
            f"INSERT INTO pub.product_copy (run_id, {', '.join(columns)}) SELECT '{run}', {', '.join(columns)} FROM pc_in\n"
            " ON CONFLICT (run_id, key, lang) DO UPDATE SET text = EXCLUDED.text;\n"
            + readback + ("COMMIT;\n" if commit else "ROLLBACK;\n"))
    p = pub()
    lpt.main(["--run-id", run, "--rollback"])
    assert p.data == [f"BEGIN;\nDELETE FROM pub.product_copy WHERE run_id = '{run}';\nCOMMIT;\n"]
    monkeypatch.setattr(lpt, "expected_rows", lambda copy_dir: (rows, rows, 0, 1, "a" * 40))
    p = pub("1", "a.stray\ten")
    with pytest.raises(SystemExit, match="the files do not give"):
        lpt.main(["--run-id", run])
    assert p.sql == [f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{run}'", f"SELECT key || chr(9) || lang FROM pub.product_copy WHERE run_id = '{run}'"]


# ---- db/pub/load_lens.py -------------------------------------------------------------------------------------------------------------------------
def old_lens_tail(run_id, frames, units):
    """The statements of the old script after its COPY blocks, verbatim."""
    out = (f"INSERT INTO pub.lens_unit (run_id, {', '.join(llens.UNIT_COLUMNS)}) SELECT '{run_id}', {', '.join(llens.UNIT_COLUMNS)} FROM lu_in;\n"
           f"INSERT INTO pub.lens_frame (run_id, lens, variable, frame) SELECT '{run_id}', lens, variable, frame FROM lf_in;\n"
           f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run_id}', name, value, unit FROM ld_in\n"
           " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n")
    expected = ", ".join(f"('{n}', '{v}', {len(f)}, '{hashlib.md5(f).hexdigest()}')" for (n, v), f in sorted(frames.items()))
    return out + (
        "DO $check$ DECLARE n integer; BEGIN\n"
        f"  SELECT count(*) INTO n FROM (VALUES {expected}) e(lens, variable, len, md5) JOIN pub.lens_frame p ON p.run_id = '{run_id}' AND p.lens = e.lens AND p.variable = e.variable\n"
        "   WHERE length(p.frame) = e.len AND md5(p.frame) = e.md5;\n"
        f"  IF n <> {len(frames)} THEN RAISE EXCEPTION 'a lens frame read back differs from the build'; END IF;\n"
        f"  SELECT count(*) INTO n FROM lu_in i JOIN pub.lens_unit u ON u.run_id = '{run_id}' AND u.lens = i.lens AND u.unit_index = i.unit_index AND u.unit_key = i.unit_key\n"
        "   AND u.grain IS NOT DISTINCT FROM i.grain AND u.coverage_demand IS NOT DISTINCT FROM i.coverage_demand AND u.coverage_pv IS NOT DISTINCT FROM i.coverage_pv\n"
        "   AND u.geometry IS NOT DISTINCT FROM i.geometry;\n"
        f"  IF n <> {len(units)} OR (SELECT count(*) FROM pub.lens_unit WHERE run_id = '{run_id}') <> {len(units)} THEN RAISE EXCEPTION 'the lens units read back differ from the build'; END IF;\n"
        f"  SELECT count(*) INTO n FROM ld_in i JOIN metadata.build_definition d ON d.run_id = '{run_id}' AND d.name = i.name AND d.value = i.value AND d.unit IS NOT DISTINCT FROM i.unit;\n"
        "  IF n <> (SELECT count(*) FROM ld_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
        "END $check$;\n"
        f"SELECT 'loaded' || chr(9) || (SELECT count(*) FROM pub.lens_unit WHERE run_id = '{run_id}') || chr(9) || (SELECT count(*) FROM pub.lens_frame WHERE run_id = '{run_id}');\n")


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_lens_load_is_the_old_text_and_its_rollback_names_the_definitions_as_an_array(run, pub, monkeypatch, tmp_path):
    frames = {(name, v): bytes([i, 2 * i, 255]) * (i + 1) for i, (name, v) in enumerate((n, v) for n in ("municipality", "prefecture") for v in ("net", "pv", "demand"))}
    units = [dict.fromkeys(llens.UNIT_COLUMNS, "x") | {"unit_index": i} for i in range(3)]
    prepared = {"frames": frames, "units": units, "definitions": {"lens_municipality_units": ("3", "units")}}
    for commit in (False, True):
        script = llens.script(run, prepared, commit)
        head, tail = script.split("INSERT INTO pub.lens_unit", 1)
        assert "'" + run + "'" not in head and "INSERT INTO pub.lens_unit" + tail == old_lens_tail(run, frames, units) + ("COMMIT;\n" if commit else "ROLLBACK;\n")
    p = pub()
    llens.main(["--run-id", run, "--rollback"])
    names = llens.definition_names()
    old = (f"BEGIN;\nDELETE FROM pub.lens_frame WHERE run_id = '{run}';\nDELETE FROM pub.lens_unit WHERE run_id = '{run}';\n"
           f"DELETE FROM metadata.build_definition WHERE run_id = '{run}' AND name {in_list(names)};\nCOMMIT;\n")
    assert p.data == [old.replace(in_list(names), any_of(names))]
    notes = tmp_path / "tier.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    monkeypatch.setattr(llens.sc, "load_notes", lambda path: {"stations": {"K/1": {}}})
    monkeypatch.setattr(llens.station_series, "plan", lambda notes, files, read: [{"key": "K/1"}])
    p = pub("1", "K/1", "")
    with pytest.raises(SystemExit, match="load the series first"):
        llens.main(["--run-id", run, "--export", str(tmp_path), "--tier-notes", str(notes), "--inputs", "x", "--geometry", "x"])
    assert p.sql == [f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{run}'", f"SELECT station_key FROM pub.station WHERE run_id = '{run}'",
                     f"SELECT station_key || chr(9) || md5(gross) || chr(9) || md5(pv) || chr(9) || md5(net) FROM pub.station_series WHERE run_id = '{run}'"]


# ---- db/pub/load_station_primary_kv.py -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_primary_voltage_load_is_the_old_text_and_its_rollback_names_the_definitions_as_an_array(run, pub):
    values = {"A/1": 66, "A/2": None, "B/1": 154}
    for commit in (False, True):
        assert lkv.update_script(run, values, commit) == (
            "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
            "CREATE TEMP TABLE kv_in (station_key text PRIMARY KEY, primary_kv integer) ON COMMIT DROP;\n"
            "COPY kv_in (station_key, primary_kv) FROM STDIN;\n" + lkv.copy_block(values) + "\\.\n"
            f"UPDATE pub.station s SET primary_kv = i.primary_kv FROM kv_in i WHERE s.run_id = '{run}' AND s.station_key = i.station_key;\n"
            "INSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES "
            f"('{run}', 'station_primary_kv_nulls', '1', 'stations'), ('{run}', 'station_primary_kv_source', '{lkv.SOURCE}', '') "
            "ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
            f"SELECT 'readback' || chr(9) || station_key || chr(9) || coalesce(primary_kv::text, 'NULL') FROM pub.station WHERE run_id = '{run}' ORDER BY station_key COLLATE \"C\";\n"
            + ("COMMIT;\n" if commit else "ROLLBACK;\n"))
    old = (f"BEGIN;\nUPDATE pub.station SET primary_kv = NULL WHERE run_id = '{run}';\n"
           f"DELETE FROM metadata.build_definition WHERE run_id = '{run}' AND name {in_list(lkv.DEFINITIONS)};\nCOMMIT;\n")
    assert lkv.rollback_script(run) == old.replace(in_list(lkv.DEFINITIONS), any_of(lkv.DEFINITIONS))
    p = pub("A/1", "A/1\t66", "0")
    lkv.run_keys("pgdt_pub", run)
    lkv.committed("pgdt_pub", run)
    lkv.main(["--run-id", run, "--rollback"])
    assert p.sql == [f"SELECT station_key FROM pub.station WHERE run_id = '{run}' ORDER BY station_key COLLATE \"C\"",
                     f"SELECT station_key || chr(9) || coalesce(primary_kv::text, 'NULL') FROM pub.station WHERE run_id = '{run}'",
                     f"SELECT count(*) FROM pub.station WHERE run_id = '{run}' AND primary_kv IS NOT NULL"]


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
    area = (f"SELECT 'area' || {tab} || concat_ws({tab}, utility, name_en, name_ja, north_south::text) FROM pub.area WHERE run_id = '{run_id}'"
            " ORDER BY north_south;\n")
    return info + definition + area


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_build_record_load_is_the_old_text(run, pub):
    info = br.info(run, SHA, br.UNRELEASED, H64, H64)
    ic = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")
    definitions = [{"name": "long_feeder_stations", "value": "12", "unit": "stations"}, {"name": "note", "value": "it's a test", "unit": None}]
    areas = br.areas()
    for commit in (False, True):
        assert lbr.script(run, info, definitions, areas, commit) == (
            "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
            "CREATE TEMP TABLE bd_in (name text PRIMARY KEY, value text, unit text) ON COMMIT DROP;\n"
            "CREATE TEMP TABLE ar_in (utility text PRIMARY KEY, name_en text, name_ja text, north_south smallint) ON COMMIT DROP;\n"
            "COPY bd_in (name, value, unit) FROM STDIN;\n" + roster_loader.copy_block(definitions, ("name", "value", "unit")) + "\\.\n"
            "COPY ar_in (utility, name_en, name_ja, north_south) FROM STDIN;\n" + roster_loader.copy_block(areas, ("utility", "name_en", "name_ja", "north_south")) + "\\.\n"
            f"INSERT INTO metadata.build_info ({', '.join(ic)}, built_at) VALUES ("
            + ", ".join("'" + info[c] + "'" for c in ic) + ", now()) ON CONFLICT (run_id) DO NOTHING;\n"
            f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run}', name, value, unit FROM bd_in\n"
            " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
            f"INSERT INTO pub.area (run_id, utility, name_en, name_ja, north_south) SELECT '{run}', utility, name_en, name_ja, north_south FROM ar_in\n"
            " ON CONFLICT (run_id, utility) DO UPDATE SET name_en = EXCLUDED.name_en, name_ja = EXCLUDED.name_ja, north_south = EXCLUDED.north_south;\n"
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
    assert p.data == [f"BEGIN;\nDELETE FROM pub.area WHERE run_id = '{run}';\nDELETE FROM metadata.build_definition WHERE run_id = '{run}';\n"
                      f"DELETE FROM metadata.build_info WHERE run_id = '{run}';\nCOMMIT;\n"]


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_build_record_stray_area_read_is_the_old_text(run, pub, monkeypatch):
    monkeypatch.setattr(lbr.build_record, "parse_values", lambda text: {})
    monkeypatch.setattr(lbr.build_record, "check_estimate_version", lambda version, changelog: None)
    monkeypatch.setattr(lbr.build_record, "definitions", lambda values, changelog: [])
    monkeypatch.setattr(lbr, "file_digests", lambda tier, kn: (H64, H64))
    p = pub("NOWHERE")
    with pytest.raises(SystemExit, match="not among the ten"):
        lbr.main(["--run-id", run, "--values", __file__, "--tier-notes", __file__, "--main-sha", SHA])
    assert p.sql == [f"SELECT utility FROM pub.area WHERE run_id = '{run}'"]


def test_a_value_with_an_apostrophe_is_a_quoted_literal_now():
    """The old text put a value between apostrophes with no escaping; bound, it is one literal that reads back as the value."""
    assert lpt.readback_sql("it's").endswith("WHERE run_id = 'it''s' ORDER BY key COLLATE \"C\", lang;\n")
