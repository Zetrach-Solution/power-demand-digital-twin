"""Slice 3a of the parameterized-SQL plan (#345, docs/proposals/2026-12-15_db_client_psycopg.md): the flow loaders bind
their values. Level 1 of the plan's proof, no database: for every converted statement, `dt.db.bind(new query, params)`
is the text the old f-string wrote, for the values the loaders pass in production (the ten utilities, the leaf years,
their source ids, batch ids, the declared licences, the publishers' file names and sha256 values). The server then
receives the same bytes and returns the same rows.

The old builders are kept below verbatim, as the reference. Where a value holds an apostrophe or a backslash the old text
was injectable (or simply broken) and the new text differs on purpose: the value is now a quoted literal that reads back
as exactly the value (`_literal_value`).
"""

import datetime
import json
import re

import pytest

from dt import db
from dt.ingest import flow_declaration as fd
from dt.ingest import flow_reload as fr
from dt.ingest import ingest_flow_measured as fy2024
from dt.ingest import ingest_flow_measured_rest as rest
from dt.ingest import ingest_flow_measured_tepco as tepco

# The loader's own name in registered_by, loader_script and loaded_by: the module that ran, renamed from its _fy2024 name by #1418.
# It is the one value of the old text that differs on purpose; every other byte of the statements is today's.
LOADER = "ingest_flow_measured"
UTILITIES =("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")
H1, H2 = "0123456789abcdef" * 4, "fedcba9876543210" * 4
GIT = "0f2be5c"


# ---- the old builders, verbatim (dt/ingest/flow_reload.py before #345's slice 3a) ------------------------------------
def old_declared_year_sql(util, years, declaration=fr.TRUTH_YEAR):
    if not years:
        return ""
    if not re.fullmatch(r"[a-z_]+\.[a-z_]+", declaration):
        raise ValueError(f"flow_reload: {declaration!r} is not a plain schema.table name")
    arr = ",".join(str(int(y)) for y in sorted(set(years)))
    return f"""DO $declared$
DECLARE missing text;
BEGIN
  IF to_regclass('{declaration}') IS NULL THEN
    RAISE EXCEPTION 'flow reload of {util}: {declaration} does not exist, so no year other than FY{fr.LEGACY_YEAR} is declared by the Validator; nothing loaded';
  END IF;
  SELECT string_agg(y::text, ', ' ORDER BY y) INTO missing FROM unnest(ARRAY[{arr}]) AS y
   WHERE NOT EXISTS (SELECT 1 FROM {declaration} d WHERE d.utility = '{util}' AND d.fiscal_year = y);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'flow reload of {util}: fiscal year % has no row in {declaration} (the Validator has not declared its answer key); nothing loaded', missing;
  END IF;
END $declared$;
"""


def old_require_sql(util, years, schema=fr.SCHEMA):
    ys = fr._check(util, years, schema)
    needed = [f"{schema}.flow_measured_{util.lower()}"] + [fr.leaf(util, y, schema) for y in ys]
    arr = ",".join(f"'{n}'" for n in needed)
    return f"""DO $require$
DECLARE missing text;
BEGIN
  SELECT string_agg(n, ', ') INTO missing FROM unnest(ARRAY[{arr}]) AS n WHERE to_regclass(n) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'flow reload of {util}: these partitions do not exist: %; apply db/migrate_074_flow_measured_partitions.sql first; nothing loaded', missing;
  END IF;
END $require$;"""


def old_flagged_query(util, years, schema=fr.SCHEMA):
    ys = ",".join(str(y) for y in fr._check(util, years, schema))
    return (
        f"SELECT DISTINCT fiscal_year, equipment_id FROM {schema}.flow_measured "
        f"WHERE utility = '{util}' AND fiscal_year IN ({ys}) AND is_lt_truth ORDER BY 1, 2"
    )


