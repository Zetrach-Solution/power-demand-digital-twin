"""The base case of a resolved model version, from its published build in pgdt_pub (decision 0081 points 1 and 4).

`PubBaseCaseSource` is the one object of the entry-point group `pddt.base_cases` (`job.installed_source`), through `from_env`. A model version's
build is the newest `metadata.build_info` row whose `estimate_version` is `<model_name>.<version>`, the form
`dt/publish/build_record.py` writes (`champion_provenance`); a version that was never published, a challenger among them, has no base case.

The station's hourly net flow, demand and PV are the build's `pub.station_series` (`net`, `gross`, `pv`: float16 MW, net below zero
as export), widened to float64 kW; its operating capacity is `pub.station.operating_capacity_mw`, read as kVA at unity power factor. Float16 keeps
about three significant digits, enough for a screening delta.

The station's area price (`area_price`) is the build's `pub.area_price` for the station's utility (#2095), JEPX's day-ahead price per
30-minute slot, as the hour's mean of its two slots; OKINAWA has no row.

It logs in as `pub_scenario_runner` over the run store's DSN file (`job.runner_dsn`) and refuses any other role
(migrate_pub_202612181611 grants that role its reads). Every value is bound. `headroom_inputs` reads what the base case's headroom plan of a
published build needs (migrate_pub_202612211300), for the tier-1 step `dt.publish.base_case_headroom.main`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from pddt_scenarios import job
from pddt_scenarios.base_case import HOURS, AreaPrice, BaseCase, Series

# the composition and the weather year live in the spec module, the one the API may import (decision 0081 point 5.2)
from pddt_scenarios.spec import PUBLISHED_WEATHER_YEAR, build_version
from pddt_scenarios.tracking import ResolvedBaseCase

__all__ = ["KW_PER_MW", "PUBLISHED_WEATHER_YEAR", "PubBaseCaseSource"]

KW_PER_MW = 1000.0


class PubBaseCaseSource:
    """`job.BaseCaseSource` over the published builds. `connect` is injectable."""

    BUILD = (
        "SELECT run_id FROM metadata.build_info WHERE estimate_version = %s "
        "ORDER BY built_at DESC, run_id DESC LIMIT 1"
    )
    SERIES = (
        "SELECT q.net, q.gross, q.pv, s.operating_capacity_mw FROM pub.station_series q "
        "LEFT JOIN pub.station s ON s.run_id = q.run_id AND s.station_key = q.station_key "
        "WHERE q.run_id = %s AND q.station_key = %s"
    )

    # The headroom's inputs of one published build (decision 0081 point 7; migrate_pub_202612211300 grants the reads), in the shape
    # dt.publish.headroom.plan_rows takes. The real capacity is read as its text, as the retired headroom loader read it, so the plan's
    # arithmetic starts from the same double.
    BUILD_INFO = (
        "SELECT estimate_version, to_char(built_at AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD') AS as_of "
        "FROM metadata.build_info WHERE run_id = %s"
    )
    DEFINITIONS = (
        "SELECT name, value FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s)"
    )
    ROSTER = (
        "SELECT s.station_key AS key, s.utility AS area, s.operating_capacity_mw::text AS operating_capacity_mw, "
        "s.operating_capacity_source, s.rank_eligible_member AS member, s.reverse_eligible, i.load_eligible, i.layer, "
        "i.series_basis, i.ineligible_reason, i.radius_km FROM pub.station s JOIN pub_internal.station_internal i "
        "ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = %s"
    )
    NETS = "SELECT station_key, net FROM pub.station_series WHERE run_id = %s AND net IS NOT NULL"
    # The JEPX day-ahead price of one utility's price area in one build (#2095), per 30-minute slot in delivery order.
    AREA_PRICE = (
        "SELECT price_area, price_yen_per_kwh FROM pub.area_price WHERE run_id = %s AND utility = %s "
        "ORDER BY delivery_date, slot"
    )

    def __init__(self, dsn: str, *, connect: Callable[[str], Any] | None = None) -> None:
        if not dsn:
            raise RuntimeError(f"{job.DSN_FILE_VAR}: the DSN file is empty")
        self.dsn = dsn
        self.connect = connect or job._pg_connect
        self._conn: Any = None
        self._builds: dict[tuple[str, str], str] = {}
        self._prices: dict[tuple[str, str], AreaPrice | None] = {}

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> PubBaseCaseSource:
        """The source over the DSN in the file `PGDT_PUB_DSN_RUNNER_FILE` names: the entry point."""
        return cls(job.runner_dsn(env))

    def _rows(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        if self._conn is None:
            self._conn = job.connect_as_runner(self.dsn, self.connect)
        return list(self._conn.execute(sql, params).fetchall())

    def area_of(self, station_id: str) -> str:
        """The utility of a register key `UTILITY/station_id`; a bare id is ambiguous across utilities and raises ValueError."""
        utility, sep, local = station_id.partition("/")
        if not (sep and utility and local):
            raise ValueError(
                f"station {station_id!r}: give the register key UTILITY/station_id, a register id is unique only within its utility"
            )
        return utility

    def build(self, resolved: ResolvedBaseCase) -> str:
        """The run id of the newest published build of the resolved version, looked up once per version."""
        key = (resolved.model_name, resolved.version)
        if key not in self._builds:
            rows = self._rows(self.BUILD, (build_version(resolved.model_name, resolved.version),))
            if not rows:
                raise LookupError(f"no published build of {resolved.model_uri}")
            self._builds[key] = rows[0]["run_id"]
        return self._builds[key]

    def base_case(self, resolved: ResolvedBaseCase, station_id: str) -> BaseCase:
        if resolved.weather_year != PUBLISHED_WEATHER_YEAR:
            raise ValueError(
                f"weather year {resolved.weather_year}: a published build is FY{PUBLISHED_WEATHER_YEAR} weather only"
            )
        self.area_of(station_id)
        run_id = self.build(resolved)
        rows = self._rows(self.SERIES, (run_id, station_id))
        if not rows or any(rows[0][c] is None for c in ("net", "gross", "pv")):
            raise LookupError(f"station {station_id}: no published series in build {run_id}")
        r = rows[0]
        if r["operating_capacity_mw"] is None:
            raise ValueError(f"station {station_id}: no operating capacity in build {run_id}")
        return BaseCase(
            station_id=station_id,
            net_flow_kw=_kw(r["net"]),
            demand_kw=_kw(r["gross"]),
            pv_kw=_kw(r["pv"]),
            capacity_kva=float(r["operating_capacity_mw"]) * KW_PER_MW,
        )

    def area_price(self, resolved: ResolvedBaseCase, station_id: str) -> AreaPrice | None:
        """The JEPX day-ahead price of the station's utility area in the resolved version's build, read once per (build, utility): each
        hour the mean of its two 30-minute slots (slot 1 is 00:00-00:30 JST, so hour 0 is 1 April 00:00). None when the build holds no row
        for the utility (OKINAWA, which JEPX does not price, or a build sealed before #2095). Raises ValueError, naming the build and the
        utility, for a row count other than two per hour of the fiscal year or more than one price area: a fault, never the outcome."""
        utility = self.area_of(station_id)
        run_id = self.build(resolved)
        key = (run_id, utility)
        if key not in self._prices:
            rows = self._rows(self.AREA_PRICE, (run_id, utility))
            self._prices[key] = _area_price(rows, run_id, utility, resolved.weather_year)
        return self._prices[key]

    def headroom_inputs(self, base_run: str, definitions: Sequence[str]) -> dict[str, Any]:
        """What the headroom plan of the published build `base_run` reads: its model version and JST build date (`as_of`), the named
        build `definitions` it records, its roster (pub.station with the station's internal facts) and each station's float16 net series."""
        info = self._rows(self.BUILD_INFO, (base_run,))
        if not info:
            raise LookupError(f"build {base_run} is not in metadata.build_info")
        if not info[0]["estimate_version"]:
            raise LookupError(f"build {base_run} records no estimate_version")
        roster = [
            {
                **r,
                "operating_capacity_mw": None
                if r["operating_capacity_mw"] is None
                else float(r["operating_capacity_mw"]),
            }
            for r in self._rows(self.ROSTER, (base_run,))
        ]
        return {
            "model_version": info[0]["estimate_version"],
            "as_of": info[0]["as_of"],
            "definitions": {
                r["name"]: r["value"]
                for r in self._rows(self.DEFINITIONS, (base_run, list(definitions)))
            },
            "roster": roster,
            "nets": {r["station_key"]: bytes(r["net"]) for r in self._rows(self.NETS, (base_run,))},
        }


def _area_price(
    rows: Sequence[dict[str, Any]], run_id: str, utility: str, fiscal_year: int
) -> AreaPrice | None:
    """The hourly area price of one utility's slot rows, in delivery order; None for no row."""
    if not rows:
        return None
    areas = {r["price_area"] for r in rows}
    if len(areas) != 1:
        raise ValueError(
            f"build {run_id}, utility {utility}: {len(areas)} price areas in pub.area_price, not one"
        )
    if len(rows) != 2 * HOURS:
        raise ValueError(
            f"build {run_id}, utility {utility}: {len(rows)} slots in pub.area_price, not {2 * HOURS} "
            f"(two per hour of FY{fiscal_year})"
        )
    slots = np.array([float(r["price_yen_per_kwh"]) for r in rows], dtype=np.float64)
    return AreaPrice(areas.pop(), fiscal_year, slots.reshape(HOURS, 2).mean(axis=1))


def _kw(blob: Any) -> Series:
    """Float16 MW bytes, little-endian (the form of dt/api/store.py), as float64 kW."""
    return np.frombuffer(bytes(blob), dtype="<f2").astype(np.float64) * KW_PER_MW
