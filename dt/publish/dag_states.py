"""The live Airflow DAGs and pools against git (#1892, #2112, epic #1390): GitOps drift detection, report-only.

Git declares the DAGs, the `dag_id=` of every file of orchestration/dags/ (check_result.read_dags, read with `ast`, never imported), and
declares each of them unpaused: a new DAG starts paused on a new Airflow and a person unpauses it (orchestration/wsl/airflow_env.sh), and no
runbook names a DAG that stays paused on pgdt-svc. The live state is Airflow's own stable REST API, `GET /api/v2/dags` (`dag_id`,
`is_paused`), read as the account's SimpleAuthManager user. Every difference is one line and one StatsD gauge of 1,
`pgdt.airflow_dag_drift.<state>.<dag_id>`, where the state is
    missing  in git, not in Airflow (a file that does not import, or a deploy that did not land);
    extra    in Airflow, not in git (a renamed DAG's old id, or a DAG git never held);
    paused   in git and in Airflow, but paused (a run triggered now, `scenario_run`'s from the API among them, stays queued);
    no_lineage  in git and in Airflow, and its newest finished run left no run in Marquez (#1960): git declares that every DAG emits lineage
             (`pgdt_pins.enable`), so a provider that is off, or a wrong transport, namespace or config path, which it only logs, is a drift.
The first three open PgdtAirflowDagDrift, the fourth PgdtLineageNotReceived, one issue per DAG (conf/observability/rules.yaml). Nothing is
ever paused, unpaused or triggered here (unpausing is a person's act), and nothing is written to Marquez.

Pools are the other Airflow objects compared (#2112). Git declares one, `POOL` of orchestration/pgdt_pins.py with `POOL_SLOTS` of
orchestration/pgdt_loaders.py (read with `ast`, never imported), which orchestration/wsl/start_airflow.sh sets only when Airflow starts. The live
pools are `GET /api/v2/pools` (`name`, `slots`); each difference is one line and one gauge, `pgdt.airflow_pool_drift.<state>.<pool>`, where the
state is `missing`, `slots` (the live slots differ from git's) or `extra`, and opens PgdtAirflowPoolDrift. Airflow's own `default_pool` is never
extra: Airflow creates it on every metadata database and refuses to delete it, and no PGDT task runs in it. No pool is ever set, created or
deleted here; the next start converges it.

The Healthchecks checks are the third inventory (#2186): for each check that the clone's infra/terraform/healthchecks/main.tf declares in
`local.checks` (check_result.healthchecks_checks), one gauge `pgdt.healthchecks_declared.<check name>` of 1, sent every morning whatever
the account holds. Nothing here reads Healthchecks: the store already scrapes the checks it holds (`hc_check_up`), and PgdtCheckGone fires
for a declared check it does not hold (never applied, or deleted or renamed by hand). There is no `extra` state: an apply runs from `main`,
ahead of the release tag, so a check that exists but is not yet released is not drift. A main.tf that is missing, or holds an entry the
reader refuses, is a reader fault (exit 1).
Product: Healthchecks.io's Prometheus endpoint and the statsd_exporter, joined in PromQL. Terraform's own drift detection (`terraform plan
-refresh-only -detailed-exitcode`, HCP Terraform's health assessments) is the right owner and was searched: it does not fit yet, since no run
of infra/terraform/healthchecks can be made while its HCP Terraform token is parked (#1415), and this host holds neither that token nor the
Healthchecks API key. When the scheduled drift plan of that folder runs, this gauge and the declared side of PgdtCheckGone leave.

Lineage is judged per DAG on Airflow's newest run in state success or failed that started within the last 26 hours and ended at least
10 minutes ago (`GET /api/v2/dags/{dag_id}/dagRuns`); a DAG with no such run is not judged (PgdtAirflowDagStale owns it). The run was received
when a job of the provider's namespace (`AIRFLOW__OPENLINEAGE__NAMESPACE`) named `<dag_id>` or `<dag_id>.<task_id>` has a latest run that
started (else was created) no earlier than 5 minutes before the Airflow run's start. Marquez is the `transport.url` of the provider's own
client file (`AIRFLOW__OPENLINEAGE__CONFIG_PATH`), on 127.0.0.1 only. `AIRFLOW__OPENLINEAGE__DISABLED=True` (PGDT_LINEAGE=off): nothing
is judged, and one line says so.

Product: the Airflow 3 REST API (`POST /auth/token`, then `GET /api/v2/dags`, `/dagRuns` and `/pools`), Marquez's API (`GET /api/v1/namespaces/{ns}/jobs`),
reached with `urllib.request` as dt/api/dag_runs.py does, and the Prometheus statsd_exporter through Airflow's own StatsD settings
(freshness_rows.statsd_sender).

Settings from the environment every task inherits from orchestration/wsl/airflow_env.sh: `AIRFLOW__API__PORT` (the API on 127.0.0.1),
`AIRFLOW_HOME`, whose `simple_auth_manager_passwords.json.generated` holds the user's password (never printed), and the provider's
`AIRFLOW__OPENLINEAGE__*`. The exit is 0 when every difference was reported, none included, and 1 when Airflow, Marquez or git could not be
read: the task, and so the run, is red for a fault of the reader alone, and a drift is never a pass by omission.
"""

