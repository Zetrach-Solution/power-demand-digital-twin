"""The API entrypoint: the store from the environment, the token Verifier from the issuer's JWKS, and the application, served on 127.0.0.1.

    uvicorn dt.api.main:app --host 127.0.0.1 --port 8000
    python -m dt.api.main                       # the same, with the host fixed to 127.0.0.1; the port from PGDT_API_PORT (default 8000)

Environment (the Control Plane's names; `build_app()` reads them and a missing one stops the start naming the variable, never printing a value):
    PGDT_PUB_DSN_RO         member view, connects as pub_api_ro (dt/api/store.py checks `current_user` on every connection)
    PGDT_PUB_DSN_INTERNAL   internal view, connects as pub_api_internal; optional (without it an internal request fails when it is made)
    PGDT_PUB_DSN_LOG        the access log, connects as pub_log_w (insert only into metadata.access_log); REQUIRED: every request is written to the log and a
                            request whose row cannot be written is refused, so an API started without it would answer nothing. Different from the two above
    PGDT_PUB_DSN_SCENARIO   the scenario runs, connects as pub_scenario_w (dt/api/store.py, `ScenarioRuns`); optional: read on the scenario route's first
                            request, and without it, or with a DSN of another role, that route answers 503 and every other route is unaffected
    PGDT_AIRFLOW_API_URL    optional; the Airflow API server the scenario write route triggers `scenario_run` through (dt/api/dag_runs.py)
    PGDT_AIRFLOW_API_CREDENTIALS_FILE optional; a file with the Airflow service user's name and password, one per line. Without either
                            setting, POST /v1/scenarios/runs answers 503 and writes nothing
    PGDT_ISSUER             the token issuer, <GATEWAY_ORIGIN>/auth/realms/pgdt exactly; a token whose `iss` differs is refused
    PGDT_JWKS_URL           optional; default <PGDT_ISSUER>/protocol/openid-connect/certs (reachable through the origin)
    PGDT_JWKS_CA            optional; a CA file the key fetch trusts (the dry-run stack's Caddy uses its own CA)
    PGDT_API_PORT           optional, default 8000 (used by `python -m dt.api.main`)
    PGDT_DBT_MANIFEST       optional; dbt's manifest.json, which defines the published datasets (default dbt/target/manifest.json, written by `dbt parse`).
                            Without one, /v1/datasets and /v1/export/dataset answer 503
    PGDT_EXPORT_DIR         optional; an absolute folder outside the working tree where the dataset files are built and kept, one folder per run. Without
                            it, or without a kept audit location (PGDT_AUDIT_PATH), the dataset downloads answer 503
    OTEL_EXPORTER_OTLP_ENDPOINT optional; the OTLP endpoint the request metrics are sent to (dt/api/telemetry.py). Unset, no telemetry is set up at all

The routes are served at /v1/..., not /api/v1/...: the gateway strips the /api prefix. `dt.api.main:app` is built on first use, not at import, so importing this
module reads no environment and opens no connection; no network is touched until a token is verified.
"""

import os
import pathlib
import sys
import threading
from collections.abc import Callable, Mapping
from typing import Any

import yaml
from fastapi import FastAPI

from dt.api import app as api_app
from dt.api import dag_runs, logjson, sessions, store, telemetry, tokens

HOST = "127.0.0.1"
DEFAULT_PORT = 8000
JWKS_PATH = "/protocol/openid-connect/certs"  # Keycloak's key set under the realm
SPEC = pathlib.Path(__file__).resolve().parent / "openapi.yaml"
_built: list[Any] = []


def contract_version(spec: pathlib.Path = SPEC) -> str:
    return str(yaml.safe_load(spec.read_text(encoding="utf-8"))["info"]["version"])


def settings(env: Mapping[str, str] = os.environ) -> tuple[str, str, str | None]:
    """(issuer, jwks_url, ca_file or None). Stops with a message naming the missing variable."""
    for name in ("PGDT_ISSUER", "PGDT_PUB_DSN_RO", store.LOG_ENV):
        if not (env.get(name) or "").strip():
            sys.exit(f"[api] {name} is not set")
    issuer = env["PGDT_ISSUER"].strip().rstrip("/")
    return (
        issuer,
        (env.get("PGDT_JWKS_URL") or "").strip() or issuer + JWKS_PATH,
        (env.get("PGDT_JWKS_CA") or "").strip() or None,
    )


def build_app(
    env: Mapping[str, str] = os.environ,
    connect: Callable[[str], Any] | None = None,
    key_for: Callable[[str], Any] | None = None,
    warm: bool = False,
) -> FastAPI:
    """The servable application. `connect` and `key_for` are injectable for tests; production leaves them None. With `warm` the sums the workbench asks for first are
    built in the background (store.PubStore.warm); the server answers meanwhile and a call that arrives first builds its own."""
    issuer, jwks_url, ca_file = settings(env)
    keys = key_for or tokens.jwks_keys(jwks_url, ca_file=ca_file)
    # one list of ended sessions: the back-channel logout route writes it and the verifier reads it (dt/api/sessions.py)
    ended = sessions.EndedSessions()
    verifier = tokens.Verifier(issuer, keys, ended=ended)
    query = store.pg_query(env, connect=connect)
    pub = store.PubStore(query, contract_version())
    app = api_app.create_app(
        pub,
        resolve=tokens.resolver(verifier),
        log=store.pg_access_log(env, connect=connect),
        scenario_runs=lambda: store.ScenarioRuns(env, connect=connect),
        dag_runs=dag_runs.DagRuns(env),
        logout=sessions.LogoutTokens(issuer, keys, ended).accept,
    )
    # Request metrics over OTLP; nothing at all unless OTEL_EXPORTER_OTLP_ENDPOINT is set.
    telemetry.instrument(app, env)
    if warm:
        threading.Thread(target=query.warm, name="connection-warm", daemon=True).start()
        # the two builds read without the read bound (store.UNBOUNDED_READ): no page waits on them
        threading.Thread(
            target=store.unbounded(pub.warm), name="aggregate-warm", daemon=True
        ).start()
        threading.Thread(
            target=store.unbounded(app.state.dataset_files.warm),
            name="dataset-files-warm",
            daemon=True,
        ).start()
    return app


def __getattr__(name: str) -> Any:
    """`dt.api.main:app` for uvicorn: built on first use and kept."""
    if name == "app":
        if not _built:
            logjson.configure()
            _built.append(build_app(warm=True))
        return _built[0]
    raise AttributeError(name)


def port(env: Mapping[str, str] = os.environ) -> int:
    try:
        return int(env.get("PGDT_API_PORT") or DEFAULT_PORT)
    except ValueError:
        sys.exit("[api] PGDT_API_PORT is not a number")


def main() -> None:
    import uvicorn

    logjson.configure()
    uvicorn.run(
        "dt.api.main:app", host=HOST, port=port(), log_config=None
    )  # uvicorn's own loggers then reach the one JSON handler


if __name__ == "__main__":
    main()
