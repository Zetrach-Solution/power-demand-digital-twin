"""Hourly ranks of the stations of an area (pub.station_rank for the member set, pub_internal.station_rank_strict for the strict set).

The rule is the Validator's (PGDT_state/validator/pub_rank_finding_definitions_2026-10-22.md, sections 0 and 1):

- The value ranked is the station's estimated net flow at the hour, the stored float16 value read as float64, so anyone who reads the served series can reproduce every rank.
- Rank 1 is the lowest net flow in the area at that hour (the most reverse flow). Competition ranking: rank = 1 + the number of stations of the same set and area with a strictly
  smaller value at that hour; equal values share a rank and the next rank skips. No tie-break by key.
- A station with no finite value at an hour gets 0 at that hour (never served as a rank). Ranks start at 1.
- A station outside the set has no row, and is left out of every other station's rank. A rank is among the set's stations of the same area only.
- Both tables have rows for every area that has a station in the set: no area is left out for having few stations (the project lead, 2026-11-13: the public-data estimates are open
  data behind member login).

Each row holds one unsigned 16-bit value per hour of the fiscal year, little endian, hour 0 first (1 April 00:00 JST). The year's length is the series' own:
every series of a plan holds the same number of values, 24 x 365 or 24 x 366.
"""

import numpy as np

YEAR_LENGTHS = (24 * 365, 24 * 366)  # the hours of a fiscal year without and with 29 February


class RankStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def values_of(net_run):
    """The float16 run of a station as float64, one value per hour of a fiscal year (YEAR_LENGTHS)."""
    values = np.frombuffer(net_run, dtype="<f2").astype(np.float64)
    if values.shape[0] not in YEAR_LENGTHS:
        raise RankStop(
            f"stop: a series holds {values.shape[0]} values, not the hours of a fiscal year {YEAR_LENGTHS}"
        )
    return values


def competition_ranks(values):
    """uint16 (n, hours) competition ranks of the rows of `values` (float64, (n, hours)) among each other, hour by hour; 0 where the value is not finite."""
    values = np.asarray(values, dtype=np.float64)
    out = np.zeros(values.shape, dtype=np.uint16)
    for hour in range(values.shape[1]):
        column = values[:, hour]
        finite = np.isfinite(column)
        if finite.any():
            ordered = np.sort(column[finite])
            out[finite, hour] = 1 + np.searchsorted(ordered, column[finite], side="left")
    return out


def plan(stations):
    """Ranks for both tables.

    `stations`: [{key, area, member, strict, net}] where `net` is the station's float16 run (bytes), `member` and `strict` say which set the station belongs to
    (strict is a subset of member).
    Returns (member, strict, facts): {key: bytes of one uint16 per hour} for each table, in register-key byte order, and the counts: per area the member and strict
    station counts. Every station's run holds the same number of hours, those of one fiscal year; another stops."""
    keys = [s["key"] for s in stations]
    if len(set(keys)) != len(keys):
        raise RankStop("stop: a station key repeats")
    if any(s["strict"] and not s["member"] for s in stations):
        raise RankStop("stop: a station is in the strict set but not in the member set")
    lengths = {len(values_of(s["net"])) for s in stations if s["member"]}
    if len(lengths) > 1:
        raise RankStop(
            f"stop: the series hold different numbers of hours {sorted(lengths)}, not one fiscal year"
        )
    ordered = sorted(stations, key=lambda s: s["key"].encode("utf-8"))
    member, strict = {}, {}
    counts = {}
    for area in sorted({s["area"] for s in ordered}, key=lambda a: a.encode("utf-8")):
        in_area = [s for s in ordered if s["area"] == area]
        mem = [s for s in in_area if s["member"]]
        stc = [s for s in in_area if s["strict"]]
        counts[area] = {"member": len(mem), "strict": len(stc)}
        if mem:
            ranks = competition_ranks(np.stack([values_of(s["net"]) for s in mem]))
            member.update({s["key"]: ranks[i].astype("<u2").tobytes() for i, s in enumerate(mem)})
        if stc:
            ranks = competition_ranks(np.stack([values_of(s["net"]) for s in stc]))
            strict.update({s["key"]: ranks[i].astype("<u2").tobytes() for i, s in enumerate(stc)})
    return member, strict, {"areas": counts}
