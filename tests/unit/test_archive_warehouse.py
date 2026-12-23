"""The warehouse database's nightly backup (db/archive_warehouse.py), with subprocess faked: no Docker, no database, no 7-Zip.

The fake answers each command the script runs (docker version, inspect, exec pg_dump, cp, exec rm, 7z a, 7z t) and writes the files
the real ones would. Every failure path must return 1 with one FAILED line, leave no archive, and leave the older archives alone
(incident of 2026-11-26: Docker was down at 02:00, nothing was written, and the task still reported 0)."""
import datetime as dt
import io
import os
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db"))
import archive_warehouse as w  # noqa: E402

from dt import config  # noqa: E402

KEY = "k3y-Not-For-Print"
FLOOR = 1000
ARCHIVE = re.compile(r"^lab_database_\d{8}_\d{6}\.7z$")
ROLES_SQL = """--
-- PostgreSQL database cluster dump
--

CREATE ROLE pgdt_platform;
ALTER ROLE pgdt_platform WITH NOSUPERUSER INHERIT NOCREATEROLE NOCREATEDB LOGIN NOREPLICATION NOBYPASSRLS;
CREATE ROLE postgres;
ALTER ROLE postgres WITH SUPERUSER INHERIT CREATEROLE CREATEDB LOGIN REPLICATION BYPASSRLS;
GRANT pgdt_platform TO dbt_runner GRANTED BY postgres;
"""


def step_of(cmd):
    if cmd[0] == "icacls":
        return "icacls"                                  # the working copy restricted on Windows (private_staging)
    if cmd[0] == "docker":
        if cmd[1] == "exec":
            return "pg_dump" if "pg_dump" in cmd else "pg_dumpall" if "pg_dumpall" in cmd else "rm"
        if cmd[1] == "cp" and cmd[3].endswith(w.GLOBALS_SUFFIX):
            return "cp roles"
        return cmd[1]                                    # version, inspect, cp
    return f"7z {cmd[1]}"


