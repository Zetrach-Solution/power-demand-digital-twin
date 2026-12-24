#!/usr/bin/env python3
"""The system's invariants (the contracts), checked in one run, so that a regression is caught early.

Why (modernisation review P2-7): the project had good contracts (T1=1279, 100% fill rate, zero drift), but they ran only when someone
  built the explorer. This file makes them a gate of their own.

Usage:
  python governance/check_contracts.py          # every contract (exit 1 on a failure)
  python governance/check_contracts.py --quiet  # failures only
  python governance/check_contracts.py --changed-from BASE   # fast tier: skip the database contracts the change since BASE cannot affect (governance/contract_scope.py)
Run it right after touching the data layer, before a commit and before building the explorer.
"""
import pathlib as _pl
import subprocess
import sys

# The argument guard comes before anything that waits for a slot or reads the database: an unknown flag (--help included) used to run every contract (three roles were bitten).
_USAGE = "usage: python governance/check_contracts.py [--quiet] [--skip-state] [--changed-from BASE]"
if any(a in ("-h", "--help") for a in sys.argv[1:]):
    print(_USAGE + "\n  --quiet            print only failures and the summary\n  --skip-state       cut the database-state contracts (what a pull request in CI does)\n"
          "  --changed-from BASE  cut the database contracts a change against BASE cannot affect\n"
          "With no flag: every contract, as the nightly run does.")
    sys.exit(0)
_args = sys.argv[1:]
_bad = [a for i, a in enumerate(_args) if a not in ("--quiet", "--skip-state", "--changed-from") and not (i > 0 and _args[i - 1] == "--changed-from")]
if _bad or (_args and _args[-1] == "--changed-from"):
    print(f"check_contracts: unknown or incomplete argument(s): {' '.join(_bad) or '--changed-from needs a value'}\n{_USAGE}", file=sys.stderr)
    sys.exit(2)
sys.path.insert(0, str(_pl.Path(__file__).resolve().parent.parent))
from dt.db import (
    client as _dbc,  # the role a session reads as: pgdt_platform, not the superuser (decision 0023)
)

# A cp932 console cannot encode the dashes and marks this prints, and the first
# check() died with UnicodeEncodeError unless PYTHONUTF8=1 was set (IWA-66).
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)     # a run that is killed leaves what it had printed, not nothing
# The contracts fast tier (governance/contract_scope.py): `--changed-from BASE` lists what the working tree changes against BASE and cuts the database contracts that change
# cannot affect, counting each as passed-by-skip so the contract count (C27) does not move. Anything it cannot read, and any change outside the safe places, runs every
# contract. The cut source is run in place of this file, so the lock below is taken once, by that run. No flag, no cut: the nightly run and a release check pass none.
# Contracts that check the database's state (contract_scope.STATE_CONTRACTS; none since C1, C33 and C34 became pgdt_verify's dbt tests, #1482) are not run for a pull request in CI: a code change does not change the database. They run in full
# whenever the database is written (verify.py, the slots) and in the daily 05:00 run of pgdt_verify. `--skip-state` asks for the
# same by hand, and a push run in Actions that gives the flag has the cut applied to what its merge brought (contract_scope.change_base). The gate and verify.py set
# PGDT_CONTRACTS_FULL=1, which wins over an inherited GITHUB_EVENT_NAME (contract_scope.state_off).
_ev = __import__("os").environ
sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))
import contract_scope as _cs0

_STATE_OFF = _cs0.state_off(sys.argv, _ev)
if ("--changed-from" in sys.argv or _STATE_OFF) and "_FAST_TIER" not in globals():
    sys.path.insert(0, str(_pl.Path(__file__).resolve().parent))
    import contract_scope as _cs
    _src = _pl.Path(__file__).read_text(encoding="utf-8")
    # The change is listed against --changed-from BASE or, without it, contract_scope.change_base (a pull request: its base branch; a push in Actions: the previous head).
    _skip, _why = _cs.run_plan(_src, sys.argv, _ev, _pl.Path(__file__).resolve().parent.parent)
    print(f"fast tier: {len(_skip)} contract(s) skipped ({_why})" + (": " + " ".join(_skip) if _skip else ""), flush=True)
    if _skip:
        _tier_ids = _cs.STATE_CONTRACTS if "database state" in _why else ()
        _tier_label = ("database state, not run for a merge to main that touches none of its inputs: it runs when the database is written and daily on main"
                       if _ev.get("GITHUB_EVENT_NAME") == "push" else "database state, not run on a pull request: it runs when the database is written and daily on main")
        exec(compile(_cs.cut(_src, _skip, state_ids=_tier_ids, state_label=_tier_label), __file__, "exec"), {"__name__": "__main__", "__file__": __file__, "_FAST_TIER": _skip})
        sys.exit(0)

