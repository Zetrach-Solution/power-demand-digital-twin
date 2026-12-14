"""DevLake's compose, DORA record, the Grafana alert queries and the aging-WIP panel (orchestration/devlake/). File-only: nothing here starts
Docker. The queries run against an in-memory SQLite copy of the DevLake tables they read (SQLite 3.25+ has the window functions), with MySQL's
time functions replaced by SQLite's."""
import datetime
import json
import pathlib
import re
import sqlite3

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
DIR = ROOT / "orchestration" / "devlake"
COMPOSE = yaml.safe_load((DIR / "docker-compose.yml").read_text(encoding="utf-8"))
DORA = yaml.safe_load((DIR / "dora.yml").read_text(encoding="utf-8"))
ALERTS = yaml.safe_load((DIR / "grafana_alerts.yml").read_text(encoding="utf-8"))
RULES = {r["uid"]: r for g in ALERTS["groups"] for r in g["rules"]}


def _sql(uid):
    return next(d["model"]["rawSql"] for d in RULES[uid]["data"] if d["refId"] == "A")


def _threshold(uid):
    return next(d["model"]["conditions"][0]["evaluator"]["params"][0] for d in RULES[uid]["data"] if d["refId"] == "C")


def test_ports_are_loopback_only_mysql_publishes_none_and_nothing_is_a_literal_secret():
    published = [(n, p) for n, s in COMPOSE["services"].items() for p in s.get("ports", [])]
    assert published
    for name, port in published:
        assert re.fullmatch(r"127\.0\.0\.1:\d+:\d+", str(port)), f"{name} publishes {port}"
    assert "ports" not in COMPOSE["services"]["mysql"]
    for name, s in COMPOSE["services"].items():
        assert s.get("network_mode") != "host" and not s.get("privileged"), name
        for key, value in (s.get("environment") or {}).items():
            if re.search(r"PASSWORD|SECRET|TOKEN", key, re.I):
                assert str(value).startswith("${") or "${" in str(value), f"{name}: {key} is a literal"


def test_images_are_pinned_never_latest():
    for name, s in COMPOSE["services"].items():
        image = s["image"].split("#")[0].strip()
        assert "@sha256:" in image or not image.endswith(":latest") and ":" in image, f"{name}: {image}"


def _workflows():
    docs = [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted((ROOT / ".github" / "workflows").glob("*.yml"))]
    return {d.get("name"): d for d in docs}


def test_dora_counts_one_deployment_per_promote_or_rollback_run_and_no_github_deployment():
    dep = DORA["dora"]["deployments"]
    assert dep["source"] == "github_actions_runs"
    workflows = _workflows()
    promote = workflows[dep["workflow"]]
    pattern = re.compile(dep["deployment_pattern"])
    # The record job's name carries the dispatched action: only a promotion and a rollback are deployments.
    template = promote["jobs"][dep["record_job"]]["name"]
    assert "${{ inputs.action }}" in template
    actions = promote[True]["workflow_dispatch"]["inputs"]["action"]["options"]
    assert {a for a in actions if pattern.search(template.replace("${{ inputs.action }}", a))} == {"promote", "rollback"}
    # No run and no other job matches, so a promotion counts once and no other workflow counts at all.
    others = list(workflows)
    for doc in workflows.values():
        for job_id, job in doc.get("jobs", {}).items():
            if job is not promote["jobs"][dep["record_job"]]:
                others += [job_id, str(job.get("name", job_id))]
    assert not [n for n in others if pattern.search(str(n))]
    production = re.compile(dep["production_pattern"])
    assert production.search(dep["workflow"]) and not production.search("main")
    # No GitHub Deployment is PRODUCTION: envNamePattern matches no environment name, and the raw lower-case `production` only differs from the
    # dashboard's 'PRODUCTION' because MySQL compares in utf8mb4_bin.
    env = re.compile(dep["env_name_pattern"])
    assert not any(env.search(n) for n in ("production", "staging", "PRODUCTION"))
    assert "--collation-server=utf8mb4_bin" in COMPOSE["services"]["mysql"]["command"]


def test_dora_reads_the_incident_label_and_the_workflows_exist():
    assert DORA["dora"]["incidents"]["issue_label"] == "incident/main-red"
    assert DORA["connection"]["token_scope"] == "read-only"
    names = set(_workflows())
    assert DORA["dora"]["deployments"]["workflow"] in names and DORA["alerts"]["reviewer_workflow"] in names
    assert set(DORA["alerts"]["required_workflows_on_main"]) <= names


