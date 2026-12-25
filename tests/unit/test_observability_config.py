"""The one metrics store of decision 0058 (E28 slices 1 to 3, #482): conf/observability/ and the units of conf/deploy/host_tasks.yaml
svc_host_services that run it and its diagnosis surface on the data platform account pgdt-svc, and the agent collectors of prd_host_services
and user_host_services that the production and staging APIs send to, both with the one otelcol-agent.yaml. Read as files: no listener beyond the loopback, a Unix socket or the agent's port on its own Docker
network, the socket's folder opened by an ACL to the named accounts alone, the retention flags, exactly the six attributes of decision 0058 point 4, a severity, an owner and a route for every alert
(decision 0077), Grafana behind its login with read-only dashboards and no alerting of its own, and the units written disabled with a
memory limit. What the rules do, and the annotations each firing case carries, is tested by promtool (conf/observability/rules.test.yaml,
rules.burn-rate.test.yaml and rules.airflow.test.yaml); here, that they name every rule. Which receiver each severity reaches, with no second
receiver and no silent default, is tested by `amtool config routes test`; here, the timings, the receivers' webhooks and the routes' order. `promtool check
config`, `promtool check rules` and `promtool test rules` run where promtool is on PATH, `amtool check-config` and `amtool config routes test` where amtool is,
`otelcol-contrib validate` where otelcol-contrib is, and each is skipped elsewhere, but promtool and amtool in CI (the variable CI set), where a
missing tool fails: the unit jobs put both on PATH (.github/actions/setup-prometheus-tools), so a green run proves the rules were tested.
"""
import configparser
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

import pytest
import yaml

from dt.api import telemetry
from dt.publish import check_result

REPO = pathlib.Path(__file__).resolve().parents[2]
OBS = REPO / "conf" / "observability"
sys.path.insert(0, str(REPO / "governance"))
import host_tasks as ht  # noqa: E402

DECLARED = ht.load(ht.DECLARED)
SVC_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "svc").items()}
PRD_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "prd").items()}
USER_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "user").items()}
STG_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "stg").items()}
ALL_UNITS = {**SVC_UNITS, **PRD_UNITS, **USER_UNITS, **STG_UNITS}
UNITS = ("pgdt-prometheus.service", "pgdt-otelcol.service", "pgdt-grafana.service")
PROMETHEUS = yaml.safe_load((OBS / "prometheus.yml").read_text(encoding="utf-8"))
GATEWAY = yaml.safe_load((OBS / "otelcol-gateway.yaml").read_text(encoding="utf-8"))
AGENT = yaml.safe_load((OBS / "otelcol-agent.yaml").read_text(encoding="utf-8"))
RULES = yaml.safe_load((OBS / "rules.yaml").read_text(encoding="utf-8"))
_spec = importlib.util.spec_from_file_location("promote", REPO / "conf" / "deploy" / "promote.py")   # its constants: loading calls no network
PROMOTE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(PROMOTE)
SIX = {"service.name", "deployment.environment.name", "pgdt.audience", "http.route", "http.request.method", "http.response.status_code"}
LOOPBACK = re.compile(r"^127\.0\.0\.1:\d+$")


def _service(unit):
    """The unit's [Service] lines as (key, value) pairs, in order."""
    section, out = None, []
    for line in ALL_UNITS[unit].splitlines():
        if re.fullmatch(r"\[\w+\]", line):
            section = line
        elif section == "[Service]" and "=" in line:
            out.append(tuple(line.split("=", 1)))
    return out


def _exec_start(unit):
    return next(v for k, v in _service(unit) if k == "ExecStart")


FILES = sorted((p for p in OBS.rglob("*") if p.is_file()), key=lambda p: p.relative_to(OBS).as_posix())


def test_the_folder_holds_the_configuration_the_templates_and_the_dashboards_and_no_secret():
    assert [p.relative_to(OBS).as_posix() for p in FILES] == [
        "alertmanager.yml", "blackbox.targets.template.yml", "blackbox.yml", "dashboards/esi-host.json", "dashboards/members-api.json",
        "github-issue-title.tmpl", "grafana.ini",
        "grafana/dashboards/pgdt.yaml", "grafana/datasources/metrics-store.yaml", "healthchecks.scrape.template.yml", "otelcol-agent.yaml",
        "otelcol-gateway.yaml", "prometheus.yml", "rules.airflow.test.yaml", "rules.burn-rate.test.yaml", "rules.test.yaml", "rules.yaml", "statsd-mapping.yml",
        "web-config.template.yml"]
    template = yaml.safe_load((OBS / "web-config.template.yml").read_text(encoding="utf-8"))
    assert list(template) == ["basic_auth_users"] and list(template["basic_auth_users"]) == ["pgdt"]
    assert template["basic_auth_users"]["pgdt"].startswith("$2y$10$REPLACE")                       # a placeholder, never a real hash
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        assert text.isascii() and "\r" not in text, path.name
        assert not re.search(r"(?im)^\s*password:\s*[^$\s{]", text), path.name                   # a password only by reference
        own_network = ["        endpoint: 0.0.0.0:4318"] if path.name == "otelcol-agent.yaml" else []         # the agent, inside its container
        assert [line.split("#")[0].rstrip() for line in text.splitlines() if "0.0.0.0" in line] == own_network, path.name
        assert "[::]" not in text, path.name


def test_prometheus_scrapes_only_the_loopback_and_reads_the_rules():
    assert PROMETHEUS["rule_files"] == ["rules.yaml"]
    targets = {job["job_name"]: [t for sc in job.get("static_configs", []) for t in sc["targets"]] for job in PROMETHEUS["scrape_configs"]}
    assert targets == {"prometheus": ["127.0.0.1:19090"], "alertmanager": ["127.0.0.1:19093"], "otelcol": ["127.0.0.1:18888"],
                       "marquez": ["127.0.0.1:15001"], "blackbox-members": [], "airflow": ["127.0.0.1:19102"]}
    marquez = next(job for job in PROMETHEUS["scrape_configs"] if job["job_name"] == "marquez")
    assert "metrics_path" not in marquez                                                             # /metrics, Marquez's admin port
    for name in ("prometheus", "alertmanager", "airflow"):                                          # the store's own login: the store, the router, the statsd exporter
        own = next(job for job in PROMETHEUS["scrape_configs"] if job["job_name"] == name)
        assert own["basic_auth"] == {"username": "pgdt", "password_file": "client.password"}, name
        assert "scrape_interval" not in own, name                                                    # the global 60 s
    assert set(PROMETHEUS["otlp"]["promote_resource_attributes"]) < SIX                             # the environment and the audience
    assert PROMETHEUS["scrape_config_files"] == ["healthchecks.scrape.yml"]                          # on the host, never in the repository
    assert PROMETHEUS["alerting"] == {"alertmanagers": [{"basic_auth": {"username": "pgdt", "password_file": "client.password"},
                                                         "static_configs": [{"targets": ["127.0.0.1:19093"]}]}]}


def test_the_blackbox_job_probes_the_hosts_targets_through_the_exporter_on_the_loopback_every_minute():
    """#1117: the members' site's two probes of availability_ping.py and the sign-in page of promote.py's probe (#1955), as the blackbox exporter's http_2xx module: GET answered 200 within
    10 s, the certificate not verified, the scrape sent to the exporter on 127.0.0.1:19115 through the store's login. The targets are a
    template with placeholders (the site's address and name are host settings), read by file_sd from beside the web config."""
    [job] = [j for j in PROMETHEUS["scrape_configs"] if j["job_name"] == "blackbox-members"]
    assert job["metrics_path"] == "/probe" and job["params"] == {"module": ["http_2xx"]}
    assert job["scrape_interval"] == "1m" and job["scrape_timeout"] == "15s"                       # inside the lookback; over the probe's 10 s
    assert job["basic_auth"] == {"username": "pgdt", "password_file": "client.password"}
    assert job["file_sd_configs"] == [{"files": ["blackbox.targets.yml"]}]                          # on the host, never in the repository
    assert job["relabel_configs"][-1] == {"target_label": "__address__", "replacement": "127.0.0.1:19115"}
    [module] = yaml.safe_load((OBS / "blackbox.yml").read_text(encoding="utf-8"))["modules"].values()
    assert module["prober"] == "http" and module["timeout"] == "10s"
    assert module["http"]["valid_status_codes"] == [200] and module["http"]["tls_config"] == {"insecure_skip_verify": True}
    groups = yaml.safe_load((OBS / "blackbox.targets.template.yml").read_text(encoding="utf-8"))
    assert [g["labels"]["probe"] for g in groups] == ["members-site", "members-api", "members-login"]
    assert [g["targets"] for g in groups] == [[f"https://REPLACE-site-address:8443{p}"] for p in ("/healthz", *PROMOTE.PROBE_PATHS)]
    assert PROMOTE.PROBE_PATHS[1].startswith("/auth/realms/pgdt/")                                   # #1955: the sign-in page, Keycloak's
    assert {g["labels"]["__param_hostname"] for g in groups} == {"REPLACE-members-site-host"}      # placeholders, never the host's values
    [unseen] = [r for g in RULES["groups"] for r in g["rules"] if r.get("alert") == "PgdtMembersSiteUnseen"]
    assert re.findall(r'absent\(probe_success\{job="blackbox-members", probe="([a-z-]+)"\}\)', unseen["expr"]) == [
        g["labels"]["probe"] for g in groups]                                                        # one absence per probe, never one for all


