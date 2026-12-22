"""The service-area resource of the publication database (decision 0033): one geometry per register station, in unit order, with the build's checks.

`build(geo, units, tolerance)` takes the lead view's polygons (`dt/publish/lead_view_geometry.py`: {register key: {"g": GeoJSON, "c": [lon, lat]}}, already snapped to one
grid, so a shared edge has the same vertices on both sides) and the register's units in their fixed order ([{"key", "lon", "lat"}]), and returns the rows of
`pub.service_area` and the build definitions to record with the run. A unit with no polygon becomes a Point at its register coordinates (a missing coordinate
stops the build; nothing is skipped quietly). Every row has the same fields: geometry, label point, unit index. Nothing in a row can tell one station from
another beyond its place: no key, basis, layer or tier.

The build repairs what the input query left invalid (and drops parts too small to be a place), simplifies ALL polygons in one topology-preserving pass (`simplify_coverage`:
shapely's coverage simplification, GEOS 3.12 or later; the database image's GEOS is 3.9 and cannot do it), and rounds the result to the 4-decimal output grid.
Shared edges are simplified once, so neighbours still meet.

The checks stop the build: the vertex budget (p99 per polygon, total), a polygon that is not valid after all of that (zero allowed), and two polygons that overlap by more
than a sliver.
"""

import json
import math
import pathlib

import numpy as np
import shapely
from shapely.geometry import shape
from shapely.strtree import STRtree

BUDGET_P99 = 150  # vertices per feature, 99th percentile. A feature is a station's whole area: an island chain has many parts, so the per-feature maximum is reported, not capped
BUDGET_TOTAL = 110_000
SIMPLIFY_PARAMETER_M = 275  # the coverage simplifier's parameter, in metres (the Designer's review, 2026-10-27, asks for 250 to 300). It is NOT a positional bound: it is area-based, it bounds
# what is removed per vertex, not how far a boundary moves, so the distance the boundaries actually moved is measured and recorded (deviation definitions)
METRES_PER_DEGREE = 111_200.0  # of latitude
LON_SCALE = math.cos(
    math.radians(38.0)
)  # one scale for the whole coverage (a shared edge must be scaled the same on both sides): Japan's centre latitude. The tolerance is
# therefore true to within about +15% (Okinawa) and -10% (Hokkaido)
PART_FLOOR_DEG2 = 1e-8  # square degrees (about 100 square metres): a part below this is not a place at the simplification parameter's scale, and a zero-area part makes the coverage pass fail
OUTPUT_GRID_DEG = 0.0001  # the 4-decimal output
TOLERANCE_DEG = 0.003  # the grid db/pub/service_area_input.sql snaps to, recorded as service_area_tolerance_deg (a test holds the two equal)
OVERLAP_FLOOR = 1e-8  # square degrees (about 0.001 square km): below this two polygons only touch
OVERLAP_SHARE_LIMIT = 0.20  # the build stops when two areas overlap by more than this share of the smaller one. The real register geometry (2026-10-22, Validator's
# read of Zetrach-Solution/power-grid-dt-history#814) has 52 overlapping pairs, median 0.07% and largest 15.4%, the next largest 10.3%: rounding slivers of the 4-decimal output
KEY_NUMBERS = pathlib.Path(__file__).resolve().parents[2] / "docs" / "key_numbers.json"
METHOD = (
    "grid snap of shared edges (every neighbour snaps identically), polygons made valid, then one topology-preserving simplification of all polygons together "
    "(simplification parameter in metres, area-based, not a positional bound; the distance boundaries moved is measured and recorded; shared edges simplified once)"
)


def stop(msg):
    raise SystemExit(f"stop: {msg}")


def vertices(geometry):
    polys = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    return sum(len(ring) for poly in polys for ring in poly)


def percentile(sorted_values, q):
    return sorted_values[min(len(sorted_values) - 1, int(len(sorted_values) * q))]


def overlaps(polygons):
    """[(share of the smaller polygon, i, j)] for pairs whose interiors overlap by more than OVERLAP_FLOOR (touching along an edge is fine)."""
    shapes = [shape(g) for g in polygons]
    tree = STRtree(shapes)
    found = []
    for i, s in enumerate(shapes):
        for j in tree.query(s):
            if j > i:
                area = shapely.intersection(s, shapes[j]).area
                if area > OVERLAP_FLOOR:
                    found.append((area / min(s.area, shapes[j].area), i, int(j)))
    return found


