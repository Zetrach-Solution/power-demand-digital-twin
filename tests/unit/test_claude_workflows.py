"""The agent job's workflows (decision 0066; RUNBOOK.md, "Agent jobs"): who may start one, and what publish refuses. Read as YAML; nothing runs."""
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"


def _load(name):
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def _needs(job):
    n = job.get("needs") or []
    return {n} if isinstance(n, str) else set(n)


def test_every_job_after_admit_needs_it_in_both_workflows():
    for name in ("claude.yml", "claude_db.yml"):
        jobs = _load(name)["jobs"]
        assert jobs["admit"]["uses"] == "./.github/workflows/claude_admit.yml", name
        assert all("admit" in _needs(j) for k, j in jobs.items() if k != "admit"), name


def test_a_comment_starts_a_run_only_when_it_begins_with_the_trigger_and_only_on_agent_work():
    cond = " ".join(_load("claude.yml")["jobs"]["admit"]["if"].split())
    assert "startsWith(github.event.comment.body, '@claude')" in cond and "contains(github.event.comment.body" not in cond
    assert "github.event.issue.pull_request != null || contains(github.event.issue.labels.*.name, 'agent:work')" in cond


def test_admit_reads_the_trust_list_of_merge_gate_yaml_and_the_author_s_association():
    run = next(s for s in _load("claude_admit.yml")["jobs"]["admit"]["steps"] if s.get("id") == "who")["run"]
    assert "governance/policies/merge_gate.yaml" in run and ".project_lead_login" in run and ".bot_login" in run
    assert "OWNER|MEMBER|COLLABORATOR" in run
    gate = yaml.safe_load((ROOT / "governance" / "policies" / "merge_gate.yaml").read_text(encoding="utf-8"))
    assert gate["project_lead_login"] and gate["bot_login"] == "pgdt-agents[bot]"


def _action(name, job):
    return next(s for s in _load(name)["jobs"][job]["steps"] if str(s.get("uses", "")).startswith("anthropics/claude-code-action@"))


def test_the_model_is_denied_by_default_loads_no_project_settings_and_no_mcp_server_of_the_checkout():
    for name, job in (("claude.yml", "agent"), ("claude_db.yml", "work")):
        args = _action(name, job)["with"]["claude_args"]
        for flag in ("--permission-mode dontAsk", "--setting-sources user", "--strict-mcp-config"):
            assert flag in args, (name, flag)
        deny = args.split("--disallowedTools", 1)[1]
        for rule in ("Edit(/${{ github.workspace }}/.github/**)", "Edit(/${{ github.workspace }}/.claude/**)", "Edit(**/.gitattributes)",
                     "Edit(**/*.pyc)", "Edit(**/*.so)", "Bash(git push:*)", "Bash(gh:*)"):
            assert rule in deny, (name, rule)


def test_the_hosted_model_job_starts_with_harden_runner_blocking_egress():
    first = _load("claude.yml")["jobs"]["agent"]["steps"][0]
    assert first["uses"].startswith("step-security/harden-runner@")
    assert first["with"]["egress-policy"] == "block"
    hosts = first["with"]["allowed-endpoints"].split()
    assert "api.anthropic.com:443" in hosts and all(h.endswith(":443") for h in hosts)
    assert not any(h.startswith("*") for h in hosts)                         # no wildcard: every host by name


def test_publish_refuses_the_token_s_value_and_only_its_check_step_holds_the_secret():
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    holding = [s for s in steps if "secrets.CLAUDE_CODE_OAUTH_TOKEN" in str(s)]
    assert len(holding) == 1 and holding[0]["id"] == "check"
    run = holding[0]["run"]
    assert 'grep -qF -f <(printf \'%s\\n\' "$TOKEN")' in run and "PRIVATE KEY-----" in run
    assert "echo \"$TOKEN" not in run
    # The model's job holds no App token: only publish mints one.
    for name, job in (("claude.yml", "agent"), ("claude_db.yml", "work")):
        assert "create-github-app-token" not in str(_load(name)["jobs"][job]), name


