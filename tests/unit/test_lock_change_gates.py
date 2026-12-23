"""A pull request that changes the lock gets the database job and the whole unit suite (#364), and the rule that says so is load-bearing.

DEPENDENCY_FILES in governance/contract_scope.py decides the database job. Its test runs the rule's check on the real file, then on a mutant of that file with the lock
dropped from the rule, and asserts the check holds on the first and fails on the second: a rule that stops listing the lock cannot go unnoticed. The whole unit suite
needs no rule: the shards of .github/workflows/gates.yml's unit tests (`unit_pytest`) run every test between them on every pull request, whatever it changes, and tests
hold that (this file, and tests/unit/test_ci_shard.py, which holds the shards to a partition of the suite). What the lock brings in is judged by GitHub's dependency
review (.github/workflows/supply_chain.yml), which reads the dependency graph and needs no rule here.
"""
import pathlib
import re
import types

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCOPE = ROOT / "governance" / "contract_scope.py"
GATES = ROOT / ".github" / "workflows" / "gates.yml"
LOCK = "requirements_lock.txt"


def _text(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _load(path, src):
    """A fresh module built from `src` as if it were `path`, so a mutant never touches the module other tests import."""
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(src, str(path), "exec"), mod.__dict__)
    return mod


def _drop(src, name):
    """The mutant: every quoted listing of `name` renamed, so the rule no longer lists it and the source still parses."""
    assert src.count(f'"{name}"') >= 1, f"{name} is not listed in the source at all"
    return src.replace(f'"{name}"', f'"{name}.mutant"')


def scope_runs_the_database_job(src, name):
    """contract_scope: a change to `name` runs the database job and every database contract, even if a safe place lists it (the state that skipped Zetrach-Solution/power-grid-dt-history#1858's job)."""
    mod = _load(SCOPE, src)
    if not (mod.db_job_needed([name]) and mod.plan(_text(ROOT / "governance" / "check_contracts.py"), [name])[0] == []):
        return False
    mod.SKIP_DB_FILES = mod.SKIP_DB_FILES | {name}
    return mod.db_job_needed([name]) and mod.db_contracts_needed([name])


@pytest.mark.parametrize("name", [LOCK, "pyproject.toml"])
def test_dropping_a_dependency_file_from_the_database_job_rule_is_caught(name):
    src = _text(SCOPE)
    assert scope_runs_the_database_job(src, name)
    assert not scope_runs_the_database_job(_drop(src, name), name), f"the mutant without {name} still runs the database job: the rule is not load-bearing"


def test_the_unit_shards_run_the_tests_the_change_reaches_on_every_pull_request():
    """gates.yml's `unit_pytest` shards: no `needs` and no path condition that could skip them, and their one pytest step runs the folder `tests` with no selection
    but the shard's and the change's (`--ci-shard`, `--changed-from`; tests/unit/test_ci_shard.py)."""
    job = yaml.safe_load(_text(GATES))["jobs"]["unit_pytest"]
    assert "needs" not in job and "outputs." not in str(job.get("if", "")), job.get("if")
    runs = [str(st.get("run", "")) for st in job["steps"] if "-m pytest" in str(st.get("run", ""))]
    assert len(runs) == 1 and re.search(r"-m pytest tests\s", runs[0]), runs
    assert not re.search(r"\s(-k|-m|--deselect|--ignore|--ignore-glob|--lf|--sw)\b", runs[0].split("-m pytest", 1)[1]), runs
    assert '--ci-shard "$SHARD/$SHARDS"' in runs[0]
