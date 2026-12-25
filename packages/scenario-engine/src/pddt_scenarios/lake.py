"""Scenario results as Apache Iceberg tables (decision 0081 points 1 and 2), written and read through PyIceberg.

Four tables in the namespace `scenario`:

- `scenario_version`: one row per scenario version, keyed by the spec hash (`pddt_scenarios.spec.spec_hash`), with a parent pointer to the
  version it was derived from. Append-only: registering a spec already there returns its hash and writes nothing.
- `scenario_result_hourly`: the delta of each station, hour by hour, keyed by (scenario version, run, station, hour). Partitioned by
  version and run (identity), sorted by station and hour.
- `scenario_result_kpi`: each station's KPIs, keyed by (scenario version, run, station, KPI name), partitioned like the hourly table.
- `base_case_headroom`: the base case's indicative headroom (decision 0081 point 7), keyed by (published build, station, kind), one
  reverse and one load row per station. Partitioned by build (identity), sorted by station and kind. The rows are the plan of
  `dt.publish.headroom.plan_rows`, taken as plain data: this module imports nothing of `dt`.

The functions take any PyIceberg `Catalog`: a `SqlCatalog` on SQLite in the tests, the REST catalog (Polaris) on ESI. They read and
write nothing else.

Retention (decision 0081 point 6): each table carries Iceberg's two retention properties, `history.expire.max-snapshot-age-ms` and
`history.expire.min-snapshots-to-keep`, set by `ensure_tables` to PyIceberg's `TableProperties` defaults. `expire_snapshots`, the DAG's last
task, expires the snapshots each table's own properties let go, through PyIceberg's snapshot expiry. That removes snapshots from the table's
metadata only. The tables are append-only, so every row of an expired snapshot is still in the current one: no row and no data file is removed.

The hour is the index of the hour in the base case's year, 0 to `HOURS - 1`, as in `pddt_scenarios.base_case`.

Iceberg commits one table at a time. `write_result` appends the KPIs first, then the hourly rows, and records the KPI table's snapshot in
the hourly snapshot's summary (`KPI_SNAPSHOT_PROPERTY`): a read at an hourly snapshot reads the KPIs that were current with it.
"""

from __future__ import annotations

import getpass
import itertools
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pyarrow as pa
from pyiceberg.catalog import Catalog
from pyiceberg.expressions import And, BooleanExpression, EqualTo, In
from pyiceberg.io.pyarrow import _dataframe_to_data_files
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.table import Table, TableProperties
from pyiceberg.table.sorting import SortField, SortOrder
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import (
    BinaryType,
    BooleanType,
    DoubleType,
    IcebergType,
    IntegerType,
    NestedField,
    StringType,
    TimestamptzType,
)

from pddt_scenarios.base_case import HOURS, Delta
from pddt_scenarios.spec import ScenarioSpec, canonical_json, spec_hash

NAMESPACE = "scenario"
VERSION_TABLE = (NAMESPACE, "scenario_version")
HOURLY_TABLE = (NAMESPACE, "scenario_result_hourly")
KPI_TABLE = (NAMESPACE, "scenario_result_kpi")
HEADROOM_TABLE = (NAMESPACE, "base_case_headroom")

KPI_SNAPSHOT_PROPERTY = "pddt.kpi-snapshot-id"
"""The hourly snapshot's summary property that names the KPI table's snapshot written with it."""

STATION_BATCH = 125
"""The most stations whose hourly rows `write_result` holds in memory at once (#2113); the run is still one snapshot. PyIceberg's
writer holds about 9 MB a station of a batch at its peak (measured under 0.12), so 125 stations keep a 2,500-station write near 1.2 GB
above its inputs."""