class FakeRun:
    """Stands in for subprocess.run. `fail` maps a step to a return code, an exception class or 'empty' (7z a writes nothing)."""

    def __init__(self, dump_bytes=4000, archive_bytes=3000, fail=None, state="true", roles_sql=None):
        self.dump_bytes, self.archive_bytes, self.fail, self.state = dump_bytes, archive_bytes, fail or {}, state
        self.roles_sql = ROLES_SQL if roles_sql is None else roles_sql
        self.calls = []
        self.archived = {}                               # what 7z a was handed: name -> the bytes on disk at that moment

    def __call__(self, cmd, **kw):
        self.calls.append((list(cmd), kw))
        step = step_of(cmd)
        how = self.fail.get(step)
        if how is subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        if isinstance(how, type) and issubclass(how, BaseException):
            raise how(cmd[0])
        if isinstance(how, int):
            if step in ("cp", "cp roles"):               # a copy cut short leaves part of the file
                pathlib.Path(cmd[3]).write_bytes(b"x" * 10)
            return subprocess.CompletedProcess(cmd, how, b"", f"boom for {step} -p{KEY}".encode())
        out = b""
        if step == "version":
            out = b"27.3.1\n"
        elif step == "inspect":
            out = f"{self.state}\n".encode()
        elif step == "cp":
            pathlib.Path(cmd[3]).write_bytes(b"d" * self.dump_bytes)
        elif step == "cp roles":
            pathlib.Path(cmd[3]).write_bytes(self.roles_sql.encode("utf-8"))
        elif step == "7z a":
            partial = next(a for a in cmd if a.endswith(".7z.partial"))
            for a in cmd[cmd.index(partial) + 1:]:
                self.archived[a] = (pathlib.Path(kw["cwd"]) / a).read_bytes()
            if how != "empty":
                (pathlib.Path(kw["cwd"]) / partial).write_bytes(b"z" * self.archive_bytes)
        return subprocess.CompletedProcess(cmd, 0, out, b"")


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A .env with the key, an empty backup folder, a fake 7-Zip on PGDT_SEVEN_ZIP, the two host settings in the environment (conftest
    points PGDT_HOST_ENV at a missing file, so this host's own settings are never read), a deployment config of its own, and a temp
    folder of its own for the POSIX working copy (private_staging), outside the backup folder."""
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(w.tempfile, "tempdir", str(temp))
    env = tmp_path / ".env"
    env.write_text(f"# comment\nPOSTGRES_USER=postgres\nPOSTGRES_DB=lab_database\n {w.KEY_NAME} = {KEY} \n", encoding="utf-8")
    seven = tmp_path / "bin" / "7z.exe"
    seven.parent.mkdir()
    seven.write_bytes(b"")
    monkeypatch.setenv(w.SEVEN_ZIP_ENV, str(seven))
    folder = tmp_path / "out"
    monkeypatch.setenv(w.ENV_FILE_SETTING, str(env))
    monkeypatch.setenv(w.DIR_SETTING, str(folder))
    deploy = {"database": {"container": "pgdt-db", "name": "lab_database", "user": "postgres"}, "backup": {"min_bytes": FLOOR}}
    monkeypatch.setattr(config, "deploy", lambda: deploy)
    fake = FakeRun()
    monkeypatch.setattr(w.subprocess, "run", fake)
    return {"env": env, "folder": folder, "fake": fake, "deploy": deploy, "tmp": tmp_path, "temp": temp,
            "args": ["--env-file", str(env), "--dir", str(folder), "--container", "pgdt-db", "--min-bytes", str(FLOOR)]}


def failed_lines(text):
    return [line for line in text.splitlines() if line.startswith("FAILED:")]


def steps_of(fake):
    """The steps a run took, without the icacls of the Windows working copy (it runs on Windows only)."""
    return [s for s in (step_of(c) for c, _ in fake.calls) if s != "icacls"]


def plain_files(root):
    """Every plain dump or roles file under `root`, the backup folder and the temp folder included."""
    return [p for p in pathlib.Path(root).rglob("*") if p.name.endswith((".dump", w.GLOBALS_SUFFIX))]


def test_a_good_night_writes_one_encrypted_archive_and_no_plain_dump(host, capsys):
    assert w.main(host["args"]) == 0
    names = sorted(p.name for p in host["folder"].iterdir())
    assert len(names) == 1 and ARCHIVE.fullmatch(names[0]), names          # no .dump, no .partial, no probe left
    assert steps_of(host["fake"]) == ["version", "inspect", "pg_dump", "pg_dumpall", "cp roles", "cp", "rm", "7z a", "7z t"]
    assert not plain_files(host["tmp"]) and not list(host["temp"].iterdir()), "the working copy is gone after a good night"
    out = capsys.readouterr()
    assert "ok: " in out.out and names[0] in out.out and KEY not in out.out + out.err and not failed_lines(out.err)


def test_every_command_is_an_argument_list_with_a_timeout_no_shell_and_no_window(host):
    assert w.main(host["args"]) == 0
    for cmd, kw in host["fake"].calls:
        assert isinstance(cmd, list) and "shell" not in kw and kw["timeout"] > 0
        assert kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        assert ("stdin" not in kw) if step_of(cmd).startswith("7z") else (kw["stdin"] is subprocess.DEVNULL and "input" not in kw)
    by_step = {step_of(c): (c, kw) for c, kw in host["fake"].calls}
    assert by_step["pg_dump"][0][:4] == ["docker", "exec", "pgdt-db", "pg_dump"] and "-Fc" in by_step["pg_dump"][0]
    assert by_step["pg_dump"][1]["timeout"] == 3600 and by_step["version"][1]["timeout"] == 60 and by_step["cp"][1]["timeout"] == 1800
    seven_a = by_step["7z a"][0]
    assert "-mhe=on" in seven_a and "-t7z" in seven_a and "-p" in seven_a and seven_a[-3].endswith(".7z.partial")


def test_the_key_is_never_on_a_command_line_and_reaches_7zip_on_its_standard_input(host):
    """On a shared server every account can read another's command lines; the key goes to 7-Zip on its stdin, in a session of its own
    under POSIX (no terminal to read from instead)."""
    assert w.main(host["args"]) == 0
    assert host["fake"].calls and not [cmd for cmd, _ in host["fake"].calls if any(KEY in a for a in cmd)]
    sevens = [(cmd, kw) for cmd, kw in host["fake"].calls if step_of(cmd).startswith("7z")]
    assert [step_of(cmd) for cmd, _ in sevens] == ["7z a", "7z t"]
    for cmd, kw in sevens:
        assert kw["input"] == f"{KEY}\n{KEY}\n".encode("ascii") and kw["start_new_session"] is (os.name != "nt")
        assert not [a for a in cmd if a.startswith("-p") and a != "-p"], "a bare -p makes 7-Zip ask; nothing follows it in the argument"
    assert "-p" in sevens[0][0] and "-p" not in sevens[1][0], "7z t asks for the key of an encrypted archive by itself"
    assert all("input" not in kw for cmd, kw in host["fake"].calls if not step_of(cmd).startswith("7z"))


@pytest.mark.parametrize("key", ["caf" + chr(0xE9) + "-key", "tab\tkey", "", chr(0x5BC6) + chr(0x7801)])
def test_a_key_7zip_would_decode_differently_from_its_standard_input_is_refused_without_showing_it(key):
    """7-Zip decodes a key on stdin by the console code page: a non-ASCII key would make an archive that the same key typed on a command
    line does not open (seen with 7-Zip 26.02 on Windows)."""
    with pytest.raises(w.Failure, match="must be printable ASCII") as e:
        w.key_stdin(key)
    assert not key or key not in str(e.value)
    assert w.key_stdin("Plain-key 1!~") == b"Plain-key 1!~\nPlain-key 1!~\n"


class _Out(io.StringIO):
    def __init__(self, tty=False):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


def test_print_key_writes_the_key_read_env_reads_once_and_never_to_a_terminal(tmp_path):
    """--print-key (the off-site copy check of pgdt-svc, #486) hands `7zz t` the key the backup encrypted with: read_env's, on one line."""
    env_file = tmp_path / "host.env"
    env_file.write_bytes(b"\xef\xbb\xbfBACKUP_ENCRYPT_PASSWORD = old\r\nBACKUP_ENCRYPT_PASSWORD =  " + KEY.encode() + b"  \r\n")
    out = _Out()
    w.print_key(env_file, out)
    assert out.getvalue() == f"{w.read_env(env_file)[w.KEY_NAME]}\n" == f"{KEY}\n"
    with pytest.raises(w.Failure, match="never to a terminal"):
        w.print_key(env_file, _Out(tty=True))
    env_file.write_text("POSTGRES_DB=lab_database\n", encoding="utf-8")
    with pytest.raises(w.Failure, match="is not set"):
        w.print_key(env_file, _Out())
    env_file.write_text("BACKUP_ENCRYPT_PASSWORD=caf" + chr(0xE9) + "\n", encoding="utf-8")
    with pytest.raises(w.Failure, match="must be printable ASCII"):
        w.print_key(env_file, _Out())


def test_print_key_from_the_command_line_is_one_failed_line_and_exit_1_on_no_env_file(tmp_path, capsys):
    assert w.main(["--print-key", "--env-file", str(tmp_path / "absent.env")]) == 1
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("FAILED: --print-key: the .env file ") and err.count("\n") == 1


def test_the_names_are_those_of_backup_ps1():
    assert w.archive_name("lab_database", dt.datetime(2026, 11, 26, 2, 0, 3)) == "lab_database_20261126_020003"
    p = w.name_pattern("lab_database")
    assert p.match("lab_database_20261126_020003.7z") and p.match("lab_database_20261126_020003.dump")
    for other in ("lab_database_20261126_020003.7z.partial", "pgdt_pub_20261126_020003.7z", "lab_database_x.7z", "lab_databaseX20261126_020003.7z"):
        assert not p.match(other)


def test_the_warehouse_archives_are_read_under_both_of_its_names_until_the_rename(monkeypatch):
    """#1373: with PGDT_DB_NAME set, the archives of either name are read (judged and retained), whichever name the writer was given."""
    monkeypatch.setenv("PGDT_DB_NAME", "lab_database")
    for db in ("pgdt_db", "lab_database"):
        p = w.name_pattern(db)
        assert p.match("pgdt_db_20261126_020003.7z") and p.match("lab_database_20261126_020003.dump"), db
        assert not p.match("pgdt_pub_20261126_020003.7z") and not p.match("airflow_20261126_020003.7z"), db
    monkeypatch.delenv("PGDT_DB_NAME")
    assert not w.name_pattern("pgdt_db").match("lab_database_20261126_020003.7z")
    assert w.name_pattern("pgdt_airflow_db").match("pgdt_airflow_db_20261126_020003.7z")


def test_the_database_name_comes_from_the_env_file(host):
    host["env"].write_text(f"POSTGRES_DB=warehouse\n{w.KEY_NAME}={KEY}\n", encoding="utf-8")
    assert w.main(host["args"]) == 0
    names = [p.name for p in host["folder"].iterdir()]
    assert len(names) == 1 and re.fullmatch(r"warehouse_\d{8}_\d{6}\.7z", names[0])


def test_the_folder_and_the_env_file_are_host_settings_and_backup_dir_in_the_env_file_is_not_read(host, tmp_path):
    ignored = tmp_path / "from_dotenv"
    host["env"].write_text(f"BACKUP_DIR={ignored}\n{w.KEY_NAME}={KEY}\n", encoding="utf-8")
    assert (w.DIR_SETTING, w.ENV_FILE_SETTING) == ("DT_BACKUP_DIR", "PGDT_BACKUP_ENV_FILE")   # the names check_backup_fresh.py and archive_pub.py read
    assert w.main([]) == 0                                                   # the .env and the folder from the host settings, the floor from the config
    assert len([p for p in host["folder"].iterdir() if ARCHIVE.fullmatch(p.name)]) == 1 and not ignored.exists()


def test_the_host_env_file_names_them_when_the_environment_does_not(host, monkeypatch, tmp_path):
    other = tmp_path / "from_host_env"
    host_env = tmp_path / "host.env"
    host_env.write_text(f"{w.DIR_SETTING}={other}   # a comment\n{w.ENV_FILE_SETTING}={host['env']}\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.delenv(w.DIR_SETTING)
    monkeypatch.delenv(w.ENV_FILE_SETTING)
    assert w.main([]) == 0
    assert len([p for p in other.iterdir() if ARCHIVE.fullmatch(p.name)]) == 1 and not host["folder"].exists()


@pytest.mark.parametrize("unset", ["DT_BACKUP_DIR", "PGDT_BACKUP_ENV_FILE"])
def test_an_unset_host_setting_stops_before_docker_and_names_it(host, capsys, monkeypatch, unset):
    monkeypatch.delenv(unset)
    assert w.main([]) == 1
    line = failed_lines(capsys.readouterr().err)[0]
    assert f"{unset} is not set" in line and "--env-file and --dir name others for one run" in line
    assert host["fake"].calls == []


def test_the_floor_refuses_a_missing_or_small_file(tmp_path):
    f = tmp_path / "a.7z"
    with pytest.raises(w.Failure, match="is missing"):
        w.at_least(f, 10, "the archive")
    f.write_bytes(b"x" * 9)
    with pytest.raises(w.Failure, match="9 bytes, under the floor of 10"):
        w.at_least(f, 10, "the archive")
    f.write_bytes(b"x" * 10)
    assert w.at_least(f, 10, "the archive") == 10


FAILURES = {
    "docker CLI missing": ({"version": FileNotFoundError}, "was not found"),
    "docker daemon down": ({"version": 1}, "docker version (the Docker daemon does not answer) failed (exit 1)"),
    "docker daemon hung": ({"version": subprocess.TimeoutExpired}, "did not finish in 60 s"),
    "container missing": ({"inspect": 1}, "the container is missing"),
    "pg_dump error": ({"pg_dump": 1}, "pg_dump failed (exit 1)"),
    "pg_dump hung": ({"pg_dump": subprocess.TimeoutExpired}, "pg_dump did not finish in 3600 s"),
    "docker cp error": ({"cp": 1}, "docker cp failed (exit 1)"),
    "pg_dumpall error": ({"pg_dumpall": 1}, "pg_dumpall --globals-only (the roles) failed (exit 1)"),
    "pg_dumpall hung": ({"pg_dumpall": subprocess.TimeoutExpired}, "did not finish in 600 s"),
    "docker cp of the roles error": ({"cp roles": 1}, "docker cp of the roles failed (exit 1)"),
    "7z a error": ({"7z a": 2}, "7z a failed (exit 2)"),
    "7z a wrote nothing": ({"7z a": "empty"}, "the archive"),
    "7z t error": ({"7z t": 2}, "the archive does not open with the key"),
}


@pytest.mark.parametrize("case", list(FAILURES))
def test_each_failure_is_a_non_zero_exit_with_one_line_and_no_archive(host, capsys, monkeypatch, case):
    fail, says = FAILURES[case]
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail=fail))
    assert w.main(host["args"]) == 1
    err = capsys.readouterr().err
    lines = failed_lines(err)
    assert len(lines) == 1 and says in lines[0], err
    assert KEY not in err
    left = [p.name for p in host["folder"].iterdir()] if host["folder"].exists() else []
    assert not any(n.endswith(".7z") or n.endswith(".partial") for n in left), left


def test_a_stopped_container_is_a_failure(host, capsys, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", FakeRun(state="false"))
    assert w.main(host["args"]) == 1
    assert "is not running (state false)" in failed_lines(capsys.readouterr().err)[0]


@pytest.mark.parametrize("dump_bytes,archive_bytes,says", [(FLOOR - 1, 3000, "the dump"), (4000, FLOOR - 1, "the archive")])
def test_a_dump_or_an_archive_under_the_floor_is_a_failure(host, capsys, monkeypatch, dump_bytes, archive_bytes, says):
    monkeypatch.setattr(w.subprocess, "run", FakeRun(dump_bytes=dump_bytes, archive_bytes=archive_bytes))
    assert w.main(host["args"]) == 1
    line = failed_lines(capsys.readouterr().err)[0]
    assert f"{says} lab_database_" in line and "under the floor of 1,000 bytes" in line
    assert not [p for p in host["folder"].iterdir() if p.name.endswith((".7z", ".partial"))]


def test_no_key_no_seven_zip_no_env_file_or_a_relative_folder_fails_before_docker_is_called(host, capsys, monkeypatch, tmp_path):
    cases = []
    host["env"].write_text("POSTGRES_DB=lab_database\n", encoding="utf-8")
    cases.append((host["args"], "there is no unencrypted fallback"))
    cases.append((["--env-file", str(tmp_path / "none.env")] + host["args"][2:], "does not exist"))
    for args, says in cases:
        assert w.main(args) == 1
        assert says in failed_lines(capsys.readouterr().err)[0]
    host["env"].write_text(f"{w.KEY_NAME}={KEY}\n", encoding="utf-8")
    monkeypatch.setenv(w.SEVEN_ZIP_ENV, str(tmp_path / "no_such_7z"))
    assert w.main(host["args"]) == 1
    assert "neither a file nor a program on PATH" in failed_lines(capsys.readouterr().err)[0]
    monkeypatch.setenv(w.SEVEN_ZIP_ENV, str(tmp_path / "bin" / "7z.exe"))
    assert w.main(host["args"][:2] + ["--dir", "relative/folder"] + host["args"][4:]) == 1
    assert "is not an absolute path" in failed_lines(capsys.readouterr().err)[0]
    assert host["fake"].calls == []


def test_seven_zip_is_found_on_path_or_under_program_files(tmp_path, monkeypatch):
    monkeypatch.setattr(w.shutil, "which", lambda name: None)
    pf = tmp_path / "pf"
    (pf / "7-Zip").mkdir(parents=True)
    (pf / "7-Zip" / "7z.exe").write_bytes(b"")
    assert w.find_seven_zip({"ProgramFiles": str(pf)}) == str(pf / "7-Zip" / "7z.exe")
    with pytest.raises(w.Failure, match="7-Zip was not found"):
        w.find_seven_zip({})
    on_path = tmp_path / "7zz"
    on_path.write_bytes(b"")
    monkeypatch.setattr(w.shutil, "which", lambda name: str(on_path) if name == "7zz" else None)
    assert w.find_seven_zip({}) == str(on_path)


@pytest.mark.parametrize("fail", [{"7z a": 2}, {"7z t": 2}, {"7z a": "empty"}, {"cp": 1}, {"cp roles": 1}])
def test_a_failed_night_leaves_no_plain_file_anywhere(host, capsys, monkeypatch, fail):
    """The plain dump and roles live only in the working copy, which is removed whatever happens: a dump that could not be encrypted
    is not kept (the next run takes a new one), and a copy cut short goes with it."""
    fake = FakeRun(fail=fail)
    monkeypatch.setattr(w.subprocess, "run", fake)
    assert w.main(host["args"]) == 1
    line = failed_lines(capsys.readouterr().err)[0]
    assert not plain_files(host["tmp"]) and list(host["folder"].iterdir()) == [] and not list(host["temp"].iterdir()), line
    if "7z a" in steps_of(fake) and "cp" not in fail:
        assert "the plain dump and roles are removed with the working copy" in line


def test_the_seven_zip_error_text_never_carries_the_key(host, capsys, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail={"7z t": 2}))
    assert w.main(host["args"]) == 1
    err = capsys.readouterr().err
    assert KEY not in err and "-p***" in err


def test_retention_is_that_of_backup_ps1():
    t = dt.datetime
    files = [(f"lab_database_202611{d:02d}_020000.7z", t(2026, 11, d, 2, 4)) for d in range(1, 27)]           # 26 nights of November
    files += [(f"lab_database_2026{m:02d}15_020000.7z", t(2026, m, 15, 2, 4)) for m in range(1, 11)]          # one mid-month archive Jan to Oct
    files += [(f"lab_database_2025{m:02d}15_020000.dump", t(2025, m, 15, 2, 4)) for m in range(1, 13)]        # plain dumps of 2025
    drop = set(w.to_drop(files))
    kept = {n for n, _ in files} - drop
    newest_seven = {f"lab_database_202611{d:02d}_020000.7z" for d in range(20, 27)}
    months = {f"lab_database_2026{m:02d}15_020000.7z" for m in range(1, 11)} | {"lab_database_20251215_020000.dump"}
    assert kept == newest_seven | months                                     # 7 daily + newest of the 12 newest months (Nov is among the daily)
    assert w.to_drop(files[:3]) == []
    assert set(w.to_drop(files, keep_daily=1, keep_months=1)) == {n for n, _ in files} - {"lab_database_20261126_020000.7z"}


def test_retention_runs_after_a_good_night_and_never_after_a_failed_one(host, monkeypatch):
    folder = host["folder"]
    folder.mkdir()
    base = dt.datetime(2026, 11, 1, 2, 4).timestamp()
    for d in range(10):                                                     # ten older nights in one month
        p = folder / f"lab_database_202611{d + 1:02d}_020000.7z"
        p.write_bytes(b"z" * 3000)
        os.utime(p, (base + d * 86400, base + d * 86400))
    (folder / "notes.txt").write_text("not a backup", encoding="utf-8")
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail={"pg_dump": 1}))
    assert w.main(host["args"]) == 1
    assert len(list(folder.glob("lab_database_*.7z"))) == 10
    monkeypatch.setattr(w.subprocess, "run", FakeRun())
    assert w.main(host["args"]) == 0
    left = sorted(p.name for p in folder.glob("lab_database_*.7z"))
    assert len(left) == 7 and (folder / "notes.txt").exists()               # the new one and the newest six older ones
    assert "lab_database_20261110_020000.7z" in left and "lab_database_20261104_020000.7z" not in left


