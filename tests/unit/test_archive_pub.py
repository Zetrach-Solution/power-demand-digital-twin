"""The publication database's backup (db/pub/archive_pub.py). The pure parts run everywhere; the end-to-end test runs the real thing against a throwaway Postgres container
and a real 7-Zip, and is skipped where Docker, the image or 7-Zip is missing (the CI unit job has none of them)."""
import functools
import hashlib
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import archive_pub as b  # noqa: E402
import archive_warehouse as w  # noqa: E402  (the one place a backup writes plain files: private_staging)

ROLES = {"pub_owner", "pub_api_ro", "pub_api_internal", "pub_log_w", "pub_log_r", "pub_scenario_w", "pub_scenario_runner", "pub_retention", "pub_build_w"}


def test_the_roles_come_from_grants_yml_with_no_password():
    sql = b.roles_sql()
    created = {line.split()[2] for line in sql.splitlines() if line.startswith("CREATE ROLE")}
    assert created == ROLES and "CREATE ROLE pub_owner NOLOGIN;" in sql and "CREATE ROLE pub_api_ro LOGIN;" in sql
    assert "PASSWORD" not in sql.replace("No passwords", "").replace("PASSWORD ...", "")


def toc_of(*schemas):
    return "".join(f"5; 2615 1 SCHEMA - {s} pub_owner\n" for s in schemas).encode()


@pytest.mark.parametrize("held, toc, missing", [
    (b.SCHEMAS, b.SCHEMAS, None),                                        # every schema there and dumped
    (b.SCHEMAS[:4], b.SCHEMAS[:4], None),                                # before migrate_pub_202612152201: no scenario to dump
    (b.SCHEMAS, b.SCHEMAS[:4], "scenario"),                              # the source holds scenario and the dump lacks it: a stop
    (b.SCHEMAS[:4], b.SCHEMAS[1:4], "pub"),
])
def test_the_dump_holds_every_backed_up_schema_the_source_holds(tmp_path, monkeypatch, held, toc, missing):
    """The backup dumps the schemas of SCHEMAS, scenario with them (its table and grants come back with a restore, so a restore never records
    migrate_pub_202612152201 without its schema); the table of contents must name each one the source holds."""
    assert b.SCHEMAS == ("pub", "pub_internal", "metadata", "tenancy", "scenario")
    calls = []

    def run(cmd, timeout, what, stdout=None, stdin=None, **kw):
        calls.append(cmd)
        if stdout is not None:
            stdout.write(b"dump")
        return toc_of(*toc)
    monkeypatch.setattr(b, "run", run)
    monkeypatch.setattr(b.apply_pub, "psql", lambda container, sql, **kw: "\n".join(("public", *held)) + "\n")
    if missing:
        with pytest.raises(b.BackupStop, match=f"has no schema {missing}$"):
            b.dump_to("pgdt_pub", tmp_path / "x.dump")
    else:
        b.dump_to("pgdt_pub", tmp_path / "x.dump")
    assert [a for i, a in enumerate(calls[0]) if i and calls[0][i - 1] == "-n"] == list(b.SCHEMAS)


def test_the_restore_check_dumps_the_backed_up_schemas_and_compares_every_table_grant():
    """db/pub/restore_check.py dumps what the backup holds, and its grants comparison is not narrowed to a list of schemas: a restore that lost a schema
    the source grants on (scenario.scenario_run to pub_scenario_w) fails step 4."""
    code = (REPO / "db" / "pub" / "restore_check.py").read_text(encoding="utf-8")
    assert '"pg_dump", "-U", apply_pub.ADMIN, "-d", DATABASE, "-Fc", "-Z", "6", ' + ", ".join(f'"-n", "{s}"' for s in b.SCHEMAS) + "]" in code
    grants = code[code.index("FROM information_schema.role_table_grants"):]
    assert grants[:grants.index("ORDER BY 1")].count("table_schema") == 0