def test_the_healthchecks_scrape_is_a_template_with_placeholders_over_https():
    template = yaml.safe_load((OBS / "healthchecks.scrape.template.yml").read_text(encoding="utf-8"))
    [job] = template["scrape_configs"]
    assert job["job_name"] == "healthchecks" and job["scheme"] == "https"
    assert job["static_configs"] == [{"targets": ["healthchecks.io"]}]
    assert job["scrape_interval"] == "1m"                                                           # inside the lookback: no flap between scrapes
    assert job["metrics_path"] == "/projects/REPLACE-project-uuid/metrics/REPLACE-read-only-key"     # a placeholder, never a real key


GRAFANA = configparser.ConfigParser(interpolation=None)
GRAFANA.read_string((OBS / "grafana.ini").read_text(encoding="utf-8"))
DATASOURCES = yaml.safe_load((OBS / "grafana" / "datasources" / "metrics-store.yaml").read_text(encoding="utf-8"))
PROVIDERS = yaml.safe_load((OBS / "grafana" / "dashboards" / "pgdt.yaml").read_text(encoding="utf-8"))
DASHBOARDS = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted((OBS / "dashboards").glob("*.json"))}


def test_grafana_listens_on_the_loopback_behind_its_login_with_no_alerting_and_no_call_out():
    """Decision 0058 point 2: bound to 127.0.0.1, login required, anonymous access off; no Grafana alerting (point 1, and Alertmanager routes
    alerts, decision 0077); nothing leaves the host (usage reports, update checks, news, plugin preinstall, external snapshots)."""
    g = GRAFANA
    assert (g["server"]["http_addr"], g["server"]["http_port"]) == ("127.0.0.1", "19030")
    assert g["auth.anonymous"]["enabled"] == "false"
    assert g["users"]["allow_sign_up"] == g["users"]["allow_org_create"] == "false"
    assert g["unified_alerting"]["enabled"] == "false"
    assert g["snapshots"]["external_enabled"] == g["public_dashboards"]["enabled"] == "false"
    for key in ("reporting_enabled", "check_for_updates", "check_for_plugin_updates"):
        assert g["analytics"][key] == "false", key
    assert g["news"]["news_feed_enabled"] == "false" and g["plugins"]["preinstall_disabled"] == "true"
    assert "admin_password" not in g["security"] and "paths" not in g                         # the secret and the paths come from the unit


def test_grafanas_one_data_source_is_the_store_through_its_login_and_the_dashboards_are_read_only():
    [ds] = DATASOURCES["datasources"]
    assert DATASOURCES["prune"] is True and ds["uid"] == "pgdt-metrics" and ds["type"] == "prometheus"
    assert ds["url"] == "http://127.0.0.1:19090" and ds["editable"] is False and ds["isDefault"] is True
    assert (ds["basicAuth"], ds["basicAuthUser"]) == (True, "pgdt")
    assert ds["secureJsonData"] == {"basicAuthPassword": "${PGDT_PROMETHEUS_PASSWORD}"}            # by reference, from the unit's shell
    [provider] = PROVIDERS["providers"]
    assert provider["type"] == "file" and provider["allowUiUpdates"] is False and provider["disableDeletion"] is True
    assert provider["options"] == {"path": "${HOME}/pgdt/repo/conf/observability/dashboards"}       # the clone's folder, never a copy


def test_the_two_dashboards_read_only_the_store_and_the_api_panels_leave_out_the_two_routes():
    assert set(DASHBOARDS) == {"esi-host.json", "members-api.json"}
    uids = {d["uid"] for d in DASHBOARDS.values()}
    assert uids == {"pgdt-esi-host", "pgdt-members-api"}
    recorded = {r["record"] for g in RULES["groups"] for r in g["rules"] if "record" in r}
    raw = re.compile(r"\bhttp_server_request_duration_seconds_(?:count|bucket)\{")
    for name, d in DASHBOARDS.items():
        assert d["editable"] is False and d["panels"], name
        for panel in d["panels"]:
            assert panel["datasource"] == {"type": "prometheus", "uid": "pgdt-metrics"}, (name, panel["title"])
            for target in panel["targets"]:
                expr = target["expr"]
                assert target["datasource"] == panel["datasource"] and expr, (name, panel["title"])
                if raw.search(expr):                                                                  # as the recording rules filter it
                    uses = len(raw.findall(expr))
                    assert expr.count('http_route!="/healthz"') == expr.count('http_route!~"/v1/export/.*"') == uses, expr
                for series in re.findall(r"\bpgdt:[\w:]+", expr):
                    assert series in recorded, series                                               # a recorded series rules.yaml makes


def test_every_selector_that_judges_the_members_api_selects_production():
    """The members' objectives are production's: staging's telemetry must neither be recorded, page nor show on the SLO dashboard."""
    selector = re.compile(r"(?<![\w:])(http_server_request_duration_seconds_(?:count|bucket)|pgdt:[\w:]+)(\{[^}]*\})?")
    [group] = [g for g in RULES["groups"] if g["name"] == "pgdt-slo-members"]
    exprs = [r["expr"] for r in group["rules"]]
    exprs += [t["expr"] for p in DASHBOARDS["members-api.json"]["panels"] for t in p["targets"] if "ALERTS{" not in t["expr"]]
    for expr in exprs:
        found = selector.findall(expr)
        assert found, expr
        for name, matchers in found:
            assert 'deployment_environment_name="production"' in matchers, (name, expr)


def test_the_grafana_unit_runs_the_pinned_binary_with_the_repositorys_configuration_and_reads_its_secrets_into_its_environment():
    run = _exec_start("pgdt-grafana.service")
    assert '"$$(pgdt_setting PGDT_PROMETHEUS_WEB_CONFIG)"' in run and "exit 1" in run
    assert ('PGDT_PROMETHEUS_PASSWORD="$$(head -n 1 "$$dir/client.password")"' in run
            and 'GF_SECURITY_ADMIN_PASSWORD="$$(head -n 1 "$$dir/grafana.password")"' in run)
    command = run.split("exec ", 1)[1].rstrip("'").split()
    assert command[:3] == ["%h/.local/lib/pgdt/grafana/bin/grafana", "server", "--homepath=%h/.local/lib/pgdt/grafana"]
    assert set(command[3:]) == {"--config=%h/pgdt/repo/conf/observability/grafana.ini", "cfg:default.paths.data=%h/pgdt/grafana",
                                "cfg:default.paths.logs=%h/pgdt/grafana/log", "cfg:default.paths.plugins=%h/pgdt/grafana/plugins",
                                "cfg:default.paths.provisioning=%h/pgdt/repo/conf/observability/grafana"}
    assert "password" not in " ".join(command).lower()                                                 # never on its command line


ALERTMANAGER = yaml.safe_load((OBS / "alertmanager.yml").read_text(encoding="utf-8"))
ALERTS = {r["alert"]: r for g in RULES["groups"] for r in g["rules"] if "alert" in r}
SEVERITY = {"PgdtFilesystemNearlyFull": "page", "PgdtMemoryAvailableLow": "ticket", "PgdtTargetDown": "page",
            "PgdtMembersApiErrorBudgetFastBurn": "page", "PgdtMembersApiErrorBudgetSlowBurn": "ticket",
            "PgdtMembersApiLatencyBudgetFastBurn": "page", "PgdtMembersApiLatencyBudgetSlowBurn": "ticket",
            "PgdtMembersSiteDown": "page", "PgdtMembersSiteUnseen": "ticket",
            "PgdtMembersCertificateExpired": "page", "PgdtMembersCertificateExpiringSoon": "ticket",
            "PgdtCheckDown": "ticket", "PgdtPitrCheckDown": "page", "PgdtCheckGone": "ticket", "PgdtChecksUnseen": "ticket",
            "PgdtWatchdog": "deadman", "PgdtAlertDeliveryFailing": "page",
            "PgdtAirflowMetricsUnseen": "ticket", "PgdtAirflowDagRunFailed": "ticket", "PgdtAirflowTriggeredDagRunFailed": "ticket",
            "PgdtAirflowDagStale": "ticket",
            "PgdtAirflowDagImportErrors": "ticket", "PgdtAirflowDagsOutOfSync": "ticket", "PgdtAirflowDagDrift": "ticket",
            "PgdtLineageNotReceived": "ticket", "PgdtMetricsStoreReloadFailed": "ticket", "PgdtAlertRouterReloadFailed": "ticket",
            "PgdtRuleEvaluationFailing": "page", "PgdtRuleEvaluationsMissed": "ticket",
            "PgdtSourceStale": "ticket", "PgdtPublisherPageUnread": "ticket", "PgdtDbtTestWarned": "ticket", "PgdtMigrationDrift": "ticket",
            "PgdtAirflowPoolDrift": "ticket"}
# The team of a Healthchecks check's alert: grid for a check of the production account (its name ends -prd), data-platform for the rest.
TEAM_BY_CHECK = '{{ if match "-prd$" $labels.name }}grid{{ else }}data-platform{{ end }}'


