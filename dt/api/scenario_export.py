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
    file is as it was. A capture store's (#1846) are its storage rows, then the curtailed PV energy it captured and that energy's share of the
    curtailed PV (a fraction, as every share in the file), `CAPTURE_KPIS`; a run without them has no such row. A schedule store's (#1968) is the
    energy its plan asked that its state of charge refused, `schedule_clipped_energy_kwh`, after the storage KPIs: a station row of a run of one
    part, a part row of a combined one, and no row in a run without it. An arbitrage store's (#2048) are its revenue, the revenue with no margin
    clip, the revenue the margin takes away and the hours it cut the plan, `ARBITRAGE_KPIS`, the last of KPIS, read alike.
  * Each added load's connection rows (#1694) come last, as the tab's `loadConnectionsOf` reads them (`connection_rows`): its firm size and, when
    flexible, the hours, energy and share curtailed, named and labelled as part rows with a "What-if, flexible" row for the KPI's. An added
    PV's are its firm size (#1801), labelled "What-if, pv, firm size", then the hours it is curtailed and the share of its annual energy
    curtailed (#1840), labelled "What-if, flexible, hours" and "What-if, pv, share"; its curtailed energy is the run's own row, never repeated.
    A run from before #1840 has the PV's sizes alone. In a run with storage, the storage-backed firm size (#1809)
    follows the firm size, labelled by its "What-if, pv" or "What-if, flexible" row. A run from before #1681 (#1801 for PV) has no firm size,
    so no connection row. The header names each added load's connection after its project line.
  * The `#` header block (the GeoJSON `pgdt` member) is copy rows only: the data date, the project as entered, the spec hash, the run's assumptions
    as the tab's panel words them (#1897: the weather year, the operating margin, each register source with the dates of its files), the What-if
    caveat, the footer caveat and the own-use terms. No estimate run id, model version, commit or build id is in the file or its name.

The hourly file (#1650, GET .../hourly/export, `render_hourly`) is every served station's year, one row per station and hour: the run's delta as
stored (an added load's served part, after any curtailment), the curtailment profiles (#1704: each hour's curtailed kW of an added PV and of a
flexible added load, empty for a run served before them) and, only on the served base case, net flow without and with the project. Its header is
the same block with workbench's "Series export, sign", "What-if, hourly, curtailed", and "What-if, hourly, different base case" where the without
and with columns are empty.

The comparison file (#1767, the same route with `compare`, `render_compare`) is two runs on one base case side by side, CSV only, paired as the
tab's scenario comparison pairs them (`compare_runs`, `compare_run_parts`): `without_project` the first run's, then `first_run`, `second_run` and
`difference`, the second less the first. The rows keep the register's and the tab's order, and no column marks a run.

The screening file (#1957, the same route with `order`, `render_screening`) is a multi-site run's stations as one CSV or GeoJSON (#2034), one row per station in the
stations route's order (`screened`, the one place the order is made): the position among the counted substations, whether counted, the grid's
member sentence for one not counted, each of SCREEN_KPIS without and with the project and the change, the first part's firm size (#2022), which
an area screening is ordered by, the largest first, and the first arbitrage store's revenue and the revenue the margin takes from it (#2073), the
battery-siting order, the largest revenue first, then the curve that priced it (#2102: `price_curve`, uploaded, jepx or no_market_price_area, and
the JEPX `price_area`). A run's one price curve (the spec's `price_yen_per_kwh`), or the area price its stores trade without one, is named once in the header. Its header is the result file's with the order, the scope line and the thermal-only caveat of
"Substations screened".

The CSV and GeoJSON writers, the cell escaping and the geometry are the station-list export's (dt/api/station_list_export.py); nothing is copied.
"""

import math
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from dt.api import series_export
from dt.api import station_list_export as sle
from dt.core.fiscal_calendar import fiscal_year_hours
from dt.publish import price_areas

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
# An arbitrage store's own KPIs (#2048), in yen at the member's own price curve and in hours: the last of KPIS.
ARBITRAGE_KPIS = (
    "arbitrage_revenue_yen",
    "arbitrage_revenue_unconstrained_yen",
    "arbitrage_revenue_lost_to_margin_yen",
    "arbitrage_hours_limited",
)
KPIS = (
    "reverse_flow_hours",
    "overload_hours",
    "overload_energy_kwh",
    "added_energy_kwh",
    "curtailed_energy_kwh",
    "charged_energy_kwh",
    "discharged_energy_kwh",
    "schedule_clipped_energy_kwh",
    *ARBITRAGE_KPIS,
)  # the tab's KPIS, in its order; a schedule store's clipped energy (#1968) and an arbitrage store's revenue (#2048) only where the run has them
# A capture store's own KPIs (#1846), the tab's CAPTURE_KPIS: part rows only, after the storage KPIs; a run without them has no row, never a zero.
CAPTURE_KPIS = ("captured_energy_kwh", "captured_share")
PART_ORDER = (*KPIS, *CAPTURE_KPIS)
# The constraint KPIs a multi-site screening is ordered by (#1940, `screened`), the first its default.
SCREEN_KPIS = (
    "overload_hours",
    "overload_energy_kwh",
    "reverse_flow_hours",
    "curtailed_energy_kwh",
)
# What a screening is ordered by (#2022, area screening): a constraint KPI ascending, or the first part's own firm size, the largest first, or
# (#2073, battery siting) the first arbitrage store's revenue at the run's price curve, the largest first, with the revenue the margin takes beside it.
FIRM_ORDER = "firm_size_kw"
REVENUE_ORDER, REVENUE_LOST = ARBITRAGE_KPIS[0], ARBITRAGE_KPIS[2]
DESCENDING = (FIRM_ORDER, REVENUE_ORDER)
SCREEN_ORDERS = (*SCREEN_KPIS, *DESCENDING)
# A part's own KPIs a combined project shows: the flow KPIs are the scenario's, one connection's.
PART_KPIS = PART_ORDER[3:]
KIND_ROW = {
    "add_load": "What-if, kind, demand",
    "add_storage": "What-if, kind, storage",
    "add_pv": "What-if, kind, pv",
}
# An added load's connection figures (#1681), in the tab's order, each with its "What-if, flexible" label; a firm load has the first alone.
CONNECTION_KPIS = {
    "firm_size_kw": "What-if, flexible, firm size",
    "storage_backed_firm_size_kw": "What-if, flexible, storage-backed firm size",
    "load_curtailed_hours": "What-if, flexible, hours",
    "load_curtailed_energy_kwh": "What-if, flexible, energy",
    "load_curtailed_share": "What-if, flexible, share",
}
CONNECTION_ROW = {"firm": "What-if, connection, firm", "flexible": "What-if, connection, flexible"}
# A store's dispatch (#1968), named in the header as the tab's assumptions name it; the API leaves the default, reverse_flow, unwritten.
DISPATCH_ROW = {
    "reverse_flow": "What-if, dispatch, reverse flow",
    "peak_shave": "What-if, dispatch, peak shave",
    "capture": "What-if, dispatch, capture",
    "schedule": "What-if, dispatch, schedule",
    "arbitrage": "What-if, dispatch, arbitrage",
}
# An arbitrage store's price curve (#2048) is the member's own: the header says so after its dispatch. The run's one curve (#2073), shared by
# every store that carries none, is said once after the projects. A run with neither (#2102) trades each station's JEPX area price, said once
# by PRICE_MARKET with the glossary's source line.
PRICE_CURVE, PRICE_SHARED = "What-if, price, own", "What-if, price, shared"
PRICE_MARKET = "What-if, price, market"
# Which curve priced a station's first arbitrage store (#2102): the member's (uploaded), its area's JEPX day-ahead price (jepx), or none,
# where JEPX prices no area (no_market_price_area: the engine's `arbitrage_no_market_price` flag, pddt_scenarios.engine.NO_MARKET_PRICE).
UPLOADED, JEPX, NO_MARKET_PRICE_AREA = "uploaded", "jepx", "no_market_price_area"
NO_MARKET_PRICE = "arbitrage_no_market_price"
# A utility area's JEPX price area: the inverse of dt/publish/price_areas.py's utilities(), never retyped.
PRICE_AREA_OF = {u: a for a, u in price_areas.utilities().items()}
# An added PV's firm size (#1801) and storage-backed firm size (#1809) are labelled by their own rows: the largest PV of its shape never curtailed.
# Its curtailed hours and share of its annual energy (#1840) follow; its curtailed energy is the run's own "curtailed_energy_kwh" row, never repeated.
PV_FIRM_SIZE = "What-if, pv, firm size"
PV_ROWS = {
    "firm_size_kw": PV_FIRM_SIZE,
    "storage_backed_firm_size_kw": "What-if, pv, storage-backed firm size",
    "curtailed_hours": "What-if, flexible, hours",
    "curtailed_share": "What-if, pv, share",
}
# A firm load's rows: the firm size, and the storage-backed one when the run holds storage (#1809). An added PV has SIZE_KPIS and then its curtailment.
SIZE_KPIS = ("firm_size_kw", "storage_backed_firm_size_kw")
# Every connection figure in the order shown: an added load's, then the PV's own curtailment rows.
CONNECTION_ORDER = tuple(dict.fromkeys((*CONNECTION_KPIS, *PV_ROWS)))
# The run's assumptions the panel gives and the header did not (#1897): the weather year, the operating margin and each register source's vintage.
WEATHER_YEAR, ESTIMATE = "What-if, assumptions, weather year", "What-if, assumptions, estimate"
MARGIN, RULE, VINTAGE = (
    "What-if, hourly, margin",
    "What-if, assumptions, rule",
    "What-if, assumptions, vintage",
)
ASSUMPTION_ROWS = (WEATHER_YEAR, ESTIMATE, MARGIN, RULE, VINTAGE)
HEADROOM_ROWS = (
    "What-if, file, title",
    "What-if, file, project",
    "What-if, file, spec",
    "What-if, file, part",
    "What-if, caveat",
    "What-if, unit, power",
    *KIND_ROW.values(),
    *(f"What-if, kpi, {k}" for k in PART_ORDER),
    "What-if, connection",
    *CONNECTION_ROW.values(),
    "What-if, connection, share",
    "What-if, dispatch",
    *DISPATCH_ROW.values(),
    PRICE_CURVE,
    PRICE_SHARED,
    PRICE_MARKET,
    *CONNECTION_KPIS.values(),
    *(r for r in PV_ROWS.values() if r not in CONNECTION_KPIS.values()),
    *ASSUMPTION_ROWS,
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
    "storage_kw",
    "storage_soc_kwh",
)
DIFFERENT_BASE_CASE = "What-if, hourly, different base case"
CURTAILED = "What-if, hourly, curtailed"
STORAGE = "What-if, hourly, storage"
HOURLY_COPY_KEYS = COPY_KEYS + (
    f"headroom.{DIFFERENT_BASE_CASE}",
    f"headroom.{CURTAILED}",
    f"headroom.{STORAGE}",
    "workbench.Series export, sign",
)
KW_PER_MW = 1000.0
# The hourly comparison file (#2168): two runs' hours side by side on one base case, one row per station and hour.
HOURLY_COMPARE_COLUMNS = (
    *HOURLY_COLUMNS[:3],
    "net_flow_with_first_run_kw",
    "net_flow_with_second_run_kw",
    "net_flow_change_first_run_kw",
    "net_flow_change_second_run_kw",
    "net_flow_difference_kw",
    "pv_curtailed_first_run_kw",
    "pv_curtailed_second_run_kw",
    "load_curtailed_first_run_kw",
    "load_curtailed_second_run_kw",
)
# The comparison file (#1767): two runs side by side, the result file's columns with each run's value and the second less the first.
COMPARE_COLUMNS = (*COLUMNS[:6], "first_run", "second_run", "difference")
FIRST_RUN, SECOND_RUN = "What-if, file, first run", "What-if, file, second run"
COMPARE_COPY_KEYS = COPY_KEYS + (f"headroom.{FIRST_RUN}", f"headroom.{SECOND_RUN}")
HOURLY_COMPARE_COPY_KEYS = COMPARE_COPY_KEYS + (
    f"headroom.{DIFFERENT_BASE_CASE}",
    f"headroom.{CURTAILED}",
    "workbench.Series export, sign",
)
# The screening file (#1957): a multi-site run's stations as `screened` orders them, one row per station, each constraint KPI's three values.
SCREEN_COLUMNS = (
    "position",
    "station_key",
    "station_name",
    "area",
    "counted",
    "note",
    *(f"{k}_{p}" for k in SCREEN_KPIS for p in ("without_project", "with_project", "change")),
    FIRM_ORDER,
    REVENUE_ORDER,
    REVENUE_LOST,
    "price_curve",
    "price_area",
)
ORDER_ROW, SCOPE, SCOPE_REST, SITES_CAVEAT = (
    "What-if, file, order",
    "What-if, sites, scope",
    "What-if, sites, scope, rest",
    "What-if, sites, caveat",
)
# The order and scope sentences of a screening by firm size (#2022), the largest first; the constraint KPIs keep ORDER_ROW and SCOPE.
ORDER_FIRM, SCOPE_FIRM = "What-if, file, order, firm", "What-if, sites, scope, firm"
# And of a screening by revenue (#2073), the largest first.
ORDER_REVENUE, SCOPE_REVENUE = "What-if, file, order, revenue", "What-if, sites, scope, revenue"
DESCENDING_ROWS = {
    FIRM_ORDER: (ORDER_FIRM, SCOPE_FIRM),
    REVENUE_ORDER: (ORDER_REVENUE, SCOPE_REVENUE),
}
SCREEN_COPY_KEYS = COPY_KEYS + tuple(
    f"headroom.{r}"
    for r in (
        ORDER_ROW,
        ORDER_FIRM,
        ORDER_REVENUE,
        SCOPE,
        SCOPE_FIRM,
        SCOPE_REVENUE,
        SCOPE_REST,
        SITES_CAVEAT,
        *sle.REASON_ROW.values(),
    )
)
# The order in the file's name, short enough that the longest station id a spec accepts still fits the one attachment rule (api.DOWNLOAD_NAME).
SCREEN_NAME = {
    "overload_hours": "overload_h",
    "overload_energy_kwh": "overload_kwh",
    "reverse_flow_hours": "reverse_h",
    "curtailed_energy_kwh": "curtailed_kwh",
    FIRM_ORDER: "firm_kw",
    REVENUE_ORDER: "revenue_yen",
}


def request_problem(query: Any) -> bool:
    """True for a query the route refuses: a value outside csv|geojson and en|ja, a comparison (`compare`) asked for as GeoJSON, or a screening
    (`order`) outside SCREEN_ORDERS or with `compare`; a screening as GeoJSON is served (#2034). A name the contract does not declare and a repeat
    are refused before the route (the ParameterValidator, app.py)."""
    fmt = query.get("format", "csv")
    return bool(
        fmt not in sle.FORMATS
        or query.get("lang", "en") not in sle.LANGS
        or ("compare" in query and fmt != "csv")
        or ("order" in query and (query["order"] not in SCREEN_ORDERS or "compare" in query))
    )


def hourly_request_problem(query: Any) -> bool:
    """True for a query the hourly file's route refuses: a lang outside en|ja. `compare` (#2168) needs no check here: a name the contract does not
    declare, a repeat, and a `compare` outside its contract schema (a UUID in its 36-character form) are refused before the route, by the
    ParameterValidator (app.py), as for request_problem."""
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


def screened(
    rows: Sequence[Mapping[str, Any]],
    register: Mapping[str, Mapping[str, Any]],
    order: str,
    spec: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """A multi-site screening's stations (#1940, GET .../stations): per station of the KPI rows, its key, `counted` (the register's
    `rank_eligible_member`; a key the register lacks is not counted), its reason when not counted, each of SCREEN_KPIS paired as
    `compare_rows` pairs it, {base, scenario, change}, null where the run serves none, the first part's firm size (`first_firm_size`,
    #2022), the first arbitrage store's revenue and the revenue the margin takes from it (`first_arbitrage`, #2073), and the curve that
    priced it (`price_curve`, #2102: a no-market-price station has no revenue, so it ranks after those with one). Counted stations
    first, by `order`'s scenario value ascending, or by the firm size or the revenue descending (one without it after them), ties by key;
    then the stations not counted, by key."""
    out = []
    for key in sorted({r["station_id"] for r in rows}):
        paired = {c["kpi"]: c for c in compare_rows(rows, key)}
        held = register.get(key) or {}
        counted = bool(held.get("rank_eligible_member"))
        kpis = {}
        for k in SCREEN_KPIS:
            base, value = paired.get(k, {}).get("base"), paired.get(k, {}).get("scenario")
            change = None if base is None or value is None else value - base
            kpis[k] = {"base": base, "scenario": value, "change": change}
        reason = None if counted else held.get("flag_reason")
        firm = first_firm_size(rows, key)
        out.append(
            {
                "station_id": key,
                "counted": counted,
                "reason": reason,
                "kpis": kpis,
                FIRM_ORDER: firm,
                **first_arbitrage(rows, key),
                **price_curve(rows, key, spec or {}, held.get("utility")),
            }
        )

    descending = order in DESCENDING

    def place(s: Mapping[str, Any]) -> tuple[Any, ...]:
        value = (s[order] if descending else s["kpis"][order]["scenario"]) if s["counted"] else None
        rank = -(value or 0.0) if descending else value or 0.0
        return (not s["counted"], value is None, rank, s["station_id"])

    return sorted(out, key=place)


def first_arbitrage(rows: Sequence[Mapping[str, Any]], station: str) -> dict[str, float | None]:
    """The first arbitrage store's revenue and the revenue the margin takes from it at the station (#2073): the KPIs of the lowest position
    that has `arbitrage_revenue_yen`, or in a run of one part the bare names, as `first_firm_size` reads its part; None for a run without
    an arbitrage store."""
    bare, own = _split(rows, station)
    found = sorted(
        (p, k, v) for p, kind, k, v in own if kind == "add_storage" and k in ARBITRAGE_KPIS
    )
    first = {k: v for p, k, v in found if p == found[0][0]} if found else {}
    if not first and not _combined(own):
        first = bare
    return {REVENUE_ORDER: first.get(REVENUE_ORDER), REVENUE_LOST: first.get(REVENUE_LOST)}


def price_curve(
    rows: Sequence[Mapping[str, Any]],
    station: str,
    spec: Mapping[str, Any],
    utility: str | None = None,
) -> dict[str, Any]:
    """The curve that priced the station's first arbitrage store (#2102): `price_curve` UPLOADED when the spec or that store carries one,
    NO_MARKET_PRICE_AREA when the engine flagged it (`arbitrage_no_market_price`), else JEPX with its `price_area` (`PRICE_AREA_OF` of the
    station's utility, the register key's prefix when not given) and `fiscal_year` (the spec's weather year). All None without an
    arbitrage store at the station."""
    here = [
        m
        for m in spec.get("modifications") or []
        if m.get("station_id") == station and m.get("dispatch") == "arbitrage"
    ]
    curve, area, year = None, None, None
    if here:
        flagged = any(
            r["station_id"] == station
            and (r["kpi"] == NO_MARKET_PRICE or r["kpi"].endswith(f".{NO_MARKET_PRICE}"))
            for r in rows
        )
        if (
            spec.get("price_yen_per_kwh") is not None
            or here[0].get("price_yen_per_kwh") is not None
        ):
            curve = UPLOADED
        elif flagged:
            curve = NO_MARKET_PRICE_AREA
        else:
            curve = JEPX
            area = PRICE_AREA_OF.get(utility or station.partition("/")[0])
            year = (spec.get("base_case") or {}).get("weather_year")
    return {"price_curve": curve, "price_area": area, "fiscal_year": year}


def first_firm_size(rows: Sequence[Mapping[str, Any]], station: str) -> float | None:
    """The first part's own firm size at the station (#2022): its `0.<type>.firm_size_kw`, or in a run of one part the bare `firm_size_kw`, as
    `connection_rows` reads it; None for a first part that is storage, or a run without the figure."""
    bare, own = _split(rows, station)
    for position, kind, kpi, value in own:
        if position == 0 and kpi == FIRM_ORDER:
            return None if kind == "add_storage" else value
    return None if _combined(own) else bare.get(FIRM_ORDER)


def part_rows(rows: Sequence[Mapping[str, Any]], station: str) -> list[dict[str, Any]]:
    """A combined project's part rows at the station, as the tab reads them: {position, type, kpi, scenario} per part's own KPI of PART_KPIS, by
    position and then the tab's KPI order. None for a run of one part, whose own KPIs are its compare rows."""
    _, own = _split(rows, station)
    if not _combined(own):
        return []
    kept = [o for o in own if o[2] in PART_KPIS and o[3] is not None]
    return [
        {"position": p, "type": t, "kpi": k, "scenario": v}
        for p, t, k, v in sorted(kept, key=lambda o: (o[0], PART_ORDER.index(o[2])))
    ]


def same_base_case(a: Mapping[str, Any] | None, b: Mapping[str, Any] | None) -> bool:
    """The web's `sameBaseCase` (web/src/regions/whatif/compare.ts): one model, alias (champion when none is written) and weather year; a missing one
    is not the same."""
    if not a or not b:
        return False

    def key(c: Mapping[str, Any]) -> tuple[Any, ...]:
        alias = c.get("alias")
        return (c.get("model_name"), "champion" if alias is None else alias, c.get("weather_year"))

    return key(a) == key(b)


def _side_by_side(
    a: Mapping[tuple[Any, ...], Mapping[str, Any]],
    b: Mapping[tuple[Any, ...], Mapping[str, Any]],
    order: Any,
) -> list[dict[str, Any]]:
    """The rows of two runs by key, in `order`: each key's fields, `first` and `second` (None where a run lacks it) and the second less the first."""
    out = []
    for k in sorted({**a, **b}, key=order):
        x, y = (a[k]["scenario"] if k in a else None), (b[k]["scenario"] if k in b else None)
        row = {f: v for f, v in {**b.get(k, {}), **a.get(k, {})}.items() if f != "scenario"}
        out.append(
            row | {"first": x, "second": y, "difference": None if x is None or y is None else y - x}
        )
    return out


def compare_runs(
    first: Mapping[str, Any], second: Mapping[str, Any], station: str
) -> list[dict[str, Any]] | None:
    """The web's `compareRuns`: two runs ({kpis, base_case}) at one station, per KPI either serves {kpi, base, first, second, difference}, base the
    first run's `<kpi>_base`. None when they name different base cases."""
    if not same_base_case(first["base_case"], second["base_case"]):
        return None
    a = {(r["kpi"],): r for r in compare_rows(first["kpis"], station)}
    b = {(r["kpi"],): r for r in compare_rows(second["kpis"], station)}
    rows = _side_by_side(a, b, lambda k: KPIS.index(k[0]))
    return [r | {"base": a.get((r["kpi"],), {}).get("base")} for r in rows]


def compare_run_parts(
    first: Mapping[str, Any], second: Mapping[str, Any], station: str
) -> list[dict[str, Any]] | None:
    """The web's `compareRunParts`: the two runs' part rows paired by position, kind and KPI, in that order; None on different base cases."""
    if not same_base_case(first["base_case"], second["base_case"]):
        return None

    def by(run: Mapping[str, Any]) -> dict[tuple[Any, ...], Mapping[str, Any]]:
        return {(p["position"], p["type"], p["kpi"]): p for p in part_rows(run["kpis"], station)}

    return _side_by_side(by(first), by(second), lambda k: (k[0], k[1], PART_ORDER.index(k[2])))


def _connection(m: Mapping[str, Any]) -> str:
    """An added load's connection; the API leaves the default, firm, unwritten."""
    return str(m.get("connection") or "firm")


def connection_rows(
    rows: Sequence[Mapping[str, Any]], station: str, modifications: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Each added load's and added PV's connection rows at the station, as the tab's `loadConnectionsOf` reads them: {position, type,
    connection, kpi, scenario} for its `firm_size_kw`, its `storage_backed_firm_size_kw` when the run holds storage (#1809) and, for a flexible
    load, its `load_curtailed_*` KPIs, in the order entered and then CONNECTION_ORDER's. An added PV (#1801) has no connection (None): its sizes,
    then its `curtailed_hours` and `curtailed_share` (#1840) when the run has them. A part's own `<position>.<type>.<kpi>`, or the bare name in a run of one part. A part without a firm size (a run from before #1681,
    or #1801 for PV) has none."""
    at = {r["kpi"]: r["value"] for r in rows if r["station_id"] == station}
    # positions count the station's own modifications, as the engine runs each station's (pddt_scenarios.job.station_spec, #1940)
    here = [m for m in modifications if m.get("station_id") == station]
    one = len(here) == 1
    out: list[dict[str, Any]] = []
    for position, m in enumerate(here):
        kind = m.get("type")
        if kind not in ("add_load", "add_pv"):
            continue
        values = {
            k: at.get(f"{position}.{kind}.{k}", at.get(k) if one else None)
            for k in CONNECTION_ORDER
        }
        if values["firm_size_kw"] is None:
            continue
        connection = _connection(m) if kind == "add_load" else None
        kept = (
            list(PV_ROWS)
            if kind == "add_pv"
            else list(CONNECTION_KPIS)
            if connection == "flexible"
            else SIZE_KPIS
        )
        out += [
            {
                "position": position,
                "type": kind,
                "connection": connection,
                "kpi": k,
                "scenario": values[k],
            }
            for k in kept
            if values[k] is not None
        ]
    return out


def file_name(
    spec: Mapping[str, Any],
    built: str,
    digest: str,
    fmt: str,
    stem: str = "whatif",
    second: str | None = None,
) -> str:
    """pddt_<stem>_<station>_<data date>_<spec hash[:8]>.<ext>, the stem `whatif` (the KPI file), `whatif_hourly` (the hourly file),
    `whatif_screening_<SCREEN_NAME>` (the screening file) or `whatif_compare` (a comparison, its second run's hash[:8] after the first's); the station of the first modification, its characters outside
    [A-Za-z0-9_-] as `_`."""
    mods = spec.get("modifications") or [{}]
    station = re.sub(r"[^A-Za-z0-9_-]+", "_", str(mods[0].get("station_id") or "none"))
    tail = digest[:8] if second is None else f"{digest[:8]}_{second[:8]}"
    return f"pddt_{stem}_{station}_{built}_{tail}.{fmt}"


def _entered(v: Any) -> Any:
    """A size as the member entered it: 5000, not the stored 5000.0."""
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _joined(items: Sequence[str], lang: str) -> str:
    """Items joined as the web's `Intl.ListFormat` conjunction joins them: en-GB "A, B and C", ja-JP "A、B、C"."""
    if lang == "ja":
        return "、".join(items)
    return items[0] if len(items) < 2 else f"{', '.join(items[:-1])} and {items[-1]}"


def assumptions(
    copy: Mapping[str, str],
    base_case: Mapping[str, Any] | None,
    margin: float,
    sources: Sequence[Mapping[str, Any]],
    lang: str,
) -> list[tuple[str, str]]:
    """The run's assumptions the header does not already carry, as the tab's `assumptionsOf` gives them and `assumptionsText` writes them
    (`label: value (source)`), in its order: the weather year (none without one), the operating margin in percent, then one line per register
    source (dt/api/register_sources.json's rows) in the request's language, "What-if, assumptions, vintage" where it holds dated files.
    tests/fixtures/scenario_assumption_cases.json holds this and the tab to the same lines."""
    out: list[tuple[str, str]] = []
    year = (base_case or {}).get("weather_year")
    if year is not None:
        out.append(
            ("weather_year", f"{sle.fill(copy[WEATHER_YEAR])}: {year} ({sle.fill(copy[ESTIMATE])})")
        )
    percent = math.floor(margin * 100 + 0.5)  # Intl.NumberFormat's half-expand rounding, no digits
    out.append(("margin", f"{sle.fill(copy[MARGIN])}: {percent}% ({sle.fill(copy[RULE])})"))
    for i, s in enumerate(sources):
        x, dates = s[lang], list(((s.get("vintage") or {}).get(lang) or {}).values())
        value = x["provides"]
        if dates:
            value = sle.fill(copy[VINTAGE], provides=value, dates=_joined(dates, lang))
        out.append((f"source{i}", f"{x['source']}: {value} ({x['publisher']})"))
    return out


def header(
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    built: str,
    digest: str,
    assumed: Sequence[tuple[str, str]] = (),
) -> list[tuple[str, str]]:
    """The header block, every sentence a copy row: the data date, each modification as entered (kind, station, size and unit), an added load's
    connection ("What-if, connection" and its value, joined as the tab's assumptions join a label and its value) and a store's dispatch ("What-if,
    dispatch" and its mode, #1968), the spec hash, the run's
    assumptions (`assumptions`), the What-if caveat, the footer caveat and the terms."""
    return [
        ("title", sle.fill(copy["What-if, file, title"], built=built)),
        *_projects(copy, spec),
        ("spec", sle.fill(copy["What-if, file, spec"], hash=digest)),
        *assumed,
        *_closing(copy),
    ]


def _closing(copy: Mapping[str, str]) -> list[tuple[str, str]]:
    """The header block's last rows, every file's: the What-if caveat, the footer caveat and the terms."""
    return [
        ("caveat", sle.fill(copy["What-if, caveat"])),
        ("footer", sle.fill(copy["Footer, caveat"])),
        ("terms", sle.fill(copy["Series export, terms"])),
    ]


def _projects(copy: Mapping[str, str], spec: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Each modification as entered, an added load's connection, a store's dispatch and an arbitrage store's price curve, as `header` lists them."""
    projects: list[tuple[str, str]] = []
    shared = spec.get("price_yen_per_kwh") is not None
    market = False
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
            line = f"{sle.fill(label)}: {sle.fill(value)}"
            share = m.get("non_firm_share")
            if share is not None and float(share) < 1:  # the API leaves the default, 1, unwritten
                line += f"; {sle.fill(copy['What-if, connection, share'])}: {float(share) * 100:g}"
            projects.append((f"connection{i}", line))
        if m.get("type") == "add_storage":
            mode = DISPATCH_ROW[str(m.get("dispatch") or "reverse_flow")]
            projects.append(
                (f"dispatch{i}", f"{sle.fill(copy['What-if, dispatch'])}: {sle.fill(copy[mode])}")
            )
            # A store's own curve (#2048) is said by its store; one taking the run's curve, or with neither its area's JEPX price (#2102),
            # is said once below.
            if m.get("dispatch") == "arbitrage":
                if m.get("price_yen_per_kwh") is not None:
                    projects.append((f"price{i}", sle.fill(copy[PRICE_CURVE])))
                elif not shared:
                    market = True
    if shared:
        projects.append(("price", sle.fill(copy[PRICE_SHARED])))
    elif market:
        projects.append(("price", sle.fill(copy[PRICE_MARKET])))
    return projects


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
    base. A connection row is an added load's, its KPI labelled by its "What-if, flexible" row, or an added PV's firm size."""
    base, scenario = c.get("base"), c["scenario"]
    return [*_named(copy, s, c), base, scenario, None if base is None else scenario - base]


def _named(copy: Mapping[str, str], s: Mapping[str, Any], c: Mapping[str, Any]) -> list[Any]:
    """A row's first five cells: the station's key, name and area, the KPI's name in the file and its label."""
    rows = PV_ROWS if c.get("type") == "add_pv" and c["kpi"] in PV_ROWS else CONNECTION_KPIS
    label = copy[rows.get(c["kpi"], f"What-if, kpi, {c['kpi']}")]
    if "position" in c:
        kind = copy.get(KIND_ROW.get(c.get("type", "add_load"), ""), c.get("type", "add_load"))
        label = sle.fill(copy["What-if, file, part"], n=c["position"] + 1, kind=kind, kpi=label)
    kpi = _part_kpi(c) if "position" in c else c["kpi"]
    return [s["station_key"], s["name"], s["utility"], kpi, label]


def render(
    fmt: str,
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    *,
    built: str,
    digest: str,
    kpi_rows: Sequence[Mapping[str, Any]],
    register: Sequence[Mapping[str, Any]],
    assumed: Sequence[tuple[str, str]] = (),
) -> tuple[bytes, int]:
    """(the file's bytes, its row count); `assumed` is the header's `assumptions`. GeoJSON is one Feature per station, its geometry the station list's and its properties the CSV's columns, the
    KPIs as `<kpi>.without_project`, `<kpi>.with_project` and `<kpi>.change`, and the part and connection rows as `part<n>.<kpi>`."""
    block = header(copy, spec, built, digest, assumed)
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


def render_compare(
    copy: Mapping[str, str],
    first: Mapping[str, Any],
    second: Mapping[str, Any],
    *,
    built: str,
    register: Sequence[Mapping[str, Any]],
    assumed: Sequence[tuple[str, str]] = (),
) -> tuple[bytes, int]:
    """(the comparison file's bytes, its row count, #1767): two runs on one base case, each {spec, digest, kpis, base_case}, as one CSV of
    COMPARE_COLUMNS. Every station either run names, in the register's order (`stations`); at each, `compare_runs`' rows, then `compare_run_parts`'
    and each added load's connection rows paired by position, as the run file has them. A value a run lacks is an empty cell, never zero; the rows
    are never ordered by a value. The header names each run's spec hash and project lines, then the one base case's `assumptions` (`assumed`)."""
    block = [
        ("title", sle.fill(copy["What-if, file, title"], built=built)),
        ("first", sle.fill(copy[FIRST_RUN], hash=first["digest"])),
        *_projects(copy, first["spec"]),
        ("second", sle.fill(copy[SECOND_RUN], hash=second["digest"])),
        *_projects(copy, second["spec"]),
        *assumed,
        *_closing(copy),
    ]

    def connections(run: Mapping[str, Any], key: str) -> dict[tuple[Any, ...], Mapping[str, Any]]:
        found = connection_rows(run["kpis"], key, run["spec"].get("modifications") or [])
        return {(c["position"], c["kpi"]): c for c in found}

    order = list(CONNECTION_ORDER)
    rows = []
    for s in stations([*first["kpis"], *second["kpis"]], register):
        key = s["station_key"]
        paired = [
            *(compare_runs(first, second, key) or []),
            *(compare_run_parts(first, second, key) or []),
            *_side_by_side(
                connections(first, key),
                connections(second, key),
                lambda k: (k[0], order.index(k[1])),
            ),
        ]
        rows += [
            [*_named(copy, s, c), c.get("base"), c["first"], c["second"], c["difference"]]
            for c in paired
        ]
    return sle.write_csv(block, COMPARE_COLUMNS, rows), len(rows)


def render_screening(
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    *,
    built: str,
    digest: str,
    kpi_rows: Sequence[Mapping[str, Any]],
    register: Sequence[Mapping[str, Any]],
    order: str,
    assumed: Sequence[tuple[str, str]] = (),
    fmt: str = "csv",
) -> tuple[bytes, int]:
    """(the screening file's bytes, its row count, #1957): one CSV row per station of SCREEN_COLUMNS, in `screened`'s order as it gives it, so the
    file's order is the stations route's. `position` counts the counted substations from 1; one not counted has none, and its `note` is the grid's
    member sentence (`sle.FLAG_TO_REASON`, then its "memberReason" row), never the flag code. A null is an empty cell, never zero. The header is
    `header`'s with the order, the page's scope line and the thermal-only caveat before the closing rows. As GeoJSON (#2034), one Feature per
    station in the same order, its geometry the station list's (`sle.geometry_of`, null for a key the register lacks) and its properties the
    CSV's columns, a null kept as null."""
    held = {r["station_key"]: r for r in register}
    found = screened(kpi_rows, held, order, spec)
    counted = sum(1 for s in found if s["counted"])
    block = header(copy, spec, built, digest, assumed)
    rows_of = DESCENDING_ROWS.get(order)
    extra = [
        (
            "order",
            sle.fill(copy[rows_of[0]])
            if rows_of
            else sle.fill(copy[ORDER_ROW], kpi=copy[f"What-if, kpi, {order}"]),
        ),
        (
            "scope",
            sle.fill(copy[rows_of[1] if rows_of else SCOPE], counted=counted, n=len(found)),
        ),
    ]
    if counted < len(found):
        extra.append(("scope rest", sle.fill(copy[SCOPE_REST], rest=len(found) - counted)))
    extra.append(("sites caveat", sle.fill(copy[SITES_CAVEAT])))
    at = next(i for i, (k, _) in enumerate(block) if k == "caveat")
    block[at:at] = extra
    rows, shapes = [], []
    for position, s in enumerate(found, start=1):
        r = held.get(s["station_id"]) or {}
        shapes.append(sle.geometry_of(r) if r and fmt == "geojson" else None)
        code = sle.FLAG_TO_REASON.get(s["reason"] or "")
        note = sle.fill(copy[sle.REASON_ROW[code]]) if code else None
        values = [s["kpis"][k][p] for k in SCREEN_KPIS for p in ("base", "scenario", "change")]
        rows.append(
            [
                position if s["counted"] else None,
                s["station_id"],
                r.get("name"),
                r.get("utility"),
                s["counted"],
                note,
                *values,
                s[FIRM_ORDER],
                s[REVENUE_ORDER],
                s[REVENUE_LOST],
                s["price_curve"],
                s["price_area"],
            ]
        )
    if fmt == "geojson":
        features = zip(shapes, rows, strict=True)
        return sle.write_geojson(block, built, SCREEN_COLUMNS, features), len(rows)
    return sle.write_csv(block, SCREEN_COLUMNS, rows), len(rows)


def render_hourly(
    copy: Mapping[str, str],
    spec: Mapping[str, Any],
    *,
    built: str,
    digest: str,
    hourly_rows: Sequence[Mapping[str, Any]],
    base: Mapping[str, Any] | None,
    register: Sequence[Mapping[str, Any]],
    assumed: Sequence[tuple[str, str]] = (),
    fiscal_year: int,
) -> tuple[bytes, int]:
    """(the hourly file's bytes, its row count): every hour of the year at every station of `hourly_rows`, in the register's order as `stations` gives
    it. The year is `fiscal_year`, the served run's (its build record's, `PubStore.fiscal_year`). The change, curtailed and storage columns are the run's as stored, a null (a run served before the curtailment profiles or the storage operating
    profile) an empty cell. `base` is {station key: the served year's net flow in MW, NaN where an hour has none} when
    the run's base case is the served one, else None: the without and with columns are then empty and the header says why (#1488). A missing hour, or
    a station without a served year, is an empty cell, never zero. Rows are made a station at a time into the station list's one CSV writer."""
    block = header(copy, spec, built, digest, assumed)
    extra = [
        ("sign", sle.fill(copy["Series export, sign"])),
        ("curtailed", sle.fill(copy[CURTAILED])),
        ("storage", sle.fill(copy[STORAGE])),
    ]
    if base is None:
        extra.append(("base case", sle.fill(copy[DIFFERENT_BASE_CASE])))
    at = next(i for i, (k, _) in enumerate(block) if k == "caveat") + 1
    block[at:at] = extra
    by_station: dict[str, dict[int, Mapping[str, Any]]] = {}
    for r in hourly_rows:
        by_station.setdefault(r["station_id"], {})[int(r["hour"])] = r
    keys = [s["station_key"] for s in stations(hourly_rows, register)]
    n_hours = fiscal_year_hours(fiscal_year)
    stamps = [series_export.hour_jst(h, fiscal_year) for h in range(n_hours)]

    def rows() -> Iterator[list[Any]]:
        for key in keys:
            hours, year = by_station[key], None if base is None else base.get(key)
            for h in range(n_hours):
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
                    r.get("storage_kw"),
                    r.get("storage_soc_kwh"),
                ]

    return sle.write_csv(block, HOURLY_COLUMNS, rows()), len(keys) * n_hours


def render_hourly_compare(
    copy: Mapping[str, str],
    first: Mapping[str, Any],
    second: Mapping[str, Any],
    *,
    built: str,
    base: Mapping[str, Any] | None,
    register: Sequence[Mapping[str, Any]],
    assumed: Sequence[tuple[str, str]] = (),
    fiscal_year: int,
) -> tuple[bytes, int]:
    """(the hourly comparison file's bytes, its row count, #2168): two runs on one base case, each {spec, digest, hourly}, as one CSV of
    HOURLY_COMPARE_COLUMNS, every hour of the year at every station either run holds, in the register's order (`stations`). `base` is
    `render_hourly`'s: None leaves the without and with columns empty and the header says why. The change and difference columns are filled wherever
    both hours exist; a value a run lacks is an empty cell, never zero, and no row is ordered by a value. The header is `render_compare`'s block with
    `render_hourly`'s sign and curtailed lines after the What-if caveat."""
    block = [
        ("title", sle.fill(copy["What-if, file, title"], built=built)),
        ("first", sle.fill(copy[FIRST_RUN], hash=first["digest"])),
        *_projects(copy, first["spec"]),
        ("second", sle.fill(copy[SECOND_RUN], hash=second["digest"])),
        *_projects(copy, second["spec"]),
        *assumed,
        *_closing(copy),
    ]
    extra = [
        ("sign", sle.fill(copy["Series export, sign"])),
        ("curtailed", sle.fill(copy[CURTAILED])),
    ]
    if base is None:
        extra.append(("base case", sle.fill(copy[DIFFERENT_BASE_CASE])))
    at = next(i for i, (k, _) in enumerate(block) if k == "caveat") + 1
    block[at:at] = extra
    held: list[dict[str, dict[int, Mapping[str, Any]]]] = [{}, {}]
    for side, run in zip(held, (first, second), strict=True):
        for r in run["hourly"]:
            side.setdefault(r["station_id"], {})[int(r["hour"])] = r
    keys = [s["station_key"] for s in stations([*first["hourly"], *second["hourly"]], register)]
    n_hours = fiscal_year_hours(fiscal_year)
    stamps = [series_export.hour_jst(h, fiscal_year) for h in range(n_hours)]

    def rows() -> Iterator[list[Any]]:
        for key in keys:
            a, b = held[0].get(key, {}), held[1].get(key, {})
            year = None if base is None else base.get(key)
            for h in range(n_hours):
                x, y = a.get(h, {}), b.get(h, {})
                cx, cy = x.get("net_flow_kw"), y.get("net_flow_kw")
                without = None
                if year is not None and not math.isnan(year[h]):
                    without = float(year[h]) * KW_PER_MW
                yield [
                    key,
                    stamps[h],
                    without,
                    None if without is None or cx is None else without + cx,
                    None if without is None or cy is None else without + cy,
                    cx,
                    cy,
                    None if cx is None or cy is None else cy - cx,
                    x.get("pv_curtailed_kw"),
                    y.get("pv_curtailed_kw"),
                    x.get("load_curtailed_kw"),
                    y.get("load_curtailed_kw"),
                ]

    return sle.write_csv(block, HOURLY_COMPARE_COLUMNS, rows()), len(keys) * n_hours


def _part_kpi(p: Mapping[str, Any]) -> str:
    """A part row's name in the file: `part<n>.<kpi>`, n counted from 1 in the order entered."""
    return f"part{p['position'] + 1}.{p['kpi']}"


def _part_order(name: str) -> tuple[int, int]:
    """A part column's place: by part, then the tab's KPI order with the connection figures after it."""
    part, _, kpi = name.partition(".")
    return int(part[4:]), (*PART_ORDER, *CONNECTION_ORDER).index(kpi)
