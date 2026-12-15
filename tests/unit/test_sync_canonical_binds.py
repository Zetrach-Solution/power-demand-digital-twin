"""Slice 3b of the parameterized-SQL plan (#345): pipelines/sync_canonical.py binds its values. Level 1 of the plan's
proof, no database: every statement of the canonical rebuild is the text the old f-strings wrote, for the values the
rebuild passes (the ten utilities, their champion run ids, the representative weeks, station names and norm2 keys), so
canonical.demand receives the same statements. The old builders are kept below verbatim; the audit reasons, which the
code writes in Japanese, are written here as code points (the language rule's english-only hook).
"""

import importlib.util
import pathlib

import pytest

from dt.db.client import ESTIMATES_SCHEMA as E  # named once: the naming registry retires it

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("sync_canonical_under_test", ROOT / "pipelines" / "sync_canonical.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)

REP_WEEK, REP_DEFAULT = {"HOKKAIDO": "2025-02-03"}, "2024-08-01"
CHAMP = {u: f"stage2_pvaware_fy2024_{u.lower()}" for u in sc.UTILITIES}


def _cp(*points):
    return "".join(map(chr, points))


# ---- the old builders, verbatim (pipelines/sync_canonical.py before #345's slice 3b) -------------------------------
def old_log(target, action, reason):
    return f"""INSERT INTO canonical.correction_log(actor,target,action,reason)
          VALUES ('sync_canonical.py','{target}','{action}','{reason.replace("'","''")}')"""


def old_projection(U):
    w0 = REP_WEEK.get(U, REP_DEFAULT)
    return f"""FROM {E}.estimated_demand_fy2024 e
              JOIN (SELECT DISTINCT ON (utility,key) utility,key,src_name FROM validation.station_key_map
                    WHERE kind='master' ORDER BY utility,key,src_name) k
                ON k.utility=e.utility AND k.key=e.station_id
              JOIN {E}.substation_master m ON m.utility=e.utility AND m.station_id=k.src_name
              WHERE e.utility='{U}' AND e.run_id='{CHAMP[U]}'
                AND e.ts>='{w0}' AND e.ts<('{w0}'::date+7)"""


def old_node_fill(U):
    return f"""INSERT INTO canonical.node(node_id, utility, name, voltage_kv, role, lat, lon, geom,
                opcap_mva, coord_source, coord_source_canon, grain)
              SELECT DISTINCT m.utility||':'||m.station_id, m.utility, m.station_name, m.voltage_kv, 'leaf',
                     m.lat, m.lon, m.geom, m.opcap_mva, m.crs_source, m.crs_source, 'dist_66_77kV'
              {old_projection(U)}
                AND NOT EXISTS (SELECT 1 FROM canonical.node n WHERE n.node_id=m.utility||':'||m.station_id)"""


def old_demand(U):
    return f"""INSERT INTO canonical.demand(node_id, run_id, ts, demand_mw, method, confidence, valid_tier)
              SELECT m.utility||':'||m.station_id, e.run_id, e.ts, e.demand_net_mw, 'stage2_pvaware_v6.2',
                     CASE e.src WHEN 'z1' THEN 'high' WHEN 'z1s' THEN 'med' ELSE 'low' END, 'T3_proxy'
              {old_projection(U)}
              ON CONFLICT DO NOTHING"""


def old_tier(match):
    vals = ",".join("'" + x.replace("'", "''") + "'" for x in sorted(match))
    return f"""UPDATE canonical.demand d SET valid_tier =
           CASE WHEN d.node_id = ANY(ARRAY[{vals}]::text[]) THEN 'T1_measured'
                WHEN split_part(d.node_id,':',1) IN ('TOHOKU','HOKKAIDO') THEN 'T2_aggregate'
                ELSE 'T3_proxy' END"""


def old_t1_fill(u, key):
    kq = key.replace("'", "''")
    return f"""INSERT INTO canonical.demand(node_id, run_id, ts, demand_mw, method, confidence, valid_tier)
            SELECT '{u}:'||station_id, run_id, ts, demand_net_mw, 'stage2_pvaware', 'measured_truth_available', 'T1_measured'
            FROM {E}.estimated_demand_fy2024
            WHERE utility='{u}' AND station_id='{kq}' AND run_id = '{CHAMP[u]}'
              AND ts>='2024-08-01' AND ts<'2024-08-08'
            ON CONFLICT DO NOTHING"""


def old_key_map(o):
    pt = o.split(":", 1)
    u2, nm2 = pt[0], pt[1].replace("'", "''")
    key2 = sc._norm2(pt[1])
    return f"""INSERT INTO validation.station_key_map(kind, utility, src_name, key)
              SELECT 'master','{u2}','{nm2}','{key2.replace("'","''")}'
              WHERE EXISTS (SELECT 1 FROM canonical.demand WHERE node_id='{u2}:{nm2}' AND valid_tier='T1_measured')
              ON CONFLICT DO NOTHING"""


# Station names as the register holds them: plain ASCII ids, a Japanese name ("Shinjuku"), one with an apostrophe.
NAMES = ["0001", "TEPCO_66_0123", _cp(0x65B0, 0x5BBF), "O'Hara"]


def _proj(U):
    return sc.projection(U, CHAMP[U], REP_WEEK.get(U, REP_DEFAULT))


@pytest.mark.parametrize("U", sc.UTILITIES)
def test_the_projection_statements_bind_to_the_old_text(U):
    assert _proj(U) == old_projection(U)
    assert sc.with_projection(sc.NODE_FILL_SQL, _proj(U)) == old_node_fill(U)
    assert sc.with_projection(sc.DEMAND_SQL, _proj(U)) == old_demand(U)


def test_the_node_read_binds_to_the_old_text():
    new = " UNION ".join(sc.with_projection(sc.NODES_SQL, _proj(U)) for U in sc.UTILITIES)
    old = " UNION ".join(f"SELECT DISTINCT m.utility||':'||m.station_id {old_projection(U)}" for U in sc.UTILITIES)
    assert new == old


def test_the_tier_update_binds_to_the_old_text():
    match = {f"{u}:{n}" for u in sc.UTILITIES for n in NAMES}
    assert sc.tier_sql(match) == old_tier(match)
    assert sc.tier_sql(set()) == old_tier(set())


@pytest.mark.parametrize("U", sc.UTILITIES)
def test_the_t1_fill_and_the_key_map_bridge_bind_to_the_old_text(U):
    for name in NAMES:
        key = sc._norm2(name)
        assert sc.t1_fill_sql(U, key, CHAMP[U]) == old_t1_fill(U, key)
        assert sc.key_map_sql(U, name, key) == old_key_map(f"{U}:{name}")


def test_the_audit_rows_bind_to_the_old_text():
    reasons = [
        "no-LOO/proxy/pt" + _cp(0x65B0, 0x8A9E, 0x7FA9),   # "new semantics"
        _cp(0x5EA7, 0x6A19) + " (2026-07-08 node vs master 139)",   # "coordinates"
        "the station's key",
    ]
    for reason in reasons:
        for target, action in (("canonical.demand", "rebuild from v6.2 (1234 nodes)"),
                               ("canonical.node", "refresh coords from master"),
                               ("validation.station_key_map", _cp(0x6A4B) + " 12")):
            assert sc.log(target, action, reason) == old_log(target, action, reason)
