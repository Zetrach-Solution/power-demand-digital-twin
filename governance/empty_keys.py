#!/usr/bin/env python3
"""Stations whose name norm2 turns into an empty key, where the engine would drop them (IWA-105).

`dt.core.naming.norm2` is the join key for the engine, the roster, the map and truth.
It strips leading digits and a list of suffixes, so a name that is only a number
(`4707`), or that is only a run of those suffixes (Nakama substation's name: the suffix
for "substation", then the one for "intermediate"), comes out empty. The engine drops
such a row without a word: `covariates()` and `roster_levels()` both keep `key != ""`.
On 2026-09-12 that kept 56 Tohoku distribution substations out of the estimate (Tohoku
publishes their names as numbers), spread their 357.8 MW of PV over the rest of the area,
and dropped Kyushu's Nakama substation (in Nakama city, Fukuoka), which is not an
"intermediate" one.

Whether to estimate them is a decision for the project lead and the professor: it
changes norm2 (methodology, charter §3) and moves the published station count. This
check only makes the drop loud.

The two sides are exactly what the engine reads, keyed by a stable id:
  register  lab_data.substation_master rows that covariates() reads (they are in
            canonical.mesh_substation_allocation), or that carry PV or capacity;
            key (utility, station_id); name coalesce(station_name, station_id)
  roster    canonical.haihen_roster rows with capacity; key (utility, national_id)

Every empty key must be listed in governance/empty_key_ledger.txt. The ledger is a
ratchet, like C21's: a row may leave it, never join it, and a listed row
that is gone or no longer empty fails until its line is deleted. Contract C14 runs
this and holds the row counts to floors written in check_contracts.py. The faults it
must catch, and the ledger's pinned size, are in tests/unit/test_empty_keys.py.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from dt.core.naming import norm2  # noqa: E402

LEDGER = ROOT / "governance" / "empty_key_ledger.txt"
SIDES = ("register", "roster")

# Each query returns one column, utility, name and id joined by tabs, and parse() splits
# it. So C14 (whose q() splits psql's output on '|') and this module's own command line
# read rows alike, and a '|' in a name cannot shift a field. The id is last so that a
# caller stripping its output cannot eat an empty name at the end of a line.
REGISTER_SQL = """SELECT m.utility || E'\\t' || coalesce(m.station_name, m.station_id) || E'\\t' || m.station_id
  FROM lab_data.substation_master m
 WHERE EXISTS (SELECT 1 FROM canonical.mesh_substation_allocation a
                WHERE a.utility = m.utility AND a.station_id = m.station_id)
    OR coalesce(m.opcap_mva, 0) > 0
    OR EXISTS (SELECT 1 FROM canonical.substation_pv p
                WHERE p.utility = m.utility AND p.station_id = m.station_id AND p.pv_total_kw > 0)"""

ROSTER_SQL = """SELECT utility || E'\\t' || coalesce(name, '') || E'\\t' || national_id::text
  FROM canonical.haihen_roster
 WHERE coalesce(equip_mw, 0) > 0 OR coalesce(opcap_mw, 0) > 0"""


def parse(line):
    """(utility, id, name) from one output line of REGISTER_SQL or ROSTER_SQL."""
    parts = line.split("\t")
    if len(parts) != 3:
        raise ValueError(f"expected utility, name and id separated by tabs, got {line!r}")
    utility, name, ident = parts
    return utility, ident, name


def read_ledger(path=LEDGER):
    """{(side, utility, id): name}; lines are side, utility, id, name, reason, tab-separated."""
    out = {}
    for n, line in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 5 or parts[0] not in SIDES or not parts[2] or not parts[4].strip():
            raise ValueError(f"{pathlib.Path(path).name}:{n}: want side, utility, id, name and a reason, "
                             f"tab-separated, side one of {SIDES}")
        key = (parts[0], parts[1], parts[2])
        if key in out:
            raise ValueError(f"{pathlib.Path(path).name}:{n}: {key} is listed twice")
        out[key] = parts[3]
    return out


def empty_keys(register_rows, roster_rows, norm=norm2):
    """{(side, utility, id): name} for every row whose name normalises to an empty key.

    register_rows: (utility, station_id, name); roster_rows: (utility, national_id, name).
    """
    found = {("register", u, i): n for u, i, n in register_rows if norm(n) == ""}
    found.update({("roster", u, i): n for u, i, n in roster_rows if norm(n) == ""})
    return found


def problems(found, ledger):
    """Sentences: empty keys not in the ledger, and ledger lines that no longer apply."""
    new = sorted(set(found) - set(ledger))
    stale = sorted(set(ledger) - set(found))
    return ([f"{s} {u} {i} ({found[(s, u, i)]!r}) normalises to an empty key and is not in the "
             f"ledger: it would be dropped silently" for s, u, i in new]
            + [f"the ledger lists {s} {u} {i} ({ledger[(s, u, i)]!r}), which is gone or no longer "
               f"normalises to empty: delete its line" for s, u, i in stale])


def collect(lines_of):
    """(empty keys, register rows read, roster rows read).

    `lines_of(sql)` returns psql's output lines for a one-column query, unsplit; parse()
    does the splitting, so every caller reads rows the same way.
    """
    reg = [parse(l) for l in lines_of(REGISTER_SQL)]
    ros = [parse(l) for l in lines_of(ROSTER_SQL)]
    return empty_keys(reg, ros), len(reg), len(ros)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    from dt import db as _db

    def _lines(sql):
        p = _db.psql(["-tA", "-c", sql], strict=True, capture_output=True)
        return [l for l in p.stdout.decode("utf-8").splitlines() if l]

    found, n_reg, n_ros = collect(_lines)
    probs = problems(found, read_ledger())
    print(f"{n_reg} register rows, {n_ros} roster rows with capacity; {len(found)} empty keys")
    for p in probs:
        print("  FAIL", p)
    sys.exit(1 if probs else 0)
