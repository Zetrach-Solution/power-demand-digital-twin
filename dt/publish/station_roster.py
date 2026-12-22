"""The station roster of the publication database: one row of `pub.station` and one of `pub_internal.station_internal` per register station.

The station key is the register key `UTILITY/station_id` (the form of the service-area input and the tier file), not the engine id.

Pure derivation, no database, the standard library alone (dbt's stage dbt/models/pub_build/stg_pub__station_roster.py loads this file by path):
`read_facts` and `read_tier_notes` read the two inputs and raise on a malformed one; `derive` turns the database facts (db/pub/station_roster_input.sql), the tier file entry and the municipality (name and 5-digit code) into the two rows;
`problems` checks a whole roster. The rules are the Validator's (PGDT_state/validator/eligibility_filter_2026-10-22.md) and the column comments of
db/pub/migrate_pub_002_read_models.sql; where those leave a choice, the choice is written next to the line that makes it, so a reviewer can disagree with a line.

A station is rank-eligible for MEMBERS when its series is its own, it is not a covariate-less fallback, and no FY2024 hour of its total demand is below zero (validated
stations stay in); for the strict (internal) set when, in addition, it is not compared with measurements (tier T1). The reasons are recorded in the order of the filter: series first,
then the fallback, then tier, then negative demand.
A covariate-less fallback (the Validator's ruling of 2026-10-23, headroom_ruling_2026-10-22.md addendum section 3) is a station of layer z2 with no row in
canonical.mesh_substation_allocation and a PV estimate of zero in every hour: the engine gave it the area's median shape scaled by its capacity, so it has no series of its own.
The fact `series_fallback` comes from db/pub/station_roster_input.sql; the tier file does not change. The reason is `no-covariates`. Decision 0038 lets a signed-in member see it; a member
sees it once an API route carries it, and until then the existing "no own series" wording. The capacity is the register's operating capacity read as MW; the layer is the estimate's source layer.

Headroom eligibility is the member filter plus a capacity (the Validator's headroom ruling, addendum A, on Zetrach-Solution/power-grid-dt-history#824): reverse-eligible = member-eligible with a capacity;
load-eligible = reverse-eligible with layer z1. Headroom does not use the strict flag, so a validated (T1) station that is in the member set can carry a headroom record.
The equivalent territory radius (`radius_km`, from the same read) is carried into the internal row for the headroom's long-feeder flag.
"""

import json
import math

LAYERS = ("z1", "z1s", "z2")
TIER_CODES = {
    "T1_measured": "T1",
    "T2_aggregate": "T2",
    "T3_proxy": "T3",
}  # any other code (the tier file's None for "no decision-layer node") is no tier
OWN = "own"
REASON_NO_OWN_SERIES = "no-own-series"
REASON_NO_COVARIATES = "no-covariates"
REASON_COMPARED = "compared-with-measurements"
REASON_NEGATIVE = "negative-demand"
CAPACITY_SOURCE = "opcap_mva"
FACT_FIELDS = (
    "key",
    "utility",
    "name",
    "layer",
    "neg_gross",
    "opcap_mva",
    "series_fallback",
    "radius_km",
)


def read_facts(lines):
    """The facts (the output of db/pub/station_roster_input.sql, one JSON object per line) as dicts. A blank line is skipped; a line that is not an
    object holding every field of FACT_FIELDS raises ValueError (a facts file made before series_fallback or radius_km joined the read has none)."""
    facts = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if not isinstance(row, dict) or any(field not in row for field in FACT_FIELDS):
            raise ValueError(f"roster facts, line {number}: not a roster fact line")
        facts.append(row)
    return facts


def read_tier_notes(text):
    """The tier file's stations ({key: entry}) from its text; a text that is not a JSON object with `stations` raises ValueError."""
    try:
        return json.loads(text)["stations"]
    except (ValueError, KeyError, TypeError):
        raise ValueError("the tier file is not a tier file (no 'stations')") from None


