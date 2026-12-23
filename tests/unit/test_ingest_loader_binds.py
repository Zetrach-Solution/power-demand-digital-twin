"""Slice 3b of the parameterized-SQL plan (#345, docs/proposals/2026-12-15_db_client_psycopg.md): the remaining loaders
of dt/ingest bind their values. Level 1 of the plan's proof, no database: for every converted statement, the bound text
is the text the old f-string wrote, for the values the loaders pass (utilities, fiscal years, batch ids, sha256 values,
file names, mesh codes, counts, station ids and names). The server then receives the same bytes and returns the same rows.

The old builders are kept below verbatim, as the reference. Where the new text differs it is named in the test: a value
holding an apostrophe or a backslash (the old text broke, or was injectable), and a negative number, which psycopg writes
with a space before its sign (the same value). The catalogue's Japanese labels are written as code points (the language
rule's english-only hook).
"""

import datetime
import decimal
import json
import re

import pytest

from dt import db
from dt.db.client import ESTIMATES_SCHEMA as E  # named once: the naming registry retires it
from dt.ingest import coverage_refresh as cov
from dt.ingest import etl_msm_gpv as msm
from dt.ingest import fit_area_tables as fat
from dt.ingest import ingest_area_jukyu as jukyu
from dt.ingest import ingest_census_mesh_national as census
from dt.ingest import ingest_chugoku_capacity as chugoku
from dt.ingest import ingest_climate_mesh_national as climate
from dt.ingest import ingest_dwelling_mesh as dwelling
from dt.ingest import ingest_econ_mesh_national as econ
from dt.ingest import ingest_egc_voltage as egc
from dt.ingest import ingest_fit_setsubi_national as setsubi
from dt.ingest import ingest_kansai_official_roster as kansai
from dt.ingest import ingest_matsuo_capacity as matsuo
from dt.ingest import ingest_official_syscapa as syscapa
from dt.ingest import jepx_spot as jepx
from dt.ingest import national_holidays as nh

UTILITIES = ("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")
SHA = "0123456789abcdef" * 4
GIT = "0f2be5c"
BATCHES = (1, 4182, 1234567)


def _cp(*points):
    return "".join(map(chr, points))


def _q(s):
    """The old loaders' quoting helper (fit_area_tables, jepx_spot, national_holidays), verbatim."""
    return "'" + str(s).replace("'", "''") + "'"


# ---- jepx_spot -------------------------------------------------------------------------------------------------
def old_jepx_load_script(fy, rows, source_file, sha, batch_id, target=jepx.TABLE, meta_schema="metadata"):
    b = int(batch_id)
    lines = "\n".join(",".join((*r, source_file, sha, str(b))) for r in jepx.long_rows(rows))
    n = len(rows) * len(jepx.AREAS)
    return f"""BEGIN;
DELETE FROM {target} WHERE delivery_date BETWEEN '{fy}-04-01' AND '{fy + 1}-03-31';
COPY {target} ({", ".join(jepx.COLUMNS_SQL)}) FROM STDIN WITH (FORMAT csv);
{lines}
\\.
DO $count$ BEGIN
  IF (SELECT count(*) FROM {target} WHERE load_batch_id = {b}) <> {n} THEN
    RAISE EXCEPTION 'jepx spot: % rows landed, {n} expected; rolled back',
      (SELECT count(*) FROM {target} WHERE load_batch_id = {b});
  END IF;
END $count$;
UPDATE {meta_schema}.raw_ingestion SET rows_loaded = {n}, status = 'success' WHERE ingestion_id = {b};
COMMIT;
"""


def old_jepx_catalogue(years, n_files, retrieved):
    years = sorted(years)
    values = (jepx.SOURCE_ID, "JEPX day-ahead spot market summary (system and area prices, 30-minute)",
              "Japan Electric Power Exchange (JEPX)", "public", "market_price", jepx.OFFICIAL_URL, jepx.DOWNLOAD_URL,
              jepx.LICENSE, f"FY{years[0]}-FY{years[-1]} ({years[0]}-04-01 to {years[-1] + 1}-03-31)", "csv",
              f"{n_files} files", "data/" + "/".join(jepx.RAW), jepx.ENCODING, retrieved, "jepx_spot", jepx.NOTES)
    return f"""
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, encoding, download_date, registered_by, notes)
VALUES({", ".join(_q(v) for v in values)})
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_name = EXCLUDED.file_name, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now();
"""


def _jepx_rows(fy, n):
    day = datetime.date(fy, 4, 1)
    prices = tuple(decimal.Decimal(p) for p in ("10.53", "8.01", "9.99", "12.5", "12.5", "12.5", "11", "11", "7.2", "11"))
    volumes = tuple(decimal.Decimal(v) for v in ("1000", "2000.5", "1500", "0", "0", "10", "0"))
    return [(day, s, prices, volumes) for s in range(1, n + 1)]


@pytest.mark.parametrize("fy", (2023, 2024))
def test_the_jepx_load_script_binds_to_the_old_text(fy):
    rows = _jepx_rows(fy, 3)
    name = f"spot_summary_{fy}.csv"
    for b in BATCHES:
        assert jepx.load_script(fy, rows, name, SHA, b) == old_jepx_load_script(fy, rows, name, SHA, b)
        assert jepx.load_script(fy, rows, name, SHA, str(b), target="jx_test.jepx_spot", meta_schema="jx_test") == \
            old_jepx_load_script(fy, rows, name, SHA, str(b), target="jx_test.jepx_spot", meta_schema="jx_test")


