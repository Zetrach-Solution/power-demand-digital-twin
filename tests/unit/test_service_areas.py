"""The service-area resource: the build's checks, the API body, and the route (immutable, ETag, 304, the same for both audiences, nothing that singles out a station)."""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import FixtureStore, call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import disclose  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.publish import service_areas as sa  # noqa: E402


def square(x, y, size=0.01):
    ring = [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]
    return {"type": "Polygon", "coordinates": [ring]}


GEO = {"A/1": {"g": square(0, 0), "c": [0.005, 0.005]}, "A/2": {"g": square(0.01, 0), "c": [0.015, 0.005]}}
UNITS = [{"key": "A/1", "lon": 0.005, "lat": 0.005}, {"key": "A/2", "lon": 0.015, "lat": 0.005}, {"key": "A/3", "lon": 135.1234567, "lat": 35.5}]


def test_the_build_returns_a_row_per_unit_in_unit_order_with_a_point_for_a_unit_without_polygon():
    rows, defs = sa.build(GEO, UNITS, 0.003, expected_units=3)
    assert [r["frame_col"] for r in rows] == [0, 1, 2] and [r["station_key"] for r in rows] == ["A/1", "A/2", "A/3"]
    assert [r["geometry"]["type"] for r in rows] == ["Polygon", "Polygon", "Point"]
    assert rows[2]["geometry"]["coordinates"] == [135.1235, 35.5]
    assert defs["service_area_polygons"][0] == "2" and defs["service_area_points"][0] == "1" and defs["service_area_tolerance_deg"][0] == "0.003"
    assert defs["service_area_vertices_total"][0] == "10" and defs["service_area_overlap_pairs"][0] == "0"


def test_the_tolerance_recorded_is_the_grid_the_query_snaps_to():
    sql = (REPO / "db" / "pub" / "service_area_input.sql").read_text(encoding="utf-8")
    assert f"ST_SnapToGrid(v.geom, {sa.TOLERANCE_DEG})" in sql


def test_a_unit_with_neither_polygon_nor_coordinates_keeps_its_feature_with_geometry_null_and_is_counted():
    units = UNITS + [{"key": "A/4", "lon": None, "lat": None}]
    rows, defs = sa.build(GEO, units, 0.003, expected_units=len(units))
    assert rows[3]["geometry"] is None and rows[3]["frame_col"] == 3 and defs["service_area_unplaced"][0] == "1" and defs["service_area_points"][0] == "1"
    body = sa.collection(rows, {k: v[0] for k, v in defs.items()})
    assert body["features"][3] == {"type": "Feature", "id": 3, "properties": {"i": 3}, "geometry": None}
    with pytest.raises(SystemExit, match="no unit has a polygon"):
        sa.build({}, [{"key": "A/9", "lon": 1.0, "lat": 2.0}], 0.003, expected_units=1)


def test_the_unit_count_defaults_to_the_register_count_so_the_guard_cannot_be_left_off():
    with pytest.raises(SystemExit, match="the register has"):
        sa.build(GEO, UNITS, 0.003)


def test_the_vertex_budget_stops_the_build():
    many = {"type": "Polygon", "coordinates": [[[0.0, 0.0]] + [[0.001 * k, 0.001 * k * k / 1000] for k in range(1, 300)] + [[0.4, 0.0], [0.0, 0.0]]]}
    geo = {f"B/{i}": {"g": many, "c": [0, 0]} for i in range(10)}
    with pytest.raises(SystemExit, match="vertex budget"):
        sa.build(geo, [{"key": k} for k in geo], 0.003, expected_units=len(geo))


def test_an_invalid_polygon_is_repaired_and_one_with_no_area_left_becomes_a_point():
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [0.02, 0.02], [0.02, 0], [0, 0.02], [0, 0]]]}
    flat = {"type": "Polygon", "coordinates": [[[0, 0], [0.01, 0.0], [0.02, 0.0], [0, 0]]]}
    geo = {"A/1": {"g": bowtie, "c": [0.01, 0.01]}, "A/2": {"g": flat, "c": [0.5, 0.5]}}
    rows, defs = sa.build(geo, [{"key": "A/1"}, {"key": "A/2", "lon": 0.5, "lat": 0.5}], 0.003, expected_units=2)
    assert rows[0]["geometry"]["type"] == "MultiPolygon" and rows[1]["geometry"] == {"type": "Point", "coordinates": [0.5, 0.5]}
    assert defs["service_area_repaired"][0] == "2" and defs["service_area_degraded_to_point"][0] == "1"


