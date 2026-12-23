#!/usr/bin/env python3
"""grid-0.2.0, slice 1: one file per station-year of hourly series (net, gross, PV).

    DT_DB_CONTAINER=pgdt-db python dt/publish/hourly_export.py --run-ids docs/changelog/estimate.md \\
        --tier-notes output/tier_notes.json --out <staging folder>

What it writes: `<utility lower>/<hex of the UTF-8 station id>.f16` (three float16 runs of the fiscal year's hours: net, gross, PV, in MW) and
`manifest.json` (written last: run ids, and the name, size and sha256 of every file). A page reads one station with a plain GET that the
gateway already serves. The Range handler and one packed file per area (Control Plane's file) are a later optimisation: the writer's
layout changes behind `read_station`, and the page code does not. See PGDT_state/platform/grid-0.2.0_architecture.md (a) and (b).

What it reads, read-only, through dt.db (default role): lab_data.estimated_demand for one fiscal year, only rows whose run_id is in
the allow-list file. The allow-list is the run-id list of the [Unreleased] entry in docs/changelog/estimate.md (or a config the Validator signs
off); it names run ids, not a version. Nothing is hard-coded here, and a run id outside the list stops the export before a byte is written. Nothing from
validation or an examiner statistic.

Rules the code enforces, each with a test:
  * exactly one run id per utility, and it is in the allow-list (the table's key has no run_id; a second run would double any reader
    that does not filter, so this reader names the run it wants and stops on anything else);
  * every hour of the fiscal year per station (dt.core.fiscal_calendar), in time order, no gaps, no NaN, nothing that overflows float16;
  * the station id is the norm2 key of the station name, so it is not plain ASCII; the file name is the lowercase hex of its UTF-8 bytes
    (always safe, reversible, one file per distinct id), and the manifest keeps the plain id beside each path;
  * no timestamp enters the data, so the same input gives byte-identical files and the same manifest.
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

import numpy as np

from dt.core.fiscal_calendar import fiscal_year_hours, fiscal_year_start

ROOT = pathlib.Path(__file__).resolve().parents[2]

VARIABLES = ("net", "gross", "pv")
# The live rows are not equal to estimate-0.6.5 (the frozen Paper A values): the Validator found value differences in all ten areas
# (2026-10-16). The label stays "unreleased" until the Lead names a version; a manifest or card never says "estimate-0.6.5".
ESTIMATE_LABEL = "estimate: unreleased, after estimate-0.6.5"
AREA_NAME = re.compile(r"^[A-Z]+$")


class ExportStop(SystemExit):
    """A rule failed. Raised before anything is written; the message names the rule and the offending value."""


# The year is the export's runs' own (run_year), written to the manifest; every reader takes it from the manifest it is given (manifest_year).
def block_bytes(year):
    """The bytes of one station file of fiscal year `year`: three float16 runs of its hours."""
    return fiscal_year_hours(year) * len(VARIABLES) * 2


def layout(year):
    return (
        "one file per station-year at <utility lower>/<hex of the UTF-8 station id>.f16; three runs (net, gross, pv) of "
        f"{fiscal_year_hours(year)} little-endian float16, MW"
    )


def check_year(years):
    """years: the distinct fiscal years of the allowed runs' rows. Exactly one, or the export stops naming what it found."""
    found = sorted(set(years))
    if len(found) != 1:
        raise ExportStop(
            f"stop: the allowed runs hold {len(found)} fiscal years ({found}); an export is of exactly one"
        )
    return int(found[0])


def manifest_year(m):
    """The fiscal year an export's manifest records. A manifest without one stops: the year is never assumed."""
    year = m.get("fiscal_year") if isinstance(m, dict) else None
    if type(year) is not int:
        raise ExportStop(f"stop: the export's manifest records no fiscal_year ({year!r})")
    return year


def check_runs(found, allowed):
    """found: {utility: set of run ids seen in the rows}; allowed: set of run ids from the release record."""
    allowed = set(allowed)
    if not allowed:
        raise ExportStop("stop: the allow-list of run ids is empty; refusing to guess one")
    for utility in sorted(found):
        runs = set(found[utility])
        if len(runs) != 1:
            raise ExportStop(
                f"stop: {utility} has {len(runs)} run ids in the rows read ({sorted(runs)}); exactly one is required"
            )
        (run,) = runs
        if run not in allowed:
            raise ExportStop(f"stop: run id {run!r} of {utility} is not in the allow-list")


