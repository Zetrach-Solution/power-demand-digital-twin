"""The two tiers of contracts (2026-11-24): the unit job runs the contracts that read no database (`--no-db`), the database job runs the rest (`--db-only`) and only when a path
it reads changed. The split is derived from governance/contract_scope.py, never listed twice; the no-database tier fails closed."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tomllib

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import contract_scope as cs  # noqa: E402

SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8").replace("\r\n", "\n")
GATES = yaml.safe_load((REPO / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))
JOBS = GATES["jobs"]
ON = GATES.get("on", GATES.get(True))


def _step(job, name):
    return next(s for s in JOBS[job]["steps"] if s.get("name") == name)


def test_the_two_tiers_partition_every_contract_section_and_the_split_is_derived_not_listed():
    ids = [cid for cid, _, _ in cs.sections(SRC)]
    no_db = cs.no_db_ids(SRC)
    assert len(ids) == len(set(ids)) and set(no_db) | cs.DB_CONTRACTS == set(ids)
    assert not set(no_db) & cs.DB_CONTRACTS and cs.DB_CONTRACTS <= set(ids)                  # a database contract is a section; no section is in both
    assert no_db == []           # every file-only contract is a unit test (#492); C27, the last to leave, is below
    assert "no_db_ids" in (REPO / "governance" / "contract_scope.py").read_text(encoding="utf-8") and "NO_DB_CONTRACTS" not in SRC     # no second list


def test_each_tier_cuts_exactly_the_other_half_and_the_cut_source_is_valid():
    ids = {cid for cid, _, _ in cs.sections(SRC)}
    skip_no_db, why = cs.plan(SRC, None, state=False, fast=False, tier="no-db")
    skip_db_only, _ = cs.plan(SRC, None, state=False, fast=False, tier="db-only")
    assert set(skip_no_db) == cs.DB_CONTRACTS                                                       # nothing a database contract reads from was kept alive: the no-database half is independent
    kept_for_a_reader = ids - cs.DB_CONTRACTS - set(skip_db_only)
    assert set(skip_db_only) <= ids - cs.DB_CONTRACTS and not kept_for_a_reader       # no file-only contract defines a name a database contract reads: `_root` is in the header
    assert set(skip_no_db) | (ids - cs.DB_CONTRACTS) == ids                                         # together: every contract runs at least once
    assert "no-database tier" in why
    for skip in (skip_no_db, skip_db_only):
        out = cs.cut(SRC, skip, state_ids=skip, state_label="not run in this job")
        compile(out, "check_contracts.py", "exec")
        assert out.count("\n") == SRC.count("\n")                                                  # line numbers and the contract count (C27) do not move
        assert out.split("\n")[cs.end_line(SRC):] == SRC.split("\n")[cs.end_line(SRC):]           # the summary and the exit status survive the cut (the no-database tier cuts the last section)


def _undefined_names(source):
    """ruff's F821 over `source`, with the conditional code before the first contract heading blanked: a name stored there (`_root`) is not defined for a run that does not take that branch."""
    import ast
    import subprocess as sp
    first = min((a for _, a, _b in cs.sections(source)), default=cs.end_line(source))     # a tier that cuts every section leaves no heading
    lines = source.split(chr(10))
    for node in ast.parse(source).body:
        if node.lineno < first and isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
            for i in range(node.lineno - 1, node.end_lineno):
                lines[i] = ""
    r = sp.run([sys.executable, "-m", "ruff", "check", "--isolated", "--select", "F821", "--output-format", "concise", "--stdin-filename", "check_contracts.py", "-"], input=chr(10).join(lines),
               capture_output=True, text=True, encoding="utf-8")
    return r.returncode, r.stdout[-600:] + r.stderr[-300:]


def test_no_kept_section_of_either_tier_reads_a_name_that_only_a_cut_section_defines():
    """The database job once died with `NameError: _root` (2026-11-24): C16 defined it, the db-only tier cut C16, a later section read it. The cut source must have no undefined name."""
    for tier in ("no-db", "db-only"):
        skip, _ = cs.plan(SRC, None, state=False, fast=False, tier=tier)
        rc, out = _undefined_names(cs.cut(SRC, skip, state_ids=skip, state_label="not run in this job"))
        assert rc == 0, (tier, out)
    root_line = "\n_root = _pl.Path(__file__).resolve().parent.parent   # the repository root"
    assert SRC.count(root_line) == 1 and SRC.index(root_line) < SRC.index("\n# C1 ")        # the header defines it, outside any branch, so no cut can blank it
    planted = SRC.replace(root_line, "\n#").replace("\n# C21 ", root_line + "\n# C21 ", 1)       # the fault of 2026-11-24, planted: C15's section defines it
    rc, out = _undefined_names(cs.cut(planted, ["C15"], state_ids=["C15"], state_label="x"))      # the check can see the failure it is there for
    assert rc != 0 and "_root" in out