# The container the contracts read: dt.db's one resolver (a frozen bundle names it or stops; a pgdt name is given as the name it
# carries today).
_DB_CONTAINER = _dbc.container()
_root = _pl.Path(__file__).resolve().parent.parent   # the repository root, read by C42


QUIET = "--quiet" in sys.argv
FAILS, PASSES = [], []
# Seconds each contract took: the time since the previous check() call, which is the work that contract did before it could answer. Recorded on every run, so the
# slow ones are known by measurement (the fast tier is chosen from this, not from a guess). Printed before the verdict, in the line format below, and written as JSON to
# $PGDT_CONTRACT_TIMINGS when that is set.
import time as _time

_T_LAST = _time.monotonic()
TIMES = []

_PGO = "-c max_parallel_workers_per_gather=0 -c default_transaction_read_only=on"   # the checks only read: the session says so, so a second run beside this one cannot write either

def q(sql, params=None):
    # values are bound by dt.db's own binding (psycopg's client-side adaptation), never formatted into the SQL (#345); a psycopg.sql composition is rendered
    sql = _dbc._statement(sql, params)
    # PGDT_CONTRACT_PGOPTIONS (unset: nothing changes) lets the gate add session options to the fixed ones (read-only is already one of them)
    _extra = __import__("os").environ.get("PGDT_CONTRACT_PGOPTIONS")
    if _dbc.dsn():
        # DT_DSN set (a runner that has no Docker access reaches the database over TCP): the same psql, through dt.db's DSN route, with the same session options
        p = _dbc.psql(["-tA","-F","|","-c",sql], options=_PGO + (" " + _extra if _extra else ""), capture_output=True)
    else:
        p = subprocess.run(["docker","exec","-e","PGOPTIONS=" + _PGO + (" " + _extra if _extra else ""),
                            "-i",_DB_CONTAINER,"psql","-U",_dbc.user(),"-d",_dbc.DEFAULT_DB,"-tA","-F","|","-c",sql],
                           capture_output=True)
    if p.returncode:
        raise RuntimeError(p.stderr.decode("utf-8","replace")[:300])
    return [l.split("|") for l in p.stdout.decode("utf-8","replace").strip().splitlines() if l]

def check(name, ok, detail=""):
    global _T_LAST
    _now = _time.monotonic()
    TIMES.append((name, round(_now - _T_LAST, 2)))
    _T_LAST = _now
    (PASSES if ok else FAILS).append((name, detail))
    if not QUIET or not ok:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))

print("=== System contracts ===")

# C14 ★The station-count ladder loses no station to an empty name key (DATA_CONTRACT §2). The ladder's order and decision layer = T1+T2+T3 are
#   dbt's test dbt/tests/contracts/c14_*.sql (#492); the empty keys stay here, judged in Python (governance/empty_keys.py).
# ★2026-09-12 (IWA-105): the ladder's first rung leaked without a word. norm2 turns a
#   name that is only a number (Tohoku publishes some stations that way), or only a
#   suffix it strips, into an empty key, and the engine drops the row: 56 Tohoku
#   substations never reached the estimate. Every empty key on a row the engine reads
#   must now be on the ratchet ledger governance/empty_key_ledger.txt; the faults it
#   must catch, and the ledger's pinned size, are in tests/unit/test_empty_keys.py (no database, so on every pull
#   request that touches the ledger). The row counts have floors here, so a query that reads nothing has to touch this file.
_EK_MIN_REGISTER = 6000     # register rows read (7,277 on 2026-09-12)
_EK_MIN_ROSTER = 6000       # roster rows with capacity (6,613 on 2026-09-12)
import empty_keys as _ek

# q() splits psql's lines on '|'; rejoined, each is the line psql printed, and empty_keys.parse() splits it.
_ek_found, _ek_nreg, _ek_nros = _ek.collect(lambda sql: ["|".join(r) for r in q(sql)])
_ek_ledger = _ek.read_ledger()
_ek_probs = _ek.problems(_ek_found, _ek_ledger)
if _ek_nreg < _EK_MIN_REGISTER or _ek_nros < _EK_MIN_ROSTER:
    _ek_probs.append(f"read {_ek_nreg} register and {_ek_nros} roster rows, under the floors "
                     f"{_EK_MIN_REGISTER}/{_EK_MIN_ROSTER}: the query read (almost) nothing")
