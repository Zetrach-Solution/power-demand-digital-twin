"""One scenario run, step by step (decision 0081 point 3): the steps the Airflow DAG `scenario_run` runs, with no Airflow import.

A run is one row of `scenario.scenario_run` in the publication database, which the API inserted as `queued` once it had validated the spec.
The steps, each a separate process under Airflow:

1. `plan(run_id)`: claim the row (`queued` becomes `running`; any other status is refused), register the spec as a scenario version in
   Iceberg (`lake.register`), resolve its base case's alias once (`tracking.resolve_base_case`), record on the row the build that version's
   base cases are read from (`RunStore.record_base`, so the API can say when a newer build has been sealed), start the run's MLflow run with that
   resolution (`tracking.scenario_run`), and return the sorted areas of the spec's stations;
2. `run_area(run_id, area)`, once per area: read the resolution back from the MLflow run (`ResolvedBaseCase.from_run`), so every area
   reads the same model version however the alias moves; for each station of the spec in that area, `engine.run` on its base case with
   the station's own modifications (with its area price, `BaseCaseSource.area_price`, attached when an arbitrage store of the station
   has no curve and the spec carries none), its sensitivity curve (`engine.sweep`), its one-at-a-time sensitivity (`engine.one_at_a_time`) and the storage sizing hint of its frame (`sizing.storage_hint`) merged into the delta's KPIs; then one `lake.write_result` of the area's deltas under the row's `run_id`, whose snapshot is logged
   to the MLflow run (`tracking.log_snapshots`);
3. `kpi_snapshot(run_id)`: the KPI table's snapshot that the run's last logged hourly snapshot names, which the DAG's `serve` (dbt, target
   lake) reads the KPIs at, while the row is still `running`;
4. `succeed(run_id)`: the run's summary metrics, from every delta it wrote (`tracking.log_summary`), then the row becomes `succeeded`; or
   `fail(run_id)`: a row still `running` becomes `failed`;
5. `maintain()`, after either and after tier 1's headroom: the lake's snapshot expiry (`lake.expire_snapshots`), by each table's own
   retention properties. It reads and changes no run row and removes no row of a result.

A step that raises after the claim marks the row `failed` with its error before it raises again, so the row says why; so does a claimed
row whose stored spec no longer validates (a bound of `pddt_scenarios.limits` it is over names itself in the error). `fail` covers what no
step could record, a task killed at its time limit among them. A row that is not `running` is never changed by `run_area`, `succeed` or
`fail`.

Each step has a `main()`-style function for `pgdt_pins.task` (argparse over `sys.argv[1:]`, the exit code returned): `plan_main` prints
the areas as a JSON list on its last line of output, which Airflow keeps as the task's result (`kpi_snapshot_main` its snapshot id, or an
empty line, `maintain_main` the expired snapshots by table as JSON); `run_area_main` exits `SKIPPED` (99) for an
area with no station of the spec.

Where things come from:

- the catalogue from PyIceberg's own configuration (`load_catalog()`: `.pyiceberg.yaml`, or `PYICEBERG_CATALOG__...` variables), never a
  setting of this package;
- MLflow from `MLFLOW_TRACKING_URI` (the host setting of the same name, which `orchestration/wsl/airflow_env.sh` exports to Airflow and its
  tasks); a step refuses to start without it, rather than log to a local store no one reads;
- the run rows from `PgRunStore`, as the login role `pub_scenario_runner`, over the DSN in the file the environment variable
  `PGDT_PUB_DSN_RUNNER_FILE` names (the host setting of the same name; the DAG passes it on);
- the base cases from the one `BaseCaseSource` installed in the entry-point group `pddt.base_cases`, given the model version `plan` resolved
  (a source never resolves an alias itself): `pub_source.PubBaseCaseSource`, the published build of that version, as the same role.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ValidationError

from pddt_scenarios import lake, tracking
from pddt_scenarios.base_case import AreaPrice, BaseCase, Delta, apply_delta
from pddt_scenarios.engine import one_at_a_time, run, sweep
from pddt_scenarios.sizing import EFFICIENCY, storage_hint
from pddt_scenarios.spec import ScenarioSpec, spec_hash
from pddt_scenarios.tracking import ResolvedBaseCase

if TYPE_CHECKING:
    from mlflow import MlflowClient
    from pyiceberg.catalog import Catalog

QUEUED, RUNNING, SUCCEEDED, FAILED = "queued", "running", "succeeded", "failed"
"""The statuses of a run row (migrate_pub_202612152201)."""

SKIPPED = 99
"""`run_area_main`'s exit code for an area with no station of the spec: the DAG reads it as skipped."""