def old_superseded_batches_sql(source_id, new_batch_id, util, schema=fr.SCHEMA, meta_schema="metadata"):
    return (
        f"DELETE FROM {meta_schema}.raw_ingestion r WHERE r.source_id = '{source_id}' "
        f"AND r.ingestion_id <> {int(new_batch_id)} "
        f"AND NOT EXISTS (SELECT 1 FROM {schema}.flow_measured m WHERE m.utility = '{util}' "
        f"AND m.load_batch_id = r.ingestion_id);"
    )


def old_batch_finish_sql(batch_id, util, schema=fr.SCHEMA, meta_schema="metadata"):
    return (
        f"UPDATE {meta_schema}.raw_ingestion SET rows_loaded = (SELECT count(*) FROM {schema}.flow_measured m "
        f"WHERE m.utility = '{util}' AND m.load_batch_id = {int(batch_id)}), status = 'success' "
        f"WHERE ingestion_id = {int(batch_id)};"
    )


def old_own_year_sql(util, fiscal_year, schema=fr.SCHEMA, meta_schema="metadata"):
    fiscal_year = int(fiscal_year)
    lf, own = fr.leaf(util, fiscal_year, schema), f"tso_flow_{util.lower()}_fy{fiscal_year}"
    mine = (
        f"EXISTS (SELECT 1 FROM {meta_schema}.raw_ingestion r "
        f"WHERE r.ingestion_id = m.load_batch_id AND r.source_id = '{own}')"
    )
    digest = (
        f"SELECT count(*) AS n, md5(coalesce(string_agg(m::text, chr(10) ORDER BY m.equipment_id, m.ts), '')) AS h "
        f"FROM {lf} m WHERE m.utility = '{util}' AND NOT {mine}"
    )
    replace = (
        f"CREATE TEMP TABLE _others_before ON COMMIT DROP AS {digest};\n"
        f"DELETE FROM {lf} m WHERE m.utility = '{util}' AND {mine};"
    )
    check = f"""DO $others$
BEGIN
  IF (SELECT (n, h) FROM ({digest}) a) IS DISTINCT FROM (SELECT (n, h) FROM _others_before) THEN
    RAISE EXCEPTION 'flow reload of {util}: rows of other loads in the FY{fiscal_year} leaf changed; rolled back';
  END IF;
END $others$;"""
    return replace, check


def old_build_script(util, fiscal_year, csv_text, spill=None, schema=fr.SCHEMA, transaction=True, after_sql="",
                     declaration=fr.TRUTH_YEAR, meta_schema="metadata"):
    fiscal_year, spill = int(fiscal_year), dict(spill or {})
    ys = fr._check(util, [fiscal_year] + [int(y) for y in spill], schema)
    ylist = ",".join(str(y) for y in ys)
    guard = (
        old_declared_year_sql(util, [y for y in ys if y != fr.LEGACY_YEAR], declaration)
        if fiscal_year != fr.LEGACY_YEAR
        else ""
    )
    spill_sql = "".join(
        f"\nDELETE FROM {fr.leaf(util, int(y), schema)} WHERE utility = '{util}' AND (source_file, source_sha256) IN ("
        + ", ".join(f"('{n}', '{h}')" for n, h in files)
        + ");"
        for y, files in sorted(spill.items())
    )
    if fiscal_year == fr.LEGACY_YEAR:
        replace_sql, others_check = f"TRUNCATE {fr.leaf(util, fiscal_year, schema)};", ""
    else:
        replace_sql, others_check = old_own_year_sql(util, fiscal_year, schema, meta_schema)
    body = f"""{guard}{old_require_sql(util, ys, schema)}
CREATE TEMP TABLE _flagged ON COMMIT DROP AS
  SELECT DISTINCT fiscal_year, equipment_id FROM {schema}.flow_measured
   WHERE utility = '{util}' AND fiscal_year IN ({ylist}) AND is_lt_truth;
{replace_sql}{spill_sql}
COPY {schema}.flow_measured ({fr.COPY_COLUMNS}) FROM STDIN WITH (FORMAT csv, NULL '');
{csv_text}\\.
DO $verify$
DECLARE lost bigint; gained bigint;
BEGIN
  SELECT count(*) INTO lost FROM _flagged f
   WHERE NOT EXISTS (SELECT 1 FROM {schema}.flow_measured m
                      WHERE m.utility = '{util}' AND m.fiscal_year = f.fiscal_year
                        AND m.equipment_id = f.equipment_id AND m.is_lt_truth);
  SELECT count(*) INTO gained FROM (SELECT DISTINCT fiscal_year, equipment_id FROM {schema}.flow_measured
                                     WHERE utility = '{util}' AND fiscal_year IN ({ylist}) AND is_lt_truth) n
   WHERE NOT EXISTS (SELECT 1 FROM _flagged f WHERE f.fiscal_year = n.fiscal_year AND f.equipment_id = n.equipment_id);
  IF lost > 0 OR gained > 0 THEN
    RAISE EXCEPTION 'flow reload of {util}: the is_lt_truth set changed (% lost, % gained); rolled back', lost, gained;
  END IF;
END $verify$;
{others_check}
{after_sql}
"""
    return f"BEGIN;\n{body}COMMIT;\n" if transaction else body