check("C14 station-count ladder: no station dropped for an empty name key", not _ek_probs,
      f"empty keys {len(_ek_found)} of {_ek_nreg} register + {_ek_nros} roster rows, ledger "
      f"{len(_ek_ledger)}" + (f"; {len(_ek_probs)} problem(s): " + "; ".join(_ek_probs[:3])
                                                if _ek_probs else ", all on the ledger"))

# C42 Every 1 km mesh goes to a station of its own utility area connected to it through the land grid, or is recorded as unallocated (Zetrach-Solution/power-grid-dt-history#1240, 2026-11-10)
#   The builders gave each mesh to its nearest register station nationally, so the Daito islands (Okinawa's area, no register station) sat on Kyushu's Kikai,
#   about 300 km away, and the engine summed their households into Kikai's covariates. The rule and its check are dt/foundation/area_allocation.py; the
#   Validator's ruling of 2026-11-10 (Addenda 5 and 6) fixes the invariants. This contract reads the final tables, after every repair step, so no step
#   can put a crossing back. Its self-test plants nine faults (six in the tables, three in the PENDING state) and must see each fail. Two limits it states every run: inside a split prefecture the
#   border is the project's own (nearest station), with no public line to check it against; and connectivity is a statement about the 1 km grid.
#   Until the real rebuild writes canonical.mesh_allocation_unallocated (a release decision), it reports PENDING with today's crossings counted.
#   PENDING ends by a machine check (area_allocation.pending_problems): it fails if that rebuild is logged without the table, if the table
#   cannot be read, or if an estimate-* release tag whose tree carries C42 exists while it is PENDING; grid-* and data-platform-* tags carrying
#   it while PENDING are named in the line, not failed (PENDING_ENDS says why).
_C42 = "C42 every mesh is allocated within its own utility area and within reach, or recorded as unallocated"
from dt.foundation import area_allocation as _aa

_c42_st_ok, _c42_st = _aa.self_test()
try:
    _c42_served, _c42_status = _aa.served_label()
    _c42_label = f"{_aa.LABEL_STATEMENT} (status {_c42_status})"
except ValueError as _e:
    _c42_served, _c42_label = None, f"★the served-prefecture label is not the pinned one: {_e}"
if not _c42_st_ok or _c42_served is None:
    check(_C42, False, ("★the self-test does not bite: " + "; ".join(l for l in _c42_st if "FAILED" in l)) if not _c42_st_ok else _c42_label)
