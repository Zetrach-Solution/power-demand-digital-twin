"""conf/deploy/staging_deploy.py: staging and production on ESI, each on a user-space host (bundle, rollback, show, rebuild, expire, images).

No docker, no git, no network: rootless Docker, systemd and sops are a stand-in, the bundle a folder of small files, GitHub and the probe are injected.
"""
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("staging_deploy", ROOT / "conf" / "deploy" / "staging_deploy.py")
sd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sd)

A, B = "a" * 40, "b" * 40


def digest_of(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


# ---- the deploy-time probe ----

def test_the_probe_is_retried_while_the_proxy_starts():
    answers = iter([(False, "URLError"), (False, "answered 502 200"), (True, "answered 200 200")])
    slept = []
    assert sd.probe(check=lambda: next(answers), sleep=slept.append, wait=3) == (True, "answered 200 200") and slept == [3, 3]
    assert sd.probe(attempts=2, check=lambda: (False, "answered 502 502"), sleep=lambda s: None) == (False, "answered 502 502")
    assert sd.USER_PROBE == ("https://localhost:18443/api/v1/copy", "https://localhost:18443/")


def test_the_probe_is_the_probe_modules_with_the_members_sites_timeout_and_user_agent(monkeypatch):
    seen = []

    def probe_urls(urls, timeout, user_agent, fetch=None, connect=None):
        seen.append((urls, timeout, user_agent, fetch, connect))
        return True, "answered 200 200"
    monkeypatch.setattr(sd.probes, "probe_urls", probe_urls)
    assert sd.probe(sleep=lambda s: None) == (True, "answered 200 200")
    assert seen == [(sd.USER_PROBE, 15, "pgdt-promote", None, None)]               # staging's URLs unless a profile gives its own


# ---- the script ----

def test_the_deploy_never_swaps_a_folder_and_names_no_host_path():
    text = (ROOT / "conf" / "deploy" / "staging_deploy.py").read_text(encoding="utf-8")
    assert "def sync" not in text and "/srv/web" not in text
    assert not any(s in text for s in ("C:\\", "C:/", "D:/", "/c/Users", "pgdt_scratch"))


def test_the_windows_staging_deploy_is_gone():
    """The Windows staging stack and its deploy retired on 2026-12-23 (#744): staging and production run on ESI only, so no build workflow job starts a stack
    and this script has no `deploy` command and reads no host image record."""
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build_images.yml").read_text(encoding="utf-8"))
    assert set(wf["jobs"]) == {"publish"}
    text = (ROOT / "conf" / "deploy" / "staging_deploy.py").read_text(encoding="utf-8")
    assert "release_up.sh" not in text and "records_dir" not in text and "deploy-staging" not in text
    with pytest.raises(SystemExit):
        sd.main(["deploy", "--sha", "a" * 40])


# ---- staging on a user-space host (RUNBOOK, "Staging on ESI"): bundle, rollback, show ----

TAG1, TAG2 = "grid-0.7.0", "grid-0.8.0"
SECRET_VALUES = {"PUB_DB_PASSWORD": "pw-db-1", "PUB_API_RO_PASSWORD": "pw-ro-2", "PUB_API_INTERNAL_PASSWORD": "pw-in-3", "PUB_LOG_W_PASSWORD": "pw-log-4"}


def make_bundle(root, tag, commit=A, run_id="fill3.2026-11-16"):
    """A release bundle in build_bundle.py's layout, with stand-in image archives and a MANIFEST.sha256 that holds."""
    b = root / tag
    (b / "images").mkdir(parents=True)
    (b / "snapshot").mkdir()
    for n in sd.OWN:
        (b / "images" / f"{n}.tar").write_bytes(f"{n} {tag}".encode())
    (b / "snapshot" / "manifest.json").write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
    (b / "snapshot" / "pub-restore.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    images = {n: digest_of(n + tag) for n in sd.OWN}
    images["postgres@sha256:" + "f" * 64] = "sha256:" + "e" * 64
    (b / "RELEASE.txt").write_text(json.dumps({"tag": tag, "commit": commit, "run_id": run_id, "images": images}), encoding="utf-8")
    lines = []
    for p in sorted(p for p in b.rglob("*") if p.is_file()):
        lines.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(b).as_posix()}")
    (b / "MANIFEST.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")
    private(b)
    return b


def private(folder):
    """chmod -R go-rwx, as RUNBOOK's copy step does (a no-op for the deploy's check off POSIX)."""
    for p in [folder, *folder.rglob("*")]:
        p.chmod(0o700 if p.is_dir() else 0o600)


def encrypted_secrets(path, names=sd.SECRET_NAMES, clear=()):
    lines = [f"{n}=ENC[AES256_GCM,data:abc,iv:def,tag:ghi,type:str]" if n not in clear else f"{n}=in-clear" for n in names]
    lines += ["sops_age__list_0__map_recipient=age1pq1example", "sops_mac=ENC[AES256_GCM,data:x,iv:y,tag:z,type:str]", "sops_version=3.13.3"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class Done:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


class FakeUserHost:
    """Rootless Docker, systemd and sops as the deploy sees them: images that a load makes resolvable, volumes, the restore's answer, restarts."""

    def __init__(self, tmp, restore_ok=True, resolves_after_load=True):
        self.secrets = str(encrypted_secrets(tmp / "staging.sops.env"))
        (tmp / "keys.txt").write_text("a key the tests never read\n", encoding="utf-8")
        self.key = str(tmp / "keys.txt")
        for f in (self.secrets, self.key):
            pathlib.Path(f).chmod(0o600)                                   # as the Lead makes them; secrets_problems refuses anything wider on POSIX
        (tmp / "sops").write_text("", encoding="utf-8")
        self.sops, self.docker_bin = str(tmp / "sops"), "docker"
        self.images, self.vols = set(), set()
        self.restore_ok, self.resolves_after_load = restore_ok, resolves_after_load
        self.calls, self.restarts, self.stops, self.secret_commands = [], 0, 0, []
        self.mounted = {}                                                  # volume -> the containers that have it mounted
        self.content = {}                                                  # volume -> what a throwaway container sees in it (the fingerprint's text)
        self.corrupt_copy = False                                          # a copy that lands with a different content

    def image_id(self, ref):
        d = ref.split("@", 1)[1]
        return d if d in self.images else None

    def load(self, archive):
        self.calls.append(("load", pathlib.Path(archive).name))
        tag = pathlib.Path(archive).parent.parent.name
        if self.resolves_after_load:
            self.images.add(digest_of(pathlib.Path(archive).name[:-len(".tar")] + tag))
        return True

    def volume_exists(self, name):
        return name in self.vols

    def volumes(self, prefix):
        return sorted(v for v in self.vols if v.startswith(prefix))

    def docker(self, *args):
        self.calls.append(("docker", *args))
        if args[:2] == ("volume", "create"):
            self.vols.add(args[-1])
        if args[:2] == ("volume", "rm"):
            self.vols.discard(args[-1])
            self.content.pop(args[-1], None)
        if args[0] == "run" and "--entrypoint" in args:                    # the throwaway containers of `rebuild`: a copy, or a fingerprint
            vols = [args[i + 1].split(":")[0] for i, a in enumerate(args) if a == "--volume"]
            if args[-1].startswith("cp -a"):
                self.content[vols[1]] = self.content.get(vols[0], "files 0\nbytes 0\n") + ("extra\n" if self.corrupt_copy else "")
                return Done(0)
            return Done(0, self.content.get(vols[0], "files 0\nbytes 0\n"))
        if args[:2] == ("ps", "--all"):
            vol = args[3].split("=", 1)[1]
            return Done(0, "\n".join(self.mounted.get(vol, [])))
        return Done(0 if args[:2] != ("network", "inspect") else 1)

    def with_secrets(self, command):
        self.secret_commands.append(command)
        self.calls.append(("secrets", "load-db" if "--detach" in command else "restore"))
        if "pub-restore.sh" in command:
            return Done(0, "[pub-restore] done: run x restored and verified") if self.restore_ok else Done(1, "", "[pub-restore] FAIL: a difference")
        return Done(0, "container id")

    def restart(self, units):
        self.restarts += 1
        self.calls.append(("restart", tuple(units)))
        return 0

    def stop(self, units):
        self.stops += 1
        self.calls.append(("stop", tuple(units)))
        return 0


def served(stage):
    return dict(line.split("=", 1) for line in (stage / sd.SERVED_FILE).read_text(encoding="utf-8").splitlines() if not line.startswith("#"))


def test_a_bundle_is_checked_against_its_manifest_and_its_release_file(tmp_path):
    b = make_bundle(tmp_path, TAG1)
    assert sd.manifest_problems(b) == []
    rel = sd.read_release(b)
    assert rel == {"tag": TAG1, "commit": A, "run_id": "fill3.2026-11-16", "images": {n: digest_of(n + TAG1) for n in sd.OWN}}
    (b / "images" / "pgdt-web.tar").write_bytes(b"another image")
    (b / "stray.txt").write_text("x", encoding="utf-8")
    bad = " ".join(sd.manifest_problems(b))
    assert "images/pgdt-web.tar does not have the sha256" in bad and "stray.txt is in the bundle and not in MANIFEST.sha256" in bad
    data = json.loads((b / "RELEASE.txt").read_text(encoding="utf-8"))
    data["images"]["pgdt-pubdb"] = "pgdt-pubdb:latest"
    (b / "RELEASE.txt").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(sd.Stop, match="no sha256 digest for pgdt-pubdb"):
        sd.read_release(b)
    (b / "snapshot" / "manifest.json").write_text(json.dumps({"run_id": "another"}), encoding="utf-8")
    with pytest.raises(sd.Stop, match="the snapshot holds the run 'another'"):
        sd.read_release(b)


def test_the_secrets_file_is_refused_with_a_value_in_clear_and_read_without_decrypting(tmp_path):
    key = tmp_path / "keys.txt"
    key.write_text("x", encoding="utf-8")
    good = encrypted_secrets(tmp_path / "good.sops.env")
    assert sd.secrets_problems(good, key, posix=False) == []
    bad = encrypted_secrets(tmp_path / "bad.sops.env", names=sd.SECRET_NAMES[:3], clear=("PUB_API_RO_PASSWORD",))
    out = " ".join(sd.secrets_problems(bad, key, posix=False))
    assert "holds PUB_API_RO_PASSWORD in clear" in out and "names no PUB_LOG_W_PASSWORD" in out
    plain = tmp_path / "plain.env"
    plain.write_text("".join(f"{n}=x\n" for n in sd.SECRET_NAMES), encoding="utf-8")
    assert "is not a sops file encrypted to an age key" in " ".join(sd.secrets_problems(plain, key, posix=False))
    assert "is not there" in " ".join(sd.secrets_problems(tmp_path / "none", key, posix=False))


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_a_key_or_secrets_file_another_account_may_read_is_refused(tmp_path):
    key = tmp_path / "keys.txt"
    key.write_text("x", encoding="utf-8")
    secrets = encrypted_secrets(tmp_path / "s.sops.env")
    key.chmod(0o600)
    secrets.chmod(0o644)
    assert "chmod 600" in " ".join(sd.secrets_problems(secrets, key))
    secrets.chmod(0o600)
    assert sd.secrets_problems(secrets, key) == []


def test_the_database_commands_name_every_secret_and_hold_none():
    pin = "pgdt-pubdb@" + digest_of("x")
    start = sd.load_db_command("/home/u/bin/docker", pin, "pgdt-stg-pub-grid-0.7.0")
    restore = sd.restore_command("/home/u/bin/docker", pin, "/home/u/pgdt/staging/releases/grid-0.7.0/snapshot", "pgdt-stg-basemap-grid-0.7.0")
    assert start.startswith('export POSTGRES_PASSWORD="$PUB_DB_PASSWORD"; exec /home/u/bin/docker run --pull never --detach --rm --name pgdt-stg-load-db '
                            '--network pgdt-stg-load ')
    assert restore.startswith("exec /home/u/bin/docker run --pull never --rm ") and " --volume pgdt-stg-basemap-grid-0.7.0:/basemap " in restore
    assert " --env POSTGRES_PASSWORD " in start and start.endswith(" " + pin)
    assert all(f" --env {n} " in restore for n in sd.SECRET_NAMES) and "/snapshot:ro " in restore and restore.endswith(f" {pin} /snapshot/pub-restore.sh")
    assert not re.search(r"PASSWORD=[^$\"]", start + restore)                                      # a name, never a value
    assert "--publish" not in start + restore and " -p " not in start + restore


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX sh")
def test_the_restore_commands_hand_docker_names_and_keep_the_values_in_its_environment(tmp_path):
    fake = tmp_path / "docker"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$0.argv"\nenv > "$0.env"\n', encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    env = dict(os.environ, **SECRET_VALUES)
    for cmd in (sd.load_db_command(fake.as_posix(), "pgdt-pubdb@" + digest_of("x"), "v1"),
                sd.restore_command(fake.as_posix(), "pgdt-pubdb@" + digest_of("x"), "/snap", "pgdt-stg-basemap-x")):
        r = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        argv = (tmp_path / "docker.argv").read_text(encoding="utf-8")
        assert not [v for v in SECRET_VALUES.values() if v in argv]                               # no value on docker's command line
        assert SECRET_VALUES["PUB_DB_PASSWORD"] in (tmp_path / "docker.env").read_text(encoding="utf-8")


def test_a_deploy_switches_the_served_file_to_the_bundles_digests_and_logs_it(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    b1 = make_bundle(tmp_path / "releases", TAG1)
    entry = sd.user_deploy(b1, stage, host, prober=lambda: (True, "answered 200 200"), now=lambda: "2026-12-03T00:00:00Z")
    assert served(stage) == {"PGDT_STG_TAG": TAG1, "PGDT_API_IMAGE": "pgdt-api@" + digest_of("pgdt-api" + TAG1),
                             "PGDT_WEB_IMAGE": "pgdt-web@" + digest_of("pgdt-web" + TAG1), "PGDT_PUBDB_IMAGE": "pgdt-pubdb@" + digest_of("pgdt-pubdb" + TAG1),
                             "PGDT_STG_PUB_VOLUME": "pgdt-stg-pub-" + TAG1, "PGDT_STG_BASEMAP_VOLUME": "pgdt-stg-basemap-" + TAG1}
    assert list(served(stage)) == list(sd.SERVED_VARS)
    assert [c[1] for c in host.calls if c[0] == "load"] == ["pgdt-api.tar", "pgdt-web.tar", "pgdt-pubdb.tar"]
    assert ("restart", sd.USER_UNITS) in host.calls and host.restarts == 1
    assert host.vols == {"pgdt-stg-pub-" + TAG1, "pgdt-stg-basemap-" + TAG1}
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    assert log == [entry] and entry["outcome"] == "served" and entry["previous"] is None and entry["id"] == 1 and entry["action"] == "deploy"
    assert any("pub-restore.sh" in c and "pgdt-pubdb@" + digest_of("pgdt-pubdb" + TAG1) in c for c in host.secret_commands)
    assert not [c for c in host.secret_commands if any(v in c for v in SECRET_VALUES.values())]
    with pytest.raises(sd.Stop, match="already served"):
        sd.user_deploy(b1, stage, host, prober=lambda: (True, "ok"))


def test_a_rollback_serves_the_recorded_previous_digests_and_a_second_one_goes_further_back(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    ok = lambda: (True, "answered 200 200")  # noqa: E731
    first = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=ok)
    second = sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok)
    assert second["previous"] == first["id"] and served(stage)["PGDT_STG_TAG"] == TAG2
    assert sd.user_show(stage, host)[-2:] == [f"rollback would serve: {TAG1} ({A[:10]}), volumes pgdt-stg-pub-{TAG1} and pgdt-stg-basemap-{TAG1}",
                                              "other staging volumes (neither served nor the rollback target): none"]
    loads = len([c for c in host.calls if c[0] == "load"])
    back = sd.user_rollback(stage, host, prober=ok)
    assert served(stage) == sd.served_values(first) and back["images"] == first["images"] and back["volume"] == first["volume"]
    assert back["basemap"] == first["basemap"] == "pgdt-stg-basemap-" + TAG1 and served(stage)["PGDT_STG_BASEMAP_VOLUME"] == back["basemap"]
    assert back["action"] == "rollback" and back["rolled_back_from"] == TAG2 and back["previous"] is None
    assert len([c for c in host.calls if c[0] == "load"]) == loads                               # nothing loaded, restored or built
    with pytest.raises(sd.Stop, match="no earlier one to roll back to"):
        sd.user_rollback(stage, host, prober=ok)
    assert [e["action"] for e in sd.read_log(stage / sd.DEPLOY_LOG)] == ["deploy", "deploy", "rollback"]


def test_a_rollback_whose_image_or_volume_is_gone_is_refused(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    ok = lambda: (True, "ok")  # noqa: E731
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=ok)
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok)
    host.vols.discard("pgdt-stg-basemap-" + TAG1)
    with pytest.raises(sd.Stop, match=f"the volume pgdt-stg-basemap-{TAG1} of {TAG1} is gone: deploy its bundle again"):
        sd.user_rollback(stage, host, prober=ok)
    host.vols.add("pgdt-stg-basemap-" + TAG1)
    host.vols.discard("pgdt-stg-pub-" + TAG1)
    with pytest.raises(sd.Stop, match="is gone: deploy its bundle again"):
        sd.user_rollback(stage, host, prober=ok)
    host.images.discard(digest_of("pgdt-web" + TAG1))
    with pytest.raises(sd.Stop, match="no longer in the local image store"):
        sd.user_rollback(stage, host, prober=ok)
    assert served(stage)["PGDT_STG_TAG"] == TAG2


def test_a_failed_probe_serves_the_previous_release_again_and_logs_the_failure(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    first = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    with pytest.raises(sd.Stop, match=f"deploy of {TAG2} failed: answered 502 200; {TAG1} is served again"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=lambda: (False, "answered 502 200"))
    assert served(stage) == sd.served_values(first) and host.restarts == 3
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    assert [e["outcome"] for e in log] == ["served", "failed"] and sd.served_entry(log)["tag"] == TAG1


def test_a_failed_restore_serves_nothing_new_and_removes_the_volume_it_made(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path, restore_ok=False)
    with pytest.raises(sd.Stop, match=r"did not end in 'restored and verified'; the volume\(s\) this run made were removed"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    assert not host.vols and host.restarts == 0 and not (stage / sd.SERVED_FILE).exists()
    assert ("docker", "stop", "--time", "60", sd.LOAD_DB) in host.calls                        # the throwaway database is stopped either way


@pytest.mark.parametrize("case,want", [
    ("pin does not resolve", "containerd"),
    ("secret in clear", "holds PUB_DB_PASSWORD in clear"),
    ("bundle altered", "does not hold its manifest"),
])
def test_a_refused_deploy_restarts_nothing_and_writes_no_served_file(tmp_path, case, want):
    stage = tmp_path / "stage"
    host = FakeUserHost(tmp_path, resolves_after_load=case != "pin does not resolve")
    b = make_bundle(tmp_path / "releases", TAG1)
    if case == "secret in clear":
        encrypted_secrets(pathlib.Path(host.secrets), clear=("PUB_DB_PASSWORD",))
    elif case == "bundle altered":
        (b / "snapshot" / "pub-restore.sh").write_text("#!/bin/sh\necho changed\n", encoding="utf-8")
        private(b)
    with pytest.raises(sd.Stop, match=want):
        sd.user_deploy(b, stage, host, prober=lambda: (True, "ok"))
    assert host.restarts == 0 and not (stage / sd.SERVED_FILE).exists() and not host.secret_commands


# ---- rebuild: the served release's database volume again from its bundle, the old one in quarantine ----

NOW = "2026-12-05T03:00:42Z"
PUB1 = "pgdt-stg-pub-" + TAG1
QUAR1 = PUB1 + "-quarantine-20261205T0300Z"
DB_FILES = "files 2\nbytes 99\n" + "a" * 64 + "  ./PG_VERSION\n" + "b" * 64 + "  ./base/1\n"


def served_release(tmp_path):
    """A host that serves TAG1 (its database volume holding DB_FILES), the stage folder, and the entry served."""
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    first = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"), now=lambda: "2026-12-03T00:00:00Z")
    host.content[PUB1] = DB_FILES
    host.calls.clear()
    host.restarts = host.stops = 0
    return stage, host, first


def rebuild(stage, host, ok=True):
    def prober():
        host.calls.append(("probe",))
        return (True, "answered 200 200") if ok else (False, "answered 502 200")
    return sd.user_rebuild(stage, host, prober=prober, now=lambda: NOW)


def step_of(call):
    if call[0] == "docker" and call[1] == "run" and call[-1].startswith("cp -a"):
        return "copy"
    if call[0] == "docker" and call[1] == "run":
        return "verify"
    if call[0] == "docker" and call[1:3] == ("volume", "rm"):
        return "remove"
    return {"secrets": "fill", "stop": "stop", "restart": "start", "probe": "probe"}.get(call[0], "")


def test_a_rebuild_with_nothing_served_is_refused_and_touches_nothing(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    with pytest.raises(sd.Stop, match="nothing has been served"):
        rebuild(stage, host)
    assert host.calls == [] and not host.vols and not (stage / sd.DEPLOY_LOG).exists()


def test_a_rebuild_refuses_a_volume_a_container_still_mounts_and_copies_nothing(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.mounted[PUB1] = ["pgdt_pub_stray"]
    with pytest.raises(sd.Stop, match=r"pgdt_pub_stray \(" + PUB1 + r"\) still has the volume mounted.*untouched; the staging units are started again"):
        rebuild(stage, host)
    assert [step_of(c) for c in host.calls if step_of(c)] == ["stop", "start"]
    assert host.vols == {PUB1, "pgdt-stg-basemap-" + TAG1} and host.content[PUB1] == DB_FILES
    assert len(sd.read_log(stage / sd.DEPLOY_LOG)) == 1


def test_a_copy_that_differs_keeps_the_original_and_restarts_the_units(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.corrupt_copy = True
    with pytest.raises(sd.Stop, match=r"differs in its sha256 list.*" + PUB1 + " is untouched; the staging units are started again"):
        rebuild(stage, host)
    assert host.vols == {PUB1, "pgdt-stg-basemap-" + TAG1} and host.content == {PUB1: DB_FILES}       # the partial copy is gone too
    assert host.restarts == 1 and not [c for c in host.calls if c[0] == "secrets"] and ("docker", "volume", "rm", PUB1) not in host.calls
    assert len(sd.read_log(stage / sd.DEPLOY_LOG)) == 1


@pytest.mark.parametrize("probe_ok", [False, None])
def test_a_failed_restore_or_probe_puts_the_quarantine_copy_back(tmp_path, probe_ok):
    stage, host, first = served_release(tmp_path)
    host.restore_ok = probe_ok is not None                              # None: the restore fails; False: the restore holds and the probe fails
    before = (stage / sd.SERVED_FILE).read_text(encoding="utf-8")
    with pytest.raises(sd.Stop, match=f"rebuild of {TAG1} failed: .*{QUAR1} is put back into a fresh {PUB1}; the staging units are started again"):
        rebuild(stage, host, ok=bool(probe_ok))
    assert host.content[PUB1] == DB_FILES and PUB1 in host.vols and QUAR1 in host.vols             # the site has its database; the copy is kept
    assert (stage / sd.SERVED_FILE).read_text(encoding="utf-8") == before and host.restarts >= 1
    assert [e["outcome"] for e in sd.read_log(stage / sd.DEPLOY_LOG)] == ["served", "failed"] and sd.served_entry(sd.read_log(stage / sd.DEPLOY_LOG)) == first


def test_a_rebuild_stops_copies_verifies_removes_fills_starts_and_probes_in_that_order(tmp_path):
    stage, host, first = served_release(tmp_path)
    entry = rebuild(stage, host)
    steps = [step_of(c) for c in host.calls if step_of(c)]
    # the copy's two fingerprints, the remove of the original, the load server and the restore, the restart, the probe
    assert steps == ["stop", "copy", "verify", "verify", "remove", "fill", "fill", "start", "probe"]
    assert ("docker", "volume", "rm", PUB1) in host.calls
    copy = next(c for c in host.calls if step_of(c) == "copy")
    assert "--pull" in copy and "never" in copy and f"{PUB1}:/from:ro" in copy and f"pgdt-pubdb@{digest_of('pgdt-pubdb' + TAG1)}" in copy
    assert host.content[QUAR1] == DB_FILES and QUAR1 in host.vols
    assert entry == sd.served_entry(sd.read_log(stage / sd.DEPLOY_LOG)) and entry["action"] == "rebuild" and entry["id"] == 2
    assert (entry["tag"], entry["images"], entry["volume"], entry["basemap"]) == (TAG1, first["images"], PUB1, first["basemap"])
    assert (entry["volume_state"], entry["quarantine"], entry["previous"], entry["bundle"]) == ("created", QUAR1, first["id"], first["bundle"])
    assert served(stage) == sd.served_values(first)
    shown = sd.user_show(stage, host)
    assert any(QUAR1 in line and "14 days" in line for line in shown) and not any("other staging volumes" in line and QUAR1 in line for line in shown)


def test_a_rebuild_refuses_an_altered_bundle_before_stopping_anything(tmp_path):
    stage, host, first = served_release(tmp_path)
    b = pathlib.Path(first["bundle"])
    (b / "snapshot" / "pub-restore.sh").write_text("#!/bin/sh\necho changed\n", encoding="utf-8")
    private(b)
    with pytest.raises(sd.Stop, match="does not hold its manifest"):
        rebuild(stage, host)
    assert host.stops == 0 and host.restarts == 0


def test_a_rollback_after_a_rebuild_still_goes_to_the_release_before_the_tag(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    ok = lambda: (True, "ok")  # noqa: E731
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=ok)
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok)
    with pytest.raises(sd.Stop, match="no earlier one"):
        sd.rollback_target([e for e in sd.read_log(stage / sd.DEPLOY_LOG)[:1]])
    entry = sd.user_rebuild(stage, host, prober=ok, now=lambda: NOW)
    entries = sd.read_log(stage / sd.DEPLOY_LOG)
    assert entry["tag"] == TAG2 and entry["previous"] == 2 and sd.rollback_target(entries)["id"] == 1
    assert any(f"rollback would serve: {TAG1}" in line for line in sd.user_show(stage, host))
    back = sd.user_rollback(stage, host, prober=ok)
    assert back["tag"] == TAG1 and back["rolled_back_from"] == TAG2
    sd.user_rebuild(stage, host, prober=ok, now=lambda: "2026-12-05T04:00:00Z")                  # a rebuild of the release rolled back to
    with pytest.raises(sd.Stop, match="no earlier one to roll back to"):
        sd.user_rollback(stage, host, prober=ok)


# ---- expire: the retention rule of the quarantine volumes (decision 0055) ----

EXPIRE_AT = "2026-12-19T13:30:00Z"
Q14, Q13 = PUB1 + "-quarantine-20261205T1330Z", PUB1 + "-quarantine-20261206T1330Z"


def expire(stage, host, apply=False, at=EXPIRE_AT):
    return sd.user_expire(stage, host, apply=apply, now=lambda: at)


def test_expire_keeps_13_days_and_removes_14_by_the_stamp_in_the_name(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.vols |= {Q14, Q13}
    assert [c["volume"] for c in expire(stage, host)] == [Q14]                   # a dry run names it
    assert Q14 in host.vols and len(sd.read_log(stage / sd.DEPLOY_LOG)) == 1 and not [c for c in host.calls if c[:3] == ("docker", "volume", "rm")]
    done = expire(stage, host, apply=True)
    assert [e["volume"] for e in done] == [Q14] and host.vols == {PUB1, "pgdt-stg-basemap-" + TAG1, Q13}
    assert ("docker", "volume", "rm", Q14) in host.calls and not [c for c in host.calls if "prune" in c or "--force" in c]
    assert [e["volume"] for e in expire(stage, host, at="2026-12-20T13:30:00Z")] == [Q13]


def test_an_expire_line_has_its_shape_and_a_dry_run_writes_nothing(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.vols.add(Q14)
    log = stage / sd.DEPLOY_LOG
    before = log.read_text(encoding="utf-8")
    expire(stage, host)
    assert log.read_text(encoding="utf-8") == before
    expire(stage, host, apply=True)
    line = sd.read_log(log)[-1]
    assert line == {"id": 2, "at": EXPIRE_AT, "action": "expire", "outcome": "removed", "volume": Q14, "stamp": "20261205T1330Z", "age_days": 14,
                    "rule": "quarantine, 14 days (decision 0055)"}


def test_expire_apply_creates_the_stage_folder_before_it_removes_a_volume(tmp_path, monkeypatch):
    stage, host, first = served_release(tmp_path)
    host.vols.add(Q14)
    real_mkdir = pathlib.Path.mkdir

    def mkdir(self, *a, **k):
        if self == stage:
            raise PermissionError("the stage folder cannot be created")
        return real_mkdir(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "mkdir", mkdir)
    with pytest.raises(PermissionError):
        expire(stage, host, apply=True)
    assert Q14 in host.vols and not [c for c in host.calls if c[:3] == ("docker", "volume", "rm")]   # nothing is deleted without its log line


def test_expire_never_selects_the_served_the_rollback_target_a_mounted_volume_or_an_unparsable_stamp(tmp_path):
    stage, host, first = served_release(tmp_path)
    ok = lambda: (True, "ok")  # noqa: E731
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok)
    pub2 = "pgdt-stg-pub-" + TAG2
    old = "-quarantine-20250101T0000Z"
    mounted, bad_month, trailing = PUB1 + "-quarantine-20250102T0000Z", PUB1 + "-quarantine-20251301T0000Z", PUB1 + old + "-x"
    host.vols |= {PUB1 + old, pub2 + old, mounted, bad_month, trailing}
    host.mounted[mounted] = ["pgdt_pub_stray"]
    host.mounted[PUB1 + old] = []
    # the served release's quarantine volume and the rollback target's are not named by a quarantine rule of the entries: only the entries' own volumes
    # are protected, so a quarantine of either is selected (two of them, the breaker's limit), the mounted one, the bad stamps and the volumes themselves never
    assert sorted(c["volume"] for c in expire(stage, host)) == sorted([PUB1 + old, pub2 + old])
    host.vols -= {pub2 + old}
    done = expire(stage, host, apply=True)
    assert [e["volume"] for e in done] == [PUB1 + old]
    assert {PUB1, pub2, mounted, bad_month, trailing} <= host.vols
    entries = sd.read_log(stage / sd.DEPLOY_LOG)
    assert sd.served_entry(entries)["tag"] == TAG2 and sd.rollback_target(entries)["tag"] == TAG1


def test_expire_never_removes_a_quarantine_named_as_a_served_or_rollback_volume(tmp_path):
    stage, host, first = served_release(tmp_path)
    entries = sd.read_log(stage / sd.DEPLOY_LOG)
    served_q = dict(entries[0], volume=Q14)                                   # a served entry whose database volume is itself an old quarantine copy
    (stage / sd.DEPLOY_LOG).write_text(json.dumps(served_q) + "\n", encoding="utf-8")
    host.vols.add(Q14)
    assert expire(stage, host, apply=True) == [] and Q14 in host.vols
    rolled = [dict(entries[0], id=1, tag="grid-0.6.0", volume=Q14, outcome="superseded"), dict(entries[0], id=2, previous=1)]
    (stage / sd.DEPLOY_LOG).write_text("".join(json.dumps(e) + "\n" for e in rolled), encoding="utf-8")
    assert expire(stage, host, apply=True) == [] and Q14 in host.vols


def test_the_breaker_removes_none_and_names_them(tmp_path):
    stage, host, first = served_release(tmp_path)
    three = [PUB1 + f"-quarantine-2026110{i}T0000Z" for i in (1, 2, 3)]
    host.vols |= set(three)
    for apply in (False, True):
        with pytest.raises(sd.Stop, match=r"3 quarantine volumes are selected, more than the breaker's 2: none is removed") as e:
            expire(stage, host, apply=apply)
        assert all(v in str(e.value) for v in three)
    assert set(three) <= host.vols and len(sd.read_log(stage / sd.DEPLOY_LOG)) == 1


def test_a_failed_removal_is_logged_failed(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.vols.add(Q14)
    real = host.docker
    host.docker = lambda *a: Done(1) if a[:2] == ("volume", "rm") else real(*a)
    done = expire(stage, host, apply=True)
    assert [e["outcome"] for e in done] == ["failed"] and Q14 in host.vols and sd.read_log(stage / sd.DEPLOY_LOG)[-1]["outcome"] == "failed"


def test_rollback_and_show_give_the_same_result_with_an_expire_line_in_the_log(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    ok = lambda: (True, "ok")  # noqa: E731
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=ok, now=lambda: "2026-12-03T00:00:00Z")
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok, now=lambda: "2026-12-04T00:00:00Z")
    host.vols.add(Q14)
    shown = sd.user_show(stage, host)
    entries = sd.read_log(stage / sd.DEPLOY_LOG)
    expire(stage, host, apply=True)
    after = sd.read_log(stage / sd.DEPLOY_LOG)
    assert after[:-1] == entries and after[-1]["action"] == "expire"
    assert sd.served_entry(after) == sd.served_entry(entries) and sd.rollback_target(after) == sd.rollback_target(entries)
    assert [x for x in sd.user_show(stage, host) if "quarantine" not in x] == [x for x in shown if "quarantine" not in x]
    back = sd.user_rollback(stage, host, prober=ok)
    assert back["tag"] == TAG1 and back["id"] == 4 and back["rolled_back_from"] == TAG2
    host.vols.add(Q14)
    host.docker = lambda *a: Done(1) if a[:2] == ("volume", "rm") else FakeUserHost.docker(host, *a)
    expire(stage, host, apply=True)                                           # a failed expire line is the log's last: show still reads the log
    assert sd.read_log(stage / sd.DEPLOY_LOG)[-1]["outcome"] == "failed" and sd.user_show(stage, host)[0].startswith(f"served: {TAG1}")


def test_show_states_the_rule_and_each_copys_expiry_date(tmp_path):
    stage, host, first = served_release(tmp_path)
    host.vols |= {Q14, PUB1 + "-quarantine-20261399T0000Z"}
    line = next(x for x in sd.user_show(stage, host) if x.startswith("quarantine volumes"))
    assert "quarantine, 14 days (decision 0055)" in line and f"{Q14} (expires 2026-12-19 13:30Z)" in line and "stamp does not parse: kept" in line
    assert "by hand" not in line


def test_the_served_file_takes_only_plain_values():
    entry = {"tag": TAG1, "images": {n: f"{n}@{digest_of(n)}" for n in sd.OWN}, "volume": "pgdt-stg-pub-grid-0.7.0", "basemap": "pgdt-stg-basemap-grid-0.7.0"}
    assert sd.served_text(entry).splitlines()[1:] == [f"{k}={v}" for k, v in sd.served_values(entry).items()]
    with pytest.raises(sd.Stop, match="not a plain value"):
        sd.served_text(dict(entry, volume="v; rm -rf ~"))
    with pytest.raises(sd.Stop, match="not a release tag"):
        sd.pub_volume("../x")


def test_the_user_host_commands_are_the_units_names_and_the_probe_asks_no_keycloak():
    declared = sd.load("host_tasks_for_test", ROOT / "governance" / "host_tasks.py")
    units = declared.user_host_units(declared.load(declared.DECLARED), "stg")                       # the staging account's role (#497)
    assert all(u in units and units[u][0] == "staging" for u in sd.USER_UNITS)
    text = "".join(units[u][1] for u in sd.USER_UNITS)
    for name in sd.SERVED_VARS[1:]:
        assert name in text, name                                                                  # every pin and the volume is read by a unit
    assert "%h/pgdt/staging/current.env" in text and sd.STAGE_DIR == "~/pgdt/staging" and sd.SERVED_FILE == "current.env"
    assert "%h/.config/pgdt/staging.sops.env" in text and sd.SECRETS_FILE == "~/.config/pgdt/staging.sops.env"
    assert "SOPS_AGE_KEY_FILE=%h/.config/sops/age/keys.txt" in text and sd.AGE_KEY == "~/.config/sops/age/keys.txt"
    assert '"$$PGDT_STG_BASEMAP_VOLUME":/srv/basemap:ro' in text and sd.basemap_volume(TAG1) == "pgdt-stg-basemap-" + TAG1
    assert text.count("docker run ") == text.count("docker run --pull never ") == 3
    assert sd.USER_PROBE == ("https://localhost:18443/api/v1/copy", "https://localhost:18443/")


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_a_bundle_another_account_may_read_is_refused_before_anything_is_loaded(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    b = make_bundle(tmp_path / "releases", TAG1)
    (b / "snapshot").chmod(0o755)
    with pytest.raises(sd.Stop, match="may be read by another account.*chmod -R go-rwx"):
        sd.user_deploy(b, stage, host, prober=lambda: (True, "ok"))
    assert not [c for c in host.calls if c[0] == "load"] and not host.secret_commands and host.restarts == 0
    private(b)
    assert sd.bundle_problems(b) == []


def test_the_bundle_check_reads_modes_on_posix_only(tmp_path):
    assert sd.bundle_problems(tmp_path, posix=False) == []


def test_a_failed_first_deploy_stops_the_units_and_show_says_so(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    with pytest.raises(sd.Stop, match="there was no release before it, so the staging units are stopped"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (False, "answered 502 502"))
    assert ("stop", sd.USER_UNITS) in host.calls and host.stops == 1 and host.restarts == 1
    shown = sd.user_show(stage, host)
    assert shown[0] == "served: nothing; the staging units were stopped, as there was no release before the one that failed"
    assert shown[1].startswith(f"last deploy: {TAG1} failed at ") and shown[1].endswith("answered 502 502")
    assert sd.served_entry(sd.read_log(stage / sd.DEPLOY_LOG)) is None


def test_a_failed_first_deploy_leaves_no_served_file_for_a_unit_to_start_from(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    with pytest.raises(sd.Stop, match="units are stopped"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (False, "URLError"))
    assert not (stage / sd.SERVED_FILE).exists()                                  # the units' EnvironmentFile=: none can start the unserved release
    assert (stage / sd.DEPLOY_LOG).is_file()
    ok = lambda: (True, "ok")  # noqa: E731
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=ok)
    assert served(stage)["PGDT_STG_TAG"] == TAG2                                  # the next deploy writes it again


def test_a_failed_later_deploy_keeps_the_served_file_of_the_release_before(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    with pytest.raises(sd.Stop, match="is served again"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=lambda: (False, "502"))
    assert served(stage)["PGDT_STG_TAG"] == TAG1


@pytest.mark.parametrize("profile,values", [(sd.STAGING, None), (sd.PRODUCTION, None)])
def test_a_volume_another_container_mounts_refuses_the_restore_before_any_load_server_starts(tmp_path, profile, values):
    host = production_host(tmp_path)
    vol = sd.pub_volume(TAG1, profile)
    host.vols.add(vol)
    host.mounted[vol] = ["pgdt_pub_prd"]
    with pytest.raises(sd.Stop, match=r"pgdt_pub_prd \(" + vol + r"\) still has the volume mounted"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), tmp_path / "stage", host, prober=lambda: (True, "ok"), profile=profile,
                       values=PRD_VALUES if profile is sd.PRODUCTION else None, reuse_volume=True)
    assert not host.secret_commands and host.restarts == 0 and not (tmp_path / "stage" / sd.SERVED_FILE).exists()
    assert ("docker", "ps", "--all", "--filter", f"volume={vol}", "--format", "{{.Names}}") in host.calls


def test_the_units_are_stopped_before_the_load_server_starts(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    host.vols.add("pgdt-stg-pub-" + TAG1)                                          # the volume of an earlier, failed deploy
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    order = [c for c in host.calls if c[0] in ("stop", "secrets")]
    assert order[:2] == [("stop", sd.USER_UNITS), ("secrets", "load-db")]
    assert sd.read_log(stage / sd.DEPLOY_LOG)[0]["volume_state"] == "reused"       # staging keeps reusing an existing volume


@pytest.mark.parametrize("fault", ["mounted", "restore"])
def test_units_stopped_for_a_reused_volume_serve_the_release_before_again_when_the_restore_cannot_go_on(tmp_path, fault):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    vol = "pgdt-stg-pub-" + TAG2
    host.vols.add(vol)                                                             # the volume of an earlier, failed deploy of TAG2
    if fault == "mounted":
        host.mounted[vol] = ["pgdt-stg-load-db"]
    else:
        host.restore_ok = False
    restarts = host.restarts
    with pytest.raises(sd.Stop, match="serve the release before it again"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=lambda: (True, "ok"))
    stopped = host.calls.index(("stop", sd.USER_UNITS))
    assert ("restart", sd.USER_UNITS) in host.calls[stopped:] and host.restarts == restarts + 1
    assert served(stage)["PGDT_STG_TAG"] == TAG1


def test_the_deploy_log_says_whether_the_volume_was_created(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)
    entry = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    assert entry["volume_state"] == "created" and sd.read_log(stage / sd.DEPLOY_LOG)[0]["volume_state"] == "created"
    assert host.stops == 0                                                         # nothing could mount a volume this run made


# ---- production on ESI (RUNBOOK, "Production on ESI"): the same commands under the production profile

PRD_ORIGIN = "https://members.example.test:8443"                     # a made-up host: the real origin is a host setting, never in the tree
PRD_VALUES = {"PGDT_PRD_ORIGIN": PRD_ORIGIN, "PGDT_PRD_HOST": "members.example.test", "PGDT_PRD_BIND": "192.0.2.10",
              "PGDT_PRD_TLS_CERT": "/home/prd/.config/pgdt/tls/site.crt",
              "PGDT_PRD_TLS_KEY": "/home/prd/.config/pgdt/tls/site.key"}      # a documentation address (RFC 5737), never a host's


def production_host(tmp):
    host = FakeUserHost(tmp)
    encrypted_secrets(pathlib.Path(host.secrets), names=sd.PRODUCTION.secret_names)
    pathlib.Path(host.secrets).chmod(0o600)
    return host


def test_staging_is_the_default_profile_and_keeps_todays_values():
    assert sd.PROFILES == {"staging": sd.STAGING, "production": sd.PRODUCTION}
    s = sd.STAGING
    assert (s.stage_dir, s.secrets, s.units, s.secret_names, s.served_vars) == (sd.STAGE_DIR, sd.SECRETS_FILE, sd.USER_UNITS, sd.SECRET_NAMES, sd.SERVED_VARS)
    assert (s.pub_volume_prefix, s.basemap_volume_prefix, s.load_network, s.load_db, s.probe_urls({})) == (
        "pgdt-stg-pub-", "pgdt-stg-basemap-", "pgdt-stg-load", "pgdt-stg-load-db", sd.USER_PROBE)
    assert s.host_values == () and s.name == sd.ENVIRONMENT == "staging"


def test_the_production_profile_is_its_own_in_every_name_and_probes_the_keycloak_path():
    p = sd.PRODUCTION
    assert p.stage_dir == "~/pgdt/production" and p.secrets == "~/.config/pgdt/production.sops.env"
    assert p.units == ("pgdt-prd-pubdb.service", "pgdt-prd-api.service", "pgdt-prd-web.service")
    assert (p.pub_volume_prefix, p.basemap_volume_prefix, p.load_network, p.load_db) == ("pgdt-prd-pub-", "pgdt-prd-basemap-", "pgdt-prd-load", "pgdt-prd-load-db")
    assert p.origin == ""                                                                            # the host's, never written here
    assert p.probe_urls(PRD_VALUES) == (PRD_ORIGIN + sd.promote.API_PROBE_PATH, PRD_ORIGIN + sd.promote.PROBE_PATHS[1], PRD_ORIGIN + "/")
    assert "/auth/realms/pgdt" in sd.promote.PROBE_PATHS[1]                                            # the Keycloak sign-in page
    assert set(sd.SECRET_NAMES) < set(p.secret_names) and {"KEYCLOAK_DB_PASSWORD", "KEYCLOAK_ADMIN", "KEYCLOAK_ADMIN_PASSWORD"} <= set(p.secret_names)
    assert [h[1] for h in p.host_values] == ["PGDT_MEMBERS_SITE_ORIGIN", "PGDT_MEMBERS_SITE_ORIGIN", "PGDT_MEMBERS_SITE_ADDRESS",
                                             "PGDT_MEMBERS_SITE_CERT", "PGDT_MEMBERS_SITE_KEY"]
    template = (ROOT / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert all(re.search(rf"^{name}=", template, re.M) for _, name, _ in p.host_values)               # host settings, listed with their meaning
    for a, b in ((sd.STAGING, p),):
        assert not set(a.units) & set(b.units) and a.stage_dir != b.stage_dir and a.secrets != b.secrets and a.load_db != b.load_db


def test_the_production_profile_names_the_units_of_prd_host_services_and_never_a_keycloak_unit():
    ht = sd.load("host_tasks_for_prd_test", ROOT / "governance" / "host_tasks.py")
    units = ht.user_host_units(ht.load(ht.DECLARED), "prd")
    p = sd.PRODUCTION
    assert all(u in units and units[u][0] == "production" for u in p.units)
    text = "".join(units[u][1] for u in p.units)
    for name in p.served_vars[1:]:
        assert name in text, name                                                                    # every pin, volume, bind and path is read
    assert "%h/pgdt/production/current.env" in text and "%h/.config/pgdt/production.sops.env" in text
    assert not [u for u in p.units if "keycloak" in u or "kcdb" in u]
    keycloak = [u for u, (entry, _) in units.items() if entry == "Keycloak"]
    assert keycloak == ["pgdt-prd-kcdb.service", "pgdt-prd-keycloak.service"]
    for box, unit in zip(p.containers, ("pgdt-prd-api.service", "pgdt-prd-web.service"), strict=True):   # what `audit` inspects
        assert f"--name {box} " in units[unit][1], unit
    assert 'PGDT_ISSUER="$$PGDT_PRD_ORIGIN"/auth/realms/pgdt ' in units["pgdt-prd-api.service"][1]
    assert 'KC_HOSTNAME="$$PGDT_PRD_ORIGIN"/auth ' in units["pgdt-prd-keycloak.service"][1]


def test_a_production_deploy_serves_its_own_names_restarts_its_three_units_and_keeps_keycloak_out_of_the_restore(tmp_path):
    stage, host = tmp_path / "stage", production_host(tmp_path)
    b1 = make_bundle(tmp_path / "releases", TAG1)
    entry = sd.user_deploy(b1, stage, host, prober=lambda: (True, "answered 200 200 200"), profile=sd.PRODUCTION, values=PRD_VALUES)
    assert served(stage) == {"PGDT_PRD_TAG": TAG1, "PGDT_API_IMAGE": "pgdt-api@" + digest_of("pgdt-api" + TAG1),
                             "PGDT_WEB_IMAGE": "pgdt-web@" + digest_of("pgdt-web" + TAG1), "PGDT_PUBDB_IMAGE": "pgdt-pubdb@" + digest_of("pgdt-pubdb" + TAG1),
                             "PGDT_PRD_PUB_VOLUME": "pgdt-prd-pub-" + TAG1, "PGDT_PRD_BASEMAP_VOLUME": "pgdt-prd-basemap-" + TAG1, **PRD_VALUES}
    assert list(served(stage)) == list(sd.PRODUCTION.served_vars)
    assert [c for c in host.calls if c[0] in ("restart", "stop")] == [("restart", sd.PRODUCTION.units)]
    assert host.vols == {"pgdt-prd-pub-" + TAG1, "pgdt-prd-basemap-" + TAG1}
    assert ("docker", "stop", "--time", "60", "pgdt-prd-load-db") in host.calls
    assert any(c[:2] == ("docker", "volume") and "pgdt.production.tag=" + TAG1 in c for c in host.calls)
    restore = [c for c in host.secret_commands if "pub-restore.sh" in c]
    assert restore and not [c for c in host.secret_commands if "KEYCLOAK" in c]                       # the restore gets the four pub passwords only
    assert all("--network pgdt-prd-load " in c for c in host.secret_commands)
    assert entry["volume"] == "pgdt-prd-pub-" + TAG1 and "PGDT_PRD_BIND" not in entry                  # the host's values are never logged
    second = sd.user_deploy(make_bundle(tmp_path / "releases", TAG2, commit=B), stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION,
                            values=PRD_VALUES)
    moved = dict(PRD_VALUES, PGDT_PRD_BIND="192.0.2.11")
    back = sd.user_rollback(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=moved)
    assert back["tag"] == TAG1 and second["previous"] == entry["id"] and served(stage)["PGDT_PRD_BIND"] == "192.0.2.11"   # read again, never from the log
    shown = sd.user_show(stage, host, sd.PRODUCTION)
    assert shown[-1].startswith("other production volumes (neither served nor the rollback target): ")



def test_production_refuses_a_reused_volume_without_the_flag_and_accepts_it_with_the_flag(tmp_path):
    stage, host = tmp_path / "stage", production_host(tmp_path)
    host.vols.add("pgdt-prd-pub-" + TAG1)                                          # left by a failed first deploy
    b = make_bundle(tmp_path / "releases", TAG1)
    with pytest.raises(sd.Stop, match="already exists and is not the one served.*--reuse-volume"):
        sd.user_deploy(b, stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES)
    assert not host.secret_commands and host.stops == 0 and host.restarts == 0     # refused before anything was touched
    entry = sd.user_deploy(b, stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES, reuse_volume=True)
    assert entry["volume_state"] == "reused" and host.stops == 1 and ("stop", sd.PRODUCTION.units) in host.calls


def test_the_bundle_command_takes_reuse_volume(monkeypatch):
    seen = {}
    monkeypatch.setattr(sd, "UserHost", lambda **kw: object())
    monkeypatch.setattr(sd, "user_deploy", lambda *a, **kw: seen.update(kw))
    assert sd.main(["bundle", "--dir", "/x", "--environment", "production", "--reuse-volume"]) == 0 and seen["reuse_volume"] is True
    assert sd.main(["bundle", "--dir", "/x"]) == 0 and seen["reuse_volume"] is False


def test_the_production_probe_connects_to_the_bind_address_with_the_origins_host_name_and_staging_as_before(tmp_path, monkeypatch):
    """The host's own name may resolve to another interface (/etc/hosts): the probe reaches the listener on PGDT_PRD_BIND, as curl --resolve does."""
    seen = []

    def probe_urls(urls, timeout, user_agent, fetch=None, connect=None):
        seen.append((urls, connect))
        return True, "answered 200 200 200"
    monkeypatch.setattr(sd.probes, "probe_urls", probe_urls)
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), tmp_path / "prd", production_host(tmp_path), profile=sd.PRODUCTION, values=PRD_VALUES)
    assert seen == [(sd.PRODUCTION.probe_urls(PRD_VALUES), {"members.example.test": "192.0.2.10"})]
    assert sd.STAGING.probe_connect({}) is None
    seen.clear()
    (tmp_path / "stg-host").mkdir()
    sd.user_deploy(make_bundle(tmp_path / "releases-stg", TAG1), tmp_path / "stg", FakeUserHost(tmp_path / "stg-host"))
    assert seen == [(sd.USER_PROBE, None)]

def test_a_production_secrets_file_without_the_keycloak_names_is_refused_before_anything_is_loaded(tmp_path):
    stage, host = tmp_path / "stage", FakeUserHost(tmp_path)                                           # staging's four names only
    with pytest.raises(sd.Stop, match="names no KEYCLOAK_DB_PASSWORD"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES)
    assert not [c for c in host.calls if c[0] == "load"] and host.restarts == 0 and not (stage / sd.SERVED_FILE).exists()


def test_the_production_host_values_are_read_from_the_host_env_file_and_each_checked(tmp_path):
    cert, key = tmp_path / "site.crt", tmp_path / "site.key"
    cert.write_bytes(b"")                                                                             # stand-ins: never a real certificate or key
    key.write_bytes(b"")
    key.chmod(0o600)
    good = {"PGDT_MEMBERS_SITE_ORIGIN": PRD_ORIGIN, "PGDT_MEMBERS_SITE_ADDRESS": "192.0.2.10", "PGDT_MEMBERS_SITE_CERT": str(cert),
            "PGDT_MEMBERS_SITE_KEY": str(key)}
    environ = {"PGDT_HOST_ENV": str(tmp_path / "absent_host.env")}
    assert sd.host_served(sd.PRODUCTION, setting=good.get, environ=environ, posix=False) == {
        "PGDT_PRD_ORIGIN": PRD_ORIGIN, "PGDT_PRD_HOST": "members.example.test", "PGDT_PRD_BIND": "192.0.2.10", "PGDT_PRD_TLS_CERT": str(cert),
        "PGDT_PRD_TLS_KEY": str(key)}
    assert sd.host_served(sd.STAGING, setting=lambda name: pytest.fail(name)) == {}                   # staging reads nothing from the host
    with pytest.raises(sd.Stop) as e:
        sd.host_served(sd.PRODUCTION, setting={}.get, environ=environ, posix=False)
    assert str(e.value).count("the host setting PGDT_MEMBERS_SITE_ORIGIN is not set") == 1             # the origin named once, though read twice
    for name in ("PGDT_MEMBERS_SITE_CERT", "PGDT_MEMBERS_SITE_KEY"):                                   # one file without the other is refused
        with pytest.raises(sd.Stop, match=rf"the host setting {name} is not set .*set together \(the public mode\) or not at all"):
            sd.host_served(sd.PRODUCTION, setting=dict(good, **{name: ""}).get, environ=environ, posix=False)
    for bad in ("http://members.example.test:8443", "https://members.example.test", "https://members.example.test:443",
                "https://members.example.test:8443/", "https://members example.test:8443"):
        with pytest.raises(sd.Stop, match="is not the members' site origin https://<host>:8443"):
            sd.host_served(sd.PRODUCTION, setting=dict(good, PGDT_MEMBERS_SITE_ORIGIN=bad).get, environ=environ, posix=False)
    for bad, why in (("127.0.0.1", "refused by conf/gateway/preflight.py"), ("0.0.0.0", "refused"), ("100.64.0.5", "refused"), ("site", "refused")):
        with pytest.raises(sd.Stop, match=why):
            sd.host_served(sd.PRODUCTION, setting=dict(good, PGDT_MEMBERS_SITE_ADDRESS=bad).get, environ=environ, posix=False)
    with pytest.raises(sd.Stop, match="PGDT_MEMBERS_SITE_CERT names .* which is not a file here"):
        sd.host_served(sd.PRODUCTION, setting=dict(good, PGDT_MEMBERS_SITE_CERT=str(tmp_path / "none.crt")).get, environ=environ, posix=False)
    with pytest.raises(sd.Stop, match="PGDT_MEMBERS_SITE_KEY is not an absolute path"):
        sd.host_served(sd.PRODUCTION, setting=dict(good, PGDT_MEMBERS_SITE_KEY="site.key").get, environ=environ, posix=False)
    if os.name == "posix":
        key.chmod(0o640)
        with pytest.raises(sd.Stop, match="a key another account may read: chmod 600"):
            sd.host_served(sd.PRODUCTION, setting=good.get, environ=environ)


LOOPBACK_ORIGIN = "https://localhost:8443"
LOOPBACK_VALUES = {"PGDT_PRD_ORIGIN": LOOPBACK_ORIGIN, "PGDT_PRD_HOST": "localhost", "PGDT_PRD_BIND": "127.0.0.1", "PGDT_PRD_TLS_CERT": "",
                   "PGDT_PRD_TLS_KEY": ""}


def test_with_no_certificate_production_serves_the_loopback_with_caddys_internal_ca_and_refuses_anything_else(tmp_path):
    """#468: until the UPKI certificate, the certificate's absence is the switch: the bind 127.0.0.1, the origin https://localhost:8443 (an
    internal certificate is made for a name), the two paths served empty. An address, a non-localhost origin or half a certificate is refused."""
    environ = {"PGDT_HOST_ENV": str(tmp_path / "absent_host.env")}
    for address in (None, "", "127.0.0.1"):
        setting = {"PGDT_MEMBERS_SITE_ORIGIN": LOOPBACK_ORIGIN, "PGDT_MEMBERS_SITE_ADDRESS": address}.get
        assert sd.host_served(sd.PRODUCTION, setting=setting, environ=environ, posix=False) == LOOPBACK_VALUES
    assert sd.PRODUCTION.probe_connect(LOOPBACK_VALUES) == {"localhost": "127.0.0.1"}
    assert sd.PRODUCTION.probe_urls(LOOPBACK_VALUES)[0] == LOOPBACK_ORIGIN + sd.promote.API_PROBE_PATH
    with pytest.raises(sd.Stop, match=r"PGDT_MEMBERS_SITE_ADDRESS='192.0.2.10' with no certificate is refused"):
        sd.host_served(sd.PRODUCTION, setting={"PGDT_MEMBERS_SITE_ORIGIN": LOOPBACK_ORIGIN, "PGDT_MEMBERS_SITE_ADDRESS": "192.0.2.10"}.get,
                       environ=environ, posix=False)
    with pytest.raises(sd.Stop, match=r"with no certificate is refused: the loopback mode's origin is https://localhost:8443"):
        sd.host_served(sd.PRODUCTION, setting={"PGDT_MEMBERS_SITE_ORIGIN": PRD_ORIGIN}.get, environ=environ, posix=False)
    cert = tmp_path / "site.crt"
    cert.write_bytes(b"")
    with pytest.raises(sd.Stop, match="PGDT_MEMBERS_SITE_KEY is not set"):
        sd.host_served(sd.PRODUCTION, setting={"PGDT_MEMBERS_SITE_ORIGIN": LOOPBACK_ORIGIN, "PGDT_MEMBERS_SITE_CERT": str(cert)}.get,
                       environ=environ, posix=False)
    with pytest.raises(sd.Stop, match="PGDT_MEMBERS_SITE_CERT is not set"):
        sd.host_served(sd.PRODUCTION, setting={"PGDT_MEMBERS_SITE_ORIGIN": LOOPBACK_ORIGIN, "PGDT_MEMBERS_SITE_KEY": str(cert)}.get,
                       environ=environ, posix=False)


def test_the_served_file_takes_empty_certificate_paths_only_on_the_loopback(tmp_path):
    entry = {"tag": TAG1, "images": {n: f"{n}@{digest_of(n)}" for n in sd.OWN}, "volume": "pgdt-prd-pub-x", "basemap": "pgdt-prd-basemap-x"}
    text = sd.served_text(entry, sd.PRODUCTION, LOOPBACK_VALUES)
    assert "PGDT_PRD_TLS_CERT=\n" in text and "PGDT_PRD_TLS_KEY=\n" in text and "PGDT_PRD_BIND=127.0.0.1\n" in text
    for name in ("PGDT_PRD_TLS_CERT", "PGDT_PRD_TLS_KEY"):
        with pytest.raises(sd.Stop, match="not a plain value"):
            sd.served_text(entry, sd.PRODUCTION, dict(PRD_VALUES, **{name: ""}))                         # an empty path beside a public bind
    stage = tmp_path / "stage"
    sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, production_host(tmp_path), prober=lambda: (True, "ok"), profile=sd.PRODUCTION,
                   values=LOOPBACK_VALUES)
    assert {k: served(stage)[k] for k in LOOPBACK_VALUES} == LOOPBACK_VALUES


def test_a_production_deploy_with_a_missing_host_value_changes_nothing(tmp_path, monkeypatch):
    stage, host = tmp_path / "stage", production_host(tmp_path)
    monkeypatch.setattr(sd, "host_served", lambda profile: (_ for _ in ()).throw(sd.Stop("the host setting PGDT_MEMBERS_SITE_CERT is not set")))
    with pytest.raises(sd.Stop, match="PGDT_MEMBERS_SITE_CERT is not set"):
        sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION)
    assert not [c for c in host.calls if c[0] == "load"] and host.restarts == 0 and not host.secret_commands and not host.vols


def test_the_served_file_takes_a_path_only_where_the_profile_reads_one():
    entry = {"tag": TAG1, "images": {n: f"{n}@{digest_of(n)}" for n in sd.OWN}, "volume": "pgdt-prd-pub-x", "basemap": "pgdt-prd-basemap-x"}
    assert sd.served_text(entry, sd.PRODUCTION, PRD_VALUES).splitlines()[1:] == [f"{k}={v}" for k, v in sd.served_values(entry, sd.PRODUCTION, PRD_VALUES).items()]
    for name, value in (("PGDT_PRD_TLS_CERT", "/a b"), ("PGDT_PRD_TLS_KEY", "relative/site.key"), ("PGDT_PRD_BIND", "/192.0.2.10"),
                        ("PGDT_PRD_TLS_CERT", "/x;rm -rf ~")):
        with pytest.raises(sd.Stop, match="not a plain value"):
            sd.served_text(entry, sd.PRODUCTION, dict(PRD_VALUES, **{name: value}))
    with pytest.raises(sd.Stop, match="would have no PGDT_PRD_BIND"):
        sd.served_text(entry, sd.PRODUCTION, {k: v for k, v in PRD_VALUES.items() if k != "PGDT_PRD_BIND"})
    with pytest.raises(sd.Stop, match="not a plain value"):
        sd.served_text(dict(entry, volume="/var/lib/x"))                                              # staging takes no path at all


def test_the_environment_selector_defaults_to_staging_and_takes_production(tmp_path, capsys):
    assert sd.main(["show", "--stage-dir", str(tmp_path / "s")]) == 0
    assert sd.main(["show", "--environment", "production", "--stage-dir", str(tmp_path / "p")]) == 0
    assert capsys.readouterr().out.splitlines() == ["served: nothing yet", "served: nothing yet"]
    with pytest.raises(SystemExit):
        sd.main(["show", "--environment", "members"])


# ---- `images`: the API and web images from GHCR by digest, provenance verified first (#497, slice 3) ------------------------------------------------------------------

GHCR_API = "ghcr.io/zetrach-solution/pgdt-api@" + digest_of("ghcr api")
GHCR_WEB = "ghcr.io/zetrach-solution/pgdt-web@" + digest_of("ghcr web")


class FakeRegistryHost(FakeUserHost):
    """FakeUserHost with the verifier and the registry, as Docker records a pull by digest: the image's Id is its config digest, which never equals
    the manifest digest; the manifest digest lands in RepoDigests. `unverified` digests fail the verifier; `pulled_as` overrides what a pull records."""

    def __init__(self, tmp, unverified=()):
        super().__init__(tmp)
        self.unverified = set(unverified)
        self.repo = {}                                                     # ref -> its RepoDigests after a pull
        self.pulled_as = None
        self.gh = "gh"                                                     # UserHost's resolved verifier; None: no gh on the host
        self.containers = {}                                               # container name -> (running, image Id), as `docker inspect` says

    def container_image(self, name):
        return self.containers.get(name)

    def verify(self, ref):
        self.calls.append(("verify", ref))
        return (ref not in self.unverified), "verified" if ref not in self.unverified else "no attestation found"

    def pull(self, ref):
        self.calls.append(("pull", ref))
        self.images.add(digest_of("config of " + ref))                     # the Id: the config digest, not the one in the reference
        self.repo[ref] = [self.pulled_as or ref]
        return True

    def image_id(self, ref):
        return digest_of("config of " + ref) if ref in self.repo else super().image_id(ref)

    def repo_digests(self, ref):
        return self.repo.get(ref, [])


def served_bundle(tmp_path):
    stage, host = tmp_path / "stage", FakeRegistryHost(tmp_path)
    first = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"))
    return stage, host, first


def test_images_swaps_the_api_and_web_pins_by_digest_and_keeps_the_served_database(tmp_path):
    stage, host, first = served_bundle(tmp_path)
    entry = sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    assert served(stage) == dict(sd.served_values(first), PGDT_STG_TAG=entry["tag"], PGDT_API_IMAGE=GHCR_API, PGDT_WEB_IMAGE=GHCR_WEB)
    assert entry["action"] == "images" and entry["outcome"] == "served" and entry["previous"] == first["id"] and entry["replaced"] == TAG1
    steps = [c[0] for c in host.calls if c[0] in ("verify", "pull", "restart")]
    assert steps[-5:] == ["verify", "verify", "pull", "pull", "restart"]
    assert sd.verify_command(GHCR_API) == ["gh", "attestation", "verify", "oci://" + GHCR_API, "--repo", "Zetrach-Solution/power-demand-digital-twin",
                                           "--signer-workflow", "Zetrach-Solution/power-demand-digital-twin/.github/workflows/build_images.yml",
                                           "--source-ref", "refs/heads/main"]                 # another workflow's or branch's attestation is refused (#1414)
    back = sd.user_rollback(stage, host, prober=lambda: (True, "ok"))                     # a rollback goes back to the bundle's own pins
    assert back["tag"] == TAG1 and served(stage) == sd.served_values(first)


@pytest.mark.parametrize("api", ["ghcr.io/zetrach-solution/pgdt-api:latest", "ghcr.io/zetrach-solution/pgdt-api:" + "a" * 64,
                                 "docker.io/x/pgdt-api@" + digest_of("x"), ""])
def test_images_refuses_a_reference_without_a_digest_before_anything(tmp_path, api):
    stage, host, first = served_bundle(tmp_path)
    calls = len(host.calls)
    with pytest.raises(sd.Stop, match="pinned by @sha256"):
        sd.user_images(stage, host, api, GHCR_WEB, prober=lambda: (True, "ok"))
    assert host.calls[calls:] == [] and served(stage) == sd.served_values(first)


def test_images_refuses_a_failed_verification_before_any_pull(tmp_path):
    stage, host, first = served_bundle(tmp_path)
    host.unverified = {GHCR_WEB}
    restarts = host.restarts
    with pytest.raises(sd.Stop, match="does not verify.*nothing was pulled; no attestation found"):
        sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    assert not [c for c in host.calls if c[0] == "pull"] and host.restarts == restarts and served(stage) == sd.served_values(first)
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    assert [(e["action"], e["outcome"]) for e in log] == [("deploy", "served"), ("images", "refused")]           # one line: the audit trail
    assert GHCR_WEB in log[-1]["detail"] and log[-1]["refs"] == {"pgdt-api": GHCR_API, "pgdt-web": GHCR_WEB} and "release" not in log[-1]


def test_a_refusal_changes_neither_the_served_file_nor_the_served_entry_nor_the_rollback_and_show_names_it(tmp_path):
    stage, host, first = served_bundle(tmp_path)
    second = sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    before, log = (stage / sd.SERVED_FILE).read_bytes(), sd.read_log(stage / sd.DEPLOY_LOG)
    newer = "ghcr.io/zetrach-solution/pgdt-api@" + digest_of("ghcr api, unattested")
    host.unverified = {newer}
    with pytest.raises(sd.Stop, match="does not verify"):
        sd.user_images(stage, host, newer, GHCR_WEB, prober=lambda: (True, "ok"))
    after = sd.read_log(stage / sd.DEPLOY_LOG)
    assert (stage / sd.SERVED_FILE).read_bytes() == before and len(after) == len(log) + 1 and after[-1]["outcome"] == "refused"
    assert sd.served_entry(after) == sd.served_entry(log) == second and sd.rollback_target(after) == sd.rollback_target(log)
    assert sd.tagged(after) == sd.tagged(log)
    shown = sd.user_show(stage, host)
    assert shown[0].startswith(f"served: {second['tag']}") and f"last refusal: {after[-1]['at']}: the build provenance of {newer}" in shown[1]
    sd.user_rollback(stage, host, prober=lambda: (True, "ok"))                            # a refusal older than the served entry is not shown
    assert not [x for x in sd.user_show(stage, host) if x.startswith("last refusal")]


def test_with_no_verifier_images_is_refused_before_the_records_a_verify_or_a_pull_and_logged(tmp_path, monkeypatch):
    stage, host, first = served_production(tmp_path, monkeypatch)
    host.gh, records, calls, before = None, FakeRecords(prd_record(5)), len(host.calls), (stage / sd.SERVED_FILE).read_bytes()
    with pytest.raises(sd.Stop, match="^no gh at ~/.local/bin/gh or on PATH: run orchestration/host/install_user_env.sh --role prd$"):
        sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release=REL, gh=records)
    assert records.reads == 0 and host.calls[calls:] == [] and (stage / sd.SERVED_FILE).read_bytes() == before
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    assert [e["outcome"] for e in log] == ["served", "refused"] and sd.served_entry(log) == first
    assert {k: v for k, v in log[-1].items() if k != "at"} == {"action": "images", "outcome": "refused", "release": REL,
                                                               "detail": "no gh at ~/.local/bin/gh or on PATH: run orchestration/host/install_user_env.sh --role prd"}


def test_main_with_no_gh_on_the_host_prints_the_stop_line_and_exits_1_with_no_traceback(tmp_path, monkeypatch, capsys):
    stage, _, first = served_production(tmp_path, monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))                                   # no ~/.local/bin/gh
    monkeypatch.setattr(sd.shutil, "which", lambda name: None)                             # and none on PATH
    before = (stage / sd.SERVED_FILE).read_bytes()
    assert sd.main(["images", "--environment", "production", "--release", REL, "--stage-dir", str(stage)]) == 1
    assert capsys.readouterr().err == "[production] STOP: no gh at ~/.local/bin/gh or on PATH: run orchestration/host/install_user_env.sh --role prd\n"
    assert [e["outcome"] for e in sd.read_log(stage / sd.DEPLOY_LOG)] == ["served", "refused"] and (stage / sd.SERVED_FILE).read_bytes() == before


def test_the_verifier_is_the_resolved_gh_first_and_none_when_there_is_none(tmp_path, monkeypatch):
    gh = tmp_path / "gh"
    gh.write_text("", encoding="utf-8")
    host = sd.UserHost(docker=tmp_path / "no docker", gh=gh, run=lambda argv, env=None: Done(0))
    assert host.gh == str(gh) and sd.verify_command(GHCR_API, host.gh)[:4] == [str(gh), "attestation", "verify", "oci://" + GHCR_API]
    monkeypatch.setattr(sd.shutil, "which", lambda name: "/usr/bin/gh" if name == "gh" else None)
    assert sd.UserHost(docker=tmp_path / "no docker", gh=tmp_path / "none").gh == "/usr/bin/gh"           # else gh on PATH
    monkeypatch.setattr(sd.shutil, "which", lambda name: None)
    assert sd.UserHost(docker=tmp_path / "no docker", gh=tmp_path / "none").gh is None                    # else none: `images` stops


REL = "grid-0.8.0"
ENGINE = "ghcr.io/zetrach-solution/pgdt-substation-load@" + digest_of("ghcr engine")


def prd_record(id_, ref=REL, state="success", ghcr=(GHCR_API, GHCR_WEB), created="2026-12-20T00:00:00Z", task="promote"):
    """A production record as conf/deploy/promote.py writes it (deployment_body) and GitHub returns it with its statuses; `ghcr` None: a record without it."""
    payload = {"tag": ref, "sha": B, "run_url": f"https://github.com/o/r/actions/runs/{id_}00"}
    if ghcr:
        payload["ghcr"] = {"api": ghcr[0], "web": ghcr[1], "engine": ENGINE}
    states = [{"id": 1, "state": "in_progress", "created_at": created}] + ([{"id": 2, "state": state, "created_at": created}] if state != "pending" else [])
    return {"id": id_, "ref": ref, "sha": B, "task": task, "environment": "production", "created_at": created, "payload": payload, "statuses": states}


class FakeRecords:
    """promote.GitHub as release_refs reads it: the production records (task promote or rollback), each with its statuses."""

    def __init__(self, *records):
        self.records, self.reads = list(records), 0

    def deployments(self):
        self.reads += 1
        return self.records


def served_production(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "host_served", lambda profile: PRD_VALUES)
    stage, host = tmp_path / "prd", FakeRegistryHost(tmp_path)
    encrypted_secrets(pathlib.Path(host.secrets), names=sd.PRODUCTION.secret_names)
    pathlib.Path(host.secrets).chmod(0o600)
    first = sd.user_deploy(make_bundle(tmp_path / "releases", TAG1), stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES)
    return stage, host, first


def test_images_in_production_runs_the_verifier_and_refuses_a_digest_it_rejects_before_any_pull(tmp_path, monkeypatch):
    stage, host, first = served_production(tmp_path, monkeypatch)
    seen = []

    def gh(argv, env=None):                                           # as gh answers for a digest another workflow or ref signed
        seen.append(argv)
        return Done(1, "", "verifying with the signer workflow: no matching attestation")
    (tmp_path / "gh").write_text("", encoding="utf-8")
    real = sd.UserHost(docker=tmp_path / "no docker", run=gh, gh=tmp_path / "gh")
    host.verify = real.verify
    with pytest.raises(sd.Stop, match="does not verify.*nothing was pulled; verifying with the signer workflow"):
        sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release=REL, gh=FakeRecords(prd_record(5)))
    assert seen == [sd.verify_command(GHCR_API, str(tmp_path / "gh"))] and not [c for c in host.calls if c[0] == "pull"]
    assert sd.read_log(stage / sd.DEPLOY_LOG)[-1]["release"] == REL and sd.read_log(stage / sd.DEPLOY_LOG)[-1]["outcome"] == "refused"
    assert served(stage) == sd.served_values(first, sd.PRODUCTION, PRD_VALUES)


def test_production_images_serves_only_the_two_references_of_the_tags_newest_record(tmp_path, monkeypatch, capsys):
    stage, host, first = served_production(tmp_path, monkeypatch)
    records = FakeRecords(prd_record(4, "grid-0.7.9", created="2026-12-19T00:00:00Z", ghcr=(GHCR_WEB, GHCR_API)), prd_record(5, state="pending"),
                          prd_record(6, "data-platform-0.3.0", created="2026-12-21T00:00:00Z", ghcr=None))       # another product's newer record does not count
    entry = sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release=REL, gh=records)
    assert [c[1] for c in host.calls if c[0] in ("verify", "pull")] == [GHCR_API, GHCR_WEB, GHCR_API, GHCR_WEB]
    assert [c[0] for c in host.calls if c[0] in ("verify", "pull", "restart")][-5:] == ["verify", "verify", "pull", "pull", "restart"]
    assert (entry["release"], entry["commit"], entry["deployment"], entry["run_id"], entry["outcome"]) == (REL, B, 5, "500", "served")
    assert served(stage)["PGDT_API_IMAGE"] == GHCR_API and served(stage)["PGDT_WEB_IMAGE"] == GHCR_WEB and records.reads == 1
    assert sd.user_show(stage, host, sd.PRODUCTION)[0].startswith(f"served: {entry['tag']} of release {REL} ({B[:10]}, run 500), images at ")


@pytest.mark.parametrize("records,why", [
    ((prd_record(5), prd_record(6, "grid-0.8.1", created="2026-12-21T00:00:00Z")), "grid-0.8.0 is not the newest grid production record \\(grid-0.8.1\\)"),
    ((prd_record(5, state="failure"),), "record 5 of grid-0.8.0 ended in failure"),
    ((prd_record(5, ghcr=None),), "record 5 of grid-0.8.0 carries no GHCR references"),
    ((prd_record(5, ghcr=("ghcr.io/zetrach-solution/pgdt-api:latest", GHCR_WEB)),), "names its GHCR references as"),
    ((), "not the newest grid production record \\(there is none\\)"),
])
def test_production_images_refuses_any_other_record_before_any_verify_or_pull(tmp_path, monkeypatch, records, why):
    stage, host, first = served_production(tmp_path, monkeypatch)
    calls = len(host.calls)
    with pytest.raises(sd.Stop, match=why):
        sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release=REL, gh=FakeRecords(*records))
    assert host.calls[calls:] == [] and served(stage) == sd.served_values(first, sd.PRODUCTION, PRD_VALUES)
    last = sd.read_log(stage / sd.DEPLOY_LOG)[-1]                                          # a refused record is logged as `refused`
    assert (last["action"], last["outcome"], last["release"]) == ("images", "refused", REL) and re.search(why, last["detail"]) and "refs" not in last


@pytest.mark.parametrize("profile,kw", [(sd.PRODUCTION, {"api": GHCR_API, "web": GHCR_WEB}), (sd.PRODUCTION, {}),
                                        (sd.PRODUCTION, {"api": GHCR_API, "release": REL}), (sd.STAGING, {"release": REL})])
def test_production_takes_release_alone_and_staging_never_takes_it(tmp_path, profile, kw):
    host, records = FakeRegistryHost(tmp_path), FakeRecords(prd_record(5))
    with pytest.raises(sd.Stop, match="production takes --release TAG alone"):
        sd.user_images(tmp_path / "stage", host, prober=lambda: (True, "ok"), profile=profile, gh=records, **kw)
    assert host.calls == [] and records.reads == 0


def test_the_images_command_takes_the_environment(monkeypatch):
    seen = {}
    monkeypatch.setattr(sd, "UserHost", lambda **kw: seen.update(host=kw))
    monkeypatch.setattr(sd, "user_images", lambda stage, host, api, web, profile, release: seen.update(stage=stage, profile=profile, api=api, release=release))
    assert sd.main(["images", "--release", REL, "--environment", "production"]) == 0
    assert seen["profile"] is sd.PRODUCTION and seen["host"]["secrets"] == sd.PRODUCTION.secrets and seen["stage"] == sd.expand(sd.PRODUCTION.stage_dir)
    assert (seen["release"], seen["api"]) == (REL, None)
    assert sd.main(["images", "--api", GHCR_API, "--web", GHCR_WEB]) == 0 and seen["profile"] is sd.STAGING and seen["release"] is None


def test_images_with_a_failed_probe_serves_the_previous_pins_again(tmp_path):
    stage, host, first = served_bundle(tmp_path)
    with pytest.raises(sd.Stop, match=r"images of img-[0-9a-f]{12} failed: /healthz answered 200 with an empty body; " + TAG1 + " is served again"):
        sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (False, "/healthz answered 200 with an empty body"))
    assert served(stage) == sd.served_values(first)
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    assert [(e["action"], e["outcome"]) for e in log] == [("deploy", "served"), ("images", "failed")] and sd.served_entry(log)["tag"] == TAG1


