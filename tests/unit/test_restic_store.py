"""restic for the small stores (db/restic_store.py, decision 0071): the key reaches restic only in its environment, the commands are the decision's,
the retention is db/archive_warehouse.py's own numbers, and `snapshots --json` is read as restic writes it."""
import datetime as dt
import json
import os
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "db"))
import archive_warehouse as aw  # noqa: E402
import restic_store as rs  # noqa: E402

KEY = "the-backups-key-0123"
# What `restic snapshots --json` prints (restic 0.17): times with nine digits of a second and an offset, the summary since 0.17.
SNAPSHOTS = [
    {"time": "2026-12-10T03:45:07.123456789+09:00", "tree": "t1", "paths": ["/airflow.dump"], "hostname": "esi", "username": "pgdt-svc",
     "tags": ["airflow"], "id": "a1" * 32, "short_id": "a1a1a1a1", "summary": {"total_bytes_processed": 5_242_880}},
    {"time": "2026-12-11T03:45:09.5Z", "tree": "t2", "paths": ["/airflow.dump"], "hostname": "esi", "username": "pgdt-svc",
     "tags": ["airflow"], "id": "b2" * 32, "short_id": "b2b2b2b2", "summary": {"total_bytes_processed": 5_300_000}},
    {"time": "2026-12-09T03:45:00+09:00", "tree": "t0", "paths": ["/airflow.dump"], "hostname": "esi", "username": "pgdt-svc",
     "tags": ["airflow"], "id": "c3" * 32},
]


class Recorder:
    """archive_warehouse.run's signature: records (argv, timeout, what, secret, env) and answers `snapshots` with SNAPSHOTS."""

    def __init__(self, snapshots=SNAPSHOTS):
        self.calls, self.snapshots = [], snapshots

    def __call__(self, cmd, timeout, what, secret=None, env=None, **_):
        self.calls.append({"argv": cmd, "timeout": timeout, "what": what, "secret": secret, "env": env})
        if "snapshots" in cmd:
            return json.dumps(self.snapshots)
        if "init" in cmd:
            (pathlib.Path(cmd[cmd.index("--repo") + 1]) / "config").parent.mkdir(parents=True, exist_ok=True)
            (pathlib.Path(cmd[cmd.index("--repo") + 1]) / "config").write_text("x", encoding="ascii")
        return ""

    def verbs(self):
        return [c["argv"][3] for c in self.calls]


@pytest.fixture
def restic(tmp_path):
    binary = tmp_path / "bin" / "restic"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\n", encoding="ascii")
    return binary


def store(tmp_path, restic, recorder, base=None):
    return rs.Store(KEY, repository=tmp_path / "repo", restic=restic, runner=recorder, base=base or {"PATH": "/usr/bin"})


def test_the_key_is_in_the_childs_environment_and_on_no_command_line(tmp_path, restic):
    rec = Recorder()
    base = {"PATH": "/usr/bin", "DOCKER_HOST": "unix:///run/user/1/docker.sock", "RESTIC_PASSWORD_FILE": "/elsewhere",
            "RESTIC_PASSWORD_COMMAND": "pass show x", "RESTIC_REPOSITORY": "/another/repo", "RESTIC_PASSWORD": "another-key"}
    s = store(tmp_path, restic, rec, base)
    s.init()
    s.backup("airflow", aw.RESTIC_STORES["airflow"])
    s.forget("airflow", aw.KEEP_DAILY, aw.KEEP_MONTHS)
    s.check()
    s.snapshots("airflow")
    assert rec.verbs() == ["init", "backup", "forget", "check", "snapshots"]
    for call in rec.calls:
        assert not any(KEY in a for a in call["argv"]), call["what"]                              # never an argument
        assert call["env"]["RESTIC_PASSWORD"] == KEY and call["secret"] == KEY                    # the child's environment; cut from errors
        assert call["env"]["DOCKER_HOST"] == base["DOCKER_HOST"] and call["env"]["PATH"] == "/usr/bin"
        assert not {"RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND", "RESTIC_REPOSITORY"} & set(call["env"])
        assert call["argv"][:3] == [str(restic), "--repo", str(tmp_path / "repo")]
    assert "another-key" not in json.dumps([c["env"] for c in rec.calls])


def test_backup_streams_the_dump_command_with_its_kinds_name_and_tag(tmp_path, restic):
    rec = Recorder()
    store(tmp_path, restic, rec).backup("airflow", aw.RESTIC_STORES["airflow"])
    assert rec.calls[0]["argv"][3:] == ["backup", "--stdin-from-command", "--stdin-filename", "airflow.dump", "--tag", "airflow", "--",
                                        "docker", "exec", "pgdt_airflow_db", "pg_dump", "-Fc", "-Z", "0", "-U", "airflow", "airflow"]


