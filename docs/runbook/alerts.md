# Alert runbook

One section per alert of `conf/observability/rules.yaml`, in the file's group order. Every alert's `runbook_url` annotation points at its
own section here, and the incident issue the alert opens (RUNBOOK.md, "Alert handling (decision 0077)") shows that link.
`tests/unit/test_observability_config.py` fails when an alert has no section, when a section names no alert, or when a section lacks one
of its four parts: Meaning, Impact, Diagnosis, Mitigation.

The severity says how soon to act: a `page` within the hour (restore the service first, then record the cause and the fix in the issue),
a `ticket` within the working day (find the cause and fix it through a pull request that names the issue). The issue closes itself when
the alert resolves. Read the store with its login from a workstation: `ssh -L 19090:127.0.0.1:19090 <pgdt-svc on ESI>`, then
`http://localhost:19090` (RUNBOOK.md, "Observability on ESI (decision 0058)", "Read it").

## PgdtFilesystemNearlyFull

### Meaning

A filesystem of the ESI host (the gateway collector's hostmetrics receiver) has been 90 % full or more for 10 minutes. The issue names
the mount point.

### Impact

A `page` of `data-platform`, service `esi-host`. A full filesystem stops every writer on it: the stores, their backups and the logs.

### Diagnosis

The ESI host dashboard of Grafana shows each filesystem's use over time. Otherwise: not yet recorded.

### Mitigation

Restore the service first: free the disk. Then record in the issue what filled it and the fix that keeps it from filling again.

## PgdtMemoryAvailableLow

### Meaning

The ESI host's available memory has been under 10 % of its total for 10 minutes.

### Impact

A `ticket` of `data-platform`, service `esi-host`. Under memory pressure the kernel may kill a process; every unit of the stack has a
`MemoryMax` (RUNBOOK.md, "Observability on ESI (decision 0058)") that bounds its own share.

### Diagnosis

The ESI host dashboard of Grafana shows memory over time. Otherwise: not yet recorded.

### Mitigation

Find the process that holds the memory and fix its cause through a pull request that names the issue.

## PgdtTargetDown

### Meaning

A scrape target of the metrics store (`up == 0`) has not answered for 10 minutes. The issue's service is the target's job, and the
summary names its instance.

### Impact

A `page` of `data-platform`. Each target is the store's own feed: while it is down, the alerts that read its series cannot fire.

### Diagnosis

The store's targets page names the last scrape error. The target's unit journal names the reason: `journalctl --user -u <the unit>` as
the account that runs it (the units are in `conf/deploy/host_tasks.yaml`, `svc_host_services`).

### Mitigation

Restore the service first: restart the target's unit (`systemctl --user restart <the unit>`). Then record the cause and the fix in the
issue.

## PgdtMembersApiErrorBudgetFastBurn

### Meaning

The production members' API burns the error budget of objective 1 (RUNBOOK.md, "Service levels") fast: its 5xx ratio is over 14.4
times the budget over both 1 hour and 5 minutes, or over 6 times the budget over both 6 hours and 30 minutes, with at least 20
requests in the longer window. That is 2 % of the 30-day budget spent in an hour, or 5 % in six hours. The short window makes the
alert resolve soon after the errors stop. `/healthz` and the exports are left out.

### Impact

A `page` of `grid`, service the API's job. Members get errors; at these rates the month's budget is gone in two to five days.
While it fires, its slow burn is withheld; while `PgdtMembersSiteDown` fires for `members-site` or `members-api`, it is itself withheld.

### Diagnosis

The members' API dashboard of Grafana shows the error ratio by route. The API's journal names the errors: `journalctl --user -u
pgdt-prd-api` as `pgdt-prd`.

### Mitigation

Restore the service first: restart the unit or roll back the last promotion (RUNBOOK.md, "Promoting to the members' site"). Then
record the cause and the fix in the issue.

## PgdtMembersApiErrorBudgetSlowBurn

### Meaning

The production members' API burns the error budget of objective 1 slowly but steadily: its 5xx ratio is over the budget itself over
both 3 days and 6 hours, with at least 20 requests in the 3 days. That is 10 % of the 30-day budget spent in three days, and the
whole of it within the month if nothing changes. `/healthz` and the exports are left out.

### Impact

A `ticket` of `grid`, service the API's job. A small share of members' requests fails, too few to page.
Withheld while `PgdtMembersApiErrorBudgetFastBurn` fires for the same job, or `PgdtMembersSiteDown` for `members-site` or `members-api`.

### Diagnosis

The members' API dashboard of Grafana shows the error ratio by route; widen its time range to the 3 days. The API's journal names the
errors: `journalctl --user -u pgdt-prd-api` as `pgdt-prd`.

### Mitigation

Find the route or the input that fails and fix its cause through a pull request that names the issue.

## PgdtMembersApiLatencyBudgetFastBurn

### Meaning

The production members' API burns the latency budget of objective 2 (RUNBOOK.md, "Service levels") fast: its share of requests slower
than 250 ms is over 14.4 times the budget over both 1 hour and 5 minutes, or over 6 times the budget over both 6 hours and 30 minutes,
with at least 20 requests in the longer window. That is 2 % of the 30-day budget spent in an hour, or 5 % in six hours. `/healthz` and
the exports are left out.

### Impact

A `page` of `grid`, service the API's job. Most members' requests are slow; the 30-day good-request ratio
(`pgdt:members_api_latency_good:ratio_30d`) falls towards its objective within days. While it fires, its slow burn is withheld;
while `PgdtMembersSiteDown` fires for `members-site` or `members-api`, it is itself withheld.

### Diagnosis

The members' API dashboard of Grafana shows the p95 by route. A slow database or a saturated host slows every route; one slow route
points at its own query. The API's journal: `journalctl --user -u pgdt-prd-api` as `pgdt-prd`.

### Mitigation

Restore the service first: restart the unit or roll back the last promotion (RUNBOOK.md, "Promoting to the members' site"). Then
record the cause and the fix in the issue.

## PgdtMembersApiLatencyBudgetSlowBurn

### Meaning

The production members' API burns the latency budget of objective 2 slowly but steadily: its share of requests slower than 250 ms is
over the budget itself over both 3 days and 6 hours, with at least 20 requests in the 3 days. That is 10 % of the 30-day budget spent in
three days. `/healthz` and the exports are left out.

### Impact

A `ticket` of `grid`, service the API's job. Members wait more often than objective 2 allows; the 30-day good-request ratio
(`pgdt:members_api_latency_good:ratio_30d`) drifts down. Withheld while `PgdtMembersApiLatencyBudgetFastBurn` fires for the same
job, or `PgdtMembersSiteDown` for `members-site` or `members-api`.

### Diagnosis

The members' API dashboard of Grafana shows the p95 by route; widen its time range to the 3 days. Otherwise: not yet recorded.

### Mitigation

Find the slow route and fix its cause through a pull request that names the issue.

## PgdtMembersSiteDown

### Meaning

A probe of the members' site (`/healthz`, `/api/v1/copy` or the sign-in page `/auth/realms/pgdt/protocol/openid-connect/auth`, through
the site, by the blackbox exporter) has not answered 200 for 5 minutes. The summary names the probe: `members-site`, `members-api` or
`members-login`.

