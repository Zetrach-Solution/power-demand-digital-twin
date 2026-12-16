"""The gateway Keycloak's backup (db/archive_keycloak.py), with subprocess faked: no Docker, no Keycloak, no database.

The fake answers each command the script runs (docker version, ps, inspect, exec of kcadm.sh, create, cp, rm, exec of pg_dump and
pg_restore, icacls) and writes what the real ones would. The case of issue 1855 is the first test: the Keycloak container's bind
source is gone from the host, and `docker cp` from that container would fail. The backup must not ask for it, must succeed through
the read-only mount of the helper, and must name the missing path. 7-Zip is faked too (a file named 7z.exe that the fake answers
for): `7z a` writes the partial archive and records what it was handed, `7z t` opens it."""
import datetime as dt
import functools
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db"))
import archive_keycloak as kb  # noqa: E402
import archive_warehouse as w  # noqa: E402  (the module archive_keycloak takes pinger and to_drop from)

PROJECT = "pgdt_gateway_lan"
KC = f"{PROJECT}-keycloak-1"
VOLUME = "pgdt_keycloak_data"
IMAGE = "sha256:" + "a" * 64
WSL_MOUNTS = "/mnt/"                                   # where WSL mounts a Windows drive (host_path under Linux); no drive letter here, so no host path literal
GONE = "/run/desktop/mnt/host/c/pgdt_scratch/control_plane/gateway/conf/gateway/realm-pgdt.json"
GONE_ON_HOST = ("C:" if os.name == "nt" else WSL_MOUNTS + "c") + "/pgdt_scratch/control_plane/gateway/conf/gateway/realm-pgdt.json"   # host_path(GONE)
REALM_MOUNT = "/opt/keycloak/data/import/realm-pgdt.json"
NOW = dt.datetime(2026, 11, 26, 1, 2, 3, tzinfo=dt.UTC)
KEY = "k3y-Not-For-Print"


def a_tar(*names):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for n in names:
            body = b"h2 page " * 64
            info = tarfile.TarInfo(n)
            info.size = len(body)
            t.addfile(info, io.BytesIO(body))
    return buf.getvalue()


def mounts(bind_source=GONE):
    return [{"Type": "bind", "Source": bind_source, "Destination": REALM_MOUNT, "Mode": "ro", "RW": False},
            {"Type": "volume", "Name": VOLUME, "Source": f"/var/lib/docker/volumes/{VOLUME}/_data", "Destination": kb.DATA, "RW": True}]