def test_every_alert_has_a_severity_an_owner_and_a_service():
    """The routing labels of rules.yaml's header: no alert reaches Alertmanager without them, and none is read only in the store."""
    assert {name: rule["labels"]["severity"] for name, rule in ALERTS.items()} == SEVERITY
    for name, rule in ALERTS.items():
        labels = rule["labels"]
        assert labels["team"] in {"data-platform", "grid", TEAM_BY_CHECK} and labels["service"], name
        assert not {"check", "incident"} & set(labels), name                          # no bridge to Healthchecks, no routing by kind
        assert set(labels) == {"severity", "team", "service"}, name
    api = {"PgdtMembersApiErrorBudgetFastBurn", "PgdtMembersApiErrorBudgetSlowBurn", "PgdtMembersApiLatencyBudgetFastBurn",
           "PgdtMembersApiLatencyBudgetSlowBurn", "PgdtMembersSiteDown", "PgdtMembersCertificateExpired",
           "PgdtMembersCertificateExpiringSoon"}
    assert {n for n, rule in ALERTS.items() if rule["labels"]["team"] == "grid"} == api               # the members' site and API are the grid product's
    assert {n for n, rule in ALERTS.items() if rule["labels"]["team"] == TEAM_BY_CHECK} == {"PgdtCheckDown", "PgdtCheckGone"}
    # #1616: a failed reload of the store or the router (its old configuration still runs) is a ticket of the stack's own service
    assert {n: ALERTS[n]["labels"] for n in ("PgdtMetricsStoreReloadFailed", "PgdtAlertRouterReloadFailed")} == {
        "PgdtMetricsStoreReloadFailed": {"severity": "ticket", "team": "data-platform", "service": "metrics-store"},
        "PgdtAlertRouterReloadFailed": {"severity": "ticket", "team": "data-platform", "service": "alerting"}}
    # #1653: a rule that fails to evaluate pages (its own alert may be a page); a group that skips evaluations is a ticket
    assert {n: ALERTS[n]["labels"] for n in ("PgdtRuleEvaluationFailing", "PgdtRuleEvaluationsMissed")} == {
        "PgdtRuleEvaluationFailing": {"severity": "page", "team": "data-platform", "service": "metrics-store"},
        "PgdtRuleEvaluationsMissed": {"severity": "ticket", "team": "data-platform", "service": "metrics-store"}}
    # #1619: a failing issue receiver pages, as the alerting service's own
    assert ALERTS["PgdtAlertDeliveryFailing"]["labels"] == {"severity": "page", "team": "data-platform", "service": "alerting"}
    # #1668: the live DAG bag against git is Airflow's own ticket; out of sync stays quiet while import errors or an unseen heartbeat explain it
    for name in ("PgdtAirflowDagImportErrors", "PgdtAirflowDagsOutOfSync"):
        assert ALERTS[name]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "airflow"}, name
    sync = ALERTS["PgdtAirflowDagsOutOfSync"]["expr"]
    assert "airflow_dag_processing_import_errors" in sync and "airflow_scheduler_heartbeat_total" in sync
    # #1816: a stale partition is an incident about its source, one issue per source, apart from the DAG's own run state
    assert ALERTS["PgdtSourceStale"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "{{ $labels.source }}"}
    assert ALERTS["PgdtSourceStale"]["expr"] == "max by (source, utility, period) (pgdt_source_stale) == 1"
    # #1885: a publisher page the release watcher cannot read is an incident about its source, one issue per source, apart from the DAG's run
    assert ALERTS["PgdtPublisherPageUnread"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "{{ $labels.inventory }}"}
    assert ALERTS["PgdtPublisherPageUnread"]["expr"] == "max by (inventory, utility, status) (pgdt_release_unread) == 1"
    # #2019: a dbt test that warned is a ticket about its DAG, one issue per DAG listing its tests
    assert ALERTS["PgdtDbtTestWarned"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "{{ $labels.dag_id }}"}
    assert ALERTS["PgdtDbtTestWarned"]["expr"] == "max by (dag_id, test) (pgdt_dbt_test_warned) == 1"
    # #1892: a DAG Airflow's API lists otherwise than git declares (missing, extra or paused) is an incident about that DAG, one issue per DAG
    assert ALERTS["PgdtAirflowDagDrift"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "{{ $labels.dag_id }}"}
    assert ALERTS["PgdtAirflowDagDrift"]["expr"] == 'max by (dag_id, state) (pgdt_airflow_dag_drift{state!="no_lineage"}) == 1'
    # #1960: a DAG run that left no Marquez run is the lineage service's incident, one issue per DAG, and not a DAG drift
    assert ALERTS["PgdtLineageNotReceived"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "lineage"}
    assert ALERTS["PgdtLineageNotReceived"]["expr"] == 'max by (dag_id) (pgdt_airflow_dag_drift{state="no_lineage"}) == 1'
    # #2061: a migration target whose Flyway history is not the release's is a ticket about that target, one issue per target and state
    assert ALERTS["PgdtMigrationDrift"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "{{ $labels.target }}"}
    assert ALERTS["PgdtMigrationDrift"]["expr"] == "max by (target, state) (pgdt_migration_drift) == 1"
    assert "never a hand edit of flyway_schema_history" in ALERTS["PgdtMigrationDrift"]["annotations"]["summary"]
    # #2112: an Airflow pool otherwise than git declares is Airflow's own ticket, one issue per pool and state, in the DAG drift's group
    assert ALERTS["PgdtAirflowPoolDrift"]["labels"] == {"severity": "ticket", "team": "data-platform", "service": "airflow"}
    assert ALERTS["PgdtAirflowPoolDrift"]["expr"] == "max by (pool, state) (pgdt_airflow_pool_drift) == 1"
    assert ALERTS["PgdtAirflowPoolDrift"]["annotations"]["runbook_url"] == RUNBOOK_BASE + "pgdtairflowpooldrift"
    assert "never a hand edit of the pool" in ALERTS["PgdtAirflowPoolDrift"]["annotations"]["summary"]
    group = next(g["rules"] for g in RULES["groups"] if g["name"] == "pgdt-airflow")
    assert {"PgdtAirflowDagDrift", "PgdtAirflowPoolDrift"} <= {r.get("alert") for r in group}


BURN_ROWS = {"FastBurn": {(14.4, "1h", "5m"), (6.0, "6h", "30m")}, "SlowBurn": {(1.0, "3d", "6h")}}   # SRE Workbook, "Alerting on SLOs"
BUDGETS = {"pgdt:http_server_errors": 0.01, "pgdt:http_server_requests_slow": 0.05}              # RUNBOOK "Service levels", objectives 1 and 2
SECONDS = {"m": 60, "h": 3600, "d": 86400}


def test_every_members_api_alert_is_a_multi_window_burn_rate_alert_on_its_objectives_budget():
    """#1920: each alert of pgdt-slo-members is the Workbook's fast burn (two rows, a page) or slow burn (one row, a ticket) on objective
    1's or 2's budget, read from its expression: each row a (factor, long, short) whose two windows compare the same bad-request ratio
    against factor * budget, with at least 20 requests in the long window. A factor, a window or a budget changed fails here."""
    [group] = [g for g in RULES["groups"] if g["name"] == "pgdt-slo-members"]
    alerts = [r for r in group["rules"] if "alert" in r]
    assert sorted(r["alert"] for r in alerts) == sorted(f"PgdtMembersApi{o}Budget{s}" for o in ("Error", "Latency") for s in BURN_ROWS)
    term = re.compile(r'(pgdt:[\w]+):ratio_rate(\w+)\{deployment_environment_name="production"\} > \(([\d.]+) \* ([\d.]+)\)')
    for rule in alerts:
        speed = "FastBurn" if rule["alert"].endswith("FastBurn") else "SlowBurn"
        assert rule["labels"]["severity"] == ("page" if speed == "FastBurn" else "ticket"), rule["alert"]
        series = "pgdt:http_server_errors" if "ApiError" in rule["alert"] else "pgdt:http_server_requests_slow"
        rows = set()
        for row in re.split(r"(?m)^\s*or\s*$", rule["expr"]):
            found = term.findall(row)
            assert len(found) == 2 and {(s, f, b) for s, _, f, b in found} == {(series, found[0][2], str(BUDGETS[series]))}, (rule["alert"], row)
            long, short = sorted((w for _, w, _, _ in found), key=lambda w: int(w[:-1]) * SECONDS[w[-1]], reverse=True)
            assert re.findall(r"pgdt:http_server_requests:increase(\w+)\{[^}]*\} >= 20", row) == [long], (rule["alert"], row)
            rows.add((float(found[0][2]), long, short))
        assert rows == BURN_ROWS[speed], rule["alert"]


RUNBOOK_BASE = "https://github.com/Zetrach-Solution/power-demand-digital-twin/blob/main/docs/runbook/alerts.md#"
ALERT_PAGE = REPO / "docs" / "runbook" / "alerts.md"
PARTS = ["Meaning", "Impact", "Diagnosis", "Mitigation"]


