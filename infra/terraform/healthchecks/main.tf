# The outside dead-man switch's checks on Healthchecks.io (RUNBOOK, "The outside dead-man switch (Healthchecks.io)").
#
# local.checks is the one list of the checks: file key (the <key> of $PGDT_STATE_DIR/secrets/healthchecks_<key>.url, the name
# orchestration/liveness_ping.py is called with) -> the check's name, period (timeout), grace and what a ping means, all in seconds.
# The period is the interval of the task or ESI timer that pings the check, as conf/deploy/host_tasks.yaml and the unit files declare it
# (dt/publish/check_result.py ping_schedule, the reader of GET /v1/checks); no Airflow DAG pings a check, since the metrics store's
# pgdt-airflow rules judge every scheduled DAG (decision 0086); alerting-svc's is the repeat_interval of the
# route that delivers PgdtWatchdog in conf/observability/alertmanager.yml. tests/unit/test_healthchecks_terraform.py fails when
# one differs, so move a trigger and this number together. The grace is two periods and at most an hour, unless the job may run longer:
# then it is past the unit's time limit, so a killed run alarms as a failed one, not a late one.
#
# The account is on the free plan, 20 checks, and this list uses 15 (t0 and seal-backups retired with the Windows exit, #744; the four
# availability checks with the blackbox exporter, #1117; verify and check-results with the Airflow rules, #1349; the WSL checks with #744's
# retirement of the Windows site; restic-svc and restic-prd added for the restic backups, #1992): 15 of 20 (RUNBOOK, The free plan's
# limit). Where an alert goes is declared here with the check, monitors as code: every check routes to the project's e-mail channel, which
# data.healthchecksio_channel.email looks up by kind, so a check adopted or created by Terraform can never be left with no channel (the
# incident of 2026-12-21, docs/incidents.md: 13 of 14 checks alerted nobody). A destroyed check would come back with a new ping URL and its
# job would go quiet, so no check may be destroyed here; retiring one is a hand step (RUNBOOK).

# The project's one e-mail integration, looked up by kind (the provider's data source, kind required, name optional): its id is not a
# secret, but it is the account's, so it is read rather than written here. A second integration of the kind would need `name` as well.
data "healthchecksio_channel" "email" {
  kind = "email"
}

