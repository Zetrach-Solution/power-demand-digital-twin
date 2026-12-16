#!/usr/bin/env python3
"""The JIS regional mesh code (JIS X0410), pure arithmetic (decision 0019 §5.2, phase 1).

Chosen as the platform's base grid because the inputs already are: the
Zenrin data are gridded at 500 m, which is exactly the JIS "half mesh" (4次メッシュ,  cjk-ok: source-term
二分の一地域メッシュ) — the standard's own 1 km "kijun" mesh (3次メッシュ) split into four.  cjk-ok: source-term
No geometry engine is needed to place a point in its cell or to find a cell's bounds:
both directions are fixed fractions of a degree, so the whole hierarchy is closed-form.

**The four levels used here**, each mesh code being the previous level's code with more
digits appended (so a level-3 code is always a prefix of the level-4 codes inside it):

| level | digits | cell size (approx) | lat step | lon step |
|---|---|---|---|---|
| 1 (80 km, "primary") | 4  | ~80 km  | 40'      | 1°       |
| 2 (10 km, "secondary")| 6 | ~10 km  | 5'       | 0.125°   |
| 3 (1 km, "kijun"/base)| 8 | ~1 km   | 0.5'=30" | 0.0125°=45" |
| 4 (500 m, "half")     | 9 | ~500 m  | 0.25'=15"| 0.00625°=22.5" |

Level 4's final digit numbers the 2×2 split of its level-3 parent as **1=south-west,
2=south-east, 3=north-west, 4=north-east** (JIS X0410's own convention: south/west half
first in each pair, then north/east).

`mesh_code(lat, lon, level)` and `mesh_bounds(code)` are exact inverses of each other
(round-trip is what `self_test()` and the unit tests both check) — neither needs the
other level's inputs, so either can be used standalone, and computing all four levels
for a point costs one pass, not four.
"""

import math

# A point within this fraction of a level-4 cell below an edge is on the edge: the
# float error of computing an edge coordinate (e.g. 139 + 3 * 0.0125) is ~1e-12 of a cell.
_EPS = 1e-9

# Cell sizes in degrees, indexed by level (1-based); lat in degrees, lon in degrees.
_LAT_STEP = {1: 40 / 60, 2: 5 / 60, 3: 0.5 / 60, 4: 0.25 / 60}
_LON_STEP = {1: 1.0, 2: 0.125, 3: 0.0125, 4: 0.00625}


def mesh_code(lat, lon, level=4):
    """The JIS mesh code containing (lat, lon) at `level` (1-4), as a string of 4/6/8/9
    digits. A point on a cell edge belongs to the cell to its north and east, at every
    level (`mesh_index`). Raises ValueError for a level outside 1-4 or a point outside the mesh's own
    domain: **both** `lat` and `lon` must produce a level-1 prefix that fits its fixed
    two digits each (`p1` in 0-99, `u1` in 0-99) — a negative or absurdly large `lat`
    (the reviewer's example: -5, from an accidentally swapped argument order) produced
    a negative `p1`, and `f"{p1:02d}"` renders a negative number as e.g. `"-8"` rather
    than raising: the code still comes out 4 characters long, `mesh_level()` accepts it
    as a plausible level-1 code, and only the stray `-` gives away that it names
    nothing. Checking longitude alone (the original guard) caught a swapped order only
    when it happened to leave `lon` out of range too — this checks both fields directly
    against the two-digit width the format string only assumes."""
    if level not in (1, 2, 3, 4):
        raise ValueError(f"mesh_code: level must be 1-4, got {level!r}")

    i, j = mesh_index(lat, lon)
    p1, r_lat = divmod(i, 160)
    u1, r_lon = divmod(j, 160)
    u1 -= 100
    if not (0 <= p1 <= 99):
        raise ValueError(
            f"mesh_code: lat={lat!r} is outside the mesh's own domain "
            f"(its level-1 row {p1} does not fit two digits; check argument "
            "order and units — degrees, not radians)"
        )
    if not (0 <= u1 <= 99):
        raise ValueError(
            f"mesh_code: lon={lon!r} is outside the mesh's own domain "
            f"(its level-1 column {u1} does not fit two digits; check "
            "argument order and units — degrees, not radians)"
        )
    # Integer arithmetic from here on: 20 lattice rows (columns) make a level-2 row
    # (column), 2 make a level-3 one, and the remainder picks the level-4 half.
    code = f"{p1:02d}{u1:02d}"
    if level == 1:
        return code
    code += f"{r_lat // 20}{r_lon // 20}"
    if level == 2:
        return code
    code += f"{r_lat % 20 // 2}{r_lon % 20 // 2}"
    if level == 3:
        return code
    return code + str(1 + r_lon % 2 + 2 * (r_lat % 2))  # 1=SW 2=SE 3=NW 4=NE