def old_mark_failed(bid):
    return f"UPDATE metadata.raw_ingestion SET status = 'failed' WHERE ingestion_id = {bid} AND status = 'partial'"


# ---- flow_reload: the same text for every utility and year -------------------------------------------------------
LOADS = [(u, y) for u in UTILITIES for y in fr.LEAF_YEARS]
# the schema arguments the loaders pass (the defaults) and the ones the database tests of test_flow_reload.py pass
SCHEMAS = [{}, {"schema": "fr_test", "meta_schema": "fr_test"}]


@pytest.mark.parametrize(("util", "fy"), LOADS)
def test_the_guard_blocks_bind_to_the_old_text(util, fy):
    years = sorted({fy, *(y for y in (fy - 1, fy + 1) if y in fr.LEAF_YEARS)})
    for declaration in (fr.TRUTH_YEAR, "fr_test.flow_truth_year"):
        assert fr.declared_year_sql(util, years, declaration) == old_declared_year_sql(util, years, declaration)
    assert fr.declared_year_sql(util, [], fr.TRUTH_YEAR) == ""
    for schema in (fr.SCHEMA, "fr_test"):
        assert fr.require_sql(util, years, schema) == old_require_sql(util, years, schema)
        assert fr.flagged_query(util, years, schema) == old_flagged_query(util, years, schema)


@pytest.mark.parametrize(("util", "fy"), LOADS)
def test_the_batch_statements_bind_to_the_old_text(util, fy):
    sid = f"tso_flow_{util.lower()}_fy{fy}"
    for bid in (1, 4182, 1234567):
        for kw in SCHEMAS:
            assert fr.superseded_batches_sql(sid, bid, util, **kw) == old_superseded_batches_sql(sid, bid, util, **kw)
            assert fr.batch_finish_sql(bid, util, **kw) == old_batch_finish_sql(bid, util, **kw)
            # finish_sql joins the two, as before
            assert fr.finish_sql(sid, bid, util, **kw) == (
                old_batch_finish_sql(bid, util, **kw) + " " + old_superseded_batches_sql(sid, bid, util, **kw))
        assert fr.batch_finish_sql(str(bid), util) == old_batch_finish_sql(str(bid), util)   # the loaders pass a str


@pytest.mark.parametrize(("util", "fy"), LOADS)
def test_own_year_sql_binds_to_the_old_text(util, fy):
    for kw in SCHEMAS:
        assert fr.own_year_sql(util, fy, **kw) == old_own_year_sql(util, fy, **kw)


