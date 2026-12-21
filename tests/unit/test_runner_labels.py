"""No pull request reaches a deploy runner or a Docker host (Zetrach-Solution/power-grid-dt-history#1809, Zetrach-Solution/power-grid-dt-history#1851). The checks are governance/runner_labels.py; the declared labels are .github/runners.yaml.

The first tests hold the repository as it is: no job a pull request reaches selects `deploy` or `deploy-staging` or runs Docker on a self-hosted runner, and no
declared runner with a deploy label can take one. The rest plant a violation (a workflow, a matrix, a reusable workflow, a workflow_run chain, a local
action, the runner labels of 2026-11-26) and show that the check reports it. Read as text and YAML; nothing runs. It reads every YAML file under .github
with rglob, so a new workflow file is held too.
"""
import json
import pathlib
import shutil
import sys
import textwrap

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import runner_labels as rl  # noqa: E402

GITHUB_YAML = sorted((ROOT / ".github").rglob("*.y*ml"))


def _tree(tmp_path, workflows, actions=None, copy_real=False):
    """A repository root under tmp_path with these workflow files (name: text) and local actions (folder: action.yml text)."""
    if copy_real:
        shutil.copytree(ROOT / ".github" / "workflows", tmp_path / ".github" / "workflows")
        shutil.copytree(ROOT / ".github" / "actions", tmp_path / ".github" / "actions")
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in workflows.items():
        (folder / name).write_text(textwrap.dedent(text), encoding="utf-8")
    for name, text in (actions or {}).items():
        d = tmp_path / ".github" / "actions" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "action.yml").write_text(textwrap.dedent(text), encoding="utf-8")
    return tmp_path


# ---- the repository as it is


def test_every_yaml_file_under_github_parses_and_the_workflows_are_read():
    assert GITHUB_YAML, "no YAML under .github"
    for p in GITHUB_YAML:
        yaml.safe_load(p.read_text(encoding="utf-8"))
    assert set(rl.load_workflows(ROOT)) == {p.relative_to(ROOT).as_posix() for p in GITHUB_YAML if p.parent == ROOT / ".github" / "workflows"}


def test_no_job_a_pull_request_reaches_selects_a_deploy_label_or_runs_docker_on_a_self_hosted_runner():
    assert rl.workflow_findings(ROOT) == []


def test_the_pull_request_workflows_are_the_ones_expected_and_the_deploy_ones_are_not_among_them():
    reach = rl.pr_reachable(rl.load_workflows(ROOT))
    assert {".github/workflows/gates.yml", ".github/workflows/reviewer.yml"} <= reach
    assert not reach & {".github/workflows/build_images.yml", ".github/workflows/promote.yml"}


def test_the_declared_runners_cover_every_selected_label_set_and_no_deploy_runner_takes_a_pull_request_job():
    runners = rl.load_runners(ROOT / ".github" / "runners.yaml")
    assert rl.runner_findings(runners, ROOT) == []


# The jobs that stay on self-hosted runners, and why (the project lead, 2026-12-09): every job that needs no database runs on GitHub-hosted runners. The jobs that
# need the development database run on the runner pool on ESI, in bash, on the runners labelled esi-db (E10), the only ones that reach it; the jobs that need
# the Windows host stay on its runners (to-do row E8).
DATABASE_POOL = ["self-hosted", "linux", "x64", "esi-db"]
DATABASE_JOBS = {("gates.yml", "gates"), ("claude_db.yml", "work")}      # the database agent job (decision 0066)
# terraform.yml's jobs reach the state on pgdt-db (decision 0088) through the relay's socket, which the pool's esi-tfstate runners alone mount (#1432).
TFSTATE_POOL = ["self-hosted", "linux", "x64", "esi-tfstate"]
TFSTATE_JOBS = {("terraform.yml", "apply"), ("terraform.yml", "drift")}
# The deploy jobs of an ESI account, each on that account's own runner (decision 0073): neither the database pool nor the Windows host. promote.yml's
# gate is not listed here: its plan job chooses pgdt-svc or the Windows host, an expression this test does not resolve; tests/unit/test_promote.py holds it.
ESI_DEPLOY_JOBS = {("promote.yml", "deploy"): ["self-hosted", "linux", "pgdt-svc"]}
WINDOWS_HOST_JOBS = {
    ("build_images.yml", "build"): "builds into the host's Docker image store and writes the image records",
    ("build_images.yml", "deploy"): "starts staging on the host (18443)",
}


