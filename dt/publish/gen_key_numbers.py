#!/usr/bin/env python3
"""Generate the single source of truth for published figures (key_numbers.json) from the database, one fiscal year at a time.

Why (consistency audit, 2026-07-28): the slide deck, the docx files and the paper each typed station counts and
  other figures by hand, and they disagreed with the database (canonical.demand=5,964 against 5,968 on the deck's
  cover). Every published figure comes from this generated file and nowhere else; typing one by hand is forbidden
  ([[DATA_CONTRACT.md]]).

SSOT: lab_data.estimated_demand, the year's published runs (stage2_pvaware_fy<Y>_*, dt/registry/run_record.py) → canonical.*

The year is a key, never a path a consumer reads (decision 0026): docs/key_numbers.json is the current year, the one every consumer reads, and its year is
its one hours_fy<YYYY> key. Any other year's figures are docs/key_numbers/fy<Y>.json, with the same keys; the current year is never there too.

Usage:
  python dt/publish/gen_key_numbers.py                        # the year of the newest sealed build (the current year without the publication database)
  python dt/publish/gen_key_numbers.py --fiscal-year Y        # year Y (or `current`), to docs/key_numbers.json when Y is the current year, else docs/key_numbers/fy<Y>.json
  python dt/publish/gen_key_numbers.py --check                # generate nothing; check docs/key_numbers.json and each docs/key_numbers/fy*.json against the database (exit 1 = mismatch)
  python dt/publish/gen_key_numbers.py --check --fiscal-year Y   # check year Y's file alone
  python dt/publish/gen_key_numbers.py --promote Y            # the project lead's promotion: the current file moves to docs/key_numbers/fy<old>.json, Y is generated as docs/key_numbers.json
Output: docs/key_numbers.json (read by its consumers: the slide deck, the docx files, the paper)
"""

import argparse
import datetime
import json
import os
import re
import sys

import yaml

# The target comes from dt.db: DT_DB_CONTAINER or DT_DSN, and inside a frozen bundle no default at all.
from dt import db as _db
from dt.core.fiscal_calendar import fiscal_year_hours as _fiscal_year_hours

# 2026-08-01, Phase 9: moving this file from scripts/ to dt/publish/ put it one level deeper, and
#   parent.parent came to point at dt/ (the third break of this kind caused by a move). A hard-coded depth
#   breaks on every move, so the root is found by walking up to its marker. tests/unit/test_fixed_depth_roots.py watches for this pattern everywhere.
from dt.core.repo import repo_root as _repo_root

# ── the keys the ESI phase-4 script quotes (Zetrach-Solution/power-grid-dt-history#799 item 10): each one is computed here, none is typed ──
from dt.core.seal import SEAL_NAME as _SEAL_NAME
from dt.ingest import coverage_refresh as _cov
from dt.publish import (
    freshness_rows as _fresh,
)  # what is loaded beside what each utility has published; nothing here is typed
from dt.publish import (
    headroom as _hr,
)  # the share and the position of the map value are this module's constants
from dt.publish import (
    panel_key_numbers as _panel,
)  # the accuracy panel's figures, copied from the Validator's artifact; nothing is computed
from dt.registry import run_record as _rr
from dt.validate import tier_notes as _tn

ROOT = _repo_root()
DOCS = ROOT / "docs"
OUT = DOCS / "key_numbers.json"
YEAR_KEY = re.compile(r"hours_fy(\d{4})")
# The sealed-build query shape of dt/api/store.py (SEALED, YEAR_RUN, NEWEST_FIRST), restated: dt.publish does not import dt.api. The seal's name is bound.
SEALED = (
    "JOIN metadata.build_definition d ON d.run_id = i.run_id AND d.name = %s AND d.value = i.run_id"
)
NEWEST_FIRST = "ORDER BY i.fiscal_year DESC, i.built_at DESC, i.run_id DESC"
# canonical.demand holds no year column: its year is the recorded year of the runs its rows name. 2024 is the only one so far.
DEMAND_YEARS_SQL = (
    "SELECT DISTINCT (e.persist_record->>'fiscal_year')::int FROM (SELECT DISTINCT run_id FROM canonical.demand) d "
    "LEFT JOIN lab_data.estimation_run e ON e.run_id = d.run_id"
)