def test_every_alert_names_its_own_section_of_the_alert_runbook():
    """#1777, the kube-prometheus runbook_url convention: a static link per alert, to the section of docs/runbook/alerts.md GitHub anchors
    by its name lower-cased; the page has one section per alert, in rules.yaml's order, none for a name that is no alert, and each section
    the four parts Meaning, Impact, Diagnosis and Mitigation."""
    for name, rule in ALERTS.items():
        assert set(rule["annotations"]) == {"summary", "runbook_url"}, name
        assert rule["annotations"]["runbook_url"] == RUNBOOK_BASE + name.lower(), name
    sections = re.split(r"(?m)^## ", ALERT_PAGE.read_text(encoding="utf-8"))[1:]
    names = [s.split("\n", 1)[0].strip() for s in sections]
    assert names == list(ALERTS)
    for name, section in zip(names, sections, strict=True):
        assert re.findall(r"(?m)^### (.+)$", section) == PARTS, name


PROMTOOL_FILES = ("rules.test.yaml", "rules.burn-rate.test.yaml", "rules.airflow.test.yaml")
PROMTOOL_TESTS = {name: yaml.safe_load((OBS / name).read_text(encoding="utf-8")) for name in PROMTOOL_FILES}
TEST_GROUPS = [g for tests in PROMTOOL_TESTS.values() for g in tests["tests"]]


def _name_matchers(expr):
    """The matchers on the label `name` of an expression's hc_check_up selectors, as predicates of a check's name."""
    tests = {"=": lambda v, n: n == v, "!=": lambda v, n: n != v,
             "=~": lambda v, n: re.fullmatch(v, n) is not None, "!~": lambda v, n: re.fullmatch(v, n) is None}
    return [lambda n, op=op, v=v: tests[op](v, n) for op, v in re.findall(r'\bname(=~|!~|!=|=)"([^"]*)"', expr)]


def _matches(alert, check_name):
    return all(m(check_name) for m in _name_matchers(ALERTS[alert]["expr"]))


def test_every_healthchecks_check_but_the_alerting_paths_dead_man_opens_an_issue_when_down_and_none_twice():
    """#1204: every check of local.checks in infra/terraform/healthchecks/main.tf, read through the one reader of that file
    (check_result.healthchecks_checks, which dag_states sends from), is matched by exactly one Down rule, and by the Gone rule; pgdt-alerting-svc
    alone by none, named in the group's comment with its reason. The ticket rule excludes by name, so a check held on the account by hand, or
    one declared later, is matched without being listed. #2186: Gone is the checks git declares unless those Healthchecks holds."""
    names = {name for name, *_ in check_result.healthchecks_checks().values()}
    gone = ALERTS["PgdtCheckGone"]["expr"]
    assert 'group by (name) (pgdt_healthchecks_declared{name!="pgdt-alerting-svc"})' in gone
    assert 'unless on (name) hc_check_up{job="healthchecks"}' in gone and "last_over_time" not in gone
    assert "pgdt-alerting-svc" in names and "pgdt-warehouse-pitr-check-svc" in names
    for name in sorted(names):
        down = [a for a in ("PgdtCheckDown", "PgdtPitrCheckDown") if _matches(a, name)]
        if name == "pgdt-alerting-svc":
            assert down == [] and not _matches("PgdtCheckGone", name), name
        else:
            assert len(down) == 1 and _matches("PgdtCheckGone", name), (name, down)
    assert ALERTS["PgdtPitrCheckDown"]["labels"]["severity"] == "page" and _matches("PgdtPitrCheckDown", "pgdt-warehouse-pitr-check-svc")
    assert _matches("PgdtCheckDown", "pgdt-a-check-not-yet-declared") and _matches("PgdtCheckGone", "pgdt-a-check-not-yet-declared")
    assert _name_matchers(ALERTS["PgdtChecksUnseen"]["expr"]) == []                                 # any check at all
    text = (OBS / "rules.yaml").read_text(encoding="utf-8")
    assert "Excluded: pgdt-alerting-svc alone, the dead-man of this same path (PgdtWatchdog)" in text


def test_alertmanager_routes_every_severity_to_the_issue_receiver_and_has_no_silent_default():
    route = ALERTMANAGER["route"]
    receivers = {r["name"]: r for r in ALERTMANAGER["receivers"]}
    assert set(receivers) == {"github-issues", "healthchecks-deadman"}                               # no receiver that drops an alert
    assert receivers["github-issues"]["webhook_configs"] == [{"url": "http://pgdt-alert-github:9393/v1/receiver", "send_resolved": True}]
    assert route["group_by"] == ["alertname", "service"]                                             # the receivers each reaches: amtool's
    by_matcher = {tuple(child["matchers"]): child for child in route["routes"]}
    assert set(SEVERITY.values()) == {"page", "ticket", "deadman"}
    assert by_matcher[('severity="page"',)]["repeat_interval"] == "1h" and by_matcher[('severity="page"',)]["group_wait"] == "30s"
    assert by_matcher[('severity="ticket"',)]["repeat_interval"] == "24h" and by_matcher[('severity="ticket"',)]["group_wait"] == "5m"


def test_the_watchdog_alone_reaches_healthchecks_as_a_repeated_success_ping_and_never_as_resolved():
    """#1117, the kube-prometheus Watchdog pattern: the dead-man of the alerting path is an alert that always fires, delivered by Alertmanager
    to the Healthchecks check alerting-svc, so each ping has passed rule evaluation, the store's sending, routing and a webhook delivery.
    A resolved notification would be a success ping from a store that has stopped sending, so none is sent."""
    assert [n for n, s in SEVERITY.items() if s == "deadman"] == ["PgdtWatchdog"] and ALERTS["PgdtWatchdog"]["expr"] == "vector(1)"
    assert "for" not in ALERTS["PgdtWatchdog"]
    route = ALERTMANAGER["route"]["routes"][0]                                                       # first; its receiver is amtool's
    assert route["matchers"] == ['severity="deadman"']
    assert route["group_wait"] == "0s" and route["group_interval"] == "1m" and route["repeat_interval"] == "5m"
    [receiver] = [r for r in ALERTMANAGER["receivers"] if r["name"] == "healthchecks-deadman"]
    assert receiver["webhook_configs"] == [{"url_file": "/etc/alertmanager/healthchecks/alerting-svc.url", "send_resolved": False}]
    router = _exec_start("pgdt-alertmanager.service")
    assert '--volume "$$hc":/etc/alertmanager/healthchecks:ro' in router and 'hc="$$(pgdt_setting PGDT_HEALTHCHECKS_DIR)"' in router
    assert '[ ! -d "$$hc" ]' in router and "PGDT_HEALTHCHECKS_DIR" in ht.host_setting_names()
    assert not list((REPO / "conf" / "deploy" / "systemd").glob("*/pgdt-alerting-deadman.*"))       # the curl timer it replaced (#1117)
    assert "Alertmanager" in DECLARED["pending_checks"]["alerting-svc"]


def test_a_failing_issue_receiver_withholds_the_watchdog_and_no_route_matches_an_alert_by_name():
    """#1619, kube-prometheus's AlertmanagerFailedToSendAlerts: while webhook deliveries fail, one inhibit rule withholds the deadman
    severity alone, so Healthchecks e-mails through a channel the broken receiver is not on; the alert itself is routed by its severity."""
    [inhibit] = [r for r in ALERTMANAGER["inhibit_rules"] if r["target_matchers"] == ['severity="deadman"']]
    assert inhibit == {"source_matchers": ['alertname="PgdtAlertDeliveryFailing"'], "target_matchers": ['severity="deadman"']}
    source = ALERTS["PgdtAlertDeliveryFailing"]                                     # the source is an alert of rules.yaml
    assert 'alertmanager_notifications_failed_total{job="alertmanager", integration="webhook"}' in source["expr"]
    assert "receiver" not in source["expr"]                                         # the pinned image may not export that label
    assert source["for"] == "5m" and source["keep_firing_for"] == "15m"
    assert "pgdt-alert-github" in source["annotations"]["summary"] and "TOKEN_FILE" in source["annotations"]["summary"]
    assert [n for n, s in SEVERITY.items() if s == "deadman"] == ["PgdtWatchdog"]   # the target is the dead-man alone
    assert not any("alertname" in m for r in ALERTMANAGER["route"]["routes"] for m in r["matchers"])