def test_publish_is_a_workflow_run_workflow_of_both_agent_workflows_and_neither_calls_it():
    doc = _load("claude_publish.yml")
    on = doc.get("on", doc.get(True))
    assert set(on) == {"workflow_run"}                                       # no workflow_call: main's copy, by construction
    assert sorted(on["workflow_run"]["workflows"]) == sorted(_load(n)["name"] for n in ("claude.yml", "claude_db.yml"))
    assert on["workflow_run"]["types"] == ["completed"]
    job = doc["jobs"]["publish"]
    cond = " ".join(job["if"].split())
    # A run that succeeded, failed, was cancelled or timed out (#1924), of main only; never a skipped, neutral or startup-failed one.
    assert cond.startswith("""contains(fromJSON('["success", "failure", "cancelled", "timed_out"]'), github.event.workflow_run.conclusion) && """)
    assert " || " not in cond
    assert job["environment"] == "agent-job" and job["runs-on"] == "ubuntu-latest"
    assert job["permissions"] == {"actions": "read", "contents": "read", "pull-requests": "read"}
    get = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/download-artifact@"))["with"]
    assert get["run-id"] == "${{ github.event.workflow_run.id }}" and get["github-token"] == "${{ github.token }}"
    # Only a run that succeeded is published: `found` is set on success alone.
    first = job["steps"][0]
    assert first["id"] == "artifact" and first["env"]["CONCLUSION"] == "${{ github.event.workflow_run.conclusion }}"
    assert 'if [ "$CONCLUSION" = "success" ]; then' in first["run"] and first["run"].count("found=true") == 1
    # Every later step runs only when the triggering run made the artifact, or its model job stopped: a run with neither ends green.
    later = [" ".join(s["if"].split()) for s in job["steps"][1:]]
    assert all(c.startswith(("steps.artifact.outputs.found == 'true'", "(steps.artifact.outputs.stopped == 'true'")) for c in later), later
    # A stopped run takes no step that pushes: the checkout, the model's artifact, the check, the push and the no-commit branch need `found`.
    stopped = [s.get("id") or s.get("uses", "").split("@")[0] for s in job["steps"][1:] if "stopped" in s["if"]]
    assert stopped == ["admit", "actions/download-artifact", "result", "app_issue", "requeue"], stopped
    for name in ("claude.yml", "claude_db.yml"):
        text = (WF / name).read_text(encoding="utf-8")
        assert "publish" not in _load(name)["jobs"] and "claude_publish.yml" not in str(_load(name)["jobs"]), name
        assert "secrets:" not in text, name                                  # the token's value no longer passes to a called workflow


def test_the_database_route_is_dispatched_by_the_agents_app_so_its_completion_starts_publish():
    """Run 49606614688 (#1172): claude_db.yml dispatched with the job's GITHUB_TOKEN succeeded and started no claude_publish.yml, since
    GitHub starts no workflow for an event that token caused. The dispatch takes the agents App's token, actions write and nothing else."""
    job = _load("claude.yml")["jobs"]["database"]
    assert job["environment"] == "agent-job" and job["runs-on"] == "ubuntu-latest" and job["permissions"] == {}
    app, dispatch = job["steps"]
    publish = next(s for s in _load("claude_publish.yml")["jobs"]["publish"]["steps"] if s.get("id") == "app")
    assert app["id"] == "app" and app["uses"] == publish["uses"] and app["uses"].startswith("actions/create-github-app-token@")
    assert app["with"] == {"app-id": publish["with"]["app-id"], "private-key": "${{ secrets.PGDT_AGENTS_KEY_PEM }}", "permission-actions": "write"}
    assert dispatch["env"]["GH_TOKEN"] == "${{ steps.app.outputs.token }}" and "github.token" not in str(job)
    assert dispatch["run"].startswith("gh workflow run claude_db.yml ") and '--ref "$BASE"' in dispatch["run"]
    # The run is the agents App's, by the automatic route or by hand; no GITHUB_TOKEN-started run is let past the action.
    assert _action("claude_db.yml", "work")["with"]["allowed_bots"] == "pgdt-agents[bot]"