def _spills(fy):
    """The spill shapes the loaders produce: none, the year before (Kyushu's January-February), the year after
    (an hour-ending file's last hour), several files, and a year-less name reused with other bytes."""
    out = [None]
    for y in (fy - 1, fy + 1):
        if y in fr.LEAF_YEARS:
            out.append({y: [("jisseki_local00_line_2024_09.csv", H1)]})
            out.append({y: [("kikan00_line.csv", H1), ("kikan00_tr.csv", H2), ("rule_80.xlsm", H2)]})
    if fy - 1 in fr.LEAF_YEARS and fy + 1 in fr.LEAF_YEARS:
        out.append({fy - 1: [("td_Ab12.xlsx", H1)], fy + 1: [("local10_tr.csv", H2)]})
    return out


CSV = 'TEPCO,2024,line,66kV/a_line#1,2024-04-01 01:00:00,1.5,1,"x, y",66,,,s,f.csv,FY2024,' + H1 + ",7,f\n"


@pytest.mark.parametrize(("util", "fy"), LOADS)
def test_the_whole_reload_script_binds_to_the_old_text(util, fy):
    sid = f"tso_flow_{util.lower()}_fy{fy}"
    for spill in _spills(fy):
        for kw in ({}, {"schema": "fr_test", "meta_schema": "fr_test", "declaration": "fr_test.flow_truth_year",
                        "transaction": False}):
            meta = {k: v for k, v in kw.items() if k in ("schema", "meta_schema")}
            after = fr.finish_sql(sid, 4182, util, **meta)
            new = fr.build_script(util, fy, CSV, spill, after_sql=after, **kw)
            assert new == old_build_script(util, fy, CSV, spill, after_sql=after, **kw), (util, fy, spill, kw)


def test_the_inline_copy_data_is_never_parsed_for_placeholders():
    # COPY data with a percent sign, braces and an apostrophe reaches psql as it is, before and after
    data = "TEPCO,2024,line,a#1,2024-04-01 01:00:00,50%,%s,{x},o'k,%(n)s,,s,f.csv,t," + H1 + ",1,f\n"
    assert fr.build_script("TEPCO", 2024, data) == old_build_script("TEPCO", 2024, data)
    assert "\n" + data + "\\.\n" in fr.build_script("TEPCO", 2024, data)


def test_the_exit_handler_marks_a_batch_failed_with_the_old_text():
    sent = []
    fr._open_batches.clear()
    fr._open_batches[4182] = sent.append
    fr._mark_open_batches_failed()
    assert sent == [old_mark_failed(4182)] and not fr._open_batches


def test_a_do_block_refuses_a_utility_that_could_close_its_body():
    # inside $declared$ ... $declared$ a bound literal is still body text: only a plain code reaches it
    for util in ("TEPCO$declared$", "TEPCO'", "tepco"):
        with pytest.raises(ValueError):
            fr.declared_year_sql(util, [2025])
        with pytest.raises(ValueError):
            fr.own_year_sql(util, 2025)


def test_a_name_that_is_not_plain_is_refused():
    for name in ("public_data.flow_measured; DROP", 'public_data."x"', "Public.x", "a.b.c", ""):
        with pytest.raises(ValueError):
            fr.plain_name(name)
    with pytest.raises(ValueError):
        fr.superseded_batches_sql("tso_flow_tepco_fy2024", 1, "TEPCO", meta_schema="metadata; DROP")


# ---- the three loaders' own statements ---------------------------------------------------------------------------
def _literal_value(text):
    """The value of one SQL string literal as psycopg writes it: 'a''b', or E'a\\\\b' when it holds a backslash."""
    m = re.fullmatch(r"(E?)'(.*)'", text, re.S)
    assert m, text
    body = m.group(2).replace("''", "'")
    return body.replace("\\\\", "\\") if m.group(1) else body


def _spec_fy2024(util, fy, tag, n):
    return {"utility": util, "fiscal_year": fy, "publication_tag": tag, "n_files": n,
            "period": f"{fy}-04-01..{fy + 1}-03-31", "fidelity": "raw wide→long·no estimation·no interpolation"}