def test_the_keep_counts_come_from_the_env_file_as_backup_ps1_reads_them(tmp_path):
    assert w.positive_int({}, "BACKUP_KEEP_DAILY", 7) == 7
    assert w.positive_int({"BACKUP_KEEP_DAILY": "0"}, "BACKUP_KEEP_DAILY", 7) == 7
    assert w.positive_int({"BACKUP_KEEP_DAILY": "3"}, "BACKUP_KEEP_DAILY", 7) == 3
    with pytest.raises(w.Failure, match="not a whole number"):
        w.positive_int({"BACKUP_KEEP_DAILY": "three"}, "BACKUP_KEEP_DAILY", 7)


def test_a_leftover_partial_archive_is_removed_and_nothing_else(host):
    folder = host["folder"]
    folder.mkdir()
    (folder / "lab_database_20261125_020000.7z.partial").write_bytes(b"p")
    (folder / "other.7z.partial").write_bytes(b"p")
    assert w.main(host["args"]) == 0
    assert not (folder / "lab_database_20261125_020000.7z.partial").exists() and (folder / "other.7z.partial").exists()


def test_the_log_file_records_the_failure_line(host, monkeypatch, tmp_path):
    log = tmp_path / "logs" / "backup.log"
    log.parent.mkdir()
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail={"version": 1}))
    assert w.main(host["args"] + ["--log", str(log)]) == 1
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "FAILED: the preflight: docker version" in lines[0]