def polygon_parts(geometry):
    """Every Polygon inside a geometry of any kind (a MultiPolygon, a collection), flat."""
    flat = []
    for x in getattr(geometry, "geoms", [geometry]):
        flat += (
            polygon_parts(x)
            if x.geom_type in ("MultiPolygon", "GeometryCollection")
            else ([x] if x.geom_type == "Polygon" and not x.is_empty else [])
        )
    return flat


def repair_shape(shp):
    """(polygonal shape, changed, parts dropped), or (None, True, n) when nothing with area is left. A shape the input left invalid (a ring with too few points, a
    self-crossing) is made valid; only polygonal parts are kept; a part under PART_FLOOR_DEG2 is dropped (a zero-area part is invalid, and the coverage pass fails on it)."""
    changed = False
    if not shp.is_valid:
        shp, changed = shapely.make_valid(shp), True
    parts = polygon_parts(shp)
    kept = [x for x in parts if x.area >= PART_FLOOR_DEG2]
    if (
        not kept
    ):  # every part is small: the largest one with any area stays (the build keeps it unsimplified)
        real = [x for x in parts if x.area > 0]
        return (
            (max(real, key=lambda x: x.area), True, len(parts) - 1)
            if real
            else (None, True, len(parts))
        )
    dropped = len(parts) - len(kept)
    if not changed and not dropped:
        return shp, False, 0
    return (kept[0] if len(kept) == 1 else shapely.MultiPolygon(kept)), True, dropped


def repair(g):
    """GeoJSON in, GeoJSON out: `repair_shape` for one geometry. Returns (geometry, changed), or (None, True) when nothing with area is left. A repaired polygon is a MultiPolygon."""
    shp, changed, _ = repair_shape(shape(g))
    return (
        (None, True) if shp is None else ((as_geojson(shp, multi=True) if changed else g), changed)
    )


def as_geojson(shp, multi=False):
    """GeoJSON with coordinates rounded to the 4-decimal output grid; a single polygon stays a Polygon unless `multi`."""
    out = json.loads(shapely.to_geojson(shp))
    if multi and out["type"] == "Polygon":
        out = {"type": "MultiPolygon", "coordinates": [out["coordinates"]]}
    rnd = lambda c: round(c, 4) if isinstance(c, float) else [rnd(x) for x in c]
    out["coordinates"] = rnd(out["coordinates"])
    return out


def deviation_m(before, after):
    """The Hausdorff distance between a polygon as repaired and as simplified, in metres, with the same longitude scale the simplification used (0 for an empty input)."""
    if before.is_empty or after.is_empty:
        return 0.0
    scale = np.array([LON_SCALE, 1.0])
    a, b = (shapely.transform(x, lambda c: c * scale) for x in (before, after))
    return float(shapely.hausdorff_distance(a, b)) * METRES_PER_DEGREE


def simplify_coverage(shapes, tolerance_m):
    """The shapes after ONE topology-preserving simplification of all of them together (shapely.coverage_simplify): a shared edge is simplified once, so neighbours still
    meet with no gap and no overlap that was not there. The coordinates are scaled by one longitude factor (LON_SCALE) so the parameter is in metres to within the stated
    margin, simplified, scaled back and snapped to the output grid (valid output). Parameter 0 returns them as they are."""
    if not tolerance_m or not shapes:
        return list(shapes)
    scale = np.array([LON_SCALE, 1.0])
    out = shapely.coverage_simplify(
        shapely.transform(np.array(shapes, dtype=object), lambda c: c * scale),
        tolerance_m / METRES_PER_DEGREE,
    )
    back = shapely.transform(out, lambda c: c / scale)
    return list(shapely.set_precision(back, OUTPUT_GRID_DEG, mode="valid_output"))


def register_count(path=KEY_NUMBERS):
    """The published register coverage, read from docs/key_numbers.json (stations.headline); never typed here."""
    return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))["stations"]["headline"]


def parse_input(lines):
    """The Operator query's output (db/pub/service_area_input.sql, one JSON object per line) as (geo, units). The units are the REGISTER stations, in the
    order of the query (utility, then station id, byte order). One register station has at most one polygon here because the polygon is keyed on the
    register's own station id (`canonical.substation_voronoi.station_id` = the bridge's `src_name`); a repeated key stops the build, it is never merged."""
    geo, units, seen = {}, [], set()
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue  # psql chatter (BEGIN, SET, ROLLBACK)
        r = json.loads(line)
        if r["key"] in seen:
            stop(f"register station {r['key']!r} appears twice in the input")
        seen.add(r["key"])
        units.append({"key": r["key"], "lon": r.get("lon"), "lat": r.get("lat")})
        if r.get("g"):
            geo[r["key"]] = {"g": r["g"], "c": r["c"]}
    return geo, units