def _shas(names):
    return ";".join(f"{n}:{H1}" for n in names)


def _cp(*points):
    return "".join(map(chr, points))


# The catalogue's Japanese labels, as code points (the language rule's english-only hook): "TSO grid information
# disclosure", "transmission and distribution", "power-flow actuals", "files", "backbone", TEPCO Power Grid, "unpacked".
CATALOGUE_SOURCE = "TSO" + _cp(0x7CFB, 0x7D71, 0x60C5, 0x5831, 0x516C, 0x958B)
TD, FLOW_ACTUALS, FILES = _cp(0x9001, 0x914D, 0x96FB), _cp(0x6F6E, 0x6D41, 0x5B9F, 0x7E3E), _cp(0x30D5, 0x30A1, 0x30A4, 0x30EB)
BACKBONE, UNPACKED = _cp(0x57FA, 0x5E79), _cp(0x5C55, 0x958B)
TEPCO_PG = _cp(0x6771, 0x4EAC, 0x96FB, 0x529B, 0x30D1, 0x30EF, 0x30FC, 0x30B0, 0x30EA, 0x30C3, 0x30C9)


def old_fy2024_source_catalog(sid, util, FY, prov, off_url, dl_url, lic, fmt_display, files, tag, reldir, tot_bytes,
                              fmt, _ddate):
    lic = lic.replace("'", "''")
    return f"""INSERT INTO metadata.source_catalog
      (source_id,dataset_name,provider,tier,category,official_url,download_url,license,data_period,
       original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
      VALUES('{sid}','{util} power-flow actuals (lines and transformers) FY{FY}','{prov}','public','flow',
        '{off_url}','{dl_url}','{lic}','FY{FY} ({FY}-04〜{FY + 1}-03)',
        '{fmt_display}','{len(files)} files ({tag})','{reldir}',{tot_bytes},'{"shift_jis" if fmt == "csv" else "xlsx"}',
        '{_ddate or "2026-07-16"}','{LOADER}',
        'Source values kept as published (no estimation, no interpolation). From the live past-data and by-year pages (energia alone from the Wayback original). Every file''s full sha256 is in raw_ingestion.notes and checked against data/MANIFEST.yaml')
      ON CONFLICT (source_id) DO UPDATE SET download_url=EXCLUDED.download_url, license=EXCLUDED.license, notes=EXCLUDED.notes,
        registered_at=now()"""


def old_fy2024_raw_ingestion(sid, spec, GIT, FY, shas):
    return f"""INSERT INTO metadata.raw_ingestion
      (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
      VALUES ('{sid}','public_data','flow_measured',
        '{json.dumps(spec, ensure_ascii=False).replace(chr(39), chr(39) + chr(39))}'::jsonb,
        'dt/ingest/{LOADER}.py','{GIT}','partial','{LOADER}',
        'FY{FY} power-flow actuals, each utility''s past data, sha256={shas}') RETURNING ingestion_id"""


def old_fy2024_column_catalog(cn, desc):
    d = desc.replace("'", "''")
    return f"""INSERT INTO metadata.column_catalog(schema_name,table_name,column_name,description,unit,source,updated_at)
      VALUES('public_data','flow_measured','{cn}','{d}','{"MW" if cn == "flow_mw" else ""}','{CATALOGUE_SOURCE}',now())"""


def old_rest_source_catalog(sid, util, FY, prov, url, lic, files, tag, local_dir, tot, _ddate):
    lic = lic.replace("'", "''")
    return f"""INSERT INTO metadata.source_catalog(source_id,dataset_name,provider,tier,category,official_url,
        license,data_period,original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
      VALUES('{sid}','{util}{TD} {FLOW_ACTUALS} FY{FY}','{prov}','public','flow','{url}','{lic}',
        'FY{FY} ({FY}-04〜{FY + 1}-03)','csv','{len(files)}{FILES}({tag})','{local_dir}',{tot},'shift_jis',
        '{_ddate or "2026-07-16"}','ingest_flow_measured_rest','raw values as published, nothing estimated; parsed by label; the raw parse repairs the identity defect of the old utility_flow (same-name collisions)')
      ON CONFLICT (source_id) DO UPDATE SET license=EXCLUDED.license, notes=EXCLUDED.notes, registered_at=now()"""


