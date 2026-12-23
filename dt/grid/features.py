#!/usr/bin/env python3
"""500 m grid features from the finer public sources, and the proof that they are the sources' own (grid step 2, A2).

The dwelling table (`public_data.census_dwelling_mesh_1km`) was built by summing a 250 m e-Stat product up to 1 km, and
the land-use table (`public_data.landuse_mesh_1km`) by counting 100 m cells of KSJ L03-b-16 up to 1 km
(`dt/ingest/ingest_dwelling_mesh.py`, `ingest_landuse_mesh_national.py`). JIS meshes nest, so the same raw files give
the 500 m cells exactly (`dt/grid/aggregate.py`). This module rebuilds those 500 m cells from the raw files already on
disk (no download, no network) and checks them. `--check` writes nothing: no database row, no file.

    python dt/grid/features.py --check                 read-only: rebuild and compare, write nothing
    DT_DB_CONTAINER=pgdt-db ALLOW_DB_WRITE=1 python dt/grid/features.py --apply
                                                                  a window step: load grid.feature_* (migrate_032)

Two checks, in this order:

1. **The geometry of the 100 m order (a hard stop).** The land-use files name each 100 m cell by a 10-digit code, and
   `aggregate.half_code` reads the last two digits as row then column. Re-summing to 1 km cannot test that (a swapped
   order moves value between the south-east and north-west cells of one mesh and leaves every 1 km total unchanged), so
   the cells' own polygons are compared with their codes, for every cell in a sample of files (`--geometry-files N`,
   default 8, spread over the sorted list; `--geometry-all` for every file). One mismatch stops the run before anything
   is built from the files, with the count that would agree if the order were the other way.
   **In a released window use `--geometry-all`**: the default sample is for a quick look, and a window is where every
   file should be examined.
2. **The re-sum.** The 500 m cells are folded back to 1 km and compared with the stored 1 km tables, key by key, exactly
   (these are counts). A cell present on one side only, or a value that differs, is a failure. This proves the 1 km
   totals; with check 1 it proves the placement as well.

Exit 0 only when both pass. Suppressed cells ('*' in the e-Stat files) are read as zero, as the original ingest did,
and counted per 500 m cell in `n_suppressed`, so the understatement is visible rather than silent.

`--apply` (a window step, after migrate_032 has created the five empty tables) runs check 1 first and stops on it, then
builds four feature tables and loads them in ONE transaction that also recomputes the invariants the dbt tests `dbt/tests/contracts/c36_*.sql` state
and rolls back on any failure:

- `grid.feature_dwelling_500m`  from the 250 m files: `native_resolution` 250m, `derivation` nested_sum;
- `grid.feature_landuse_500m`   from the 100 m files: 100m, nested_sum (not compared with `landuse_mesh_1km`, which
  is doubled; its invariants are that a 500 m cell holds at most 25 cells and its classes sum to n100);
- `grid.feature_census_500m`    from `public_data.census_mesh_1km`: 1km, equal_split (extensive, divided);
- `grid.feature_climate_500m`   from `public_data.climate_mesh_1km`: 1km, replicated (intensive, copied, never divided).

Only cells in the registry (`grid.cell_500m`) are loaded; what falls outside it, and 1 km meshes with no registry
child, are counted in `grid.feature_report`, never dropped silently. It needs ALLOW_DB_WRITE=1, takes the database lock,
and writes as `pgdt_platform`, dt/db's default role, through the ingest layer's `pgdt_ingest` (INSERT and TRUNCATE on the five
tables, migrate_202612152200; decision 0065). It refuses the superuser (`DT_DB_SUPERUSER=1`) and any other `DT_DB_ROLE`.
The target is named: `DT_DB_CONTAINER` must be set explicitly (a rehearsal names its throwaway, the window names
the warehouse container, pgdt-db or the name it carries today); an unset variable is a refusal, not a default, and the run prints the target before it reads anything.
"""

import argparse
import csv
import io
import os
import pathlib
import re
import sys
import tempfile
import unicodedata
import zipfile