def _planted(tmp_path, body):
    """A copy of governance/ whose runner has one more section, first in file order and outside DB_CONTRACTS, running `body`."""
    gov = tmp_path / "governance"
    shutil.copytree(REPO / "governance", gov, ignore=shutil.ignore_patterns("__pycache__", "archive"))
    src = (gov / "check_contracts.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    marker = "# C1 "
    assert marker in src
    (gov / "check_contracts.py").write_text(src.replace(marker, "# C98 planted: a contract that is not a database contract but reads the database\n" + body + "\n" + marker, 1), encoding="utf-8")
    return gov / "check_contracts.py"


def _run(script):
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(REPO), "DT_DB_CONTAINER": "none-no-db", "DT_DSN": ""}
    return subprocess.run([sys.executable, str(script), "--no-db"], cwd=str(script.parent.parent), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def test_a_no_database_contract_that_queries_the_database_is_an_error_not_a_skip(tmp_path):
    r = _run(_planted(tmp_path, 'q("SELECT 1")'))
    assert r.returncode != 0 and "no-database tier" in (r.stderr + r.stdout) and "PASS  C98" not in r.stdout, (r.returncode, r.stderr[-400:])


def test_a_no_database_contract_that_starts_psql_or_docker_is_an_error_not_a_skip(tmp_path):
    for body in ('import subprocess as _s\n_s.run(["docker", "version"])', 'import subprocess as _s\n_s.run(["psql", "--version"])'):
        r = _run(_planted(tmp_path / ("p" + str(abs(hash(body)))), body))
        assert r.returncode != 0 and "no-database tier" in (r.stderr + r.stdout), (body, r.stderr[-400:])


def test_a_clean_no_database_run_passes_every_contract_of_its_half_and_cuts_the_rest():
    r = subprocess.run([sys.executable, str(REPO / "governance" / "check_contracts.py"), "--no-db"], cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                       env={**os.environ, "PYTHONUTF8": "1", "DT_DB_CONTAINER": "none-no-db", "DT_DSN": ""})
    assert r.returncode == 0, r.stdout[-600:] + r.stderr[-400:]
    assert "not run in this job" in r.stdout and "  FAIL  " not in r.stdout and f"passed {len(cs.sections(SRC))} / failed 0" in r.stdout


def test_c27_the_repositorys_own_contract_count_matches_the_runner():
    # Contract C27 (2026-08-05): README and CLAUDE.md once said "25 contracts" when there were 29. key_numbers.json guards the published figures (C15), but nothing
    # guarded the numbers the repository states about itself. The count is the runner's sections, one contract each (contract_scope.sections), so no cut moves it.
    n = len(cs.sections(SRC))
    found = []
    for name, pattern in (("README.md", r"\|\s*contracts\s*\|\s*(\d+)\s*\|"),
                          ("CLAUDE.md", r"(\d+)\s+contracts|contracts[^\d]{0,20}(\d+)\s+of them|`,\s*(\d+)\s+of them")):
        found += [(name, int(next(g for g in m.groups() if g))) for m in re.finditer(pattern, (REPO / name).read_text(encoding="utf-8"))]
    assert {name for name, _ in found} == {"README.md", "CLAUDE.md"}, f"no contract count found in a document: {found}"    # a pattern that stops matching fails
    assert [(name, v) for name, v in found if v != n] == [], f"the runner has {n} contracts: fix the document, not the contract"


def test_the_database_job_condition_and_the_push_trigger():
    assert "push" in ON and ON["push"]["branches"] == ["main"] and "pull_request" in ON
    assert JOBS["gates"]["if"].startswith("${{ (github.event_name == 'workflow_dispatch') && ")              # on request only (2026-12-09): no pull request, merge group or push
    assert "push" not in JOBS["gates"]["if"]                                                   # a push to main runs it, in full: no predicate of its own
    for name in ("unit", "web"):
        assert "github.event_name != 'push'" in JOBS[name]["if"], name                         # the other jobs do not run on a push
    assert JOBS["changes"]["if"] == "${{ github.event_name == 'pull_request' && !github.event.pull_request.draft }}"


def _if_holds(expr, event):
    """Evaluates a job's `if` for an event whose pull request is a same-repository, non-draft one when `event` is pull_request. In a merge group there is no pull request,
    so reading any of its fields is an error: the `if` must be decided before it gets there. `changes` has no output in a merge group, and nothing is cancelled."""
    import re

    def pr():
        if event != "pull_request":
            raise AssertionError(f"`if` reads a pull request field in a {event}: {expr}")
        return False

    py = expr.strip()[3:-2].strip()
    py = re.sub(r"github\.event\.pull_request\.head\.repo\.full_name", "repo()", py)
    py = re.sub(r"github\.event\.pull_request\.draft", "pr()", py)
    py = py.replace("github.repository", "'r'").replace("needs.changes.outputs.web", "''").replace("cancelled()", "False").replace("github.event_name", "EVENT")
    py = py.replace("&&", " and ").replace("||", " or ")
    py = re.sub(r"!(?!=)", " not ", py)
    return bool(eval(py, {"EVENT": event, "pr": pr, "repo": lambda: (pr(), "r")[1]}))       # noqa: S307 - the repository's own workflow text


def test_no_merge_queue_and_the_database_job_runs_on_request_only_with_every_contract():
    """There is no merge queue (decision 0068): no `merge_group` trigger. A manual run runs the database job, every contract; the pull request runs the others."""
    assert "merge_group" not in ON and "merge_group" not in yaml.safe_dump(GATES)
    for event in ("push", "pull_request"):
        assert not _if_holds(JOBS["gates"]["if"], event), event                                # the database job: on request only (2026-12-09)
    assert _if_holds(JOBS["gates"]["if"], "workflow_dispatch")
    for name in ("web", "unit"):
        assert _if_holds(JOBS[name]["if"], "pull_request"), name                               # T1: the pull request's own run
        assert _if_holds(JOBS[name]["if"], "workflow_dispatch"), name                          # and a manual run, which reads no pull request field
    assert not _if_holds(JOBS["changes"]["if"], "workflow_dispatch")                           # `changes` runs on a pull request only; `web`'s answer is then empty, not 'false'
    assert "needs.changes.outputs.web != 'false'" in JOBS["web"]["if"]
    run = _step("gates", "contracts and the golden reference")["run"]
    assert 'if [ "$GITHUB_EVENT_NAME" = pull_request ]; then mode=(--db-only); fi' in run and 'if [ "$GITHUB_EVENT_NAME" = push ]; then mode=(--skip-state); fi' in run   # a manual run's mode stays empty: every contract


UNIT_STEP = "pre-commit's manual stage (ruff, mypy, contracts that read no database) and pytest (the files the change reaches, on a pull request), side by side"


def test_the_unit_checks_run_pre_commit_beside_pytest_and_neither_hides_the_other():
    job = JOBS["unit"]
    assert job["env"]["DT_DB_CONTAINER"] == "none-no-db" and job["env"]["DT_DSN"] == ""   # every step of the job, none reaches a database
    run = next(s for s in job["steps"] if s.get("name") == UNIT_STEP)["run"]
    assert 'cpus="$(nproc)"' in run and '-n "$cpus"' in run                                    # the runner's CPUs
    # pre-commit's manual stage in the background, then pytest in the foreground (2026-12-09: no longer a minute before the tests)
    assert run.index("-m pre_commit run --hook-stage manual") < run.index("-m pytest")
    assert "check_imports" not in run                                                         # mypy holds the imports (pyproject.toml, [tool.mypy]; #876)
    assert 'PATH="$PWD/.venv/bin:$PATH" SKIP=pytest-changed,web-checks .venv/bin/python -m pre_commit run --hook-stage manual "${range[@]}"' in run   # hooks call `python`
    assert 'range=(--all-files)' in run and 'if [ -n "$BASE_SHA" ]; then range=(--from-ref "$BASE_SHA" --to-ref HEAD); fi' in run
    for gone in ("-m ruff", "-m mypy", "check_contracts.py"):
        assert gone not in run, gone                                                              # declared once, in .pre-commit-config.yaml (#869)
    assert run.count("2>&1 &\n") == 1
    assert 'wait "$hpid" || hooks=$?' in run and "|| tests=$?" in run                         # bash -e does not stop at the first
    assert run.rstrip().endswith('[ "$hooks" = 0 ] && [ "$tests" = 0 ]')
    assert 'cat "$RUNNER_TEMP/precommit.log"' in run                                          # pre-commit's log whole
    assert job["steps"][0]["with"]["fetch-depth"] == 0                                            # contract C21 reads the history


def test_the_gate_runs_every_manual_hook_but_pytest_and_web_and_lints_the_whole_repository_whatever_the_change():
    """The gate's SKIP leaves ruff, mypy and the contracts that read no database; each always runs and takes no file names, so a pull request's range
    narrows none of them: ruff checks `.` and mypy its configured files, as the gate did before it ran pre-commit. The pattern hooks (pygrep and
    fail) act on files, so the range narrows them to the changed files (tests/unit/test_precommit_hooks.py)."""
    hooks = {h["id"]: h for r in yaml.safe_load((REPO / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"] for h in r["hooks"]}
    assert set(hooks) - {"pytest-changed", "web-checks"} == {"ruff-check", "ruff-format", "mypy", "contracts-no-db", "db-layer-docker", "no-superuser-literal",
                                                             "english-only", "no-version-in-file-name", "retired-names", "retired-names-in-paths",
                                                             "psql-shell-out", "no-new-entry-point", "no-host-path",
                                                             "zizmor", "actionlint", "squawk", "migration-not-in-a-transaction"}
    for hid in ("ruff-check", "ruff-format", "mypy", "contracts-no-db"):
        assert hooks[hid]["always_run"] is True and hooks[hid]["pass_filenames"] is False, hid
        assert "manual" in hooks[hid].get("stages", ["manual"]), hid                             # no `stages`: every stage
    assert hooks["ruff-check"]["entry"] == "python -m ruff check ." and hooks["ruff-format"]["entry"] == "python -m ruff format --check ."
    assert hooks["mypy"]["entry"] == "python -m mypy" and "governance/check_contracts.py --no-db" in hooks["contracts-no-db"]["entry"]


def test_mypy_holds_that_every_import_resolves_a_negative_control(tmp_path):
    """The import check is mypy's (#876: governance/check_imports.py retired). Over every module of dt/ and pipelines/, with no ignore_missing_imports,
    a first-party module that moved, a name its module does not define and a package missing from the lock are errors; an installed package
    without types (pyproject.toml's follow_untyped_imports override) is not."""
    cfg = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
    assert cfg["files"] == ["dt", "pipelines"] and "ignore_missing_imports" not in cfg
    probe = tmp_path / "probe_876.py"
    probe.write_text("import dt.no_such_module_876\nfrom dt.paths import no_such_name_876\nimport no_such_package_876\nimport pandas\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "mypy", "--config-file", str(REPO / "pyproject.toml"), "--cache-dir", str(tmp_path / "cache"), str(probe)],
                       cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    errors = [ln for ln in r.stdout.splitlines() if ": error: " in ln]
    assert r.returncode == 1 and len(errors) == 3, r.stdout + r.stderr
    assert '"dt.no_such_module_876"  [import-not-found]' in errors[0] and '"no_such_name_876"  [attr-defined]' in errors[1]
    assert '"no_such_package_876"  [import-not-found]' in errors[2]                              # and pandas, installed without types, is silent


@pytest.mark.parametrize("hooks_rc, tests_rc, base", [(0, 0, ""), (1, 0, ""), (0, 1, ""), (2, 1, ""), (0, 0, "abc123"), (1, 0, "abc123")])
def test_the_side_by_side_step_fails_when_any_check_fails_and_prints_every_log(tmp_path, hooks_rc, tests_rc, base):
    """The step itself, run by bash -e as GitHub runs it, against a stand-in for .venv/bin/python that answers each program with a set exit code."""
    import re

    from bash_support import usable_bash
    bash = usable_bash()
    if bash is None:
        pytest.skip("no usable bash")
    run = next(s for s in JOBS["unit"]["steps"] if s.get("name") == UNIT_STEP)["run"]
    fake = tmp_path / ".venv" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text("#!/usr/bin/env bash\n"
                    f'case "$1" in -m) case "$2" in pytest) echo "pytest said $3 $5 $6 ${{9:-}} ${{10:-}}"; exit {tests_rc};; '
                    f'pre_commit) echo "pre-commit said ${{*:3}} SKIP=$SKIP first on PATH ${{PATH%%:*}}"; exit {hooks_rc};; esac;; esac\nexit 99\n', encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path), "BASE_SHA": base}
    cpus = subprocess.run([bash, "--noprofile", "--norc", "-c", "nproc"], env=env, capture_output=True, text=True, timeout=60).stdout.strip()
    r = subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", "-c", run], cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=60)
    assert (r.returncode == 0) == (hooks_rc == 0 and tests_rc == 0), r.stdout + r.stderr
    rng = f"--from-ref {base} --to-ref HEAD" if base else "--all-files"
    assert f"pre-commit said run --hook-stage manual {rng} SKIP=pytest-changed,web-checks first on PATH " in r.stdout
    assert re.search(r"first on PATH \S*/\.venv/bin\n", r.stdout), r.stdout                    # the hooks' `python` is the venv's
    assert f"ruff check, ruff format --check, mypy, contracts that read no database, zizmor, actionlint (exit {hooks_rc})" in r.stdout
    assert cpus and f"pytest said tests -n {cpus}" in r.stdout                                  # both ran and are shown
    assert ("--changed-from " + base in r.stdout) == bool(base)
    assert ("::error::pre-commit" in r.stdout) == (hooks_rc != 0)
    assert ("::error::pytest: exit" in r.stdout) == (tests_rc != 0)


def test_the_database_job_runs_the_database_half_on_a_pull_request_and_everything_on_a_push():
    run = _step("gates", "contracts and the golden reference")["run"]
    assert 'if [ "$GITHUB_EVENT_NAME" = pull_request ]; then mode=(--db-only); fi' in run and 'check_contracts.py "${mode[@]}"' in run
    golden = next(s for s in JOBS["gates"]["steps"] if s.get("id") == "golden")
    assert "golden.py --check" in golden["run"] and golden["if"] == "${{ steps.scope.outputs.needed != 'false' }}"   # every database-job run that needs it, a push too


def test_a_push_gives_the_state_cut_what_its_merge_brought_and_keeps_no_other_skip():
    run = _step("gates", "contracts and the golden reference")["run"]
    assert 'if [ "$GITHUB_EVENT_NAME" = push ]; then mode=(--skip-state); fi' in run          # the state rule, applied to what the merge brought (contract_scope.change_base)
    assert "--changed-from" not in run                                                      # a push keeps no skip predicate for the other database contracts


def test_a_push_run_is_not_cancelled_by_the_next_merge_and_a_pull_request_run_still_is():
    assert GATES["concurrency"] == {"group": "gates-${{ github.ref }}", "cancel-in-progress": "${{ github.event_name != 'push' }}"}


def test_the_changes_job_asks_the_bases_contract_scope_for_the_front_end_alone_and_a_failure_runs_it():
    n = _step("changes", "does the front end need to run? (the base's contract_scope decides)")
    assert n["id"] == "n" and 'python3 -I -S governance/contract_scope.py --needs-front-end' in n["run"]      # the standard library only: no environment is built for it
    assert JOBS["changes"]["outputs"] == {"web": "${{ steps.n.outputs.web }}"}                 # the database job asks its own question (its `scope` step)
    assert n["env"]["CHANGED_FILES_JSON"] == "${{ steps.l.outputs.all_files }}"
    assert JOBS["changes"]["runs-on"] == "ubuntu-latest" and JOBS["changes"]["defaults"]["run"]["shell"] == "bash"
    assert "exit 0" in n["run"] and 'echo "web=$answer"' in n["run"]                           # nothing written on a failure: the output is empty, which is not 'false'
    assert "[ ! -f governance/contract_scope.py ]" in n["run"]                                 # no base file: no answer, so the web job runs
    steps = JOBS["changes"]["steps"]
    checkout = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert len(checkout) == 1 and steps.index(checkout[0]) < steps.index(n)
    w = checkout[0]["with"]
    assert w["ref"] == "${{ github.base_ref }}" and w["sparse-checkout"].split() == list(cs.FRONT_END_SPARSE)   # the BASE's copy judges, and only what it reads is fetched
    assert w["sparse-checkout-cone-mode"] is False and w["filter"] == "blob:none" and w["fetch-depth"] == 1 and w["persist-credentials"] is False
    assert checkout[0]["continue-on-error"] is True
    assert not [s for s in steps if s.get("uses") == "./.github/actions/setup-pgdt"]                # no Python environment: the job is seconds, not 55 s


def test_no_required_check_waits_for_changes_and_the_database_job_asks_the_bases_rule_itself():
    """`changes` cost a runner wave (27 s queued, 12 s run at the median, 2026-12-04) before the database job could even queue. The job now asks the base's rule in its
    first step after the checkout, and every later step runs unless the answer is 'false', so a skip is a success of the required check, never a missing one."""
    for name in ("gates", "unit"):
        assert "changes" not in (JOBS[name].get("needs") or []), name
    steps = JOBS["gates"]["steps"]
    scope = next(s for s in steps if s.get("id") == "scope")
    assert scope["if"] == "${{ github.event_name == 'pull_request' }}"                          # a push and a manual run have no answer: everything runs
    assert steps.index(scope) == 1 and str(steps[0].get("uses", "")).startswith("actions/checkout@") and steps[0]["with"]["fetch-depth"] == 0
    assert "git show 'HEAD^1:governance/contract_scope.py'" in scope["run"] and "python3 -I -S \"$dir/contract_scope.py\" --needs-db-job" in scope["run"]
    assert "git diff --name-only --no-renames 'HEAD^1' HEAD" in scope["run"] and 'echo "needed=$answer"' in scope["run"]
    for s in steps[2:]:
        assert "steps.scope.outputs.needed != 'false'" in s.get("if", "") or s.get("if") == "${{ github.event_name != 'pull_request' }}" or \
            "steps.golden.outputs." in s.get("if", ""), s.get("name")


def _scope_env(tmp_path):
    """GITHUB_OUTPUT, RUNNER_TEMP and a PATH whose python3 is this interpreter (the runner image's python3; on Windows the name is the Store's stand-in)."""
    out, temp, shim = tmp_path / "github_output", tmp_path / "runner_temp", tmp_path / "shim"
    out.write_text("", encoding="utf-8")
    temp.mkdir()
    shim.mkdir()
    (shim / "python3").write_text(f'#!/usr/bin/env bash\nexec "{pathlib.Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    (shim / "python3").chmod(0o755)
    return out, {**os.environ, "GITHUB_OUTPUT": out.as_posix(), "RUNNER_TEMP": temp.as_posix(), "PATH": str(shim) + os.pathsep + os.environ.get("PATH", "")}


def _merge_repo(tmp_path, bash, changed):
    """A base commit holding this checkout's contract_scope.py, a pull request commit that writes `changed`, and the merge of the two, checked out as GitHub does."""
    repo = tmp_path / "repo"
    (repo / "governance").mkdir(parents=True)
    shutil.copyfile(REPO / "governance" / "contract_scope.py", repo / "governance" / "contract_scope.py")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "base"], ["checkout", "-q", "-b", "pr"]):
        subprocess.run(git + argv, cwd=str(repo), check=True, capture_output=True)
    for f in changed:
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text("x\n", encoding="utf-8")
    for argv in (["add", "-A"], ["commit", "-q", "-m", "pr"], ["checkout", "-q", "main"], ["merge", "-q", "--no-ff", "-m", "merge", "pr"]):
        subprocess.run(git + argv, cwd=str(repo), check=True, capture_output=True)
    return repo


@pytest.mark.parametrize("changed, want", [(["docs/decisions/0048.md", "web/src/a.tsx"], "needed=false"), (["docs/a.md", "dt/db/client.py"], "needed=true"),
                                           ([".github/workflows/gates.yml"], "needed=true")])
def test_the_scope_step_answers_from_the_merge_commit_as_github_checks_it_out(tmp_path, changed, want):
    from bash_support import usable_bash
    bash = usable_bash()
    if bash is None:
        pytest.skip("no usable bash")
    repo = _merge_repo(tmp_path, bash, changed)
    run = next(s for s in JOBS["gates"]["steps"] if s.get("id") == "scope")["run"]
    out, env = _scope_env(tmp_path)
    r = subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", "-c", run], cwd=str(repo), env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert out.read_text(encoding="utf-8").strip() == want, (r.stdout, r.stderr)


def test_the_scope_step_gives_no_answer_when_the_checkout_is_not_a_merge(tmp_path):
    from bash_support import usable_bash
    bash = usable_bash()
    if bash is None:
        pytest.skip("no usable bash")
    repo = _merge_repo(tmp_path, bash, ["docs/a.md"])
    subprocess.run(["git", "checkout", "-q", "pr"], cwd=str(repo), check=True, capture_output=True)
    run = next(s for s in JOBS["gates"]["steps"] if s.get("id") == "scope")["run"]
    out, env = _scope_env(tmp_path)
    r = subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", "-c", run], cwd=str(repo), env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and out.read_text(encoding="utf-8") == "" and "the database job runs" in r.stdout, (r.stdout, r.stderr)


def test_db_job_needed_runs_the_job_for_a_path_a_database_contract_reads_or_a_file_that_defines_it_and_in_doubt():
    assert not cs.db_job_needed(["docs/decisions/0048.md", "tests/unit/test_x.py", "web/src/a.tsx"])
    assert cs.db_job_needed(["docs/decisions/0048.md", "dt/db/client.py"])
    for gate in sorted(cs.DB_JOB_GATE_FILES):
        assert cs.db_job_needed([gate]), gate                                                   # contract_scope.py is not in db_contracts_needed's rule, but it defines the job
    assert cs.db_job_needed([]) and cs.db_job_needed(None)


def test_the_needs_db_job_command_answers_true_in_doubt():
    def ask(value):
        env = {**os.environ}
        env.pop("CHANGED_FILES_JSON", None)
        if value is not None:
            env["CHANGED_FILES_JSON"] = value
        return subprocess.run([sys.executable, str(REPO / "governance" / "contract_scope.py"), "--needs-db-job"], env=env, capture_output=True, text=True).stdout.strip()
    assert ask(json.dumps(["docs/a.md"])) == "false" and ask(json.dumps(["dt/x.py"])) == "true"
    assert ask(None) == "true" and ask("not json") == "true" and ask("[]") == "true" and ask('{"a": 1}') == "true"


def test_front_end_needed_runs_the_front_end_for_what_it_reads_and_in_doubt():
    """`changes.web` (the `web` job and the end-to-end shards): web/, the product copy and the Python that reads it, the API description, the files that define the jobs."""
    for path in ("web/src/a.tsx", "web/e2e/shell.spec.ts", "docs/product/copy/ui.md", "dt/api/openapi.yaml", "db/pub/load_product_text.py", "dt/core/disclosure_rules.py",
                 "dt/publish/product_text.py", "dt/core/__init__.py", ".github/workflows/gates.yml", ".github/actions/setup-pgdt/action.yml", "requirements_lock.txt",
                 "governance/contract_scope.py"):
        assert cs.front_end_needed(["docs/decisions/0048.md", path]), path
    for path in ("docs/decisions/0048.md", "tests/unit/test_x.py", "dt/engine/estimate/x.py", "governance/golden.py", "docs/product/notes.md", "orchestration/x.py",
                 "governance/runner_labels.py", "conf/deploy/staging_deploy.py", "RUNBOOK.md", ".github/workflows/e2e.yml"):
        assert not cs.front_end_needed([path]), path
    assert cs.front_end_needed([]) and cs.front_end_needed(None)


def test_each_front_end_job_runs_for_its_own_workflow_file_and_the_end_to_end_specs_for_what_the_browser_renders():
    """e2e.yml's shards: the front end's inputs, the environment, the rule and e2e.yml (web/playwright.config.ts and the specs are under web/); gates.yml is the `web`
    job's file, not theirs. A pull request of governance/, conf/deploy/, orchestration/, tests/ or documents alone runs no shard (two such ran all eight on 2026-12-04)."""
    for path in ("web/src/a.tsx", "web/e2e/shell.spec.ts", "web/playwright.config.ts", "docs/product/copy/ui.md", "dt/api/openapi.yaml", "dt/publish/product_text.py",
                 ".github/workflows/e2e.yml", ".github/actions/setup-pgdt/action.yml", "requirements_lock.txt", "governance/contract_scope.py"):
        assert cs.front_end_needed(["docs/decisions/0048.md", path], job="e2e"), path
    for paths in ([".github/workflows/gates.yml"], ["RUNBOOK.md", "governance/runner_labels.py", "tests/unit/test_runner_labels.py"],
                  ["RUNBOOK.md", "conf/deploy/staging_deploy.py", "orchestration/availability_ping.py", "tests/unit/test_staging_deploy.py"]):
        assert not cs.front_end_needed(paths, job="e2e"), paths
    assert cs.front_end_needed([".github/workflows/gates.yml"]) and not cs.front_end_needed([".github/workflows/e2e.yml"])
    assert cs.front_end_needed([], job="e2e") and cs.front_end_needed(None, job="e2e")


def _sparse(pattern):
    """A non-cone sparse-checkout pattern of the forms FRONT_END_SPARSE uses (anchored, `*` within a folder, `**/` any folders) as a regular expression."""
    import re
    assert pattern.startswith("/") and "?" not in pattern and "[" not in pattern and "!" not in pattern, pattern
    out = re.escape(pattern[1:]).replace(r"\*\*/", "(?:.*/)?").replace(r"\*", "[^/]*")
    return re.compile(out + r"\Z")


def test_the_changes_jobs_sparse_checkout_holds_everything_the_front_end_rule_reads(tmp_path):
    """The `changes` jobs check out only FRONT_END_SPARSE of the base. With the rule's file alone, front_end_inputs could not read the loader and every answer was
    "in doubt": web and all eight end-to-end shards ran on every pull request. A tree of exactly what the patterns select must give the whole tree's inputs and answers."""
    tracked = subprocess.run(["git", "ls-files"], cwd=str(REPO), capture_output=True, text=True, check=True).stdout.splitlines()
    rx = [_sparse(p) for p in cs.FRONT_END_SPARSE]
    picked = [f for f in tracked if any(r.match(f) for r in rx)]
    assert "governance/contract_scope.py" in picked and "web/scripts/bundle_rows.py" in picked and not [f for f in picked if f.startswith("web/src/")]
    for f in picked:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / f, tmp_path / f)
    full = cs.front_end_inputs()
    assert "*unreadable*" not in full and cs.front_end_inputs(tmp_path) == full
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    for question in ("--needs-front-end", "--needs-e2e"):
        for files, want in ((["RUNBOOK.md", "governance/runner_labels.py"], "false"), (["docs/product/copy/ui.md"], "true"), (sorted(full)[:1], "true")):
            env["CHANGED_FILES_JSON"] = json.dumps(files)
            r = subprocess.run([sys.executable, "-I", "-S", str(tmp_path / "governance" / "contract_scope.py"), question], cwd=str(tmp_path), env=env,
                               capture_output=True, text=True)
            assert r.stdout.strip() == want, (question, files, r.stdout, r.stderr[-300:])
    (tmp_path / "web" / "scripts" / "bundle_rows.py").unlink()
    assert cs.front_end_needed(["RUNBOOK.md"], tmp_path)                                          # what the patterns miss is "in doubt", never a skip
    inputs = cs.front_end_inputs()
    assert {"web/scripts/bundle_rows.py", "db/pub/load_product_text.py", "dt/publish/product_text.py", "dt/core/disclosure_rules.py"} <= inputs


def test_the_front_ends_python_inputs_are_found_from_the_imports_not_listed(tmp_path):
    (tmp_path / "web" / "scripts").mkdir(parents=True)
    (tmp_path / "db" / "pub").mkdir(parents=True)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "web" / "scripts" / "bundle_rows.py").write_text("import loader\nimport json\n", encoding="utf-8")
    (tmp_path / "db" / "pub" / "loader.py").write_text("from pkg import helper\n", encoding="utf-8")
    (tmp_path / "pkg" / "__init__.py").write_text("import pkg.inner\n", encoding="utf-8")
    (tmp_path / "pkg" / "helper.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "pkg" / "inner.py").write_text("y = 2\n", encoding="utf-8")
    assert cs.front_end_inputs(tmp_path) == {"web/scripts/bundle_rows.py", "db/pub/loader.py", "pkg/__init__.py", "pkg/helper.py", "pkg/inner.py"}
    assert cs.front_end_needed(["pkg/inner.py"], tmp_path) and not cs.front_end_needed(["pkg/other.py"], tmp_path)
    (tmp_path / "pkg" / "inner.py").write_text("def (:\n", encoding="utf-8")
    assert cs.front_end_needed(["pkg/other.py"], tmp_path)                                        # a file that cannot be read: in doubt, the front end runs


def test_the_needs_front_end_command_answers_true_in_doubt():
    def ask(value):
        env = {k: v for k, v in os.environ.items() if k != "CHANGED_FILES_JSON"}
        if value is not None:
            env["CHANGED_FILES_JSON"] = value
        return subprocess.run([sys.executable, "-I", "-S", str(REPO / "governance" / "contract_scope.py"), "--needs-front-end"], env=env, capture_output=True, text=True).stdout.strip()
    assert ask(json.dumps(["docs/a.md"])) == "false" and ask(json.dumps(["web/x.ts"])) == "true"
    assert ask(None) == "true" and ask("not json") == "true" and ask("[]") == "true"
    e2e = subprocess.run([sys.executable, "-I", "-S", str(REPO / "governance" / "contract_scope.py"), "--needs-e2e"], capture_output=True, text=True,
                         env={**{k: v for k, v in os.environ.items() if k != "CHANGED_FILES_JSON"}, "CHANGED_FILES_JSON": json.dumps([".github/workflows/gates.yml"])})
    assert e2e.stdout.strip() == "false"                                                           # gates.yml is the `web` job's file, not the shards'
    r = subprocess.run([sys.executable, str(REPO / "governance" / "contract_scope.py"), "--needs-anything"], capture_output=True, text=True)
    assert r.returncode != 0                                                                       # an unknown question gets no answer, so the job runs


def test_the_front_end_jobs_run_on_the_same_answer_and_the_end_to_end_shards_are_gathered():
    """gates.yml's `web` and e2e.yml's shards run on the one rule (contract_scope.front_end_needed), each workflow asking the base's copy as gates.yml asks it."""
    e2e = yaml.safe_load((REPO / ".github" / "workflows" / "e2e.yml").read_text(encoding="utf-8"))
    E2E = e2e["jobs"]
    assert set(e2e[True]) == {"workflow_dispatch"} and "changes" not in E2E                      # on request only (2026-12-08): no pull_request, merge_group or push; a manual run runs every shard
    assert "needs.changes.outputs.web != 'false'" in JOBS["web"]["if"] and "changes" in JOBS["web"]["needs"] and "github.event_name != 'push'" in JOBS["web"]["if"]
    shards = E2E["e2e"]
    assert "needs" not in shards and "if" not in shards and shards["runs-on"] == "ubuntu-latest"             # no scope condition: a manual run runs every shard
    assert shards["strategy"]["fail-fast"] is False and shards["strategy"]["matrix"]["shard"] == list(range(1, len(shards["strategy"]["matrix"]["shard"]) + 1))
    spec = next(s for s in shards["steps"] if s.get("name") == "the specs of this shard")
    assert spec["env"] == {"PGDT_E2E_SHARD": "${{ matrix.shard }}/${{ strategy.job-total }}"} and spec["run"] == "npx playwright test"   # no --shard: see web/e2e/shard.ts
    report = next(s for s in shards["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@"))
    assert "${{ matrix.shard }}" in report["with"]["name"] and report["if"] == "${{ failure() }}"           # one report per failed shard, no name clash
    gather = E2E["e2e_all"]
    assert gather["name"] == "end-to-end (web/e2e)" and gather["needs"] == ["e2e"] and not [s for s in gather["steps"] if "uses" in s]
    assert "!cancelled()" in gather["if"]                                                                                # runs whatever the shards concluded
    assert gather["steps"][0]["env"] == {"SHARDS": "${{ needs.e2e.result }}"} and gather["steps"][0]["run"].rstrip().endswith('[ "$SHARDS" = success ]')


def test_contract_scope_runs_on_the_standard_library_alone_as_the_changes_job_runs_it():
    """The `changes` job runs the base's contract_scope.py with the runner image's python3 -I -S (no site-packages, no environment built): a third-party import
    would leave its answer empty, and every pull request would run the database job."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["CHANGED_FILES_JSON"] = json.dumps(["docs/a.md"])
    r = subprocess.run([sys.executable, "-I", "-S", str(REPO / "governance" / "contract_scope.py"), "--needs-db-job"], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "false", r.stderr[-400:]
