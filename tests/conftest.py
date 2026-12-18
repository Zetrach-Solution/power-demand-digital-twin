"""The whole test tree's options.

`--ci-shard I/N` runs only the test files of shard I of N (tests/ci_shard.py), which gates.yml's `unit_pytest` jobs use to split the suite across containers. The other
shards' files are skipped before pytest imports them. Without the option every file is collected, as before.

`--changed-from BASE` runs only the test files the change `git diff --name-only BASE...HEAD` can reach (governance/contract_scope.py, `tests_needed`: the import graph
and the tests that read a file as text), or the whole suite when that rule answers "everything". With `--ci-shard`, the shard applies to the selected files. A run that
selected nothing in its shard ends green (exit code 5 becomes 0) when this option was given, and only then.

The shared fixtures are tests/unit/conftest.py's.

Hypothesis runs under a settings profile: `unit` (the default) draws fewer examples per property so the scenario engine's property tests fit the unit
job's time; `thorough` draws Hypothesis' own default and more, for a run by hand or a nightly (`HYPOTHESIS_PROFILE=thorough`). A test's own
`@settings` still overrides either. Neither has a deadline, and neither runs the too_slow health check: an example over 8,760 hours can take
longer than Hypothesis' default 200 ms on a loaded runner (the whole suite on every worker, mypy beside it), and a slow example or a slow
draw fails a correct property as DeadlineExceeded, Flaky or FailedHealthCheck. The unit job's time limit bounds the run instead.
"""
import os
import pathlib
import subprocess
import sys

import ci_shard
import pytest
from hypothesis import HealthCheck, settings

settings.register_profile("unit", max_examples=15, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("thorough", max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "unit"))


def pytest_addoption(parser):
    parser.addoption("--ci-shard", default=None, metavar="I/N",
                     help="run only the test files of shard I of N, a partition of tests/ by a stable hash of each file's path (tests/ci_shard.py)")
    parser.addoption("--changed-from", default=None, metavar="BASE",
                     help="run only the test files a change since BASE can reach, by the import graph (governance/contract_scope.py tests_needed); the whole suite when it cannot tell")


def _changed_paths(base):
    """The paths `git diff --name-only BASE...HEAD` lists, or None when git cannot list them."""
    d = subprocess.run(["git", "diff", "--name-only", "--no-renames", f"{base}...HEAD"], cwd=str(ci_shard.ROOT), capture_output=True, text=True, encoding="utf-8")
    return [line for line in d.stdout.splitlines() if line.strip()] if d.returncode == 0 else None


def pytest_configure(config):
    spec = config.getoption("--ci-shard")
    if spec is not None:
        try:
            config.ci_shard = ci_shard.parse(spec)
        except ValueError as e:
            raise pytest.UsageError(str(e)) from None
    base = config.getoption("--changed-from")
    if base is not None:
        if str(ci_shard.ROOT / "governance") not in sys.path:
            sys.path.insert(0, str(ci_shard.ROOT / "governance"))
        import contract_scope
        files, why = contract_scope.tests_scope(_changed_paths(base), ci_shard.ROOT)
        total = len(ci_shard.test_files())
        config.changed_selected = None if files is None else set(files)
        config.changed_line = (f"changed since {base}: the whole suite, {total} test files ({why})" if files is None
                               else f"changed since {base}: {len(files)} of {total} test files selected")


def pytest_report_collectionfinish(config):
    line = getattr(config, "changed_line", None)
    return [line] if line else []


def pytest_sessionfinish(session, exitstatus):
    if exitstatus == 5 and session.config.getoption("--changed-from") is not None:      # nothing selected here is a pass, only for a run that selects
        session.exitstatus = 0


def pytest_ignore_collect(collection_path, config):
    shard = getattr(config, "ci_shard", None)
    selected = getattr(config, "changed_selected", None)
    if (shard is None and selected is None) or not ci_shard.is_test_file(collection_path.name) or not collection_path.is_file():
        return None
    try:
        rel = pathlib.Path(collection_path).resolve().relative_to(ci_shard.ROOT).as_posix()
    except ValueError:
        return None
    if selected is not None and rel not in selected:
        return True
    return True if shard is not None and ci_shard.shard_of(rel, shard[1]) != shard[0] else None