import numpy as np
import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt.grid import aggregate as agg  # noqa: E402

ROOT = _R
DWELLING_DIR = ROOT / "data" / "estat_dwelling_mesh"
LANDUSE_DIR = ROOT / "data" / "ksj" / "L03b"

# The land-use code to column map of the original ingest, unchanged.
CODE2COL = {
    "0100": "paddy",
    "0200": "agri",
    "0500": "forest",
    "0600": "waste",
    "0700": "building",
    "0901": "road",
    "0902": "rail",
    "1000": "other",
    "1100": "water",
    "1400": "beach",
    "1500": "sea",
    "1600": "golf",
}
LANDUSE_COLS = [
    "paddy",
    "agri",
    "forest",
    "waste",
    "building",
    "road",
    "rail",
    "other",
    "water",
    "beach",
    "sea",
    "golf",
]
CELL_LAT_DEG, CELL_LON_DEG = 3 / 3600, 4.5 / 3600  # a 100 m cell: 3" by 4.5"
# The total of households in the e-Stat 250 m files. The original ingest searched for 世帯総数, which no file has,  # cjk-ok: data
# and wrote NULL; the files' total is 住宅に住む一般世帯数 (general households living in housing), their first value column.  # cjk-ok: data
TOTAL_LABEL = "住宅に住む一般世帯数"  # cjk-ok: data


def _clean(s):
    return unicodedata.normalize("NFKC", s).replace(" ", "").strip()


def _int_field(x):
    """The original ingest's reading of an e-Stat field: blank, '*', '-' and 'X' are zero. Returns (value, suppressed)."""
    x = x.strip()
    if x in ("", "*", "-", "X"):
        return 0, int(x in ("*", "X"))
    return int(float(x)), 0


def read_dwelling_zip(raw):
    """One e-Stat 250 m dwelling file (the bytes of a zip) as a frame `code`, `detached_hh`, `total_hh`, `n_suppressed`."""
    zf = zipfile.ZipFile(io.BytesIO(raw))
    data = zf.read(zf.namelist()[0])
    txt = data.decode("cp932", "replace")
    if "世帯" not in txt[:3000]:  # cjk-ok: data
        txt = data.decode("utf-8-sig", "replace")
    rows = list(csv.reader(io.StringIO(txt)))
    labels = [_clean(x) for x in rows[1]]
    if "一戸建世帯数" not in labels:  # cjk-ok: data
        raise ValueError(
            f"no column named 一戸建世帯数; households columns seen: {[x for x in labels if '世帯' in x][:6]}"  # cjk-ok: data
        )
    i_det = labels.index("一戸建世帯数")  # cjk-ok: data
    if TOTAL_LABEL not in labels:
        raise ValueError(
            f"no column named {TOTAL_LABEL}; households columns seen: {[x for x in labels if '世帯' in x][:6]}"  # cjk-ok: data
        )
    i_tot = labels.index(TOTAL_LABEL)
    out = []
    for row in rows[2:]:
        if not row or not row[0].isdigit() or len(row[0]) != 10 or len(row) <= i_det:
            continue
        det, s1 = _int_field(row[i_det])
        tot, s2 = _int_field(row[i_tot]) if i_tot is not None and len(row) > i_tot else (np.nan, 0)
        out.append((row[0], det, tot, s1 + s2))
    return pd.DataFrame(out, columns=["code", "detached_hh", "total_hh", "n_suppressed"])


def build_dwelling(directory=DWELLING_DIR):
    """The 500 m dwelling cells (`detached_hh`, `total_hh`, `n_suppressed`) from every 250 m file in the directory."""
    parts = []
    files = sorted(pathlib.Path(directory).glob("tblT001198_*.zip"))
    if not files:
        raise FileNotFoundError(f"no tblT001198_*.zip files in {directory}")
    for fp in files:
        fine = read_dwelling_zip(fp.read_bytes())
        if len(fine):
            parts.append(
                agg.fold_nested(
                    fine, "code", "quarter", extensive=["detached_hh", "total_hh", "n_suppressed"]
                )
            )
    out = pd.concat(parts, ignore_index=True)
    if out["mesh_code"].duplicated().any():
        raise ValueError("a 500 m cell appears in two files")
    return out, len(files)


