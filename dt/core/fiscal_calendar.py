"""The fiscal year's calendar (April to March, Japan time): its first hour and its number of hours, computed from the calendar, never stored.

The standard library alone, and nothing of `dt`: dbt's pub target loads dt/publish/hourly_export.py by file path, without the dt package, and places
this file in sys.modules as dt.core.fiscal_calendar first (pub_target.fiscal_calendar_file). The engine's own hour grid is
substation_load.inputs.hours(fy); tests/unit/test_fiscal_calendar.py holds the two equal. Japan keeps no daylight saving time, so a fixed offset
of nine hours is the exact zone and every day has 24 hours.
"""

import datetime

JST = datetime.timezone(datetime.timedelta(hours=9), "JST")


def fiscal_year_start(fy: int) -> datetime.datetime:
    """The first hour of fiscal year `fy`: 1 April of `fy`, 00:00 Japan time."""
    return datetime.datetime(fy, 4, 1, tzinfo=JST)


def fiscal_year_hours(fy: int) -> int:
    """The hours of fiscal year `fy`, 1 April to 31 March: 24 times its days, so 8,784 when it holds 29 February."""
    return 24 * (datetime.date(fy + 1, 4, 1) - datetime.date(fy, 4, 1)).days
