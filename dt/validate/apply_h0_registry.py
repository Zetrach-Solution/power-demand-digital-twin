#!/usr/bin/env python3
"""Replace the monthly blind metrics in the ten published registry rows (IWA-81).

Decision 0004, point 4. The monthly blind metrics recorded on the ten published
runs scored an intermediate model inside `stage2_monthly_blend.py`, not the stored
runs; persist copied them from a file. They are replaced by the H0 re-score of the
stored runs, `artifacts/validation/h0/monthly_blind.csv` (IWA-67, PR Zetrach-Solution/power-grid-dt-history#21).

The rows are those of `lab_data.estimation_run` with `is_published` and a run id
`stage2_pvaware_fy2024_<area>`: one per area, ten in all. The other published rows
(`v5r_reconciled_fy2024_*`) carry no monthly blind metrics and are not touched.

Four keys inside `metrics` change, and nothing else in the row:

    monthly_blind_cv         <- month_cv    sample standard deviation / mean, 12 months
    monthly_blind_ratio_med  <- ratio_med
    monthly_blind_min        <- ratio_min
    monthly_blind_max        <- ratio_max

Each monthly ratio is the mean of the run's summed net estimate, over every station
in the run (engine-id rung, 6,270 nationally), divided by the area's high plus low
voltage sales (EGC) for that month of FY2024. That is also the definition of the
values being replaced; only the model being scored differs.

Modes
  --dry-run (default)  read the rows and the H0 file, print old -> new for every row
                       and key, and write the backup file. Nothing is written to the
                       database.
  --apply              the same, then change the ten rows in one atomic statement.
                       Needs ALLOW_DB_WRITE=1 as well; without it the script refuses
                       before it reads anything.

The backup, `artifacts/validation/h0/registry_superseded_<date>.csv`, records run id,
area, key, old value, new value, date and "decision 0004": enough to audit the change
and to reverse it. It is never overwritten with different content. The old values
are deliberately not copied into `metrics` itself: `metrics` holds the values in
force, and the backup holds the ones they replaced.

It refuses, writing nothing to the database, when:
  - the number of published rows is not exactly ten (checked before, and again
    inside the atomic statement);
  - an area is missing from the H0 file, appears in it twice, was scored there on
    another run id, has fewer than twelve months, or lacks a value;
  - a row lacks one of the four keys;
  - by the time the statement runs, a row's metrics neither still holds the values
    backed up nor was cleared to '{}' by a published re-persist (IWA-125): a
    non-empty `metrics` that does not contain the backed-up values is left alone.

Usage:
  DT_DB_CONTAINER=pgdt-db python dt/validate/apply_h0_registry.py
  DT_DB_CONTAINER=pgdt-db ALLOW_DB_WRITE=1 python dt/validate/apply_h0_registry.py --apply
"""

import argparse
import csv
import datetime
import io
import json
import math
import os
import pathlib
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent

from dt.db import bind, sql  # noqa: E402
from dt.db import client as db  # noqa: E402

ROOT = _R
H0_DIR = ROOT / "artifacts" / "validation" / "h0"
H0_FILE = H0_DIR / "monthly_blind.csv"
RUN_PREFIX = "stage2_pvaware_fy2024_"
EXPECTED_ROWS = 10
FULL_YEAR = 12
DECISION = "decision 0004"
# key inside metrics -> column of monthly_blind.csv
KEYS = {
    "monthly_blind_cv": "month_cv",
    "monthly_blind_ratio_med": "ratio_med",
    "monthly_blind_min": "ratio_min",
    "monthly_blind_max": "ratio_max",
}
BACKUP_FIELDS = ["run_id", "utility", "key", "old_value", "new_value", "date", "decision"]


class Refused(Exception):
    """A precondition failed. Nothing has been written to the database."""


# The params of `is_published AND left(run_id, %s) = %s`: the published rows.
PUBLISHED = [len(RUN_PREFIX), RUN_PREFIX]


def _shown(path):
    path = pathlib.Path(path)
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def backup_path(date, directory=H0_DIR):
    return pathlib.Path(directory) / f"registry_superseded_{date}.csv"


def read_registry():
    """The published rows as stored: run id, area and the four keys as text ('' when absent)."""
    cols = sql.SQL(", ").join([sql.SQL("coalesce(metrics->>%s, '')")] * len(KEYS))
    df = db.frame(
        sql.SQL(
            "SELECT run_id, utility, {} FROM lab_data.estimation_run "
            "WHERE is_published AND left(run_id, %s) = %s ORDER BY run_id"
        ).format(cols),
        ["run_id", "utility", *KEYS],
        params=[*KEYS, *PUBLISHED],
    )
    return df.fillna("").to_dict("records")


