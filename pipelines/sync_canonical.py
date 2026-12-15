#!/usr/bin/env python3
"""Re-project the canonical layer (the P0 integration-debt repair). One derivation, so that the map (explorer) and the canonical layer cannot drift apart.
   (1) Project the caplf correction (estimated_demand_caplf) into canonical.demand (the same coalesce rule as the map).
       A filled station with no node gets one from substation_master.
   (2) Derive valid_tier once, from the val jsons and ts_all_b8 (the map's isT1 rule; a contract holds the two equal):
       mq=station && !pt -> T1_measured / every TOHOKU and HOKKAIDO station -> T2_aggregate (checked against the area total) /
       everything else (tie/proxy/pt/unvalidated) -> T3_proxy.
   (3) (moved out, issue #339) estimation_run.t2_capture_pct is written by dt/validate/publish_capture.py, after this script.
   (4) Record every operation in canonical.correction_log (append-only: an audit trail fit for a government client).
   Every input is read and checked before anything is written, and (1) to (4) are one transaction: a failure leaves canonical.demand as it was.
   Usage: python sync_canonical.py"""
import json
import pathlib
import sys as _sys

from dt.core.repo import repo_root as _repo_root

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:   # at the filesystem root: fail, do not spin (IWA-66)
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
_sys.path.insert(0, str(_R))
from dt import db as _db  # noqa: E402
from dt.engine.estimate.v6_5 import norm2 as _norm2
from dt.registry import runs as _runs  # noqa: E402

# The database is reached through dt.db (IWA-111). It resolves the target the way the
# private copy that stood here did: DT_DB_CONTAINER, and no default inside a frozen
# bundle (FREEZE.marker), so a forgotten variable cannot send DELETEs to the live
# database. With DT_DSN set it connects there, as the role the DSN names.



ROOT = _repo_root()
OUT = ROOT / "output" / "validation"
# Removed 2026-07-31: `_dist_fy2024()` and `DIST = _dist_fy2024()` stood here,
#   reading the EGC distribution demand (high plus low voltage) for the ten areas live from the database. DIST was defined and
#   **used nowhere** (a re-scan on word boundaries confirmed it). EGC is an examiner statistic, not a source the estimate's main
#   line (README steps 1 and 2) may read. Since no value was used, removing the contact is right, not an exception in the
#   allow-list. No number changes.
AGG_REGIONS = ("TOHOKU","HOKKAIDO")   # areas checked against the area total (per-station truth is a partial reference only)

UTILITIES = ("TEPCO","KANSAI","CHUBU","TOHOKU","KYUSHU","CHUGOKU","HOKKAIDO","HOKURIKU","SHIKOKU","OKINAWA")
RESTORE_PRIVATE = "python governance/data_manifest.py --restore-private"   # governance/data_files.py RESTORE_COMMAND
VAL_DAILY = "output/validation/val_daily_fy2024.json"   # the private data root (governance/data_files.py PRIVATE): absent in a checkout the restore has not filled

