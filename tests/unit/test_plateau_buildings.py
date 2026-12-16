"""dt/ingest/plateau_buildings.py: PLATEAU buildings read from a city's CityGML zip by range requests, written to an Iceberg table, and
aggregated on the half mesh into the warehouse through dlt. No network, no server: the zip is built in memory and read through a fetch
function that serves its byte ranges, the lake is PyIceberg's SqlCatalog over SQLite in tmp_path, and the warehouse is dlt's duckdb destination.

The fixtures (tests/fixtures/plateau/) are synthetic, in the layout of a PLATEAU 3.x bldg member and its Building_usage code list (the labels
romanised placeholders, so no literal CJK character is committed): four buildings, one with a LOD0 footprint, one with only a LOD1 solid,
one with a roof edge and PLATEAU's marks for an unknown height and storey count, and one with no usage.
"""

import hashlib
import io
import json
import pathlib
import sys
import zipfile
import zlib

import dlt
import duckdb
import pytest
import shapely
from dlt.pipeline.exceptions import PipelineStepFailed
from pyiceberg.catalog.sql import SqlCatalog

from dt.grid import jis_mesh
from dt.ingest import plateau_buildings as pb

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "plateau"
GML = (FIXTURES / "53394411_bldg_6697_op.gml").read_bytes()
USAGE = (FIXTURES / "Building_usage.xml").read_bytes()
TOP = "13101_chiyoda-ku_city_2023_citygml_1_op/"
FILLER = b"".join(hashlib.sha256(str(k).encode()).digest() for k in range(2 * 65536))  # 4 MiB that do not compress


def _zip(gml=GML, usage=USAGE, second=True):
    """A city zip as PLATEAU lays it out: a bldg member, another theme's large member, a second bldg member, the code lists."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(TOP + "udx/bldg/53394411_bldg_6697_op.gml", gml)
        zf.writestr(TOP + "udx/tran/53394411_tran_6697_op.gml", FILLER, compress_type=zipfile.ZIP_STORED)
        if second:
            zf.writestr(TOP + "udx/bldg/53394421_bldg_6697_op.gml", gml.replace(b"bldg_a", b"bldg_b"))
        if usage is not None:
            zf.writestr(TOP + "codelists/Building_usage.xml", usage)
        zf.writestr(TOP + "README.txt", b"not read")
    return buf.getvalue()


def _serve(raw, log=None):
    """A fetch over `raw` as the polite client's get_range answers: (bytes, whole size)."""

    def fetch(start, stop):
        if log is not None:
            log.append((start, stop))
        return (raw[start:] if stop is None else raw[start:stop]), len(raw)

    return fetch


def _city(raw=None, tail=64 << 10):
    return pb.read_city(_serve(raw or _zip()), "13101", 2023, tail=tail)


