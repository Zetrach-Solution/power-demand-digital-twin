#!/usr/bin/env python3
"""Golden reference for the FY2024 estimate — the safety line for refactoring.

Why this exists
---------------
The restructuring ahead moves and rewrites most of the codebase. The one thing
that must NOT change is the numbers. A refactor that silently shifts a level by
0.3% is worse than no refactor at all, because nobody notices until a paper is
already out. We lived that failure in July 2026: a level file lost a calibration
step during a repository migration and the discrepancy went unseen for 11 days.

So every refactor phase is held to one rule: **it must be numerically inert.**
This module freezes what "unchanged" means for the stored state, and checks it
afterwards.

**What it cannot see (IWA-102, 2026-09-12).** It reads the stored tables and hashes
the input files; it never runs the engine. A change to dt/engine that has not been
persisted leaves every number here where it was, so this check passes whether the
change moved the estimate or not. For a change to the engine, the proof is
`governance/engine_equivalence.py`, which runs compute_region at both commits and
compares what compute_region hands to persist (persist's own writing code is not run).

What is captured
----------------
Everything that could move silently:
  - per region: row count, station count, sum of net / gross / PV
  - src layer composition (z1 / z1s / z2) and validation tiers
  - annual capture ratio against EGC distribution demand (the physical band test)
  - blind monthly validation (ratio_med, month_cv)
  - sha256 of the engine's required input files with CRLF read as LF, so the same on
    every host (dt/publish/build_record.py, HASH_RULES; IWA-136). An input that lives
    in the private data root (station_levels_v6.csv; PRIVATE in governance/data_files.py)
    is compared only where the checkout has it; a clone without it says so and skips
    that one hash, and contract C16b holds the file to the same pin where it is. That is a no-NUL
    heuristic for the committed form, not git's object, and .gitattributes is not
    consulted. A reference
    whose _meta names no inputs_hash_rule hashed them as they sat on disk, and is
    checked that way.
  - the published key numbers

Usage
-----
  python governance/golden.py --freeze    write artifacts/golden/fy2024.json
  python governance/golden.py --check     re-read the stored state and diff (exit 1 on drift)
                                          With PGDT_GOLDEN_CACHE naming a record (the gates workflow's database job), a check
                                          whose database fingerprint and inputs are those of a recorded pass is not run
                                          again and says why; a run that passes records itself (governance/state_cache.py)
  python governance/golden.py --rehash    move the reference's input hashes to the committed
                                          form, changing nothing else (IWA-136). A change to the
                                          reference merges on the reviewer's approval with the
                                          Validator's READY at the head (decision 0047)

Freeze only from a state you have already verified: contracts 20/20 and
verify.py 6/6. The golden file is evidence, not a wish.
"""
import argparse
import datetime
import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dt.db import client as _dbc  # noqa: E402  the role it reads as: pgdt_ops_ro under pgdt_verify, else dt/db's default pgdt_platform; never the superuser
from dt.publish.build_record import DEFAULT_RULE, file_sha256  # noqa: E402  one rule for both (IWA-136)

sys.path.insert(0, str(ROOT / "governance"))
import data_files  # noqa: E402  PRIVATE: the inputs that live in the private data root
import state_cache  # noqa: E402  the record of the last pass, by the state contracts' mechanism

GOLDEN = ROOT / "artifacts" / "golden" / "fy2024.json"
RUN_PREFIX = "stage2_pvaware_fy2024_"

# Files the engine refuses to start without. If one of these changes, the numbers
# change with it, so their digests belong in the reference. All are tracked but the
# first, which lives in the private data root (PRIVATE in governance/data_files.py).
ENGINE_INPUTS = [
    "artifacts/out/station_levels_v6.csv",                  # the private data root, not Git
    "artifacts/out/national_verdict_v5.csv",
    "artifacts/out/monthly_factor_tepco.json",
    "artifacts/out/hourshape_factor_tepco.json",
    "artifacts/out/tepco_edges_raw.csv",
    "artifacts/fit/fit_regional_capacity_202409.csv",
]