import ast
import datetime
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import yaml

from dt.publish import check_result
from dt.publish.freshness_rows import ReportError, statsd_sender

TIMEOUT = 10  # seconds, per request
PAGE = 100  # Airflow's default maximum page size, and the page asked of Marquez
PASSWORDS = "simple_auth_manager_passwords.json.generated"
STATES = ("missing", "extra", "paused", "no_lineage")
POOL_STATES = ("missing", "slots", "extra")
DEFAULT_POOL = (
    "default_pool"  # Airflow's own, on every metadata database: never declared, never extra
)
ORCHESTRATION = check_result.DAGS.parent
RUNS = 25  # the newest runs of a DAG read for its newest finished one
WINDOW = datetime.timedelta(hours=26)  # a run started earlier is not judged
# A run that ended later than SETTLE ago is not judged yet (the provider sends after the end); a Marquez run may start SKEW before
# Airflow's own start_date.
SETTLE = datetime.timedelta(minutes=10)
SKEW = datetime.timedelta(minutes=5)

# A request takes (method, url, JSON body or None, headers) and returns (status, parsed JSON body or None). Injectable for tests.
Request = Callable[[str, str, dict[str, Any] | None, dict[str, str]], tuple[int, Any]]


def _request(
    method: str, url: str, body: dict[str, Any] | None, headers: dict[str, str]
) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"content-type": "application/json", **headers}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None


def git_dags(folder: pathlib.Path | str = check_result.DAGS) -> set[str]:
    """The dag_ids git declares: one per DAG file of the folder, its literal `dag_id=`, else the file's name, as a loader DAG's
    (pgdt_loaders.Family.dag_id, `pgdt_load_<family>` in the file `pgdt_load_<family>.py`; tests/unit/test_dag_states.py holds the two equal)."""
    dags = check_result.read_dags(folder)
    return {dag.get("dag_id") or name.removesuffix(".py") for name, dag in dags.items()}


def _token(env: Mapping[str, str], request: Request) -> tuple[str, dict[str, str]]:
    """(the API's base URL, its authorization header) for the one SimpleAuthManager user."""
    port, home = (env.get(n, "").strip() for n in ("AIRFLOW__API__PORT", "AIRFLOW_HOME"))
    if not port or not home:
        raise ReportError(
            "AIRFLOW__API__PORT and AIRFLOW_HOME (orchestration/wsl/airflow_env.sh) are not both set"
        )
    try:
        users = json.loads(pathlib.Path(home, PASSWORDS).read_text(encoding="utf-8"))
        ((username, password),) = users.items()
    except (OSError, ValueError, AttributeError) as e:
        raise ReportError(
            f"{PASSWORDS} in AIRFLOW_HOME cannot be read as one user ({type(e).__name__})"
        ) from None
    base = f"http://127.0.0.1:{port}"
    status, answer = _reached(
        "the Airflow API",
        request,
        "POST",
        f"{base}/auth/token",
        {"username": username, "password": password},
    )
    token = answer.get("access_token") if isinstance(answer, dict) else None
    if status not in (200, 201) or not isinstance(token, str) or not token:
        raise ReportError(f"no token from the Airflow API (status {status})")
    return base, {"authorization": f"Bearer {token}"}