def q(sql):
    p = _db.psql(
        ["-tA", "-F", "|", "-c", sql],
        options="-c max_parallel_workers_per_gather=0",
        capture_output=True,
    )
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:300])
    rows = [l.split("|") for l in p.stdout.decode("utf-8", "replace").strip().splitlines() if l]
    return rows


def one(sql):
    return q(sql)[0][0]


# ── the year and the layout ──
def file_year(path):
    """The fiscal year a key-number file is of: its one hours_fy<YYYY> key. None, or more than one, stops."""
    found = [
        int(m.group(1))
        for k in json.loads(path.read_text(encoding="utf-8"))
        if (m := YEAR_KEY.fullmatch(k))
    ]
    if len(found) != 1:
        sys.exit(f"STOP: {path} must hold exactly one hours_fy<YYYY> key, and holds {len(found)}")
    return found[0]


def path_for(year, docs):
    """Where year Y's figures live: docs/key_numbers.json for the current year, docs/key_numbers/fy<Y>.json for any other."""
    return (
        docs / "key_numbers.json"
        if year == file_year(docs / "key_numbers.json")
        else docs / "key_numbers" / f"fy{year}.json"
    )


def promote(year, data, docs):
    """The project lead's promotion: the current file moves to docs/key_numbers/fy<old>.json and `data` (year Y, generated from the database) becomes docs/key_numbers.json.
    Y's history file, if any, goes: the current year is never kept twice. Returns the path the old year went to."""
    current = docs / "key_numbers.json"
    old = file_year(current)
    if year == old:
        sys.exit(f"STOP: FY{year} is already the current year of {current}")
    kept = docs / "key_numbers" / f"fy{old}.json"
    kept.parent.mkdir(exist_ok=True)
    os.replace(current, kept)
    current.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (docs / "key_numbers" / f"fy{year}.json").unlink(missing_ok=True)
    return kept


def _pub_read(sql, params):
    """The rows of one read-only statement on the publication database, or None when it is not reachable. It is read with the member role (pub_api_ro, DSN in
    PGDT_PUB_DSN_RO) over a read-only session, the way the API reads it, and not through dt/db, which is bound to the development database. The values are bound
    (dt.db.bind, as apply_pub binds for this database), never formatted in."""
    dsn = os.environ.get("PGDT_PUB_DSN_RO")
    if not dsn:
        return None
    try:
        import psycopg

        with psycopg.connect(
            dsn, autocommit=True, connect_timeout=5, options="-c default_transaction_read_only=on"
        ) as conn:
            if conn.execute("SELECT current_user").fetchone()[0] != "pub_api_ro":
                return None
            return conn.execute(_db.bind(sql, params)).fetchall()
    except Exception:
        return None


def pub_year():
    """The fiscal year of the newest sealed build (metadata.build_info.fiscal_year), or None when the publication database cannot be read or holds no sealed build."""
    got = _pub_read(f"SELECT max(i.fiscal_year) FROM metadata.build_info i {SEALED}", [_SEAL_NAME])  # noqa: S608 (constant SEALED; the name is bound)
    return int(got[0][0]) if got and got[0][0] is not None else None


