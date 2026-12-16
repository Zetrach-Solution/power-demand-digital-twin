"""dt/ingest/ksj_zoning.py: KSJ A55 zoning, read with pyogrio from a prefecture zip laid out as the published one, and loaded through dlt on its
duckdb destination in tmp_path: no server, no network.

The fixture is written here, into tmp_path, with pyogrio: a prefecture zip (13, Tokyo) holding two municipalities' zoning layers and one other
A55 layer that is never read, and a data list with each municipality's reference date. Its Japanese zone names are the loader's own escapes, so
no literal CJK character is committed (the language rule). What is held: one row per polygon with its codes, ratios, reference date and a
MultiPolygon in EPSG:4326, longitude first; the code list pairs each code with its statutory zone and group; a repaired polygon, a projected
layer and a layer without a .cpg or a CRS; a file that differs from the profile is refused; both tables are replaced whole through a staging
copy in `staging`; the frozen schema refuses a new column; the aggregate's SQL and its check; the fetch is polite and sequential.
"""

import datetime as dt
import json
import re
import warnings
import zipfile

import dlt
import duckdb
import geopandas as gpd
import openpyxl
import pyogrio
import pytest
import shapely
from dlt.pipeline.exceptions import PipelineStepFailed
from shapely.geometry import Polygon, box

from dt.ingest import ksj_zoning as kz

SHA = "0" * 64
NAME = {en: ja for ja, en, _ in kz.ZONES}
LOW_RISE_1 = NAME["category I exclusively low-rise residential zone"]
RESIDENTIAL_1 = NAME["category I residential zone"]
NEIGHBOURHOOD = NAME["neighbourhood commercial zone"]
INDUSTRIAL = NAME["industrial zone"]
# The residential zone written as files may write it: a full-width digit for 'category 1', and a trailing space.
RESIDENTIAL_1_AS_WRITTEN = RESIDENTIAL_1.replace("\u4e00", "\uff11") + " "
# A bow-tie: a self-intersecting ring, which make_valid turns into two triangles.
BOW_TIE = Polygon([(139.70, 35.70), (139.71, 35.71), (139.71, 35.70), (139.70, 35.71)])


def _layer_a():
    """13101: four features, UTF-8 with a .cpg, JGD2011 geographic, every field (the code six digits, with its check digit)."""
    return gpd.GeoDataFrame(
        {
            "Citycode": ["131016"] * 4,
            "YoutoID": [1, 5, 12, 9],
            "YoutoName": [LOW_RISE_1, RESIDENTIAL_1_AS_WRITTEN, INDUSTRIAL, NEIGHBOURHOOD],
            "Kenpei": [60.0, 0.0, 60.0, 80.0],
            "Yoseki": [200.0, 0.0, 200.0, 300.0],
        },
        geometry=[box(139.74, 35.68, 139.76, 35.69), box(139.76, 35.68, 139.77, 35.69), BOW_TIE, None],
        crs="EPSG:6668",
    )


def _layer_b():
    """13102: one feature, Shift-JIS with no .cpg and no CRS; its fields in lower case, the code a number of five digits, no ratios."""
    return gpd.GeoDataFrame(
        {"citycode": [13102], "youtoid": [1], "youtoname": [LOW_RISE_1]},
        geometry=[box(139.77, 35.67, 139.78, 35.68)],
        crs=None,
    )


def _planning_area():
    return gpd.GeoDataFrame({"Citycode": ["131016"]}, geometry=[box(139.6, 35.6, 139.9, 35.8)], crs="EPSG:6668")


def _write(folder, name, frame, encoding="UTF-8", cpg=True):
    folder.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings():  # a layer with no CRS is the point of one fixture: pyogrio's warning about it is expected
        warnings.simplefilter("ignore", UserWarning)
        pyogrio.write_dataframe(frame, folder / f"{name}.shp", encoding=encoding)
    if not cpg:
        (folder / f"{name}.cpg").unlink(missing_ok=True)
    return sorted(folder.glob(f"{name}.*"))


