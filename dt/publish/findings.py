"""The findings of the publication database, built on one audience's set of stations: the opening finding, the peak finder and the share below zero by area.

The rules are the Validator's (PGDT_state/validator/pub_rank_finding_definitions_2026-10-22.md, sections 0 and 2) with the Lead's rulings of 2026-10-22. Nothing here is typed as a
result: the margin (`opening_finding_margin_pp`) and the `agreed` flags come in as arguments, read by the build from its named definitions. There is no minimum group size and no
capacity gate on the example station: the public-data estimates are open data behind member login (the project lead, 2026-11-13).

Conventions. The value is the station's net flow at the hour (MW, positive = load, negative = reverse flow): the stored float16 value as float64. A sum is float64, over the stations
in register-key byte order, rounded to 1 kW before any comparison. A value that is not finite at an hour is neither counted nor summed at that hour. An hour index is 0 to the year's hours less one (hour 0 =
1 April 00:00 JST). The year's length is the series' own: every series of a call holds the same number of values, 24 x 365 or 24 x 366. The same function builds the member body and the strict (internal) body: the caller gives it that audience's set of stations.
"""

from fractions import Fraction

import numpy as np

YEAR_LENGTHS = (24 * 365, 24 * 366)  # the hours of a fiscal year without and with 29 February
RULE_CODE_LOWEST = "lowest_total_net_flow"
STATION_RULE = "lowest_in_listed_areas"


class FindingStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def _check(margin_pp):
    if (
        not isinstance(margin_pp, (int, float))
        or isinstance(margin_pp, bool)
        or not 0 <= margin_pp <= 100
    ):
        raise FindingStop(
            f"stop: opening_finding_margin_pp must be a number from 0 to 100, not {margin_pp!r}"
        )


def matrix(entries):
    """(keys in byte order, float64 (n, hours)) of the entries' values. Each entry: {key, area, values}, `values` an array-like of the year's hours,
    the same number for every entry and one of YEAR_LENGTHS; no entry gives (0, 0)."""
    ordered = sorted(entries, key=lambda e: e["key"].encode("utf-8"))
    if len({e["key"] for e in ordered}) != len(ordered):
        raise FindingStop("stop: a station key repeats")
    rows = [np.asarray(e["values"], dtype=np.float64) for e in ordered]
    hours = rows[0].shape[0] if rows and rows[0].ndim == 1 else 0
    if rows and hours not in YEAR_LENGTHS:
        raise FindingStop(
            f"stop: {ordered[0]['key']} holds {rows[0].shape} values, not the hours of a fiscal year {YEAR_LENGTHS}"
        )
    out = np.empty((len(ordered), hours), dtype=np.float64)
    for i, (e, row) in enumerate(zip(ordered, rows, strict=True)):
        if row.shape != (hours,):
            raise FindingStop(
                f"stop: {e['key']} holds {row.shape} values, not {hours} as {ordered[0]['key']} does"
            )
        out[i] = row
    return ordered, out


def national_sums(values):
    """float64 (hours,) of the sums over the stations that are finite at the hour, rounded to 1 kW; NaN where no station is finite."""
    finite = np.isfinite(values)
    sums = np.round(np.where(finite, values, 0.0).sum(axis=0), 3)
    return np.where(finite.any(axis=0), sums, np.nan)


def _extreme(sums, lowest):
    if np.isnan(sums).all():
        return None
    hour = int(
        np.nanargmin(sums) if lowest else np.nanargmax(sums)
    )  # the first of equal sums: the earliest hour
    return hour, float(sums[hour])


def area_counts(ordered, area_order):
    """{area: number of stations of the set in it} for the areas of `area_order`; a station of an area the order does not know stops."""
    counts = {a: 0 for a in area_order}
    for e in ordered:
        if e["area"] not in counts:
            raise FindingStop(
                f"stop: {e['key']} is in area {e['area']!r}, which is not among the register's areas"
            )
        counts[e["area"]] += 1
    return counts