def test_the_key_is_read_like_backup_ps1_and_a_missing_one_stops(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# c\nPOSTGRES_USER=x\n  BACKUP_ENCRYPT_PASSWORD = s3cret value \nBACKUP_KEEP_DAILY=7\n", encoding="utf-8")
    assert b.read_password(env) == "s3cret value"
    env.write_text("BACKUP_ENCRYPT_PASSWORD=\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="no unencrypted fallback"):
        b.read_password(env)
    with pytest.raises(SystemExit, match="does not exist"):
        b.read_password(tmp_path / "missing.env")


def test_only_archives_of_the_pattern_and_beyond_the_newest_fourteen_are_deleted():
    names = [f"pgdt_pub_202610{d:02d}_020000.7z" for d in range(1, 21)] + ["lab_database_20260101_020000.7z", "pgdt_pub_20261001_020000.7z.partial", "notes.txt", "pgdt_pub_x.7z"]
    gone = b.to_delete(names)
    assert gone == [f"pgdt_pub_202610{d:02d}_020000.7z" for d in range(6, 0, -1)] and len(gone) == 6
    assert b.to_delete(names[:3]) == []
    with pytest.raises(SystemExit):
        b.to_delete(names, keep=0)


def test_a_failing_command_names_the_step_and_never_the_key(tmp_path):
    with pytest.raises(SystemExit) as stop:
        b.run([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)", "-pTOPSECRET"], 30, "7z a", secret=True)
    assert "7z a failed (exit 3)" in str(stop.value) and "TOPSECRET" not in str(stop.value) and "boom" not in str(stop.value)
    with pytest.raises(SystemExit, match="boom"):
        b.run([sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"], 30, "docker x")
    with pytest.raises(SystemExit, match="did not finish"):
        b.run([sys.executable, "-c", "import time; time.sleep(30)"], 1, "slow step")


def test_it_refuses_the_development_database_before_touching_anything(monkeypatch):
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            b.main(["--check"])


def test_a_folder_that_cannot_be_written_is_a_one_line_refusal_before_docker_is_asked(tmp_path, monkeypatch):
    """A backup folder that is not writable (a missing mount: its mount point is root's) stops the run with one line, as
    archive_warehouse.py's preflight does, never a traceback, and before Docker is asked anything."""
    calls = []
    monkeypatch.setattr(b, "run", lambda cmd, *a, **k: calls.append(cmd) or b"true")
    blocked = tmp_path / "a_file"
    blocked.write_text("x", encoding="ascii")                                  # mkdir of a folder below a file fails on every system
    with pytest.raises(b.BackupStop) as stop:
        b.preflight("pgdt_pub", "7z", tmp_path / ".env", blocked / "pgdt_pub_wsl")
    message = str(stop.value)
    assert message.startswith(f"backup stopped: the backup folder {blocked / 'pgdt_pub_wsl'} cannot be written: ") and "\n" not in message
    assert calls == []


# ---- the plain files go only into the private working copy (archive_warehouse.private_staging) ----------------------------------------------

@pytest.fixture
def faked(tmp_path, tmp_path_factory, monkeypatch):
    """main() with Docker, the database and 7-Zip faked: `7z a` writes the partial archive and records the folder it was handed, `7z t` fails
    when `fail` says so. The POSIX working copy goes to a temp folder of its own, beside tmp_path."""
    temp = tmp_path_factory.mktemp("temp")
    monkeypatch.setattr(w.tempfile, "tempdir", str(temp))
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub")
    env = tmp_path / ".env"
    env.write_text("BACKUP_ENCRYPT_PASSWORD=k3y\n", encoding="utf-8")
    monkeypatch.setattr(b, "find_seven_zip", lambda: "7z")
    monkeypatch.setattr(b, "preflight", lambda container, seven, key_file, folder: folder.mkdir(parents=True, exist_ok=True) or "7z")   # makes the folder, as the real one does
    monkeypatch.setattr(b, "dump_to", lambda container, target: target.write_bytes(b"plain dump"))
    # Flyway's history (apply_pub.history): its baseline row, with no checksum, then a migration it applied
    monkeypatch.setattr(b.apply_pub, "psql", lambda container, sql, **kw: "t\n" if "to_regclass" in sql else "011|BASELINE|\n012|SQL|-42\n")
    state = {"fail": None, "handed": None, "sevens": []}

    def run(cmd, timeout, what, stdout=None, stdin=None, secret=False, feed=None):
        if cmd[:2] == ["docker", "inspect"]:
            return b"pgdt-postgis-h3:16\n"
        return b""
    monkeypatch.setattr(b, "run", run)

    def sub_run(cmd, **kw):                         # archive_warehouse.run: 7-Zip (archive_warehouse.encrypt), and icacls of the Windows working copy
        if cmd[0] == "7z":
            state["sevens"].append((list(cmd), kw))
            if cmd[1] == "a":
                state["handed"] = pathlib.Path(kw["cwd"])
                state["manifest"] = json.loads((state["handed"] / "manifest.json").read_text(encoding="utf-8"))
                pathlib.Path(cmd[5]).write_bytes(b"z" * 100)
            if cmd[1] == "t" and state["fail"]:
                return subprocess.CompletedProcess(cmd, 2, b"", b"Wrong password")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr(w.subprocess, "run", sub_run)
    folder = tmp_path / "out"
    return {"args": ["--dir", str(folder), "--env-file", str(env)], "folder": folder, "temp": temp, "state": state}


def plain_under(*roots):
    return [p for r in roots for p in pathlib.Path(r).rglob("*") if p.suffix in (".dump", ".sql", ".json")]


def test_a_good_run_writes_the_archive_into_the_folder_and_no_plain_file_anywhere(faked):
    assert b.main(faked["args"]) == 0
    names = [p.name for p in faked["folder"].iterdir()]
    assert len(names) == 1 and b.ARCHIVE.fullmatch(names[0]), names
    handed = faked["state"]["handed"]
    assert handed.name == ".staging_" + names[0][:-len(".7z")] and not handed.exists()
    if os.name != "nt":
        assert faked["folder"] not in handed.parents and faked["temp"] in handed.parents, "under POSIX the plain files never touch the folder"
    assert not plain_under(faked["folder"], faked["temp"]) and not list(faked["temp"].iterdir())


def test_the_manifest_lists_flyways_history_the_baseline_row_included(faked):
    # #2011: Flyway's history is the one record of the migrations applied; the view metadata.schema_migrations is gone
    assert b.main(faked["args"]) == 0
    assert faked["state"]["manifest"]["migrations"] == ["011|BASELINE|", "012|SQL|-42"]


def test_the_key_reaches_7zip_on_its_standard_input_and_never_on_a_command_line(faked):
    assert b.main(faked["args"]) == 0
    sevens = faked["state"]["sevens"]
    assert [cmd[1] for cmd, _ in sevens] == ["a", "t"] and not [cmd for cmd, _ in sevens if any("k3y" in a for a in cmd)]
    assert all(kw["input"] == b"k3y\nk3y\n" for _, kw in sevens)
    assert sorted(pathlib.Path(a).suffix for a in sevens[0][0][6:]) == [".dump", ".json", ".sql"], "the dump, the manifest and the roles"


def test_a_failed_run_leaves_no_plain_file_and_no_partial(faked):
    faked["state"]["fail"] = True
    with pytest.raises(SystemExit, match="7z t"):
        b.main(faked["args"])
    assert list(faked["folder"].iterdir()) == [] and not list(faked["temp"].iterdir())


def test_a_working_copy_that_is_not_private_stops_the_run_before_the_dump(faked, monkeypatch):
    monkeypatch.setattr(b, "private_staging", functools.partial(b.private_staging, windows=False))
    monkeypatch.setattr(w, "dir_mode", lambda path: 0o777)
    monkeypatch.setattr(b, "dump_to", lambda *a: pytest.fail("the dump must not be taken"))
    with pytest.raises(SystemExit, match="has mode 777, not 700"):
        b.main(faked["args"])
    assert not list(faked["temp"].iterdir())


def test_the_leftover_working_copy_of_the_layout_before_is_removed(faked):
    old = faked["folder"] / ".staging_20261101_024500"
    old.mkdir(parents=True)
    (old / "pgdt_pub_20261101_024500.dump").write_bytes(b"plain")
    other = faked["folder"] / ".staging_lab_database_20261101_020000"
    other.mkdir()
    assert b.main(faked["args"]) == 0
    assert not old.exists() and other.exists()


# ---- end to end on a throwaway container -------------------------------------------------------------------------------------------------------
IMAGE = "pgdt-postgis-h3:16-3.4-h3.4.2.2"
# one container per run: CI runs on two self-hosted runners that share one Docker host, so a fixed name let a second run remove the first run's container (duplicate pub_001 key)
def container_name():
    return f"pgdt_pub_backup_test_{os.getpid()}_{secrets.token_hex(4)}"


def docker_ready():
    if not shutil.which("docker") or os.environ.get("DT_SKIP_CONTAINER_TESTS") == "1":
        return False
    r = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, timeout=60)
    return r.returncode == 0


FLYWAY_HISTORY_DDL = """
CREATE TABLE metadata.flyway_schema_history (installed_rank integer PRIMARY KEY, version varchar(50), description varchar(200) NOT NULL,
  type varchar(20) NOT NULL, script varchar(1000) NOT NULL, checksum integer, installed_by varchar(100) NOT NULL,
  installed_on timestamp NOT NULL DEFAULT now(), execution_time integer NOT NULL, success boolean NOT NULL);
"""


def migrate_as_production(name):
    """Build pgdt_pub in container `name` as production was built: each file up to Flyway's baseline with its ledger row in one transaction (the
    retired apply tool's rule), then db/flyway/handover_pub.sql, Flyway's history table with its BASELINE row, and each file above the baseline with its
    history row, as pgdt_migrator with Flyway's search_path (pub.toml's defaultSchema). Flyway itself is not run: the release proves its part."""
    sys.path.insert(0, str(REPO / "db" / "flyway"))
    import migrate as flyway_migrate

    base = flyway_migrate.baseline_of(flyway_migrate.TARGETS["pub"]["config"])

    def psql(data, user="postgres"):
        r = subprocess.run(["docker", "exec", "-i", name, "psql", "-U", user, "-d", "pgdt_pub", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-1"],
                           input=data, capture_output=True, timeout=300)
        assert r.returncode == 0, r.stderr[-300:]

    files = apply_pub.files()
    for f in [f for f in files if int(f.name.split("_")[2]) <= base]:
        psql(f.read_bytes() + (f"\nINSERT INTO metadata.schema_migrations(version, filename, sha256) "
                               f"VALUES ('{apply_pub.version_of(f)}', '{f.name}', '{apply_pub.sha256(f)}');\n").encode())
    psql((REPO / "db" / "flyway" / "handover_pub.sql").read_bytes())
    psql((FLYWAY_HISTORY_DDL + f"INSERT INTO metadata.flyway_schema_history VALUES (1, '{base:03d}', '<< Flyway Baseline >>', 'BASELINE', "
          "'<< Flyway Baseline >>', NULL, 'pgdt_migrator', now(), 0, true);\n").encode("utf-8"), user="pgdt_migrator")
    for rank, f in enumerate([f for f in files if int(f.name.split("_")[2]) > base], start=2):
        version = f.name.split("_")[2]
        psql(b"SET search_path = metadata;\n" + f.read_bytes() + (f"\nINSERT INTO metadata.flyway_schema_history VALUES ({rank}, '{version}', "
             f"'{f.stem}', 'SQL', '{f.name}', 0, 'pgdt_migrator', now(), 0, true);\n").encode(), user="pgdt_migrator")


def seven_zip():
    for c in (shutil.which("7z"), os.path.join(os.environ.get("ProgramFiles", ""), "7-Zip", "7z.exe")):
        if c and os.path.isfile(c):
            return c
    return None


@pytest.mark.skipif(not (docker_ready() and seven_zip()), reason="needs Docker, the pgdt-postgis-h3 image and 7-Zip")
def test_a_real_backup_opens_with_the_key_holds_dump_roles_and_manifest_and_leaves_nothing_plain(tmp_path, monkeypatch):
    password = secrets.token_hex(8)
    name = container_name()
    monkeypatch.setenv("DT_PUB_CONTAINER", name)
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", f"POSTGRES_PASSWORD={secrets.token_hex(8)}", "-e", "POSTGRES_DB=pgdt_pub", IMAGE],
                   capture_output=True, check=True, timeout=300)
    try:
        for _ in range(60):
            time.sleep(2)
            logs = subprocess.run(["docker", "logs", name], capture_output=True)
            if (logs.stdout + logs.stderr).count(b"ready to accept connections") >= 2:
                break
        migrate_as_production(name)
        env = tmp_path / ".env"
        env.write_text(f"BACKUP_ENCRYPT_PASSWORD={password}\n", encoding="utf-8")
        folder = tmp_path / "out"
        args = ["--dir", str(folder), "--env-file", str(env), "--keep", "2"]
        assert b.main(args + ["--check"]) == 0 and list(folder.iterdir()) == []
        for _ in range(3):
            assert b.main(args) == 0
            time.sleep(1.2)
        archives = sorted(p.name for p in folder.iterdir())
        assert len(archives) == 2 and all(b.ARCHIVE.fullmatch(n) for n in archives), archives          # three runs, keep 2; no staging folder, no partial, no plain dump
        archive = folder / archives[-1]
        seven = seven_zip()
        assert subprocess.run([seven, "t", f"-p{password}", str(archive)], capture_output=True).returncode == 0
        assert subprocess.run([seven, "t", "-pwrong", str(archive)], capture_output=True).returncode != 0
        assert b"pgdt_pub_" not in archive.read_bytes()[:4096].replace(archive.name.encode(), b"")[100:], "file names must be encrypted"
        out = tmp_path / "x"
        assert subprocess.run([seven, "x", f"-p{password}", f"-o{out}", str(archive)], capture_output=True).returncode == 0
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        dump = out / manifest["dump"]
        assert hashlib.sha256(dump.read_bytes()).hexdigest() == manifest["dump_sha256"] and manifest["dump_bytes"] == dump.stat().st_size > 0
        assert manifest["schemas"] == ["pub", "pub_internal", "metadata", "tenancy", "scenario"] and manifest["roles"] == sorted(ROLES, key=manifest["roles"].index) and set(manifest["roles"]) == ROLES
        # Flyway's history: the baseline, then every file of the checkout above it (a new migrate_pub_NNN file needs no edit here)
        above = [f.name.split("_")[2] for f in apply_pub.files() if int(f.name.split("_")[2]) > 11]
        assert [m.split("|")[:2] for m in manifest["migrations"]] == [["011", "BASELINE"]] + [[v, "SQL"] for v in above] and above
        assert {line.split()[2] for line in (out / "roles.sql").read_text(encoding="utf-8").splitlines() if line.startswith("CREATE ROLE")} == ROLES
        # a container that is not there, and a key that is not set, each fail loudly and leave nothing new behind
        before = sorted(p.name for p in folder.iterdir())
        env.write_text("POSTGRES_USER=x\n", encoding="utf-8")
        with pytest.raises(SystemExit, match="no unencrypted fallback"):
            b.main(args)
        assert sorted(p.name for p in folder.iterdir()) == before
        env.write_text(f"BACKUP_ENCRYPT_PASSWORD={password}\n", encoding="utf-8")
        subprocess.run(["docker", "stop", name], capture_output=True, timeout=120)
        with pytest.raises(SystemExit):
            b.main(args)
        assert sorted(p.name for p in folder.iterdir()) == before
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=120)


def test_an_archive_cut_short_stops_the_run_so_the_wrapper_and_the_unit_ping_fail(faked):
    faked["folder"].mkdir(parents=True)
    older = faked["folder"] / "pgdt_pub_20261130_024500.7z"
    older.write_bytes(b"z" * 10_000)                                         # the fake's new archive is 100 bytes
    t = older.stat().st_mtime - 86400
    os.utime(older, (t, t))
    with pytest.raises(SystemExit, match="of the one before"):
        b.main(faked["args"])
    assert len(list(faked["folder"].glob("pgdt_pub_*.7z"))) == 2


def test_7zip_is_found_as_every_backup_finds_it_and_none_is_a_stop(tmp_path, monkeypatch):
    """The production account has 7-Zip's own Linux build, 7zz, and no 7z (install_user_env.sh --role prd): the publication backup takes the
    warehouse backup's lookup (PGDT_SEVEN_ZIP, then 7z, 7zz or 7za on PATH), and a missing 7-Zip is still a stop with nothing written."""
    seven = tmp_path / "7zz"
    seven.write_bytes(b"")
    monkeypatch.setenv(w.SEVEN_ZIP_ENV, str(seven))
    assert b.find_seven_zip() == str(seven)
    monkeypatch.delenv(w.SEVEN_ZIP_ENV)
    monkeypatch.setattr(w.shutil, "which", lambda name: str(seven) if name == "7zz" else None)
    assert b.find_seven_zip() == str(seven)                                                   # 7zz alone on PATH, as on ESI
    monkeypatch.setattr(w.shutil, "which", lambda name: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "none"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "none"))
    with pytest.raises(SystemExit, match="backup stopped: 7-Zip was not found"):
        b.find_seven_zip()


def test_the_production_container_name_passes_the_pub_guard_and_another_does_not(monkeypatch):
    """The production units name the publication database pgdt_pub_prd (conf/deploy/host_tasks.yaml prd_host_services), so that this guard,
    unchanged, admits it; the staging and production unit names of the other containers stay refused."""
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_prd")
    assert apply_pub.container() == "pgdt_pub_prd"
    for other in ("pgdt-prd-pubdb", "pgdt-stg-pubdb", "pgdt-prd-kcdb"):
        monkeypatch.setenv("DT_PUB_CONTAINER", other)
        with pytest.raises(SystemExit, match="refusing container"):
            apply_pub.container()