def test_the_jepx_statements_bind_to_the_old_text():
    assert jepx.catalogue_sql([2024, 2023], 2, "2026-10-27") == old_jepx_catalogue([2024, 2023], 2, "2026-10-27")
    assert db.bind("SELECT to_regclass(%s) IS NOT NULL", [jepx.TABLE]) == f"SELECT to_regclass('{jepx.TABLE}') IS NOT NULL"
    assert jepx.BATCHES_SQL == (
        f"SELECT r.ingestion_id, r.status, r.notes, coalesce(r.rows_loaded, 0), "
        f"(SELECT count(*) FROM {jepx.TABLE} f WHERE f.load_batch_id = r.ingestion_id) FROM metadata.raw_ingestion r "
        f"WHERE r.loader_script = 'dt/ingest/jepx_spot.py' ORDER BY r.ingestion_id"
    )
    assert jepx.COUNT_SQL == f"SELECT count(*) FROM {jepx.TABLE}"
    for name in ("spot_summary_2023.csv", "spot_summary_2024.csv"):
        spec = {"fiscal_year": 2024, "slots": 17520, "rows": 175200, "retrieved": "2026-10-27"}
        old = (
            f"INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, load_spec, loader_script, git_commit, "
            f"status, loaded_by, notes) VALUES ({_q(jepx.SOURCE_ID)}, 'public_data', 'jepx_spot', {_q(json.dumps(spec))}::jsonb, "
            f"'dt/ingest/jepx_spot.py', {_q(GIT)}, 'partial', 'jepx_spot', {_q(name + ' sha256=' + SHA)}) "
            f"RETURNING ingestion_id;\n"
        )
        assert db.bind(jepx.RAW_INGESTION_SQL, [jepx.SOURCE_ID, json.dumps(spec), GIT, name + " sha256=" + SHA]) == old


# ---- fit_area_tables ---------------------------------------------------------------------------------------------
def old_fit_load_script(snapshot_end, table, rows, prefs, source_file, sha, batch_id, target=fat.TABLE,
                        meta_schema="metadata"):
    b = int(batch_id)
    lines = "\n".join(",".join(fat._csv_field(v) for v in (snapshot_end.isoformat(), table, r[0],
                                                           fat.prefecture_of(r[0], r[1], prefs), *r[1:],
                                                           source_file, sha, b)) for r in rows)
    return f"""BEGIN;
DELETE FROM {target} WHERE snapshot_end = '{snapshot_end.isoformat()}' AND table_code = '{table}';
COPY {target} ({", ".join(fat.COLUMNS_SQL)}) FROM STDIN WITH (FORMAT csv);
{lines}
\\.
DO $count$ BEGIN
  IF (SELECT count(*) FROM {target} WHERE load_batch_id = {b}) <> {len(rows)} THEN
    RAISE EXCEPTION 'fit area tables: % rows landed, {len(rows)} expected; rolled back',
      (SELECT count(*) FROM {target} WHERE load_batch_id = {b});
  END IF;
END $count$;
UPDATE {meta_schema}.raw_ingestion SET rows_loaded = {len(rows)}, status = 'success' WHERE ingestion_id = {b};
COMMIT;
"""


def old_fit_catalogue(periods, n):
    return f"""
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, license, data_period,
  original_format, file_name, local_path, encoding, registered_by, notes)
VALUES({_q(fat.SOURCE_ID)}, 'FIT/FIP area tables A and B, solar PV columns', 'Agency for Natural Resources and Energy', 'public',
  'pv_installation', {_q(fat.OFFICIAL_URL)}, {_q(fat.LICENSE)}, {_q(f"quarter-ends {min(periods)} to {max(periods)}")},
  'xlsx', {_q(f"{n} workbooks")}, {_q("data/" + "/".join(fat.RAW))}, 'n/a', 'fit_area_tables',
  'observation (installed equipment, not output; Validator 2026-10-25, items 3-4): kept apart from every barred family; never fitted or scaled against a supply-demand PV actual on the estimating side. The C table is not loaded.')
ON CONFLICT (source_id) DO UPDATE SET license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_name = EXCLUDED.file_name, notes = EXCLUDED.notes, registered_at = now();
"""


FIT_ROWS = [('X, "Y"', False, "certified_new", "count", "lt10kw", False, 1.0),
            ("X", False, "installed_new", "capacity_kw", "ge10kw", False, 1234.5)]


@pytest.mark.parametrize("table", fat.TABLES)
def test_the_fit_area_load_script_binds_to_the_old_text(table):
    for q in (datetime.date(2017, 6, 30), datetime.date(2026, 3, 31)):
        for b in BATCHES:
            name = f"{table}_{q:%Y-%m}.xlsx"
            assert fat.load_script(q, table, FIT_ROWS, ["X"], name, SHA, b) == \
                old_fit_load_script(q, table, FIT_ROWS, ["X"], name, SHA, b)
            kw = {"target": "fa_test.fit_area_pv", "meta_schema": "fa_test"}
            assert fat.load_script(q, table, FIT_ROWS, ["X"], name, SHA, str(b), **kw) == \
                old_fit_load_script(q, table, FIT_ROWS, ["X"], name, SHA, str(b), **kw)


def test_the_fit_area_statements_bind_to_the_old_text():
    periods = ["2017-06", "2021-12", "2026-03"]
    assert fat.catalogue_sql(periods, 6) == old_fit_catalogue(periods, 6)
    assert fat.BATCHES_SQL == (
        f"SELECT r.ingestion_id, r.status, r.notes, coalesce(r.rows_loaded, 0), "
        f"(SELECT count(*) FROM {fat.TABLE} f WHERE f.load_batch_id = r.ingestion_id) FROM metadata.raw_ingestion r "
        f"WHERE r.loader_script = 'dt/ingest/fit_area_tables.py' ORDER BY r.ingestion_id"
    )
    assert fat.COUNT_SQL == f"SELECT count(*) FROM {fat.TABLE}"
    spec = {"table": "A", "quarter": "2026-03", "rows": 47, "discrepancies": [["Hokkaido", "count", 3, 4]]}
    old = (
        f"INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, load_spec, loader_script, git_commit, "
        f"status, loaded_by, notes) VALUES ({_q(fat.SOURCE_ID)}, 'public_data', 'fit_area_pv', "
        f"{_q(json.dumps(spec, ensure_ascii=False))}::jsonb, 'dt/ingest/fit_area_tables.py', {_q(GIT)}, 'partial', "
        f"'fit_area_tables', {_q('A_2026-03.xlsx' + ' sha256=' + SHA)}) RETURNING ingestion_id;\n"
    )
    assert db.bind(fat.RAW_INGESTION_SQL,
                   [fat.SOURCE_ID, json.dumps(spec, ensure_ascii=False), GIT, "A_2026-03.xlsx sha256=" + SHA]) == old