class FakeDocker:
    """Stands in for subprocess.run. A container with a bind mount refuses `docker cp`, as Docker does when the bind's source is gone.
    `fail` maps a step name to a return code; `tar` is what the helper's copy streams."""

    def __init__(self, project=PROJECT, running=True, kc_mounts=None, tar=None, fail=None, db_running=True):
        self.project, self.running, self.db_running = project, running, db_running
        self.kc_mounts = mounts() if kc_mounts is None else kc_mounts
        self.tar = a_tar("data/", "data/h2/keycloakdb.mv.db", "data/h2/keycloakdb.trace.db") if tar is None else tar
        self.fail = fail or {}
        self.calls, self.helpers = [], {}
        self.archived = {}                                           # what 7z a was handed: name -> the bytes on disk at that moment

    def done(self, cmd, out=b"", code=0, err=b""):
        return subprocess.CompletedProcess(cmd, code, out, err)

    def __call__(self, cmd, **kw):
        cmd = list(cmd)
        self.calls.append((cmd, kw))
        assert "shell" not in kw and kw["timeout"] > 0
        step = self.step(cmd)
        if step in self.fail:
            return self.done(cmd, code=self.fail[step], err=f"Error response from daemon: boom for {step} -p{KEY}".encode())
        if cmd[0] == "icacls":
            return self.done(cmd)
        if step == "7z a":
            assert "-p" in cmd and "-mhe=on" in cmd and not [a for a in cmd if KEY in a] and kw["input"] == f"{KEY}\n{KEY}\n".encode()
            partial = pathlib.Path(kw["cwd"]) / cmd[5]
            for a in cmd[6:]:
                self.archived[a] = (pathlib.Path(kw["cwd"]) / a).read_bytes()
            partial.parent.mkdir(parents=True, exist_ok=True)       # 7-Zip makes the archive's folder; under POSIX nothing else has made it
            partial.write_bytes(b"z" * 300)
            return self.done(cmd)
        if step == "7z t":
            assert not [a for a in cmd if KEY in a] and kw["input"] == f"{KEY}\n{KEY}\n".encode()
            assert (pathlib.Path(kw["cwd"] or ".") / cmd[-1]).is_file()
            return self.done(cmd)
        sub = cmd[1]
        if sub == "version":
            return self.done(cmd, b"27.3.1\n")
        if sub == "ps":
            service = next(a.rsplit("=", 1)[1] for a in cmd if a.startswith("label=com.docker.compose.service="))
            return self.done(cmd, f"{self.project}-{service}-1\n".encode())
        if sub == "inspect":
            name = cmd[-1]
            if name.endswith("keycloak-db-1"):
                return self.done(cmd, json.dumps({"running": self.db_running, "image": IMAGE, "mounts": []}).encode())
            return self.done(cmd, json.dumps({"running": self.running, "image": IMAGE, "mounts": self.kc_mounts}).encode())
        if sub == "create":
            name = cmd[cmd.index("--name") + 1]
            self.helpers[name] = [a for a in cmd if ":" + kb.DATA in a]
            return self.done(cmd, b"0123abcd\n")
        if sub == "cp":
            source = cmd[2].split(":", 1)[0]
            if source not in self.helpers:                        # the Keycloak container: its bind mount's source is gone
                return self.done(cmd, code=1, err=f"Error response from daemon: mkdir {GONE}: no such file or directory".encode())
            kw["stdout"].write(self.tar)
            return self.done(cmd)
        if sub == "rm":
            self.helpers.pop(cmd[-1], None)
            return self.done(cmd)
        if sub == "exec":
            return self.exec(cmd, kw)
        raise AssertionError(f"an unexpected command: {cmd}")

    @staticmethod
    def step(cmd):
        if pathlib.Path(cmd[0]).name == "7z.exe":
            return f"7z {cmd[1]}"
        if cmd[0] != "docker":
            return cmd[0]
        if cmd[1] == "exec":
            for word in ("pg_dump", "pg_restore", "config credentials", "rm -rf"):
                if any(word in a for a in cmd):
                    return word
            return "kcadm get " + cmd[cmd.index(kb.KCADM) + 2]
        return cmd[1]

    def exec(self, cmd, kw):
        if "pg_dump" in cmd:
            kw["stdout"].write(b"PGDMP\x01\x0e" + b"d" * 500)
            return self.done(cmd)
        if "pg_restore" in cmd:
            assert kw["stdin"].read(5) == b"PGDMP"
            return self.done(cmd, b";\n; Archive created\n3; 1259 16390 TABLE public user_entity keycloak\n")
        if "bash" in cmd:
            return self.done(cmd)
        path = cmd[cmd.index(kb.KCADM) + 2]
        answers = {"realms/pgdt": {"realm": "pgdt", "enabled": True}, "clients": [{"clientId": "pgdt-web"}, {"clientId": "pgdt-api"}],
                   "groups": [{"path": "/audience-internal"}], "users": [{"id": "u1", "username": "someone"}],
                   "users/u1/groups": [{"path": "/audience-internal"}]}
        return self.done(cmd, json.dumps(answers[path]).encode())


@pytest.fixture
def fake(monkeypatch, tmp_path, tmp_path_factory):
    """Installs FakeDocker, the encryption's host settings (a .env with the key and a fake 7-Zip, under tmp_path/host) and a bind-source check
    that never looks at this host's copy of GONE. The POSIX working copy (archive_warehouse.private_staging) goes to a temp folder of its
    own beside tmp_path, `install.temp`, never under a --dest a test gives."""
    temp = tmp_path_factory.mktemp("temp")
    monkeypatch.setattr(w.tempfile, "tempdir", str(temp))
    host = tmp_path / "host"
    (host / "bin").mkdir(parents=True)
    (host / ".env").write_text(f"POSTGRES_DB=lab_database\n{kb.KEY_NAME}={KEY}\n", encoding="utf-8")
    (host / "bin" / "7z.exe").write_bytes(b"")
    monkeypatch.setenv(kb.ENV_FILE_SETTING, str(host / ".env"))
    monkeypatch.setenv("PGDT_SEVEN_ZIP", str(host / "bin" / "7z.exe"))
    # GONE is missing whatever this host holds at its host path; any other bind source is looked up for real (a test's own file)
    monkeypatch.setattr(kb, "bind_mounts", functools.partial(kb.bind_mounts, exists=lambda p: p != GONE_ON_HOST and os.path.exists(p)))

    def install(**kw):
        f = FakeDocker(**kw)
        monkeypatch.setattr(subprocess, "run", f)
        return f
    install.temp = temp
    return install


def working_copy(tmp_path):
    """An empty folder standing in for the run's working copy, for a test that calls backup() alone."""
    work = tmp_path / "work"
    work.mkdir()
    return work