def test_check_writes_nothing_and_runs_no_dump(host, capsys):
    assert w.main(host["args"] + ["--check"]) == 0
    assert [step_of(c) for c, _ in host["fake"].calls] == ["version", "inspect"]
    assert list(host["folder"].iterdir()) == [] and "nothing was written" in capsys.readouterr().out


def test_an_unexpected_error_is_a_failure_too(host, capsys, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("something unforeseen")
    monkeypatch.setattr(w, "retain", broken)
    assert w.main(host["args"]) == 1
    line = failed_lines(capsys.readouterr().err)[0]
    assert "the retention (the archive lab_database_" in line and "unexpected RuntimeError: something unforeseen" in line


def test_the_roles_are_dumped_without_passwords_by_the_same_route_as_pg_dump(host):
    """Issue 1835: a restore without the roles lost 12 row-level security policies and 302 grants. The globals step runs in the
    same container, as the same user, right after pg_dump, and with --no-role-passwords."""
    assert w.main(host["args"]) == 0
    by_step = {step_of(c): c for c, _ in host["fake"].calls}
    dumpall, dump = by_step["pg_dumpall"], by_step["pg_dump"]
    assert dumpall[:4] == ["docker", "exec", "pgdt-db", "pg_dumpall"]
    assert "--globals-only" in dumpall and "--no-role-passwords" in dumpall
    assert dumpall[dumpall.index("-U") + 1] == dump[dump.index("-U") + 1] == "postgres"
    assert dumpall[dumpall.index("-l") + 1] == "lab_database"
    roles_in_container = dumpall[dumpall.index("-f") + 1]
    assert roles_in_container == dump[dump.index("-f") + 1][:-len(".dump")] + ".globals.sql"     # same stem as the dump
    assert by_step["cp roles"][2] == f"pgdt-db:{roles_in_container}"
    assert roles_in_container in by_step["rm"]                                  # removed inside the container with the dump
    assert w.TIMEOUT["pg_dumpall"] == 600
    steps = [step_of(c) for c, _ in host["fake"].calls]
    assert steps.index("pg_dump") < steps.index("pg_dumpall") < steps.index("cp roles") < steps.index("7z a")   # written before it is sealed


def test_the_roles_file_lands_in_the_same_archive_as_the_dump_and_no_plain_copy_is_left(host):
    assert w.main(host["args"]) == 0
    archive = next(p for p in host["folder"].iterdir() if ARCHIVE.fullmatch(p.name))
    stem = archive.name[:-len(".7z")]
    archived = host["fake"].archived
    assert sorted(archived) == sorted([f"{stem}.dump", f"{stem}.globals.sql"])   # one 7z a over both, named after the dump
    assert archived[f"{stem}.globals.sql"].decode("utf-8") == ROLES_SQL
    assert [p.name for p in host["folder"].iterdir()] == [archive.name]           # neither plain file stays beside the archive


@pytest.mark.parametrize("text,says", [
    (ROLES_SQL.replace("NOBYPASSRLS;", "NOBYPASSRLS PASSWORD 'SCRAM-SHA-256$4096:abc$def:ghi';"), "carries a PASSWORD clause"),
    (ROLES_SQL.replace(" BYPASSRLS;", " BYPASSRLS password 'md5deadbeef';"), "carries a PASSWORD clause"),
    ("--\n-- PostgreSQL database cluster dump\n--\n", "has no CREATE ROLE"),
])
def test_a_roles_file_with_a_password_or_without_roles_stops_the_backup_and_is_removed(host, capsys, monkeypatch, text, says):
    fake = FakeRun(roles_sql=text)
    monkeypatch.setattr(w.subprocess, "run", fake)
    assert w.main(host["args"]) == 1
    err = capsys.readouterr().err
    assert says in failed_lines(err)[0] and "SCRAM" not in err and "md5dead" not in err
    assert list(host["folder"].iterdir()) == []                                  # no roles file, no dump, no archive
    steps = [step_of(c) for c, _ in fake.calls]
    assert "cp" not in steps and "7z a" not in steps and steps[-1] == "rm"     # the dump was never copied out; the container is cleaned


def test_a_failed_roles_step_leaves_no_plain_file_and_keeps_older_archives(host, monkeypatch):
    folder = host["folder"]
    folder.mkdir()
    older = folder / "lab_database_20261125_020000.7z"
    older.write_bytes(b"z" * 3000)
    for fail in ({"pg_dumpall": 1}, {"cp roles": 1}, {"cp": 1}):
        monkeypatch.setattr(w.subprocess, "run", FakeRun(fail=fail))
        assert w.main(host["args"]) == 1
        assert [p.name for p in folder.iterdir()] == [older.name], fail


def test_7z_is_handed_the_plain_files_from_the_working_copy_and_writes_the_archive_into_the_folder(host):
    assert w.main(host["args"]) == 0
    cmd, kw = next((c, kw) for c, kw in host["fake"].calls if step_of(c) == "7z a")
    work = pathlib.Path(kw["cwd"])
    assert work.name.startswith(w.STAGING) and pathlib.Path(next(a for a in cmd if a.endswith(".7z.partial"))).parent == host["folder"]
    if os.name != "nt":
        assert host["folder"] not in work.parents and host["temp"] in work.parents, "under POSIX the plain files never touch the folder"


def test_the_password_check_finds_a_password_clause_and_counts_the_roles(tmp_path):
    assert w.PASSWORD_CLAUSE.search("ALTER ROLE a WITH LOGIN PASSWORD 'x';") and not w.PASSWORD_CLAUSE.search(ROLES_SQL)
    f = tmp_path / "r.globals.sql"
    with pytest.raises(w.Failure, match="is missing"):
        w.check_globals(f)
    f.write_text(ROLES_SQL, encoding="utf-8")
    assert w.check_globals(f) == 2


def test_run_streams_binary_stdin_and_stdout_through_open_files(tmp_path, monkeypatch):
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        kw["stdout"].write(kw["stdin"].read()[::-1])
        return subprocess.CompletedProcess(cmd, 0, None, b"")

    monkeypatch.setattr(w.subprocess, "run", fake)
    (tmp_path / "in").write_bytes(b"\x00\x01dump")
    with open(tmp_path / "in", "rb") as src, open(tmp_path / "out", "wb") as dst:
        assert w.run(["docker", "exec", "-i", "c", "cat"], 10, "a stream", stdin=src, stdout=dst) == ""
    assert (tmp_path / "out").read_bytes() == b"pmud\x01\x00" and seen["stderr"] is subprocess.PIPE


# ---- Airflow's metadata database, by the same program (backlog row 22) ------------------------------------------------------------

AIRFLOW_ARGS = ["--container", "pgdt_airflow_db", "--database", "airflow", "--user", "airflow"]


def test_airflows_metadata_database_is_backed_up_by_the_same_steps_under_its_own_name(host):
    args = ["--env-file", str(host["env"]), "--dir", str(host["folder"]), "--min-bytes", str(FLOOR)] + AIRFLOW_ARGS
    assert w.main(args) == 0
    names = sorted(p.name for p in host["folder"].iterdir())
    assert len(names) == 1 and re.fullmatch(r"airflow_\d{8}_\d{6}\.7z", names[0]), names
    by_step = {step_of(c): c for c, _ in host["fake"].calls}
    dump, dumpall = by_step["pg_dump"], by_step["pg_dumpall"]
    assert dump[:4] == ["docker", "exec", "pgdt_airflow_db", "pg_dump"] and dumpall[:4] == ["docker", "exec", "pgdt_airflow_db", "pg_dumpall"]
    assert dump[dump.index("-U") + 1] == dumpall[dumpall.index("-U") + 1] == "airflow"
    assert dump[dump.index("-d") + 1] == dumpall[dumpall.index("-l") + 1] == "airflow"
    assert "--no-role-passwords" in dumpall
    assert steps_of(host["fake"]) == ["version", "inspect", "pg_dump", "pg_dumpall", "cp roles", "cp", "rm", "7z a", "7z t"]


@pytest.mark.parametrize("flags, db, other", [
    (["--database", "airflow", "--user", "airflow"], "airflow", "lab_database"),   # the Airflow database backup of pgdt-svc
    ([], "lab_database", "airflow"),                                               # the warehouse backup, in the same folder
])
def test_the_retention_of_one_database_leaves_the_other_databases_archives_alone(host, flags, db, other):
    """On pgdt-svc the warehouse backup and the Airflow database backup share the account's DT_BACKUP_DIR: each run's retention and its
    clearing of a killed run's partial archive go by its own <db>_ name, so neither touches the other's files."""
    folder = host["folder"]
    folder.mkdir()
    base = dt.datetime(2026, 11, 1, 2, 4).timestamp()
    for d in range(10):
        for name in ("lab_database", "airflow"):
            p = folder / f"{name}_202611{d + 1:02d}_020000.7z"
            p.write_bytes(b"z" * 3000)
            os.utime(p, (base + d * 86400, base + d * 86400))
    killed = folder / f"{other}_20261111_020000.7z.partial"                      # the other job's run, killed
    killed.write_bytes(b"z")
    assert w.main(host["args"] + flags) == 0
    assert len(list(folder.glob(f"{db}_*.7z"))) == 7                            # the new one and the newest six older ones
    assert len(list(folder.glob(f"{other}_*.7z"))) == 10 and killed.exists()    # untouched


def test_without_the_flags_the_database_and_the_user_are_still_the_env_files(host):
    assert w.main(host["args"]) == 0
    dump = {step_of(c): c for c, _ in host["fake"].calls}["pg_dump"]
    assert dump[dump.index("-U") + 1] == "postgres" and dump[dump.index("-d") + 1] == "lab_database"


# ---- the dead-man ping (backlog row 32): --healthcheck pings through liveness_ping.ping, never changes the exit code -------------

@pytest.fixture
def pings(monkeypatch):
    """liveness_ping.ping replaced: records (name, signal, body) and answers `result` (no network, no URL file)."""
    sent = {"calls": [], "result": "ok"}

    def fake(name, state=None, opener=None, signal="", body=""):
        sent["calls"].append((name, signal, body))
        return sent["result"]

    monkeypatch.setattr(w.liveness_ping, "ping", fake)
    return sent


def test_a_good_night_pings_start_then_success(host, pings, capsys):
    assert w.main(host["args"] + ["--healthcheck", "airflow-db-backup"]) == 0
    assert pings["calls"] == [("airflow-db-backup", "start", ""), ("airflow-db-backup", "", "")]
    out = capsys.readouterr().out
    assert "ping airflow-db-backup start: ok" in out and "ping airflow-db-backup: ok" in out


def test_a_failed_night_pings_fail_with_the_step_and_never_the_failure_text(host, pings, capsys, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail={"7z t": 2}))
    assert w.main(host["args"] + ["--healthcheck", "airflow-db-backup"]) == 1
    assert pings["calls"] == [("airflow-db-backup", "start", ""), ("airflow-db-backup", "fail", "exit 1: the backup")]
    assert "boom" not in pings["calls"][1][2] and KEY not in pings["calls"][1][2]
    err = capsys.readouterr().err
    assert len(failed_lines(err)) == 1