def station_block(values, year):
    """values: array-like (hours of `year`, 3) in MW, columns net, gross, pv -> bytes of block_bytes(year)."""
    a = np.asarray(values, dtype=np.float64)
    if a.shape != (fiscal_year_hours(year), len(VARIABLES)):
        raise ExportStop(
            f"stop: a station has shape {a.shape}, expected {(fiscal_year_hours(year), len(VARIABLES))}"
        )
    if not np.isfinite(a).all():
        raise ExportStop("stop: a station has NaN or infinite values")
    half = a.T.astype("<f2")
    if not np.isfinite(half).all():
        raise ExportStop("stop: a value overflows float16")
    return half.tobytes()


# Never served: the Validator's notes list which stations have an answer key (D54 interim ruling). The export reads them for the card only.
NEVER_SERVED = ("tier_notes", "tier_code", "answer_key")


def check_served_names(names):
    """Stops if any file the export is about to write is named like the Validator's notes or an answer-key listing."""
    for n in names:
        if any(bad in n.lower() for bad in NEVER_SERVED):
            raise ExportStop(f"stop: {n!r} must never be in the served folder")


# ---- the embedded summary: typical days -------------------------------------------------------------------------------------------
# The app's browser pane can block page-initiated fetches, so each card also carries a summary that always works without one: for each
# month of the fiscal year (April to March), a typical weekday and a typical weekend day, 24 hours each, as the mean of that month's hours.
# Weekend means Saturday and Sunday; public holidays count as weekdays (no holiday calendar enters the estimate or this summary).
TYPICAL_SHAPE = (12, 2, 24)
TYPICAL_BYTES = 12 * 2 * 24 * 2  # float16, 1,152 bytes per station and variable


def _hour_calendar(year):
    """For each hour of fiscal year `year` (from 1 April 00:00, Japan time): (month index 0..11 from April, weekend 0/1, hour of day)."""
    import datetime

    start = fiscal_year_start(year)
    out = []
    for h in range(fiscal_year_hours(year)):
        t = start + datetime.timedelta(hours=h)
        out.append(((t.month - 4) % 12, 1 if t.weekday() >= 5 else 0, t.hour))
    return out


_CAL: dict = {}


def typical_days(series, year):
    """series: the hours of `year` (one variable) -> float32 array (12, 2, 24) of means. Every cell has hours, so no cell is empty."""
    if year not in _CAL:
        _CAL[year] = np.array(_hour_calendar(year), dtype=np.int64)
    cal = _CAL[year]
    x = np.asarray(series, dtype=np.float64)
    if x.shape != (len(cal),):
        raise ExportStop(f"stop: a series has shape {x.shape}, expected {(len(cal),)}")
    flat = cal[:, 0] * 48 + cal[:, 1] * 24 + cal[:, 2]
    sums = np.bincount(flat, weights=x, minlength=576)
    counts = np.bincount(flat, minlength=576)
    if (counts == 0).any():
        raise ExportStop("stop: a month, day type and hour has no hours")
    return (sums / counts).reshape(TYPICAL_SHAPE).astype(np.float32)


def typical_block(series, year):
    """The embedded bytes for one station and variable: the typical days as little-endian float16, TYPICAL_BYTES long."""
    half = typical_days(series, year).astype("<f2")
    if not np.isfinite(half).all():
        raise ExportStop("stop: a typical day overflows float16")
    return half.tobytes()


def typical_table(notes, net_by_engine, year):
    """The embedded table: for each key of station_card.typical_keys(notes), in that order, the typical-day block of the net series
    of its one engine id. net_by_engine: {(AREA, engine id): the hours of `year`}. A missing series stops: a card would show nothing."""
    from dt.publish import station_card as sc

    parts = []
    for key in sc.typical_keys(notes):
        area = key.split("/", 1)[0]
        eid = notes["stations"][key]["engine_ids"][0]
        if (area, eid) not in net_by_engine:
            raise ExportStop(
                f"stop: no net series for {area}/{eid}, which the card for {key} needs"
            )
        parts.append(typical_block(net_by_engine[(area, eid)], year))
    return b"".join(parts)


def station_path(utility, station_id):
    """The relative path of one station-year file. The id is hex-encoded so that any id, Japanese or not, is a safe file name."""
    if not AREA_NAME.match(str(utility)):
        raise ExportStop(f"stop: {utility!r} is not an area code")
    if not str(station_id):
        raise ExportStop("stop: an empty station id")
    return f"{str(utility).lower()}/{str(station_id).encode('utf-8').hex()}.f16"


def decode_path(path):
    """The inverse of station_path: (utility, plain station id)."""
    area, name = path.split("/")
    return area.upper(), bytes.fromhex(name[: -len(".f16")]).decode("utf-8")