def _reached(
    what: str,
    request: Request,
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """One request; a timeout, a refused connection or an answer that is not JSON is a ReportError naming `what`."""
    try:
        return request(method, url, body, headers or {})
    except Exception as e:
        raise ReportError(f"{what} cannot be reached ({type(e).__name__})") from None


def _listed(env: Mapping[str, str], request: Request, key: str, noun: str) -> list[Any]:
    """Every item of the Airflow API's list `/api/v2/<key>`, paged by total_entries; ReportError for an answer that is not a page of it."""
    base, auth = _token(env, request)
    items: list[Any] = []
    while True:
        url = f"{base}/api/v2/{key}?limit={PAGE}&offset={len(items)}"
        status, answer = _reached("the Airflow API", request, "GET", url, None, auth)
        page = answer.get(key) if isinstance(answer, dict) else None
        total = answer.get("total_entries") if isinstance(answer, dict) else None
        if status != 200 or not isinstance(page, list) or not isinstance(total, int):
            raise ReportError(f"the Airflow API did not list the {noun} (status {status})")
        items += page
        if not page or len(items) >= total:
            return items


def _has(item: Any, name: str, kind: type, value: str, of: type) -> bool:
    """A dict whose `name` is a `kind` and whose `value` is an `of`, a bool never standing in for an int."""
    if not isinstance(item, dict) or not isinstance(item.get(name), kind):
        return False
    v = item.get(value)
    return isinstance(v, of) and (of is bool or not isinstance(v, bool))


def live_dags(env: Mapping[str, str] = os.environ, request: Request = _request) -> dict[str, bool]:
    """{dag_id: is_paused} for every DAG Airflow's API lists. ReportError naming the step, never a credential, for anything else."""
    dags = _listed(env, request, "dags", "DAGs")
    if not all(_has(d, "dag_id", str, "is_paused", bool) for d in dags):
        raise ReportError("the Airflow API listed a DAG without a dag_id and is_paused")
    return {d["dag_id"]: d["is_paused"] for d in dags}


def _constant(path: pathlib.Path, name: str) -> Any:
    """The literal a module assigns to `name` at its top level, read with `ast`; ReportError when it assigns none."""
    for node in ast.parse(path.read_text(encoding="utf-8"), filename=str(path)).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            try:
                return ast.literal_eval(node.value)
            except ValueError:
                break
    raise ReportError(f"{path.name} assigns no literal {name}")


def git_pools(folder: pathlib.Path | str = ORCHESTRATION) -> dict[str, int]:
    """{pool: slots} git declares, pgdt_pins.POOL with pgdt_loaders.POOL_SLOTS, read without importing either (dt never imports orchestration)."""
    pool = {
        "name": _constant(pathlib.Path(folder, "pgdt_pins.py"), "POOL"),
        "slots": _constant(pathlib.Path(folder, "pgdt_loaders.py"), "POOL_SLOTS"),
    }
    if not _has(pool, "name", str, "slots", int):
        raise ReportError("git's POOL and POOL_SLOTS are not a name and a number of slots")
    return {pool["name"]: pool["slots"]}


def live_pools(env: Mapping[str, str] = os.environ, request: Request = _request) -> dict[str, int]:
    """{pool: slots} for every pool Airflow's API lists; ReportError as live_dags."""
    pools = _listed(env, request, "pools", "pools")
    if not all(_has(p, "name", str, "slots", int) for p in pools):
        raise ReportError("the Airflow API listed a pool without a name and slots")
    return {p["name"]: p["slots"] for p in pools}


def pool_differences(git: Mapping[str, int], live: Mapping[str, int]) -> list[tuple[str, str]]:
    """(state, pool) for each difference, sorted by state as POOL_STATES orders them, then by pool. DEFAULT_POOL is never extra: Airflow
    creates it on every metadata database and refuses to delete it, so git cannot hold it otherwise, and no PGDT task runs in it."""
    found = [("missing", p) for p in git if p not in live]
    found += [("slots", p) for p in git if p in live and live[p] != git[p]]
    found += [("extra", p) for p in live if p not in git and p != DEFAULT_POOL]
    return sorted(found, key=lambda f: (POOL_STATES.index(f[0]), f[1]))


def differences(git: Iterable[str], live: Mapping[str, bool]) -> list[tuple[str, str]]:
    """(state, dag_id) for each difference, sorted by state as STATES orders them, then by dag_id."""
    declared, listed = set(git), set(live)
    found = [("missing", d) for d in declared - listed] + [("extra", d) for d in listed - declared]
    found += [("paused", d) for d in declared & listed if live[d]]
    return sorted(found, key=lambda f: (STATES.index(f[0]), f[1]))


def _time(value: Any) -> datetime.datetime | None:
    """An ISO 8601 timestamp with its offset, as both APIs write it; None for anything else."""
    try:
        t = datetime.datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return t if t is not None and t.tzinfo is not None else None


def _finished(
    base: str, auth: dict[str, str], dag_id: str, now: datetime.datetime, request: Request
) -> datetime.datetime | None:
    """The start of the DAG's newest run in state success or failed that started within WINDOW and ended SETTLE ago, else None."""
    quoted = urllib.parse.quote(dag_id, safe="")
    url = f"{base}/api/v2/dags/{quoted}/dagRuns?order_by=-start_date&limit={RUNS}"
    status, answer = _reached("the Airflow API", request, "GET", url, None, auth)
    runs = answer.get("dag_runs") if isinstance(answer, dict) else None
    if status != 200 or not isinstance(runs, list):
        raise ReportError(f"the Airflow API did not list the runs of {dag_id} (status {status})")
    for run in runs:
        if not isinstance(run, dict) or run.get("state") not in ("success", "failed"):
            continue
        start, end = _time(run.get("start_date")), _time(run.get("end_date"))
        if start and end and start >= now - WINDOW and end <= now - SETTLE:
            return start
    return None


def _marquez(env: Mapping[str, str]) -> tuple[str, str]:
    """(Marquez's base URL, the provider's job namespace), from the provider's own settings: no second address."""
    names = ("AIRFLOW__OPENLINEAGE__CONFIG_PATH", "AIRFLOW__OPENLINEAGE__NAMESPACE")
    path, namespace = (env.get(n, "").strip() for n in names)
    if not path or not namespace:
        raise ReportError(
            f"{' and '.join(names)} (orchestration/wsl/airflow_env.sh) are not both set"
        )
    try:
        url = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))["transport"]["url"]
        host = urllib.parse.urlsplit(url).hostname
    except (OSError, yaml.YAMLError, LookupError, TypeError, AttributeError, ValueError) as e:
        raise ReportError(
            f"the OpenLineage config names no transport.url ({type(e).__name__})"
        ) from None
    if host != "127.0.0.1":
        raise ReportError(f"the OpenLineage transport.url is on {host}, not 127.0.0.1")
    return url.rstrip("/"), namespace