def pub_no_value(year, run=None):
    """(register stations that show no reverse-flow headroom value, run id, stations) in the newest SEALED build of year `year` in the publication database, or None when that
    database is not reachable or holds no sealed build of the year. With `run` (--pub-run R) it is that run of the year instead, sealed or not: the count is still taken from the
    loaded rows of the run, never typed; the run must be in metadata.build_info. The value is meant for a reopening, where the run is out of service while its key numbers are added.
    'No value' is `NOT pub.station.reverse_eligible`: no series of its own, an hour of total demand below zero, a covariate-less fallback, or no operating capacity (the Validator's
    eligibility filter). The build is chosen as the API chooses a year's (dt/api/store.py YEAR_RUN)."""
    if run is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", run):
        return None
    chosen = (
        "SELECT i.run_id FROM metadata.build_info i WHERE i.run_id = %s AND i.fiscal_year = %s"
        if run is not None
        else f"SELECT i.run_id FROM metadata.build_info i {SEALED} WHERE i.fiscal_year = %s {NEWEST_FIRST} LIMIT 1"  # noqa: S608 (constants; values bound)
    )
    got = _pub_read(
        f"WITH r AS ({chosen}) "  # noqa: S608 (`chosen` is one of the two constants above; values bound)
        "SELECT r.run_id, count(*) FILTER (WHERE NOT s.reverse_eligible), count(*) FROM r JOIN pub.station s ON s.run_id = r.run_id GROUP BY r.run_id",
        [_SEAL_NAME if run is None else run, int(year)],
    )
    return (int(got[0][1]), got[0][0], int(got[0][2])) if got else None