def q(sql):
    # The SQL goes to psql on stdin as one transaction (-1): a script of several statements commits whole or not at all, and its length is
    # not bounded by a command line. ON_ERROR_STOP makes the first failed statement fail the call, and roll the transaction back.
    p = _db.psql(["-v","ON_ERROR_STOP=1","-1","-tA","-F","|","-f","-"], input=sql.encode("utf-8"), capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8","replace")[:400])
    return [l.split("|") for l in p.stdout.decode("utf-8","replace").strip().splitlines() if l.strip()]

# The rebuild's statements. Every value is bound (dt.db.bind); a statement that holds the projection takes it, already bound,
# by psycopg.sql composition (`with_projection`), so nothing is formatted into SQL by hand (#345).
LOG_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason)
          VALUES ('sync_canonical.py',%s,%s,%s)"""
PROJECTION_SQL = """FROM lab_data.estimated_demand_fy2024 e
              JOIN (SELECT DISTINCT ON (utility,key) utility,key,src_name FROM validation.station_key_map
                    WHERE kind='master' ORDER BY utility,key,src_name) k
                ON k.utility=e.utility AND k.key=e.station_id
              JOIN lab_data.substation_master m ON m.utility=e.utility AND m.station_id=k.src_name
              WHERE e.utility=%s AND e.run_id=%s
                AND e.ts>=%s AND e.ts<(%s::date+7)"""
NODES_SQL = "SELECT DISTINCT m.utility||':'||m.station_id {projection}"
NODE_FILL_SQL = """INSERT INTO canonical.node(node_id, utility, name, voltage_kv, role, lat, lon, geom,
                opcap_mva, coord_source, coord_source_canon, grain)
              SELECT DISTINCT m.utility||':'||m.station_id, m.utility, m.station_name, m.voltage_kv, 'leaf',
                     m.lat, m.lon, m.geom, m.opcap_mva, m.crs_source, m.crs_source, 'dist_66_77kV'
              {projection}
                AND NOT EXISTS (SELECT 1 FROM canonical.node n WHERE n.node_id=m.utility||':'||m.station_id)"""
DEMAND_SQL = """INSERT INTO canonical.demand(node_id, run_id, ts, demand_mw, method, confidence, valid_tier)
              SELECT m.utility||':'||m.station_id, e.run_id, e.ts, e.demand_net_mw, 'stage2_pvaware_v6.2',
                     CASE e.src WHEN 'z1' THEN 'high' WHEN 'z1s' THEN 'med' ELSE 'low' END, 'T3_proxy'
              {projection}
              ON CONFLICT DO NOTHING"""
TIER_SQL = """UPDATE canonical.demand d SET valid_tier =
           CASE WHEN d.node_id = ANY(ARRAY[{t1}]::text[]) THEN 'T1_measured'
                WHEN split_part(d.node_id,':',1) IN ('TOHOKU','HOKKAIDO') THEN 'T2_aggregate'
                ELSE 'T3_proxy' END"""
T1_FILL_SQL = """INSERT INTO canonical.demand(node_id, run_id, ts, demand_mw, method, confidence, valid_tier)
            SELECT %s||station_id, run_id, ts, demand_net_mw, 'stage2_pvaware', 'measured_truth_available', 'T1_measured'
            FROM lab_data.estimated_demand_fy2024
            WHERE utility=%s AND station_id=%s AND run_id = %s
              AND ts>='2024-08-01' AND ts<'2024-08-08'
            ON CONFLICT DO NOTHING"""
KEY_MAP_SQL = """INSERT INTO validation.station_key_map(kind, utility, src_name, key)
              SELECT 'master',%s,%s,%s
              WHERE EXISTS (SELECT 1 FROM canonical.demand WHERE node_id=%s AND valid_tier='T1_measured')
              ON CONFLICT DO NOTHING"""


def log(target, action, reason):
    """The audit row, as a statement of the rebuild's one transaction."""
    return _db.bind(LOG_SQL, [target, action, reason])

def projection(util, run_id, week_start):
    """The representative-week slice of one area's champion run, bound."""
    return _db.bind(PROJECTION_SQL, [util, run_id, week_start, week_start])

def with_projection(template, projection_sql):
    """`template` with the bound projection in its {projection} place."""
    return _db.sql.SQL(template).format(projection=_db.sql.SQL(projection_sql)).as_string()

def tier_sql(t1_nodes):
    """valid_tier derived once: the T1 nodes as an array of bound literals, in sorted order."""
    t1 = _db.sql.SQL(",").join(_db.sql.Literal(x) for x in sorted(t1_nodes))
    return _db.sql.SQL(TIER_SQL).format(t1=t1).as_string()

def t1_fill_sql(util, key, run_id):
    return _db.bind(T1_FILL_SQL, [f"{util}:", util, key, run_id])

def key_map_sql(util, name, key):
    return _db.bind(KEY_MAP_SQL, [util, name, key, f"{util}:{name}"])

def t1_stations(path):
    """{(utility, norm2 key)} of the stations val_daily_fy2024.json measures (mq == 'station'); raises, naming the restore, when it cannot."""
    if not path.is_file():
        raise FileNotFoundError(f"{path} is absent; nothing was written. Restore the private data root: {RESTORE_PRIVATE}")
    vd = json.loads(path.read_text(encoding="utf-8"))
    t1 = {(v["reg"], _norm2(v["bid"])) for v in (vd.values() if isinstance(vd, dict) else ()) if isinstance(v, dict) and v.get("mq") == "station"}
    if not t1:
        raise RuntimeError(f"{path} names no measured station (mq == 'station'); nothing was written")
    return t1