def test_forget_check_and_snapshots_are_the_decisions_commands(tmp_path, restic):
    rec = Recorder()
    s = store(tmp_path, restic, rec)
    s.forget("airflow", 7, 12)
    s.check()
    s.snapshots("airflow")
    assert [c["argv"][3:] for c in rec.calls] == [
        ["forget", "--tag", "airflow", "--keep-daily", "7", "--keep-monthly", "12", "--prune"],
        ["check", "--read-data-subset=10%"],
        ["snapshots", "--tag", "airflow", "--json"]]
    assert s.dump_argv("airflow")[3:] == ["dump", "latest", "airflow.dump", "--tag", "airflow"]


def test_the_forget_numbers_are_the_archives_own_constants(tmp_path, restic, monkeypatch, capsys):
    """`archive_warehouse.py restic airflow`: init on the first run only, then backup, snapshots, forget with KEEP_DAILY and KEEP_MONTHS."""
    env_file = tmp_path / "backup.env"
    env_file.write_text(f"POSTGRES_USER=x\n{aw.KEY_NAME}={KEY}\n", encoding="utf-8")
    rec = Recorder()
    monkeypatch.setattr(rs, "RESTIC", restic)
    monkeypatch.setattr(rs, "REPOSITORY", tmp_path / "repo")
    monkeypatch.setattr(rs.aw, "run", rec)
    assert aw.main(["restic", "airflow", "--env-file", str(env_file)]) == 0
    assert rec.verbs() == ["init", "backup", "snapshots", "forget", "snapshots"]
    forget = rec.calls[3]["argv"]
    assert forget[forget.index("--keep-daily") + 1] == str(aw.KEEP_DAILY) == "7"
    assert forget[forget.index("--keep-monthly") + 1] == str(aw.KEEP_MONTHS) == "12"
    out = capsys.readouterr()
    assert "ok: airflow snapshot b2b2b2b2" in out.out and KEY not in out.out + out.err
    rec.calls.clear()
    assert aw.main(["restic", "airflow", "--env-file", str(env_file)]) == 0
    assert rec.verbs() == ["backup", "snapshots", "forget", "snapshots"]                         # the repository is there: no init again


def test_a_failure_is_one_line_without_the_key_and_exit_1(tmp_path, restic, monkeypatch, capsys):
    env_file = tmp_path / "backup.env"
    env_file.write_text(f"{aw.KEY_NAME}={KEY}\n", encoding="utf-8")

    def failing(cmd, timeout, what, secret=None, env=None, **_):
        raise aw.Failure(f"{what} failed (exit 1): Fatal: wrong password {KEY}")

    monkeypatch.setattr(rs, "RESTIC", restic)
    monkeypatch.setattr(rs, "REPOSITORY", tmp_path / "repo")
    monkeypatch.setattr(rs.aw, "run", failing)
    assert aw.main(["restic", "airflow", "--env-file", str(env_file)]) == 1
    out = capsys.readouterr()
    assert "FAILED: restic airflow: restic init" in out.err and KEY not in out.out + out.err
    assert aw.main(["restic", "check", "--env-file", str(env_file)]) == 1                       # no repository yet: nothing to check
    assert "has no config file" in capsys.readouterr().err


def test_no_key_no_binary_or_a_bad_kind_stops_before_restic_runs(tmp_path, restic):
    env_file = tmp_path / "backup.env"
    env_file.write_text("POSTGRES_USER=x\n", encoding="utf-8")
    with pytest.raises(aw.Failure, match="is not set"):
        rs.read_key(env_file)
    rec = Recorder()
    with pytest.raises(aw.Failure, match="restic was not found"):
        rs.Store(KEY, repository=tmp_path / "repo", restic=tmp_path / "nothing", runner=rec).check()
    with pytest.raises(aw.Failure, match="not a plain lower-case name"):
        store(tmp_path, restic, rec).backup("../x", ["true"])
    with pytest.raises(aw.Failure, match="keep at least one"):
        store(tmp_path, restic, rec).forget("airflow", 0, 12)
    assert rec.calls == []