def mesh_index(lat, lon):
    """The level-4 lattice cell (i, j) containing (lat, lon): i = floor(lat * 240 + eps),
    j = floor(lon * 160 + eps), a level-4 cell being 1/240 deg of latitude by 1/160 deg
    of longitude. One floor per axis, so no float error accumulates across levels, and
    `eps` (1e-9 of a cell) puts a point lying on a cell edge, up to float rounding, in the
    cell to its north and east at every level. grid.mesh_code_sql() takes the same rule."""
    return math.floor(lat * 240 + _EPS), math.floor(lon * 160 + _EPS)


def mesh_level(code):
    """The level (1-4) a mesh code's own length implies. Raises ValueError for any
    other length — never guesses."""
    lengths = {4: 1, 6: 2, 8: 3, 9: 4}
    if len(code) not in lengths:
        raise ValueError(
            f"mesh_level: {code!r} is not a valid JIS mesh code length "
            f"(4, 6, 8 or 9 digits; got {len(code)})"
        )
    return lengths[len(code)]


def mesh_bounds(code):
    """(lat_min, lat_max, lon_min, lon_max) for `code`, at whatever level its own length
    implies. Exact inverse of mesh_code(): for any (lat, lon) inside the returned box,
    mesh_code(lat, lon, mesh_level(code)) == code."""
    level = mesh_level(code)
    p1, u1 = int(code[0:2]), int(code[2:4])
    lat_min = p1 * 40 / 60
    lon_min = u1 + 100
    lat_max = lat_min + _LAT_STEP[1]
    lon_max = lon_min + _LON_STEP[1]
    if level == 1:
        return lat_min, lat_max, lon_min, lon_max

    p2, u2 = int(code[4]), int(code[5])
    lat_min += p2 * 5 / 60
    lon_min += u2 * 0.125
    lat_max = lat_min + _LAT_STEP[2]
    lon_max = lon_min + _LON_STEP[2]
    if level == 2:
        return lat_min, lat_max, lon_min, lon_max

    p3, u3 = int(code[6]), int(code[7])
    lat_min += p3 * 0.5 / 60
    lon_min += u3 * 0.0125
    lat_max = lat_min + _LAT_STEP[3]
    lon_max = lon_min + _LON_STEP[3]
    if level == 3:
        return lat_min, lat_max, lon_min, lon_max

    d4 = int(code[8])
    if d4 not in (1, 2, 3, 4):
        raise ValueError(f"mesh_bounds: {code!r}'s final digit must be 1-4, got {d4}")
    half_lon = (d4 - 1) % 2
    half_lat = (d4 - 1) // 2
    lat_min += half_lat * 0.25 / 60
    lon_min += half_lon * 0.00625
    lat_max = lat_min + _LAT_STEP[4]
    lon_max = lon_min + _LON_STEP[4]
    return lat_min, lat_max, lon_min, lon_max


def mesh_parent(code, level):
    """`code` truncated to `level`'s digit count — the ancestor mesh at a coarser level
    (e.g. a level-4 cell's level-3 "kijun" parent). Raises ValueError if `level` is not
    coarser than or equal to `code`'s own level."""
    own_level = mesh_level(code)
    if level > own_level:
        raise ValueError(
            f"mesh_parent: level {level} is finer than {code!r}'s own "
            f"level {own_level}; a parent can only be coarser or equal"
        )
    lengths = {1: 4, 2: 6, 3: 8, 4: 9}
    return code[: lengths[level]]


