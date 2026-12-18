#!/usr/bin/env python3
"""Rebuild the two 1 km tables the A2 check found wrong, from the raw files already on disk (decision D28, IWA-154).

What was found (A2, Zetrach-Solution/power-grid-dt-history#191, read-only runs on 2026-10-08):

- `public_data.landuse_mesh_1km` is exactly twice its source: `n100` is 200 on all 486,800 rows where a 1 km mesh holds 100
  cells of 100 m, and every land-use column is doubled the same way (stored / rebuilt is 2.0000 on all 1,753,656 differing
  values). The shares (`building / n100`) the maps use are unaffected; no absolute count is read by anything.
- `public_data.census_dwelling_mesh_1km.total_hh` is NULL on all 176,963 rows. The files carry the total under
  住宅に住む一般世帯数, not under the 世帯総数 the ingest searched for, so the ingest wrote NULL. Nothing reads it.  cjk-ok: data
  `detached_hh` is right (it equals the raw files on every row) and feeds `pv_mesh_1km`, hence the engine's PV inputs.

This tool replaces the first table's counts with the raw files' own and fills the second's `total_hh`, and **leaves
`detached_hh` byte-identical**, which it proves with a checksum taken before and after inside the same transaction.

    python dt/grid/rebuild_mesh_1km.py --check                        read-only: what would change, and what refuses
    DT_DB_CONTAINER=pgdt-db ALLOW_DB_WRITE=1 python dt/grid/rebuild_mesh_1km.py --apply

`--check` rebuilds both tables from the raw files (after the geometry hard stop of `dt/grid/features.py`) and compares
them with what is stored. It **refuses** unless the change is exactly the two defects and nothing else: the key sets
are equal; every stored land-use value is exactly twice the rebuilt one; `detached_hh` equals the rebuilt value on every
row; `total_hh` is NULL on every stored row. A table that has changed since this tool was written, or been rebuilt
already, is refused, not overwritten.

`--apply` (a window step, after a fresh backup) takes the lock, and in ONE transaction: checksums `detached_hh`; loads the
rebuilt values into temporary tables; re-checks the same conditions in SQL; updates the land-use counts and fills
`total_hh` (no other column of either table is written); checks the `detached_hh` checksum is unchanged and that no
count exceeds 100; refreshes the two catalog rows (usage `reference`, the doubling sentence gone); and writes
`canonical.correction_log`. Any failed check rolls everything back. It writes as `pgdt_platform`, dt/db's default role: every
write above is the ingest layer's (`pgdt_ingest`), so it refuses the superuser (`DT_DB_SUPERUSER`) and any other `DT_DB_ROLE`, through
`dt/grid/features.py`'s `check_write_role` (#479 slice 3).

The two ingest scripts that made the defects (`dt/ingest/ingest_landuse_mesh_national.py`,
`ingest_dwelling_mesh.py`) carry a note that they are superseded; they are one-shots and are not re-run.
"""

import argparse
import io
import os
import pathlib
import sys

_R = pathlib.Path(__file__).resolve()  # run as a script, the repository root is not on sys.path
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt.grid import aggregate as agg  # noqa: E402
from dt.grid import features as feat  # noqa: E402

LANDUSE = "public_data.landuse_mesh_1km"
DWELLING = "public_data.census_dwelling_mesh_1km"
LANDUSE_COLUMNS = ["n100", *feat.LANDUSE_COLS]
UNIFORM_FACTOR = 2.0  # what the A2 runs measured; anything else is refused


def rebuild_frames(dwelling_dir=feat.DWELLING_DIR, landuse_dir=feat.LANDUSE_DIR):
    """The two tables as the raw files give them, at 1 km: `(landuse, dwelling)` frames keyed by `mesh_1km`."""
    lu500, _ = feat.build_landuse(landuse_dir)
    dw500, _ = feat.build_dwelling(dwelling_dir)
    lu = agg.resum_to_1km(lu500, extensive=LANDUSE_COLUMNS)
    dw = agg.resum_to_1km(dw500, extensive=["detached_hh", "total_hh"])
    return lu, dw


