"""A member's scenario result as one file (#1467): GET /v1/scenarios/runs/{run_id}/export, a succeeded run's KPIs per station, without the project, with
it and the change, as CSV or GeoJSON. The downloadable screening result of a hosting-capacity map, under the rules every station-level file follows
(docs/product/proposals/station-level-export.md):

  * Long format, one row per station and KPI: station_key, station_name, area, kpi, kpi_label, without_project, with_project, change; the stations in
    the register's order (`PubStore.station_list`, scope "keys"), a station the register does not hold after them by key, then the tab's KPI order.
  * The pairing is the What-if tab's (`compareRows` and `partRows`, web/src/regions/whatif/compare.ts): a KPI and its `<kpi>_base`. A run of one
    part reads that part's own `<position>.<type>.<kpi>` under the bare name; a combined project (two or more parts, #1493) keeps the scenario's
    KPIs under their bare names and gives each part's own as part rows. tests/fixtures/scenario_compare_cases.json holds both to the same cases.
    A KPI with no base has an empty `without_project` and `change`, never zero.
  * A combined project's part rows follow the station's KPIs, `kpi` `part<n>.<kpi>` (n counted from 1, the order entered) and `kpi_label` the
    "What-if, file, part" row, with `with_project` alone; in GeoJSON they are the properties `part<n>.<kpi>`. A run of one part has none, so its
    file is as it was.
  * Each added load's connection rows (#1694) come last, as the tab's `loadConnectionsOf` reads them (`connection_rows`): its firm size and, when
    flexible, the hours, energy and share curtailed, named and labelled as part rows with a "What-if, flexible" row for the KPI's. A run from
    before #1681 has no firm size, so no connection row. The header names each added load's connection after its project line.
  * The `#` header block (the GeoJSON `pgdt` member) is copy rows only: the data date, the project as entered, the spec hash, the What-if caveat,
    the footer caveat and the own-use terms. No estimate run id, model version, commit or build id is in the file or its name.

The hourly file (#1650, GET .../hourly/export, `render_hourly`) is every served station's year, one row per station and hour: the run's delta as
stored (an added load's served part, after any curtailment), the curtailment profiles (#1704: each hour's curtailed kW of an added PV and of a
flexible added load, empty for a run served before them) and, only on the served base case, net flow without and with the project. Its header is
the same block with workbench's "Series export, sign", "What-if, hourly, curtailed", and "What-if, hourly, different base case" where the without
and with columns are empty.

The CSV and GeoJSON writers, the cell escaping and the geometry are the station-list export's (dt/api/station_list_export.py); nothing is copied.
"""

import math
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from dt.api import series_export
from dt.api import station_list_export as sle
from dt.publish.hourly_export import HOURS

COLUMNS = (
    "station_key",
    "station_name",
    "area",
    "kpi",
    "kpi_label",
    "without_project",
    "with_project",
    "change",
)
KPIS = (
    "reverse_flow_hours",
    "overload_hours",
    "overload_energy_kwh",
    "added_energy_kwh",
    "curtailed_energy_kwh",
    "charged_energy_kwh",
    "discharged_energy_kwh",
)  # the tab's KPIS, in its order
# A part's own KPIs a combined project shows: the flow KPIs are the scenario's, one connection's.
PART_KPIS = KPIS[3:]
KIND_ROW = {
    "add_load": "What-if, kind, demand",
    "add_storage": "What-if, kind, storage",
    "add_pv": "What-if, kind, pv",
}
# An added load's connection figures (#1681), in the tab's order, each with its "What-if, flexible" label; a firm load has the first alone.
CONNECTION_KPIS = {
    "firm_size_kw": "What-if, flexible, firm size",
    "load_curtailed_hours": "What-if, flexible, hours",
    "load_curtailed_energy_kwh": "What-if, flexible, energy",
    "load_curtailed_share": "What-if, flexible, share",
}
CONNECTION_ROW = {"firm": "What-if, connection, firm", "flexible": "What-if, connection, flexible"}
HEADROOM_ROWS = (
    "What-if, file, title",
    "What-if, file, project",
    "What-if, file, spec",
    "What-if, file, part",
    "What-if, caveat",
    "What-if, unit, power",
    *KIND_ROW.values(),
    *(f"What-if, kpi, {k}" for k in KPIS),
    "What-if, connection",
    *CONNECTION_ROW.values(),
    *CONNECTION_KPIS.values(),
)
WORKBENCH_ROWS = ("Footer, caveat", "Series export, terms")
COPY_KEYS = tuple(f"headroom.{r}" for r in HEADROOM_ROWS) + tuple(
    f"workbench.{r}" for r in WORKBENCH_ROWS
)
_OWN = re.compile(r"^(\d+)\.([a-z_]+)\.(.+)$")
# The hourly file (#1650): one row per station and hour of the base case's year, the run's delta as stored and, on the served base case, the year
# without and with the project.
HOURLY_COLUMNS = (
    "station_key",
    "hour_jst",
    "net_flow_without_project_kw",
    "net_flow_with_project_kw",
    "net_flow_change_kw",
    "demand_change_kw",
    "pv_change_kw",
    "pv_curtailed_kw",
    "load_curtailed_kw",
)
DIFFERENT_BASE_CASE = "What-if, hourly, different base case"
CURTAILED = "What-if, hourly, curtailed"
HOURLY_COPY_KEYS = COPY_KEYS + (
    f"headroom.{DIFFERENT_BASE_CASE}",
    f"headroom.{CURTAILED}",
    "workbench.Series export, sign",
)
KW_PER_MW = 1000.0