def test_every_self_hosted_job_needs_the_database_or_the_windows_host_and_a_database_job_runs_on_the_pool_in_bash():
    seen, on_database, on_tfstate, bad = set(), set(), set(), []
    for f in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(f.read_text(encoding="utf-8"))
        default_shell = ((wf.get("defaults") or {}).get("run") or {}).get("shell")
        for name, job in (wf.get("jobs") or {}).items():
            labels = job.get("runs-on")
            if not isinstance(labels, list) or "self-hosted" not in labels:
                continue
            if (f.name, name) in WINDOWS_HOST_JOBS:
                seen.add((f.name, name))
                assert labels != DATABASE_POOL, f"{f.name}:{name} is listed as held by the Windows host but runs on the pool"
                continue
            shell = ((job.get("defaults") or {}).get("run") or {}).get("shell", default_shell)
            runs = [s for s in job.get("steps", []) if "run" in s]
            text = yaml.safe_dump(job.get("steps", []))
            if (f.name, name) in ESI_DEPLOY_JOBS:
                seen.add((f.name, name))
                if labels != ESI_DEPLOY_JOBS[(f.name, name)]:
                    bad.append(f"{f.name}:{name} is an ESI deploy job but runs on {labels}")
            elif labels == DATABASE_POOL:
                on_database.add((f.name, name))
            elif labels == TFSTATE_POOL:
                on_tfstate.add((f.name, name))
            else:
                bad.append(f"{f.name}:{name} runs on {labels}: a job that needs neither the database nor the Windows host runs on ubuntu-latest")
            if runs and any(s.get("shell", shell) != "bash" for s in runs):
                bad.append(f"{f.name}:{name} has a step whose shell is not bash")
            if ".venv/Scripts" in text or "$env:" in text or "$LASTEXITCODE" in text:
                bad.append(f"{f.name}:{name} still holds Windows paths or PowerShell")
    assert not bad, bad
    assert seen == set(WINDOWS_HOST_JOBS) | set(ESI_DEPLOY_JOBS), (set(WINDOWS_HOST_JOBS) | set(ESI_DEPLOY_JOBS)) - seen                              # a job that moved or went leaves this list in the same change
    assert on_database == DATABASE_JOBS, on_database                                                 # the database's runners take the database job alone
    assert on_tfstate == TFSTATE_JOBS, on_tfstate                                                    # and the relay's, terraform.yml's alone


# A job on a self-hosted runner runs for an event a fork can start only when the event's head is this repository (RUNBOOK, "Runner pool on ESI", fork
# safety): defence in depth beside the runner group, the approval of a fork's runs and the scaler's hold, written into every self-hosted job of every
# workflow (governance/runner_labels.py, fork_findings).


def test_every_self_hosted_job_runs_for_a_fork_s_event_only_when_its_head_is_this_repository():
    found, seen = rl.fork_findings(ROOT)
    assert found == [] and seen >= 5, (found, seen)                                            # the database jobs and the Windows host's
    review = yaml.safe_load((ROOT / ".github" / "workflows" / "reviewer.yml").read_text(encoding="utf-8"))["jobs"]["review"]
    assert rl.SAME_REPOSITORY["pull_request_target"] in rl.condition(review)                # a fork's pull request starts no review
    base_copy = {wf for wf, doc in rl.load_workflows(ROOT).items() if rl.triggers(doc) & rl.BASE_COPY_EVENTS}
    assert base_copy == {f".github/workflows/{n}.yml" for n in ("agent_dispatch", "claude_publish", "dependabot_auto_merge", "incident_main_red", "reviewer")}, base_copy   # each checks out main only, or nothing