PLAIN = ("realm.json", "clients.json", "groups.json", "users.json", "memberships.json", "data.tar", "keycloak.dump", "manifest.json")


def plain_files(*roots):
    """Every plain file of a working copy under `roots`."""
    return [p for r in roots for p in pathlib.Path(r).rglob("*") if p.name in PLAIN]


def settle(stack="lan"):
    return kb.stack_settings(stack)


def log_lines():
    lines = []
    return lines, lambda line, err=False: lines.append(line)


# ---- issue 1855: the bind source is gone ---------------------------------------------------------------------------------------------

def test_a_missing_bind_source_is_named_and_the_volume_is_read_through_a_read_only_mount(fake, tmp_path):
    f = fake()
    lines, log = log_lines()
    s = settle()
    kb.preflight(s, log)
    folder = kb.backup(s, working_copy(tmp_path), log, now=NOW)
    cps = [c for c, _ in f.calls if c[:2] == ["docker", "cp"]]
    assert cps and all(not c[2].startswith(KC + ":") for c in cps), "no docker cp from the container whose bind source is gone"
    created = [c for c, _ in f.calls if c[:2] == ["docker", "create"]]
    assert len(created) == 1 and f"{VOLUME}:{kb.DATA}:ro" in created[0] and "--network" in created[0] and IMAGE in created[0]
    assert sum(a == "-v" for a in created[0]) == 1, "the helper has the volume and no other mount"
    assert not f.helpers, "the helper is removed"
    assert any(GONE_ON_HOST in ln and REALM_MOUNT in ln for ln in lines), lines
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["bind_mounts_not_copied"] == [{"destination": REALM_MOUNT, "source": GONE_ON_HOST, "found": False}]
    assert manifest["volume"] == VOLUME and manifest["store"] == "file" and manifest["counts"]["users"] == 1
    assert sorted(manifest["files"]) == ["clients.json", "data.tar", "groups.json", "memberships.json", "realm.json", "users.json"]
    assert json.loads((folder / "memberships.json").read_text(encoding="utf-8")) == {"u1": ["/audience-internal"]}


def test_main_succeeds_with_the_bind_source_gone_and_says_so(fake, tmp_path, capsys):
    fake()
    assert kb.main(["lan", "--dest", str(tmp_path)]) == 0
    out, err = capsys.readouterr()
    assert GONE_ON_HOST in err and "ok:" in out
    assert len([p for p in tmp_path.iterdir() if p.name.startswith("lan-")]) == 1


def test_a_failed_tar_names_the_step_and_the_missing_bind_source_and_leaves_nothing(fake, tmp_path, capsys):
    f = fake(fail={"cp": 1})
    assert kb.main(["lan", "--dest", str(tmp_path)]) == 1
    err = capsys.readouterr().err.strip().splitlines()[-1]
    assert err.startswith("FAILED: the backup of lan: the tar of the volume pgdt_keycloak_data through the read-only mount")
    assert "boom for cp" in err, "Docker's own message is carried"
    assert GONE_ON_HOST in err and REALM_MOUNT in err, "the missing path is named"
    assert "a docker command failed" not in err
    assert not list(tmp_path.glob("lan-*")) and not list(tmp_path.glob(".staging_*")), "a failed backup removes its working copy"
    assert not plain_files(tmp_path, fake.temp) and not list(fake.temp.iterdir()), "no plain file is left anywhere"
    assert not f.helpers, "the helper is removed after a failure too"


def test_a_tar_without_the_embedded_database_fails_naming_the_path(fake, tmp_path):
    fake(tar=a_tar("data/", "data/import/"))
    s = settle()
    kb.preflight(s, lambda *a, **k: None)
    with pytest.raises(kb.Failure, match="holds no /opt/keycloak/data/h2/keycloakdb.mv.db"):
        kb.backup(s, working_copy(tmp_path), lambda *a, **k: None, now=NOW)
    assert not list(tmp_path.glob("lan-*"))


def test_a_bind_source_that_exists_gives_no_warning(fake, tmp_path):
    present = tmp_path / "realm-pgdt.json"
    present.write_text("{}", encoding="utf-8")
    fake(kc_mounts=mounts(bind_source=str(present)))
    lines, log = log_lines()
    s = settle()
    kb.preflight(s, log)
    assert s["binds"] == [{"destination": REALM_MOUNT, "source": str(present), "found": True}] and not lines


# ---- the preflight ------------------------------------------------------------------------------------------------------------------

def test_a_stopped_keycloak_stops_the_preflight_and_writes_nothing(fake, tmp_path, capsys):
    fake(running=False)
    assert kb.main(["lan", "--dest", str(tmp_path)]) == 1
    assert "FAILED: the preflight: the container pgdt_gateway_lan-keycloak-1 is not running" in capsys.readouterr().err
    assert not list(tmp_path.glob("lan-*"))


