"""Dependabot's patch and minor updates are approved and set to auto-merge (.github/workflows/dependabot_auto_merge.yml). Read as YAML; nothing runs."""
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
DOC = yaml.safe_load((WF / "dependabot_auto_merge.yml").read_text(encoding="utf-8"))
ON = DOC.get("on", DOC.get(True))          # PyYAML reads the key `on` as True
JOB = DOC["jobs"]["auto-merge"]
STEPS = {s.get("id", s["name"]): s for s in JOB["steps"]}
PATCH_OR_MINOR = "steps.meta.outputs.update-type == 'version-update:semver-patch' || steps.meta.outputs.update-type == 'version-update:semver-minor'"


def test_it_runs_main_s_copy_for_dependabot_s_own_pull_requests_into_main_and_checks_out_nothing():
    assert list(ON) == ["pull_request_target"] and ON["pull_request_target"]["types"] == ["opened", "synchronize", "reopened"]
    cond = " ".join(JOB["if"].split())
    for clause in ("github.event.pull_request.user.login == 'dependabot[bot]'", "github.event.pull_request.head.repo.full_name == github.repository",
                   "github.event.pull_request.base.ref == github.event.repository.default_branch"):
        assert clause in cond, clause
    uses = [s["uses"].split("@")[0] for s in JOB["steps"] if "uses" in s]
    assert uses == ["dependabot/fetch-metadata", "actions/create-github-app-token", "actions/create-github-app-token"]
    assert JOB["runs-on"] == "ubuntu-latest"


def test_the_job_s_own_token_only_reads_and_the_app_tokens_are_made_for_a_patch_or_minor_update_of_dependabot_s_commits_only():
    assert DOC["permissions"] == {} and JOB["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert " ".join(STEPS["commits"]["if"].split()) == "${{ " + PATCH_OR_MINOR + " }}"
    check = STEPS["commits"]["run"]
    assert '.author.login != "dependabot[bot]" or .commit.verification.verified != true' in check and "--paginate" in check
    assert 'echo "ok=true" >> "$GITHUB_OUTPUT"' in check and check.index('[ "$now" != "$HEAD_SHA" ]') < check.index("ok=true")
    assert STEPS["reviewer"]["if"] == "${{ steps.commits.outputs.ok == 'true' }}"
    assert STEPS["agents"]["if"] == "${{ steps.reviewer.outcome == 'success' }}"
    assert "${{" not in check


def test_the_reviewer_app_approves_the_head_that_was_read():
    app = STEPS["reviewer"]["with"]
    assert app["private-key"] == "${{ secrets.PGDT_REVIEWER_KEY_PEM }}" and app["permission-pull-requests"] == "write" and len(app) == 3
    approve = next(s for s in JOB["steps"] if "event=APPROVE" in s.get("run", ""))
    assert approve["env"]["GH_TOKEN"] == "${{ steps.reviewer.outputs.token }}" and '-f commit_id="$HEAD_SHA"' in approve["run"]
    assert JOB["env"]["HEAD_SHA"] == "${{ github.event.pull_request.head.sha }}"


def test_the_agents_app_turns_auto_merge_on_with_the_ruleset_s_only_merge_method_for_the_head_that_was_read():
    publish = yaml.safe_load((WF / "claude_publish.yml").read_text(encoding="utf-8"))["jobs"]["publish"]
    publish_app = next(s for s in publish["steps"] if "create-github-app-token" in s.get("uses", ""))["with"]
    app = STEPS["agents"]["with"]
    assert app["app-id"] == publish_app["app-id"] and app["private-key"] == "${{ secrets.PGDT_AGENTS_KEY_PEM }}"
    assert JOB["environment"] == publish["environment"] == "agent-job"         # the environment that holds the agents App's key, main only
    methods = re.search(r"allowed_merge_methods\s*=\s*\[([^\]]*)\]", (ROOT / "infra" / "terraform" / "github" / "main.tf").read_text(encoding="utf-8"))
    assert methods and re.findall(r'"(\w+)"', methods.group(1)) == ["merge"]
    merge = next(s for s in JOB["steps"] if "gh pr merge" in s.get("run", ""))
    assert merge["env"]["GH_TOKEN"] == "${{ steps.agents.outputs.token }}"
    assert 'gh pr merge "$PR" --repo "$REPO" --auto --merge --match-head-commit "$HEAD_SHA"' in merge["run"]


def test_a_major_update_is_left_for_a_person():
    notice = next(s for s in JOB["steps"] if "a person decides" in s.get("run", "") and "update-type" in s.get("if", ""))
    assert "version-update:semver-major" not in str(DOC)
    assert "!= 'version-update:semver-patch' && steps.meta.outputs.update-type != 'version-update:semver-minor'" in notice["if"]