GUARD_PR = rl.SAME_REPOSITORY["pull_request"]


@pytest.mark.parametrize("on, body, said", [
    pytest.param("[pull_request]", """\
        a:
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{run: echo hi}]
    """, "does not end with", id="no condition"),
    pytest.param("[pull_request]", f"""\
        a:
          if: github.event_name == 'push' || {GUARD_PR}
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{{run: echo hi}}]
    """, "does not end with", id="the guard after an or"),
    pytest.param("[pull_request]", f"""\
        a:
          if: (github.event_name == 'push') || (true) && {GUARD_PR}
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{{run: echo hi}}]
    """, "does not end with", id="two groups before it"),
    pytest.param("[pull_request]", f"""\
        a:
          if: "${{{{ always() }}}} && ${{{{ {GUARD_PR} }}}}"
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{{run: echo hi}}]
    """, "not one expression", id="two expressions"),
    pytest.param("[pull_request]", """\
        a:
          runs-on: esi
          steps: [{run: echo hi}]
    """, "does not end with", id="a label as a string"),
    pytest.param("[pull_request]", """\
        a:
          runs-on: {group: esi}
          steps: [{run: echo hi}]
    """, "does not end with", id="a runner group"),
    pytest.param("[pull_request]", """\
        a:
          runs-on: ${{ fromJSON(vars.RUNNER) }}
          steps: [{run: echo hi}]
    """, "does not end with", id="a runs-on that cannot be read"),
    pytest.param("[pull_request_target]", f"""\
        a:
          if: {GUARD_PR}
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{{run: echo hi}}]
    """, "pull_request_target", id="pull_request_target without its clause"),
    pytest.param("{workflow_run: {workflows: [gates], types: [completed]}}", f"""\
        a:
          if: {GUARD_PR}
          runs-on: [self-hosted, pgdt-ai]
          steps: [{{run: echo hi}}]
    """, "workflow_run.head_repository", id="workflow_run without its clause"),
    pytest.param("[pull_request_review]", f"""\
        a:
          if: {GUARD_PR}
          runs-on: [self-hosted, unit]
          steps: [{{run: echo hi}}]
    """, "pull_request_review'", id="a review's event"),
    pytest.param("[issue_comment]", f"""\
        a:
          if: {GUARD_PR}
          runs-on: [self-hosted, unit]
          steps: [{{run: echo hi}}]
    """, "anyone can start its workflow (issue_comment)", id="a comment starts it"),
    # The agent job's label (claude.yml): narrowing `issues` to `labeled` and naming the label in the condition does not make the
    # event private, since an issue form can add a label for whoever opens the issue. The self-hosted work is dispatched instead.
    pytest.param("{issues: {types: [labeled]}}", f"""\
        a:
          if: (github.event.label.name == 'agent:work') && {GUARD_PR}
          runs-on: [self-hosted, linux, x64, esi]
          steps: [{{run: echo hi}}]
    """, "anyone can start its workflow (issues)", id="a label starts it"),
    pytest.param("[pull_request]", """\
        a:
          uses: ./.github/workflows/called.yml
    """, "job a: may run on a self-hosted runner", id="a reusable workflow's self-hosted job"),
])
def test_a_self_hosted_job_without_the_same_repository_guard_is_reported(tmp_path, on, body, said):
    called = "on: {workflow_call: {}}\njobs: {inner: {runs-on: [self-hosted, linux, x64, esi], steps: [{run: echo hi}]}}\n"
    root = _tree(tmp_path, {"planted.yml": f"name: planted\non: {on}\njobs:\n" + textwrap.indent(textwrap.dedent(body), "  "), "called.yml": called})
    found, _ = rl.fork_findings(root)
    planted = [x for x in found if x.startswith(".github/workflows/planted.yml")]
    assert len(planted) >= 1 and any(said in x for x in planted), found
    assert not any(x.startswith(".github/workflows/called.yml") for x in found)              # a reusable workflow alone has no event of its own