_SERIES = ("net_flow_kw", "demand_kw", "pv_kw")
_CURTAILED = ("pv_curtailed_kw", "load_curtailed_kw")
"""The curtailment profiles: optional columns, added to a live table by `ensure_tables`, null in the rows written before them."""
_STORAGE = ("storage_kw", "storage_soc_kwh")
"""The storage operating profile: optional columns as the curtailment profiles are."""
_OPTIONAL = (*_CURTAILED, *_STORAGE)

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
    NestedField(
        8,
        "pv_curtailed_kw",
        DoubleType(),
        required=False,
        doc="Added PV curtailed, kW; null for a run written before the column",
    ),
    NestedField(
        9,
        "load_curtailed_kw",
        DoubleType(),
        required=False,
        doc="Flexible added load curtailed, kW; null for a run written before the column",
    ),
    NestedField(
        10,
        "storage_kw",
        DoubleType(),
        required=False,
        doc="Added storage's flow from the grid, kW, charge positive; null for a run written before the column",
    ),
    NestedField(
        11,
        "storage_soc_kwh",
        DoubleType(),
        required=False,
        doc="Added storage's state of charge at the end of the hour, kWh; null for a run written before the column",
    ),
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

# The value columns of pub.station_headroom (dt.publish.headroom.PUB_COLUMNS but station_key and kind), in its order; duration_curve is
# the float16 little-endian bytes the loader stores.
_HEADROOM_VALUES: tuple[tuple[str, IcebergType], ...] = (
    ("capacity_mw", DoubleType()),
    ("capacity_source", StringType()),
    ("reached90", DoubleType()),
    ("exceeds_capacity", BooleanType()),
    ("long_feeder_likely", BooleanType()),
    ("median", DoubleType()),
    ("hours_above", IntegerType()),
    ("lowest_hour", IntegerType()),
    ("lowest_value", DoubleType()),
    ("duration_curve", BinaryType()),
    ("member_reason", StringType()),
    ("as_of", StringType()),
    ("claim_id", StringType()),
)
# The plan's name of a lake column where the two differ: pub's tables say operating_capacity_mw and operating_capacity_source (migrate_pub_202612212359);
# the lake's columns keep their names until an Iceberg schema change renames them (#1452).
_PLAN_NAME = {
    "capacity_mw": "operating_capacity_mw",
    "capacity_source": "operating_capacity_source",
}
_HEADROOM_KINDS = ("load", "reverse")  # the planner's order of a station's two flag rows

HEADROOM_SCHEMA = Schema(
    NestedField(
        1,
        "base_run",
        StringType(),
        required=True,
        doc="The published build's metadata.build_info.run_id",
    ),
    NestedField(
        2,
        "model_version",
        StringType(),
        required=True,
        doc="<model_name>.<version>: the build's estimate_version",
    ),
    NestedField(3, "station_key", StringType(), required=True),
    NestedField(4, "kind", StringType(), required=True, doc="reverse or load"),
    *(
        NestedField(5 + i, name, kind, required=False)
        for i, (name, kind) in enumerate(_HEADROOM_VALUES)
    ),
    NestedField(18, "basis", StringType(), required=False, doc="pub.headroom_flags.basis"),
    NestedField(19, "reason", StringType(), required=False, doc="pub.headroom_flags.reason"),
    identifier_field_ids=[1, 3, 4],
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
    HEADROOM_TABLE: (
        HEADROOM_SCHEMA,
        PartitionSpec(
            PartitionField(
                source_id=1, field_id=1000, transform=IdentityTransform(), name="base_run"
            )
        ),
        SortOrder(
            SortField(source_id=3, transform=IdentityTransform()),
            SortField(source_id=4, transform=IdentityTransform()),
        ),
        "The base case's indicative headroom: each station's reverse and load rows by published build (decision 0081 point 7)",
    ),
}


RETENTION = {
    TableProperties.MAX_SNAPSHOT_AGE_MS: str(TableProperties.MAX_SNAPSHOT_AGE_MS_DEFAULT),
    TableProperties.MIN_SNAPSHOTS_TO_KEEP: str(TableProperties.MIN_SNAPSHOTS_TO_KEEP_DEFAULT),
}
"""The retention properties every table carries: PyIceberg's declared defaults (5 days and 1 snapshot, Apache Iceberg's own)."""