def _shp_in(zip_path, workdir):
    zipfile.ZipFile(zip_path).extractall(workdir)
    found = sorted(p for p in pathlib.Path(workdir).rglob("*.shp"))
    return found[0] if found else None


def landuse_cells(shp_path, with_geometry=False):
    """The 100 m land-use cells of one shapefile as a frame `code`, `col` (and bounds when asked)."""
    import geopandas as gpd

    g = gpd.read_file(shp_path, ignore_geometry=not with_geometry)
    mcol, lcol = (
        g.columns[0],
        g.columns[1],
    )  # positions, not the Shift-JIS names (as the original ingest)
    out = pd.DataFrame(
        {"code": g[mcol].astype(str).to_numpy(), "lu": g[lcol].astype(str).str.zfill(4).to_numpy()}
    )
    if with_geometry:
        b = g.geometry.bounds
        out["minx"], out["miny"], out["maxx"], out["maxy"] = (
            b["minx"].to_numpy(),
            b["miny"].to_numpy(),
            b["maxx"].to_numpy(),
            b["maxy"].to_numpy(),
        )
    out = out[out["code"].str.len() >= 8].copy()  # as the original ingest
    out["col"] = out["lu"].map(CODE2COL)
    return out


def fold_landuse(cells):
    """Count the mapped land-use cells into 500 m cells: one column per land use and `n100`, as the 1 km table has."""
    mapped = cells[cells["col"].notna()].copy()
    for c in LANDUSE_COLS:
        mapped[c] = (mapped["col"] == c).astype(int)
    mapped["n100"] = 1
    return agg.fold_nested(mapped, "code", "tenth", extensive=[*LANDUSE_COLS, "n100"])


def build_landuse(directory=LANDUSE_DIR):
    """The 500 m land-use cells from every L03-b zip in the directory (attributes only, one file at a time)."""
    files = sorted(pathlib.Path(directory).glob("*.zip"))
    if not files:
        raise FileNotFoundError(f"no zip files in {directory}")
    parts = []
    for fp in files:
        with tempfile.TemporaryDirectory() as d:
            shp = _shp_in(fp, d)
            if shp is None:
                continue
            parts.append(fold_landuse(landuse_cells(shp)))
    out = pd.concat(parts, ignore_index=True)
    if out["mesh_code"].duplicated().any():
        raise ValueError("a 500 m cell appears in two files")
    return out, len(files)


def pick_files(files, n):
    """n files spread evenly over the sorted list (all of them when n is None or at least the list's length)."""
    files = sorted(files)
    if n is None or n >= len(files):
        return files
    idx = np.unique(np.linspace(0, len(files) - 1, n).round().astype(int))
    return [files[i] for i in idx]


def geometry_check(directory=LANDUSE_DIR, n_files=8):
    """Compare the cells' own polygons with their codes. Returns `{files, checked, mismatched, swapped_would_agree, size_ok, examples}`."""
    files = pick_files(pathlib.Path(directory).glob("*.zip"), n_files)
    total = {
        "files": len(files),
        "checked": 0,
        "mismatched": 0,
        "swapped_would_agree": 0,
        "examples": [],
        "size_ok": True,
    }
    for fp in files:
        with tempfile.TemporaryDirectory() as d:
            shp = _shp_in(fp, d)
            if shp is None:
                continue
            cells = landuse_cells(shp, with_geometry=True)
            cells = cells[cells["code"].str.fullmatch(r"[0-9]{10}")]
            lats, lons = (cells["miny"] + cells["maxy"]) / 2, (cells["minx"] + cells["maxx"]) / 2
            res = agg.check_tenth_geometry(cells["code"], lats, lons)
            h, w = (
                float((cells["maxy"] - cells["miny"]).median()),
                float((cells["maxx"] - cells["minx"]).median()),
            )
            if len(cells) and not (
                abs(h / CELL_LAT_DEG - 1) < 0.05 and abs(w / CELL_LON_DEG - 1) < 0.05
            ):
                total["size_ok"] = False
            for k in ("checked", "mismatched", "swapped_would_agree"):
                total[k] += res[k]
            total["examples"] += res["examples"][: max(0, 5 - len(total["examples"]))]
    return total