# ---- national_holidays -------------------------------------------------------------------------------------------
# Its load script is gone: dlt writes the rows (#1173, tests/unit/test_national_holidays_dlt.py). The catalogue row and the batch row stay bound.
def test_the_holiday_statements_bind_to_the_old_text():
    period, size, retrieved = "1955-01-01 to 2026-11-23", 20530, "2026-10-25"
    old = f"""
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES({_q(nh.SOURCE_ID)}, 'National holidays', 'Cabinet Office', 'public', 'calendar', {_q(nh.OFFICIAL_URL)}, {_q(nh.FILE_URL)}, {_q(nh.LICENSE)},
  {_q(period)}, 'csv', {_q(nh.RAW[-1])}, {_q("data/" + "/".join(nh.RAW))}, {size}, {_q(nh.ENCODING)},
  {_q(retrieved)}, 'national_holidays', 'observation (calendar fact; Validator 2026-10-25); kind derived, not published')
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now();
"""
    assert nh.catalogue_sql(period, size, retrieved) == old
    old = (
        f"INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
        f"loaded_by, notes) VALUES ({_q(nh.SOURCE_ID)}, 'public_data', 'national_holiday', 'dt/ingest/national_holidays.py', "
        f"{_q(GIT)}, 'partial', 'national_holidays', {_q('sha256=' + SHA)}) RETURNING ingestion_id"
    )
    assert db.bind(nh.RAW_INGESTION_SQL, [nh.SOURCE_ID, GIT, "sha256=" + SHA]) == old


# ---- the small loaders -------------------------------------------------------------------------------------------
def test_the_drift_query_is_the_old_text():
    live = ("SELECT utility, fiscal_year, count(*), count(DISTINCT equipment_id), min(ts), max(ts), max(ingested_at) "
            "FROM public_data.flow_estimation_input GROUP BY utility, fiscal_year")
    stored = "SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at FROM public_data.input_coverage"
    assert cov.DRIFT_SQL == f"SELECT count(*) FROM (({stored} EXCEPT {live}) UNION ALL ({live} EXCEPT {stored})) d"


def test_the_capacity_and_area_statements_bind_to_the_old_text():
    for ac in range(1, 11):
        assert db.bind(jukyu.DELETE_AREA_SQL, [ac, "2025-04-01", "2026-04-01"]) == (
            f"DELETE FROM public_data.occto_supply_demand WHERE area_code={ac} AND ts >= '2025-04-01' AND ts < '2026-04-01';")
    assert db.bind(jukyu.DELETE_CURTAILMENT_SQL, ["TEPCO", "2025-04-01", "2026-04-01"]) == (
        "DELETE FROM public_data.pv_curtailment WHERE utility='TEPCO' AND ts >= '2025-04-01' AND ts < '2026-04-01';")
    for util in UTILITIES:
        assert db.bind(matsuo.DELETE_UTILITY_SQL, [util]) == f"DELETE FROM public_data.haihen_capacity WHERE utility='{util}';"
    for n in (0, 512, 1043):
        assert db.bind(chugoku.CORRECTION_SQL, [f"reload {n} rows"]) == f"""INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
        ('ingest_chugoku_capacity.py','haihen_capacity(CHUGOKU)','reload {n} rows','Chugoku-layout KML reloaded (matched by name)')"""


