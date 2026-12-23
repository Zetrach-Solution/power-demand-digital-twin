"""The typical days of the register stations (dt/publish/station_typical.py). dbt's stage stg_pub__station_typical applies this rule since #1569:
tests/unit/test_pub_station_typical.py holds it equal to the retired loader."""
import datetime
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_typical as st  # noqa: E402

FY = 2024                                                                       # the fixtures' year
HOURS = fiscal_year_hours(FY)
START = datetime.datetime(FY, 4, 1)


def run_of(values):
    return np.asarray(values, dtype="<f2").tobytes()


def one_station(net, gross=None, pv=None):
    zero = np.zeros(len(net))
    return {"key": "T/1", "net": run_of(net), "gross": run_of(zero if gross is None else gross), "pv": run_of(zero if pv is None else pv)}


def cell(rows, month, daytype):
    return next(r for r in rows if r["month"] == month and r["daytype"] == daytype)


def test_a_station_has_24_rows_from_april_to_march_weekday_then_weekend():
    rows = st.rows([one_station(np.zeros(HOURS))], FY)
    assert len(rows) == 24 and [(r["month"], r["daytype"]) for r in rows][:4] == [(4, "weekday"), (4, "weekend"), (5, "weekday"), (5, "weekend")]
    assert [r["month"] for r in rows][-2:] == [3, 3] and all(len(r[v]) == 24 for r in rows for v in ("net", "gross", "pv"))


def test_the_hour_of_day_is_the_position_the_day_type_follows_saturday_and_sunday_and_the_month_is_the_calendar_month():
    hours = [START + datetime.timedelta(hours=h) for h in range(HOURS)]
    by_hour = [t.hour for t in hours]
    rows = st.rows([one_station(by_hour)], FY)
    assert all(cell(rows, m, d)["net"] == [float(i) for i in range(24)] for m in range(1, 13) for d in st.DAYTYPES)         # every cell's mean of hour h is h
    weekend = [1.0 if t.weekday() >= 5 else 0.0 for t in hours]
    rows = st.rows([one_station(np.zeros(HOURS), gross=weekend)], FY)
    assert all(set(cell(rows, m, "weekday")["gross"]) == {0.0} and set(cell(rows, m, "weekend")["gross"]) == {1.0} for m in range(1, 13))
    month = [float(t.month) for t in hours]
    rows = st.rows([one_station(np.zeros(HOURS), pv=month)], FY)
    assert all(set(cell(rows, m, d)["pv"]) == {float(m)} for m in range(1, 13) for d in st.DAYTYPES)


def test_an_fy2027_series_takes_the_calendar_of_its_year_and_the_wrong_years_length_stops():
    start = datetime.datetime(2027, 4, 1)
    hours = [start + datetime.timedelta(hours=h) for h in range(fiscal_year_hours(2027))]
    weekend = [1.0 if t.weekday() >= 5 else 0.0 for t in hours]
    rows = st.rows([one_station(np.zeros(len(hours)), gross=weekend)], 2027)
    assert len(hours) == 8784 and all(set(cell(rows, m, "weekend")["gross"]) == {1.0} for m in range(1, 13))     # 29 February 2028 is a Tuesday
    with pytest.raises(SystemExit, match="shape"):
        st.rows([one_station(np.zeros(HOURS))], 2027)
    with pytest.raises(st.TypicalStop, match="not recorded"):
        st.rows([one_station(np.zeros(HOURS))], None)


def test_the_means_are_over_the_stored_float16_values_and_the_weighted_cells_add_back_to_the_series():
    rng = np.random.default_rng(7)
    series = rng.uniform(-30, 30, HOURS).astype("<f2")
    rows = st.rows([one_station(series)], FY)
    cal = np.array(he._hour_calendar(FY))
    flat = cal[:, 0] * 48 + cal[:, 1] * 24 + cal[:, 2]
    counts = np.bincount(flat, minlength=576)
    total = sum(counts[(m_idx * 2 + d) * 24 + h] * cell(rows, st.calendar_month(m_idx), st.DAYTYPES[d])["net"][h] for m_idx in range(12) for d in range(2) for h in range(24))
    assert abs(total - float(series.astype(np.float64).sum())) < 0.05                       # float32 means: the weighted sum equals the series total to float32 rounding


def test_a_value_that_is_not_finite_stops():
    bad = np.zeros(HOURS)
    bad[0] = np.float64(1e30)                       # cast to float16 is inf in the run; the typical day of that cell is then not finite
    with pytest.raises(SystemExit, match="not finite"):
        st.rows([one_station(bad)], FY)
