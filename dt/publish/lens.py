"""The aggregation lenses of the publication database: net flow, PV and gross demand, hourly, per municipality and per prefecture (decision 0019: the base is allocated to any boundary).

Nothing here touches a database. `build` takes the register stations with their three checked series (dt/publish/station_series.plan), the allocation of each station to units (how many 1 km
meshes it holds in each unit and the two public weights of those meshes), and returns the frames, the coverage of every unit, the residual and the build definitions.

What a lens value is. Hourly values exist only per station. A unit's series is an ALLOCATION of the estimated station values, never a measurement and never a municipal statistic:
  * PV  of a unit = the sum over stations of (the station's PV series) x (the share of the station's PV weight that lies in the unit);
  * demand of a unit = the same with the demand weights;
  * net of a unit = demand minus PV (net flow is gross demand minus PV; the stored net series agrees with gross minus pv to float16 rounding).
The weights are public: PV is the FIT capacity per 1 km mesh (residential under 10 kW dasymetric by detached households, commercial from the geocoded FIT list), demand is households plus
employees per mesh (the 2020 population census and the economic census). Nothing from the owner's fitted pv1 tables, no sales or consumption statistic and no truth tunes a weight; the
lens is a presentation layer and its output is never an input of the engine. A station whose meshes carry none of a weight falls back to its mesh count for that variable (counted and
recorded), one rule for every area.

Every unit with a contributing station is hourly; the project lead decided on 2026-11-13 that the lens has no disclosure rule of its own (the Validator's rulings of that day on a grain
rule are superseded). A VARIABLE is blank (NaN at every hour) in a unit that has no weight of it on a station with a series: a unit with demand and no PV weight has no PV value, never a PV of
zero (a zero would read as "no PV here", which the lens cannot say), and net is blank when either input is. A unit with no contributing station at all is blank in every variable. Blank is
a gap, never a zero. The build records how many units are blank in each variable (lens_<lens>_blank_units_<variable>).

Coverage and the residual are what the lens states about what it leaves out, both as numbers of the build, never typed:
  * coverage of a unit, per weighted variable: the share of its allocated weight that lies on stations with a series. A unit under `COVERAGE_MIN_SHARE` is not drawn as a plain value;
  * the residual, one line for the whole lens: the stations with a series and no allocated mesh (their count and, per variable, their annual energy), and the allocated weight on stations
    with no series. The lens totals do not add up to the national sum on their own. The residual is never spread, named, per area or hourly. The build checks, per variable and hour, that the
    municipality totals plus the residual equal the station sums.
"""

import hashlib
import json

import numpy as np

from dt.core.fiscal_calendar import fiscal_year_hours
from dt.publish import lens_geometry

VARIABLES = ("net", "pv", "demand")
WEIGHTED = ("pv", "demand")  # the two variables that have weights; net is their difference
SERIES_FIELD = {"net": "net", "pv": "pv", "demand": "gross"}
LENSES = ("municipality", "prefecture")
# An ACCURACY display rule, not a disclosure rule (the project lead, 2026-11-13: the lens has no disclosure rule). A unit whose allocated weight lies mostly (under this share) on stations with no series
# is incomplete, so the page must say so instead of drawing it as a plain value. Whether such a unit is shown with an "incomplete" mark or left blank is the Validator's call on the claim; the number
# of units it touches is recorded with every build (lens_<lens>_under_coverage_min) so it is a stated choice, not a silent filter. It moves only by ruling.
COVERAGE_MIN_SHARE = 0.5


class LensStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def stop(msg):
    raise LensStop(f"stop: {msg}")


def shares(pairs, variable):
    """({station: {unit: share}}, fallback station count) for 'pv' or 'demand'. `pairs` is {station: {unit: (n_mesh, w_demand, w_pv)}}. The share of a unit is its part of the station's
    weight of that variable; a station whose weight is zero in every unit takes its mesh-count shares instead (counted)."""
    column = {"demand": 1, "pv": 2}[variable]
    out, fallback = {}, 0
    for station, units in pairs.items():
        total = sum(v[column] for v in units.values())
        if total > 0:
            out[station] = {u: v[column] / total for u, v in units.items() if v[column] > 0}
        else:
            fallback += 1
            n = sum(v[0] for v in units.values())
            out[station] = {u: v[0] / n for u, v in units.items() if v[0] > 0}
    return out, fallback


