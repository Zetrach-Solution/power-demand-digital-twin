"""The agent work queue's dispatcher, .github/workflows/agent_dispatch.yml (RUNBOOK.md, "Agent jobs"): its triggers, its one-at-a-time
concurrency, the cap's source, its token and what its script reads and writes. Read as YAML and text; nothing runs."""
import json
import os
import pathlib
import re
import subprocess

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


# ---- release (#1334): the script itself, run under node against GitHub's REST payloads with a stand-in `github` -------------------------
# The issue objects have the shape GET issues/{n}/dependencies/blocking and .../blocked_by return (recorded from #1328's on 2026-12-21),
# cut to the fields the script reads; the numbers and bodies are this test's own.
HARNESS = r"""
const fs = require('fs');
const script = fs.readFileSync(process.argv[2], 'utf8');
const fx = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const byNumber = Object.fromEntries(fx.issues.map((i) => [i.number, i]));
const calls = [];
const github = {
  rest: {
    actions: { listWorkflowRuns: async () => ({ data: { total_count: 0 } }) },
    issues: {
      listForRepo: 'listForRepo', listEvents: 'listEvents',
      get: async ({ issue_number }) => ({ data: byNumber[issue_number] }),
      addLabels: async ({ issue_number, labels }) => { calls.push(['add', issue_number, labels]); },
      removeLabel: async ({ issue_number, name }) => { calls.push(['remove', issue_number, name]); },
    },
  },
  paginate: async (route, p) => {
    if (route === 'listForRepo') return [];
    const m = /^GET \/repos\/\{owner\}\/\{repo\}\/issues\/\{issue_number\}\/dependencies\/(blocking|blocked_by)$/.exec(route);
    if (!m) throw new Error(`unexpected route ${route}`);
    calls.push([m[1], p.issue_number]);
    return (fx[m[1]][p.issue_number] || []).map((n) => byNumber[n]);
  },
};
const core = { info() {}, notice() {}, warning() {} };
const context = { repo: { owner: 'o', repo: 'r' }, eventName: fx.event, payload: { action: fx.action, issue: { number: fx.closed } } };
const AsyncFunction = (async () => {}).constructor;
new AsyncFunction('github', 'context', 'core', script)(github, context, core)
  .then(() => process.stdout.write(JSON.stringify(calls)), (e) => { console.error(e); process.exit(1); });
"""


def _issue(number, state="open", labels=(), login="pgdt-agents[bot]", body="## Goal\nx\n\n## Acceptance\n- y\n"):
    return {"number": number, "state": state, "labels": [{"name": n} for n in labels], "user": {"login": login},
            "author_association": "CONTRIBUTOR", "body": body}


def _release(tmp_path, closed, issues, blocking, blocked_by, event="issues", action="closed"):
    from node_required import require_node
    node = require_node()
    (tmp_path / "script.js").write_text(SCRIPT, encoding="utf-8")
    (tmp_path / "harness.js").write_text(HARNESS, encoding="utf-8")
    fx = {"closed": closed, "event": event, "action": action, "issues": issues,
          "blocking": {str(k): v for k, v in blocking.items()}, "blocked_by": {str(k): v for k, v in blocked_by.items()}}
    (tmp_path / "fx.json").write_text(json.dumps(fx), encoding="utf-8")
    env = {**os.environ, "CAP": "0", "LEAD": "Zhihua-Zhong", "BOT": "pgdt-agents[bot]"}   # cap 0: the queue starts nothing here
    r = subprocess.run([node, str(tmp_path / "harness.js"), str(tmp_path / "script.js"), str(tmp_path / "fx.json")],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_closing_a_blocker_releases_only_the_spec_d_dependants_that_wait_for_nothing_else(tmp_path):
    issues = [
        _issue(10, state="closed"), _issue(11, state="closed"), _issue(12), _issue(13),
        _issue(20),                                                              # its other blocker #11 is closed too: released
        _issue(21),                                                              # #12 still blocks it
        _issue(22, body="### Done when\nz\n\n### Dependencies\nBlocked by #13\n"),  # the form's line names #13, open
        _issue(23, labels=["agent:work"]), _issue(24, labels=["agent:ready"]), _issue(25, labels=["needs-human"]),
        _issue(26, body="Something to look at, one day."),                       # no spec
        _issue(27, login="someone-else"),                                        # a stranger's issue: never queued by the App
        _issue(28, state="closed"),
        _issue(29, login="Zhihua-Zhong", body="### Why\nx\n\n### Done when\n- y\n"),   # the issue form's shape, by the project lead
    ]
    blocking = {10: [20, 21, 22, 23, 24, 25, 26, 27, 28, 29]}
    blocked_by = {20: [10, 11], 21: [10, 12], 22: [10], 29: [10]}
    calls = _release(tmp_path, 10, issues, blocking, blocked_by)
    assert [c for c in calls if c[0] == "add"] == [["add", 20, ["agent:ready"]], ["add", 29, ["agent:ready"]]]
    assert ["blocking", 10] in calls and not [c for c in calls if c[0] == "remove"]
    # Only the candidates are asked for their blockers: no call for a dependant that is closed, labelled, no spec or a stranger's.
    assert sorted(c[1] for c in calls if c[0] == "blocked_by") == [20, 21, 22, 29]


def test_a_labelled_or_slot_freed_run_reads_no_dependants(tmp_path):
    issues = [_issue(10, state="closed"), _issue(20)]
    for event, action in (("issues", "labeled"), ("workflow_run", "completed")):
        (tmp_path / event).mkdir()
        calls = _release(tmp_path / event, 10, issues, {10: [20]}, {20: [10]}, event=event, action=action)
        assert calls == [], (event, calls)