def read_h0(path=H0_FILE):
    """The H0 monthly blind file, one row per area."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    by_area = {}
    for r in rows:
        if r["utility"] in by_area:
            raise Refused(f"{pathlib.Path(path).name}: {r['utility']} appears twice")
        by_area[r["utility"]] = r
    return by_area


def _number(text, what):
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise Refused(f"{what}: {text!r} is not a number") from None
    if not math.isfinite(v):
        raise Refused(f"{what}: {text!r} is not a finite number")
    return v


def plan(registry, h0):
    """One entry per row and key: run id, area, key, old and new value, stations in the run."""
    if len(registry) != EXPECTED_ROWS:
        raise Refused(
            f"expected exactly {EXPECTED_ROWS} published rows with run id "
            f"{RUN_PREFIX}<area>, found {len(registry)}"
        )
    areas = [r["utility"] for r in registry]
    if len(set(areas)) != len(areas):
        raise Refused(f"an area has more than one published row: {sorted(areas)}")
    out = []
    for r in registry:
        u, rid = r["utility"], r["run_id"]
        h = h0.get(u)
        if h is None:
            raise Refused(f"{u} ({rid}) is not in the H0 file")
        if h["run_id"] != rid:
            raise Refused(f"{u}: the registry holds {rid}, the H0 file scored {h['run_id']}")
        if _number(h["n_months"], f"H0 {u} n_months") != FULL_YEAR:
            raise Refused(f"{u}: the H0 file has {h['n_months']} months, not {FULL_YEAR}")
        for key, col in KEYS.items():
            if r[key] == "":
                raise Refused(f"{rid} has no {key}")
            out.append(
                dict(
                    run_id=rid,
                    utility=u,
                    key=key,
                    n_stations=h["n_stations"],
                    old=_number(r[key], f"{rid} {key}"),
                    new=_number(h[col], f"H0 {u} {col}"),
                )
            )
    return out


def show(entries):
    """Print old -> new for every row and key."""
    print(
        f"rung: every station in the run (engine id, 6,270 nationally); denominator: "
        f"monthly high + low voltage sales (EGC); FY2024, {FULL_YEAR} months"
    )
    head = (
        f"{'run':31} {'area':9} {'stations':>8}  {'key':23} {'old':>6} -> {'new':<6} {'delta':>6}"
    )
    print(head)
    print("-" * len(head))
    for e in entries:
        print(
            f"{e['run_id']:31} {e['utility']:9} {e['n_stations']:>8}  {e['key']:23} "
            f"{e['old']:>6} -> {e['new']:<6} {e['new'] - e['old']:>+6.3f}"
        )


def write_backup(entries, date, path):
    """Write the audit record. Returns True when written, False when already present and identical."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=BACKUP_FIELDS, lineterminator="\n")
    w.writeheader()
    for e in entries:
        w.writerow(
            dict(
                run_id=e["run_id"],
                utility=e["utility"],
                key=e["key"],
                old_value=repr(e["old"]),
                new_value=repr(e["new"]),
                date=date,
                decision=DECISION,
            )
        )
    text = buf.getvalue()
    path = pathlib.Path(path)
    if path.exists():
        if path.read_text(encoding="utf-8-sig") == text:
            return False
        raise Refused(
            f"{_shown(path)} already exists with different content. The audit "
            "record is never overwritten; find out why it differs first."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(text)
    return True


# The --apply statement, for psycopg.sql's format: {n} is EXPECTED_ROWS, {pairs} and {news} the VALUES rows. Every value is a %s
# bound by dt.db.bind, so a literal percent sign (the RAISE placeholders) is written %%, and '{{}}' is the empty jsonb '{}'.
APPLY_SQL = """DO $apply$
DECLARE n_rows int; n_set int;
BEGIN
  SELECT count(*) INTO n_rows FROM lab_data.estimation_run WHERE is_published AND left(run_id, %s) = %s;
  IF n_rows <> {n} THEN
    RAISE EXCEPTION 'expected {n} published rows, found %%; nothing written', n_rows;
  END IF;
  UPDATE lab_data.estimation_run AS r
     SET metrics = r.metrics || v.new
    FROM (VALUES
        {pairs}) AS v(run_id, old, new)
   WHERE r.run_id = v.run_id AND r.is_published AND left(r.run_id, %s) = %s
     AND (r.metrics @> v.old OR r.metrics = '{{}}'::jsonb);
  GET DIAGNOSTICS n_set = ROW_COUNT;
  IF n_set <> {n} THEN
    RAISE EXCEPTION 'would change %% rows, not {n}: a stored value no longer matches the backup; nothing written', n_set;
  END IF;
END
$apply$;
SELECT count(*) FROM lab_data.estimation_run AS r
  JOIN (VALUES
        {news}) AS v(run_id, new) ON r.run_id = v.run_id
 WHERE r.metrics @> v.new"""


def apply_sql(entries):
    """One atomic statement and its params: re-count, set the four keys where the old values
    still hold or metrics was cleared to '{}' by a published re-persist (IWA-125), re-count
    what changed; then report how many rows hold the new values. dt.db.bind gives the text sent."""
    by_run = {}
    for e in entries:
        old, new = by_run.setdefault(e["run_id"], ({}, {}))
        old[e["key"]], new[e["key"]] = e["old"], e["new"]
    runs = sorted(by_run.items())

    def js(d):
        return json.dumps(d, sort_keys=True)

    sep = sql.SQL(",\n        ")
    statement = sql.SQL(APPLY_SQL).format(
        n=sql.Literal(EXPECTED_ROWS),
        pairs=sep.join([sql.SQL("(%s, %s::jsonb, %s::jsonb)")] * len(runs)),
        news=sep.join([sql.SQL("(%s, %s::jsonb)")] * len(runs)),
    )
    params = [
        *PUBLISHED,
        *(v for rid, (o, n) in runs for v in (rid, js(o), js(n))),
        *PUBLISHED,
        *(v for rid, (_, n) in runs for v in (rid, js(n))),
    ]
    return statement.as_string(), params


def main(argv=None, *, environ=None, today=None, h0_file=H0_FILE, backup_dir=H0_DIR):
    ap = argparse.ArgumentParser(
        description="Decision 0004, point 4: registry monthly "
        "blind metrics <- H0 re-score (IWA-81)."
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="the default: show the change and write the backup; "
        "nothing is written to the database",
    )
    mode.add_argument(
        "--apply", action="store_true", help="change the ten rows; needs ALLOW_DB_WRITE=1"
    )
    args = ap.parse_args(argv)
    environ = os.environ if environ is None else environ
    date = today or datetime.date.today().isoformat()
    try:
        if args.apply and environ.get("ALLOW_DB_WRITE") != "1":
            raise Refused(
                "--apply writes to the run registry and needs ALLOW_DB_WRITE=1. "
                "Run the dry run first and read its table."
            )
        entries = plan(read_registry(), read_h0(h0_file))
        print(
            f"[{'apply' if args.apply else 'dry run'}] {DECISION}: monthly blind metrics "
            f"of the {EXPECTED_ROWS} published runs, registry -> {_shown(h0_file)}"
        )
        show(entries)
        if all(e["old"] == e["new"] for e in entries):
            print(
                "\nnothing to change: the registry already holds these values. No backup written."
            )
            return 0
        path = backup_path(date, backup_dir)
        written = write_backup(entries, date, path)
        print(
            f"\nbackup: {_shown(path)} ({'written' if written else 'already present, identical'}), "
            f"{len(entries)} values"
        )
        if not args.apply:
            print("dry run: nothing written to the database.")
            return 0
        from dt.db import (
            lock as _dblock,  # a live write excludes the gate and other writers (IWA-150)
        )

        _dblock.acquire_for_process("apply_h0_registry")
        held = db.execute(bind(*apply_sql(entries))).strip()
        after = {(r["run_id"], k): r[k] for r in read_registry() for k in KEYS}
        wrong = [
            e
            for e in entries
            if after.get((e["run_id"], e["key"]), "") == ""
            or float(after[(e["run_id"], e["key"])]) != e["new"]
        ]
        if held != str(EXPECTED_ROWS) or wrong:
            print(
                f"[error] after the update {held!r} rows hold the new values; mismatched: "
                f"{[(e['run_id'], e['key']) for e in wrong]}. The old values are in "
                f"{_shown(path)}.",
                file=sys.stderr,
            )
            return 1
        print(f"applied: {len(entries)} values in {EXPECTED_ROWS} rows. Old values: {_shown(path)}")
        return 0
    except Refused as exc:
        print(f"[refused] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