### Impact

A `page` of `grid`, service `members-site`. Members cannot reach the site or its API; objective 1's availability falls.
For `members-site` or `members-api` it withholds the four burn alerts of the API, so the outage opens this one issue.

### Diagnosis

The production API's journal: `journalctl --user -u pgdt-prd-api` as `pgdt-prd`. For `members-login`, Keycloak's journals:
`journalctl --user -u pgdt-prd-keycloak` and `journalctl --user -u pgdt-prd-kcdb` as `pgdt-prd`. Otherwise: not yet recorded.

### Mitigation

Restore the service first: restart the unit or roll back the last promotion (RUNBOOK.md, "Promoting to the members' site"). Then
record the cause and the fix in the issue.

## PgdtMembersSiteUnseen

### Meaning

The metrics store has had no result of one of the members' site's probes for 15 minutes (`probe_success{job="blackbox-members"}`
absent for that `probe`). It fires once for each missing probe, so a probe left out of the host's targets file opens its own ticket;
the summary names the probe.

### Impact

A `ticket` of `data-platform`, service `members-site`. The site is unwatched: `PgdtMembersSiteDown` cannot fire, and the intervals with
no probe are not counted in objective 1.

### Diagnosis

The probe exporter's journal: `journalctl --user -u pgdt-blackbox` as `pgdt-svc`. Check that the targets file
`~/.config/pgdt/prometheus/blackbox.targets.yml` exists and holds every group of its template (RUNBOOK.md, "Observability on ESI (decision 0058)", "The members' site's
probe").

### Mitigation

Put the targets file back from its template, or restart `pgdt-blackbox.service`; fix the cause through a pull request that names the
issue.

## PgdtMembersCertificateExpired

### Meaning

The certificate the members' site served to a probe has been past its expiry for 5 minutes (`probe_ssl_earliest_cert_expiry`, the
earliest expiry of the served chain). The probes skip verification, so `PgdtMembersSiteDown` cannot see this. The summary names the
probe; every probe of one site serves the same certificate.

