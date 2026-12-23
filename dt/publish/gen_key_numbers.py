#!/usr/bin/env python3
"""Generate the single source of truth for published figures (key_numbers.json) from the database.

Why (consistency audit, 2026-07-28): the slide deck, the docx files and the paper each typed station counts and
  other figures by hand, and they disagreed with the database (canonical.demand=5,964 against 5,968 on the deck's
  cover). Every published figure comes from this generated file and nowhere else; typing one by hand is forbidden
  ([[DATA_CONTRACT.md]]).

SSOT: lab_data.estimated_demand_fy2024 (10 run_id: stage2_pvaware_fy2024_*) → canonical.*

Usage:
  python dt/publish/gen_key_numbers.py            # regenerate docs/key_numbers.json
  python dt/publish/gen_key_numbers.py --check    # generate nothing; only check the existing JSON against the database (exit 1 = mismatch)
Output: docs/key_numbers.json (read by its consumers: the slide deck, the docx files, the paper)
"""

import datetime
import json
import os
import sys

# 2026-08-01, Phase 9: moving this file from scripts/ to dt/publish/ put it one level deeper, and
#   parent.parent came to point at dt/ (the third break of this kind caused by a move). A hard-coded depth
#   breaks on every move, so the root is found by walking up to its marker. tests/unit/test_fixed_depth_roots.py watches for this pattern everywhere.
from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
OUT = ROOT / "docs" / "key_numbers.json"
sys.stdout.reconfigure(
    encoding="utf-8"
)  # a redirected Windows console is cp932 and died on the middle dot of the last line after the file was written (Operator, 2026-11-02)
CHECK = "--check" in sys.argv
# The target comes from dt.db: DT_DB_CONTAINER or DT_DSN, and inside a frozen
# bundle no default at all.
from dt import db as _db  # noqa: E402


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


# ── The station-count ladder (each rung counts a different set; defined in DATA_CONTRACT §2) ──
n_daicho = int(
    one("SELECT count(*) FROM lab_data.substation_master WHERE node_type='haihen'")
)  # register
# What the estimate's rows contain (stations, runs, source layers) is recorded by persist in the transaction that writes them (lab_data.estimation_run.persist_record,
# migrate_056) and read here; scanning the ~55 million rows cost about 50 s of this check. The full tier compares the record with a fresh count (below).
from dt.registry import run_record as _rr  # noqa: E402

_records = _rr.load(_db)
_no_record = _rr.problem(_records)
if _no_record:
    print(f"FAIL: {_no_record}")
    sys.exit(1)
n_estimated, srcs, run_ids, _ = _rr.summarise(_records)  # estimate (the engine's ids)
# Register coverage: the engine's ids bridged to the register through station_key_map; the number of register stations with an estimate (the published headline).
# The same bridge, with each row flagged by whether its run is a published one (the pattern dt/validate/tier_notes.py selects the estimate's rows by),
# also gives the register-basis tier counts below their stations, so they need no scan of the estimate's rows (run_record.register_bridge).
n_covered, _published_pairs = _rr.register_bridge(
    q("""
    WITH est AS (SELECT DISTINCT e.run_id LIKE 'stage2_pvaware_fy2024_%' AS published, p->>0 AS utility, p->>1 AS station_id
                   FROM lab_data.estimation_run e, jsonb_each(e.persist_record->'by_src') b, jsonb_array_elements(b.value) p
                  WHERE e.persist_record IS NOT NULL AND (e.persist_record->>'fiscal_year')::int = 2024)
    SELECT DISTINCT e.published, e.utility, e.station_id, sm.station_id, coalesce(sm.station_name, sm.station_id), coalesce(sm.opcap_mva, 0)::text
    FROM est e
    JOIN validation.station_key_map k ON k.kind='master' AND k.utility=e.utility AND k.key=e.station_id
    JOIN lab_data.substation_master sm ON sm.utility=e.utility AND sm.station_id=k.src_name AND sm.node_type='haihen'""")
)
n_decision = int(
    one("SELECT count(DISTINCT node_id) FROM canonical.demand")
)  # decision layer (what the map shows and validation covers)

tiers = {
    r[0]: int(r[1])
    for r in q("SELECT valid_tier, count(DISTINCT node_id) FROM canonical.demand GROUP BY 1")
}
cap_gw = float(
    one(
        "SELECT round((sum(opcap_mva)/1000)::numeric,1) FROM lab_data.substation_master WHERE node_type='haihen'"
    )
)
n_runs = len(run_ids)