def _db(rows=(), issues=()):
    """`rows` are pipelines (name, result, created, finished, branch); `issues` are (url, status, created, resolved, lead_time_minutes, labels)."""
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE cicd_pipelines (id TEXT, name TEXT, result TEXT, status TEXT, created_date TEXT, finished_date TEXT)")
    con.execute("CREATE TABLE cicd_pipeline_commits (pipeline_id TEXT, branch TEXT)")
    for i, (name, result, created, finished, branch) in enumerate(rows):
        con.execute("INSERT INTO cicd_pipelines VALUES (?,?,?,?,?,?)", (str(i), name, result, "DONE", created, finished))
        con.execute("INSERT INTO cicd_pipeline_commits VALUES (?,?)", (str(i), branch))
    con.execute("CREATE TABLE issues (id TEXT, url TEXT, title TEXT, status TEXT, created_date TEXT, resolution_date TEXT, lead_time_minutes INTEGER)")
    con.execute("CREATE TABLE issue_labels (issue_id TEXT, label_name TEXT)")
    for i, (url, status, created, resolved, lead, labels) in enumerate(issues):
        con.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)", (str(i), url, f"item {i}", status, created, resolved, lead))
        con.executemany("INSERT INTO issue_labels VALUES (?,?)", [(str(i), label) for label in labels])
    return con


# MySQL's time functions, as the queries write them, and their SQLite equivalents.
_SQLITE = {
    "TIMESTAMPDIFF(MINUTE, i.created_date, NOW())": "((julianday('now') - julianday(i.created_date)) * 1440)",
    "NOW() - INTERVAL 4 HOUR": "datetime('now', '-4 hours')",
    f"NOW() - INTERVAL {DORA['sle']['window_days']} DAY": f"datetime('now', '-{DORA['sle']['window_days']} days')",
}


def _sqlite(sql):
    for mysql, sqlite in _SQLITE.items():
        sql = sql.replace(mysql, sqlite)
    assert "NOW()" not in sql, sql
    return sql


def _run(con, uid):
    return con.execute(_sqlite(_sql(uid))).fetchone()[0]


def test_reviewer_alert_fires_on_three_failures_in_a_row_only():
    uid = "pgdt-reviewer-3-red"
    red = [("reviewer", "FAILURE", f"2026-12-0{d}", f"2026-12-0{d}", "main") for d in (1, 2, 3)]
    assert _run(_db(red), uid) > _threshold(uid)
    broken = red[:2] + [("reviewer", "SUCCESS", "2026-12-04", "2026-12-04", "main")] + [red[2]]
    assert _run(_db(broken), uid) <= _threshold(uid)
    assert _run(_db(red[:2]), uid) <= _threshold(uid)          # two runs are not three
    other = [("gates", "FAILURE", f"2026-12-0{d}", f"2026-12-0{d}", "main") for d in (1, 2, 3)]
    assert _run(_db(other), uid) <= _threshold(uid)


def test_required_red_alert_waits_four_hours_and_clears_when_a_later_run_passes():
    uid = "pgdt-required-red-4h"
    con = _db([("gates", "FAILURE", "2020-01-01 00:00:00", "2020-01-01 00:10:00", "main")])
    assert _run(con, uid) > _threshold(uid)
    recent = _db([("gates", "FAILURE", "2999-01-01 00:00:00", "2999-01-01 00:10:00", "main")])
    assert _run(recent, uid) <= _threshold(uid)                 # red for under four hours
    healed = _db([("gates", "FAILURE", "2020-01-01 00:00:00", "2020-01-01 00:10:00", "main"),
                  ("gates", "SUCCESS", "2020-01-02 00:00:00", "2020-01-02 00:10:00", "main")])
    assert _run(healed, uid) <= _threshold(uid)
    branch = _db([("gates", "FAILURE", "2020-01-01 00:00:00", "2020-01-01 00:10:00", "feature")])
    assert _run(branch, uid) <= _threshold(uid)                 # only main counts
    notrequired = _db([("e2e", "FAILURE", "2020-01-01 00:00:00", "2020-01-01 00:10:00", "main")])
    assert _run(notrequired, uid) <= _threshold(uid)


# Aging WIP against the service level expectation (issue #582): dora.yml's `sle:`, the alert and the dashboard's panel.
SLE = DORA["sle"]
SLE_UID = "pgdt-agent-item-past-sle"
DASHBOARD_FILE = DIR / "dashboards" / "agent_item_aging.json"
DASHBOARD = json.loads(DASHBOARD_FILE.read_text(encoding="utf-8"))
ISSUE = "https://github.com/o/r/issues/"


