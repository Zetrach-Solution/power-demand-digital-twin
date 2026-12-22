"""The one loader: every file the estimator and its evaluation read, from a configured location.

Nothing else in the package opens an input file. `InputLocation` says where the files are (the
caller's configuration: the command line, or the MLflow model's `model_config`); `load_inputs`
reads the 26 public input files of the estimate, `load_truth` the two ground-truth files of the
calibration area, and each frame is checked against its schema (schemas.py) as it is read. The
two directories are kept apart on purpose: the estimate's inputs hold no substation-level
measurement of load, and only `fit` and the evaluation read the truth.

The line flows are the bulk of the data (74 million rows): they are read one area at a time, when
the feature step asks for that area, and not held.

The folder holds one fiscal year. Its year is the one its MANIFEST.json names (the export's), or,
for a folder with no manifest, the year of its area PV potential's hours; a request for another
year is refused, naming both. The hour grid follows the year (`hours`).
"""

from __future__ import annotations

import datetime
import json
import pathlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import pandas as pd
from pydantic import BaseModel, ConfigDict

from . import schemas
from .config import AREAS

MANIFEST = "MANIFEST.json"


def hours(fiscal_year: int) -> pd.DatetimeIndex:
    """The fiscal year's hour grid, Japan time: 1 April 00:00 to 31 March 23:00 (8,784 hours with 29 February)."""
    days = (datetime.date(fiscal_year + 1, 4, 1) - datetime.date(fiscal_year, 4, 1)).days
    return pd.date_range(f"{fiscal_year:04d}-04-01", periods=24 * days, freq="h")


def fiscal_year_of(stamps) -> int:
    """The one fiscal year (April to March) the hours fall in; ValueError when they span none or several."""
    s = pd.DatetimeIndex(stamps)
    years = sorted(set((s.year - (s.month < 4)).tolist()))
    if len(years) != 1:
        raise ValueError(f"the hours fall in fiscal years {years}, not in one")
    return int(years[0])


def manifest_year(folder: pathlib.Path | str) -> int | None:
    """The fiscal year the folder's MANIFEST.json names (the export's), or None."""
    path = pathlib.Path(folder) / MANIFEST
    if not path.is_file():
        return None
    year = json.loads(path.read_text(encoding="utf-8")).get("fiscal_year")
    return None if year is None else int(year)