def plan(rebuilt_lu, stored_lu, rebuilt_dw, stored_dw):
    """What the rebuild would change, and why it must refuse. Returns `{refusals, notes}`; no refusal means go.

    A refusal is a condition under which the rebuild would do more than fix the two found defects."""
    refusals, notes = [], []
    only_new, only_old, _ = agg.compare(rebuilt_lu, stored_lu, "mesh_1km", [])
    if only_new or only_old:
        refusals.append(
            f"land use: the key sets differ (rebuilt only {len(only_new)}, stored only {len(only_old)})"
        )
    rs = agg.ratio_summary(rebuilt_lu, stored_lu, "mesh_1km", LANDUSE_COLUMNS)
    if rs is None:
        refusals.append(
            "land use: stored and rebuilt already agree (nothing to rebuild, or the table was rebuilt before)"
        )
    else:
        uniform = rs["exactly_median"] == rs["pairs"] and abs(rs["median"] - UNIFORM_FACTOR) < 1e-12
        notes.append(
            f"land use: stored / rebuilt over {rs['pairs']:,} differing values: min {rs['min']:.4f}, median {rs['median']:.4f}, max {rs['max']:.4f}"
        )
        if not uniform:
            refusals.append(
                "land use: the difference is not exactly a factor of 2 on every value; this tool fixes the doubling only"
            )
        _, _, differing = agg.compare(rebuilt_lu, stored_lu, "mesh_1km", LANDUSE_COLUMNS)
        undoubled = [d for d in differing if d[3] != UNIFORM_FACTOR * d[2]]
        if undoubled:
            refusals.append(
                f"land use: {len(undoubled)} values are not exactly twice the rebuilt one, e.g. {undoubled[0]}"
            )
    only_new, only_old, differing = agg.compare(rebuilt_dw, stored_dw, "mesh_1km", ["detached_hh"])
    if only_new or only_old:
        refusals.append(
            f"dwelling: the key sets differ (rebuilt only {len(only_new)}, stored only {len(only_old)})"
        )
    if differing:
        refusals.append(
            f"dwelling: detached_hh differs from the raw files on {len(differing)} rows; it must stay byte-identical, so this is not run"
        )
    if stored_dw["total_hh"].notna().any():
        refusals.append(
            "dwelling: total_hh is already filled on some rows; this tool fills an empty column only"
        )
    notes.append(
        f"dwelling: total_hh would be filled on {int(rebuilt_dw['total_hh'].notna().sum()):,} rows; detached_hh untouched"
    )
    return {"refusals": refusals, "notes": notes}


def _csv(frame, columns):
    buf = io.StringIO()
    out = frame[columns].copy()
    for c in columns[1:]:
        out[c] = out[c].round().astype("Int64")  # integer columns; an empty field is NULL
    out.to_csv(buf, index=False, header=False, na_rep="", lineterminator="\n")
    return buf.getvalue().rstrip("\n")


_LU_DDL = ", ".join(f"{c} int" for c in LANDUSE_COLUMNS)
_LU_SET = ", ".join(f"{c} = s.{c}" for c in LANDUSE_COLUMNS)

_LANDUSE_DESCRIPTION = (
    "KSJ L03-b-16 land use on a 1 km mesh: the number of 100 m cells of each class (n100 at most 100). "
    "Rebuilt from the raw files by dt/grid/rebuild_mesh_1km.py (D28, IWA-154) after the first load had doubled every count."
)
_DWELLING_DESCRIPTION = (
    "2020 census households by type of dwelling on a 1 km mesh, summed from e-Stat T001198 (250 m): detached_hh = detached "
    "households, total_hh = general households living in housing (住宅に住む一般世帯数). Suppressed fields are read as zero."  # cjk-ok: data (written to the source catalogue)
)