def _ago(hours):
    return (datetime.datetime.now(datetime.UTC) - datetime.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def _history(n, resolved_hours_ago=24):
    """n agent items resolved within the window, lead times 1 h, 2 h, ... n h: for n = 20, p50 = 11 h and p85 = 18 h."""
    return [(f"{ISSUE}{i}", "DONE", _ago(resolved_hours_ago + i), _ago(resolved_hours_ago), 60 * i, [SLE["label"]]) for i in range(1, n + 1)]


def _open(hours, url=f"{ISSUE}900", labels=None, status="TODO"):
    return (url, status, _ago(hours), None, None, [SLE["label"]] if labels is None else labels)


def _panel_sql():
    (panel,) = DASHBOARD["panels"]
    return panel["targets"][0]["rawSql"]


def test_sle_parameters_are_the_ones_the_queries_carry():
    assert SLE == {"label": "agent:work", "window_days": 90, "percentiles": [50, 85], "min_sample": 10}
    for sql in (_sql(SLE_UID), _panel_sql()):
        assert f"l.label_name = '{SLE['label']}'" in sql
        assert f"INTERVAL {SLE['window_days']} DAY" in sql
        assert f"n >= {SLE['min_sample']}" in sql
        for p in SLE["percentiles"]:
            assert f"pr >= {p / 100:.2f}" in sql
        assert "PERCENT_RANK()" in sql and "status = 'TODO'" in sql and "NOT LIKE '%/pull/%'" in sql


def test_sle_alert_is_a_routed_ticket_in_the_delivery_group():
    rule = RULES[SLE_UID]
    assert rule["labels"] == {"severity": "ticket", "team": "data-platform", "service": "agent-pipeline"}
    assert rule["noDataState"] == "OK" and rule["condition"] == "C" and _threshold(SLE_UID) == 0.5
    assert any(r["uid"] == SLE_UID for g in ALERTS["groups"] if g["name"] == "pgdt-delivery" for r in g["rules"])


def test_sle_alert_fires_for_an_open_item_older_than_p85():
    assert _run(_db(issues=_history(20) + [_open(100)]), SLE_UID) > _threshold(SLE_UID)
    assert _run(_db(issues=_history(20) + [_open(15)]), SLE_UID) <= _threshold(SLE_UID)  # past p50, not p85


def test_sle_alert_stays_quiet_below_min_sample_and_for_other_items():
    old = 1000
    assert _run(_db(issues=_history(SLE["min_sample"] - 1) + [_open(old)]), SLE_UID) <= _threshold(SLE_UID)
    stale = _history(20, resolved_hours_ago=24 * (SLE["window_days"] + 1))  # resolved before the window
    assert _run(_db(issues=stale + [_open(old)]), SLE_UID) <= _threshold(SLE_UID)
    history = _history(20)
    assert _run(_db(issues=history + [_open(old, labels=["bug"])]), SLE_UID) <= _threshold(SLE_UID)
    assert _run(_db(issues=history + [_open(old, url="https://github.com/o/r/pull/900")]), SLE_UID) <= _threshold(SLE_UID)
    assert _run(_db(issues=history + [_open(old, status="DONE")]), SLE_UID) <= _threshold(SLE_UID)


def _panel_rows(con, sql):
    cur = con.execute(_sqlite(sql))
    return [dict(zip([c[0] for c in cur.description], r, strict=True)) for r in cur.fetchall()]


def test_panel_reads_the_mysql_source_and_returns_all_three_states():
    (panel,) = DASHBOARD["panels"]
    assert panel["type"] == "table" and panel["datasource"]["uid"] == "mysql"
    con = _db(issues=_history(20) + [_open(100, f"{ISSUE}901"), _open(15, f"{ISSUE}902"), _open(1, f"{ISSUE}903")])
    rows = _panel_rows(con, _panel_sql())
    assert [r["issue"] for r in rows] == [f"{ISSUE}901", f"{ISSUE}902", f"{ISSUE}903"]
    assert [r["state"] for r in rows] == ["past p85", "past p50", "within"]
    assert {(r["p50_hours"], r["p85_hours"]) for r in rows} == {(11.0, 18.0)}
    assert 99.9 <= rows[0]["age_hours"] <= 100.1
    few = _panel_rows(_db(issues=_history(SLE["min_sample"] - 1) + [_open(100)]), _panel_sql())
    assert [(r["state"], r["p85_hours"]) for r in few] == [("within", None)]  # no SLE below the minimum sample
    mapped = {
        k
        for o in panel["fieldConfig"]["overrides"]
        if o["matcher"]["options"] == "state"
        for p in o["properties"]
        if p["id"] == "mappings"
        for m in p["value"]
        for k in m["options"]
    }
    assert mapped == {"past p85", "past p50", "within"}


def test_dashboard_is_mounted_read_only_where_the_image_provider_reads():
    volumes = COMPOSE["services"]["grafana"]["volumes"]
    mount = "./dashboards/agent_item_aging.json:/etc/grafana/dashboards/pgdt/agent_item_aging.json:ro"
    assert mount in volumes
    assert (DIR / mount.split(":")[0]).resolve() == DASHBOARD_FILE.resolve()
    assert all(v.endswith(":ro") for v in volumes if v.startswith("./"))
