# 0077. Every alert is routed by its severity to an issue

- Date: 2026-12-14
- Decided by: the project lead's rulings of 2026-12-11 (follow the latest enterprise mainstream practice) and the enterprise alignment
  audit of 2026-12-14 (gap 6, "route every alert"); recorded by the agent job of the branch `platform/route-every-alert`
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: decision 0076, point 3 ("only those alerts reach the receiver") and point 4 (the issue label `incident/data-check`); decision
  0058, point 3 (`orchestration/availability_ping.py` as the bridge from `ALERTS` to Healthchecks). Everything else in both stands.

## Context

Alertmanager routed only the two alerts labelled `incident` (of seven in `conf/observability/rules.yaml`); its default receiver was
`none`. The other five (a filesystem 90 % full, low memory, a scrape target down, the members' API's fast error-budget burn and its
p95 latency) were to reach Healthchecks through a bridge in `availability_ping.py`, which was never built, and the Healthchecks account
uses all 20 checks of its free plan, so it cannot take them. They were seen only in the metrics store.

## Decision

1. **Every alert carries `severity`, `team` and `service`.** `severity` is `page` (down, or the error budget burning fast: act within
   the hour) or `ticket` (act within the working day). `team` is the owning product, `data-platform` or `grid`. `service` is what is
   affected. The labels `check` and `incident` leave the rules.
2. **Alertmanager routes by severity, and its default is the issue receiver.** There is no receiver that drops an alert. Both routes
   go to the incident issue receiver, grouped by `alertname` and `service`: a page notifies after 30 s and repeats hourly, a ticket after
   5 minutes and repeats daily.
3. **The receiver labels every issue `incident/alert`**, titled `[<severity>] <alertname> on <service>`
   (`conf/observability/github-issue-title.tmpl`), the key by which it finds the open issue of a group.
4. **A paging product is a later choice of the project lead.** Until then a page is an issue like a ticket; adopting one changes only
   the page route's receiver.

## Mainstream equivalent

Severity labels with an owner, a routing tree whose root has a real receiver, and grouping is Alertmanager's standard configuration
(the Prometheus documentation; kube-prometheus's `severity` labels). Page versus ticket is the SRE Workbook's split ("Alerting on
SLOs"). The standard configuration also has inhibition rules (#2096), so one outage opens one issue: each fast burn of the members'
API withholds its slow burn of the same job and environment, and `PgdtMembersSiteDown` for the probe `members-site` or `members-api`
withholds all four burn alerts, since a site or API that does not answer is their cause. The dead-man rule of #1619 is the fourth.

## Consequences

- `conf/observability/alertmanager.yml`, `rules.yaml` and the title template; the receiver unit in `conf/deploy/host_tasks.yaml` mounts
  the template and takes the new label. The Lead creates the label `incident/alert` on the repository, and closes by hand any issue the
  receiver opened under `incident/data-check` (RUNBOOK, "Incident issues").
- The bridge of 0058 point 3 is not built; `availability_ping.py` keeps its four probes and nothing else.
- **Revisit** when a paging product is chosen, or when an alert needs a severity between the two.
