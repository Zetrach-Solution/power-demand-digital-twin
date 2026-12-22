"""Indicative headroom of one substation, from the Validator's ruling (PGDT_state/validator/headroom_ruling_2026-10-22.md, sections 1 to 7 and the addendum of the same day).

The written rule is the authority; the Product Engineer's emitter (web/src/data/fixture.ts `headroomOf`) is one implementation of it, and where the two differ the ruling decides.

- Load headroom(h) = C - net(h); reverse-flow headroom(h) = C + net(h), net below zero being export. No allowance factor, no calibration factor. C is the register's operating capacity (`opcap_mva`, read as MW; addendum G) and is positive; a substation with no capacity, or a capacity of 0, has no value (section 4, item 1).
- Load headroom exists on layer z1 only (section 3); reverse-flow headroom on z1, z1s and z2. Who carries a value at all is `eligibility` (section 4 and addendum A): own series, not
  a covariate-less fallback (addendum of 2026-10-23), not flagged for total demand below zero in any FY2024 hour, a capacity; tier T1 is not excluded.
- The map value `reached90` is the headroom reached or exceeded in at least 90 percent of the hours (the 10th percentile of the hours, section 6), floored at zero. A value below zero
  is shown as 0 and counted (`hours_above`), and the substation is marked "estimated flow exceeds registered capacity" (`exceeds_capacity`, reading (a): the 90-percent value itself is
  below zero). The median, the count of hours above capacity, the sorted-hours duration curve and the lowest single hour are the only other statistics: there is no maximum and
  nothing that ranks substations by merit.
- The basis marker is two-valued: "built on a published flow" for z1 and z1s, "model estimate" for z2 (section 5). Decision 0038 lets a signed-in member see it; the engine layer (z1, z1s, z2) stays internal, and a member build still carries the caveat (addendum B).

All arithmetic is explicit about its precision: the headroom series is rounded to float32 once (the series the build serves are float16 and read as float32), and every statistic comes
from that float32 series.

The plan of a base case's rows is here too (`plan_rows`): from the roster, the stations' float16 net series and the long-feeder flags, the rows of pub.station_headroom,
pub.headroom_load and pub.headroom_flags for every station. The loader (db/pub/load_headroom.py) and the scenario job's Iceberg table (`pddt_scenarios.lake`, decision 0081 point 7)
both take their rows from it. `base_case_main` is that job's step: the DAG scenario_run, given a published build as `base_run` (tier 1), plans the
build's rows from what pgdt_pub holds of it and writes them to scenario.base_case_headroom, while the loader still fills pgdt_pub (parallel run).
"""

import argparse
import math
import re
import sys

import numpy as np

HOURS = 8760
SHARE_OF_HOURS_PCT = 90  # the map value is reached or exceeded in at least this share of the hours (section 6); docs/key_numbers.json quotes it
REACHED_INDEX = (
    HOURS * (100 - SHARE_OF_HOURS_PCT) // 100
)  # 876: the position of that value in the sorted hours, in whole-number arithmetic so no float rounding can move it
KINDS = ("load", "reverse")
LAYERS = ("z1", "z1s", "z2")
BASIS = {
    "z1": "built on a published flow",
    "z1s": "built on a published flow",
    "z2": "model estimate",
}
# the reason codes pub.headroom_flags allows, in the order a station is tested against them (section 4)
NO_CAPACITY, SERIES_SHARED, NO_COVARIATES, NEGATIVE_DEMAND, NO_PUBLISHED_FLOW = (
    "no-capacity",
    "series-shared",
    "no-covariates",
    "negative-demand",
    "no-published-flow",
)


def has_capacity(capacity):
    return capacity is not None and math.isfinite(float(capacity)) and float(capacity) > 0


def eligibility(capacity, layer, series_own, neg_gross, series_fallback=False):
    """{'reverse': bool, 'load': bool, 'reasons': {'reverse': code or None, 'load': code or None}} for one substation.
    The first test that fails gives the reason: no capacity, series not its own (shared or not available), a covariate-less fallback series (layer z2, no mesh allocation and no PV in any
    hour: the Validator's ruling of 2026-10-23, addendum section 3), flagged for total demand below zero; for load headroom only, a layer other than z1 ('no-published-flow')."""
    if layer not in LAYERS:
        raise ValueError(f"layer must be one of {LAYERS}, not {layer!r}")
    common = (
        NO_CAPACITY
        if not has_capacity(capacity)
        else SERIES_SHARED
        if not series_own
        else NO_COVARIATES
        if series_fallback
        else NEGATIVE_DEMAND
        if neg_gross
        else None
    )
    load_reason = common or (NO_PUBLISHED_FLOW if layer != "z1" else None)
    return {
        "reverse": common is None,
        "load": load_reason is None,
        "reasons": {"reverse": common, "load": load_reason},
    }


