"""conf/deploy/build_bundle.py (Zetrach-Solution/power-grid-dt-history#1649; the release workflow was retired 2026-11-24: the bundle is built by hand on the main checkout): what needs no Docker.

The build itself (three images, the snapshot, the restore drill) is run on the runner's host and recorded in the pull request. These tests hold the rules around it: the bundle is built only
from a tag, never over an existing folder, never inside the repository; the stack folder holds the committed files and no credential; the manifest covers every file; an unfinished bundle
is removed; and the workflow can only be started by hand, can only read the repository, and sends nothing anywhere.
"""

import hashlib
import importlib.util
import json
import pathlib
import shutil
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
NL = chr(10)

_spec = importlib.util.spec_from_file_location("build_bundle", REPO / "conf" / "deploy" / "build_bundle.py")
bb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bb)

SHA = "0123456789abcdef" * 4
COMPOSE = NL.join([
    "services:",
    "  pub-db:",
    "    image: pgdt-pubdb:${PGDT_IMAGE_TAG:?set it}",
    "  api:",
    "    image: pgdt-api:${PGDT_IMAGE_TAG:?set it}",
    "  keycloak-db:",
    f"    image: postgres:16@sha256:{SHA}   # official",
    "  keycloak:",
    f"    image: quay.io/keycloak/keycloak:26.0@sha256:{SHA}",
    "  caddy:",
    "    image: pgdt-web:${PGDT_IMAGE_TAG:?set it}",
    "",
])


def test_the_compose_file_is_read_for_its_images_and_split_into_ours_and_the_pinned_ones():
    assert len(bb.compose_images(COMPOSE)) == 5
    assert bb.third_party_images(COMPOSE) == [f"postgres:16@sha256:{SHA}", f"quay.io/keycloak/keycloak:26.0@sha256:{SHA}"]
    assert bb.own_images_named(COMPOSE) == ["pgdt-pubdb", "pgdt-api", "pgdt-web"]
    assert set(bb.own_images_named(COMPOSE)) <= set(bb.OWN_IMAGES)


def test_an_archive_is_named_after_the_repository_part_of_the_reference():
    assert bb.archive_name(f"quay.io/keycloak/keycloak:26.0@sha256:{SHA}") == "keycloak.tar"
    assert bb.archive_name(f"postgres:16@sha256:{SHA}") == "postgres.tar"
    assert bb.archive_name(f"postgres@sha256:{SHA}") == "postgres.tar"


def test_every_image_this_script_builds_has_its_dockerfile_and_context_in_the_repository():
    for name, (dockerfile, context, _extra) in bb.OWN_IMAGES.items():
        assert (REPO / dockerfile).is_file(), name
        assert (REPO / context).is_dir(), name
    assert (REPO / "conf" / "gateway" / "prepare_glyphs.sh").is_file()
    for p in bb.BUILD_ONLY:
        assert (REPO / p).is_file(), p


def test_a_build_argument_that_names_an_environment_is_refused_and_ours_name_none(monkeypatch):
    """Decision 0051, slice 3: an image holds no environment-specific value; it comes from the identity or the secrets file."""
    ports = bb.identity_ports()
    assert {"18443", "8443"} <= ports
    for bad in (["--build-arg", "PGDT_ENV=staging"], ["--build-arg=VITE_API_URL=https://localhost:18443/api"], ["--build-arg", "TARGET=Prod"],
                ["--build-arg", "ORIGIN=https://lan.example"]):
        assert len(bb.environment_build_args(bad, ports)) == 1, bad
    assert bb.environment_build_args(["--build-context", "glyphs=/x/staging", "--build-arg", "PYTHON_IMAGE=python@sha256:" + "a" * 64], ports) == []
    for name, (_df, _ctx, extra) in bb.OWN_IMAGES.items():
        assert bb.environment_build_args([a.format(glyphs="g") for a in extra], ports) == [], name
    calls = []
    monkeypatch.setattr(bb, "OWN_IMAGES", {"pgdt-web": ("conf/gateway/Dockerfile.web", ".", ["--build-arg", "VITE_API_URL=https://localhost:18443/api"])})
    monkeypatch.setattr(bb, "run", lambda cmd, **kw: calls.append(cmd))
    with pytest.raises(SystemExit):
        bb.build_images("t", "g")
    assert calls == []                                                                         # refused before docker build