def egc_workbook(path, ym, title=None, skip=(), value=1234.5678, duplicate=None):
    """A synthetic EGC workbook at `path`: the sales sheet, a title row that states the month `ym` (or `title`), the ten areas by their published
    names with the three classes at columns 15 to 17 (MWh), none in `skip`, every value `value`; `duplicate` names an area written twice."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = egc.SHEET
    ws.append([title if title is not None else f"{int(ym[:4])}\u5e74{int(ym[5:7])}\u6708"])
    ws.append([])
    for i, name in enumerate(egc.AREA):
        if egc.AREA[name] in skip:
            continue
        for _ in range(2 if egc.AREA[name] == duplicate else 1):
            ws.append([name, *[None] * 14, *(value if isinstance(value, str) else value + i + k for k in range(3))])
    wb.save(path)
    return path


def egc_year(folder, fy, **by_month):
    """The fiscal year's twelve workbooks in `folder`; `by_month` gives a month's own egc_workbook arguments, keyed YYYY_MM."""
    for ym, name in egc.workbooks(fy):
        egc_workbook(folder / name, ym, **by_month.get(ym[:7].replace("-", "_"), {}))
    return folder


def test_the_egc_fy2025_script_deletes_and_copies_its_own_year_only():
    assert egc.months(2025)[0] == "2025-04-01" and egc.months(2025)[-1] == "2026-03-01" and len(egc.months(2025)) == 12
    assert egc.delete_sql(2025) == "DELETE FROM public_data.area_demand_by_voltage WHERE year_month>='2025-04-01' AND year_month<='2026-03-01';"
    assert egc.COPY_SQL == ("COPY public_data.area_demand_by_voltage(utility,year_month,voltage_class,demand_gwh,source) "
                            "FROM STDIN WITH (FORMAT text)")
    script = egc.load_script(2025, [("TEPCO", "2025-04-01", "high", 1.235)])
    assert script.startswith("BEGIN;\n" + egc.delete_sql(2025) + "\n" + egc.COPY_SQL + ";\n") and script.endswith("\\.\nCOMMIT;\n")
    assert f"TEPCO\t2025-04-01\thigh\t1.235\t{egc.SOURCE}\n" in script and "2024" not in script and "2026-04" not in script


def test_an_egc_fy2025_year_parses_to_360_rows_in_gwh(tmp_path):
    rows, stated = egc.read_year(2025, egc_year(tmp_path, 2025))
    assert len(rows) == 360 and {r[1] for r in rows} == set(egc.months(2025)) and stated == {ym: ym for ym in egc.months(2025)}
    assert {r[0] for r in rows} == set(UTILITIES) and {r[2] for r in rows} == set(egc.COLS)
    assert ("HOKKAIDO", "2025-04-01", "extra_high", 1.235) in rows and ("OKINAWA", "2026-03-01", "low", round((1234.5678 + 11) / 1000, 3)) in rows
    assert egc.differing_months(rows, [(u, ym, c, str(g)) for u, ym, c, g in rows]) == []
    assert egc.differing_months(rows, [r for r in rows if r[1] != "2025-08-01"]) == ["2025-08-01"]


def test_an_egc_month_stated_in_reiwa_or_not_at_all_is_read_through_the_era_rule(tmp_path):
    reiwa = egc_workbook(tmp_path / "a.xlsx", "2025-04-01", title="\u4ee4\u548c7\u5e744\u6708 (published \u4ee4\u548c7\u5e746\u670816\u65e5)")
    assert egc.parse(reiwa, "2025-04-01")[1] == "2025-04-01"
    assert egc.parse(egc_workbook(tmp_path / "b.xlsx", "2025-04-01", title="sales"), "2025-04-01")[1] is None
    with pytest.raises(egc.Refused, match=r"a\.xlsx: its first rows state 2025-04, its name 2025-05"):
        egc.parse(reiwa, "2025-05-01")


@pytest.mark.parametrize("month, refusal", [
    ({"skip": ("KYUSHU",)}, r"egc_fy2025_2025-06\.xlsx: holds 9 of the ten areas; missing KYUSHU"),
    ({"value": -1.0}, r"egc_fy2025_2025-06\.xlsx: HOKKAIDO extra_high is -1\.0"),
    ({"value": "inf"}, r"egc_fy2025_2025-06\.xlsx: HOKKAIDO extra_high is inf"),
    ({"value": "n/a"}, r"egc_fy2025_2025-06\.xlsx: HOKKAIDO extra_high is not a number \('n/a'\)"),
    ({"duplicate": "TEPCO"}, r"egc_fy2025_2025-06\.xlsx: TEPCO appears twice"),
    ({"title": "sales of 2025\u5e745\u6708"}, r"egc_fy2025_2025-06\.xlsx: its first rows state 2025-05, its name 2025-06"),
])
def test_an_egc_workbook_that_is_not_ten_areas_of_three_finite_classes_for_its_month_is_refused_by_name(tmp_path, month, refusal):
    with pytest.raises(egc.Refused, match=refusal):
        egc.read_year(2025, egc_year(tmp_path, 2025, **{"2025_06": month}))


def test_two_egc_workbooks_of_the_year_with_the_same_bytes_are_refused_naming_both(tmp_path):
    egc_year(tmp_path, 2025)
    (tmp_path / "egc_fy2025_2025-09.xlsx").write_bytes((tmp_path / "egc_fy2025_2025-08.xlsx").read_bytes())
    with pytest.raises(egc.Refused, match=r"egc_fy2025_2025-08\.xlsx and egc_fy2025_2025-09\.xlsx have the same bytes"):
        egc.read_year(2025, tmp_path)


def test_egc_takes_a_required_fiscal_year_and_load_needs_allow_db_write_before_reading(monkeypatch):
    with pytest.raises(SystemExit):
        egc.main([])                                                                # no default year
    with pytest.raises(SystemExit):
        egc.main(["--load"])
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(egc, "read_year", lambda *a, **k: pytest.fail("read before the write was allowed"))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        egc.main(["--fiscal-year", "2025", "--load"])


def test_egc_held_years_needs_all_twelve_workbooks():
    names = [n for _, n in egc.workbooks(2025)]
    listing = lambda names: (lambda folder: [egc.FOLDER / n for n in names])  # noqa: E731
    assert egc.held_years(listing=listing(names[:11] + ["notes.txt"])) == []
    assert egc.held_years(listing=listing(names)) == [2025]
    assert egc.held_years(listing=listing(names + [n for _, n in egc.workbooks(2026)][1:])) == [2025]


def test_the_msm_rows_bind_to_the_old_text():
    import numpy as np
    import pandas as pd

    df = pd.DataFrame({"cite": np.array([101, 2045], dtype="int64"),
                       "datetime": pd.to_datetime(["2024-04-01 00:00:00", "2024-04-01 03:00:00"]),
                       "TMP": np.array([283.15, 279.9]), "DSWRF": np.array([0.0, 512.25])})
    old = [f"({int(r.cite)},'{r.datetime}',{r.TMP},{r.DSWRF})" for r in df.itertuples()]
    new = [db.bind("(%s,%s,%s,%s)", [int(r.cite), str(r.datetime), r.TMP, r.DSWRF]) for r in df.itertuples()]
    assert new == old
    assert msm.insert_sql(new) == ("INSERT INTO public_data.msm_weather(cite,datetime,tmp_k,dswrf) VALUES "
                                   + ",".join(old) + " ON CONFLICT DO NOTHING;")


def test_msm_takes_a_fiscal_year_and_fy2024_is_the_old_default_period():
    """#1418: `--fiscal-year 2024` loads the months the old defaults --start 2024-04 --end 2025-03 named, and no year is a default."""
    assert msm.fiscal_months(2024) == [(2024, m) for m in range(4, 13)] + [(2025, m) for m in range(1, 4)]
    assert msm.fiscal_months(2025)[0] == (2025, 4) and msm.fiscal_months(2025)[-1] == (2026, 3)
    assert msm.parse_args(["--fiscal-year", "2024"]).fiscal_year == 2024
    assert msm.parse_args(["--validate", "202401"]).fiscal_year is None          # a validation run names no year
    with pytest.raises(SystemExit):
        msm.parse_args([])