def test_admit_records_the_number_and_the_revision_flag_from_the_event_before_the_model_runs():
    admit = _load("claude_admit.yml")
    steps = admit["jobs"]["admit"]["steps"]
    upload = steps[-1]
    assert upload["uses"].startswith("actions/upload-artifact@") and upload["with"]["name"] == "admit-${{ github.run_id }}"
    assert "overwrite" not in upload["with"]                                 # a name is unique in a run: no later upload replaces it
    record = steps[-2]
    assert record["env"] == {"N": "${{ inputs.number }}", "REVISION": "${{ inputs.revision }}"}
    assert "'{number: $n, revision: $r}'" in record["run"]
    on = admit.get("on", admit.get(True))["workflow_call"]["inputs"]
    assert on["revision"]["type"] == "boolean" and on["revision"]["default"] is False
    assert _load("claude.yml")["jobs"]["admit"]["with"] == {"number": "${{ github.event.issue.number }}", "sender": "${{ github.event.sender.login }}",
                                                           "revision": "${{ github.event.issue.pull_request != null }}"}
    assert _load("claude_db.yml")["jobs"]["admit"]["with"] == {"number": "${{ fromJSON(inputs.issue) }}"}        # a dispatch is never a revision
    # The model's jobs write no revision flag: result.json holds the number (cross-checked) and the pull request's text.
    for name, job in (("claude.yml", "agent"), ("claude_db.yml", "work")):
        bundle = next(s for s in _load(name)["jobs"][job]["steps"] if "result.json" in str(s.get("run", "")))["run"]
        assert "'{number: $n, title: $t, body: $b, no_commit: $nc}'" in bundle and "revision" not in bundle, name


def test_publish_reads_its_number_and_revision_from_the_admit_artifact_never_from_result_json():
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    gets = [s["with"] for s in steps if str(s.get("uses", "")).startswith("actions/download-artifact@")]
    assert [(g.get("name"), g.get("artifact-ids"), g["path"]) for g in gets] == [
        ("agent-${{ github.event.workflow_run.id }}", None, "${{ runner.temp }}/agent"),
        (None, "${{ steps.admit.outputs.id }}", "${{ runner.temp }}/admit")]               # two folders: the model's cannot stand in for admit's
    result = next(s for s in steps if s.get("id") == "result")
    assert result["env"]["ADMIT"] == "${{ runner.temp }}/admit/admit.json"
    run = result["run"]
    assert '(.number | type == "number" and . == floor' in run and '(.revision | type == "boolean")' in run
    assert """n="$(jq -r '.number' "$ADMIT")"; r="$(jq -r '.revision' "$ADMIT")\"""" in run
    assert "'.number' \"$A/result.json\"" not in run and "'.revision' \"$A/result.json\"" not in run
    assert "names another issue than admit's" in run                         # a number of the model's that differs is refused
    readers = [s for s in steps if "N" in (s.get("env") or {})]
    assert [s.get("id") for s in readers] == ["check", None, "no_commit", "requeue"]   # the check, the push, the no-commit and re-queue branches
    for s in readers:
        assert s["env"]["N"] == "${{ steps.result.outputs.number }}"
        assert s["env"].get("REVISION", "${{ steps.result.outputs.revision }}") == "${{ steps.result.outputs.revision }}"
    push = readers[1]["run"]
    assert ".number" not in push and ".revision" not in push                  # the push step takes only the title and body from result.json
    assert "inputs." not in str(_load("claude_publish.yml"))


