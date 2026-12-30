"""infra/terraform/healthchecks: the outside dead-man switch's checks as Terraform resources (#886), read as text.

Nothing of the old table is dropped in the move from orchestration/healthchecks_sync.py; each period is still the interval of the declaration
that pings the check (dt/publish/check_result.py ping_schedule); the API key and the ping URLs stay secret. `terraform validate` is the
project lead's (RUNBOOK, "The outside dead-man switch (Healthchecks.io)"): no terraform runs here."""
import re

import pytest
import yaml
from healthchecks_tf import MAIN_TF, ROOT, TF_DIR, checks

from dt.publish import check_result as cr

# The checks of local.checks: file key -> check name. Every one must be declared, and no other.
OLD_TABLE = {
    "pub-backup-prd": "pgdt-pub-backup-prd", "keycloak-backup-prd": "pgdt-keycloak-backup-prd",
    "offsite-backup-prd": "pgdt-offsite-backup-prd", "warehouse-backup-svc": "pgdt-warehouse-backup-svc",
    "airflow-db-backup-svc": "pgdt-airflow-db-backup-svc", "offsite-backup-svc": "pgdt-offsite-backup-svc",
    "warehouse-pitr-check-svc": "pgdt-warehouse-pitr-check-svc", "restore-drill-svc": "pgdt-restore-drill-svc",
    "restic-svc": "pgdt-restic-svc", "restic-prd": "pgdt-restic-prd", "retention": "pgdt-retention",
    "check-results-prd": "pgdt-check-results-prd",
    "alerting-svc": "pgdt-alerting-svc", "watchdog-databases": "pgdt-watchdog-databases", "watchdog-exposure": "pgdt-watchdog-exposure",
}
DECLARED_COUNT = 15       # the header of main.tf, of the free plan's 20
ACCOUNT_CHECK_LIMIT = 20  # Healthchecks' free plan; the project spends nothing extra
# A job that may run longer than the default grace (two periods, at most an hour) has one past its run: (period, grace).
LONG_GRACE = {"pub-backup-prd": (86400, 12600), "offsite-backup-prd": (86400, 12600),
              "offsite-backup-svc": (86400, 12600), "warehouse-pitr-check-svc": (3600, 7200), "restore-drill-svc": (7 * 86400, 14 * 3600)}
# Out of the table: retired with the Windows exit (#744), the WSL timers' checks and the seal task's; the four availability checks,
# retired with the blackbox exporter (#1117), whose alerts go through Alertmanager; and the two checks Airflow DAGs pinged, judged by the store's rules (#1349).
NOT_DECLARED = {"warehouse-pitr-full-svc", "warehouse-pitr-diff-svc", "warehouse-pitr-incr-svc", "warehouse-backup-wsl",
                "pub-backup-wsl", "keycloak-backup-wsl", "offsite-backup-wsl", "t0",
                "seal-backups", "members-site", "members-api", "docker-engine", "pub-database", "verify", "check-results"}
CHECKS = checks()


def tf(name):
    return (TF_DIR / name).read_text(encoding="utf-8")


def test_every_check_of_the_old_table_is_declared_and_no_other():
    assert {k: v[0] for k, v in CHECKS.items()} == OLD_TABLE
    assert list(CHECKS) == list(OLD_TABLE)
    assert not NOT_DECLARED & set(CHECKS)


def test_the_checks_fit_the_free_plan():
    """The table fits the free plan's slots: a new check past them means retiring one first."""
    assert len(CHECKS) == DECLARED_COUNT and DECLARED_COUNT <= ACCOUNT_CHECK_LIMIT
    assert len({v[0] for v in CHECKS.values()}) == len(CHECKS)
    header = MAIN_TF.read_text(encoding="utf-8")
    assert f"this list uses {DECLARED_COUNT} " in header and f"{DECLARED_COUNT} of {ACCOUNT_CHECK_LIMIT}" in header


def test_each_period_is_the_interval_of_the_declaration_that_pings_the_check():
    """One interval source: the trigger of the task or timer whose `healthchecks` lists the check, or the schedule of the DAG or the calendar of
    the timer file (conf/deploy/systemd) that pings it, read as GET /v1/checks reads its intervals. Moving a trigger without its timeout here
    fails this test."""
    declared = yaml.safe_load(cr.SCHEDULES.read_text(encoding="utf-8"))
    dags, units = cr.read_dags(), cr.read_units()
    for key, (_, timeout, _, _) in CHECKS.items():
        if key in ALERTMANAGER_PINGS:
            continue
        interval, by = cr.ping_schedule(key, declared, dags, units)
        assert by and cr.seconds(interval) == timeout, (key, interval, by, timeout)
    assert cr.ping_schedule("verify", declared, dags) == (None, None)                       # no DAG pings a check (decision 0086)
    assert cr.ping_schedule("restore-drill-svc", declared, dags, units) == ("P7D", "pgdt-restore-drill")    # weekly, with the devdb dump (#1355)
    for key, timer in (("restic-svc", "pgdt-restic-fresh"), ("restic-prd", "pgdt-prd-restic-fresh")):            # daily judges (#1992)
        assert cr.ping_schedule(key, declared, dags, units) == ("P1D", timer), key