def test_meti_takes_a_fiscal_year_and_fy2024_is_todays_files_and_delete():
    """#1418: for `--fiscal-year 2024` the workbooks and the DELETE are the text the loader wrote before; the DELETE and the COPY are one
    transaction now."""
    from dt.ingest import ingest_meti_fy2024 as meti

    assert meti.workbooks(2024) == [("6-1", "6-1-2024.xlsx", 5, None), ("6-2", "6-2-2024.xlsx", 12, 8)]
    assert meti.month_range(2024) == ("2024-04-01", "2025-03-01")
    assert meti.delete_sql(2024) == ("DELETE FROM public_data.meti_demand_stats WHERE table_source IN ('6-1','6-2') "
                                     "AND year_month>='2024-04-01' AND year_month<='2025-03-01';")
    assert meti.COPY_SQL == ("COPY public_data.meti_demand_stats(utility,year_month,municipality_code,municipality_name,demand_mwh,"
                             "pv_reverse_mwh,table_source) FROM STDIN WITH (FORMAT csv)")
    script = meti.load_script(2025, "JAPAN,2025-04-01,,x,1.0,,6-1\n")
    assert script.startswith("BEGIN;\n" + meti.delete_sql(2025)) and script.endswith("\\.\nCOMMIT;\n")
    assert "'2025-04-01'" in script and "'2026-03-01'" in script and "2024" not in script
    with pytest.raises(SystemExit):
        meti.main([])                                                               # no default year


# ---- the mesh loaders ----------------------------------------------------------------------------------------------
MESHES = ("53394611", "36225731", "64414277")


def test_the_census_rows_bind_to_the_old_text():
    def old_iv(x):
        x = x.strip()
        return "NULL" if x in ("", "*", "-") else str(int(float(x)))

    cells = [(MESHES[0], "1234", "567"), (MESHES[1], "*", "-"), (MESHES[2], " 89.0", "")]
    old = [f"('{m}',{old_iv(p)},{old_iv(h)})" for m, p, h in cells]
    new = [census.row_sql(m, p, h) for m, p, h in cells]
    assert new == old
    assert census.insert_sql(new) == ("INSERT INTO public_data.census_mesh_1km(mesh_1km,population,households) VALUES "
                                      + ",".join(old) + " ON CONFLICT (mesh_1km) DO NOTHING;")
    tot = ["387462", "126146099", "55704949"]
    assert db.bind(census.CORRECTION_SQL, [
        f"national 2020 Population Census 1 km mesh load, {tot[0]} cells",
        f"e-Stat statistical GIS T001140 (header confirmed by probing). Population sum={tot[1]} compared with the final "
        "2020 figure. Input for the national map modes (2026-07-09)"]) == f"""INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_census_mesh_national.py','public_data.census_mesh_1km','national 2020 Population Census 1 km mesh load, {tot[0]} cells',
 'e-Stat statistical GIS T001140 (header confirmed by probing). Population sum={tot[1]} compared with the final 2020 figure. Input for the national map modes (2026-07-09)');"""


def test_the_dwelling_rows_bind_to_the_old_text():
    agg = {MESHES[0]: [120, 300], MESHES[1]: [0, 0]}
    for i_tot in (3, None):
        old = [f"('{m}',{d},{t if i_tot is not None else 'NULL'})" for m, (d, t) in agg.items()]
        new = [db.bind("(%s,%s,%s)", [m, d, t if i_tot is not None else None]) for m, (d, t) in agg.items()]
        assert new == old
        assert dwelling.insert_sql(new) == (
            "INSERT INTO public_data.census_dwelling_mesh_1km(mesh_1km,detached_hh,total_hh) VALUES " + ",".join(old)
            + " ON CONFLICT (mesh_1km) DO UPDATE SET detached_hh=EXCLUDED.detached_hh, total_hh=EXCLUDED.total_hh;")
    assert db.bind(dwelling.CORRECTION_SQL, ["dwelling type (detached) 1 km mesh loaded, 214530 cells"]) == \
        """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_dwelling_mesh.py','public_data.census_dwelling_mesh_1km','dwelling type (detached) 1 km mesh loaded, 214530 cells',
 'e-Stat statistical GIS T001198 (250 m to 1 km, columns confirmed by probing). Proxy for apportioning residential PV by detached houses. Feedback from the professor, 2026-07-13');"""


def test_the_econ_rows_bind_to_the_old_text():
    agg = {MESHES[0]: [12, 3, 4], MESHES[1]: [None, None, 7], MESHES[2]: [None, None, None]}
    old = [f"('{m1}',{a[0] if a[0] is not None else 'NULL'},{a[1] if a[1] is not None else 'NULL'},{a[2] if a[2] is not None else 'NULL'})"
           for m1, a in agg.items()]
    new = [db.bind("(%s,%s,%s,%s)", [m1, *a]) for m1, a in agg.items()]
    assert new == old
    assert econ.insert_sql(new) == ("INSERT INTO public_data.econ_census_mesh_1km(mesh_1km,emp_total,emp_manu,estab_total) VALUES "
                                    + ",".join(old) + " ON CONFLICT (mesh_1km) DO NOTHING;")
    tot = ["189003", "57790211"]
    assert db.bind(econ.CORRECTION_SQL, [
        f"national Economic Census 1 km mesh loaded, {tot[0]} cells",
        f"e-Stat statistical GIS T000918 (header confirmed). Employees {tot[1]} checked against the final figure. Map "
        "modes extended nationally (2026-07-10)"]) == f"""INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_econ_mesh_national.py','public_data.econ_census_mesh_1km','national Economic Census 1 km mesh loaded, {tot[0]} cells',
 'e-Stat statistical GIS T000918 (header confirmed). Employees {tot[1]} checked against the final figure. Map modes extended nationally (2026-07-10)');"""