def figures(year, check, pub_run=None, without_pub=False):
    """(data, not_compared, left_out, pub): year Y's file as a dict, the private keys this checkout could not compare, the keys left out of Y's file with why
    (a source of another year: never copied), and the publication database's count (or None)."""
    pattern = _rr.published_run_pattern(year)
    left_out = {}
    # ── The station-count ladder (each rung counts a different set; defined in DATA_CONTRACT §2) ──
    # The register (lab_data.substation_master) holds no year: it is the standing register, the same for every year, and its rung is kept in every year's file.
    n_daicho = int(one("SELECT count(*) FROM lab_data.substation_master WHERE node_type='haihen'"))
    # What the estimate's rows contain (stations, runs, source layers) is recorded by persist in the transaction that writes them (lab_data.estimation_run.persist_record,
    # migrate_056) and read here; scanning the ~55 million rows cost about 50 s of this check. The full tier compares the record with a fresh count (below).
    records = _rr.load(_db, year)
    no_record = _rr.problem(records, year)
    if no_record:
        print(f"FAIL: {no_record}")
        sys.exit(1)
    n_estimated, srcs, run_ids, _ = _rr.summarise(records)  # estimate (the engine's ids)
    # Register coverage: the engine's ids bridged to the register through station_key_map; the number of register stations with an estimate (the published headline).
    # The same bridge, with each row flagged by whether its run is a published one (the pattern dt/validate/tier_notes.py selects the estimate's rows by),
    # also gives the register-basis tier counts below their stations, so they need no scan of the estimate's rows (run_record.register_bridge).
    n_covered, published_pairs = _rr.register_bridge(
        q(
            _db.bind(
                """
    WITH est AS (SELECT DISTINCT e.run_id LIKE %s AS published, p->>0 AS utility, p->>1 AS station_id
                   FROM lab_data.estimation_run e, jsonb_each(e.persist_record->'by_src') b, jsonb_array_elements(b.value) p
                  WHERE e.persist_record IS NOT NULL AND (e.persist_record->>'fiscal_year')::int = %s)
    SELECT DISTINCT e.published, e.utility, e.station_id, sm.station_id, coalesce(sm.station_name, sm.station_id), coalesce(sm.opcap_mva, 0)::text
    FROM est e
    JOIN validation.station_key_map k ON k.kind='master' AND k.utility=e.utility AND k.key=e.station_id
    JOIN lab_data.substation_master sm ON sm.utility=e.utility AND sm.station_id=k.src_name AND sm.node_type='haihen'""",
                [pattern, int(year)],
            )
        )
    )
    stations = {
        "registry_daicho": n_daicho,  # 6,378 register (every distribution substation, with coordinates and capacity)
        "estimated": n_estimated,  # 6,270 stations of the estimate table (the engine's ids, including internal and bundled nodes with no register entry)
        "daicho_covered": n_covered,  # 5,968 register stations with an estimate (the published headline)
        "decision_layer": None,  # 5,964 decision layer (what the map shows, the T1/T2/T3 tiers, what validation covers)
        "headline": n_covered,  # the published headline is register coverage (it matches the claim "N distribution substations reproduced")
    }
    demand_years = {r[0] for r in q(DEMAND_YEARS_SQL)}
    tiers = by_area = register = None
    if demand_years == {str(year)}:
        stations["decision_layer"] = int(
            one("SELECT count(DISTINCT node_id) FROM canonical.demand")
        )
        tiers = {
            r[0]: int(r[1])
            for r in q(
                "SELECT valid_tier, count(DISTINCT node_id) FROM canonical.demand GROUP BY 1"
            )
        }
        # Tier counts on the register basis, per area. `none` = register stations that have no decision-layer node; they are counted as such, never folded into a tier.
        # Source and bridge: dt/validate/tier_notes.py. The decision-layer counts (valid_tiers) are quoted only as "decision layer".
        # tier_counts, not tier_counts_by_area(load()[0]): the same counts without load()'s two scans of the estimate's ~54 million rows, which were most of this
        # check's time. Its stations are the published pairs of the bridge above (the persist record, as the headline); the roster and the no-covariate set change no tier.
        by_area = _tn.tier_counts(published_pairs, _db)
        register = {t: sum(a[t] for a in by_area.values()) for t in ("T1", "T2", "T3", "none")}
    else:
        why = f"canonical.demand holds the runs of fiscal year {', '.join(sorted(demand_years)) or 'none'}, not {year}"
        del stations["decision_layer"]
        left_out.update({"stations.decision_layer": why, "valid_tiers": why, "tiers": why})
    cap_gw = float(
        one(
            "SELECT round((sum(opcap_mva)/1000)::numeric,1) FROM lab_data.substation_master WHERE node_type='haihen'"
        )
    )

    # ── Validated stations: every entry with accuracy metrics, one row each ──
    # Read from the generated file (dt/validate/h0_rescore.py), not from artifacts/out/micro_accuracy_v62.csv, which has no generator in this repository
    # (IWA-87). A missing file stops the run: it used to publish null here without a word. The file and the accuracy panel live in the private data root,
    # outside Git (the public repository plan, pull request 2). --check on a checkout without them compares every other figure and names the ones it did not
    # compare on its PASS line (not_compared); generating still stops. The rule: dt/publish/panel_key_numbers.py, private_figures.
    if year == _panel.FISCAL_YEAR:
        n_validation, validation_panel, not_compared = _panel.private_figures(ROOT, check)
    else:
        n_validation = validation_panel = None
        not_compared = {}
        why = f"{_panel.MICRO_ACCURACY.as_posix()} and the accuracy panel describe fiscal year {_panel.FISCAL_YEAR}, not {year}"
        left_out.update({"validation_entries": why, "validation_panel": why})

    # ── Annual capture (the T2 capture % of the published runs) ──
    # Added 2026-08-05. The map claimed **in prose** that all ten areas were within 10%, and the sentence stayed after Okinawa went to 126% when its official
    # load anchor was withdrawn (the C17a ruling). Every published statement of accuracy is taken from here: any text that states accuracy cites this section.
    cap_rows = q(
        _db.bind(
            "SELECT utility, t2_capture_pct FROM lab_data.estimation_run WHERE run_id LIKE %s AND is_published ORDER BY utility",
            [pattern],
        )
    )
    capture = {r[0]: int(r[1]) for r in cap_rows}
    cap_vals = list(capture.values())
    # The tolerance band is read from the model config, not typed here.
    band = yaml.safe_load((ROOT / "conf" / "model" / "v6_5.yaml").read_text(encoding="utf-8"))[
        "validation"
    ]["tolerance_band_pct"]

    # The freshness figures come from a STORED summary (public_data.input_coverage, the view over the dbt model input_coverage, migrate_058). A stored summary that went
    # stale would let a wrong figure through, so it is compared with the newest successful load first, read-only; stale is red and names what rebuilds it. This check never rebuilds.
    stale = _cov.stale(_db)
    if stale:
        print(f"FAIL: {stale}")
        sys.exit(1)
    # the full tier (not a pull request in CI): the stored rows against a fresh aggregate, so a drift the load record cannot see is caught within a day
    if check and _cov.live_compare_due(os.environ):
        drift = _cov.drift(_db)
        if drift:
            print(f"FAIL: {drift}")
            sys.exit(1)
        # the full recomputation from the rows: the record must equal it, run by run
        rec_drift = _rr.compare(_db, year)
        if rec_drift:
            print(f"FAIL: {rec_drift}")
            sys.exit(1)
    freshness, fresh_why = _fresh.load(year)
    if fresh_why:
        sys.exit(f"[gen_key_numbers] the freshness rows cannot be made: {fresh_why}")

    hours = _fiscal_year_hours(
        year
    )  # the year's hours, from the calendar: the published hours_fy<Y>
    z_meas = srcs.get("z1", 0) + srcs.get(
        "z1s", 0
    )  # uses measurements (z1 = confirmed + z1s = shape)
    z_model = srcs.get("z2", 0)
    tot_src = z_meas + z_model

    pub = None if without_pub else pub_no_value(year, pub_run)
    if pub is None and not check and not without_pub:
        sys.exit(
            f"STOP: headroom.n_no_value is read from the newest sealed FY{year} build of the publication database, and none could be read (is pgdt_pub up, and a run sealed?). "
            "Run again with --without-pub to write the file without that key; it is then absent, never a stale number."
        )
    ssot = f"lab_data.estimated_demand_fy{int(year)}"
    if one(_db.bind("SELECT to_regclass(%s) IS NOT NULL", [ssot])) != "t":
        ssot = f"{_rr.TABLE} (fiscal_year {year})"  # the relation actually read, when no relation of the year's own name exists
    data = {
        "_provenance": {
            "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "ssot_table": ssot,
            "ssot_run_count": len(run_ids),
            "ssot_run_ids": run_ids,
            "note": "The single source of every published figure; none is typed by hand. Detail: docs/DATA_CONTRACT.md",
        },
        "stations": stations,
        "valid_tiers": tiers,  # T1_measured/T2_aggregate/T3_proxy
        "src_layers": srcs,  # z1/z1s/z2
        "regions": 10,
        f"hours_fy{year}": hours,
        "data_points": n_covered
        * hours,  # register coverage x the year's hours (about 52 million points)
        "capacity_gw": cap_gw,
        "validation_entries": n_validation,  # entries with accuracy metrics (rows of micro_accuracy.csv)
        "measured_share_pct": round(100 * z_meas / tot_src, 1) if tot_src else None,  # z1+z1s
        "model_share_pct": round(100 * z_model / tot_src, 1) if tot_src else None,  # z2
        f"capture_fy{year}": {  # annual capture % (published runs): the only source for a published statement of accuracy
            "by_region": capture,
            "within_10pct": sum(1 for v in cap_vals if 90 <= v <= 110),
            "in_band_102_108": sum(1 for v in cap_vals if 102 <= v <= 108),
            "outside_10pct": {u: v for u, v in capture.items() if not 90 <= v <= 110},
            "note": "Okinawa's 126% is the raw value of an estimate that keeps public statistics out (the C17a rule). See docs/REJECTED.md",
        },
        "validation_panel": validation_panel,  # per-area accuracy against measurements, from artifacts/validation/accuracy_panel (dt/publish/panel_key_numbers.py)
        "tiers": {
            "register": {
                "total": register,
                "by_area": by_area,
                "basis": "register stations with an estimate (5,968); none = no decision-layer node",
            }
        },
        "capture": {
            "tolerance_band_pct": band,
            "tolerance_lower_pct": band[0],
            "tolerance_upper_pct": band[1],
        },  # scalars for text fillers that cannot index a list
        "freshness": freshness,  # per utility: loaded_through_fy, loaded_on, published_through_fy, checked_on (YYYYMMDD), status 0-4 (dt/publish/freshness_rows.py; held back until ruled)
        "headroom": {
            "share_of_hours": _hr.SHARE_OF_HOURS_PCT,  # the map value is reached in at least this share of the year's hours (headroom.py)
            **({"n_no_value": pub[0]} if pub else {}),
        },  # register stations with no reverse-flow value in the sealed build; absent when it could not be read
    }
    for key in left_out:
        data.pop(key, None)
    if pub:
        data["_provenance"]["headroom_run_id"] = pub[
            1
        ]  # which sealed build the count is of; not a published key
        data["_provenance"]["headroom_stations"] = pub[
            2
        ]  # the register stations in that build (the denominator of n_no_value)
    return data, not_compared, left_out, pub


