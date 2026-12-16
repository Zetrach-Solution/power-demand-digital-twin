"""db/migrate_026_grid_registry.sql's SQL functions must agree with dt/grid/jis_mesh.py
(review of migrate_026, phase 1, IWA-154).

The migration generates cells entirely in SQL rather than loading a Python-generated CSV
(~150 MB in git history at this table's scale), so the SQL and the already-reviewed Python
arithmetic are two independent implementations of one grid. These tests are what proves
they agree instead of assuming it because both were written to the same formula -- the
shape of check the reviewer applied to the Python side with outside anchors (Tokyo
Station, 4,000 random coordinates, exact tiling).

What is checked, each against the Python module:
  * grid.mesh_code_sql(lat, lon)        -- the point-to-cell lookup
  * grid.mesh_code_from_index(i, j)     -- the lattice-to-code step the fill uses
  * grid.mesh_bounds_sql(code)          -- the cell's own bounds, bit for bit. The first
    draft of the fill built envelopes from the unsnapped minimum of the Voronoi extent, so
    every cell sat off the real grid while its code came out right; a code-only test cannot
    see that, a bounds test can.
  * h3-pg's point argument order (x = longitude), when the h3 extension is installed.

Live database required (DT_DB_CONTAINER / DT_DSN). With none reachable the tests skip, as
the other database-backed tests do on a runner without one; governance/check_contracts.py
reruns on a machine that has it. Each test creates the functions from the migration file's
own text -- never a hand-copied second version -- as session-scoped (pg_temp) functions, so
nothing here writes anything that outlives the test.
"""
import pathlib
import random
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt import db  # noqa: E402
from dt.grid.jis_mesh import mesh_bounds, mesh_code  # noqa: E402

MIGRATION = REPO / "db" / "migrate_026_grid_registry.sql"
SAMPLE_SIZE = 10_000
BATCH_SIZE = 300  # keeps each VALUES literal well under Windows' command-line limit


@pytest.fixture(scope="module")
def live_db(throwaway_db):
    try:
        db.rows("SELECT 1")
    except (SystemExit, OSError, FileNotFoundError) as e:  # dt.db exits rather than raising
        pytest.skip(f"no reachable database: {e}")


def _definition(name):
    """The newest CREATE OR REPLACE FUNCTION grid.<name>(...) statement among migrate_026
    and the timestamped migrations after it (a later migration redefines a function, as
    migrate_202612160021 does grid.mesh_code_sql), verbatim."""
    found = None
    for path in [MIGRATION, *sorted(MIGRATION.parent.glob("migrate_2*.sql"))]:
        m = re.search(rf"CREATE OR REPLACE FUNCTION grid\.{name}\(.*?\$\$;",
                      path.read_text(encoding="utf-8"), re.DOTALL)
        if m:
            found = m.group(0)
    assert found, f"no migration defines grid.{name}()"
    return found


def _function_sql(name):
    """grid.<name>()'s current definition, re-homed to pg_temp with every grid function it
    calls, so a change to the real function is automatically what this checks."""
    sql = _definition(name)
    for callee in ("mesh_code_from_index",):
        if callee != name and f"grid.{callee}(" in sql:
            sql = _function_sql(callee) + "\n" + sql.replace(f"grid.{callee}(", f"pg_temp.{callee}(")
    return sql.replace(f"FUNCTION grid.{name}", f"FUNCTION pg_temp.{name}", 1)


def _random_points(n, seed=20260924):
    """n pseudo-random (lat, lon) points across Japan's real span, not only real substation
    coordinates, so the arithmetic is checked over the mesh's full domain."""
    rng = random.Random(seed)
    return [(rng.uniform(24.0, 45.6), rng.uniform(123.0, 154.0)) for _ in range(n)]


def _run_batches(function_sql, items, select_template, fmt):
    """Run `select_template` over batches of `items` (each rendered by `fmt` into a VALUES
    row) in one psql session per batch, returning the data rows. dt.db opens a fresh session
    per call, so the CREATE FUNCTION and the SELECT travel as one script."""
    out = []
    for i in range(0, len(items), BATCH_SIZE):
        values = ",".join(fmt(x) for x in items[i:i + BATCH_SIZE])
        for row in db.rows(function_sql + "\n" + select_template.format(values=values)):
            out.append(row)
    return out


def test_grid_mesh_code_sql_agrees_with_the_python_module(live_db):
    # random points, plus cell edges built by float arithmetic: an edge belongs to the cell
    # north and east of it in both implementations (#1213)
    edges = ([((p * 40 + k * 0.5) / 60, 139.3) for p in range(50, 55) for k in range(80)]
             + [(35.3, u + k * 0.0125) for u in range(122, 146) for k in range(80)])
    points = _random_points(SAMPLE_SIZE) + edges
    rows = _run_batches(
        _function_sql("mesh_code_sql"), points,
        "SELECT lat, lon, pg_temp.mesh_code_sql(lat, lon) FROM (VALUES {values}) AS t(lat, lon);",
        lambda p: f"({p[0]!r},{p[1]!r})")
    mismatches = []
    for row in rows:
        if len(row) != 3:
            continue   # psql's own "CREATE FUNCTION" status line, not a data row
        lat, lon, sql_code = float(row[0]), float(row[1]), row[2]
        if mesh_code(lat, lon, 4) != sql_code:
            mismatches.append((lat, lon, mesh_code(lat, lon, 4), sql_code))
    assert not mismatches, (
        f"{len(mismatches)} of {len(points)} points disagree between grid.mesh_code_sql() and "
        f"jis_mesh.mesh_code(): {mismatches[:5]}")


