"""The schemas of every frame the package reads, builds or returns, as pandera DataFrameSchemas.

Inputs (inputs.py checks each file as it reads it): the 26 public files and the two ground-truth
files, one schema per kind. Features (features.py): the typed frames the estimator's `fit` and
`predict` take. Output: the hourly frame `predict` returns, which the MLflow signature mirrors
(pyfunc.py). A schema names the columns the package uses and their types; a file may carry more
columns (`strict=False`), and no check changes a value (`coerce=False`).
"""

from __future__ import annotations

import pandera.pandas as pa


# Column kinds. Each is a factory: a pandera Column takes its name when a schema is built, so one
# Column object is never shared between two columns.
def String() -> pa.Column:  # text that may be missing
    return pa.Column(str, nullable=True)


def Text() -> pa.Column:  # text that is always there
    return pa.Column(str)


def Float() -> pa.Column:  # float64, NaN allowed
    return pa.Column(float, nullable=True)


def Measure() -> pa.Column:  # float64, never NaN
    return pa.Column(float)


def Int() -> pa.Column:
    return pa.Column(int)


def Bool() -> pa.Column:
    return pa.Column(bool)


def Hour() -> pa.Column:  # the files store the hour at millisecond resolution
    return pa.Column("datetime64[ms]")


# The hour grid of a fiscal year (inputs.hours) at pandas' default resolution for a date range.
HOUR_GRID = "datetime64[us]"


def _frame(schema_name: str, /, **columns) -> pa.DataFrameSchema:
    return pa.DataFrameSchema(
        {k: kind() for k, kind in columns.items()}, name=schema_name, strict=False, coerce=False
    )


# ---- inputs -------------------------------------------------------------------------------------
CAPACITY_TABLES = _frame(
    "capacity_tables",
    utility=Text,
    official_code=String,
    name=String,
    pri_kv=String,
    sec_kv=String,
    equip_mw=Float,
    opcap_mw=Float,
)
SUBSTATION_LOCATIONS = _frame(
    "substation_locations",
    utility=Text,
    station_id=Text,
    station_name=String,
    opcap_mva=Float,
    lat=Float,
    lon=Float,
)
GRID_CELLS = _frame("grid_cells", mesh_code=Int, utility=Text)
POPULATION_CENSUS = _frame("population_census_cells", mesh_code=Int, households=Float)
ECONOMIC_CENSUS = _frame(
    "economic_census_cells",
    mesh_code=Int,
    employees=Float,
    manufacturing_employees=Float,
    establishments=Float,
)
PV_CAPACITY_CELLS = _frame("pv_capacity_cells", mesh_code=Int, pv_kw=Float)
PV_REGISTRY_SIZE_BANDS = _frame(
    "pv_registry_size_bands",
    utility=Text,
    below_10kw_mw=Float,
    from_10_to_50kw_mw=Float,
    from_50kw_to_2mw_mw=Float,
    from_2mw_mw=Float,
)
AREA_PV_POTENTIAL = _frame("area_pv_potential", utility=Text, hour=Hour, pv_potential_mw=Float)
AREA_PV_CURTAILMENT = _frame("area_pv_curtailment", utility=Text, hour=Hour, pv_curtail_mw=Float)
AREA_AGGREGATES = _frame(
    "area_aggregates", utility=Text, manufacturing_share=Float, households_per_mw=Float
)
LINE_FLOWS = _frame(
    "line_flows",
    utility=Text,
    equipment_id=Text,
    equipment_no=String,
    equipment_name=String,
    flow_positive_dir=String,
    scope=String,
    hour=Hour,
    flow_mw=Float,
)
TOKYO_LINE_ENDPOINTS = _frame(
    "tokyo_line_endpoints",
    equipment_id=Text,
    header=String,
    metering_station=String,
    is_line=Bool,
    far_end=String,
    far_end_resolved=Bool,
)
TOKYO_CIRCUIT_MEMBERS = _frame(
    "tokyo_circuit_members", busbar=Text, circuit=Text, substation=String
)
TOKYO_CIRCUIT_GRADES = _frame(
    "tokyo_circuit_grades", busbar=Text, circuit=Text, kind=String, grade=String
)
TOKYO_CIRCUIT_CONNECTIONS = _frame(
    "tokyo_circuit_connections", busbar=Text, circuit=Text, direct_customers=Float, generators=Float
)
TOKYO_DUPLICATE_LINE_SERIES = _frame("tokyo_duplicate_line_series", equipment_id=Text)

# ---- ground truth (calibration area) ------------------------------------------------------------
TOKYO_TRANSFORMER_FLOWS = _frame(
    "tokyo_transformer_flows", station_name=Text, hour=Hour, flow_mw=Float
)
TOKYO_TRUTH_NAME_MAP = _frame("tokyo_truth_name_map", station_name=Text, substation=Text)

# ---- features -----------------------------------------------------------------------------------
# The substations of the estimate: capacity, supply-area covariates, PV capacity after the hosting
# bound (pv_*_mw) and before it (pv_*registered_mw). A substation without cells has NaN covariates.
SUBSTATION_FEATURES = _frame(
    "substation_features",
    utility=Text,
    substation=Text,
    name=String,
    capacity_mw=Measure,
    households=Float,
    employees=Float,
    manufacturing_employees=Float,
    tertiary_employees=Float,
    establishments=Float,
    pv_res_mw=Float,
    pv_com_mw=Float,
    pv_mw=Float,
    pv_registered_mw=Float,
    pv_res_registered_mw=Float,
    has_cells=Bool,
)
# Every distribution substation of the capacity tables, located or not (the calibration-area load
# factor's denominator is the listed capacity).
LISTED_SUBSTATIONS = _frame(
    "listed_substations", utility=Text, substation=Text, name=String, capacity_mw=Measure
)
# Per area: the census aggregates of Eq. (lambdaarea) and the visible share of PV capacity.
AREA_FEATURES = pa.DataFrameSchema(
    {
        "manufacturing_share": Float(),
        "households_per_mw": Float(),
        "visible_share": Float(),
    },
    index=pa.Index(str, name="utility", unique=True),
    name="area_features",
    strict=False,
    coerce=False,
)
# Hours x substations: a nodal residual or a reference profile, MW, on the inputs' hour grid.
HOURLY_BY_SUBSTATION = pa.DataFrameSchema(
    {".+": pa.Column(float, regex=True)},
    index=pa.Index(HOUR_GRID, unique=True),
    name="hourly_by_substation",
    strict=False,
    coerce=False,
)
# The calibration target: metered annual mean load of each Tokyo substation, MW.
CALIBRATION_TARGET = pa.SeriesSchema(float, index=pa.Index(str, unique=True), name="metered_mw")

# ---- output -------------------------------------------------------------------------------------
# Hourly net load d_i, gross demand g_i and behind-the-meter PV v_i (MW, 1 kW precision) and the
# class of every substation of the areas asked for: one row per hour of the fiscal year per substation.
HOURLY_ESTIMATE = pa.DataFrameSchema(
    {
        "utility": Text(),
        "substation": Text(),
        "hour": pa.Column(HOUR_GRID),
        "net_load_mw": Measure(),
        "gross_demand_mw": Measure(),
        "pv_mw": Measure(),
        "class": pa.Column("int8", pa.Check.isin([1, 2])),
    },
    name="hourly_estimate",
    strict=True,
    ordered=True,
    coerce=False,
)