def test_images_with_nothing_served_or_the_same_digests_is_refused(tmp_path):
    with pytest.raises(sd.Stop, match="`bundle` serves a release first"):
        sd.user_images(tmp_path / "empty", FakeRegistryHost(tmp_path), GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    stage, host, _ = served_bundle(tmp_path)
    sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    with pytest.raises(sd.Stop, match="already served"):
        sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))


def test_a_pull_is_matched_by_its_repo_digest_when_the_image_id_differs(tmp_path):
    """Docker's `image inspect` after `docker pull ghcr.io/...@sha256:<manifest>`: Id is the config digest, RepoDigests holds the manifest digest."""
    config = digest_of("the image config")
    manifest = GHCR_API.split("@", 1)[1]
    payload = {"{{.Id}}": config + "\n",
               "{{json .RepoDigests}}": json.dumps(["ghcr.io/zetrach-solution/pgdt-api@" + digest_of("an older push"),
                                                     "ghcr.io/zetrach-solution/pgdt-api@" + manifest]) + "\n"}
    seen = []

    def run(argv, env=None):
        seen.append(argv)
        return Done(0, payload[argv[argv.index("--format") + 1]]) if argv[1:3] == ["image", "inspect"] else Done(1)

    host = sd.UserHost(docker=tmp_path / "no docker", run=run)
    assert host.image_id(GHCR_API) == config != manifest
    assert host.repo_digests(GHCR_API) == json.loads(payload["{{json .RepoDigests}}"])
    assert seen[-1] == ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", GHCR_API]
    assert sd.pulled_by_digest(GHCR_API, host.repo_digests(GHCR_API))
    assert not sd.pulled_by_digest(GHCR_API, ["ghcr.io/zetrach-solution/pgdt-api@" + digest_of("an older push")])
    assert not sd.pulled_by_digest(GHCR_API, [])
    payload["{{json .RepoDigests}}"] = "null\n"                                                # a locally built image has none
    assert host.repo_digests(GHCR_API) == []
    assert sd.UserHost(docker=tmp_path / "no docker", run=lambda argv, env=None: Done(1, "", "No such image")).repo_digests(GHCR_API) == []


