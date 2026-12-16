"""dt/grid/jis_mesh.py: the JIS regional mesh code arithmetic (decision 0019 §5.2, phase
1). Pure functions, no database, no geometry engine -- the whole point of using this
mesh as the platform's base grid is that placing a point in its cell, and finding a
cell's own bounds, are both closed-form.
"""
import importlib.util
import math
import pathlib
import random

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("jis_mesh", REPO / "dt" / "grid" / "jis_mesh.py")
jm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jm)

# A spread of real Japanese coordinates: Hokkaido, Tokyo, Osaka, Kyushu, Okinawa,
# Wakkanai (near the northern tip) and Yonaguni (the westernmost inhabited island) --
# the actual span the platform's ten utility areas need to cover.
POINTS = [
    (43.0621, 141.3544),   # Sapporo
    (35.6895, 139.6917),   # Tokyo
    (34.6937, 135.5023),   # Osaka
    (33.5904, 130.4017),   # Fukuoka
    (26.2124, 127.6809),   # Naha
    (45.4165, 141.6673),   # Wakkanai
    (24.4001, 123.8001),   # near Yonaguni, nudged off an exact mesh boundary
]


def test_tokyos_level_1_mesh_is_the_standard_reference_code():
    """5339 is cited constantly in Japanese municipal statistics as the textbook
    level-1 (primary, ~80 km) mesh for central Tokyo -- independent of anything this
    module computes, so it is a real external check, not a round-trip of itself."""
    assert jm.mesh_code(35.6895, 139.6917, 1) == "5339"


@pytest.mark.parametrize("lat,lon", POINTS)
@pytest.mark.parametrize("level", [1, 2, 3, 4])
def test_mesh_bounds_contains_the_point_that_produced_the_code(lat, lon, level):
    code = jm.mesh_code(lat, lon, level)
    lat_min, lat_max, lon_min, lon_max = jm.mesh_bounds(code)
    assert lat_min <= lat < lat_max
    assert lon_min <= lon < lon_max


@pytest.mark.parametrize("level,digits", [(1, 4), (2, 6), (3, 8), (4, 9)])
def test_mesh_code_length_matches_its_level(level, digits):
    assert len(jm.mesh_code(35.6895, 139.6917, level)) == digits


def test_mesh_level_reads_the_length():
    assert jm.mesh_level("5339") == 1
    assert jm.mesh_level("533946") == 2
    assert jm.mesh_level("53394611") == 3
    assert jm.mesh_level("533946111") == 4


def test_mesh_level_refuses_an_invalid_length():
    with pytest.raises(ValueError, match="not a valid"):
        jm.mesh_level("123")


def test_mesh_code_refuses_an_invalid_level():
    with pytest.raises(ValueError, match="level must be 1-4"):
        jm.mesh_code(35.0, 139.0, level=5)


def test_mesh_code_refuses_arguments_swapped():
    """A caller passing (lon, lat) in the wrong order produces a `lat` nowhere near
    Japan -- refuse loudly rather than emit a code that silently means nothing."""
    with pytest.raises(ValueError, match="lat=139.0 is outside"):
        jm.mesh_code(139.0, 35.0)   # swapped


def test_mesh_code_refuses_a_longitude_outside_the_mesh_domain():
    with pytest.raises(ValueError, match="lon=35.0 is outside"):
        jm.mesh_code(35.0, 35.0)   # a plausible lat, but lon west of the mesh's domain


def test_mesh_code_refuses_a_negative_latitude(monkeypatch):
    """The reviewer's own catch: a negative (or otherwise out-of-domain) latitude
    produced a negative level-1 row, and Python's `f"{-8:02d}"` formats it as `"-8"`
    rather than raising -- the resulting code was still 4 characters long, so
    mesh_level() accepted it as a plausible level-1 code, and only a stray `-`
    inside it gave away that it named nothing. The domain guard now checks the
    computed row/column against their two-digit width directly, not just longitude."""
    with pytest.raises(ValueError, match="lat=-5.*outside"):
        jm.mesh_code(-5.0, 139.0)


def test_mesh_code_refuses_a_latitude_too_far_north_for_two_digits():
    with pytest.raises(ValueError, match="outside"):
        jm.mesh_code(70.0, 139.0)   # p1 = floor(70*60/40) = 105, does not fit 0-99


