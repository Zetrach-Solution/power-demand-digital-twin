"""dt/publish/legend_scale.py: the map's fixed colour scale, derived from the run's series. dbt's target pub records it with the run
(dbt/models/pub_build/stg_pub__legend_scale.py; tests/unit/test_pub_legend_scale.py)."""
import math
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.publish import legend_scale as ls  # noqa: E402


def cap95(values):
    """The web fixture's rule, written out independently: sort the absolute values ascending, take index floor(n * 0.95), at least 1."""
    a = sorted(abs(float(x)) for x in values)
    return max(1.0, a[math.floor(len(a) * 0.95)])


def test_the_scale_is_the_fixtures_rule_over_the_pooled_values():
    rng = np.random.default_rng(3)
    arrays = [rng.normal(0, s, 8760).astype("<f2") for s in (2.0, 5.0, 11.0)]
    pooled = np.concatenate([a.astype(np.float32) for a in arrays])
    assert float(ls.legend_scale(arrays)) == pytest.approx(cap95(pooled), abs=1e-4)


def test_the_floor_is_one_megawatt_and_the_value_is_text_with_four_decimals():
    quiet = [np.full(8760, 0.01, dtype="<f2")]
    assert ls.legend_scale(quiet) == "1.0000"
    assert ls.legend_scale([np.full(8760, -7.5, dtype="<f2")]) == "7.5000"


def test_the_order_statistic_has_no_interpolation():
    values = np.arange(100, dtype="<f2")                                   # n = 100: index 95 holds the value 95
    assert ls.legend_scale([values]) == "95.0000"


def test_nothing_or_a_gap_stops_it():
    assert ls.NAME == "legend_scale_mw"
    with pytest.raises(ValueError):
        ls.legend_scale([])
    with pytest.raises(ValueError):
        ls.legend_scale([np.array([1.0, np.nan], dtype="<f2")])
