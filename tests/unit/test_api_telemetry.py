"""dt/api/telemetry.py: request metrics over OTLP, off unless OTEL_EXPORTER_OTLP_ENDPOINT is set, and kept to an attribute allowlist (decision 0058).

The application is built by dt/api/main.build_app as in production, with the fake database and the locally signed tokens of test_api_main. The
exporting reader is replaced by the SDK's in-memory reader, so nothing is sent anywhere.
"""
import pathlib
import sys
import threading

import pytest
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from test_api_main import ENV, KEY, FakeConn, call, token  # noqa: E402

from dt.api import main, telemetry  # noqa: E402

ENDPOINT = "http://127.0.0.1:4318"
ALLOWED = {"http.route", "http.request.method", "http.response.status_code"}


def build(env):
    conn = FakeConn()
    conn.log = FakeConn("pub_log_w")
    return main.build_app(env, connect=lambda dsn: conn.log if dsn.endswith("/log") else conn, key_for=lambda t: KEY.public_key())


@pytest.fixture
def reader(monkeypatch):
    """The in-memory reader in place of the OTLP one; the semantic-convention variable the module sets is restored afterwards."""
    monkeypatch.delenv(telemetry.SEMCONV_OPT_IN_ENV, raising=False)
    memory = InMemoryMetricReader()
    monkeypatch.setattr(telemetry, "exporting_reader", lambda: memory)
    yield memory
    memory.shutdown()


def points(memory):
    """(metric name, attributes, count) of every data point, and the resource attributes, of what the reader holds."""
    found, resources = [], []
    data = memory.get_metrics_data()                                      # None when nothing was recorded
    for rm in data.resource_metrics if data else []:
        resources.append(dict(rm.resource.attributes))
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                found += [(m.name, dict(p.attributes), p.count) for p in m.data.data_points]
    return found, resources


def test_without_the_endpoint_nothing_is_set_up_and_requests_work_as_before(monkeypatch):
    monkeypatch.delenv(telemetry.ENDPOINT_ENV, raising=False)
    monkeypatch.setattr(telemetry, "exporting_reader", lambda: pytest.fail("a reader was made without the endpoint"))
    before = set(threading.enumerate())
    app = build(ENV)
    # No exporter thread. Only threads that appeared during the build count: a worker of the shared test process may end meanwhile.
    started = set(threading.enumerate()) - before
    assert not [t.name for t in started if t.name.startswith("Otel")]
    assert not getattr(app, "_is_instrumented_by_opentelemetry", False)  # the instrumentation never touched the application
    assert telemetry.instrument(app, {**ENV, telemetry.ENDPOINT_ENV: "  "}) is None
    assert call(app, "/healthz")["status"] == 200
    assert call(app, "/v1/version", headers={"Authorization": "Bearer " + token()})["status"] == 200
    assert call(app, "/v1/version")["status"] == 401


def test_a_station_request_is_recorded_under_its_route_template(reader):
    app = build({**ENV, telemetry.ENDPOINT_ENV: ENDPOINT})
    assert getattr(app, "_is_instrumented_by_opentelemetry", False)
    r = call(app, "/v1/stations/STATION-0042/series", headers={"Authorization": "Bearer " + token()})
    found, _ = points(reader)
    assert [name for name, _, _ in found] == [telemetry.METRIC]
    (_, attributes, count), = found
    assert count == 1 and attributes == {
        "http.route": "/v1/stations/{key:path}/series",
        "http.request.method": "GET",
        "http.response.status_code": r["status"],
    }


def test_no_attribute_outside_the_allowlist_is_recorded_whatever_the_request_carries(reader):
    env = {**ENV, telemetry.ENDPOINT_ENV: ENDPOINT, "OTEL_SERVICE_NAME": "",
           "OTEL_RESOURCE_ATTRIBUTES": "deployment.environment.name=stg,pgdt.audience=members,host.name=leaky-host,process.pid=7"}
    app = build(env)
    secret = token()
    call(app, "/v1/stations/STATION-0042/series", query="run_id=r9&secret=s3cr3t",
         headers={"Authorization": "Bearer " + secret, "X-Forwarded-For": "203.0.113.9", "User-Agent": "probe/1"})
    call(app, "/v1/no/such/path/STATION-0042", headers={"Authorization": "Bearer " + secret})   # no route: no template, and never the raw path
    found, resources = points(reader)
    assert found and all(name == telemetry.METRIC for name, _, _ in found)
    for _, attributes, _ in found:
        assert set(attributes) <= ALLOWED
        text = repr(attributes)
        for leak in ("STATION-0042", "no/such", "s3cr3t", "run_id", secret, "203.0.113.9", "probe/1", "'c'"):
            assert leak not in text
    assert any("http.route" not in a for _, a, _ in found)                # the unmatched request kept method and status only
    assert resources == [{"service.name": "pgdt-api", "deployment.environment.name": "stg", "pgdt.audience": "members"}]


def test_the_health_check_is_not_recorded(reader):
    app = build({**ENV, telemetry.ENDPOINT_ENV: ENDPOINT})
    assert call(app, "/healthz")["status"] == 200
    assert call(app, "/healthz", query="x=1")["status"] == 200
    assert points(reader)[0] == []
    call(app, "/v1/version", headers={"Authorization": "Bearer " + token()})
    assert [a["http.route"] for _, a, _ in points(reader)[0]] == ["/v1/version"]


def test_the_duration_histogram_has_a_bucket_boundary_at_the_latency_objective(reader):
    """RUNBOOK "Service levels" objective 2 is measured by pgdt:members_api_latency_good:ratio_30d (conf/observability/rules.yaml),
    which counts the requests in the bucket le="0.25": the exported histogram must have that boundary, 250 ms in seconds."""
    app = build({**ENV, telemetry.ENDPOINT_ENV: ENDPOINT})
    call(app, "/v1/version", headers={"Authorization": "Bearer " + token()})
    data = reader.get_metrics_data()
    bounds = [p.explicit_bounds for rm in data.resource_metrics for sm in rm.scope_metrics for m in sm.metrics
              if m.name == telemetry.METRIC for p in m.data.data_points]
    assert bounds and all(0.25 in b for b in bounds)


def test_the_service_name_defaults_to_pgdt_api_and_the_standard_variables_override_it():
    assert dict(telemetry.resource({}).attributes) == {"service.name": "pgdt-api"}
    assert dict(telemetry.resource({"OTEL_RESOURCE_ATTRIBUTES": "service.name=a,pgdt.audience=part%20ner"}).attributes) == {
        "service.name": "a", "pgdt.audience": "part ner"}
    assert telemetry.resource({"OTEL_SERVICE_NAME": "b", "OTEL_RESOURCE_ATTRIBUTES": "service.name=a"}).attributes["service.name"] == "b"


def test_the_exporter_is_otlp_over_http_protobuf(monkeypatch):
    monkeypatch.setenv(telemetry.ENDPOINT_ENV, ENDPOINT)
    exporting = telemetry.exporting_reader()
    try:
        assert type(exporting._exporter).__module__ == "opentelemetry.exporter.otlp.proto.http.metric_exporter"
    finally:
        exporting.shutdown(timeout_millis=1000)                           # registered with no provider, so it collects and sends nothing
