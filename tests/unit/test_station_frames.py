"""The member frame file (dt/publish/station_frames.py), against the five checks of the Validator's note (PGDT_state/validator/frames_member_rule_2026-10-22.md,
section 5). dbt's stg_pub__frames applies the rule to the run's served series (#1591); tests/unit/test_pub_frames.py holds that build."""
import hashlib
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_station_series import FILES, FY, MANIFEST, NOTES  # noqa: E402  (the fake export, and its year)

from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import station_frames as sf  # noqa: E402
from dt.publish import station_series as ss  # noqa: E402

HOURS = fiscal_year_hours(FY)
RNG = np.random.default_rng(11)


def run_of(values):
    return np.asarray(values, dtype="<f2").tobytes()


A, B, C, D, E = (run_of(RNG.uniform(-40, 40, HOURS)) for _ in range(5))
KEYS = ["U/1", "U/2", "U/3", "U/4", "U/5", "U/6", "U/7"]
NET = {"U/1": A, "U/2": B, "U/3": C, "U/4": D, "U/5": E, "U/6": A}               # U/7 has no series
POLY = {"U/1": True, "U/2": True, "U/3": True, "U/4": True, "U/5": False, "U/6": True, "U/7": True}      # U/5: no geometry at all (a JSON null); U/7 has no series


N_KEYS = len(KEYS)


def column(frame, c, n=N_KEYS):
    return np.frombuffer(frame, dtype="<f2").reshape(HOURS, n)[:, c]


@pytest.fixture(scope="module")
def built():
    return sf.build(KEYS, NET, POLY, FY)


def test_a_unit_with_a_series_and_a_geometry_equals_its_stored_net_series_byte_for_byte_whatever_its_size(built):
    frame, stats, _ = built
    for c, run in ((0, A), (1, B), (2, C), (3, D), (5, A)):          # every unit that has a series and a geometry, large or small, with a filed capacity or without one
        assert column(frame, c).tobytes() == run


def test_a_unit_with_no_series_or_no_geometry_is_nan_at_every_hour(built):
    frame, stats, _ = built
    for c in (4, 6):                                                 # no geometry, no series
        assert column(frame, c).tobytes() == NAN_COLUMN
    assert stats == {"hourly": 5, "blank": 2}


NAN_COLUMN = np.full(HOURS, np.nan, dtype="<f2").tobytes()


def test_nan_is_the_float16_pattern_7e00():
    assert NAN_COLUMN[:2] == bytes([0x00, 0x7E])


def test_the_file_is_hours_times_units_times_two_bytes_and_hour_h_column_c_sits_at_h_n_plus_c_times_two(built):
    frame, _, _ = built
    n = len(KEYS)
    assert len(frame) == HOURS * n * 2
    for h, c in ((0, 0), (8759, 1), (4321, 0), (100, 5)):
        want = np.frombuffer(A, dtype="<f2")[h] if c == 0 else (np.frombuffer(B, dtype="<f2")[h] if c == 1 else None)
        if want is not None:
            assert frame[(h * n + c) * 2:(h * n + c) * 2 + 2] == want.tobytes()


def test_the_counts_are_recorded_as_definitions_with_the_files_hash_and_no_floor_or_grain_is_recorded(built):
    frame, _, defs = built
    assert defs["frames_hourly_units"] == ("5", "units") and defs["frames_blank_units"] == ("2", "units")
    assert not [n for n in defs if "floor" in n or "grain" in n or "daily" in n]
    assert defs["frames_sha256"] == (hashlib.sha256(frame).hexdigest(), "sha256") and defs["frames_bytes"] == (str(len(frame)), "bytes")
    assert defs["frames_units"] == ("7", "units") and set(defs) == set(sf.DEFINITION_NAMES)


def test_an_empty_or_repeating_unit_list_stops():
    with pytest.raises(SystemExit):
        sf.build([], {}, {}, FY)
    with pytest.raises(SystemExit):
        sf.build(["U/1", "U/1"], NET, POLY, FY)


def test_the_frame_is_of_the_runs_year_a_series_of_another_years_length_stops_and_no_year_stops():
    leap = {k: run_of(np.ones(fiscal_year_hours(2027))) for k in NET}
    frame, stats, _ = sf.build(KEYS, leap, POLY, 2027)
    assert len(frame) == 8784 * len(KEYS) * 2 and stats == {"hourly": 5, "blank": 2} and sf.blank_columns(frame, len(KEYS), 2027) == {4, 6}
    with pytest.raises(sf.FramesStop, match="not 8784 finite values"):
        sf.build(KEYS, NET, POLY, 2027)
    with pytest.raises(sf.FramesStop, match="not recorded"):
        sf.build(KEYS, NET, POLY, None)


# ---- one frame per variable (migrate_pub_008) --------------------------------------------------------------------------------------------------

def test_the_three_frames_are_one_rule_over_three_series_with_the_same_hourly_and_blank_units():
    placed = {k: True for k in KEYS}
    series = {v: {k: (A, B, C, D, E, A)[i] for i, k in enumerate(KEYS[:6])} for v in sf.VARIABLES}
    series["pv"] = {k: run_of(np.abs(np.frombuffer(r, dtype="<f2").astype(np.float64))) for k, r in series["net"].items()}
    series["demand"] = {k: run_of(np.abs(np.frombuffer(r, dtype="<f2").astype(np.float64)) + 3) for k, r in series["net"].items()}
    got = {v: sf.build(KEYS, series[v], placed, FY, variable=v) for v in sf.VARIABLES}
    assert got["net"][1] == got["pv"][1] == got["demand"][1], "the same hourly and blank units"
    blanks = {v: sf.blank_columns(got[v][0], len(KEYS), FY) for v in sf.VARIABLES}
    assert blanks["net"] == blanks["pv"] == blanks["demand"] and blanks["net"]
    for v in ("pv", "demand"):
        assert len(got[v][0]) == len(got["net"][0])
        assert tuple(sorted(got[v][2])) == tuple(sorted(sf.definition_names(v)))
        assert all(n.startswith(f"frames_{v}_") for n in got[v][2]) and not [n for n in got[v][2] if "floor" in n or "grain" in n]
    assert tuple(sf.definition_names("net")) == sf.DEFINITION_NAMES
    # a unit of each variable holds its stored series byte for byte
    for v in ("pv", "demand"):
        assert column(got[v][0], 0).tobytes() == series[v]["U/1"] and column(got[v][0], 5).tobytes() == series[v]["U/6"]


def test_the_variable_map_is_the_stores_and_each_variable_reads_its_own_series_field():
    from dt.api import store as pubstore
    assert sf.SERIES_FIELD == pubstore.SERIES_COLUMN and set(sf.SERIES_FIELD) == set(sf.VARIABLES) == set(pubstore.PubStore.FRAME_VARIABLES)
    row = ss.plan(NOTES, MANIFEST, lambda p: FILES[p])[0]
    assert all(sf.SERIES_FIELD[v] in row for v in sf.VARIABLES)
