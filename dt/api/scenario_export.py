"""A member's scenario result as one file (#1467): GET /v1/scenarios/runs/{run_id}/export, a succeeded run's KPIs per station, without the project, with
it and the change, as CSV or GeoJSON. The downloadable screening result of a hosting-capacity map, under the rules every station-level file follows
(docs/product/proposals/station-level-export.md):

  * Long format, one row per station and KPI: station_key, station_name, area, kpi, kpi_label, without_project, with_project, change; the stations in
    the register's order (`PubStore.station_list`, scope "keys"), a station the register does not hold after them by key, then the tab's KPI order.
  * The pairing is the What-if tab's (`compareRows`, web/src/regions/whatif/whatIf.ts): a KPI, its `<kpi>_base`, and a modification's own
    `<position>.<type>.<kpi>` read under the bare name. tests/fixtures/scenario_compare_cases.json holds both to the same cases. A KPI with no base
    has an empty `without_project` and `change`, never zero.
  * The `#` header block (the GeoJSON `pgdt` member) is copy rows only: the data date, the project as entered, the spec hash, the What-if caveat,
    the footer caveat and the own-use terms. No estimate run id, model version, commit or build id is in the file or its name.

The CSV and GeoJSON writers, the cell escaping and the geometry are the station-list export's (dt/api/station_list_export.py); nothing is copied.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from dt.api import station_list_export as sle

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
KIND_ROW = {
    "add_load": "What-if, kind, demand",
    "add_storage": "What-if, kind, storage",
    "add_pv": "What-if, kind, pv",
}
HEADROOM_ROWS = (
    "What-if, file, title",
    "What-if, file, project",
    "What-if, file, spec",
    "What-if, caveat",
    "What-if, unit, power",
    *KIND_ROW.values(),
    *(f"What-if, kpi, {k}" for k in KPIS),
)
WORKBENCH_ROWS = ("Footer, caveat", "Series export, terms")
COPY_KEYS = tuple(f"headroom.{r}" for r in HEADROOM_ROWS) + tuple(
    f"workbench.{r}" for r in WORKBENCH_ROWS
)
PARAMS = {"format", "lang"}
_OWN = re.compile(r"^\d+\.[a-z_]+\.(.+)$")


def request_problem(query: Any) -> bool:
    """True for a query the route refuses: a parameter but format and lang, a repeat, or a value outside csv|geojson and en|ja."""
    return bool(
        set(query.keys()) - PARAMS
        or any(len(query.getlist(k)) > 1 for k in query.keys())
        or query.get("format", "csv") not in sle.FORMATS
        or query.get("lang", "en") not in sle.LANGS
    )


def compare_rows(rows: Sequence[Mapping[str, Any]], station: str) -> list[dict[str, Any]]:
    """One station's compare rows from a run's KPI rows, as the tab pairs them: {kpi, base, scenario}, base None where there is no `<kpi>_base`."""
    own: dict[str, Any] = {}
    bare: dict[str, Any] = {}
    for r in rows:
        if r["station_id"] != station:
            continue
        m = _OWN.match(r["kpi"])
        if m:
            own.setdefault(m[1], r["value"])
        else:
            bare[r["kpi"]] = r["value"]

    def value(k: str) -> Any:
        return bare[k] if k in bare else own.get(k)

    return [
        {"kpi": k, "base": value(f"{k}_base"), "scenario": value(k)}
        for k in KPIS
        if value(k) is not None
    ]


def file_name(spec: Mapping[str, Any], built: str, digest: str, fmt: str) -> str:
    """pddt_whatif_<station>_<data date>_<spec hash[:8]>.<ext>; the station of the first modification, its characters outside [A-Za-z0-9_-] as `_`."""
    mods = spec.get("modifications") or [{}]
    station = re.sub(r"[^A-Za-z0-9_-]+", "_", str(mods[0].get("station_id") or "none"))
    return f"pddt_whatif_{station}_{built}_{digest[:8]}.{fmt}"


def _entered(v: Any) -> Any:
    """A size as the member entered it: 5000, not the stored 5000.0."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def header(
    copy: Mapping[str, str], spec: Mapping[str, Any], built: str, digest: str
) -> list[tuple[str, str]]:
    """The header block, every sentence a copy row: the data date, each modification as entered (kind, station, size and unit), the spec hash, the
    What-if caveat, the footer caveat and the terms."""
    projects = [
        (
            f"project{i}",
            sle.fill(
                copy["What-if, file, project"],
                kind=copy.get(KIND_ROW.get(m.get("type", ""), ""), m.get("type", "")),
                station=m.get("station_id", ""),
                size=_entered(m.get("size_kw", m.get("power_kw", ""))),
                unit=copy["What-if, unit, power"],
            ),
        )
        for i, m in enumerate(spec.get("modifications") or [])
    ]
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
    base, scenario = c["base"], c["scenario"]
    return [
        s["station_key"],
        s["name"],
        s["utility"],
        c["kpi"],
        copy[f"What-if, kpi, {c['kpi']}"],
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
    KPIs as `<kpi>.without_project`, `<kpi>.with_project` and `<kpi>.change`."""
    block = header(copy, spec, built, digest)
    by_station: dict[str, list[Mapping[str, Any]]] = {}
    for r in kpi_rows:
        by_station.setdefault(r["station_id"], []).append(r)
    found = stations(kpi_rows, register)
    pairs = [(s, compare_rows(by_station[s["station_key"]], s["station_key"])) for s in found]
    if fmt == "csv":
        rows = [_values(copy, s, c) for s, compared in pairs for c in compared]
        return sle.write_csv(block, COLUMNS, rows), len(rows)
    features, names = [], ["station_key", "station_name", "area"]
    columns = names + [f"{k}.{p}" for k in KPIS for p in COLUMNS[5:]]
    for s, compared in pairs:
        paired = {c["kpi"]: _values(copy, s, c)[5:] for c in compared}
        values = [s["station_key"], s["name"], s["utility"]]
        values += [v for k in KPIS for v in paired.get(k, [None, None, None])]
        features.append((sle.geometry_of(s), values))
    return sle.write_geojson(block, built, columns, features), len(features)