def _old_climate_val(x, div=10.0):
    try:
        if x in (None, "", "0") or (isinstance(x, float) and x != x):
            return "NULL"
        return f"{float(x) / div:.2f}"
    except Exception:
        return "NULL"


def test_the_climate_rows_bind_to_the_old_text_but_for_the_space_before_a_minus_sign():
    cells = [{"G02_001": MESHES[0], "G02_084": 13456, "G02_053": 155, "G02_038": 262, "G02_017": 42, "G02_058": 0},
             {"G02_001": MESHES[1], "G02_084": "0", "G02_053": float("nan"), "G02_038": None, "G02_017": -61,
              "G02_058": 187}]
    for r in cells:
        old = ("('" + r["G02_001"] + "'," + _old_climate_val(r.get("G02_084")) + "," + _old_climate_val(r.get("G02_053"))
               + "," + _old_climate_val(r.get("G02_038")) + "," + _old_climate_val(r.get("G02_017")) + ","
               + _old_climate_val(r.get("G02_058"), 1.0) + ")")
        new = climate.row_sql(r["G02_001"], r)
        # psycopg writes a negative number as " -6.10": the same value, a space before the sign (no "--" comment)
        assert new.replace(", -", ",-") == old, (new, old)
    old_rows = ["('53394611',1345.60,15.50,26.20,4.20,NULL)"]
    assert climate.insert_sql(old_rows) == (
        "INSERT INTO public_data.climate_mesh_1km(mesh_1km,solar_annual_mj,temp_annual_c,temp_aug_c,temp_jan_c,snow_max_cm) VALUES "
        + ",".join(old_rows) + " ON CONFLICT DO NOTHING;")
    assert db.bind(climate.CORRECTION_SQL, ["climate normals mesh loaded, 372718 cells"]) == """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_climate_mesh_national.py','public_data.climate_mesh_1km','climate normals mesh loaded, 372718 cells',
 'National Land Numerical Information G02: irradiation (PV) and temperature (heating and cooling). Column definitions checked against the official page (2026-07-10)');"""


# ---- ingest_fit_setsubi_national (#1684): one fiscal year per run, from the held year-end edition --------------------------------------------
# Synthetic editions: 47 workbooks built with openpyxl, each saved and then given its `dcterms:modified` (openpyxl stamps the time of saving, so
# the core properties are rewritten in the zip). No binary file is committed.

def fit_workbook(path, seq, saved, extra=(), sheet=None, header=True):
    """One prefecture workbook at `path`: two solar rows, one wind row and `extra` rows (setsubi_id, kind, kW, address), saved on `saved`."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet or setsubi.SHEET
    ws.append(["certified facilities"])
    ws.append([None, setsubi.HEADER if header else "id", None, None, None, None, "kind", "kW", "address", None, "PV kW", "date"])
    ws.append([None, None, None, None, None, None, None, None, "representative address", None, None, None])
    rows = [(f"F{seq:02d}A", setsubi.SOLAR, 49.5, f"Pref{seq} Town 1-2"), (f"F{seq:02d}B", setsubi.SOLAR, "1,250", f'Pref{seq} "Q" 3'),
            (f"F{seq:02d}W", "wind", 900, f"Pref{seq} Hill 4"), *extra]
    for sid, kind, kw, addr in rows:
        ws.append([None, sid, None, None, None, None, kind, kw, addr, None, kw, "2013-04-01"])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    stamp(path, saved)


def stamp(path, saved):
    """Rewrite the workbook's dcterms:modified to `saved` (a date, noon UTC)."""
    import zipfile

    with zipfile.ZipFile(path) as z:
        parts = {i: z.read(i) for i in z.namelist()}
    parts["docProps/core.xml"] = re.sub(rb"(<dcterms:modified[^>]*>)[^<]+", rb"\g<1>" + f"{saved.isoformat()}T12:00:00Z".encode(),
                                        parts["docProps/core.xml"])
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)


def fit_edition(folder, saved, skip=()):
    for seq in range(47):
        if seq not in skip:
            fit_workbook(folder / f"{seq:02d}.xlsx", seq, saved)


def _listing(root):
    """A listing that reads `root` for FOLDER (release_check passes the loader's own folder) and a subfolder as itself."""
    return lambda f: list((root if f == setsubi.FOLDER else f).iterdir()) if (root if f == setsubi.FOLDER else f).is_dir() else []


JUNE_9 = datetime.date(2026, 6, 9)


def test_a_fit_edition_is_dated_by_its_workbooks_and_serves_the_fiscal_year_before(tmp_path):
    fit_edition(tmp_path, JUNE_9)
    assert setsubi.saved(tmp_path / "00.xlsx") == JUNE_9
    assert setsubi.held_years(listing=_listing(tmp_path)) == [2025]                  # saved in FY2026: FY2025's year-end list, never 2024's
    (tmp_path / "46.xlsx").unlink()
    assert setsubi.held_years(listing=_listing(tmp_path)) == []                       # 46 workbooks are no edition
    fit_workbook(tmp_path / "46.xlsx", 46, JUNE_9)
    other = tmp_path / "earlier"
    fit_edition(other, datetime.date(2026, 3, 31))
    assert setsubi.held_years(listing=_listing(tmp_path)) == [2024, 2025]           # the subfolder's edition, saved in FY2025, is FY2024's
    fit_workbook(other / "07.xlsx", 7, datetime.date(2026, 4, 2))                     # the newest of its 47 dates is the edition's
    assert setsubi.held_years(listing=_listing(tmp_path)) == [2025]
    assert setsubi.year_end_editions(listing=_listing(tmp_path))[2025] == (other, datetime.date(2026, 4, 2))   # the earlier edition of FY2026


