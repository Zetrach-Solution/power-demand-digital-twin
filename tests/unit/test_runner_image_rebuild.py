"""The scaler's image rebuild (--rebuild-image): the hash of main's entries for the image's build inputs against the label of the runner image."""
import hashlib
import importlib.util
import pathlib
import subprocess
from types import SimpleNamespace

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("pgdt_scaler_under_test", ROOT / "orchestration" / "runners" / "scaler.py")
scaler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scaler)


def _entries(changed=None):
    """`git ls-tree` of main for the inputs; `changed` gets another blob id."""
    lines = []
    for i, path in enumerate(scaler.IMAGE_INPUTS):
        blob = ("f" if path == changed else str(i)) * 40
        lines.append(f"100644 blob {blob}\t{path}\n")
    return "".join(lines).encode()


SHA = hashlib.sha256(_entries()).hexdigest()


def _run_factory(label, calls, entries=None):
    """`label` is the image's INPUTS_LABEL as `docker image inspect` prints it; None: there is no image."""
    def run(argv, **kw):
        calls.append(argv)
        if "ls-tree" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=_entries() if entries is None else entries, stderr=b"")
        if "archive" in argv:
            pathlib.Path(argv[argv.index("-o") + 1]).write_bytes(b"tar")
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 1 if label is None else 0, stdout=(label or "") + "\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr=b"")
    return run


def _cfg(**kw):
    return SimpleNamespace(rebuild_image=True, image="pgdt-runner", dry_run=False, **kw)


def _go(label, cfg=None, state=None, now=1000, entries=None):
    calls = []
    run = _run_factory(label, calls, entries)
    docker = scaler.Docker("docker", run, environ={})
    scaler.ensure_image(cfg or _cfg(), docker, run, now, {} if state is None else state)
    return calls


def _builds(calls):
    return [c for c in calls if "buildx" in c]


def test_same_inputs_build_nothing():
    calls = _go(SHA)
    assert _builds(calls) == []
    inspect = next(c for c in calls if "inspect" in c)
    assert f'"{scaler.INPUTS_LABEL}"' in " ".join(inspect)                          # the label is what is compared


def test_different_inputs_tag_prev_and_build_from_main_labelled_with_mains_hash():
    calls = _go("0" * 64)
    builds = _builds(calls)
    assert len(builds) == 1 and f"{scaler.INPUTS_LABEL}={SHA}" in builds[0]
    assert builds[0][builds[0].index(f"{scaler.INPUTS_LABEL}={SHA}") - 1] == "--label"
    assert any(c[-3:] == ["tag", "pgdt-runner:latest", "pgdt-runner:prev"] for c in calls)
    assert any("origin/main" in c for c in calls if "archive" in c)
    ls_tree = next(c for c in calls if "ls-tree" in c)
    assert "origin/main" in ls_tree and ls_tree[-len(scaler.IMAGE_INPUTS):] == list(scaler.IMAGE_INPUTS)


@pytest.mark.parametrize("path", scaler.IMAGE_INPUTS)
def test_a_change_to_any_input_rebuilds(path):
    """The egress allowlist, the entrypoint and the Dockerfile rebuild the image as the lock does: the image holds root-owned copies."""
    assert len(_builds(_go(SHA, entries=_entries(changed=path)))) == 1


@pytest.mark.parametrize("label", ["", "<no value>"])
def test_an_image_without_the_label_is_rebuilt_keeping_prev(label):
    calls = _go(label)
    assert len(_builds(calls)) == 1
    assert any(c[-3:] == ["tag", "pgdt-runner:latest", "pgdt-runner:prev"] for c in calls)


def test_no_image_builds_without_prev_tag():
    calls = _go(None)
    assert len(_builds(calls)) == 1
    assert not any("tag" in c for c in calls)


def test_an_input_missing_on_main_is_logged_not_built(capsys):
    calls = _go("0" * 64, entries=b"".join(ln + b"\n" for ln in _entries().splitlines()[1:]))
    assert _builds(calls) == []
    assert "image-failed" in capsys.readouterr().out


def test_dry_run_and_flag_off_build_nothing():
    assert _builds(_go("0" * 64, SimpleNamespace(rebuild_image=True, image="pgdt-runner", dry_run=True))) == []
    assert _go("0" * 64, SimpleNamespace(rebuild_image=False, image="pgdt-runner", dry_run=False)) == []


def test_checked_at_most_every_interval():
    state = {}
    _go(SHA, state=state, now=1000)
    assert _go("0" * 64, state=state, now=1000 + scaler.IMAGE_CHECK_S - 1) == []
    assert _builds(_go("0" * 64, state=state, now=1000 + scaler.IMAGE_CHECK_S))


def test_a_failed_git_is_logged_not_raised(capsys):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"no network")
    scaler.ensure_image(_cfg(), scaler.Docker("docker", run, environ={}), run, 1000, {})
    assert "image-failed" in capsys.readouterr().out


def test_the_inputs_are_the_dockerfile_and_every_file_its_build_context_lets_in():
    """IMAGE_INPUTS, the context's allow list (Dockerfile.dockerignore) and the Dockerfile's COPY sources from the context are one list."""
    dockerfile = (ROOT / scaler.DOCKERFILE).read_text(encoding="utf-8")
    copied = set()
    for line in dockerfile.splitlines():
        words = line.split()
        if words[:1] == ["COPY"] and not any(w.startswith("--from=") for w in words):
            copied.update(w for w in words[1:-1] if not w.startswith("--"))
    ignore = (ROOT / ".devcontainer" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    allowed = {ln[1:].strip() for ln in ignore.splitlines() if ln.startswith("!")}
    assert copied == allowed
    assert set(scaler.IMAGE_INPUTS) == {scaler.DOCKERFILE, ".devcontainer/Dockerfile.dockerignore"} | allowed
    assert len(scaler.IMAGE_INPUTS) == len(set(scaler.IMAGE_INPUTS))