else:
    import pandas as _pd
    def _c42_frame(sql, cols):
        return _pd.DataFrame(q(sql), columns=cols)
    _c42_meshes = _c42_frame("""SELECT g.mesh_1km, coalesce(p.pref, '') FROM canonical.mesh_grid g
      LEFT JOIN (SELECT DISTINCT ON (mesh_1km) mesh_1km, left(municipality_code, 2) AS pref
                   FROM (SELECT left(mesh_code, 8) AS mesh_1km, municipality_code, sum(overlap_area_m2) AS a
                           FROM grid.crosswalk_municipality GROUP BY 1, 2) s
                  ORDER BY mesh_1km, a DESC, municipality_code) p ON p.mesh_1km = g.mesh_1km""", ["mesh_code", "pref"])
    _c42_meshes["pref"] = _c42_meshes.pref.replace("", None)
    _c42_stations = _c42_frame("""SELECT utility, station_id, ST_Y(geom), ST_X(geom) FROM lab_data.substation_master
      WHERE node_type = 'haihen' AND geom IS NOT NULL""", ["utility", "station_id", "lat", "lon"]).astype({"lat": float, "lon": float})
    _c42_alloc = _c42_frame("SELECT mesh_code, utility, station_id FROM canonical.mesh_substation_allocation", ["mesh_code", "utility", "station_id"])
    _c42_comp = _aa.components(_c42_meshes.mesh_code)
    _c42_n = sum(1 for l in _c42_st if "bites" in l)
    _c42_tags, _c42_named = [], []
    for _fam, _how in _aa.RELEASE_FAMILIES.items():
        for _t in subprocess.run(["git", "-C", str(_root), "tag", "-l", _fam], capture_output=True, text=True).stdout.split():
            _src = subprocess.run(["git", "-C", str(_root), "show", f"{_t}:governance/check_contracts.py"], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if _src.returncode == 0 and "# C42 " in _src.stdout:
                (_c42_tags if _how == "fail" else _c42_named).append(_t)
    _c42_logged = q("""SELECT count(*) FROM canonical.correction_log WHERE actor = 'build_mesh_allocation_v2.py'
      AND target = 'canonical.mesh_substation_allocation' AND action LIKE 'rebuilt within utility areas%'""")[0][0] != "0"
    _c42_limits = "inside a split prefecture the border is the project's own, with no public line to check it against; connectivity is a statement about the 1 km grid"
    _c42_exists = q("SELECT to_regclass('canonical.mesh_allocation_unallocated') IS NOT NULL")[0][0] == "t"
    _c42_un = None
    if _c42_exists:
        try:
            _c42_un = _c42_frame("SELECT mesh_code, reason, households, employees FROM canonical.mesh_allocation_unallocated",
                                 ["mesh_code", "reason", "households", "employees"]).astype({"households": float, "employees": float})
        except Exception:
            _c42_un = None
    _c42_pend = _aa.pending_problems(_c42_exists, _c42_logged, _c42_tags, residual_readable=_c42_un is not None)
    if _c42_pend:
        check(_C42, False, "★" + "; ".join(_c42_pend))
    elif _c42_exists:
        _c42_census = _c42_frame("""SELECT g.mesh_1km, coalesce(c.households, 0), coalesce(e.emp_total, 0) FROM canonical.mesh_grid g
          LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km = g.mesh_1km
          LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km = g.mesh_1km""", ["mesh_code", "households", "employees"]).astype({"households": "int64", "employees": "int64"})
        _c42_bad = _aa.check(_c42_alloc, _c42_un, _c42_meshes, _c42_stations, _c42_served, comp=_c42_comp, census=_c42_census)
        # Inside a split prefecture any utility of its set may take a mesh, so the area test is blind there (Addendum 8): the share is measured, not typed.
        _c42_split = _c42_meshes.pref.map(lambda p: isinstance(p, str) and len(_c42_served.get(p, ())) > 1)
        _c42_split_hh = _c42_census.set_index("mesh_code").households.reindex(_c42_meshes.mesh_code[_c42_split]).fillna(0).sum()
        check(_C42, not _c42_bad,
              ("★" + "; ".join(_c42_bad)) if _c42_bad else
              f"{len(_c42_alloc)} allocated, {len(_c42_un)} unallocated, every mesh of the grid once; census identities exact; self-test bites ({_c42_n} faults); "
              f"{_c42_label}; the area test is blind in the split prefectures: {int(_c42_split.sum())} meshes, {_c42_split_hh / _c42_census.households.sum():.1%} "
              f"of households; {_c42_limits}")
    else:
        _c42_now = _aa.check(_c42_alloc, _c42_alloc.iloc[:0].assign(reason=[]), _c42_meshes, _c42_stations, _c42_served, comp=_c42_comp)
        check(_C42, True, f"PENDING (counted with the passes until the runner has a PENDING line): {_aa.PENDING_ENDS}; "
              f"{_aa.pending_named(_c42_named)}; today's table: {'; '.join(_c42_now) or 'no fault'}; self-test bites ({_c42_n} faults); {_c42_label}")

# The count of the sections above is what README.md and CLAUDE.md state: contract C27, tests/unit/test_contracts_tiers.py (#492).
# end of contracts: the closing code below (timings, summary, exit status) is in no section, so no cut can blank it (contract_scope.END_MARKER)
_total = sum(s for _, s in TIMES)
print(f"\ntimings: {_total:.0f} s in {len(TIMES)} contracts; slowest: " + "; ".join(f"{n.split()[0]} {s:.0f} s" for n, s in sorted(TIMES, key=lambda x: -x[1])[:6]))
_tp = __import__("os").environ.get("PGDT_CONTRACT_TIMINGS")
if _tp:
    import json as _json
    _pl.Path(_tp).write_text(_json.dumps({"total_s": round(_total, 1), "contracts": [{"name": n, "seconds": s} for n, s in TIMES]}, ensure_ascii=False, indent=1), encoding="utf-8")
_skipped = sum(1 for n in PASSES if "skipped by the fast tier" in str(n))
print(f"\npassed {len(PASSES)} / failed {len(FAILS)}" + (f"   (of the passes, {_skipped} skipped by the fast tier: not run)" if _skipped else ""))
if FAILS:
    print("★contracts broken:")
    for n, d in FAILS: print(f"   - {n}: {d}")
    sys.exit(1)
print("every contract holds")