@pytest.mark.parametrize("on, ref", [
    pytest.param("[pull_request_target]", "${{ github.event.pull_request.head.sha }}", id="the head's sha"),
    pytest.param("[pull_request_target]", "${{ github.head_ref }}", id="the head's branch"),
    pytest.param("[pull_request_target]", "refs/pull/${{ github.event.pull_request.number }}/merge", id="the merge ref"),
    pytest.param("{workflow_run: {workflows: [gates]}}", "${{ github.event.workflow_run.head_sha }}", id="a workflow_run's head"),
])
def test_a_base_copy_workflow_that_checks_out_the_head_is_reported_on_any_runner(tmp_path, on, ref):
    """pull_request_target and workflow_run run main's copy with a token of this repository: checking out the head there is a pwn request, hosted or not."""
    root = _tree(tmp_path, {"pwn.yml": f"""\
        on: {on}
        jobs:
          a:
            runs-on: ubuntu-latest
            steps: [{{uses: actions/checkout@v4, with: {{ref: "{ref}"}}}}, {{run: make}}]
          b:
            runs-on: ubuntu-latest
            steps: [{{uses: actions/checkout@v4}}, {{uses: actions/checkout@v4, with: {{ref: "${{{{ github.event.repository.default_branch }}}}"}}}}]
    """})
    found, seen = rl.fork_findings(root)
    assert len(found) == 1 and found[0].startswith(".github/workflows/pwn.yml job a: checks out") and seen == 0, found
    plain = _tree(tmp_path / "plain", {"pr.yml": f"""\
        on: [pull_request]
        jobs: {{a: {{runs-on: ubuntu-latest, steps: [{{uses: actions/checkout@v4, with: {{ref: "{ref}"}}}}]}}}}
    """})
    assert rl.fork_findings(plain) == ([], 0)                                                # under pull_request the head is what runs, with a read token


def test_a_guarded_or_hosted_job_is_not_reported(tmp_path):
    every = " && ".join(rl.SAME_REPOSITORY[e] for e in ("pull_request", "pull_request_target", "workflow_run"))
    root = _tree(tmp_path, {
        "ok.yml": textwrap.dedent(f"""\
            on: {{pull_request_target: {{}}, workflow_run: {{workflows: [x]}}, pull_request: {{}}}}
            jobs:
              bare: {{if: "{every}", runs-on: [self-hosted, esi], steps: [{{run: echo hi}}]}}
              wrapped: {{if: "${{{{ (github.event_name == 'push' || inputs.x == 'a''b(') && {every} }}}}", runs-on: [self-hosted, esi], steps: [{{run: echo hi}}]}}
              hosted: {{runs-on: ubuntu-latest, steps: [{{run: echo hi}}]}}
              comment: {{if: "github.event_name == 'pull_request'", runs-on: ubuntu-latest, steps: [{{run: echo hi}}]}}
        """),
        "public.yml": "on: [issue_comment]\njobs: {hosted: {runs-on: ubuntu-latest, steps: [{run: echo hi}]}}\n",
    })
    assert rl.fork_findings(root) == ([], 2)
    assert rl.one_group("(a || (b && 'x)'))") and not rl.one_group("(a || (b && 'x)')") and not rl.one_group("(a) || (b)") and not rl.one_group("a")


# The labels of the Windows CI runners retired in E8 (the `.\pgdt-ci` services and the first session runner): no runner holds them, so no job may select them.
RETIRED_LABELS = {"unit", "contracts-ro"}


