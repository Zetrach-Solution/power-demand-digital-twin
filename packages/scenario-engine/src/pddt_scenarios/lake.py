"""Scenario results as Apache Iceberg tables (decision 0081 points 1 and 2), written and read through PyIceberg.

Three tables in the namespace `scenario`:

- `scenario_version`: one row per scenario version, keyed by the spec hash (`pddt_scenarios.spec.spec_hash`), with a parent pointer to the
  version it was derived from. Append-only: registering a spec already there returns its hash and writes nothing.
- `scenario_result_hourly`: the delta of each station, hour by hour, keyed by (scenario version, run, station, hour). Partitioned by
  version and run (identity), sorted by station and hour.
- `scenario_result_kpi`: each station's KPIs, keyed by (scenario version, run, station, KPI name), partitioned like the hourly table.

The functions take any PyIceberg `Catalog`: a `SqlCatalog` on SQLite in the tests, the REST catalog (Polaris) on ESI. They read and
write nothing else. Retention and snapshot expiry are not set here: the write path's change sets them (decision 0081 point 6).

The hour is the index of the hour in the base case's year, 0 to `HOURS - 1`, as in `pddt_scenarios.base_case`.

Iceberg commits one table at a time. `write_result` appends the KPIs first, then the hourly rows, and records the KPI table's snapshot in
the hourly snapshot's summary (`KPI_SNAPSHOT_PROPERTY`): a read at an hourly snapshot reads the KPIs that were current with it.
"""

from __future__ import annotations

import getpass
from collections.abc import Sequence
from datetime import UTC, datetime

import numpy as np
import pyarrow as pa
from pyiceberg.catalog import Catalog
from pyiceberg.expressions import And, BooleanExpression, EqualTo, In
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.table import Table
from pyiceberg.table.sorting import SortField, SortOrder
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import DoubleType, IntegerType, NestedField, StringType, TimestamptzType

from pddt_scenarios.base_case import HOURS, Delta
from pddt_scenarios.spec import ScenarioSpec, canonical_json, spec_hash

NAMESPACE = "scenario"
VERSION_TABLE = (NAMESPACE, "scenario_version")
HOURLY_TABLE = (NAMESPACE, "scenario_result_hourly")
KPI_TABLE = (NAMESPACE, "scenario_result_kpi")

KPI_SNAPSHOT_PROPERTY = "pddt.kpi-snapshot-id"
"""The hourly snapshot's summary property that names the KPI table's snapshot written with it."""

_SERIES = ("net_flow_kw", "demand_kw", "pv_kw")

VERSION_SCHEMA = Schema(
    NestedField(
        1, "spec_hash", StringType(), required=True, doc="SHA-256 of the spec's RFC 8785 JSON"
    ),
    NestedField(
        2, "parent_hash", StringType(), required=False, doc="The version this one derives from"
    ),
    NestedField(
        3, "spec_json", StringType(), required=True, doc="The spec's RFC 8785 canonical JSON"
    ),
    NestedField(4, "organisation", StringType(), required=True),
    NestedField(5, "created_at", TimestamptzType(), required=True),
    NestedField(6, "registered_by", StringType(), required=True),
    identifier_field_ids=[1],
)

HOURLY_SCHEMA = Schema(
    NestedField(
        1, "scenario_version", StringType(), required=True, doc="spec_hash of scenario_version"
    ),
    NestedField(2, "run_id", StringType(), required=True),
    NestedField(3, "station_id", StringType(), required=True),
    NestedField(
        4, "hour", IntegerType(), required=True, doc="Hour of the base case's year, from 0"
    ),
    NestedField(5, "net_flow_kw", DoubleType(), required=True, doc="Change of net flow, kW"),
    NestedField(6, "demand_kw", DoubleType(), required=True, doc="Change of demand, kW"),
    NestedField(7, "pv_kw", DoubleType(), required=True, doc="Change of PV, kW"),
    identifier_field_ids=[1, 2, 3, 4],
)

KPI_SCHEMA = Schema(
    NestedField(
        1, "scenario_version", StringType(), required=True, doc="spec_hash of scenario_version"
    ),
    NestedField(2, "run_id", StringType(), required=True),
    NestedField(3, "station_id", StringType(), required=True),
    NestedField(
        4,
        "kpi",
        StringType(),
        required=True,
        doc="The KPI's name, as its modification type documents it",
    ),
    NestedField(5, "value", DoubleType(), required=True),
    identifier_field_ids=[1, 2, 3, 4],
)