def resum_and_compare(rebuilt, stored, columns):
    """Fold the 500 m cells back to 1 km and compare with the stored 1 km table, exactly. Returns the three lists of `agg.compare`."""
    back = agg.resum_to_1km(rebuilt, extensive=columns)
    return agg.compare(back, stored, "mesh_1km", columns)


def _stored_from_db(table, columns):
    from dt import db as _db

    return _db.frame(
        f"SELECT mesh_1km, {', '.join(columns)} FROM public_data.{table}",  # noqa: S608 (table and columns from main()'s fixed pairs)
        ["mesh_1km", *columns],
        num=columns,
    )


CENSUS_COLS = ["population", "households"]
CLIMATE_COLS = ["solar_annual_mj", "temp_annual_c", "temp_aug_c", "temp_jan_c", "snow_max_cm"]
# table -> (columns in the order of the table, the frame's value columns)
APPLY_TABLES = {
    "feature_dwelling_500m": [
        "mesh_code",
        "detached_hh",
        "total_hh",
        "n_suppressed",
        "n_source_cells",
        "native_resolution",
        "derivation",
    ],
    "feature_landuse_500m": [
        "mesh_code",
        "n100",
        *LANDUSE_COLS,
        "n_source_cells",
        "native_resolution",
        "derivation",
    ],
    "feature_census_500m": ["mesh_code", *CENSUS_COLS, "native_resolution", "derivation"],
    "feature_climate_500m": ["mesh_code", *CLIMATE_COLS, "native_resolution", "derivation"],
}


def restrict_to_registry(frame, registry):
    """The rows whose 500 m cell is in the registry, and what was left outside. Returns `(inside, n_outside, outside)`."""
    reg = set(registry)
    mask = frame["mesh_code"].isin(reg)
    return frame[mask].reset_index(drop=True), int((~mask).sum()), frame[~mask]


def build_one_km_features(registry, census, climate):
    """The two 1 km sources on the registry's cells: census split (extensive), climate copied (intensive).

    Returns `(census_500m, climate_500m, report)`; the report holds the 1 km meshes with no registry child and the
    mass that cannot be placed, so the loss is on record."""
    cen, orphans = agg.from_1km(census, "mesh_1km", registry, extensive=CENSUS_COLS)
    clim, clim_orphans = agg.from_1km(climate, "mesh_1km", registry, intensive=CLIMATE_COLS)
    lost = census[census["mesh_1km"].isin(set(orphans))]
    report = {
        "census_orphan_meshes": len(orphans),
        "census_orphan_population": float(lost["population"].fillna(0).sum()),
        "census_orphan_households": float(lost["households"].fillna(0).sum()),
        "climate_orphan_meshes": len(clim_orphans),
        "census_1km_population_total": float(census["population"].fillna(0).sum()),
        "census_1km_households_total": float(census["households"].fillna(0).sum()),
    }
    return cen, clim, report


def _csv_block(frame, columns):
    buf = io.StringIO()
    frame[columns].to_csv(buf, index=False, header=False, na_rep="", lineterminator="\n")
    return buf.getvalue()