def test_a_rollback_to_an_images_entry_finds_its_pulls_by_repo_digest(tmp_path):
    stage, host, _ = served_bundle(tmp_path)
    first = sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    newer = "ghcr.io/zetrach-solution/pgdt-api@" + digest_of("ghcr api, a later build")
    sd.user_images(stage, host, newer, GHCR_WEB, prober=lambda: (True, "ok"))
    assert host.image_id(GHCR_API) != GHCR_API.split("@", 1)[1]                          # the Id would refuse it; RepoDigests finds it
    back = sd.user_rollback(stage, host, prober=lambda: (True, "ok"))
    assert back["tag"] == first["tag"] and served(stage)["PGDT_API_IMAGE"] == GHCR_API
    host.repo.pop(GHCR_API)                                                                # a pull that is gone is still refused
    sd.user_images(stage, host, newer, GHCR_WEB, prober=lambda: (True, "ok"))
    with pytest.raises(sd.Stop, match="no longer in the local image store"):
        sd.user_rollback(stage, host, prober=lambda: (True, "ok"))


def test_images_refuses_a_pull_whose_repo_digests_do_not_name_the_pinned_digest(tmp_path):
    stage, host, first = served_bundle(tmp_path)
    host.pulled_as = "ghcr.io/zetrach-solution/pgdt-api@" + digest_of("another manifest")
    restarts = host.restarts
    with pytest.raises(sd.Stop, match="no RepoDigests entry of .* ends with @sha256:.*nothing was switched"):
        sd.user_images(stage, host, GHCR_API, GHCR_WEB, prober=lambda: (True, "ok"))
    assert host.restarts == restarts and served(stage) == sd.served_values(first)


