"""conf/deploy/image_digests.py and .github/workflows/build_images.yml (decision 0051): build once per merge, name each image by its digest, keep the record:
the GHCR publish record the promotion reads, and the host records of the retired Windows build that build_bundle.py --from-record still reads.

No docker, no git, no network: the image store, the builds and the checkout are injected.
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


def grype_report(*found):
    """grype's JSON report: one match per (id, package, severity, fix state)."""
    return {"matches": [{"vulnerability": {"id": i, "severity": sev, "fix": {"state": state}}, "artifact": {"name": pkg, "version": "1", "type": "deb"}}
                        for i, pkg, sev, state in found],
            "descriptor": {"name": "grype", "version": "0.121.3", "db": {"status": {"built": "2026-11-25T00:00:00Z", "schemaVersion": "v6.0.2"}}}}


def test_prepare_uses_only_names_the_real_build_bundle_has():
    # 2026-11-26: build_bundle.DEFAULT_GLYPH_CACHE went with Zetrach-Solution/power-grid-dt-history#1864 while a caller still read it, and every main build failed until this test.
    real = idg.build_bundle()
    assert all(callable(getattr(real, name, None)) for name in ("glyph_folder", "dataset_definitions")) and real.DATASETS


# ---- the workflow ----------------------------------------------------------------------------------------------------------------------------------------------------------

def test_the_workflow_runs_on_a_push_to_main_only_with_one_hosted_job_and_holds_no_secret():
    """Build once, promote by digest: every merge to main is published to GHCR once, by one job on a GitHub-hosted runner. No pull request and no dispatch
    reaches it, no job runs on the Windows host (retired, #744), and no group serialises the runs: each commit pushes its own tag, so none is skipped."""
    text = (ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf.get("on") or wf.get(True)
    assert on == {"push": {"branches": ["main"]}}                                                          # every merge, no path filter, never a pull request
    assert wf["permissions"] == {"contents": "read"} and "concurrency" not in wf and "defaults" not in wf
    assert set(wf["jobs"]) == {"publish"} and "needs" not in wf["jobs"]["publish"]
    assert "self-hosted" not in text and "PGDT_IMAGE_RECORDS" not in text and "secrets." not in text


# ---- the GHCR publish (#497; decision 0051, slice 7) ----------------------------------------------------------------------------------------------------------------------

def _publish():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8"))
    return wf, wf["jobs"]["publish"]


def test_the_publish_workflow_uses_buildx_login_build_push_attest_sbom_and_scan():
    wf, _ = _publish()
    uses = [s["uses"] for job in wf["jobs"].values() for s in job["steps"] if "uses" in s]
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
    with pytest.raises(idg.RecordError, match="not pinned by digest"):
        idg.base_images("FROM python:3.12-slim\n", "api.Dockerfile")
    with pytest.raises(idg.RecordError, match="not pinned by digest"):
        idg.base_images("ARG LATER=python@sha256:" + "7" * 64 + "\nFROM ${UNSET}\n")
    for name, (dockerfile, _, _) in idg.build_bundle().OWN_IMAGES.items():                                       # the committed Dockerfiles hold today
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


def recorded_with_supply_chain(sha):
    """A host record as the retired build wrote it, with its provenance and supply_chain sections."""
    counts = dict.fromkeys(idg.SEVERITIES, 0)
    scanned = {n: {"sbom": {"file": f"{sha}/{n}.spdx.json", "sha256": digest_of(n + "sbom")},
                   "scan": {"file": f"{sha}/{n}.grype.json", "sha256": digest_of(n + "scan"), "counts": dict(counts), "fixable": dict(counts)}} for n in idg.NAMES}
    prov = {"commit": sha, "runner": {"name": "r", "os": "Windows", "arch": "X64"}, "base_images": {n: ["python:3.12@" + digest_of(n)] for n in idg.NAMES},
            "lock_files": {p: digest_of(p) for p in idg.LOCK_FILES}}
    return {**record(sha), "provenance": prov, "supply_chain": {"tools": {}, "sbom_format": "spdx-json", "images": scanned}}


def test_a_supply_chain_section_that_does_not_hold_is_refused(tmp_path):
    rec = recorded_with_supply_chain(A)
    assert idg.problems(rec) == []
    idg.write(tmp_path, rec)
    (tmp_path / A).mkdir()
    (tmp_path / A / "pgdt-api.spdx.json").write_text("{}", encoding="utf-8")
    assert idg.read(tmp_path, A) == rec and idg.kept_digests(tmp_path) == {e["digest"] for e in rec["images"].values()}   # the subfolder is never a record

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


def test_build_is_no_command_any_more():
    with pytest.raises(SystemExit):
        idg.main(["build", "--sha", A])                                                                          # the Windows host build is retired (#744)