def test_a_ping_that_does_not_go_out_never_changes_the_exit_code(host, pings, capsys, monkeypatch):
    pings["result"] = "no url file"
    assert w.main(host["args"] + ["--healthcheck", "airflow-db-backup"]) == 0
    assert "ping airflow-db-backup: no url file" in capsys.readouterr().out
    monkeypatch.setattr(w.subprocess, "run", FakeRun(fail={"version": 1}))
    pings["result"] = "failed"
    assert w.main(host["args"] + ["--healthcheck", "airflow-db-backup"]) == 1


def test_no_flag_or_a_preflight_sends_no_ping(host, pings):
    assert w.main(host["args"]) == 0
    assert w.main(host["args"] + ["--check", "--healthcheck", "airflow-db-backup"]) == 0
    assert pings["calls"] == []


# ---- the private working copy (private_staging): the one place a backup writes plain files ---------------------------------------------

LEFTOVER = r"lab_database_\d{8}_\d{6}"
NAME = "lab_database_20261130_020000"


@pytest.fixture
def posix_temp(tmp_path, monkeypatch):
    """A temp folder of its own for the POSIX branch. On a Windows host the POSIX modes cannot be held, so the mode read back is the one
    mkdtemp asks for; on POSIX the real mode is read."""
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(w.tempfile, "tempdir", str(temp))
    if os.name == "nt":
        monkeypatch.setattr(w, "dir_mode", lambda path: w.PRIVATE)
    return temp


