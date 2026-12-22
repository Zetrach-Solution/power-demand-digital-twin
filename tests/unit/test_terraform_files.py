"""Infrastructure as code (decision 0059, issue #458): every .tf file is formatted and every provider version is pinned.

`terraform fmt -check` is the authority. It runs where a binary exists, which is nowhere in CI: this test runs it when one is on the
PATH and otherwise holds the part of the format a reader can check without one: no tabs, no trailing blanks, a final newline, two-space indents.
The tool is Terraform (decision 0059): no file uses a construct Terraform lacks, and every runbook command is `terraform`.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TF_ROOT = ROOT / "infra" / "terraform"
TF_FILES = sorted(TF_ROOT.rglob("*.tf"))


def test_there_are_terraform_files():
    assert TF_FILES, "infra/terraform has no .tf file"


@pytest.mark.parametrize("path", TF_FILES, ids=lambda p: p.relative_to(TF_ROOT).as_posix())
def test_tf_file_is_formatted(path):
    text = path.read_text(encoding="utf-8")
    assert text.endswith("\n") and not text.endswith("\n\n"), "one final newline"
    for n, line in enumerate(text.splitlines(), 1):
        assert "\t" not in line, f"line {n}: tab"
        assert line == line.rstrip(), f"line {n}: trailing blank"
        indent = len(line) - len(line.lstrip(" "))
        assert indent % 2 == 0, f"line {n}: indent is not a multiple of two"


def test_terraform_fmt_check_when_a_binary_exists():
    tool = shutil.which("terraform")
    if not tool:
        pytest.skip("no terraform binary; the checks below hold the readable part of the format")
    r = subprocess.run([tool, "fmt", "-check", "-recursive", str(TF_ROOT)], capture_output=True, text=True)
    assert r.returncode == 0, f"unformatted:\n{r.stdout}{r.stderr}"


NOT_TERRAFORM_FLAG = re.compile(r"(?<![-\w])-exclude\b")  # a plan flag Terraform lacks; rclone's or pg_dump's `--exclude...` is not it
OTHER_CLI = re.compile(r"\b" + "to" + r"fu ")  # the other CLI's command, spelled in two parts so this file does not name it
INFRA_FILES = sorted(p for p in (ROOT / "infra").rglob("*") if p.suffix in {".tf", ".tfvars", ".hcl", ".json", ".md"} and ".terraform" not in p.parts)


@pytest.mark.parametrize("path", INFRA_FILES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_infra_file_uses_a_construct_terraform_lacks(path):
    text = path.read_text(encoding="utf-8")
    assert not NOT_TERRAFORM_FLAG.search(text), "Terraform has no -exclude; defer a resource by a variable"
    if path.suffix == ".tf":
        for block in re.findall(r"^terraform\s*\{.*?^\}", text, re.M | re.S):
            assert not re.search(r"^\s*encryption\s*\{", block, re.M), "Terraform has no encryption block in terraform {}"


@pytest.mark.parametrize("path", [ROOT / "RUNBOOK.md", *sorted((ROOT / "docs" / "runbook").glob("*.md"))], ids=lambda p: p.name)
def test_every_runbook_command_is_terraform(path):
    text = path.read_text(encoding="utf-8")
    assert not OTHER_CLI.search(text), "the IaC command is terraform (decision 0059)"
    assert not NOT_TERRAFORM_FLAG.search(text), "Terraform has no -exclude; defer a check by var.deferred_checks"


def _required_providers_blocks(text: str) -> list[str]:
    blocks, i = [], 0
    while (i := text.find("required_providers", i)) != -1:
        start = text.index("{", i)
        depth, j = 0, start
        while True:
            depth += text[j] == "{"
            depth -= text[j] == "}"
            if depth == 0:
                break
            j += 1
        blocks.append(text[start : j + 1])
        i = j
    return blocks


def test_every_provider_version_is_pinned_exactly():
    seen = 0
    for path in TF_FILES:
        for block in _required_providers_blocks(path.read_text(encoding="utf-8")):
            sources = re.findall(r"source\s*=", block)
            versions = re.findall(r'version\s*=\s*"([^"]*)"', block)
            assert len(versions) == len(sources), f"{path.name}: a provider has no version"
            for v in versions:
                assert re.fullmatch(r"=\s*\d+\.\d+\.\d+", v), f"{path.name}: version {v!r} is not an exact pin (`= x.y.z`)"
            seen += len(sources)
    assert seen, "no required_providers block found"


GH = TF_ROOT / "github"
SNAP = json.loads((GH / "live_snapshot.json").read_text(encoding="utf-8"))


def _main_tf() -> str:
    return (GH / "main.tf").read_text(encoding="utf-8")


def _attr(text: str, name: str) -> str:
    m = re.search(rf"^\s*{name}\s*=\s*(\S+)", text, re.M)
    assert m, f"main.tf has no {name}"
    return m.group(1).strip('"')


def _block(text: str, header: str) -> str:
    i = text.index(header)
    start = text.index("{", i)
    depth, j = 0, start
    while True:
        depth += text[j] == "{"
        depth -= text[j] == "}"
        if depth == 0:
            return text[start : j + 1]
        j += 1


def _tf_value(v) -> str:
    return str(v).lower() if isinstance(v, bool) else str(v)


@pytest.mark.parametrize("name", sorted(SNAP["repository"]))
def test_repository_attribute_matches_the_live_snapshot(name):
    assert _attr(_block(_main_tf(), 'resource "github_repository"'), name) == _tf_value(SNAP["repository"][name])


@pytest.mark.parametrize(
    "name",
    ["deletion", "non_fast_forward", "required_approving_review_count", "require_code_owner_review", "dismiss_stale_reviews_on_push", "strict_required_status_checks_policy"],
)
def test_ruleset_attribute_matches_the_live_snapshot(name):
    assert _attr(_block(_main_tf(), 'resource "github_repository_ruleset"'), name) == _tf_value(SNAP["ruleset"][name])


def test_ruleset_bypass_and_merge_methods_match_the_snapshot():
    rs = _block(_main_tf(), 'resource "github_repository_ruleset"')
    assert _attr(rs, "bypass_mode") == SNAP["ruleset"]["bypass_mode"]
    assert re.search(r"allowed_merge_methods\s*=\s*\[\"merge\"\]", rs)


def test_the_required_status_checks_are_present():
    rs = _block(_main_tf(), 'resource "github_repository_ruleset"')
    found = re.findall(r'required_check\s*\{\s*context\s*=\s*"([^"]*)"\s*integration_id\s*=\s*(\d+)', rs)
    want = [(c["context"], str(c["integration_id"])) for c in SNAP["ruleset"]["required_checks"]]
    assert len(want) == 1
    assert sorted(found) == sorted(want)
    assert {i for _, i in found} == {"15368"}      # GitHub Actions: a check of that name from another app does not satisfy the rule


def _max_timeout(workflow: str) -> int:
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    return max(int(n) for n in re.findall(r"^\s*timeout-minutes:\s*(\d+)", text, re.M))




def test_auto_merge_is_allowed():
    assert _attr(_block(_main_tf(), 'resource "github_repository"'), "allow_auto_merge") == "true"


def _imports_tf() -> str:
    return (GH / "imports.tf").read_text(encoding="utf-8")


# terraform.yml's two environments (decision 0088): the project lead creates them, with their secrets, before the first apply (RUNBOOK.md,
# "Applying (pipeline)"), after the live snapshot was recorded; the first apply imports them and restricts both to main.
BEFORE_THE_FIRST_APPLY = {"terraform-apply", "terraform-drift"}


def test_environments_match_the_snapshot_and_those_made_before_the_first_apply_and_every_one_is_imported():
    m = re.search(r"\benvironments\s*=\s*\[([^\]]*)\]", _main_tf())
    assert m
    declared = set(re.findall(r'"([^"]+)"', m.group(1)))
    assert not BEFORE_THE_FIRST_APPLY & set(SNAP["environments"])
    assert declared == set(SNAP["environments"]) | BEFORE_THE_FIRST_APPLY
    assert re.search(r"for_each\s*=\s*toset\(local\.environments\)\s*to\s*=\s*github_repository_environment\.this\[each\.key\]", _imports_tf())


# ---- production guardrails as code (set by hand on 2026-12-12, declared here since) ------------------------------------------------------


def _list_local(name: str) -> list[str]:
    m = re.search(rf"\b{name}\s*=\s*\[([^\]]*)\]", _main_tf())
    assert m, f"main.tf has no local {name}"
    return re.findall(r'"([^"]+)"', m.group(1))


def test_production_has_its_required_reviewers_from_a_variable_and_self_review_allowed():
    env = _block(_main_tf(), 'resource "github_repository_environment" "this"')
    assert _attr(env, "prevent_self_review") == "false"                                    # one person may promote and approve
    reviewers = _block(env, 'dynamic "reviewers"')
    assert re.search(r'for_each\s*=\s*each\.key\s*==\s*"production"\s*\?\s*\[var\.production_reviewer_ids\]\s*:\s*\[\]', reviewers)
    assert re.search(r"users\s*=\s*reviewers\.value", reviewers)


def test_the_reviewer_ids_are_a_variable_with_no_default_and_no_id_is_in_a_file():
    var = _block((GH / "variables.tf").read_text(encoding="utf-8"), 'variable "production_reviewer_ids"')
    assert re.search(r"type\s*=\s*list\(number\)", var) and "default" not in var
    for path in TF_FILES:
        assert not re.search(r"\b(users|teams)\s*=\s*\[\s*\d", path.read_text(encoding="utf-8")), f"{path.name}: a reviewer id typed into a file"


def test_production_agent_job_and_the_terraform_environments_deploy_from_main_only():
    main_only = set(_list_local("main_only_environments"))
    assert main_only == {"agent-job", "production", "terraform-apply", "terraform-drift"}
    assert main_only - BEFORE_THE_FIRST_APPLY <= set(SNAP["environments"])                 # live ones are in the snapshot
    env = _block(_main_tf(), 'resource "github_repository_environment" "this"')
    policy = _block(env, 'dynamic "deployment_branch_policy"')
    assert "contains(local.main_only_environments, each.key)" in policy
    assert _attr(policy, "protected_branches") == "false" and _attr(policy, "custom_branch_policies") == "true"
    pattern = _block(_main_tf(), 'resource "github_repository_environment_deployment_policy" "main"')
    assert re.search(r"for_each\s*=\s*toset\(local\.main_only_environments\)", pattern)
    assert _attr(pattern, "branch_pattern") == "main" and "tag_pattern" not in pattern


def test_the_deploy_runner_group_admits_promote_on_main_of_this_repository_alone():
    group = _block(_main_tf(), 'resource "github_actions_runner_group" "deploy"')
    assert _attr(group, "name") == "pgdt-deploy" and _attr(group, "visibility") == "selected"
    assert re.search(r"selected_repository_ids\s*=\s*\[github_repository\.this\.repo_id\]", group)
    assert _attr(group, "allows_public_repositories") == "true"                             # the repository is public
    assert _attr(group, "restricted_to_workflows") == "true"
    m = re.search(r"selected_workflows\s*=\s*\[([^\]]*)\]", group)
    assert m and re.findall(r'"([^"]+)"', m.group(1)) == ["${var.owner}/${var.repository}/.github/workflows/promote.yml@refs/heads/main"]
    assert (ROOT / ".github" / "workflows" / "promote.yml").is_file()


def test_the_first_apply_adopts_the_live_guardrails():
    imports = _imports_tf()
    assert re.search(r'import\s*\{\s*to\s*=\s*github_actions_runner_group\.deploy\s*id\s*=\s*"4"\s*\}', imports)
    assert dict(re.findall(r'"([\w-]+)"\s*=\s*"(\d+)"', imports)) == {"agent-job": "69496854", "production": "70587265"}
    assert re.search(r'to\s*=\s*github_repository_environment_deployment_policy\.main\[each\.key\]\s*id\s*=\s*"\$\{var\.repository\}:\$\{each\.key\}:\$\{each\.value\}"', imports)
    assert re.search(r"to\s*=\s*github_repository_environment\.this\[each\.key\]", imports)          # the environments, production included




def test_the_drift_label_is_made_by_the_code_not_imported():
    assert "infra/drift" in _block(_main_tf(), "labels = {")
    imports = _imports_tf()
    assert re.search(r'for_each\s*=\s*\{\s*for k, v in local\.labels\s*:\s*k => v if k != "infra/drift"\s*\}', imports)


WORKFLOW = ROOT / ".github" / "workflows" / "terraform.yml"
# Each configuration's HCP Terraform workspace (decision 0088): one per configuration, so no two share a state.
WORKSPACES = {"github": "pgdt-github-settings", "healthchecks": "pgdt-healthchecks"}


def test_the_provider_lock_holds_the_pinned_provider_and_the_workflow_pins_terraform():
    """terraform.yml runs `init -lockfile=readonly` (decision 0088): the lock and versions.tf name one provider version, and the workflow
    installs a Terraform within versions.tf's required_version through hashicorp/setup-terraform pinned by its commit."""
    pinned = re.search(r'version\s*=\s*"=\s*(\d+\.\d+\.\d+)"', (GH / "versions.tf").read_text(encoding="utf-8")).group(1)
    lock = (GH / ".terraform.lock.hcl").read_text(encoding="utf-8")
    assert re.search(r'provider "registry\.terraform\.io/integrations/github" \{\s*version\s*=\s*"' + re.escape(pinned) + '"', lock)
    assert re.findall(r'"zh:[0-9a-f]{64}"', lock), "the lock holds the provider's package hashes"
    wf = WORKFLOW.read_text(encoding="utf-8")
    tf = re.search(r'^\s*TERRAFORM_VERSION:\s*"(\d+)\.(\d+)\.\d+"', wf, re.M)
    assert tf and int(tf.group(1)) == 1 and int(tf.group(2)) >= 7, "within versions.tf's required_version, >= 1.7.0, < 2.0.0"
    uses = re.findall(r"uses:\s*hashicorp/setup-terraform@(\S+)", wf)
    assert len(uses) == 2 and all(re.fullmatch(r"[0-9a-f]{40}", u) for u in uses), "setup-terraform pinned by commit in both jobs"
    assert wf.count("terraform_wrapper: false") == 2