# apply_script's parts. The names in them are this module's LANDUSE, DWELLING and LANDUSE_COLUMNS; the COPY rows go between the parts
# as plain text, and the two values of the catalog rows are bound (_RECORD_SQL), so nothing else enters the SQL.
_BEFORE_SQL = f"""
CREATE TEMP TABLE _before ON COMMIT DROP AS
  SELECT md5(string_agg(mesh_1km || ':' || coalesce(detached_hh::text, 'NULL'), ',' ORDER BY mesh_1km)) AS h, count(*) AS n
    FROM {DWELLING};
CREATE TEMP TABLE _lu (mesh_1km text PRIMARY KEY, {_LU_DDL}) ON COMMIT DROP;
COPY _lu (mesh_1km, {", ".join(LANDUSE_COLUMNS)}) FROM STDIN WITH (FORMAT csv);
"""  # noqa: S608 (DWELLING, LANDUSE_COLUMNS)
_DWELLING_COPY_SQL = """
\\.
CREATE TEMP TABLE _dw (mesh_1km text PRIMARY KEY, total_hh int) ON COMMIT DROP;
COPY _dw (mesh_1km, total_hh) FROM STDIN WITH (FORMAT csv);
"""
_CHECKS_BEFORE_SQL = f"""
\\.
DO $$
DECLARE bad bigint;
BEGIN
  SELECT count(*) INTO bad FROM {LANDUSE} l FULL JOIN _lu s USING (mesh_1km) WHERE l.mesh_1km IS NULL OR s.mesh_1km IS NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: the land-use key sets differ (% meshes on one side only)', bad; END IF;
  SELECT count(*) INTO bad FROM {LANDUSE} l JOIN _lu s USING (mesh_1km)
   WHERE {" OR ".join(f"l.{c} IS DISTINCT FROM 2 * s.{c}" for c in LANDUSE_COLUMNS)};
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % land-use rows are not exactly twice the rebuilt values; refusing to touch the table', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} d FULL JOIN _dw s USING (mesh_1km) WHERE d.mesh_1km IS NULL OR s.mesh_1km IS NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: the dwelling key sets differ (% meshes on one side only)', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} WHERE total_hh IS NOT NULL;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: total_hh is already filled on % rows; refusing to overwrite', bad; END IF;
END $$;
"""  # noqa: S608 (LANDUSE, DWELLING, LANDUSE_COLUMNS)
_WRITES_SQL = f"""
UPDATE {LANDUSE} l SET {_LU_SET} FROM _lu s WHERE l.mesh_1km = s.mesh_1km;
UPDATE {DWELLING} d SET total_hh = s.total_hh FROM _dw s WHERE d.mesh_1km = s.mesh_1km;
"""  # noqa: S608 (LANDUSE, DWELLING, LANDUSE_COLUMNS)
_CHECKS_AFTER_SQL = f"""
DO $$
DECLARE bad bigint; b record; a_h text; a_n bigint;
BEGIN
  SELECT h, n INTO b FROM _before;
  SELECT md5(string_agg(mesh_1km || ':' || coalesce(detached_hh::text, 'NULL'), ',' ORDER BY mesh_1km)), count(*) INTO a_h, a_n FROM {DWELLING};
  IF a_h IS DISTINCT FROM b.h OR a_n <> b.n THEN
    RAISE EXCEPTION 'rebuild: detached_hh changed (checksum % before, % after); it must stay byte-identical', b.h, a_h;
  END IF;
  SELECT count(*) INTO bad FROM {LANDUSE} WHERE n100 > 100 OR n100 <> paddy + agri + forest + waste + building + road + rail + other + water + beach + sea + golf;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % land-use rows hold more than 100 cells or classes that do not sum to n100', bad; END IF;
  SELECT count(*) INTO bad FROM {DWELLING} d JOIN _dw s USING (mesh_1km) WHERE d.total_hh IS DISTINCT FROM s.total_hh;
  IF bad > 0 THEN RAISE EXCEPTION 'rebuild: % total_hh values differ from the rebuilt ones', bad; END IF;
  RAISE NOTICE 'rebuild: detached_hh checksum % unchanged over % rows', a_h, a_n;
END $$;
"""  # noqa: S608 (LANDUSE, DWELLING)
# The two catalog rows and the two correction_log rows: the descriptions and the two targets bound (dt.db.bind).
_RECORD_SQL = """INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, owner, usage)
VALUES ('public_data', 'landuse_mesh_1km', %s, 'rebuild_mesh_1km', 'public', 'platform', 'reference'),
       ('public_data', 'census_dwelling_mesh_1km', %s, 'rebuild_mesh_1km', 'public', 'platform', 'reference')
ON CONFLICT (schema_name, table_name) DO UPDATE SET description = EXCLUDED.description, usage = EXCLUDED.usage, updated_at = now();
INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
  ('dt/grid/rebuild_mesh_1km.py', %s, 'counts rebuilt from the raw files (were exactly doubled)', 'D28, IWA-154: n100 was 200 on every row; stored / rebuilt 2.0000 on all differing values'),
  ('dt/grid/rebuild_mesh_1km.py', %s, 'total_hh filled from the raw files; detached_hh unchanged (checksum proved)', 'D28, IWA-154: total_hh was NULL on every row (the ingest searched for a label the files do not have)');
"""