def test_the_posix_working_copy_is_private_outside_the_folder_and_gone_after_a_good_block(tmp_path, posix_temp):
    folder, lines = tmp_path / "out", []
    with w.private_staging(folder, NAME, LEFTOVER, lambda line, err=False: lines.append(line), windows=False) as work:
        assert work.name == w.STAGING + NAME and work.parent.parent == posix_temp and work.parent.name.startswith(w.STAGING_ROOT)
        assert folder not in work.parents and not folder.exists(), "nothing plain goes near the backup folder"
        assert w.dir_mode(work) == w.dir_mode(work.parent) == 0o700
        (work / f"{NAME}.dump").write_bytes(b"plain")
    assert list(posix_temp.iterdir()) == [] and not lines


def test_the_posix_working_copy_is_gone_after_a_failed_block_too(tmp_path, posix_temp):
    with pytest.raises(RuntimeError, match="boom"):
        with w.private_staging(tmp_path / "out", NAME, LEFTOVER, lambda *a, **k: None, windows=False) as work:
            (work / f"{NAME}.dump").write_bytes(b"plain")
            raise RuntimeError("boom")
    assert list(posix_temp.iterdir()) == []


@pytest.mark.parametrize("mode", [0o777, 0o755, 0o750, 0o600])
def test_a_working_copy_that_is_not_0700_refuses_the_run_before_anything_is_written(tmp_path, posix_temp, monkeypatch, mode):
    """Under WSL a folder on /mnt/<drive> reads back 0777 whatever chmod asked: the run must stop, not write plain files there."""
    monkeypatch.setattr(w, "dir_mode", lambda path: mode)
    with pytest.raises(w.Failure, match=f"has mode {mode:o}, not 700"):
        with w.private_staging(tmp_path / "out", NAME, LEFTOVER, lambda *a, **k: None, windows=False):
            pytest.fail("the block must not run")
    assert list(posix_temp.iterdir()) == []


