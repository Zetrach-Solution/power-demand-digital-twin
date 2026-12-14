# 0058. A metrics store for diagnosis: Prometheus on the ESI server

- Date: 2026-12-04
- Decided by: the project lead, in the Lead session (to-do row E28); recorded by the Lead
- Status: accepted when this pull request merges; amended by 0076 (points 1 and 3: Alertmanager routes alerts) and by 0077 (point 3: no
  bridge from `ALERTS` to Healthchecks; every alert goes to an issue)
- Amends: decision 0049. A new store or surface carries a decision record first; this is that record for one metrics store and one
  diagnosis surface. Everything else in 0049 stands, the check-result table and the Healthchecks alert channel included.

## Context

The project lead approved observability on the ESI server on 2026-12-04 (to-do E28). Today nothing keeps the API's request rate,
errors and latency over time. The only measurement of latency is done by hand from RUNBOOK, and the one OpenTelemetry collector
(`pgdt-otel-otelcol-1`, a Windows container) is defined outside this repository. When the members' site is slow, nobody can say since
when or on which route.

Decision 0049 allows no new store or surface without a record, and keeps one source for each kind of fact. This record admits one
store for metrics and one surface to read them, and leaves verdicts and alerts where they are.

## Decision

1. **Prometheus 3 on the ESI server, in the account pgdt-svc, is the one metrics store.**
   - Rules evaluate in Prometheus. A firing alert is read from its `ALERTS` series.
   - There is no Alertmanager and no Grafana alerting.
   - Retention is 35 days and 10 GB, whichever is reached first.
2. **Grafana OSS is a diagnosis surface only.**
   - It is bound to `127.0.0.1`. Login is required and anonymous access is off.
   - Dashboards are provisioned read-only from the repository; a dashboard edited in the browser is not kept.
3. **Verdicts and alerts do not change.**
   - The SLO verdict stays a row in `metadata.check_result`.
   - Healthchecks.io stays the only alert channel.
   - `orchestration/availability_ping.py` stays the only probe. It becomes the bridge from `ALERTS` to Healthchecks: it reads the
     firing alerts and pings accordingly.
4. **Telemetry travels as OTLP.**
   - A collector in each account sends it over a Unix socket to a gateway collector in pgdt-svc. There is no TCP listener.
   - An attribute allowlist in each account keeps only the service name, the route template, the method, the status, the environment
     and the audience.
   - The client address, the user, the query string and the headers never leave the account.
5. **Logs stay in journald. Traces are not collected.** Loki or Tempo is added only after an incident that metrics and `journalctl`
   could not answer, and by a record of its own.
6. **What this retires:**
   - the Windows container `pgdt-otel-otelcol-1`, which is defined outside this repository;
   - the hand-run latency measurement in RUNBOOK;
   - the plan to port the t0 disk check to ESI.

## Mainstream equivalent

Prometheus with an OpenTelemetry Collector in front and Grafana beside it is the common open-source stack for service metrics. The
usual setup adds Alertmanager; here Healthchecks.io already is the alert channel and the one place a person is told, so a second
router would be a second source for the same fact. Collecting only metrics, with logs in journald, matches the size of the system:
one API, one host.

## Consequences

- Later slices carry the work: the OpenTelemetry SDK in the API (`dt/api/telemetry.py`), the collectors and the Prometheus and
  Grafana configuration (`conf/observability/`), and the change of the element entries of `docs/architecture/model.yaml` with the
  C4 diagrams they draw. This slice adds the record and the `telemetry` concern only.
- A concern of the registry, `telemetry`, holds the one mechanism (C44).
- Telemetry holds no personal or request-level data by construction: the allowlist is applied before anything leaves an account.
- The metrics store is not a record: a verdict that must be kept is a `metadata.check_result` row, never a Prometheus series.