def _marquez_runs(
    url: str, namespace: str, request: Request
) -> dict[str, datetime.datetime | None]:
    """{job name: when its latest run started, else was created; None without one} for every job of the namespace, paged by totalCount."""
    jobs: dict[str, datetime.datetime | None] = {}
    quoted = urllib.parse.quote(namespace, safe="")
    while True:
        page_url = f"{url}/api/v1/namespaces/{quoted}/jobs?limit={PAGE}&offset={len(jobs)}"
        status, answer = _reached("Marquez", request, "GET", page_url)
        page = answer.get("jobs") if isinstance(answer, dict) else None
        total = answer.get("totalCount") if isinstance(answer, dict) else None
        if status != 200 or not isinstance(page, list) or not isinstance(total, int):
            raise ReportError(f"Marquez did not list the jobs of {namespace} (status {status})")
        for job in page:
            if not (
                isinstance(job, dict) and isinstance(job.get("name"), str) and "latestRun" in job
            ):
                raise ReportError("Marquez listed a job without a name and a latestRun")
            run = job["latestRun"]
            at = (run.get("startedAt") or run.get("createdAt")) if isinstance(run, dict) else None
            jobs[job["name"]] = _time(at)
        if not page or len(jobs) >= total:
            return jobs


def no_lineage(
    dags: Iterable[str],
    env: Mapping[str, str] = os.environ,
    request: Request = _request,
    now: datetime.datetime | None = None,
) -> list[str] | None:
    """The sorted dag_ids whose newest finished run left no run in Marquez; None when lineage is off on this host, and nothing is judged."""
    if env.get("AIRFLOW__OPENLINEAGE__DISABLED", "").strip().lower() == "true":
        return None
    now = now or datetime.datetime.now(datetime.UTC)
    url, namespace = _marquez(env)
    base, auth = _token(env, request)
    started = {d: s for d in sorted(dags) if (s := _finished(base, auth, d, now, request))}
    if not started:
        return []
    runs = _marquez_runs(url, namespace, request)

    def received(dag_id: str, start: datetime.datetime) -> bool:
        return any(
            (name == dag_id or name.startswith(f"{dag_id}."))
            and t is not None
            and t >= start - SKEW
            for name, t in runs.items()
        )

    return [d for d, s in started.items() if not received(d, s)]


