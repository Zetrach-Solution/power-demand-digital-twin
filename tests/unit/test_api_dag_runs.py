"""The Airflow client of the API follows no redirect and allow-lists its base URL's scheme (ASVS 5.0 V15.3.2, V16.5.3).

Two loopback servers on 127.0.0.1: the Airflow stand-in, and an "elsewhere" server that a redirect names and that records every request.
"""

import http.server
import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from dt.api import dag_runs
from dt.api.dag_runs import DagRuns, StopFailed, TriggerFailed


class _Server:
    def __init__(self, answer: Any) -> None:
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.bodies: list[bytes] = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _handle(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                owner.bodies.append(self.rfile.read(length) if length else b"")
                owner.requests.append(
                    (self.command, self.path, {k.lower(): v for k, v in self.headers.items()})
                )
                status, headers, body = answer(self.path)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = _handle

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


TOKEN = (200, {"content-type": "application/json"}, b'{"access_token": "service-token"}')
OK = (200, {"content-type": "application/json"}, b"{}")


@pytest.fixture
def elsewhere() -> Iterator[_Server]:
    server = _Server(lambda path: OK)
    yield server
    server.close()


@pytest.fixture
def credentials(tmp_path: Any) -> str:
    path = tmp_path / "airflow_credentials"
    path.write_text("svc\nsecret-password\n", encoding="utf-8")
    return str(path)


def _airflow(token: Any, dag_runs_answer: Any) -> _Server:
    return _Server(lambda path: token if path == "/auth/token" else dag_runs_answer)


def _client(url: str, credentials: str) -> DagRuns:
    return DagRuns(env={dag_runs.URL_ENV: url, dag_runs.CREDENTIALS_ENV: credentials})


@pytest.mark.parametrize("status", [200, 201, 409])
def test_trigger_succeeds_through_the_real_post(status: int, credentials: str) -> None:
    airflow = _airflow(TOKEN, (status, {}, b""))
    try:
        _client(airflow.url, credentials).trigger("r1")
    finally:
        airflow.close()
    assert [(m, p) for m, p, _ in airflow.requests] == [
        ("POST", "/auth/token"),
        ("POST", f"/api/v2/dags/{dag_runs.DAG_ID}/dagRuns"),
    ]
    assert airflow.requests[1][2]["authorization"] == "Bearer service-token"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_on_dag_runs_fails_and_reaches_nothing(
    status: int, credentials: str, elsewhere: _Server
) -> None:
    airflow = _airflow(TOKEN, (status, {"location": f"{elsewhere.url}/stolen"}, b""))
    try:
        with pytest.raises(TriggerFailed, match=rf"refused the trigger \(status {status}\)") as e:
            _client(airflow.url, credentials).trigger("r1")
    finally:
        airflow.close()
    assert elsewhere.requests == []
    assert "service-token" not in str(e.value) and "secret-password" not in str(e.value)


def test_a_redirect_on_the_token_fails_and_reaches_nothing(
    credentials: str, elsewhere: _Server
) -> None:
    airflow = _airflow((302, {"location": f"{elsewhere.url}/auth/token"}, b""), OK)
    try:
        with pytest.raises(TriggerFailed, match=r"no token .*status 302"):
            _client(airflow.url, credentials).trigger("r1")
    finally:
        airflow.close()
    assert elsewhere.requests == []
    assert len(airflow.requests) == 1


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "ftp://airflow.example/", "http://", "http:///path", "http://["]
)
def test_a_base_url_outside_the_allow_list_fails_before_the_credentials_are_read(
    url: str, tmp_path: Any
) -> None:
    missing = str(tmp_path / "no_such_file")
    with pytest.raises(TriggerFailed, match=rf"{dag_runs.URL_ENV} must be an http or https URL"):
        _client(url, missing).trigger("r1")
    with pytest.raises(StopFailed, match=rf"{dag_runs.URL_ENV} must be an http or https URL"):
        _client(url, missing).stop("r1")


# ---- stop (#2189): PATCH the DAG run's state to failed -----------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [200, 404])
def test_stop_patches_the_dag_run_failed_and_a_dag_run_airflow_does_not_have_is_stopped(
    status: int, credentials: str
) -> None:
    airflow = _airflow(TOKEN, (status, {}, b""))
    try:
        _client(airflow.url, credentials).stop("r1")
    finally:
        airflow.close()
    assert [(m, p) for m, p, _ in airflow.requests] == [
        ("POST", "/auth/token"),
        ("PATCH", f"/api/v2/dags/{dag_runs.DAG_ID}/dagRuns/{dag_runs.dag_run_id('r1')}"),
    ]
    assert airflow.requests[1][2]["authorization"] == "Bearer service-token"
    assert json.loads(airflow.bodies[1]) == {"state": "failed"}


@pytest.mark.parametrize("status", [400, 401, 403, 409, 500])
def test_stop_fails_on_any_other_answer_naming_the_status_and_never_a_credential(
    status: int, credentials: str
) -> None:
    airflow = _airflow(TOKEN, (status, {}, b""))
    try:
        with pytest.raises(StopFailed, match=rf"refused the stop \(status {status}\)") as e:
            _client(airflow.url, credentials).stop("r1")
    finally:
        airflow.close()
    assert "service-token" not in str(e.value) and "secret-password" not in str(e.value)


def test_stop_fails_when_the_airflow_api_cannot_be_reached(credentials: str) -> None:
    def unreachable(url: str, body: Any, headers: Any, method: str = "POST") -> Any:
        if url.endswith("/auth/token"):
            return 200, {"access_token": "service-token"}
        raise TimeoutError("timed out")

    client = DagRuns(
        env={dag_runs.URL_ENV: "http://airflow", dag_runs.CREDENTIALS_ENV: credentials},
        post=unreachable,
    )
    with pytest.raises(StopFailed, match=r"cannot be reached \(TimeoutError\)"):
        client.stop("r1")


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_on_stop_fails_and_reaches_nothing(
    status: int, credentials: str, elsewhere: _Server
) -> None:
    airflow = _airflow(TOKEN, (status, {"location": f"{elsewhere.url}/stolen"}, b""))
    try:
        with pytest.raises(StopFailed, match=rf"refused the stop \(status {status}\)"):
            _client(airflow.url, credentials).stop("r1")
    finally:
        airflow.close()
    assert elsewhere.requests == []