ERROR_MAX = 2000
"""The longest error a row keeps, in characters."""

SOURCE_GROUP = "pddt.base_cases"
"""The entry-point group of the installed `BaseCaseSource`: one object, a source or a callable that returns one."""

DSN_FILE_VAR = "PGDT_PUB_DSN_RUNNER_FILE"
RUNNER_ROLE = "pub_scenario_runner"
TRACKING_VAR = "MLFLOW_TRACKING_URI"

HOURLY = ".".join(lake.HOURLY_TABLE)
"""The hourly result table's name in the MLflow run's inputs: its snapshot names the KPI table's (`lake.KPI_SNAPSHOT_PROPERTY`)."""


class RunRefused(Exception):
    """The run row is not in the status the step needs; nothing was changed."""


class RunStore(Protocol):
    """The run rows: claim one, read one, finish one."""

    def claim(self, run_id: str) -> tuple[ScenarioSpec, str]:
        """Turn a `queued` row into `running` and return its spec and organisation. Raises RunRefused for any other status, or no row, and
        pydantic's ValidationError, with the row claimed, when the stored spec no longer validates."""
        ...

    def load(self, run_id: str) -> tuple[ScenarioSpec, str, str]:
        """The row's spec, organisation and status. Raises RunRefused when there is no row."""
        ...

    def finish(self, run_id: str, status: str, error: str | None = None) -> bool:
        """Turn a `running` row into `status` with `error`; True when it did, False when the row was not running (it is left as it is)."""
        ...

    def record_base(self, run_id: str, build: str) -> None:
        """Record the build the `running` row's base case is read from (`base_build`, migrate_pub_202612231900); any other row is left."""
        ...


class BaseCaseSource(Protocol):
    """Where a station's area and its base case come from: the base case of the model version `plan` resolved, never of an alias."""

    def area_of(self, station_id: str) -> str: ...

    def build(self, resolved: ResolvedBaseCase) -> str:
        """The id of the published build the resolved version's base cases are read from."""
        ...

    def base_case(self, resolved: ResolvedBaseCase, station_id: str) -> BaseCase: ...

    def area_price(self, resolved: ResolvedBaseCase, station_id: str) -> AreaPrice | None:
        """The JEPX day-ahead price of the station's area in the resolved version's build, hour by hour; None where the build serves none
        for the area (Okinawa, or a build sealed before area prices)."""
        ...


def needs_area_price(spec: ScenarioSpec) -> bool:
    """True when an arbitrage store of the (one station's) spec carries no price curve and the spec carries none: it trades the area price."""
    return spec.price_yen_per_kwh is None and any(
        getattr(m, "dispatch", None) == "arbitrage"
        and getattr(m, "price_yen_per_kwh", None) is None
        for m in spec.modifications
    )


def _priced_base(
    source: BaseCaseSource, resolved: ResolvedBaseCase, station: str, spec: ScenarioSpec
) -> BaseCase:
    """The station's base case, with its area price attached only where `needs_area_price`; every other station reads nothing new."""
    base_case = source.base_case(resolved, station)
    if not needs_area_price(spec):
        return base_case
    return replace(base_case, area_price=source.area_price(resolved, station))