def apply_script(tables, report):
    """The one SQL script that loads the four tables, records the report, checks the invariants and commits.

    `tables` maps a table name (a key of `APPLY_TABLES`) to its frame; `report` maps a report item to a number. It is
    a single transaction: any failed statement or a failed invariant stops it with nothing written (ON_ERROR_STOP).
    The data goes in with COPY ... FROM STDIN inside the same script, so there is no second connection and no file.
    NaN is written as an empty field (NULL)."""
    if set(tables) != set(APPLY_TABLES):
        raise ValueError(f"tables must be exactly {sorted(APPLY_TABLES)}, got {sorted(tables)}")
    out = [
        "BEGIN;",
        "TRUNCATE grid.feature_report, " + ", ".join(f"grid.{t}" for t in APPLY_TABLES) + ";",
    ]
    for t, cols in APPLY_TABLES.items():
        missing = [c for c in cols if c not in tables[t].columns]
        if missing:
            raise ValueError(f"{t}: missing columns {missing}")
        if tables[t]["mesh_code"].duplicated().any():
            raise ValueError(f"{t}: a 500 m cell appears twice")
        out.append(f"COPY grid.{t} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv);")
        out.append(_csv_block(tables[t], cols).rstrip("\n"))
        out.append("\\.")
    from dt import db as _db

    items = {**{f"rows_{t.split('_')[1]}": float(len(tables[t])) for t in APPLY_TABLES}, **report}
    for item, value in items.items():
        out.append(
            _db.bind(
                "INSERT INTO grid.feature_report (item, value) VALUES (%s, %s);",
                [item, float(value)],
            )
        )
    out.append(_INVARIANTS_SQL)
    out.append(
        "INSERT INTO grid.feature_report (item, value, note) VALUES ('loaded', 1, 'dt/grid/features.py --apply');"
    )
    out.append("COMMIT;")
    return ("\n".join(out) + "\n").encode("utf-8")


# The invariants of the dbt tests c36_*, recomputed inside the loading transaction so a bad load rolls back.
_INVARIANTS_SQL = """DO $$
DECLARE bad bigint; cp double precision; sp double precision; ch double precision; sh double precision;
BEGIN
  SELECT count(*) INTO bad FROM grid.feature_landuse_500m
   WHERE n100 > 25 OR n100 <> n_source_cells
      OR abs(paddy + agri + forest + waste + building + road + rail + other + water + beach + sea + golf - n100) > 1e-9;
  IF bad > 0 THEN RAISE EXCEPTION 'grid features: % land-use cells hold more than 25 source cells or do not sum to n100', bad; END IF;
  SELECT count(*) INTO bad FROM grid.feature_dwelling_500m WHERE n_source_cells > 4;
  IF bad > 0 THEN RAISE EXCEPTION 'grid features: % dwelling cells hold more than 4 source cells', bad; END IF;
  SELECT coalesce(sum(population), 0), coalesce(sum(households), 0) INTO cp, ch FROM grid.feature_census_500m;
  SELECT coalesce(sum(c.population), 0), coalesce(sum(c.households), 0) INTO sp, sh FROM public_data.census_mesh_1km c
   WHERE EXISTS (SELECT 1 FROM grid.cell_500m g WHERE left(g.mesh_code, 8) = c.mesh_1km);
  IF abs(cp - sp) > 1e-6 * greatest(sp, 1) OR abs(ch - sh) > 1e-6 * greatest(sh, 1) THEN
    RAISE EXCEPTION 'grid features: census totals differ from the 1 km table (population % vs %, households % vs %)', cp, sp, ch, sh;
  END IF;
  SELECT count(*) INTO bad FROM grid.feature_climate_500m f JOIN public_data.climate_mesh_1km c ON c.mesh_1km = left(f.mesh_code, 8)
   WHERE f.solar_annual_mj IS DISTINCT FROM c.solar_annual_mj::float8 OR f.temp_annual_c IS DISTINCT FROM c.temp_annual_c::float8
      OR f.temp_aug_c IS DISTINCT FROM c.temp_aug_c::float8 OR f.temp_jan_c IS DISTINCT FROM c.temp_jan_c::float8
      OR f.snow_max_cm IS DISTINCT FROM c.snow_max_cm::float8;
  IF bad > 0 THEN RAISE EXCEPTION 'grid features: % climate cells differ from their 1 km parent', bad; END IF;
  SELECT count(*) INTO bad FROM (
    SELECT 1 FROM grid.feature_dwelling_500m WHERE derivation = 'undefined_zero_weight'
    UNION ALL SELECT 1 FROM grid.feature_landuse_500m WHERE derivation = 'undefined_zero_weight'
    UNION ALL SELECT 1 FROM grid.feature_census_500m WHERE derivation = 'undefined_zero_weight'
    UNION ALL SELECT 1 FROM grid.feature_climate_500m WHERE derivation = 'undefined_zero_weight') u;
  IF bad > 0 THEN RAISE EXCEPTION 'grid features: % rows have an undefined weighted mean', bad; END IF;
END $$;"""