# Tolerance is zero by design. A refactor has no licence to move a digit; if a
# number must change, that is a separate, argued commit — not a side effect.
TOLERANCE = 0.0


def _container():
    """dt.db's one resolver: a frozen bundle names its target or stops, and a pgdt name is given as the name it carries today."""
    return _dbc.container()


def q(sql):
    if _dbc.dsn():
        p = _dbc.psql(["-tA", "-F", "|", "-c", sql], capture_output=True)      # DT_DSN set: over TCP, no Docker access needed
    else:
        p = subprocess.run(
            ["docker", "exec", "-i", _container(), "psql", "-U", _dbc.user(),
             "-d", _dbc.DEFAULT_DB, "-tA", "-F", "|", "-c", sql],
            capture_output=True)
    if p.returncode:
        sys.exit(f"[sql] {p.stderr.decode('utf-8', 'replace')[:300]}")
    return [ln.split("|") for ln in p.stdout.decode("utf-8", "replace").strip().splitlines() if ln]


def input_hashes(rule=DEFAULT_RULE):
    return {rel: file_sha256(ROOT / rel, rule) for rel in ENGINE_INPUTS}


def rule_of(ref):
    """The input hash rule a reference was frozen with. One that names none predates IWA-136."""
    return ref.get("_meta", {}).get("inputs_hash_rule", "bytes")


def rehashed(ref, bytes_now, lf_now, today):
    """`ref` with its input hashes moved from the "bytes" rule to "lf", nothing else changed.

    Refused unless every recorded hash is the file's bytes now: re-describing is only
    honest for the same bytes, so it runs on the checkout the reference was frozen from.
    """
    if rule_of(ref) != "bytes":
        raise ValueError(f"already under the {rule_of(ref)!r} rule")
    moved = sorted(rel for rel, h in ref["inputs_sha256"].items() if bytes_now.get(rel) != h)
    if moved:
        raise ValueError("the files on disk are not the bytes the reference records: " + ", ".join(moved))
    out = json.loads(json.dumps(ref))
    out["inputs_sha256"] = {rel: lf_now[rel] for rel in ref["inputs_sha256"]}
    out["_meta"]["inputs_hash_rule"] = "lf"
    out["_meta"]["rehashed"] = (f"{today}: inputs_sha256 moved from on-disk bytes to the committed "
                                f"form (IWA-136); every other value is as frozen")
    return out


def collect(rule=DEFAULT_RULE):
    """Measure the current state. Pure read — never writes to the database."""
    snap = {}

    # The columns are real (4 bytes) and sum(real) adds in 4-byte arithmetic, so its result depends on the
    # order the plan reads rows in (a copy or a changed plan moves it by up to 1.5%) and is off from the exact
    # sum. The cast goes inside sum() so the sum is exact and the same under every plan.
    rows = q(_dbc.bind("""SELECT utility, count(*), count(DISTINCT station_id),
                        round(sum(demand_net_mw::numeric),2),
                        round(sum(demand_gross_mw::numeric),2),
                        round(sum(pv_mw::numeric),2)
                 FROM lab_data.estimated_demand
                 WHERE fiscal_year=2024 AND run_id LIKE %s
                 GROUP BY 1 ORDER BY 1""", [RUN_PREFIX + "%"]))
    snap["regions"] = {r[0]: {"rows": int(r[1]), "stations": int(r[2]),
                              "net": float(r[3]), "gross": float(r[4]), "pv": float(r[5])}
                       for r in rows}

    rows = q(_dbc.bind("""SELECT src, count(DISTINCT utility||':'||station_id)
                 FROM lab_data.estimated_demand
                 WHERE fiscal_year=2024 AND run_id LIKE %s
                 GROUP BY 1 ORDER BY 1""", [RUN_PREFIX + "%"]))
    snap["src_layers"] = {r[0]: int(r[1]) for r in rows}

    rows = q("""SELECT valid_tier, count(DISTINCT node_id) FROM canonical.demand
                GROUP BY 1 ORDER BY 1""")
    snap["tiers"] = {r[0]: int(r[1]) for r in rows}

    # Annual capture against EGC distribution demand. EGC is an examiner statistic
    # read for reporting only; it never enters the estimate.
    rows = q("""SELECT utility, round((sum(demand_gwh)*1000/8760.0)::numeric,1)
                FROM public_data.area_demand_by_voltage
                WHERE voltage_class IN ('high','low')
                  AND year_month >= '2024-04-01' AND year_month < '2025-04-01'
                GROUP BY 1 ORDER BY 1""")
    egc = {r[0]: float(r[1]) for r in rows}
    snap["capture_pct"] = {
        u: round(v["net"] / 8760.0 / egc[u] * 100, 2)
        for u, v in snap["regions"].items() if u in egc and egc[u]
    }

    blind = ROOT / "artifacts" / "out" / "stage2_monthly_blind.csv"
    if blind.exists():
        import csv
        with open(blind, encoding="utf-8-sig") as fh:
            snap["blind_monthly"] = {
                r["utility"]: {"ratio_med": float(r["ratio_med"]),
                               "month_cv": float(r["month_cv"])}
                for r in csv.DictReader(fh) if r.get("utility")
            }

    snap["inputs_sha256"] = input_hashes(rule)

    kn = ROOT / "docs" / "key_numbers.json"
    if kn.exists():
        k = json.loads(kn.read_text(encoding="utf-8"))
        k.pop("_provenance", None)
        snap["key_numbers"] = k

    return snap