def test_a_volume_other_than_the_identitys_is_refused(fake):
    other = mounts()
    other[1]["Name"] = "someone_elses_volume"
    fake(kc_mounts=other)
    with pytest.raises(kb.Failure, match="someone_elses_volume.*not pgdt_keycloak_data"):
        kb.preflight(settle(), lambda *a, **k: None)


def test_check_writes_nothing(fake, tmp_path, capsys):
    f = fake()
    assert kb.main(["lan", "--check", "--dest", str(tmp_path / "kc")]) == 0
    assert "1 bind source(s) missing" in capsys.readouterr().out
    assert not (tmp_path / "kc").exists() and not any(c[1] in ("create", "cp", "exec") for c, _ in f.calls if c[0] == "docker")


def test_the_destination_is_a_host_setting_absolute_and_outside_git(fake, monkeypatch, tmp_path, capsys):
    fake()
    monkeypatch.delenv(kb.DIR_SETTING, raising=False)
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_such_host.env"))
    assert kb.main(["lan"]) == 1
    assert kb.DIR_SETTING in capsys.readouterr().err
    assert kb.main(["lan", "--dest", "relative/folder"]) == 1
    assert "not an absolute path" in capsys.readouterr().err
    assert kb.main(["lan", "--dest", str(REPO / "backups_here")]) == 1
    assert "inside the git repository" in capsys.readouterr().err
    monkeypatch.setenv(kb.DIR_SETTING, str(tmp_path / "from_setting"))
    assert kb.main(["lan"]) == 0
    assert len(list((tmp_path / "from_setting").iterdir())) == 1


# ---- the stacks come from the committed identities -----------------------------------------------------------------------------------

def test_each_committed_identity_is_a_stack_with_a_known_store():
    assert {"lan", "staging", "members", "drill"} <= set(kb.stacks())
    for name in kb.stacks():
        s = settle(name)
        assert s["store"] in ("file", "postgres") and s["project"] and s["volume"]
    assert settle("lan")["store"] == settle("staging")["store"] == "file"
    members = settle("members")
    assert members["store"] == "postgres" and (members["db_service"], members["db"], members["db_user"]) == ("keycloak-db", "keycloak", "keycloak")



def test_a_postgres_stack_is_dumped_by_docker_exec_and_its_contents_read_back(fake, tmp_path):
    f = fake(project="pgdt_members", kc_mounts=[mounts()[0]])
    s = settle("members")
    kb.preflight(s, lambda *a, **k: None)
    folder = kb.backup(s, working_copy(tmp_path), lambda *a, **k: None, now=NOW)
    assert (folder / "keycloak.dump").read_bytes().startswith(b"PGDMP")
    assert not any(c[:2] == ["docker", "cp"] or c[:2] == ["docker", "create"] for c, _ in f.calls)
    dump = next(c for c, _ in f.calls if "pg_dump" in c)
    assert dump[:3] == ["docker", "exec", "pgdt_members-keycloak-db-1"] and dump[-1] == "keycloak"
    assert json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["database_container"] == "pgdt_members-keycloak-db-1"


def test_a_failed_dump_names_its_step(fake, tmp_path, capsys):
    fake(project="pgdt_members", kc_mounts=[], fail={"pg_dump": 1})
    assert kb.main(["members", "--dest", str(tmp_path)]) == 1
    assert "FAILED: the backup of members: pg_dump of the database keycloak in pgdt_members-keycloak-db-1 failed (exit 1)" in capsys.readouterr().err


def test_the_cached_admin_session_is_removed_even_when_a_read_fails(fake, tmp_path):
    f = fake(fail={"kcadm get users": 1})
    s = settle()
    kb.preflight(s, lambda *a, **k: None)
    with pytest.raises(kb.Failure, match="reading users from the admin API"):
        kb.backup(s, working_copy(tmp_path), lambda *a, **k: None, now=NOW)
    assert any("rm -rf ~/.keycloak" in " ".join(c) for c, _ in f.calls)