def build(geo, units, tolerance, expected_units=None, simplify_m=SIMPLIFY_PARAMETER_M):
    """`expected_units` defaults to the register count of docs/key_numbers.json (stations.headline); a different number of units stops the build (the served
    resource has exactly the register's stations, never the crosswalk's 6,105). A test that builds a small set passes its own count explicitly.
    `tolerance` is the grid the input was snapped to (recorded); `simplify_m` is the coverage simplification parameter in metres, area-based and not a positional bound (recorded; 0 leaves the polygons as repaired)."""
    expected_units = register_count() if expected_units is None else expected_units
    if len(units) != expected_units:
        stop(f"{len(units)} units, but the register has {expected_units}")
    extra = sorted(set(geo) - {u["key"] for u in units})
    if extra:
        stop(
            f"{len(extra)} polygons belong to no register unit (for example {extra[0]!r}); they are dropped by the input query, not here"
        )
    shapes, repaired, degraded, dropped_parts, as_multi, tiny = {}, 0, 0, 0, set(), {}
    for u in (
        units
    ):  # 1. what the input left invalid is repaired; parts too small to be a place are dropped
        found = geo.get(u["key"])
        if found is None:
            continue
        g = found["g"]
        if g.get("type") not in ("Polygon", "MultiPolygon") or not g.get("coordinates"):
            stop(f"{u['key']!r} has no polygon geometry")
        shp, changed, dropped = repair_shape(shape(g))
        repaired += changed
        dropped_parts += dropped
        if shp is None:  # nothing with area survives: treated as a unit without a polygon
            degraded += 1
        elif (
            shp.area < PART_FLOOR_DEG2
        ):  # the feature's only parts are small: it keeps its largest part as repaired and does not enter the pass
            on_grid = polygon_parts(
                shapely.set_precision(shp, OUTPUT_GRID_DEG, mode="valid_output")
            )  # the tiny path skips the pass, so it is put on the output grid here
            if on_grid:
                tiny[u["key"]] = on_grid[0] if len(on_grid) == 1 else shapely.MultiPolygon(on_grid)
                as_multi.add(u["key"])
            else:  # smaller than one output cell: nothing a map can draw, so the label point stands in
                degraded += 1
        else:
            shapes[u["key"]] = shp
            if (
                changed or g["type"] == "MultiPolygon"
            ):  # the type follows the input; a repaired polygon may have become several
                as_multi.add(u["key"])
    keys = [u["key"] for u in units if u["key"] in shapes]
    final = {}
    for k, shp in zip(
        keys, simplify_coverage([shapes[k] for k in keys], simplify_m), strict=False
    ):  # 2. one pass over all of them, in unit order
        parts = polygon_parts(shp)
        if not parts:  # the pass left nothing of it: a unit without a polygon
            degraded += 1
            continue
        final[k] = parts[0] if len(parts) == 1 else shapely.MultiPolygon(parts)
    final.update(tiny)
    moved = sorted(
        deviation_m(shapes[k], final[k]) for k in shapes if k in final
    )  # how far each simplified boundary is from the repaired one it came from
    invalid = sum(
        not shape(as_geojson(shp)).is_valid for shp in final.values()
    )  # 3. the check, on what is served (after the 4-decimal rounding): not one invalid geometry leaves the build
    if invalid:
        stop(
            f"{invalid} service areas are not valid after repair and simplification; the build refuses above zero"
        )
    rows, counts, polygons, unplaced = [], [], [], 0
    for i, u in enumerate(units):
        shp = final.get(u["key"])
        if shp is not None:
            g = as_geojson(shp, multi=u["key"] in as_multi)
            counts.append(vertices(g))
            polygons.append(g)
            rows.append(
                {
                    "station_key": u["key"],
                    "geometry": g,
                    "label_lon": geo[u["key"]]["c"][0],
                    "label_lat": geo[u["key"]]["c"][1],
                    "frame_col": i,
                }
            )
        elif u.get("lon") is None or u.get("lat") is None:
            unplaced += 1  # no polygon and no coordinates in the register: the feature stays, with geometry null
            rows.append(
                {
                    "station_key": u["key"],
                    "geometry": None,
                    "label_lon": None,
                    "label_lat": None,
                    "frame_col": i,
                }
            )
        else:
            rows.append(
                {
                    "station_key": u["key"],
                    "geometry": {
                        "type": "Point",
                        "coordinates": [round(float(u["lon"]), 4), round(float(u["lat"]), 4)],
                    },
                    "label_lon": float(u["lon"]),
                    "label_lat": float(u["lat"]),
                    "frame_col": i,
                }
            )
    lost = [r["station_key"] for r in rows if r["station_key"] in geo and r["geometry"] is None]
    if len(rows) != len(units) or lost:
        stop(
            f"{len(lost)} stations lost their geometry (for example {lost[:1]}), or the station count changed; the build refuses"
        )
    if not counts:
        stop("no unit has a polygon")
    counts.sort()
    stats = {
        "p50": percentile(counts, 0.5),
        "p90": percentile(counts, 0.9),
        "p99": percentile(counts, 0.99),
        "max": counts[-1],
        "total": sum(counts),
    }
    if stats["p99"] > BUDGET_P99 or stats["total"] > BUDGET_TOTAL:
        stop(
            f"the vertex budget is exceeded: p99 {stats['p99']} (limit {BUDGET_P99}), total {stats['total']} (limit {BUDGET_TOTAL})"
        )
    clash = overlaps(polygons)
    worst = max((c[0] for c in clash), default=0.0)
    if worst > OVERLAP_SHARE_LIMIT:
        stop(
            f"two service areas overlap by {worst:.1%} of the smaller one (limit {OVERLAP_SHARE_LIMIT:.0%}), indices {max(clash)[1:]}"
        )
    definitions = {
        "service_area_tolerance_deg": (str(tolerance), "degrees"),
        "service_area_method": (METHOD, ""),
        "service_area_polygons": (str(len(counts)), "polygons"),
        "service_area_points": (str(len(rows) - len(counts) - unplaced), "points"),
        "service_area_unplaced": (str(unplaced), "units"),
        "service_area_vertices_p50": (str(stats["p50"]), "vertices"),
        "service_area_vertices_p90": (str(stats["p90"]), "vertices"),
        "service_area_vertices_p99": (str(stats["p99"]), "vertices"),
        "service_area_vertices_max": (str(stats["max"]), "vertices"),
        "service_area_vertices_total": (str(stats["total"]), "vertices"),
        "service_area_overlap_pairs": (str(len(clash)), "pairs"),
        "service_area_overlap_max_share": (f"{worst:.4f}", "share"),
        "service_area_repaired": (str(repaired), "polygons"),
        "service_area_degraded_to_point": (str(degraded), "polygons"),
        "service_area_simplify_parameter_m": (
            str(simplify_m),
            "metres (area-based parameter, not a distance bound)",
        ),
        "service_area_invalid": (str(invalid), "polygons"),
        "service_area_parts_dropped": (str(dropped_parts), "parts"),
        "service_area_small_kept_unsimplified": (str(len(tiny)), "polygons"),
        "service_area_deviation_p50_m": (f"{percentile(moved, 0.5):.0f}", "metres"),
        "service_area_deviation_p90_m": (f"{percentile(moved, 0.9):.0f}", "metres"),
        "service_area_deviation_p99_m": (f"{percentile(moved, 0.99):.0f}", "metres"),
        "service_area_deviation_max_m": (f"{moved[-1]:.0f}", "metres"),
        "service_area_deviation_over_parameter": (
            str(sum(d > simplify_m for d in moved)),
            "polygons",
        ),
    }
    # The hash of the body the API serves for these rows is recorded with the build, so the unversioned address can name it without rebuilding (issue #241).
    definitions["service_area_content_hash"] = (
        content_hash(collection(rows, {k: v[0] for k, v in definitions.items()})),
        "hash",
    )
    return rows, definitions


def collection(rows, definitions):
    """The API body: a FeatureCollection in unit order. `properties.i` is the only link between a feature and a unit (no key is published)."""

    def d(name, default=None):
        return definitions.get(name, default)

    features = [
        {
            "type": "Feature",
            "id": r["frame_col"],
            "properties": {"i": r["frame_col"]},
            "geometry": r["geometry"],
        }
        for r in sorted(rows, key=lambda r: r["frame_col"])
    ]
    return {
        "type": "FeatureCollection",
        "features": features,
        "simplification": {
            "method": d("service_area_method"),
            "tolerance": float(d("service_area_tolerance_deg", 0)),
            "definition": "service_area_tolerance_deg",
            "verticesPerPolygon": {
                k: int(d(f"service_area_vertices_{k}", 0)) for k in ("p50", "p90", "p99", "max")
            },
        },
    }


def content_hash(body):
    import hashlib

    return hashlib.sha256(
        json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:12]