def old_tepco_source_catalog(sid, lic, files, tot):
    lic = lic.replace("'", "''")
    return f"""INSERT INTO metadata.source_catalog(source_id,dataset_name,provider,tier,category,official_url,
    license,data_period,original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
  VALUES('{sid}','TEPCO {FLOW_ACTUALS}(66/154kV/{BACKBONE}) FY2024','{TEPCO_PG}','public','flow',
    'https://www.tepco.co.jp/pg/consignment/system/','{lic}','FY2024 (2024-04-01〜2025-03-31 8760h)',
    'csv','{len(files)}{FILES}(tyouryu_*kV.zip{UNPACKED})','data/flow_fy2024',{tot},'cp932','2026-07-07',
    'ingest_flow_measured_tepco','raw values as published, nothing estimated. The bank columns are the same source as the distribution substation demand truth (consistent with validation.tepco_bank_fy2024_full)')
  ON CONFLICT (source_id) DO UPDATE SET license=EXCLUDED.license, notes=EXCLUDED.notes, registered_at=now()"""


def old_rest_raw_ingestion(sid, spec, GIT, FY):
    return f"""INSERT INTO metadata.raw_ingestion
      (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
      VALUES('{sid}','public_data','flow_measured','{json.dumps(spec, ensure_ascii=False).replace(chr(39), chr(39) * 2)}'::jsonb,
        'dt/ingest/ingest_flow_measured_rest.py','{GIT}','partial','ingest_flow_measured_rest',
        'FY{FY} flow, raw parse') RETURNING ingestion_id"""


def old_tepco_raw_ingestion(sid, spec, GIT):
    return f"""INSERT INTO metadata.raw_ingestion
  (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
  VALUES('{sid}','public_data','flow_measured','{json.dumps(spec, ensure_ascii=False).replace(chr(39), chr(39) * 2)}'::jsonb,
    'dt/ingest/ingest_flow_measured_tepco.py','{GIT}','partial','ingest_flow_measured_tepco','TEPCO FY2024 flow') RETURNING ingestion_id"""


def old_counts(util, FY):
    return (
        f"SELECT count(DISTINCT equipment_id) FROM public_data.flow_measured WHERE utility='{util}' AND fiscal_year={FY}",
        f"SELECT count(*) FROM public_data.flow_measured WHERE utility='{util}' AND fiscal_year={FY}",
        f"SELECT count(*) FROM public_data.flow_measured WHERE utility='{util}' AND fiscal_year={FY} AND flow_mw IS NULL",
    )


DECLARED = fd.load()
DATES = (None, "2026-10-29", datetime.date(2026, 10, 29))      # FY2024 has none; another year's is the latest retrieval