def counts(stations):
    """The build's own counts, for checking against the ruling's (4,046 with a reverse value, 924 of them with a load value, by layer 924 z1, 569 z1s and 2,553 z2, on the recorded data
    after the ruling of 2026-10-23):
    {'stations', 'own_series', 'flagged', 'no_covariates', 'reverse', 'load', 'by_layer': {layer: reverse count}}. `stations`: iterable of {capacity, layer, series_own, neg_gross} and,
    for the covariate-less fallback, series_fallback (absent means false). `no_covariates` counts the stations whose reverse reason is no-covariates, among them those that are also
    flagged for negative demand (50 on the recorded data, 46 of them without the flag)."""
    out = {
        "stations": 0,
        "own_series": 0,
        "flagged": 0,
        "no_covariates": 0,
        "reverse": 0,
        "load": 0,
        "by_layer": {layer: 0 for layer in LAYERS},
    }
    for s in stations:
        e = eligibility(
            s["capacity"],
            s["layer"],
            s["series_own"],
            s["neg_gross"],
            s.get("series_fallback", False),
        )
        out["stations"] += 1
        out["own_series"] += bool(s["series_own"])
        out["flagged"] += bool(s["series_own"] and s["neg_gross"])
        out["no_covariates"] += e["reasons"]["reverse"] == NO_COVARIATES
        out["reverse"] += e["reverse"]
        out["load"] += e["load"]
        if e["reverse"]:
            out["by_layer"][s["layer"]] += 1
    return out


def headroom_of(capacity, layer, net, kind):
    """None where the kind does not exist (no capacity, or load headroom outside z1); else a dict:
    reached90, exceeds_capacity, median, hours_above, lowest_hour, lowest_value and duration (float32, HOURS values, highest to lowest, floored at zero), and the basis marker.
    `net` is the substation's 8,760 hourly net flow in MW. This does not test the eligibility of the series (own, not flagged): `eligibility` does, and the caller applies it."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
    if layer not in LAYERS:
        raise ValueError(f"layer must be one of {LAYERS}, not {layer!r}")
    if not has_capacity(capacity) or (kind == "load" and layer != "z1"):
        return None
    flow = np.asarray(net, dtype=np.float32)
    if flow.shape != (HOURS,):
        raise ValueError(f"net must hold {HOURS} hourly values, not shape {flow.shape}")
    if not np.isfinite(flow).all():
        raise ValueError("net must be finite")
    c = np.float64(capacity)
    wide = flow.astype(np.float64)
    raw = ((c - wide) if kind == "load" else (c + wide)).astype(
        np.float32
    )  # one rounding to float32
    ordered = np.sort(raw)
    reached = float(
        ordered[REACHED_INDEX]
    )  # the value that at least 90 percent of the hours reach or exceed
    lowest_hour = int(np.argmin(raw))  # the first of the lowest hours
    return {
        "reached90": max(0.0, reached),
        "exceeds_capacity": reached < 0,
        "median": max(0.0, float(ordered[math.floor(HOURS / 2)])),
        "hours_above": int(np.count_nonzero(raw < 0)),
        "lowest_hour": lowest_hour,
        "lowest_value": max(0.0, float(raw[lowest_hour])),
        "duration": np.maximum(ordered, np.float32(0))[::-1].copy(),
        "basis": BASIS[layer],
    }


def hourly(capacity, net, kind):
    """The station's headroom for every hour, floored at zero: float32, HOURS values, in the order of `net` (not sorted). The same arithmetic as `headroom_of`: the series is
    rounded to float32 once, from float64. The caller has already decided that the kind exists for the station (`eligibility`); this does not."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, not {kind!r}")
    if not has_capacity(capacity):
        raise ValueError("a headroom series needs a capacity")
    flow = np.asarray(net, dtype=np.float32)
    if flow.shape != (HOURS,) or not np.isfinite(flow).all():
        raise ValueError(f"net must hold {HOURS} finite hourly values, not shape {flow.shape}")
    c, wide = np.float64(capacity), flow.astype(np.float64)
    raw = ((c - wide) if kind == "load" else (c + wide)).astype(np.float32)
    return np.maximum(raw, np.float32(0))