def test_a_fit_year_is_replaced_in_one_transaction_and_only_that_year(tmp_path):
    fit_edition(tmp_path, JUNE_9)
    rows, repeats = setsubi.read_edition(tmp_path)
    assert len(rows) == 94 and repeats == 0 and {r[1] for r in rows} == set(range(47))   # solar only, every prefecture
    assert rows[0] == ("F00A", 0, 49.5, 49.5, "Pref0 Town 1-2", "2013-04-01") and rows[1][2] == 1250.0
    script = setsubi.load_script(2025, JUNE_9, rows)
    assert script.startswith("BEGIN;\nDELETE FROM public_data.fit_setsubi_pv WHERE fiscal_year = 2025 OR fiscal_year IS NULL;\n" + setsubi.COPY_SQL)
    assert script.endswith("COMMIT;\n") and script.count("DELETE") == 1
    data = script[script.index("FROM STDIN WITH (FORMAT csv);\n") + 30 : script.index("\\.\n")].splitlines()
    assert len(data) == 94 and all(line.endswith(',2025,"2026-06-09"') for line in data)
    assert data[1] == '"F00B",0,1250.0,1250.0,"Pref0 ""Q"" 3","2013-04-01",2025,"2026-06-09"'
    assert "'FY2025 loaded from the edition saved 2026-06-09, 94 rows'" in script[script.index("\\.\n") :]
    assert setsubi._csv(None) == "" and setsubi._csv("") == '""'                     # NULL kW stays NULL, an empty date stays text


def test_a_fit_edition_is_refused_by_name(tmp_path):
    fit_edition(tmp_path, JUNE_9, skip=(12,))
    with pytest.raises(setsubi.Refused, match=r"12\.xlsx: not held"):
        setsubi.read_edition(tmp_path)
    (tmp_path / "12.xlsx").write_bytes((tmp_path / "11.xlsx").read_bytes())
    with pytest.raises(setsubi.Refused, match=r"11\.xlsx and 12\.xlsx have the same bytes"):
        setsubi.read_edition(tmp_path)
    fit_workbook(tmp_path / "12.xlsx", 12, JUNE_9, extra=[("F03A", setsubi.SOLAR, 1, "Elsewhere 9")])
    with pytest.raises(setsubi.Refused, match=r"facility F03A differs between 03\.xlsx and 12\.xlsx"):
        setsubi.read_edition(tmp_path)
    fit_workbook(tmp_path / "12.xlsx", 12, JUNE_9, extra=[("F03A", setsubi.SOLAR, 49.5, "Pref3 Town 1-2")])
    rows, repeats = setsubi.read_edition(tmp_path)                                    # an identical repeat is kept once, and counted
    assert len(rows) == 94 and repeats == 1
    fit_workbook(tmp_path / "12.xlsx", 12, JUNE_9, sheet="Sheet")
    with pytest.raises(setsubi.Refused, match=r"12\.xlsx: no certified-facility sheet"):
        setsubi.read_edition(tmp_path)
    fit_workbook(tmp_path / "12.xlsx", 12, JUNE_9, header=False)
    with pytest.raises(setsubi.Refused, match=r"12\.xlsx: no facility-ID header"):
        setsubi.read_edition(tmp_path)


