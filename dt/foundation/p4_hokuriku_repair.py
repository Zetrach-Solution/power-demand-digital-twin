#!/usr/bin/env python3
"""P4: repair of HOKURIKU's foundation (the root fix for a double fault: level 0.81 and spatial corr 0.54).

Diagnosis confirmed (2026-07-17): the master had drifted from the roster. The mesh Voronoi allocation was built against
an older master (174 stations), and 27 stations the gold-standard roster added later (the core of Kanazawa city, such as
Kita-Kanazawa, Higashi-Kanazawa and Nishi-Kanazawa; sum 902 MW) were missing from the Voronoi. So (1) their capacity
dropped out of the estimate (level too low) and (2) the meshes they serve went to neighbouring stations (spatial error).
The coordinates are sound (median distance between same-named master and roster stations: 0.00 km).

The repair (a foundation fill of the same kind as TEPCO's 59 drifted stations; reversible, additions only):
  (1) add the 27 missing stations to substation_master (sid=RKFIX_*, from the gold-standard roster, provenance stated)
  (2) (moved, 2026-11-10, Zetrach-Solution/power-grid-dt-history#1240) HOKURIKU's allocation step is hokuriku_repair() in build_mesh_allocation_v2.py
  (3) check: regenerate p0 (the level table); later scripts re-measure the spatial corr and the blind monthly check.
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import pathlib
import sys

from dt import db as _db

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt.engine.estimate.v6_5 import norm2, qdf


def psql(sql):
    p = _db.psql(["-tAc", sql], capture_output=True)
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    return p.stdout.decode("utf-8", "replace").strip()


# ── 1) Add the stations missing from the master ──
print("=== 1) substation_master: adding missing stations ===", flush=True)
ms = qdf(
    "SELECT station_id, station_name FROM lab_data.substation_master WHERE utility='HOKURIKU'",
    ["sid", "snm"],
)
mkeys = {norm2(x) for x in ms.snm}
ros = qdf(
    """SELECT name, lat, lon FROM canonical.haihen_roster WHERE utility='HOKURIKU'""",
    ["nm", "lat", "lon"],
    ["lat", "lon"],
)
ros["key"] = ros.nm.map(norm2)
miss = ros[~ros.key.isin(mkeys) & ros.lat.notna()].drop_duplicates("key")
n_ins = 0
for i, r in enumerate(miss.itertuples()):
    # cjk-ok-begin: data   (the source value below is stored in the master table; kept byte-identical)
    psql(
        _db.bind(
            """INSERT INTO lab_data.substation_master
      (utility, station_id, station_name, node_type, lat, lon, is_active, source)
      VALUES ('HOKURIKU',%s,%s,'haihen',%s,%s,true,
              'roster_gold_repair_20260717(master-roster漂移補完·canonical.haihen_roster由来)')
      ON CONFLICT DO NOTHING""",
            [f"RKFIX_{i:03d}", r.nm, r.lat, r.lon],
        )
    )
    # cjk-ok-end
    n_ins += 1
print(f"  added {n_ins} stations (RKFIX_*)")

# ── 2) The allocation ──
# Step 2 of 2026-07-17 rebuilt HOKURIKU's rows of canonical.mesh_substation_allocation in place: nearest by kilometres over HOKURIKU's
# stations with norm2 duplicates removed. Since Zetrach-Solution/power-grid-dt-history#1240 (2026-11-10) that step is hokuriku_repair() in build_mesh_allocation_v2.py,
# bound to the rule that a mesh goes only to a station of its own area connected through the land grid. Done here, it would have
# undone the rule for HOKURIKU on every rebuild, and its effect lived only in the database. This script now adds the missing
# register stations (step 1) and writes nothing else.
print(
    "→ next: build_mesh_allocation_v2.py (it carries the HOKURIKU allocation step), then p0 (level table) → p1/p3"
)