_BY_VERSION_AND_RUN = PartitionSpec(
    PartitionField(
        source_id=1, field_id=1000, transform=IdentityTransform(), name="scenario_version"
    ),
    PartitionField(source_id=2, field_id=1001, transform=IdentityTransform(), name="run_id"),
)

_TABLES = {
    VERSION_TABLE: (
        VERSION_SCHEMA,
        PartitionSpec(),
        SortOrder(),
        "Scenario versions: append-only, keyed by spec hash",
    ),
    HOURLY_TABLE: (
        HOURLY_SCHEMA,
        _BY_VERSION_AND_RUN,
        SortOrder(
            SortField(source_id=3, transform=IdentityTransform()),
            SortField(source_id=4, transform=IdentityTransform()),
        ),
        "Scenario results: each station's hourly delta by scenario version and run",
    ),
    KPI_TABLE: (
        KPI_SCHEMA,
        _BY_VERSION_AND_RUN,
        SortOrder(
            SortField(source_id=3, transform=IdentityTransform()),
            SortField(source_id=4, transform=IdentityTransform()),
        ),
        "Scenario results: each station's KPIs by scenario version and run",
    ),
}


def ensure_tables(catalog: Catalog) -> None:
    """Create the namespace `scenario` and its three tables where they do not exist yet. Existing tables are left as they are."""
    catalog.create_namespace_if_not_exists(NAMESPACE)
    for identifier, (schema, partition_spec, sort_order, note) in _TABLES.items():
        catalog.create_table_if_not_exists(
            identifier,
            schema=schema,
            partition_spec=partition_spec,
            sort_order=sort_order,
            properties={"comment": f"{note} (decision 0081)"},
        )


def _exists(table: Table, row_filter: BooleanExpression) -> bool:
    return table.scan(row_filter=row_filter, limit=1).to_arrow().num_rows > 0


def _arrow(table: Table, columns: dict[str, pa.Array | list[object]], rows: int) -> pa.Table:
    """The rows as an Arrow table of the Iceberg table's current schema; a column not given (one added later, optional) is null."""
    schema = table.schema().as_arrow()
    arrays = []
    for f in schema:
        given = columns.get(f.name)
        if given is None:
            arrays.append(pa.nulls(rows, f.type))
        elif isinstance(given, pa.Array):
            arrays.append(given.cast(f.type))
        else:
            arrays.append(pa.array(given, type=f.type))
    return pa.Table.from_arrays(arrays, schema=schema)


def register(
    catalog: Catalog,
    spec: ScenarioSpec,
    org: str,
    *,
    parent: str | None = None,
    registered_by: str | None = None,
) -> str:
    """Register the spec as a scenario version and return its hash. A hash already registered is returned as it is: nothing is written.

    `parent` is the hash of the version this one derives from and must be registered. `registered_by` defaults to the login name.
    """
    if not org:
        raise ValueError("org: must not be empty")
    version = spec_hash(spec)
    table = catalog.load_table(VERSION_TABLE)
    if _exists(table, _eq("spec_hash", version)):
        return version
    if parent is not None and (parent == version or not _exists(table, _eq("spec_hash", parent))):
        raise ValueError(f"parent {parent!r} is not a registered scenario version")
    table.append(
        _arrow(
            table,
            {
                "spec_hash": [version],
                "parent_hash": [parent],
                "spec_json": [canonical_json(spec).decode()],
                "organisation": [org],
                "created_at": [datetime.now(UTC)],
                "registered_by": [registered_by or getpass.getuser()],
            },
            1,
        )
    )
    return version


def _eq(column: str, value: str) -> BooleanExpression:
    # PyIceberg 0.12's predicates are pydantic models with their own __init__ (term, literal); mypy reads pydantic's field signature.
    return EqualTo(column, value)  # type: ignore[call-arg, arg-type]


def _in(column: str, values: Sequence[str]) -> BooleanExpression:
    return In(column, values)  # type: ignore[call-arg, arg-type]


def _of_run(version: str, run: str) -> BooleanExpression:
    return And(_eq("scenario_version", version), _eq("run_id", run))