locals {
  checks = {
    "pub-backup-prd" = {
      name    = "pgdt-pub-backup-prd"
      timeout = 86400
      grace   = 12600 # past the unit's 3-hour limit
      desc    = "the publication database's backup of pgdt_pub_prd, the systemd user timer pgdt-prd-pub-backup of the production account pgdt-prd, 02:50 daily, time limit 3 hours: the unit pings start, then success or fail by its result; the reason is in the unit's journal"
    }
    "keycloak-backup-prd" = {
      name    = "pgdt-keycloak-backup-prd"
      timeout = 86400
      grace   = 3600
      desc    = "the production Keycloak's backup (stack prd), the systemd user timer pgdt-prd-keycloak-backup of the production account pgdt-prd, 01:45 daily, time limit 15 minutes: the unit pings start, then success or fail by its result; the reason is in archive_keycloak.log"
    }
    "offsite-backup-prd" = {
      name    = "pgdt-offsite-backup-prd"
      timeout = 86400
      grace   = 12600 # past the unit's 3-hour limit
      desc    = "the off-site copy of the kinds pub and keycloak, the systemd user timer pgdt-prd-offsite-backup of the production account pgdt-prd, 04:00 daily, time limit 3 hours: the unit pings start, then success or fail by its result; the reason is in archive_offsite.log"
    }
    "warehouse-backup-svc" = {
      name    = "pgdt-warehouse-backup-svc"
      timeout = 86400
      grace   = 3600
      desc    = "the warehouse of record's backup, the systemd user timer pgdt-warehouse-backup of the ESI account pgdt-svc, 02:00 daily, time limit 30 minutes: the unit pings start, then success or fail by its result; the reason is in archive_warehouse.log"
    }
    "airflow-db-backup-svc" = {
      name    = "pgdt-airflow-db-backup-svc"
      timeout = 86400
      grace   = 3600
      desc    = "Airflow's metadata database backup, the systemd user timer pgdt-airflow-db-backup of the ESI account pgdt-svc, 03:15 daily, time limit 30 minutes: the unit pings start, then success or fail by its result; the reason is in archive_airflow.log"
    }
    "offsite-backup-svc" = {
      name    = "pgdt-offsite-backup-svc"
      timeout = 86400
      grace   = 12600 # past the unit's 3-hour limit
      desc    = "the off-site copy of the kinds warehouse and airflow, the systemd user timer pgdt-offsite-backup of the ESI account pgdt-svc, 04:00 daily, time limit 3 hours: the unit pings start, then success or fail by its result; the reason is in archive_offsite.log"
    }
    "warehouse-pitr-check-svc" = {
      name    = "pgdt-warehouse-pitr-check-svc"
      timeout = 3600
      grace   = 7200 # two of its hourly runs
      desc    = "the outcome of the warehouse of record's pgBackRest backups: pgbackrest check and repository freshness (check_backup_fresh.py --pgbackrest), the systemd user timer pgdt-warehouse-pitr-check of the ESI account pgdt-svc, hourly at :20: the unit pings start, then success or fail by its result. It fails when the newest backup is over 26 h old, the newest full over 8 days or WAL archiving fails, so a failed or missing full, diff or incr backup shows here; while the full backup runs, pgbackrest check is skipped and the run stays green; the reason is in the unit's journal"
    }
    "restore-drill-svc" = {
      name    = "pgdt-restore-drill-svc"
      timeout = 604800 # the gap between two Sundays
      grace   = 50400  # the drill's run, up to its unit's 12-hour limit, plus margin
      desc    = "the warehouse of record's weekly restore drill, the systemd user timer pgdt-restore-drill of the ESI account pgdt-svc, Sunday 06:00, time limit 12 hours: a point-in-time restore into pgdt_wh_drill, then the development database's dump from that copy (--devdb-dump); the unit pings start, then success or fail by its result; the reason, the measured RTO and RPO and the dump's seconds are in the unit's journal"
    }
    "restic-svc" = {
      name    = "pgdt-restic-svc"
      timeout = 86400
      grace   = 3600
      desc    = "the outcome of the restic backups of the ESI account pgdt-svc (decision 0071), the systemd user timer pgdt-restic-fresh, 04:50 daily, time limit 15 minutes: the newest snapshot of airflow and of lineage under 26 h old (check_backup_fresh.py --restic), and none of pgdt-airflow-db-restic, pgdt-lineage-restic and pgdt-restic-check failed; the unit pings start, then success or fail by its result; the reason is in the unit's journal, the restic run's own in restic_<kind>.log"
    }
    "restic-prd" = {
      name    = "pgdt-restic-prd"
      timeout = 86400
      grace   = 3600
      desc    = "the outcome of the restic backups of the production account pgdt-prd (decision 0071), the systemd user timer pgdt-prd-restic-fresh, 04:40 daily, time limit 15 minutes: the newest snapshot of keycloak and of pub under 26 h old (check_backup_fresh.py --restic), and none of pgdt-prd-keycloak-restic, pgdt-prd-pub-restic and pgdt-prd-restic-check failed; the unit pings start, then success or fail by its result; the reason is in the unit's journal, the restic run's own in restic_<kind>.log"
    }
    "retention" = {
      name    = "pgdt-retention"
      timeout = 86400
      grace   = 3600
      desc    = "PGDT_Retention, 03:40 daily"
    }
    "check-results-prd" = {
      name    = "pgdt-check-results-prd"
      timeout = 86400
      grace   = 3600
      desc    = "the check results of the production account pgdt-prd, the systemd user timer pgdt-prd-check-results, 04:30 daily, time limit 1 hour: the restore check of pgdt_pub_prd (restore_check.py --key-numbers source), its rows and every file of the landing folder loaded into its metadata.check_result; the unit pings start, then success or fail by its result (a failed restore check fails it after its rows are loaded); the reason is in the unit's journal"
    }
    "alerting-svc" = {
      name    = "pgdt-alerting-svc"
      timeout = 300
      grace   = 600
      desc    = "the dead-man of the alerting path: the always-firing alert PgdtWatchdog of the ESI account pgdt-svc's metrics store, delivered by its Alertmanager (receiver healthchecks-deadman) every 5 minutes. Each ping proves rule evaluation, the store's sending, Alertmanager's routing and a webhook delivery out of the host. Silence means one of them, or the ESI host, is down, which no alert of the store can say; the issue receiver pgdt-alert-github is not on this path"
    }
    "watchdog-databases" = {
      name    = "pgdt-watchdog-databases"
      timeout = 600
      grace   = 1200
      desc    = "governance/watchdog.py every 10 minutes: the warehouse pgdt-db (5432) accepts connections (pg_isready); a fail ping names the database. Recovery: RUNBOOK, When Docker will not start"
    }
    "watchdog-exposure" = {
      name    = "pgdt-watchdog-exposure"
      timeout = 600
      grace   = 1200
      desc    = "governance/watchdog.py every 10 minutes: no service port is open to any address (check_exposure.py); a fail ping names the firewall rule"
    }
  }
}

resource "healthchecksio_check" "this" {
  # A deferred check (var.deferred_checks) is left out of the plan; its address stays the same when it joins.
  for_each = { for key, check in local.checks : key => check if !contains(var.deferred_checks, key) }

  name    = each.value.name
  desc    = each.value.desc
  tags    = ["pgdt"]
  timeout = each.value.timeout
  grace   = each.value.grace

  channels = [data.healthchecksio_channel.email.id]

  lifecycle {
    prevent_destroy = true
  }
}