@pytest.fixture
def catalog(tmp_path):
    warehouse = tmp_path / "lake"
    warehouse.mkdir()
    # PyIceberg 0.12's default PyArrowFileIO reads file:///C:/... as the path /C:/..., which Windows refuses; fsspec's local file system
    # reads it right. Elsewhere the default IO, the one the lake host runs, is the one tested.
    file_io = {"py-io-impl": "pyiceberg.io.fsspec.FsspecFileIO"} if sys.platform == "win32" else {}
    cat = SqlCatalog("test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri(), **file_io)
    pb.ensure_tables(cat)
    return cat


# ---- the catalogue ---------------------------------------------------------------------------------------------------------------------
def _entry(city, year, url=None, **more):
    return {pb.CITY_KEY: city, pb.YEAR_KEY: year, pb.ZIP_KEY: url or f"https://assets.example/{city}_{year}_citygml.zip", **more}


def test_the_selection_keeps_each_citys_newest_edition_with_a_zip():
    doc = {
        pb.LIST_KEY: [
            _entry("13101", 2022),
            _entry("13101", 2023),
            _entry("14100", 2023),  # a designated city, under its city code
            {pb.CITY_KEY: "13102", pb.YEAR_KEY: 2023, "url": "https://x.example/tileset.json"},  # no CityGML zip: another kind of entry
            _entry("13101", 2023, type_en="tran"),  # the same zip listed again under another theme
        ]
    }
    assert pb.selection(doc) == [
        {"municipality_code": "13101", "edition_year": 2023, "citygml_url": "https://assets.example/13101_2023_citygml.zip"},
        {"municipality_code": "14100", "edition_year": 2023, "citygml_url": "https://assets.example/14100_2023_citygml.zip"},
    ]
    assert pb.summary(pb.selection(doc)) == ["2 cities, the newest edition of each: 2023 2"]


@pytest.mark.parametrize(
    "doc, match",
    [
        ([], "not an object"),
        ({pb.LIST_KEY: [{"city": "13101", "zip": "https://a.example/a.zip"}]}, r"no entry names a zip under 'citygml_url'; the entries' keys are \['city', 'zip'\]"),
        ({pb.LIST_KEY: [_entry("1310", 2023)]}, "not a 5-digit city code"),
        ({pb.LIST_KEY: [_entry("13101", "latest")]}, "not a year"),
        ({pb.LIST_KEY: [_entry("13101", 2023, "http://a.example/a.zip")]}, "not the https address of a zip"),
        ({pb.LIST_KEY: [_entry("13101", 2023), _entry("13101", 2023, "https://b.example/b.zip")]}, "two zips for 2023"),
    ],
)
def test_a_catalogue_that_differs_from_its_profile_is_refused(doc, match):
    with pytest.raises(pb.Refused, match=match):
        pb.selection(doc)


# ---- reading the zip by ranges ---------------------------------------------------------------------------------------------------------
def test_only_the_central_directory_and_the_wanted_members_are_fetched():
    raw, log = _zip(), []
    f, codelist, each = pb.members(_serve(raw, log), tail=64 << 10)
    got = dict(each)
    assert sorted(got) == [TOP + "udx/bldg/53394411_bldg_6697_op.gml", TOP + "udx/bldg/53394421_bldg_6697_op.gml"]
    assert got[TOP + "udx/bldg/53394411_bldg_6697_op.gml"] == GML and codelist == USAGE
    assert log[0] == (-(64 << 10), None)  # the tail first: the central directory
    assert f.requests == len(log) == 2  # then the first bldg member; the second and the code list were in the tail
    assert f.fetched < len(FILLER) // 4 < f.size  # the other theme's 4 MiB were never read


def test_members_far_apart_are_read_by_separate_requests_and_near_ones_together():
    with zipfile.ZipFile(io.BytesIO(_zip())) as zf:
        bldg, usage = pb.wanted(zf)
    assert usage.filename.endswith("codelists/Building_usage.xml")
    assert [len(g) for _, _, g in pb.chunks(bldg)] == [1, 1]  # the other theme's member lies between them
    assert [len(g) for _, _, g in pb.chunks(bldg, gap=len(FILLER) + 4096)] == [2]
    assert [len(g) for _, _, g in pb.chunks(bldg, limit=1024)] == [1, 1]
    start, stop, _ = pb.chunks(bldg)[0]
    assert start == bldg[0].header_offset and stop > start + bldg[0].compress_size


def test_a_zip_without_buildings_or_code_list_is_refused():
    with pytest.raises(pb.Refused, match="Building_usage.xml"):
        pb.members(_serve(_zip(usage=None)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(TOP + "codelists/Building_usage.xml", USAGE)
    with pytest.raises(pb.Refused, match="no udx/bldg"):
        pb.members(_serve(buf.getvalue()))


def test_a_corrupt_member_fails_its_crc():
    raw = bytearray(_zip())
    with zipfile.ZipFile(io.BytesIO(bytes(raw))) as zf:
        info = zf.getinfo(TOP + "udx/bldg/53394411_bldg_6697_op.gml")
    at = info.header_offset + 30 + len(info.filename) + len(info.extra) + 10
    raw[at] ^= 0xFF
    with pytest.raises((zipfile.BadZipFile, zlib.error)):  # a bad CRC, or a stream that no longer inflates
        dict(pb.members(_serve(bytes(raw)))[2])


# ---- parsing ---------------------------------------------------------------------------------------------------------------------------
def _rows():
    rows, _, _ = _city()
    return {r["gml_id"]: r for r in rows}


def test_each_building_keeps_its_attributes_and_the_unknown_marks_are_null():
    rows = _rows()
    assert len(rows) == 8 and sorted(rows)[:4] == ["bldg_a0001", "bldg_a0002", "bldg_a0003", "bldg_a0004"]
    a = rows["bldg_a0001"]
    assert {k: a[k] for k in ("municipality_code", "edition_year", "survey_year", "building_city_code", "usage_code", "usage_label", "usage_group")} == {
        "municipality_code": "13101",
        "edition_year": 2023,
        "survey_year": 2021,
        "building_city_code": "13101",
        "usage_code": "411",
        "usage_label": "jutaku",
        "usage_group": "residential",
    }
    assert (a["measured_height_m"], a["storeys_above_ground"], a["storeys_below_ground"], a["year_of_construction"]) == (7.5, 2, 0, 1985)
    assert a["published_floor_area_m2"] == 380.0
    c = rows["bldg_a0003"]  # PLATEAU's marks: a height of -9999 and 9999 storeys are unknown
    assert (c["measured_height_m"], c["storeys_above_ground"], c["estimated_floor_area_m2"], c["usage_group"]) == (None, None, None, "commercial")
    d = rows["bldg_a0004"]  # no bldg:usage
    assert (d["usage_code"], d["usage_label"], d["usage_group"], d["published_floor_area_m2"]) == (None, None, "unknown", None)
    assert rows["bldg_b0001"]["source_member"].endswith("53394421_bldg_6697_op.gml")
    assert rows["bldg_a0001"]["source_sha256"] == hashlib.sha256(GML).hexdigest()


def test_the_footprint_is_lod0_else_the_roof_edge_else_the_base_of_the_lod1_solid():
    rows = _rows()
    assert {k: rows[k]["footprint_source"] for k in ("bldg_a0001", "bldg_a0002", "bldg_a0003", "bldg_a0004")} == {
        "bldg_a0001": "lod0_footprint",
        "bldg_a0002": "lod1_base",
        "bldg_a0003": "lod0_roofedge",
        "bldg_a0004": "lod0_footprint",
    }
    geom = shapely.from_wkb(rows["bldg_a0001"]["footprint_wkb"])
    assert geom.geom_type == "Polygon" and not geom.has_z
    lon, lat = geom.exterior.coords[0]
    assert 139 < lon < 140 and 35 < lat < 36  # longitude first: EPSG:4326 as PostGIS and DuckDB take it
    base = shapely.from_wkb(rows["bldg_a0002"]["footprint_wkb"])  # the solid's lowest face, not its roof or a wall
    assert base.bounds == pytest.approx((139.7665, 35.6812, 139.76672111, 35.68138026))


def test_the_area_is_geodesic_the_floor_area_is_footprint_times_storeys_and_the_mesh_is_the_centroids():
    rows = _rows()
    a, b = rows["bldg_a0001"], rows["bldg_a0002"]
    assert a["footprint_area_m2"] == pytest.approx(200.0, rel=0.01)  # 10 m by 20 m
    assert b["footprint_area_m2"] == pytest.approx(400.0, rel=0.01)  # 20 m by 20 m
    assert a["estimated_floor_area_m2"] == pytest.approx(2 * a["footprint_area_m2"])
    assert b["estimated_floor_area_m2"] == pytest.approx(5 * b["footprint_area_m2"])
    centre = shapely.from_wkb(a["footprint_wkb"]).centroid
    assert a["mesh_code"] == jis_mesh.mesh_code(centre.y, centre.x, 4) and len(a["mesh_code"]) == 9
    assert a["mesh_code"] != rows["bldg_a0003"]["mesh_code"]  # the third building lies in another half mesh


def test_the_city_row_counts_members_and_buildings_and_hashes_the_members():
    rows, city, f = _city()
    assert city == {
        "municipality_code": "13101",
        "edition_year": 2023,
        "zip_bytes": f.size,
        "gml_members": 2,
        "buildings": 8,
        "buildings_placed": 8,
        "source_sha256": city["source_sha256"],
    }
    again = _city()[1]
    assert again["source_sha256"] == city["source_sha256"] and len(city["source_sha256"]) == 64


@pytest.mark.parametrize(
    "edit, match",
    [
        (lambda g: g.replace(b">411<", b">499<"), "usage code '499'"),
        (lambda g: g.replace(b"<bldg:storeysAboveGround>2<", b"<bldg:storeysAboveGround>two<"), "storeysAboveGround 'two' is not a number"),
        (lambda g: g.replace(b"35.6810 139.7660 3.0 35.6810", b"139.7660 35.6810 3.0 35.6810"), "outside Japan"),
        (lambda g: g.replace(b'gml:id="bldg_a0002"', b'gml:id="bldg_a0001"'), "gml_id bldg_a0001 repeats"),
        (lambda g: g.replace(b"</core:CityModel>", b""), "not XML"),
    ],
)
def test_a_file_that_differs_from_the_profile_is_refused(edit, match):
    with pytest.raises(pb.Refused, match=match):
        _city(_zip(gml=edit(GML), second=False))


def test_the_code_list_gives_every_code_its_label():
    labels = pb.usage_labels(USAGE)
    assert sorted(labels) == sorted(pb.USAGE) and labels["441"] == "kojo"
    with pytest.raises(pb.Refused, match="defines no code"):
        pb.usage_labels(b'<gml:Dictionary xmlns:gml="http://www.opengis.net/gml"/>')


def test_the_attribution_is_the_licences_own_and_carries_the_page():
    assert pb.ATTRIBUTION == (
        "\u51fa\u5178\uff1a\u300c3D\u90fd\u5e02\u30e2\u30c7\u30eb\uff08Project PLATEAU\uff09\u300d\uff08\u56fd\u571f\u4ea4\u901a\u7701\u3001\u5404\u5730\u65b9\u516c\u5171\u56e3\u4f53\uff09"
        "\uff08https://www.mlit.go.jp/plateau/open-data/\uff09\u3092\u3082\u3068\u306b\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )
    assert pb.ATTRIBUTION.count(pb.PAGE) == 1 and pb.LICENSE == "PDL-1.0"


# ---- the lake --------------------------------------------------------------------------------------------------------------------------
def test_a_city_is_written_to_its_partition_and_marked_done(catalog):
    rows, city, _ = _city()
    pb.write_city(catalog, rows, city, "https://assets.example/13101.zip")
    table = catalog.load_table(pb.BUILDING_TABLE)
    assert [f.name for f in table.spec().fields] == ["municipality_code"]
    assert table.properties["license"] == "PDL-1.0" and table.properties["attribution"] == pb.ATTRIBUTION
    got = table.scan().to_arrow()
    assert got.num_rows == 8 and set(got.column("municipality_code").to_pylist()) == {"13101"}
    done = pb.lake_cities(catalog)
    assert done["13101"]["edition_year"] == 2023 and done["13101"]["citygml_url"] == "https://assets.example/13101.zip"
    chosen = [{"municipality_code": "13101", "edition_year": 2023}, {"municipality_code": "13102", "edition_year": 2023}]
    assert pb.due(chosen, done) == chosen[1:]
    assert pb.due([{"municipality_code": "13101", "edition_year": 2024}], done)  # a newer edition is due again
    assert pb.due(chosen, done, only=("13101",)) == chosen[:1]
    with pytest.raises(pb.Refused, match="not in the selection"):
        pb.due(chosen, done, only=("99999",))


def test_writing_a_city_again_replaces_its_partition_and_leaves_the_others(catalog):
    rows, city, _ = _city()
    pb.write_city(catalog, rows, city, "https://assets.example/13101.zip")
    other = [r | {"municipality_code": "13102"} for r in rows[:3]]
    pb.write_city(catalog, other, city | {"municipality_code": "13102", "buildings": 3}, "https://assets.example/13102.zip")
    pb.write_city(catalog, rows[:5], city | {"buildings": 5}, "https://assets.example/13101.zip")
    got = catalog.load_table(pb.BUILDING_TABLE).scan().to_arrow().group_by("municipality_code").aggregate([("gml_id", "count")])
    assert sorted(got.to_pylist(), key=lambda r: r["municipality_code"]) == [
        {"municipality_code": "13101", "gml_id_count": 5},
        {"municipality_code": "13102", "gml_id_count": 3},
    ]
    assert {c: r["buildings"] for c, r in pb.lake_cities(catalog).items()} == {"13101": 5, "13102": 3}
    with pytest.raises(pb.Refused, match="rows of another city"):
        pb.write_city(catalog, other, city, "https://assets.example/13101.zip")


# ---- the aggregate ---------------------------------------------------------------------------------------------------------------------
def test_the_aggregate_sums_each_mesh_by_usage_group_and_keeps_the_published_floor_area(catalog):
    rows, city, _ = _city()
    pb.write_city(catalog, rows, city, "https://assets.example/13101.zip")
    meshes, labels = pb.aggregate([pb.city_buildings(catalog, "13101")])
    by = {m["mesh_code"]: m for m in meshes}
    by_id = {r["gml_id"]: r for r in rows}
    a, b, c, d = (by_id[f"bldg_a000{k}"] for k in (1, 2, 3, 4))
    assert len(meshes) == 2 and a["mesh_code"] == b["mesh_code"] == d["mesh_code"] != c["mesh_code"]
    m = by[a["mesh_code"]]
    assert (m["buildings"], m["buildings_residential"], m["buildings_commercial"], m["buildings_unknown"]) == (6, 2, 2, 2)  # each building twice
    assert m["footprint_area_m2_residential"] == pytest.approx(2 * a["footprint_area_m2"])
    assert m["estimated_floor_area_m2_commercial"] == pytest.approx(2 * b["estimated_floor_area_m2"])
    assert (m["published_floor_area_m2"], m["buildings_with_published_floor_area"], m["buildings_without_estimate"]) == (760.0, 2, 0)
    n = by[c["mesh_code"]]
    assert (n["buildings"], n["buildings_commercial"], n["estimated_floor_area_m2_commercial"], n["buildings_without_estimate"]) == (2, 2, 0.0, 2)
    assert all(m["covered"] for m in meshes)
    assert labels[("411", "jutaku")] == 2 and ("461", "fumei") not in labels


def test_the_aggregate_adds_cities_that_share_a_mesh():
    import pyarrow as pa

    rows, _, _ = _city()
    t = pa.Table.from_pylist([{k: r[k] for k in pb.AGG_FIELDS} for r in rows])
    one, _ = pb.aggregate([t])
    two, labels = pb.aggregate([t, t])
    assert [m["buildings"] * 2 for m in one] == [m["buildings"] for m in two]
    assert labels[("411", "jutaku")] == 4
    assert pb.aggregate([]) == ([], {})


def test_the_usage_lookup_lists_every_code_with_the_most_frequent_label():
    rows = pb.usage_rows({("411", "jutaku"): 5, ("411", "jutaku (old)"): 1})
    assert [r["usage_code"] for r in rows] == list(pb.USAGE)
    house = next(r for r in rows if r["usage_code"] == "411")
    assert house == {"usage_code": "411", "usage_group": "residential", "label_ja": "jutaku", "label_en": "detached house"}
    assert next(r for r in rows if r["usage_code"] == "441")["label_ja"] is None
    assert {r["usage_group"] for r in rows} == set(pb.GROUPS)


# ---- the warehouse load ----------------------------------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _data(batch=7):
    import pyarrow as pa

    rows, city, f = _city()
    t = pa.Table.from_pylist([{k: r[k] for k in pb.AGG_FIELDS} for r in rows])
    meshes, labels = pb.aggregate([t])
    return pb.warehouse_data(meshes, labels, [city | {"citygml_url": "https://assets.example/13101.zip"}], batch)


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(credentials=str(tmp_path / "warehouse.duckdb"), **pb.destination_options())
    return pb.run(data, destination, tmp_path / f"work_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


def test_a_load_writes_every_table_in_the_declared_columns(tmp_path):
    data = _data()
    load_id = _load(tmp_path, data)
    for t in pb.TABLES:
        assert _query(tmp_path, f"SELECT count(*), min(_dlt_load_id) FROM public_data.{t}") == [(len(data[t]), load_id)], t
        cols = [c for (c,) in _query(tmp_path, f"SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' AND table_name = '{t}' ORDER BY ordinal_position")]
        assert cols == list(pb.COLUMNS[t]), t
    assert _query(tmp_path, "SELECT count(*), sum(buildings), bool_and(covered) FROM public_data.plateau_building_mesh500") == [(2, 8, True)]
    assert _query(tmp_path, "SELECT municipality_code, edition_year, buildings, source_id, load_batch_id FROM public_data.plateau_municipality") == [
        ("13101", 2023, 8, pb.SOURCE_ID, 7)
    ]
    assert _query(tmp_path, "SELECT count(*) FROM public_data.plateau_building_usage") == [(len(pb.USAGE),)]


def test_every_table_is_replaced_through_a_staging_copy_and_a_new_column_is_refused(tmp_path):
    _load(tmp_path, _data(batch=7), run=1)
    second = _load(tmp_path, _data(batch=8), run=2)
    assert _query(tmp_path, "SELECT DISTINCT load_batch_id, _dlt_load_id FROM public_data.plateau_building_mesh500") == [(8, second)]
    tables = {f"{s}.{t}" for s, t in _query(tmp_path, "SELECT table_schema, table_name FROM information_schema.tables") if s in ("public_data", "staging")}
    assert tables <= set(pb.RELATIONS) and {f"staging.{t}" for t in pb.TABLES} <= tables
    data = _data(batch=9)
    for row in data[pb.MESH_TABLE]:
        row["extra_column"] = 1
    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, data, run=3)
    assert _query(tmp_path, "SELECT DISTINCT load_batch_id FROM public_data.plateau_building_mesh500") == [(8,)]
    with pytest.raises(pb.Refused, match="every table"):
        pb.source({t: v for t, v in _data().items() if t != pb.USAGE_TABLE})
    with pytest.raises(pb.Refused, match="no mesh"):
        pb.warehouse_data([], {}, [], 1)


def test_the_landed_check_counts_every_table_by_its_own_name_and_runs_on_duckdb(tmp_path):
    import re

    from dt.db import bind

    named = re.findall(r"SELECT \d+(?: o)?, '(\w+)'(?: t)?, count\(\*\)(?: n)? FROM public_data\.(\w+) WHERE", pb.LANDED_SQL)
    assert [a for a, _ in named] == [b for _, b in named] == list(pb.TABLES)
    data = _data()
    load_id = _load(tmp_path, data)
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        (got,) = c.execute(bind(pb.LANDED_SQL, {"load": load_id})).fetchone()
    assert got == pb.expected_landed(data) == f"plateau_building_mesh500=2,plateau_building_usage={len(pb.USAGE)},plateau_municipality=1"


def test_the_privileges_checked_before_a_write_are_what_dlt_runs():
    assert {r for r, p in pb.PRIVILEGES if p == "TRUNCATE"} == {f"{s}.{t}" for s in ("public_data", "staging") for t in pb.TABLES}
    assert {r for r, p in pb.PRIVILEGES if p == "INSERT"} == set(pb.RELATIONS)


def test_the_load_needs_an_explicit_write_and_the_postgres_destination_is_the_pilots(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        pb.main(["--load"])
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    monkeypatch.setenv("DT_DSN", "postgresql://pgdt_platform@db.example:5433/pgdt_db")
    seen = {}
    real = dlt.destinations.postgres
    monkeypatch.setattr(dlt.destinations, "postgres", lambda **kw: seen.update(kw) or real(**kw))
    pb.postgres_destination()
    assert seen["create_indexes"] is False and seen["replace_strategy"] == "insert-from-staging" and seen["staging_dataset_name_layout"] == "staging"


def test_the_catalogue_row_carries_the_licence_attribution_and_editions():
    from dt.db import bind

    sql = bind(pb.CATALOGUE_SQL, pb.catalogue_params([{"edition_year": 2022, "zip_bytes": 10}, {"edition_year": 2024, "zip_bytes": 5}], "2026-12-16"))
    assert pb.SOURCE_ID in sql and pb.CATALOGUE_URL in sql and "PDL-1.0" in sql and pb.LICENSE_URL in sql and pb.ATTRIBUTION in sql
    assert "editions 2022 to 2024, the newest per city" in sql and "2 cities" in sql


# ---- the operator's files --------------------------------------------------------------------------------------------------------------
class _Client:
    def __init__(self, body):
        self.body, self.asked = body, []

    def get(self, url):
        self.asked.append(url)
        return self.body, {}


def test_the_catalogue_is_kept_with_its_retrieval_record_and_read_back_when_pinned(tmp_path):
    import datetime as dt

    body = json.dumps({pb.LIST_KEY: [_entry("13101", 2023)]}).encode()
    client = _Client(body)
    chosen = pb.fetch_catalogue(tmp_path, client, now=dt.datetime(2026, 12, 16, tzinfo=dt.UTC))
    assert client.asked == [pb.CATALOGUE_URL] and len(chosen) == 1
    record = json.loads((tmp_path / "data" / "plateau" / "retrieval.json").read_text(encoding="utf-8"))
    assert record["retrieved_at"].startswith("2026-12-16") and record["cities"] == 1
    checked = []
    assert pb.pinned_selection(tmp_path, verify=checked.append) == (chosen, "2026-12-16")
    assert [p.name for p in checked] == ["catalogue.json", "retrieval.json"]
    with pytest.raises(SystemExit, match="run --catalogue"):
        pb.pinned_selection(tmp_path / "nowhere", verify=checked.append)
