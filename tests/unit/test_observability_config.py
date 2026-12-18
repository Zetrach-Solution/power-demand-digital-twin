"""The one metrics store of decision 0058 (E28 slices 1 to 3, #482): conf/observability/ and the units of conf/deploy/host_tasks.yaml
svc_host_services that run it and its diagnosis surface on the data platform account pgdt-svc, and the agent collectors of prd_host_services
and user_host_services that the production and staging APIs send to, both with the one otelcol-agent.yaml. Read as files: no listener beyond the loopback, a Unix socket or the agent's port on its own Docker
network, the socket's folder opened by an ACL to the named accounts alone, the retention flags, exactly the six attributes of decision 0058 point 4, a severity, an owner and a route for every alert
(decision 0077), Grafana behind its login with read-only dashboards and no alerting of its own, and the units written disabled with a
memory limit. What the rules do is tested by promtool (conf/observability/rules.test.yaml); here, that it names every rule. `promtool check
config`, `promtool check rules` and `promtool test rules` run where promtool is on PATH, `otelcol-contrib validate` where otelcol-contrib is,
and each is skipped elsewhere.
"""
import configparser
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

import healthchecks_tf
import pytest
import yaml

from dt.api import telemetry

REPO = pathlib.Path(__file__).resolve().parents[2]
OBS = REPO / "conf" / "observability"
sys.path.insert(0, str(REPO / "governance"))
import host_tasks as ht  # noqa: E402

DECLARED = ht.load(ht.DECLARED)
SVC_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "svc").items()}
PRD_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "prd").items()}
USER_UNITS = {unit: text for unit, (_, text) in ht.user_host_units(DECLARED, "user").items()}
ALL_UNITS = {**SVC_UNITS, **PRD_UNITS, **USER_UNITS}
UNITS = ("pgdt-prometheus.service", "pgdt-otelcol.service", "pgdt-grafana.service")
PROMETHEUS = yaml.safe_load((OBS / "prometheus.yml").read_text(encoding="utf-8"))
GATEWAY = yaml.safe_load((OBS / "otelcol-gateway.yaml").read_text(encoding="utf-8"))
AGENT = yaml.safe_load((OBS / "otelcol-agent.yaml").read_text(encoding="utf-8"))
RUNNER = yaml.safe_load((OBS / "otelcol-runner.yaml").read_text(encoding="utf-8"))
RULES = yaml.safe_load((OBS / "rules.yaml").read_text(encoding="utf-8"))
SIX = {"service.name", "deployment.environment.name", "pgdt.audience", "http.route", "http.request.method", "http.response.status_code"}
# Agent runs (#582): the allowlist of the collector on the runner and of the gateway's pipeline metrics/agent-runs, and the three metrics they keep.
AGENT_RUN_RESOURCE = {"service.name", "pgdt.issue", "pgdt.run_id", "pgdt.role"}
AGENT_RUN_POINT = {"type", "model", "event.name"}
AGENT_RUN_METRICS = {"claude_code.token.usage": "claude_code_token_usage_tokens_total",      # Claude Code's own, unit tokens
                     "claude_code.cost.usage": "claude_code_cost_usage_USD_total",            # Claude Code's own, unit USD
                     "pgdt.agent.events": "pgdt_agent_events_total"}                          # its events, counted by the collector on the runner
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
        "alertmanager.yml", "blackbox.targets.template.yml", "blackbox.yml", "dashboards/agent-runs.json", "dashboards/esi-host.json",
        "dashboards/members-api.json", "github-issue-title.tmpl", "grafana.ini", "grafana/dashboards/pgdt.yaml", "grafana/datasources/metrics-store.yaml",
        "healthchecks.scrape.template.yml", "otelcol-agent.yaml", "otelcol-gateway.yaml", "otelcol-runner.yaml", "prometheus.yml", "rules.test.yaml",
        "rules.yaml", "web-config.template.yml"]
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
    assert targets == {"prometheus": ["127.0.0.1:19090"], "otelcol": ["127.0.0.1:18888"], "blackbox-members": []}
    own = next(job for job in PROMETHEUS["scrape_configs"] if job["job_name"] == "prometheus")
    assert own["basic_auth"] == {"username": "pgdt", "password_file": "client.password"}           # the store asks its own login
    promoted = set(PROMETHEUS["otlp"]["promote_resource_attributes"])
    assert promoted - AGENT_RUN_RESOURCE < SIX                                                       # the environment and the audience
    assert AGENT_RUN_RESOURCE - {"service.name"} < promoted                                         # an agent run's issue, run id and role (#582)
    assert PROMETHEUS["scrape_config_files"] == ["healthchecks.scrape.yml"]                          # on the host, never in the repository
    assert PROMETHEUS["alerting"] == {"alertmanagers": [{"basic_auth": {"username": "pgdt", "password_file": "client.password"},
                                                         "static_configs": [{"targets": ["127.0.0.1:19093"]}]}]}