def test_the_stack_folder_is_the_gateway_folder_without_the_files_only_the_builds_read():
    tracked = ["conf/gateway/compose.yaml", "conf/gateway/Caddyfile", "conf/gateway/Dockerfile.web", "conf/gateway/Dockerfile.web.dockerignore", "conf/gateway/prepare_glyphs.sh",
               "conf/gateway/__pycache__/x.pyc", "conf/gateway/env/staging.env", "conf/gateway/archive/tailnet.env", "conf/deploy/api.Dockerfile", "db/Dockerfile"]
    assert bb.stack_files(tracked) == ["conf/gateway/Caddyfile", "conf/gateway/compose.yaml", "conf/gateway/env/staging.env"]


def test_the_manifest_covers_every_file_but_itself_with_its_sha256_in_sorted_order(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "a.tar").write_bytes(b"aa")
    (tmp_path / "b.txt").write_bytes(b"b")
    (tmp_path / "MANIFEST.sha256").write_bytes(b"old")
    assert bb.manifest_lines(tmp_path) == [f"{hashlib.sha256(b'b').hexdigest()}  b.txt", f"{hashlib.sha256(b'aa').hexdigest()}  images/a.tar"]


def test_a_bundle_is_never_written_inside_the_repository_or_over_an_existing_folder(tmp_path):
    with pytest.raises(SystemExit):
        bb.check_out_dir(REPO / "artifacts" / "bundle")
    (tmp_path / "taken").mkdir()
    with pytest.raises(SystemExit):
        bb.check_out_dir(tmp_path / "taken")
    assert bb.check_out_dir(tmp_path / "new") == (tmp_path / "new").resolve()


def test_the_tag_must_exist_and_be_the_checkout_with_no_change_to_a_tracked_file(monkeypatch):
    answers = {}

    def fake_git(*args):
        key = " ".join(args)
        if key not in answers:
            raise subprocess.CalledProcessError(1, key)
        return answers[key]
    monkeypatch.setattr(bb, "git", fake_git)
    with pytest.raises(SystemExit):
        bb.check_tag("rel-1")                                                    # no such tag
    answers["rev-parse -q --verify refs/tags/rel-1^{commit}"] = "aaaa" + NL
    answers["rev-parse HEAD"] = "bbbb" + NL
    with pytest.raises(SystemExit):
        bb.check_tag("rel-1")                                                    # the checkout is another commit
    answers["rev-parse HEAD"] = "aaaa" + NL
    answers["status --porcelain --untracked-files=no"] = " M conf/gateway/compose.yaml" + NL
    with pytest.raises(SystemExit):
        bb.check_tag("rel-1")                                                    # a tracked file differs from the tag
    answers["status --porcelain --untracked-files=no"] = ""
    assert bb.check_tag("rel-1") == "aaaa"
    for bad in ("", "-x", "a b", "a/b", "x" * 81):
        with pytest.raises(SystemExit):
            bb.check_tag(bad)


def test_the_readme_gives_the_tag_the_run_the_use_and_the_rules():
    text = bb.readme("rel-1", "fill9.2026-01-01", "abc123")
    for want in ("rel-1", "fill9.2026-01-01", "abc123", "sh load.sh", "stack/README.md", "PGDT_IMAGE_TAG", "private", "not encrypted at rest", "no password", "down -v"):
        assert want in text, want