def ensure_tables(catalog: Catalog) -> None:
    """Create the namespace `scenario` and its four tables where they do not exist yet. An existing table that lacks a field of its schema
    here gains it by Iceberg schema evolution (`union_by_name`), as an optional column its earlier rows read as null; a field is never
    dropped or retyped, and a table that has every field is left as it is. A table that lacks a retention property (`RETENTION`) gains
    it in one transaction; a value it already has is left as it is."""
    catalog.create_namespace_if_not_exists(NAMESPACE)
    for identifier, (schema, partition_spec, sort_order, note) in _TABLES.items():
        table = catalog.create_table_if_not_exists(
            identifier,
            schema=schema,
            partition_spec=partition_spec,
            sort_order=sort_order,
            properties={"comment": f"{note} (decision 0081)", **RETENTION},
        )
        have = {f.name for f in table.schema().fields}
        if any(f.name not in have for f in schema.fields):
            with table.update_schema() as update:
                update.union_by_name(schema)
        missing = {k: v for k, v in RETENTION.items() if k not in table.properties}
        if missing:
            with table.transaction() as tx:
                tx.set_properties(missing)


def expire_snapshots(catalog: Catalog, now: datetime) -> dict[str, int]:
    """Expire, in each table, the snapshots older than its `history.expire.max-snapshot-age-ms` at `now`, through PyIceberg's snapshot
    expiry, one commit per table; return the number expired by table name. Kept whatever their age: the newest
    `history.expire.min-snapshots-to-keep` (in commit order), the head of every branch and tag, and the KPI snapshot the hourly table's
    current snapshot names (`KPI_SNAPSHOT_PROPERTY`). Only snapshot metadata goes: no row or data file is deleted or rewritten here."""
    current = catalog.load_table(HOURLY_TABLE).current_snapshot()
    named = current.summary[KPI_SNAPSHOT_PROPERTY] if current and current.summary else None
    counts = {}
    for identifier in _TABLES:
        table = catalog.load_table(identifier)
        settings = {**RETENTION, **table.properties}
        max_age = int(settings[TableProperties.MAX_SNAPSHOT_AGE_MS])
        keep_n = int(settings[TableProperties.MIN_SNAPSHOTS_TO_KEEP])
        snapshots = table.snapshots()
        keep = (
            {s.snapshot_id for s in snapshots[len(snapshots) - keep_n :]} if keep_n > 0 else set()
        )
        keep |= {ref.snapshot_id for ref in table.metadata.refs.values()}
        if identifier == KPI_TABLE and named:
            keep.add(int(named))
        cutoff = int(now.timestamp() * 1000) - max_age
        expired = [
            s.snapshot_id
            for s in snapshots
            if s.timestamp_ms < cutoff and s.snapshot_id not in keep
        ]
        if expired:
            table.maintenance.expire_snapshots().by_ids(expired).commit()
        counts[".".join(identifier)] = len(expired)
    return counts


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

    properties = (
        {} if kpi_snapshot is None else {KPI_SNAPSHOT_PROPERTY: str(kpi_snapshot.snapshot_id)}
    )
    # One snapshot of the whole run, its data files written a batch of stations at a time: the fast append that Transaction.append opens,
    # given each batch's files as PyIceberg's own writer makes them, so the run's rows are never in memory at once (#2113).
    counter = itertools.count()
    with (
        hourly.transaction() as tx,
        tx.update_snapshot(snapshot_properties=properties).fast_append() as append,
    ):
        for start in range(0, len(deltas), STATION_BATCH):
            rows = _hourly_rows(hourly, version, run, deltas[start : start + STATION_BATCH])
            for data_file in _dataframe_to_data_files(
                table_metadata=tx.table_metadata,
                df=rows,
                io=hourly.io,
                write_uuid=append.commit_uuid,
                counter=counter,
            ):
                append.append_data_file(data_file)
            del rows
    written = hourly.current_snapshot()
    assert written is not None
    return written.snapshot_id


