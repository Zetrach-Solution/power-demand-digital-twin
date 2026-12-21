"""Every workflow job that runs Python builds its environment through the one composite action (2026-11-22).

Five workflows each built the environment by hand, on runners that differ (user account, service account, GitHub-hosted), and each drifted: one lacked `-e .`, one
could not find uv. One recipe, `.github/actions/setup-pgdt` over `orchestration/setup_pgdt_env.ps1`, is what a job uses; this test fails a job that runs a repository
Python without it.
"""
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
ACTION = "./.github/actions/setup-pgdt"
# jobs that run Python without the action, with the reason
EXEMPT = {
    ("gates.yml", "changes"): "runs only the base's contract_scope.py, which reads the standard library, with the runner's own python3 -I -S",
    ("promote.yml", "deploy"): "runs in the ESI account's own clone, whose .venv install_user_env.sh builds from the lock (decision 0073); no checkout",
}


def _jobs():
    for f in sorted(WORKFLOWS.glob("*.yml")):
        wf = yaml.safe_load(f.read_text(encoding="utf-8"))
        for name, job in (wf.get("jobs") or {}).items():
            yield f.name, name, job


def _runs_python(job):
    text = " ".join(str(s.get("run", "")) for s in job.get("steps", []))
    return ".venv/Scripts/python.exe" in text or ".venv/bin/python" in text or "python " in text


def test_every_job_that_runs_python_builds_its_environment_with_the_action():
    bad = []
    for f, name, job in _jobs():
        if (f, name) in EXEMPT or not _runs_python(job):
            continue
        uses = [s.get("uses") for s in job.get("steps", [])]
        if ACTION not in uses:
            bad.append(f"{f}:{name}")
    assert not bad, f"jobs that run Python without {ACTION}: {bad}"


def test_the_action_comes_after_checkout_and_before_the_first_python_step():
    for f, name, job in _jobs():
        steps = job.get("steps", [])
        uses = [s.get("uses") for s in steps]
        if ACTION not in uses:
            continue
        i = uses.index(ACTION)
        assert any(str(u).startswith("actions/checkout") for u in uses[:i]), f"{f}:{name} sets up before it checks out"
        for s in steps[:i]:
            assert ".venv" not in str(s.get("run", "")), f"{f}:{name} uses the environment before it exists"


def test_the_exemptions_still_name_real_jobs():
    names = {(f, n) for f, n, _ in _jobs()}
    assert {k for k in EXEMPT if (WORKFLOWS / k[0]).exists()} <= names, set(EXEMPT) - names      # an exemption for a workflow that lives elsewhere names nothing here


def test_there_is_one_recipe_for_the_environment():
    text = (ROOT / "orchestration" / "setup_pgdt_env.ps1").read_text(encoding="utf-8")
    assert "-r requirements_lock.txt" in text and "-e . --no-deps --no-build-isolation" in text
    for f in ("gates.yml", "full_suite.yml", "build_images.yml"):
        if not (WORKFLOWS / f).exists():
            continue
        assert "uv pip install" not in (WORKFLOWS / f).read_text(encoding="utf-8"), f + " builds an environment by hand"