@pytest.mark.parametrize("source, windows, host", [
    ("/run/desktop/mnt/host/c/pgdt_scratch/x.json", True, "C:/pgdt_scratch/x.json"),
    ("/run/desktop/mnt/host/c", True, "C:/"),
    ("C:/pgdt_scratch/x.json", True, "C:/pgdt_scratch/x.json"),
    ("/srv/pgdt/x.json", True, "/srv/pgdt/x.json"),
    # under Linux in WSL (a backup by hand there) the drive is where WSL mounts it, so a bind source that is there is found
    ("/run/desktop/mnt/host/c/pgdt_scratch/x.json", False, WSL_MOUNTS + "c/pgdt_scratch/x.json"),
    ("/run/desktop/mnt/host/D/backup", False, WSL_MOUNTS + "d/backup"),
    ("/run/desktop/mnt/host/c", False, WSL_MOUNTS + "c"),
    ("/srv/pgdt/x.json", False, "/srv/pgdt/x.json"),
    # a bind Docker reports as a Windows path (the stack was started from Windows) is mapped under Linux, whatever the slash or the letter case
    ("C:\\pgdt_release\\checkouts\\grid\\conf\\realm-pgdt.json", False, WSL_MOUNTS + "c/pgdt_release/checkouts/grid/conf/realm-pgdt.json"),
    ("E:/pgdt_release/conf/realm-pgdt.json", False, WSL_MOUNTS + "e/pgdt_release/conf/realm-pgdt.json"),
    ("c:\\pgdt_release/conf\\x.json", False, WSL_MOUNTS + "c/pgdt_release/conf/x.json"),
    ("C:\\pgdt_release\\x.json", True, "C:\\pgdt_release\\x.json"),
    ("E:/pgdt_release/x.json", True, "E:/pgdt_release/x.json"),
    # a drive's folder as WSL names it (/mnt/<drive>/...) is read on Windows as that drive's folder
    (WSL_MOUNTS + "e/backup/keycloak_wsl", True, "E:/backup/keycloak_wsl"),
    (WSL_MOUNTS + "E/backup", True, "E:/backup"),
    (WSL_MOUNTS + "c", True, "C:/"),
    (WSL_MOUNTS + "E/backup", False, WSL_MOUNTS + "e/backup"),
    (WSL_MOUNTS + "wslg/x", True, WSL_MOUNTS + "wslg/x"),
    # a UNC or a relative path is left as it is on either platform
    ("\\\\fileserver\\share\\x.json", False, "\\\\fileserver\\share\\x.json"),
    ("\\\\fileserver\\share\\x.json", True, "\\\\fileserver\\share\\x.json"),
    ("conf/x.json", False, "conf/x.json"),
    ("conf/x.json", True, "conf/x.json"),
])
def test_docker_desktops_name_for_a_host_folder_is_read_as_the_host_path(source, windows, host):
    assert kb.host_path(source, windows=windows) == host


def test_the_host_path_follows_this_host_and_a_bind_found_there_is_not_reported_missing():
    assert kb.host_path(GONE) == kb.host_path(GONE, windows=os.name == "nt") == GONE_ON_HOST
    assert kb.bind_mounts(mounts(), exists={GONE_ON_HOST}.__contains__) == [
        {"destination": REALM_MOUNT, "source": GONE_ON_HOST, "found": True}]


# ---- the encryption (decision 0053): one archive per run, through archive_warehouse.encrypt ------------------------------------------

def an_archive(dest, name, when):
    """An archive as seal() leaves it, written at `when`."""
    dest.mkdir(parents=True, exist_ok=True)
    f = dest / name
    f.write_bytes(b"z" * 300)
    t = when.timestamp()
    os.utime(f, (t, t))
    return f


def test_a_run_leaves_one_encrypted_archive_of_the_working_copy_and_no_plain_file(fake, tmp_path, capsys):
    f = fake()
    dest = tmp_path / "kc"
    assert kb.main(["lan", "--dest", str(dest)]) == 0
    names = [p.name for p in dest.iterdir()]
    assert len(names) == 1 and kb.archive_pattern("lan").fullmatch(names[0]), names        # no working copy, no partial
    assert sorted(f.archived) == ["clients.json", "data.tar", "groups.json", kb.MANIFEST, "memberships.json", "realm.json", "users.json"]
    manifest = json.loads(f.archived[kb.MANIFEST])
    assert sorted(manifest["files"]) == sorted(set(f.archived) - {kb.MANIFEST}), "the manifest inside lists every other file"
    steps = [f.step(c) for c, _ in f.calls]
    assert steps[-2:] == ["7z a", "7z t"] and steps.count("7z a") == 1
    out, err = capsys.readouterr()
    assert "ok: " in out and "opens with the key" in out and KEY not in out + err
    assert not plain_files(tmp_path, fake.temp) and not list(fake.temp.iterdir()), "the working copy is gone after a good night"
    work = pathlib.Path(next(kw["cwd"] for c, kw in f.calls if f.step(c) == "7z a"))
    assert work.name.startswith(".staging_lan-")
    if os.name != "nt":
        assert dest not in work.parents and fake.temp in work.parents, "under POSIX the plain files never touch the backup folder"