class Answer:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_images_probe_wants_a_body_from_healthz_and_200_from_the_public_copy():
    def fetch_with(healthz_body, copy_status=200):
        return lambda req, timeout: Answer(200, healthz_body) if req.full_url.endswith("/healthz") else Answer(copy_status, b"{}")
    assert sd.healthz_check(fetch=fetch_with(b"ok")) == (True, "/healthz answered 200 with 2 bytes; /api/v1/copy answered 200")
    assert sd.healthz_check(fetch=fetch_with(b"  \n"))[0] is False
    assert sd.healthz_check(fetch=fetch_with(b"ok", 503))[0] is False


def test_the_served_file_takes_a_registry_pin_only_by_digest():
    entry = {"tag": TAG1, "images": {n: f"{n}@{digest_of(n)}" for n in sd.OWN}, "volume": "pgdt-stg-pub-" + TAG1, "basemap": "pgdt-stg-basemap-" + TAG1}
    assert f"PGDT_API_IMAGE={GHCR_API}" in sd.served_text(dict(entry, images=dict(entry["images"], **{"pgdt-api": GHCR_API})))
    for bad in ("ghcr.io/x/pgdt-api:latest", "ghcr.io/x/pgdt-api@" + digest_of("x") + ";id"):
        with pytest.raises(sd.Stop, match="not a plain value"):
            sd.served_text(dict(entry, images=dict(entry["images"], **{"pgdt-api": bad})))
    with pytest.raises(sd.Stop, match="not a plain value"):
        sd.served_text(dict(entry, volume="pgdt/stg"))                                       # a path stays refused outside the pins