def build(capacity, layer, series_own, neg_gross, net, kind, series_fallback=False):
    """(record or None, reason or None) for one substation and kind: the eligibility first, then the statistics. A substation that is not eligible gets no record and the
    reason code of the first test it failed."""
    e = eligibility(capacity, layer, series_own, neg_gross, series_fallback)
    if not e[kind]:
        return None, e["reasons"][kind]
    return headroom_of(capacity, layer, net, kind), None


# ---- the plan of a base case's rows: the three tables' columns and one row set per station -------------------------------------------------------
PUB_COLUMNS = (
    "station_key",
    "kind",
    "operating_capacity_mw",
    "operating_capacity_source",
    "reached90",
    "exceeds_capacity",
    "long_feeder_likely",
    "median",
    "hours_above",
    "lowest_hour",
    "lowest_value",
    "duration_curve",
    "member_reason",
    "as_of",
    "claim_id",
)
LOAD_COLUMNS = tuple(c for c in PUB_COLUMNS if c not in ("kind", "member_reason"))
FLAG_COLUMNS = ("station_key", "kind", "basis", "reason")
MEMBER_REASONS = {
    SERIES_SHARED: "noOwnSeries",
    NO_COVARIATES: "noOwnSeries",
    NEGATIVE_DEMAND: "negativeDemand",
}  # no-covariates: the series is not one the station can stand behind


class HeadroomStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def series_is_own(row):
    """Whether the station's series is its own. The one place this is decided: today the tier file's state ('own', carried by the roster as series_basis); a rule that also excludes a
    series byte-identical to another station's would be added here and nowhere else (pending the Validator's ruling on the byte-identical series of 2026-10-23)."""
    return row["series_basis"] == "own"


def station_facts(row):
    """The headroom inputs of a roster row: the series is the station's own as `series_is_own` says; the fallback is the roster's reason no-covariates; the negative-demand flag is what
    the member filter dropped from an own series, the fallback aside."""
    own = series_is_own(row)
    fallback = own and row["ineligible_reason"] == "no-covariates"
    # the roster keeps one reason per station, so a fallback station that also has a negative hour shows only as a fallback (4 of the 50 on the recorded data): the reason order
    # of the ruling puts no-covariates first, so what is stored is the same either way; only the loader's own flagged count differs from the build's
    return {
        "series_own": own,
        "series_fallback": fallback,
        "neg_gross": own and not fallback and not row["member"],
    }


def plan_rows(roster, nets, long_feeder, as_of, claim_id):
    """{key: {'pub': row, 'load': row or None, 'flags': [two rows]}} for every roster station, and the counts. `nets`: key -> float16 run of bytes."""
    out, none_without_reason = {}, []
    inputs = []
    for r in sorted(roster, key=lambda r: r["key"].encode("utf-8")):
        if r["layer"] not in LAYERS:
            raise HeadroomStop(f"stop: {r['key']} has layer {r['layer']!r}, not one of {LAYERS}")
        facts = station_facts(r)
        inputs.append({"capacity": r["operating_capacity_mw"], "layer": r["layer"], **facts})
        e = eligibility(
            r["operating_capacity_mw"],
            r["layer"],
            facts["series_own"],
            facts["neg_gross"],
            facts["series_fallback"],
        )
        if e["reverse"] != r["reverse_eligible"] or e["load"] != r["load_eligible"]:
            raise HeadroomStop(
                f"stop: headroom.eligibility() says reverse {e['reverse']}, load {e['load']} for {r['key']} and the roster holds reverse {r['reverse_eligible']}, load {r['load_eligible']}"
            )
        base = {
            "station_key": r["key"],
            "operating_capacity_mw": r["operating_capacity_mw"],
            "operating_capacity_source": r["operating_capacity_source"],
            "long_feeder_likely": long_feeder[r["key"]],
            "as_of": as_of,
            "claim_id": claim_id,
        }
        rows = {}
        for kind in KINDS:
            net = (
                np.frombuffer(nets[r["key"]], dtype="<f2").astype(np.float32)
                if r["key"] in nets and e[kind]
                else None
            )
            record, reason = build(
                r["operating_capacity_mw"],
                r["layer"],
                facts["series_own"],
                facts["neg_gross"],
                net,
                kind,
                facts["series_fallback"],
            )
            rows[kind] = (record, reason)
        record, reason = rows["reverse"]
        member_reason = None if record is not None else (MEMBER_REASONS.get(reason))
        if record is None and member_reason is None:
            none_without_reason.append(r["key"])
        pub = {**base, "kind": "reverse", "member_reason": member_reason, **value_columns(record)}
        load_record = rows["load"][0]
        load = {**base, **value_columns(load_record)} if load_record is not None else None
        flags = [
            {
                "station_key": r["key"],
                "kind": kind,
                "basis": BASIS[r["layer"]],
                "reason": rows[kind][1],
            }
            for kind in KINDS
        ]
        out[r["key"]] = {"pub": pub, "load": load, "flags": flags}
    return out, counts(inputs), none_without_reason