def test_the_blackbox_job_probes_the_hosts_targets_through_the_exporter_on_the_loopback_every_minute():
    """#1117: the members' site's two probes of availability_ping.py, as the blackbox exporter's http_2xx module: GET answered 200 within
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
    assert [g["labels"]["probe"] for g in groups] == ["members-site", "members-api"]
    assert [g["targets"] for g in groups] == [["https://REPLACE-site-address:8443/healthz"], ["https://REPLACE-site-address:8443/api/v1/copy"]]
    assert {g["labels"]["__param_hostname"] for g in groups} == {"REPLACE-members-site-host"}      # placeholders, never the host's values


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


def test_the_dashboards_read_only_the_store_and_the_api_panels_leave_out_the_two_routes():
    assert set(DASHBOARDS) == {"agent-runs.json", "esi-host.json", "members-api.json"}
    uids = {d["uid"] for d in DASHBOARDS.values()}
    assert uids == {"pgdt-agent-runs", "pgdt-esi-host", "pgdt-members-api"}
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
            "PgdtMembersApiErrorBudgetFastBurn": "page", "PgdtMembersApiSlow": "ticket",
            "PgdtMembersSiteDown": "page", "PgdtMembersSiteUnseen": "ticket",
            "PgdtCheckDown": "ticket", "PgdtPitrCheckDown": "page", "PgdtCheckGone": "ticket", "PgdtChecksUnseen": "ticket",
            "PgdtWatchdog": "deadman"}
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
    api = {"PgdtMembersApiErrorBudgetFastBurn", "PgdtMembersApiSlow", "PgdtMembersSiteDown"}
    assert {n for n, rule in ALERTS.items() if rule["labels"]["team"] == "grid"} == api               # the members' site and API are the grid product's
    assert {n for n, rule in ALERTS.items() if rule["labels"]["team"] == TEAM_BY_CHECK} == {"PgdtCheckDown", "PgdtCheckGone"}


def _name_matchers(expr):
    """The matchers on the label `name` of an expression's hc_check_up selectors, as predicates of a check's name."""
    tests = {"=": lambda v, n: n == v, "!=": lambda v, n: n != v,
             "=~": lambda v, n: re.fullmatch(v, n) is not None, "!~": lambda v, n: re.fullmatch(v, n) is None}
    return [lambda n, op=op, v=v: tests[op](v, n) for op, v in re.findall(r'\bname(=~|!~|!=|=)"([^"]*)"', expr)]


def _matches(alert, check_name):
    return all(m(check_name) for m in _name_matchers(ALERTS[alert]["expr"]))


def test_every_healthchecks_check_but_the_alerting_paths_dead_man_opens_an_issue_when_down_and_none_twice():
    """#1204: every check of local.checks in infra/terraform/healthchecks/main.tf, read through the tests' own reader of that file, is
    matched by exactly one Down rule, and by the Gone rule; pgdt-alerting-svc alone by none, named in the group's comment with its reason.
    The ticket rule excludes by name, so a check held on the account by hand, or one declared later, is matched without being listed."""
    names = {name for name, *_ in healthchecks_tf.checks().values()}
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
    assert route["receiver"] == "github-issues" and route["group_by"] == ["alertname", "service"]
    by_severity = {}
    for child in route["routes"]:
        [matcher] = child["matchers"]
        m = re.fullmatch(r'severity="(\w+)"', matcher)
        assert m and child["receiver"] in receivers and "continue" not in child, child
        by_severity[m.group(1)] = child
    assert set(by_severity) == set(SEVERITY.values()) == {"page", "ticket", "deadman"}               # every severity has a route
    assert by_severity["page"]["repeat_interval"] == "1h" and by_severity["page"]["group_wait"] == "30s"
    assert by_severity["ticket"]["repeat_interval"] == "24h" and by_severity["ticket"]["group_wait"] == "5m"
    assert by_severity["page"]["receiver"] == by_severity["ticket"]["receiver"] == "github-issues"


def test_the_watchdog_alone_reaches_healthchecks_as_a_repeated_success_ping_and_never_as_resolved():
    """#1117, the kube-prometheus Watchdog pattern: the dead-man of the alerting path is an alert that always fires, delivered by Alertmanager
    to the Healthchecks check alerting-svc, so each ping has passed rule evaluation, the store's sending, routing and a webhook delivery.
    A resolved notification would be a success ping from a store that has stopped sending, so none is sent."""
    assert [n for n, s in SEVERITY.items() if s == "deadman"] == ["PgdtWatchdog"] and ALERTS["PgdtWatchdog"]["expr"] == "vector(1)"
    assert "for" not in ALERTS["PgdtWatchdog"]
    [route] = [r for r in ALERTMANAGER["route"]["routes"] if r["matchers"] == ['severity="deadman"']]
    assert ALERTMANAGER["route"]["routes"][0] is route and route["receiver"] == "healthchecks-deadman"
    assert route["group_wait"] == "0s" and route["group_interval"] == "1m" and route["repeat_interval"] == "5m"
    [receiver] = [r for r in ALERTMANAGER["receivers"] if r["name"] == "healthchecks-deadman"]
    assert receiver["webhook_configs"] == [{"url_file": "/etc/alertmanager/healthchecks/alerting-svc.url", "send_resolved": False}]
    router = _exec_start("pgdt-alertmanager.service")
    assert '--volume "$$hc":/etc/alertmanager/healthchecks:ro' in router and 'hc="$$(pgdt_setting PGDT_HEALTHCHECKS_DIR)"' in router
    assert '[ ! -d "$$hc" ]' in router and "PGDT_HEALTHCHECKS_DIR" in ht.host_setting_names()
    assert not list((REPO / "conf" / "deploy" / "systemd").glob("*/pgdt-alerting-deadman.*"))       # the curl timer it replaced (#1117)
    assert "Alertmanager" in DECLARED["pending_checks"]["alerting-svc"]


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
    assert set(GATEWAY["receivers"]) == {"otlp", "hostmetrics", "otlpjsonfile/agent-runs"}             # the last reads files: no listener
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
    agent_runs = {"filter/agent-runs", "transform/agent-allowlist"} if config is GATEWAY else set()    # #582: a pipeline of their own
    assert {"memory_limiter", "batch", "transform/allowlist"} | agent_runs == set(processors)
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
    assert [n for n, p in pipelines.items() if "transform/allowlist" not in p["processors"]] == ["metrics/host", "metrics/agent-runs"]
    for p in pipelines.values():
        assert p["processors"][0] == "memory_limiter" and p["processors"][-1] == "batch" and p["exporters"] == ["otlphttp/prometheus"]


def test_promtools_unit_tests_name_every_alert_and_every_recorded_series():
    """rules.test.yaml is promtool's (`promtool test rules`); a rule it never names is a rule nothing tests."""
    tests = yaml.safe_load((OBS / "rules.test.yaml").read_text(encoding="utf-8"))
    assert tests["rule_files"] == ["rules.yaml"]
    named = {t["alertname"] for g in tests["tests"] for t in g.get("alert_rule_test", [])}
    exprs = " ".join(t["expr"] for g in tests["tests"] for t in g.get("promql_expr_test", []))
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
          "staging": ("user", ht.USER_HOST_SERVICES, "pgdt-stg", "pgdt-stg")}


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
    # otelcol-runner.yaml is the collector on the GitHub-hosted runner of an agent run (#582), no account's agent
    assert sorted(p.name for p in OBS.glob("otelcol-*.yaml")) == ["otelcol-agent.yaml", "otelcol-gateway.yaml", "otelcol-runner.yaml"]
    agents = sorted(unit for unit, text in ALL_UNITS.items() if "otelcol-agent.yaml" in text)
    assert agents == ["pgdt-prd-otelcol.service", "pgdt-stg-otelcol.service"]
    prd, stg = (_exec_start(unit) for unit in agents)
    assert prd.replace("pgdt-prd", "pgdt-stg") == stg                                               # the same command, its own network and name
    senders = sorted(unit for unit, text in ALL_UNITS.items() if "OTEL_EXPORTER_OTLP_ENDPOINT" in text)
    assert senders == ["pgdt-prd-api.service", "pgdt-stg-api.service"]


