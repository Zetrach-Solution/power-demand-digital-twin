# 0085. A scheduled data job is judged by Airflow's own metrics in the store

- Date: 2026-12-21
- Decided by: the Lead and the project lead, 2026-12-21 (the Lead: a production scheduler is diagnosed by metrics and alerting, not by
  logging in as `pgdt-svc`; the project lead: "if something is not useful anymore, just remove it"), applied by issue #1349; recorded by
  the agent job of that issue
- Status: accepted
- Amends: decision 0076, point 3 ("Healthchecks stays the one pinger and the judge of a check"), for Airflow DAGs only. Healthchecks stays
  the pinger and the judge of every unit that pings. Everything else in 0076 stands.

## Context

The Healthchecks checks `pgdt-verify` and `pgdt-check-results` were pinged by the last task of the DAGs `pgdt_verify` and
`pgdt_check_results`. Neither had pinged from ESI, and by 2026-12-21 `pgdt-verify` had been down for 17 days without an issue being
opened. A DAG that is paused, or whose ping task cannot find its URL file, looks the same from outside as a red night, and finding out
which took an SSH session as `pgdt-svc`. The other daily DAGs (`pgdt_pipeline` and the fifteen loaders) had no outside judge at all.

## Decision

1. **Airflow sends its own metrics.** Airflow's StatsD client (`[metrics] statsd_on`, the `statsd` extra) sends to the Prometheus
   project's `statsd_exporter` on the loopback (`pgdt-statsd-exporter.service`), whose mapping (`conf/observability/statsd-mapping.yml`)
   keeps a DAG run's duration by outcome and the scheduler's heartbeat and drops every other metric. The metrics store scrapes it.
2. **The store judges every daily DAG by its last success.** The rule group `pgdt-airflow` of `conf/observability/rules.yaml` records each
   run's end, holds the expected DAGs and their windows (a day plus the DAG's task time limits) as data, and opens a ticket through
   Alertmanager (decisions 0076 and 0077) for a failed newest run, for a stale DAG (no success within its window, a paused DAG included),
   and for a flat or absent heartbeat.
3. **No DAG pings a check.** The checks `pgdt-verify` and `pgdt-check-results` and the DAGs' `ping_alive` tasks are removed. The DAGs
   stay.
4. The outside dead-man of the host and the store stays one check, `pgdt-alerting-svc` (`PgdtWatchdog`).

## Mainstream equivalent

A batch job's key metric is the last time it succeeded (Prometheus' instrumentation guide; kube-state-metrics' CronJob alerts), fed by the
orchestrator's own StatsD metrics through `statsd_exporter`, the path the Apache Airflow Helm chart ships.

## Consequences

- One user unit of `pgdt-svc`, one host setting (`PGDT_STATSD_EXPORTER_IMAGE`), one scrape job and one rule group; no code is added.
- Two Healthchecks checks fewer: 13 in `local.checks`, 15 of the free plan's 20 with the two held by hand.
- A new daily DAG adds its window to `rules.yaml` in the same pull request; `tests/unit/test_observability_config.py` derives the
  expected set from the DAG files and fails otherwise.
- **Residual risk.** StatsD over UDP has no login, and the host's loopback is shared by every account, so another local account could
  send a forged `dagrun.duration` to 127.0.0.1:19125: a false success could delay a stale alert by one window, a false failure could open
  a false issue. It reads nothing and writes no data. Every other listener of the store has a login.
- **Revisit** when Airflow can count run outcomes in OpenTelemetry and send OTLP to a Unix socket or with credentials; then the exporter
  and its port go.
- **Retire** by deleting the unit, `statsd-mapping.yml`, the scrape job `airflow`, the group `pgdt-airflow` and the `[metrics]` settings
  in one pull request.
