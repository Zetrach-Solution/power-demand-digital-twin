"""The member series export: estimated net flow, total demand and PV for each substation and hour, as one CSV file (docs/proposals/2026-11-08_member_station_export.md).

What the file holds, and why:

  * One row per substation and hour, long form: station_key, hour_jst, the requested variables, and the basis marker. The variable columns are named in the PM's copy row
    "Series export, columns" (workbench.md); the names live there and here and a change to one is a change to the other in the same PR.
  * Estimated series only. Measured flows are a different route, with a basis column of their own: the disclosure policy forbids mixing measured and estimated values in one
    series without labels.
  * The only designation column of this kind is the basis marker (built on a published flow, model estimate). The validation tier and the held-back flag are not in the
    file; they wait for a member-safe read model in schema pub (the Lead's ruling of 2026-11-08, option B then A). Never the engine layer, the answer-key mapping or a
    tier-notes hash: the rows are built from member-readable tables (schema pub) and these columns only.
  * A missing hour is an empty cell, never zero, and the header counts them for each variable, from the arrays.
  * Counts in the header are on the register basis, counted from the request and the file.

This is a byte route: the middleware does not run member disclosure over a body that is not JSON, so what the file holds is decided here and in `PubStore.series_export_*`,
and tests/unit/test_api_series_export.py reads the header of the file against the hidden names.
"""

import csv
import datetime
import io
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import numpy as np

from dt.api import export
from dt.core.fiscal_calendar import fiscal_year_hours

SCOPES = ("station", "area")
LANGS = export.LANGS
VARIABLES = {
    "net": ("net", "estimated_net_mw"),
    "demand": ("gross", "estimated_total_demand_mw"),
    "pv": ("pv", "estimated_pv_mw"),
}  # API name -> (stored column, file column)
BASIS = "basis"
FIXED = ("station_key", "hour_jst")
COPY_STEM = "workbench"
COPY_ROWS = (
    "Series export, title",
    "Series export, columns",
    "Series export, sign",
    "Series export, empty hours",
    "Series export, model estimate",
    "Series export, counts",
    "Series export, left out",
    "Series export, terms",
    "Footer, caveat",
)
MODEL_ESTIMATE = "model estimate"
CHUNK_STATIONS = 4  # stations rendered per chunk of the streamed body


def variables(text: str | None) -> tuple[str, ...] | None:
    """The requested variables in file order, from `vars=net,demand,pv` (default all three); None for an unknown name or a repeat."""
    if text is None:
        return tuple(VARIABLES)
    names = text.split(",")
    if not names or any(n not in VARIABLES for n in names) or len(set(names)) != len(names):
        return None
    return tuple(n for n in VARIABLES if n in names)


def columns(names: Sequence[str]) -> tuple[str, ...]:
    return FIXED + tuple(VARIABLES[n][1] for n in names) + (BASIS,)


def hour_jst(index: int, fiscal_year: int) -> str:
    """The start of hour `index` of the fiscal year (the run's, from its build record) as an ISO timestamp in Japan time, derived from the index and the year."""
    start = datetime.datetime(fiscal_year, 4, 1)
    return (start + datetime.timedelta(hours=index)).strftime("%Y-%m-%dT%H:%M:%S+09:00")


def fill(template: str, **values: object) -> str:
    """A copy row with its placeholders filled. A placeholder nobody supplied stops the export, so a file never says `{count}`."""
    out = template
    for name, value in values.items():
        out = out.replace("{" + name + "}", str(value))
    if "{" in out and "}" in out:
        raise ValueError("a copy row of the series export still holds a placeholder")
    return " ".join(out.split())


def empty_hours(
    arrays: Mapping[str, Mapping[str, np.ndarray]], names: Sequence[str]
) -> dict[str, int]:
    """For each requested variable, how many cells of the file are empty: the hours that hold no value (NaN) across every station of the file."""
    return {
        n: int(sum(int(np.isnan(a[VARIABLES[n][0]]).sum()) for a in arrays.values())) for n in names
    }


def header_lines(
    copy: Mapping[str, str],
    *,
    built: str,
    scope: str,
    target: str,
    names: Sequence[str],
    stations: Sequence[Mapping[str, Any]],
    left_out: Mapping[str, int],
    empties: Mapping[str, int],
    fiscal_year: int,
) -> list[str]:
    """The `#` block at the head of the file. Every figure is counted from the request and the arrays; every sentence is a copy row."""
    n_model = sum(1 for s in stations if s["basis"] == MODEL_ESTIMATE)
    hours = fiscal_year_hours(fiscal_year)
    counts = {"stations": len(stations), "rows": len(stations) * hours}
    lines = [
        fill(copy["Series export, title"], built=built),
        f"scope={scope} {'key' if scope == 'station' else 'area'}={target} vars={','.join(names)} hours={hours} fiscal_year={fiscal_year} unit=MW",
        fill(copy["Series export, columns"]),
        fill(copy["Series export, sign"]),
        fill(
            copy["Series export, empty hours"],
            net=empties.get("net", 0),
            demand=empties.get("demand", 0),
            pv=empties.get("pv", 0),
        ),
        fill(copy["Series export, counts"], **counts),
        fill(
            copy["Series export, left out"],
            count=sum(left_out.values()),
            no_series=left_out["no_series"],
        ),
    ]
    if n_model:
        lines.append(fill(copy["Series export, model estimate"]))
    lines += [fill(copy["Footer, caveat"]), fill(copy["Series export, terms"])]
    return ["# " + line for line in lines]


def chunks(
    copy: Mapping[str, str],
    *,
    built: str,
    scope: str,
    target: str,
    names: Sequence[str],
    stations: Sequence[Mapping[str, Any]],
    arrays: Mapping[str, Mapping[str, np.ndarray]],
    left_out: Mapping[str, int],
    fiscal_year: int,
) -> Iterator[bytes]:
    """The body as byte chunks, the first with the UTF-8 byte order mark. `stations` are the ones that are in the file, in key order; `arrays` is {key: {net, gross, pv}};
    `fiscal_year` is the run's, from its build record (`PubStore.fiscal_year`), and sets the hours and their timestamps."""
    empties = empty_hours(arrays, names)
    hours = fiscal_year_hours(fiscal_year)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for line in header_lines(
        copy,
        built=built,
        scope=scope,
        target=target,
        names=names,
        stations=stations,
        left_out=left_out,
        empties=empties,
        fiscal_year=fiscal_year,
    ):
        out.write(line + "\r\n")
    writer.writerow(columns(names))
    yield (export.BOM + out.getvalue()).encode("utf-8")
    stamps = [hour_jst(h, fiscal_year) for h in range(hours)]
    for i in range(0, len(stations), CHUNK_STATIONS):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        for s in stations[i : i + CHUNK_STATIONS]:
            key, series = s["station_key"], arrays[s["station_key"]]
            cols = [series[VARIABLES[n][0]] for n in names]
            for h in range(hours):
                writer.writerow(
                    [export.cell(key), stamps[h]]
                    + [("" if np.isnan(c[h]) else export.cell(float(c[h]))) for c in cols]
                    + [export.cell(s["basis"])]
                )
        yield out.getvalue().encode("utf-8")
