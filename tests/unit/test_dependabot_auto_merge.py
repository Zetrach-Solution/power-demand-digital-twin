"""Dependabot's patch and minor updates of pip, uv, npm and docker are approved and set to auto-merge (.github/workflows/dependabot_auto_merge.yml);
every GitHub Actions update is left for a person (#1250). Read as YAML; nothing runs."""
import ast
import datetime
import itertools
import json
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
DOC = yaml.safe_load((WF / "dependabot_auto_merge.yml").read_text(encoding="utf-8"))
ON = DOC.get("on", DOC.get(True))          # PyYAML reads the key `on` as True
JOB = DOC["jobs"]["auto-merge"]
STEPS = {s.get("id", s["name"]): s for s in JOB["steps"]}
IN_SCOPE = ("(steps.meta.outputs.update-type == 'version-update:semver-patch' || steps.meta.outputs.update-type == 'version-update:semver-minor')"
            " && contains(fromJSON('[\"pip\", \"uv\", \"npm_and_yarn\", \"docker\"]'), steps.meta.outputs.package-ecosystem)")
OUT_OF_SCOPE = next(s for s in JOB["steps"] if "a person decides" in s.get("run", "") and "update-type" in s.get("if", ""))
# fetch-metadata's package-ecosystem is the second part of Dependabot's branch name, dependabot/<ecosystem>/...; each ecosystem of
# .github/dependabot.yml under that name.
BRANCH_NAME = {"pip": "pip", "uv": "uv", "npm": "npm_and_yarn", "docker": "docker", "docker-compose": "docker_compose", "github-actions": "github_actions"}
UPDATE_TYPES = ["version-update:semver-patch", "version-update:semver-minor", "version-update:semver-major", ""]


def _evaluate(expression: str, ecosystem: str, update_type: str) -> bool:
    """The step condition, for one pull request: the few operators it uses, translated to a Python expression of literals and evaluated."""
    body = " ".join(expression.split())
    assert body.startswith("${{ ") and body.endswith(" }}"), body
    body = body[4:-3]
    body = re.sub(r"contains\(fromJSON\('(\[[^\]]*\])'\), steps\.meta\.outputs\.package-ecosystem\)",
                  lambda m: repr(ecosystem) + " in " + repr(json.loads(m.group(1))), body)
    body = body.replace("steps.meta.outputs.update-type", repr(update_type))
    body = body.replace("&&", " and ").replace("||", " or ").replace("!(", " not (")
    tree = ast.parse(body.strip(), mode="eval")
    allowed = (ast.Expression, ast.BoolOp, ast.UnaryOp, ast.Compare, ast.Constant, ast.List, ast.And, ast.Or, ast.Not, ast.Eq, ast.In, ast.Load)
    assert all(isinstance(node, allowed) for node in ast.walk(tree)), body
    return bool(eval(compile(tree, "<if>", "eval"), {"__builtins__": {}}))  # noqa: S307 - literals and boolean operators only, checked above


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
    assert " ".join(STEPS["commits"]["if"].split()) == "${{ " + IN_SCOPE + " }}"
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
    assert "version-update:semver-major" not in str(DOC)
    assert " ".join(OUT_OF_SCOPE["if"].split()) == "${{ !(" + IN_SCOPE + ") }}"
    for ecosystem in BRANCH_NAME.values():
        assert not _evaluate(STEPS["commits"]["if"], ecosystem, "version-update:semver-major")


def test_the_scope_is_patch_and_minor_of_pip_uv_npm_and_docker_and_every_other_pull_request_gets_the_notice_only():
    in_scope = {"pip", "uv", "npm_and_yarn", "docker"}
    configured = {u["package-ecosystem"] for u in yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))["updates"]}
    assert configured <= set(BRANCH_NAME) and in_scope <= {BRANCH_NAME[e] for e in configured}
    for ecosystem, update_type in itertools.product([*BRANCH_NAME.values(), ""], UPDATE_TYPES):
        approved = _evaluate(STEPS["commits"]["if"], ecosystem, update_type)
        assert approved == (ecosystem in in_scope and update_type in UPDATE_TYPES[:2]), (ecosystem, update_type)
        assert _evaluate(OUT_OF_SCOPE["if"], ecosystem, update_type) is not approved, (ecosystem, update_type)


def test_every_github_actions_update_is_left_for_a_person_whatever_its_type():
    """An action runs in workflows that hold this repository's secrets: a person reviews every update of one, a patch included."""
    for update_type in UPDATE_TYPES:
        assert not _evaluate(STEPS["commits"]["if"], "github_actions", update_type), update_type
        assert _evaluate(OUT_OF_SCOPE["if"], "github_actions", update_type), update_type
    assert "github_actions" not in STEPS["commits"]["if"] and "github-actions" not in STEPS["commits"]["if"]


def test_the_header_records_the_project_lead_s_approval_of_the_scope():
    header = (WF / "dependabot_auto_merge.yml").read_text(encoding="utf-8").split("\nname:")[0]
    approval = re.search(r"^# Scope approved by the project lead on (\d{4}-\d{2}-\d{2}): "
                         r"https://github\.com/[\w.-]+/[\w.-]+/issues/1250#issuecomment-\d+$", header, re.MULTILINE)
    assert approval, "the header names the date of the approval and links the issue comment that records it"
    datetime.date.fromisoformat(approval.group(1))
    assert "<date>" not in header
    assert "github-actions ecosystem" in header and "out entirely" in header