@pytest.mark.parametrize("util", sorted(fy2024.REGIONS))
def test_the_fy2024_loaders_statements_bind_to_the_old_text(util):
    reldir, tag, fmt = fy2024.REGIONS[util]
    prov, off_url, dl_url = fy2024.PROVIDERS[util]
    lic = fd.licence(DECLARED, util)
    files = [f"{reldir}/jisseki_kikan00_line_{tag}.{fmt}", f"{reldir}/rule_80.xlsm"]
    for fy, ddate in zip((2024, 2023, 2025), DATES, strict=True):
        sid = f"tso_flow_{util.lower()}_fy{fy}"
        new = db.bind(*fy2024.source_catalog_statement(
            sid=sid, util=util, fy=fy, provider=prov, official_url=off_url, download_url=dl_url, licence=lic,
            formats="csv/xlsm", n_files=len(files), tag=tag, local_path=reldir, n_bytes=123456789, file_format=fmt,
            download_date=ddate))
        assert new == old_fy2024_source_catalog(sid, util, fy, prov, off_url, dl_url, lic, "csv/xlsm", files, tag,
                                                reldir, 123456789, fmt, ddate)
        spec = _spec_fy2024(util, fy, tag, len(files))
        spec_corr = {**spec, "date_corrections": [{"file": "a.csv", "from": "2023/1/1 0:00", "shift_years": 1}]}
        shas = _shas(["jisseki_kikan00_line_2024_07.csv", "rule_80.xlsm", "td_Ab12.xlsx"])
        for s in (spec, spec_corr):
            assert db.bind(*fy2024.raw_ingestion_statement(sid=sid, spec=s, git=GIT, fy=fy, shas=shas)) == \
                old_fy2024_raw_ingestion(sid, s, GIT, fy, shas)
        old = old_counts(util, fy)
        assert [db.bind(q, [util, fy]) for q in (fy2024.N_DEVICES_SQL, fy2024.N_ROWS_SQL, fy2024.N_NULL_SQL)] == list(old)


def test_the_fy2024_loaders_column_catalog_rows_bind_to_the_old_text():
    cols = [("utility", "place dimension (TSO)"), ("flow_mw", "raw value [MW]; NULL = missing; nothing estimated"),
            ("flow_positive_dir", "positive flow direction from→to (where the sign comes from)"),
            ("load_batch_id", "raw_ingestion.ingestion_id")]
    for cn, desc in cols:
        new = db.bind(fy2024.COLUMN_CATALOG_SQL, [cn, desc, "MW" if cn == "flow_mw" else ""])
        assert new == old_fy2024_column_catalog(cn, desc)
    # a description with an apostrophe was doubled by hand; psycopg doubles it the same way
    assert db.bind(fy2024.COLUMN_CATALOG_SQL, ["x", "the publisher's label", ""]) == \
        old_fy2024_column_catalog("x", "the publisher's label")


@pytest.mark.parametrize("util", sorted(rest.REGIONS))
def test_the_rest_loaders_statements_bind_to_the_old_text(util):
    pat, tag, prov, url = rest.REGIONS[util]
    lic = fd.licence(DECLARED, util)
    files = ["a.csv", "b.csv", "c.zip"]
    local_dir = pat.rsplit("/", 1)[0]
    for fy, ddate in zip((2024, 2022, 2025), DATES, strict=True):
        sid = f"tso_flow_{util.lower()}_fy{fy}"
        new = db.bind(*rest.source_catalog_statement(
            sid=sid, util=util, fy=fy, provider=prov, official_url=url, licence=lic, n_files=len(files), tag=tag,
            local_path=local_dir, n_bytes=98765, download_date=ddate))
        assert new == old_rest_source_catalog(sid, util, fy, prov, url, lic, files, tag, local_dir, 98765, ddate)
        spec = {"utility": util, "fiscal_year": fy, "publication_tag": tag, "n_files": len(files),
                "fidelity": "raw wide→long·label-driven·no estimation",
                "identity": "scope_type#colidx (avoids the old same-name collisions)",
                "zip_members": {"c.zip": ["2022/line_01.csv", "2022/tr_01.csv"]}}
        assert db.bind(*rest.raw_ingestion_statement(sid=sid, spec=spec, git=GIT, fy=fy)) == \
            old_rest_raw_ingestion(sid, spec, GIT, fy)
        old = old_counts(util, fy)
        assert [db.bind(rest.N_DEVICES_SQL, [util, fy]), db.bind(rest.N_ROWS_SQL, [util, fy])] == [old[0], old[1]]