def accumulate(units, share, series_by_station, field, hours):
    """{unit: float64 hourly array} of sum over stations of share x the station's `field` series, for the units asked."""
    acc = {}
    for station, split in share.items():
        x = np.frombuffer(series_by_station[station][field], dtype="<f2").astype(np.float64)
        for unit, f in split.items():
            if unit in units:
                if unit not in acc:
                    acc[unit] = np.zeros(hours)
                acc[unit] += f * x
    return acc


def weight_by_unit(table, column):
    total = {}
    for units in table.values():
        for u, v in units.items():
            total[u] = total.get(u, 0.0) + v[column]
    return total


def build(stations, series, pairs, municipalities, prefecture_of, year, register=None):
    """The lens frames. `stations`: the register stations that have a series (their keys); `series`: {key: {"net", "gross", "pv": float16 bytes, one value per hour of the run's
    fiscal `year`}}; `pairs` {station: {municipality:
    (n_mesh, w_demand, w_pv)}} for EVERY allocated station (one with no series is counted in the coverage and carries no value); `municipalities`: the unit keys in column order;
    `prefecture_of` {municipality: prefecture code}; `register`: the published register keys (None: every allocated station is a register station). An allocated station whose key is not in the register
    is treated like one with no series (its weight is in the coverage and in the unserved weight share, never spread) but is NOT counted as an unserved station: the count of stations a reader
    sees stays on the register basis, and these are recorded apart as `lens_unregistered_*` (allocation basis, internal, read by no route). Returns {"municipality": {...}, "prefecture": {...}, "residual", "unserved", "definitions", "stats"}."""
    if type(year) is not int:
        stop(f"the run's fiscal year is not recorded ({year!r})")
    hours = fiscal_year_hours(year)
    stations = list(stations)
    if len(set(stations)) != len(stations) or any(s not in series for s in stations):
        stop("a station appears twice or has no series")
    if len(set(municipalities)) != len(municipalities):
        stop("a municipality appears twice")
    missing = sorted({u for units in pairs.values() for u in units} - set(municipalities))
    if missing:
        stop(f"{len(missing)} allocation units are not in the unit list, first {missing[0]!r}")
    if any(m not in prefecture_of for m in municipalities):
        stop("a municipality has no prefecture")
    all_pairs = pairs
    pairs = {
        s: units for s, units in all_pairs.items() if s in series
    }  # the stations that carry a value
    no_series = sorted(
        s for s in all_pairs if s not in series
    )  # allocated meshes, no series: their weight is in the coverage, never spread
    unregistered = [
        s for s in no_series if register is not None and s not in register
    ]  # not on the published basis: counted apart, never as a station of the register
    unreg_set = set(unregistered)
    unserved = [s for s in no_series if s not in unreg_set]
    share, fallback = {}, {}
    for v in WEIGHTED:
        share[v], fallback[v] = shares(pairs, v)
    members = set(municipalities)
    pv_m = accumulate(members, share["pv"], series, "pv", hours)
    dem_m = accumulate(members, share["demand"], series, "gross", hours)
    zero = np.zeros(hours)
    has_value = {u for u in municipalities if u in pv_m or u in dem_m}
    # a variable is present in a unit only where some station with a series carries weight of it there; net needs both (a blank input makes net blank)
    present_m = {
        "pv": {u for u in municipalities if u in pv_m},
        "demand": {u for u in municipalities if u in dem_m},
    }
    present_m["net"] = present_m["pv"] & present_m["demand"]

    def municipal_series(u):
        d, p = dem_m.get(u, zero), pv_m.get(u, zero)
        return {"demand": d, "pv": p, "net": d - p}

    prefectures = sorted(set(prefecture_of.values()))
    pref_series = {p: {v: np.zeros(hours) for v in VARIABLES} for p in prefectures}
    pref_has = set()
    for u in municipalities:
        s = municipal_series(u)
        for v in VARIABLES:
            pref_series[prefecture_of[u]][v] += s[
                v
            ]  # zero-filled: this is the sum the conservation check holds to the station sums
        if u in has_value:
            pref_has.add(prefecture_of[u])
    present_p = {v: {prefecture_of[u] for u in present_m[v]} for v in ("pv", "demand")}
    present_p["net"] = present_p["pv"] & present_p["demand"]

    def column(values, present):
        return values.astype("<f2") if present else np.full(hours, np.nan, dtype="<f2")

    out = {}
    for lens, units, present, present_v, source in (
        ("municipality", list(municipalities), has_value, present_m, municipal_series),
        ("prefecture", prefectures, pref_has, present_p, lambda p: pref_series[p]),
    ):
        frames, defs = {}, {}
        for v in VARIABLES:
            m = np.empty((hours, len(units)), dtype="<f2")
            for c, u in enumerate(units):
                m[:, c] = column(source(u)[v], u in present_v[v])
            defs[f"lens_{lens}_blank_units_{v}"] = (
                str(sum(1 for u in units if u not in present_v[v])),
                "units",
            )
            frame = np.ascontiguousarray(m).tobytes()
            frames[v] = frame
            defs[f"lens_{lens}_{v}_bytes"] = (str(len(frame)), "bytes")
            defs[f"lens_{lens}_{v}_sha256"] = (hashlib.sha256(frame).hexdigest(), "sha256")
        grain = ["hourly" if u in present else None for u in units]
        defs[f"lens_{lens}_units"] = (str(len(units)), "units")
        defs[f"lens_{lens}_hourly_units"] = (str(grain.count("hourly")), "units")
        defs[f"lens_{lens}_blank_units"] = (str(grain.count(None)), "units")
        out[lens] = {"units": units, "grain": grain, "frames": frames, "definitions": defs}

    # coverage: the share of each unit's allocated weight that lies on stations with a series, per weighted variable (None where the unit has no weight at all)
    for v, column_index in (("demand", 1), ("pv", 2)):
        whole, served = weight_by_unit(all_pairs, column_index), weight_by_unit(pairs, column_index)
        per_unit = [
            (round(served.get(u, 0.0) / whole[u], 4) if whole.get(u, 0.0) > 0 else None)
            for u in municipalities
        ]
        out["municipality"].setdefault("coverage", {})[v] = per_unit
        per_pref = []
        for p in prefectures:
            kids = [u for u in municipalities if prefecture_of[u] == p]
            w, sv = sum(whole.get(u, 0.0) for u in kids), sum(served.get(u, 0.0) for u in kids)
            per_pref.append(round(sv / w, 4) if w > 0 else None)
        out["prefecture"].setdefault("coverage", {})[v] = per_pref
    for lens in (
        LENSES
    ):  # what the coverage level touches, recorded so it is a stated choice and not a silent filter
        cov = out[lens]["coverage"]
        under = sum(
            1
            for d, p in zip(cov["demand"], cov["pv"], strict=False)
            if any(x is not None and x < COVERAGE_MIN_SHARE for x in (d, p))
        )
        out[lens]["definitions"][f"lens_{lens}_under_coverage_min"] = (str(under), "units")
    unserved_weight = {}
    for v, column_index in (("demand", 1), ("pv", 2)):
        whole = sum(x[column_index] for units in all_pairs.values() for x in units.values())
        left = sum(
            x[column_index] for st in no_series for x in all_pairs[st].values()
        )  # the unregistered stations' weight counts here too: it has no value either
        unserved_weight[v] = round(left / whole, 4) if whole > 0 else 0.0
    unregistered_weight = {}
    for v, column_index in (("demand", 1), ("pv", 2)):
        whole = sum(x[column_index] for units in all_pairs.values() for x in units.values())
        left = sum(x[column_index] for st in unregistered for x in all_pairs[st].values())
        unregistered_weight[v] = round(left / whole, 4) if whole > 0 else 0.0

    # the residual and the conservation check, per variable: municipality totals + the stations in no unit = the sum over every station
    residual_keys = [s for s in stations if s not in pairs]
    gross = {s: np.frombuffer(series[s]["gross"], dtype="<f2").astype(np.float64) for s in stations}
    pvs = {s: np.frombuffer(series[s]["pv"], dtype="<f2").astype(np.float64) for s in stations}
    station_value = {"demand": gross, "pv": pvs, "net": {s: gross[s] - pvs[s] for s in stations}}
    gaps, residual = {}, {}
    for v in VARIABLES:
        every = sum(station_value[v].values()) if stations else zero
        left = sum(station_value[v][s] for s in residual_keys) if residual_keys else zero
        total = sum(municipal_series(u)[v] for u in municipalities) if municipalities else zero
        gap = float(np.max(np.abs(total + left - every))) if stations else 0.0
        scale = float(np.max(np.abs(every))) if stations else 0.0
        if gap > 1e-6 * max(scale, 1.0):
            stop(
                f"the {v} municipality totals plus the residual differ from the station sums by {gap:.3g} MW at most: the allocation does not conserve"
            )
        gaps[v] = gap
        residual[v] = float(np.sum(left))  # MW x 1 h per hour, so MWh over the year
    definitions = {}
    for lens in LENSES:
        definitions.update(out[lens]["definitions"])
    definitions["lens_residual_stations"] = (str(len(residual_keys)), "stations")
    definitions["lens_unserved_stations"] = (str(len(unserved)), "stations")
    definitions["lens_unregistered_stations"] = (
        str(len(unregistered)),
        "stations, allocation basis, internal, not published",
    )
    definitions["lens_unregistered_meshes"] = (
        str(sum(x[0] for st in unregistered for x in all_pairs[st].values())),
        "meshes",
    )
    for v in VARIABLES:
        definitions[f"lens_residual_energy_mwh_{v}"] = (f"{residual[v]:.1f}", "MWh")
    for v in WEIGHTED:
        definitions[f"lens_unserved_weight_share_{v}"] = (f"{unserved_weight[v]:.4f}", "share")
        definitions[f"lens_unregistered_weight_share_{v}"] = (
            f"{unregistered_weight[v]:.4f}",
            "share",
        )
        definitions[f"lens_weight_fallback_stations_{v}"] = (str(fallback[v]), "stations")
    definitions["lens_coverage_min_share"] = (f"{COVERAGE_MIN_SHARE:g}", "share")
    return {
        **out,
        "unserved": {"stations": unserved, "weight_share": unserved_weight},
        "unregistered": {"stations": unregistered, "weight_share": unregistered_weight},
        "residual": {"stations": len(residual_keys), "energy_mwh": residual},
        "definitions": definitions,
        "stats": {
            "fallback": fallback,
            "conservation_gap_mw": gaps,
            "residual_keys": residual_keys,
        },
    }