def test_no_key_or_no_7zip_stops_before_anything_is_read_from_keycloak(fake, tmp_path, monkeypatch, capsys):
    f = fake()
    (tmp_path / "host" / ".env").write_text("POSTGRES_DB=lab_database\n", encoding="utf-8")
    assert kb.main(["lan", "--dest", str(tmp_path / "kc")]) == 1
    assert "BACKUP_ENCRYPT_PASSWORD is not set" in capsys.readouterr().err and not f.calls
    (tmp_path / "host" / ".env").write_text(f"{kb.KEY_NAME}={KEY}\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_SEVEN_ZIP", str(tmp_path / "host" / "bin" / "no_7z.exe"))
    assert kb.main(["lan", "--dest", str(tmp_path / "kc")]) == 1
    assert "PGDT_SEVEN_ZIP names" in capsys.readouterr().err and not f.calls and not (tmp_path / "kc").exists()


def test_an_archive_that_does_not_open_fails_and_leaves_no_partial_and_no_plain_copy_and_never_the_key(fake, tmp_path, capsys):
    fake(fail={"7z t": 2})
    dest = tmp_path / "kc"
    assert kb.main(["lan", "--dest", str(dest)]) == 1
    err = capsys.readouterr().err
    line = err.strip().splitlines()[-1]
    assert line.startswith("FAILED: the encryption of .staging_lan-") and "7z t (the archive does not open with the key)" in line
    assert KEY not in err and list(dest.iterdir()) == []
    assert not plain_files(tmp_path, fake.temp) and not list(fake.temp.iterdir()), "no plain file is left after a failed encryption"


def test_a_working_copy_that_is_not_private_refuses_the_run_before_keycloak_is_read(fake, tmp_path, monkeypatch, capsys):
    """Under Linux the working copy must read back mode 0700; anything else (a /mnt/<drive> folder under WSL) refuses the run."""
    f = fake()
    monkeypatch.setattr(w, "dir_mode", lambda path: 0o777)
    monkeypatch.setattr(kb, "private_staging", functools.partial(w.private_staging, windows=False))
    assert kb.main(["lan", "--dest", str(tmp_path / "kc")]) == 1
    line = capsys.readouterr().err.strip().splitlines()[-1]
    assert line.startswith("FAILED: the backup of lan: the working copy ") and "has mode 777, not 700" in line
    assert not [c for c, _ in f.calls if c[:2] in (["docker", "exec"], ["docker", "cp"], ["docker", "create"])], "nothing was read"
    assert not list(fake.temp.iterdir())


def test_check_opens_the_newest_archive_with_the_key_and_writes_nothing(fake, tmp_path, capsys):
    f = fake()
    dest = tmp_path / "kc"
    assert kb.main(["lan", "--check", "--dest", str(dest)]) == 0
    assert "no archive of lan yet" in capsys.readouterr().out and not dest.exists()
    an_archive(dest, "lan-20261101T163000Z.7z", dt.datetime(2026, 11, 2, 1, 31))
    an_archive(dest, "lan-20261102T163000Z.7z", dt.datetime(2026, 11, 3, 1, 31))
    assert kb.main(["lan", "--check", "--dest", str(dest)]) == 0
    assert "the newest archive lan-20261102T163000Z.7z opens with the key" in capsys.readouterr().out
    opened = [c for c, _ in f.calls if f.step(c) == "7z t"]
    assert len(opened) == 1 and opened[0][-1].endswith("lan-20261102T163000Z.7z")
    assert sorted(p.name for p in dest.iterdir()) == ["lan-20261101T163000Z.7z", "lan-20261102T163000Z.7z"]
    f.fail["7z t"] = 2
    assert kb.main(["lan", "--check", "--dest", str(dest)]) == 1
    assert "FAILED: the preflight: 7z t" in capsys.readouterr().err


def test_a_run_removes_what_a_killed_run_left_and_nothing_else(fake, tmp_path, capsys):
    fake()
    dest = tmp_path / "kc"
    killed = dest / ".staging_lan-20261101T163000Z"
    killed.mkdir(parents=True)
    (killed / "data.tar").write_bytes(b"plain")
    (dest / "lan-20261101T163000Z.7z.partial").write_bytes(b"z")
    before_encryption = dest / "lan-20261125T010000Z"                        # a plain folder of the version before decision 0053
    before_encryption.mkdir()
    (dest / ".staging_staging-20261101T163000Z").mkdir()
    assert kb.main(["lan", "--dest", str(dest)]) == 0
    left = sorted(p.name for p in dest.iterdir())
    assert ".staging_lan-20261101T163000Z" not in left and "lan-20261101T163000Z.7z.partial" not in left
    assert {"lan-20261125T010000Z", ".staging_staging-20261101T163000Z"} <= set(left)
    assert "removed the leftover of an earlier run: .staging_lan-20261101T163000Z" in capsys.readouterr().out