def stations(spec: ScenarioSpec) -> list[str]:
    """The distinct stations the spec's modifications name, sorted."""
    return sorted({_station(m) for m in spec.modifications})


def _station(modification: BaseModel) -> str:
    station = getattr(modification, "station_id", None)
    if not isinstance(station, str) or not station:
        raise ValueError(f"modification {modification!r} names no station")
    return station


def station_spec(spec: ScenarioSpec, station: str) -> ScenarioSpec:
    """The spec with only the modifications at `station`, in their order: `engine.run` takes the modifications of one station."""
    return spec.model_copy(
        update={"modifications": [m for m in spec.modifications if _station(m) == station]}
    )


def _error(exc: BaseException, where: str) -> str:
    return f"{where}: {type(exc).__name__}: {exc}"[:ERROR_MAX]


def plan(
    run_id: str,
    *,
    store: RunStore,
    catalog: Catalog,
    source: BaseCaseSource,
    client: MlflowClient,
    dag_run_id: str | None = None,
) -> list[str]:
    """Claim the run, register its spec as a scenario version, resolve its base case once, record the build it is read from, start its
    MLflow run with that resolution, and return the sorted areas of its stations."""
    try:
        spec, organisation = store.claim(run_id)
    except ValidationError as exc:  # claimed, but the stored spec is over a bound added since it was stored: the row says which
        store.finish(run_id, FAILED, _error(exc, "plan"))
        raise
    try:
        lake.ensure_tables(catalog)
        version = lake.register(catalog, spec, organisation)
        resolved = tracking.resolve_base_case(spec.base_case, client)
        store.record_base(run_id, source.build(resolved))
        areas = sorted({source.area_of(s) for s in stations(spec)})
        with tracking.scenario_run(
            spec, version=version, run_id=run_id, resolved=resolved, dag_run_id=dag_run_id
        ):
            pass
        return areas
    except Exception as exc:
        store.finish(run_id, FAILED, _error(exc, "plan"))
        raise


def run_area(
    run_id: str,
    area: str,
    *,
    store: RunStore,
    catalog: Catalog,
    source: BaseCaseSource,
    client: MlflowClient,
) -> int:
    """Run the spec at every station of `area`, on the base case `plan` resolved, and write the deltas as one append, whose snapshot the
    MLflow run logs; return the number of stations (0: none there)."""
    spec, _, status = store.load(run_id)
    if status != RUNNING:
        raise RunRefused(f"run {run_id} is {status}, not {RUNNING}: area {area} is not run")
    try:
        here = [s for s in stations(spec) if source.area_of(s) == area]
        if not here:
            return 0
        logged = tracking.find_run(run_id, client)
        resolved = ResolvedBaseCase.from_run(logged)
        with tracking.resume(logged):  # a station that raises ends the MLflow run FAILED as well
            deltas = [
                _with_curve(_priced_base(source, resolved, s, one), one)
                for s in here
                for one in [station_spec(spec, s)]
            ]
            snapshot = lake.write_result(catalog, spec_hash(spec), run_id, deltas)
            tracking.log_snapshots({HOURLY: snapshot})
        return len(here)
    except Exception as exc:
        store.finish(run_id, FAILED, _error(exc, f"area {area}"))
        raise


def _with_curve(base_case: BaseCase, spec: ScenarioSpec) -> Delta:
    """The station's delta (`engine.run`) with its sensitivity curve (`engine.sweep`), its one-at-a-time sensitivity
    (`engine.one_at_a_time`) and the storage sizing hint of the scenario's frame (`sizing.storage_hint`) among its KPIs; no hourly row of either sensitivity is kept."""
    delta = run(base_case, spec)
    hint = storage_hint(apply_delta(base_case, delta), EFFICIENCY)
    sensitivity = sweep(base_case, spec) | one_at_a_time(base_case, spec)
    return replace(delta, kpis=dict(delta.kpis) | sensitivity | hint)