def derive(fact, tier_entry, municipality, municipality_code):
    """(pub.station row, pub_internal.station_internal row) for one register station, as dicts of column to value (None is SQL NULL).
    The municipality is a name and its code a 5-digit code from the same entry of the municipality file; a station with no name has no code."""
    if municipality_code is not None and not municipality:
        raise ValueError(f"{fact['key']}: a municipality code without a municipality name")
    capacity = fact.get("opcap_mva")
    capacity = float(capacity) if capacity is not None and float(capacity) > 0 else None
    layer = fact.get("layer") if fact.get("layer") in LAYERS else None
    series = tier_entry.get("series")
    tier = TIER_CODES.get(tier_entry.get("tier_code"))
    own = series == OWN
    negative = bool(fact.get("neg_gross"))
    fallback = bool(
        fact["series_fallback"]
    )  # required: a facts file made before the 2026-10-23 ruling has none and stops in the loader
    # required as well: a facts file made before the radius moved into the roster's read has none
    radius = float(fact["radius_km"])
    if not math.isfinite(radius) or radius < 0:
        raise ValueError(f"{fact['key']}: radius_km {radius!r} is below 0 or not finite")
    member = own and not fallback and not negative
    strict = member and tier != "T1"
    if not own:
        reason = REASON_NO_OWN_SERIES
    elif fallback:
        reason = REASON_NO_COVARIATES
    elif tier == "T1":
        reason = REASON_COMPARED
    elif negative:
        reason = REASON_NEGATIVE
    else:
        reason = None
    station = {
        "station_key": fact["key"],
        "utility": fact["utility"],
        "name": fact["name"],
        "municipality": municipality or None,
        "municipality_code": municipality_code,
        "operating_capacity_mw": capacity,
        "operating_capacity_source": CAPACITY_SOURCE if capacity is not None else None,
        "rank_eligible_member": member,
        # member filter plus a capacity (Validator, addendum A): a station with no series of its own, or with an hour of negative total demand, has no record
        "reverse_eligible": member and capacity is not None,
    }
    internal = {
        "station_key": fact["key"],
        "validation_tier": tier,
        "layer": layer,
        "series_basis": series,
        "ineligible_reason": reason,
        "rank_eligible_strict": strict,
        "load_eligible": member and capacity is not None and layer == "z1",
        # the equivalent territory radius the headroom's long-feeder flag reads
        "radius_km": radius,
    }  # load_eligible: reverse-eligible, and layer z1
    return station, internal


def build(facts, tier_stations, municipalities, municipality_codes):
    """(station rows, internal rows) in byte order of the key, for every fact; a fact with no tier-file entry is a problem the caller reads from `problems`.
    `municipalities` and `municipality_codes` are register_municipality.load and load_codes of one file: {key: name} and {key: code}."""
    stations, internals = {}, {}
    for fact in facts:
        entry = tier_stations.get(fact["key"], {})
        stations[fact["key"]], internals[fact["key"]] = derive(
            fact, entry, municipalities.get(fact["key"]), municipality_codes.get(fact["key"])
        )
    order = sorted(stations, key=lambda k: k.encode("utf-8"))
    return [stations[k] for k in order], [internals[k] for k in order]


def problems(facts, tier_stations, areas, expected_count):
    """Plain sentences for everything that makes the roster unfit to load; empty when it is sound."""
    out, keys = [], [f["key"] for f in facts]
    if len(keys) != len(set(keys)):
        out.append(f"{len(keys) - len(set(keys))} repeated station keys in the facts")
    if len(set(keys)) != expected_count:
        out.append(
            f"{len(set(keys))} register stations, but the published register coverage is {expected_count}"
        )
    missing = sorted(set(keys) - set(tier_stations))
    if missing:
        out.append(f"{len(missing)} stations have no entry in the tier file, first {missing[0]!r}")
    extra = sorted(set(tier_stations) - set(keys))
    if extra:
        out.append(
            f"{len(extra)} tier-file entries are for stations that are not in the facts, first {extra[0]!r}"
        )
    unknown = sorted({f["utility"] for f in facts} - set(areas))
    if unknown:
        out.append(f"stations in areas that pub.area does not hold: {unknown}")
    for f in facts:
        if f["key"].split("/", 1)[0] != f["utility"]:
            out.append(f"key {f['key']!r} does not start with its area {f['utility']!r}")
            break
    if any(not f.get("name") for f in facts):
        out.append("a station has no name")
    odd = sorted(
        f["key"]
        for f in facts
        if any(c in f["key"] + f["name"] for c in (chr(9), chr(10), chr(13)))
    )
    if odd:
        out.append(
            f"{len(odd)} stations have a tab or a line break in the key or the name, first {odd[0]!r}"
        )
    bad_layer = sorted({f.get("layer") for f in facts if f.get("layer") not in LAYERS})
    if bad_layer:
        out.append(f"layers other than z1, z1s, z2 (null included): {bad_layer}")
    return out