def test_publish_dates_admit_s_record_before_the_model_s_job_and_downloads_it_by_that_id_before_reading_it():
    """The model's job may hold the run's artifact token: a replaced admit-<run id> has a new id and a later created_at, and is refused."""
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    at = {s.get("id"): i for i, s in enumerate(steps)}
    download = next(i for i, s in enumerate(steps) if "artifact-ids" in (s.get("with") or {}))
    assert at["admit"] < download < at["result"]                              # dated, then downloaded by id, then read
    check = steps[at["admit"]]
    run = check["run"]
    assert 'artifacts?name=${name}' in run and "-eq 1 ] || fail" in run and ".expired | not" in run           # exactly one, not expired
    assert '"$RUNNER_TEMP/model_job.json"' in run and '[ "$c" -lt "$s" ] || fail' in run                      # created strictly before the job started
    assert 'echo "id=${id}" >> "$GITHUB_OUTPUT"' in run and "refused, nothing pushed" in run
    # The model's job of each workflow, by its name: claude.yml's `agent`, and claude_db.yml's `work` as the scaler knows it. The step
    # `artifact` picks it, from GitHub's jobs of the run, since a stopped run is told apart by that job too (#1924).
    pick = steps[at["artifact"]]
    scaler = (ROOT / "orchestration" / "runners" / "scaler.py").read_text(encoding="utf-8")
    prefix = re.search(r'^AGENT_WORK_JOB_PREFIX = "(.+)"$', scaler, re.M).group(1)
    assert pick["env"]["AGENT_JOB"] == "agent" and "name" not in _load("claude.yml")["jobs"]["agent"]
    assert pick["env"]["DB_JOB_PREFIX"] == prefix
    assert _load("claude_db.yml")["jobs"]["work"]["name"] == prefix + "${{ inputs.issue }}"
    assert "actions/runs/${RUN}/jobs" in pick["run"] and '> "$RUNNER_TEMP/model_job.json"' in pick["run"]
    assert ".github/workflows/claude.yml)" in pick["run"] and ".github/workflows/claude_db.yml)" in pick["run"]
    # Nothing before the dating step reads admit's record.
    assert all("admit.json" not in str(s) and "admit-" not in str(s.get("with", "")) for s in steps[: at["admit"]])


def test_publish_pushes_the_commits_as_made_since_the_required_check_is_not_strict():
    """No rebase when main moved during the run: the required check is not strict, so the pull request merges as it is and its checks run on
    the merge commit. A revision goes onto its branch as a fast-forward only. Every refusal runs on the commits that are pushed."""
    tf = (ROOT / "infra" / "terraform" / "github" / "main.tf").read_text(encoding="utf-8")
    assert re.search(r"^\s*strict_required_status_checks_policy\s*=\s*false\s*$", tf, re.M)    # the premise: strict, and a rebase is needed again
    assert not (ROOT / "governance" / "publish_rebase.py").exists()
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    run = next(s for s in steps if s.get("id") == "check")["run"]
    assert run.startswith("set -euo pipefail\n") and "${{" not in run
    assert "rebase" not in run.replace("No rebase", "")
    refused, ff = run.index('commits_refused "${fork}..${head}"'), run.index('[ "$REVISION" = "true" ] && [ "$fork" != "$(git rev-parse "$base")" ]')
    assert refused < ff < run.index('diff="$(git diff "${fork}...${head}")"')
    for refusal in ("a merge commit", "is authored or committed by", "protected paths:", "the diff is larger than 5 MB", "PRIVATE KEY-----"):
        assert refusal in run, refusal
    assert '{ echo "branch=${branch}"; echo "head=${head}"; } >> "$GITHUB_OUTPUT"' in run
    push = next(s for s in steps if "git push origin" in str(s.get("run", "")))
    assert not {"STATE", "ONTO", "FORK"} & set(push["env"])
    body = push["run"]
    assert "merge queue" not in body and "Rebased onto" not in body
    # Only a pull request that conflicts with main may go without auto-merge.
    assert '[ "$(gh pr view "$pr" --repo "$GITHUB_REPOSITORY" --json mergeable --jq .mergeable)" = "CONFLICTING" ] || exit 1' in body