def kpi_snapshot(run_id: str, *, catalog: Catalog, client: MlflowClient) -> int | None:
    """The KPI table's snapshot that the run's last hourly snapshot names (`lake.KPI_SNAPSHOT_PROPERTY`), or None when the run wrote none. The
    hourly snapshots are those its MLflow run logged; the last is the one of the highest sequence number, so its KPI snapshot holds every area's."""
    logged = tracking.logged_snapshots(tracking.find_run(run_id, client), HOURLY)
    if not logged:
        return None
    hourly = catalog.load_table(lake.HOURLY_TABLE)
    snapshots = [hourly.snapshot_by_id(s) for s in logged]
    if any(s is None for s in snapshots):
        raise ValueError(f"run {run_id} logged an hourly snapshot the table does not hold")
    last = max((s for s in snapshots if s is not None), key=lambda s: s.sequence_number or 0)
    value = last.summary[lake.KPI_SNAPSHOT_PROPERTY] if last.summary else None
    return int(value) if value else None


def succeed(run_id: str, *, store: RunStore, catalog: Catalog, client: MlflowClient) -> None:
    """Log the run's summary metrics over every delta it wrote, then mark the running row succeeded. Raises RunRefused when it is not
    running."""
    spec, _, status = store.load(run_id)
    if status != RUNNING:
        raise RunRefused(f"run {run_id} is {status}, not {RUNNING}: it is not marked {SUCCEEDED}")
    try:
        with tracking.resume(tracking.find_run(run_id, client)):
            tracking.log_summary(lake.read_result(catalog, spec_hash(spec), run_id))
    except Exception as exc:
        store.finish(run_id, FAILED, _error(exc, "succeed"))
        raise
    if not store.finish(run_id, SUCCEEDED):
        raise RunRefused(f"run {run_id} is not {RUNNING}: it is not marked {SUCCEEDED}")


def fail(run_id: str, *, store: RunStore, error: str) -> bool:
    """Mark the row failed with `error` if it is still running; True when it was. A row in any other status is left as it is."""
    return store.finish(run_id, FAILED, error[:ERROR_MAX])


def maintain(*, catalog: Catalog, now: datetime | None = None) -> dict[str, int]:
    """The lake's tables made sure of (their retention properties among them), then their snapshots expired by those properties; the
    number expired by table."""
    lake.ensure_tables(catalog)
    return lake.expire_snapshots(catalog, now or datetime.now(UTC))


# ---- the production pieces and the task entry functions ---------------------------------------------------------------------------------


def _first_line(path: str) -> str:
    with open(path, encoding="utf-8-sig") as f:
        return f.readline().strip()