def request_problem(query: Any) -> bool:
    """True for a query the route refuses: a value outside csv|geojson and en|ja. A name the contract does not declare and a repeat are refused
    before the route (the ParameterValidator, app.py)."""
    return bool(
        query.get("format", "csv") not in sle.FORMATS or query.get("lang", "en") not in sle.LANGS
    )


def hourly_request_problem(query: Any) -> bool:
    """True for a query the hourly file's route refuses: a lang outside en|ja (names and repeats as request_problem)."""
    return bool(query.get("lang", "en") not in sle.LANGS)


def _split(
    rows: Sequence[Mapping[str, Any]], station: str
) -> tuple[dict[str, Any], list[tuple[int, str, str, Any]]]:
    """The station's scenario-level KPIs by name, and its parts' own as (position, type, kpi, value)."""
    bare: dict[str, Any] = {}
    own: list[tuple[int, str, str, Any]] = []
    for r in rows:
        if r["station_id"] != station:
            continue
        m = _OWN.match(r["kpi"])
        if m:
            own.append((int(m[1]), m[2], m[3], r["value"]))
        else:
            bare[r["kpi"]] = r["value"]
    return bare, own


def _combined(own: Sequence[tuple[int, str, str, Any]]) -> bool:
    """True for a combined project: a part's own KPI at a position past the first."""
    return any(p > 0 for p, *_ in own)


def compare_rows(rows: Sequence[Mapping[str, Any]], station: str) -> list[dict[str, Any]]:
    """One station's compare rows from a run's KPI rows, as the tab pairs them: {kpi, base, scenario}, base None where there is no `<kpi>_base`. A run of
    one part reads its own KPI under the bare name where the scenario serves none; a combined project's own KPIs are its part rows (`part_rows`)."""
    bare, own = _split(rows, station)
    if not _combined(own):
        for _, _, k, v in own:
            bare.setdefault(k, v)
    return [
        {"kpi": k, "base": bare.get(f"{k}_base"), "scenario": bare[k]}
        for k in KPIS
        if bare.get(k) is not None
    ]


def part_rows(rows: Sequence[Mapping[str, Any]], station: str) -> list[dict[str, Any]]:
    """A combined project's part rows at the station, as the tab reads them: {position, type, kpi, scenario} per part's own KPI of PART_KPIS, by
    position and then the tab's KPI order. None for a run of one part, whose own KPIs are its compare rows."""
    _, own = _split(rows, station)
    if not _combined(own):
        return []
    kept = [o for o in own if o[2] in PART_KPIS and o[3] is not None]
    return [
        {"position": p, "type": t, "kpi": k, "scenario": v}
        for p, t, k, v in sorted(kept, key=lambda o: (o[0], KPIS.index(o[2])))
    ]


def _connection(m: Mapping[str, Any]) -> str:
    """An added load's connection; the API leaves the default, firm, unwritten."""
    return str(m.get("connection") or "firm")