class InputLocation(BaseModel):
    """Where the input files are: `inputs` holds the public inputs, `truth` the ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    inputs: pathlib.Path
    truth: pathlib.Path | None = None


# The public inputs: (attribute, file name, schema). Plus line_flows/<AREA>.parquet, one per area.
INPUT_FILES = (
    ("capacity_tables", "capacity_tables.parquet", schemas.CAPACITY_TABLES),
    ("substation_locations", "substation_locations.parquet", schemas.SUBSTATION_LOCATIONS),
    ("grid_cells", "grid_cells.parquet", schemas.GRID_CELLS),
    ("population_census", "population_census_cells.parquet", schemas.POPULATION_CENSUS),
    ("economic_census", "economic_census_cells.parquet", schemas.ECONOMIC_CENSUS),
    ("pv_residential", "pv_capacity_residential_cells.parquet", schemas.PV_CAPACITY_CELLS),
    ("pv_commercial", "pv_capacity_commercial_cells.parquet", schemas.PV_CAPACITY_CELLS),
    ("pv_registry_size_bands", "pv_registry_size_bands.parquet", schemas.PV_REGISTRY_SIZE_BANDS),
    ("area_pv_potential", "area_pv_potential.parquet", schemas.AREA_PV_POTENTIAL),
    ("area_pv_curtailment", "area_pv_curtailment.parquet", schemas.AREA_PV_CURTAILMENT),
    ("area_aggregates", "area_aggregates.parquet", schemas.AREA_AGGREGATES),
    ("tokyo_line_endpoints", "tokyo_line_endpoints.parquet", schemas.TOKYO_LINE_ENDPOINTS),
    ("tokyo_circuit_members", "tokyo_circuit_members.parquet", schemas.TOKYO_CIRCUIT_MEMBERS),
    ("tokyo_circuit_grades", "tokyo_circuit_grades.parquet", schemas.TOKYO_CIRCUIT_GRADES),
    (
        "tokyo_circuit_connections",
        "tokyo_circuit_connections.parquet",
        schemas.TOKYO_CIRCUIT_CONNECTIONS,
    ),
    (
        "tokyo_duplicate_line_series",
        "tokyo_duplicate_line_series.parquet",
        schemas.TOKYO_DUPLICATE_LINE_SERIES,
    ),
)
TRUTH_FILES = (
    ("tokyo_transformer_flows", "tokyo_transformer_flows.parquet", schemas.TOKYO_TRANSFORMER_FLOWS),
    ("tokyo_truth_name_map", "tokyo_truth_name_map.parquet", schemas.TOKYO_TRUTH_NAME_MAP),
)


def _read(path: pathlib.Path, schema) -> pd.DataFrame:
    return schema.validate(pd.read_parquet(path))


class LineFlows(Mapping):
    """line_flows/<AREA>.parquet, read and checked when an area is asked for; nothing is kept."""

    def __init__(self, folder: pathlib.Path, areas: tuple[str, ...]):
        self.folder, self.areas = folder, tuple(areas)

    def __getitem__(self, area: str) -> pd.DataFrame:
        if area not in self.areas:
            raise KeyError(area)
        return _read(self.folder / f"{area}.parquet", schemas.LINE_FLOWS)

    def __iter__(self) -> Iterator[str]:
        return iter(self.areas)

    def __len__(self) -> int:
        return len(self.areas)


@dataclass(frozen=True)
class RawInputs:
    """The public inputs, one frame per file (INPUTS.md of the clean-room repository)."""

    capacity_tables: pd.DataFrame
    substation_locations: pd.DataFrame
    grid_cells: pd.DataFrame
    population_census: pd.DataFrame
    economic_census: pd.DataFrame
    pv_residential: pd.DataFrame
    pv_commercial: pd.DataFrame
    pv_registry_size_bands: pd.DataFrame
    area_pv_potential: pd.DataFrame
    area_pv_curtailment: pd.DataFrame
    area_aggregates: pd.DataFrame
    tokyo_line_endpoints: pd.DataFrame
    tokyo_circuit_members: pd.DataFrame
    tokyo_circuit_grades: pd.DataFrame
    tokyo_circuit_connections: pd.DataFrame
    tokyo_duplicate_line_series: pd.DataFrame
    line_flows: Mapping[str, pd.DataFrame]
    fiscal_year: int

    @property
    def hours(self) -> pd.DatetimeIndex:
        return hours(self.fiscal_year)


@dataclass(frozen=True)
class RawTruth:
    """The calibration area's ground truth: Tokyo's transformer flows and their name map."""

    tokyo_transformer_flows: pd.DataFrame
    tokyo_truth_name_map: pd.DataFrame


def load_inputs(
    location: InputLocation, areas: tuple[str, ...] = AREAS, fiscal_year: int | None = None
) -> RawInputs:
    """Read the public inputs of the folder's fiscal year, refusing a request for another (`fiscal_year`); the line flows of
    `areas` are read later, one area at a time."""
    root = pathlib.Path(location.inputs)
    if not (root / "capacity_tables.parquet").exists():
        raise FileNotFoundError(f"no inputs under {root}")
    frames = {name: _read(root / file, schema) for name, file, schema in INPUT_FILES}
    held = manifest_year(root)
    if held is None:
        held = fiscal_year_of(frames["area_pv_potential"].hour)
    if fiscal_year is not None and int(fiscal_year) != held:
        raise ValueError(
            f"FY{fiscal_year} was requested, but the input folder {root} holds FY{held}"
        )
    return RawInputs(
        **frames, line_flows=LineFlows(root / "line_flows", tuple(areas)), fiscal_year=held
    )


def load_truth(location: InputLocation | pathlib.Path | str) -> RawTruth:
    """Read the ground truth: from `location.truth`, or from the folder given."""
    folder = location.truth if isinstance(location, InputLocation) else location
    if folder is None:
        raise ValueError("the input location names no ground-truth folder")
    root = pathlib.Path(folder)
    return RawTruth(**{name: _read(root / file, schema) for name, file, schema in TRUTH_FILES})


def hourly(series: pd.Series, grid: pd.DatetimeIndex) -> pd.Series:
    """Put a series on the hour grid; an hour with no value is NaN."""
    return series[~series.index.duplicated(keep="first")].reindex(grid)