def test_two_areas_that_overlap_a_lot_stop_the_build_and_a_sliver_is_recorded():
    deep = {"A/1": {"g": square(0, 0), "c": [0, 0]}, "A/2": {"g": square(0.005, 0), "c": [0, 0]}}      # half of the smaller one
    with pytest.raises(SystemExit, match="overlap by 50.0%"):
        sa.build(deep, [{"key": "A/1"}, {"key": "A/2"}], 0.003, expected_units=2)
    sliver = {"A/1": {"g": square(0, 0), "c": [0, 0]}, "A/2": {"g": square(0.0099, 0), "c": [0, 0]}}    # 1% of the smaller one
    _, defs = sa.build(sliver, [{"key": "A/1"}, {"key": "A/2"}], 0.003, expected_units=2)
    assert defs["service_area_overlap_pairs"][0] == "1" and defs["service_area_overlap_max_share"][0] == "0.0100"


def test_the_body_is_in_unit_order_with_the_index_as_the_only_property_and_no_key_or_hidden_word():
    rows, defs = sa.build(GEO, UNITS, 0.003, expected_units=3)
    body = sa.collection(rows, {k: v[0] for k, v in defs.items()})
    assert [f["properties"] for f in body["features"]] == [{"i": 0}, {"i": 1}, {"i": 2}] and [f["id"] for f in body["features"]] == [0, 1, 2]
    assert body["simplification"]["definition"] == "service_area_tolerance_deg" and body["simplification"]["verticesPerPolygon"]["p99"] == 5
    text = json.dumps(body)
    assert "A/1" not in text and disclose.hidden_paths(body) == []
    assert sa.content_hash(body) == sa.content_hash(json.loads(text)) and len(sa.content_hash(body)) == 12


def recorded_hash(rows, defs):
    """What the loader records with the build: the hash of the body the API will serve for these rows."""
    return sa.content_hash(sa.collection(rows, {k: v[0] for k, v in defs.items()}))


class GeoDB:
    def __init__(self, rows, recorded="computed"):
        self.rows, self.calls = rows, []
        self.recorded = recorded_hash(rows, DEFS) if recorded == "computed" and rows else recorded

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql))
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}]
        if "FROM pub.service_area" in sql:
            return self.rows
        if "FROM metadata.build_definition" in sql:
            if "name = %s" in sql:                                       # the one recorded hash, without the rest of the definitions
                assert params[1] == "service_area_content_hash"
                return [] if self.recorded in (None, "computed") else [{"value": self.recorded}]
            out = [{"name": k, "value": v[0]} for k, v in DEFS.items() if k != "service_area_content_hash"]
            return out + ([] if self.recorded in (None, "computed") else [{"name": "service_area_content_hash", "value": self.recorded}])
        raise AssertionError(sql)


ROWS, DEFS = sa.build(GEO, UNITS, 0.003, expected_units=3)


def geo_app(rows=ROWS, recorded="computed"):
    db = GeoDB(rows, recorded)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def current(app, audience):
    """The unversioned address, followed once: (redirect response, the versioned path)."""
    got = call(app, "/v1/service-areas", audience=audience)
    return got, got["headers"].get(b"location", b"").decode()


def test_the_unversioned_path_is_never_cached_and_redirects_to_the_hashed_address():
    db, app = geo_app()
    got, where = current(app, "partner")
    assert got["status"] == 307 and where.startswith("/v1/service-areas/") and len(where.rsplit("/", 1)[1]) == 12
    assert got["headers"][b"cache-control"] == b"no-store" and got["headers"][b"vary"] == b"Authorization"
    assert current(app, "internal")[1] == where                                                  # the same address for both audiences
    assert call(app, "/v1/service-areas")["status"] == 401
    assert call(geo_app([])[1], "/v1/service-areas", audience="partner")["status"] == 404
    assert call(app, "/v1/service-areas", audience="partner", query="run_id=r%2F1 x")["status"] == 400                 # a member never names a run
    assert call(app, "/v1/service-areas", audience="internal", query="run_id=r%2F1 x")["status"] == 400    # outside the run id's pattern (#1672)
    run = call(app, "/v1/service-areas", audience="internal", query="run_id=r1.a-b")
    assert run["headers"][b"location"].decode().endswith("?run_id=r1.a-b")                       # a caller-supplied run id is quoted, never reflected raw
    assert not [sql for view, sql in db.calls if "pub_internal" in sql]