def main():
    # The audit trail is the database's, not this script's: application code does no DDL, and the default role has no CREATE on schema canonical.
    # Asked before anything is written, so a database without it stops here.
    if q("SELECT to_regclass('canonical.correction_log') IS NOT NULL") != [["t"]]:
        raise RuntimeError("canonical.correction_log does not exist; nothing was written. This script creates no table.")

    # Every input is read and checked first, and every write below goes to the database as ONE transaction at the end: a failure anywhere
    # (a missing private file, a database error, a crash) leaves the previous canonical.demand as it was. The incident of 2026-12-14: a
    # deploy left val_daily_fy2024.json absent, the rebuild had already deleted and re-inserted canonical.demand, and every station stayed T3_proxy.
    # Each area's estimate is its champion run (lab_data.champion, migrate_019), not a literal run id (#236).
    CHAMP = _runs.champions()
    t1 = t1_stations(ROOT / VAL_DAILY)
    # The bridge from canonical node_id to the norm2 key is validation.station_key_map(kind='master'), the same rule as the contract (2230 rows).
    kmap = q("SELECT utility, src_name, key FROM validation.station_key_map WHERE kind='master'")
    if not kmap:
        raise RuntimeError("validation.station_key_map has no kind='master' row; nothing was written")

    # ── (1) canonical.demand: one projection from v6.2 (rebuilt from scratch 2026-07-20) ──────────────
    # The old structure (retired) patched three stages together: the caplf projection, a separate TEPCO re-projection and a gap fill.
    #   It came from the old engine (unified_residual_v1) and stayed stuck on **mixed years** (Chubu on an FY2023 week, Chugoku and
    #   Shikoku on FY2025 weeks), so the map's green dots, T1 and HC all stood on a world a year old (found by the 2026-07-20 audit).
    # The new structure projects a **representative-week slice** of estimated_demand_fy2024 (v6.2 stage2_pvaware, the single source) by one rule.
    #   - node_id is always utility:master_station_id (the explorer contract; the same shape as canonical.node).
    #     v6.2's station_id is a norm2 key, so station_key_map (kind=master) bridges the two. DISTINCT ON stops alias fan-out.
    #   - Every area's representative week lies in FY2024. Only Hokkaido, which peaks in winter, takes a winter week (2025-02, inside
    #     FY2024), so HC keeps its meaning of the peak.
    #   - confidence comes from the src layer (z1 = measured KCL -> high / z1s = measured shape -> med / z2 = model -> low).
    REP_WEEK = {"HOKKAIDO": "2025-02-03"}          # a summer week by default; a winter week only for the area that peaks in winter.
    REP_DEFAULT = "2024-08-01"

    proj = {U: projection(U, CHAMP[U], REP_WEEK.get(U, REP_DEFAULT)) for U in UTILITIES}

    # The nodes the projection writes, read before the write: the T1 match and the fill below need them.
    nodes = q(" UNION ".join(with_projection(NODES_SQL, proj[U]) for U in UTILITIES))
    node_set = {n[0] for n in nodes}
    w = ["DELETE FROM canonical.demand"]
    for U in UTILITIES:
        # fill in nodes (stations v6.2 estimates that canonical.node lacks)
        w.append(with_projection(NODE_FILL_SQL, proj[U]))
        w.append(with_projection(DEMAND_SQL, proj[U]))
    w.append(log("canonical.demand", f"rebuild from v6.2 ({len(node_set)} nodes)",
        "旧混年度射影(caplf/旧engine)を廃止しstage2_pvaware単一射影へ。node_id=utility:master_sidに統一"))  # cjk-ok: data

    # ── (1d) refresh node coordinates (permanent): every run carries over the register's coordinate updates (geocode fixes and others), so drift stays 0 ──
    w.append("""UPDATE canonical.node n SET lat=m.lat, lon=m.lon, geom=m.geom
         FROM lab_data.substation_master m
         WHERE n.node_id=m.utility||':'||m.station_id
           AND (n.lat IS DISTINCT FROM m.lat OR n.lon IS DISTINCT FROM m.lon)""")
    w.append(log("canonical.node", "refresh coords from master", "座標是正のsync漏れ防止(2026-07-08 監査: node vs master 139件ドリフトの恒久対策)"))  # cjk-ok: data

    # ── (2) valid_tier, derived once (the map's isT1 rule) ──────────────────
    # From v5.1 on: mq=='station' in val_daily_fy2024.json (the current validation tab) is the only definition of T1.
    #   Deriving from the old *_val_ts.json / tepco_val_fy2024.json was retired on 2026-07-18 (the old jsons came from the legacy
    #   estimate, and T1 regressed to 1584). The same source as the contract (build_national_explorer).
    match = {f"{u}:{src}" for u, src, key in kmap if (u, key) in t1}
    # a node the key_map does not list (a newly added station, for one) falls back to a direct norm2 match
    fallback = {n for n in node_set if len(pt := n.split(":", 1)) == 2 and (pt[0], _norm2(pt[1])) in t1}
    match |= fallback
    # One session now, so no scratch table: the T1 set is an array literal (staging._t1_tmp stood here while every q() was its own session).
    w.append(tier_sql(match))
    # (2b) fill: a val T1 station with no canonical node (a station added by the coverage fix, for one) -> project its representative week from the fy2024 table
    #   have = only nodes that exist in canonical (through the key_map bridge or norm2). key_map maps names; it is no evidence that a node exists.
    have = {(u, key) for u, src, key in kmap if f"{u}:{src}" in node_set}
    have |= {(pt[0], _norm2(pt[1])) for n in node_set if len(pt := n.split(":", 1)) == 2}
    missing = sorted(t1 - have)
    for u, key in missing:
        w.append(t1_fill_sql(u, key, CHAMP[u]))
    if missing:
        w.append(log("canonical.demand", f"T1補完投影 {len(missing)}局", "被覆修正(2026-07-18·座標なし局)の新収録T1局をcanonicalへ"))  # cjk-ok: data
    # (2c) complete the key_map (master) bridge: a canonical T1 node with no master mapping, or only a mapping under another code
    #   (the contract's 2230-row JOIN cannot count it, so a master row of the same name is added; the key is DISTINCT, so a duplicate is harmless).
    #   The T1 nodes are the matched nodes and the fills; a fill is bridged only when the transaction did write rows for it.
    bridged = {f"{u}:{src}" for u, src, _key in kmap}
    orph = sorted(((match & node_set) | {f"{u}:{key}" for u, key in missing}) - bridged)
    n_km = 0
    for o in orph:
        pt = o.split(":", 1)
        u2 = pt[0]
        key2 = _norm2(pt[1])
        if (u2, key2) not in t1: continue
        w.append(key_map_sql(u2, pt[1], key2))
        n_km += 1
    if n_km:
        w.append(log("validation.station_key_map", f"master橋補完 {n_km}行", "契約JOIN可視化(canonical T1 node名→key)"))  # cjk-ok: data
    w.append(log("canonical.demand.valid_tier", "re-derive from val jsons", "no-LOO/proxy/pt新語義へ単一派生(isT1同一規則)"))  # cjk-ok: data
    q(";\n".join(w) + ";")

    # ── (3) t2_capture_pct is no longer written here ──────────────────────────────
    # It was computed from coverage_reconcile (EGC sales, an examiner statistic) through a dynamic import (issue #339).
    # dt/validate/publish_capture.py writes it now, on the validation side, and runs after this script (RUNBOOK step 2b).

    per_area = dict(q("SELECT split_part(node_id,':',1), count(DISTINCT node_id) FROM canonical.demand GROUP BY 1"))
    for U in UTILITIES:
        print(f"  {U:9} representative week {REP_WEEK.get(U, REP_DEFAULT)} -> {per_area.get(U, 0)} stations", flush=True)
    tiers = q("SELECT valid_tier||'='||count(DISTINCT node_id) FROM canonical.demand GROUP BY valid_tier ORDER BY 1")
    print("tiers:", " ".join(x[0] for x in tiers))
    print("OK: canonical rebuilt in one transaction (one projection from v6.2), tiers derived, audit log written. Next: dt/validate/publish_capture.py (RUNBOOK step 2b)")

if __name__ == "__main__":
    main()