# ── Validated stations: every entry with accuracy metrics, one row each ──
# Read from the generated file (dt/validate/h0_rescore.py), not from
# artifacts/out/micro_accuracy_v62.csv, which has no generator in this repository
# (IWA-87). Both hold the same rows with the same count per area. A missing
# file stops the run: it used to publish null here without a word.
# The file and the accuracy panel live in the private data root, outside Git (the public repository plan, pull request 2). --check on a
# checkout without them compares every other figure and names the ones it did not compare on its PASS line (NOT_COMPARED); generating
# still stops. The rule: dt/publish/panel_key_numbers.py, private_figures.
from dt.publish import panel_key_numbers as _panel  # noqa: E402  (the accuracy panel's figures, copied from the Validator's artifact; nothing is computed)

n_validation, _validation_panel, NOT_COMPARED = _panel.private_figures(ROOT, CHECK)

# ── Annual capture (the T2 capture % of the published runs) ──
# Added 2026-08-05. The map claimed **in prose** that all ten areas were within 10%, and the sentence stayed after
#   Okinawa went to 126% when its official load anchor was withdrawn (the C17a ruling). Accuracy is the core of the
#   paper's claim and the figure most likely to move, yet it was outside key_numbers. From then on every published
#   statement of accuracy is taken from here: any text that states accuracy cites this section.
cap_rows = q("""SELECT utility, t2_capture_pct FROM lab_data.estimation_run
                WHERE run_id LIKE 'stage2_pvaware_fy2024_%' AND is_published
                ORDER BY utility""")
capture = {r[0]: int(r[1]) for r in cap_rows}
cap_vals = list(capture.values())

# ── Additive keys for the grid-0.2.0 card (cross-owner: validator, for platform) ──
# Tier counts on the register basis (5,968), per area. `none` = register stations that
# have no decision-layer node; they are counted as such, never folded into a tier.
# Source and bridge: dt/validate/tier_notes.py. The decision-layer counts above
# (valid_tiers, 5,964) stay as they are and are quoted only as "decision layer".
from dt.validate import tier_notes as _tn  # noqa: E402

# tier_counts, not tier_counts_by_area(load()[0]): the same counts without load()'s two scans of the estimate's ~54 million rows, which were most of this
# check's time. Its stations are the published pairs of the bridge above (the persist record, as the headline); the roster and the no-covariate set change no tier.
_by_area = _tn.tier_counts(_published_pairs, _db)
_register = {t: sum(a[t] for a in _by_area.values()) for t in ("T1", "T2", "T3", "none")}
# The tolerance band is read from the model config, not typed here.
import yaml  # noqa: E402

_band = yaml.safe_load((ROOT / "conf" / "model" / "v6_5.yaml").read_text(encoding="utf-8"))[
    "validation"
]["tolerance_band_pct"]

# The freshness figures come from a STORED summary (public_data.input_coverage, the view over the dbt model input_coverage, migrate_058). A stored summary that went
# stale would let a wrong figure through, so it is compared with the newest successful load first, read-only; stale is red and names what rebuilds it. This check never rebuilds.
from dt.ingest import coverage_refresh as _cov  # noqa: E402

_stale = _cov.stale(_db)
if _stale:
    print(f"FAIL: {_stale}")
    sys.exit(1)
# the full tier (not a pull request in CI): the stored rows against a fresh aggregate, so a drift the load record cannot see is caught within a day
if CHECK and _cov.live_compare_due(os.environ):
    _drift = _cov.drift(_db)
    if _drift:
        print(f"FAIL: {_drift}")
        sys.exit(1)
    # the full recomputation from the rows: the record must equal it, run by run
    _rec_drift = _rr.compare(_db)
    if _rec_drift:
        print(f"FAIL: {_rec_drift}")
        sys.exit(1)
from dt.publish import freshness_rows as _fresh  # noqa: E402  (what is loaded beside what each utility has published; nothing here is typed)

_freshness, _fresh_why = _fresh.load()
if _fresh_why:
    sys.exit(f"[gen_key_numbers] the freshness rows cannot be made: {_fresh_why}")

from dt.core.fiscal_calendar import fiscal_year_hours as _fiscal_year_hours  # noqa: E402

HOURS = _fiscal_year_hours(2024)  # FY2024's hours, from the calendar: the published hours_fy2024
z_meas = srcs.get("z1", 0) + srcs.get("z1s", 0)  # uses measurements (z1 = confirmed + z1s = shape)
z_model = srcs.get("z2", 0)
tot_src = z_meas + z_model

