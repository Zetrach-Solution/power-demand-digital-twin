"""Incident issues for red on main (issues #747 and #577; .github/workflows/incident_main_red.yml; RUNBOOK.md, "Incident issues"). Read as YAML; nothing runs."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


DOC = _load(WF / "incident_main_red.yml")
ON = DOC.get("on", DOC.get(True))          # PyYAML reads the key `on` as True
JOB = DOC["jobs"]["incident"]
STEPS = {s["id"] if "id" in s else "script": s for s in JOB["steps"]}
APP, SCRIPT = STEPS["app"], STEPS["script"]
RED = "contains(fromJSON('[\"failure\", \"timed_out\", \"startup_failure\"]'), github.event.workflow_run.conclusion)"


def _runs():
    return [s["run"] for job in DOC["jobs"].values() for s in job.get("steps", []) if "run" in s]


def test_it_watches_gates_the_full_unit_suite_and_build_images_by_their_names_on_main_when_they_complete():
    assert list(ON) == ["workflow_run"]
    trigger = ON["workflow_run"]
    watched = [_load(WF / f)["name"] for f in ("gates.yml", "full_suite.yml", "build_images.yml")]
    assert trigger["workflows"] == watched == ["gates", "full unit suite", "build images"]
    assert trigger["types"] == ["completed"]
    assert trigger["branches"] == ["main"]


def test_every_workflow_the_red_on_main_alert_requires_opens_an_incident():
    dora = _load(ROOT / "orchestration" / "devlake" / "dora.yml")
    assert set(dora["alerts"]["required_workflows_on_main"]) <= set(ON["workflow_run"]["workflows"])


def test_only_a_run_of_main_as_it_is_is_taken_a_push_or_the_nightly_never_a_dispatch():
    assert JOB["if"] == "contains(fromJSON('[\"push\", \"schedule\"]'), github.event.workflow_run.event)"


def test_the_token_writes_issues_and_reads_contents_and_actions_and_nothing_else():
    assert DOC["permissions"] == {"issues": "write", "contents": "read", "actions": "read"}
    assert all("permissions" not in job for job in DOC["jobs"].values())


def test_it_runs_on_a_github_hosted_runner_with_no_checkout_and_one_pinned_action():
    for job in DOC["jobs"].values():
        assert job["runs-on"] == "ubuntu-latest"
        uses = [s["uses"] for s in job.get("steps", []) if "uses" in s]
        assert len(uses) == 1 and re.fullmatch(r"actions/create-github-app-token@[0-9a-f]{40}", uses[0]), uses
        assert not [u for u in uses if "checkout" in u]


def test_the_agents_app_token_is_made_on_a_red_run_only_may_write_issues_only_and_its_failure_still_records_the_incident():
    publish = _load(WF / "claude_publish.yml")["jobs"]["publish"]
    app_steps = [s for s in publish["steps"] if "create-github-app-token" in s.get("uses", "")]
    assert JOB["environment"] == publish["environment"] == "agent-job"          # the environment that holds PGDT_AGENTS_KEY_PEM, main only
    assert APP["uses"] == app_steps[0]["uses"]                                   # the same pin as the workflow that already uses it
    assert APP["if"] == RED and APP["continue-on-error"] is True
    assert APP["with"] == {"app-id": app_steps[0]["with"]["app-id"], "private-key": "${{ secrets.PGDT_AGENTS_KEY_PEM }}", "permission-issues": "write"}


def test_no_expression_is_interpolated_inside_a_run_script():
    runs = _runs()
    assert runs
    for run in runs:
        assert "${{" not in run, run
        assert not re.search(r"github\.event\.workflow_run\.", run), run
    env = SCRIPT["env"]
    assert env["GH_TOKEN"] == "${{ github.token }}" and env["APP_TOKEN"] == "${{ steps.app.outputs.token }}"
    assert env["WORKFLOW"] == "${{ github.event.workflow_run.name }}" and env["HEAD_SHA"] == "${{ github.event.workflow_run.head_sha }}"


def test_the_label_is_the_one_devlake_reads_as_its_incident_source():
    dora = _load(ROOT / "orchestration" / "devlake" / "dora.yml")
    assert SCRIPT["env"]["LABEL"] == dora["dora"]["incidents"]["issue_label"] == "incident/main-red"


def test_the_queue_label_is_the_one_decision_0078_names():
    decision = (ROOT / "docs" / "decisions" / "0078-agent-jobs-are-dispatched-and-revised-by-github-events.md").read_text(encoding="utf-8")
    assert SCRIPT["env"]["QUEUE"] == "agent:ready" and "An issue is queued with `agent:ready`" in decision


def test_red_opens_or_comments_and_green_closes_the_workflow_s_one_issue():
    run = SCRIPT["run"]
    assert 'title="Red on main: ${WORKFLOW}"' in run
    assert "failure|timed_out|startup_failure)" in run and "success)" in run
    assert 'gh label create "$LABEL"' in run and "|| true" in run
    assert 'labels=(--label "$LABEL")' in run and 'gh issue create --title "$title" "${labels[@]}" --body-file "$body"' in run
    assert 'gh issue comment "$open"' in run and 'gh issue close "$open" --comment' in run and "${HEAD_SHA}" in run
    assert 'gh run view "$RUN_ID" --json jobs' in run
    assert 'gh run view "$RUN_ID" --log-failed | tail -n 30' in run
    assert "'````text'" in run and "${RUN_URL}" in run


def test_only_a_new_incident_is_queued_by_the_app_with_a_task_and_a_comment_never_queues_again():
    run = SCRIPT["run"]
    comment, new = run.split('gh issue comment "$open"', 1)[1].split("else", 1)
    assert "QUEUE" not in comment and "APP_TOKEN" not in comment                   # a further red run only comments, with the job's token
    assert '"## Task"' in new and "never skipped, deleted or" in new               # the agent job's spec
    queued = new.split('if [ -n "${APP_TOKEN:-}" ]; then', 1)[1].split("else", 1)[0]
    assert 'export GH_TOKEN="$APP_TOKEN"' in queued and 'labels+=(--label "$QUEUE")' in queued
    assert new.index('export GH_TOKEN="$APP_TOKEN"') < new.index("gh issue create")   # the App is the issue's author
    assert "not queued for an agent job" in new                                     # no App token: recorded, not queued