def test_the_four_level_4_children_of_one_level_3_cell_tile_it_exactly():
    """No gap, no overlap -- the property the whole crosswalk design (IWA-154) leans
    on: every level-4 cell belongs to exactly one level-3 parent, and every point in
    the parent belongs to exactly one of the four children."""
    parent = "53393611"
    lat3_min, lat3_max, lon3_min, lon3_max = jm.mesh_bounds(parent)
    lat_mid = (lat3_min + lat3_max) / 2
    lon_mid = (lon3_min + lon3_max) / 2
    expected = {
        1: (lat3_min, lat_mid, lon3_min, lon_mid),
        2: (lat3_min, lat_mid, lon_mid, lon3_max),
        3: (lat_mid, lat3_max, lon3_min, lon_mid),
        4: (lat_mid, lat3_max, lon_mid, lon3_max),
    }
    for digit, want in expected.items():
        got = jm.mesh_bounds(parent + str(digit))
        for g, w in zip(got, want, strict=False):
            assert g == pytest.approx(w, abs=1e-9)


def test_mesh_bounds_refuses_an_invalid_final_digit():
    with pytest.raises(ValueError, match="final digit must be 1-4"):
        jm.mesh_bounds("533946115")


def test_mesh_parent_truncates_to_the_requested_level():
    code4 = jm.mesh_code(35.6895, 139.6917, 4)
    assert jm.mesh_parent(code4, 3) == code4[:8]
    assert jm.mesh_parent(code4, 2) == code4[:6]
    assert jm.mesh_parent(code4, 1) == code4[:4]
    assert jm.mesh_parent(code4, 4) == code4


def test_mesh_parent_refuses_a_level_finer_than_the_codes_own():
    code3 = jm.mesh_code(35.6895, 139.6917, 3)
    with pytest.raises(ValueError, match="finer than"):
        jm.mesh_parent(code3, 4)


# Cell edges built by float arithmetic, the way a caller derives them from a corner, a
# bound or a lattice. The old level-by-level cascade put 960 of the 1,920 longitude edges,
# 9 of the 400 1 km latitude edges and 8 of the 320 primary and secondary latitude edges
# in the cell to the south or west (#1213).
EDGE_FAMILIES = {
    "primary and secondary latitude": [((p * 40 + k * 5) / 60, 139.3)
                                       for p in range(30, 70) for k in range(8)],
    "1 km latitude": [((p * 40 + k * 0.5) / 60, 139.3) for p in range(50, 55) for k in range(80)],
    "1 km longitude": [(35.3, u + k * 0.0125) for u in range(122, 146) for k in range(80)],
    "500 m corners": [((53 * 40 + k * 0.25) / 60, 139 + m * 0.00625)
                      for k in range(0, 160, 7) for m in range(0, 160, 3)],
}


@pytest.mark.parametrize("family", EDGE_FAMILIES)
def test_a_point_on_a_cell_edge_belongs_to_the_cell_north_and_east_of_it(family):
    """At every level the point lies in its cell and not on the cell's north or east edge:
    a point put in the cell to its south or west sits on that cell's far edge instead."""
    shifted = []
    for lat, lon in EDGE_FAMILIES[family]:
        for level in (1, 2, 3, 4):
            lat_min, lat_max, lon_min, lon_max = jm.mesh_bounds(jm.mesh_code(lat, lon, level))
            if not (lat_min - 1e-9 <= lat < lat_max - 1e-9 and lon_min - 1e-9 <= lon < lon_max - 1e-9):
                shifted.append((lat, lon, level))
    assert not shifted, f"{len(shifted)} edge points shifted, e.g. {shifted[:5]}"


def test_every_point_off_an_edge_gets_the_code_exact_arithmetic_gives():
    """100,000 seeded points across Japan, against the lattice cell computed in exact
    rational arithmetic from each float's own value: the lattice rule changes the code of
    no point off an edge."""
    from fractions import Fraction

    rng = random.Random(20261216)
    wrong = []
    for _ in range(100_000):
        lat, lon = rng.uniform(24.0, 45.6), rng.uniform(122.0, 154.0)
        i, j = math.floor(Fraction(lat) * 240), math.floor(Fraction(lon) * 160)
        p1, r_lat = divmod(i, 160)
        u1, r_lon = divmod(j, 160)
        want = (f"{p1:02d}{u1 - 100:02d}{r_lat // 20}{r_lon // 20}"
                f"{r_lat % 20 // 2}{r_lon % 20 // 2}{1 + r_lon % 2 + 2 * (r_lat % 2)}")
        if jm.mesh_code(lat, lon, 4) != want:
            wrong.append((lat, lon))
    assert not wrong, f"{len(wrong)} points, e.g. {wrong[:5]}"


def test_self_test_passes():
    ok, lines = jm.self_test()
    assert ok, "\n".join(lines)