def _registry_from_db():
    from dt import db as _db

    return [r[0] for r in _db.rows("SELECT mesh_code FROM grid.cell_500m")]


def _census_climate_from_db():
    from dt import db as _db

    census = _db.frame(
        "SELECT mesh_1km, population, households FROM public_data.census_mesh_1km",
        ["mesh_1km", "population", "households"],
        num=CENSUS_COLS,
    )
    climate = _db.frame(
        "SELECT mesh_1km, " + ", ".join(CLIMATE_COLS) + " FROM public_data.climate_mesh_1km",  # noqa: S608 (CLIMATE_COLS)
        ["mesh_1km", *CLIMATE_COLS],
        num=CLIMATE_COLS,
    )
    return census, climate


def _write_to_db(script):
    from dt import db as _db

    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-q"], input=script, capture_output=True)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


def _geometry_stop(a):
    """Check 1. Returns an exit code (2) when the run must stop, else None."""
    print("== 1. the 100 m order, against the cells' own geometry (hard stop)")
    geo = geometry_check(a.landuse_dir, None if a.geometry_all else a.geometry_files)
    print(
        f"   {geo['files']} files, {geo['checked']:,} cells checked, {geo['mismatched']:,} mismatched "
        f"({geo['swapped_would_agree']:,} would agree if row and column were the other way); cell size as expected: {geo['size_ok']}"
    )
    if geo["checked"] == 0:
        print(
            "STOP: no cell was checked; a check that examines nothing passes by examining nothing."
        )
        return 2
    if geo["mismatched"] or not geo["size_ok"]:
        for ex in geo["examples"]:
            print(
                f"   e.g. {ex[0]}: polygon centre ({ex[1]:.6f}, {ex[2]:.6f}), code implies ({ex[3]:.6f}, {ex[4]:.6f})"
            )
        print(
            'STOP: the 100 m codes do not read as row-then-column from the south-west, or the cells are not 3" by 4.5". '
            "Nothing built from these files may be used until aggregate.half_code is corrected."
        )
        return 2
    return None


THROWAWAY_NAME = re.compile(r"pgdt_[a-z0-9_]+")
# The ingest layer's login; pgdt_ingest holds the writes (migrate_202612152200).
WRITE_ROLE = "pgdt_platform"


def check_write_role(env):
    """Why this process may not write as the role it would connect as, or None. The load runs as WRITE_ROLE, dt/db's default: never the
    superuser (`DT_DB_SUPERUSER=1`) and never another `DT_DB_ROLE`, whose writes are not the ingest layer's (decision 0065, migrate_202612152200)."""
    if env.get("DT_DB_SUPERUSER"):
        return f"DT_DB_SUPERUSER is set: the load writes as {WRITE_ROLE} through pgdt_ingest (migrate_202612152200), never as the superuser; unset it"
    role = env.get("DT_DB_ROLE") or WRITE_ROLE
    if role != WRITE_ROLE:
        return f"DT_DB_ROLE={role}: the load writes as {WRITE_ROLE} through pgdt_ingest (migrate_202612152200); unset DT_DB_ROLE"
    return None