# ---- Agent runs (issue #582): Claude Code's own telemetry, from a collector on the GitHub-hosted runner to the store


WORKFLOWS = REPO / ".github" / "workflows"
ACTION = yaml.safe_load((REPO / ".github" / "actions" / "agent-telemetry" / "action.yml").read_text(encoding="utf-8"))
INGEST = yaml.safe_load((WORKFLOWS / "agent_telemetry.yml").read_text(encoding="utf-8"))


def _kept(processor):
    """A transform processor's keep_keys lists, by context."""
    kept = {}
    for block in processor["metric_statements"]:
        [statement] = block["statements"]
        m = re.fullmatch(r"keep_keys\(attributes, \[(.*)\]\)", statement)
        assert m, statement
        kept[block["context"]] = set(re.findall(r'"([^"]+)"', m.group(1)))
    return kept


def _passed(processor):
    """The metric names a filter processor lets through: its one condition drops every name but these."""
    [condition] = processor["metrics"]["metric"]
    m = re.fullmatch(r'not IsMatch\(name, "\^\((.*)\)\$"\)', condition)
    assert m, condition
    return {name.replace("[.]", ".") for name in m.group(1).split("|")}


def test_the_run_collector_listens_on_the_runners_loopback_alone_and_writes_one_file():
    """On the GitHub-hosted runner: OTLP over gRPC on 127.0.0.1 from Claude Code; out, one OTLP JSON file and nothing else (no exporter that
    sends, no extension, no own telemetry). Claude Code's events become one count by event.name, and no other attribute of an event."""
    assert RUNNER["receivers"] == {"otlp": {"protocols": {"grpc": {"endpoint": "127.0.0.1:4317"}}}}
    assert RUNNER["exporters"] == {"file/run": {"path": "${env:PGDT_AGENT_TELEMETRY_DIR}/metrics.json", "format": "json"}}
    assert "extensions" not in RUNNER and "extensions" not in RUNNER["service"]
    assert RUNNER["service"]["telemetry"] == {"metrics": {"level": "none"}}
    assert RUNNER["service"]["pipelines"] == {
        "logs/events": {"receivers": ["otlp"], "exporters": ["count"]},
        "metrics": {"receivers": ["otlp", "count"], "processors": ["filter/agent-runs", "transform/agent-allowlist", "deltatocumulative", "batch"],
                    "exporters": ["file/run"]}}
    [(name, counted)] = RUNNER["connectors"]["count"]["logs"].items()
    assert name == "pgdt.agent.events" and [a["key"] for a in counted["attributes"]] == ["event.name"]