def test_grid_mesh_code_from_index_agrees_with_the_python_module(live_db):
    rng = random.Random(20261006)
    # the lattice the fill walks: i = floor(lat*240), j = floor(lon*160), over Japan's span
    lattice = [(rng.randint(24 * 240, int(45.6 * 240)), rng.randint(123 * 160, 154 * 160))
               for _ in range(SAMPLE_SIZE)]
    rows = _run_batches(
        _function_sql("mesh_code_from_index"), lattice,
        "SELECT i, j, pg_temp.mesh_code_from_index(i, j) FROM (VALUES {values}) AS t(i, j);",
        lambda ij: f"({ij[0]},{ij[1]})")
    mismatches = []
    for row in rows:
        if len(row) != 3:
            continue
        i, j, sql_code = int(row[0]), int(row[1]), row[2]
        py_code = mesh_code((i + 0.5) / 240, (j + 0.5) / 160, 4)   # the cell's own centre
        if py_code != sql_code:
            mismatches.append((i, j, py_code, sql_code))
    assert not mismatches, (
        f"{len(mismatches)} of {len(lattice)} lattice cells: grid.mesh_code_from_index() "
        f"disagrees with the code of the cell's centre: {mismatches[:5]}")


def test_grid_mesh_bounds_sql_equals_the_python_module_bit_for_bit(live_db):
    codes = sorted({mesh_code(lat, lon, 4) for lat, lon in _random_points(SAMPLE_SIZE, seed=11)})
    rows = _bounds_rows(codes)
    mismatches = []
    for row in rows:
        if len(row) != 5:
            continue
        code = row[0]
        sql = tuple(float(x) for x in row[1:])
        py = mesh_bounds(code)                       # (lat_min, lat_max, lon_min, lon_max)
        if sql != py:                                # exact: same operations, same order
            mismatches.append((code, sql, py))
    assert not mismatches, (
        f"{len(mismatches)} of {len(codes)} codes: grid.mesh_bounds_sql() is not equal to "
        f"jis_mesh.mesh_bounds() bit for bit: {mismatches[:3]}")


def _bounds_rows(codes):
    fn = _function_sql("mesh_bounds_sql")
    out = []
    for i in range(0, len(codes), BATCH_SIZE):
        values = ",".join(f"('{c}')" for c in codes[i:i + BATCH_SIZE])
        script = (fn + "\nSELECT t.c, b.lat_min, b.lat_max, b.lon_min, b.lon_max "
                  f"FROM (VALUES {values}) AS t(c), LATERAL pg_temp.mesh_bounds_sql(t.c) AS b;")
        out.extend(db.rows(script))
    return out


def test_grid_cells_from_the_lattice_tile_without_gaps_or_overlaps():
    """Neighbouring lattice cells must meet along a shared edge: the first draft's offset
    would not have broken a point lookup, but it breaks tiling against the real grid."""
    rng = random.Random(7)
    for _ in range(2000):
        i, j = rng.randint(24 * 240, int(45.6 * 240)), rng.randint(123 * 160, 154 * 160)
        c0 = mesh_bounds(mesh_code((i + 0.5) / 240, (j + 0.5) / 160, 4))
        north = mesh_bounds(mesh_code((i + 1.5) / 240, (j + 0.5) / 160, 4))
        east = mesh_bounds(mesh_code((i + 0.5) / 240, (j + 1.5) / 160, 4))
        assert abs(c0[1] - north[0]) < 1e-12, (i, j)        # lat_max meets the next lat_min
        assert abs(c0[3] - east[2]) < 1e-12, (i, j)         # lon_max meets the next lon_min
        # and the cell is where the lattice says it is, not shifted off it
        assert abs(c0[0] - i / 240) < 1e-9 and abs(c0[2] - j / 160) < 1e-9, (i, j, c0)


def test_h3_point_argument_is_longitude_first(live_db):
    have_h3 = db.rows("SELECT count(*) FROM pg_extension WHERE extname = 'h3'")
    if not have_h3 or have_h3[0][0] == "0":
        pytest.skip("the h3 extension is not installed in this database (needs the h3 image)")
    # Tokyo Station, lon 139.7671 lat 35.6812. A swapped order lands near 36N 140E mirrored
    # nowhere near Tokyo, so the round trip is the check.
    row = db.rows("SELECT h3_cell_to_lat_lng(h3_lat_lng_to_cell(point(139.7671, 35.6812), 9))")[0]
    lon, lat = (float(x) for x in re.findall(r"-?\d+\.\d+", row[0])[:2])
    assert abs(lon - 139.7671) < 0.01 and abs(lat - 35.6812) < 0.01, row