def check_write_target(env):
    """Why this process may not write, or None. A writer here may name the warehouse container or a `pgdt_` throwaway, nothing else.

    Refused: an unset `DT_DB_CONTAINER` (a default must not pick a database for a writer); any `DT_DSN`, which dt/db
    follows to whatever server it names, whatever the container says; and any other name. The warehouse answers to its pgdt name and to the name the host setting PGDT_DB_CONTAINER_NAME gives it, resolved as
    dt/db's client.container() resolves DT_DB_CONTAINER (retired_names.live); each setting is read from `env` first, then from the host's
    settings (dt/paths.py). A throwaway's label and network are the rule of the tool that starts it (db/pub/restore_drill.py); this is the
    loader's own list of what it will ever write to."""
    from dt.db import retired_names

    def host(setting):
        return (env.get(setting) or "").strip() or retired_names.host_setting(setting)

    db_setting = retired_names.HOST_NAMED["pgdt-db"]
    host_name = host(db_setting)
    live = host_name or "pgdt-db"  # the warehouse container's name on this host
    warehouse = {"pgdt-db", live}
    target = env.get("DT_DB_CONTAINER")
    if env.get("DT_DSN"):
        return (
            "DT_DSN is set: dt/db follows it to any server, whatever DT_DB_CONTAINER says; "
            "unset it for a writer"
        )
    if not target:
        return (
            f"name the target, DT_DB_CONTAINER={live} for the window or the throwaway's name for a rehearsal; "
            "an unset variable must not pick a database for a writer"
        )
    resolved = (
        host_name if target == "pgdt-db" and host_name else retired_names.live(target)
    )  # what dt/db connects to
    if target in warehouse or resolved in warehouse or THROWAWAY_NAME.fullmatch(target):
        return None
    hint = (
        ""
        if host_name
        else f"; if {target!r} is the warehouse's name on this host, set {db_setting} to it (RUNBOOK, Host settings)"
    )
    return f"{target!r} is neither the warehouse container ({live}) nor a pgdt_ throwaway; a writer names one of those{hint}"


def _acquire_lock():
    """The database lock, taken as this tool (IWA-150). test_db_lock_writers pins that this happens before the first write."""
    from dt.db import lock as _dblock

    _dblock.acquire_for_process("grid_features")  # a loader excludes the gate and other writers


def do_apply(a, registry_loader, source_loader, writer, lock=None, environ=None):
    """The loading run. Returns an exit code; nothing is written before every step before the COPY has passed."""
    env = os.environ if environ is None else environ
    if env.get("ALLOW_DB_WRITE") != "1":
        print("refused: --apply writes the database; set ALLOW_DB_WRITE=1 for a released window.")
        return 3
    why = check_write_role(env) or check_write_target(env)
    if why:
        print("refused: " + why + ".")
        return 3
    print(f"target database container: {env['DT_DB_CONTAINER']}")
    (lock or _acquire_lock)()
    stop = _geometry_stop(a)
    if stop is not None:
        return stop
    print("== 2. build the four feature tables from the raw files and the two 1 km tables")
    registry = registry_loader()
    if not registry:
        print(
            "STOP: the registry (grid.cell_500m) is empty or unreachable; migrate_026 is not applied."
        )
        return 2
    dwelling, n_dw = build_dwelling(a.dwelling_dir)
    landuse, n_lu = build_landuse(a.landuse_dir)
    census, climate = source_loader()
    dw_in, dw_out, _ = restrict_to_registry(dwelling, registry)
    lu_in, lu_out, lu_drop = restrict_to_registry(landuse, registry)
    cen, clim, rep = build_one_km_features(registry, census, climate)
    report = {
        **rep,
        "dwelling_cells_outside_registry": dw_out,
        "landuse_cells_outside_registry": lu_out,
        "landuse_n100_outside_registry": float(lu_drop["n100"].sum()),
        "dwelling_suppressed_fields": float(dw_in["n_suppressed"].sum()),
        "undefined_zero_weight_rows": float(
            sum(agg.count_undefined(f) for f in (dw_in, lu_in, cen, clim))
        ),
    }
    tables = {
        "feature_dwelling_500m": dw_in,
        "feature_landuse_500m": lu_in,
        "feature_census_500m": cen,
        "feature_climate_500m": clim,
    }
    for t, f in tables.items():
        print(f"   {t}: {len(f):,} rows")
    for k, v in report.items():
        print(f"   report {k}: {v:,.0f}")
    print(f"   ({n_dw} dwelling files, {n_lu} land-use files)")
    script = apply_script(tables, report)
    print(
        f"== 3. load in one transaction ({len(script) / 1e6:,.0f} MB of script, invariants inside, rolled back on any failure)"
    )
    rc, out = writer(script)
    if rc:
        print("FAILED, nothing was written:\n" + "\n".join(out.strip().splitlines()[-6:]))
        return 1
    print("LOADED; run the dbt tests of dbt/tests/contracts/c36_*.sql: they bite now.")
    return 0