# ── the keys the ESI phase-4 script quotes (Zetrach-Solution/power-grid-dt-history#799 item 10): each one is computed here, none is typed ──
from dt.core.seal import SEAL_NAME as _SEAL_NAME  # noqa: E402
from dt.publish import headroom as _hr  # noqa: E402  (the share and the position of the map value are this module's constants)

WITHOUT_PUB = "--without-pub" in sys.argv
PUB_RUN = (
    sys.argv[sys.argv.index("--pub-run") + 1] if "--pub-run" in sys.argv[:-1] else None
)  # a run named on the command line: read while it is open for a reopening, not sealed


def pub_no_value(run=None):
    """(register stations that show no reverse-flow headroom value, run id, stations) in the newest SEALED run of the publication database, or None when that database is not
    reachable or holds no sealed run. With `run` (--pub-run R) it is that run instead, sealed or not: the count is still taken from the loaded rows of the run, never typed; the
    run must be in metadata.build_info. The value is meant for a reopening, where the run is out of service while its key numbers are added. 'No value' is `NOT pub.station.reverse_eligible`: no series of its own, an hour of total demand below zero, a covariate-less fallback, or no
    operating capacity (the Validator's eligibility filter). The run is chosen as the API chooses it (dt/api/store.py LATEST_RUN). It is read with the member role (pub_api_ro, DSN in
    PGDT_PUB_DSN_RO) over a read-only session, the way the API reads it, and not through dt/db, which is bound to the development database."""
    dsn = os.environ.get("PGDT_PUB_DSN_RO")
    if not dsn:
        return None
    if run is not None and not __import__("re").fullmatch(r"[A-Za-z0-9_.-]{1,64}", run):
        return None
    # The run id or the seal's name is bound (dt.db.bind, as apply_pub binds for this database), never formatted in.
    chosen = (
        "SELECT i.run_id FROM metadata.build_info i WHERE i.run_id = %s"
        if run is not None
        else "SELECT i.run_id FROM metadata.build_info i JOIN metadata.build_definition d ON d.run_id = i.run_id AND d.name = %s AND d.value = i.run_id "
        "ORDER BY i.built_at DESC, i.run_id DESC LIMIT 1"
    )
    try:
        sql = _db.bind(
            _db.sql.SQL(
                "WITH r AS ({}) "
                "SELECT r.run_id, count(*) FILTER (WHERE NOT s.reverse_eligible), count(*) FROM r JOIN pub.station s ON s.run_id = r.run_id GROUP BY r.run_id"
            ).format(_db.sql.SQL(chosen)),
            [_SEAL_NAME if run is None else run],
        )
        import psycopg

        with psycopg.connect(
            dsn, autocommit=True, connect_timeout=5, options="-c default_transaction_read_only=on"
        ) as conn:
            if conn.execute("SELECT current_user").fetchone()[0] != "pub_api_ro":
                return None
            got = conn.execute(sql).fetchall()
    except Exception:
        return None
    return (int(got[0][1]), got[0][0], int(got[0][2])) if got else None


_pub = None if WITHOUT_PUB else pub_no_value(PUB_RUN)
if _pub is None and not CHECK and not WITHOUT_PUB:
    sys.exit(
        "STOP: headroom.n_no_value is read from the newest sealed run of the publication database, and none could be read (is pgdt_pub up, and a run sealed?). "
        "Run again with --without-pub to write the file without that key; it is then absent, never a stale number."
    )