def opening_finding(entries, area_order, *, margin_pp, agreed, build_id):
    """The opening finding body on the stations in `entries` (one audience's set).

    Hour: the lowest national sum, earliest on a tie. Areas: those with a station finite at that hour whose share of stations below zero at that hour is within the margin of the leading share, in the
    register's area order. Station: the lowest net flow across all listed areas, the lower register key on a tie."""
    _check(margin_pp)
    ordered, values = matrix(entries)
    area_counts(ordered, area_order)  # its check alone: a station outside the areas stops here
    body = {
        "hour": None,
        "areas": [],
        "station": None,
        "rule_code": RULE_CODE_LOWEST,
        "station_rule": STATION_RULE,
        "eligible": len(ordered),
        "margin_pp": margin_pp,
        "build_id": build_id,
        "agreed": bool(agreed),
    }
    low = _extreme(national_sums(values), lowest=True) if len(ordered) else None
    if low is not None:
        hour = low[0]
        column = values[:, hour]
        body["hour"] = {"index": hour, "label_key": "opening.hourLabel"}
        shares = {}
        for area in area_order:
            idx = [i for i, e in enumerate(ordered) if e["area"] == area and np.isfinite(column[i])]
            if idx:
                shares[area] = Fraction(sum(1 for i in idx if column[i] < 0), len(idx))
        if shares:
            lead = max(shares.values())
            margin = Fraction(str(margin_pp)) / 100
            listed = [a for a in area_order if a in shares and lead - shares[a] <= margin]
            body["areas"] = [{"area": a, "share": float(shares[a])} for a in listed]
            candidates = sorted(
                (
                    (float(column[i]), e["key"].encode("utf-8"), i)
                    for i, e in enumerate(ordered)
                    if e["area"] in listed and np.isfinite(column[i])
                )
            )
            if candidates:
                value, _, i = candidates[0]
                body["station"] = {"key": ordered[i]["key"], "net_mw": value}
    return body


def peak_finder(entries, *, build_id):
    """The national hours of lowest and highest total net flow over the set (ties to the earliest hour) and their sums in MW to 1 kW, with the count of the set."""
    ordered, values = matrix(entries)
    sums = national_sums(values)  # no station: no hour, so neither extreme
    out = {"lowest": None, "highest": None, "eligible": len(ordered), "build_id": build_id}
    for name, lowest in (("lowest", True), ("highest", False)):
        found = _extreme(sums, lowest)
        if found is not None:
            out[name] = {"hour": found[0], "sum_mw": found[1]}
    return out


def share_below_zero(entries, area_order, *, register_count, agreed, build_id):
    """Per area and hour, the fraction of the set's stations with a finite value that are below zero (zero is not below zero). An hour at which none of the area's
    stations has a finite value has None. The fraction is not rounded. `register_count` is the register's station count, for the left-out line."""
    ordered, values = matrix(entries)
    counts = area_counts(ordered, area_order)
    areas = {}
    for area in area_order:
        if counts[area] == 0:
            areas[area] = [None] * values.shape[1]  # no station of the set in the area
            continue
        rows = values[[i for i, e in enumerate(ordered) if e["area"] == area]]
        finite = np.isfinite(rows)
        n, neg = finite.sum(axis=0), (finite & (rows < 0)).sum(axis=0)
        areas[area] = [
            None if n[h] == 0 else float(Fraction(int(neg[h]), int(n[h])))
            for h in range(values.shape[1])
        ]
    return {
        "areas": areas,
        "eligible": len(ordered),
        "left_out": register_count - len(ordered),
        "rule_agreed": bool(agreed),
        "build_id": build_id,
    }


def share_below_zero_range(entries, area_order, *, first_hour, last_hour):
    """Per area, the share of counted stations whose mean over the range is below zero: the Validator's range-mean rule (2026-11-06), which this function states.

    1. Hours: all of the range, `first_hour` to `last_hour` inclusive.
    2. Stations: a station counts only if it has a finite value in every hour of the range. One missing hour leaves it out of the numerator and the denominator. No threshold ("most of
       the hours") is invented.
    3. Below zero: the station's mean over the range, the sum of its hourly values divided by the number of hours, is below zero (a mean of exactly zero is not). This is not the share
       of a station's hours below zero, which is a different quantity with its own glossary term; the map in range mode colours each station by its range mean, and this share reads the
       same quantity.
    4. `n` is the number of counted stations of the area under rule 2. It can be smaller than the hour mode's n for the same area; the strip shows this n.
    5. An area with no counted station has no share (None) and the strip is not drawn for it.
    6. A range of one hour is the hour mode: the same stations (finite at that hour), so the same share as `share_below_zero` at that hour.

    Returns {area: {"n": counted stations, "share": the fraction (not rounded) or None}}; the share is never of hours."""
    ordered, values = matrix(entries)
    # no station: any hour of a year is a range of nobody
    hours = values.shape[1] if ordered else max(YEAR_LENGTHS)
    if (
        not (isinstance(first_hour, int) and isinstance(last_hour, int))
        or isinstance(first_hour, bool)
        or isinstance(last_hour, bool)
        or not 0 <= first_hour <= last_hour < hours
    ):
        raise FindingStop(
            f"stop: the range must be whole hours with 0 <= first <= last < {hours}, not {first_hour!r} to {last_hour!r}"
        )
    area_counts(ordered, area_order)
    window = values[:, first_hour : last_hour + 1]
    complete = np.isfinite(window).all(axis=1)
    means = np.where(complete, window.sum(axis=1) / window.shape[1], np.nan)
    out = {}
    for area in area_order:
        rows = [i for i, e in enumerate(ordered) if e["area"] == area and complete[i]]
        n = len(rows)
        below = sum(1 for i in rows if means[i] < 0)
        out[area] = {"n": n, "share": float(Fraction(below, n)) if n else None}
    return out