def main(
    argv=None,
    stored_loader=_stored_from_db,
    registry_loader=_registry_from_db,
    source_loader=_census_climate_from_db,
    writer=_write_to_db,
    lock=None,
    environ=None,
):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="read-only: rebuild and compare, write nothing"
    )
    mode.add_argument(
        "--apply", action="store_true", help="a window step: load grid.feature_* in one transaction"
    )
    ap.add_argument("--dwelling-dir", default=str(DWELLING_DIR))
    ap.add_argument("--landuse-dir", default=str(LANDUSE_DIR))
    ap.add_argument(
        "--geometry-files",
        type=int,
        default=8,
        help="files whose cells' polygons are compared with their codes",
    )
    ap.add_argument("--geometry-all", action="store_true", help="compare every file's cells (slow)")
    ap.add_argument(
        "--only",
        choices=("dwelling", "landuse"),
        help="run the re-sum for one product only (the geometry stop always runs)",
    )
    a = ap.parse_args(argv)
    if a.apply:
        if a.only:
            ap.error("--only belongs to --check: a load builds all four tables")
        return do_apply(a, registry_loader, source_loader, writer, lock=lock, environ=environ)

    stop = _geometry_stop(a)
    if stop is not None:
        return stop

    failures = 0
    print("== 2. the 500 m cells re-summed to 1 km against the stored 1 km tables")
    for name, build, d, table, cols in (
        (
            "dwelling",
            build_dwelling,
            a.dwelling_dir,
            "census_dwelling_mesh_1km",
            ["detached_hh", "total_hh"],
        ),
        ("landuse", build_landuse, a.landuse_dir, "landuse_mesh_1km", ["n100", *LANDUSE_COLS]),
    ):
        if a.only and a.only != name:
            continue
        rebuilt, n_files = build(d)
        stored = stored_loader(table, cols)
        only_new, only_old, differing = resum_and_compare(rebuilt, stored, cols)
        ok = not (only_new or only_old or differing)
        failures += not ok
        extra = (
            f", {int(rebuilt['n_suppressed'].sum()):,} suppressed fields read as zero"
            if "n_suppressed" in rebuilt
            else ""
        )
        print(
            f"   {name}: {n_files} files, {len(rebuilt):,} cells of 500 m{extra}; only rebuilt {len(only_new)}, only stored "
            f"{len(only_old)}, differing {len(differing)} -> {'PASS' if ok else 'FAIL'}"
        )
        for item in only_new[:3] + only_old[:3] + differing[:3]:
            print("     ", item)
        if differing:
            rs = agg.ratio_summary(
                agg.resum_to_1km(rebuilt, extensive=cols), stored, "mesh_1km", cols
            )
            if rs:
                print(
                    f"      stored / rebuilt over the {rs['pairs']:,} differing values: min {rs['min']:.4f}, median {rs['median']:.4f}, "
                    f"max {rs['max']:.4f}; {rs['exactly_median']:,} of them exactly the median "
                    f"({'a uniform factor, not a scatter of disagreements' if rs['exactly_median'] == rs['pairs'] else 'not uniform'})"
                )
    print("ALL PASSED" if not failures else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
