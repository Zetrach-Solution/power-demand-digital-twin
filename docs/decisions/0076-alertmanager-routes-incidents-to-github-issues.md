# 0076. Alertmanager routes a red production check into an incident issue

- Date: 2026-12-11
- Decided by: the project lead's rulings of 2026-12-11 (follow the latest enterprise mainstream practice; red checks land in the incident
  queue), applied by issue #860; recorded by the agent job of that issue
- Status: accepted, amended by 0077 (points 3 and 4: every alert is routed by its severity, and
  the issue label is `incident/alert`) and by 0086 (point 3, for Airflow DAGs: judged by Airflow's own metrics, not a ping). [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: decision 0058, point 1 ("There is no Alertmanager") and point 3 ("Healthchecks.io stays the only alert channel"). Everything
  else in 0058 stands.

## Context

`pgdt-verify` failed every night from 2026-12-05 to 2026-12-10 (#853). Its Healthchecks alert reached only an inbox, and nobody acted.
Since 2026-12-11 the project lead requires a red or silent production check to become a GitHub issue labelled `incident/*` within the
hour, with no person in between. A homegrown poller that writes issues was rejected (#853), and so was a second Healthchecks pinger.

## Decision

1. **Prometheus Alertmanager in the account pgdt-svc routes incident alerts.** It runs as a container of the account's rootless Docker,
   published on `127.0.0.1:19093` only, behind the metrics store's own login, with its cluster listener off. Its configuration is
   `conf/observability/alertmanager.yml`.
2. **m-lab's `alertmanager-github-receiver` turns an incident alert into a GitHub issue.** It runs as a second container on a Docker
   network of its own, with no published port. One issue per alert, reused while it is open, closed when the alert resolves. Its token is
   a fine-grained token with `issues: write` on this repository alone, in a file on the host that the Lead places.
3. **Healthchecks stays the one pinger and the judge of a check.** The metrics store reads every check's state from Healthchecks'
   Prometheus endpoint (`hc_check_up`), with the project's read-only key, from a scrape file kept on the host. A check that is down
   (failed, or late beyond its grace) fires an alert with the label `incident`, and only those alerts reach the receiver.
4. **The first incident alert is `pgdt-verify`** (`incident: data-check`, label `incident/data-check`), down or not seen at all.
   Superseded by 0086 (point 3): the check `pgdt-verify` is removed, and the store's `pgdt-airflow` rules judge the DAG `pgdt_verify`.
5. Healthchecks keeps its own integrations, e-mail included. The availability bridge of 0058 point 3 is unchanged.

## Mainstream equivalent

Alert rules evaluated in Prometheus and routed by Alertmanager to a receiver is the standard open-source alerting path. A GitHub issue
receiver puts the alert in the work queue rather than an inbox.

## Consequences

- Two user units of pgdt-svc, `pgdt-alert-github.service` and `pgdt-alertmanager.service` (`conf/deploy/host_tasks.yaml`), written and
  enabled by hand; RUNBOOK, "Incident issues".
- Three host settings: the two pinned images and the token file.
- No code is added: the units, the routing and the rules are configuration.
- **Revisit** when the receiver (`m-lab/alertmanager-github-receiver`, a small project: v0.11, about 50 stars on 2026-12-11) has had no
  release for 12 months, or a security advisory against it stays unfixed; Grafana Alerting or a maintained successor is the fallback.
- **Retire** by deleting the two units, `alertmanager.yml`, the incident group of `rules.yaml` and Prometheus's `alerting` block in one pull request.
