"""The API's client of the Airflow 3 REST API (decision 0081 points 3 and 6): it triggers the DAG `scenario_run` for one queued scenario run.

Product: the Airflow 3 REST API (`POST /auth/token`, then `POST /api/v2/dags/{dag_id}/dagRuns`), reached with `urllib.request`: the official
`apache-airflow-client` is not in the lock, and two JSON posts do not need it.

Settings from the environment, both optional for the API's start (without them the write route answers 503 before it writes anything):
    PGDT_AIRFLOW_API_URL               the base URL of the Airflow API server
    PGDT_AIRFLOW_API_CREDENTIALS_FILE  a file holding the service user's name and password, one per line; read on every trigger, never logged

The client follows no redirect (ASVS 5.0 V15.3.2): its opener's redirect handler declines every 3xx, so the service user's token never leaves
for the address a `Location` names, and a 3xx is a failed trigger, never a triggered one (V16.5.3). The base URL's scheme is allow-listed to
`http` and `https` with a host, checked before the credentials file is read. The pattern is PyJWT's `PyJWKClient`.

The DAG run id is the scenario run's own, `scenario__<run_id>`, so a trigger is idempotent: a second trigger of the same run is answered 409 by
Airflow, which counts as triggered, and never starts a second DAG run.
"""

import json
import os
import pathlib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

URL_ENV, CREDENTIALS_ENV = "PGDT_AIRFLOW_API_URL", "PGDT_AIRFLOW_API_CREDENTIALS_FILE"
DAG_ID = "scenario_run"
TIMEOUT = 5  # seconds, per request
TRIGGERED = (200, 201, 409)  # 409: that DAG run exists already, so the run is triggered

# A post takes (url, JSON body, headers) and returns (status, parsed JSON body or None). Injectable for tests.
Post = Callable[[str, dict[str, Any], dict[str, str]], tuple[int, Any]]


class TriggerFailed(Exception):
    """The DAG run could not be triggered; the scenario run stays queued, and a re-submit of the same spec tries again."""


def dag_run_id(run_id: str) -> str:
    """The DAG run id of a scenario run: deterministic, so a retry finds the DAG run the first trigger made."""
    return f"scenario__{run_id}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Declines every redirect, so a 3xx reaches the caller as HTTPError."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _post(url: str, body: dict[str, Any], headers: dict[str, str]) -> tuple[int, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"content-type": "application/json", **headers},
        method="POST",
    )
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, None


class DagRuns:
    """Triggers `scenario_run` through the Airflow REST API as the service user of the credentials file."""

    def __init__(self, env: Mapping[str, str] = os.environ, post: Post = _post) -> None:
        self.env, self.post = env, post

    def configured(self) -> bool:
        """Both settings are present; nothing is read or reached."""
        return all((self.env.get(name) or "").strip() for name in (URL_ENV, CREDENTIALS_ENV))

    def trigger(self, run_id: str) -> None:
        """Start the DAG run of one scenario run, or find it started. Raises TriggerFailed naming the step, never a credential."""
        if not self.configured():
            raise TriggerFailed(f"{URL_ENV} and {CREDENTIALS_ENV} are required")
        base = self.env[URL_ENV].strip().rstrip("/")
        try:
            parts = urllib.parse.urlsplit(base)
            allowed = parts.scheme in ("http", "https") and bool(parts.hostname)
        except ValueError:  # a malformed host, such as an unclosed IPv6 bracket
            allowed = False
        if not allowed:
            raise TriggerFailed(f"{URL_ENV} must be an http or https URL with a host")
        try:
            lines = (
                pathlib.Path(self.env[CREDENTIALS_ENV].strip())
                .read_text(encoding="utf-8")
                .splitlines()
            )
            username, password = lines[0].strip(), lines[1].strip()
        except (OSError, IndexError, UnicodeDecodeError) as e:
            raise TriggerFailed(
                f"the credentials file cannot be read ({type(e).__name__})"
            ) from None
        try:
            status, answer = self.post(
                f"{base}/auth/token", {"username": username, "password": password}, {}
            )
            token = answer.get("access_token") if isinstance(answer, dict) else None
            if status not in (200, 201) or not isinstance(token, str) or not token:
                raise TriggerFailed(f"no token from the Airflow API (status {status})")
            body = {
                "dag_run_id": dag_run_id(run_id),
                "logical_date": None,
                "conf": {"run_id": run_id},
            }
            status, _ = self.post(
                f"{base}/api/v2/dags/{DAG_ID}/dagRuns", body, {"authorization": f"Bearer {token}"}
            )
        except TriggerFailed:
            raise
        except Exception as e:  # a timeout, a refused connection, an answer that is not JSON
            raise TriggerFailed(f"the Airflow API cannot be reached ({type(e).__name__})") from None
        if status not in TRIGGERED:
            raise TriggerFailed(f"the Airflow API refused the trigger (status {status})")