def test_admit_lets_the_reviewer_app_ask_for_a_revision_of_an_agent_pull_request_only():
    """The automatic revision request (reviewer.yml, `revise`) is a comment of the reviewer App: admitted on an agent pull request, never on an issue."""
    run = next(s for s in _load("claude_admit.yml")["jobs"]["admit"]["steps"] if s.get("id") == "who")["run"]
    assert "reviewer=\"$(yq '.reviewer_login // \"\"' \"$f\")\"" in run
    assert 'if ! trusted "$sender" && ! { [ "$on_pr" = "true" ] && [ "$sender" = "${reviewer}[bot]" ]; }; then' in run
    assert 'trusted() { [ "$1" = "$lead" ] || [ "$1" = "$bot" ]; }' in run                  # the reviewer is no trusted author
    assert '[[ "$ref" == claude/* ]] || fail' in run                                        # and the pull request must be on an agent branch
    gate = yaml.safe_load((ROOT / "governance" / "policies" / "merge_gate.yaml").read_text(encoding="utf-8"))
    assert f"{gate['reviewer_login']}[bot]" == "pgdt-reviewer[bot]"
    action = _action("claude.yml", "agent")["with"]
    assert action["allowed_bots"].split(",") == ["pgdt-agents[bot]", "pgdt-reviewer[bot]"]
    assert "pgdt-reviewer" not in str(_action("claude_db.yml", "work")["with"])               # the database route is never a revision


def test_a_run_that_made_no_commit_fails_on_its_issue_and_loses_agent_work():
    """Issue #756: a run with no commit comments on its issue as the agents App, removes `agent:work` and fails, where it happened."""
    nc_if = "steps.artifact.outputs.found == 'true' && steps.result.outputs.no_commit == 'true'"
    # The model's jobs mark the run with a boolean only; they mint no token (test above), so publish does the writing.
    for name, job in (("claude.yml", "agent"), ("claude_db.yml", "work")):
        bundle = next(s for s in _load(name)["jobs"][job]["steps"] if "result.json" in str(s.get("run", "")))
        run = bundle["run"]
        assert 'count="$(git rev-list --count "${BASE_SHA}..HEAD")"' in run and '[ "$count" -gt 0 ] || nc=true' in run, name
        assert '--argjson nc "$nc"' in run and "EXEC_FILE" not in str(bundle), name
        assert "execution" not in run and "final" not in run and ".result" not in run, name   # the model's own message is never carried
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    at = {s.get("id"): i for i, s in enumerate(steps)}
    # No bundle, or the marker: either way nothing is published.
    result = steps[at["result"]]["run"]
    assert "[ ! -s \"$A/work.bundle\" ] || jq -e '.no_commit == true'" in result and 'echo "no_commit=${nc}"' in result
    for i in ("check", "app"):
        assert steps[at[i]]["if"] == "steps.artifact.outputs.found == 'true' && steps.result.outputs.no_commit == 'false'", i
    push = next(s for s in steps if "git push origin" in str(s.get("run", "")))
    assert push["if"] == "steps.artifact.outputs.found == 'true' && steps.result.outputs.no_commit == 'false'"
    # The no-commit branch: an issues and pull-requests token of the agents App (a revision run targets a pull request, #862),
    # by the same pin and App id as the push's token.
    app, token = steps[at["app"]], steps[at["app_issue"]]
    assert at["result"] < at["app_issue"] < at["no_commit"]
    # The stale-base (#1333) and stopped-run (#1924) branches use the same token; a stopped run's only after every step before it passed.
    assert " ".join(token["if"].split()) == ("(steps.artifact.outputs.stopped == 'true' && success()) || "
                                            "(steps.artifact.outputs.found == 'true' && (steps.result.outputs.no_commit == 'true' || "
                                            "(failure() && steps.check.outputs.stale == 'true')))")
    assert token["uses"] == app["uses"] and token["with"]["app-id"] == app["with"]["app-id"]
    assert {k: v for k, v in token["with"].items() if k.startswith("permission-")} == {"permission-issues": "write", "permission-pull-requests": "write"}
    step = steps[at["no_commit"]]
    assert step["if"] == nc_if and step["env"] == {"GH_TOKEN": "${{ steps.app_issue.outputs.token }}", "N": "${{ steps.result.outputs.number }}"}
    run = step["run"]
    assert run.startswith("set -euo pipefail\n") and "${{" not in run
    assert 'url="${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${RUN}"' in run
    # No model output is posted: the comment is fixed text and the run's link, and the step reads nothing of the model's artifact.
    assert "printf 'This agent run made no commit: %s\\n" in run and '"$url" > "$RUNNER_TEMP/no_commit.md"' in run
    for model_output in ("$A", "result.json", "work.bundle", ".final", "jq"):
        assert model_output not in run, model_output
    assert 'gh api "repos/${GITHUB_REPOSITORY}/issues/${N}/comments"' in run
    assert 'gh api -X DELETE "repos/${GITHUB_REPOSITORY}/issues/${N}/labels/agent%3Awork"' in run
    assert run.rstrip().endswith("exit 1")                                                 # the run concludes failure