class PgRunStore:
    """The run rows in the publication database, as the login role `pub_scenario_runner` (migrate_pub_202612152230).

    psycopg, every value bound. The connection is asked `current_user` when it is opened and refused unless it is the runner's role, so a
    swapped DSN cannot change rows as another role. Each statement is its own transaction (autocommit): a claim is one conditional UPDATE,
    so two claims of one row cannot both succeed. `connect` is injectable."""

    CLAIM = (
        "UPDATE scenario.scenario_run SET status = 'running', updated_at = now(), dag_run_id = %s "
        "WHERE run_id = %s::uuid AND status = 'queued' RETURNING spec_json, organisation"
    )
    LOAD = (
        "SELECT spec_json, organisation, status FROM scenario.scenario_run WHERE run_id = %s::uuid"
    )
    FINISH = (
        "UPDATE scenario.scenario_run SET status = %s, updated_at = now(), error = %s "
        "WHERE run_id = %s::uuid AND status = 'running' RETURNING run_id"
    )
    RECORD_BASE = (
        "UPDATE scenario.scenario_run SET base_build = %s "
        "WHERE run_id = %s::uuid AND status = 'running' RETURNING run_id"
    )

    def __init__(
        self,
        dsn: str,
        *,
        dag_run_id: str | None = None,
        connect: Callable[[str], Any] | None = None,
    ) -> None:
        if not dsn:
            raise RuntimeError(f"{DSN_FILE_VAR}: the DSN file is empty")
        self.dsn, self.dag_run_id = dsn, dag_run_id
        self.connect = connect or _pg_connect
        self._conn: Any = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> PgRunStore:
        """The store over the DSN in the file `PGDT_PUB_DSN_RUNNER_FILE` names; the Airflow run's id from AIRFLOW_CTX_DAG_RUN_ID."""
        env = dict(os.environ) if env is None else env
        return cls(runner_dsn(env), dag_run_id=env.get("AIRFLOW_CTX_DAG_RUN_ID") or None)

    def _rows(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        if self._conn is None:
            self._conn = connect_as_runner(self.dsn, self.connect)
        return list(self._conn.execute(sql, params).fetchall())

    def claim(self, run_id: str) -> tuple[ScenarioSpec, str]:
        rows = self._rows(self.CLAIM, (self.dag_run_id, run_id))
        if not rows:
            _, _, status = self.load(run_id)
            raise RunRefused(f"run {run_id} is {status}, not {QUEUED}: it is not claimed")
        return ScenarioSpec.model_validate(rows[0]["spec_json"]), rows[0]["organisation"]

    def load(self, run_id: str) -> tuple[ScenarioSpec, str, str]:
        rows = self._rows(self.LOAD, (run_id,))
        if not rows:
            raise RunRefused(f"no scenario run {run_id}")
        r = rows[0]
        return ScenarioSpec.model_validate(r["spec_json"]), r["organisation"], r["status"]

    def finish(self, run_id: str, status: str, error: str | None = None) -> bool:
        if status not in (SUCCEEDED, FAILED):
            raise ValueError(f"a run finishes {SUCCEEDED} or {FAILED}, not {status!r}")
        return bool(self._rows(self.FINISH, (status, error, run_id)))

    def record_base(self, run_id: str, build: str) -> None:
        self._rows(self.RECORD_BASE, (build, run_id))


def connect_as_runner(dsn: str, connect: Callable[[str], Any]) -> Any:
    """A connection over `dsn`, asked `current_user` first and closed and refused unless it is `pub_scenario_runner`."""
    conn = connect(dsn)
    try:
        who = conn.execute("SELECT current_user AS who").fetchall()[0]["who"]
        if who != RUNNER_ROLE:
            raise RuntimeError(f"{DSN_FILE_VAR} connects as {who}, not {RUNNER_ROLE}; refusing it")
    except BaseException:
        conn.close()
        raise
    return conn


def runner_dsn(env: dict[str, str] | None = None) -> str:
    """The DSN in the file `PGDT_PUB_DSN_RUNNER_FILE` names: the first line."""
    env = dict(os.environ) if env is None else env
    path = env.get(DSN_FILE_VAR)
    if not path:
        raise RuntimeError(
            f"{DSN_FILE_VAR} is not set: the file that holds {RUNNER_ROLE}'s DSN (conf/deploy/host.env.template)"
        )
    return _first_line(path)


def _pg_connect(dsn: str) -> Any:
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(
        dsn,
        row_factory=dict_row,
        autocommit=True,
        connect_timeout=10,
        options="-c statement_timeout=30000",
    )


def installed_source() -> BaseCaseSource:
    """The one `BaseCaseSource` in the entry-point group `pddt.base_cases` (a source, or a callable that returns one)."""
    found = list(entry_points(group=SOURCE_GROUP))
    if len(found) != 1:
        raise RuntimeError(
            f"{len(found)} base case sources are installed in the entry-point group {SOURCE_GROUP}, not one"
        )
    obj = found[0].load()
    source: BaseCaseSource = obj if hasattr(obj, "area_of") else obj()
    return source


def _catalog() -> Catalog:
    from pyiceberg.catalog import load_catalog

    return load_catalog()


def _client(env: dict[str, str] | None = None) -> MlflowClient:
    """The MLflow client of `MLFLOW_TRACKING_URI`; unset, RuntimeError: MLflow would log to a local store in the checkout instead."""
    from mlflow import MlflowClient

    env = dict(os.environ) if env is None else env
    if not env.get(TRACKING_VAR):
        raise RuntimeError(
            f'{TRACKING_VAR} is not set: the platform\'s MLflow (RUNBOOK, "MLflow on ESI"), which a scenario run logs to'
        )
    return MlflowClient()


def _run_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a run id (a UUID)") from None


def _args(argv: Sequence[str] | None, area: bool = False) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="one step of a scenario run (pddt_scenarios.job)")
    parser.add_argument("--run-id", type=_run_id, required=True)
    if area:
        parser.add_argument("--area", required=True)
    return parser.parse_args(argv)


