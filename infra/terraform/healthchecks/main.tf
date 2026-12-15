# The outside dead-man switch's checks on Healthchecks.io (RUNBOOK, "The outside dead-man switch (Healthchecks.io)").
#
# local.checks is the one list of the checks: file key (the <key> of $PGDT_STATE_DIR/secrets/healthchecks_<key>.url, the name
# orchestration/liveness_ping.py is called with) -> the check's name, period (timeout), grace and what a ping means, all in seconds.
# The period is the interval of the task, WSL or ESI timer, or Airflow DAG that pings the check, as conf/deploy/host_tasks.yaml and the DAG
# files declare it (dt/publish/check_result.py ping_schedule, the reader of GET /v1/checks); tests/unit/test_healthchecks_terraform.py fails when
# one differs, so move a trigger and this number together. The grace is two periods and at most an hour, unless the job may run longer:
# then it is past the unit's time limit, so a killed run alarms as a failed one, not a late one.
#
# The account is on the free plan, 20 checks, and this list uses all 20: a new check means retiring one first. Where an alert goes (mail,
# Slack) is set on Healthchecks by hand, so `channels` is left to it. A destroyed check would come back with a new ping URL and its job
# would go quiet, so no check may be destroyed here; retiring one is a hand step (RUNBOOK).

locals {
  checks = {
    "pub-backup-prd" = {
      name    = "pgdt-pub-backup-prd"
      timeout = 86400
      grace   = 12600 # past the unit's 3-hour limit
      desc    = "the publication database's backup of pgdt_pub_prd, the systemd user timer pgdt-prd-pub-backup of the production account pgdt-prd, 02:50 daily, time limit 3 hours: the unit pings start, then success or fail by its result; the reason is in the unit's journal"
    }
    "seal-backups" = {
      name    = "pgdt-seal-backups"
      timeout = 86400
      grace   = 5400 # pings after the copy of the night's archives ends
      desc    = "PGDT_SealBackups, 02:30 daily, copies the WSL warehouse backup's new archives to the sealed folder; pings after the copy ends"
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
      timeout = 3024000 # the longest gap between two first Sundays
      grace   = 36000   # the drill's run, up to its unit's 8-hour limit, plus margin
      desc    = "the warehouse of record's monthly restore drill, the systemd user timer pgdt-restore-drill of the ESI account pgdt-svc, the first Sunday 06:00, time limit 8 hours: a point-in-time restore into pgdt_wh_drill; the unit pings start, then success or fail by its result; the reason and the measured RTO and RPO are in the unit's journal"
    }
    "retention" = {
      name    = "pgdt-retention"
      timeout = 86400
      grace   = 3600
      desc    = "PGDT_Retention, 03:40 daily"
    }
    "verify" = {
      name    = "pgdt-verify"
      timeout = 86400
      grace   = 7200 # more than pgdt_verify's longest path of task limits (97 minutes)
      desc    = "Airflow DAG pgdt_verify (Ubuntu), 05:00 JST daily, about 35 minutes: its last task ping_alive pings only when check_contracts, dbt_contracts, golden_check and verify.py all passed. Silence means a red night, or a night the DAG did not run (Airflow or WSL down); the task logs in the Airflow UI say which"
    }
    "check-results" = {
      name    = "pgdt-check-results"
      timeout = 86400
      grace   = 3600
      desc    = "Airflow DAG pgdt_check_results of the ESI account pgdt-svc, 04:00 JST daily, task limits 12 minutes at most: its last task ping_alive pings only when freshness passed, so the freshness rows are in the landing folder, where pgdt-prd's check results unit loads them. Silence means a red night, or a night the DAG did not run; the task logs in the Airflow UI say which"
    }
    "check-results-prd" = {
      name    = "pgdt-check-results-prd"
      timeout = 86400
      grace   = 3600
      desc    = "the check results of the production account pgdt-prd, the systemd user timer pgdt-prd-check-results, 04:30 daily, time limit 1 hour: the restore check of pgdt_pub_prd (restore_check.py --key-numbers source), its rows and every file of the landing folder loaded into its metadata.check_result; the unit pings start, then success or fail by its result (a failed restore check fails it after its rows are loaded); the reason is in the unit's journal"
    }
    "t0" = {
      name    = "pgdt-host-liveness"
      timeout = 300
      grace   = 600
      desc    = "the WSL systemd timer pgdt-liveness-ping-wsl every 5 minutes; silence means the host, WSL or the account's systemd is down; a fail ping names the mount point of a disk under a folder the runtime writes at 90% used or more, and a success ping's body one at 80% or more"
    }
    "members-site" = {
      name    = "pgdt-members-site"
      timeout = 300
      grace   = 600
      desc    = "availability_ping.py from PGDT_LivenessPing every 5 minutes: the members' site (8443) answered /healthz with 200; a fail ping carries the reason"
    }
    "docker-engine" = {
      name    = "pgdt-docker-engine"
      timeout = 300
      grace   = 600
      desc    = "availability_ping.py from PGDT_LivenessPing every 5 minutes: the Docker engine answered docker info; a fail ping carries the reason"
    }
    "members-api" = {
      name    = "pgdt-members-api"
      timeout = 300
      grace   = 600
      desc    = "availability_ping.py from PGDT_LivenessPing every 5 minutes: the API answered GET /api/v1/copy through the members' site (8443) with 200, so the proxy, the API and its read of pgdt_pub are up; a fail ping carries the reason"
    }
    "pub-database" = {
      name    = "pgdt-pub-database"
      timeout = 300
      grace   = 600
      desc    = "availability_ping.py from PGDT_LivenessPing every 5 minutes: the publication database pgdt_pub accepts connections (docker exec pg_isready, no credential); a fail ping carries the reason"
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

  lifecycle {
    prevent_destroy = true
    ignore_changes  = [channels]
  }
}