def test_the_run_collector_and_the_gateway_keep_one_allowlist_and_the_three_metrics():
    """The artifact of a public repository is readable by anyone signed in, and it comes from a job where a model ran: the collector on the runner
    applies the allowlist before the file is written, and the gateway applies the same text again before the store."""
    for name in ("filter/agent-runs", "transform/agent-allowlist"):
        assert RUNNER["processors"][name] == GATEWAY["processors"][name], name
    assert _kept(RUNNER["processors"]["transform/agent-allowlist"]) == {"resource": AGENT_RUN_RESOURCE, "datapoint": AGENT_RUN_POINT}
    assert _passed(RUNNER["processors"]["filter/agent-runs"]) == set(AGENT_RUN_METRICS)
    assert GATEWAY["service"]["pipelines"]["metrics/agent-runs"] == {
        "receivers": ["otlpjsonfile/agent-runs"], "processors": ["memory_limiter", "filter/agent-runs", "transform/agent-allowlist", "batch"],
        "exporters": ["otlphttp/prometheus"]}


def test_claude_code_sends_to_the_run_collector_with_the_three_attributes_of_a_run():
    """The action turns on Claude Code's own export by its documented variables: metrics and events over OTLP gRPC to the collector's
    port, cumulative sums for the store, no session or account id, no prompt or tool content, and pgdt.issue, pgdt.run_id and pgdt.role."""
    start = ACTION["runs"]["steps"][0]
    env = dict(re.findall(r'echo "(CLAUDE_CODE_\w+|OTEL_\w+)=([^"]*)"', start["run"]))
    port = RUNNER["receivers"]["otlp"]["protocols"]["grpc"]["endpoint"]
    assert env == {"CLAUDE_CODE_ENABLE_TELEMETRY": "1", "OTEL_METRICS_EXPORTER": "otlp", "OTEL_LOGS_EXPORTER": "otlp",
                   "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc", "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://{port}",
                   "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE": "cumulative", "OTEL_METRIC_EXPORT_INTERVAL": "10000",
                   "OTEL_METRICS_INCLUDE_SESSION_ID": "false", "OTEL_METRICS_INCLUDE_ACCOUNT_UUID": "false",
                   "OTEL_RESOURCE_ATTRIBUTES": "pgdt.issue=${ISSUE},pgdt.run_id=${GITHUB_RUN_ID},pgdt.role=${ROLE}"}
    assert {pair.split("=", 1)[0] for pair in env["OTEL_RESOURCE_ATTRIBUTES"].split(",")} == AGENT_RUN_RESOURCE - {"service.name"}
    assert "OTELCOL_VERSION" in start["run"] and "OTELCOL_SHA256" in start["run"] and "sha256sum -c" in start["run"]   # install_user_env.sh's pin
    assert "--config=\"$GITHUB_WORKSPACE/conf/observability/otelcol-runner.yaml\"" in start["run"]


