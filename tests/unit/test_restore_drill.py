"""db/pub/restore_drill.py: the comparisons it makes after a restore, on fixed data, and the drills against a faked Docker. The drill itself needs Docker and the backup key; nothing here starts a container or reaches a database."""
import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import time

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
import apply_pub  # noqa: E402
import restore_drill as d  # noqa: E402

LIVE = "pgdt_pub"
PENDING = "pub_011"                                   # the archive the faked drill restores was taken before this migration


def test_a_table_missing_or_larger_than_the_running_one_fails_and_a_smaller_one_is_a_note():
    failures, notes = d.compare({"pub.a": 5, "pub.b": 9}, {"pub.a": 5, "pub.b": 7, "pub.c": 1})
    assert any("pub.b" in f and "9" in f for f in failures) and any("pub.c" in f for f in failures)
    failures, notes = d.compare({"pub.a": 3}, {"pub.a": 5})
    assert failures == [] and len(notes) == 1 and "2 more rows" in notes[0]


def repo_of(tmp_path, files):
    """{version: recorded_form bound to a file} for {version: bytes}, as the drill builds it."""
    out = {}
    for v, data in files.items():
        f = tmp_path / f"{v}.sql"
        f.write_bytes(data)
        out[v] = lambda recorded, f=f: apply_pub.recorded_form(recorded, f)
    return out


def sha(b):
    return hashlib.sha256(b).hexdigest()


def test_the_migrations_the_restored_database_records_must_be_the_manifests_and_the_repositorys(tmp_path):
    a, b = b"select 1;\n", b"select 2;\n"
    done = {"pub_001": sha(a), "pub_002": sha(b)}
    listed = [f"{v}|{h}" for v, h in done.items()]
    assert d.compare_migrations(done, listed, repo_of(tmp_path, {"pub_001": a, "pub_002": b})) == ([], [])
    failures, _ = d.compare_migrations(done, listed[:1], repo_of(tmp_path, {"pub_001": a, "pub_002": b}))
    assert failures and "pub_002|" in failures[0]
    failures, _ = d.compare_migrations(done, listed, repo_of(tmp_path, {"pub_001": a, "pub_002": b"select 3;\n"}))
    assert any("pub_002" in f and "different hash" in f for f in failures)
    failures, _ = d.compare_migrations(done, [], {})
    assert failures == ["manifest.json lists no migrations"]


def test_a_hash_recorded_with_the_other_line_ends_is_a_note_and_a_different_content_a_failure(tmp_path):
    lf = b"select 1;\nselect 2;\n"
    crlf = lf.replace(b"\n", b"\r\n")
    # recorded from a CRLF checkout, file here LF
    done = {"pub_001": sha(crlf)}
    failures, notes = d.compare_migrations(done, [f"pub_001|{sha(crlf)}"], repo_of(tmp_path, {"pub_001": lf}))
    assert failures == [] and len(notes) == 1 and "CRLF" in notes[0]
    # recorded from an LF checkout, file here CRLF
    done = {"pub_001": sha(lf)}
    failures, notes = d.compare_migrations(done, [f"pub_001|{sha(lf)}"], repo_of(tmp_path, {"pub_001": crlf}))
    assert failures == [] and len(notes) == 1 and "LF" in notes[0] and "CRLF" not in notes[0]
    # the content differs, in either line-end form
    for data in (lf, crlf):
        failures, _ = d.compare_migrations(done, [f"pub_001|{sha(lf)}"], repo_of(tmp_path, {"pub_001": data.replace(b"1", b"9")}))
        assert any("different hash" in f for f in failures)


def test_apply_pub_verify_follows_the_same_rule(tmp_path):
    lf = b"select 1;\n"
    f = tmp_path / "m.sql"
    f.write_bytes(lf)
    assert apply_pub.recorded_form(sha(lf), f) == "disk"
    assert apply_pub.recorded_form(sha(lf.replace(b"\n", b"\r\n")), f) == "CRLF"
    assert apply_pub.recorded_form(sha(b"other\n"), f) is None
    f.write_bytes(lf.replace(b"\n", b"\r\n"))
    assert apply_pub.recorded_form(sha(lf), f) == "LF"


def test_a_migration_written_after_the_archive_is_a_note_not_a_failure(tmp_path):
    failures, notes = d.compare_migrations({"pub_001": sha(b"a")}, [f"pub_001|{sha(b'a')}"], repo_of(tmp_path, {"pub_001": b"a", "pub_002": b"b"}))
    assert failures == [] and notes == ["pub_002: in this repository, not in the archive: a recovery applies it next"]


FLYWAY_NOTE = "in Flyway's history, whose checksums `flyway validate` checks, not this drill"


def test_a_pre_handover_archive_has_no_flyway_versions_and_a_file_above_the_baseline_is_applied_next(tmp_path):
    files = {"pub_011": b"a", "pub_012": b"b"}
    failures, notes = d.compare_migrations({"pub_011": sha(b"a")}, [f"pub_011|{sha(b'a')}"], repo_of(tmp_path, files))
    assert failures == [] and notes == ["pub_012: in this repository, not in the archive: a recovery applies it next"]


def test_a_post_handover_archive_holds_pub_012_by_presence_without_a_sha256(tmp_path):
    # the ledger records Flyway's versions with sha256 "" (apply_pub.applied); pub_012 is in the archive, so it is no pending migration
    files = {"pub_011": b"a", "pub_012": b"b"}
    failures, notes = d.compare_migrations({"pub_011": sha(b"a"), "pub_012": ""}, [f"pub_011|{sha(b'a')}", "pub_012|"], repo_of(tmp_path, files))
    assert failures == [] and notes == [f"pub_012: {FLYWAY_NOTE}"]


def test_a_migration_missing_from_the_archive_or_from_this_checkout_is_a_note_after_the_handover(tmp_path):
    files = {"pub_011": b"a", "pub_012": b"b", "pub_013": b"c"}
    done = {"pub_011": sha(b"a"), "pub_012": "", "pub_014": ""}
    failures, notes = d.compare_migrations(done, [f"{v}|{h}" for v, h in done.items()], repo_of(tmp_path, files))
    assert failures == [] and notes == ["pub_013: in this repository, not in the archive: a recovery applies it next",
                                        "pub_014: recorded in the archive, with no file in this checkout", f"pub_012, pub_014: {FLYWAY_NOTE}"]
    failures, _ = d.compare_migrations(done, [f"pub_011|{sha(b'a')}", "pub_012|"], repo_of(tmp_path, files))   # the manifest lacks a Flyway version
    assert failures and "records ['pub_014|']" in failures[0]


def test_restore_check_judges_the_newest_run_with_key_numbers_when_none_is_named(monkeypatch):
    import restore_check as rc
    seen = []
    monkeypatch.setattr(rc, "psql_in", lambda container, sql=None, **kw: seen.append(sql) or "fill3.2026-11-16" + chr(10))
    assert rc.newest_run_with_key_numbers("c") == "fill3.2026-11-16"
    assert "ORDER BY built_at DESC" in seen[0] and "pub.key_number" in seen[0]
    monkeypatch.setattr(rc, "psql_in", lambda container, sql=None, **kw: "")
    assert rc.newest_run_with_key_numbers("c") is None


# ---- the publication database's drill against a faked Docker ---------------------------------------------------------------------------------

def ok(stdout=b"", stderr=b"", code=0):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


def container_of(cmd):
    return cmd[cmd.index("psql") - 1]


class Daemon:
    """The containers a faked Docker daemon holds, {name: the value of its label pgdt.throwaway}: docker inspect reads the label, docker run adds a container
    with the label it is given, docker rm removes one. `containers` are there before the drill starts."""

    def __init__(self, containers=None):
        self.containers = dict(containers or {})
        self.calls = []

    def lifecycle(self, cmd):
        if cmd[:2] == ["docker", "inspect"]:
            if cmd[-1] in self.containers:
                return ok(self.containers[cmd[-1]].encode() + b"\n")
            return ok(stderr=f"Error: No such object: {cmd[-1]}".encode(), code=1)
        if cmd[:2] == ["docker", "run"]:
            labels = [cmd[i + 1] for i, c in enumerate(cmd) if c == "--label"]
            self.containers[cmd[cmd.index("--name") + 1]] = next((v.split("=", 1)[1] for v in labels if v.startswith("pgdt.throwaway=")), "")
        if cmd[:2] == ["docker", "rm"]:
            self.containers.pop(cmd[-1], None)
        if cmd[:2] == ["docker", "logs"]:
            return ok(b"ready to accept connections\n" * 2)
        return None

    def docker_targets(self):
        """The container each Docker command acted on (docker version and docker ps act on none)."""
        out = []
        for cmd, _ in self.calls:
            if cmd[0] != "docker" or cmd[1] in ("version", "ps"):
                continue
            if "psql" in cmd:
                out.append(container_of(cmd))
            elif cmd[1] == "run":
                out.append(cmd[cmd.index("--name") + 1])
            elif cmd[1] == "cp":
                out.append(cmd[-1].split(":")[0])
            else:
                out.append(cmd[-1] if cmd[1] in ("rm", "logs", "inspect") else cmd[2])
        return out


class Docker(Daemon):
    """subprocess.run for the drill: Docker, the drill's psql sessions and the running database's read-only ones, all faked. It records every command; the
    drill runs no child process."""

    def __init__(self, archived, live=None, containers=None):
        super().__init__(containers)
        self.drill = dict(archived)
        self.live = dict(archived if live is None else live)

    def psql(self, cmd, data):
        container = container_of(cmd)
        sql = cmd[cmd.index("-c") + 1] if "-c" in cmd else (data or b"").decode("utf-8")
        if container != d.DRILL:
            assert container == LIVE and apply_pub.READ_ONLY_OPTIONS in cmd, cmd
        if "to_regclass('metadata.schema_migrations')" in sql:
            return ok(b"t\n")
        if "FROM metadata.schema_migrations" in sql:
            records = self.drill if container == d.DRILL else self.live
            return ok("".join(f"{v}|{h}\n" for v, h in sorted(records.items())).encode())
        if "FROM pg_tables" in sql:
            return ok(b"pub.station\n")
        if sql.startswith("SELECT count(*) FROM"):
            return ok(b"5\n")
        if sql.startswith("-- Roles"):
            return ok()
        raise AssertionError(f"unexpected statement in {container}: {sql[:120]}")

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        assert cmd[0] != sys.executable, f"the drill ran a child process: {cmd}"
        self.calls.append((cmd, env))
        if cmd[:2] == ["docker", "exec"] and "psql" in cmd:
            return self.psql(cmd, input)
        return self.lifecycle(cmd) or ok()


def archived():
    """What an archive taken before migrate_pub_011 records: every migration of this repository but the last, with the hash of its file."""
    return {apply_pub.version_of(f): apply_pub.sha256(f) for f in apply_pub.files() if apply_pub.version_of(f) != PENDING}


def test_a_session_in_the_running_database_is_read_only_and_one_in_the_drill_is_not(monkeypatch):
    seen = []
    monkeypatch.setattr(d.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or ok(b"1\n"))
    d.psql_in(LIVE, "SELECT 1")
    d.psql_in(d.DRILL, "SELECT 1")
    d.psql_run(d.DRILL, b"SELECT 1;", quiet=True, single_transaction=True)
    assert seen[0][:6] == ["docker", "exec", "-i", "-e", apply_pub.READ_ONLY_OPTIONS, LIVE]
    assert seen[1][:4] == ["docker", "exec", "-i", d.DRILL] and "-e" not in seen[1]
    assert seen[2][-4:] == ["-q", "-1", "-f", "-"]
    for container in (LIVE, d.DRILL, WH_LIVE):                 # a writing warehouse session is the drill copy's only
        with pytest.raises(ValueError):
            d.psql_run(container, b"SELECT 1;", write=True)
    assert len(seen) == 3


# ---- the whole drill, faked end to end ------------------------------------------------------------------------------------------------------

def drill(monkeypatch, tmp_path, docker, *args, listed=None):
    archive = tmp_path / "pgdt_pub_20261126_024500.7z"
    archive.write_bytes(b"7z")
    dump = b"PGDMP fake dump"
    manifest = {"image": "postgres:16", "dump_sha256": hashlib.sha256(dump).hexdigest(), "migrations": [f"{v}|{h}" for v, h in sorted((listed or archived()).items())]}

    def open_archive(cmd, timeout, what, secret=False, **kw):
        assert kw["feed"] == b"key\nkey\n" and not [c for c in cmd if c.startswith("-p")], "the key on 7-Zip's stdin, never its command line"
        stage = pathlib.Path(next(c for c in cmd if c.startswith("-o"))[2:])
        (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (stage / "pgdt_pub_20261126_024500.dump").write_bytes(dump)
        (stage / "roles.sql").write_text("-- Roles of the publication database\nCREATE ROLE pub_owner NOLOGIN;\n", encoding="utf-8")
    monkeypatch.setattr(d.ap, "find_seven_zip", lambda: "7z")
    monkeypatch.setattr(d.ap, "read_password", lambda env_file: "key")
    monkeypatch.setattr(d.ap, "run", open_archive)
    monkeypatch.setattr(d.subprocess, "run", docker)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)
    stage = tmp_path / "stage"
    stage.mkdir()
    return d.main(["--archive", str(archive), "--stage", str(stage), "--env-file", str(tmp_path / "key.env"), *args])


def test_the_drill_writes_only_its_own_container_reads_the_running_one_read_only_and_removes_its_own(monkeypatch, tmp_path, capsys):
    docker = Docker(archived())
    assert drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert set(docker.docker_targets()) == {d.DRILL, LIVE}
    for cmd, _ in docker.calls:
        if cmd[0] == "docker" and cmd[1] in ("run", "rm", "cp", "logs", "inspect"):
            assert d.DRILL in " ".join(cmd) and LIVE not in [c.split(":")[0] for c in cmd]
        if cmd[0] == "docker" and "psql" in cmd and container_of(cmd) == LIVE:
            assert apply_pub.READ_ONLY_OPTIONS in cmd and "-1" not in cmd and "-q" not in cmd
    assert docker.calls[-1][0] == ["docker", "rm", "-f", "-v", d.DRILL]
    assert "   note: pub_011: in this repository, not in the archive: a recovery applies it next" in out
    assert "--apply" not in out and docker.drill == archived()                        # #553: a pending migration is a note, never applied here
    assert re.search(r"restore drill clean: 5 rows in 1 tables", out)


