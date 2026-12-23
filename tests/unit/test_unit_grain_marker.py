"""The bundle's units and the member frame agree on which units are gaps: one function decides both.

`disclosure_rules.station_grain` is called by the frames build (dt/publish/station_frames.py) and by the bundle's unit selection (PubStore.bundle). The contract proved here, on units that
cover every edge (a small unit, a large one, no filed capacity, no series, no geometry): a unit's frame column is a gap (NaN at every hour) exactly when the unit has no series or no
geometry, and a unit with a series and a geometry holds finite values at every hour whatever its capacity; the bundle's `hasSeries` agrees with the frame for every unit.
"""
import json
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402
from test_api_store import FakeDB  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core import disclosure_rules  # noqa: E402
from dt.publish import station_frames as sf  # noqa: E402

FY = 2024
HOURS = 8760
# key: (capacity MW, has a series, has a geometry)
UNITS = {"A/01": (40.0, True, True), "A/02": (20.0, True, True), "A/03": (19.99, True, True), "A/04": (5.0, True, True), "A/05": (None, True, True), "A/06": (30.0, False, True),
         "A/07": (5.0, False, True), "A/08": (30.0, True, False), "A/09": (5.0, True, False), "A/10": (500.0, True, True), "A/11": (0.5, True, True)}


class Units(FakeDB):
    def __call__(self, view, sql, params=()):
        if sql.startswith("SELECT s.station_key, s.utility, s.name, s.municipality"):
            return [dict(station_key=k, utility="A", name=k, municipality="M", operating_capacity_mw=cap, operating_capacity_source="opcap_mva", rank_eligible_member=True, reverse_eligible=True,
                         has_series=series, load_eligible=False, frame_col=i, label_lon=139.5 if placed else None, label_lat=35.5 if placed else None, placed=placed,
                         flag_reason=None, basis=None) for i, (k, (cap, series, placed)) in enumerate(UNITS.items())]
        return super().__call__(view, sql, params)


def bundle():
    reply = call(api.create_app(pubstore.PubStore(Units(), "0.4.1"), resolve=resolve), "/v1/bundle", audience="partner")
    assert reply["status"] == 200
    return json.loads(reply["body"])


def frame():
    rng = np.random.default_rng(7)
    keys = list(UNITS)
    nets = {k: rng.normal(size=HOURS).astype("<f2").tobytes() for k, (cap, series, placed) in UNITS.items() if series}
    data, stats, defs = sf.build(keys, nets, {k: v[2] for k, v in UNITS.items()}, FY)
    return np.frombuffer(data, dtype="<f2").reshape(HOURS, len(keys)), stats, defs


def test_a_unit_is_a_gap_in_the_frame_exactly_when_it_has_no_series_or_no_geometry_and_the_bundle_agrees():
    m, stats, defs = frame()
    units = bundle()["units"]
    assert [u["key"] for u in units] == list(UNITS)
    for c, u in enumerate(units):
        cap, series, placed = UNITS[u["key"]]
        col = m[:, c]
        gap = bool(np.isnan(col).all())
        assert gap == (not (series and placed)), (u["key"], cap)
        assert bool(np.isfinite(col).all()) == (not gap), u["key"]                       # never a column that is partly NaN
        assert u["hasSeries"] == series
        assert "grain" not in u
    gaps = sum(bool(np.isnan(m[:, c]).all()) for c in range(len(units)))
    assert gaps == stats["blank"] == int(defs["frames_blank_units"][0]) and len(units) - gaps == stats["hourly"] == int(defs["frames_hourly_units"][0])


@pytest.mark.parametrize("series,placed,want", [(True, True, "hourly"), (False, True, None), (True, False, None), (False, False, None)])
def test_the_one_function(series, placed, want):
    assert disclosure_rules.station_grain(series, placed) == want