def _zip(tmp_path, layers, pref="13"):
    """A prefecture zip as the published one is laid out: a folder, and the parts of each layer in it."""
    src = tmp_path / "layers"
    path = tmp_path / kz.file_name(pref)
    with zipfile.ZipFile(path, "w") as zf:
        for name, frame, kw in layers:
            for part in _write(src / name, name, frame, **kw):
                zf.write(part, f"A55-24_{pref}000_SHP/{name}/{part.name}")
    return path


def _tokyo(tmp_path):
    return _zip(
        tmp_path,
        [
            ("13101_youto", _layer_a(), {}),
            ("13102_youto", _layer_b(), {"encoding": "cp932", "cpg": False}),
            ("13101_tokei", _planning_area(), {}),
        ],
    )


def _datalist(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["a list of the municipalities"])
    ws.append(["No", "prefecture", "municipality " + kz.CODE_HEADER, "name", kz.DATE_HEADERS[0] + "\u65e5"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


DATES = {"13101": dt.date(2024, 3, 31), "13102": dt.date(2024, 4, 1)}


def _rows(tmp_path, zip_path=None, dates=None, pref="13"):
    tally = kz.new_tally()
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    rows = list(kz.zoning_rows(zip_path or _tokyo(tmp_path), pref, DATES if dates is None else dates, tally, work))
    return rows, tally


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
def test_one_row_per_polygon_of_the_zoning_layers_only_with_its_codes_ratios_and_reference_date(tmp_path):
    rows, tally = _rows(tmp_path)
    assert [(r["layer"], r["feature_no"]) for r in rows] == [("13101_youto", 1), ("13101_youto", 2), ("13101_youto", 3), ("13102_youto", 1)]
    assert set(rows[0]) == set(kz.COLUMNS["ksj_zoning"]) - {"source_id", "source_sha256", "load_batch_id", "_dlt_load_id", "_dlt_id"}
    assert [r["municipality_code"] for r in rows] == ["13101", "13101", "13101", "13102"]   # six digits lose the check digit; a number gets its zero
    assert [r["youto_code"] for r in rows] == [1, 5, 12, 1]
    assert [(r["building_coverage_pct"], r["floor_area_ratio_pct"]) for r in rows] == [(60.0, 200.0), (None, None), (60.0, 200.0), (None, None)]
    assert [r["reference_date"] for r in rows] == [DATES["13101"]] * 3 + [DATES["13102"]]
    assert {r["source_file"] for r in rows} == {"A55-24_13000_SHP.zip"}
    assert (tally["rows"], tally["no_geometry"], tally["layers"]) == (4, 1, 2)   # the feature with no geometry is left out; the planning area is not read
    assert tally["municipalities"] == {"13101", "13102"} and tally["undated"] == set()


def test_the_geometry_is_a_multipolygon_in_epsg_4326_longitude_first_and_a_bow_tie_is_repaired(tmp_path):
    rows, _ = _rows(tmp_path)
    for r in rows:
        srid, wkt = r["geometry"].split(";")
        geom = shapely.from_wkt(wkt)
        assert srid == "SRID=4326" and geom.geom_type == "MultiPolygon" and geom.is_valid
        x0, y0, _, _ = geom.bounds
        assert 139 < x0 < 140 and 35 < y0 < 36
    assert shapely.from_wkt(rows[0]["geometry"].split(";")[1]).equals(box(139.74, 35.68, 139.76, 35.69))
    repaired = shapely.from_wkt(rows[2]["geometry"].split(";")[1])
    assert len(repaired.geoms) == 2 and repaired.area == pytest.approx(2 * 0.5 * 0.01 * 0.005)   # two triangles


def test_a_projected_layer_is_transformed_to_geographic_coordinates(tmp_path):
    frame = _layer_a().iloc[:1].to_crs(6677)   # JGD2011, Japan Plane Rectangular CS IX
    rows, _ = _rows(tmp_path, _zip(tmp_path, [("13101_youto", frame, {})]))
    got = shapely.from_wkt(rows[0]["geometry"].split(";")[1])
    assert got.symmetric_difference(box(139.74, 35.68, 139.76, 35.69)).area < 1e-10   # the round trip through the plane, to well under a metre


def test_the_code_list_pairs_each_code_with_its_statutory_zone_and_group(tmp_path):
    _, tally = _rows(tmp_path)
    lookup = kz.lookup_rows(tally["names"])
    assert [(r["code"], r["name_en"], r["zone_group"]) for r in lookup] == [
        (1, "category I exclusively low-rise residential zone", "residential"),
        (5, "category I residential zone", "residential"),     # its name as written: a full-width digit and a space
        (9, "neighbourhood commercial zone", "commercial"),    # a code the files use, though its only feature has no geometry
        (12, "industrial zone", "industrial"),
    ]
    assert lookup[1]["name_ja"] == RESIDENTIAL_1
    assert len(kz.ZONES) == 13 and {g for _, _, g in kz.ZONES} == set(kz.GROUPS)
    assert len({ja for ja, _, _ in kz.ZONES}) == 13 and all(kz.zone_name(ja) == ja for ja, _, _ in kz.ZONES)


def _with(frame, column, index, value):
    frame = frame.copy()
    frame.loc[index, column] = value
    return frame


@pytest.mark.parametrize(
    "layer, pref, match",
    [
        (_with(_layer_a(), "YoutoName", 0, "a zone the act does not name"), "13", "none of the thirteen zones"),
        (_with(_layer_a(), "YoutoName", 1, LOW_RISE_1), "13", "one zone has two codes"),
        (_with(_layer_a(), "YoutoName", 1, INDUSTRIAL).assign(YoutoID=[1, 1, 12, 9]), "13", "is named .* here and .* before"),
        (_with(_layer_a(), "Kenpei", 0, 0.6), "13", "building_coverage_pct 0.6 is outside"),
        (_layer_a().drop(columns="YoutoName"), "13", r"no field for \['youto_name'\]; the layer has"),
        (_layer_a(), "14", "is not one of prefecture 14"),
        (_layer_a().set_geometry(_layer_a().geometry.map(lambda g: shapely.transform(g, lambda c: c[:, ::-1]) if g else g)), "13", "outside Japan"),
    ],
)
def test_a_layer_that_differs_from_the_profile_is_refused(tmp_path, layer, pref, match):
    with pytest.raises(kz.Refused, match=match):
        _rows(tmp_path, _zip(tmp_path, [("13101_youto", layer, {})], pref="13"), pref=pref)


def test_a_zip_with_no_zoning_layer_or_no_zip_is_refused(tmp_path):
    with pytest.raises(kz.Refused, match="no zoning layer"):
        _rows(tmp_path, _zip(tmp_path, [("13101_tokei", _planning_area(), {})]))
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(kz.Refused, match="not a zip"):
        _rows(tmp_path, bad)


# ---- the data list -----------------------------------------------------------------------------------------------------------------------
def test_the_data_list_gives_each_municipality_its_reference_date(tmp_path):
    path = _datalist(tmp_path / kz.DATALIST, [[1, "Tokyo", "131016", "Chiyoda", dt.datetime(2024, 3, 31)], [2, "Tokyo", 131024, "Chuo", "R6.4.1"],
                                               [3, "Tokyo", "131032", "Minato", None]])
    assert kz.reference_dates(path) == DATES
    five = _datalist(tmp_path / "five.xlsx", [[1, "Hokkaido", 1100, "Sapporo", "2024/3/31"], [2, "Tokyo", "13101", "Chiyoda", "2024-03-31"]])
    assert kz.reference_dates(five) == {"01100": dt.date(2024, 3, 31), "13101": dt.date(2024, 3, 31)}   # five digits: 1100 is 01100


def test_a_data_list_with_two_dates_for_a_municipality_or_without_its_columns_is_refused(tmp_path):
    twice = _datalist(tmp_path / "twice.xlsx", [[1, "Tokyo", "13101", "Chiyoda", "2024/3/31"], [2, "Tokyo", "13101", "Chiyoda", "2024/4/1"]])
    with pytest.raises(kz.Refused, match="two reference dates"):
        kz.reference_dates(twice)
    wb = openpyxl.Workbook()
    wb.active.append(["code", "date"])
    wb.active.append(["13101", "2024/3/31"])
    wb.save(tmp_path / "plain.xlsx")
    with pytest.raises(kz.Refused, match="no sheet has a code column"):
        kz.reference_dates(tmp_path / "plain.xlsx")


@pytest.mark.parametrize(
    "cell, want",
    [
        (dt.datetime(2024, 3, 31, 0, 0), dt.date(2024, 3, 31)),
        ("2024/3/31", dt.date(2024, 3, 31)),
        ("2024.03.31", dt.date(2024, 3, 31)),
        ("2024" + kz._YEAR + "3" + kz._MONTH + "31" + kz._DAY, dt.date(2024, 3, 31)),
        ("R6.3.31", dt.date(2024, 3, 31)),
        ("\u4ee4\u548c" + kz._FIRST_YEAR + kz._YEAR + "5" + kz._MONTH + "1" + kz._DAY, dt.date(2019, 5, 1)),   # Reiwa 1
        ("H31.4.30", dt.date(2019, 4, 30)),
        ("2024/2/30", None),
        ("unknown", None),
        (20240331, None),
    ],
)
def test_a_reference_date_is_read_as_the_list_writes_it(cell, want):
    assert kz.as_date(cell) == want


# ---- the load --------------------------------------------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _data(tmp_path, batch=7):
    zip_path = _tokyo(tmp_path)
    tally = kz.new_tally()
    work = tmp_path / f"work_{batch}"
    work.mkdir()
    rows = list(kz.zoning_rows(zip_path, "13", DATES, tally, work))
    return {"ksj_zoning": list(kz.items(rows, {zip_path.name: SHA}, batch)), "ksj_zoning_youto": kz.lookup_rows(tally["names"])}


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(credentials=str(tmp_path / "warehouse.duckdb"), **kz.destination_options())
    return kz.run(data, destination, tmp_path / f"dlt_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


def test_a_load_writes_both_tables_with_dlts_load_id_and_the_provenance(tmp_path):
    data = _data(tmp_path)
    load_id = _load(tmp_path, data)
    for t in kz.TABLES:
        assert _query(tmp_path, f"SELECT count(*), count(DISTINCT _dlt_load_id), min(_dlt_load_id) FROM public_data.{t}") == [(len(data[t]), 1, load_id)], t
    assert _query(tmp_path, "SELECT DISTINCT source_id, source_sha256, load_batch_id FROM public_data.ksj_zoning") == [(kz.SOURCE_ID, SHA, 7)]
    assert _query(tmp_path, "SELECT reference_date FROM public_data.ksj_zoning WHERE municipality_code = '13102'") == [(DATES["13102"],)]
    assert _query(tmp_path, "SELECT count(*) FROM public_data.ksj_zoning WHERE building_coverage_pct IS NULL") == [(2,)]
    (geometry,) = _query(tmp_path, "SELECT geometry FROM public_data.ksj_zoning WHERE youto_code = 12")[0]
    assert geometry.startswith("SRID=4326;MULTIPOLYGON (((")
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [(load_id, kz.PIPELINE, 0)]


def test_the_columns_are_the_declared_ones_in_their_order(tmp_path):
    _load(tmp_path, _data(tmp_path))
    for t in kz.TABLES:
        cols = [c for (c,) in _query(tmp_path, f"SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' AND table_name = '{t}' ORDER BY ordinal_position")]
        assert cols == list(kz.COLUMNS[t]), t


def test_both_tables_are_replaced_through_a_staging_copy_in_the_scratch_schema(tmp_path):
    _load(tmp_path, _data(tmp_path, batch=7), run=1)
    second = _load(tmp_path, _data(tmp_path, batch=8), run=2)
    assert _query(tmp_path, "SELECT DISTINCT load_batch_id, _dlt_load_id FROM public_data.ksj_zoning") == [(8, second)]
    assert _query(tmp_path, "SELECT count(*) FROM public_data.ksj_zoning_youto") == [(4,)]   # replaced, not appended
    tables = {f"{s}.{t}" for s, t in _query(tmp_path, "SELECT table_schema, table_name FROM information_schema.tables") if s in ("public_data", "staging")}
    assert tables <= set(kz.RELATIONS)
    assert {f"staging.{t}" for t in kz.TABLES} <= tables


def test_the_frozen_schema_refuses_a_new_column_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _data(tmp_path))
    before = _query(tmp_path, "SELECT * FROM public_data.ksj_zoning ORDER BY layer, feature_no")
    data = _data(tmp_path, batch=8)
    for row in data["ksj_zoning"]:
        row["extra_column"] = "x"
    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, data, run=2)
    assert _query(tmp_path, "SELECT * FROM public_data.ksj_zoning ORDER BY layer, feature_no") == before
    with pytest.raises(kz.Refused, match="every table"):
        kz.source({"ksj_zoning": []})


def test_the_landed_check_counts_each_table_by_its_own_name_and_runs_on_duckdb(tmp_path):
    import re

    from dt.db import bind

    named = re.findall(r"SELECT \d+(?: o)?, '(\w+)'(?: t)?, count\(\*\)(?: n)? FROM public_data\.(\w+) WHERE", kz.LANDED_SQL)
    assert [a for a, _ in named] == [b for _, b in named] == list(kz.TABLES)
    data = _data(tmp_path)
    load_id = _load(tmp_path, data)
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        (got,) = c.execute(bind(kz.LANDED_SQL, {"load": load_id})).fetchone()
    assert got == kz.expected_landed({t: len(data[t]) for t in kz.TABLES}) == "ksj_zoning=4,ksj_zoning_youto=4"


# ---- the aggregate ---------------------------------------------------------------------------------------------------------------------
def test_the_aggregate_is_rebuilt_in_one_batch_from_the_loads_polygons_on_the_half_mesh_lattice():
    sql = " ".join(kz.MESH500_SQL.split())
    assert sql.index("TRUNCATE public_data.ksj_zoning_mesh500;") < sql.index("INSERT INTO public_data.ksj_zoning_mesh500")
    columns = re.search(r"INSERT INTO public_data\.ksj_zoning_mesh500 \(([^)]*)\)", sql).group(1)
    assert [c.strip() for c in columns.split(",")] == list(kz.AGGREGATE_COLUMNS)
    for part in ("* 240)::int - 1", "* 240)::int + 1", "* 160)::int - 1", "* 160)::int + 1", "grid.mesh_code_from_index(li, lj)",
                 "grid.cell_geom(grid.mesh_code_from_index(li, lj))", "ST_Area(ST_Intersection(z.geometry, c.cell)::geography)", "a.m2 > 0",
                 "z._dlt_load_id = %(load)s", "GROUP BY c.mesh_code, y.zone_group"):
        assert part in sql, part
    assert sql.count(";") == 2 and "BEGIN" not in sql and "COMMIT" not in sql      # one simple query: one implicit transaction
    assert {f.split("(")[0] for f in kz.GRID_FUNCTIONS} == set(re.findall(r"grid\.\w+", sql))


def test_the_aggregates_check_refuses_an_area_that_is_not_the_polygons():
    assert kz.mesh500_counts("12,9,1000000.0,1000000.4") == (12, 9)
    with pytest.raises(kz.Refused, match="not the polygons'"):
        kz.mesh500_counts("12,9,900000.0,1000000.0")
    with pytest.raises(kz.Refused):
        kz.mesh500_counts("0,0,0,0")


# ---- the files and the operator's run ------------------------------------------------------------------------------------------------------
class _Client:
    def __init__(self, body=b"PK\x03\x04 a zip"):
        self.urls, self.body = [], body

    def get(self, url):
        self.urls.append(url)
        return self.body, {}


def test_the_fetch_asks_for_each_missing_zip_in_turn_and_records_the_retrieval(tmp_path):
    base = tmp_path.joinpath("data", *kz.RAW_DIR)
    base.mkdir(parents=True)
    (base / kz.file_name("02")).write_bytes(b"PK already here")
    client = _Client()
    record = kz.fetch(tmp_path, client=client, prefectures=("01", "02", "47"), now=dt.datetime(2026, 12, 16, tzinfo=dt.UTC))
    assert client.urls == [kz.FILE_URL.format(pref="01"), kz.FILE_URL.format(pref="47")]
    assert client.urls[0] == "https://nlftp.mlit.go.jp/ksj/gml/data/A55/A55-24/A55-24_01000_SHP.zip"
    assert json.loads((base / "retrieval.json").read_text(encoding="utf-8")) == record and record["retrieved_at"].startswith("2026-12-16")
    with pytest.raises(kz.Refused, match="not a zip"):
        kz.fetch(tmp_path, client=_Client(b"<html>"), prefectures=("03",))
    assert kz.GAP_SECONDS >= 1.5 and len(kz.PREFECTURES) == 47


def test_read_needs_every_zip_and_the_data_list_pinned(tmp_path, monkeypatch):
    monkeypatch.setattr(kz, "PREFECTURES", ("13",))
    base = tmp_path.joinpath("data", *kz.RAW_DIR)
    base.mkdir(parents=True)
    with pytest.raises(SystemExit, match="not on disk: A55-24_13000_SHP.zip, A55_R6_datalist.xlsx"):
        kz.read(tmp_path, verify=lambda p: SHA)
    _tokyo(tmp_path).rename(base / kz.file_name("13"))
    _datalist(base / kz.DATALIST, [[1, "Tokyo", "13101", "Chiyoda", "2024/3/31"]])
    verified = []
    files, sha, dates = kz.read(tmp_path, verify=lambda p: verified.append(p.name) or SHA)
    assert files == [("13", base / kz.file_name("13"))] and sha == {kz.file_name("13"): SHA} and dates == {"13101": dt.date(2024, 3, 31)}
    assert verified == [kz.file_name("13"), kz.DATALIST]
    tally = kz.new_tally()
    assert len(list(kz.all_rows(files, dates, tally))) == 4 and tally["undated"] == {"13102"}
    assert any("13102" in line for line in kz.summary(tally))


def test_the_load_needs_an_explicit_write(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        kz.main(["--load"])


def test_the_privileges_checked_before_a_write_are_what_the_load_runs():
    assert {r for r, p in kz.PRIVILEGES if p == "TRUNCATE"} == {f"{s}.{t}" for s in ("public_data", "staging") for t in kz.TABLES} | {
        "public_data.ksj_zoning_mesh500"
    }
    assert {r for r, p in kz.PRIVILEGES if p == "INSERT"} == set(kz.RELATIONS)


def test_the_catalogue_row_carries_the_licence_attribution_and_restriction():
    from dt.db import bind

    sql = bind(kz.CATALOGUE_SQL, kz.catalogue_params(47, 948_000_000, "2026-12-16"))
    for part in (kz.SOURCE_ID, kz.PAGE, "CC-BY-4.0", kz.TERMS_URL, kz.ATTRIBUTION, "not for building confirmation", "data/zoning/ksj/"):
        assert part in sql, part
    # 'urban planning decision data', as the item page names it, and '...) processed by us'
    assert "\uff08\u90fd\u5e02\u8a08\u753b\u6c7a\u5b9a\u60c5\u5831\u30c7\u30fc\u30bf\uff09" in kz.ATTRIBUTION
    assert kz.ATTRIBUTION.endswith(kz.PAGE + "\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210")