@pytest.mark.parametrize("name", sorted(WORKSPACES))
def test_each_configuration_keeps_its_state_in_its_own_hcp_terraform_workspace(name):
    """The state is in HCP Terraform (decision 0088): a cloud block naming the configuration's workspace, no other backend, and neither the
    organization nor a token in the repository (TF_CLOUD_ORGANIZATION and TF_TOKEN_app_terraform_io come from the environment)."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in sorted((TF_ROOT / name).glob("*.tf")))
    assert not re.search(r'^\s*backend\s+"', text, re.M), "no backend block beside the cloud block"
    cloud = _block(text, "cloud {")
    assert re.search(r'workspaces\s*\{\s*name\s*=\s*"' + re.escape(WORKSPACES[name]) + r'"\s*\}', cloud)
    assert not re.search(r"^\s*(organization|token|hostname)\s*=", cloud, re.M)
    assert sorted(p.name for p in TF_ROOT.iterdir() if p.is_dir()) == sorted(WORKSPACES), "a new configuration names its workspace here"
    assert len(set(WORKSPACES.values())) == len(WORKSPACES)


def test_terraform_yml_runs_on_github_hosted_runners_behind_the_gate():
    """Both jobs run on GitHub-hosted runners (the state is in HCP Terraform, not on a host of ours); a push or the schedule runs only when
    the repository variable TERRAFORM_APPLY_ENABLED is `true`, a dispatch always; no pull request starts a job; the drift plan never locks."""
    import yaml

    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on", wf.get(True))
    assert set(on) == {"push", "schedule", "workflow_dispatch"}
    jobs = wf["jobs"]
    assert {k: (j["runs-on"], j["environment"]) for k, j in jobs.items()} == {
        "apply": ("ubuntu-latest", "terraform-apply"), "drift": ("ubuntu-latest", "terraform-drift")}
    gate = "vars.TERRAFORM_APPLY_ENABLED == 'true'"
    assert f"(github.event_name == 'push' && {gate})" in jobs["apply"]["if"]
    assert f"(github.event_name == 'schedule' && {gate})" in jobs["drift"]["if"]
    for name, job in jobs.items():
        assert f"(github.event_name == 'workflow_dispatch' && inputs.run == '{name}')" in job["if"]
        env = job["steps"][-1]["env"]
        assert env["TF_TOKEN_app_terraform_io"] == "${{ secrets.TF_API_TOKEN }}"
        assert env["TF_CLOUD_ORGANIZATION"] == "${{ vars.TF_CLOUD_ORGANIZATION }}"
    script = (ROOT / ".github" / "scripts" / "terraform_github.sh").read_text(encoding="utf-8")
    assert "tf plan -input=false -lock=false -detailed-exitcode" in script
    assert script.count("tf init -input=false -lockfile=readonly") == 2


def test_every_file_the_apply_runs_or_reads_is_code_owned():
    """Decision 0088: the code owner's review is the apply's approval, so the workflow, every script it runs, every script those source,
    and the configuration are in .github/CODEOWNERS. A file left out could change the apply (the destroy guard, say) with no such review."""
    rules = [ln.split()[0].lstrip("/") for ln in (ROOT / ".github" / "CODEOWNERS").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith("#")]

    def owned(path: str) -> bool:
        return any(path == r or (r.endswith("/") and path.startswith(r)) for r in rules)

    files = {".github/workflows/terraform.yml", "infra/terraform/github/.terraform.lock.hcl"}
    files |= set(re.findall(r"\bbash (\.github/scripts/\S+\.sh)", WORKFLOW.read_text(encoding="utf-8")))
    for script in sorted(f for f in files if f.endswith(".sh")):
        files |= set(re.findall(r"^\s*(?:\.|source) (\.github/scripts/\S+\.sh)", (ROOT / script).read_text(encoding="utf-8"), re.M))
    assert ".github/scripts/terraform_github.sh" in files and ".github/scripts/github_rest.sh" in files, files
    assert [f for f in sorted(files) if not owned(f)] == []


def test_no_credential_is_in_a_terraform_file():
    for path in TF_FILES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r'^\s*(token|api_key|organization)\s*=\s*"', text, re.M), f"{path.name}: a credential or the organization typed into a file"


def test_main_merges_through_the_merge_queue_and_the_database_runners_fit_the_read_only_role():
    """main merges through GitHub's merge queue (epic #1392): merge commits (the ruleset's only method), all-green groups of one to five, a 15-minute
    check timeout. The database runners, which also cap the database agent jobs (claude_db.yml, decision 0066), stay within the read-only role's connections."""
    queue = _block(_block(_main_tf(), 'resource "github_repository_ruleset"'), "merge_queue")
    assert {k: _attr(queue, k) for k in ("merge_method", "grouping_strategy", "min_entries_to_merge", "max_entries_to_merge", "max_entries_to_build",
                                         "check_response_timeout_minutes")} == {
        "merge_method": "MERGE", "grouping_strategy": "ALLGREEN", "min_entries_to_merge": "1", "max_entries_to_merge": "5", "max_entries_to_build": "5",
        "check_response_timeout_minutes": "15"}
    assert SNAP["ruleset"]["allowed_merge_methods"] == ["merge"]                    # the queue's method is the one the pull request rule allows
    hosts = (ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")
    flags = re.findall(r"--max-database-runners[ =](\d+)", hosts)
    assert len(flags) == 1, "the scaler unit states --max-database-runners once"
    assert 1 <= int(flags[0]) <= 6, "six runners leave two of the eight pgdt_ci_ro connections free"