def _refused(exc: RunRefused) -> int:
    print(f"refused: {exc}", file=sys.stderr)
    return 1


def plan_main(argv: Sequence[str] | None = None) -> int:
    """`plan`, then the areas as a JSON list on the last line of standard output."""
    args = _args(argv)
    store = PgRunStore.from_env()
    try:
        catalog, source, client = _catalog(), installed_source(), _client()
    except Exception as exc:  # nothing can run this row: it is claimed and failed, so that it says why rather than stay queued
        try:
            store.claim(args.run_id)
        except RunRefused as refused:
            return _refused(refused)
        store.finish(args.run_id, FAILED, _error(exc, "plan"))
        raise
    try:
        areas = plan(
            args.run_id,
            store=store,
            catalog=catalog,
            source=source,
            client=client,
            dag_run_id=store.dag_run_id,
        )
    except RunRefused as exc:
        return _refused(exc)
    print(json.dumps(areas))
    return 0


def run_area_main(argv: Sequence[str] | None = None) -> int:
    """`run_area`; exits SKIPPED when the area has no station of the spec."""
    args = _args(argv, area=True)
    try:
        n = run_area(
            args.run_id,
            args.area,
            store=PgRunStore.from_env(),
            catalog=_catalog(),
            source=installed_source(),
            client=_client(),
        )
    except RunRefused as exc:
        return _refused(exc)
    print(f"area {args.area}: {n} stations written", file=sys.stderr)
    return 0 if n else SKIPPED


def kpi_snapshot_main(argv: Sequence[str] | None = None) -> int:
    """`kpi_snapshot`: the snapshot id on the last line of standard output, an empty line when the run wrote none."""
    args = _args(argv)
    found = kpi_snapshot(args.run_id, catalog=_catalog(), client=_client())
    print("" if found is None else found)
    return 0


def succeed_main(argv: Sequence[str] | None = None) -> int:
    args = _args(argv)
    try:
        succeed(args.run_id, store=PgRunStore.from_env(), catalog=_catalog(), client=_client())
    except RunRefused as exc:
        return _refused(exc)
    return 0


def fail_main(argv: Sequence[str] | None = None) -> int:
    """Mark a still running row failed; a row already failed by its step, or in any other status, is left as it is (exit 0)."""
    args = _args(argv)
    error = "a task of the Airflow run failed before it could record why (a time limit, or the worker stopped)"
    changed = fail(args.run_id, store=PgRunStore.from_env(), error=error)
    print(f"run {args.run_id}: {'marked failed' if changed else 'left as it was'}", file=sys.stderr)
    return 0


def maintain_main(argv: Sequence[str] | None = None) -> int:
    """`maintain` on the catalogue `plan` loads; the expired snapshots by table as JSON on the last line of standard output."""
    argparse.ArgumentParser(
        description="the scenario lake's snapshot expiry (pddt_scenarios.job)"
    ).parse_args(argv)
    print(json.dumps(maintain(catalog=_catalog())))
    return 0
