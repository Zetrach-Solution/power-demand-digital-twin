"""conf/deploy/image_digests.py and .github/workflows/build_images.yml (decision 0051, slice 2): build once per merge, name each image by its digest, keep the record.

No docker, no git, no network: the image store, the builds and the checkout are injected. What runs on the runner is the same code with the real docker; its first run on main
is where the pin form is proven against the host's own image store (the step stops when a pin does not resolve or compose renders something else).
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


idg = _load("image_digests", ROOT / "conf" / "deploy" / "image_digests.py")
env_check = _load("env_check", ROOT / "conf" / "gateway" / "env_check.py")

A = "a" * 40
B = "b" * 40
C = "c" * 40
TAG_AND_DIGEST = re.compile(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}")      # a third-party reference as Dependabot reads and raises it (#799)
BLOB1 = "1" * 40
BLOB2 = "2" * 40


def digest_of(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def record(sha, blob=BLOB1, pubdb_by=None, built_at="2026-11-25T00:00:00Z"):
    images = {n: {"digest": digest_of(n + sha), "tag": f"{n}:{sha}", "repo_digests": [], "built_by": sha} for n in ("pgdt-api", "pgdt-web")}
    by = pubdb_by or sha
    images["pgdt-pubdb"] = {"digest": digest_of("pgdt-pubdb" + by), "tag": f"pgdt-pubdb:{by}", "repo_digests": [], "built_by": by, "dockerfile_blob": blob}
    return {"schema": 1, "commit": sha, "source": "https://github.com/o/r", "run": "", "built_at": built_at, "images": images}


# ---- the record ---------------------------------------------------------------------------------------------------------------------------------------------------------------

def test_a_record_is_written_once_whole_and_read_back(tmp_path):
    tmp_path = tmp_path / "records"                                                              # a folder of its own: made by the first write
    rec = record(A)
    path = idg.write(tmp_path, rec)
    assert path == tmp_path / f"{A}.json" and idg.read(tmp_path, A) == rec
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{A}.json"]                         # no temporary file left beside it
    assert idg.write(tmp_path, json.loads(json.dumps(rec))) == path                             # the same digests again: nothing to do
    other = record(A)
    other["images"]["pgdt-api"]["digest"] = digest_of("rebuilt")
    with pytest.raises(idg.RecordError, match="written once"):
        idg.write(tmp_path, other)                                                              # build once: a recorded commit never gets other digests
    assert idg.read(tmp_path, A) == rec and idg.read(tmp_path, B) is None


def test_a_record_that_does_not_hold_is_refused_on_write_and_on_read(tmp_path):
    def bad(change):
        rec = record(A)
        change(rec)
        return idg.problems(rec)
    assert idg.problems(record(A)) == []
    assert bad(lambda r: r["images"].pop("pgdt-web")) == ["pgdt-web is not recorded"]
    assert "digest is not" in bad(lambda r: r["images"]["pgdt-api"].update(digest="pgdt-api:latest"))[0]
    assert "tag is not" in bad(lambda r: r["images"]["pgdt-api"].update(tag="pgdt-api:latest"))[0]
    assert "dockerfile_blob" in bad(lambda r: r["images"]["pgdt-pubdb"].pop("dockerfile_blob"))[0]
    assert "does not build" in bad(lambda r: r["images"].update({"pgdt-odd": r["images"]["pgdt-api"]}))[0]
    assert "commit" in bad(lambda r: r.update(commit="HEAD"))[0]
    broken = record(A)
    broken["images"]["pgdt-api"]["digest"] = "sha256:short"
    with pytest.raises(idg.RecordError):
        idg.write(tmp_path, broken)
    (tmp_path / f"{B}.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(idg.RecordError):
        idg.read(tmp_path, B)
    (tmp_path / f"{C}.json").write_text(json.dumps(record(A)), encoding="utf-8")
    with pytest.raises(idg.RecordError, match="not"):
        idg.read(tmp_path, C)                                                                   # a file named for one commit that records another
    with pytest.raises(idg.RecordError):
        idg.record_path(tmp_path, "abc123")                                                     # a short commit names no record


def test_the_record_folder_is_named_by_the_environment_and_never_inside_the_repository(tmp_path):
    with pytest.raises(idg.RecordError, match="not set"):
        idg.records_dir({})
    with pytest.raises(idg.RecordError, match="inside the repository"):
        idg.records_dir({idg.ENV_NAME: str(ROOT / "artifacts" / "images")})
    assert idg.records_dir({idg.ENV_NAME: str(tmp_path)}) == tmp_path


def test_pgdt_pubdb_is_carried_from_the_newest_image_built_from_the_same_dockerfile():
    recs = [record(A, BLOB1, built_at="2026-11-25T01:00:00Z"), record(B, BLOB2, built_at="2026-11-25T02:00:00Z"),
            record(C, BLOB1, pubdb_by=A, built_at="2026-11-25T03:00:00Z")]
    assert idg.carried_pubdb(recs, BLOB1)["built_by"] == A                                       # C only carried A's: the image is A's
    assert idg.carried_pubdb(recs, BLOB2)["built_by"] == B
    assert idg.carried_pubdb(recs, "3" * 40) is None                                             # a changed db/Dockerfile: build it


def test_the_pin_lines_are_what_env_check_accepts_and_what_the_compose_files_read():
    lines = idg.pin_lines(record(A))
    pins = dict(line.split("=", 1) for line in lines)
    assert sorted(pins) == ["PGDT_API_IMAGE", "PGDT_PUBDB_IMAGE", "PGDT_WEB_IMAGE"] and env_check.PINS == {v: k for k, v in idg.PIN_VARS.items()}
    assert env_check.pin_problems(pins) == []
    assert pins["PGDT_API_IMAGE"] == "pgdt-api@" + digest_of("pgdt-api" + A)
    for f in ("compose.yaml", "compose.lan.yaml"):
        text = (ROOT / "conf" / "gateway" / f).read_text(encoding="utf-8")
        for var in set(re.findall(r"\$\{(PGDT_[A-Z]+_IMAGE):-", text)):
            assert var in pins, (f, var)


# ---- what no prune may remove (orchestration retention and any other cleaner ask this) -------------------------------------------------------------------------------------

def test_no_recorded_digest_may_be_removed_and_a_record_that_cannot_be_read_stops_every_removal(tmp_path):
    idg.write(tmp_path, record(A))
    idg.write(tmp_path, record(B, pubdb_by=A))
    kept = idg.kept_digests(tmp_path)
    assert kept == {e["digest"] for r in (record(A), record(B, pubdb_by=A)) for e in r["images"].values()}
    for d in kept:
        assert idg.may_remove(d, tmp_path) is False
        assert idg.may_remove("pgdt-api@" + d, tmp_path) is False                                  # a reference by digest is the same image
    assert idg.may_remove(digest_of("never recorded"), tmp_path) is True
    assert idg.may_remove("pgdt-api:latest", tmp_path) is False                                    # names no digest: not judged, kept
    (tmp_path / f"{C}.json").write_text("{", encoding="utf-8")
    assert idg.may_remove(digest_of("never recorded"), tmp_path) is False                          # fail closed: one unreadable record and nothing goes
    with pytest.raises(idg.RecordError):
        idg.kept_digests(tmp_path)


def test_with_no_record_folder_named_nothing_may_be_removed(monkeypatch):
    monkeypatch.delenv(idg.ENV_NAME, raising=False)
    assert idg.may_remove(digest_of("x")) is False


def test_keep_and_pin_and_show_from_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(idg.ENV_NAME, str(tmp_path))
    idg.write(tmp_path, record(A))
    assert idg.main(["keep"]) == 0
    assert capsys.readouterr().out.split() == sorted(e["digest"] for e in record(A)["images"].values())
    assert idg.main(["pin", "--sha", A]) == 0
    assert capsys.readouterr().out.split() == idg.pin_lines(record(A))
    assert idg.main(["show", "--sha", A]) == 0 and json.loads(capsys.readouterr().out) == record(A)
    assert idg.main(["pin", "--sha", B]) == 1 and "no record" in capsys.readouterr().err
    monkeypatch.delenv(idg.ENV_NAME)
    assert idg.main(["keep"]) == 1 and "PGDT_IMAGE_RECORDS is not set" in capsys.readouterr().err
    for argv in (["show", "--sha", A], ["pin", "--sha", A]):
        assert idg.main(argv) == 1 and "PGDT_IMAGE_RECORDS is not set" in capsys.readouterr().err


# ---- prepare: the build inputs beyond the checkout, for a hosted runner -------------------------------------------------------------------------------------------------------

class PrepareBundle:
    """build_bundle's two input steps, each logged in `calls`; `fail` names the step that stops, as build_bundle's die() or a failed command does."""
    DATASETS = idg.build_bundle().DATASETS

    def __init__(self, calls, fail=None):
        self.calls, self.fail = calls, fail

    def dataset_definitions(self):
        self.calls.append("datasets")
        if self.fail == "datasets":
            print("[bundle] STOP: the dataset definitions do not hold: broken", file=sys.stderr)
            raise SystemExit(1)
        return 2

    def glyph_folder(self, cache):
        self.calls.append("glyphs")
        if self.fail == "glyphs":
            raise idg.subprocess.CalledProcessError(1, ["sh", "prepare_glyphs.sh", str(cache)])
        return pathlib.Path(cache)


@pytest.fixture
def prepare(monkeypatch):
    """prepare with fakes for dbt's environment and build_bundle, and no record folder named."""
    monkeypatch.delenv(idg.ENV_NAME, raising=False)
    state = {"calls": [], "fail": None}
    monkeypatch.setattr(idg, "ensure_dbt", lambda: state["calls"].append("dbt"))
    monkeypatch.setattr(idg, "build_bundle", lambda: PrepareBundle(state["calls"], state["fail"]))
    return state