def self_test():
    """A pure, offline sanity check: round-trip for a spread of real Japanese
    coordinates, tiling (four level-4 children of one level-3 parent exactly cover it,
    no gap, no overlap), and one well-known reference (central Tokyo's level-1 code,
    "5339" — cited constantly in Japanese municipal statistics as the standard example
    of this mesh system, independent of anything this module computes)."""
    ok, lines = True, []

    tokyo_lat, tokyo_lon = 35.6895, 139.6917
    code1 = mesh_code(tokyo_lat, tokyo_lon, 1)
    right = code1 == "5339"
    ok &= right
    lines.append(f"  {'ok   ' if right else '★FAILED'} Tokyo's level-1 mesh is 5339 (got {code1})")

    # Round-trip: for a spread of points across Japan (Hokkaido to Okinawa), the code's
    # own bounds must contain the point that produced it, at every level.
    points = [
        (43.0621, 141.3544),
        (35.6895, 139.6917),
        (34.6937, 135.5023),
        (33.5904, 130.4017),
        (26.2124, 127.6809),
        (45.4165, 141.6673),
        (24.4001, 123.8001),
    ]
    for lat, lon in points:
        for level in (1, 2, 3, 4):
            code = mesh_code(lat, lon, level)
            lat_min, lat_max, lon_min, lon_max = mesh_bounds(code)
            right = (lat_min <= lat < lat_max) and (lon_min <= lon < lon_max)
            ok &= right
            if not right:
                lines.append(
                    f"  ★FAILED round-trip ({lat},{lon}) level {level}: "
                    f"code {code} bounds ({lat_min},{lat_max},{lon_min},{lon_max})"
                )
    lines.append(
        f"  {'ok   ' if ok else '★FAILED'} round-trip containment for "
        f"{len(points)} points × 4 levels"
    )

    # Tiling: a level-3 cell's four level-4 children partition it exactly.
    lat3_min, lat3_max, lon3_min, lon3_max = mesh_bounds("53393611")
    children_bounds = [mesh_bounds("53393611" + str(d)) for d in (1, 2, 3, 4)]
    lat_mid = (lat3_min + lat3_max) / 2
    lon_mid = (lon3_min + lon3_max) / 2
    expected = {
        1: (lat3_min, lat_mid, lon3_min, lon_mid),  # SW
        2: (lat3_min, lat_mid, lon_mid, lon3_max),  # SE
        3: (lat_mid, lat3_max, lon3_min, lon_mid),  # NW
        4: (lat_mid, lat3_max, lon_mid, lon3_max),  # NE
    }
    tiling_ok = True
    for d, (lat_min, lat_max, lon_min, lon_max) in zip((1, 2, 3, 4), children_bounds, strict=False):
        want = expected[d]
        close = all(
            abs(a - b) < 1e-9
            for a, b in zip((lat_min, lat_max, lon_min, lon_max), want, strict=False)
        )
        tiling_ok &= close
        if not close:
            lines.append(
                f"  ★FAILED tiling for child {d}: got {(lat_min, lat_max, lon_min, lon_max)}, "
                f"want {want}"
            )
    ok &= tiling_ok
    lines.append(
        f"  {'ok   ' if tiling_ok else '★FAILED'} the four level-4 children of "
        f"one level-3 cell partition it exactly (no gap, no overlap)"
    )

    # mesh_parent() round-trips against a truncated code.
    code4 = mesh_code(tokyo_lat, tokyo_lon, 4)
    right = (
        mesh_parent(code4, 3) == code4[:8]
        and mesh_parent(code4, 1) == code4[:4]
        and mesh_parent(code4, 4) == code4
    )
    ok &= right
    lines.append(
        f"  {'ok   ' if right else '★FAILED'} mesh_parent() truncates to the requested level"
    )

    return ok, lines


if __name__ == "__main__":
    import sys

    ok, lines = self_test()
    print("jis_mesh self-test\n" + "\n".join(lines))
    print(
        "verdict: the mesh arithmetic is consistent"
        if ok
        else "verdict: ★the mesh arithmetic's self-test fails"
    )
    sys.exit(0 if ok else 1)