ALERTMANAGER_PINGS = {"alerting-svc"}   # pinged by Alertmanager's dead-man route, not by a task, timer or DAG (#1117)


def test_the_alerting_dead_mans_period_is_its_alertmanager_routes_repeat_interval():
    """alerting-svc is pinged at each repeat of the always-firing PgdtWatchdog, so its period is that route's repeat_interval."""
    config = yaml.safe_load((ROOT / "conf" / "observability" / "alertmanager.yml").read_text(encoding="utf-8"))
    [route] = [r for r in config["route"]["routes"] if r["receiver"] == "healthchecks-deadman"]
    assert route["repeat_interval"] == "5m" and CHECKS["alerting-svc"][1] == 300
    assert cr.ping_schedule("alerting-svc", yaml.safe_load(cr.SCHEDULES.read_text(encoding="utf-8")), cr.read_dags(), cr.read_units()) == (None, None)


def test_each_grace_is_two_periods_at_most_an_hour_unless_the_job_runs_longer():
    for key, (_, timeout, grace, _) in CHECKS.items():
        assert (timeout, grace) == LONG_GRACE.get(key, (timeout, min(2 * timeout, 3600))), key
    for key in ("pub-backup-prd", "offsite-backup-prd", "offsite-backup-svc"):  # past their units' 3-hour limit: a killed run alarms as failed
        assert CHECKS[key][2] > 3 * 3600, key


@pytest.mark.parametrize("key, job", [
    ("keycloak-backup-prd", "pgdt-prd-keycloak-backup"), ("pub-backup-prd", "pgdt-prd-pub-backup"),
    ("offsite-backup-prd", "pgdt-prd-offsite-backup"), ("warehouse-backup-svc", "pgdt-warehouse-backup"),
    ("airflow-db-backup-svc", "pgdt-airflow-db-backup"), ("offsite-backup-svc", "pgdt-offsite-backup"),
    ("warehouse-pitr-check-svc", "pgdt-warehouse-pitr-check"), ("restore-drill-svc", "pgdt-restore-drill"),
    ("check-results-prd", "pgdt-prd-check-results"), ("alerting-svc", "PgdtWatchdog"),
    ("restic-svc", "pgdt-restic-fresh"), ("restic-prd", "pgdt-prd-restic-fresh")])
def test_each_description_names_the_job_that_pings_it(key, job):
    assert job in CHECKS[key][3]


def test_one_resource_per_check_from_the_map_and_none_may_be_destroyed():
    main = MAIN_TF.read_text(encoding="utf-8")
    assert main.count('resource "healthchecksio_check"') == 1
    assert "for_each = { for key, check in local.checks : key => check if !contains(var.deferred_checks, key) }" in main
    assert "prevent_destroy = true" in main


def test_every_check_routes_its_alerts_to_a_channel_declared_here():
    """The incident of 2026-12-21 (docs/incidents.md): with `channels` left to a hand step and ignored by Terraform, 13 of the 14 checks had no
    channel, and `pgdt-verify` and `pgdt-check-results` were silent for 17 days with nobody told. Every check resource declares its channels from
    the e-mail integration's data source, and no lifecycle block may hand them back to the account."""
    main = MAIN_TF.read_text(encoding="utf-8")
    assert re.search(r'data "healthchecksio_channel" "email" \{\n  kind = "email"\n\}', main)
    resources = re.findall(r'^resource "healthchecksio_check" "[^"]+" \{\n(.*?)^\}', main, re.M | re.S)
    assert resources
    for body in resources:
        assert re.search(r"^  channels = \[data\.healthchecksio_channel\.email\.id\]$", body, re.M), body
    for ignored in re.findall(r"ignore_changes\s*=\s*\[([^\]]*)\]", main):
        assert "channels" not in ignored, ignored


def test_a_check_is_deferred_by_a_variable_not_by_a_cli_flag():
    """The first apply leaves out the checks the free plan has no slot for by var.deferred_checks, so no CLI flag (Terraform has no -exclude) is needed."""
    var = tf("variables.tf").split('variable "deferred_checks" {', 1)[1].split("\n}\n", 1)[0]
    assert "type        = set(string)" in var and "default     = []" in var


def test_the_provider_is_pinned_and_the_api_key_and_ping_urls_stay_secret():
    assert re.search(r'source\s+= "kristofferahl/healthchecksio"\n\s+version = "= \d+\.\d+\.\d+"', tf("versions.tf"))
    assert 'name = "pgdt-healthchecks"' in tf("versions.tf") and "api_key = var.healthchecks_api_key" in tf("versions.tf")
    key = tf("variables.tf").split('variable "healthchecks_api_key" {', 1)[1].split("\n}\n", 1)[0]
    assert "sensitive   = true" in key and "default" not in key
    assert "sensitive   = true" in tf("outputs.tf") and "check.ping_url" in tf("outputs.tf")
    for path in TF_DIR.glob("*.tf"):
        assert not re.search(r"hc-ping\.com|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", path.read_text(encoding="utf-8")), path


def test_the_existing_checks_are_adopted_by_import_blocks_not_created_again():
    imports = tf("imports.tf")
    assert "for_each = var.existing_check_ids" in imports and "to       = healthchecksio_check.this[each.key]" in imports