def station_files(stations, year):
    """stations: iterable of (utility, station_id, values). Returns {relative path: bytes}, sorted by path. A duplicate station or an
    unsafe name stops."""
    files = {}
    for utility, station_id, values in sorted(stations, key=lambda s: (s[0], str(s[1]))):
        path = station_path(utility, station_id)
        if path in files:
            raise ExportStop(f"stop: station {utility}/{station_id} appears twice")
        files[path] = station_block(values, year)
    return files


def decode_block(data, year):
    """bytes of one station file of `year` -> array (3, hours of `year`) of float32 MW."""
    if len(data) != block_bytes(year):
        raise ExportStop(
            f"stop: a station file has {len(data)} bytes, expected {block_bytes(year)}"
        )
    return (
        np.frombuffer(data, dtype="<f2")
        .reshape(len(VARIABLES), fiscal_year_hours(year))
        .astype(np.float32)
    )


def read_station(fetch, utility, station_id, year, expected_sha256=None):
    """The one function a page (or a test) reads a station through. fetch(path) -> bytes (a GET today; a Range read of a packed file
    later, behind this same signature). `year` is the manifest's (manifest_year). With expected_sha256 from the manifest, a file that does
    not match is refused."""
    data = fetch(station_path(utility, station_id))
    if expected_sha256 is not None and sha256(data) != expected_sha256:
        raise ExportStop(f"stop: {utility}/{station_id} does not match the manifest hash")
    return decode_block(data, year)


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def check_notes_cover(notes, files):
    """Every engine id a card will fetch must have its file; otherwise a card would 404. Stops with a count and the first few."""
    from dt.publish import station_card as sc  # noqa: F401  (the notes were checked by sc.load_notes)

    missing = []
    for key, s in notes.get("stations", {}).items():
        area = key.split("/", 1)[0]
        for eid in s.get("engine_ids", []):
            if station_path(area, eid) not in files:
                missing.append(f"{area}/{eid}")
    if missing:
        raise ExportStop(
            f"stop: {len(missing)} engine ids named in tier_notes.json have no series file, first: {missing[:3]}"
        )


def manifest(files, run_ids, commit, source_label, tier_notes_sha256, year):
    """files: {relative path: bytes}. Deterministic: no timestamp. The disclosure marker is carried so a later external build can apply
    the 20 MW floor (governance/policies/disclosure.yaml). tier_notes_sha256 links the card's words to the exact notes file read. `year` is
    the runs' own (run_year), and every reader of the export takes it from here."""
    if not tier_notes_sha256:
        raise ExportStop("stop: the manifest must record the sha256 of the tier notes it read")
    return {
        "estimate": ESTIMATE_LABEL,
        "fiscal_year": year,
        "layout": layout(year),
        "hours": fiscal_year_hours(year),
        "variables": list(VARIABLES),
        "block_bytes": block_bytes(year),
        "run_ids": sorted(run_ids),
        "commit": commit,
        "source": source_label,
        "disclosure": {"grain": "station_hourly", "audience": "internal"},
        "tier_notes_sha256": tier_notes_sha256,
        "files": {n: {"sha256": sha256(b), "bytes": len(b)} for n, b in sorted(files.items())},
        "stations": {
            n: {"utility": decode_path(n)[0], "station_id": decode_path(n)[1]}
            for n in sorted(files)
            if n.endswith(".f16")
        },
    }


def run_ids_from_changelog(text):
    """The allow-list from docs/changelog/estimate.md: the table under the first "### Run ids" heading of the newest entry that has one
    (entries are newest first). Returns {AREA: run id}. Stops unless it finds exactly one run id per area and no area twice."""
    import re

    m = re.search(r"^### Run ids\s*$(.*?)(?=^#{1,3} |\Z)", text, re.M | re.S)
    if not m:
        raise ExportStop("stop: no '### Run ids' section in the changelog")
    found = {}
    for area, run in re.findall(r"^\|\s*([A-Z]+)\s*\|\s*`([^`]+)`\s*\|\s*$", m.group(1), re.M):
        if area in found:
            raise ExportStop(f"stop: {area} appears twice in the changelog's run-id table")
        found[area] = run
    if len(found) != 10:
        raise ExportStop(f"stop: the changelog's run-id table has {len(found)} areas, expected ten")
    return found


