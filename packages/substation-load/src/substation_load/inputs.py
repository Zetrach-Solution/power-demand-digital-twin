"""Readers for the input files described in INPUTS.md.

The estimator reads only `data/inputs`. The calibration-area ground truth lives in `data/truth`,
and the readers for it are in `truth.py`, which no estimation module imports.
"""
from __future__ import annotations

import pathlib

import pandas as pd

HOURS = pd.date_range("2024-04-01", periods=8760, freq="h")   # FY2024, Japan time


class Inputs:
    def __init__(self, root: pathlib.Path | str):
        self.root = pathlib.Path(root)
        if not (self.root / "capacity_tables.parquet").exists():
            raise FileNotFoundError(f"no inputs under {self.root}; see INPUTS.md")

    def _read(self, name: str, **kw) -> pd.DataFrame:
        return pd.read_parquet(self.root / name, **kw)

    def capacity_tables(self) -> pd.DataFrame:
        return self._read("capacity_tables.parquet")

    def substation_locations(self) -> pd.DataFrame:
        return self._read("substation_locations.parquet")

    def grid_cells(self) -> pd.DataFrame:
        return self._read("grid_cells.parquet")

    def population_census(self) -> pd.DataFrame:
        return self._read("population_census_cells.parquet")

    def economic_census(self) -> pd.DataFrame:
        return self._read("economic_census_cells.parquet")

    def pv_capacity_cells(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        return (self._read("pv_capacity_residential_cells.parquet"),
                self._read("pv_capacity_commercial_cells.parquet"))

    def pv_registry_size_bands(self) -> pd.DataFrame:
        return self._read("pv_registry_size_bands.parquet").set_index("utility")

    def area_pv_potential(self, area: str) -> pd.Series:
        """Hourly PV output potential of all registered PV in the area, MW."""
        d = self._read("area_pv_potential.parquet", filters=[("utility", "==", area)])
        return d.set_index("hour")["pv_potential_mw"].sort_index()

    def area_pv_curtailment(self, area: str) -> pd.Series:
        d = self._read("area_pv_curtailment.parquet", filters=[("utility", "==", area)])
        return d.set_index("hour")["pv_curtail_mw"].sort_index()

    def line_flows(self, area: str) -> pd.DataFrame:
        return pd.read_parquet(self.root / "line_flows" / f"{area}.parquet")

    def area_aggregates(self) -> pd.DataFrame:
        return self._read("area_aggregates.parquet").set_index("utility")

    # Tokyo system records
    def tokyo_line_endpoints(self) -> pd.DataFrame:
        return self._read("tokyo_line_endpoints.parquet")

    def tokyo_circuit_members(self) -> pd.DataFrame:
        return self._read("tokyo_circuit_members.parquet")

    def tokyo_circuit_grades(self) -> pd.DataFrame:
        return self._read("tokyo_circuit_grades.parquet")

    def tokyo_circuit_connections(self) -> pd.DataFrame:
        return self._read("tokyo_circuit_connections.parquet")

    def tokyo_duplicate_line_series(self) -> set[str]:
        return set(self._read("tokyo_duplicate_line_series.parquet").equipment_id)


def hourly(series: pd.Series) -> pd.Series:
    """Put a series on the FY2024 hour grid; an hour with no value is NaN."""
    return series[~series.index.duplicated(keep="first")].reindex(HOURS)