def test_no_job_selects_a_label_of_the_retired_windows_runners_and_none_is_declared():
    """The second session runner still carries `unit` live beside `deploy-staging` until the Operator's step (RUNBOOK, "Runner labels"). No workflow selects
    `unit` or `contracts-ro` any more, so that label takes nothing; and a job that selected one again would find no declared runner, which the check reports."""
    assert not any(labels & RETIRED_LABELS for labels in rl.selected_label_sets(ROOT))
    runners = dict(rl.load_runners(ROOT / ".github" / "runners.yaml"))
    assert not any(labels & RETIRED_LABELS for labels in runners.values())
    runners["session-runner-2"] = frozenset({"unit", "deploy-staging"})
    assert rl.runner_findings(runners, ROOT) == []


# ---- a planted workflow fails the check

PR_HEAD = textwrap.dedent("""\
    name: planted
    on:
      pull_request:
    jobs:
""")


def _findings_for(tmp_path, body, extra=None, actions=None, copy_real=False):
    files = {"planted.yml": PR_HEAD + textwrap.indent(textwrap.dedent(body), "  ")}
    files.update(extra or {})
    return rl.workflow_findings(_tree(tmp_path, files, actions, copy_real))


def test_a_deploy_label_planted_among_the_real_workflows_is_reported(tmp_path):
    found = _findings_for(tmp_path, """\
        build:
          runs-on: [self-hosted, deploy-staging]
          steps: [{run: echo hi}]
    """, copy_real=True)
    assert found == [".github/workflows/planted.yml job build: a pull request reaches it and it selects the deploy label deploy-staging "
                     "(runs-on ['deploy-staging', 'self-hosted'])"], found


def test_a_pull_request_job_that_selects_the_svc_deploy_runner_is_refused(tmp_path):
    """The runner of the ESI account pgdt-svc deploys that account (decision 0073): no job a pull request reaches may select it."""
    found = _findings_for(tmp_path, """\
        d:
          runs-on: [self-hosted, linux, pgdt-svc]
          steps: [{run: echo hi}]
    """)
    assert found == [".github/workflows/planted.yml job d: a pull request reaches it and it selects the deploy label pgdt-svc "
                     "(runs-on ['linux', 'pgdt-svc', 'self-hosted'])"], found


@pytest.mark.parametrize("body", [
    pytest.param("""\
        a:
          runs-on: deploy
          steps: [{run: echo hi}]
    """, id="a string"),
    pytest.param("""\
        a:
          strategy: {matrix: {r: [unit, deploy]}}
          runs-on: [self-hosted, "${{ matrix.r }}"]
          steps: [{run: echo hi}]
    """, id="a matrix value"),
    pytest.param("""\
        a:
          strategy: {matrix: {os: [x], include: [{os: y, r: deploy-staging}]}}
          runs-on: ${{ matrix.r }}
          steps: [{run: echo hi}]
    """, id="a matrix include"),
    pytest.param("""\
        a:
          strategy: {matrix: {labels: [[self-hosted, unit], [self-hosted, deploy]]}}
          runs-on: ${{ matrix.labels }}
          steps: [{run: echo hi}]
    """, id="a matrix list of labels"),
    pytest.param("""\
        a:
          runs-on: {group: lab, labels: [deploy]}
          steps: [{run: echo hi}]
    """, id="a runner group's labels"),
])
def test_a_deploy_label_in_any_form_of_runs_on_is_reported(tmp_path, body):
    found = _findings_for(tmp_path, body)
    assert any("selects the deploy label deploy" in x for x in found), found


def test_pull_request_target_and_a_workflow_run_chain_reach_a_deploy_runner(tmp_path):
    root = _tree(tmp_path, {
        "first.yml": """\
            name: first
            on: [pull_request_target]
            jobs: {a: {runs-on: ubuntu-latest, steps: [{run: echo hi}]}}
        """,
        "second.yml": """\
            name: second
            on: {workflow_run: {workflows: [first], types: [completed]}}
            jobs: {b: {runs-on: [self-hosted, unit], steps: [{run: echo hi}]}}
        """,
        "third.yml": """\
            name: third
            on: {workflow_run: {workflows: [second], types: [completed]}}
            jobs: {c: {runs-on: [self-hosted, deploy], steps: [{run: echo hi}]}}
        """,
    })
    assert rl.pr_reachable(rl.load_workflows(root)) == {".github/workflows/first.yml", ".github/workflows/second.yml", ".github/workflows/third.yml"}
    found = rl.workflow_findings(root)
    assert len(found) == 1 and found[0].startswith(".github/workflows/third.yml job c:"), found