def test_one_outage_of_the_members_api_pages_once_the_fast_burn_and_the_site_probe_withholding_the_rest():
    """#2096, Alertmanager's inhibition on the SRE Workbook's multi-window burn-rate alerts: a fast burn withholds its own slow burn of the
    same API and environment, and the site or API probe down withholds all four burn alerts (the sign-in probe does not: a Keycloak outage
    does not explain the API's errors); an expired certificate withholds its own expiring-soon ticket (#2153). Pinned here as files:
    amtool has no offline test of inhibition, only of routes."""
    burns = "PgdtMembersApi(Error|Latency)Budget(Fast|Slow)Burn"
    assert ALERTMANAGER["inhibit_rules"][1:] == [
        {"source_matchers": [f'alertname="PgdtMembersApi{o}BudgetFastBurn"'], "target_matchers": [f'alertname="PgdtMembersApi{o}BudgetSlowBurn"'],
         "equal": ["service", "deployment_environment_name"]} for o in ("Error", "Latency")] + [
        {"source_matchers": ['alertname="PgdtMembersSiteDown"', 'probe=~"members-site|members-api"'],
         "target_matchers": [f'alertname=~"{burns}"']},
        {"source_matchers": ['alertname="PgdtMembersCertificateExpired"'],
         "target_matchers": ['alertname="PgdtMembersCertificateExpiringSoon"'], "equal": ["instance"]}]
    probes = {g["labels"]["probe"] for g in yaml.safe_load((OBS / "blackbox.targets.template.yml").read_text(encoding="utf-8"))}
    for rule in ALERTMANAGER["inhibit_rules"]:
        for side in ("source_matchers", "target_matchers"):
            for label, op, value in (re.fullmatch(r'(\w+)(=~|=)"([^"]*)"', m).groups() for m in rule[side]):
                if label == "alertname":                                                     # every name an alert of rules.yaml
                    named = {n for n in ALERTS if (re.fullmatch(value, n) if op == "=~" else n == value)}
                    assert named, (side, value)
                    if side == "source_matchers":
                        assert {SEVERITY[n] for n in named} == {"page"}, value             # only a page withholds
                elif label == "probe":
                    assert set(value.split("|")) < probes and "members-login" not in value, value
    assert {n for n in ALERTS if re.fullmatch(burns, n)} == {f"PgdtMembersApi{o}Budget{s}" for o in ("Error", "Latency") for s in BURN_ROWS}


def test_the_issue_title_names_the_severity_the_alert_and_the_service_on_one_line():
    """The receiver finds an open issue by its title, so the title is the group's key: group_by's two labels, and no newline."""
    text = (OBS / "github-issue-title.tmpl").read_text(encoding="utf-8")
    assert text.startswith("[{{ .Data.CommonLabels.severity }}] {{ .Data.GroupLabels.alertname }} on {{ .Data.GroupLabels.service }}{{- ")
    assert text.endswith("-}}\n") and text.count("\n") == 1                                          # the trim drops the final newline


def test_the_store_unit_listens_on_the_loopback_with_its_otlp_receiver_retention_and_login():
    run = _exec_start("pgdt-prometheus.service")
    flags = [w for w in shlex.split(run)[-1].split() if w.startswith("--")]
    for flag in ("--web.listen-address=127.0.0.1:19090", "--web.enable-otlp-receiver", "--storage.tsdb.retention.time=35d",
                 "--storage.tsdb.retention.size=10GB", "--storage.tsdb.path=%h/pgdt/prometheus", '--web.config.file="$$web"'):
        assert flag in flags, flag
    assert "PGDT_PROMETHEUS_WEB_CONFIG" in ht.host_setting_names() and '"$$(pgdt_setting PGDT_PROMETHEUS_WEB_CONFIG)"' in run
    assert run.split("exec ", 1)[1].startswith("%h/.local/lib/pgdt/prometheus/prometheus ")
    pre = next(v for k, v in _service("pgdt-prometheus.service") if k == "ExecStartPre")
    assert "names no file" in pre and "exit 1" in pre                                               # never without its login
    for name in ("prometheus.yml", "rules.yaml"):
        assert f'ln -sfn %h/pgdt/repo/conf/observability/{name} "$$dir/{name}"' in pre, name


def test_the_gateway_listens_only_on_a_unix_socket_and_its_own_telemetry_on_the_loopback():
    assert set(GATEWAY["receivers"]) == {"otlp", "hostmetrics"}
    protocols = GATEWAY["receivers"]["otlp"]["protocols"]
    assert protocols == {"grpc": {"transport": "unix", "endpoint": "${env:XDG_RUNTIME_DIR}/pgdt-otel/otlp.sock"}}
    host = GATEWAY["receivers"]["hostmetrics"]
    assert host["collection_interval"] == "60s" and set(host["scrapers"]) == {"cpu", "memory", "filesystem", "load", "network"}
    assert "process" not in host["scrapers"] and "processes" not in host["scrapers"]
    assert GATEWAY["exporters"] == {"otlphttp/prometheus": {"endpoint": "http://127.0.0.1:19090/api/v1/otlp",
                                                            "auth": {"authenticator": "basicauth/prometheus"}}}
    assert set(GATEWAY["extensions"]) == set(GATEWAY["service"]["extensions"]) == {"basicauth/prometheus"}   # a client only: no listener
    assert set(GATEWAY["extensions"]["basicauth/prometheus"]) == {"client_auth"}
    assert GATEWAY["extensions"]["basicauth/prometheus"]["client_auth"]["password"] == "${env:PGDT_PROMETHEUS_PASSWORD}"
    readers = GATEWAY["service"]["telemetry"]["metrics"]["readers"]
    assert [r["pull"]["exporter"]["prometheus"] for r in readers] == [{"host": "127.0.0.1", "port": 18888}]
    endpoints = re.findall(r"(?m)^\s*(?:endpoint|host):\s*(\S+)", (OBS / "otelcol-gateway.yaml").read_text(encoding="utf-8"))
    assert all(e.startswith(("127.0.0.1", "http://127.0.0.1:", "${env:XDG_RUNTIME_DIR}/")) for e in endpoints), endpoints


@pytest.mark.parametrize("config", [GATEWAY, AGENT], ids=["gateway", "agent"])
def test_the_allowlist_keeps_exactly_the_six_attributes_on_the_pipeline_that_receives_otlp(config):
    """Decision 0058 point 4: the allowlist is applied in each account, the agent's before anything leaves pgdt-prd or pgdt-stg, the gateway's again."""
    processors = config["processors"]
    assert {"memory_limiter", "batch", "transform/allowlist"} == set(processors)
    kept = set()
    for block in processors["transform/allowlist"]["metric_statements"]:
        for statement in block["statements"]:
            m = re.fullmatch(r"keep_keys\(attributes, \[(.*)\]\)", statement)
            assert m, statement
            kept |= set(re.findall(r'"([^"]+)"', m.group(1)))
    assert kept == SIX == telemetry.RESOURCE_ATTRIBUTES | telemetry.METRIC_ATTRIBUTES                 # the SDK's own allowlist, the same six
    assert processors["transform/allowlist"] == GATEWAY["processors"]["transform/allowlist"]          # one allowlist, written twice
    if config is AGENT:
        assert AGENT["service"]["pipelines"] == {"metrics": {"receivers": ["otlp"], "processors": ["memory_limiter", "transform/allowlist", "batch"],
                                                             "exporters": ["otlp/gateway"]}}
        return
    pipelines = GATEWAY["service"]["pipelines"]
    otlp = [p for p in pipelines.values() if "otlp" in p["receivers"]]
    assert len(otlp) == 1 and otlp[0]["processors"] == ["memory_limiter", "transform/allowlist", "batch"]
    for p in pipelines.values():
        assert p["processors"][0] == "memory_limiter" and p["processors"][-1] == "batch" and p["exporters"] == ["otlphttp/prometheus"]


def test_promtools_unit_tests_name_every_alert_and_every_recorded_series():
    """rules.test.yaml, rules.burn-rate.test.yaml and rules.airflow.test.yaml are promtool's (`promtool test rules`); a rule none names is a
    rule nothing tests. The burn-rate and Airflow files evaluate every 5 minutes (#1923, #1932: their cases span a day or more, and every
    minute overran the run's timeout in CI); none of their alerts has a `for`, and every eval_time is on that step."""
    assert {name: tests["rule_files"] for name, tests in PROMTOOL_TESTS.items()} == dict.fromkeys(PROMTOOL_TESTS, ["rules.yaml"])
    assert [tests["evaluation_interval"] for tests in PROMTOOL_TESTS.values()] == ["1m", "5m", "5m"]
    coarse = [g for name in ("rules.burn-rate.test.yaml", "rules.airflow.test.yaml") for g in PROMTOOL_TESTS[name]["tests"]]
    for t in (t for g in coarse for t in g.get("alert_rule_test", [])):
        assert "for" not in ALERTS[t["alertname"]], t["alertname"]
    for t in (t for g in coarse for t in g.get("alert_rule_test", []) + g.get("promql_expr_test", [])):
        value, unit = re.fullmatch(r"(\d+)([mh])", t["eval_time"]).groups()
        assert int(value) * SECONDS[unit] % 300 == 0, t
    named = {t["alertname"] for g in TEST_GROUPS for t in g.get("alert_rule_test", [])}
    exprs = " ".join(t["expr"] for g in TEST_GROUPS for t in g.get("promql_expr_test", []))
    assert named == set(ALERTS)
    for rule in (r for g in RULES["groups"] for r in g["rules"] if "record" in r):
        assert re.search(rf"(?<![\w:]){re.escape(rule['record'])}(?![\w:])", exprs), rule["record"]