def test_the_option_that_applied_pending_migrations_is_gone(capsys):
    with pytest.raises(SystemExit) as e:
        d.main(["--rehearse-pending"])
    assert e.value.code == 2 and not hasattr(d, "rehearse") and not hasattr(d, "apply_pub_on_drill")
    capsys.readouterr()


def test_the_drill_refuses_to_take_its_own_container_for_the_running_database(monkeypatch, capsys):
    monkeypatch.setenv("DT_PUB_CONTAINER", d.DRILL)
    monkeypatch.setattr(d.subprocess, "run", lambda *a, **k: pytest.fail("nothing should run"))
    assert d.main([]) == 1
    out = capsys.readouterr().out
    assert out.startswith("FAIL: DT_PUB_CONTAINER names the drill container pgdt_pub_drill") and out.count("\n") == 1


def test_the_folder_and_the_key_file_are_archive_pubs_host_settings(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)
    monkeypatch.delenv("DT_PUB_BACKUP_DIR", raising=False)
    monkeypatch.setattr(d.ap, "find_seven_zip", lambda: "7z")
    assert d.main([]) == 1
    assert capsys.readouterr().out.startswith("FAIL: DT_PUB_BACKUP_DIR is not set")
    (tmp_path / "pgdt_pub_20261125_024500.7z").write_bytes(b"")
    (tmp_path / "pgdt_pub_20261126_024500.7z").write_bytes(b"")
    (tmp_path / "other.7z").write_bytes(b"")
    assert d.newest_archive(tmp_path).name == "pgdt_pub_20261126_024500.7z"


# ---- the drill containers: only its own, labelled, are started or removed ------------------------------------------------------------------

RUNNING = ("pgdt_pub", "pgdt_pub_prd", "pgdt-prd-kcdb", "pgdt-prd-keycloak", "pgdt_pub_drill2", "pgdt-db", "pgdt_kc_drill_old")


@pytest.mark.parametrize("name", RUNNING)
def test_a_container_without_a_drill_name_is_refused_before_docker_is_asked(monkeypatch, name):
    monkeypatch.setattr(d.subprocess, "run", lambda *a, **k: pytest.fail("Docker must not be asked"))
    assert d.remove_drill(name).startswith(f"refusing to remove {name}: this drill removes only its own containers")


def test_a_drill_named_container_without_the_throwaway_label_is_left_alone(monkeypatch):
    daemon = Daemon({d.DRILL: "", d.KC_DRILL: "false"})
    monkeypatch.setattr(d.subprocess, "run", lambda cmd, **kw: daemon.calls.append((list(cmd), None)) or daemon.lifecycle(list(cmd)) or ok())
    for name in (d.DRILL, d.KC_DRILL):
        assert "does not carry the label pgdt.throwaway=true" in d.remove_drill(name)
    assert not [c for c, _ in daemon.calls if c[1] == "rm"] and set(daemon.containers) == {d.DRILL, d.KC_DRILL}


def test_a_labelled_drill_container_is_removed_with_its_anonymous_volume_and_an_absent_one_is_nothing_to_do(monkeypatch):
    daemon = Daemon({d.KC_DRILL: "true"})
    monkeypatch.setattr(d.subprocess, "run", lambda cmd, **kw: daemon.calls.append((list(cmd), None)) or daemon.lifecycle(list(cmd)) or ok())
    assert d.remove_drill(d.KC_DRILL) is None and d.remove_drill(d.DRILL) is None
    assert [c for c, _ in daemon.calls if c[1] == "rm"] == [["docker", "rm", "-f", "-v", d.KC_DRILL]] and daemon.containers == {}


def test_the_drill_stops_on_an_unlabelled_leftover_and_starts_nothing(monkeypatch, tmp_path, capsys):
    docker = Docker(archived(), containers={d.DRILL: ""})
    assert drill(monkeypatch, tmp_path, docker) == 1
    out = capsys.readouterr().out
    assert out.startswith("FAIL: refusing to remove pgdt_pub_drill: it does not carry the label") and docker.containers == {d.DRILL: ""}
    assert not [c for c, _ in docker.calls if c[:2] in (["docker", "run"], ["docker", "rm"])]


def test_a_drill_container_is_labelled_has_no_network_and_no_port_and_gets_its_password_by_name(monkeypatch, tmp_path):
    docker = Docker(archived())
    assert drill(monkeypatch, tmp_path, docker) == 0
    ((run, env),) = [(c, e) for c, e in docker.calls if c[:2] == ["docker", "run"]]
    assert run[run.index("--label") + 1] == "pgdt.throwaway=true" and run[run.index("--network") + 1] == "none"
    assert "-p" not in run and "--publish" not in run and "-v" not in run and "--volume" not in run and "--mount" not in run
    assert run[run.index("-e") + 1] == "POSTGRES_PASSWORD" and len(env["POSTGRES_PASSWORD"]) == 32 and env["POSTGRES_PASSWORD"] not in " ".join(run)
    assert docker.containers == {}                                                   # removed at the end, with its volume


def test_the_drill_prints_the_archives_age_and_the_time_it_took(monkeypatch, tmp_path, capsys):
    assert drill(monkeypatch, tmp_path, Docker(archived())) == 0
    out = capsys.readouterr().out.splitlines()
    assert re.match(r"archive pgdt_pub_20261126_024500\.7z \(2 bytes, written \d{4}-\d\d-\d\d \d\d:\d\d UTC, 0\.0 h ago\)", out[0])
    assert re.fullmatch(r"restore drill clean: 5 rows in 1 tables; the whole run took \d+ s \(\d+\.\d min\); the archive was 0\.0 h old", out[-1])


def test_the_archives_age_is_from_its_written_time(tmp_path):
    f = tmp_path / "a.7z"
    f.write_bytes(b"")
    import os as _os
    _os.utime(f, (1_800_000_000, 1_800_000_000))
    written, age = d.archive_age(f, now=d.datetime.datetime.fromtimestamp(1_800_000_000 + 9 * 3600, d.datetime.UTC))
    assert written.isoformat() == "2027-01-15T08:00:00+00:00" and age == 9.0


# ---- the Keycloak drill (--keycloak prd) ----------------------------------------------------------------------------------------------------

KC_LIVE = "pgdt-prd-kcdb"
PERSONAL = b"alice@example.test|Alice|Liddell|$2a$10$hashhashhash"          # what a statement that read rows would get: it must never be sent


class KcDocker(Daemon):
    """subprocess.run for the Keycloak drill: docker ps finds the running database by its labels, psql sessions answer the drill's counting statements and
    nothing else, and every other Docker command is the daemon's."""

    def __init__(self, restored=None, live=None, realm=1, users=3, clients=2, restore_code=0, containers=None):
        super().__init__(containers)
        self.restored = dict(restored or {"realm": 2, "client": 14, "user_entity": 4, "credential": 4, "keycloak_role": 30, "user_session": 1})
        self.live = dict(self.restored if live is None else live)
        self.realm, self.users, self.clients, self.restore_code = realm, users, clients, restore_code
        self.statements = []

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        self.calls.append((cmd, env))
        if cmd[:2] == ["docker", "ps"]:
            assert "label=com.docker.compose.project=pgdt_prd" in cmd and "label=com.docker.compose.service=keycloak-db" in cmd
            return ok(KC_LIVE.encode() + b"\n")
        if cmd[:2] == ["docker", "exec"] and "psql" in cmd:
            sql = input.decode("utf-8")
            self.statements.append((container_of(cmd), sql))
            assert cmd[cmd.index("-U") + 1] == "keycloak" and cmd[cmd.index("-d") + 1] == "keycloak"
            counts = self.restored if container_of(cmd) == d.KC_DRILL else self.live
            answers = {d.KC_SQL["tables"]: "".join(f"{t}|{n}\n" for t, n in counts.items()), d.KC_SQL["realm"]: f"{self.realm}\n",
                       d.KC_SQL["users"]: f"{self.users}\n", d.KC_SQL["clients"]: f"{self.clients}\n"}
            return ok(answers[sql].encode() if sql in answers else PERSONAL)
        if cmd[:2] == ["docker", "exec"] and "pg_restore" in cmd:
            err = b'pg_restore: error: could not execute query: ERROR:  duplicate key value violates unique constraint "uk_ru8tt6t700s9v50bu18ws5ha6"\n' \
                  b"DETAIL:  Key (realm_id, username)=(pgdt, alice@example.test) already exists.\n"
            return ok(stderr=err if self.restore_code else b"", code=self.restore_code)
        return self.lifecycle(cmd) or ok()