def compared_keys(year):
    """The keys --check compares for year Y; hours_fy<Y> and capture_fy<Y> follow the year."""
    return (
        "stations",
        "valid_tiers",
        "src_layers",
        "regions",
        f"hours_fy{year}",
        "data_points",
        "capacity_gw",
        "validation_entries",
        f"capture_fy{year}",
        "validation_panel",
        "tiers",
        "capture",
        "freshness",
    )


def check_file(path, year, data, not_compared, left_out, pub):
    """The drift lines of one file against year Y's figures; its notes are printed."""
    cur = json.loads(path.read_text(encoding="utf-8"))
    keys = [k for k in compared_keys(year) if k not in left_out]
    drift, notes = _panel.compare(cur, data, keys, not_compared)
    drift += [
        f"  {k}: in the file, but left out of FY{year}'s figures" for k in left_out if k in cur
    ]
    notes += [f"NOTE: {k} is left out of FY{year}'s figures ({why})" for k, why in left_out.items()]
    for note in notes:
        print(note)
    # headroom: the share always; the count only when the publication database can be read and the file carries one (a file made before a run was sealed has none, and is not stale for it)
    cur_h = cur.get("headroom") or {}
    if cur_h.get("share_of_hours") != data["headroom"]["share_of_hours"]:
        drift.append(
            f"  headroom.share_of_hours: JSON={cur_h.get('share_of_hours')} != code={data['headroom']['share_of_hours']}"
        )
    if "n_no_value" in cur_h:
        if pub is None:
            print(
                "NOTE: headroom.n_no_value was not compared (the publication database could not be read, or --without-pub)"
            )
        elif cur_h["n_no_value"] != pub[0]:
            drift.append(
                f"  headroom.n_no_value: JSON={cur_h['n_no_value']} != sealed run {pub[1]}={pub[0]}"
            )
    return drift


