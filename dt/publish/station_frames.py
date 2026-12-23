"""The member frame file of the publication database (pub.frames): one float16 value per unit per hour, hour-major, one column per register unit.

Rule (Lead, recorded by the Validator in PGDT_state/validator/frames_member_rule_2026-10-22.md, section 5; the capacity floor and the daily grain of that ruling were removed on
2026-11-13 by the project lead's decision that the public-data estimates are open data behind member login):
  - All register units, in the order of pub.service_area.frame_col, one column each; float16 NaN (0x7E00) where there is no value. Byte offset of hour h, column c: (h * n + c) * 2.
  - A unit that has a series and a geometry holds its stored float16 series unchanged, at every hour, whatever its capacity. A unit whose geometry is a Point follows the same rule
    as a polygon unit.
  - A unit with no series, or no geometry at all (the two units whose service-area geometry is a JSON null), is NaN at every hour. A unit with no filed capacity is not a gap:
    the capacity decides nothing here.
  - A unit is a gap exactly when disclosure_rules.station_grain says so (no series or no geometry).
  - One member-safe frame; there is no pub_internal.frames.

Nothing here touches a database. `build` takes the unit keys in column order, each unit's checked series run (from dt/publish/station_series.plan) and whether it has a geometry, and
returns the file's bytes, the counts, and the build definitions to record with the run (including the file's sha256).
"""

import hashlib

import numpy as np

from dt.core import disclosure_rules
from dt.core.fiscal_calendar import fiscal_year_hours

VARIABLES = (
    "net",
    "pv",
    "demand",
)  # the contract's variables; the series each reads is the column of pub.station_series named by dt/api/store.py SERIES_COLUMN
SERIES_FIELD = {
    "net": "net",
    "pv": "pv",
    "demand": "gross",
}  # the variable to the field of a checked series (dt/publish/station_series.plan); dt/api/store.py SERIES_COLUMN holds the same map
DEFINITION_NAMES = (
    "frames_units",
    "frames_hourly_units",
    "frames_blank_units",
    "frames_bytes",
    "frames_sha256",
)


def definition_names(variable="net"):
    """The build definitions a frame records. The net frame keeps the names it always had (frames_units, ... frames_sha256). A pv or demand frame records its own counts, size and
    hash as frames_pv_units ... frames_demand_sha256."""
    if variable not in VARIABLES:
        raise FramesStop(f"stop: variable {variable!r} is not one of {VARIABLES}")
    if variable == "net":
        return DEFINITION_NAMES
    return tuple(n.replace("frames_", f"frames_{variable}_", 1) for n in DEFINITION_NAMES)


class FramesStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def hours_of(year):
    """The hours of the run's fiscal year (its manifest's and build record's); a year that is not an integer stops."""
    if type(year) is not int:
        raise FramesStop(f"stop: the run's fiscal year is not recorded ({year!r})")
    return fiscal_year_hours(year)


def blank_columns(frame, n, year):
    """The set of columns that are NaN at every hour, from a frame's bytes (hour-major, n columns): what two frames of one rule over the same units must share."""
    m = np.frombuffer(frame, dtype="<f2").reshape(hours_of(year), n)
    return frozenset(np.flatnonzero(np.isnan(m).all(axis=0)).tolist())


def build(keys, series_by_key, placed_by_key, year, variable="net"):
    """(frame bytes, stats, definitions) for the units `keys` in column order. series_by_key: {key: float16 bytes of the `variable` series, one value per hour of `year`};
    a unit not in it has no series. The rule is the same for every variable: a unit is a gap when it has no series or no geometry, never by which variable is read, so the
    three frames have the same blank units."""
    hours = hours_of(year)
    n = len(keys)
    if n == 0 or len(set(keys)) != n:
        raise FramesStop("stop: the units are empty or one appears twice")
    m = np.full((hours, n), np.nan, dtype="<f2")
    hourly = blank = 0
    for c, key in enumerate(keys):
        run = series_by_key.get(key)
        if disclosure_rules.station_grain(run is not None, placed_by_key.get(key)) is None:
            blank += 1
            continue
        col = np.frombuffer(run, dtype="<f2")
        if col.shape != (hours,) or not np.isfinite(col).all():
            raise FramesStop(f"stop: {key} has a series that is not {hours} finite values")
        m[:, c] = col
        hourly += 1
    frame = np.ascontiguousarray(m).tobytes()
    if len(frame) != hours * n * 2:
        raise FramesStop("stop: the frame is not hours x units x 2 bytes")
    named = {
        "frames_units": (str(n), "units"),
        "frames_hourly_units": (str(hourly), "units"),
        "frames_blank_units": (str(blank), "units"),
        "frames_bytes": (str(len(frame)), "bytes"),
        "frames_sha256": (hashlib.sha256(frame).hexdigest(), "sha256"),
    }
    assert tuple(sorted(named)) == tuple(sorted(DEFINITION_NAMES))
    definitions = (
        dict(named)
        if variable == "net"
        else {k.replace("frames_", f"frames_{variable}_", 1): v for k, v in named.items()}
    )
    assert tuple(sorted(definitions)) == tuple(sorted(definition_names(variable)))
    return frame, {"hourly": hourly, "blank": blank}, definitions
