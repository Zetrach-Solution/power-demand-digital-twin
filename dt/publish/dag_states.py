"""The live Airflow DAGs against git (#1892, epic #1390): GitOps drift detection, report-only.

Git declares the DAGs, the `dag_id=` of every file of orchestration/dags/ (check_result.read_dags, read with `ast`, never imported), and
declares each of them unpaused: a new DAG starts paused on a new Airflow and a person unpauses it (orchestration/wsl/airflow_env.sh), and no
runbook names a DAG that stays paused on pgdt-svc. The live state is Airflow's own stable REST API, `GET /api/v2/dags` (`dag_id`,
`is_paused`), read as the account's SimpleAuthManager user. Every difference is one line and one StatsD gauge of 1,
`pgdt.airflow_dag_drift.<state>.<dag_id>`, where the state is
    missing  in git, not in Airflow (a file that does not import, or a deploy that did not land);
    extra    in Airflow, not in git (a renamed DAG's old id, or a DAG git never held);
    paused   in git and in Airflow, but paused (a run triggered now, `scenario_run`'s from the API among them, stays queued).
The store's PgdtAirflowDagDrift opens one issue per DAG (conf/observability/rules.yaml). Nothing is ever paused or unpaused here: unpausing is a
person's act.

Product: the Airflow 3 REST API (`POST /auth/token`, then `GET /api/v2/dags`), reached with `urllib.request` as dt/api/dag_runs.py does, and the
Prometheus statsd_exporter through Airflow's own StatsD settings (freshness_rows.statsd_sender).

Settings from the environment every task inherits from orchestration/wsl/airflow_env.sh: `AIRFLOW__API__PORT` (the API on 127.0.0.1) and
`AIRFLOW_HOME`, whose `simple_auth_manager_passwords.json.generated` holds the user's password (never printed). The exit is 0 when every
difference was reported, none included, and 1 when the live state could not be read: the task, and so the run, is red for a fault of the
reader alone, and a drift is never a pass by omission.
"""

import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from dt.publish import check_result
from dt.publish.freshness_rows import ReportError, statsd_sender

TIMEOUT = 10  # seconds, per request
PAGE = 100  # Airflow's default maximum page size
PASSWORDS = "simple_auth_manager_passwords.json.generated"
STATES = ("missing", "extra", "paused")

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


def live_dags(env: Mapping[str, str] = os.environ, request: Request = _request) -> dict[str, bool]:
    """{dag_id: is_paused} for every DAG Airflow's API lists. ReportError naming the step, never a credential, for anything else."""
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
    try:
        status, answer = request(
            "POST", f"{base}/auth/token", {"username": username, "password": password}, {}
        )
        token = answer.get("access_token") if isinstance(answer, dict) else None
        if status not in (200, 201) or not isinstance(token, str) or not token:
            raise ReportError(f"no token from the Airflow API (status {status})")
        dags: dict[str, bool] = {}
        while True:
            url = f"{base}/api/v2/dags?limit={PAGE}&offset={len(dags)}"
            status, answer = request("GET", url, None, {"authorization": f"Bearer {token}"})
            page = answer.get("dags") if isinstance(answer, dict) else None
            total = answer.get("total_entries") if isinstance(answer, dict) else None
            if status != 200 or not isinstance(page, list) or not isinstance(total, int):
                raise ReportError(f"the Airflow API did not list the DAGs (status {status})")
            for dag in page:
                if not (
                    isinstance(dag, dict)
                    and isinstance(dag.get("dag_id"), str)
                    and isinstance(dag.get("is_paused"), bool)
                ):
                    raise ReportError("the Airflow API listed a DAG without a dag_id and is_paused")
                dags[dag["dag_id"]] = dag["is_paused"]
            if not page or len(dags) >= total:
                return dags
    except ReportError:
        raise
    except Exception as e:  # a timeout, a refused connection, an answer that is not JSON
        raise ReportError(f"the Airflow API cannot be reached ({type(e).__name__})") from None


def differences(git: Iterable[str], live: Mapping[str, bool]) -> list[tuple[str, str]]:
    """(state, dag_id) for each difference, sorted by state as STATES orders them, then by dag_id."""
    declared, listed = set(git), set(live)
    found = [("missing", d) for d in declared - listed] + [("extra", d) for d in listed - declared]
    found += [("paused", d) for d in declared & listed if live[d]]
    return sorted(found, key=lambda f: (STATES.index(f[0]), f[1]))


def gauge(state: str, dag_id: str) -> str:
    """The StatsD name of one difference; a character StatsD or the exporter's glob would split on becomes `_`."""
    return f"pgdt.airflow_dag_drift.{state}.{re.sub(r'[^A-Za-z0-9_-]', '_', dag_id)}"


def main(argv: list[str] | None = None) -> int:
    """`python -c 'from dt.publish.dag_states import main; main()'` [--dags FOLDER]: report each live DAG that differs from git; exit 1 when
    the live state or git cannot be read."""
    import argparse

    ap = argparse.ArgumentParser(description=(main.__doc__ or "").split("\n")[0])
    ap.add_argument("--dags", default=str(check_result.DAGS))
    args = ap.parse_args(argv)
    try:
        found = differences(git_dags(args.dags), live_dags())
        send = statsd_sender() if found else None
    except (ReportError, OSError, SyntaxError) as e:
        print(f"dag_states: {e}", file=sys.stderr)
        return 1
    for state, dag_id in found:
        print(f"{state}: {dag_id}")
        if send:
            send(gauge(state, dag_id))
    print(f"dag_states: {len(found)} DAG(s) differ from git")
    return 0
