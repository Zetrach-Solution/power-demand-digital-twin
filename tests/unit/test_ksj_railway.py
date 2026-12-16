"""dt/ingest/ksj_railway.py: KSJ N02 railway and S12 station ridership, read from the published zips' GeoJSON members and loaded through dlt on
its duckdb destination in tmp_path: no server, no network.

The fixtures (tests/fixtures/ksj/) are a few synthetic features in the layout of the published GeoJSON members, their names romanised
placeholders so that no literal CJK character is committed (the language rule); each test zips them as the
published files are laid out (a UTF-8 folder). What is held: the counts, columns and codes of each table; the geometry is a LineString in
EPSG:4326, longitude first; the ridership is one row per station and year; a file that differs from the profile is refused and loads nothing;
every table is replaced whole through a staging copy in `staging`; the frozen schema refuses a new column; and the catalogue row is bound.
"""

import io
import json
import pathlib
import zipfile

import dlt
import duckdb
import pytest
import shapely
from dlt.pipeline.exceptions import PipelineStepFailed

from dt.ingest import ksj_railway as kr

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "ksj"
SECTIONS, STATIONS, RIDERSHIP = (FIXTURES / f"{n}.geojson" for n in ("N02-25_RailroadSection", "N02-25_Station", "S12-24_NumberOfPassengers"))
YEARS = kr.LAST_YEAR - kr.FIRST_YEAR + 1
SHA = "0" * 64