# ---- the retention: the warehouse rule over the archives of the stack ----------------------------------------------------------------

def test_the_retention_is_the_warehouse_rule_over_the_archives_of_the_stack_and_nothing_else(tmp_path):
    dest = tmp_path / "kc"
    start, day = dt.datetime(2026, 9, 1, 1, 30), dt.timedelta(days=1)
    names = []
    for i in range(90):                                                   # 1 September to 29 November, one a night
        when = start + i * day
        names.append(an_archive(dest, f"lan-{when:%Y%m%dT%H%M%S}Z.7z", when).name)
    an_archive(dest, "lan-20261130T013000Z.7z.partial", start)
    an_archive(dest, "staging-20260901T013000Z.7z", start)
    (dest / "lan-20261125T010000Z").mkdir()
    (dest / "archive_keycloak.log").write_text("x", encoding="utf-8")
    lines, log = log_lines()
    assert kb.retain(dest, "lan", log) == (81, 9)
    newest_of_september, newest_of_october = names[29], names[60]       # November's newest is among the newest 7
    assert {p.name for p in dest.iterdir()} == set(names[-7:]) | {newest_of_september, newest_of_october, "lan-20261130T013000Z.7z.partial",
                                                                   "staging-20260901T013000Z.7z", "lan-20261125T010000Z", "archive_keycloak.log"}
    assert sum("retention removed" in ln for ln in lines) == 81


# ---- a run with --log and --healthcheck: the log and the dead-man ping ------------------------------------------------------------------

@pytest.fixture
def pings(monkeypatch):
    """liveness_ping.ping replaced: records (name, signal, body) and answers ok (no network, no URL file)."""
    sent = {"calls": []}

    def ping(name, state=None, opener=None, signal="", body=""):
        sent["calls"].append((name, signal, body))
        return "ok"

    monkeypatch.setattr(w.liveness_ping, "ping", ping)
    return sent


def test_a_good_night_pings_start_then_success_writes_its_log_and_keeps_the_older_archive(fake, tmp_path, pings):
    fake()
    dest = tmp_path / "kc"
    older = an_archive(dest, "lan-20261101T163000Z.7z", dt.datetime(2026, 11, 2, 1, 31))
    log = dest / "archive_keycloak.log"
    assert kb.main(["lan", "--dest", str(dest), "--log", str(log), "--healthcheck", "keycloak-backup"]) == 0
    assert pings["calls"] == [("keycloak-backup", "start", ""), ("keycloak-backup", "", "")]
    text = log.read_text(encoding="utf-8")
    assert "ping keycloak-backup start: ok" in text and "retention removed 0, kept 2" in text and "ping keycloak-backup: ok" in text
    assert older.is_file() and len(list(dest.glob("lan-*.7z"))) == 2 and KEY not in text


def test_a_failed_night_pings_fail_with_the_step_never_the_failure_text_and_removes_no_older_archive(fake, tmp_path, pings, capsys):
    fake(fail={"cp": 1})
    dest = tmp_path / "kc"
    older = an_archive(dest, "lan-20261101T163000Z.7z", dt.datetime(2026, 11, 2, 1, 31))
    assert kb.main(["lan", "--dest", str(dest), "--healthcheck", "keycloak-backup"]) == 1
    assert pings["calls"] == [("keycloak-backup", "start", ""), ("keycloak-backup", "fail", "exit 1: the backup of lan")]
    assert "boom" not in pings["calls"][1][2] and "boom for cp" in capsys.readouterr().err
    assert [p.name for p in dest.iterdir()] == [older.name]


def test_a_failed_retention_fails_the_run_and_says_the_new_archive_is_in_place(fake, tmp_path, pings, monkeypatch, capsys):
    fake()

    def refused(*a, **k):
        raise PermissionError("access denied")

    monkeypatch.setattr(kb, "retain", refused)
    dest = tmp_path / "kc"
    assert kb.main(["lan", "--dest", str(dest), "--healthcheck", "keycloak-backup"]) == 1
    err = capsys.readouterr().err
    assert "FAILED: the retention (the archive lan-" in err and ".7z is in place): unexpected PermissionError: access denied" in err
    assert pings["calls"][-1][:2] == ("keycloak-backup", "fail") and len(list(dest.glob("lan-*.7z"))) == 1