def kc_drill(monkeypatch, tmp_path, docker, manifest_counts=None, dump=b"PGDMP keycloak", *args):
    archive = tmp_path / "prd-20261204T164500Z.7z"
    archive.write_bytes(b"7z")
    opened = []
    manifest = {"stack": "prd", "store": "postgres", "counts": manifest_counts or {"users": 3, "groups": 1, "clients": 2},
                "files": {"keycloak.dump": {"bytes": len(dump), "sha256": hashlib.sha256(b"PGDMP keycloak").hexdigest()}}}

    def open_archive(cmd, timeout, what, secret=False, **kw):
        assert kw["feed"] == b"key\nkey\n" and not [c for c in cmd if c.startswith("-p")], "the key on 7-Zip's stdin, never its command line"
        opened.append(cmd)
        stage = pathlib.Path(next(c for c in cmd if c.startswith("-o"))[2:])
        (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (stage / "keycloak.dump").write_bytes(dump)
    monkeypatch.setattr(d.ap, "find_seven_zip", lambda: "7z")
    monkeypatch.setattr(d.ap, "read_password", lambda env_file: "key")
    monkeypatch.setattr(d.ap, "run", open_archive)
    monkeypatch.setattr(d.subprocess, "run", docker)
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    stage = tmp_path / "stage"
    stage.mkdir()
    code = d.main(["--keycloak", "prd", "--archive", str(archive), "--stage", str(stage), "--env-file", str(tmp_path / "key.env"), *args])
    return code, opened, stage


def test_the_keycloak_drill_restores_the_newest_dump_into_its_own_container_and_counts_against_the_running_database(monkeypatch, tmp_path, capsys):
    docker = KcDocker()
    code, opened, stage = kc_drill(monkeypatch, tmp_path, docker)
    out = capsys.readouterr().out
    assert code == 0, out
    assert opened[0][-2:] == ["manifest.json", "keycloak.dump"]                    # the export's JSON files are never written out
    assert re.fullmatch(r"Keycloak restore drill of prd clean: 55 rows in 6 tables; the whole run took \d+ s \(\d+\.\d min\); the archive was \d+\.\d h old",
                        out.splitlines()[-1]), out
    assert "   realm pgdt: present; 3 users and 2 clients restored, the archive's export recorded 3 and 2" in out
    assert "   rows restored (running): realm 2 (2), client 14 (14), user_entity 4 (4), credential 4 (4)" in out
    ((run, env),) = [(c, e) for c, e in docker.calls if c[:2] == ["docker", "run"]]
    compose = yaml.safe_load((REPO / "conf" / "gateway" / "compose.yaml").read_text(encoding="utf-8"))["services"]["keycloak-db"]
    assert run[-1] == compose["image"] and run[run.index("--name") + 1] == d.KC_DRILL and run[run.index("--network") + 1] == "none"
    assert env["POSTGRES_USER"] == env["POSTGRES_DB"] == "keycloak" and env["POSTGRES_PASSWORD"] not in " ".join(run)
    assert docker.calls[-1][0] == ["docker", "rm", "-f", "-v", d.KC_DRILL] and docker.containers == {} and not stage.exists()
    assert not [c for c, _ in docker.calls if c[:2] == ["docker", "run"] and any("keycloak/keycloak" in x for x in c)]   # no Keycloak server is started


def test_the_keycloak_drill_never_names_the_running_database_but_in_read_only_sessions(monkeypatch, tmp_path):
    docker = KcDocker()
    kc_drill(monkeypatch, tmp_path, docker)
    assert set(docker.docker_targets()) == {d.KC_DRILL, KC_LIVE}
    for cmd, _ in docker.calls:
        if cmd[0] == "docker" and KC_LIVE in " ".join(cmd):
            assert cmd[:5] == ["docker", "exec", "-i", "-e", apply_pub.READ_ONLY_OPTIONS] and container_of(cmd) == KC_LIVE, cmd
        if cmd[0] == "docker" and "psql" in cmd:
            assert apply_pub.READ_ONLY_OPTIONS in cmd, cmd                                         # the drill copy too: the drill only counts
        if cmd[:2] in (["docker", "run"], ["docker", "rm"], ["docker", "cp"]) or (cmd[:2] == ["docker", "exec"] and "pg_restore" in cmd):
            assert d.KC_DRILL in " ".join(cmd) and KC_LIVE not in " ".join(cmd), cmd


def test_the_keycloak_drill_reads_and_prints_counts_only_never_a_column_of_personal_data(monkeypatch, tmp_path, capsys):
    docker = KcDocker(users=2)                                                     # a failure too: its lines must hold no personal data either
    code, _, _ = kc_drill(monkeypatch, tmp_path, docker)
    out = capsys.readouterr().out
    assert code == 1 and "FAIL: 2 users of the realm pgdt restored, but the archive's export recorded 3" in out
    assert {sql for _, sql in docker.statements} <= set(d.KC_SQL.values()) and len(docker.statements) == 5
    assert all(f"name = '{d.akc.REALM}'" in d.KC_SQL[name] for name in ("realm", "users", "clients"))          # the realm the backup exports
    assert "alice" not in out.lower() and "example.test" not in out and "$2a$" not in out
    for name, sql in d.KC_SQL.items():
        selected = re.match(r"SELECT (.*?) FROM (public\.\w+|pg_tables)", sql).group(1)
        assert selected == "count(*)" or (name == "tables" and selected.startswith("tablename || '|' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n")), name
        assert not re.search(r"\b(username|email|first_name|last_name|secret|secret_data|credential_data|value|hash|salt|password)\b", sql, re.I), name


def test_a_constraint_error_of_the_restore_is_one_line_without_its_key_values(monkeypatch, tmp_path, capsys):
    code, _, _ = kc_drill(monkeypatch, tmp_path, KcDocker(restore_code=1))
    out = capsys.readouterr().out
    assert code == 1 and out.splitlines()[-1].startswith('FAIL: pg_restore failed: pg_restore: error: could not execute query: ERROR:  duplicate key value')
    assert "alice" not in out and "DETAIL" not in out
    assert d.kc_reason("ERROR:  x\nDETAIL:  Key (a)=(b) exists.\n") == "ERROR:  x" and d.kc_reason("ERROR: k (a)=(secret) y") == "ERROR: k (a)=(...) y"


@pytest.mark.parametrize("docker, expected", [
    (dict(realm=0), "the realm pgdt is not in the restored copy"),
    (dict(clients=1), "1 clients of the realm pgdt restored, but the archive's export recorded 2"),
    (dict(restored={"realm": 2, "client": 14, "user_entity": 0, "credential": 4}), "user_entity: no rows in the restored copy"),
    (dict(restored={"realm": 2, "client": 14, "user_entity": 4}), "credential: not in the restored copy"),
])
def test_a_restore_that_is_not_whole_is_a_fail_line_and_the_container_is_still_removed(monkeypatch, tmp_path, capsys, docker, expected):
    docker = KcDocker(**docker)
    code, _, _ = kc_drill(monkeypatch, tmp_path, docker)
    out = capsys.readouterr().out
    assert code == 1 and f"   FAIL: {expected}" in out and "Keycloak restore drill of prd FAILED" in out.splitlines()[-1]
    assert docker.calls[-1][0] == ["docker", "rm", "-f", "-v", d.KC_DRILL] and docker.containers == {}


def test_a_difference_from_the_running_database_is_a_note_not_a_failure():
    restored = {"realm": 2, "client": 14, "user_entity": 4, "credential": 4, "user_session": 1}
    failures, notes = d.compare_keycloak(restored, dict(restored, user_entity=5, user_session=0, event_entity=3), 1, 3, 2, {"users": 3, "clients": 2})
    assert failures == []
    assert notes == ["event_entity: in the running database, not in the restored copy (Keycloak's schema changed since the archive?)",
                     "user_entity: 4 rows restored, 5 in the running database", "user_session: 1 rows restored, 0 in the running database"]
    assert d.compare_keycloak(restored, restored, 1, 3, 2, {})[0] == ["manifest.json records no count of users", "manifest.json records no count of clients"]


def test_a_damaged_dump_is_a_fail_and_nothing_is_started(monkeypatch, tmp_path, capsys):
    docker = KcDocker()
    code, _, _ = kc_drill(monkeypatch, tmp_path, docker, None, b"PGDMP damaged")
    out = capsys.readouterr().out
    assert code == 1 and out.splitlines()[-1] == "FAIL: the sha256 of keycloak.dump does not match manifest.json: the backup is damaged"
    assert not [c for c, _ in docker.calls if c[:2] == ["docker", "run"]]


def test_the_keycloak_drill_restores_a_postgresql_store_only_and_rehearses_nothing(monkeypatch, capsys):
    monkeypatch.setattr(d.subprocess, "run", lambda *a, **k: pytest.fail("nothing should run"))
    assert d.main(["--keycloak", "lan"]) == 1                                       # lan keeps Keycloak in the embedded file store
    assert capsys.readouterr().out.startswith("FAIL: the stack lan keeps Keycloak in the embedded file store (KC_DB dev-file)")
    with pytest.raises(SystemExit) as e:
        d.main(["--keycloak", "prd", "--rehearse-handover"])
    assert e.value.code == 2


def test_the_newest_keycloak_archive_is_the_stacks_by_the_stamp_in_its_name(tmp_path):
    for name in ("prd-20261203T164500Z.7z", "prd-20261204T164500Z.7z", "lan-20261205T164500Z.7z", "prd-20261205T164500Z.7z.partial"):
        (tmp_path / name).write_bytes(b"")
    assert d.newest_archive(tmp_path, d.akc.archive_pattern("prd")).name == "prd-20261204T164500Z.7z"
    with pytest.raises(SystemExit, match="no archive matching"):
        d.newest_archive(tmp_path / "missing", d.akc.archive_pattern("prd"))


# ---- the warehouse of record's restore drill from pgBackRest (--pgbackrest, decision 0062) ------------------------------------------------------

WH_LIVE = "pgdt-db"
WH_STANZA = "pgdt-warehouse"
WH_IMAGE = "pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.1"
WH_REPO_VOLUME = "pgdt-db-pgbackrest"
WH_KEY = "the-repository-key"
GIB = 2 ** 30
WH_INFO = [{"name": WH_STANZA, "status": {"code": 0, "message": "ok"}, "cipher": "aes-256-cbc",
            "backup": [{"label": "20261205-200000F", "type": "full", "timestamp": {"start": 1, "stop": 2}, "info": {"size": 100 * GIB, "repository": {"size": 30 * GIB}}},
                       {"label": "20261206-003000F_20261206-003000D", "type": "diff", "timestamp": {"start": 3, "stop": 4}, "info": {"size": 100 * GIB, "repository": {"size": 3 * GIB}}}]}]
WH_COPY = {"policies": "14", "replay": "1000.0", "registers": "1", "register_rows": "6378"}
WH_RUNNING = {"policies": "14", "replay": "", "registers": "1", "register_rows": "6378"}
WH_SERVER_LOG = b"LOG:  redo done at 0/B1B6430\nFATAL:  recovery ended before configured recovery target was reached\n"
WH_COUNTS = {"canonical.substation_master": 6378, "public_data.flow_measured": 1000}


class WhDocker(Daemon):
    """subprocess.run for the warehouse drill: Docker, pgBackRest and psql in the running warehouse and in the drill copy, all faked, every command recorded."""

    def __init__(self, copy=None, counts_copy=None, counts_live=None, containers=None, copy_down=False):
        super().__init__(containers)
        self.copy, self.counts_copy, self.counts_live = copy or WH_COPY, counts_copy or WH_COUNTS, counts_live or WH_COUNTS
        self.copy_down = copy_down                        # the copy's server stopped after pg_ctl returned: every psql in it fails

    def psql(self, cmd, data):
        container, sql = container_of(cmd), (data or b"").decode("utf-8")
        if container != d.WH_DRILL:
            assert container == WH_LIVE and apply_pub.READ_ONLY_OPTIONS in cmd, f"a write-capable session in {container}"
        elif self.copy_down:
            return ok(stderr=b'psql: error: connection to server on socket "/var/run/postgresql/.s.PGSQL.5432" failed: No such file or directory', code=2)
        counts = self.counts_copy if container == d.WH_DRILL else self.counts_live
        if sql == d.WH_FACTS_SQL:
            facts = self.copy if container == d.WH_DRILL else WH_RUNNING
            return ok("".join(f"{k}|{v}\n" for k, v in facts.items()).encode())
        if sql == d.WH_TABLES_SQL:
            return ok("".join(f"{k}|{v}\n" for k, v in counts.items()).encode())
        if "pg_is_in_recovery" in sql:
            return ok(b"recovery|false\n")
        raise AssertionError(f"unexpected statement in {container}: {sql[:100]}")

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        self.calls.append((cmd, env))
        if cmd[:2] == ["docker", "exec"] and "psql" in cmd:
            return self.psql(cmd, input)
        if cmd[:2] == ["docker", "exec"] and "info" in cmd and "pgbackrest" in cmd:
            assert cmd[:5] == ["docker", "exec", "-u", "postgres", WH_LIVE] and "--output=json" in cmd
            return ok(json.dumps(WH_INFO).encode())
        if cmd[:2] == ["docker", "info"]:
            return ok(b"/docker-root\n")
        if cmd[:2] == ["docker", "inspect"] and "{{.Config.Image}}" in cmd:
            return ok((WH_IMAGE + "\n").encode())
        if cmd[:2] == ["docker", "inspect"] and any("{{range .Mounts}}" in c for c in cmd):
            return ok((WH_REPO_VOLUME + "\n").encode())
        if cmd[:2] == ["docker", "exec"] and "tail" in cmd:
            assert cmd[cmd.index("tail") - 1] == d.WH_DRILL and cmd[-1] == d.WH_SERVER_LOG, "only the copy's server log is read"
            return ok(WH_SERVER_LOG)
        return self.lifecycle(cmd) or ok()


def wh_drill(monkeypatch, tmp_path, docker, free=500 * GIB, *args):
    env = tmp_path / ".env"
    env.write_text(f"BACKUP_ENCRYPT_PASSWORD={WH_KEY}\n", encoding="utf-8")
    monkeypatch.setattr(d.subprocess, "run", docker)
    monkeypatch.setattr(d.shutil, "disk_usage", lambda p: type("U", (), {"free": free})())
    monkeypatch.setattr(d.time, "sleep", lambda s: None)
    return d.main(["--pgbackrest", WH_STANZA, "--container", WH_LIVE, "--env-file", str(env), *args])


def test_the_drill_container_is_throwaway_without_network_or_port_with_the_repository_read_only_and_the_key_by_name_only():
    argv = d.drill_run_argv(WH_IMAGE, WH_REPO_VOLUME)
    assert argv[:2] == ["docker", "run"] and argv[argv.index("--name") + 1] == "pgdt_wh_drill"
    assert argv[argv.index("--label") + 1] == "pgdt.throwaway=true" and argv[argv.index("--network") + 1] == "none"
    assert not {"-p", "--publish", "-P"} & set(argv) and not [a for a in argv if a.startswith("--publish")]
    volumes = [argv[i + 1] for i, a in enumerate(argv) if a in ("-v", "--volume")]
    assert volumes == [f"{WH_REPO_VOLUME}:/var/lib/pgbackrest:ro"], "the repository read-only, and no volume else: the data volume is the image's anonymous one"
    assert "PGBACKREST_REPO1_CIPHER_PASS" in argv and not any(WH_KEY in a for a in argv)
    assert argv[-2:] == [WH_IMAGE, "infinity"] and argv[argv.index("--entrypoint") + 1] == "sleep"


def test_the_restore_recovers_to_the_end_of_the_archive_promotes_and_keeps_archive_mode_off_in_the_copy():
    argv = d.restore_argv(d.WH_DRILL, WH_STANZA)
    assert argv[:5] == ["docker", "exec", "-u", "postgres", "pgdt_wh_drill"] and argv[-1] == "restore"
    assert {"--type=default", "--archive-mode=off", f"--stanza={WH_STANZA}"} <= set(argv)
    assert not any(a.startswith("--target-action") for a in argv)   # pgBackRest refuses it without a target type (exit 31)
    assert not [a for a in argv if a.startswith(("--target=", "--type=time"))], "no recovery target: a quiet archive never reaches one"
    assert "max_connections=200" in d.server_options() and "shared_buffers=2GB" in d.server_options() and "archive_mode=off" in d.server_options()


def test_a_clean_drill_runs_only_in_its_own_container_reads_the_running_one_read_only_and_prints_rto_and_rpo(monkeypatch, tmp_path, capsys):
    docker = WhDocker(copy=dict(WH_COPY, replay=str(time.time() - 900)))       # the copy's last transaction 15 minutes before the drill's start
    assert wh_drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert re.search(r"RTO: restore \d+ s, recovery \d+ s, checks \d+ s, total \d+ s \(.* min\); RPO: 15\.0 min \(the drill's start minus", out), out
    assert "recovery to the end of the archive" in out and not [c for c, _ in docker.calls if "tail" in c], "no log is read on a clean run"
    assert "warehouse restore drill of pgdt-warehouse clean: 7,378 rows in 2 tables" in out and WH_KEY not in out
    calls = [c for c, _ in docker.calls]
    run = next(c for c in calls if c[:2] == ["docker", "run"])
    assert run == d.drill_run_argv(WH_IMAGE, WH_REPO_VOLUME), "the image and the repository volume are the live container's"
    assert calls.index(run) < next(i for i, c in enumerate(calls) if "restore" in c and "pgbackrest" in c) < next(i for i, c in enumerate(calls) if "pg_ctl" in c)
    live_calls = [c for c in calls if WH_LIVE in c and c[:2] == ["docker", "exec"]]
    assert all("info" in c or "psql" in c for c in live_calls), "the running warehouse is only read"
    assert [c for c in calls if c[:2] == ["docker", "rm"]] == [["docker", "rm", "-f", "-v", "pgdt_wh_drill"]] and docker.containers == {}
    assert not any(WH_KEY in " ".join(c) for c in calls)
    assert docker.calls[[c for c, _ in docker.calls].index(run)][1]["PGBACKREST_REPO1_CIPHER_PASS"] == WH_KEY, "by environment, as the key of the drill container"


def test_a_drill_with_less_free_space_than_one_point_two_times_the_database_refuses_and_starts_nothing(monkeypatch, tmp_path, capsys):
    docker = WhDocker()
    assert wh_drill(monkeypatch, tmp_path, docker, free=119 * GIB) == 1
    out = capsys.readouterr().out
    assert out.startswith("FAIL: the free space on Docker's data root, 119.0 GiB, is under 1.2 times the newest backup's database size (100.0 GiB)")
    assert not [c for c, _ in docker.calls if c[:2] in (["docker", "run"], ["docker", "rm"])] and docker.containers == {}
    assert d.space_problem(120 * GIB, 100 * GIB) is None and d.space_problem(None, 1)


def test_the_drill_stops_on_an_unlabelled_leftover_of_its_own_name(monkeypatch, tmp_path, capsys):
    docker = WhDocker(containers={d.WH_DRILL: ""})
    assert wh_drill(monkeypatch, tmp_path, docker) == 1
    assert "refusing to remove pgdt_wh_drill: it does not carry the label" in capsys.readouterr().out and docker.containers == {d.WH_DRILL: ""}
    assert not [c for c, _ in docker.calls if c[:2] in (["docker", "run"], ["docker", "rm"])]


def test_more_rows_in_the_copy_a_missing_table_or_a_wrong_policy_count_fail_and_fewer_rows_is_a_note(monkeypatch, tmp_path, capsys):
    more = dict(WH_COUNTS, **{"public_data.flow_measured": 1001})
    assert wh_drill(monkeypatch, tmp_path, WhDocker(counts_copy=more)) == 1
    assert "public_data.flow_measured: 1,001 rows restored but only 1,000" in capsys.readouterr().out
    assert wh_drill(monkeypatch, tmp_path, WhDocker(counts_copy={"canonical.substation_master": 6378})) == 1
    assert "public_data.flow_measured: not in the restored copy" in capsys.readouterr().out
    fewer = dict(WH_COUNTS, **{"public_data.flow_measured": 990})
    assert wh_drill(monkeypatch, tmp_path, WhDocker(counts_copy=fewer)) == 0
    assert "note: public_data.flow_measured: 10 more rows in the running database" in capsys.readouterr().out
    assert wh_drill(monkeypatch, tmp_path, WhDocker(copy=dict(WH_COPY, policies="13"))) == 1
    assert "13 row-security policies on substation_master and estimation_run in the copy, 14 in the running warehouse" in capsys.readouterr().out


def test_the_judge_fails_on_a_register_that_differs_and_a_replay_later_than_the_drills_start():
    live = WH_RUNNING
    assert d.judge_warehouse(WH_COPY, live, 1000.0, 1100.0, WH_COUNTS, WH_COUNTS) == ([], [])
    failures, _ = d.judge_warehouse(dict(WH_COPY, register_rows="6377"), live, 1000.0, 1100.0, WH_COUNTS, WH_COUNTS)
    assert failures == ["the register has 6377 rows in the copy and 6378 in the running warehouse"]
    # recovery to the end of the archive may replay what the warehouse archived during the drill: a note, never a failure
    failures, notes = d.judge_warehouse(dict(WH_COPY, replay="1000.5"), live, 1000.0, 1100.0, WH_COUNTS, WH_COUNTS)
    assert failures == [] and notes == ["the copy replayed a transaction the warehouse archived during the drill"]
    failures, _ = d.judge_warehouse(dict(WH_COPY, replay="1100.5"), live, 1000.0, 1100.0, WH_COUNTS, WH_COUNTS)
    assert failures == ["the copy's last replayed transaction is later than its promotion"]
    failures, notes = d.judge_warehouse(dict(WH_COPY, replay=""), live, 1000.0, 1100.0, WH_COUNTS, WH_COUNTS)
    assert failures == [] and "no transaction was replayed" in notes[0]


def test_a_failed_psql_in_the_copy_prints_the_tail_of_its_server_log_then_fails_and_removes_the_copy(monkeypatch, tmp_path, capsys):
    docker = WhDocker(copy_down=True)                 # pg_ctl -w returned, then the server stopped (recovery ended early)
    assert wh_drill(monkeypatch, tmp_path, docker) == 1
    lines = capsys.readouterr().out.splitlines()
    calls = [c for c, _ in docker.calls]
    tails = [c for c in calls if "tail" in c]
    assert tails == [["docker", "exec", "-u", "postgres", d.WH_DRILL, "tail", "-n", "30", d.WH_SERVER_LOG]]
    assert calls.index(tails[0]) > next(i for i, c in enumerate(calls) if "pg_ctl" in c)
    log = lines.index(f"   the last 30 lines of {d.WH_SERVER_LOG} in {d.WH_DRILL}:")
    assert lines[log + 2] == "   | FATAL:  recovery ended before configured recovery target was reached"
    assert lines[-1].startswith(f"FAIL: psql failed in {d.WH_DRILL}: ") and "No such file or directory" in lines[-1] and log < len(lines) - 1
    assert [c for c in calls if c[:2] == ["docker", "rm"]] == [["docker", "rm", "-f", "-v", "pgdt_wh_drill"]] and docker.containers == {}
    assert not any(WH_KEY in line for line in lines)


def test_the_options_of_the_warehouse_drill_are_checked_before_anything_runs(capsys):
    for argv in (["--pgbackrest", WH_STANZA], ["--container", WH_LIVE], ["--pgbackrest", WH_STANZA, "--container", WH_LIVE, "--archive", "x.7z"],
                 ["--pgbackrest", WH_STANZA, "--container", WH_LIVE, "--keycloak", "prd"]):
        with pytest.raises(SystemExit) as e:
            d.main(argv)
        assert e.value.code == 2
    assert d.WH_DRILL in d.DRILL_CONTAINERS and d.WH_DRILL == "pgdt_wh_drill"
    assert d.WH_CONNECTIONS in d.dd.SERVER
    capsys.readouterr()


# ---- the rehearsal of the Flyway handover on the warehouse drill copy (--rehearse-handover, #552) --------------------------------------------------

DIGEST = "a" * 64
NEW = [int(f.name.split("_")[1]) for f in d.flyway_migrate.files_above_baseline("warehouse")]
PASSWORD = "s3cret-throwaway-password"
HBA_PATH = "/var/lib/postgresql/data/pg_hba.conf"
HBA_BEFORE = ["local all all trust", "host all dbt_runner all scram-sha-256", "host all all all reject"]   # record_hba.sh's file before #552's line


class HandoverDocker(WhDocker):
    """WhDocker, and the rehearsal's writing sessions in the copy, Flyway's history table, the ledger and the Flyway containers. `applies` are the
    versions the faked first migrate records; `again` is what a second migrate records; `kind` is the ledger's relkind afterwards. `history` is
    Flyway's history the restored copy already holds (none: a copy that predates the handover, without the table)."""

    def __init__(self, applies=None, again=(), kind="v", history=(), **kw):
        super().__init__(**kw)
        self.applies, self.again, self.kind = NEW if applies is None else applies, list(again), kind
        self.history, self.order, self.flyway_env, self.migrates = list(history), [], [], 0
        self.ledger = {"000", "071", "072"} | {f"{v:03d}" for k, v in self.history if k == "SQL"}
        self.hba = "\n".join(HBA_BEFORE) + "\n"        # the record's pg_hba.conf as the restore brings it: no line for pgdt_migrator or pgdt_engine

    def psql(self, cmd, data):
        sql = (data or b"").decode("utf-8")
        if sql in ("SHOW hba_file;", "SELECT pg_reload_conf();", d.dd.hba_rule_sql()):           # dev_database.admit_tcp_roles, in the copy
            assert container_of(cmd) == d.WH_DRILL and apply_pub.READ_ONLY_OPTIONS in cmd and "postgres" in cmd
        if sql == "SHOW hba_file;":
            return ok((HBA_PATH + "\n").encode())
        if sql == "SELECT pg_reload_conf();":
            self.order.append("reload")
            return ok(b"t\n")
        if sql == d.dd.hba_rule_sql():
            lines = self.hba.splitlines()
            good = all(line in lines and lines.index(line) < lines.index(d.dd.HBA_REJECT) for line in d.dd.TCP_ROLE_LINES)
            return ok(b"\n" if good else b"pg_hba.conf has no scram-sha-256 line for pgdt_migrator before the reject\n")
        if container_of(cmd) == d.WH_DRILL and apply_pub.READ_ONLY_OPTIONS not in cmd:          # the one writing session, in the copy only
            assert "-1" in cmd and cmd[:3] == ["docker", "exec", "-i"]
            self.order.append("handover" if sql == d.HANDOVER.read_text(encoding="utf-8") else "password" if "PASSWORD" in sql else sql)
            return ok()
        if sql == d.HAS_HISTORY_SQL:
            return ok(f"history|{'true' if self.history else 'false'}\n".encode())
        if sql == d.HISTORY_SQL:
            assert self.history, "the history table does not exist before the baseline"
            return ok("".join(f"{k}|{v:03d}\n" for k, v in self.history).encode())
        if sql == d.LEDGER_SQL:
            return ok("".join(f"version|{v}\n" for v in sorted(self.ledger)).encode())
        if sql == d.LEDGER_KIND_SQL:
            return ok(f"kind|{self.kind}\n".encode())
        if sql == d.OWNED_SQL:
            return ok(b"canonical|40\nmetadata|9\n")
        return super().psql(cmd, data)

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        if cmd[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in cmd:
            self.calls.append((cmd, env))
            command = cmd[-1]
            self.order.append(command)
            self.flyway_env.append(env)
            if command == "baseline":
                self.history.append(("BASELINE", 72))
            elif command == "validate" and self.history and "-ignoreMigrationPatterns=*:pending" not in cmd:
                pending = [v for v in NEW if ("SQL", v) not in self.history]          # Flyway's validate: a pending file is an error by default
                if pending:
                    return ok(stderr="".join(f"ERROR: Validate failed: Migrations have failed validation\nDetected resolved migration not "
                                             f"applied to database: {v:03d}.\n" for v in pending).encode(), code=1)
            elif command == "migrate":
                new = self.applies if not self.migrates else self.again
                self.migrates += 1
                self.history += [("SQL", v) for v in new]
                self.ledger |= {f"{v:03d}" for v in new}
            return ok(b"Flyway Community Edition " + d.FLYWAY_VERSION.encode() + b"\n")
        if cmd[:5] == ["docker", "exec", "-u", "postgres", d.WH_DRILL] and cmd[5:] == ["cat", HBA_PATH]:
            self.calls.append((cmd, env))
            return ok(self.hba.encode())
        if cmd[:6] == ["docker", "exec", "-i", "-u", "postgres", d.WH_DRILL] and cmd[6:] == ["sh", "-c", d.dd.HBA_WRITE, "sh", HBA_PATH]:
            self.calls.append((cmd, env))
            self.order.append("hba")
            self.hba = input.decode("utf-8")
            return ok()
        return super().__call__(cmd, input, env, **kw)


def handover_drill(monkeypatch, tmp_path, docker):
    monkeypatch.setattr(d, "FLYWAY_DIGEST", DIGEST)
    monkeypatch.setattr(d, "FLYWAY_IMAGE", f"flyway/flyway:{d.FLYWAY_VERSION}@sha256:{DIGEST}")
    monkeypatch.setattr(d.secrets, "token_urlsafe", lambda n: PASSWORD)
    return wh_drill(monkeypatch, tmp_path, docker, 500 * GIB, "--rehearse-handover")


def test_the_handover_rehearsal_is_refused_on_a_drill_without_flyway(monkeypatch):
    # the warehouse's pgBackRest drill and the publication database's drill rehearse a handover (#832); Keycloak and the restic stores have none
    monkeypatch.setattr(d.subprocess, "run", lambda *a, **k: pytest.fail("nothing should run"))
    for argv in (["--keycloak", "prd", "--rehearse-handover"], ["--restic", "airflow", "--rehearse-handover"]):
        with pytest.raises(SystemExit) as e:
            d.main(argv)
        assert e.value.code == 2


def test_the_repository_pins_the_flyway_image_by_digest():
    # 2026-12-11: the pin shipped empty and #552's first rehearsal on ESI stopped at it; CI now refuses an unpinned image instead.
    assert d.flyway_pinned(), "FLYWAY_DIGEST must be the sha256 of flyway/flyway:<FLYWAY_VERSION>'s image index"
    assert d.FLYWAY_IMAGE.endswith("@sha256:" + d.FLYWAY_DIGEST)


def test_the_handover_rehearsal_refuses_an_unpinned_flyway_image_before_anything_runs(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d, "FLYWAY_DIGEST", "")
    docker = HandoverDocker()
    assert wh_drill(monkeypatch, tmp_path, docker, 500 * GIB, "--rehearse-handover") == 1
    assert "is not the sha256 digest of flyway/flyway:" in capsys.readouterr().out and docker.calls == []


def test_the_handover_rehearsal_runs_its_steps_in_order_and_reports_the_versions_applied(monkeypatch, tmp_path, capsys):
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert docker.order == ["handover", "hba", "reload", "password", "info", "baseline", "validate", "migrate", "info", "migrate"]
    calls = [c for c, _ in docker.calls]
    assert next(i for i, c in enumerate(calls) if "pg_ctl" in c) < next(i for i, c in enumerate(calls) if d.FLYWAY_IMAGE in c)
    assert calls[-1] == ["docker", "rm", "-f", "-v", d.WH_DRILL] and docker.containers == {}
    pg_ctl = next(c for c in calls if "pg_ctl" in c)
    assert "listen_addresses=127.0.0.1" in pg_ctl[pg_ctl.index("-o") + 1]
    versions = ", ".join(f"{v:03d}" for v in NEW)
    assert f"handover rehearsal: {versions} applied by Flyway on pgdt_wh_drill" in out and f"Flyway migrate: applied {versions}" in out
    assert "pgdt_migrator owns canonical 40, metadata 9" in out and "Flyway migrate a second time: nothing applied" in out
    assert out.splitlines()[-1].startswith("warehouse restore drill and handover rehearsal of pgdt-warehouse clean")
    assert re.search(r"\d+\. Flyway baseline at 072: \d+ s", out)


def test_the_rehearsal_runs_the_releases_sequence_with_the_releases_flags_after_the_baseline(monkeypatch, tmp_path, capsys):
    # #552's production run of 2026-12-11 stopped at the release's validate, which the rehearsal never ran: it now runs the release's
    # MIGRATE_STEPS after the baseline, each with db/flyway/migrate.py's release_flags, the flags host_tasks.py's `--release` adds.
    spec = importlib.util.spec_from_file_location("host_tasks_for_rehearsal", REPO / "governance" / "host_tasks.py")
    ht = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ht)
    assert all("--release" in ht.migrate_argv(s) for s in ht.MIGRATE_STEPS), "the release passes the flags the rehearsal uses"
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 0
    runs = [c for c, _ in docker.calls if c[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in c]
    commands = [c[-1] for c in runs]
    after = commands[commands.index("baseline") + 1:]
    assert after[:len(ht.MIGRATE_STEPS)] == list(ht.MIGRATE_STEPS) == ["validate", "migrate", "info"]
    for argv in runs:
        assert argv[-1 - len(d.flyway_migrate.release_flags(argv[-1])):-1] == list(d.flyway_migrate.release_flags(argv[-1]))
    validate = runs[commands.index("validate")]
    assert [a for a in validate if a.startswith("-ignoreMigrationPatterns")] == ["-ignoreMigrationPatterns=*:pending"]
    assert not [a for c in runs if c[-1] != "validate" for a in c if "ignoreMigrationPatterns" in a]
    assert re.search(r"\d+\. Flyway validate with the release's flags \(-ignoreMigrationPatterns=\*:pending\): \d+ s", capsys.readouterr().out)


def test_the_rehearsal_fails_where_the_release_would_when_its_validate_does_not_admit_pending(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d.flyway_migrate, "RELEASE_FLAGS", {})
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 1
    out = capsys.readouterr().out
    assert "Flyway validate (the release's, pending admitted) failed (exit 1)" in out and "Detected resolved migration not applied to database" in out
    assert "migrate" not in docker.order and docker.containers == {}


def test_the_rehearsal_admits_the_tcp_roles_in_pg_hba_with_productions_step_after_the_handover_and_before_flyway(monkeypatch, tmp_path, capsys):
    # #552's rehearsal of 2026-12-11: Flyway stopped at `pg_hba.conf rejects connection for host "127.0.0.1", user "pgdt_migrator"`, since the
    # restored data folder carries the record's pg_hba.conf. The drill runs production's own step (`archive_warehouse.py record admit-tcp-roles`).
    ran = []
    real = d.dd.admit_tcp_roles
    monkeypatch.setattr(d.dd, "admit_tcp_roles", lambda docker, container, log, sql: ran.append(container) or real(docker, container, log, sql))
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 0
    assert ran == [d.WH_DRILL]
    assert docker.order.index("handover") < docker.order.index("hba") < docker.order.index("reload") < docker.order.index("password")
    assert docker.order.index("reload") < docker.order.index("info"), "before Flyway's first command"
    assert docker.hba == "\n".join([*HBA_BEFORE[:2], *d.dd.TCP_ROLE_LINES[1:], HBA_BEFORE[2]]) + "\n"
    out = capsys.readouterr().out
    assert "pg_hba.conf admits pgdt_migrator, pgdt_engine and dbt_dev_runner over TCP" in out and "read back through pg_hba_file_rules in pgdt_wh_drill" in out
    assert d.dd.TCP_ROLE_LINES[1].split()[2] == d.flyway_migrate.MIGRATOR_ROLE, "the line names the role Flyway runs as"
    hba_calls = [c for c, _ in docker.calls if "cat" in c or d.dd.HBA_WRITE in c]
    assert len(hba_calls) == 2 and all(d.WH_DRILL in c and WH_LIVE not in c for c in hba_calls), "only the copy's pg_hba.conf is read or written"


def test_a_pg_hba_that_does_not_read_back_stops_the_rehearsal_before_flyway(monkeypatch, tmp_path, capsys):
    docker = HandoverDocker()
    docker.hba = "local all all trust\nhost all dbt_runner all scram-sha-256\n"        # no reject line: not the file record_hba.sh wrote
    assert handover_drill(monkeypatch, tmp_path, docker) == 1
    out = capsys.readouterr().out
    assert f"the TCP roles' pg_hba.conf lines failed on {d.WH_DRILL}" in out and "no line `host all all all reject`" in out
    assert "password" not in docker.order and "info" not in docker.order and docker.containers == {}


def test_flyway_joins_the_copys_network_namespace_and_publishes_no_port(monkeypatch, tmp_path):
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 0
    runs = [c for c, _ in docker.calls if c[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in c]
    assert len(runs) == 6
    for argv in runs:
        assert argv[argv.index("--network") + 1] == "container:pgdt_wh_drill" and argv.count("--network") == 1
        assert not {"-p", "--publish", "-P", "--publish-all"} & set(argv) and not [a for a in argv if a.startswith("--publish")]
        assert f"-url=jdbc:postgresql://127.0.0.1:5432/{d.dd.DEFAULT_DB}" in argv and "-user=pgdt_migrator" in argv
        assert all(argv[i + 1].endswith(":ro") for i, a in enumerate(argv) if a == "--volume")
    live_writes = [c for c, _ in docker.calls if c[:2] == ["docker", "exec"] and WH_LIVE in c and "psql" in c and apply_pub.READ_ONLY_OPTIONS not in c]
    assert live_writes == [], "the running warehouse is only read"


def test_the_throwaway_password_is_in_no_argv_and_no_output(monkeypatch, tmp_path, capsys):
    docker = HandoverDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 0
    assert PASSWORD not in capsys.readouterr().out
    assert not any(PASSWORD in " ".join(c) for c, _ in docker.calls)
    assert docker.flyway_env and all(env[d.FLYWAY_PASSWORD_ENV] == PASSWORD for env in docker.flyway_env)
    assert all(c[c.index(d.FLYWAY_PASSWORD_ENV) - 1] == "-e" for c, _ in docker.calls if d.FLYWAY_IMAGE in c)
    psql_env = [(c, env) for c, env in docker.calls if "psql" in c and d.FLYWAY_PASSWORD_ENV in c]   # the session that sets it reads it by name too
    assert len(psql_env) == 1 and container_of(psql_env[0][0]) == d.WH_DRILL and psql_env[0][1][d.FLYWAY_PASSWORD_ENV] == PASSWORD
    assert PASSWORD not in d.PASSWORD_SQL and f"\\getenv migrator_password {d.FLYWAY_PASSWORD_ENV}\n" in d.PASSWORD_SQL
    monkeypatch.setattr(d.subprocess, "run", lambda *a, **k: ok(stderr=b"ERROR: x\nLINE 1: ALTER ROLE pgdt_migrator PASSWORD 'pw-123'", code=3))
    with pytest.raises(SystemExit) as e:                      # a refused ALTER ROLE echoes its line: the password is blanked
        d.wh_write("ALTER ROLE pgdt_migrator PASSWORD 'pw-123';", "the password", secret="pw-123")
    assert "pw-123" not in e.value.code and "***" in e.value.code


@pytest.mark.parametrize("docker, expected", [
    (dict(applies=NEW[:-1]), "FAIL: Flyway migrate: applied"),
    (dict(again=[999]), "FAIL: Flyway migrate run a second time applied something"),
    (dict(kind="r"), "FAIL: metadata.schema_migrations after the rehearsal: relkind 'r'"),
])
def test_a_rehearsal_that_goes_wrong_fails_naming_its_step_and_removes_the_copy(monkeypatch, tmp_path, capsys, docker, expected):
    docker = HandoverDocker(**docker)
    assert handover_drill(monkeypatch, tmp_path, docker) == 1
    assert expected in capsys.readouterr().out
    assert docker.containers == {} and [c for c, _ in docker.calls][-1] == ["docker", "rm", "-f", "-v", d.WH_DRILL]


def test_a_copy_that_is_not_whole_is_not_rehearsed(monkeypatch, tmp_path, capsys):
    docker = HandoverDocker(copy=dict(WH_COPY, policies="13"))
    assert handover_drill(monkeypatch, tmp_path, docker) == 1
    assert "handover rehearsal: not run, the restore did not come back whole" in capsys.readouterr().out and docker.order == []


# A copy of today's record: handed over on 2026-12-10 (the baseline at 072), then 073 to 080 applied by Flyway; the release carries 081.
FILES_TO_081 = [f for f in d.flyway_migrate.files_above_baseline("warehouse") if int(f.name.split("_")[1]) <= 81]
HANDED_OVER = [("BASELINE", 72), *[("SQL", v) for v in range(73, 81)]]


def release_drill(monkeypatch, tmp_path, docker):
    assert [int(f.name.split("_")[1]) for f in FILES_TO_081] == list(range(73, 82)), "db/ holds 073 to 081"
    monkeypatch.setattr(d.flyway_migrate, "files_above_baseline", lambda target: FILES_TO_081)
    return handover_drill(monkeypatch, tmp_path, docker)


def test_on_a_copy_already_handed_over_only_the_releases_flyway_step_is_rehearsed(monkeypatch, tmp_path, capsys):
    # 2026-12-11: a copy restored after the handover refused handover_warehouse.sql; what the next release needs rehearsed is its pending files.
    returned = []
    real = d.rehearse_handover
    monkeypatch.setattr(d, "rehearse_handover", lambda step, target="warehouse": returned.append(real(step, target)) or returned[-1])
    docker = HandoverDocker(history=HANDED_OVER, applies=[81])
    assert release_drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert returned == [["081"]]
    assert docker.order == ["hba", "reload", "password", "info", "validate", "migrate", "info", "migrate"], "no handover file, no baseline"
    assert "handover" not in docker.order and "baseline" not in docker.order and "pgdt_migrator owns" not in out
    assert docker.history == [*HANDED_OVER, ("SQL", 81)], "the second migrate applied nothing"
    assert f"rehearsal of the release's Flyway step on {d.WH_DRILL}: history at 080, pending 081; Flyway {d.FLYWAY_IMAGE}" in out
    assert "Flyway migrate: applied 081" in out and "Flyway migrate a second time: nothing applied" in out
    assert f"handover rehearsal: 081 applied by Flyway on {d.WH_DRILL}" in out
    assert re.search(r"metadata\.schema_migrations is a view: \d+ rows of before plus 1 of Flyway", out)
    runs = [c for c, _ in docker.calls if c[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in c]
    for argv in runs:
        assert argv[-1 - len(d.flyway_migrate.release_flags(argv[-1])):-1] == list(d.flyway_migrate.release_flags(argv[-1]))
    assert docker.containers == {} and [c for c, _ in docker.calls][-1] == ["docker", "rm", "-f", "-v", d.WH_DRILL]


@pytest.mark.parametrize("history", [
    [("SQL", 73), ("BASELINE", 72)],                                  # the baseline is not the first row
    [("BASELINE", 71), ("SQL", 72)],                                  # a baseline other than the toml's
    [("BASELINE", 72), ("BASELINE", 72), ("SQL", 73)],                # a second baseline row
])
def test_a_copy_whose_history_does_not_start_with_the_one_baseline_row_fails_naming_it(monkeypatch, tmp_path, capsys, history):
    docker = HandoverDocker(history=history, applies=[81])
    assert release_drill(monkeypatch, tmp_path, docker) == 1
    out = capsys.readouterr().out
    assert f"FAIL: Flyway's history on {d.WH_DRILL} does not start with the one baseline row 072" in out
    assert docker.order == [] and docker.containers == {}


def test_on_a_copy_already_handed_over_a_migrate_that_applies_other_than_the_pending_files_fails(monkeypatch, tmp_path, capsys):
    docker = HandoverDocker(history=HANDED_OVER, applies=[])
    assert release_drill(monkeypatch, tmp_path, docker) == 1
    assert "FAIL: Flyway migrate: applied [], expected ['081']" in capsys.readouterr().out and docker.containers == {}


def test_the_flyway_image_is_the_version_the_hosts_install():
    text = (REPO / "orchestration" / "host" / "install_user_env.sh").read_text(encoding="utf-8")
    assert re.search(r"^FLYWAY_VERSION=(\S+)", text, re.M).group(1) == d.FLYWAY_VERSION
    assert d.FLYWAY_IMAGE.startswith(f"flyway/flyway:{d.FLYWAY_VERSION}@sha256:")


# ---- a small store's restic drill (--restic KIND, decision 0071) --------------------------------------------------------------------------------

RESTIC_IMAGE = "pgdt-postgis-h3:16-3.4-h3.4.2.2"
RESTIC_KEY = "the-backups-key-0123"


class FakeResticStore:
    """A db/restic_store.py Store: one recorded snapshot, and dump_into recording the consumer it was given."""

    repository = pathlib.Path("/home/pgdt-svc/pgdt/backups/restic")
    key = RESTIC_KEY

    def __init__(self, snaps, codes=(0, 0)):
        self.snaps, self.codes, self.consumers = snaps, codes, []

    def snapshots(self, kind):
        return self.snaps

    def dump_into(self, kind, consumer):
        self.consumers.append((kind, consumer))
        return self.codes[0], self.codes[1], "restic says no" if self.codes[0] else "", "pg_restore: error: bad" if self.codes[1] else ""


def _restic_drill(monkeypatch, rstore, restored, live):
    """restic_drill with Docker faked: the image of the running container, the drill copy started and removed by name, and the table counts given."""
    calls = []
    monkeypatch.setattr(d, "docker_answers", lambda: calls.append("docker version"))
    monkeypatch.setattr(d, "wh_run", lambda argv, timeout, what, env=None: calls.append(argv) or RESTIC_IMAGE + "\n")
    monkeypatch.setattr(d, "remove_drill", lambda name: calls.append(("remove", name)))
    monkeypatch.setattr(d, "start_drill", lambda name, image, settings: calls.append(("start", name, image, sorted(settings))))
    monkeypatch.setattr(d, "restic_tables", lambda container, spec: calls.append(("count", container)) or (restored if container == "pgdt_airflow_drill" else live))
    a = d.argparse.Namespace(restic="airflow", env_file=None)
    marks = []

    def step(label, since):
        marks.append(label)
        return time.monotonic()

    return d.restic_drill(a, step, store=rstore), calls, marks


def _snapshot(hours_ago):
    import restic_store
    return restic_store.Snapshot("b2b2b2b2", d.datetime.datetime.now(d.datetime.UTC) - d.datetime.timedelta(hours=hours_ago), 5_300_000)


def test_the_restic_drills_argv_restores_from_standard_input_in_its_own_copy_only():
    assert d.restic_restore_argv("airflow") == ["docker", "exec", "-i", "pgdt_airflow_drill", "pg_restore", "-U", "airflow", "-d", "airflow", "--exit-on-error"]
    assert "pgdt_airflow_drill" in d.DRILL_CONTAINERS and "pgdt_airflow_db" not in d.DRILL_CONTAINERS
    assert d.RESTIC_DRILLS["airflow"]["live"] == "pgdt_airflow_db"
    rstore = d.restic_store.Store(RESTIC_KEY, repository="/r", restic="/bin/restic")
    # restic runs on the host, so the argv carries the host's own rendering of its paths (`\bin\restic` on Windows, #924)
    binary, repository = str(pathlib.Path("/bin/restic")), str(pathlib.Path("/r"))
    assert rstore.dump_argv("airflow") == [binary, "--repo", repository, "dump", "latest", "airflow.dump", "--tag", "airflow"]
    assert RESTIC_KEY not in " ".join(rstore.dump_argv("airflow"))


def test_a_clean_restic_drill_starts_its_copy_from_the_live_image_streams_the_dump_counts_both_sides_and_removes_only_its_copy(monkeypatch, capsys):
    rstore = FakeResticStore([_snapshot(3)])
    restored = {"public.dag": 12, "public.task_instance": 900}
    live = {"public.dag": 12, "public.task_instance": 950}
    rc, calls, marks = _restic_drill(monkeypatch, rstore, restored, live)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert ["docker", "inspect", "--format", "{{.Config.Image}}", "pgdt_airflow_db"] in calls
    assert ("start", "pgdt_airflow_drill", RESTIC_IMAGE, ["POSTGRES_DB", "POSTGRES_PASSWORD", "POSTGRES_USER"]) in calls
    assert rstore.consumers == [("airflow", d.restic_restore_argv("airflow"))]
    assert calls.count(("remove", "pgdt_airflow_drill")) == 2 and not [c for c in calls if c[0] == "remove" and c[1] != "pgdt_airflow_drill"]
    assert ("count", "pgdt_airflow_drill") in calls and ("count", "pgdt_airflow_db") in calls
    assert "note: public.task_instance: 50 more rows in the running database" in out
    assert re.search(r"RTO: restore \d+ s, checks \d+ s, total \d+ s .*; RPO: 1\d\d\.\d min", out)
    assert out.rstrip().endswith("restic restore drill of airflow clean: 912 rows in 2 tables") and RESTIC_KEY not in out


@pytest.mark.parametrize("snaps, codes, restored, message", [
    ([], (0, 0), {"public.dag": 1}, "holds no snapshot of airflow"),
    ([None], (1, 0), {"public.dag": 1}, "restic dump of airflow failed (exit 1): restic says no"),
    ([None], (0, 1), {"public.dag": 1}, "pg_restore failed: pg_restore: error: bad"),
    ([None], (-13, 1), {"public.dag": 1}, "pg_restore failed: pg_restore: error: bad"),
    ([None], (0, 0), {"public.dag": 2}, "public.dag: 2 rows restored but only 1 in the running database"),
    ([None], (0, 0), {}, "public.dag: not in the restored copy"),
])
def test_a_failed_restic_drill_says_why_and_still_removes_its_copy(monkeypatch, capsys, snaps, codes, restored, message):
    rstore = FakeResticStore([_snapshot(3) for _ in snaps], codes)
    try:
        rc, calls, _ = _restic_drill(monkeypatch, rstore, restored, {"public.dag": 1})
    except SystemExit as e:                                   # main() prints it as a FAIL line
        assert message in str(e.code)
        return
    out = capsys.readouterr().out
    assert rc == 1 and message in out and calls[-1] == ("remove", "pgdt_airflow_drill")


def test_restic_dying_of_sigpipe_after_a_clean_pg_restore_is_not_a_failure(monkeypatch, capsys):
    """pg_restore stops reading after the archive's last entry, so restic dump can end with SIGPIPE (-13) on a clean restore (the
    first drill on pgdt-svc, 2026-12-15); the row counts judge the copy."""
    rstore = FakeResticStore([_snapshot(3)], (-13, 0))
    rc, calls, _ = _restic_drill(monkeypatch, rstore, {"public.dag": 1}, {"public.dag": 1})
    out = capsys.readouterr().out
    assert rc == 0 and "restic restore drill of airflow clean" in out and calls[-1] == ("remove", "pgdt_airflow_drill")


@pytest.mark.parametrize("argv", [["--restic", "airflow", "--pgbackrest", "s", "--container", "c"], ["--restic", "airflow", "--keycloak", "prd"],
                                  ["--restic", "airflow", "--archive", "x.7z"], ["--restic", "airflow", "--rehearse-handover"], ["--restic", "warehouse"]])
def test_the_restic_drill_goes_with_env_file_only(argv, capsys):
    with pytest.raises(SystemExit) as e:
        d.main(argv)
    assert e.value.code == 2


def test_pgdt_prds_restic_drills_reuse_the_archives_drill_copies_and_pubs_gets_its_roles_and_compares_its_four_schemas(monkeypatch, capsys):
    """Slice 2: keycloak and pub restore into the drill copies of the 7-Zip drills (one at a time in the monthly unit); pub's copy gets grants.yml's
    roles before pg_restore, as roles.sql does in the archive's drill, and only its four schemas are counted on both sides."""
    assert {k: (s["live"], s["drill"]) for k, s in d.RESTIC_DRILLS.items()} == {
        "airflow": ("pgdt_airflow_db", "pgdt_airflow_drill"), "keycloak": ("pgdt-prd-kcdb", d.KC_DRILL), "pub": ("pgdt_pub_prd", d.DRILL)}
    assert d.restic_restore_argv("keycloak") == ["docker", "exec", "-i", "pgdt_kc_drill", "pg_restore", "-U", "keycloak", "-d", "keycloak", "--exit-on-error"]
    assert d.RESTIC_DRILLS["pub"]["schemas"] == d.SCHEMAS and d.RESTIC_DRILLS["pub"]["user"] == d.apply_pub.ADMIN
    out = "pub.station|3\npublic.spatial_ref_sys|8500\ntenancy.member|2\n"
    monkeypatch.setattr(d, "psql_run", lambda container, data, **session: (0, out, ""))
    assert d.restic_tables("pgdt_pub_drill", d.RESTIC_DRILLS["pub"]) == {"pub.station": 3, "tenancy.member": 2}
    assert d.restic_tables("pgdt-prd-kcdb", d.RESTIC_DRILLS["keycloak"]) == {"pub.station": 3, "public.spatial_ref_sys": 8500, "tenancy.member": 2}
    calls, sql = [], []
    monkeypatch.setattr(d, "docker_answers", lambda: None)
    monkeypatch.setattr(d, "wh_run", lambda argv, timeout, what, env=None: RESTIC_IMAGE + "\n")
    monkeypatch.setattr(d, "remove_drill", lambda name: calls.append(("remove", name)))
    monkeypatch.setattr(d, "start_drill", lambda name, image, settings: calls.append(("start", name)))
    monkeypatch.setattr(d, "psql_in", lambda container, text=None, **_: calls.append(("roles", container)) or sql.append(text))
    monkeypatch.setattr(d, "restic_tables", lambda container, spec: {"pub.station": 3})
    rstore = FakeResticStore([_snapshot(2)])
    rc = d.restic_drill(d.argparse.Namespace(restic="pub", env_file=None), lambda label, since: time.monotonic(), store=rstore)
    assert rc == 0 and calls == [("remove", "pgdt_pub_drill"), ("start", "pgdt_pub_drill"), ("roles", "pgdt_pub_drill"), ("remove", "pgdt_pub_drill")]
    assert sql == [d.ap.roles_sql()] and "CREATE ROLE pub_api_ro" in sql[0] and rstore.consumers == [("pub", d.restic_restore_argv("pub"))]
    assert capsys.readouterr().out.rstrip().endswith("restic restore drill of pub clean: 3 rows in 1 tables")


def test_the_rehearsals_statements_name_the_migrator_role_of_migrate_py():
    role = d.flyway_migrate.MIGRATOR_ROLE
    assert d.OWNED_SQL.count(f"'{role}'::regrole") == 3 and f"ALTER ROLE {role} PASSWORD " in d.PASSWORD_SQL


def test_error_first_keeps_the_error_line_when_the_echoed_statement_is_long():
    err = "psql:<stdin>:399: ERROR:  operator is not unique: text || \"char\"\nHINT:  add casts\nQUERY: " + "x" * 5000
    out = d.error_first(err)
    assert out.startswith("psql:<stdin>:399: ERROR:  operator is not unique") and "HINT:" in out and out.endswith("x" * 600)
    assert d.error_first("plain failure") == "plain failure"


FLYWAY_FAILURE = ("ERROR: Migration migrate_073_dbt_c36_inputs.sql failed\n" + "-" * 49 + "\nSQL State  : 3F000\nError Code : 0\n"
                  "Message    : ERROR: schema \"proprietary\" does not exist\n  Where: PL/pgSQL function inline_code_block line 72 at SQL statement\n"
                  "Location   : /flyway/sql/migrate_073_dbt_c36_inputs.sql (/flyway/sql/migrate_073_dbt_c36_inputs.sql)\nLine       : 84\n"
                  "Statement  : DO $$\n" + "  x\n" * 2000 + "END $$\n")


def test_error_first_keeps_flyways_message_sql_state_and_cause_when_the_statement_is_long():
    # 2026-12-11, #552: Flyway's migrate of 073 failed and the drill's tail showed only the end of the echoed DO block.
    out = d.error_first(FLYWAY_FAILURE + "Caused by: Migration migrate_073_dbt_c36_inputs.sql failed")
    head = out.split("\n...\n")[0].splitlines()
    assert "Message    : ERROR: schema \"proprietary\" does not exist" in head and "SQL State  : 3F000" in head
    assert "Caused by: Migration migrate_073_dbt_c36_inputs.sql failed" in head and "Line       : 84" in head
    assert head[0] == "ERROR: Migration migrate_073_dbt_c36_inputs.sql failed"


class FailingMigrateDocker(HandoverDocker):
    """HandoverDocker whose Flyway migrate fails as 073's did in #552's rehearsal: a progress line on stdout, the report on stderr."""

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        if cmd[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in cmd and cmd[-1] == "migrate":
            self.calls.append((cmd, env))
            return ok(stdout=b"Flyway Community Edition " + d.FLYWAY_VERSION.encode() + b"\n", stderr=FLYWAY_FAILURE.encode(), code=1)
        return super().__call__(cmd, input, env, **kw)


def test_a_failed_flyway_command_stops_the_rehearsal_with_flyways_error_lines_first(monkeypatch, tmp_path, capsys):
    docker = FailingMigrateDocker()
    assert handover_drill(monkeypatch, tmp_path, docker) == 1
    out = capsys.readouterr().out
    assert "Flyway migrate failed (exit 1)" in out
    message = out.index("Message    : ERROR: schema \"proprietary\" does not exist")
    assert message < out.index("END $$") and out.index("SQL State  : 3F000") < out.index("END $$")   # before the tail of the echoed DO block
    assert docker.containers == {} and [c for c, _ in docker.calls][-1] == ["docker", "rm", "-f", "-v", d.WH_DRILL]


def test_the_handover_never_concatenates_a_char_column_uncast():
    # 2026-12-11: `text || d.defaclobjtype` (type \"char\") is ambiguous on PostgreSQL 16 and stopped #552's rehearsal.
    sql = (d.HANDOVER).read_text(encoding="utf-8")
    import re as _re
    assert not _re.search(r"\|\|\s*\w+\.defaclobjtype(?!::text)", sql)
    assert not _re.search(r"\w+\.defaclobjtype\s*\|\|", sql)


# ---- the rehearsal of pgdt_pub's Flyway handover on the publication database's drill copy (--rehearse-handover, #832) ---------------------------

PUB_BASE = d.flyway_migrate.baseline_of(d.flyway_migrate.TARGETS["pub"]["config"])
NEW_PUB = [int(d.flyway_migrate.TARGETS["pub"]["pattern"].match(f.name).group(1)) for f in d.flyway_migrate.files_above_baseline("pub")]


class PubHandoverDocker(Docker):
    """Docker, and the pub rehearsal's writing sessions in the copy, Flyway's history table, the ledger and the Flyway containers. `records` is what
    the restored copy's ledger records (the archive's migrations by default)."""

    def __init__(self, records=None, applies=None, kind="v"):
        super().__init__(archived() if records is None else records, live=archived())
        self.applies, self.kind = NEW_PUB if applies is None else applies, kind
        self.history, self.ledger, self.order, self.flyway_env = [], {f"pub_{v:03d}" for v in range(1, PUB_BASE + 1)}, [], []

    def psql(self, cmd, data):
        sql = (data or b"").decode("utf-8")
        if container_of(cmd) == d.DRILL and "-1" in cmd:                                  # the rehearsal's writing sessions, in the copy only
            self.order.append("handover" if sql == d.HANDOVER_PUB.read_text(encoding="utf-8") else "password" if "PASSWORD" in sql else sql)
            return ok()
        if sql in (d.HAS_HISTORY_SQL, d.HISTORY_SQL, d.LEDGER_SQL, d.LEDGER_KIND_SQL, d.OWNED_SQL):
            assert container_of(cmd) == d.DRILL and "pgdt_pub" in cmd, cmd
            if sql == d.HAS_HISTORY_SQL:
                return ok(f"history|{'true' if self.history else 'false'}\n".encode())
            if sql == d.HISTORY_SQL:
                return ok("".join(f"{k}|{v:03d}\n" for k, v in self.history).encode())
            if sql == d.LEDGER_SQL:
                return ok("".join(f"version|{v}\n" for v in sorted(self.ledger)).encode())
            return ok(f"kind|{self.kind}\n".encode() if sql == d.LEDGER_KIND_SQL else b"")
        return super().psql(cmd, data)

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        if cmd[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in cmd:
            self.calls.append((cmd, env))
            command = cmd[-1]
            self.order.append(command)
            self.flyway_env.append(env)
            if command == "baseline":
                self.history.append(("BASELINE", PUB_BASE))
            elif command == "validate" and "-ignoreMigrationPatterns=*:pending" not in cmd and [v for v in NEW_PUB if ("SQL", v) not in self.history]:
                return ok(stderr=b"ERROR: Validate failed: Migrations have failed validation\nDetected resolved migration not applied to database\n", code=1)
            elif command == "migrate" and not [k for k, _ in self.history if k == "SQL"]:
                self.history += [("SQL", v) for v in self.applies]
                self.ledger |= {f"pub_{v:03d}" for v in self.applies}
            return ok(b"Flyway Community Edition " + d.FLYWAY_VERSION.encode() + b"\n")
        return super().__call__(cmd, input, env, **kw)


def pub_handover_drill(monkeypatch, tmp_path, docker):
    monkeypatch.setattr(d, "FLYWAY_DIGEST", DIGEST)
    monkeypatch.setattr(d, "FLYWAY_IMAGE", f"flyway/flyway:{d.FLYWAY_VERSION}@sha256:{DIGEST}")
    monkeypatch.setattr(d.secrets, "token_urlsafe", lambda n: PASSWORD)
    return drill(monkeypatch, tmp_path, docker, "--rehearse-handover")


def test_the_pub_rehearsal_runs_handover_pub_then_the_releases_sequence_with_pub_toml(monkeypatch, tmp_path, capsys):
    assert NEW_PUB, "a pub migration is above pub.toml's baseline"
    docker = PubHandoverDocker()
    assert pub_handover_drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert docker.order == ["handover", "password", "info", "baseline", "validate", "migrate", "info", "migrate"]   # no pg_hba.conf step
    runs = [c for c, _ in docker.calls if c[:2] == ["docker", "run"] and d.FLYWAY_IMAGE in c]
    config = d.flyway_migrate.TARGETS["pub"]["config"]
    for argv in runs:
        assert argv[argv.index("--network") + 1] == f"container:{d.DRILL}" and not [a for a in argv if a.startswith(("-p", "--publish"))]
        assert "-configFiles=/flyway/conf/pub.toml" in argv and f"{config}:/flyway/conf/pub.toml:ro" in argv and config.name == "pub.toml"
        assert "-url=jdbc:postgresql://127.0.0.1:5432/pgdt_pub" in argv and "-user=pgdt_migrator" in argv
        assert argv[-1 - len(d.flyway_migrate.release_flags(argv[-1])):-1] == list(d.flyway_migrate.release_flags(argv[-1]))
    assert [a for a in runs[2] if a.startswith("-ignoreMigrationPatterns")] == ["-ignoreMigrationPatterns=*:pending"] and runs[2][-1] == "validate"
    versions = ", ".join(f"pub_{v:03d}" for v in NEW_PUB)
    assert f"Flyway baseline at pub_{PUB_BASE:03d}" in out and f"handover rehearsal: {versions} applied by Flyway on {d.DRILL}" in out
    assert "handover_pub.sql as " in out and "pg_hba.conf" not in out
    assert out.splitlines()[-1].startswith("restore drill and handover rehearsal clean")
    assert docker.containers == {} and [c for c, _ in docker.calls][-1] == ["docker", "rm", "-f", "-v", d.DRILL]


def test_the_pub_rehearsal_keeps_the_throwaway_password_out_of_every_argv_and_the_output(monkeypatch, tmp_path, capsys):
    docker = PubHandoverDocker()
    assert pub_handover_drill(monkeypatch, tmp_path, docker) == 0
    assert PASSWORD not in capsys.readouterr().out and not any(PASSWORD in " ".join(c) for c, _ in docker.calls)
    assert docker.flyway_env and all(env[d.FLYWAY_PASSWORD_ENV] == PASSWORD for env in docker.flyway_env)
    psql_env = [(c, env) for c, env in docker.calls if "psql" in c and d.FLYWAY_PASSWORD_ENV in c]
    assert len(psql_env) == 1 and container_of(psql_env[0][0]) == d.DRILL and psql_env[0][1][d.FLYWAY_PASSWORD_ENV] == PASSWORD


def test_the_pub_rehearsal_fails_where_the_release_would_and_removes_the_copy(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d.flyway_migrate, "RELEASE_FLAGS", {})
    docker = PubHandoverDocker()
    assert pub_handover_drill(monkeypatch, tmp_path, docker) == 1
    assert "Flyway validate (the release's, pending admitted) failed (exit 1)" in capsys.readouterr().out
    assert "migrate" not in docker.order and docker.containers == {}


@pytest.mark.parametrize("kw, expected", [(dict(applies=[]), "FAIL: Flyway migrate: applied []"),
                                          (dict(kind="r"), "FAIL: metadata.schema_migrations after the rehearsal: relkind 'r'")])
def test_a_pub_rehearsal_that_goes_wrong_fails_naming_its_step(monkeypatch, tmp_path, capsys, kw, expected):
    docker = PubHandoverDocker(**kw)
    assert pub_handover_drill(monkeypatch, tmp_path, docker) == 1
    assert expected in capsys.readouterr().out and docker.containers == {}


@pytest.mark.parametrize("handed_over", [False, True])
def test_step_4_counts_the_versions_flyway_applied_by_presence_on_a_post_handover_archive(monkeypatch, tmp_path, capsys, handed_over):
    # #876: Flyway's rows carry no sha256, so `version || '|' || sha256` made every file above the baseline look pending on a post-handover archive
    above = [f"pub_{v:03d}" for v in NEW_PUB]
    ledger = {apply_pub.version_of(f): apply_pub.sha256(f) for f in apply_pub.files() if int(apply_pub.version_of(f)[4:]) <= PUB_BASE}
    ledger |= dict.fromkeys(above, "") if handed_over else {}                        # the view's Flyway rows, sha256 null, read as ""
    docker = Docker(ledger)
    assert drill(monkeypatch, tmp_path, docker, listed=ledger) == 0
    out = capsys.readouterr().out
    expected = [f"   note: {', '.join(above)}: {FLYWAY_NOTE}"] if handed_over else \
        [f"   note: {v}: in this repository, not in the archive: a recovery applies it next" for v in above]
    assert [line for line in out.splitlines() if line.startswith("   note: pub_")] == expected
    assert f"read {len(ledger)} recorded migrations, {len(above) if handed_over else 0} of them Flyway's" in out
    assert "FAIL" not in out and out.splitlines()[-1].startswith("restore drill clean")


def test_a_pub_copy_that_is_not_whole_is_not_rehearsed(monkeypatch, tmp_path, capsys):
    records = archived()
    records.pop(min(records))                                                         # the copy lacks a migration manifest.json lists
    docker = PubHandoverDocker(records=records)
    assert pub_handover_drill(monkeypatch, tmp_path, docker) == 1
    assert "handover rehearsal: not run, the restore did not come back whole" in capsys.readouterr().out and docker.order == []


def test_the_pub_rehearsal_refuses_an_unpinned_flyway_image_before_anything_runs(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(d, "FLYWAY_DIGEST", "")
    docker = PubHandoverDocker()
    assert drill(monkeypatch, tmp_path, docker, "--rehearse-handover") == 1
    assert "is not the sha256 digest of flyway/flyway:" in capsys.readouterr().out and docker.calls == []


# ---- the major upgrade rehearsal on the warehouse drill copy (--upgrade-to 18, #786) ------------------------------------------------------------------

UP_IMAGE = "pgdt-pg-upgrade:16-to-18"
NEW_IMAGE = "pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest2.60.0"
CONTROLDATA = ("pg_control version number:            1300\nDatabase cluster state:               shut down\n"
               "Bytes per WAL segment:                16777216\nData page checksum version:           0\n")
TEMPLATE = "UTF8|C|C|c"
OLD_EXT = {"plpgsql": "1.0", "postgis": "3.4.2", "postgis_raster": "3.4.2", "h3": "4.2.2", "h3_postgis": "4.2.2"}
NEW_EXT = {"plpgsql": "1.0", "postgis": "3.7.0", "postgis_raster": "3.7.0", "h3": "4.2.3", "h3_postgis": "4.2.3"}


def volumes_of(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a in ("-v", "--volume")]


class UpgradeDocker(WhDocker):
    """WhDocker, and the named throwaway volumes, pg_controldata, the upgraded copy's facts, its writing sessions (the extension updates) and the throwaway
    stanza's info. `stays` are extensions no update moves; `histories` are the database versions the throwaway stanza's info lists."""

    def __init__(self, stays=(), histories=("16", "18"), volumes=None, **kw):
        super().__init__(**kw)
        self.volumes, self.stays, self.histories, self.writes = dict(volumes or {}), set(stays), list(histories), []

    def psql(self, cmd, data):
        sql = (data or b"").decode("utf-8")
        if container_of(cmd) == d.WH_DRILL and apply_pub.READ_ONLY_OPTIONS not in cmd:          # the extension updates, in the copy only
            assert "-1" in cmd
            self.writes.append(sql)
            return ok()
        if sql == d.TEMPLATE_SQL:
            return ok(f"template|{TEMPLATE}\n".encode())
        if sql == d.UPGRADE_SQL:
            have = {e: (NEW_EXT[e] if self.writes and e not in self.stays else v) for e, v in OLD_EXT.items()}
            return ok(("version|180001\n" + "".join(f"ext {e}|{have[e]}|{NEW_EXT[e]}\n" for e in OLD_EXT)).encode())
        return super().psql(cmd, data)

    def __call__(self, cmd, input=None, env=None, **kw):
        cmd = list(cmd)
        if cmd[:2] == ["docker", "volume"]:
            self.calls.append((cmd, env))
            verb, name = cmd[2], cmd[-1]
            if verb == "inspect":
                return ok(self.volumes[name].encode() + b"\n") if name in self.volumes else ok(stderr=f"Error: no such volume: {name}".encode(), code=1)
            if verb == "create":
                self.volumes[name] = cmd[cmd.index("--label") + 1].split("=", 1)[1]
            if verb == "rm":
                assert not self.containers, "a volume is removed only after the containers"
                self.volumes.pop(name)
            return ok()
        if cmd[:2] == ["docker", "exec"] and "pg_controldata" in cmd:
            self.calls.append((cmd, env))
            return ok(CONTROLDATA.encode())
        if cmd[:2] == ["docker", "exec"] and f"--stanza={d.WH_UPGRADE_STANZA}" in cmd and "info" in cmd:
            self.calls.append((cmd, env))
            return ok(json.dumps([{"name": d.WH_UPGRADE_STANZA, "db": [{"id": i + 1, "version": v} for i, v in enumerate(self.histories)]}]).encode())
        return super().__call__(cmd, input, env, **kw)


def upgrade_drill(monkeypatch, tmp_path, docker, free=500 * GIB, *args):
    return wh_drill(monkeypatch, tmp_path, docker, free, "--upgrade-to", "18", "--upgrade-image", UP_IMAGE, "--new-image", NEW_IMAGE, *args)


def test_the_upgrade_containers_are_throwaways_without_network_on_the_named_volume_and_only_the_drill_sees_the_live_repository_read_only():
    drill = d.drill_run_argv(WH_IMAGE, WH_REPO_VOLUME, upgrade=True)
    assert volumes_of(drill) == [f"{WH_REPO_VOLUME}:/var/lib/pgbackrest:ro", "pgdt_wh_drill_data:/var/lib/postgresql/data",
                                 "pgdt_wh_drill_repo:/var/lib/pgbackrest-upgrade"], "the 16 PGDATA is the volume's root, as on the record"
    up = d.wh_argv(d.WH_UPGRADE, UP_IMAGE, [f"{d.WH_VOLUME}:{d.WH_ROOT}"], d.datadir(18), key=False)
    for argv in (drill, up):
        assert argv[argv.index("--label") + 1] == "pgdt.throwaway=true" and argv[argv.index("--network") + 1] == "none"
        assert not [a for a in argv if a in ("-p", "-P") or a.startswith("--publish")] and argv[-1] == "infinity"
    assert volumes_of(up) == ["pgdt_wh_drill_data:/var/lib/postgresql"] and d.WH_KEY_ENV not in up and "PGBACKREST_PG1_PATH=/var/lib/postgresql/18/data" in up
    assert d.WH_UPGRADE in d.DRILL_CONTAINERS and set(d.WH_VOLUMES) == {"pgdt_wh_drill_data", "pgdt_wh_drill_repo"}


def test_initdb_takes_the_old_clusters_encoding_locale_segment_size_and_checksum_setting():
    argv = d.initdb_argv(CONTROLDATA, TEMPLATE, 18)
    assert argv[:3] == ["/usr/lib/postgresql/18/bin/initdb", "-D", "/var/lib/postgresql/18/data"] and argv[argv.index("-U") + 1] == d.dd.SUPERUSER
    assert {"--encoding=UTF8", "--lc-collate=C", "--lc-ctype=C", "--locale-provider=libc", "--wal-segsize=16", "--no-data-checksums"} <= set(argv)
    on = d.initdb_argv(CONTROLDATA.replace("version:           0", "version:           1"), TEMPLATE, 18)
    assert "--data-checksums" in on and "--no-data-checksums" not in on, "18's default is on: a 16 cluster without checksums needs it said"
    for controldata, template in ((CONTROLDATA, "UTF8|und|und|i"), ("Database cluster state: shut down\n", TEMPLATE)):
        with pytest.raises(SystemExit):
            d.initdb_argv(controldata, template, 18)


def test_pg_upgrade_checks_with_link_first_then_links_with_jobs_and_pgbackrest_names_only_the_throwaway_stanza():
    check, run = d.pg_upgrade_argv(18, True), d.pg_upgrade_argv(18, False)
    assert check[:7] == ["docker", "exec", "-u", "postgres", "-w", "/var/lib/postgresql", d.WH_UPGRADE]
    for argv in (check, run):
        pairs = {argv[i]: argv[i + 1] for i in range(len(argv) - 1) if argv[i] in ("-b", "-B", "-d", "-D")}
        assert pairs == {"-b": "/usr/lib/postgresql/16/bin", "-B": "/usr/lib/postgresql/18/bin", "-d": "/var/lib/postgresql/16/data", "-D": "/var/lib/postgresql/18/data"}
        assert "--link" in argv
    assert "--check" in check and "--check" not in run and "--jobs=4" in run
    for text in (" ".join(d.backrest_argv("stanza-create")), d.upgraded_options()):
        assert "--stanza=pgdt-upgrade-drill" in text and "--repo1-path=/var/lib/pgbackrest-upgrade" in text and d.dd.PITR_STANZA not in text
    assert "archive_mode=on" in d.upgraded_options() and "max_connections=200" in d.upgraded_options()
    script = d.move_argv()[-1]
    assert "cd /var/lib/postgresql/data;" in script and "mv -t 16/data" in script and "! -name 16" in script and " cp " not in script


def test_the_extensions_are_updated_where_installed_and_judged_at_the_new_images_default_version():
    assert d.extension_updates({"plpgsql", "postgis", "h3"}) == ["SELECT postgis_extensions_upgrade();", "ALTER EXTENSION h3 UPDATE;"]
    facts = {"version": "180001", "ext postgis": "3.7.0|3.7.0", "ext h3": "4.2.3|4.2.3"}
    assert d.judge_upgrade(facts, 18) == ([], [])
    failures, collations = d.judge_upgrade(dict(facts, version="160010", **{"ext h3": "4.2.2|4.2.3", "collation pub.t.name": "en_US"}), 18)
    assert failures == ["server_version_num is '160010', not 18xxxx", "the extension h3 is at 4.2.2, not the new image's default 4.2.3"]
    assert collations == ["pub.t.name (en_US)"]


def test_the_downtime_is_the_five_steps_of_the_window_with_analyze_and_pgbackrest_apart():
    lines = d.downtime_report({"stop": 3, "move": 0.2, "pg_upgrade": 50, "start": 4, "extension updates": 3, "analyze": 120, "pgbackrest": 900})
    assert lines[0] == "downtime: stop 3 s, move 0 s, pg_upgrade 50 s, start 4 s, extension updates 3 s; total 60 s (1.0 min)"
    assert "ANALYZE" in lines[1] and "120 s" in lines[1] and "900 s" in lines[2]


def test_a_clean_upgrade_rehearsal_runs_its_steps_in_order_and_removes_its_containers_and_volumes(monkeypatch, tmp_path, capsys):
    docker = UpgradeDocker()
    assert upgrade_drill(monkeypatch, tmp_path, docker) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "warehouse restore drill and 16 to 18 upgrade rehearsal of pgdt-warehouse clean: 7,378 rows in 2 tables"
    assert re.search(r"^downtime: stop \d+ s, move \d+ s, pg_upgrade \d+ s, start \d+ s, extension updates \d+ s; total \d+ s", out, re.M)
    assert "columns with an explicit collation other than C or POSIX: none" in out and WH_KEY not in out
    calls = [c for c, _ in docker.calls]

    def first(pred):
        return next(i for i, c in enumerate(calls) if pred(c))
    order = [first(lambda c: c[:3] == ["docker", "volume", "create"]),
             first(lambda c: c[:2] == ["docker", "run"] and WH_IMAGE in c),
             first(lambda c: "restore" in c and "pgbackrest" in c),
             first(lambda c: "stanza-create" in c),
             first(lambda c: "pg_ctl" in c and "stop" in c),
             first(lambda c: c == d.move_argv()),
             first(lambda c: c == ["docker", "rm", "-f", "-v", d.WH_DRILL]),
             first(lambda c: c[:2] == ["docker", "run"] and UP_IMAGE in c),
             first(lambda c: any(a.endswith("/initdb") for a in c)),
             first(lambda c: c == d.pg_upgrade_argv(18, True)),
             first(lambda c: c == d.pg_upgrade_argv(18, False)),
             first(lambda c: c[:2] == ["docker", "run"] and NEW_IMAGE in c),
             first(lambda c: "stanza-upgrade" in c and "--no-online" in c),
             first(lambda c: "pg_ctl" in c and "start" in c and "/var/lib/postgresql/18/data" in c),
             first(lambda c: "vacuumdb" in c),
             first(lambda c: "backup" in c and "--type=full" in c)]
    assert order == sorted(order), order
    assert docker.writes == ["SELECT postgis_extensions_upgrade();", "ALTER EXTENSION h3 UPDATE;", "ALTER EXTENSION h3_postgis UPDATE;"]
    new = next(c for c in calls if c[:2] == ["docker", "run"] and NEW_IMAGE in c)
    assert not [v for v in volumes_of(new) if WH_REPO_VOLUME in v], "the live repository is not mounted where the upgraded copy archives"
    assert all("info" in c or "psql" in c for c in calls if WH_LIVE in c and c[:2] == ["docker", "exec"]), "the running warehouse is only read"
    assert docker.containers == {} and docker.volumes == {}
    removals = [c for c in calls if c[:2] == ["docker", "rm"] or c[1:3] == ["volume", "rm"]]
    assert removals[-3:] == [["docker", "rm", "-f", "-v", d.WH_DRILL], ["docker", "volume", "rm", "pgdt_wh_drill_data"], ["docker", "volume", "rm", "pgdt_wh_drill_repo"]]


@pytest.mark.parametrize("docker, expected", [
    (lambda: UpgradeDocker(stays={"h3"}), "FAIL: the extension h3 is at 4.2.2, not the new image's default 4.2.3"),
    (lambda: UpgradeDocker(histories=("18",)), "FAIL: the throwaway stanza holds the database histories ['18'], not 16 then 18"),
])
def test_an_upgrade_that_goes_wrong_is_a_fail_line_and_everything_is_still_removed(monkeypatch, tmp_path, capsys, docker, expected):
    docker = docker()
    assert upgrade_drill(monkeypatch, tmp_path, docker) == 1
    lines = capsys.readouterr().out.splitlines()
    assert expected in [ln.strip() for ln in lines] and "upgrade rehearsal of pgdt-warehouse FAILED" in lines[-1]
    assert docker.containers == {} and docker.volumes == {}


def test_a_copy_that_is_not_whole_is_not_upgraded_and_an_unlabelled_volume_stops_the_drill_before_anything(monkeypatch, tmp_path, capsys):
    docker = UpgradeDocker(copy=dict(WH_COPY, policies="13"))
    assert upgrade_drill(monkeypatch, tmp_path, docker) == 1
    assert "upgrade rehearsal: not run, the restore did not come back whole" in capsys.readouterr().out
    assert not [c for c, _ in docker.calls if "stanza-create" in c] and docker.volumes == {} and docker.containers == {}
    docker = UpgradeDocker(volumes={d.WH_VOLUME: ""})
    assert upgrade_drill(monkeypatch, tmp_path, docker) == 1
    assert "refusing to remove pgdt_wh_drill_data: it does not carry the label" in capsys.readouterr().out
    assert not [c for c, _ in docker.calls if c[:2] == ["docker", "run"] or c[1:3] in (["volume", "create"], ["volume", "rm"])]
    assert d.remove_drill("pgdt-db-data", volume=True).startswith("refusing to remove pgdt-db-data: this drill removes only its own volumes")


def test_the_upgrade_needs_room_for_a_full_backup_beside_the_copy(monkeypatch, tmp_path, capsys):
    assert upgrade_drill(monkeypatch, tmp_path, UpgradeDocker(), free=125 * GIB) == 1      # 1.2 x 100 GiB plus the 30 GiB full: 150 GiB
    assert "plus a full backup's repository size (30.0 GiB)" in capsys.readouterr().out
    assert d.space_problem(150 * GIB, 100 * GIB, 30 * GIB) is None


def test_the_upgrade_options_go_together_and_with_pgbackrest_only(capsys):
    base = ["--pgbackrest", WH_STANZA, "--container", WH_LIVE]
    for argv in (base + ["--upgrade-to", "18"], base + ["--upgrade-image", UP_IMAGE, "--new-image", NEW_IMAGE],
                 ["--upgrade-to", "18", "--upgrade-image", UP_IMAGE, "--new-image", NEW_IMAGE],
                 base + ["--upgrade-to", "19", "--upgrade-image", UP_IMAGE, "--new-image", NEW_IMAGE],
                 base + ["--upgrade-to", "18", "--upgrade-image", UP_IMAGE, "--new-image", NEW_IMAGE, "--rehearse-handover"],
                 base + ["--build"], ["--build"]):
        with pytest.raises(SystemExit) as e:
            d.main(argv)
        assert e.value.code == 2
    capsys.readouterr()


def test_build_builds_the_rehearsals_three_images_through_build_image_before_anything_is_restored(monkeypatch, tmp_path, capsys):
    docker = UpgradeDocker()
    assert upgrade_drill(monkeypatch, tmp_path, docker, 500 * GIB, "--build") == 0
    out = capsys.readouterr().out
    calls = [c for c, _ in docker.calls]
    builds = [c for c in calls if c[:2] == ["docker", "build"]]
    assert builds == d.build_image.rehearsal_commands("18", UP_IMAGE, NEW_IMAGE)
    assert [b[b.index("-t") + 1] for b in builds] == ["pgdt-postgis-h3:18-3.7-h3.4.2.3", UP_IMAGE, NEW_IMAGE]
    assert builds[-1][builds[-1].index("--build-arg") + 1] == "BASE=pgdt-postgis-h3:18-3.7-h3.4.2.3", "the pgBackRest layer goes on the 18 server just built"
    last_build = calls.index(builds[-1])
    assert last_build < next(i for i, c in enumerate(calls) if "pgbackrest" in c and "info" in c), "built before the drill reads the repository"
    assert all(c[:2] != ["docker", "build"] for c in calls[last_build + 1:])
    assert "$ docker build --no-cache" in out and out.splitlines()[-1].endswith("upgrade rehearsal of pgdt-warehouse clean: 7,378 rows in 2 tables")
    docker = UpgradeDocker()
    assert upgrade_drill(monkeypatch, tmp_path, docker) == 0 and not [c for c, _ in docker.calls if c[:2] == ["docker", "build"]], "no --build, no build"
    capsys.readouterr()


def test_a_build_that_fails_or_a_new_image_tag_it_cannot_build_stops_the_drill_before_anything_is_restored(monkeypatch, tmp_path, capsys):
    class FailingBuild(UpgradeDocker):
        def __call__(self, cmd, input=None, env=None, **kw):
            if list(cmd)[:2] == ["docker", "build"] and "--target" in cmd:
                self.calls.append((list(cmd), env))
                return ok(code=1)
            return super().__call__(cmd, input, env, **kw)
    docker = FailingBuild()
    assert upgrade_drill(monkeypatch, tmp_path, docker, 500 * GIB, "--build") == 1
    assert capsys.readouterr().out.splitlines()[-1] == f"FAIL: docker build of {UP_IMAGE} failed (exit 1)"
    assert len([c for c, _ in docker.calls if c[:2] == ["docker", "build"]]) == 2, "the pgBackRest layer is not built on a failed build"
    assert not [c for c, _ in docker.calls if "pgbackrest" in c or c[:2] == ["docker", "run"]] and docker.containers == {}
    docker = UpgradeDocker()
    assert wh_drill(monkeypatch, tmp_path, docker, 500 * GIB, "--upgrade-to", "18", "--upgrade-image", UP_IMAGE, "--new-image", "pgdt-postgis-h3:16-3.4",
                    "--build") == 1
    assert "is not <name>:18-<versions>-pgbackrest<v>" in capsys.readouterr().out and docker.calls == [], "refused before Docker is asked"


def test_the_policies_are_judged_against_the_running_warehouse_not_a_count_of_the_drill():
    """Migrations add policies (078, 080): the copy holds what the warehouse it was restored from holds, by count and by name."""
    names = "estimation_run.p_a,substation_master.p_b"
    same = dict(WH_COPY, policies="18", policy_names=names)
    live = dict(WH_RUNNING, policies="18", policy_names=names)
    failures, _ = d.judge_warehouse(same, live, 0.0, 2000.0, {}, {})
    assert failures == []
    failures, _ = d.judge_warehouse(dict(same, policy_names="estimation_run.p_a,substation_master.p_c"), live, 0.0, 2000.0, {}, {})
    assert failures == ["the row-security policies on substation_master and estimation_run are not the running warehouse's, by name"]
    assert not hasattr(d, "WH_POLICIES")

def test_a_manifest_written_before_flyways_versions_were_listed_still_passes_with_a_note():
    # Review of #922: an archive taken after the handover but before this fix lists only the sha256 lines; it must not fail the drill.
    done = {"pub_011": "a" * 64, "pub_012": ""}
    repo = {"pub_011": lambda h: "disk", "pub_012": lambda h: "disk"}
    failures, notes = d.compare_migrations(done, ["pub_011|" + "a" * 64], repo)
    assert failures == []
    assert any("pub_012" in n and "predates" in n for n in notes)
    failures, _ = d.compare_migrations(done, ["pub_011|" + "a" * 64, "pub_013|"], repo)
    assert failures and "pub_012|" in failures[0]   # a new-style manifest is still compared in full