def test_the_units_are_written_disabled_with_a_memory_limit_and_no_docker():
    assert list(DECLARED[ht.SVC_HOST_SERVICES]["metrics store"]["units"]) == ["pgdt-prometheus.service"]
    assert list(DECLARED[ht.SVC_HOST_SERVICES]["gateway collector"]["units"]) == ["pgdt-otelcol.service"]
    assert list(DECLARED[ht.SVC_HOST_SERVICES]["diagnosis surface"]["units"]) == ["pgdt-grafana.service"]
    limits = {unit: dict(_service(unit))["MemoryMax"] for unit in UNITS}
    assert limits == {"pgdt-prometheus.service": "1G", "pgdt-otelcol.service": "256M", "pgdt-grafana.service": "512M"}
    for unit in UNITS:
        text = SVC_UNITS[unit]
        assert "docker" not in text.lower() and not ht.PLACEHOLDER.search(text) and "0.0.0.0" not in text, unit
        assert ("Restart", "on-failure") in _service(unit) and "WantedBy=default.target" in text, unit
    collector = _service("pgdt-otelcol.service")
    pre = [v for k, v in collector if k == "ExecStartPre"]
    assert pre[:4] == ["/bin/mkdir -p %t/pgdt-otel", "/usr/bin/setfacl --remove-all --remove-default %t/pgdt-otel",
                       "/bin/chmod 0700 %t/pgdt-otel", "/bin/rm -f %t/pgdt-otel/otlp.sock"]       # private again, whatever an earlier start opened
    assert len(pre) == 5 and '$$(pgdt_setting PGDT_OTEL_AGENT_ACCOUNTS)' in pre[4] and "PGDT_OTEL_AGENT_ACCOUNTS" in ht.host_setting_names()
    assert ("UMask", "0007") in collector                                                            # the socket's mask keeps the ACL's write
    run = _exec_start("pgdt-otelcol.service")
    assert run.split("exec ", 1)[1] == ("%h/.local/lib/pgdt/otelcol-contrib/otelcol-contrib "
                                        "--config=%h/pgdt/repo/conf/observability/otelcol-gateway.yaml'")
    assert "export PGDT_PROMETHEUS_PASSWORD XDG_RUNTIME_DIR=%t;" in run


def test_the_alert_containers_publish_only_the_routers_loopback_port_and_read_their_secrets_from_files():
    """Decision 0076: the receiver on the Docker network pgdt-alerts alone, the router on 127.0.0.1:19093 behind the store's login with its
    gossip listener off; the token and the images are host settings, the token mounted read-only and never on a command line."""
    services = DECLARED[ht.SVC_HOST_SERVICES]
    assert list(services["incident issue receiver"]["units"]) == ["pgdt-alert-github.service"]
    assert list(services["alert router"]["units"]) == ["pgdt-alertmanager.service"]
    receiver, router = _exec_start("pgdt-alert-github.service"), _exec_start("pgdt-alertmanager.service")
    for run in (receiver, router):
        assert "--network pgdt-alerts" in run and "--pull never" in run and "exit 1" in run
    assert "--publish" not in receiver
    assert re.findall(r"--publish (\S+)", router) == ["127.0.0.1:19093:9093"]
    for name in ("PGDT_ALERT_GITHUB_IMAGE", "PGDT_ALERT_GITHUB_TOKEN_FILE", "PGDT_ALERTMANAGER_IMAGE"):
        assert name in ht.host_setting_names() and f'"$$(pgdt_setting {name})"' in receiver + router, name
    assert '--volume "$$token":/run/secrets/github-token:ro' in receiver and "-authtoken-file=/run/secrets/github-token" in receiver
    assert "-alertlabel=incident/alert" in receiver and "-enable-auto-close" in receiver
    assert ("--volume %h/pgdt/repo/conf/observability/github-issue-title.tmpl:/etc/alert-github/title.tmpl:ro" in receiver
            and "-title-template-file=/etc/alert-github/title.tmpl" in receiver)                     # the title is the group's key
    assert '--volume "$$web":/etc/alertmanager/web-config.yml:ro' in router and "--web.config.file=/etc/alertmanager/web-config.yml" in router
    assert "%h/pgdt/repo/conf/observability/alertmanager.yml:/etc/alertmanager/alertmanager.yml:ro" in router
    assert router.endswith("--cluster.listen-address='")                                           # empty: no gossip listener
    for unit in ("pgdt-alert-github.service", "pgdt-alertmanager.service"):
        assert dict(_service(unit))["MemoryMax"] == "128M" and ("Restart", "on-failure") in _service(unit), unit


def test_the_probe_exporter_publishes_only_its_loopback_port_behind_the_stores_login_from_a_pinned_image():
    """#1117: the blackbox exporter, the image a host setting pins by digest, on 127.0.0.1:19115, the store's web config mounted read-only as
    its own; no capability, written disabled with a memory limit."""
    assert list(DECLARED[ht.SVC_HOST_SERVICES]["probe exporter"]["units"]) == ["pgdt-blackbox.service"]
    run = _exec_start("pgdt-blackbox.service")
    assert "--pull never" in run and "exit 1" in run and "--cap-drop ALL" in run
    assert re.findall(r"--publish (\S+)", run) == ["127.0.0.1:19115:9115"] and "--network" not in run
    assert "PGDT_BLACKBOX_IMAGE" in ht.host_setting_names() and '"$$(pgdt_setting PGDT_BLACKBOX_IMAGE)"' in run
    assert '--volume "$$web":/etc/blackbox_exporter/web-config.yml:ro' in run and "--web.config.file=/etc/blackbox_exporter/web-config.yml" in run
    assert "%h/pgdt/repo/conf/observability/blackbox.yml:/etc/blackbox_exporter/config.yml:ro" in run
    assert dict(_service("pgdt-blackbox.service"))["MemoryMax"] == "64M" and ("Restart", "on-failure") in _service("pgdt-blackbox.service")


def test_the_airflow_exporter_publishes_only_its_two_loopback_ports_behind_the_stores_login_and_its_mapping_drops_the_rest():
    """#1349: statsd_exporter, the image a host setting pins by digest, StatsD on 127.0.0.1:19125/udp (TCP off) and its metrics on 127.0.0.1:19102
    behind the store's web config; no capability. The mapping keeps a DAG run's duration by outcome, the heartbeat and (#1668) the dag processor's
    two gauges with no label, the import errors and the DAG bag's size, and drops all else last."""
    assert list(DECLARED[ht.SVC_HOST_SERVICES]["Airflow metrics exporter"]["units"]) == ["pgdt-statsd-exporter.service"]
    run = _exec_start("pgdt-statsd-exporter.service")
    assert "--pull never" in run and "--cap-drop ALL" in run and "--security-opt no-new-privileges" in run and "--network" not in run
    assert re.findall(r"--publish (\S+)", run) == ["127.0.0.1:19102:9102", "127.0.0.1:19125:9125/udp"]
    assert "--statsd.listen-udp=:9125" in run and re.search(r"--statsd\.listen-tcp= ", run)
    assert "PGDT_STATSD_EXPORTER_IMAGE" in ht.host_setting_names() and '"$$(pgdt_setting PGDT_STATSD_EXPORTER_IMAGE)"' in run
    assert '--volume "$$web":/etc/statsd_exporter/web-config.yml:ro' in run and "--web.config.file=/etc/statsd_exporter/web-config.yml" in run
    assert "map=%h/pgdt/repo/conf/observability/statsd-mapping.yml;" in run and "--statsd.mapping-config=/etc/statsd_exporter/mapping.yml" in run
    assert run.count("exit 1;") == 3                                                                 # the mapping, the web config and the image, each named
    service = dict(_service("pgdt-statsd-exporter.service"))
    assert service["MemoryMax"] == "64M" and service["Restart"] == "on-failure"
    mapping = yaml.safe_load((OBS / "statsd-mapping.yml").read_text(encoding="utf-8"))
    rules = mapping["mappings"]
    assert [(m["match"], m["name"]) for m in rules[:2]] == [("airflow.dagrun.duration.*.*", "airflow_dagrun_duration_seconds"),
                                                            ("airflow.scheduler_heartbeat", "airflow_scheduler_heartbeat_total")]
    assert rules[0]["labels"] == {"status": "$1", "dag_id": "$2"} and rules[0]["observer_type"] == "histogram"
    assert rules[0]["histogram_options"]["buckets"] == [60, 300, 900, 1800, 3600, 7200, 14400, 28800]
    assert rules[2:4] == [{"match": "airflow.dag_processing.import_errors", "name": "airflow_dag_processing_import_errors"},
                          {"match": "airflow.dagbag_size", "name": "airflow_dagbag_size"}]
    # #1816: one stale partition of dbt source freshness, a glob above the drop rule, dropped a day after its last nightly send
    assert rules[4] == {"match": "pgdt.source_stale.*.*.*.*", "name": "pgdt_source_stale", "ttl": "26h",
                        "labels": {"source": "$1.$2", "utility": "$3", "period": "$4"}}
    # #1885: one publisher page or held folder the release watcher could not read, above the drop rule, dropped a day after its last send
    assert rules[5] == {"match": "pgdt.release_unread.*.*.*", "name": "pgdt_release_unread", "ttl": "26h",
                        "labels": {"inventory": "$1", "utility": "$2", "status": "$3"}}
    # #1892: one DAG that differs from git, by state and dag_id, above the drop rule, dropped a day after its last send
    assert rules[6] == {"match": "pgdt.airflow_dag_drift.*.*", "name": "pgdt_airflow_dag_drift", "ttl": "26h",
                        "labels": {"state": "$1", "dag_id": "$2"}}
    # #2019: one dbt test that warned, by DAG and test, above the drop rule, dropped a day after its last send
    assert rules[7] == {"match": "pgdt.dbt_test_warned.*.*", "name": "pgdt_dbt_test_warned", "ttl": "26h",
                        "labels": {"dag_id": "$1", "test": "$2"}}
    # #2061: one migration target and Flyway state that drifted, above the drop rule, dropped a day after its last send
    assert rules[8] == {"match": "pgdt.migration_drift.*.*", "name": "pgdt_migration_drift", "ttl": "26h",
                        "labels": {"target": "$1", "state": "$2"}}
    # #2112: one Airflow pool that differs from git, by state and pool, above the drop rule, dropped a day after its last send
    assert rules[9] == {"match": "pgdt.airflow_pool_drift.*.*", "name": "pgdt_airflow_pool_drift", "ttl": "26h",
                        "labels": {"state": "$1", "pool": "$2"}}
    # #2186: one Healthchecks check git declares, by name, above the drop rule, dropped a day after its last send
    assert rules[10] == {"match": "pgdt.healthchecks_declared.*", "name": "pgdt_healthchecks_declared", "ttl": "26h",
                         "labels": {"name": "$1"}}
    assert rules[-1] == {"match": ".", "match_type": "regex", "action": "drop", "name": "dropped"} and len(rules) == 12
    env = (REPO / "orchestration" / "wsl" / "airflow_env.sh").read_text(encoding="utf-8")
    for name, value in (("STATSD_ON", "True"), ("STATSD_HOST", "127.0.0.1"), ("STATSD_PORT", "19125"), ("STATSD_PREFIX", "airflow")):
        assert f'export AIRFLOW__METRICS__{name}="${{AIRFLOW__METRICS__{name}:-{value}}}"' in env, name
    assert '"apache-airflow[postgres,statsd]==${AIRFLOW_VERSION}"' in (REPO / "orchestration" / "wsl" / "install_airflow.sh").read_text(encoding="utf-8")