def _safe(name: str) -> str:
    """A character StatsD or the exporter's glob would split on becomes `_`."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


def gauge(state: str, name: str, series: str = "airflow_dag_drift") -> str:
    """The StatsD name of one difference."""
    return f"pgdt.{series}.{state}.{_safe(name)}"


def git_checks(path: pathlib.Path | str = check_result.HEALTHCHECKS_TF) -> list[str]:
    """The names of the Healthchecks checks main.tf declares, in the file's order; ReportError for a file the reader refuses."""
    try:
        return [name for name, *_ in check_result.healthchecks_checks(path).values()]
    except (ValueError, IndexError) as e:
        raise ReportError(
            f"{pathlib.Path(path).name} cannot be read as local.checks: {e}"
        ) from None


def main(argv: list[str] | None = None) -> int:
    """`python -c 'from dt.publish.dag_states import main; main()'` [--dags FOLDER] [--healthchecks MAIN_TF]: report each live DAG and pool that
    differs from git, and each Healthchecks check git declares; exit 1 when Airflow, Marquez or git cannot be read."""
    import argparse

    ap = argparse.ArgumentParser(description=(main.__doc__ or "").split("\n")[0])
    ap.add_argument("--dags", default=str(check_result.DAGS))
    ap.add_argument("--healthchecks", default=str(check_result.HEALTHCHECKS_TF))
    args = ap.parse_args(argv)
    try:
        git, live = git_dags(args.dags), live_dags()
        found = differences(git, live)
        lineage = no_lineage(git & set(live))
        found += [("no_lineage", d) for d in lineage or ()]
        pools = pool_differences(git_pools(), live_pools())
        checks = git_checks(args.healthchecks)
        send = statsd_sender() if found or pools or checks else None
    except (ReportError, OSError, SyntaxError) as e:
        print(f"dag_states: {e}", file=sys.stderr)
        return 1
    if lineage is None:
        print(
            "dag_states: lineage is off on this host (AIRFLOW__OPENLINEAGE__DISABLED); no DAG judged for it"
        )
    for state, dag_id in found:
        print(f"{state}: {dag_id}")
        if send:
            send(gauge(state, dag_id))
    for state, pool in pools:
        print(f"pool {state}: {pool}")
        if send:
            send(gauge(state, pool, "airflow_pool_drift"))
    for name in checks:
        if send:
            send(f"pgdt.healthchecks_declared.{_safe(name)}")
    print(f"dag_states: {len(checks)} Healthchecks check(s) declared")
    print(f"dag_states: {len(found) + len(pools)} difference(s) from git")
    return 0