def _zip(members):
    """A zip laid out as the published one: each member under a UTF-8 folder, and a Shift-JIS copy beside it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, raw in members.items():
            zf.writestr(f"UTF-8/{name}", raw)
            zf.writestr(f"Shift-JIS/{name}", b"not read")
    return buf.getvalue()


def _n02(sections=None, stations=None):
    return _zip({"N02-25_RailroadSection.geojson": sections or SECTIONS.read_bytes(), "N02-25_Station.geojson": stations or STATIONS.read_bytes()})


def _s12(raw=None):
    return _zip({"S12-24_NumberOfPassengers.geojson": raw or RIDERSHIP.read_bytes()})


def _edited(path, edit):
    doc = json.loads(path.read_text(encoding="utf-8"))
    edit(doc)
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")


def _data(n02=None, s12=None, batch=7):
    n02, s12 = n02 or _n02(), s12 or _s12()
    rows = {"ksj_railway_line": kr.lines(n02), "ksj_railway_station": kr.stations(n02), "ksj_station_ridership": kr.ridership(s12)}
    return {t: kr.items(t, rows[t], SHA, batch) for t in kr.DATA_TABLES} | {t: kr.lookup_rows(t) for t in kr.LOOKUPS}


@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(credentials=str(tmp_path / "warehouse.duckdb"), **kr.destination_options())
    return kr.run(data, destination, tmp_path / f"work_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
def test_the_sections_keep_their_codes_names_and_a_linestring_in_epsg_4326():
    rows = kr.lines(_n02())
    assert [r["feature_no"] for r in rows] == [1, 2, 3]
    assert [(r["railway_class_code"], r["institution_type_code"]) for r in rows] == [(11, 2), (11, 2), (12, 4)]
    assert set(rows[0]) == {"feature_no", "railway_class_code", "institution_type_code", "line_name", "operator_name", "geometry"}
    srid, wkt = rows[0]["geometry"].split(";")
    geom = shapely.from_wkt(wkt)
    assert srid == "SRID=4326" and geom.geom_type == "LineString" and len(geom.coords) == 3
    lon, lat = geom.coords[0]
    assert 139 < lon < 140 and 35 < lat < 36  # longitude first, as GeoJSON and EPSG:4326 in PostGIS take it


def test_a_station_on_n_lines_has_n_rows_sharing_its_group_code():
    rows = kr.stations(_n02())
    assert len(rows) == 5 and len({r["station_code"] for r in rows}) == 5
    groups = {}
    for r in rows:
        groups.setdefault(r["station_group_code"], []).append(r["station_code"])
    assert sorted(len(v) for v in groups.values()) == [1, 1, 3]  # one station group served by three lines
    assert all(shapely.from_wkt(r["geometry"].split(";")[1]).geom_type == "LineString" for r in rows)
    assert {"station_name", "station_code", "station_group_code"} <= set(rows[0])


def test_the_ridership_is_one_row_per_station_and_year_with_its_two_codes():
    rows = kr.ridership(_s12())
    assert len(rows) == 5 * YEARS
    assert len({(r["station_code"], r["year"]) for r in rows}) == len(rows)
    assert {r["year"] for r in rows} == set(range(2011, 2024))
    assert set(rows[0]) == {"station_code", "year", "passengers_per_day", "duplicate_code", "data_code"}
    assert {r["duplicate_code"] for r in rows} == {1, 2} and {r["data_code"] for r in rows} == {1, 3}
    closed = [r for r in rows if r["data_code"] == 3]
    assert {(r["station_code"], r["year"], r["passengers_per_day"]) for r in closed} == {("003101", 2011, 0), ("003101", 2012, 0)}
    copy = {r["station_code"] for r in rows if r["duplicate_code"] == 2}
    assert copy == {"003200"}  # the copy of the shared station: left out of a total


def test_s12s_attribute_codes_run_four_per_year_from_2011():
    assert kr.s12_year_keys(2011) == ("S12_006", "S12_007", "S12_008", "S12_009")
    assert kr.s12_year_keys(2023) == ("S12_054", "S12_055", "S12_056", "S12_057")
    assert len(kr.S12_KEYS) == 7 + 4 * YEARS


def test_the_code_lists_keep_the_source_codes():
    assert [r["code"] for r in kr.lookup_rows("ksj_railway_class")] == [11, 12, 13, 14, 15, 16, 17, 21, 22, 23, 24, 25]
    assert [r["code"] for r in kr.lookup_rows("ksj_institution_type")] == [1, 2, 3, 4, 5]
    assert [r["code"] for r in kr.lookup_rows("ksj_ridership_duplicate_code")] == [1, 2]
    assert [r["code"] for r in kr.lookup_rows("ksj_ridership_data_code")] == [1, 2, 3]


def _set(index, key, value):
    def edit(doc):
        doc["features"][index]["properties"][key] = value

    return edit


@pytest.mark.parametrize(
    "build, match",
    [
        (lambda: kr.lines(_n02(sections=_edited(SECTIONS, _set(0, "N02_001", "99")))), "railway class 99 is not in its code list"),
        (lambda: kr.lines(_n02(sections=_edited(SECTIONS, _set(1, "N02_006", "x")))), r"unexpected \['N02_006'\]"),
        (lambda: kr.stations(_n02(stations=_edited(STATIONS, _set(2, "N02_005c", "003100")))), "station code 003100 repeats"),
        (lambda: kr.stations(_n02(stations=_edited(STATIONS, _set(0, "N02_005g", "31")))), "not six digits"),
        (lambda: kr.ridership(_s12(_edited(RIDERSHIP, _set(0, "S12_007", 9)))), "data code of 2011 9 is not in its code list"),
        (lambda: kr.ridership(_s12(_edited(RIDERSHIP, lambda d: d["features"][0]["properties"].pop("S12_057")))), "missing"),
        (lambda: kr.ridership(_s12(_edited(RIDERSHIP, _set(0, "S12_009", "n/a")))), "not a whole number"),
        (lambda: kr.lines(_zip({"other.geojson": b"{}"})), "expected one member"),
        (lambda: kr.lines(b"not a zip"), "not a zip"),
    ],
)
def test_a_file_that_differs_from_the_profile_is_refused(build, match):
    with pytest.raises(kr.Refused, match=match):
        build()


def test_a_swapped_axis_or_a_point_geometry_is_refused():
    def swap(doc):
        g = doc["features"][0]["geometry"]
        g["coordinates"] = [[lat, lon] for lon, lat in g["coordinates"]]

    with pytest.raises(kr.Refused, match="outside Japan"):
        kr.lines(_n02(sections=_edited(SECTIONS, swap)))

    def point(doc):
        doc["features"][0]["geometry"] = {"type": "Point", "coordinates": [139.7, 35.6]}

    with pytest.raises(kr.Refused, match="not a LineString"):
        kr.stations(_n02(stations=_edited(STATIONS, point)))


# ---- the load --------------------------------------------------------------------------------------------------------------------------
def test_a_load_writes_every_table_with_dlts_load_id(tmp_path):
    data = _data()
    load_id = _load(tmp_path, data)
    for t in kr.TABLES:
        assert _query(tmp_path, f"SELECT count(*), count(DISTINCT _dlt_load_id), min(_dlt_load_id) FROM public_data.{t}") == [(len(data[t]), 1, load_id)], t
    assert _query(tmp_path, "SELECT count(*) FROM public_data.ksj_railway_line") == [(3,)]
    assert _query(tmp_path, "SELECT count(*) FROM public_data.ksj_station_ridership") == [(5 * YEARS,)]
    assert _query(tmp_path, "SELECT DISTINCT source_id, source_sha256, load_batch_id FROM public_data.ksj_station_ridership") == [
        ("mlit_ksj_s12_2024", SHA, 7)
    ]
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [(load_id, kr.PIPELINE, 0)]
    (geometry,) = _query(tmp_path, "SELECT geometry FROM public_data.ksj_railway_station WHERE station_code = '003201'")[0]
    assert geometry.startswith("SRID=4326;LINESTRING(")
    # a total of the year counts each passenger once: the duplicate's row is left out
    total = _query(tmp_path, "SELECT sum(passengers_per_day) FROM public_data.ksj_station_ridership WHERE year = 2023 AND duplicate_code = 1")
    assert total == [(sum(1000 * k + 12 for k in (1, 2, 4, 5)),)]


def test_the_columns_are_the_declared_ones_in_their_order(tmp_path):
    _load(tmp_path, _data())
    for t in kr.TABLES:
        cols = [c for (c,) in _query(tmp_path, f"SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' AND table_name = '{t}' ORDER BY ordinal_position")]
        assert cols == list(kr.COLUMNS[t]), t


def test_every_table_is_replaced_through_a_staging_copy_in_the_scratch_schema(tmp_path):
    _load(tmp_path, _data(batch=7), run=1)
    second = _load(tmp_path, _data(batch=8), run=2)
    assert _query(tmp_path, "SELECT DISTINCT load_batch_id, _dlt_load_id FROM public_data.ksj_railway_line") == [(8, second)]
    assert _query(tmp_path, "SELECT count(*) FROM public_data.ksj_railway_class") == [(len(kr.RAILWAY_CLASS),)]   # replaced, not appended
    tables = {f"{s}.{t}" for s, t in _query(tmp_path, "SELECT table_schema, table_name FROM information_schema.tables") if s in ("public_data", "staging")}
    assert tables <= set(kr.RELATIONS)  # every relation the migration makes, and no other
    assert {f"staging.{t}" for t in kr.TABLES} <= tables


def test_a_refused_file_loads_nothing_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _data())
    before = _query(tmp_path, "SELECT * FROM public_data.ksj_railway_station ORDER BY feature_no")
    with pytest.raises(kr.Refused):
        _data(n02=_n02(stations=_edited(STATIONS, _set(0, "N02_002", "9"))))
    with pytest.raises(kr.Refused, match="every table"):
        kr.source({t: v for t, v in _data().items() if t != "ksj_railway_class"})
    assert _query(tmp_path, "SELECT * FROM public_data.ksj_railway_station ORDER BY feature_no") == before


def test_the_frozen_schema_refuses_a_new_column_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _data())
    before = _query(tmp_path, "SELECT * FROM public_data.ksj_railway_line ORDER BY feature_no")
    data = _data(batch=8)
    for row in data["ksj_railway_line"]:
        row["extra_column"] = "x"
    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, data, run=2)
    assert _query(tmp_path, "SELECT * FROM public_data.ksj_railway_line ORDER BY feature_no") == before


def test_the_load_needs_an_explicit_write_and_the_postgres_destination_is_the_pilots(monkeypatch):
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
        kr.main(["--load"])
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    monkeypatch.setenv("DT_DSN", "postgresql://pgdt_platform@db.example:5433/pgdt_db")
    seen = {}
    real = dlt.destinations.postgres
    monkeypatch.setattr(dlt.destinations, "postgres", lambda **kw: seen.update(kw) or real(**kw))
    kr.postgres_destination()
    assert seen["create_indexes"] is False and seen["replace_strategy"] == "insert-from-staging" and seen["staging_dataset_name_layout"] == "staging"
    assert seen["credentials"] == {"database": "pgdt_db", "username": "pgdt_platform", "host": "db.example", "port": 5433}


def test_the_privileges_checked_before_a_write_are_what_dlt_runs():
    assert {r for r, p in kr.PRIVILEGES if p == "TRUNCATE"} == {f"{s}.{t}" for s in ("public_data", "staging") for t in kr.TABLES}
    assert {r for r, p in kr.PRIVILEGES if p == "INSERT"} == set(kr.RELATIONS)


def test_the_landed_check_counts_every_table_by_its_own_name_and_runs_on_duckdb(tmp_path):
    import re

    from dt.db import bind

    named = re.findall(r"SELECT \d+(?: o)?, '(\w+)'(?: t)?, count\(\*\)(?: n)? FROM public_data\.(\w+) WHERE", kr.LANDED_SQL)
    assert [a for a, _ in named] == [b for _, b in named] == list(kr.TABLES)
    data = _data()
    load_id = _load(tmp_path, data)
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:          # the statement as dt.db binds it
        (got,) = c.execute(bind(kr.LANDED_SQL, {"load": load_id})).fetchone()
    assert got == kr.expected_landed(data) and got.startswith("ksj_railway_line=3,")


def test_the_catalogue_rows_carry_the_licence_attribution_and_edition():
    from dt.db import bind

    for key, item in kr.ITEMS.items():
        sql = bind(kr.CATALOGUE_SQL, kr.catalogue_params(key, 123, "2026-12-16"))
        assert item["source_id"] in sql and item["download_url"] in sql and "CC-BY-4.0" in sql and kr.TERMS_URL in sql
        assert item["attribution"].endswith(item["page"] + "\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210")  # '...) processed by us'
        assert item["attribution"] in sql and "data/railway/ksj/" + item["file_name"] in sql
    # the item names, as the two pages write them: 'railway data' and 'station ridership data'
    assert "\uff08\u9244\u9053\u30c7\u30fc\u30bf\uff09" in kr.ITEMS["n02"]["attribution"]
    assert "\uff08\u99c5\u5225\u4e57\u964d\u5ba2\u6570\u30c7\u30fc\u30bf\uff09" in kr.ITEMS["s12"]["attribution"]