def test_the_expected_dags_are_the_daily_ones_each_with_a_window_of_a_day_and_its_task_limits(monkeypatch):
    """#1349: the dag_ids of pgdt:airflow_dag_success_window:seconds are the DAGs whose schedule check_result reads as daily, plus the loader DAGs
    (their schedule is pgdt_loaders.CLOCK, passed through dag_kwargs); each window is 24 hours plus the sum of the DAG's task limits, rounded up
    to the hour, as the DAG files build their tasks. #1847: every other DAG is triggered and carries pgdt:airflow_dag_triggered:info."""
    from test_dag_files import _load_dag_files

    from dt.publish import check_result as cr

    windows = {r["labels"]["dag_id"]: int(re.fullmatch(r"vector\((\d+)\)", r["expr"]).group(1))
               for g in RULES["groups"] for r in g["rules"] if r.get("record") == "pgdt:airflow_dag_success_window:seconds"}
    daily = {d["dag_id"] for d in cr.read_dags().values() if cr.cron_every(d["schedule"]) == "P1D"}
    tasks, _ = _load_dag_files(monkeypatch)
    import pgdt_loaders
    loaders = {f.dag_id for f in pgdt_loaders.FAMILIES.values()}
    sdk = sys.modules["airflow.sdk"]                                                                 # the stand-in _load_dag_files installed
    clocks = {f.dag_id: (s.timetable.cron if f.on_release else s)                                    # a family on_release keeps CLOCK beside its asset (#1408)
              for f in pgdt_loaders.FAMILIES.values() for s in [pgdt_loaders.dag_kwargs(f, "", sdk)["schedule"]]}
    assert clocks == dict.fromkeys(loaders, pgdt_loaders.CLOCK)
    assert cr.cron_every(pgdt_loaders.CLOCK) == "P1D" and len(loaders) == 17
    assert daily == {"pgdt_check_results", "pgdt_verify", "pgdt_pipeline", "pgdt_release_check", "pgdt_partition_maintenance", "pgdt_record_retention"}
    assert set(windows) == daily | loaders and len(windows) == 23
    limits: dict = {}
    for name, task in tasks.items():
        dag_id = name.split(".", 1)[0]
        limits[dag_id] = limits.get(dag_id, 0) + task.kw["execution_timeout"].total_seconds()
    for dag_id, window in windows.items():
        assert window == 86400 + -(-limits[dag_id] // 3600) * 3600, (dag_id, window, limits[dag_id])
        assert window <= 2 * 86400, dag_id                                                           # the stale rule's heartbeat look-back, [2d:5m]
    assert windows["pgdt_verify"] == 28 * 3600 and windows["pgdt_check_results"] == 25 * 3600
    # #1668: the declared DAG count is git's, one DAG per file of orchestration/dags/; a DAG file added without it fails here
    from test_dag_files import DAGS
    (declared,) = [int(re.fullmatch(r"vector\((\d+)\)", r["expr"]).group(1))
                   for g in RULES["groups"] for r in g["rules"] if r.get("record") == "pgdt:airflow_dags_declared:count"]
    assert declared == len({name.split(".", 1)[0] for name in tasks}) == len(DAGS)
    # #1847: the triggered set (schedule None or an asset expression) carries pgdt:airflow_dag_triggered:info; with the windows it is every DAG file
    triggered = {d["dag_id"] for d in cr.read_dags().values() if d["schedule_kind"] in {"none", "asset"}}
    info = {r["labels"]["dag_id"] for g in RULES["groups"] for r in g["rules"]
            if r.get("record") == "pgdt:airflow_dag_triggered:info" and r["expr"] == "vector(1)"}
    assert triggered == info == {"estimate_run", "pgdt_dbt", "scenario_run"}
    assert not triggered & set(windows) and len(triggered | set(windows)) == len(DAGS)


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the unit's shell line runs on a POSIX host")
def test_the_collector_shell_reads_the_password_into_its_environment_and_refuses_without_it(tmp_path):
    """What the collector unit's ExecStart runs, once systemd has made `$$` a `$` and %h and %t paths: the password reaches the collector's
    environment, never its arguments, and with no client.password beside the web config the start stops before the collector runs."""
    home, run = tmp_path / "home", tmp_path / "run"
    binary = home / ".local" / "lib" / "pgdt" / "otelcol-contrib" / "otelcol-contrib"
    binary.parent.mkdir(parents=True)
    binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$HOME/argv"; env > "$HOME/env"\n', encoding="utf-8")
    binary.chmod(0o755)
    folder = tmp_path / "prometheus-conf"
    folder.mkdir()
    (folder / "web-config.yml").write_text("basic_auth_users: {}\n", encoding="utf-8")
    host_env = tmp_path / "host.env"
    host_env.write_text(f"PGDT_PROMETHEUS_WEB_CONFIG={(folder / 'web-config.yml').as_posix()}\n", encoding="utf-8")
    command = (shlex.split(_exec_start("pgdt-otelcol.service"))[-1].replace("$$", "$")
               .replace("%h", home.as_posix()).replace("%t", run.as_posix()))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PGDT_PROMETHEUS")}
    env.update(HOME=home.as_posix(), PGDT_HOST_ENV=host_env.as_posix())
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
    assert r.returncode == 1 and "no client.password" in r.stderr and not (home / "argv").exists()
    (folder / "client.password").write_text("not-in-argv\n", encoding="utf-8")
    r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "not-in-argv" not in (home / "argv").read_text(encoding="utf-8")
    seen = (home / "env").read_text(encoding="utf-8").splitlines()
    assert "PGDT_PROMETHEUS_PASSWORD=not-in-argv" in seen and f"XDG_RUNTIME_DIR={run.as_posix()}" in seen


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the unit's shell line runs on a POSIX host")
def test_the_gateway_opens_its_socket_folder_to_the_named_accounts_alone_and_stops_when_an_acl_fails(tmp_path):
    """The ACL step of pgdt-otelcol.service, with setfacl replaced by a stub that records its arguments: search on the runtime folder and
    read, write and search (also as the default ACL) on the socket's folder, for each account of PGDT_OTEL_AGENT_ACCOUNTS; none when it is
    empty; and a failed setfacl stops the start."""
    stub = tmp_path / "setfacl"
    stub.write_text('#!/bin/sh\necho "$@" >> "$CALLS"; [ "$2" != "u:refused:x" ]\n', encoding="utf-8")
    stub.chmod(0o755)
    step = [v for k, v in _service("pgdt-otelcol.service") if k == "ExecStartPre"][-1]
    command = shlex.split(step)[-1].replace("$$", "$").replace("%t", "/run/user/1001").replace("/usr/bin/setfacl", stub.as_posix())

    def run(accounts):
        calls = tmp_path / "calls"
        calls.unlink(missing_ok=True)
        env = dict(os.environ, CALLS=calls.as_posix(), PGDT_OTEL_AGENT_ACCOUNTS=accounts, PGDT_HOST_ENV=(tmp_path / "none.env").as_posix())
        r = subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=env, cwd=REPO, timeout=30)
        return r.returncode, calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

    assert run("") == (0, [])
    assert run("pgdt-prd other") == (0, ["--modify u:pgdt-prd:x /run/user/1001",
                                         "--modify u:pgdt-prd:rwx,d:u:pgdt-prd:rwx /run/user/1001/pgdt-otel",
                                         "--modify u:other:x /run/user/1001",
                                         "--modify u:other:rwx,d:u:other:rwx /run/user/1001/pgdt-otel"])
    assert run("refused pgdt-prd") == (1, ["--modify u:refused:x /run/user/1001"])