### Impact

A `page` of `grid`, service `members-site`. Every member's browser refuses the site. While it fires, it withholds
`PgdtMembersCertificateExpiringSoon` for the same instance.

### Diagnosis

From `pgdt-svc`: `openssl s_client -connect <site>:8443 -servername <host> </dev/null | openssl x509 -noout -issuer -enddate`. In the
store: `probe_ssl_earliest_cert_expiry{job="blackbox-members"} - time()` and `probe_ssl_last_chain_info{job="blackbox-members"}`,
which names the issuer.

### Mitigation

Restore the service first. For the UPKI certificate: renew it and place it as `docs/runbook/members_site_cutover.md` step 2 says, then
deploy (RUNBOOK.md, "Production on ESI", The certificate). For Caddy's internal CA (the loopback mode), restart the gateway
(`systemctl --user restart pgdt-prd-web` as `pgdt-prd`), so Caddy issues a new leaf. Then record the cause in the issue.

## PgdtMembersCertificateExpiringSoon

### Meaning

The certificate the members' site served to a probe expires in under 21 days, and has for an hour. The summary names the probe and the
time left. A certificate of Caddy's internal CA never opens it: Caddy renews its leaves of hours itself.

### Impact

A `ticket` of `grid`, service `members-site`. Nothing fails yet; the certificate is renewed by hand, and 21 days is the lead time for it.
Withheld while `PgdtMembersCertificateExpired` fires for the same instance.

### Diagnosis

As for `PgdtMembersCertificateExpired`: `openssl s_client` from `pgdt-svc` names the issuer and the end date.

### Mitigation

Renew the certificate and place it as `docs/runbook/members_site_cutover.md` step 2 says, then deploy. The ticket closes once the
probes see the new leaf.

## PgdtWatchdog

### Meaning

Always firing, by design (`vector(1)`): the dead-man's switch of the alerting path. Alertmanager routes it by its severity `deadman` to
the Healthchecks check `pgdt-alerting-svc` every 5 minutes, and each delivery is a success ping.

### Impact

**It is never an issue**: no route sends it to the issue receiver. When rule evaluation, the store's sending, Alertmanager's routing or
its webhook stops, or the host is down, the pings stop and Healthchecks e-mails the project lead. `PgdtAlertDeliveryFailing` withholds
it on purpose, so a broken issue receiver reaches the same e-mail.

### Diagnosis

A silent `pgdt-alerting-svc` on Healthchecks: check that the store and the router run (`systemctl --user is-active
pgdt-prometheus.service pgdt-alertmanager.service`), then their journals (`journalctl --user -u pgdt-prometheus`, `journalctl --user -u
pgdt-alertmanager`) and whether `PgdtAlertDeliveryFailing` fires.

### Mitigation