def test_snapshots_json_is_read_oldest_first_with_aware_times_and_sizes():
    snaps = rs.parse_snapshots(json.dumps(SNAPSHOTS))
    assert [s.id for s in snaps] == ["c3c3c3c3", "a1a1a1a1", "b2b2b2b2"]
    assert snaps[-1].time == dt.datetime(2026, 12, 11, 3, 45, 9, 500000, tzinfo=dt.UTC)
    assert snaps[1].time == dt.datetime(2026, 12, 10, 3, 45, 7, 123456, tzinfo=dt.timezone(dt.timedelta(hours=9)))
    assert (snaps[0].size, snaps[-1].size) == (None, 5_300_000)
    assert rs.parse_snapshots("[]") == [] and rs.parse_snapshots("") == []
    with pytest.raises(ValueError):
        rs.parse_snapshots('{"not": "a list"}')


@pytest.mark.skipif(os.name == "nt" or shutil.which("sh") is None, reason="a POSIX shell stands in for restic")
def test_dump_into_streams_the_snapshot_into_the_consumer_and_keeps_the_key_off_the_command_line(tmp_path):
    seen = tmp_path / "seen"
    fake = tmp_path / "restic"
    fake.write_text(f'#!/bin/sh\necho "$@" > {seen}\n[ "$RESTIC_PASSWORD" = {KEY} ] && echo key-in-env >> {seen}\n'
                    f'printf "PGDMP the dump bytes"\necho "a warning naming {KEY}" >&2\n', encoding="ascii")
    fake.chmod(0o755)
    out = tmp_path / "restored"
    s = rs.Store(KEY, repository=tmp_path / "repo", restic=fake, base=dict(os.environ))
    source, sink, err, _ = s.dump_into("airflow", ["sh", "-c", f"cat > {out}"])
    assert (source, sink) == (0, 0) and out.read_bytes() == b"PGDMP the dump bytes"
    assert seen.read_text(encoding="ascii").splitlines() == [f"--repo {tmp_path / 'repo'} dump latest airflow.dump --tag airflow", "key-in-env"]
    assert KEY not in err and "***" in err


def test_the_wrapper_and_its_callers_agree_on_the_repository_and_the_binary():
    assert rs.REPOSITORY == pathlib.Path.home() / "pgdt" / "backups" / "restic"
    assert rs.RESTIC == pathlib.Path.home() / ".local" / "bin" / "restic"
    assert rs.CHECK_SUBSET == "10%" and rs.KEY_ENV == "RESTIC_PASSWORD"
    assert aw.RESTIC_STORES == {"airflow": ["docker", "exec", "pgdt_airflow_db", "pg_dump", "-Fc", "-Z", "0", "-U", "airflow", "airflow"],
                                "keycloak": ["docker", "exec", "pgdt-prd-kcdb", "pg_dump", "-Fc", "-Z", "0", "-U", "keycloak", "keycloak"]}


def test_the_pub_store_dumps_the_7zip_backups_schemas_as_apply_pubs_role_from_pgdt_pub_prd(tmp_path, restic, monkeypatch):
    """Slice 2 (pgdt-prd): `restic pub` streams pg_dump of the four schemas archive_pub.py backs up, as apply_pub's administrative role (a named
    setting, decision 0023), from the production container; the keycloak and pub kinds are the units' own (conf/deploy/host_tasks.yaml)."""
    sys.path.insert(0, str(ROOT / "db" / "pub"))
    import apply_pub
    import archive_pub

    assert aw.PUB_SCHEMAS == archive_pub.SCHEMAS
    env_file = tmp_path / "backup.env"
    env_file.write_text(f"{aw.KEY_NAME}={KEY}\n", encoding="utf-8")
    rec = Recorder()
    monkeypatch.setattr(rs, "RESTIC", restic)
    monkeypatch.setattr(rs, "REPOSITORY", tmp_path / "repo")
    monkeypatch.setattr(rs.aw, "run", rec)
    assert aw.main(["restic", "pub", "--env-file", str(env_file)]) == 0
    backup = rec.calls[1]["argv"]
    assert backup[backup.index("--") + 1:] == ["docker", "exec", "pgdt_pub_prd", "pg_dump", "-Fc", "-Z", "0", "-U", apply_pub.ADMIN, "-d", "pgdt_pub",
                                               "-n", "pub", "-n", "pub_internal", "-n", "metadata", "-n", "tenancy"]
    assert backup[backup.index("--stdin-filename") + 1] == "pub.dump" and backup[backup.index("--tag") + 1] == "pub"
    for unit, kind in (("pgdt-prd-keycloak-restic.service", "keycloak"), ("pgdt-prd-pub-restic.service", "pub")):
        assert f"db/archive_warehouse.py restic {kind} --log %h/pgdt/logs/restic_{kind}.log" in (ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8"), unit