def test_a_pull_request_links_its_issue_by_a_closing_keyword_from_the_template_or_from_publish():
    """Issue #1297: GitHub pre-fills a new pull request's body with the template, whose first line is `Closes #` (a partial delivery writes
    `Refs #n`); the agent job's pull request gets its keyword from publish, which writes its own body. The Project's built-in workflows do the rest."""
    lines = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "Closes #"
    assert [line for line in lines if line.startswith("## ")] == ["## Why", "## What changes", "## Acceptance", "## Cost"]
    run = next(s for s in _load("claude_publish.yml")["jobs"]["publish"]["steps"] if "gh pr create" in s.get("run", ""))["run"]
    assert "kw=Closes;" in run and "printf '\\n\\n%s #%s\\n' \"$kw\" \"$N\"" in run


def _bash():
    from bash_support import usable_bash
    bash = usable_bash()
    if not bash:
        pytest.skip("no usable bash")
    return bash


def _requeue_run(tmp_path, seen, at_work=True, **env):
    """Run the re-queue step's script under bash, `gh` replaced by a function that logs its arguments, lists `seen` earlier re-queues of the
    reason's marker, and shows the issue at work (open, `agent:work`) when `at_work`."""
    step = next(s for s in _load("claude_publish.yml")["jobs"]["publish"]["steps"] if s.get("id") == "requeue")
    log = tmp_path / "gh.log"
    fake = ('gh() { printf \'%s\\n\' "$*" >> "' + log.as_posix() + '"; case "$*" in *--paginate*) '
            'for ((i = 0; i < ' + str(seen) + '; i++)); do echo "$((i + 1))"; done ;; '
            '*"issues/1303 --jq"*) ' + ("echo agent:work" if at_work else ":") + ' ;; esac; }\n')
    env = {**os.environ, "N": "1303", "RUN": "42", "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r",
           "RUNNER_TEMP": tmp_path.as_posix(), "BOT": step["env"]["BOT"], "GH_TOKEN": "x", "STOPPED": "false", "HOW": "", "MINUTES": "", **env}
    r = subprocess.run([_bash(), "-c", fake + step["run"]], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 1, r.stderr                                        # the publish run concludes failure, loud where it happened
    return log.read_text(encoding="utf-8").splitlines(), (tmp_path / "requeue.md").read_text(encoding="utf-8")


def test_commits_that_no_longer_apply_to_main_requeue_the_issue_once_then_ask_a_person(tmp_path):
    """Issue #1333: #1303's commits did not apply to a main that six merges had moved, and nothing asked again for 41 hours. The replay's
    refusal marks the check step `stale`; the step `requeue` then moves `agent:work` back to `agent:ready` once, and adds `needs-human` the
    next time. The count is the agents App's comments that carry the marker, GitHub's own record (no label to declare)."""
    steps = _load("claude_publish.yml")["jobs"]["publish"]["steps"]
    at = {s.get("id"): i for i, s in enumerate(steps)}
    check = steps[at["check"]]["run"]
    assert ('|| { echo "stale=true" >> "$GITHUB_OUTPUT"; fail "the commits do not apply to ${base} as it is now: '
            'the issue is queued again once, then needs-human"; }') in check
    assert check.count("stale=true") == 1                                     # only the replay's refusal; every other refusal stays final
    step = steps[at["requeue"]]
    assert at["check"] < at["app_issue"] < at["no_commit"] < at["requeue"] == len(steps) - 1
    assert " ".join(step["if"].split()) == ("(steps.artifact.outputs.stopped == 'true' && success()) || "
                                           "(steps.artifact.outputs.found == 'true' && failure() && steps.check.outputs.stale == 'true')")
    assert step["env"] == {"GH_TOKEN": "${{ steps.app_issue.outputs.token }}", "N": "${{ steps.result.outputs.number }}", "BOT": "pgdt-agents[bot]",
                           "STOPPED": "${{ steps.artifact.outputs.stopped }}", "HOW": "${{ steps.artifact.outputs.how }}",
                           "MINUTES": "${{ steps.artifact.outputs.minutes }}"}
    gate = yaml.safe_load((ROOT / "governance" / "policies" / "merge_gate.yaml").read_text(encoding="utf-8"))
    assert step["env"]["BOT"] == gate["bot_login"]                           # the account the dispatcher trusts to have added agent:ready
    run = step["run"]
    assert run.startswith("set -euo pipefail\n") and "${{" not in run
    assert 'select(.user.login == \\"${BOT}\\" and (.body | contains(\\"${marker}\\")))' in run    # only the App's own marked comments count
    for model_output in ("$A", "result.json", "work.bundle"):
        assert model_output not in run, model_output

    (tmp_path / "first").mkdir()
    calls, body = _requeue_run(tmp_path / "first", 0)
    assert calls[0].startswith("api --paginate repos/o/r/issues/1303/comments") and calls[1].startswith("api repos/o/r/issues/1303 --jq")
    assert calls[2:] == ["api repos/o/r/issues/1303/comments -F body=@" + (tmp_path / "first").as_posix() + "/requeue.md",
                         "api -X DELETE repos/o/r/issues/1303/labels/agent%3Awork",           # off first: the dispatcher skips an issue still at work
                         "api repos/o/r/issues/1303/labels -f labels[]=agent:ready"]
    assert "https://github.com/o/r/actions/runs/42" in body and "<!-- pgdt-stale-base-requeue -->" in body
    assert "no longer apply to main" in body and "a second such refusal adds `needs-human`" in body

    (tmp_path / "second").mkdir()
    calls, body = _requeue_run(tmp_path / "second", 1)
    assert calls[-2:] == ["api -X DELETE repos/o/r/issues/1303/labels/agent%3Awork", "api repos/o/r/issues/1303/labels -f labels[]=needs-human"]
    assert not any("agent:ready" in c for c in calls)
    assert "<!-- pgdt-stale-base-requeue -->" not in body and "needs-human" in body   # the count stays at one: later refusals ask a person


def test_a_model_job_that_stopped_reports_on_its_issue_and_requeues_it_once_then_asks_a_person(tmp_path):
    """Issue #1924: the database job of run 51412254124 reached its 60-minute limit and was cancelled; no later step of a job runs after its
    own time limit, so the run left no comment, no branch, and `agent:work` on the issue. The run that follows the completed one reports
    it: the same step as the stale base, with a marker of its own, so one stop re-queues the issue and the next asks a person."""
    (tmp_path / "first").mkdir()
    calls, body = _requeue_run(tmp_path / "first", 0, STOPPED="true", HOW="cancelled", MINUTES="60")
    assert calls[0].startswith("api --paginate repos/o/r/issues/1303/comments") and "pgdt-stopped-run-requeue" in calls[0]
    assert calls[-2:] == ["api -X DELETE repos/o/r/issues/1303/labels/agent%3Awork", "api repos/o/r/issues/1303/labels -f labels[]=agent:ready"]
    assert body.startswith("This agent run was cancelled after 60 minutes (the job's time limit, or by hand) and published nothing: "
                           "https://github.com/o/r/actions/runs/42\n")
    assert "<!-- pgdt-stopped-run-requeue -->" in body and "<!-- pgdt-stale-base-requeue -->" not in body   # a budget of its own

    (tmp_path / "failed").mkdir()
    calls, body = _requeue_run(tmp_path / "failed", 0, STOPPED="true", HOW="failure", MINUTES="")
    assert body.startswith("This agent run failed and published nothing: https://github.com/o/r/actions/runs/42\n")

    (tmp_path / "second").mkdir()
    calls, body = _requeue_run(tmp_path / "second", 1, STOPPED="true", HOW="timed_out", MINUTES="61")
    assert calls[-1] == "api repos/o/r/issues/1303/labels -f labels[]=needs-human" and not any("agent:ready" in c for c in calls)
    assert body.startswith("This agent run timed out after 61 minutes and published nothing, a second time on this issue:")
    assert "<!-- pgdt-stopped-run-requeue -->" not in body

    # A pull request's revision run, or an issue a person took off the queue: the comment alone, no label, no retry spent.
    (tmp_path / "off").mkdir()
    calls, body = _requeue_run(tmp_path / "off", 0, at_work=False, STOPPED="true", HOW="cancelled", MINUTES="60")
    assert not any("/labels" in c for c in calls) and calls[-1].startswith("api repos/o/r/issues/1303/comments -F")
    assert "<!-- pgdt-stopped-run-requeue -->" not in body and "labels are left as they are" in body


def _artifact_step(tmp_path, conclusion, jobs, artifacts=0, path=".github/workflows/claude_db.yml"):
    """Run the step `artifact` under bash, `gh` answering the run's jobs and its agent artifact count; returns its outputs."""
    step = next(s for s in _load("claude_publish.yml")["jobs"]["publish"]["steps"] if s.get("id") == "artifact")
    (tmp_path / "api_jobs.json").write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
    fake = ('gh() { case "$*" in *"/jobs?"*) cat "' + (tmp_path / "api_jobs.json").as_posix() + '" ;; '
            '*"/artifacts?"*) echo ' + str(artifacts) + ' ;; esac; }\n')
    out = tmp_path / "out"
    env = {**os.environ, "RUN": "42", "GITHUB_REPOSITORY": "o/r", "RUNNER_TEMP": tmp_path.as_posix(), "GITHUB_OUTPUT": out.as_posix(),
           "GH_TOKEN": "x", "CONCLUSION": conclusion, "WF_PATH": path, "AGENT_JOB": step["env"]["AGENT_JOB"],
           "DB_JOB_PREFIX": step["env"]["DB_JOB_PREFIX"]}
    r = subprocess.run([_bash(), "-c", fake + step["run"]], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())


@pytest.mark.skipif(not shutil.which("jq"), reason="the jq CLI, as on GitHub's ubuntu-latest runner")
def test_the_artifact_step_tells_a_published_run_from_a_stopped_one_by_github_s_record_of_the_model_job(tmp_path):
    db = "agent job: the model's work on issue #1924"
    ran = {"name": db, "runner_name": "esi-db-1", "conclusion": "cancelled",
           "started_at": "2026-12-23T01:00:00Z", "completed_at": "2026-12-23T02:00:05Z"}
    admit = {"name": "admit / admit", "runner_name": "GitHub Actions 1", "conclusion": "success"}
    cases = {
        "published": ("success", [admit, {**ran, "conclusion": "success"}], 1, {"found": "true", "stopped": "false"}),
        "no artifact": ("success", [admit], 0, {"found": "false", "stopped": "false"}),
        "time limit": ("cancelled", [admit, ran], 0, {"found": "false", "stopped": "true", "how": "cancelled", "minutes": "60"}),
        "failed": ("failure", [admit, {**ran, "conclusion": "failure"}], 0, {"found": "false", "stopped": "true", "how": "failure", "minutes": "60"}),
        # cancelled while it waited in the issue's concurrency group: no runner, and the run that replaced it is on its way
        "never ran": ("cancelled", [admit, {**ran, "runner_name": None, "started_at": None}], 0, {"found": "false", "stopped": "false"}),
        # admit refused the sender: the model's job was skipped, and an untrusted comment must not move the issue's labels
        "refused": ("failure", [{**admit, "conclusion": "failure"}, {**ran, "conclusion": "skipped", "runner_name": ""}], 0,
                    {"found": "false", "stopped": "false"}),
    }
    for name, (conclusion, jobs, artifacts, want) in cases.items():
        (tmp_path / name).mkdir()
        assert _artifact_step(tmp_path / name, conclusion, jobs, artifacts) == want, name
    # claude.yml's model job is `agent`, by that name alone.
    (tmp_path / "hosted").mkdir()
    got = _artifact_step(tmp_path / "hosted", "cancelled", [admit, {**ran, "name": "agent"}], path=".github/workflows/claude.yml")
    assert got["stopped"] == "true"