@pytest.mark.parametrize("workflow, job, model, role", [("claude.yml", "agent", "claude", "agent"), ("reviewer.yml", "review", "model", "reviewer")])
def test_the_agent_and_the_reviewer_run_the_collector_around_claude_code_and_hand_the_file_on(workflow, job, model, role):
    doc = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding="utf-8"))
    steps = doc["jobs"][job]["steps"]
    at = [i for i, s in enumerate(steps) if s.get("uses") == "./.github/actions/agent-telemetry"]
    assert [steps[i]["with"]["step"] for i in at] == ["start", "stop"] and steps[at[0]]["with"]["role"] == role
    claude = next(i for i, s in enumerate(steps) if s.get("id") == model)
    assert at[0] < claude < at[1] and steps[at[1]]["if"].startswith("${{ !cancelled()")
    telemetry = doc["jobs"]["telemetry"]
    assert telemetry["runs-on"] == "ubuntu-latest" and telemetry["permissions"] == {"actions": "write"}
    assert job in ([telemetry["needs"]] if isinstance(telemetry["needs"], str) else telemetry["needs"])
    [step] = telemetry["steps"]
    # the whole command: --repo names this repository by the runner's own GITHUB_REPOSITORY (a variable that neither the runner nor the
    # step's env sets expands to nothing), --ref the default branch from the step's env, so that main's agent_telemetry.yml runs
    assert step["run"].strip() == 'gh workflow run agent_telemetry.yml --repo "$GITHUB_REPOSITORY" --ref "$BASE" -f "run_id=${GITHUB_RUN_ID}"'
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}", "BASE": "${{ github.event.repository.default_branch }}"}