def _hourly_rows(hourly: Table, version: str, run: str, deltas: Sequence[Delta]) -> pa.Table:
    """The hourly table's rows of `deltas`, station by station and hour by hour.

    The version and run columns are plain strings: PyIceberg 0.12's writer casts a dictionary-encoded column to the schema's string type
    before it writes, so a dictionary of the constant columns measured no lower peak (#2113)."""
    n = HOURS * len(deltas)
    columns: dict[str, pa.Array | list[object]] = {
        "scenario_version": [version] * n,
        "run_id": [run] * n,
        "station_id": [d.station_id for d in deltas for _ in range(HOURS)],
        "hour": pa.array(np.tile(np.arange(HOURS, dtype=np.int32), len(deltas))),
    }
    for s in (*_SERIES, *_OPTIONAL):
        columns[s] = pa.array(np.concatenate([getattr(d, s) for d in deltas]))
    return _arrow(hourly, columns, n)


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
    # a run written before an optional profile reads it as null, or without the column at its own snapshot: zero, as Delta's default
    series |= {
        s: rows.column(s).fill_null(0.0).to_numpy()
        if s in rows.column_names
        else np.zeros(rows.num_rows)
        for s in _OPTIONAL
    }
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
                pv_curtailed_kw=series["pv_curtailed_kw"][at],
                load_curtailed_kw=series["load_curtailed_kw"][at],
                storage_kw=series["storage_kw"][at],
                storage_soc_kwh=series["storage_soc_kwh"][at],
            )
        )
    return deltas


def _utf8(key: str) -> bytes:
    return key.encode("utf-8")


def write_headroom(
    catalog: Catalog,
    base_run: str,
    model_version: str,
    plan: Mapping[str, Mapping[str, Any]],
) -> int:
    """Append the base case's headroom of one published build and return the number of rows written (two per station).

    `plan` is `dt.publish.headroom.plan_rows`'s: {station_key: {"pub": row, "load": row or None, "flags": [two rows]}}. The reverse
    row carries the pub row and its flag, the load row the load row (empty values when the station has none) and its flag. A
    `base_run` the table already holds is refused, and nothing is written.
    """
    if not base_run or not model_version:
        raise ValueError("base_run and model_version: must not be empty")
    if not plan:
        raise ValueError("plan: nothing to write")
    table = catalog.load_table(HEADROOM_TABLE)
    if _exists(table, _eq("base_run", base_run)):
        raise ValueError(f"base run {base_run!r} is already written")
    rows: list[dict[str, object]] = []
    for key in sorted(plan, key=_utf8):
        entry = plan[key]
        flags = {f["kind"]: f for f in entry["flags"]}
        if set(flags) != set(_HEADROOM_KINDS):
            raise ValueError(f"station {key!r}: the plan's flags are not one per kind")
        for kind, values in (("reverse", entry["pub"]), ("load", entry["load"] or {})):
            rows.append(
                {
                    "base_run": base_run,
                    "model_version": model_version,
                    "station_key": key,
                    "kind": kind,
                    **{
                        name: values.get(_PLAN_NAME.get(name, name)) for name, _ in _HEADROOM_VALUES
                    },
                    "basis": flags[kind]["basis"],
                    "reason": flags[kind]["reason"],
                }
            )
    columns: dict[str, pa.Array | list[object]] = {
        f.name: [r.get(f.name) for r in rows] for f in HEADROOM_SCHEMA.fields
    }
    table.append(_arrow(table, columns, len(rows)))
    return len(rows)


def read_headroom(catalog: Catalog, base_run: str) -> dict[str, dict[str, Any]]:
    """The base case's headroom of one published build in the planner's shape, {station_key: {"pub", "load", "flags"}}, by station
    in UTF-8 byte order as the planner gives it. A build with no rows gives an empty dict."""
    scan = catalog.load_table(HEADROOM_TABLE).scan(row_filter=_eq("base_run", base_run))
    rows = sorted(
        scan.to_arrow().to_pylist(),
        key=lambda r: (_utf8(r["station_key"]), _HEADROOM_KINDS.index(r["kind"])),
    )
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r["station_key"]
        entry = out.setdefault(key, {"pub": None, "load": None, "flags": []})
        values = {
            "station_key": key,
            **{_PLAN_NAME.get(name, name): r[name] for name, _ in _HEADROOM_VALUES},
        }
        if r["kind"] == "reverse":
            entry["pub"] = {**values, "kind": "reverse"}
        elif (
            r["reached90"] is not None
        ):  # a load row with values; a station with none has an empty one
            entry["load"] = {k: v for k, v in values.items() if k != "member_reason"}
        entry["flags"].append(
            {"station_key": key, "kind": r["kind"], "basis": r["basis"], "reason": r["reason"]}
        )
    return out