def read_allow_list(path):
    """A .md file is the changelog (parsed above); anything else is a text file with one run id per line."""
    path = pathlib.Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".md":
        return set(run_ids_from_changelog(text).values())
    return {l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")}


def parse_station_line(line, year):
    """'id|net,...|gross,...|pv,...' -> (station id, float32 array (hours of `year`, 3)). The id may hold '|'; the series never do. A NULL is
    dropped by array_to_string, so a series shorter than the year stops here rather than shifting hours."""
    sid, net, gross, pv = line.rsplit("|", 3)
    hours = fiscal_year_hours(year)
    cols = []
    for text in (net, gross, pv):
        v = np.array(text.split(","), dtype=np.float32)
        if v.shape != (hours,):
            raise ExportStop(
                f"stop: station {sid!r} has {v.shape[0]} values in a series, expected {hours} (a NULL, or a missing hour)"
            )
        cols.append(v)
    return sid, np.stack(cols, axis=1)


def run_year(run_ids):
    """The fiscal year of the allowed runs' rows, read from the table: exactly one (check_year), never a constant."""
    from dt import db

    return check_year(
        y
        for (y,) in db.rows(
            "SELECT DISTINCT fiscal_year FROM lab_data.estimated_demand WHERE run_id = ANY(%s)",
            params=[sorted(run_ids)],
        )
    )


def read_stations(run_ids, year):
    """Reads the rows of fiscal year `year` from the database, one utility at a time, in (station_id, ts) order. Returns (stations, found)
    where found is {utility: set of run ids}. The filter names the allowed run ids, so a stray run is not read as data; the run ids actually
    present for the utility and year are read separately so that a stray one is reported rather than skipped."""
    from dt import db

    found = {}
    for u, r in db.rows(
        "SELECT DISTINCT utility, run_id FROM lab_data.estimated_demand WHERE fiscal_year=%s ORDER BY 1, 2",
        params=[year],
    ):
        found.setdefault(u, set()).add(r)
    check_runs(found, run_ids)
    stations = []
    for u in sorted(found):
        # One row per station, each series aggregated in hour order on the server: about 6,000 lines of text instead of 55 million.
        for line in db.text(
            "SELECT station_id, "
            "array_to_string(array_agg(demand_net_mw ORDER BY ts), ','), "
            "array_to_string(array_agg(demand_gross_mw ORDER BY ts), ','), "
            "array_to_string(array_agg(pv_mw ORDER BY ts), ',') "
            "FROM lab_data.estimated_demand WHERE fiscal_year=%s AND utility=%s AND run_id = ANY(%s) "
            "GROUP BY station_id ORDER BY station_id",
            params=[year, u, sorted(run_ids)],
        ).splitlines():
            if line:
                stations.append((u,) + parse_station_line(line, year))
    return stations, found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--run-ids",
        required=True,
        help="docs/changelog/estimate.md (its Run ids table), or a text file with one allowed run id per line",
    )
    ap.add_argument(
        "--tier-notes",
        required=True,
        help="the Validator's tier_notes.json; read for the card, hashed into the manifest, never copied",
    )
    ap.add_argument("--out", required=True, help="staging folder; must not exist or be empty")
    ap.add_argument("--source-label", default="lab_data.estimated_demand")
    args = ap.parse_args(argv)
    allowed = read_allow_list(args.run_ids)
    out = pathlib.Path(args.out)
    if out.exists() and any(out.iterdir()):
        raise ExportStop(f"stop: {out} is not empty")
    if not os.environ.get("DT_DB_CONTAINER"):
        raise ExportStop("stop: DT_DB_CONTAINER is not set; this tool has no default database")
    notes_path = pathlib.Path(args.tier_notes)
    if not notes_path.is_file():
        raise ExportStop(f"stop: {notes_path} does not exist; there is no fallback")
    from dt.publish import station_card

    notes = station_card.load_notes(notes_path)
    year = run_year(allowed)
    stations, found = read_stations(allowed, year)
    files = station_files(stations, year)
    check_notes_cover(notes, files)
    net = {(u, sid): buf[:, 0] for u, sid, buf in stations}
    files["typical_net.bin"] = typical_table(
        notes, net, year
    )  # the page build embeds this; it is not a station file
    import subprocess

    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    m = manifest(
        files,
        {next(iter(r)) for r in found.values()},
        commit,
        args.source_label,
        sha256(notes_path.read_bytes()),
        year,
    )
    check_served_names(list(files) + ["manifest.json"])
    out.mkdir(parents=True, exist_ok=True)
    for n, b in files.items():
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        (out / n).write_bytes(b)
    (out / "manifest.json").write_text(
        json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )  # last
    print(f"wrote {len(files)} station files, {sum(len(b) for b in files.values())} bytes to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
