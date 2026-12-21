"""The scaler's image rebuild (--rebuild-image): the digest of the image's build inputs on main against the one the image carries."""
import hashlib
import importlib.util
import pathlib
import subprocess
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("pgdt_scaler_under_test", ROOT / "orchestration" / "runners" / "scaler.py")
scaler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scaler)

IGNORE = b"*\n!requirements_lock.txt\n!orchestration/runners/entrypoint.sh\n"


def _tree(dockerfile_blob="d" * 40):
    """`git ls-tree origin/main` over the build inputs: the Dockerfile's blob id is the one that moves."""
    return (f"100644 blob {dockerfile_blob}\t.devcontainer/Dockerfile\n100644 blob {'i' * 40}\t.devcontainer/Dockerfile.dockerignore\n"
            f"100755 blob {'e' * 40}\torchestration/runners/entrypoint.sh\n100644 blob {'l' * 40}\trequirements_lock.txt\n").encode()


SHA = hashlib.sha256(_tree()).hexdigest()


def _run_factory(baked, calls, tree=None):
    def run(argv, **kw):
        calls.append(argv)
        if "show" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=IGNORE, stderr=b"")
        if "ls-tree" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=_tree() if tree is None else tree, stderr=b"")
        if "archive" in argv:
            pathlib.Path(argv[argv.index("-o") + 1]).write_bytes(b"tar")
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0 if baked else 1, stdout=(baked or "") + "\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr=b"")
    return run


def _cfg(**kw):
    return SimpleNamespace(rebuild_image=True, image="pgdt-runner", dry_run=False, **kw)


def _go(baked, cfg=None, state=None, now=1000, tree=None):
    calls = []
    run = _run_factory(baked, calls, tree)
    docker = scaler.Docker("docker", run, environ={})
    scaler.ensure_image(cfg or _cfg(), docker, run, now, {} if state is None else state)
    return calls


def _builds(calls):
    return [c for c in calls if "buildx" in c]


def test_the_same_inputs_build_nothing():
    calls = _go(SHA)
    assert _builds(calls) == []
    (ls,) = [c for c in calls if "ls-tree" in c]
    assert ls[ls.index("--") + 1:] == [".devcontainer/Dockerfile", ".devcontainer/Dockerfile.dockerignore", "requirements_lock.txt",
                                       "orchestration/runners/entrypoint.sh"]                    # the Dockerfile, its ignore file and what it lets in


def test_a_dockerfile_only_change_tags_prev_and_builds_from_main_with_the_new_digest():
    """A new Terraform pin, say: no lock change, and still a rebuild within IMAGE_CHECK_S."""
    tree = _tree("f" * 40)
    calls = _go(SHA, tree=tree)
    (build,) = _builds(calls)
    assert f"PGDT_RUNNER_INPUTS={hashlib.sha256(tree).hexdigest()}" in build and build[build.index("--build-arg") + 1].startswith("PGDT_RUNNER_INPUTS=")
    assert any(c[-3:] == ["tag", "pgdt-runner:latest", "pgdt-runner:prev"][-3:] for c in calls)
    assert any("origin/main" in c for c in calls if "archive" in c)


def test_a_build_input_missing_on_main_builds_nothing_and_is_logged(capsys):
    assert _builds(_go("0" * 64, tree=_tree().split(b"\n", 1)[1])) == []
    assert "image-failed" in capsys.readouterr().out


def test_the_inputs_are_the_files_the_dockerfile_copies_and_the_image_carries_their_digest():
    ignore = (ROOT / scaler.DOCKERIGNORE).read_text(encoding="utf-8")
    dockerfile = (ROOT / scaler.DOCKERFILE).read_text(encoding="utf-8")
    copied = {ln.split()[-2] for ln in dockerfile.splitlines() if ln.startswith("COPY ") and "--from=" not in ln}
    assert set(scaler.build_inputs(ignore)) == copied
    assert f"\nARG {scaler.INPUTS_ARG}=none\nLABEL {scaler.INPUTS_LABEL}=${{{scaler.INPUTS_ARG}}}\n" in dockerfile


def test_no_image_builds_without_prev_tag():
    calls = _go(None)
    assert len(_builds(calls)) == 1
    assert not any("tag" in c for c in calls)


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