# ---- `audit`: production re-verifies what it runs after admission (#2041) ---------------------------------------------------------------------------------------------

AUDIT_AT = "2026-12-25T06:15:00Z"


def running_on(host, pins):
    """Both production containers running, each on the image its pin names (by RepoDigests, as a pull by digest records it)."""
    for box, pin in zip(sd.PRODUCTION.containers, pins, strict=True):
        image = host.image_id(pin) or digest_of("image of " + pin)
        host.containers[box], host.repo[image] = (True, image), [pin]


def admitted(tmp_path, monkeypatch):
    """Production serving an `images --release` entry, its two containers running on the two pulls."""
    stage, host, _ = served_production(tmp_path, monkeypatch)
    entry = sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release=REL, gh=FakeRecords(prd_record(5)))
    running_on(host, (GHCR_API, GHCR_WEB))
    return stage, host, entry


def target_of(entries):
    try:
        return sd.rollback_target(entries)
    except sd.Stop as e:
        return str(e)


def audited(stage, host):
    """user_audit's findings, holding what every case must: one `audit` line, the served file byte-identical, the served and rollback entries
    unchanged, nothing pulled, verified past the pins or restarted."""
    before, log, calls, restarts = (stage / sd.SERVED_FILE).read_bytes(), sd.read_log(stage / sd.DEPLOY_LOG), len(host.calls), host.restarts
    found = sd.user_audit(stage, host, now=lambda: AUDIT_AT)
    after = sd.read_log(stage / sd.DEPLOY_LOG)
    assert (stage / sd.SERVED_FILE).read_bytes() == before and after[:-1] == log and host.restarts == restarts
    assert sd.served_entry(after) == sd.served_entry(log) and target_of(after) == target_of(log) and sd.tagged(after) == sd.tagged(log)
    assert {c[0] for c in host.calls[calls:]} <= {"verify"}
    line = after[-1]
    assert (line["action"], line["at"], line["findings"], line["outcome"]) == ("audit", AUDIT_AT, found, "finding" if found else "ok")
    return found, line