data = {
    "_provenance": {
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "ssot_table": "lab_data.estimated_demand_fy2024",
        "ssot_run_count": n_runs,
        "ssot_run_ids": run_ids,
        "note": "The single source of every published figure; none is typed by hand. Detail: docs/DATA_CONTRACT.md",
    },
    "stations": {
        "registry_daicho": n_daicho,  # 6,378 register (every distribution substation, with coordinates and capacity)
        "estimated": n_estimated,  # 6,270 stations of the estimate table (the engine's ids, including internal and bundled nodes with no register entry)
        "daicho_covered": n_covered,  # 5,968 register stations with an estimate (the published headline)
        "decision_layer": n_decision,  # 5,964 decision layer (what the map shows, the T1/T2/T3 tiers, what validation covers)
        "headline": n_covered,  # the published headline is register coverage (it matches the claim "N distribution substations reproduced")
    },
    "valid_tiers": tiers,  # T1_measured/T2_aggregate/T3_proxy
    "src_layers": srcs,  # z1/z1s/z2
    "regions": 10,
    "hours_fy2024": HOURS,
    "data_points": n_covered * HOURS,  # register coverage x FY2024's hours (about 52 million points)
    "capacity_gw": cap_gw,
    "validation_entries": n_validation,  # entries with accuracy metrics (rows of micro_accuracy.csv)
    "measured_share_pct": round(100 * z_meas / tot_src, 1) if tot_src else None,  # z1+z1s
    "model_share_pct": round(100 * z_model / tot_src, 1) if tot_src else None,  # z2
    "capture_fy2024": {  # annual capture % (published runs): the only source for a published statement of accuracy
        "by_region": capture,
        "within_10pct": sum(1 for v in cap_vals if 90 <= v <= 110),
        "in_band_102_108": sum(1 for v in cap_vals if 102 <= v <= 108),
        "outside_10pct": {u: v for u, v in capture.items() if not 90 <= v <= 110},
        "note": "Okinawa's 126% is the raw value of an estimate that keeps public statistics out (the C17a rule). See docs/REJECTED.md",
    },
    "validation_panel": _validation_panel,  # per-area accuracy against measurements, from artifacts/validation/accuracy_panel (dt/publish/panel_key_numbers.py)
    "tiers": {
        "register": {
            "total": _register,
            "by_area": _by_area,
            "basis": "register stations with an estimate (5,968); none = no decision-layer node",
        }
    },
    "capture": {
        "tolerance_band_pct": _band,
        "tolerance_lower_pct": _band[0],
        "tolerance_upper_pct": _band[1],
    },  # scalars for text fillers that cannot index a list
    "freshness": _freshness,  # per utility: loaded_through_fy, loaded_on, published_through_fy, checked_on (YYYYMMDD), status 0-4 (dt/publish/freshness_rows.py; held back until ruled)
    "headroom": {
        "share_of_hours": _hr.SHARE_OF_HOURS_PCT,  # the map value is reached in at least this share of FY2024 hours (headroom.py)
        **({"n_no_value": _pub[0]} if _pub else {}),
    },  # register stations with no reverse-flow value in the sealed run; absent when it could not be read
}
if _pub:
    data["_provenance"]["headroom_run_id"] = _pub[
        1
    ]  # which sealed run the count is of; not a published key
    data["_provenance"]["headroom_stations"] = _pub[
        2
    ]  # the register stations in that run (the denominator of n_no_value)

if CHECK:
    if not OUT.exists():
        print("FAIL: key_numbers.json is missing; generate it first")
        sys.exit(1)
    cur = json.loads(OUT.read_text(encoding="utf-8"))
    drift, _notes = _panel.compare(
        cur,
        data,
        (
            "stations",
            "valid_tiers",
            "src_layers",
            "regions",
            "hours_fy2024",
            "data_points",
            "capacity_gw",
            "validation_entries",
            "capture_fy2024",
            "validation_panel",
            "tiers",
            "capture",
            "freshness",
        ),
        NOT_COMPARED,
    )
    for _note in _notes:
        print(_note)
    # headroom: the share always; the count only when the publication database can be read and the file carries one (a file made before a run was sealed has none, and is not stale for it)
    _cur_h = cur.get("headroom") or {}
    if _cur_h.get("share_of_hours") != data["headroom"]["share_of_hours"]:
        drift.append(
            f"  headroom.share_of_hours: JSON={_cur_h.get('share_of_hours')} != code={data['headroom']['share_of_hours']}"
        )
    if "n_no_value" in _cur_h:
        if _pub is None:
            print(
                "NOTE: headroom.n_no_value was not compared (the publication database could not be read, or --without-pub)"
            )
        elif _cur_h["n_no_value"] != _pub[0]:
            drift.append(
                f"  headroom.n_no_value: JSON={_cur_h['n_no_value']} != sealed run {_pub[1]}={_pub[0]}"
            )
    if drift:
        print("FAIL: key_numbers.json disagrees with the database:\n" + "\n".join(drift))
        sys.exit(1)
    print(
        "PASS: key_numbers.json agrees with the database" + _panel.not_compared_suffix(NOT_COMPARED)
    )  # verify.py's stage 2 and the gates step show this last line
    sys.exit(0)

OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"[OK] {OUT} written")
print(
    f"  stations: register {n_daicho} / estimate {n_estimated} / register coverage (headline) {n_covered} / decision layer {n_decision}"
)
print(
    f"  T1/T2/T3 = {tiers.get('T1_measured')}/{tiers.get('T2_aggregate')}/{tiers.get('T3_proxy')}  ·  capacity {cap_gw} GW"
)
print(
    f"  measured share {data['measured_share_pct']}% / model {data['model_share_pct']}%  ·  validation {n_validation} stations  ·  {data['data_points']:,} points"
)