def value_columns(record):
    if record is None:
        return {
            "reached90": None,
            "exceeds_capacity": None,
            "median": None,
            "hours_above": None,
            "lowest_hour": None,
            "lowest_value": None,
            "duration_curve": None,
        }
    return {
        "reached90": record["reached90"],
        "exceeds_capacity": record["exceeds_capacity"],
        "median": record["median"],
        "hours_above": record["hours_above"],
        "lowest_hour": record["lowest_hour"],
        "lowest_value": record["lowest_value"],
        "duration_curve": np.asarray(record["duration"], dtype="<f2").tobytes(),
    }


# ---- the map's colour scale -------------------------------------------------------------------------------------------------------------------
MAP_SCALE_NAME, GRIDLINES_NAME = "headroom_map_scale_mw", "headroom_gridlines_mw"
GRIDLINE_FRACTIONS = (0.25, 0.5, 0.75, 1.0)


def map_scale_mw(values):
    """The fixed top of the map's colour scale, a build value (the Lead's rulings of 2026-10-28): the largest reached90 over the REVERSE kind, rounded UP to a whole MW. It is served
    to members with the reverse map, so a load value, which is internal, never sets it. Computed from the loaded rows on every run and never typed. The rule lives here and nowhere
    else, so changing it is one edit. Stops when no station has a positive value."""
    finite = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    scale = math.ceil(max(finite)) if finite else 0
    if scale <= 0:
        raise ValueError("the map's scale needs at least one station with a positive reached90")
    return scale


def gridlines_mw(scale):
    """Quarters of the scale: 0.25, 0.5, 0.75 and 1.0 times it."""
    return [f * scale for f in GRIDLINE_FRACTIONS]


def map_definitions(reverse_values, load_values=()):
    """[(name, value, unit)] for metadata.build_definition: the scale and its gridlines (comma-separated, the form dt/api/store.py reads), from the stations' reached90. Stops, and
    records nothing, when a load value is above the scale: load never moves a member-visible number, and an internal value off the ramp is not left unnoticed (a scale per kind is
    a later, separate question)."""
    scale = map_scale_mw(reverse_values)
    load_top = max(
        (float(v) for v in load_values if v is not None and math.isfinite(float(v))), default=0.0
    )
    if load_top > scale:
        raise ValueError(
            f"a load reached90 of {load_top:g} MW is above the map's scale of {scale} MW (set by the reverse kind): the scale does not cover the load side"
        )
    return [
        (MAP_SCALE_NAME, f"{scale:d}", "MW"),
        (GRIDLINES_NAME, ",".join(f"{g:g}" for g in gridlines_mw(scale)), "MW"),
    ]


def map_values(plan):
    """(reverse, load): the reached90 of every station of the plan, by kind. The scale comes from the first; the second is checked against it (map_definitions)."""
    return [e["pub"]["reached90"] for e in plan.values()], [
        e["load"]["reached90"] for e in plan.values() if e["load"] is not None
    ]


# ---- the base case's headroom of a published build: tier 1 of the DAG scenario_run (decision 0081 point 7) ------------------------------------
# The named build definitions the plan reads (metadata.build_definition), and the form of a published build's run id.
DEFINITIONS = (
    "long_feeder_radius_km",
    "long_feeder_flagged",
    "headroom_claim_id",
    "headroom_claim",
)
BASE_RUN = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def definitions(got):
    """{threshold, flagged, claim_id} from the run's named build definitions, {name: value text}. Stops on one missing, not a number, or empty."""
    missing = [n for n in DEFINITIONS if n not in got]
    if missing:
        raise HeadroomStop(
            f"stop: the run records no {', '.join(missing)}: named build definitions, load the build record first"
        )
    try:
        threshold, flagged = float(got["long_feeder_radius_km"]), int(got["long_feeder_flagged"])
    except ValueError as e:
        raise HeadroomStop(f"stop: a build definition is not a number: {e}") from None
    if not got["headroom_claim_id"].strip() or not got["headroom_claim"].strip() or threshold <= 0:
        raise HeadroomStop(
            "stop: headroom_claim_id and headroom_claim must be text and long_feeder_radius_km positive"
        )
    return {
        "threshold": threshold,
        "flagged": flagged,
        "claim_id": got["headroom_claim_id"].strip(),
    }


