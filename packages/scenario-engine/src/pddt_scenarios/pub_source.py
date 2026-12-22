"""The base case of a resolved model version, from its published build in pgdt_pub (decision 0081 points 1 and 4).

`PubBaseCaseSource` is the one object of the entry-point group `pddt.base_cases` (`job.installed_source`), through `from_env`. A model version's
build is the newest `metadata.build_info` row whose `estimate_version` is `<model_name>.<version>`, the form
`dt/publish/build_record.py` writes (`champion_provenance`); a version that was never published, a challenger among them, has no base case.

The station's hourly net flow, demand and PV are the build's `pub.station_series` (`net`, `gross`, `pv`: float16 MW, net below zero
as export), widened to float64 kW; its operating capacity is `pub.station.operating_capacity_mw`, read as kVA at unity power factor. Float16 keeps
about three significant digits, enough for a screening delta.

It logs in as `pub_scenario_runner` over the run store's DSN file (`job.runner_dsn`) and refuses any other role
(migrate_pub_202612181611 grants that role its reads). Every value is bound.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from pddt_scenarios import job
from pddt_scenarios.base_case import BaseCase, Series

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

    def __init__(self, dsn: str, *, connect: Callable[[str], Any] | None = None) -> None:
        if not dsn:
            raise RuntimeError(f"{job.DSN_FILE_VAR}: the DSN file is empty")
        self.dsn = dsn
        self.connect = connect or job._pg_connect
        self._conn: Any = None
        self._builds: dict[tuple[str, str], str] = {}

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


def _kw(blob: Any) -> Series:
    """Float16 MW bytes, little-endian (the form of dt/api/store.py), as float64 kW."""
    return np.frombuffer(bytes(blob), dtype="<f2").astype(np.float64) * KW_PER_MW