def _walk(obj, path=""):
    """Flatten a nested dict to (dotted path, value) so diffs are precise."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    else:
        yield path, obj


def without_absent_private(ref, cur):
    """(ref, cur) without the input hashes of private data root files absent here, and their paths; the rest is compared as it is."""
    absent = sorted(rel for rel in data_files.PRIVATE
                    if rel in cur.get("inputs_sha256", {}) and cur["inputs_sha256"][rel] is None)
    for snap in (ref, cur):
        for rel in absent:
            snap.get("inputs_sha256", {}).pop(rel, None)
    return ref, cur, absent


def diff(ref, cur):
    a, b = dict(_walk(ref)), dict(_walk(cur))
    out = []
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k, "<missing>"), b.get(k, "<missing>")
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            if x == y:
                continue
            if x and abs(y - x) / abs(x) * 100 <= TOLERANCE:
                continue
            rel = f"{(y-x)/x*100:+.4f}%" if x else "n/a"
            out.append(f"  {k}: {x} -> {y}  ({rel})")
        elif x != y:
            out.append(f"  {k}: {x} -> {y}")
    return out


def _last_pass():
    """With PGDT_GOLDEN_CACHE set: True when the recorded pass still holds (same database fingerprint, same inputs; governance/state_cache.py decides, as for the
    state contracts), and it is said why; else the watch over this run, started here, for _record_pass. None without the variable: an ordinary run."""
    path = os.environ.get(state_cache.GOLDEN_ENV_PATH)
    if not path:
        return None
    target, query = state_cache.route()
    fp = state_cache.fingerprint(query)
    hit, why = state_cache.decide(state_cache.load(path), fp, target, ROOT, kind=state_cache.GOLDEN_KIND)
    if hit:
        print(f"SKIP: the stored state was not read again: {why}. The last pass stands")
        return True
    print(f"the golden reference is read in full: {why}", flush=True)
    rec = state_cache.Recorder({state_cache.GOLDEN_KIND}, ROOT)
    sys.addaudithook(rec.hook)
    rec.enter(state_cache.GOLDEN_KIND)
    return {"path": path, "rec": rec, "fp": fp, "target": target, "query": query}


def _record_pass(watched, failed):
    """Record this run for reuse when it passed and nothing made it uncacheable; remove the record otherwise. The engine's input files are hashed present or absent."""
    rec = watched["rec"]
    rec.enter(None)                                  # what follows (the fingerprint, the record's own write) is not the check's
    written, why = rec.finish(watched["path"], watched["fp"], watched["target"], {state_cache.GOLDEN_KIND} if failed else set(),
                              fp_after=state_cache.fingerprint(watched["query"]), extra_files=ENGINE_INPUTS, inputs=state_cache.GOLDEN_INPUTS,
                              kind=state_cache.GOLDEN_KIND)
    print(f"golden: {'pass recorded for reuse' if written else 'pass not recorded: ' + str(why)}", flush=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rehash", action="store_true")
    ap.add_argument("--approval", help="with --rehash: where the change was approved (recorded)")
    args = ap.parse_args()
    if not (args.freeze or args.check or args.rehash):
        ap.error("choose --freeze, --check or --rehash")

    if args.rehash:
        if not (args.approval or "").strip():
            ap.error("--rehash changes the golden reference, which needs an approval on record "
                     "(decision 0047): give --approval '<where it was given>'")
        ref = json.loads(GOLDEN.read_text(encoding="utf-8"))
        try:
            new = rehashed(ref, input_hashes("bytes"), input_hashes("lf"), datetime.date.today().isoformat())
        except ValueError as e:
            print(f"[golden] not rehashed: {e}", file=sys.stderr)
            return 1
        new["_meta"]["rehash_approval"] = args.approval.strip()
        GOLDEN.write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[rehashed] {GOLDEN.relative_to(ROOT).as_posix()}: {len(new['inputs_sha256'])} input "
              f"hashes in their committed form; run --check to confirm every value is unchanged")
        return 0

    if args.freeze:
        cur = collect()
        missing = sorted(rel for rel, h in cur["inputs_sha256"].items() if h is None)
        if missing:
            sys.exit(f"[golden] not frozen: {', '.join(missing)} absent here; freeze on a checkout with the private data root")
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        git = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                             cwd=ROOT, capture_output=True, text=True).stdout.strip()
        payload = {
            "_meta": {
                "purpose": "Numeric reference frozen before the dt/ restructuring. "
                           "Every refactor phase must reproduce these values exactly.",
                "git_commit": git,
                "run_prefix": RUN_PREFIX,
                "tolerance_pct": TOLERANCE,
                "inputs_hash_rule": DEFAULT_RULE,
            },
            **cur,
        }
        GOLDEN.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
        print(f"[frozen] {GOLDEN.relative_to(ROOT).as_posix()}  (git {git})")
        print(f"  regions {len(cur['regions'])} / src layers {cur.get('src_layers')}")
        print(f"  tiers {cur.get('tiers')}")
        return 0

    started = time.monotonic()
    try:
        return _check()
    finally:            # its own time, on every way out, so the database job's log shows what it cost beside the contracts
        print(f"golden: {time.monotonic() - started:.0f} s", flush=True)


def _check():
    """--check: the stored state against the reference (0 unchanged, 1 drifted), or the recorded pass reused."""
    if not GOLDEN.exists():
        sys.exit(f"[golden] no reference at {GOLDEN}. Run --freeze first.")
    watched = _last_pass()
    if watched is True:
        return 0
    ref = json.loads(GOLDEN.read_text(encoding="utf-8"))
    rule = rule_of(ref)                  # the reference's own rule, so an old one still compares
    if rule == "bytes":
        print("note: the reference hashes its inputs as they sit on disk (frozen before IWA-136); "
              "it matches only a checkout with the same line endings")
    cur = collect(rule)
    ref.pop("_meta", None)
    ref, cur, absent = without_absent_private(ref, cur)
    for rel in absent:
        print(f"note: {rel} is in the private data root, which this checkout does not have; its hash was not compared")
    d = diff(ref, cur)
    if watched:
        _record_pass(watched, failed=bool(d))
    if d:
        print(f"FAIL: {len(d)} value(s) drifted from the golden reference")
        print("\n".join(d[:40]))
        return 1
    print("PASS: numerically identical to the golden reference")
    return 0


if __name__ == "__main__":
    sys.exit(main())