def main(argv=None):
    sys.stdout.reconfigure(
        encoding="utf-8"
    )  # a redirected Windows console is cp932 and died on the middle dot of the last line after the file was written (Operator, 2026-11-02)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = ap.add_mutually_exclusive_group()
    what.add_argument(
        "--check", action="store_true", help="generate nothing; compare the files with the database"
    )
    what.add_argument(
        "--promote",
        type=int,
        metavar="Y",
        help="the project lead's promotion of year Y to docs/key_numbers.json",
    )
    ap.add_argument(
        "--fiscal-year",
        metavar="Y|current",
        help="the year; default: the newest sealed build's (the current year without the publication database)",
    )
    ap.add_argument(
        "--without-pub", action="store_true", help="write the file without headroom.n_no_value"
    )
    ap.add_argument(
        "--pub-run", help="a run of the year, read while it is open for a reopening, not sealed"
    )
    args = ap.parse_args(argv)
    if args.fiscal_year not in (None, "current") and not re.fullmatch(r"\d{4}", args.fiscal_year):
        ap.error("--fiscal-year takes a four-digit year or `current`")
    if args.check and not OUT.exists():
        print("FAIL: key_numbers.json is missing; generate it first")
        sys.exit(1)
    current = file_year(OUT) if OUT.exists() else None

    if args.check:
        # without a year, every file against its own year: docs/key_numbers.json first, then the history
        if args.fiscal_year is None:
            history = sorted((DOCS / "key_numbers").glob("fy*.json"))
            targets = [(OUT, current)] + [(p, file_year(p)) for p in history]
        else:
            year = current if args.fiscal_year == "current" else int(args.fiscal_year)
            targets = [(path_for(year, DOCS), year)]
        drift, not_compared = [], {}
        for path, year in targets:
            if not path.exists():
                print(f"FAIL: {path.relative_to(DOCS).as_posix()} is missing; generate it first")
                sys.exit(1)
            data, skipped, left_out, pub = figures(year, True, args.pub_run, args.without_pub)
            not_compared.update(skipped)
            drift += [
                f"{path.relative_to(DOCS).as_posix()}:\n{line}" if len(targets) > 1 else line
                for line in check_file(path, year, data, skipped, left_out, pub)
            ]
        names = ", ".join(p.relative_to(DOCS).as_posix() for p, _ in targets)
        if drift:
            print(
                f"FAIL: {names} disagree{'s' if len(targets) == 1 else ''} with the database:\n"
                + "\n".join(drift)
            )
            sys.exit(1)
        print(
            f"PASS: {names} agree{'s' if len(targets) == 1 else ''} with the database"
            + _panel.not_compared_suffix(not_compared)
        )
        sys.exit(0)  # verify.py's stage 2 and the gates step show the PASS line, the last one

    if args.promote is not None:
        if args.fiscal_year is not None:
            ap.error("--promote names its year; --fiscal-year is not taken with it")
        data, _, left_out, _ = figures(args.promote, False, args.pub_run, args.without_pub)
        kept = promote(args.promote, data, DOCS)
        print(
            f"[OK] FY{args.promote} is key_numbers.json; FY{current} moved to {kept.relative_to(DOCS).as_posix()}"
        )
        return
    if args.fiscal_year == "current":
        year = current
    elif args.fiscal_year is not None:
        year = int(args.fiscal_year)
    else:
        year = None if args.without_pub else pub_year()
        year = current if year is None else year
    if year is None:
        sys.exit(
            "STOP: docs/key_numbers.json is missing, so there is no current year; name one with --fiscal-year"
        )
    data, _, left_out, _ = figures(year, False, args.pub_run, args.without_pub)
    out = path_for(year, DOCS) if current is not None else OUT
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] {out} written (FY{year})")
    for k, why in left_out.items():
        print(f"NOTE: {k} is left out of FY{year}'s figures ({why})")
    s = data["stations"]
    print(
        f"  stations: register {s['registry_daicho']} / estimate {s['estimated']} / register coverage (headline) {s['daicho_covered']} / decision layer {s.get('decision_layer')}"
    )
    t = data.get("valid_tiers") or {}
    print(
        f"  T1/T2/T3 = {t.get('T1_measured')}/{t.get('T2_aggregate')}/{t.get('T3_proxy')}  ·  capacity {data['capacity_gw']} GW"
    )
    print(
        f"  measured share {data['measured_share_pct']}% / model {data['model_share_pct']}%  ·  validation {data.get('validation_entries')} stations  ·  {data['data_points']:,} points"
    )


if __name__ == "__main__":
    main()