def write_result(catalog: Catalog, version: str, run: str, deltas: Sequence[Delta]) -> int:
    """Append one run's deltas of a registered scenario version, and return the hourly table's new snapshot id.

    A station appears at most once per (version, run): a station already written for the run, or twice in `deltas`, is refused.
    """
    if not run:
        raise ValueError("run: must not be empty")
    if not deltas:
        raise ValueError("deltas: nothing to write")
    stations = [d.station_id for d in deltas]
    if len(set(stations)) != len(stations):
        raise ValueError("deltas: a station appears more than once")
    if not _exists(catalog.load_table(VERSION_TABLE), _eq("spec_hash", version)):
        raise ValueError(f"version {version!r} is not a registered scenario version")
    hourly = catalog.load_table(HOURLY_TABLE)
    if _exists(hourly, And(_of_run(version, run), _in("station_id", stations))):
        raise ValueError(
            f"run {run!r} of version {version!r} already holds a station of these deltas"
        )

    kpi = catalog.load_table(KPI_TABLE)
    kpi_rows = [
        (d.station_id, name, value) for d in deltas for name, value in sorted(d.kpis.items())
    ]
    if kpi_rows:
        n = len(kpi_rows)
        kpi.append(
            _arrow(
                kpi,
                {
                    "scenario_version": [version] * n,
                    "run_id": [run] * n,
                    "station_id": [r[0] for r in kpi_rows],
                    "kpi": [r[1] for r in kpi_rows],
                    "value": [float(r[2]) for r in kpi_rows],
                },
                n,
            )
        )
    kpi_snapshot = kpi.current_snapshot()

    n = HOURS * len(deltas)
    columns: dict[str, pa.Array | list[object]] = {
        "scenario_version": [version] * n,
        "run_id": [run] * n,
        "station_id": [s for s in stations for _ in range(HOURS)],
        "hour": pa.array(np.tile(np.arange(HOURS, dtype=np.int32), len(deltas))),
    }
    for s in _SERIES:
        columns[s] = pa.array(np.concatenate([getattr(d, s) for d in deltas]))
    properties = (
        {} if kpi_snapshot is None else {KPI_SNAPSHOT_PROPERTY: str(kpi_snapshot.snapshot_id)}
    )
    hourly.append(_arrow(hourly, columns, n), snapshot_properties=properties)
    written = hourly.current_snapshot()
    assert written is not None
    return written.snapshot_id


def read_result(
    catalog: Catalog, version: str, run: str, snapshot_id: int | None = None
) -> list[Delta]:
    """One run's deltas, by station id, as the hourly table held them at `snapshot_id` (its current snapshot when None).

    The KPIs are those of the KPI table's snapshot that the hourly snapshot names. A run with no rows there gives an empty list.
    """
    hourly = catalog.load_table(HOURLY_TABLE)
    snapshot = (
        hourly.current_snapshot() if snapshot_id is None else hourly.snapshot_by_id(snapshot_id)
    )
    if snapshot is None:
        if snapshot_id is not None:
            raise ValueError(f"the hourly table has no snapshot {snapshot_id}")
        return []
    rows = (
        hourly.scan(row_filter=_of_run(version, run), snapshot_id=snapshot.snapshot_id)
        .to_arrow()
        .sort_by([("station_id", "ascending"), ("hour", "ascending")])
    )

    kpis: dict[str, dict[str, float]] = {}
    kpi_snapshot = snapshot.summary[KPI_SNAPSHOT_PROPERTY] if snapshot.summary else None
    if kpi_snapshot:
        scan = catalog.load_table(KPI_TABLE).scan(
            row_filter=_of_run(version, run), snapshot_id=int(kpi_snapshot)
        )
        for r in scan.to_arrow().select(["station_id", "kpi", "value"]).to_pylist():
            kpis.setdefault(r["station_id"], {})[r["kpi"]] = r["value"]

    station = rows.column("station_id").to_numpy(zero_copy_only=False)
    hour = rows.column("hour").to_numpy()
    series = {s: rows.column(s).to_numpy() for s in _SERIES}
    deltas = []
    for name, start, count in zip(
        *np.unique(station, return_index=True, return_counts=True), strict=True
    ):
        at = slice(int(start), int(start) + int(count))
        if not np.array_equal(hour[at], np.arange(HOURS)):
            raise ValueError(
                f"station {name!r}: the hours of run {run!r} are not 0 to {HOURS - 1} once each"
            )
        deltas.append(
            Delta(
                station_id=str(name),
                net_flow_kw=series["net_flow_kw"][at],
                demand_kw=series["demand_kw"][at],
                pv_kw=series["pv_kw"][at],
                kpis=kpis.get(str(name), {}),
            )
        )
    return deltas