def test_the_tepco_loaders_statements_bind_to_the_old_text():
    sid, lic, files = "tso_flow_tepco_fy2024", fd.licence(DECLARED, "TEPCO"), ["a.csv"] * 27
    assert db.bind(*tepco.source_catalog_statement(sid=sid, licence=lic, n_files=len(files), n_bytes=4567890123)) == \
        old_tepco_source_catalog(sid, lic, files, 4567890123)
    spec = {"utility": "TEPCO", "fiscal_year": 2024, "n_files": 27, "fidelity": "raw wide→long·no estimation",
            "identity": "scope_type#colidx", "note": "bank(NB)=transformer/line column=line"}
    assert db.bind(*tepco.raw_ingestion_statement(sid=sid, spec=spec, git=GIT)) == old_tepco_raw_ingestion(sid, spec, GIT)
    old = old_counts("TEPCO", 2024)
    assert [db.bind(tepco.N_DEVICES_SQL, ["TEPCO", 2024]), db.bind(tepco.N_ROWS_SQL, ["TEPCO", 2024])] == [old[0], old[1]]


# ---- where the old text was injectable, the new text differs on purpose --------------------------------------------
def _notes_literal(text):
    """The notes literal of a raw_ingestion INSERT: the last literal before ') RETURNING'."""
    m = re.search(r"(E?'(?:[^']|'')*')\) RETURNING ingestion_id$", text, re.S)
    assert m, text
    return m.group(1)


def test_a_file_name_with_an_apostrophe_is_bound_and_was_injectable():
    shas = _shas(["o'brien_2024.csv", "x'); DELETE FROM metadata.raw_ingestion; --.csv"])
    spec = _spec_fy2024("CHUBU", 2024, "FY2024", 2)
    old = old_fy2024_raw_ingestion("tso_flow_chubu_fy2024", spec, GIT, 2024, shas)
    new = db.bind(*fy2024.raw_ingestion_statement(sid="tso_flow_chubu_fy2024", spec=spec, git=GIT, fy=2024, shas=shas))
    assert new != old
    # the old text closed the literal at the apostrophe: what followed it was SQL
    assert "sha256=o'brien_2024.csv" in old and "'); DELETE FROM metadata.raw_ingestion; --" in old
    # the new text holds the notes as one literal whose value is exactly the notes
    assert _literal_value(_notes_literal(new)) == f"FY2024 power-flow actuals, each utility's past data, sha256={shas}"
    assert "o''brien_2024.csv" in new


def test_a_note_with_a_backslash_is_bound_as_an_escaped_literal():
    shas = _shas(["C:\\pgdt\\data\\rule_80.xlsm"])
    spec = _spec_fy2024("CHUBU", 2024, "FY2024", 1)
    old = old_fy2024_raw_ingestion("tso_flow_chubu_fy2024", spec, GIT, 2024, shas)
    new = db.bind(*fy2024.raw_ingestion_statement(sid="tso_flow_chubu_fy2024", spec=spec, git=GIT, fy=2024, shas=shas))
    assert new != old
    lit = _notes_literal(new)
    assert lit.startswith("E'") and "C:\\\\pgdt\\\\data" in lit       # psycopg writes an escape string
    assert _literal_value(lit) == f"FY2024 power-flow actuals, each utility's past data, sha256={shas}"


def test_a_licence_or_tag_with_an_apostrophe_reads_back_as_written():
    lic = "Terms (read 2026-10-29): \"the publisher's data may be reused\" In English: it may"
    new = db.bind(*tepco.source_catalog_statement(sid="tso_flow_tepco_fy2024", licence=lic, n_files=1, n_bytes=1))
    assert new == old_tepco_source_catalog("tso_flow_tepco_fy2024", lic, ["a"], 1)      # doubled, as by hand
    spec = {"utility": "TEPCO", "fiscal_year": 2024, "note": "the publisher's tag"}
    assert db.bind(*tepco.raw_ingestion_statement(sid="tso_flow_tepco_fy2024", spec=spec, git=GIT)) == \
        old_tepco_raw_ingestion("tso_flow_tepco_fy2024", spec, GIT)