def test_the_load_script_checks_the_manifest_before_it_loads_anything():
    t = bb.LOAD_SH
    assert t.index("sha256sum -c MANIFEST.sha256") < t.index("docker load") and "set -eu" in t
    sh = shutil.which("sh")
    if sh:
        done = subprocess.run([sh, "-n"], input=t, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr


def _fake_steps(monkeypatch, tmp_path, fail_at=None):
    calls = []
    monkeypatch.setenv("PGDT_RELEASE_DIR", (tmp_path / "releases").as_posix())     # the host setting (dt/paths.py); the host's own value is never read
    monkeypatch.setattr(bb, "check_tag", lambda tag: "c0ffee")
    monkeypatch.setattr(bb, "glyph_folder", lambda cache: calls.append("glyphs") or tmp_path / "glyphs")
    monkeypatch.setattr(bb, "dataset_definitions", lambda: calls.append("datasets") or 5)
    monkeypatch.setattr(bb, "build_images", lambda tag, glyphs: calls.append("build") or {"pgdt-api": "sha256:a", "pgdt-web": "sha256:b", "pgdt-pubdb": "sha256:c"})

    def write_stack(tag, out):
        calls.append("stack")
        (out / "stack").mkdir()
        (out / "stack" / "compose.yaml").write_text(COMPOSE, newline=NL)
        return COMPOSE

    def save_images(tag, third, out):
        calls.append("save")
        (out / "images").mkdir()
        (out / "images" / "pgdt-api.tar").write_bytes(b"tar")
        if fail_at == "save":
            raise RuntimeError("docker save failed")
        return {t: "sha256:t" for t in third}

    def make_snapshot(run_id, out, basemap, sha):
        calls.append("snapshot")
        (out / "snapshot").mkdir()
        (out / "snapshot" / "SHA256SUMS").write_bytes(b"")
    monkeypatch.setattr(bb, "write_stack", write_stack)
    monkeypatch.setattr(bb, "save_images", save_images)
    monkeypatch.setattr(bb, "make_snapshot", make_snapshot)
    monkeypatch.setattr(bb, "drill", lambda tag, out: calls.append("drill"))
    return calls


def test_a_build_runs_its_steps_in_order_and_ends_with_a_manifest_that_covers_every_file(tmp_path, monkeypatch):
    calls = _fake_steps(monkeypatch, tmp_path)
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    out = tmp_path / "out" / "rel-1"
    assert bb.main(["--tag", "rel-1", "--run-id", "fill9.2026-01-01", "--basemap", str(basemap), "--out", str(out)]) == 0
    assert calls == ["glyphs", "datasets", "build", "stack", "save", "snapshot", "drill"]
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert files == ["MANIFEST.sha256", "README.md", "RELEASE.txt", "images/pgdt-api.tar", "load.sh", "snapshot/SHA256SUMS", "stack/compose.yaml"]
    listed = [line.split("  ", 1)[1] for line in (out / "MANIFEST.sha256").read_text().splitlines()]
    assert listed == [f for f in files if f != "MANIFEST.sha256"]
    for line in (out / "MANIFEST.sha256").read_text().splitlines():
        digest, rel = line.split("  ", 1)
        assert hashlib.sha256((out / rel).read_bytes()).hexdigest() == digest
    release = (out / "RELEASE.txt").read_text()
    assert '"tag": "rel-1"' in release and '"commit": "c0ffee"' in release and "restored and verified" in release


def test_a_build_that_fails_part_way_leaves_no_bundle_behind(tmp_path, monkeypatch):
    _fake_steps(monkeypatch, tmp_path, fail_at="save")
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    out = tmp_path / "out" / "rel-1"
    with pytest.raises(RuntimeError):
        bb.main(["--tag", "rel-1", "--run-id", "r", "--basemap", str(basemap), "--out", str(out)])
    assert not out.exists()


def test_the_bundle_and_the_glyph_cache_default_to_the_release_folder_setting(tmp_path, monkeypatch):
    seen = []
    calls = _fake_steps(monkeypatch, tmp_path)
    monkeypatch.setattr(bb, "glyph_folder", lambda cache: seen.append(cache) or tmp_path / "glyphs")
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    assert bb.main(["--tag", "rel-2", "--run-id", "r", "--basemap", str(basemap)]) == 0
    assert (tmp_path / "releases" / "rel-2" / "MANIFEST.sha256").is_file() and seen == [f"{(tmp_path / 'releases').as_posix()}/_cache/glyphs"]
    assert "drill" in calls


def test_an_unset_release_folder_stops_the_build_before_it_writes_anything(tmp_path, monkeypatch):
    _fake_steps(monkeypatch, tmp_path)
    monkeypatch.delenv("PGDT_RELEASE_DIR")
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    out = tmp_path / "out" / "rel-1"
    for argv in ([], ["--out", str(out)]):                                       # the glyph cache needs it too
        with pytest.raises(SystemExit):
            bb.main(["--tag", "rel-1", "--run-id", "r", "--basemap", str(basemap), *argv])
    assert not out.exists() and not (tmp_path / "releases").exists()


def test_a_compose_file_that_names_an_image_the_script_does_not_build_stops_the_build(tmp_path, monkeypatch):
    _fake_steps(monkeypatch, tmp_path)
    odd = COMPOSE + "  extra:" + NL + "    image: pgdt-odd:${PGDT_IMAGE_TAG:?x}" + NL
    monkeypatch.setattr(bb, "write_stack", lambda tag, out: odd)
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    out = tmp_path / "out" / "rel-1"
    with pytest.raises(SystemExit):
        bb.main(["--tag", "rel-1", "--run-id", "r", "--basemap", str(basemap), "--out", str(out)])
    assert not out.exists()


def test_a_basemap_with_another_sha256_than_the_one_asked_for_is_refused(tmp_path):
    f = tmp_path / "tiles.pmtiles"
    f.write_bytes(b"tiles")
    with pytest.raises(SystemExit):
        bb.make_snapshot("r", tmp_path / "out", f, "0" * 64)


def test_the_stack_folder_refuses_a_file_named_like_a_credential(monkeypatch, tmp_path):
    monkeypatch.setattr(bb, "git", lambda *a: "conf/gateway/compose.yaml" + NL + "conf/gateway/keycloak_admin.secret" + NL)
    monkeypatch.setattr(bb, "out_of", lambda cmd, **kw: b"x")
    with pytest.raises(SystemExit):
        bb.write_stack("rel-1", tmp_path)


def _fake_dbt(monkeypatch, tmp_path, manifest):
    """A checkout whose dbt/.venv holds a dbt that, run as `dbt parse`, writes this manifest; what each command was run with is kept, in order."""
    root = tmp_path / "repo"
    exe = root / "dbt" / ".venv" / "Scripts" / "dbt.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    ran = []

    def fake_run(cmd, check, cwd, env):
        ran.append(dict(cmd=cmd, cwd=cwd, env=env))
        if cmd[1] == "parse":
            (root / "dbt" / "target").mkdir(parents=True, exist_ok=True)
            (root / "dbt" / "target" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    monkeypatch.setattr(bb, "ROOT", root)
    monkeypatch.setattr(bb.subprocess, "run", fake_run)
    return root, ran


def _cases():
    """The dataset tests' own builders and their reading of the real dbt definitions."""
    spec = importlib.util.spec_from_file_location("dataset_cases", REPO / "tests" / "unit" / "test_api_datasets.py")
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    return cases


def _definitions():
    """Two published definitions and one that is not, as dbt's manifest holds them (the dataset tests' own builders), and a model the cut must drop."""
    cases = _cases()
    hidden = cases.source("estimated_pv", "station_series", cases.PV["columns"].values(), published=False, variable="pv")
    return {"metadata": {"dbt_version": "1.12.5", "generated_at": "2026-11-24T00:00:00Z", "invocation_id": "x", "env": {"DBT_DBNAME": "parse_only"}},
            "sources": {s["unique_id"]: s for s in (cases.NET, cases.REGISTER, hidden)}, "nodes": {"model.pgdt.m": {"raw_code": "select 1"}}}


def test_the_dataset_definitions_are_parsed_without_a_database_and_cut_to_the_published_sources(tmp_path, monkeypatch):
    manifest = _definitions()
    root, ran = _fake_dbt(monkeypatch, tmp_path, manifest)
    assert bb.dataset_definitions() == 2
    assert [r["cmd"][1:] for r in ran] == [["deps"], ["parse", "--no-partial-parse"]]                  # the locked packages first: a parse needs them
    for r in ran:
        assert r["cwd"] == root / "dbt"
        assert r["env"]["DBT_DBNAME"] == "parse_only" and r["env"]["DBT_ENV_SECRET_PASSWORD"] == ""   # neither connects: no real database, no password
    cut = json.loads((root / bb.DATASETS).read_text(encoding="utf-8"))
    assert set(cut) == {"metadata", "sources"} and set(cut["metadata"]) == {"dbt_version", "generated_at"}  # no model, no SQL, no invocation or environment
    assert sorted(cut["sources"]) == ["source.pgdt.pgdt_pub.estimated_net_flow", "source.pgdt.pgdt_pub.station_register"]
    from dt.api import datasets
    assert [d.id for d in datasets.published(cut)] == [d.id for d in datasets.published(manifest)]


def test_the_written_definitions_keep_each_dataset_s_columns_in_dbt_s_order(tmp_path, monkeypatch):
    """The column order is part of a definition (the exporter's shape rules, each file's signature): the cut must not sort it by name."""
    manifest = _definitions()
    root, _ = _fake_dbt(monkeypatch, tmp_path, manifest)
    bb.dataset_definitions()
    cut = json.loads((root / bb.DATASETS).read_text(encoding="utf-8"))
    net = cut["sources"]["source.pgdt.pgdt_pub.estimated_net_flow"]["columns"]
    assert list(net) == ["station_key", "hour_jst", "estimated_net_mw"] != sorted(net)              # the fixture is not in alphabetical order
    for key, node in cut["sources"].items():
        assert list(node["columns"]) == list(manifest["sources"][key]["columns"]), key


def test_every_real_definition_in_the_written_cut_passes_the_exporter_s_shape_checks(tmp_path, monkeypatch):
    """The cut of the real dbt definitions, as the API image loads it, holds no definition the exporter would refuse: a wrong order fails here, not in production."""
    from dt.api import dataset_export, datasets
    cases = _cases()
    root, _ = _fake_dbt(monkeypatch, tmp_path, {"metadata": {"dbt_version": "1.12.5"}, "sources": cases.real_sources(), "nodes": {}})
    bb.dataset_definitions()
    monkeypatch.setenv(datasets.MANIFEST_ENV, str(root / bb.DATASETS))
    found = datasets.load()
    assert found and {d.id for d in found} == {d.id for d in datasets.published({"sources": cases.real_sources()})}
    assert {d.shape for d in found} == set(datasets.SHAPES)                                         # every shape the exporter checks is covered
    for d in found:
        dataset_export.check_shape(d)


def test_a_build_with_no_dbt_or_a_broken_definition_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(bb, "ROOT", tmp_path / "empty")
    with pytest.raises(SystemExit):
        bb.dataset_definitions()
    manifest = _definitions()
    _fake_dbt(monkeypatch, tmp_path, {**manifest, "sources": {k: v for k, v in manifest["sources"].items() if "estimated_pv" in k}})
    with pytest.raises(SystemExit):                                                                   # no published dataset is a broken build, not an empty catalogue
        bb.dataset_definitions()


def test_the_api_image_carries_the_definitions_and_the_stack_gives_it_an_export_volume():
    docker = (REPO / "conf" / "deploy" / "api.Dockerfile").read_text(encoding="utf-8")
    code = NL.join(line for line in docker.splitlines() if not line.lstrip().startswith("#"))
    runtime = code.split("AS runtime", 1)[1]
    assert "COPY " + bb.DATASETS + " /app/dbt/datasets.json" in runtime and "ENV PGDT_DBT_MANIFEST=/app/dbt/datasets.json" in runtime
    assert runtime.index("mkdir /exports && chown 10001:10001 /exports && chmod 750 /exports") < runtime.index("USER 10001")
    ignore = (REPO / "conf" / "deploy" / "api.Dockerfile.dockerignore").read_text(encoding="utf-8")
    assert "!" + bb.DATASETS in ignore.splitlines()
    compose = yaml.safe_load((REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8"))
    api = compose["services"]["api"]
    assert api["environment"]["PGDT_EXPORT_DIR"] == "/exports" and "exports:/exports" in api["volumes"]
    assert compose["volumes"]["exports"] == {}


# ---- --from-record (decision 0051, slice 2): the images the build workflow recorded, saved instead of built ----------------------------------------------------------------

COMMIT = "c0ffee" + "0" * 34


def _record(folder):
    digests = bb.image_digests()
    images = {n: {"digest": "sha256:" + hashlib.sha256(n.encode()).hexdigest(), "tag": f"{n}:{COMMIT}", "repo_digests": [], "built_by": COMMIT} for n in digests.NAMES}
    images["pgdt-pubdb"]["dockerfile_blob"] = "b" * 40
    rec = {"schema": 1, "commit": COMMIT, "source": "https://github.com/o/r", "run": "https://github.com/o/r/actions/runs/7", "built_at": "2026-11-25T00:00:00Z", "images": images}
    digests.write(folder, rec)
    return {n: e["digest"] for n, e in images.items()}


def _fake_store(monkeypatch, ids):
    """The local image store as a dict reference -> ID; `docker tag` adds a name. Every docker command is kept."""
    store = {f"{n}@{d}": d for n, d in ids.items()}
    ran = []

    def run(cmd, **kw):
        ran.append([str(c) for c in cmd])
        if cmd[:2] == ["docker", "tag"]:
            store[str(cmd[3])] = store[str(cmd[2])]
    monkeypatch.setattr(bb, "local_id", lambda ref: store.get(ref))
    monkeypatch.setattr(bb, "run", run)
    return store, ran


def test_the_own_images_are_found_in_the_pin_or_tag_form_too():
    text = "services:" + NL + "  api:" + NL + "    image: ${PGDT_API_IMAGE:-pgdt-api:${PGDT_IMAGE_TAG:?set it in the env file}}" + NL
    assert bb.own_images_named(text) == ["pgdt-api"] and bb.third_party_images(text) == []
    assert bb.own_images_named((REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8")) == ["pgdt-pubdb", "pgdt-pubdb", "pgdt-api", "pgdt-web"]


def test_the_recorded_images_are_tagged_for_the_bundle_and_nothing_is_built(tmp_path, monkeypatch):
    ids = _record(tmp_path)
    store, ran = _fake_store(monkeypatch, ids)
    got, rec = bb.recorded_images("rel-1", COMMIT, tmp_path)
    assert got == ids and rec["commit"] == COMMIT
    assert sorted(c[3] for c in ran) == ["pgdt-api:rel-1", "pgdt-pubdb:rel-1", "pgdt-web:rel-1"] and all(c[:2] == ["docker", "tag"] for c in ran)
    assert all(store[f"{n}:rel-1"] == d for n, d in ids.items())
    ran.clear()
    assert bb.recorded_images("rel-1", COMMIT, tmp_path)[0] == ids and ran == []                       # already tagged with the same image: nothing to do


def test_a_bundle_from_the_record_refuses_a_moved_tag_a_missing_image_and_a_commit_with_no_record(tmp_path, monkeypatch):
    ids = _record(tmp_path)
    store, _ = _fake_store(monkeypatch, ids)
    store["pgdt-web:rel-1"] = "sha256:" + "9" * 64
    with pytest.raises(SystemExit):
        bb.recorded_images("rel-1", COMMIT, tmp_path)                                                   # the tag names another image: never moved
    store, _ = _fake_store(monkeypatch, ids)
    del store[f"pgdt-api@{ids['pgdt-api']}"]
    with pytest.raises(SystemExit):
        bb.recorded_images("rel-1", COMMIT, tmp_path)                                                   # the recorded image is gone
    with pytest.raises(SystemExit):
        bb.recorded_images("rel-1", "d" * 40, tmp_path)                                                 # no record of this commit
    monkeypatch.delenv("PGDT_IMAGE_RECORDS", raising=False)
    with pytest.raises(SystemExit):
        bb.recorded_images("rel-1", COMMIT)                                                             # no record folder named


def test_a_bundle_from_the_record_skips_the_build_steps_and_names_the_record(tmp_path, monkeypatch):
    calls = _fake_steps(monkeypatch, tmp_path)
    ids = _record(tmp_path / "records")
    monkeypatch.setattr(bb, "recorded_images", lambda tag, commit: calls.append("record") or (dict(ids), {"run": "https://github.com/o/r/actions/runs/7"}))
    basemap = tmp_path / "tiles.pmtiles"
    basemap.write_bytes(b"tiles")
    out = tmp_path / "out" / "rel-1"
    assert bb.main(["--tag", "rel-1", "--run-id", "r", "--basemap", str(basemap), "--out", str(out), "--from-record"]) == 0
    assert calls == ["record", "stack", "save", "snapshot", "drill"]
    release = json.loads((out / "RELEASE.txt").read_text())
    assert release["images"]["pgdt-api"] == ids["pgdt-api"] and release["images_from"].endswith("/actions/runs/7")
