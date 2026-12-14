"""The agent work queue's dispatcher, .github/workflows/agent_dispatch.yml (RUNBOOK.md, "Agent jobs"): its triggers, its one-at-a-time
concurrency, the cap's source, its token and what its script reads and writes. Read as YAML and text; nothing runs."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _load(name):
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


DOC = _load("agent_dispatch.yml")
JOB = DOC["jobs"]["dispatch"]


def _step(prefix):
    return next(s for s in JOB["steps"] if str(s.get("uses", "")).startswith(prefix))


SCRIPT = _step("actions/github-script@")["with"]["script"]


def test_it_answers_events_only_and_never_a_schedule():
    on = DOC.get("on", DOC.get(True))
    assert set(on) == {"issues", "workflow_run", "workflow_dispatch"}        # decision 0070, point 2: no `schedule:`
    assert on["issues"]["types"] == ["labeled", "closed"]
    # A slot frees when a run of either agent workflow completes: the same pair claude_publish.yml follows.
    names = sorted(_load(n)["name"] for n in ("claude.yml", "claude_db.yml"))
    assert sorted(on["workflow_run"]["workflows"]) == names and on["workflow_run"]["types"] == ["completed"]
    cond = JOB["if"]
    assert "github.event.label.name == 'agent:ready'" in cond and "github.event.action == 'closed'" in cond


def test_one_dispatcher_at_a_time_and_a_waiting_run_is_never_cancelled_mid_flight():
    assert "concurrency" not in DOC                                          # job level: a skipped run never takes the group
    assert JOB["concurrency"] == {"group": "agent-dispatch", "cancel-in-progress": False}


def test_the_cap_is_the_repository_variable_and_in_flight_counts_both_agent_workflows():
    env = _step("actions/github-script@")["env"]
    assert env["CAP"] == "${{ vars.AGENT_JOB_MAX_RUNNING || '3' }}"
    assert "['claude.yml', 'claude_db.yml']" in SCRIPT and "listWorkflowRuns" in SCRIPT
    statuses = re.search(r"for \(const status of \[([^\]]+)\]\)", SCRIPT).group(1)
    assert {s.strip(" '") for s in statuses.split(",")} == {"requested", "queued", "pending", "waiting", "in_progress"}
    assert "if (running >= cap) break;" in SCRIPT and "Number.isInteger(cap)" in SCRIPT


def test_it_releases_on_native_blocked_by_and_on_the_issue_form_s_blocked_by_lines():
    assert "GET /repos/{owner}/{repo}/issues/{issue_number}/dependencies/blocked_by" in SCRIPT
    form = (ROOT / ".github" / "ISSUE_TEMPLATE" / "agent_work.yml").read_text(encoding="utf-8")
    assert "`Blocked by #N`" in form                                         # the convention the script also reads
    assert "Blocked by #(\\d+)" in SCRIPT
    assert "sort: 'created', direction: 'asc'" in SCRIPT                     # oldest first


def test_it_swaps_ready_for_work_and_only_for_an_issue_a_trusted_account_queued():
    assert "labels: ['agent:work']" in SCRIPT and "name: 'agent:ready'" in SCRIPT
    assert "e.label?.name === 'agent:ready'" in SCRIPT and "trusted.includes(by)" in SCRIPT
    trust = next(s for s in JOB["steps"] if s.get("id") == "trust")["run"]
    assert "governance/policies/merge_gate.yaml" in trust and ".project_lead_login" in trust and ".bot_login" in trust
    env = _step("actions/github-script@")["env"]
    assert env["LEAD"] == "${{ steps.trust.outputs.lead }}" and env["BOT"] == "${{ steps.trust.outputs.bot }}"


def test_its_token_is_the_agents_app_s_with_issues_and_actions_only():
    assert DOC["permissions"] == {} and JOB["permissions"] == {"contents": "read"}
    assert JOB["environment"] == "agent-job" and JOB["runs-on"] == "ubuntu-latest"
    app = _step("actions/create-github-app-token@")["with"]
    publish = next(s for s in _load("claude_publish.yml")["jobs"]["publish"]["steps"] if s.get("id") == "app")["with"]
    assert app["app-id"] == publish["app-id"] and app["private-key"] == "${{ secrets.PGDT_AGENTS_KEY_PEM }}"
    assert {k for k in app if k.startswith("permission-")} == {"permission-issues", "permission-actions"}
    assert app["permission-issues"] == "write" and app["permission-actions"] == "read"
    assert _step("actions/github-script@")["with"]["github-token"] == "${{ steps.app.outputs.token }}"


def test_the_queue_label_is_declared_with_the_others():
    tf = (ROOT / "infra" / "terraform" / "github" / "main.tf").read_text(encoding="utf-8")
    assert re.search(r'^\s*"agent:ready"\s*=\s*\{', tf, re.M) and re.search(r'^\s*"agent:work"\s*=\s*\{', tf, re.M)