def test_a_reusable_workflow_carries_the_deploy_label_through_its_input_and_its_default(tmp_path):
    called = """\
        on:
          workflow_call:
            inputs:
              runner: {type: string, default: deploy}
        jobs:
          inner:
            runs-on: [self-hosted, "${{ inputs.runner }}"]
            steps: [{run: echo hi}]
    """
    found = _findings_for(tmp_path, """\
        passed:
          strategy: {matrix: {r: [unit, deploy-staging]}}
          uses: ./.github/workflows/called.yml
          with: {runner: "${{ matrix.r }}"}
        defaulted:
          uses: ./.github/workflows/called.yml
    """, extra={"called.yml": called})
    assert any(x.startswith(".github/workflows/planted.yml job passed > .github/workflows/called.yml job inner:") and "deploy-staging" in x for x in found), found
    assert any(x.startswith(".github/workflows/planted.yml job defaulted > .github/workflows/called.yml job inner:") and "label deploy " in x for x in found), found


@pytest.mark.parametrize("body, said", [
    pytest.param("""\
        a:
          runs-on: ${{ fromJSON(vars.RUNNER) }}
          steps: [{run: echo hi}]
    """, "runs-on cannot be resolved", id="an expression"),
    pytest.param("""\
        a:
          uses: some-org/some-repo/.github/workflows/x.yml@0123456789abcdef0123456789abcdef01234567
    """, "is not in this repository", id="another repository's reusable workflow"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, "${{ inputs.runner }}"]
          steps: [{run: echo hi}]
    """, "inputs.runner has no value", id="an input with no value"),
])
def test_what_cannot_be_read_fails_closed(tmp_path, body, said):
    found = _findings_for(tmp_path, body)
    assert any(said in x for x in found), found


@pytest.mark.parametrize("body", [
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          steps:
            - run: |
                echo start
                docker exec pgdt-db psql -c "select 1"
    """, id="a run line"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          steps: [{run: '& "C:\\\\Program Files\\\\Docker\\\\docker.exe" ps'}]
    """, id="a path to the binary"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          steps: [{uses: "docker://alpine@sha256:0000000000000000000000000000000000000000000000000000000000000000"}]
    """, id="a container action"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          steps: [{uses: docker/build-push-action@0123456789abcdef0123456789abcdef01234567}]
    """, id="Docker's own action"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          container: postgres:16
          steps: [{run: echo hi}]
    """, id="a job container"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          services: {db: {image: postgres:16}}
          steps: [{run: echo hi}]
    """, id="a service container"),
    pytest.param("""\
        a:
          runs-on: [self-hosted, unit]
          steps: [{uses: ./.github/actions/outer}]
    """, id="a local action two levels down"),
])
def test_docker_on_a_self_hosted_runner_a_pull_request_reaches_is_reported(tmp_path, body):
    actions = {
        "outer": "runs: {using: composite, steps: [{uses: ./.github/actions/inner}]}\n",
        "inner": "runs:\n  using: composite\n  steps:\n    - shell: bash\n      run: docker compose up -d\n",
    }
    found = _findings_for(tmp_path, body, actions=actions)
    assert len(found) == 1 and found[0].startswith(".github/workflows/planted.yml job a") and found[0].endswith("on a self-hosted runner"), found


def test_what_is_not_a_violation_is_not_reported(tmp_path):
    """A deploy label on a push or dispatch workflow, Docker on a GitHub-hosted runner, the word in a comment line or inside another word."""
    root = _tree(tmp_path, {
        "push.yml": """\
            on: {push: {branches: [main]}, workflow_dispatch: {}}
            jobs: {d: {runs-on: [self-hosted, deploy-staging], steps: [{run: docker build .}]}}
        """,
        "pr.yml": PR_HEAD + textwrap.indent(textwrap.dedent("""\
            hosted:
              runs-on: ubuntu-latest
              steps: [{run: docker run --rm alpine true}]
            selfhosted:
              runs-on: [self-hosted, unit]
              steps:
                - run: |
                    # the live database is one docker exec away, so this job must not reach it
                    python conf/docker/check.py --dockerfile db/Dockerfile
        """), "  "),
    })
    assert rl.workflow_findings(root) == []


# ---- the declared runners


def _runners(tmp_path, text):
    p = tmp_path / "runners.yaml"
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return rl.load_runners(p)


def test_a_job_that_selects_only_the_default_labels_can_land_on_the_deploy_runner(tmp_path):
    """A pull request job on [self-hosted] alone can land on the deploy runner: the declared check reports it."""
    root = _tree(tmp_path, {"pr.yml": PR_HEAD + "  a: {runs-on: [self-hosted, Windows], steps: [{run: echo hi}]}\n"})
    runners = _runners(tmp_path, "runners: {r1: {labels: [unit]}, r2: {labels: [deploy]}}")
    found = rl.runner_findings(runners, root)
    assert found == ["runner r2 carries a deploy label and can take .github/workflows/pr.yml job a (runs-on ['self-hosted']), which a pull request reaches"], found


def test_a_label_no_declared_runner_holds_is_reported(tmp_path):
    root = _tree(tmp_path, {"push.yml": "on: [push]\njobs: {a: {runs-on: [self-hosted, gpu], steps: [{run: echo hi}]}}\n"})
    found = rl.runner_findings(_runners(tmp_path, "runners: {r1: {labels: [unit]}}"), root)
    assert len(found) == 1 and "no declared runner holds the labels ['gpu']" in found[0], found


@pytest.mark.parametrize("text", ["runners: {}", "runners: {r1: {labels: unit}}", "other: 1"])
def test_a_malformed_declared_file_is_refused(tmp_path, text):
    with pytest.raises(ValueError):
        _runners(tmp_path, text)


# ---- the live comparison


def _page(*runners):
    return json.dumps({"total_count": len(runners), "runners": [
        {"name": n, "labels": [{"name": "self-hosted", "type": "read-only"}, {"name": "Windows", "type": "read-only"}, {"name": "X64", "type": "read-only"}]
         + [{"name": x, "type": "custom"} for x in labels]} for n, labels in runners]})


def test_the_live_comparison_reads_every_page_and_reports_the_runner_labels_of_2026_11_26():
    declared = {"a": frozenset({"unit"}), "b": frozenset({"deploy-staging"})}
    live = rl.live_runners(_page(("a", ["unit"])) + "\n" + _page(("b", ["unit", "deploy-staging"]), ("c", ["unit"])))
    assert live == {"a": frozenset({"unit"}), "b": frozenset({"unit", "deploy-staging"}), "c": frozenset({"unit"})}
    lines, same = rl.compare(declared, live)
    assert not same
    assert lines == ["same           a: ['unit']",
                     "differs        b: declared ['deploy-staging'], live ['deploy-staging', 'unit']",
                     "live only      c: ['unit'] (not in .github/runners.yaml)"]
    assert rl.compare(declared, {"a": frozenset({"unit"}), "b": frozenset({"deploy-staging"})}) == (
        ["same           a: ['unit']", "same           b: ['deploy-staging']"], True)


def test_the_comparison_refuses_an_empty_list_rather_than_report_every_runner_unregistered(monkeypatch, capsys):
    """A failed `gh api` before the pipe prints nothing on standard output: that is an error of its own, not a list of differences."""
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert rl.main(["compare"]) == 2
    assert "no runner list on standard input" in capsys.readouterr().out