def test_the_agent_listens_only_on_its_docker_network_and_forwards_to_the_gateways_socket():
    """The agent of pgdt-prd and pgdt-stg: OTLP over HTTP on the container's port, which the unit publishes nowhere; OTLP over gRPC to the gateway's socket
    as the unit mounts its folder; no own telemetry and no extension, so no other listener."""
    assert AGENT["receivers"] == {"otlp": {"protocols": {"http": {"endpoint": "0.0.0.0:4318"}}}}
    assert AGENT["exporters"] == {"otlp/gateway": {"endpoint": "unix:///gateway/otlp.sock", "tls": {"insecure": True}}}
    assert "extensions" not in AGENT and "extensions" not in AGENT["service"]
    assert AGENT["service"]["telemetry"] == {"metrics": {"level": "none"}}
    assert AGENT["processors"]["memory_limiter"]["limit_mib"] < 256                                   # under the container's --memory
    gateway_socket = GATEWAY["receivers"]["otlp"]["protocols"]["grpc"]["endpoint"]
    assert gateway_socket.endswith("/pgdt-otel/otlp.sock")                                          # the folder the agent's unit mounts


# environment: (its account's role, the section of its units, the units' prefix, its Docker network)
AGENTS = {"production": ("prd", ht.PRD_HOST_SERVICES, "pgdt-prd", "pgdt-prd"),
          "staging": ("stg", ht.STG_HOST_SERVICES, "pgdt-stg", "pgdt-stg")}


@pytest.mark.parametrize("environment", AGENTS)
def test_each_environments_agent_unit_joins_only_its_network_and_its_api_sends_to_it(environment):
    """One agent per account that runs the API, on that account's Docker network, and that API exporting to it with its environment."""
    role, section, prefix, network = AGENTS[environment]
    unit = f"{prefix}-otelcol.service"
    assert list(DECLARED[section]["agent collector"]["units"]) == [unit]
    assert unit in ht.user_host_units(DECLARED, role)                                               # written; enabled by hand
    run = _exec_start(unit)
    for name in ("PGDT_OTEL_GATEWAY_DIR", "PGDT_OTELCOL_IMAGE"):
        assert name in ht.host_setting_names() and f'"$$(pgdt_setting {name})"' in run, name
    assert "exit 1" in run and "--pull never" in run and f"--rm --name {prefix}-otelcol " in run
    assert re.findall(r"--network(?:-alias)? (\S+)", run) == [network, "otelcol"]
    assert not re.search(r"--publish|-p |--network host|--privileged", run)
    assert "--user 0:0 " in run and "--memory 256m " in run                                          # the account itself, which the ACL names
    assert "--volume %h/pgdt/repo/conf/observability/otelcol-agent.yaml:/etc/otelcol-contrib/config.yaml:ro " in run
    assert '--volume "$$gateway":/gateway ' in run and run.endswith('"$$image" --config=/etc/otelcol-contrib/config.yaml\'')
    assert ("Restart", "on-failure") in _service(unit)
    api = _exec_start(f"{prefix}-api.service")
    assert re.findall(r"--network(?:-alias)? (\S+)", api) == [network, "api"]                         # where the name otelcol resolves
    env = dict(re.findall(r"--env (OTEL_\w+)=(\S+)", api))
    port = AGENT["receivers"]["otlp"]["protocols"]["http"]["endpoint"].rsplit(":", 1)[1]
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == f"http://otelcol:{port}" and env["OTEL_SERVICE_NAME"] == "pgdt-api"
    resource = dict(pair.split("=", 1) for pair in env["OTEL_RESOURCE_ATTRIBUTES"].split(","))
    assert set(resource) < telemetry.RESOURCE_ATTRIBUTES
    assert resource == {"deployment.environment.name": environment, "pgdt.audience": "members"}


def test_both_environments_share_one_agent_configuration_and_only_their_apis_send():
    """Staging differs from production by its unit's network and name and its API's environment attribute, never by a second agent file."""
    assert sorted(p.name for p in OBS.glob("otelcol-*.yaml")) == ["otelcol-agent.yaml", "otelcol-gateway.yaml"]
    agents = sorted(unit for unit, text in ALL_UNITS.items() if "otelcol-agent.yaml" in text)
    assert agents == ["pgdt-prd-otelcol.service", "pgdt-stg-otelcol.service"]
    prd, stg = (_exec_start(unit) for unit in agents)
    assert prd.replace("pgdt-prd", "pgdt-stg") == stg                                               # the same command, its own network and name
    senders = sorted(unit for unit, text in ALL_UNITS.items() if "OTEL_EXPORTER_OTLP_ENDPOINT" in text)
    assert senders == ["pgdt-prd-api.service", "pgdt-stg-api.service"]


OTELCOL = shutil.which("otelcol-contrib")


@pytest.mark.skipif(OTELCOL is None, reason="otelcol-contrib is not on PATH")
@pytest.mark.parametrize("name", ["otelcol-gateway.yaml", "otelcol-agent.yaml"])
def test_otelcol_validates_both_collector_configurations(name, tmp_path):
    env = dict(os.environ, XDG_RUNTIME_DIR=tmp_path.as_posix(), PGDT_PROMETHEUS_PASSWORD="not-a-password")
    r = subprocess.run([OTELCOL, "validate", f"--config={OBS / name}"], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


PROMETHEUS_TOOLS = (REPO / ".github" / "actions" / "setup-prometheus-tools" / "action.yml").read_text(encoding="utf-8")


def _required(tool):
    """The tool's path. Missing, the test skips, but in CI, where it fails: a skip is silent (`pytest -q` does not name it), and a check
    that skips passes by examining nothing."""
    path = shutil.which(tool)
    if path:
        return path
    if os.environ.get("CI"):
        pytest.fail(f"{tool} is not on PATH, and CI must run its checks, not skip them (.github/actions/setup-prometheus-tools)")
    pytest.skip(f"{tool} is not on PATH")


def test_ci_installs_the_metrics_stores_own_prometheus_and_caches_both_tools_by_version():
    """The CI step's Prometheus is the one install_user_env.sh puts on ESI, by version and sha256, and its cache key names both versions."""
    install = (REPO / "orchestration" / "host" / "install_user_env.sh").read_text(encoding="utf-8")
    pins = dict(re.findall(r'^\s*(PROMETHEUS_VERSION|PROMETHEUS_SHA256|ALERTMANAGER_VERSION|ALERTMANAGER_SHA256): "?(\S+?)"?\s*(?:#.*)?$',
                           PROMETHEUS_TOOLS, re.M))
    assert set(pins) == {"PROMETHEUS_VERSION", "PROMETHEUS_SHA256", "ALERTMANAGER_VERSION", "ALERTMANAGER_SHA256"}
    for name in ("PROMETHEUS_VERSION", "PROMETHEUS_SHA256"):
        assert re.search(rf"^{name}={re.escape(pins[name])}\s", install, re.M), name
    [key] = re.findall(r"^\s*key: (\S+)\s*$", PROMETHEUS_TOOLS, re.M)
    assert key == f"prometheus-tools-linux-amd64-prometheus-{pins['PROMETHEUS_VERSION']}-alertmanager-{pins['ALERTMANAGER_VERSION']}"


@pytest.mark.parametrize("args", [
    ["check", "config", "--syntax-only", "prometheus.yml"],
    ["check", "rules", "rules.yaml"],
    ["test", "rules", "rules.test.yaml"],                                                          # the alerts' firing cases and near misses
    ["test", "rules", "rules.burn-rate.test.yaml"],                                                # the burn-rate rows', each run its own timeout
    ["test", "rules", "rules.airflow.test.yaml"],                                                  # the day-long Airflow cases
])
def test_promtool_accepts_the_configuration_and_the_rules_and_their_unit_tests_pass(args):
    r = subprocess.run([_required("promtool"), *args], capture_output=True, text=True, cwd=OBS, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_amtool_accepts_the_routers_configuration():
    r = subprocess.run([_required("amtool"), "check-config", "alertmanager.yml"], capture_output=True, text=True, cwd=OBS, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


ROUTE_CASES = [([f"severity={s}"], "healthchecks-deadman" if s == "deadman" else "github-issues") for s in sorted(set(SEVERITY.values()))]
ROUTE_CASES += [(["severity=undeclared"], "github-issues"),                                           # no silent default
                (["severity=ticket", "alertname=PgdtDbtTestWarned", "service=estimate_run"], "github-issues")]   # #2019: a dbt test's warning


@pytest.mark.parametrize(("labels", "receiver"), ROUTE_CASES, ids=[" ".join(labels) for labels, _ in ROUTE_CASES])
def test_amtool_routes_each_severity_to_its_one_receiver(labels, receiver):
    """Alertmanager's own routing: each label set reaches exactly the one receiver named (a `continue` would add a second and fail)."""
    r = subprocess.run([_required("amtool"), "config", "routes", "test", "--config.file=alertmanager.yml", f"--verify.receivers={receiver}",
                        *labels], capture_output=True, text=True, cwd=OBS, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