def apply_script(rebuilt_lu, rebuilt_dw):
    """The one transaction that rebuilds both tables. Any failed statement or check stops it with nothing written."""
    from dt import db as _db

    lu_csv = _csv(rebuilt_lu, ["mesh_1km", *LANDUSE_COLUMNS])
    dw_csv = _csv(rebuilt_dw, ["mesh_1km", "total_hh"])
    record = _db.bind(_RECORD_SQL, [_LANDUSE_DESCRIPTION, _DWELLING_DESCRIPTION, LANDUSE, DWELLING])
    return (
        "BEGIN;\n"
        + _BEFORE_SQL
        + lu_csv
        + _DWELLING_COPY_SQL
        + dw_csv
        + _CHECKS_BEFORE_SQL
        + _WRITES_SQL
        + _CHECKS_AFTER_SQL
        + record
        + "COMMIT;\n"
    ).encode("utf-8")


def _stored_from_db():
    from dt import db as _db

    lu = _db.frame(
        f"SELECT mesh_1km, {', '.join(LANDUSE_COLUMNS)} FROM {LANDUSE}",  # noqa: S608 (LANDUSE, LANDUSE_COLUMNS)
        ["mesh_1km", *LANDUSE_COLUMNS],
        num=LANDUSE_COLUMNS,
    )
    dw = _db.frame(
        f"SELECT mesh_1km, detached_hh, total_hh FROM {DWELLING}",  # noqa: S608 (DWELLING)
        ["mesh_1km", "detached_hh", "total_hh"],
        num=["detached_hh", "total_hh"],
    )
    return lu, dw


def _write_to_db(script):
    from dt import db as _db

    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-q"], input=script, capture_output=True)
    return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")


def _acquire_lock():
    """The database lock, taken as this tool (IWA-150). test_db_lock_writers pins that this happens before the first write."""
    from dt.db import lock as _dblock

    _dblock.acquire_for_process("rebuild_mesh_1km")  # a rebuild excludes the gate and other writers


def main(argv=None, stored_loader=_stored_from_db, writer=_write_to_db, lock=None, environ=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="read-only: what would change, and what refuses"
    )
    mode.add_argument(
        "--apply", action="store_true", help="a window step: rebuild both tables in one transaction"
    )
    ap.add_argument("--dwelling-dir", default=str(feat.DWELLING_DIR))
    ap.add_argument("--landuse-dir", default=str(feat.LANDUSE_DIR))
    ap.add_argument("--geometry-files", type=int, default=8)
    ap.add_argument("--geometry-all", action="store_true")
    a = ap.parse_args(argv)
    env = os.environ if environ is None else environ
    if a.apply:
        if env.get("ALLOW_DB_WRITE") != "1":
            print(
                "refused: --apply writes the database; set ALLOW_DB_WRITE=1 for a released window."
            )
            return 3
        # as pgdt_platform, never the superuser or another role; the warehouse (pgdt-db) or a pgdt_ throwaway, never a DSN
        why = feat.check_write_role(env) or feat.check_write_target(env)
        if why:
            print("refused: " + why + ".")
            return 3
        print(f"target database container: {env['DT_DB_CONTAINER']}")
        (lock or _acquire_lock)()
    stop = feat._geometry_stop(a)
    if stop is not None:
        return stop
    print("== 2. rebuild both tables from the raw files and compare them with what is stored")
    lu, dw = rebuild_frames(a.dwelling_dir, a.landuse_dir)
    stored_lu, stored_dw = stored_loader()
    verdict = plan(lu, stored_lu, dw, stored_dw)
    for n in verdict["notes"]:
        print("   " + n)
    if verdict["refusals"]:
        for r in verdict["refusals"]:
            print("   REFUSED: " + r)
        print(
            "STOP: the rebuild would change more than the two found defects (or there is nothing to rebuild); nothing was written."
        )
        return 1
    if not a.apply:
        print(
            "OK: the change is exactly the doubling and the empty total_hh. --apply would do it in one transaction."
        )
        return 0
    script = apply_script(lu, dw)
    print(
        f"== 3. rebuild in one transaction ({len(script) / 1e6:,.0f} MB of script; checks inside; rolled back on any failure)"
    )
    rc, out = writer(script)
    if rc:
        print("FAILED, nothing was written:\n" + "\n".join(out.strip().splitlines()[-6:]))
        return 1
    print(
        "REBUILT; run governance/golden.py --check and the key_numbers check, then the dbt tests c36_*."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