def test_a_preflight_or_a_run_without_the_flag_sends_no_ping(fake, tmp_path, pings):
    fake()
    assert kb.main(["lan", "--check", "--dest", str(tmp_path / "kc"), "--healthcheck", "keycloak-backup"]) == 0
    assert kb.main(["lan", "--dest", str(tmp_path / "kc")]) == 0
    assert pings["calls"] == []


def test_the_archive_a_run_writes_is_the_one_the_freshness_check_judges(fake, tmp_path):
    sys.path.insert(0, str(REPO / "governance"))
    import check_backup_fresh as fresh
    fake()
    dest = tmp_path / "kc"
    assert kb.main([fresh.KEYCLOAK_STACK, "--dest", str(dest)]) == 0
    assert fresh.KEYCLOAK_STACK in fresh.KEYCLOAK_STACKS and fresh.KEYCLOAK_SETTING == kb.DIR_SETTING      # the names: the test after the production one
    found = fresh.archives(dest, fresh.KEYCLOAK_NAME)
    assert [a.name for a in found] == [p.name for p in dest.iterdir()] and len(found) == 1


def test_a_night_whose_archive_is_cut_short_pings_fail_never_success(fake, tmp_path, pings):
    fake()
    dest = tmp_path / "kc"
    older = an_archive(dest, "lan-20261101T163000Z.7z", dt.datetime.now() - dt.timedelta(days=1))
    older.write_bytes(b"z" * 1_000_000)
    os.utime(older, ((dt.datetime.now() - dt.timedelta(days=1)).timestamp(),) * 2)
    assert kb.main(["lan", "--dest", str(dest), "--healthcheck", "keycloak-backup"]) == 1
    assert pings["calls"][-1][:2] == ("keycloak-backup", "fail") and "the check of the archive" in pings["calls"][-1][2]


def test_the_production_stack_is_keycloak_on_postgres_found_by_the_labels_its_units_carry(fake, tmp_path):
    """Production on ESI (identity prd): not a compose stack, but its two Keycloak units carry the identity's compose labels, so the backup finds
    the containers by project and service as it does for a compose stack, and dumps Keycloak's PostgreSQL by docker exec."""
    sys.path.insert(0, str(REPO / "governance"))
    import host_tasks as ht
    s = settle("prd")
    assert s["store"] == "postgres" and s["project"] == "pgdt_prd"
    assert (s["db_service"], s["db"], s["db_user"]) == ("keycloak-db", "keycloak", "keycloak")
    units = ht.user_host_units(ht.load(ht.DECLARED), "prd")
    for unit, service in (("pgdt-prd-keycloak.service", "keycloak"), ("pgdt-prd-kcdb.service", s["db_service"])):
        assert f"--label com.docker.compose.project={s['project']} --label com.docker.compose.service={service} " in units[unit][1], unit
    backup = REPO / "conf" / "deploy" / "systemd" / "prd" / "pgdt-prd-keycloak-backup.service"     # a unit file since decision 0079 slice 2
    assert "db/archive_keycloak.py prd " in backup.read_text(encoding="utf-8")
    f = fake(project="pgdt_prd", kc_mounts=[])
    dest = tmp_path / "kc"
    assert kb.main(["prd", "--dest", str(dest)]) == 0
    ps = [c for c, _ in f.calls if c[:2] == ["docker", "ps"]]
    assert len(ps) == 2 and all("label=com.docker.compose.project=pgdt_prd" in c for c in ps)
    assert any("pg_dump" in c for c, _ in f.calls) and not any(c[:2] == ["docker", "cp"] for c, _ in f.calls)
    names = [p.name for p in dest.iterdir()]
    assert len(names) == 1 and kb.archive_pattern("prd").fullmatch(names[0]), names


def test_the_off_site_copy_takes_each_nightly_stacks_archives_and_no_other(tmp_path):
    """check_backup_fresh.KEYCLOAK_NAME, the kind keycloak of the off-site copy, names the archives of its stacks (lan, the members' site on the
    Windows host, backed up by hand since its WSL timer retired, #744; prd, nightly on ESI's production account) as archive_pattern() names them,
    and never a backup of another stack."""
    sys.path.insert(0, str(REPO / "governance"))
    import check_backup_fresh as fresh
    assert set(fresh.KEYCLOAK_STACKS) == {"lan", "prd"} and set(fresh.KEYCLOAK_STACKS) <= set(kb.stacks())
    for stack in kb.stacks():
        name = f"{stack}-20261204T014500Z.7z"
        assert kb.archive_pattern(stack).fullmatch(name)
        assert bool(fresh.KEYCLOAK_NAME.fullmatch(name)) is (stack in fresh.KEYCLOAK_STACKS), stack
    assert not fresh.KEYCLOAK_NAME.fullmatch("prd-20261204T014500Z.7z.partial")