def test_a_temp_folder_inside_the_backup_folder_refuses_the_run(tmp_path, monkeypatch):
    folder = tmp_path / "out"
    (folder / "tmp").mkdir(parents=True)
    monkeypatch.setattr(w.tempfile, "tempdir", str(folder / "tmp"))
    monkeypatch.setattr(w, "dir_mode", lambda path: w.PRIVATE)
    with pytest.raises(w.Failure, match="is inside the backup folder"):
        with w.private_staging(folder, NAME, LEFTOVER, lambda *a, **k: None, windows=False):
            pytest.fail("the block must not run")
    assert list((folder / "tmp").iterdir()) == []


def test_the_leftovers_of_a_killed_run_of_this_job_are_removed_and_nobody_elses(tmp_path, posix_temp):
    folder = tmp_path / "out"
    old_layout = folder / f"{w.STAGING}lab_database_20261101_020000"                  # where a run staged before, and Windows still does
    killed = posix_temp / f"{w.STAGING_ROOT}abc123" / f"{w.STAGING}lab_database_20261102_020000"
    other_job = posix_temp / f"{w.STAGING_ROOT}def456" / f"{w.STAGING}airflow_20261102_031500"
    other_folder = folder / f"{w.STAGING}airflow_20261101_031000"
    for d in (old_layout, killed, other_job, other_folder):
        d.mkdir(parents=True)
        (d / "x.dump").write_bytes(b"plain")
    lines = []
    with w.private_staging(folder, NAME, LEFTOVER, lambda line, err=False: lines.append(line), windows=False):
        pass
    assert not old_layout.exists() and not killed.parent.exists() and other_job.exists() and other_folder.exists()
    assert sum("removed the leftover of an earlier run" in ln for ln in lines) == 2


def test_on_windows_the_working_copy_is_in_the_folder_restricted_by_icacls_and_removed(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(w.subprocess, "run", lambda cmd, **kw: calls.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, b"", b""))
    folder = tmp_path / "out"
    with w.private_staging(folder, NAME, LEFTOVER, lambda *a, **k: None, windows=True) as work:
        assert work == folder / (w.STAGING + NAME) and work.is_dir()
    assert [c[:4] for c in calls] == [["icacls", str(work), "/inheritance:r", "/grant:r"]] and calls[0][4].endswith(":(OI)(CI)F")
    assert list(folder.iterdir()) == []