def test_the_publish_job_checks_a_runs_file_on_a_github_hosted_runner_and_writes_into_no_esi_account():
    """agent_telemetry.yml (main's copy) on a GitHub-hosted runner, never a deploy runner (decision 0073: the group pgdt-deploy admits promote.yml
    alone): the run's own artifact with the job's read-only token, only its telemetry files kept, published again as agent-runs-<run id>, which
    pgdt-svc pulls into the folder the gateway reads. No step writes into an account's home."""
    assert set(INGEST[True]) == {"workflow_dispatch"}                                               # `on`: only a dispatch starts it
    [(name, job)] = INGEST["jobs"].items()
    assert name == "publish" and job["runs-on"] == "ubuntu-latest" and job["permissions"] == {"actions": "read"}
    assert job["if"] == "${{ github.ref == 'refs/heads/main' }}"
    runs = "\n".join(s.get("run", "") for s in job["steps"])
    assert "$HOME" not in runs and "pgdt/telemetry" not in runs and "-name metrics.json" in runs and "-size +20M" in runs
    download = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/download-artifact@"))
    assert download["with"]["pattern"] == "agent-telemetry-${{ inputs.run_id }}-*" and download["with"]["github-token"] == "${{ github.token }}"
    published = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert published["with"]["name"] == "agent-runs-${{ inputs.run_id }}" and published["with"]["path"] == download["with"]["path"]
    assert published["with"]["retention-days"] == 1
    upload = next(s for s in ACTION["runs"]["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["with"]["name"] == "agent-telemetry-${{ github.run_id }}-${{ github.run_attempt }}"
    assert GATEWAY["receivers"]["otlpjsonfile/agent-runs"]["include"] == ["${env:HOME}/pgdt/telemetry/agent-runs/**/metrics.json"]


def test_the_agent_runs_dashboard_reads_each_run_by_the_names_the_store_gives_the_three_metrics():
    d = DASHBOARDS["agent-runs.json"]
    exprs = [t["expr"] for p in d["panels"] for t in p["targets"]]
    assert {m for e in exprs for m in re.findall(r"\b(?:claude_code|pgdt_agent)_\w+", e)} == set(AGENT_RUN_METRICS.values())
    assert all("by (pgdt_issue, pgdt_run_id, pgdt_role)" in e for e in exprs), exprs                # one row or one line per run
    assert set(re.findall(r'event_name="(\w+)"', " ".join(exprs))) == {"api_request", "tool_result"}   # a turn, a tool call
    [table] = [p for p in d["panels"] if p["type"] == "table"]
    [organize] = [t for t in table["transformations"] if t["id"] == "organize"]
    assert set(organize["options"]["renameByName"].values()) == {"issue", "role", "run", "turns", "tool calls", "tokens", "cost (USD)",
                                                                 "since the last event"}


OTELCOL = shutil.which("otelcol-contrib")


@pytest.mark.skipif(OTELCOL is None, reason="otelcol-contrib is not on PATH")
@pytest.mark.parametrize("name", ["otelcol-gateway.yaml", "otelcol-agent.yaml", "otelcol-runner.yaml"])
def test_otelcol_validates_the_collector_configurations(name, tmp_path):
    env = dict(os.environ, XDG_RUNTIME_DIR=tmp_path.as_posix(), PGDT_PROMETHEUS_PASSWORD="not-a-password", HOME=tmp_path.as_posix(),
               PGDT_AGENT_TELEMETRY_DIR=tmp_path.as_posix())
    r = subprocess.run([OTELCOL, "validate", f"--config={OBS / name}"], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


PROMTOOL = shutil.which("promtool")


@pytest.mark.skipif(PROMTOOL is None, reason="promtool is not on PATH")
@pytest.mark.parametrize("args", [
    ["check", "config", "--syntax-only", "prometheus.yml"],
    ["check", "rules", "rules.yaml"],
    ["test", "rules", "rules.test.yaml"],                                                          # the alerts' firing cases and near misses
])
def test_promtool_accepts_the_configuration_and_the_rules_and_their_unit_tests_pass(args):
    r = subprocess.run([PROMTOOL, *args], capture_output=True, text=True, cwd=OBS, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