def long_feeder_flags(roster, threshold, flagged):
    """{key: bool}, radius_km >= the build's long_feeder_radius_km, for every roster station. Stops on a station with no radius (a roster loaded before the radius) or with
    a radius that is not finite or is below 0, and on a flagged count other than the build's long_feeder_flagged."""
    for r in roster:
        if r["radius_km"] is None:
            raise HeadroomStop(
                f"stop: {r['key']} has no radius: the roster of this run was loaded before the radius: load it again from the current station_roster_input.sql"
            )
        if not np.isfinite(r["radius_km"]) or r["radius_km"] < 0:
            raise HeadroomStop(f"stop: the roster has radius {r['radius_km']!r} for {r['key']!r}")
    flags = {r["key"]: r["radius_km"] >= threshold for r in roster}
    if sum(flags.values()) != flagged:
        raise HeadroomStop(
            f"stop: the roster's radii flag {sum(flags.values())} stations at {threshold:g} km and the build records long_feeder_flagged = {flagged}"
        )
    return flags


def plan_base_case(inputs):
    """(plan, counts) of a published build from its inputs (`pddt_scenarios.pub_source.PubBaseCaseSource.headroom_inputs`), refusing as
    db/pub/load_headroom.py does: a missing or malformed definition, a roster with no station, a radius missing or other than the build's
    flagged count, a member station that is reverse-eligible and has no series, a roster the rule disagrees with (plan_rows), a station with no
    value and no member reason, and rows whose map scale cannot be derived or does not cover the load side (map_definitions)."""
    d = definitions(inputs["definitions"])
    roster, nets = inputs["roster"], inputs["nets"]
    if not roster:
        raise HeadroomStop("stop: the build has no roster station: load the roster first")
    long_feeder = long_feeder_flags(roster, d["threshold"], d["flagged"])
    for r in roster:
        if r["member"] and r["reverse_eligible"] and r["key"] not in nets:
            raise HeadroomStop(
                f"stop: {r['key']} is reverse-eligible and the build has no series for it"
            )
    plan, counts, none_without_reason = plan_rows(
        roster, nets, long_feeder, inputs["as_of"], d["claim_id"]
    )
    if none_without_reason:
        raise HeadroomStop(
            f"stop: {len(none_without_reason)} stations have no value and no member reason, first {none_without_reason[0]!r}: the Validator's ruling is that there are none"
        )
    try:
        map_definitions(*map_values(plan))
    except ValueError as e:
        raise HeadroomStop(f"stop: {e}") from None
    return plan, counts


def base_case_main(argv=None, *, source=None, catalog=None):
    """The step of the DAG scenario_run with `base_run` (tier 1): reads the published build's headroom inputs as pub_scenario_runner
    (`PubBaseCaseSource.headroom_inputs`), plans them with `plan_base_case` and writes the plan to the Iceberg table
    scenario.base_case_headroom (`pddt_scenarios.lake.write_headroom`). A build the table already holds is refused (exit 1), and nothing is
    written. `source` and `catalog` are injectable; by default the DSN file of PGDT_PUB_DSN_RUNNER_FILE and PyIceberg's own configuration."""
    from pddt_scenarios import lake
    from pddt_scenarios.pub_source import PubBaseCaseSource

    parser = argparse.ArgumentParser(
        description="write a published build's base case headroom to the lake"
    )
    parser.add_argument("--base-run", required=True)
    args = parser.parse_args(argv)
    if not BASE_RUN.fullmatch(args.base_run):
        parser.error(
            f"refusing base run {args.base_run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters"
        )
    source = source or PubBaseCaseSource.from_env()
    inputs = source.headroom_inputs(args.base_run, DEFINITIONS)
    plan, counts = plan_base_case(inputs)
    if catalog is None:
        from pyiceberg.catalog import load_catalog

        catalog = load_catalog()
    try:
        written = lake.write_headroom(catalog, args.base_run, inputs["model_version"], plan)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(
        f"base run {args.base_run} ({inputs['model_version']}): {len(plan)} stations, {written} rows written to "
        f"{'.'.join(lake.HEADROOM_TABLE)}; with a reverse value {counts['reverse']}, with a load value {counts['load']}, "
        f"reverse by layer {counts['by_layer']}; as_of {inputs['as_of']}",
        file=sys.stderr,
    )
    return 0