def connection_rows(
    rows: Sequence[Mapping[str, Any]], station: str, modifications: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Each added load's connection rows at the station, as the tab's `loadConnectionsOf` reads them: {position, connection, kpi, scenario} for its
    `firm_size_kw` and, when flexible, its `load_curtailed_*` KPIs, in the order entered and then CONNECTION_KPIS'. A part's own
    `<position>.add_load.<kpi>`, or the bare name in a run of one part. A part without a firm size (a run from before #1681) has none."""
    at = {r["kpi"]: r["value"] for r in rows if r["station_id"] == station}
    one = len(modifications) == 1
    out: list[dict[str, Any]] = []
    for position, m in enumerate(modifications):
        if m.get("type") != "add_load" or m.get("station_id") != station:
            continue
        values = {
            k: at.get(f"{position}.add_load.{k}", at.get(k) if one else None)
            for k in CONNECTION_KPIS
        }
        if values["firm_size_kw"] is None:
            continue
        connection = _connection(m)
        kept = list(CONNECTION_KPIS) if connection == "flexible" else ["firm_size_kw"]
        out += [
            {"position": position, "connection": connection, "kpi": k, "scenario": values[k]}
            for k in kept
            if values[k] is not None
        ]
    return out


def file_name(
    spec: Mapping[str, Any], built: str, digest: str, fmt: str, stem: str = "whatif"
) -> str:
    """pddt_<stem>_<station>_<data date>_<spec hash[:8]>.<ext>, the stem `whatif` (the KPI file) or `whatif_hourly` (the hourly file); the station of
    the first modification, its characters outside [A-Za-z0-9_-] as `_`."""
    mods = spec.get("modifications") or [{}]
    station = re.sub(r"[^A-Za-z0-9_-]+", "_", str(mods[0].get("station_id") or "none"))
    return f"pddt_{stem}_{station}_{built}_{digest[:8]}.{fmt}"


def _entered(v: Any) -> Any:
    """A size as the member entered it: 5000, not the stored 5000.0."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def header(
    copy: Mapping[str, str], spec: Mapping[str, Any], built: str, digest: str
) -> list[tuple[str, str]]:
    """The header block, every sentence a copy row: the data date, each modification as entered (kind, station, size and unit) and an added load's
    connection ("What-if, connection" and its value, joined as the tab's assumptions join a label and its value), the spec hash, the What-if
    caveat, the footer caveat and the terms."""
    projects: list[tuple[str, str]] = []
    for i, m in enumerate(spec.get("modifications") or []):
        line = sle.fill(
            copy["What-if, file, project"],
            kind=copy.get(KIND_ROW.get(m.get("type", ""), ""), m.get("type", "")),
            station=m.get("station_id", ""),
            size=_entered(m.get("size_kw", m.get("power_kw", ""))),
            unit=copy["What-if, unit, power"],
        )
        projects.append((f"project{i}", line))
        if m.get("type") == "add_load":
            label, value = copy["What-if, connection"], copy[CONNECTION_ROW[_connection(m)]]
            projects.append((f"connection{i}", f"{sle.fill(label)}: {sle.fill(value)}"))
    return [
        ("title", sle.fill(copy["What-if, file, title"], built=built)),
        *projects,
        ("spec", sle.fill(copy["What-if, file, spec"], hash=digest)),
        ("caveat", sle.fill(copy["What-if, caveat"])),
        ("footer", sle.fill(copy["Footer, caveat"])),
        ("terms", sle.fill(copy["Series export, terms"])),
    ]


def stations(
    kpi_rows: Sequence[Mapping[str, Any]], register: Sequence[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """The result's stations as register rows, in the register's order; a station the register does not hold follows, by key, with no name or area."""
    ids = {r["station_id"] for r in kpi_rows}
    known = [r for r in register if r["station_key"] in ids]
    held = {r["station_key"] for r in known}
    missing = [
        {
            "station_key": s,
            "name": None,
            "utility": None,
            "geometry": None,
            "label_lon": None,
            "label_lat": None,
        }
        for s in sorted(ids - held)
    ]
    return known + missing


def _values(copy: Mapping[str, str], s: Mapping[str, Any], c: Mapping[str, Any]) -> list[Any]:
    """A CSV row of a compare row, or of a part or connection row (it has a position): `part<n>.<kpi>`, labelled "What-if, file, part", with no
    base. A connection row is an added load's, its KPI labelled by its "What-if, flexible" row."""
    base, scenario = c.get("base"), c["scenario"]
    label = copy[CONNECTION_KPIS.get(c["kpi"], f"What-if, kpi, {c['kpi']}")]
    if "position" in c:
        kind = copy.get(KIND_ROW.get(c.get("type", "add_load"), ""), c.get("type", "add_load"))
        label = sle.fill(copy["What-if, file, part"], n=c["position"] + 1, kind=kind, kpi=label)
    return [
        s["station_key"],
        s["name"],
        s["utility"],
        _part_kpi(c) if "position" in c else c["kpi"],
        label,
        base,
        scenario,
        None if base is None else scenario - base,
    ]


def render(
    fmt: str,
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    *,
    built: str,
    digest: str,
    kpi_rows: Sequence[Mapping[str, Any]],
    register: Sequence[Mapping[str, Any]],
) -> tuple[bytes, int]:
    """(the file's bytes, its row count). GeoJSON is one Feature per station, its geometry the station list's and its properties the CSV's columns, the
    KPIs as `<kpi>.without_project`, `<kpi>.with_project` and `<kpi>.change`, and the part and connection rows as `part<n>.<kpi>`."""
    block = header(copy, spec, built, digest)
    mods = spec.get("modifications") or []
    by_station: dict[str, list[Mapping[str, Any]]] = {}
    for r in kpi_rows:
        by_station.setdefault(r["station_id"], []).append(r)
    found = stations(kpi_rows, register)
    pairs = [
        (s, compare_rows(rs, key), part_rows(rs, key) + connection_rows(rs, key, mods))
        for s in found
        for key, rs in [(s["station_key"], by_station[s["station_key"]])]
    ]
    if fmt == "csv":
        rows = [_values(copy, s, c) for s, compared, parts in pairs for c in compared + parts]
        return sle.write_csv(block, COLUMNS, rows), len(rows)
    features, names = [], ["station_key", "station_name", "area"]
    part_columns = sorted({_part_kpi(p) for *_, parts in pairs for p in parts}, key=_part_order)
    columns = names + [f"{k}.{p}" for k in KPIS for p in COLUMNS[5:]] + part_columns
    for s, compared, parts in pairs:
        paired = {c["kpi"]: _values(copy, s, c)[5:] for c in compared}
        own = {_part_kpi(p): p["scenario"] for p in parts}
        values = [s["station_key"], s["name"], s["utility"]]
        values += [v for k in KPIS for v in paired.get(k, [None, None, None])]
        values += [own.get(k) for k in part_columns]
        features.append((sle.geometry_of(s), values))
    return sle.write_geojson(block, built, columns, features), len(features)


def render_hourly(
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    *,
    built: str,
    digest: str,
    hourly_rows: Sequence[Mapping[str, Any]],
    base: Mapping[str, Any] | None,
    register: Sequence[Mapping[str, Any]],
) -> tuple[bytes, int]:
    """(the hourly file's bytes, its row count): every hour of the year at every station of `hourly_rows`, in the register's order as `stations` gives
    it. The change and curtailed columns are the run's as stored, a null (a run served before the curtailment profiles) an empty cell. `base` is {station key: the served year's net flow in MW, NaN where an hour has none} when
    the run's base case is the served one, else None: the without and with columns are then empty and the header says why (#1488). A missing hour, or
    a station without a served year, is an empty cell, never zero. Rows are made a station at a time into the station list's one CSV writer."""
    block = header(copy, spec, built, digest)
    extra = [
        ("sign", sle.fill(copy["Series export, sign"])),
        ("curtailed", sle.fill(copy[CURTAILED])),
    ]
    if base is None:
        extra.append(("base case", sle.fill(copy[DIFFERENT_BASE_CASE])))
    at = next(i for i, (k, _) in enumerate(block) if k == "caveat") + 1
    block[at:at] = extra
    by_station: dict[str, dict[int, Mapping[str, Any]]] = {}
    for r in hourly_rows:
        by_station.setdefault(r["station_id"], {})[int(r["hour"])] = r
    keys = [s["station_key"] for s in stations(hourly_rows, register)]
    stamps = [series_export.hour_jst(h) for h in range(HOURS)]

    def rows() -> Iterator[list[Any]]:
        for key in keys:
            hours, year = by_station[key], None if base is None else base.get(key)
            for h in range(HOURS):
                r = hours.get(h, {})
                change = r.get("net_flow_kw")
                without = None
                if year is not None and not math.isnan(year[h]):
                    without = float(year[h]) * KW_PER_MW
                with_project = None if without is None or change is None else without + change
                yield [
                    key,
                    stamps[h],
                    without,
                    with_project,
                    change,
                    r.get("demand_kw"),
                    r.get("pv_kw"),
                    r.get("pv_curtailed_kw"),
                    r.get("load_curtailed_kw"),
                ]

    return sle.write_csv(block, HOURLY_COLUMNS, rows()), len(keys) * HOURS


def _part_kpi(p: Mapping[str, Any]) -> str:
    """A part row's name in the file: `part<n>.<kpi>`, n counted from 1 in the order entered."""
    return f"part{p['position'] + 1}.{p['kpi']}"


def _part_order(name: str) -> tuple[int, int]:
    """A part column's place: by part, then the tab's KPI order with the connection figures after it."""
    part, _, kpi = name.partition(".")
    return int(part[4:]), (*KPIS, *CONNECTION_KPIS).index(kpi)
