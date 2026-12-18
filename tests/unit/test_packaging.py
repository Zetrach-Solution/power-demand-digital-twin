"""The repository is a package with no dependency list, and every recipe that builds an environment installs it.

pyproject.toml declares the package so that `import dt` works from any folder, which is what lets a module stop editing sys.path. The lock stays the only
list of dependencies: the [project] table has no dependencies key, and the install is --no-deps --no-build-isolation with the setuptools the lock pins.
"""

import importlib.metadata
import os
import pathlib
import subprocess
import sys
import tomllib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
INSTALL = "-e . --no-deps --no-build-isolation"
RECIPES = ["orchestration/setup_pgdt_env.ps1", "orchestration/wsl/install_linux_env.sh", "governance/verify.py"]


def _pyproject():
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def test_the_package_declares_no_dependencies_and_builds_with_setuptools():
    cfg = _pyproject()
    assert cfg["project"]["name"] == "pgdt"
    assert "dependencies" not in cfg["project"] and "optional-dependencies" not in cfg["project"] and "dynamic" not in cfg["project"]
    assert cfg["build-system"]["build-backend"] == "setuptools.build_meta"
    find = cfg["tool"]["setuptools"]["packages"]["find"]
    # the repository, the substation load package and the scenario engine's package, from source
    assert find["include"] == ["dt", "dt.*", "substation_load", "substation_load.*", "pddt_scenarios", "pddt_scenarios.*"]
    assert find["where"] == [".", "packages/substation-load/src", "packages/scenario-engine/src"]


def test_the_scenario_types_are_declared_once_in_the_root_pyproject():
    assert not (REPO / "packages" / "scenario-engine" / "pyproject.toml").exists()     # no second place to declare an entry point
    declared = _pyproject()["project"]["entry-points"]["pddt.scenarios"]
    assert sorted(declared) == ["add_load", "add_pv", "add_storage"]


def test_the_installed_group_holds_each_scenario_type_exactly_once():
    names = [ep.name for ep in importlib.metadata.entry_points(group="pddt.scenarios")]
    assert sorted(names) == ["add_load", "add_pv", "add_storage"], names
    import pddt_scenarios.job  # noqa: F401  (the DAG scenario_run's module: every dependency comes from the lock)
    from pddt_scenarios.contract import modification_types
    assert sorted(modification_types()) == ["add_load", "add_pv", "add_storage"]


def test_the_one_base_case_source_is_the_published_build_and_the_job_finds_it(tmp_path, monkeypatch):
    declared = _pyproject()["project"]["entry-points"]["pddt.base_cases"]
    assert declared == {"pub": "pddt_scenarios.pub_source:PubBaseCaseSource.from_env"}   # the classmethod: installed_source calls it
    names = [ep.name for ep in importlib.metadata.entry_points(group="pddt.base_cases")]
    assert names == ["pub"], names
    from pddt_scenarios import job
    from pddt_scenarios.pub_source import PubBaseCaseSource
    dsn = tmp_path / "runner.dsn"
    dsn.write_text("dbname=pgdt_pub user=pub_scenario_runner\n", encoding="utf-8")
    monkeypatch.setenv(job.DSN_FILE_VAR, str(dsn))
    assert isinstance(job.installed_source(), PubBaseCaseSource)


def test_the_lock_pins_the_build_backend_with_hashes():
    lock = (REPO / "requirements_lock.txt").read_text(encoding="utf-8").splitlines()
    i = next(n for n, line in enumerate(lock) if line.startswith("setuptools=="))
    assert lock[i + 1].strip().startswith("--hash=sha256:")


@pytest.mark.parametrize("path", RECIPES)
def test_every_recipe_that_builds_an_environment_installs_the_repository(path):
    text = (REPO / path).read_text(encoding="utf-8")
    assert INSTALL in text, path + " builds an environment from the lock without installing the repository"


def test_dt_imports_from_another_folder_in_this_environment(tmp_path):
    done = subprocess.run([sys.executable, "-c", "import dt, sys; print(dt.__file__)"], cwd=tmp_path, capture_output=True, text=True)
    if done.returncode != 0 and os.environ.get("GITHUB_ACTIONS") != "true":
        pytest.skip("this environment was built before the repository was installed into it (see pyproject.toml for the recipe)")
    assert done.returncode == 0, done.stderr
    # a checkout of this repository, not necessarily this one: a worktree run with the main checkout's environment imports the main checkout's dt
    root = pathlib.Path(done.stdout.strip()).resolve().parent.parent
    assert tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"] == "pgdt", "dt comes from " + done.stdout.strip()