def test_a_fit_load_is_refused_without_allow_db_write_before_anything_is_read(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(setsubi, "year_end_editions", lambda *a, **k: pytest.fail("read before the refusal"))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        setsubi.main(["--fiscal-year", "2025", "--load"])
    with pytest.raises(SystemExit):
        setsubi.main([])                                                              # no year, no default (#1418)


def test_a_fit_check_names_the_edition_and_compares_with_the_stored_rows(monkeypatch, tmp_path, capsys):
    fit_edition(tmp_path, JUNE_9)
    monkeypatch.setattr(setsubi, "FOLDER", tmp_path)
    monkeypatch.setattr(setsubi, "year_end_editions", lambda: {2025: (tmp_path, JUNE_9)})
    asked = []
    monkeypatch.setattr(setsubi._db, "rows", lambda sql, params: asked.append((sql, params)) or [(s, 2, 1299.5) for s in range(46)])
    monkeypatch.setattr(setsubi._db, "psql", lambda *a, **k: pytest.fail("check mode wrote"))
    assert setsubi.main(["--fiscal-year", "2025"]) == 0
    out = capsys.readouterr().out
    assert "saved 2026-06-09, 94 rows" in out and "94 rows parsed, 92 stored; differs in prefectures 46" in out
    assert asked == [(setsubi.STORED_SQL, [2025])] and "fiscal_year = %s OR fiscal_year IS NULL" in setsubi.STORED_SQL
    with pytest.raises(SystemExit, match="FY2024 has no year-end edition"):
        setsubi.main(["--fiscal-year", "2024"])


def test_the_fit_loader_reads_the_web_only_through_the_polite_client_and_makes_no_table():
    text = (setsubi.ROOT / "dt" / "ingest" / "ingest_fit_setsubi_national.py").read_text(encoding="utf-8")
    assert not re.search(r"import requests|urllib.request|Mozilla/|CREATE TABLE|ON CONFLICT", text)


def test_the_landuse_rows_bind_to_the_old_text():
    from dt.ingest import ingest_landuse_mesh_national as landuse

    agg = {MESHES[0]: {"paddy": 40, "building": 55, "road": 5}, MESHES[1]: {"sea": 100}}
    old = ["('" + m + "'," + str(sum(d.values())) + "," + ",".join(str(d.get(c, 0)) for c in landuse.COLS) + ")"
           for m, d in agg.items()]
    new = [landuse.row_sql(m, d) for m, d in agg.items()]
    assert new == old
    colnames = "mesh_1km,n100," + ",".join(landuse.COLS)
    assert landuse.insert_sql(new) == (f"INSERT INTO public_data.landuse_mesh_1km({colnames}) VALUES "
                                       + ",".join(old) + " ON CONFLICT DO NOTHING;")
    assert db.bind(landuse.CORRECTION_SQL, ["land-use mesh loaded, cells: 377288"]) == """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_landuse_mesh_national.py','public_data.landuse_mesh_1km','land-use mesh loaded, cells: 377288',
 'National Land Numerical Information L03-b-16. The building-land share is the demand-density proxy (2026-07-10)');"""


# ---- ingest_kansai_official_roster ----------------------------------------------------------------------------------
SUBSTATION, OUTSIDE = _cp(0x5909, 0x96FB, 0x6240), _cp(0x5916)   # "substation", "outside"
NAME = _cp(0x5927, 0x962A)                                          # a station name, "Osaka"


def _at(code, layer, secs):
    return json.dumps({"official_code": code, "official_layer": layer, "official_secs": "/".join(secs)},
                      ensure_ascii=False)


def old_matched_update(sid, at, opcap):
    return f"""UPDATE {E}.substation_master SET attrs=coalesce(attrs,'{{}}')::jsonb||'{at}'::jsonb,
      opcap_mva={opcap if opcap > 0 else "opcap_mva"}, source=coalesce(source,'')||'+kansai_official'
      WHERE utility='KANSAI' AND station_id='{sid}';"""


def old_official_only_insert(sid, name, opcap, k, at):
    lonlat = f"{k[0]},{k[1]}" if k else "NULL,NULL"
    geom = f"ST_SetSRID(ST_MakePoint({k[0]},{k[1]}),4326)" if k else "NULL"
    return f"""INSERT INTO {E}.substation_master(utility,station_id,station_name,node_type,voltage_kv,opcap_mva,lon,lat,geom,source,attrs)
      VALUES('KANSAI','{sid}','{name}{SUBSTATION}','haihen',6.6,{opcap or "NULL"},{lonlat},{geom},'kansai_official_roster','{at}'::jsonb)
      ON CONFLICT DO NOTHING;"""


def old_outside_flag(sids):
    ids = "','".join(sids)
    return f"""UPDATE {E}.substation_master SET attrs=coalesce(attrs,'{{}}')::jsonb||'{{"official_layer":"official{OUTSIDE}"}}'::jsonb
      WHERE utility='KANSAI' AND station_id IN ('{ids}');"""


def test_the_kansai_apply_statements_bind_to_the_old_text():
    at = _at("1234", "haihen", ["6.6", "22"])
    for sid in ("KANSAI_0001", "kansai_" + NAME):
        for opcap in (45.0, 0.0, 12.5):
            assert kansai.matched_update_sql(sid, at, opcap) == old_matched_update(sid, at, opcap)
    for k in ((135.502165, 34.693738, NAME), None):
        for opcap in (30.0, 0.0):
            assert kansai.official_only_insert_sql("KO_1234", NAME, opcap, k, at) == \
                old_official_only_insert("KO_1234", NAME, opcap, k, at)
    for sids in (["KANSAI_0001"], ["KANSAI_0001", "KANSAI_0002", "kansai_" + NAME]):
        assert kansai.outside_flag_sql(sids) == old_outside_flag(sids)
    assert kansai.correction_sql(1043, 12, 7) == """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_kansai_official_roster.py','substation_master(KANSAI)','official roster reconcile: matched 1043, added 12, flagged 7 outside the official list, middle→intermediate',
'TrackB1: Kansai now follows the roster of the available-capacity list PDF (a hard source); the matsuo_live KML is demoted to a secondary source of coordinates.');"""


def test_a_station_id_with_an_apostrophe_is_bound_and_was_injectable():
    sids = ["KANSAI_0001", "x'); DELETE FROM canonical.node; --"]
    old, new = old_outside_flag(sids), kansai.outside_flag_sql(sids)
    assert new != old and "'); DELETE FROM canonical.node; --'" in old
    assert "'x''); DELETE FROM canonical.node; --'" in new


# ---- ingest_official_syscapa ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("area", ("tohoku", "chubu", "kyushu"))
def test_the_syscapa_reads_bind_to_the_old_text(area):
    sel = " || E'\\t' || ".join(f"coalesce({c}::text, '{syscapa.NULL}')" for c in syscapa.COLS)
    assert syscapa.table_rows_sql(area) == f"SELECT {sel} FROM public_data.{area}_syscapa"
    assert db.bind(syscapa.TABLE_COLUMNS_SQL, [f"{area}_syscapa"]) == f"""SELECT column_name FROM information_schema.columns
                  WHERE table_schema = 'public_data' AND table_name = '{area}_syscapa' ORDER BY ordinal_position"""


def test_a_syscapa_area_that_is_not_a_plain_name_is_refused():
    with pytest.raises(ValueError):
        syscapa.table_rows_sql("tohoku; DROP TABLE x")


def test_no_converted_loader_keeps_a_hand_quoting_helper():
    for mod in (fat, jepx, nh):
        assert not hasattr(mod, "_q"), mod.__name__
    assert not re.search(r"\.replace\(\"'\", \"''\"\)", open(setsubi.__file__, encoding="utf-8").read())