Nothing to do while it fires. When Healthchecks says the check is down, restore the part of the path that stopped (RUNBOOK.md, "The
outside dead-man switch (Healthchecks.io)").

## PgdtAlertDeliveryFailing

### Meaning

The alert router's webhook deliveries fail (`alertmanager_notifications_failed_total` rises), so incidents open no issue, and the
inhibit rule of `alertmanager.yml` withholds `PgdtWatchdog`.

### Impact

A `page` of `data-platform`, service `alerting`. Every other alert is invisible until it is fixed; this one reaches a person through
Healthchecks' e-mail of the withheld Watchdog.

### Diagnosis

`journalctl --user -u pgdt-alert-github` as `pgdt-svc` names the reason, often a refused token in the file
`PGDT_ALERT_GITHUB_TOKEN_FILE`.

### Mitigation

Restore the service first: replace a refused token (RUNBOOK.md, "A red production check (decision 0076)", "Setup", step 1), then
`systemctl --user restart pgdt-alert-github.service`. Then record the cause in the issue.

## PgdtMetricsStoreReloadFailed

### Meaning

The metrics store's last configuration reload has failed for 10 minutes, so its old configuration still runs.

### Impact

A `ticket` of `data-platform`, service `metrics-store`. The merged change to the rules or the scrape jobs is not in effect.

### Diagnosis

`journalctl --user -u pgdt-prometheus` as `pgdt-svc` names the bad line.

### Mitigation

Fix the file in git through a pull request that names the issue; the deploy's installer reloads the store once the clone is at that
release.

## PgdtAlertRouterReloadFailed

### Meaning

The alert router's last configuration reload has failed for 10 minutes, so its old configuration still runs.

### Impact

A `ticket` of `data-platform`, service `alerting`. The merged change to the routes is not in effect.

### Diagnosis

`journalctl --user -u pgdt-alertmanager` as `pgdt-svc` names the bad line.

### Mitigation

Fix `conf/observability/alertmanager.yml` in git through a pull request that names the issue; the deploy's installer reloads the router
once the clone is at that release.

## PgdtRuleEvaluationFailing

### Meaning

A rule of the named group fails to evaluate (`prometheus_rule_evaluation_failures_total` rises), so its alerts cannot fire.

### Impact

A `page` of `data-platform`, service `metrics-store`: the dark rule may itself be a paging rule.

### Diagnosis

The store's `/rules` page (`lastError`) and `journalctl --user -u pgdt-prometheus` name the rule.

### Mitigation

Fix the rule in `conf/observability/rules.yaml` and its case in `rules.test.yaml` through a pull request that names the issue.

## PgdtRuleEvaluationsMissed

### Meaning

The named rule group takes longer than its evaluation interval and skips evaluations
(`prometheus_rule_group_iterations_missed_total` rises) for 15 minutes.

### Impact

A `ticket` of `data-platform`, service `metrics-store`. The group's alerts fire late or not at all.

### Diagnosis

The store's `/rules` page shows each group's evaluation time. Otherwise: not yet recorded.

### Mitigation

Make the group's slow expression cheaper through a pull request that names the issue.

## PgdtCheckDown

### Meaning

Healthchecks holds a production check down: a `/fail` ping, or no ping within its grace. The issue's service is the check's name. Every
check but `pgdt-alerting-svc` (the dead-man of this path) and `pgdt-warehouse-pitr-check-svc` (`PgdtPitrCheckDown`).

### Impact

A `ticket`, of `grid` for a check of the production account (its name ends `-prd`) and of `data-platform` for the rest. The job the
check watches failed or did not run.

### Diagnosis

**The check's description** (`desc` in `infra/terraform/healthchecks/main.tf`, also shown on Healthchecks) names the unit's journal,
the log file or the Airflow task logs that hold the reason (RUNBOOK.md, "A red production check (decision 0076)"; "The outside dead-man
switch (Healthchecks.io)" for each check's job).

### Mitigation

Fix the job's cause through a pull request that names the issue; the issue closes when the check is up again.

## PgdtPitrCheckDown

### Meaning

Healthchecks holds `pgdt-warehouse-pitr-check-svc` down: WAL archiving or the warehouse's backup is late or failed.

### Impact

A `page` of `data-platform`. The warehouse is the only irreplaceable store, and its recovery point grows every hour the check is red.

### Diagnosis

**The check's description** (`desc` in `infra/terraform/healthchecks/main.tf`) names the log with the reason; RUNBOOK.md, "What a failed
`check` means" and "Reading `info`", read it.

### Mitigation

Restore WAL archiving and the backup first (RUNBOOK.md, "Point-in-time recovery of the warehouse (pgBackRest)"). Then record the cause
and the fix in the issue.

## PgdtCheckGone

### Meaning

Git declares the check in `local.checks` of `infra/terraform/healthchecks/main.tf` at the release tag (`pgdt_healthchecks_declared`,
sent each morning by `pgdt_verify`'s task `dag_states`), and for 30 minutes the metrics store has read no state of it from Healthchecks,
though it reads other checks: the check was never applied, or was deleted or renamed by hand.

### Impact

A `ticket`, of `grid` for a `-prd` check and of `data-platform` for the rest. While Healthchecks does not hold it, nothing pings it and
its `PgdtCheckDown` cannot fire. It resolves when Healthchecks holds the check, or a day after git stops declaring it (the gauge's `ttl`).

### Diagnosis

The issue names the check. If the pull request that added it to `main.tf` merged after the last Terraform apply, it was never applied;
otherwise someone deleted or renamed it on the account. Either way: apply, or change git.

### Mitigation

Put the check back by the next Terraform apply (RUNBOOK.md, "The outside dead-man switch (Healthchecks.io)", "Applying the checks"), or
record in the issue that its removal was intended.

## PgdtChecksUnseen

### Meaning

The metrics store has read no check's state from Healthchecks for 30 minutes: the scrape file is missing or its key is refused.

### Impact

A `ticket` of `data-platform`, service `healthchecks`. No check can open an issue; `PgdtCheckGone` stays quiet, so this is the one issue.

### Diagnosis

The store's targets page shows the job `healthchecks` and its last error. Check that `~/.config/pgdt/prometheus/healthchecks.scrape.yml`
exists as `pgdt-svc`.

### Mitigation

Put the scrape file back with the project's read-only key (RUNBOOK.md, "A red production check (decision 0076)", "Setup", step 2).

## PgdtAirflowMetricsUnseen

### Meaning

The metrics store has seen no heartbeat of Airflow's scheduler for 15 minutes, while the exporter's target answers: the scheduler is
stopped or sends no StatsD.

### Impact

A `ticket` of `data-platform`, service `airflow`. No DAG runs, and `PgdtAirflowDagStale` and `PgdtAirflowDagsOutOfSync` are held quiet
while it fires.

### Diagnosis

Check that Airflow runs: `systemctl --user is-active pgdt-airflow.service` as `pgdt-svc`. The StatsD settings are in
`orchestration/wsl/airflow_env.sh`. Otherwise: not yet recorded.

### Mitigation

Restart `pgdt-airflow.service` when the Airflow UI shows no running DAG run (RUNBOOK.md, "Observability on ESI (decision 0058)",
"Airflow's DAGs").

## PgdtAirflowDagRunFailed

### Meaning

The newest recorded run of the named daily Airflow DAG failed.

### Impact

A `ticket` of `data-platform`, service the DAG's id. The data the DAG makes is not fresh. The DAG's next success resolves it.

### Diagnosis

The DAG's task logs in the Airflow UI say why. For `pgdt_verify`, a red `host_drift` names each host item that differs from git, and a
red `dag_states` names the step that could not read Airflow's DAG list, Marquez's jobs or git's (a DAG that differs is
`PgdtAirflowDagDrift`'s or `PgdtLineageNotReceived`'s, not this).

### Mitigation

Fix the cause through a pull request that names the issue, then let the next scheduled run succeed (docs/runbook/airflow_wsl.md).

## PgdtAirflowTriggeredDagRunFailed

### Meaning

At least one run of the named triggered Airflow DAG (`scenario_run`, `estimate_run` or `pgdt_dbt`: no clock, run on demand or on an
asset) failed in the last day. A later success does not resolve it, since a triggered run says nothing of the one before it. The summary
gives the time of the last failure.

### Impact

A `ticket` of `data-platform`, service the DAG's id. For `scenario_run`, a member's scenario run did not finish; for `estimate_run`, an
estimate was not written; for `pgdt_dbt`, the models of the failed selection are not built. It resolves a day after the last failure, so
repeated failures keep one issue open.

### Diagnosis

In the Airflow UI, filter the DAG's runs by state `failed` over the last day; each failed run's task logs say why. For `scenario_run`,
read the run's `run_id` param, then the status of that row of `scenario.scenario_run` and its MLflow run.

### Mitigation

Fix the cause through a pull request that names the issue, then trigger the failed runs again (for `pgdt_dbt`, the next load of its
sources does). The issue closes itself a day after the last failure.

## PgdtAirflowDagStale

### Meaning

The named Airflow DAG has no successful run recorded within its expected window, a day plus its task limits: it is paused, failing or
not scheduled.

### Impact

A `ticket` of `data-platform`, service the DAG's id. The data the DAG makes is older than its schedule promises.

### Diagnosis

The Airflow UI shows whether the DAG is paused and its last runs. Otherwise: not yet recorded.

### Mitigation

Unpause or fix the DAG through a pull request that names the issue (docs/runbook/airflow_wsl.md).

## PgdtAirflowDagImportErrors

### Meaning

One or more DAG files of `orchestration/dags/` have failed to import on `pgdt-svc` for 15 minutes.

### Impact

A `ticket` of `data-platform`, service `airflow`. The broken DAG does not run; `PgdtAirflowDagsOutOfSync` stays quiet while this fires.

### Diagnosis

The Airflow UI's import errors name the file and the error.

### Mitigation

Fix it in git and deploy, never by hand on the host.

## PgdtAirflowDagsOutOfSync

### Meaning

Airflow on `pgdt-svc` has loaded a number of DAGs other than the one `orchestration/dags/` declares
(`pgdt:airflow_dags_declared:count`), for 30 minutes, with no import error and a live heartbeat.

### Impact

A `ticket` of `data-platform`, service `airflow`. The host runs DAGs that git does not hold, or lacks some it does.

### Diagnosis

Compare the DAG list of the Airflow UI with the files of `orchestration/dags/`. Otherwise: not yet recorded.

### Mitigation

Deploy main, or change git; never the host by hand.

## PgdtAirflowDagDrift

### Meaning

Airflow's own REST API on `pgdt-svc` (`GET /api/v2/dags`) lists the named DAG otherwise than git declares. Git declares every
`dag_id` of `orchestration/dags/`, each unpaused. The state is `missing` (in git, not in Airflow), `extra` (in Airflow, not in git) or
`paused`. `pgdt_verify`'s task `dag_states` sends the gauge each morning the difference lasts (`dt/publish/dag_states.py`).

### Impact

A `ticket` of `data-platform`, one issue per DAG. A paused DAG runs nothing: a trigger is accepted and its run stays queued, so a paused
`scenario_run` leaves members' runs queued, and a paused `pgdt_dbt` leaves loads unbuilt. A missing DAG does not run at all. The DAG
run of `pgdt_verify` stays green, so a failure of the reader itself still opens its own `PgdtAirflowDagRunFailed`.

### Diagnosis

The log of the task `dag_states` names each difference (`paused: scenario_run`). The Airflow UI's DAG list shows the pause toggle and
the import errors; a `missing` DAG with an import error is `PgdtAirflowDagImportErrors`'s too.

### Mitigation

A `paused` DAG: a person unpauses it in the UI, or with `airflow dags unpause <dag_id>` (docs/runbook/airflow_wsl.md); nothing does it
automatically. A `missing` or `extra` DAG: deploy main, or change git. The next morning sends no gauge, and the series expires a day
after the last one.

## PgdtLineageNotReceived

### Meaning

The named DAG's newest finished run on `pgdt-svc` (state `success` or `failed`, started within the last 26 hours, ended at least
10 minutes ago) left no run in Marquez: no job of the provider's namespace named `<dag_id>` or `<dag_id>.<task_id>` has a latest run that
started from 5 minutes before it. Git declares that every DAG emits lineage (`pgdt_pins.enable`). `pgdt_verify`'s task `dag_states` sends
the gauge each morning it lasts (`dt/publish/dag_states.py`, state `no_lineage`). On a host with `PGDT_LINEAGE=off` nothing is judged.

### Impact

A `ticket` of `data-platform`, service `lineage`, one issue per DAG. The run's inputs, outputs and code version cannot be traced from
Marquez, and the data lineage row of `docs/MODEL_CARD.md` does not hold for it. Nothing else stops: the provider only logs a failed send.

### Diagnosis

The log of the task `dag_states` names each DAG (`no_lineage: pgdt_dbt`). A task log of the DAG's run shows the provider's send errors.
Compare `AIRFLOW__OPENLINEAGE__CONFIG_PATH`, `AIRFLOW__OPENLINEAGE__NAMESPACE` and `AIRFLOW__OPENLINEAGE__DISABLED` in the unit's
environment with `orchestration/wsl/airflow_env.sh`, and the transport of `orchestration/lineage/openlineage.yml` with Marquez's port;
`curl -fsS http://127.0.0.1:15000/api/v1/namespaces/pgdt/jobs` lists what Marquez holds. Every DAG at once points to the provider or
Marquez; one DAG alone to that DAG's `pgdt_pins.enable(dag)`. A red `dag_states` that cannot read Marquez is `PgdtAirflowDagRunFailed`'s.

### Mitigation

Fix the provider's config, transport or namespace in git, then deploy; never a hand edit on the host. The next morning's run that
reaches Marquez sends no gauge, and the series expires a day after the last one.

## PgdtMigrationDrift

### Meaning

A migration target's Flyway schema history (`warehouse`, or `pub` for pgdt_pub) holds a migration in a state other than `Success`,
`Baseline` or `Below Baseline`, measured against the migration files of the release tag the clone is at. `pending` is a file the
database has not applied, `failed` one whose run stopped, `missing` an applied version with no file, `future` a database ahead of the
release. `pgdt_verify`'s task `migration_state` runs `db/flyway/migrate.py --target <t> --report info` each morning, on a read-only
session, and sends one gauge per target and state (`pgdt.migration_drift.<target>.<state>`). The usual cause is a failed `Flyway migrate`
step of `promote.yml`'s `deploy` job: the clone has moved to the new tag, and the schema has not.

### Impact

A `ticket` of `data-platform`, one issue per target and state. The DAGs run the new tag's code against the old schema, so tonight's
tasks may fail or write against tables they do not expect. The task stays green, so a failure of `pgdt_verify` itself still opens its
own issue.

### Diagnosis

The log of the task `migration_state` names each drifted version (`drift: warehouse <version> Pending`). As `pgdt-svc`, from the clone,
`db/flyway/migrate.py --target <t> info` prints Flyway's table of every version and its state (the launcher is the module docstring's).
The failed `deploy` job's log in GitHub Actions shows the step that stopped and Flyway's error.

### Mitigation

Fix the migration through a pull request, then re-run the failed jobs of the release (RUNBOOK, "Deploying to an ESI account"), or run
`promote.yml rollback` to the previous tag. A change already applied is changed by a new expand-only migration, never by editing the
old file. Never edit `flyway_schema_history` by hand. The next morning's check that finds no drift sends no gauge, and the series
expires a day after the last one.

## PgdtAirflowPoolDrift

### Meaning

Airflow's own REST API on `pgdt-svc` (`GET /api/v2/pools`) lists the named pool otherwise than git declares. Git declares one pool,
`POOL` of `orchestration/pgdt_pins.py`, with `POOL_SLOTS` of `orchestration/pgdt_loaders.py`; `orchestration/wsl/start_airflow.sh` sets it
when Airflow starts. The state is `missing` (in git, not in Airflow), `slots` (the live slots differ from git's) or `extra` (in Airflow, not
in git; Airflow's own `default_pool` never is). `pgdt_verify`'s task `dag_states` sends the gauge each morning it lasts
(`dt/publish/dag_states.py`).

### Impact

A `ticket` of `data-platform`, service `airflow`, one issue per pool and state. A pool with more slots lets the loaders and `pgdt_dbt`'s
build meet at the database lock, so a run fails; a missing pool leaves every writer task queued for ever. An extra pool changes nothing
that runs, but it is a hand edit git does not hold. The task stays green.

### Diagnosis

The log of the task `dag_states` names each difference (`pool slots: pgdt_warehouse_write`). The Airflow UI's Admin, Pools page, or
`airflow pools list`, shows the live pools and their slots; compare them with the two constants.

### Mitigation

Restart Airflow through a deploy, so `start_airflow.sh` sets the pool back to git's value, or change git; never a hand edit of the pool in the UI or the CLI. An `extra` pool a person created by hand is removed by that
person. The next morning's check that finds no drift sends no gauge, and the series expires a day after the last one.

## PgdtSourceStale

### Meaning

dbt source freshness holds a source past its error threshold, and the period named is missing for the utility named: the first
missing month or fiscal year of a completeness source, or `loaded-<YYYYMMDD>` with utility `ALL` for a source dated by its load time.
`pgdt_verify`'s task `source_freshness` sends the gauge each night the gap lasts (`dt/publish/freshness_rows.py --report-sources`);
the thresholds are the rule at the top of `dbt/models/sources_inputs.yml`.

### Impact

A `ticket` of `data-platform`, one issue per source, its body listing every utility and period behind. The data the source feeds is
older than its cadence allows in those areas. The DAG run stays green, so a pipeline failure of `pgdt_verify` still opens its own issue.

### Diagnosis

The log of the task `source_freshness` names each partition it reported (`stale: pgdt.source_stale....`); dbt's own verdicts are in
`$PGDT_DAG_STATE_DIR/dbt/sources.json`. Whether the utility publishes the period is the release watcher's (`pgdt_release_check`) and
the source's inventory row (`published_through`) says what was last checked by hand.

### Mitigation

Load the missing period: the source's loader DAG, or a fetcher for a utility that has none. A load ends the alert: the next night
sends no gauge, and the series expires a day after the last one. Never edit a freshness threshold or a `loaded_at_query` to quiet it.

## PgdtPublisherPageUnread

### Meaning

The release watcher could not read a source's publisher page, or a `held` rule's local folder held no complete year, for the utility
named (`all` for a source with one page). The status is the answer: `http_<code>`, `unreachable`, or `no_match` (the page or folder was
read, and the rule's pattern or loader found no fiscal year). `pgdt_release_check`'s task `check` sends the gauge each morning the page
stays unread (`dt/ingest/release_check.py --report`). The page's address and pattern are the source's `release` rule in the dbt sources
(`dbt/catalogue_facts.py releases()`).

### Impact

A `ticket` of `data-platform`, one issue per source, its body listing every utility and answer. A new fiscal year of that source is not
announced, so its loader does not run on a release. The DAG run stays green, so a pipeline failure of `pgdt_release_check` still opens
its own issue.

### Diagnosis

The log of the task `check` names each row (`<inventory> <utility>: <status>`) and each gauge it sent (`unread: pgdt.release_unread....`).
Open the page of the source's `release` rule in a browser: a moved or renamed page, a refusal of automated reads, or a new layout the
pattern does not match. For a held folder, see whether its files were fetched and pinned.

### Mitigation

When the publisher moved the page or changed its wording, correct the source's `release` rule in the dbt sources to the new page and
pattern, through a pull request. A read that finds a year ends the alert: the next morning sends no gauge, and the series expires a day
after the last one. Never change a rule only to silence the alert.

## PgdtDbtTestWarned

### Meaning

A dbt test of severity `warn` warned in a DAG's dbt task. Today that is `estimate_run`'s task `check_outputs` and its anomaly test
`estimate_run_area_totals_within_past_runs`: an area's annual demand, PV, net flow, station count or reverse-flow hours in this shadow
run moved outside the band elementary computes from past runs. After dbt, the task runs `dt/publish/freshness_rows.py
--report-warnings`, which sends one gauge per warned test (`pgdt.dbt_test_warned.<dag_id>.<test>`). A test of severity `error` that
fails still fails the task, and the DAG-failure alert reports that instead.

### Impact

A `ticket` of `data-platform`, one issue per DAG, its body listing each test that warned. The run is still recorded and scored, so a
lost area or a PV scale gone wrong in a challenger's output reaches MLflow unless someone acts on the ticket.

### Diagnosis

The log of `check_outputs` names each gauge it sent (`warned: pgdt.dbt_test_warned....`) and dbt's own warning lines. Elementary's
results for the run (`elementary_test_results` and the anomaly metrics) are in the estimate target's DuckDB file,
`$PGDT_STATE_DIR/estimate_run/observability.duckdb` (`dbt/profiles.yml`, target `estimate`). Compare the area and column it names with
the runs before it in MLflow.

### Mitigation

Find why the output moved: a missing area input, a changed model version or a scale gone wrong, and fix it through a pull request or
a new registered version. A run whose output passes the test ends the alert: it sends no gauge, and the series expires a day after the
last one. Never edit the test's threshold or severity to silence it.