def test_the_action_manifest_is_a_valid_mapping_with_its_steps():
    m = yaml.safe_load((ROOT / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8"))
    assert isinstance(m, dict) and m["runs"]["using"] == "composite" and m["runs"]["steps"][0]["shell"]


def test_a_github_hosted_runner_gets_uv_from_astrals_action_with_its_cache_before_the_linux_step():
    """A GitHub-hosted runner has no uv; the runner pool's image has one, so the action runs there only on a hosted runner (2026-12-09)."""
    m = yaml.safe_load((ROOT / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8"))
    steps = m["runs"]["steps"]
    uv = [i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("astral-sh/setup-uv@")]
    assert len(uv) == 1 and uv[0] < steps.index(_linux_step())
    step = steps[uv[0]]
    assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", step["uses"])                                    # pinned by commit
    assert step["if"] == "${{ runner.os == 'Linux' && runner.environment == 'github-hosted' }}"
    assert step["with"] == {"enable-cache": True, "cache-dependency-glob": "requirements_lock.txt"}


def _linux_step():
    m = yaml.safe_load((ROOT / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8"))
    return next(s for s in m["runs"]["steps"] if "Linux" in s["name"])


def _run_linux_step(tmp_path, baked, install="true", venv_exists=False):
    """The action's Linux step, run by bash in a checkout under tmp_path, with a fake `uv` that records its arguments and an image environment whose
    recorded lock hash is `baked` (None: no image environment). Returns (completed process, the uv calls, the checkout)."""
    import hashlib
    import os
    import subprocess

    from bash_support import usable_bash
    bash = usable_bash()
    if bash is None:
        pytest.skip("no usable bash")
    work = tmp_path / "checkout"
    work.mkdir()
    lock = b"numpy==2.0.0 \\\n    --hash=sha256:00\n"
    (work / "requirements_lock.txt").write_bytes(lock)
    if venv_exists:
        (work / ".venv").mkdir()
    image = tmp_path / "image-venv"
    image.mkdir()
    if baked is not None:
        (image / ".pgdt-lock-sha256").write_text((hashlib.sha256(lock).hexdigest() if baked == "same" else baked) + "\n", encoding="utf-8")
    tools = tmp_path / "tools"
    tools.mkdir()
    calls = tmp_path / "uv_calls.txt"
    (tools / "uv").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{calls.as_posix()}"\n', encoding="utf-8", newline="\n")
    (tools / "uv").chmod(0o755)
    env = {**os.environ, "DIRECTORY": work.as_posix(), "INSTALL_REPOSITORY": install, "VIRTUAL_ENV": image.as_posix() if baked is not None else "",
           "PATH": str(tools) + os.pathsep + os.environ.get("PATH", "")}
    r = subprocess.run([bash, "-c", _linux_step()["run"]], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r, (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []), work


def test_the_linux_step_reuses_the_image_environment_for_the_same_lock_and_installs_only_the_repository(tmp_path):
    r, calls, work = _run_linux_step(tmp_path, "same")
    assert r.returncode == 0, r.stderr
    assert (work / ".venv" / ".pgdt-lock-sha256").exists()                          # .venv is the image's environment
    assert calls == ["pip install -q -p .venv/bin/python -e . --no-deps --no-build-isolation"], calls
    assert "::warning::" not in r.stdout


def test_the_linux_step_installs_nothing_for_the_same_lock_when_the_repository_is_not_installed(tmp_path):
    r, calls, work = _run_linux_step(tmp_path, "same", install="false")
    assert r.returncode == 0, r.stderr
    assert (work / ".venv" / ".pgdt-lock-sha256").exists() and calls == []


@pytest.mark.parametrize("baked", ["0" * 64, None])
def test_the_linux_step_builds_from_the_lock_for_another_lock_or_no_image_environment(tmp_path, baked):
    r, calls, work = _run_linux_step(tmp_path, baked)
    assert r.returncode == 0, r.stderr
    assert calls[:2] == ["venv -q .venv --python python3.12", "pip install -q -p .venv/bin/python -r requirements_lock.txt"], calls
    assert calls[2:] == ["pip install -q -p .venv/bin/python -e . --no-deps --no-build-isolation"]
    assert ("::warning::the runner image's environment was built from another lock" in r.stdout) == (baked is not None)   # a stale image says so; no image is silent


def test_the_linux_step_never_links_over_an_existing_environment(tmp_path):
    r, calls, work = _run_linux_step(tmp_path, "same", venv_exists=True)
    assert r.returncode == 0, r.stderr
    assert calls[0] == "venv -q .venv --python python3.12" and not (work / ".venv" / ".pgdt-lock-sha256").exists()


def test_install_repository_false_builds_the_venv_from_the_lock_only():
    """`uv pip install -e .` executes pyproject.toml; a job that needs the locked packages only asks for the lock alone."""
    m = yaml.safe_load((ROOT / ".github" / "actions" / "setup-pgdt" / "action.yml").read_text(encoding="utf-8"))
    assert m["inputs"]["install-repository"]["default"] == "true"                      # every other job installs it, as before
    step = m["runs"]["steps"][0]
    assert "-NoInstall" not in step["run"] or "NoInstall" in step["run"] and step["env"]["INSTALL_REPOSITORY"] == "${{ inputs.install-repository }}"
    ps1 = (ROOT / "orchestration" / "setup_pgdt_env.ps1").read_text(encoding="utf-8")
    assert "[switch]$NoInstall" in ps1 and ps1.index("if (-not $NoInstall)") < ps1.rindex("-e . --no-deps --no-build-isolation")


def test_the_front_end_jobs_link_the_locked_environment_without_installing_the_repository():
    """gates.yml `web` and e2e.yml `e2e` need Python for one reader, the product copy's (web/scripts/publishedCopy.ts runs web/scripts/bundle_rows.py; its dt.core
    imports need the locked packages). The reader runs isolated and puts the repository on sys.path itself, so the jobs ask for the lock only."""
    for wf, name in (("gates.yml", "web"), ("e2e.yml", "e2e")):
        job = yaml.safe_load((WORKFLOWS / wf).read_text(encoding="utf-8"))["jobs"][name]
        setup = [s for s in job["steps"] if s.get("uses") == ACTION]
        assert len(setup) == 1 and setup[0]["with"] == {"install-repository": "false"}, (wf, name)
    reader = (ROOT / "web" / "scripts" / "publishedCopy.ts").read_text(encoding="utf-8-sig")
    assert reader.count('spawnSync(projectPython(), ["-I", join(ROOT, "web", "scripts", "bundle_rows.py")') == 2
    rows = (ROOT / "web" / "scripts" / "bundle_rows.py").read_text(encoding="utf-8")
    assert rows.index('sys.path[:0] = [str(ROOT / "db" / "pub"), str(ROOT)]') < rows.index("import load_product_text") < rows.index("from dt.core import")
    test = (ROOT / "web" / "src" / "data" / "publishedCopy.test.ts").read_text(encoding="utf-8-sig")
    assert "sys.path[:0] = [sys.argv[1] + '/db/pub', sys.argv[1]]" in test and 'spawnSync(projectPython(), ["-I", "-c", code, ROOT]' in test