def test_the_hashed_address_serves_the_same_geometry_to_both_audiences_immutable_with_an_etag():
    db, app = geo_app()
    where = current(app, "partner")[1]
    member = call(app, where, audience="partner")
    internal = call(app, where, audience="internal")
    assert member["status"] == 200 and member["body"] == internal["body"]
    assert member["headers"][b"cache-control"] == b"private, max-age=31536000, immutable" and member["headers"][b"vary"] == b"Authorization"
    assert member["headers"][b"etag"] == b'"' + where.rsplit("/", 1)[1].encode() + b'"' and b"public" not in b" ".join(member["headers"].values())
    body = json.loads(member["body"])
    assert len(body["features"]) == 3 and body["features"][2]["geometry"]["type"] == "Point"
    assert not [sql for view, sql in db.calls if "pub_internal" in sql] and all(view in ("member", "internal") for view, _ in db.calls)


def test_a_new_build_gets_a_new_address_and_the_old_address_never_serves_the_new_body():
    old_rows = ROWS
    new_rows, _ = sa.build({**GEO, "A/1": {"g": square(0, 0, 0.012), "c": [0.006, 0.006]}}, [UNITS[0], {"key": "A/2", "lon": 0.5, "lat": 0.5}, UNITS[2]], 0.003,
                           expected_units=3)
    _, app_old = geo_app(old_rows)
    _, app_new = geo_app(new_rows)
    old_url, new_url = current(app_old, "partner")[1], current(app_new, "partner")[1]
    assert old_url != new_url                                                                    # different bytes, different address
    assert call(app_old, old_url, audience="partner")["status"] == 200
    assert call(app_new, new_url, audience="partner")["status"] == 200
    stale = call(app_new, old_url, audience="partner")
    assert stale["status"] == 404 and stale["headers"][b"cache-control"] == b"no-store"          # the old address answers nothing, in particular not the new body
    assert call(app_old, old_url, audience="partner")["body"] != call(app_new, new_url, audience="partner")["body"]
    assert current(geo_app(old_rows)[1], "partner")[1] == old_url                                 # the same content, the same address, every time


def test_if_none_match_with_the_etag_is_304_with_no_body_and_other_answers_are_unchanged():
    db, app = geo_app()
    where = current(app, "partner")[1]
    first = call(app, where, audience="partner")
    etag = first["headers"][b"etag"].decode()
    before = len(collection_queries(db))
    again = call(app, where, audience="partner", headers={"if-none-match": etag})
    assert len(collection_queries(db)) == before                                                 # the 304 read no geometry
    assert again["status"] == 304 and again["body"] == b"" and again["headers"][b"cache-control"] == b"private, max-age=31536000, immutable"
    assert call(app, where, audience="partner", headers={"if-none-match": '"other"'})["status"] == 200
    assert call(app, where)["status"] == 401
    assert call(app, "/v1/service-areas/ffffffffffff", audience="partner")["status"] == 404
    assert FixtureStore  # the contract tests import it from the same module


# ---- the register basis ---------------------------------------------------------------------------------------------------------------------
LADDER = ("6,378", "6378", "6,270", "6270", "6,105", "6105", "6,095", "6095", "6,039", "6039")


def test_the_input_is_the_operator_lines_one_register_station_each_and_a_repeated_key_stops():
    lines = ["BEGIN", "SET", json.dumps({"key": "A/1", "g": square(0, 0), "c": [0.005, 0.005], "lon": 0.005, "lat": 0.005}),
             json.dumps({"key": "A/2", "g": None, "c": None, "lon": 1.5, "lat": 2.5}), "ROLLBACK"]
    geo, units = sa.parse_input(lines)
    assert list(geo) == ["A/1"] and [u["key"] for u in units] == ["A/1", "A/2"] and units[1]["lon"] == 1.5
    with pytest.raises(SystemExit, match="appears twice"):
        sa.parse_input(lines[2:3] * 2)