def definition_names():
    """Every build definition a lens build records, for the loader's rollback and the readiness list."""
    names = []
    for lens in LENSES:
        names += [
            f"lens_{lens}_{c}"
            for c in ("units", "hourly_units", "blank_units", "under_coverage_min")
        ]
        for v in VARIABLES:
            names += [
                f"lens_{lens}_{v}_bytes",
                f"lens_{lens}_{v}_sha256",
                f"lens_{lens}_blank_units_{v}",
            ]
    names += ["lens_residual_stations", "lens_unserved_stations"] + [
        f"lens_residual_energy_mwh_{v}" for v in VARIABLES
    ]
    names += ["lens_unregistered_stations", "lens_unregistered_meshes"] + [
        f"lens_unregistered_weight_share_{v}" for v in WEIGHTED
    ]
    names += (
        [f"lens_unserved_weight_share_{v}" for v in WEIGHTED]
        + [f"lens_weight_fallback_stations_{v}" for v in WEIGHTED]
        + ["lens_coverage_min_share"]
    )
    return tuple(names)


def prepare(inputs, geometry, series_rows, register, year):
    """The whole lens build of a run as data, without a database: {"units": [row], "frames": {(lens, variable): bytes}, "definitions": {name: (value, unit)}, "report": {...}}.
    `inputs` and `geometry` are the parsed files of dt/publish/lens_inputs.py, `series_rows` [{"key", "net", "gross", "pv"}] of the stations with a series, `register` the set of
    register station keys, `year` the run's recorded fiscal year. dbt's stg_pub__lens (dbt/models/pub_build/) applies it to the run's served roster and series, and adds
    lens_inputs_sha256."""
    keys = {r["key"] for r in series_rows}
    series = {r["key"]: {"net": r["net"], "gross": r["gross"], "pv": r["pv"]} for r in series_rows}
    # An allocated station whose key is not a register key (the allocation is on the grid crosswalk's basis, not the published one) is not a reason to stop: it carries no series, its weight lowers
    # the coverage of its units and counts in the unserved weight share, and build records it apart (lens_unregistered_*, internal, read by no route). The Lead's ruling, 2026-11-14.
    pairs = {}
    for station, unit, n, w_demand, w_pv in inputs["pairs"]:
        pairs.setdefault(station, {})[unit] = (n, w_demand, w_pv)
    municipalities = [u["key"] for u in inputs["units"]]
    prefecture_of = {u["key"]: u["pref_code"] for u in inputs["units"]}
    built = build(
        sorted(keys), series, pairs, municipalities, prefecture_of, year, register=register
    )
    shapes, report = lens_geometry.build(geometry["municipality"], municipalities)
    pref_codes = built["prefecture"]["units"]
    pref_names = {p["code"]: p["name_ja"] for p in inputs["prefectures"]}
    if set(pref_codes) - set(pref_names):
        stop("a prefecture code has no name in the inputs")
    pref_shapes, pref_report = lens_geometry.build(
        {k: v for k, v in geometry["prefecture"].items() if k in pref_codes}, pref_codes
    )
    rows = []
    name_of = {u["key"]: u["name_ja"] for u in inputs["units"]}
    for i, u in enumerate(municipalities):
        rows.append(
            {
                "lens": "municipality",
                "unit_index": i,
                "unit_key": u,
                "name_ja": name_of[u],
                "parent": prefecture_of[u],
                "grain": built["municipality"]["grain"][i],
                "coverage_demand": built["municipality"]["coverage"]["demand"][i],
                "coverage_pv": built["municipality"]["coverage"]["pv"][i],
                "centre_lon": (shapes[u]["centre"] or [None, None])[0],
                "centre_lat": (shapes[u]["centre"] or [None, None])[1],
                "geometry": json.dumps(shapes[u]["geometry"], separators=(",", ":"))
                if shapes[u]["geometry"]
                else None,
            }
        )
    for i, p in enumerate(pref_codes):
        rows.append(
            {
                "lens": "prefecture",
                "unit_index": i,
                "unit_key": p,
                "name_ja": pref_names[p],
                "parent": None,
                "grain": built["prefecture"]["grain"][i],
                "coverage_demand": built["prefecture"]["coverage"]["demand"][i],
                "coverage_pv": built["prefecture"]["coverage"]["pv"][i],
                "centre_lon": (pref_shapes[p]["centre"] or [None, None])[0],
                "centre_lat": (pref_shapes[p]["centre"] or [None, None])[1],
                "geometry": json.dumps(pref_shapes[p]["geometry"], separators=(",", ":"))
                if pref_shapes[p]["geometry"]
                else None,
            }
        )
    frames = {(name, v): built[name]["frames"][v] for name in LENSES for v in VARIABLES}
    definitions = dict(built["definitions"])
    definitions["lens_municipality_polygons"] = (str(report["with_polygon"]), "units")
    definitions["lens_municipality_polygon_vertices"] = (str(report["vertices_total"]), "vertices")
    definitions["lens_prefecture_polygons"] = (str(pref_report["with_polygon"]), "units")
    if set(definitions) | {"lens_inputs_sha256"} != set(run_definition_names()):
        stop("the build's definitions are not the names the build record's rollback removes")
    return {
        "units": rows,
        "frames": frames,
        "definitions": definitions,
        "report": {
            "stats": built["stats"],
            "municipality_geometry": report,
            "prefecture_geometry": pref_report,
            "residual": built["residual"],
            "unserved": built["unserved"],
            "unregistered": built["unregistered"],
        },
    }


def run_definition_names():
    """Every build definition a run's lens records: build's, the polygon counts of prepare, and the inputs file's sha256."""
    return tuple(definition_names()) + (
        "lens_municipality_polygons",
        "lens_municipality_polygon_vertices",
        "lens_prefecture_polygons",
        "lens_inputs_sha256",
    )