def test_prepare_makes_dbt_then_the_datasets_then_the_glyphs_and_writes_both_lines_with_no_record_folder(tmp_path, prepare, capsys):
    out = tmp_path / "github_output"
    out.write_text("earlier=1\n", encoding="utf-8")
    glyphs = tmp_path / "glyphs"
    assert idg.main(["prepare", "--glyphs", str(glyphs), "--github-output", str(out)]) == 0
    assert prepare["calls"] == ["dbt", "datasets", "glyphs"]
    lines = ["datasets=dbt/target/datasets.json", f"glyphs={glyphs.resolve()}"]
    assert capsys.readouterr().out.splitlines() == lines
    assert out.read_text(encoding="utf-8").splitlines() == ["earlier=1"] + lines                  # appended, as $GITHUB_OUTPUT takes it


def test_prepare_with_a_relative_glyph_folder_prints_it_absolute(tmp_path, prepare, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert idg.main(["prepare", "--glyphs", "g"]) == 0
    assert f"glyphs={tmp_path.resolve() / 'g'}" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("step, says", [("datasets", "the dataset definitions"), ("glyphs", "the glyph folder")])
def test_a_failed_prepare_step_stops_it_with_the_steps_message(tmp_path, prepare, capsys, step, says):
    prepare["fail"] = step
    out = tmp_path / "github_output"
    assert idg.main(["prepare", "--glyphs", str(tmp_path / "glyphs"), "--github-output", str(out)]) == 1
    err = capsys.readouterr().err
    assert f"STOP: {says} could not be made" in err and not out.exists()
    assert prepare["calls"] == (["dbt", "datasets"] if step == "datasets" else ["dbt", "datasets", "glyphs"])
    if step == "datasets":
        assert "the dataset definitions do not hold: broken" in err                                # build_bundle's own message stays


def test_build_makes_its_inputs_with_the_same_function(tmp_path, checkout, monkeypatch):
    seen = []
    real = idg.prepare_inputs
    monkeypatch.setattr(idg, "prepare_inputs", lambda glyphs, bb=None: seen.append(glyphs) or real(glyphs, bb))
    docker = FakeDocker()
    idg.build(A, "https://github.com/o/r", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=FakeBundle(docker))
    assert seen == ["release-dir/_cache/glyphs"]


# ---- the build step -----------------------------------------------------------------------------------------------------------------------------------------------------------

class FakeDocker(idg.Docker):
    """The local image store. `containerd` True resolves `<name>@<digest>` as the containerd image store does: an image of that repository whose ID is the digest."""

    def __init__(self, containerd=True, compose_renders=None):
        super().__init__(run=lambda *a, **k: None)
        self.images = {}                                   # "<name>:<tag>" -> inspect output
        self.containerd = containerd
        self.compose_renders = compose_renders
        self.compose_env = []

    def inspect(self, ref):
        if "@" in ref:
            name, digest = ref.split("@", 1)
            hit = [i for r, i in self.images.items() if r.split(":")[0] == name and i["Id"] == digest]
            return hit[0] if hit and self.containerd else None
        return self.images.get(ref)

    def compose_images(self, compose_file, env):
        self.compose_env.append(env)
        if self.compose_renders is not None:
            return self.compose_renders
        out = []
        for svc in yaml.safe_load(pathlib.Path(compose_file).read_text(encoding="utf-8"))["services"].values():
            m = re.fullmatch(r"\$\{(\w+):-(pgdt-[a-z]+):\$\{PGDT_IMAGE_TAG:\?[^}]*\}\}", svc["image"])      # compose's `:-` with a nested required default
            out.append(env.get(m.group(1)) or f"{m.group(2)}:{env['PGDT_IMAGE_TAG']}")
        return out


class FakeBundle:
    OWN_IMAGES = idg.build_bundle().OWN_IMAGES                       # the real Dockerfiles: their FROM lines are what the provenance reads
    DATASETS = idg.build_bundle().DATASETS

    def __init__(self, docker, labels_ok=True):
        self.docker, self.labels_ok, self.built = docker, labels_ok, []

    @staticmethod
    def release_dir():
        return "release-dir"

    def glyph_folder(self, cache):
        self.glyph_cache = cache
        return pathlib.Path(cache)

    def dataset_definitions(self):
        return 2

    def build_images(self, tag, glyphs, names=None, labels=None):
        for n in names:
            self.built.append(n)
            image_labels = dict(labels) if self.labels_ok else {}
            self.docker.images[f"{n}:{tag}"] = {"Id": digest_of(n + tag), "RepoDigests": [f"{n}@{digest_of(n + tag)}"], "Config": {"Labels": image_labels}}


def grype_report(*found):
    """grype's JSON report: one match per (id, package, severity, fix state)."""
    return {"matches": [{"vulnerability": {"id": i, "severity": sev, "fix": {"state": state}}, "artifact": {"name": pkg, "version": "1", "type": "deb"}}
                        for i, pkg, sev, state in found],
            "descriptor": {"name": "grype", "version": "0.121.3", "db": {"status": {"built": "2026-11-25T00:00:00Z", "schemaVersion": "v6.0.2"}}}}


class FakeScanner:
    """syft and grype. `report` is grype's report for every image; `fail` names the part ('sbom' or 'scan') that cannot be made."""

    def __init__(self, report=None, fail=None):
        self.report, self.fail, self.saved = report if report is not None else grype_report(), fail, []

    def tools(self):
        return {"syft": {"version": "1.57.1", "sha256": digest_of("syft")}, "grype": {"version": "0.121.3", "sha256": digest_of("grype")},
                "grype_config": {"file": ".grype.yaml", "sha256": digest_of("config")}}

    def sbom(self, name, digest, tag, out):
        if self.fail == "sbom":
            raise idg.RecordError("syft: the archive cannot be read")
        self.saved.append(tag)
        pathlib.Path(out).write_text(json.dumps({"spdxVersion": "SPDX-2.3", "name": name, "documentNamespace": digest}), encoding="utf-8")

    def scan(self, sbom, out):
        if self.fail == "scan":
            raise idg.RecordError("grype: the vulnerability database is older than allowed")
        pathlib.Path(out).write_text(json.dumps(self.report), encoding="utf-8")


RUNNER_ENV = {"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/build_images.yml@refs/heads/main", "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "1",
              "GITHUB_EVENT_NAME": "push", "RUNNER_NAME": "session-runner-2", "RUNNER_OS": "Windows", "RUNNER_ARCH": "X64"}


@pytest.fixture
def checkout(monkeypatch):
    state = {"head": A, "blob": BLOB1, "files": {}}

    def git(*args):
        if args == ("rev-parse", "HEAD"):
            return state["head"]
        if args[0] == "rev-parse" and args[1].endswith(":db/Dockerfile"):
            return state["blob"]
        raise AssertionError(args)

    def git_blob(sha, path):
        if path in state["files"]:
            return state["files"][path].encode()
        if path in idg.LOCK_FILES:
            return f"{path} at {sha}".encode()
        return (ROOT / path).read_bytes()                                                       # a Dockerfile: the committed one
    monkeypatch.setattr(idg, "git", git)
    monkeypatch.setattr(idg, "git_blob", git_blob)
    monkeypatch.setattr(idg, "ensure_dbt", lambda: None)
    return state


def test_the_first_build_builds_all_three_labels_them_and_records_the_digests(tmp_path, checkout):
    docker = FakeDocker()
    bb = FakeBundle(docker)
    rec, already = idg.build(A, "https://github.com/o/r", "https://github.com/o/r/actions/runs/1", tmp_path, docker=docker, scanner=FakeScanner(), bb=bb)
    assert not already and bb.built == ["pgdt-api", "pgdt-web", "pgdt-pubdb"]
    assert idg.read(tmp_path, A) == rec and rec["run"].endswith("/runs/1")
    assert rec["images"]["pgdt-api"] == {"digest": digest_of("pgdt-api" + A), "tag": f"pgdt-api:{A}", "repo_digests": [f"pgdt-api@{digest_of('pgdt-api' + A)}"], "built_by": A}
    assert rec["images"]["pgdt-pubdb"]["dockerfile_blob"] == BLOB1
    assert docker.compose_env[0]["PGDT_API_IMAGE"] == "pgdt-api@" + digest_of("pgdt-api" + A) and docker.compose_env[1]["PGDT_API_IMAGE"] == ""
    text = idg.summary(rec)
    assert all(f"`{e['digest']}`" in text for e in rec["images"].values()) and f"pin --sha {A}" in text and "this commit" in text
    assert bb.glyph_cache == "release-dir/_cache/glyphs"                   # with no --glyph-cache, build_bundle's own default under PGDT_RELEASE_DIR


def test_the_build_uses_only_names_the_real_build_bundle_has():
    # 2026-11-26: build_bundle.DEFAULT_GLYPH_CACHE went with Zetrach-Solution/power-grid-dt-history#1864 while build() still read it, and every main build failed until this test.
    real = idg.build_bundle()
    assert all(callable(getattr(real, name, None)) for name in ("release_dir", "glyph_folder", "build_images", "dataset_definitions"))


def test_a_commit_already_recorded_is_not_built_again_and_the_next_one_carries_pgdt_pubdb(tmp_path, checkout):
    docker = FakeDocker()
    first = FakeBundle(docker)
    idg.build(A, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=first)
    again = FakeBundle(docker)
    rec, already = idg.build(A, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=again)
    assert already and again.built == [] and rec == idg.read(tmp_path, A)                     # build once
    assert "built once and not again" in idg.summary(rec, already=True)
    checkout["head"] = B
    nxt = FakeBundle(docker)
    rec_b, _ = idg.build(B, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=nxt)
    assert nxt.built == ["pgdt-api", "pgdt-web"]                                                # db/Dockerfile unchanged: no pgdt-pubdb build
    assert rec_b["images"]["pgdt-pubdb"] == idg.read(tmp_path, A)["images"]["pgdt-pubdb"]
    assert "unchanged since" in idg.summary(rec_b)
    checkout["head"], checkout["blob"] = C, BLOB2
    changed = FakeBundle(docker)
    idg.build(C, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=changed)
    assert changed.built == ["pgdt-api", "pgdt-web", "pgdt-pubdb"]                              # db/Dockerfile changed: built


def test_a_recorded_image_gone_from_the_store_stops_the_run(tmp_path, checkout):
    docker = FakeDocker()
    idg.build(A, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=FakeBundle(docker))
    del docker.images[f"pgdt-web:{A}"]
    with pytest.raises(idg.RecordError, match="gone from the local image store"):
        idg.build(A, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=FakeBundle(docker))


@pytest.mark.parametrize("case", ["classic store", "wrong label", "compose renders the tag", "another checkout"])
def test_a_build_whose_result_cannot_be_pinned_writes_no_record(tmp_path, checkout, case):
    docker = FakeDocker(containerd=case != "classic store", compose_renders=["pgdt-api:x", "pgdt-web:x"] if case == "compose renders the tag" else None)
    bb = FakeBundle(docker, labels_ok=case != "wrong label")
    if case == "another checkout":
        checkout["head"] = B
    with pytest.raises(idg.RecordError) as e:
        idg.build(A, "u", "", tmp_path, docker=docker, scanner=FakeScanner(), bb=bb)
    want = {"classic store": "containerd image store", "wrong label": "org.opencontainers.image.revision", "compose renders the tag": "pin form",
            "another checkout": "this checkout"}[case]
    assert want in str(e.value)
    assert idg.read(tmp_path, A) is None


# ---- the workflow ----------------------------------------------------------------------------------------------------------------------------------------------------------

def test_the_workflow_builds_main_only_on_the_staging_runner_one_at_a_time_and_holds_no_secret():
    text = (ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    assert set(on) == {"push", "workflow_dispatch"} and on["push"] == {"branches": ["main"]}      # never a pull request: this runner has Docker (Zetrach-Solution/power-grid-dt-history#1809); every merge, no path filter
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"] == {"group": "build-images", "cancel-in-progress": False}
    job = wf["jobs"]["build"]
    assert job["if"].startswith("${{ (github.ref == 'refs/heads/main') && ")                                 # a dispatch from another branch builds nothing
    assert job["runs-on"] == ["self-hosted", "deploy-staging"]
    uses = [s.get("uses", "") for s in job["steps"]]
    assert uses[0].startswith("actions/checkout@") and re.search(r"@[0-9a-f]{40}\s", text) and "./.github/actions/setup-pgdt" in uses
    step = next(s for s in job["steps"] if "image_digests.py build" in s.get("run", ""))
    assert step["env"]["BUILD_SHA"] == "${{ github.sha }}" and step["env"]["BUILD_SOURCE"] == "${{ github.server_url }}/${{ github.repository }}"
    assert "image_digests.py build --sha $env:BUILD_SHA --source $env:BUILD_SOURCE" in step["run"] and "--summary $env:GITHUB_STEP_SUMMARY" in step["run"]
    assert "${{" not in step["run"] and "secrets." not in text and "docker push" not in text and "docker login" not in text


def test_the_workflow_fetches_the_scanners_at_an_exact_version_checked_by_sha256_and_keeps_what_they_made():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["build"]
    env = job["env"]
    for tool in ("SYFT", "GRYPE"):
        assert re.fullmatch(r"\d+\.\d+\.\d+", env[f"{tool}_VERSION"]), tool                           # an exact release, never `latest` or a range
        assert re.fullmatch(r"[0-9a-f]{64}", env[f"{tool}_SHA256"]), tool
    assert "SCAN_FAIL_ON" not in env                                                                              # main reports only; the gate is the promotion's (#1414)
    steps = job["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    fetch = next(s for s in steps if "Get-FileHash" in s.get("run", ""))
    build = next(s for s in steps if "image_digests.py build" in s.get("run", ""))
    keep = next(s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert steps.index(fetch) < steps.index(build) < steps.index(keep), names
    run = fetch["run"]
    assert "https://github.com/anchore/$($t.name)/releases/download/v$($t.version)/$asset" in run and "_windows_amd64.zip" in run
    assert "$env:SYFT_SHA256" in run and "$env:GRYPE_SHA256" in run and "-ne $t.sha256" in run and "exit 1" in run
    assert run.index("Get-FileHash -Algorithm SHA256 $zip).Hash\n") < run.index("Expand-Archive")                # checked before anything is unpacked
    assert "${{" not in run
    for flag in ("--syft $syft", "--grype $grype", "--artifacts $out"):
        assert flag in build["run"], flag
    assert "--fail-on" not in build["run"]
    assert build["env"]["GRYPE_CHECK_FOR_APP_UPDATE"] == "false" and build["env"]["SYFT_CHECK_FOR_APP_UPDATE"] == "false"
    assert build["env"]["GRYPE_DB_CACHE_DIR"].startswith("${{ runner.tool_cache }}/")
    assert keep["if"] == "${{ !cancelled() }}" and keep["continue-on-error"] is True                             # kept when the threshold stopped the job too
    assert keep["with"]["path"] == "${{ runner.temp }}/image-supply-chain" and "Join-Path $env:RUNNER_TEMP \"image-supply-chain\"" in build["run"]
    assert "github.run_attempt" in keep["with"]["name"] and keep["with"]["retention-days"] <= 7
    assert "attest" not in json.dumps(job)                                                                        # the host build is not attested; the GHCR images are


# ---- the GHCR publish (#497; decision 0051, slice 7) ----------------------------------------------------------------------------------------------------------------------

def _publish():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8"))
    return wf, wf["jobs"]["publish"]


def test_every_action_of_the_workflow_is_pinned_by_a_full_commit_sha():
    wf, _ = _publish()
    uses = [s["uses"] for job in wf["jobs"].values() for s in job["steps"] if "uses" in s]
    for u in uses:
        assert u.startswith("./") or re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u), u
    for action in ("docker/setup-buildx-action@", "docker/login-action@", "docker/build-push-action@", "actions/attest@", "anchore/sbom-action@",
                   "anchore/scan-action@"):
        assert any(u.startswith(action) for u in uses), action


def test_publish_runs_hosted_on_a_push_to_main_and_only_it_may_write_packages():
    wf, job = _publish()
    assert wf["permissions"] == {"contents": "read"}                                                       # nothing at the workflow's level
    assert job["permissions"] == {"contents": "read", "packages": "write", "id-token": "write", "attestations": "write"}
    for name, other in wf["jobs"].items():
        if name != "publish":
            assert "packages" not in (other.get("permissions") or {}), name
    assert job["runs-on"] == "ubuntu-latest" and job["defaults"]["run"]["shell"] == "bash"
    assert "github.event_name == 'push'" in job["if"] and "github.ref == 'refs/heads/main'" in job["if"]      # a dispatch never builds a second digest
    assert job["env"]["REGISTRY"] == idg.REGISTRY
    text = json.dumps(job)
    assert "secrets." not in text and "docker push" not in text


def test_publish_pushes_the_three_images_by_the_commit_attests_each_digest_and_uploads_the_record():
    _, job = _publish()
    steps = job["steps"]
    uses = [s.get("uses", "") for s in steps]
    assert uses.index("./.github/actions/setup-pgdt") < next(i for i, s in enumerate(steps) if "image_digests.py prepare" in s.get("run", ""))
    builds = {s["id"]: s for s in steps if s.get("uses", "").startswith("docker/build-push-action@")}
    assert set(builds) == {"api", "web", "engine"}
    for sid, name, context in (("api", "pgdt-api", "."), ("web", "pgdt-web", "."), ("engine", "pgdt-substation-load", "packages/substation-load")):
        w = builds[sid]["with"]
        assert w["context"] == context and w["push"] is True and w["tags"] == "${{ env.REGISTRY }}/" + name + ":${{ github.sha }}"
        assert w["provenance"] is False                                                                      # the provenance is the attestation below
        assert "org.opencontainers.image.revision=${{ github.sha }}" in w["labels"]
        att = next(s for s in steps if s.get("uses", "").startswith("actions/attest@") and "sbom-path" not in s["with"] and s["with"]["subject-name"].endswith(name))
        assert att["with"] == {"subject-name": "${{ env.REGISTRY }}/" + name, "subject-digest": "${{ steps." + sid + ".outputs.digest }}", "push-to-registry": True}
    assert builds["web"]["with"]["build-contexts"] == "glyphs=${{ steps.inputs.outputs.glyphs }}"
    assert builds["engine"]["with"]["file"] == "packages/substation-load/Dockerfile" and "build-contexts" not in builds["engine"]["with"]
    assert job["outputs"]["engine-digest"] == "${{ steps.engine.outputs.digest }}"                           # the digest model_registry.register takes
    record = next(s for s in steps if "image_digests.py published" in s.get("run", ""))
    assert record["env"]["API_DIGEST"] == "${{ steps.api.outputs.digest }}" and record["env"]["WEB_DIGEST"] == "${{ steps.web.outputs.digest }}"
    assert record["env"]["ENGINE_DIGEST"] == "${{ steps.engine.outputs.digest }}" and '--engine "$ENGINE_DIGEST"' in record["run"]
    assert "${{" not in record["run"] and '--out "$RUNNER_TEMP/image-digests/' + idg.PUBLISHED_FILE + '"' in record["run"]
    keep = next(s for s in steps if s.get("with", {}).get("name") == idg.PUBLISHED_ARTIFACT)
    assert keep["uses"].startswith("actions/upload-artifact@") and "continue-on-error" not in keep and "if" not in keep
    assert keep["with"]["path"] == "${{ runner.temp }}/image-digests/" + idg.PUBLISHED_FILE and keep["with"]["if-no-files-found"] == "error"
    assert steps.index(record) > max(steps.index(s) for s in steps if "attest" in s.get("uses", ""))         # recorded only once all three are attested


def test_publish_makes_attests_and_scans_an_sbom_of_each_pushed_digest_and_pushes_only_what_the_go_covers():
    _, job = _publish()
    steps = job["steps"]
    record = next(s for s in steps if "image_digests.py published" in s.get("run", ""))
    keep = next(s for s in steps if s.get("with", {}).get("name") == idg.PUBLISHED_ARTIFACT)
    for sid, name in (("api", "pgdt-api"), ("web", "pgdt-web"), ("engine", "pgdt-substation-load")):
        sbom_file = "${{ runner.temp }}/sbom-" + name + ".spdx.json"
        sbom = next(s for s in steps if s.get("uses", "").startswith("anchore/sbom-action@") and name + "@" in s["with"]["image"])
        assert sbom["with"] == {"image": "${{ env.REGISTRY }}/" + name + "@${{ steps." + sid + ".outputs.digest }}", "format": "spdx-json",
                                "output-file": sbom_file, "upload-artifact": False, "upload-release-assets": False}   # the pushed digest, never a tag
        att = next(s for s in steps if s.get("uses", "").startswith("actions/attest@") and s["with"].get("sbom-path") == sbom_file)
        assert att["with"]["subject-name"] == "${{ env.REGISTRY }}/" + name and att["with"]["subject-digest"] == "${{ steps." + sid + ".outputs.digest }}"
        assert att["with"]["push-to-registry"] == "${{ vars.PGDT_SBOM_PUSH_TO_REGISTRY == 'true' }}"        # off until the project lead's GO for that push
        scan = next(s for s in steps if s.get("uses", "").startswith("anchore/scan-action@") and s["with"]["sbom"] == sbom_file)
        assert scan["with"]["fail-build"] is False and scan["continue-on-error"] is True and scan["with"]["output-format"] == "json"
        assert scan["with"]["output-file"] == "${{ runner.temp }}/grype-" + name + ".json"
        assert scan["with"]["config"] == "${{ runner.temp }}/grype.yaml" and scan["with"]["only-fixed"] is True             # the promotion's configuration
        assert scan["with"]["severity-cutoff"] == "critical"
        assert steps.index(sbom) < steps.index(att) < steps.index(record) < steps.index(keep) < steps.index(scan)   # a scan never holds the record
    pushed = [s["name"] for s in steps if s.get("with", {}).get("push-to-registry") is True]
    assert pushed == ["attest the build provenance of pgdt-api", "attest the build provenance of pgdt-web",
                      "attest the build provenance of pgdt-substation-load"]                                  # build provenance only; SBOMs wait for their GO
    config = next(s for s in steps if "image_digests.py grype-config" in s.get("run", ""))
    count = next(s for s in steps if s.get("name") == "the count of critical findings with a fix, per image")
    scans = [steps.index(s) for s in steps if s.get("uses", "").startswith("anchore/scan-action@")]
    assert steps.index(keep) < steps.index(config) < min(scans) and max(scans) < steps.index(count) < len(steps) - 1
    assert '--out "$RUNNER_TEMP/grype.yaml"' in config["run"] and config["continue-on-error"] is True
    assert count["if"] == "${{ !cancelled() }}" and count["continue-on-error"] is True                          # reports only, never holds the job
    assert count["env"]["IMAGES"].split() == ["pgdt-api", "pgdt-web", "pgdt-substation-load"] and count["run"] == _promotion_count()["run"]     # one count, the promotion's
    chain = steps[-1]
    assert chain["uses"].startswith("actions/upload-artifact@") and chain["with"]["name"] == "image-supply-chain"
    assert chain["if"] == "${{ !cancelled() }}" and chain["continue-on-error"] is True                          # kept when a scan failed; never holds the job
    assert chain["with"]["path"].splitlines() == ["${{ runner.temp }}/sbom-pgdt-*.spdx.json", "${{ runner.temp }}/grype-pgdt-*.json"]


def test_the_ghcr_record_names_each_image_by_digest_and_is_refused_when_it_does_not_hold(tmp_path):
    api, web, engine = digest_of("api"), digest_of("web"), digest_of("engine")
    three = {"pgdt-api": api, "pgdt-web": web, "pgdt-substation-load": engine}
    rec = idg.published_record(A, three, "https://run")
    assert rec["images"]["pgdt-api"] == {"image": "ghcr.io/zetrach-solution/pgdt-api", "digest": api, "ref": f"ghcr.io/zetrach-solution/pgdt-api@{api}"}
    assert rec["images"]["pgdt-substation-load"]["ref"] == f"ghcr.io/zetrach-solution/pgdt-substation-load@{engine}"
    assert rec["commit"] == A and idg.published_problems(rec) == []
    for bad in ({"pgdt-api": api}, {"pgdt-api": api, "pgdt-web": web}, {**three, "pgdt-web": "sha256:short"}, {**three, "pgdt-web": "latest"},
                {**three, "pgdt-substation-load": "latest"}):
        with pytest.raises(idg.RecordError):
            idg.published_record(A, bad)
    with pytest.raises(idg.RecordError):
        idg.published_record("main", three)
    p = tmp_path / idg.PUBLISHED_FILE
    p.write_text(json.dumps(rec), encoding="utf-8")
    assert idg.read_published(p, A) == rec
    with pytest.raises(idg.RecordError, match="not bbbbbbbbbb"):
        idg.read_published(p, B)                                                                            # never another commit's digests
    p.write_text(json.dumps({**rec, "images": {**rec["images"], "pgdt-pubdb": rec["images"]["pgdt-api"]}}), encoding="utf-8")
    with pytest.raises(idg.RecordError):
        idg.read_published(p, A)


def test_published_from_the_command_line_writes_the_record_and_the_summary_with_no_record_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(idg.ENV_NAME, raising=False)
    out, summary = tmp_path / "x" / idg.PUBLISHED_FILE, tmp_path / "summary.md"
    api, web, engine = digest_of("api"), digest_of("web"), digest_of("engine")
    args = ["published", "--sha", A, "--api", api, "--web", web, "--engine", engine, "--out", str(out), "--summary", str(summary)]
    assert idg.main(args) == 0
    assert idg.read_published(out, A)["images"]["pgdt-web"]["digest"] == web
    assert idg.read_published(out, A)["images"]["pgdt-substation-load"]["digest"] == engine
    assert f"ghcr.io/zetrach-solution/pgdt-api@{api}" in summary.read_text(encoding="utf-8")
    assert idg.main(args[:4] + ["sha256:nothex"] + args[5:]) == 1 and "STOP" in capsys.readouterr().err


DATA_LOCATION = re.compile(r"(^|/)(data|output|artifacts)(/|$)|^db/dumps|\.(parquet|dump|sql\.gz)$")
WEB_COPIES = {"requirements_lock.txt", "dt/", "db/pub/", "conf/deploy/host.env.template", "docs/product/copy/", "web/package.json",
              "web/package-lock.json", "web/", "conf/gateway/Caddyfile"}


def test_a_public_image_carries_code_and_metadata_never_a_data_asset():
    """The GHCR packages are public (decision 0051's log, 2026-12-11), so no build context may let a data location in."""
    for ignore in ("conf/deploy/api.Dockerfile.dockerignore", "packages/substation-load/Dockerfile.dockerignore"):
        rules = [ln.strip() for ln in (ROOT / ignore).read_text(encoding="utf-8").splitlines()]
        rules = [r for r in rules if r and not r.startswith("#")]
        kept = [r[1:].rstrip("/") for r in rules if r.startswith("!")]
        assert rules[0] == "*" and kept, ignore                                                                 # an allowlist
        assert [p for p in kept if DATA_LOCATION.search(p)] == [], ignore
    assert sorted(r[1:].rstrip("/") for r in rules if r.startswith("!")) == ["pyproject.toml", "src", "uv.lock"]   # the engine: its code and lock only
    web_ignore = {ln.strip() for ln in (ROOT / "conf/gateway/Dockerfile.web.dockerignore").read_text(encoding="utf-8").splitlines()}
    assert {"data", "output", "artifacts"} <= web_ignore
    copies = set()
    for ln in (ROOT / "conf/gateway/Dockerfile.web").read_text(encoding="utf-8").splitlines():
        parts = ln.split()
        if parts[:1] == ["COPY"] and not any(p.startswith("--from") for p in parts):
            copies.update(p for p in parts[1:-1] if not p.startswith("--"))
    assert copies == WEB_COPIES                                                                                 # a new source is reviewed here


# ---- supply chain: provenance, SBOM, scan and the threshold -------------------------------------------------------------------------------------------------------------------

def test_the_base_images_are_read_from_the_from_lines_and_each_must_be_pinned_by_digest():
    pinned = "python@sha256:" + "5" * 64
    text = chr(10).join(["# syntax=docker/dockerfile:1", f"ARG BASE={pinned}   # python:3.12", "ARG NODE=node@sha256:" + "6" * 64,
                    "FROM ${NODE} AS node", "FROM $BASE AS build", "COPY --from=node /x /x", "FROM build", "FROM --platform=linux/amd64 scratch"])
    assert idg.base_images(text) == sorted([pinned, "node@sha256:" + "6" * 64])                                 # a stage and scratch are no base image
    assert idg.syntax_directive(text) == "docker/dockerfile:1" and idg.syntax_directive("FROM x\n# syntax=late") == ""
    with pytest.raises(idg.RecordError, match="not pinned by digest"):
        idg.base_images("FROM python:3.12-slim\n", "api.Dockerfile")
    with pytest.raises(idg.RecordError, match="not pinned by digest"):
        idg.base_images("ARG LATER=python@sha256:" + "7" * 64 + "\nFROM ${UNSET}\n")
    for name, (dockerfile, _, _) in FakeBundle.OWN_IMAGES.items():                                                # the committed Dockerfiles hold today
        refs = idg.base_images((ROOT / dockerfile).read_text(encoding="utf-8"), dockerfile)
        assert refs and all(TAG_AND_DIGEST.fullmatch(r) for r in refs), (name, refs)                             # each with the tag Dependabot reads (#799)


def test_the_agent_sandbox_dockerfile_is_pinned_like_the_released_ones_and_runs_the_apis_python():
    """.devcontainer/Dockerfile is no released image, so build_bundle does not list it; its FROM lines are held to the same rule here."""
    text = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    sandbox = idg.base_images(text, ".devcontainer/Dockerfile")
    api = idg.base_images((ROOT / "conf" / "deploy" / "api.Dockerfile").read_text(encoding="utf-8"), "conf/deploy/api.Dockerfile")
    assert all(TAG_AND_DIGEST.fullmatch(r) for r in api), api                                                    # name:tag@sha256:<digest> (#799)
    digest = {r.split("@", 1)[1] for r in api}
    assert len(sandbox) == 3 and digest <= {r.split("@", 1)[1] for r in sandbox}, sandbox                     # python, node, uv; python is the API's digest
    assert all(TAG_AND_DIGEST.fullmatch(r) for r in sandbox), sandbox                                            # each FROM carries its tag (#799)


def test_findings_count_each_vulnerability_once_per_package_by_severity_and_by_fix():
    got = idg.findings(grype_report(("CVE-1", "openssl", "Critical", "fixed"), ("CVE-1", "openssl", "Critical", "fixed"),       # two matchers, one finding
                                    ("CVE-2", "zlib", "High", "not-fixed"), ("CVE-3", "zlib", "High", "wont-fix"),
                                    ("CVE-4", "glibc", "Medium", "fixed"), ("GHSA-5", "x", "Unrated", "unknown")))
    assert got["counts"] == {"critical": 1, "high": 2, "medium": 1, "low": 0, "negligible": 0, "unknown": 1}
    assert got["fixable"] == {"critical": 1, "high": 0, "medium": 1, "low": 0, "negligible": 0, "unknown": 0}
    assert got["db_built"] == "2026-11-25T00:00:00Z" and got["db_schema"] == "v6.0.2"
    assert idg.findings({"matches": None})["counts"]["critical"] == 0


def test_the_first_build_records_the_provenance_and_an_sbom_and_a_scan_of_each_image_beside_the_record(tmp_path, checkout):
    docker = FakeDocker()
    scanner = FakeScanner(grype_report(("CVE-1", "openssl", "Critical", "not-fixed")))
    rec, _ = idg.build(A, "u", "https://github.com/o/r/actions/runs/77", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=scanner, environ=RUNNER_ENV)
    assert idg.read(tmp_path, A) == rec and idg.problems(rec) == []
    prov = rec["provenance"]
    assert prov["commit"] == A and prov["run_id"] == "77" and prov["run_attempt"] == "1" and prov["run_url"].endswith("/runs/77")
    assert prov["workflow"].endswith("build_images.yml@refs/heads/main") and prov["runner"] == {"name": "session-runner-2", "os": "Windows", "arch": "X64"}
    assert set(prov["base_images"]) == set(idg.NAMES) and all(prov["base_images"].values())
    assert prov["base_images"]["pgdt-pubdb"] == ["postgis/postgis:18-3.7@sha256:d15ce49573815bae77db4299ef43571efe5cb334eb9002a761492b6ce3f21269"]
    assert prov["lock_files"]["requirements_lock.txt"] == digest_of(f"requirements_lock.txt at {A}")              # the committed bytes, not the checkout's
    sc = rec["supply_chain"]
    assert sc["tools"]["syft"]["version"] == "1.57.1" and "fail_on" not in sc and sc["sbom_format"] == "spdx-json"
    assert sc["tools"]["grype_config"] == {"file": ".grype.yaml", "sha256": digest_of("config")}                 # the acceptances it was judged under
    assert scanner.saved == [f"{n}:{A}" for n in idg.NAMES]                                                        # saved by the tag that names the digest
    for name in idg.NAMES:
        e = sc["images"][name]
        assert e["sbom"]["file"] == f"{A}/{name}.spdx.json" and e["scan"]["file"] == f"{A}/{name}.grype.json"
        assert idg.sha256_file(tmp_path / e["sbom"]["file"]) == e["sbom"]["sha256"]
        assert e["scan"]["counts"]["critical"] == 1 and e["scan"]["fixable"]["critical"] == 0
    assert sorted(p.name for p in (tmp_path / A).iterdir()) == sorted(f"{n}.{k}.json" for n in idg.NAMES for k in ("spdx", "grype"))   # no temporary file left
    assert idg.kept_digests(tmp_path) == {e["digest"] for e in rec["images"].values()}                             # the subfolder is never read as a record
    text = idg.summary(rec)
    assert "SBOM and vulnerability scan" in text and "Report only: the release gate is the promotion's scan" in text


def test_a_base_image_named_by_tag_stops_the_build_before_anything_is_built(tmp_path, checkout):
    checkout["files"]["db/Dockerfile"] = "FROM postgis/postgis:16-3.4\n"
    docker = FakeDocker()
    bb = FakeBundle(docker)
    with pytest.raises(idg.RecordError, match="not pinned by digest"):
        idg.build(A, "u", "", tmp_path, docker=docker, bb=bb, scanner=FakeScanner())
    assert bb.built == [] and idg.read(tmp_path, A) is None


@pytest.mark.parametrize("part", ["sbom", "scan"])
def test_an_sbom_or_scan_that_cannot_be_made_is_recorded_and_reported(tmp_path, checkout, part):
    docker = FakeDocker()
    rec, _ = idg.build(A, "u", "", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=FakeScanner(fail=part))
    assert idg.problems(rec) == [] and idg.read(tmp_path, A) == rec                                               # the digests are kept whatever the scanner did
    e = rec["supply_chain"]["images"]["pgdt-api"]
    assert "error" in e[part] and ("error" in e["scan"])                                                         # no SBOM: nothing to scan
    assert "scan error" in idg.summary(rec) or "error:" in idg.summary(rec)
    assert "before the SBOM and the scan existed" in idg.summary(record(B))                                       # a record written before the scan


def test_a_finding_an_accepted_risk_covers_is_not_counted(tmp_path, checkout):
    report = grype_report(("CVE-2", "zlib", "High", "fixed"))
    report["ignoredMatches"] = grype_report(("CVE-1", "openssl", "Critical", "fixed"))["matches"]                # grype moves a match a .grype.yaml rule covers here
    docker = FakeDocker()
    rec, _ = idg.build(A, "u", "", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=FakeScanner(report))
    scan = rec["supply_chain"]["images"]["pgdt-api"]["scan"]
    assert scan["counts"]["critical"] == 0 and scan["fixable"]["high"] == 1


def _grype_yaml(tmp_path, *reasons):
    rules = [{"vulnerability": f"CVE-{i}", "package": {"name": "openssl", "version": "3.0.1"}, "reason": r} for i, r in enumerate(reasons)]
    path = tmp_path / ".grype.yaml"
    path.write_text(yaml.safe_dump({"only-fixed": True, "ignore": rules}), encoding="utf-8")
    return path


def test_grype_config_drops_an_expired_acceptance_and_refuses_a_rule_without_a_date(tmp_path):
    import datetime
    today = datetime.date(2026, 12, 21)
    path = _grype_yaml(tmp_path, "accepted until 2026-12-21 (#1414): the last day still holds", "accepted until 2026-12-20 (#1414): expired yesterday")
    config, dropped = idg.grype_config(path, today)
    assert config["only-fixed"] is True and [r["vulnerability"] for r in config["ignore"]] == ["CVE-0"]
    assert len(dropped) == 1 and dropped[0].startswith("CVE-1 openssl (accepted until 2026-12-20")
    for reason in ("accepted: no date", "until 2027-01-01: the issue's short form names no tracking issue", ""):
        with pytest.raises(idg.RecordError, match="accepted until YYYY-MM-DD"):
            idg.grype_config(_grype_yaml(tmp_path, reason), today)
    assert idg.grype_config()[0]["only-fixed"] is True                                                           # the committed file holds


def _promotion_count():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8"))
    return next(s for s in wf["jobs"]["plan"]["steps"] if s.get("name") == "the count of critical findings with a fix, per image")


@pytest.mark.skipif(not (shutil.which("jq") and shutil.which("bash")), reason="jq and bash, as on GitHub's ubuntu-latest runner")
def test_the_count_step_counts_the_critical_findings_with_a_fix_per_image_and_names_a_scan_that_did_not_finish(tmp_path):
    (tmp_path / "grype-pgdt-api.json").write_text(json.dumps(grype_report(
        ("CVE-1", "openssl", "Critical", "fixed"), ("CVE-1", "openssl", "Critical", "fixed"), ("CVE-2", "zlib", "Critical", "not-fixed"),
        ("CVE-3", "curl", "High", "fixed"))), encoding="utf-8")                                                  # a vulnerability once per package
    (tmp_path / "grype-pgdt-web.json").write_text("", encoding="utf-8")                                          # a scan that did not finish
    summ = tmp_path / "summary.md"
    env = dict(os.environ, IMAGES="pgdt-api pgdt-web pgdt-substation-load", RUNNER_TEMP=str(tmp_path), GITHUB_STEP_SUMMARY=str(summ))
    run = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", _promotion_count()["run"]], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr                                                                       # reports; the scan step is the gate
    text = summ.read_text(encoding="utf-8")
    assert run.stdout == text and "| pgdt-api | 1 | 1 |" in text
    assert "| pgdt-web | no findings: the scan did not finish" in text and "| pgdt-substation-load | no findings: the scan did not finish" in text


def test_grype_config_from_the_command_line_writes_the_file_and_names_what_it_dropped(tmp_path, monkeypatch):
    monkeypatch.delenv(idg.ENV_NAME, raising=False)                                                              # no record folder needed
    out, summ = tmp_path / "grype.effective.yaml", tmp_path / "summary.md"
    monkeypatch.setattr(idg, "grype_config", lambda: ({"only-fixed": True, "ignore": []}, ["CVE-9 zlib (accepted until 2026-01-01 (#1): old)"]))
    assert idg.main(["grype-config", "--out", str(out), "--summary", str(summ)]) == 0
    assert yaml.safe_load(out.read_text(encoding="utf-8")) == {"only-fixed": True, "ignore": []}
    assert "0 accepted risks kept; expired, so no longer ignored: CVE-9 zlib" in summ.read_text(encoding="utf-8")


def test_a_supply_chain_section_that_does_not_hold_is_refused(tmp_path, checkout):
    docker = FakeDocker()
    rec, _ = idg.build(A, "u", "", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=FakeScanner(), environ=RUNNER_ENV)

    def bad(change):
        r = json.loads(json.dumps(rec))
        change(r)
        return idg.problems(r)
    assert bad(lambda r: r["provenance"].update(commit=B)) == ["provenance: commit is not the record's commit"]
    assert "not references by digest" in bad(lambda r: r["provenance"]["base_images"].update({"pgdt-api": ["python:3.12"]}))[0]
    assert "lock_files" in bad(lambda r: r["provenance"]["lock_files"].pop("dbt/uv.lock"))[0]
    assert "does not name each image" in bad(lambda r: r["supply_chain"]["images"].pop("pgdt-web"))[0]
    assert "count per severity" in bad(lambda r: r["supply_chain"]["images"]["pgdt-api"]["scan"]["counts"].pop("high"))[0]
    assert "not in the folder" in bad(lambda r: r["supply_chain"]["images"]["pgdt-api"]["sbom"].update(file="elsewhere.json"))[0]
    assert "error is empty" in bad(lambda r: r["supply_chain"]["images"]["pgdt-api"].update(scan={"error": ""}))[0]


def test_a_tag_that_no_longer_names_the_recorded_digest_is_not_scanned(tmp_path, checkout):
    docker = FakeDocker()
    idg.build(A, "u", "", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=FakeScanner())
    checkout["head"] = B
    docker.images[f"pgdt-pubdb:{A}"] = dict(docker.images[f"pgdt-pubdb:{A}"], Id=digest_of("moved"))           # the carried image's tag was moved
    docker.images[f"pgdt-pubdb:{A}-pin"] = dict(docker.images[f"pgdt-pubdb:{A}"], Id=digest_of("pgdt-pubdb" + A))  # the recorded digest still resolves by pin
    scanner = FakeScanner()
    rec, _ = idg.build(B, "u", "", tmp_path, docker=docker, bb=FakeBundle(docker), scanner=scanner)
    assert f"pgdt-pubdb:{A}" not in scanner.saved and "does not name" in rec["supply_chain"]["images"]["pgdt-pubdb"]["sbom"]["error"]


def test_the_scanner_saves_the_image_and_runs_syft_and_grype_offline_on_the_archive(tmp_path):
    calls = []

    class R:
        def __init__(self, rc=0, out=""):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def run(cmd, env=None):
        calls.append([str(c) for c in cmd])
        return R(out=json.dumps({"version": "1.57.1"}) if cmd[1:] == ["version", "-o", "json"] else "")
    exe = tmp_path / "syft.exe"
    exe.write_bytes(b"syft")
    sc = idg.Scanner(exe, exe, run=run)
    assert sc.tools()["syft"] == {"version": "1.57.1", "sha256": "sha256:" + hashlib.sha256(b"syft").hexdigest()}
    sc.sbom("pgdt-api", digest_of("x"), f"pgdt-api:{A}", tmp_path / "out.json")
    save, syft = calls[-2], calls[-1]
    assert save[:3] == ["docker", "save", "-o"] and save[-1] == f"pgdt-api:{A}" and not pathlib.Path(save[3]).exists()   # the archive is removed after
    assert syft[1:4] == ["scan", "--from", "docker-archive"] and syft[4] == save[3] and f"spdx-json={tmp_path / 'out.json'}" in syft
    sc.scan(tmp_path / "out.json", tmp_path / "found.json")
    assert calls[-1][1] == f"sbom:{tmp_path / 'out.json'}" and calls[-1][-2:] == ["--file", str(tmp_path / "found.json")]
    config = ROOT / ".grype.yaml"                                                                                   # the checkout's, not the working directory's
    assert calls[-1][2:4] == ["-c", str(config)] and sc.config == config
    assert sc.tools()["grype_config"] == {"file": ".grype.yaml", "sha256": "sha256:" + hashlib.sha256(config.read_bytes()).hexdigest()}
    with pytest.raises(idg.RecordError, match="is not there"):
        idg.Scanner(tmp_path / "grype.exe", exe, run=run).tools()                                                # a missing binary: stop before any build
    sc.config = tmp_path / ".grype.yaml"
    with pytest.raises(idg.RecordError, match="is not there"):
        sc.tools()                                                                                               # and so does a missing config
    fail = idg.Scanner(exe, exe, run=lambda cmd, env=None: R(rc=1))
    with pytest.raises(idg.RecordError, match="docker save"):
        fail.sbom("pgdt-api", digest_of("x"), "t", tmp_path / "o.json")


def test_build_from_the_command_line_reports_and_exports_and_never_stops_on_a_finding(tmp_path, checkout, monkeypatch, capsys):
    records, out, summ = tmp_path / "records", tmp_path / "artifact", tmp_path / "summary.md"
    monkeypatch.setenv(idg.ENV_NAME, str(records))
    docker = FakeDocker()
    report = grype_report(("CVE-1", "openssl", "Critical", "fixed"))
    real_build = idg.build
    monkeypatch.setattr(idg, "build", lambda *a, **k: real_build(*a, **{**k, "docker": docker, "bb": FakeBundle(docker), "scanner": FakeScanner(report)}))
    argv = ["build", "--sha", A, "--source", "u", "--syft", "s.exe", "--grype", "g.exe", "--summary", str(summ), "--artifacts", str(out)]
    assert idg.main(argv) == 0                                                                                       # report only: recorded, not stopped
    assert (out / f"{A}.json").is_file() and sorted(p.name for p in (out / A).iterdir()) == sorted(p.name for p in (records / A).iterdir())
    assert "Report only" in summ.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        idg.main(argv + ["--fail-on", "none"])                                                                      # no threshold on main's build any more (#1414)
    assert idg.read(records, A)["supply_chain"]["images"]["pgdt-api"]["scan"]["fixable"]["critical"] == 1            # recorded, and the run stayed green