def test_on_windows_an_icacls_failure_refuses_the_run_and_leaves_no_working_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 5, b"", b"Access is denied."))
    folder = tmp_path / "out"
    with pytest.raises(w.Failure, match="icacls"):
        with w.private_staging(folder, NAME, LEFTOVER, lambda *a, **k: None, windows=True):
            pytest.fail("the block must not run")
    assert list(folder.iterdir()) == []


# ---- the producer judges its own new archive (governance/check_backup_fresh.py assess_files) before the success ping -----------------

def an_older_archive(folder, name, size):
    """An archive of the night before, `size` bytes, written a day ago."""
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / name
    f.write_bytes(b"z" * size)
    t = (dt.datetime.now() - dt.timedelta(days=1)).timestamp()
    os.utime(f, (t, t))
    return f


def test_judge_is_the_freshness_checks_own_rule_on_the_producers_archives(tmp_path):
    an_older_archive(tmp_path, "lab_database_20261130_020000.7z", 1000)
    (tmp_path / "lab_database_20261201_020000.7z").write_bytes(b"z" * 900)
    w.judge(tmp_path, w.name_pattern("lab_database"))                        # 90% of the night before: whole
    (tmp_path / "lab_database_20261201_030000.7z").write_bytes(b"z" * 500)
    with pytest.raises(w.Failure, match="of the one before"):
        w.judge(tmp_path, w.name_pattern("lab_database"), now=dt.datetime.now() + dt.timedelta(seconds=1))
    (tmp_path / "lab_database_20261201_040000.dump").write_bytes(b"d" * 5000)
    with pytest.raises(w.Failure, match="is not encrypted"):
        w.judge(tmp_path, w.name_pattern("lab_database"), now=dt.datetime.now() + dt.timedelta(seconds=1))


def test_a_night_whose_archive_is_cut_short_pings_fail_never_success_and_keeps_both_archives(host, pings):
    an_older_archive(host["folder"], "lab_database_20261130_020000.7z", 10_000)   # the fake's new archive is 3,000 bytes: 30% of it
    assert w.main(host["args"] + ["--healthcheck", "warehouse-backup-svc"]) == 1
    assert pings["calls"][-1][:2] == ("warehouse-backup-svc", "fail") and "the check of the archive" in pings["calls"][-1][2]
    assert len(list(host["folder"].glob("lab_database_*.7z"))) == 2         # the retention did not run


# ---- every written restore of the logical dump creates the roles before pg_restore (#357) ---------------------------------------
# {document: (the heading of its restore, the heading of its dump or None when the dump is the nightly archive)}
RESTORES = {"db/BOOTSTRAP.md": ("## 4. Restore the contents", "## 2. Take a dump on the current host"),
            "PORTABILITY.md": ("## A: whole project to another host", None),
            "RUNBOOK.md": ("## The lab_database restore drill", None)}


def first_block(text, heading):
    """The lines of the first fenced block under `heading`, or [] when there is none."""
    if heading not in text:
        return []
    block = text[text.index(heading):].split("```")[1:2]
    return block[0].splitlines() if block else []


def restore_problems(text, restore, dump=None):
    """What is wrong with a document's written restore of the warehouse dump, as sentences: the roles file must be run before the first
    pg_restore, the restore must keep owners (no --no-owner), and the dump step, when the document has one, must write the roles file
    with pg_dumpall --globals-only --no-role-passwords."""
    out, lines = [], first_block(text, restore)
    roles = [i for i, l in enumerate(lines) if "psql" in l and w.GLOBALS_SUFFIX[1:] in l]
    restores = [i for i, l in enumerate(lines) if "pg_restore" in l.split("#")[0]]
    if not restores:
        out.append("no pg_restore in the restore's first block")
    elif not roles or roles[0] > restores[0]:
        out.append("the roles file is not run before pg_restore: every policy, grant and owner that names a role is lost")
    if restores and any("--no-owner" in l for l in lines[restores[0]:restores[0] + 2]):
        out.append("pg_restore drops the owners (--no-owner)")
    if dump:
        dumps = [l for l in first_block(text, dump) if "pg_dumpall" in l]
        if not dumps or not all(f in " ".join(dumps) for f in ("--globals-only", "--no-role-passwords")):
            out.append("the dump step writes no roles file (pg_dumpall --globals-only --no-role-passwords)")
    return out


@pytest.mark.parametrize("rel", sorted(RESTORES))
def test_every_written_restore_runs_the_roles_before_pg_restore(rel):
    """Issue #357: a restore without the roles lost 12 row-level security policies and 302 grants, and nothing reported it."""
    assert restore_problems((REPO / rel).read_text(encoding="utf-8"), *RESTORES[rel]) == []


def test_the_restore_check_bites():
    restore, dump = "## R", "## D"
    good = (f"{dump}\n```\npg_dump -Fc > x.dump\npg_dumpall --globals-only --no-role-passwords > x.globals.sql\n```\n"
            f"{restore}\n```\npsql -f x.globals.sql\npg_restore -d db \\\n  -j 4 x.dump\n```\n")
    assert restore_problems(good, restore, dump) == []
    late = good.replace("psql -f x.globals.sql\npg_restore -d db \\\n  -j 4 x.dump", "pg_restore -d db \\\n  -j 4 x.dump\npsql -f x.globals.sql")
    assert any("not run before" in p for p in restore_problems(late, restore, dump))
    assert any("not run before" in p for p in restore_problems(good.replace("psql -f x.globals.sql\n", ""), restore, dump))
    assert any("--no-owner" in p for p in restore_problems(good.replace("  -j 4", "  --no-owner -j 4"), restore, dump))
    assert any("writes no roles file" in p for p in restore_problems(good.replace(" --no-role-passwords", ""), restore, dump))
    assert any("writes no roles file" in p for p in restore_problems(good.replace("pg_dumpall", "true"), restore, dump))
    assert any("no pg_restore" in p for p in restore_problems(good, "## missing", dump))
