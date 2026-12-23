"""The typical days of the register stations, as pub.station_typical stores them: for each station that has a series, each of the three variables (net, gross, PV),
each calendar month of the fiscal year and each day type, 24 hourly means.

Definition (dt/publish/hourly_export.py, unchanged): a month's typical weekday and typical weekend day are the mean of that month's hours; weekend is Saturday and Sunday;
public holidays count as weekdays (no holiday calendar enters the estimate or this summary). The means are taken over the stored values, that is over the float16 series that
pub.station_series holds, in float64, and stored as 4-byte reals; so the table can be checked against the series it sits beside.

Nothing here touches a database. `rows` takes the rows of `dt/publish/station_series.plan` (the files already checked against the manifest) and returns 24 rows per station.
The station key is the register key UTILITY/station_id.
"""

import numpy as np

from dt.publish import hourly_export as he

DAYTYPES = ("weekday", "weekend")


class TypicalStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def calendar_month(index):
    """The calendar month number (4 to 12, then 1 to 3) of the fiscal-year month index 0..11 that hourly_export uses (0 is April)."""
    return (index + 3) % 12 + 1


def decode(run):
    """One float16 run (two bytes per hour of the year) as float64 hours."""
    return np.frombuffer(run, dtype="<f2").astype(np.float64)


def rows(series_rows, year):
    """[{key, month, daytype, net, gross, pv}] for every station of `series_rows`, in the order given, 24 rows each: month 4..12 then 1..3, weekday then weekend. Each of net,
    gross and pv is a list of 24 float32 values (as Python floats). `year` is the run's fiscal year, as its manifest and build record give it. A value that is not finite
    stops, and so does a year that is not an integer."""
    if type(year) is not int:
        raise TypicalStop(f"stop: the run's fiscal year is not recorded ({year!r})")
    out = []
    for r in series_rows:
        cells = {v: he.typical_days(decode(r[v]), year) for v in ("net", "gross", "pv")}
        for v, c in cells.items():
            if not np.isfinite(c).all():
                raise TypicalStop(f"stop: {r['key']} has a typical day that is not finite ({v})")
        for m in range(12):
            for d, daytype in enumerate(DAYTYPES):
                out.append(
                    {
                        "key": r["key"],
                        "month": calendar_month(m),
                        "daytype": daytype,
                        "net": cells["net"][m, d].tolist(),
                        "gross": cells["gross"][m, d].tolist(),
                        "pv": cells["pv"][m, d].tolist(),
                    }
                )
    return out