def test_audit_of_an_admitted_release_running_its_attested_digests_is_ok(tmp_path, monkeypatch, capsys):
    stage, host, entry = admitted(tmp_path, monkeypatch)
    found, line = audited(stage, host)
    assert found == [] and line["tag"] == entry["tag"]
    assert line["running"] == {box: host.containers[box][1] for box in sd.PRODUCTION.containers}
    assert [c[1] for c in host.calls if c[0] == "verify"][-2:] == [GHCR_API, GHCR_WEB]
    monkeypatch.setattr(sd, "UserHost", lambda **kw: host)
    assert sd.main(["audit", "--environment", "production", "--stage-dir", str(stage)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "[production] audit ok"
    assert f"last audit: {sd.read_log(stage / sd.DEPLOY_LOG)[-1]['at']}: ok" in sd.user_show(stage, host, sd.PRODUCTION)


def test_audit_of_a_bundle_served_entry_finds_it_and_main_exits_1(tmp_path, monkeypatch, capsys):
    stage, host, first = served_production(tmp_path, monkeypatch)
    running_on(host, (first["images"]["pgdt-api"], first["images"]["pgdt-web"]))
    found, line = audited(stage, host)
    assert found[0] == f"{TAG1} is served by `deploy`: its API and web were loaded from a bundle, not admitted from GHCR (images --release)"
    assert f"the served pgdt-api pin {first['images']['pgdt-api']!r} is not a GHCR image by digest" in found
    assert not [c for c in host.calls if c[0] == "verify"] and line["tag"] == TAG1                  # a bundle's local pins are not verified
    monkeypatch.setattr(sd, "UserHost", lambda **kw: host)
    capsys.readouterr()                                                                            # the deploy's own lines
    assert sd.main(["audit", "--environment", "production", "--stage-dir", str(stage)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"[production] FINDING: {found[0]}" and len(out) == len(found)
    shown = sd.user_show(stage, host, sd.PRODUCTION)
    assert f"last audit: {sd.read_log(stage / sd.DEPLOY_LOG)[-1]['at']}: {len(found)} findings: {found[0]}" in shown


def test_audit_of_a_rollback_to_an_admitted_release_is_ok_and_of_a_rollback_to_a_bundle_finds_it(tmp_path, monkeypatch):
    stage, host, entry = admitted(tmp_path, monkeypatch)
    api2, web2 = (GHCR_API.split("@")[0] + "@" + digest_of("api 2"), GHCR_WEB.split("@")[0] + "@" + digest_of("web 2"))
    sd.user_images(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, release="grid-0.9.0", gh=FakeRecords(prd_record(6, "grid-0.9.0", ghcr=(api2, web2))))
    back = sd.user_rollback(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES)
    assert (back["action"], back["tag"], back["release"], back["deployment"]) == ("rollback", entry["tag"], REL, entry["deployment"])
    running_on(host, (GHCR_API, GHCR_WEB))
    assert audited(stage, host)[0] == []
    first = sd.user_rollback(stage, host, prober=lambda: (True, "ok"), profile=sd.PRODUCTION, values=PRD_VALUES)   # back past the admitted entry to the bundle
    assert first["tag"] == TAG1 and "release" not in first
    running_on(host, (first["images"]["pgdt-api"], first["images"]["pgdt-web"]))
    found, _ = audited(stage, host)
    assert found[0] == f"{TAG1} is served by `rollback`: its API and web were loaded from a bundle, not admitted from GHCR (images --release)"


def test_audit_finds_a_container_on_another_digest(tmp_path, monkeypatch):
    stage, host, _ = admitted(tmp_path, monkeypatch)
    image = host.containers["pgdt-prd-web"][1]
    host.repo[image] = ["ghcr.io/zetrach-solution/pgdt-web@" + digest_of("another build")]
    found, _ = audited(stage, host)
    assert found == [f"the container pgdt-prd-web runs {image}, whose RepoDigests do not carry @{GHCR_WEB.split('@', 1)[1]}"]


def test_audit_finds_a_served_file_that_differs_from_the_served_entry(tmp_path, monkeypatch):
    stage, host, _ = admitted(tmp_path, monkeypatch)
    other = "ghcr.io/zetrach-solution/pgdt-api@" + digest_of("typed by hand")
    path = stage / sd.SERVED_FILE
    path.write_text(path.read_text(encoding="utf-8").replace(GHCR_API, other), encoding="utf-8")
    found, _ = audited(stage, host)
    assert found == [f"current.env has PGDT_API_IMAGE={other!r}, not the served pgdt-api pin"]


@pytest.mark.parametrize("state, said", [((False, "x"), "stopped"), (None, "not there")])
def test_audit_finds_a_stopped_or_missing_container(tmp_path, monkeypatch, state, said):
    stage, host, _ = admitted(tmp_path, monkeypatch)
    host.containers["pgdt-prd-api"] = state
    found, line = audited(stage, host)
    assert found == [f"the container pgdt-prd-api is {said}"] and line["running"]["pgdt-prd-api"] == (state[1] if state else None)


def test_audit_finds_a_pin_whose_provenance_no_longer_verifies(tmp_path, monkeypatch):
    stage, host, _ = admitted(tmp_path, monkeypatch)
    host.unverified = {GHCR_API}
    found, _ = audited(stage, host)
    assert found == [f"the build provenance of {GHCR_API} does not verify: no attestation found"]


def test_audit_with_no_gh_finds_the_images_stop_text_once(tmp_path, monkeypatch):
    stage, host, _ = admitted(tmp_path, monkeypatch)
    host.gh = None
    found, _ = audited(stage, host)
    assert found == ["no gh at ~/.local/bin/gh or on PATH: run orchestration/host/install_user_env.sh --role prd"]


def test_audit_is_refused_for_staging_and_writes_nothing(tmp_path, capsys):
    stage, host, _ = served_bundle(tmp_path)
    log = sd.read_log(stage / sd.DEPLOY_LOG)
    with pytest.raises(sd.Stop, match="audit is production's alone: staging serves the references typed"):
        sd.user_audit(stage, host, profile=sd.STAGING)
    assert sd.read_log(stage / sd.DEPLOY_LOG) == log
    assert sd.main(["audit", "--stage-dir", str(stage)]) == 1 and "[staging] STOP: audit is production's alone" in capsys.readouterr().err


def test_the_audit_reads_a_containers_state_and_image_by_docker_inspect(tmp_path):
    seen = []

    def run(argv, env=None):
        seen.append(argv)
        return Done(0, "true sha256:" + "c" * 64 + "\n") if argv[-1] == "pgdt-prd-api" else Done(1, "", "No such object")
    host = sd.UserHost(docker=tmp_path / "no docker", run=run)
    assert host.container_image("pgdt-prd-api") == (True, "sha256:" + "c" * 64) and host.container_image("pgdt-prd-web") is None
    assert seen[0] == ["docker", "inspect", "--format", "{{.State.Running}} {{.Image}}", "pgdt-prd-api"]