def test_the_build_serves_exactly_the_register_count_from_key_numbers_and_stops_on_any_other_number():
    n = sa.register_count()
    assert n == json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8"))["stations"]["headline"]
    cols = 80
    units, geo = [], {}
    for i in range(n):
        key = f"Z/{i:05d}"
        x, y = (i % cols) * 0.02, (i // cols) * 0.02
        units.append({"key": key, "lon": x, "lat": y})
        if i % 70:                                                                 # most have a polygon, some become points
            geo[key] = {"g": square(x, y), "c": [x + 0.005, y + 0.005]}
    rows, defs = sa.build(geo, units, 0.003, expected_units=n)
    app = api.create_app(pubstore.PubStore(GeoDB(rows), "0.4.1"), resolve=resolve)
    got = call(app, current(app, "partner")[1], audience="partner")
    body = json.loads(got["body"])
    assert len(body["features"]) == n
    with pytest.raises(SystemExit, match="the register has"):
        sa.build(geo, units[:-1], 0.003, expected_units=n)
    # no other number of the ladder anywhere outside the coordinates: not in the payload's fields, not in the headers
    import re
    stripped = json.dumps({**body, "features": [{k: v for k, v in f.items() if k != "geometry"} for f in body["features"]]})
    headers = b" ".join(k + b": " + v for k, v in got["headers"].items()).decode()
    for text in (stripped, headers):
        for number in LADDER:
            assert not re.search(rf"(?<![\d.]){re.escape(number)}(?![\d.])", text), number
    assert n != 6270 and n != 6105


# ---- the content hash is recorded with the build (issue #241) --------------------------------------------------------------------------------
def collection_queries(db):
    return [sql for _, sql in db.calls if "SELECT station_key, geometry" in sql]


def test_the_build_records_the_hash_of_the_body_the_api_serves():
    assert DEFS["service_area_content_hash"][0] == recorded_hash(ROWS, DEFS) and len(DEFS["service_area_content_hash"][0]) == 12
    other, other_defs = sa.build({**GEO, "A/1": {"g": square(0, 0, 0.012), "c": [0.006, 0.006]}}, UNITS, 0.003, expected_units=3)
    assert other_defs["service_area_content_hash"][0] != DEFS["service_area_content_hash"][0]    # other geometry, other hash


def test_the_redirect_reads_the_recorded_hash_and_does_not_rebuild_the_collection():
    db, app = geo_app()
    got, where = current(app, "partner")
    assert got["status"] == 307 and where.rsplit("/", 1)[1] == recorded_hash(ROWS, DEFS)
    assert not collection_queries(db)                                                            # no geometry was read to name the address
    assert call(app, "/v1/service-areas/ffffffffffff", audience="partner")["status"] == 404
    assert not collection_queries(db)                                                            # a stale address builds nothing either


def test_a_run_with_geometry_and_no_recorded_hash_fails_loudly_and_a_record_that_disagrees_with_the_data_does_too(caplog):
    _, none = geo_app(recorded=None)
    got = call(none, "/v1/service-areas", audience="partner")
    assert got["status"] == 500 and "records no service_area_content_hash" in caplog.text      # the generic 500; the reason is in the log only
    _, wrong = geo_app(recorded="0123456789ab")
    assert call(wrong, "/v1/service-areas", audience="partner")["status"] == 307                # the redirect trusts the record ...
    got = call(wrong, "/v1/service-areas/0123456789ab", audience="partner")                     # ... the body never goes out under an address that does not name it
    assert got["status"] == 500 and "geometry hashes to" in caplog.text
    assert call(geo_app([], recorded=None)[1], "/v1/service-areas", audience="partner")["status"] == 404      # no geometry: not found, not an error


def ring_row(x0, y0, n, size_deg, wobble):
    """A column of n cells in a strip, each side wavy at a scale far below the tolerance: the simplifier has something to remove."""
    pts_bottom = [[x0 + size_deg * i / 40, y0 + (wobble if i % 2 else -wobble)] for i in range(41)]
    pts_top = [[x0 + size_deg - size_deg * i / 40, y0 + size_deg + (wobble if i % 2 else -wobble)] for i in range(41)]
    return {"type": "Polygon", "coordinates": [pts_bottom + pts_top + [pts_bottom[0]]]}


def wavy_pair():
    """Two neighbours that share one wavy edge, the same vertices on both sides (what the grid snap leaves)."""
    shared = [[0.01 + (0.0005 if i % 2 else -0.0005) * (0 < i < 40), 0.01 * i / 40] for i in range(41)]       # about 55 m either side: under the tolerance, over the output grid
    left = {"type": "Polygon", "coordinates": [[[0.0, 0.0], [0.0, 0.01]] + shared[::-1] + [[0.0, 0.0]]]}
    right = {"type": "Polygon", "coordinates": [shared + [[0.02, 0.01], [0.02, 0.0], shared[0]]]}
    return {"A/1": {"g": left, "c": [0.005, 0.005]}, "A/2": {"g": right, "c": [0.015, 0.005]}}


UNITS2 = [{"key": "A/1", "lon": 0.005, "lat": 0.005}, {"key": "A/2", "lon": 0.015, "lat": 0.005}]


def test_simplification_removes_vertices_and_two_neighbours_still_meet_along_the_shared_edge_with_no_gap_or_overlap():
    import shapely
    geo = wavy_pair()
    raw = sum(len(shapely.geometry.shape(v["g"]).exterior.coords) for v in geo.values())
    rows, defs = sa.build(geo, UNITS2, 0.003, expected_units=2, simplify_m=275)
    a, b = (shapely.geometry.shape(r["geometry"]) for r in rows)
    assert int(defs["service_area_vertices_total"][0]) < raw
    assert a.is_valid and b.is_valid and a.intersection(b).length > 0.009           # they still share the whole edge
    assert a.intersection(b).area == 0 and shapely.union(a, b).geom_type in ("Polygon", "MultiPolygon")
    assert abs(shapely.union(a, b).area - 0.02 * 0.01) < 1e-7                      # no gap opened between them
    assert all(round(c, 4) == c for r in rows for ring in r["geometry"]["coordinates"] for c in (x for pt in ring for x in pt))     # on the 4-decimal output grid
    assert defs["service_area_simplify_parameter_m"][0] == "275" and defs["service_area_invalid"][0] == "0"


def test_the_build_records_the_measured_distance_boundaries_moved_not_the_tolerance_it_was_asked_for():
    import shapely
    geo = wavy_pair()
    rows, defs = sa.build(geo, UNITS2, 0.003, expected_units=2, simplify_m=275)
    scale = [sa.LON_SCALE, 1.0]
    worst = 0.0
    for r, k in zip(rows, ["A/1", "A/2"], strict=False):
        before, after = shapely.geometry.shape(geo[k]["g"]), shapely.geometry.shape(r["geometry"])
        scaled = [shapely.transform(x, lambda c: c * scale) for x in (before, after)]
        worst = max(worst, shapely.hausdorff_distance(*scaled) * sa.METRES_PER_DEGREE)
    assert abs(int(defs["service_area_deviation_max_m"][0]) - worst) <= 1 and worst > 0
    assert defs["service_area_deviation_max_m"][1] == "metres" and int(defs["service_area_deviation_p99_m"][0]) <= int(defs["service_area_deviation_max_m"][0])
    assert defs["service_area_deviation_over_parameter"][0] == "0"
    for p in (20, 275):
        _, d = sa.build(geo, UNITS2, 0.003, expected_units=2, simplify_m=p)
        rows_p, _ = sa.build(geo, UNITS2, 0.003, expected_units=2, simplify_m=p)
        moved = [shapely.hausdorff_distance(*[shapely.transform(x, lambda c: c * scale) for x in (shapely.geometry.shape(geo[k]["g"]), shapely.geometry.shape(r["geometry"]))]) * sa.METRES_PER_DEGREE
                 for r, k in zip(rows_p, ["A/1", "A/2"], strict=False)]
        assert int(d["service_area_deviation_over_parameter"][0]) == sum(m > p for m in moved)
    assert {"service_area_deviation_p50_m", "service_area_deviation_p90_m"} <= set(defs)


def test_no_served_polygon_has_zero_area_and_a_unit_without_one_is_a_point_or_null():
    from shapely.geometry import shape
    units = UNITS + [{"key": "A/4", "lon": None, "lat": None}]
    rows, _ = sa.build(GEO, units, 0.003, expected_units=4)
    assert [r["geometry"] and r["geometry"]["type"] for r in rows] == ["Polygon", "Polygon", "Point", None]
    assert all(shape(r["geometry"]).area > 0 for r in rows if r["geometry"] and r["geometry"]["type"] != "Point")


def test_a_zero_tolerance_leaves_the_shapes_as_repaired():
    import shapely
    geo = wavy_pair()
    rows, _ = sa.build(geo, UNITS2, 0.003, expected_units=2, simplify_m=0)
    assert shapely.geometry.shape(rows[0]["geometry"]).equals_exact(shapely.geometry.shape(geo["A/1"]["g"]), 1e-4)


def test_a_part_under_the_area_floor_is_dropped_and_counted_and_the_rest_is_kept():
    geo = {"A/1": {"g": {"type": "MultiPolygon", "coordinates": [square(0, 0)["coordinates"], [[[0.5, 0.5], [0.5001, 0.5], [0.5, 0.5001], [0.5, 0.5]]]]}, "c": [0.005, 0.005]}}
    rows, defs = sa.build(geo, [{"key": "A/1", "lon": 0.005, "lat": 0.005}], 0.003, expected_units=1)
    assert rows[0]["geometry"]["type"] == "MultiPolygon" and len(rows[0]["geometry"]["coordinates"]) == 1
    assert defs["service_area_parts_dropped"][0] == "1" and defs["service_area_polygons"][0] == "1"


def test_the_build_refuses_when_any_geometry_is_still_invalid_after_repair_and_simplification(monkeypatch):
    import shapely
    bowtie = shapely.Polygon([(0, 0), (0.01, 0.01), (0.01, 0), (0, 0.01)])
    monkeypatch.setattr(sa, "simplify_coverage", lambda shapes, tol: [bowtie for _ in shapes])
    with pytest.raises(SystemExit) as e:
        sa.build(GEO, UNITS2, 0.003, expected_units=2)
    assert "not valid" in str(e.value) or e.value.code not in (0, None)


def test_a_feature_whose_only_part_is_small_keeps_that_part_unsimplified_and_is_counted_separately():
    tiny = {"type": "MultiPolygon", "coordinates": [[[[0.5, 0.5], [0.5001, 0.5], [0.5, 0.5001], [0.5, 0.5]]]]}
    geo = dict(GEO, **{"A/3": {"g": tiny, "c": [0.5, 0.5]}})
    units = UNITS2 + [{"key": "A/3", "lon": 0.5, "lat": 0.5}]
    rows, defs = sa.build(geo, units, 0.003, expected_units=3)
    assert len(rows) == 3 and rows[2]["geometry"]["type"] == "MultiPolygon"
    assert defs["service_area_small_kept_unsimplified"][0] == "1" and defs["service_area_degraded_to_point"][0] == "0" and defs["service_area_polygons"][0] == "3"


def test_the_build_refuses_when_a_station_that_had_a_polygon_ends_without_geometry(monkeypatch):
    import shapely
    monkeypatch.setattr(sa, "simplify_coverage", lambda shapes, tol: [shapely.Polygon() for _ in shapes])
    units = [{"key": "A/1", "lon": None, "lat": None}, {"key": "A/2", "lon": 0.015, "lat": 0.005}]
    with pytest.raises(SystemExit) as e:
        sa.build(GEO, units, 0.003, expected_units=2)
    assert "lost their geometry" in str(e.value)


def test_a_sub_cell_feature_is_checked_as_served_and_never_leaves_as_a_zero_area_ring():
    off_grid = {"type": "MultiPolygon", "coordinates": [[[[0.50001, 0.50001], [0.50003, 0.50001], [0.50003, 0.50003], [0.50001, 0.50003], [0.50001, 0.50001]]]]}
    geo = dict(GEO, **{"A/3": {"g": off_grid, "c": [0.5, 0.5]}})
    units = UNITS2 + [{"key": "A/3", "lon": 0.5, "lat": 0.5}]
    rows, defs = sa.build(geo, units, 0.003, expected_units=3)
    from shapely.geometry import shape
    assert rows[2]["geometry"]["type"] == "Point" and defs["service_area_degraded_to_point"][0] == "1"
    assert all(shape(r["geometry"]).is_valid for r in rows) and defs["service_area_invalid"][0] == "0"
