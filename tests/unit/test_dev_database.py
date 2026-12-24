"""The development database and the warehouse of record on ESI (db/dev_database.py, run as `archive_warehouse.py devdb` and `record`), with
subprocess faked: no Docker, no database. Under test: an allowlist of schemas, the guard against relations that read a withheld schema, the
restore drill's dump of its copy handed over with its manifest, refused at the dump and again at the restore; `devdb pull`; the command
lines; a live development copy replaced only by one whose check line (db/dev_database_init/check.sql) is in its log, on the other of two
volumes; and a record restored only into an empty slot, never swapped, trusted only on both check lines."""
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db"))
import archive_warehouse as w  # noqa: E402
import build_image  # noqa: E402  (the builds of db/Dockerfile per major, from db/base_images.json)
import dev_database as d  # noqa: E402
import e13_freeze  # noqa: E402  (the freeze, whose NOLOGIN on dbt_runner the record's roles file undoes)

DB = d.DEFAULT_DB


@pytest.fixture(autouse=True)
def _hermetic_environment(monkeypatch):
    """Whatever the runner holds (DT_DSN, DT_DB_ROLE, the PG* client variables), a test sees only what it sets itself."""
    for name in ("DT_DSN", "DT_DB_CONTAINER", "DT_DB_ROLE", "PGDT_CI_RO_DSN_FILE", "DT_DB_SUPERUSER", "ALLOW_DB_WRITE",
                 "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSERVICE", "PGOPTIONS", "PGPASSFILE", "PGSSLMODE", "PGCONNECT_TIMEOUT"):
        monkeypatch.delenv(name, raising=False)
# The roles of a warehouse frozen at T0 (db/e13_freeze.py): dbt_runner is NOLOGIN there, with the warehouse's own connection limit.
RUNNER_FROZEN = "ALTER ROLE dbt_runner WITH NOSUPERUSER INHERIT NOCREATEROLE NOCREATEDB NOLOGIN NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;"
ROLES_SQL = f"""CREATE ROLE dbt_runner;
{RUNNER_FROZEN}
CREATE ROLE pgdt_ci_ro;
ALTER ROLE pgdt_ci_ro WITH NOSUPERUSER INHERIT NOCREATEROLE NOCREATEDB LOGIN NOREPLICATION NOBYPASSRLS;
CREATE ROLE postgres;
ALTER ROLE postgres WITH SUPERUSER INHERIT CREATEROLE CREATEDB LOGIN REPLICATION BYPASSRLS;
"""
# A dump of named schemas (pg_dump --schema each) has no DATABASE entry, and creates the schema public, owned by pg_database_owner.
PUBLIC_LINE = "10; 2615 2200 SCHEMA - public pg_database_owner"
PUBLIC_KEPT = ["4101; 0 0 COMMENT - SCHEMA public pg_database_owner", "4102; 0 0 ACL - SCHEMA public pg_database_owner"]
TOC = f""";
; Archive created at 2026-12-03 10:00:00 JST
;
; Selected TOC Entries:
;
8; 2615 2200 SCHEMA - canonical postgres
{PUBLIC_LINE}
{PUBLIC_KEPT[0]}
{PUBLIC_KEPT[1]}
9; 3079 16385 EXTENSION - postgis
4100; 0 0 COMMENT - EXTENSION postgis
220; 1259 16500 TABLE canonical substation_master postgres
221; 1259 16510 TABLE public_data flow_measured postgres
222; 1259 16520 TABLE public_data flow_measured_tepco_fy2024 postgres
4500; 0 0 TABLE ATTACH public_data flow_measured_tepco_fy2024 postgres
5000; 0 16500 TABLE DATA canonical substation_master postgres
5001; 0 16520 TABLE DATA public_data flow_measured_tepco_fy2024 postgres
6000; 3256 16600 POLICY canonical substation_master read_ci postgres
"""
TOC_TABLES = 3
OUTSIDE = "240; 1259 16900 TABLE scratch notes postgres"           # a table in a schema outside the allowlist
DUMP_BYTES = b"PGDMP" + b"\x00" * 2000
PASSED = "pgdt-dev-db check passed: 3 tables, as the table of contents lists; the extensions; 5968 rows in canonical.substation_master"
FAILED = "pgdt-dev-db check failed: 2 tables were restored, and the table of contents has 3"


def done(cmd, out=b"", rc=0, err=b""):
    return subprocess.CompletedProcess(cmd, rc, out, err)


# ---- the table of contents: the one check, at the dump and at the restore


def test_a_table_of_contents_of_the_allowed_schemas_passes_and_its_tables_are_counted():
    assert d.check_toc(TOC) == TOC_TABLES


def test_an_empty_table_of_contents_is_refused():
    with pytest.raises(w.Failure, match="no entry"):
        d.check_toc(";\n; Selected TOC Entries:\n;\n")


@pytest.mark.parametrize("line", ["240; 1259 16900 TABLE scratch notes postgres",
                                  "5002; 0 16900 TABLE DATA scratch notes postgres",
                                  "4501; 0 0 TABLE ATTACH scratch notes_fy2024 postgres"])
def test_a_table_outside_the_allowlist_of_schemas_is_refused(line):
    with pytest.raises(w.Failure, match="1 table entries outside the allowlist of schemas") as e:
        d.check_toc(TOC + line + "\n")
    assert "notes" not in str(e.value)


def test_the_allowlist_is_every_schema_but_the_withheld_ones_and_the_extensions_are_check_sqls():
    assert d.ALLOWED_SCHEMAS == ("canonical", "dbt_dev", "dbt_prod", "digital_twin", "grid", d.ESTIMATES_SCHEMA, "metadata", "public",
                                 "public_data", "raw_data", "release", "staging", "validation")
    assert d.WITHHELD_SCHEMAS == ("archive", "exp_estimation", "dbt_dev_elementary", "dbt_prod_elementary")
    assert not set(d.ALLOWED_SCHEMAS) & set(d.WITHHELD_SCHEMAS)
    check = (d.INIT / "check.sql").read_text(encoding="utf-8")
    assert re.search(r"ARRAY\[([^\]]*)\]", check).group(1) == ", ".join(f"'{e}'" for e in d.EXTENSIONS)


# ---- the guard, run before pg_dump


def test_the_guard_passes_on_no_row_and_its_sql_looks_where_the_brief_names():
    d.check_guard("")
    d.check_guard("\n\n")
    sql = (d.INIT / "guard.sql").read_text(encoding="utf-8")
    for needle in ("pg_rewrite", "confrelid", "{allowed}", "{withheld}", "{extensions}", "pg_extension"):
        assert needle in sql, needle


def test_the_guard_binds_each_list_as_one_literal_and_leaves_the_rest_of_its_text_as_it_is():
    sql = (d.INIT / "guard.sql").read_text(encoding="utf-8")
    bound = d.guard_query().as_string()
    for name, values in (("allowed", d.ALLOWED_SCHEMAS), ("withheld", d.WITHHELD_SCHEMAS), ("extensions", d.EXTENSIONS)):
        sql = sql.replace("{" + name + "}", "'" + ",".join(values) + "'")
    assert bound == sql and "{" not in bound and "format('%I.%I" in bound


GUARD_ROWS = {
    "derived": "derived|public.v_mix, a view that leaves, reads a relation in the withheld schema archive",
    "foreign key": "foreign key|fk_run on canonical.link references a table in a withheld schema",
    "schema": "schema|the schema scratch is not in the allowlist",
}


# ---- the restore drill's copy (pgdt-svc): the dump, handed to the development account


DRILL = "pgdt_wh_drill"
HSTAMP = "20261220_061500"
HSTEM = f"{DB}_dev_{HSTAMP}"
BACKUP = {"label": "20261219-200000F_20261220-003000D", "timestamp": {"start": 1798200000, "stop": 1798203600}}
REPLAY = "1798210000.25"                                                    # the copy's last replayed transaction, epoch seconds
NEWEST = "migrate_202612211200_elementary_schemas.sql"


def utc(epoch):
    return datetime.datetime.fromtimestamp(float(epoch), datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeCopy:
    """subprocess.run for the drill's copy pgdt_wh_drill (docker exec of pg_dump, pg_restore -l, pg_dumpall and rm; docker cp), and `sql`, the
    drill's wh_sql there, which answers the guard and the newest migration. Every call is recorded in order."""

    def __init__(self, toc=TOC, roles=ROLES_SQL, guard=""):
        self.toc, self.roles, self.guard, self.calls = toc, roles, guard, []

    def __call__(self, cmd, **kw):
        cmd = list(cmd)
        self.calls.append(cmd)
        assert cmd[0] == "docker" and kw["timeout"] > 0 and "shell" not in kw
        if cmd[1] == "cp":
            target = pathlib.Path(cmd[3])
            assert cmd[2].startswith(f"{DRILL}:/tmp/") and target.name.endswith(".partial"), "copied out of the copy as <name>.partial"
            target.write_bytes(self.roles.encode() if cmd[2].endswith(w.GLOBALS_SUFFIX) else DUMP_BYTES)
            return done(cmd)
        assert cmd[1:3] == ["exec", DRILL] and "psql" not in cmd, cmd
        return done(cmd, self.toc.encode() if "pg_restore" in cmd else b"")

    def sql(self, text):
        self.calls.append(["sql", text])
        if text == d.NEWEST_MIGRATION_SQL:
            return f"newest|{NEWEST}\n"
        assert text == d.guard_query().as_string(None), "the guard, rendered, is the one other statement"
        return self.guard

    def named(self, word):
        return [c for c in self.calls if word in c]


def handoff(tmp_path, monkeypatch, fake, replay=REPLAY, events=None):
    """d.handoff into tmp_path/handoff with `fake`; returns (the folder, the manifest, the lines logged). With `events`, every chmod and replace."""
    folder = tmp_path / "handoff"
    folder.mkdir(exist_ok=True)
    monkeypatch.setattr(w.subprocess, "run", fake)
    if events is not None:
        chmod, replace = os.chmod, os.replace
        monkeypatch.setattr(d.os, "chmod", lambda p, m: events.append(("chmod", pathlib.Path(p).name, m)) or chmod(p, m))
        monkeypatch.setattr(d.os, "replace", lambda a, b: events.append(("replace", pathlib.Path(a).name, pathlib.Path(b).name)) or replace(a, b))
    lines = []
    manifest = d.handoff(folder, DRILL, fake.sql, BACKUP, replay, lambda line, err=False: lines.append(line), stamp=HSTAMP)
    return folder, manifest, lines


def test_the_drill_dumps_the_allowlist_of_its_copy_after_the_guard_and_writes_each_file_partial_then_0640_then_renamed(tmp_path, monkeypatch):
    fake, events = FakeCopy(), []
    folder, manifest, lines = handoff(tmp_path, monkeypatch, fake, events=events)
    guard, pg_dump = fake.named("sql")[0], fake.named("pg_dump")[0]
    assert guard[1] == d.guard_query().as_string(None) and f"'{','.join(d.ALLOWED_SCHEMAS)}'" in guard[1], "rendered by psycopg, never by hand"
    assert fake.calls.index(guard) < fake.calls.index(pg_dump), "the guard runs before pg_dump"
    assert pg_dump[:8] == ["docker", "exec", DRILL, "pg_dump", "-U", d.SUPERUSER, "-d", DB] and "-Fc" in pg_dump and "--no-large-objects" in pg_dump
    assert [a[len("--schema="):] for a in pg_dump if a.startswith("--schema=")] == list(d.ALLOWED_SCHEMAS)
    assert [a[len("--extension="):] for a in pg_dump if a.startswith("--extension=")] == list(d.EXTENSIONS)
    assert not [a for a in pg_dump if a.startswith(("--exclude", "-N", "-n", "-b", "--large-objects", "--blobs"))]
    pg_dumpall = fake.named("pg_dumpall")[0]
    assert pg_dumpall[:3] == ["docker", "exec", DRILL] and "--globals-only" in pg_dumpall and "--no-role-passwords" in pg_dumpall
    toc = fake.named("-l")[0]
    assert toc[:4] == ["docker", "exec", DRILL, "pg_restore"] and toc[-1] == pg_dump[-1]       # the dump in the copy's /tmp
    assert fake.calls.index(toc) < min(fake.calls.index(c) for c in fake.named("cp")), "the toc is read before anything is copied out"
    assert fake.named("rm")[-1][-2:] == [pg_dump[-1], pg_dumpall[-1]]                         # the copies in the container removed
    dump, roles, json_name = f"{HSTEM}.dump", f"{HSTEM}{w.GLOBALS_SUFFIX}", f"{HSTEM}.json"
    assert events == [("chmod", f"{roles}.partial", 0o640), ("replace", f"{roles}.partial", roles),
                      ("chmod", f"{dump}.partial", 0o640), ("replace", f"{dump}.partial", dump),
                      ("chmod", f"{json_name}.partial", 0o640), ("replace", f"{json_name}.partial", json_name)], "the manifest last"
    assert sorted(p.name for p in folder.iterdir()) == sorted([dump, roles, json_name])
    if os.name == "posix":
        assert all(p.stat().st_mode & 0o777 == 0o640 for p in folder.iterdir())
    assert json.loads((folder / json_name).read_text(encoding="utf-8")) == manifest == {
        "files": [{"name": dump, "bytes": len(DUMP_BYTES), "sha256": hashlib.sha256(DUMP_BYTES).hexdigest()},
                  {"name": roles, "bytes": len(ROLES_SQL.encode()), "sha256": hashlib.sha256(ROLES_SQL.encode()).hexdigest()}],
        "tables": TOC_TABLES, "backup": BACKUP["label"], "as_of": utc(REPLAY), "newest_migration": NEWEST}
    assert re.fullmatch(r"devdb dump: \d+ s", lines[-2])
    assert lines[-1] == f"devdb dump {HSTEM} written: as of {utc(REPLAY)} UTC, newest migration {NEWEST}, {TOC_TABLES} tables"


def test_the_newest_migration_is_read_from_flyways_history_alone():
    # #1762: Flyway's history is the record of applied versions; the warehouse's compatibility view over it is not read.
    q = " ".join(d.NEWEST_MIGRATION_SQL.split())
    assert "FROM metadata.flyway_schema_history WHERE success AND version IS NOT NULL AND type = 'SQL' ORDER BY installed_rank DESC LIMIT 1" in q
    assert q.startswith("SELECT 'newest|' || script ") and "schema_migrations " not in q


def test_a_copy_that_replayed_nothing_is_as_of_its_backups_stop_time(tmp_path, monkeypatch):
    _folder, manifest, _lines = handoff(tmp_path, monkeypatch, FakeCopy(), replay="")
    assert manifest["as_of"] == utc(BACKUP["timestamp"]["stop"]) and manifest["as_of"].endswith("Z")


def test_the_drill_keeps_one_set_removes_only_its_own_names_and_the_partials_of_a_killed_run(tmp_path, monkeypatch):
    folder = tmp_path / "handoff"
    folder.mkdir()
    old = f"{DB}_dev_20261213_061500"
    kept = ["notes.txt", f"{DB}_record_20261213_061500.dump", f"{old}.dump.bak"]                # names the drill never writes
    for name in (f"{old}.dump", f"{old}{w.GLOBALS_SUFFIX}", f"{old}.json", f"{old}.dump.partial", *kept):
        (folder / name).write_bytes(b"x")
    handoff(tmp_path, monkeypatch, FakeCopy())
    assert sorted(p.name for p in folder.iterdir()) == sorted([f"{HSTEM}.dump", f"{HSTEM}{w.GLOBALS_SUFFIX}", f"{HSTEM}.json", *kept])


@pytest.mark.parametrize("kind", sorted(GUARD_ROWS))
def test_a_guard_row_refuses_the_dump_before_pg_dump_and_nothing_is_written_to_the_folder(tmp_path, monkeypatch, kind):
    folder = tmp_path / "handoff"
    folder.mkdir()
    (folder / f"{DB}_dev_20261213_061500.json").write_text("{}", encoding="utf-8")            # the last good set stays
    fake = FakeCopy(guard=GUARD_ROWS[kind] + "\n")
    with pytest.raises(w.Failure, match=r"the guard refuses the dump \(1 reasons") as e:
        handoff(tmp_path, monkeypatch, fake)
    assert GUARD_ROWS[kind].split("|", 1)[1] in str(e.value)
    assert not fake.named("pg_dump") and [p.name for p in folder.iterdir()] == [f"{DB}_dev_20261213_061500.json"]


@pytest.mark.parametrize("fault, message", [
    ({"toc": TOC + OUTSIDE + "\n"}, "outside the allowlist of schemas"),
    ({"roles": ROLES_SQL + "ALTER ROLE pgdt_ci_ro WITH PASSWORD 'SCRAM-SHA-256$4096:abc';\n"}, "PASSWORD clause"),
])
def test_a_dump_with_a_table_outside_the_allowlist_or_roles_with_a_password_is_refused_and_nothing_is_left(tmp_path, monkeypatch, fault, message):
    fake = FakeCopy(**fault)
    with pytest.raises(w.Failure, match=message):
        handoff(tmp_path, monkeypatch, fake)
    assert list((tmp_path / "handoff").iterdir()) == [] and fake.named("rm"), "the copies in the container are removed whatever happens"


def test_the_space_check_adds_twice_the_previous_dump_or_the_database_size_without_a_manifest(tmp_path):
    assert d.dump_room(tmp_path, 100) == 100
    (tmp_path / f"{DB}_dev_20261206_061500.json").write_text(json.dumps({"files": [{"bytes": 1}, {"bytes": 2}]}), encoding="utf-8")
    (tmp_path / f"{HSTEM}.json").write_text(json.dumps({"files": [{"bytes": 30}, {"bytes": 5}]}), encoding="utf-8")
    (tmp_path / f"{DB}_dev_20261227_061500.json.partial").write_text("{", encoding="utf-8")       # a manifest being written is not one
    assert d.dump_room(tmp_path, 100) == 70


def test_the_guard_names_every_reason():
    with pytest.raises(w.Failure, match=r"\(3 reasons") as e:
        d.check_guard("\n".join(GUARD_ROWS.values()) + "\n")
    assert all(row.split("|", 1)[1] in str(e.value) for row in GUARD_ROWS.values())


def test_the_nightly_backup_still_dumps_the_whole_database():
    argv = w.dump_argv("c", "u", "db", "/tmp/x.dump")
    assert argv == ["docker", "exec", "c", "pg_dump", "-U", "u", "-d", "db", "-Fc", "-f", "/tmp/x.dump"]


@pytest.mark.parametrize("argv", [["devdb", "send"], ["devdb", "dump"], ["record", "send", "--host", "esi"], ["record", "dump"],
                                  ["devdb", "--check"], ["record", "restore", "--container", "pgdt-db"]])
def test_the_windows_verbs_and_options_are_gone_and_end_in_argparses_usage_error(argv, capsys):
    with pytest.raises(SystemExit) as e:
        w.main(argv)
    assert e.value.code == 2 and capsys.readouterr().err.startswith("usage:")
    for name in ("send", "send_as", "source", "preflight", "guard", "SSH_OPTIONS"):
        assert not hasattr(d, name), name


def test_check_is_record_upgrades_alone(capsys):
    with pytest.raises(SystemExit) as e:
        w.main(["record", "restore", "--check"])
    assert e.value.code == 2 and "--check is for record upgrade" in capsys.readouterr().err


def test_the_allowlists_name_every_schema_a_migration_of_the_warehouse_creates():
    """Every CREATE SCHEMA of db/ but db/pub/ (the publication database's own) is allowed or withheld, and each list names only such
    schemas or ones the warehouse had before its migrations (its init files and dbt's)."""
    created = set()
    for path in (REPO / "db").rglob("*.sql"):
        if "pub" in path.relative_to(REPO / "db").parts:
            continue
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
        created |= set(re.findall(r"\bCREATE SCHEMA (?:IF NOT EXISTS )?(\w+)", text, re.I))
    assert created, "the scan finds the schemas"
    assert created <= set(d.ALLOWED_SCHEMAS) | set(d.WITHHELD_SCHEMAS), sorted(created - set(d.ALLOWED_SCHEMAS) - set(d.WITHHELD_SCHEMAS))
    assert {"dbt_dev_elementary", "dbt_prod_elementary"} <= set(d.WITHHELD_SCHEMAS) <= created   # withheld until the lead approves them


# ---- the ESI account: restore


def test_the_volumes_alternate_and_an_unknown_record_is_refused():
    assert d.other_volume(None) == "pgdt-dev-db-a"
    assert d.other_volume("pgdt-dev-db-a") == "pgdt-dev-db-b"
    assert d.other_volume("pgdt-dev-db-b") == "pgdt-dev-db-a"
    with pytest.raises(w.Failure, match="not one of"):
        d.other_volume("pgdt-dev-db-c")


def test_the_roles_file_loses_only_the_bootstrap_superusers_create():
    out = d.roles_sql(ROLES_SQL)
    assert "CREATE ROLE postgres;" not in out and "ALTER ROLE postgres WITH SUPERUSER" in out and "CREATE ROLE pgdt_ci_ro;" in out
    assert out == ROLES_SQL.replace("CREATE ROLE postgres;\n", ""), "devdb's roles are the source's, NOLOGIN included"


def test_the_records_roles_file_gives_dbt_runner_login_where_the_frozen_source_had_nologin():
    out = d.roles_sql(ROLES_SQL, d.RECORD.login)
    assert d.RECORD.login == (d.DBT_ROLE,) and d.DEVDB.login == ()
    assert RUNNER_FROZEN.replace(" NOLOGIN ", " LOGIN ") + "\n" in out and "NOLOGIN" not in out
    assert "CONNECTION LIMIT 2" in out and "CREATE ROLE postgres;" not in out, "only NOLOGIN changes"
    roles = lambda text: re.findall(r"^CREATE ROLE (\w+);", text, re.M)   # noqa: E731
    assert roles(out) == [r for r in roles(ROLES_SQL) if r != "postgres"], "no role is added or removed"
    others = [ln for ln in out.splitlines() if "dbt_runner" not in ln]
    assert others == [ln for ln in ROLES_SQL.splitlines() if "dbt_runner" not in ln and ln != "CREATE ROLE postgres;"]
    assert d.roles_sql(out, d.RECORD.login) == out, "a source where dbt_runner can log in is left as it is"


@pytest.mark.parametrize("text", [
    "CREATE ROLE pgdt_ci_ro;\nALTER ROLE pgdt_ci_ro WITH NOSUPERUSER NOLOGIN;\n",                     # no dbt_runner at all
    "CREATE ROLE dbt_runner_old;\nALTER ROLE dbt_runner_old WITH NOSUPERUSER NOLOGIN;\n",             # a name that only starts with it
])
def test_the_records_roles_file_without_dbt_runner_is_refused_and_no_other_role_is_given_login(text):
    with pytest.raises(w.Failure, match="has no role dbt_runner to give LOGIN"):
        d.roles_sql(text, d.RECORD.login)
    assert d.roles_sql(text) == text


def test_the_login_role_is_the_one_the_freeze_makes_nologin():
    assert e13_freeze.ROLE == d.DBT_ROLE and (d.DBT_ROLE, "PGDT_DBT_RUNNER_PASSWORD") in d.RECORD.passwords


def test_the_restore_list_leaves_out_only_the_entry_that_creates_public():
    out = d.restore_list(TOC)
    assert len(out.splitlines()) == len(TOC.splitlines())
    for line, listed in zip(TOC.splitlines(), out.splitlines(), strict=True):
        assert listed == (f";{line}" if line == PUBLIC_LINE else line), line
    assert all(ln in out.splitlines() for ln in PUBLIC_KEPT), "public's comment and grants apply to template0's public"
    assert d.check_toc(out) == TOC_TABLES, "every table entry stays"


@pytest.mark.parametrize("line", ["11; 2615 16390 SCHEMA - public_data postgres",
                                  "12; 2615 16391 SCHEMA - publication_notes postgres",
                                  "4103; 0 0 COMMENT - SCHEMA public pg_database_owner",
                                  "240; 1259 16900 TABLE public notes postgres"])
def test_other_entries_naming_public_stay_in_the_list(line):
    assert line in d.restore_list(TOC + line + "\n").splitlines()


def test_a_listing_without_public_is_left_as_it_is_and_two_are_refused():
    without = TOC.replace(PUBLIC_LINE + "\n", "")
    assert d.restore_list(without) == without
    with pytest.raises(w.Failure, match="2 entries that create the schema public"):
        d.restore_list(TOC + PUBLIC_LINE.replace("10;", "13;") + "\n")


class FakeDocker:
    """subprocess.run for the ESI account's docker CLI, holding its containers (name -> volume), volumes and networks. `init_passes` is
    whether the init files of a new container pass: the image's entrypoint then serves, or exits with the check's line in its log."""

    def __init__(self, init_passes=True, containers=None, toc=TOC, volumes=(), stuck=None, log=None, on_connect=None):
        self.init_passes, self.toc, self.log, self.on_connect = init_passes, toc, log, on_connect
        self.stuck = dict(stuck or {})                              # volume -> exit code of its `volume rm`; 0 exits clean and keeps it
        self.containers = dict(containers or {})
        self.volumes = set(self.containers.values()) | set(volumes)
        self.running = set(self.containers)
        self.networks, self.calls, self.copied, self.envs = set(), [], {}, {}

    def __call__(self, cmd, **kw):
        cmd = list(cmd)
        assert cmd[0] == "docker" and kw["timeout"] > 0 and "shell" not in kw
        self.calls.append(cmd)
        verb, rest = cmd[1], cmd[2:]
        if verb == "version":
            return done(cmd, b"27.3.1\n")
        if verb == "image":
            return done(cmd)
        if verb == "network":
            if rest[0] == "inspect":
                return done(cmd, rc=0 if rest[-1] in self.networks else 1)
            if rest[0] == "create":
                self.networks.add(rest[-1])
            if rest[0] == "connect" and self.on_connect:
                self.on_connect()
            return done(cmd)
        if verb == "container":
            name = rest[-1]
            if name not in self.containers:
                return done(cmd, rc=1, err=b"No such container")
            if "{{.State.Status}} {{.State.ExitCode}}" in rest:
                return done(cmd, b"running 0\n" if name in self.running else b"exited 3\n")
            return done(cmd, f"{self.containers[name]} ".encode())
        if verb == "volume":
            op, name = rest[0], rest[-1]
            if op == "inspect":
                return done(cmd, rc=0 if name in self.volumes else 1)
            if op == "rm" and name in self.stuck:
                return done(cmd, rc=self.stuck[name], err=b"volume is in use")
            (self.volumes.add if op == "create" else self.volumes.discard)(name)
            return done(cmd)
        if verb == "run":                                          # the table of contents, read from the dump on stdin
            assert "--rm" in rest and rest[rest.index("--network") + 1] == "none" and kw["stdin"].read() == DUMP_BYTES
            return done(cmd, self.toc.encode())
        if verb == "create":
            name = rest[rest.index("--name") + 1]
            self.containers[name] = rest[rest.index("--volume") + 1].split(":")[0]
            self.envs[name] = kw["env"]
            return done(cmd, b"c0ffee\n")
        if verb == "cp":
            self.copied[rest[1].split(":", 1)[1]] = pathlib.Path(rest[0]).read_bytes()
            return done(cmd)
        if verb == "start":
            if self.init_passes:
                self.running.add(rest[-1])
            return done(cmd)
        if verb == "exec":
            assert "pg_isready" in rest
            return done(cmd, rc=0 if rest[0] in self.running else 2)
        if verb == "logs":
            assert kw["stderr"] == subprocess.STDOUT                 # the server writes its log to its error stream
            env = self.envs.get(rest[-1], {})
            secret = env.get("PGDT_CI_RO_PASSWORD") or env.get("PGDT_DBT_RUNNER_PASSWORD")
            line = PASSED if self.init_passes else f"STATEMENT: ALTER ROLE pgdt_ci_ro PASSWORD '{secret}'\n{FAILED}"
            line = line if self.log is None else self.log
            return done(cmd, f"server starting\n{line}\n".encode())
        if verb == "rm":
            self.containers.pop(rest[-1], None)
            self.running.discard(rest[-1])
            return done(cmd)
        if verb == "rename":
            self.containers[rest[1]] = self.containers.pop(rest[0])
            if rest[0] in self.running:
                self.running.discard(rest[0])
                self.running.add(rest[1])
            return done(cmd)
        if verb == "stop":
            self.running.discard(rest[-1])
            return done(cmd)
        raise AssertionError(f"unexpected docker call {cmd}")

    def verbs(self, verb):
        return [c for c in self.calls if c[1] == verb]


STEM = f"{DB}_dev_20261203_101500"
AS_OF = "2026-12-03T00:59:58Z"


def put_dump(folder, stem, as_of=AS_OF):
    """A devdb dump as `devdb pull` leaves it: the dump, its roles file and the drill's manifest, which carries as_of."""
    (folder / f"{stem}.dump").write_bytes(DUMP_BYTES)
    (folder / f"{stem}{w.GLOBALS_SUFFIX}").write_bytes(ROLES_SQL.encode())
    (folder / f"{stem}.json").write_text(json.dumps({"as_of": as_of}), encoding="utf-8")


@pytest.fixture
def esi(tmp_path, monkeypatch):
    """A dump with its manifest in a setup folder, a secrets folder and a logs folder; systemctl recorded (the unit enabled, not running)."""
    setup, keys, logs = tmp_path / "setup", tmp_path / "config" / "dev-db", tmp_path / "logs"
    setup.mkdir(mode=0o700)
    put_dump(setup, STEM)
    monkeypatch.setenv(d.DEVDB.dir_env, str(keys))
    monkeypatch.setattr(d, "logs_dir", lambda: logs)
    monkeypatch.setattr(d, "POLL_S", 0)
    units = []
    monkeypatch.setattr(d, "systemctl", lambda *a: units.append(a) or a[0] != "is-active")
    return setup, keys, logs, units


def restore(setup, fake, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", fake)
    return w.main(["devdb", "restore", "--dir", str(setup), "--docker", "docker"])


def test_a_first_restore_goes_to_volume_a_and_a_second_to_b_removing_a(esi, monkeypatch, capsys):
    setup, keys, logs, units = esi
    fake = FakeDocker()
    assert restore(setup, fake, monkeypatch) == 0, capsys.readouterr().err
    assert (keys / "live").read_text() == "pgdt-dev-db-a\n" and fake.containers == {"pgdt-dev-db": "pgdt-dev-db-a"}
    assert (keys / "ci_dsn").read_text() == f"host=pgdt-dev-db port=5432 dbname={DB} user=pgdt_ci_ro\n"
    assert list(setup.iterdir()) == [], "the dump files are removed after a success"
    create = fake.verbs("create")[0]
    assert "--publish" not in create and "-p" not in create and create[create.index("--network") + 1] == "pgdt-dev"
    named = [create[i + 1] for i, a in enumerate(create) if a == "--env"]
    assert {"POSTGRES_PASSWORD", "PGDT_CI_RO_PASSWORD", f"PGDT_DEV_DB_NAME={DB}", f"PGDT_TOC_TABLES={TOC_TABLES}", "PGDT_RESTORE_JOBS=16"} <= set(named)
    env = fake.envs["pgdt-dev-db-next"]
    superuser, ci = (keys / "superuser").read_text().strip(), (keys / "pgdt_ci_ro").read_text().strip()
    assert env["POSTGRES_PASSWORD"] == superuser and env["PGDT_CI_RO_PASSWORD"] == ci
    assert d.AS_OF_ENV == "PGDT_COPY_AS_OF" and d.AS_OF_ENV in named and env[d.AS_OF_ENV] == AS_OF, "as_of by environment name"
    assert not any(AS_OF in a for a in create), "never in argv"
    assert not any(superuser in " ".join(c) or ci in " ".join(c) for c in fake.calls), "no password on a command line"
    initdb = sorted(k for k in fake.copied if k.startswith(d.INITDB))
    assert initdb == [f"{d.INITDB}/20_roles.sql", f"{d.INITDB}/30_restore.sh", f"{d.INITDB}/40_check.sql"]
    assert b"CREATE ROLE postgres;" not in fake.copied[f"{d.INITDB}/20_roles.sql"] and fake.copied[d.DUMP_IN] == DUMP_BYTES
    assert b"NOLOGIN" in fake.copied[f"{d.INITDB}/20_roles.sql"], "devdb gives no role LOGIN"
    assert fake.copied[f"{d.INITDB}/40_check.sql"] == (d.INIT / "check.sql").read_bytes()
    assert fake.copied[d.RESTORE_LIST_IN] == d.restore_list(TOC).encode() and f";{PUBLIC_LINE}".encode() in fake.copied[d.RESTORE_LIST_IN]
    assert not (setup / "restore.list").exists()
    assert ["network", "connect", "--alias", "pgdt-dev-db", "pgdt-dev", "pgdt-dev-db"] == fake.verbs("network")[-1][1:]
    assert ("start", d.DEVDB.unit) in units
    out = capsys.readouterr().out
    assert PASSED in out and f"{d.DEVDB.unit} started" in out and superuser not in out and ci not in out
    assert not (setup / "roles.sql").exists()

    put_dump(setup, f"{DB}_dev_20261204_101500")
    assert restore(setup, fake, monkeypatch) == 0
    assert (keys / "live").read_text() == "pgdt-dev-db-b\n" and fake.containers == {"pgdt-dev-db": "pgdt-dev-db-b"}
    assert fake.volumes == {"pgdt-dev-db-b"} and ["docker", "volume", "rm", "pgdt-dev-db-a"] in fake.calls
    assert (keys / "pgdt_ci_ro").read_text().strip() == ci, "the passwords are kept across rebuilds"


def test_a_failed_check_leaves_the_live_copy_and_removes_only_the_new_one(esi, monkeypatch, capsys):
    setup, keys, logs, units = esi
    keys.mkdir(parents=True)
    (keys / "live").write_text("pgdt-dev-db-a\n", encoding="utf-8")
    fake = FakeDocker(init_passes=False, containers={"pgdt-dev-db": "pgdt-dev-db-a"})
    assert restore(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and FAILED in err and "the live copy is as it was" in err
    assert fake.containers == {"pgdt-dev-db": "pgdt-dev-db-a"} and fake.volumes == {"pgdt-dev-db-a"} and fake.running == {"pgdt-dev-db"}
    assert ["docker", "rm", "-f", "pgdt-dev-db-next"] in fake.calls and ["docker", "volume", "rm", "pgdt-dev-db-b"] in fake.calls
    assert not fake.verbs("rename") and not fake.verbs("stop") and not units
    assert (keys / "live").read_text() == "pgdt-dev-db-a\n" and not (keys / "ci_dsn").exists()
    assert sorted(p.name for p in setup.iterdir()) == sorted([f"{STEM}.dump", f"{STEM}{w.GLOBALS_SUFFIX}", f"{STEM}.json"]), "kept for a second try"
    saved = [p.read_text() for p in logs.iterdir()]
    ci = (keys / "pgdt_ci_ro").read_text().strip()
    assert len(saved) == 1 and FAILED in saved[0] and ci not in saved[0] and "PASSWORD '***'" in saved[0]


def test_a_restore_whose_toc_has_a_table_outside_the_allowlist_is_refused_before_any_container(esi, monkeypatch, capsys):
    setup, _keys, _logs, _units = esi
    fake = FakeDocker(toc=TOC + OUTSIDE + "\n")
    assert restore(setup, fake, monkeypatch) == 1
    assert "outside the allowlist of schemas" in capsys.readouterr().err
    assert not fake.verbs("create") and not fake.verbs("volume") and fake.containers == {}


def test_a_live_container_on_another_volume_than_the_record_stops_the_run(esi, monkeypatch, capsys):
    setup, keys, _logs, _units = esi
    keys.mkdir(parents=True)
    (keys / "live").write_text("pgdt-dev-db-b\n", encoding="utf-8")
    fake = FakeDocker(containers={"pgdt-dev-db": "pgdt-dev-db-a"})
    assert restore(setup, fake, monkeypatch) == 1
    assert "fix the record" in capsys.readouterr().err and not fake.verbs("create") and fake.volumes == {"pgdt-dev-db-a"}


def test_a_next_volume_that_does_not_go_stops_the_run_before_any_container(esi, monkeypatch, capsys):
    setup, keys, _logs, _units = esi
    for stuck, message in (({"pgdt-dev-db-a": 1}, "docker volume rm pgdt-dev-db-a failed"),
                           ({"pgdt-dev-db-a": 0}, "volume pgdt-dev-db-a is still there after its removal")):
        fake = FakeDocker(volumes={"pgdt-dev-db-a"}, stuck=stuck)
        assert restore(setup, fake, monkeypatch) == 1
        assert message in capsys.readouterr().err
        assert not fake.verbs("create") and ["docker", "volume", "create", "--label", d.DEVDB.label, "pgdt-dev-db-a"] not in fake.calls
        assert not fake.verbs("rename") and not (keys / "live").exists()


def test_a_next_whose_log_lacks_the_check_line_is_not_swapped_and_is_left_for_inspection(esi, monkeypatch, capsys):
    setup, keys, _logs, units = esi
    keys.mkdir(parents=True)
    (keys / "live").write_text("pgdt-dev-db-a\n", encoding="utf-8")
    for log in ("database system is ready to accept connections",                        # the server answers; the init files never ran
                PASSED.replace("passed: 3 tables", "passed: 2 tables")):                   # a check line for another table of contents
        fake = FakeDocker(containers={"pgdt-dev-db": "pgdt-dev-db-a"}, log=log)
        assert restore(setup, fake, monkeypatch) == 1
        err = capsys.readouterr().err
        assert "has no line `pgdt-dev-db check passed: 3 tables" in err and "left for inspection" in err
        assert fake.containers == {"pgdt-dev-db": "pgdt-dev-db-a", "pgdt-dev-db-next": "pgdt-dev-db-b"}
        assert not fake.verbs("rename") and not fake.verbs("stop") and not units
        assert (keys / "live").read_text() == "pgdt-dev-db-a\n" and not (keys / "ci_dsn").exists()
        assert len(list(setup.glob("*.dump"))) == 1, "the dump stays for a second try"


def test_the_live_record_is_written_before_network_connect_and_a_stuck_old_volume_is_a_warning(esi, monkeypatch, capsys):
    setup, keys, _logs, _units = esi
    keys.mkdir(parents=True)
    (keys / "live").write_text("pgdt-dev-db-a\n", encoding="utf-8")
    seen = []
    fake = FakeDocker(containers={"pgdt-dev-db": "pgdt-dev-db-a"}, stuck={"pgdt-dev-db-a": 1},
                      on_connect=lambda: seen.append((keys / "live").read_text()))
    older = setup / f"{DB}_dev_20261201_101500.dump"
    older.write_bytes(DUMP_BYTES)
    assert restore(setup, fake, monkeypatch) == 0, capsys.readouterr().err
    assert seen == ["pgdt-dev-db-b\n"]
    captured = capsys.readouterr()
    assert "warning:" in captured.err and "remove pgdt-dev-db-a by hand" in captured.err and "FAILED" not in captured.err
    assert "pgdt-dev-db is live on pgdt-dev-db-b" in captured.out and "pgdt-dev-db-a removed" not in captured.out
    assert fake.containers == {"pgdt-dev-db": "pgdt-dev-db-b"} and (keys / "live").read_text() == "pgdt-dev-db-b\n"
    assert [p.name for p in setup.iterdir()] == [older.name], "only this run's dump files are removed"


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_a_dump_folder_other_accounts_may_enter_is_refused(esi, monkeypatch, capsys):
    setup, _keys, _logs, _units = esi
    os.chmod(setup, 0o750)
    fake = FakeDocker()
    assert restore(setup, fake, monkeypatch) == 1
    assert "lets other accounts in" in capsys.readouterr().err and not fake.calls


def test_a_devdb_dump_without_its_manifest_is_refused_before_any_container(esi, monkeypatch, capsys):
    setup, _keys, _logs, _units = esi
    (setup / f"{STEM}.json").unlink()
    fake = FakeDocker()
    assert restore(setup, fake, monkeypatch) == 1
    assert f"has no manifest {STEM}.json with its as_of" in capsys.readouterr().err and not fake.calls


@pytest.fixture
def handed(tmp_path, monkeypatch, esi):
    """The drill's handoff folder (PGDT_DEVDB_HANDOFF_DIR) with one dump and its manifest, as handoff() writes them; the setup folder empty."""
    setup, keys, _logs, _units = esi
    for p in list(setup.iterdir()):
        p.unlink()
    folder = tmp_path / "handoff"
    folder.mkdir()
    files = {f"{HSTEM}.dump": DUMP_BYTES, f"{HSTEM}{w.GLOBALS_SUFFIX}": ROLES_SQL.encode()}
    for name, data in files.items():
        (folder / name).write_bytes(data)
    manifest = {"files": [{"name": n, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in files.items()],
                "tables": TOC_TABLES, "backup": BACKUP["label"], "as_of": AS_OF, "newest_migration": NEWEST}
    (folder / f"{HSTEM}.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setenv(d.HANDOFF_SETTING, str(folder))
    return folder, setup, keys


def test_without_the_setting_the_handoff_is_the_default_folder_outside_the_drill_accounts_home(monkeypatch, tmp_path):
    """#1380: the drill (as pgdt-svc) and the development account's pull find the same folder with no host env line; it is not in a home,
    so the development account is never given search on pgdt-svc's."""
    assert d.HANDOFF_DIR == "/srv/pgdt-devdb-handoff" and not d.HANDOFF_DIR.startswith("/home/")
    monkeypatch.delenv(d.HANDOFF_SETTING, raising=False)
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no-host.env"))
    (tmp_path / "default").mkdir()
    monkeypatch.setattr(d, "HANDOFF_DIR", str(tmp_path / "default"))
    assert d.handoff_dir() == tmp_path / "default"
    (tmp_path / "named").mkdir()
    monkeypatch.setenv(d.HANDOFF_SETTING, str(tmp_path / "named"))                  # a named folder wins
    assert d.handoff_dir() == tmp_path / "named"


def pull(setup, fake, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", fake)
    return w.main(["devdb", "pull", "--dir", str(setup), "--docker", "docker"])


def test_pull_copies_and_restores_the_drills_newest_dump_and_records_its_source_only_after_the_swap(handed, monkeypatch, capsys):
    folder, setup, keys = handed
    before = sorted(p.name for p in folder.iterdir())
    seen = []
    fake = FakeDocker(on_connect=lambda: seen.append((keys / d.SOURCE).exists()))     # the swap's last docker step
    assert pull(setup, fake, monkeypatch) == 0, capsys.readouterr().err
    assert seen == [False] and (keys / d.SOURCE).read_text() == f"{HSTEM}.json\n", "source is written after the swap, never before"
    assert fake.containers == {"pgdt-dev-db": "pgdt-dev-db-a"} and fake.copied[d.DUMP_IN] == DUMP_BYTES
    assert fake.envs["pgdt-dev-db-next"][d.AS_OF_ENV] == AS_OF
    assert list(setup.iterdir()) == [] and sorted(p.name for p in folder.iterdir()) == before, "the drill's folder is only read"
    capsys.readouterr()
    again = FakeDocker(containers=dict(fake.containers))
    assert pull(setup, again, monkeypatch) == 0
    assert f"nothing new: the copy is {HSTEM}.json, as of {AS_OF}" in capsys.readouterr().out and not again.calls


def test_pull_stops_on_a_sha256_that_differs_before_restore_and_leaves_the_live_copy_as_it_is(handed, monkeypatch, capsys):
    folder, setup, keys = handed
    (folder / f"{HSTEM}.dump").write_bytes(DUMP_BYTES + b"!")                         # the drill replaced it during the copy
    keys.mkdir(parents=True)
    (keys / "live").write_text("pgdt-dev-db-a\n", encoding="utf-8")
    fake = FakeDocker(containers={"pgdt-dev-db": "pgdt-dev-db-a"})
    assert pull(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and "sha256 differs" in err and "the live copy is as it was" in err
    assert not fake.calls and not (keys / d.SOURCE).exists() and list(setup.iterdir()) == []


def test_pull_stops_without_the_handoff_setting_or_a_manifest(handed, monkeypatch, capsys, tmp_path):
    _folder, setup, _keys = handed
    monkeypatch.delenv(d.HANDOFF_SETTING)
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no-host.env"))
    monkeypatch.setattr(d, "HANDOFF_DIR", str(tmp_path / "missing"))           # no setting and no default folder
    assert pull(setup, FakeDocker(), monkeypatch) == 1 and d.HANDOFF_SETTING in capsys.readouterr().err
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv(d.HANDOFF_SETTING, str(tmp_path / "empty"))
    assert pull(setup, FakeDocker(), monkeypatch) == 1 and "has handed over no dump yet" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_the_secrets_folder_is_0700_and_each_file_0600(esi, monkeypatch):
    setup, keys, logs, _units = esi
    assert restore(setup, FakeDocker(), monkeypatch) == 0
    assert keys.stat().st_mode & 0o777 == 0o700
    for name in ("superuser", "pgdt_ci_ro", "ci_dsn", "live"):
        assert (keys / name).stat().st_mode & 0o777 == 0o600, name
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in logs.iterdir())
    # the one exception: the database runners' folder, readable by the container's user, inside the 0700 folder above
    assert (keys / d.RUNNER).stat().st_mode & 0o777 == 0o755
    assert all((keys / d.RUNNER / n).stat().st_mode & 0o777 == 0o644 for n in d.RUNNER_FILES)


def test_a_restore_writes_the_database_runners_two_files_and_nothing_else_there(esi, monkeypatch, capsys):
    setup, keys, _logs, _units = esi
    assert restore(setup, FakeDocker(), monkeypatch) == 0, capsys.readouterr().err
    out = capsys.readouterr()
    folder = keys / d.RUNNER
    assert sorted(p.name for p in folder.iterdir()) == sorted(d.RUNNER_FILES)
    assert (folder / "dsn").read_text() == (keys / "ci_dsn").read_text()
    secret = (keys / "pgdt_ci_ro").read_text().strip()
    assert (folder / "pgpass").read_text() == f"pgdt-dev-db:5432:*:pgdt_ci_ro:{secret}\n"
    assert secret not in out.out and secret not in out.err


def test_runner_files_is_devdb_s_alone_the_record_has_no_ci_role(capsys):
    with pytest.raises(SystemExit) as e:
        w.main(["record", "runner-files"])
    assert e.value.code == 2 and "runner-files is devdb's alone" in capsys.readouterr().err


def test_runner_files_writes_them_again_from_the_secrets_and_never_makes_a_password(esi, monkeypatch, capsys, tmp_path):
    setup, keys, _logs, _units = esi
    assert restore(setup, FakeDocker(), monkeypatch) == 0
    secret = (keys / "pgdt_ci_ro").read_text()
    (keys / d.RUNNER / "pgpass").unlink()
    assert w.main(["devdb", "runner-files"]) == 0
    assert (keys / d.RUNNER / "pgpass").is_file() and (keys / "pgdt_ci_ro").read_text() == secret
    assert secret.strip() not in capsys.readouterr().out
    (keys / "pgdt_ci_ro").write_text("", encoding="utf-8")
    assert w.main(["devdb", "runner-files"]) == 1 and "is empty" in capsys.readouterr().err
    assert (keys / "pgdt_ci_ro").read_text() == "", "no password is made here: it would not be the server's"
    monkeypatch.setenv(d.DEVDB.dir_env, str(tmp_path / "nowhere"))
    assert w.main(["devdb", "runner-files"]) == 1 and "no secrets folder" in capsys.readouterr().err


def test_a_password_with_pgpass_separators_is_escaped(tmp_path):
    keys = tmp_path / "k"
    keys.mkdir()
    keys.chmod(0o700)  # the runner files refuse a folder others can enter, whatever the umask
    (keys / "ci_dsn").write_text("host=pgdt-dev-db port=5432 dbname=x user=pgdt_ci_ro\n", encoding="utf-8")
    (keys / "pgdt_ci_ro").write_text("a:b\\c\n", encoding="utf-8")
    d.runner_files(keys, lambda *a, **k: None)
    assert (keys / d.RUNNER / "pgpass").read_text() == "pgdt-dev-db:5432:*:pgdt_ci_ro:a\\:b\\\\c\n"


def test_a_private_file_is_written_whole_and_a_password_is_made_once(tmp_path):
    path = tmp_path / "secret"
    first = d.password(path)
    assert len(first) >= 40 and d.password(path) == first
    d.write_private(path, "x\n")
    assert path.read_text() == "x\n" and not path.with_name("secret.tmp").exists()


# ---- the init files the image's entrypoint runs


def test_the_init_files_restore_with_owners_and_check_what_the_brief_names():
    restore_sh = (d.INIT / "restore.sh").read_text(encoding="utf-8")
    commands = [ln for ln in restore_sh.splitlines() if ln and not ln.startswith("#")]
    assert [c.split()[0] for c in commands] == ["createdb", "pg_restore", "rm", "vacuumdb"]
    # a dump of named schemas has no DATABASE entry: the database is made here, from template0, as the warehouse's was
    createdb, run, remove = commands[0].split(), commands[1].split(), commands[2].split()
    assert createdb == ["createdb", "--username", '"$POSTGRES_USER"', "--owner", '"$POSTGRES_USER"', "--template", "template0",
                        "--encoding", "UTF8", "--locale", "C", '"$PGDT_DEV_DB_NAME"']
    import yaml
    db_service = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["db"]["environment"]
    assert db_service["POSTGRES_INITDB_ARGS"].split() == ["--encoding=UTF8", "--locale=C"] and db_service["POSTGRES_USER"] == "postgres"
    # then everything into it, without --create, with the list that leaves out CREATE SCHEMA public
    assert "--create" not in run and "--exit-on-error" in run and "--no-owner" not in run and run[-1] == d.DUMP_IN
    assert run[run.index("--dbname") + 1] == '"$PGDT_DEV_DB_NAME"' and run[run.index("--use-list") + 1] == d.RESTORE_LIST_IN
    assert remove == ["rm", "-f", d.DUMP_IN, d.RESTORE_LIST_IN]
    assert "psql" not in restore_sh and "PGOPTIONS" not in restore_sh
    check = (d.INIT / "check.sql").read_text(encoding="utf-8")
    # a database that starts read-only fails the check, in both profiles: the copy is written to, the freeze is Windows' alone
    assert "FROM restored, register, missing, frozen" in check and "split_part(c, '=', 1) = 'default_transaction_read_only'" in check
    assert "current_setting('default_transaction_read_only')" in check and e13_freeze.SETTING == "default_transaction_read_only"
    for problem in ("the database sets default_transaction_read_only", "a new session on the database starts with"):
        assert problem in check, problem
    assert set(re.findall(r"\\getenv \w+ (\w+)", check)) == {"PGDT_DEV_DB_NAME", "PGDT_TOC_TABLES", "PGDT_CI_RO_PASSWORD", d.AS_OF_ENV}
    # devdb's copy carries the time it is as of, beside its mark and under the same condition; devdb's check fails without it (#1355)
    as_of = "ALTER DATABASE :\"db\" SET pgdt.copy_as_of TO :'copy_as_of';"
    assert check.count(as_of) == 1 and check.index("\\if :marks_copy") < check.index(as_of) < check.index("\\endif", check.index(as_of))
    missing = check[check.index("\\if :{?copy_as_of}"):check.index("\\set marks_copy false")]
    assert missing.index("\\set marks_copy true") < missing.index("\\else") < missing.index("pgdt-dev-db check failed") < missing.index("RAISE EXCEPTION")
    assert check.index("\\if :{?ci_password}") < check.index("\\if :{?copy_as_of}"), "devdb's alone: the record passes no CI password"
    assert "PASSWORD :'ci_password'" in check, "the password is bound by psql as a quoted literal"
    for extension in ("postgis", "postgis_raster", "h3", "h3_postgis", "pgcrypto", "pg_trgm"):
        assert f"'{extension}'" in check, extension
    assert "substation_master" in check and "RAISE EXCEPTION" in check
    assert "pgdt-dev-db check passed" in check and "pgdt-dev-db check failed" in check
    mark = f"ALTER DATABASE :\"db\" SET {d.COPY_SETTING} TO '{d.COPY_VALUE}';"
    assert check.count(mark) == 1 and check.index("\\if :passed") < check.index(mark) < check.index("\\echo pgdt-dev-db check passed")   # only a passed copy is marked
    # and only devdb's: the mark follows the CI role's password, which the record's restore never passes, so the record is never marked
    assert check.index("\\if :{?ci_password}") < check.index("\\set marks_copy true") < check.index("\\set marks_copy false") < check.index("\\if :passed")
    assert check.index("\\if :passed") < check.index("\\if :marks_copy") < check.index(mark) < check.index("\\endif", check.index(mark))
    assert "PGDT_CI_RO_PASSWORD" in dict(d.DEVDB.passwords).values() and "PGDT_CI_RO_PASSWORD" not in dict(d.RECORD.passwords).values()
    # the CI role's work_mem, devdb's alone too: C2's count(DISTINCT) spilled 118 GB at the server's 64MB on ESI
    work_mem = "ALTER ROLE pgdt_ci_ro SET work_mem = '512MB';"
    assert check.count(work_mem) == 1 and check.index("\\if :{?ci_password}") < check.index(work_mem) < check.index("\\set marks_copy true")
    assert "work_mem=64MB" in d.TUNING, "the server's own stays the warehouse's; only the CI role's sessions take more"


# ---- both profiles: the server's settings and the statistics


def test_both_profiles_run_with_the_warehouses_tuning_and_the_record_with_its_lasting_settings(esi, monkeypatch):
    import yaml
    compose_text = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    command = yaml.safe_load(compose_text)["services"]["db"]["command"]
    assert [command[i + 1] for i, a in enumerate(command) if a == "-c"] == list(d.RECORD_SETTINGS)
    lines = compose_text.splitlines()
    first = next(i for i, ln in enumerate(lines) if "shared_buffers=" in ln)            # the comment that lists the live values, two lines
    assert sorted(re.findall(r"(\w+=\w+)", " ".join(lines[first:first + 2]))) == sorted(d.TUNING)
    assert d.DEVDB.settings == () and d.RECORD.settings == d.RECORD_SETTINGS
    setup, _keys, _logs, _units = esi
    fake = FakeDocker()
    assert restore(setup, fake, monkeypatch) == 0
    create = fake.verbs("create")[0]
    assert create[create.index(d.SERVERS[d.DEFAULT_MAJOR].image) + 1:] == ["postgres", *d.SERVER]
    assert [create[i + 1] for i, a in enumerate(create) if a == "-c"][:len(d.TUNING)] == list(d.TUNING)


# ---- the PostgreSQL major of a new environment (#1124)


def test_a_new_environment_is_made_on_18_on_trixie_and_16_stays_selectable():
    assert d.DEFAULT_MAJOR == "18" and set(d.SERVERS) == {"16", "18"}
    table = json.loads((REPO / "db" / "base_images.json").read_text(encoding="utf-8"))
    assert table["18"]["debian"] == "trixie" and table["16"]["debian"] == "bullseye"
    for major, server in d.SERVERS.items():
        assert server.major == major and server.image.split(":", 1)[1].startswith(f"{major}-")
        assert server.pgdata == server.mount or server.pgdata.startswith(server.mount + "/")
    assert d.SERVERS["18"].mount == "/var/lib/postgresql" and d.SERVERS["18"].pgdata == "/var/lib/postgresql/18/data", "the production cut's layout"
    assert d.SERVERS["16"].mount == d.SERVERS["16"].pgdata == "/var/lib/postgresql/data"
    assert d.IMAGE == d.SERVERS["16"].image and d.PITR_IMAGE == d.SERVERS["16"].pitr, "the record runs 16 until the cut"
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    assert compose["services"]["db"]["image"] == d.IMAGE
    # the 18 tags are the ones the upgrade rehearsal builds (db/build_image.py, RUNBOOK "Major upgrade rehearsal")
    assert build_image.server_tag("18", d.SERVERS["18"].image + "-pgbackrest2.60.0") == d.SERVERS["18"].image


@pytest.mark.parametrize("args, major", [((), "18"), (("--pg-major", "16"), "16"), (("--pg-major", "18"), "18")])
def test_the_restore_runs_on_the_chosen_major_with_the_volume_at_its_mount_and_its_pgdata(esi, monkeypatch, args, major):
    setup, _keys, _logs, _units = esi
    fake = FakeDocker()
    monkeypatch.setattr(w.subprocess, "run", fake)
    assert w.main(["devdb", "restore", "--dir", str(setup), "--docker", "docker", *args]) == 0
    server = d.SERVERS[major]
    (run,) = fake.verbs("run")
    assert server.image in run, "the table of contents is read with the same major's pg_restore"
    create = fake.verbs("create")[0]
    assert create[create.index(server.image) + 1] == "postgres"
    assert create[create.index("--volume") + 1] == f"pgdt-dev-db-a:{server.mount}" and f"PGDATA={server.pgdata}" in create
    assert not [a for a in create if a.startswith("pgdt-postgis-h3:") and a != server.image]


def test_prepare_builds_an_absent_image_for_its_major_from_the_table_without_the_cache():
    calls = []

    class Absent(d.Docker):
        """Neither the image nor the network exists; every command is recorded."""
        def __call__(self, *args, **kw):
            calls.append(list(args))
            return ""

        def ok(self, *args):
            return args[0] not in ("image", "network")

    d.prepare(Absent("docker"), lambda *a, **k: None, d.DEVDB, d.SERVERS["18"])
    (build,) = [c for c in calls if c[0] == "build"]
    assert build == build_image.command("18", d.SERVERS["18"].image)[1:]
    assert "--no-cache" in build and "PG_MAJOR=18" in build and any(a.startswith("BASE_IMAGE=postgis/postgis:18-") for a in build)


def test_pg_major_is_for_restore_alone(capsys):
    with pytest.raises(SystemExit) as e:
        w.main(["record", "upgrade", "--pg-major", "16"])
    assert e.value.code == 2 and "--pg-major is for restore" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        w.main(["devdb", "restore", "--pg-major", "17"])


def test_the_record_restores_on_16_alone_until_the_cut(capsys):
    """The warehouse of record changes major only in the lead's window: its restore defaults to 16 and refuses 18, which has no PITR
    while SERVERS["18"].pitr is None (RUNBOOK, "Upgrading the warehouse of record to PostgreSQL 18")."""
    assert d.RECORD.majors == ("16",) and d.DEVDB.majors[0] == d.DEFAULT_MAJOR == "18"
    with pytest.raises(SystemExit) as e:
        w.main(["record", "restore", "--pg-major", "18"])
    assert e.value.code == 2 and "record restore takes PostgreSQL 16 alone" in capsys.readouterr().err


def test_restore_sh_analyses_the_restored_database_before_the_checks_in_both_profiles():
    lines = [ln for ln in (d.INIT / "restore.sh").read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    vacuum = next(i for i, ln in enumerate(lines) if ln.startswith("vacuumdb "))
    assert vacuum > next(i for i, ln in enumerate(lines) if ln.startswith("pg_restore "))
    assert lines[vacuum].split() == ["vacuumdb", "--username", '"$POSTGRES_USER"', "--dbname", '"$PGDT_DEV_DB_NAME"', "--analyze-only", "--jobs", "8"]
    for profile in (d.DEVDB, d.RECORD):
        names = [name for _src, name in profile.init]
        assert "30_restore.sh" in names and sorted(names) == names and "40_check.sql" in names, profile.verb
        assert d.ROLES_INIT < "30_restore.sh" < "40_check.sql"


# ---- the warehouse of record: the ESI account


RSTEM = f"{DB}_record_20261203_101500"
RECORD_OK = ("pgdt-db record check passed: 14 row-security policies on substation_master and estimation_run; "
             "TCP admits dbt_runner, pgdt_migrator, pgdt_engine, dbt_dev_runner and pgdt_verify_ro alone, by scram-sha-256")
BOTH = f"{PASSED}\n{RECORD_OK}"


@pytest.fixture
def record_esi(tmp_path, monkeypatch):
    """A record dump pair in a setup folder, a secrets folder and a logs folder; systemctl and swap recorded (neither may be called)."""
    setup, keys, logs = tmp_path / "setup", tmp_path / "config" / "db", tmp_path / "logs"
    setup.mkdir(mode=0o700)
    (setup / f"{RSTEM}.dump").write_bytes(DUMP_BYTES)
    (setup / f"{RSTEM}{w.GLOBALS_SUFFIX}").write_bytes(ROLES_SQL.encode())
    monkeypatch.setenv(d.RECORD.dir_env, str(keys))
    monkeypatch.setattr(d, "logs_dir", lambda: logs)
    monkeypatch.setattr(d, "POLL_S", 0)
    units, swaps = [], []
    monkeypatch.setattr(d, "systemctl", lambda *a: units.append(a) or True)
    monkeypatch.setattr(d, "swap", lambda *a, **k: swaps.append(a))
    return setup, keys, logs, units, swaps


def restore_record(setup, fake, monkeypatch):
    monkeypatch.setattr(w.subprocess, "run", fake)
    return w.main(["record", "restore", "--dir", str(setup), "--docker", "docker"])


def never_swapped(fake, swaps):
    """No record path renames a container, moves one between networks, removes a volume it did not make, or reaches swap()."""
    assert not swaps and not fake.verbs("rename")
    assert not [c for c in fake.verbs("network") if c[2] in ("connect", "disconnect")]
    assert all(c[-1] == "pgdt-db-data" for c in fake.calls if c[1:3] == ["volume", "rm"])


def test_a_record_restores_into_the_empty_slot_publishes_loopback_alone_and_is_never_swapped(record_esi, monkeypatch, capsys):
    setup, keys, logs, units, swaps = record_esi
    fake = FakeDocker(log=BOTH)
    assert restore_record(setup, fake, monkeypatch) == 0, capsys.readouterr().err
    assert fake.containers == {"pgdt-db": "pgdt-db-data"} and fake.volumes == {"pgdt-db-data"} and fake.running == {"pgdt-db"}
    never_swapped(fake, swaps)
    assert not units, "the unit is enabled by hand after the restore (RUNBOOK)"
    create = fake.verbs("create")[0]
    assert create[create.index("--name") + 1] == "pgdt-db" and create[create.index("--network") + 1] == "pgdt-svc"
    assert [create[i + 1] for i, a in enumerate(create) if a == "--publish"] == ["127.0.0.1:15432:5432"] and "-p" not in create
    assert create[create.index(d.IMAGE) + 1:] == ["postgres", *d.SERVER, *[a for s in d.RECORD_SETTINGS for a in ("-c", s)]], "16, the record's"
    assert create[create.index("--volume") + 1] == f"pgdt-db-data:{d.SERVERS['16'].mount}" and f"PGDATA={d.SERVERS['16'].pgdata}" in create
    assert not [c for c in fake.calls if d.SERVERS["18"].image in c], "no command of the record's restore names the 18 image"
    for setting in ("timezone=Asia/Tokyo", "datestyle=ISO,YMD", "shared_buffers=16GB", "work_mem=64MB", "effective_cache_size=40GB"):
        assert create[create.index(setting) - 1] == "-c", setting
    named = [create[i + 1] for i, a in enumerate(create) if a == "--env"]
    assert {"POSTGRES_PASSWORD", "PGDT_DBT_RUNNER_PASSWORD", f"PGDT_DEV_DB_NAME={DB}", f"PGDT_TOC_TABLES={TOC_TABLES}"} <= set(named)
    assert "PGDT_CI_RO_PASSWORD" not in named, "the record sets no CI role's password"
    assert sorted(p.name for p in keys.iterdir()) == ["dbt_runner", "superuser"]
    superuser, runner = (keys / "superuser").read_text().strip(), (keys / "dbt_runner").read_text().strip()
    env = fake.envs["pgdt-db"]
    assert env["POSTGRES_PASSWORD"] == superuser and env["PGDT_DBT_RUNNER_PASSWORD"] == runner
    assert not any(superuser in " ".join(c) or runner in " ".join(c) for c in fake.calls), "no password on a command line"
    initdb = sorted(k for k in fake.copied if k.startswith(d.INITDB))
    assert initdb == [f"{d.INITDB}/{n}" for n in ("10_record_hba.sh", "20_roles.sql", "30_restore.sh", "40_check.sql", "50_record_check.sql")]
    for src, name in d.RECORD.init:
        assert fake.copied[f"{d.INITDB}/{name}"] == (d.INIT / src).read_bytes(), name
    roles = fake.copied[f"{d.INITDB}/20_roles.sql"].decode()
    assert RUNNER_FROZEN.replace(" NOLOGIN ", " LOGIN ") in roles and "NOLOGIN" not in roles, "dbt_runner logs in to the record"
    assert fake.copied[d.RESTORE_LIST_IN] == d.restore_list(TOC).encode()
    out = capsys.readouterr().out
    assert PASSED in out and RECORD_OK in out and "127.0.0.1" in out and "enable pgdt-db.service" in out
    assert superuser not in out and runner not in out
    assert list(setup.iterdir()) == [], "this run's dump files are removed after a success"


@pytest.mark.parametrize("db, host_name, refused", [("wh_host_db", "wh_host_db", False), ("pgdt_db", "wh_host_db", False),
                                                    ("wh_host_db", None, True), ("pgdt_dbx", "wh_host_db", True)])
def test_a_record_takes_a_dump_of_either_name_of_the_warehouse_database_and_no_other(record_esi, monkeypatch, capsys, db, host_name, refused):
    """#1373: until the rename, a dump of the warehouse database is named after pgdt_db or after the name PGDT_DB_NAME gives on this host."""
    setup = record_esi[0]
    for f in list(setup.iterdir()):
        f.rename(setup / f.name.replace(f"{DB}_record_", f"{db}_record_", 1))
    monkeypatch.setattr(d, "DEFAULT_DB", "pgdt_db")
    if host_name:
        monkeypatch.setenv("PGDT_DB_NAME", host_name)
    else:
        monkeypatch.delenv("PGDT_DB_NAME", raising=False)
    restore_record(setup, FakeDocker(log=BOTH), monkeypatch)
    assert (f"is a dump of {db}; the warehouse of record is the database" in capsys.readouterr().err) is refused


@pytest.mark.parametrize("taken", [{"containers": {"pgdt-db": "pgdt-db-data"}}, {"volumes": {"pgdt-db-data"}},
                                   {"containers": {"pgdt-db": "some-other-volume"}}])
def test_a_record_refuses_a_slot_that_is_not_empty_before_anything_is_made(record_esi, monkeypatch, capsys, taken):
    setup, _keys, _logs, units, swaps = record_esi
    fake = FakeDocker(**taken)
    before = (dict(fake.containers), set(fake.volumes), set(fake.running))
    assert restore_record(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and "restores only into an empty slot, and never swaps" in err and "nothing was made" in err
    assert (fake.containers, fake.volumes, fake.running) == before
    assert not fake.verbs("create") and not fake.verbs("run") and not fake.verbs("rm") and not fake.verbs("stop")
    assert not [c for c in fake.verbs("volume") if c[2] != "inspect"]
    never_swapped(fake, swaps)
    assert not units and len(list(setup.glob("*.dump"))) == 1


def test_a_record_whose_checks_fail_removes_only_what_it_made_and_leaves_the_slot_empty(record_esi, monkeypatch, capsys):
    setup, keys, logs, _units, swaps = record_esi
    fake = FakeDocker(init_passes=False)
    assert restore_record(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and FAILED in err and "the slot is empty again" in err
    assert fake.containers == {} and fake.volumes == set()
    assert ["docker", "rm", "-f", "pgdt-db"] in fake.calls and ["docker", "volume", "rm", "pgdt-db-data"] in fake.calls
    never_swapped(fake, swaps)
    saved = list(logs.iterdir())
    runner = (keys / "dbt_runner").read_text().strip()
    assert [p.name.split("-db-")[0] for p in saved] == ["record"]
    assert runner not in saved[0].read_text() and "PASSWORD '***'" in saved[0].read_text()
    assert len(list(setup.glob("*.dump"))) == 1, "kept for a second try"


@pytest.mark.parametrize("log", [PASSED, RECORD_OK, "database system is ready to accept connections",
                                 f"{PASSED.replace('passed: 3 tables', 'passed: 2 tables')}\n{RECORD_OK}"])
def test_a_record_without_both_check_lines_is_stopped_and_left_and_never_served(record_esi, monkeypatch, capsys, log):
    setup, _keys, _logs, _units, swaps = record_esi
    fake = FakeDocker(log=log)
    assert restore_record(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and "pgdt-db is stopped and left for inspection" in err and "clears the slot" in err
    assert fake.containers == {"pgdt-db": "pgdt-db-data"} and fake.running == set()
    never_swapped(fake, swaps)
    assert len(list(setup.glob("*.dump"))) == 1, "the dump stays"
    capsys.readouterr()
    assert restore_record(setup, fake, monkeypatch) == 1, "the slot is taken until the rollback clears it"
    assert "restores only into an empty slot" in capsys.readouterr().err


def test_a_record_whose_roles_lack_dbt_runner_is_refused_before_anything_is_made(record_esi, monkeypatch, capsys):
    setup, keys, _logs, _units, swaps = record_esi
    (setup / f"{RSTEM}{w.GLOBALS_SUFFIX}").write_bytes(ROLES_SQL.replace("dbt_runner", "dbt_runner_old").encode())
    fake = FakeDocker(log=BOTH)
    assert restore_record(setup, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert err.count("FAILED") == 1 and "has no role dbt_runner to give LOGIN" in err and "nothing was made" in err
    assert not fake.verbs("create") and not [c for c in fake.verbs("volume") if c[2] != "inspect"] and fake.containers == {}
    assert not list(keys.iterdir()), "no password is made for a run that is refused"
    never_swapped(fake, swaps)
    assert len(list(setup.glob("*.dump"))) == 1 and not (setup / "roles.sql").exists() and not (setup / "restore.list").exists()


def test_no_record_path_can_reach_a_swap():
    assert d.RECORD.swap is False and d.RECORD.volumes == ("pgdt-db-data",) and d.DEVDB.swap is True
    assert d.RECORD.dump_name.match(f"{RSTEM}.dump") and not d.DEVDB.dump_name.match(f"{RSTEM}.dump")
    assert d.DEVDB.dump_name.match(f"{STEM}.dump") and not d.RECORD.dump_name.match(f"{STEM}.dump")
    restore_src = (REPO / "db" / "dev_database.py").read_text(encoding="utf-8")
    run = restore_src[restore_src.index("def run_restore"):restore_src.index("def main")]
    assert run.count("swap(") == 1 and "if profile.swap:\n        swap(" in run, "swap() runs under profile.swap alone"


def test_a_record_dump_of_another_database_is_refused_at_the_restore(record_esi, monkeypatch, capsys):
    setup, _keys, _logs, _units, swaps = record_esi
    for p in list(setup.iterdir()):
        p.rename(p.with_name(p.name.replace(DB, "another_db", 1)))
    fake = FakeDocker(log=BOTH)
    assert restore_record(setup, fake, monkeypatch) == 1
    assert "the warehouse of record is the database" in capsys.readouterr().err and not fake.calls


# ---- the record's init files


def test_record_check_requires_the_warehouses_14_policies_and_sets_dbt_runners_password_unprinted():
    made = set()
    # The Windows warehouse the record is restored from has the migrations up to Flyway's baseline (072, decision 0064) and none above it: a policy
    # a later migration makes (migrate_078's for the layer roles) reaches the record through Flyway, after this check has run.
    migrations = [p for p in sorted((REPO / "db").glob("migrate_*.sql")) if int(re.match(r"migrate_(\d+)_", p.name).group(1)) <= 72]
    for f in [*sorted((REPO / "db" / "init").glob("*.sql")), *migrations]:
        text = f.read_text(encoding="utf-8")
        made |= {(table, name) for name, table in re.findall(r"^\s*CREATE POLICY (\w+) ON \w+\.(substation_master|estimation_run)\b", text, re.M)}
    check = (d.INIT / "record_check.sql").read_text(encoding="utf-8")
    listed = set(re.findall(r"\('(substation_master|estimation_run)', '(p_\w+)'\)", check))
    assert listed == made and len(made) == 14
    assert sum(1 for t, _ in made if t == "substation_master") == 8
    assert set(re.findall(r"\\getenv \w+ (\w+)", check)) == {"PGDT_DEV_DB_NAME", "PGDT_DBT_RUNNER_PASSWORD"}
    assert "PASSWORD :'runner_password'" in check and "\\unset runner_password" in check
    assert "pg_hba_file_rules" in check and "relrowsecurity" in check and "RAISE EXCEPTION" in check
    # dbt_runner must be able to log in: a source frozen at T0 had it NOLOGIN (roles_sql gives LOGIN; this fails the start otherwise)
    assert "FROM missing, extra, secured, runner, hba" in check and "FROM pg_authid a WHERE a.rolname = 'dbt_runner'" in check
    for clause in ("a.rolcanlogin", "a.rolpassword LIKE 'SCRAM-SHA-256$%'", "a.rolconnlimit <> 0",
                   "has_database_privilege(a.oid, current_database(), 'CONNECT')"):
        assert clause in check, clause
    assert "CASE WHEN runner.can_login <> 1" in check and "dbt_runner cannot log in to the database" in check
    assert check.index("ALTER ROLE dbt_runner WITH LOGIN PASSWORD") < check.index("runner AS (")
    echo = next(ln for ln in check.splitlines() if ln.startswith("\\echo pgdt-db record check passed"))
    assert d.RECORD_PASSED.match(echo[len("\\echo "):].replace(":policies", "14"))
    assert "\\if :{?ci_password}" in (d.INIT / "check.sql").read_text(encoding="utf-8"), "the record sets no CI role's password"


def test_record_hba_keeps_the_local_socket_and_admits_the_two_dbt_logins_pgdt_migrator_and_pgdt_engine_alone_over_tcp():
    hba = (d.INIT / "record_hba.sh").read_text(encoding="utf-8")
    written = re.findall(r'^\s*echo "(host[^"]*)"', hba, re.M)
    # pgdt_migrator (#552, Flyway's), pgdt_engine (#807, the published estimate's login, db/migrate_080) and dbt_dev_runner (#808, dbt's dev
    # target's login, db/migrate_081) and pgdt_verify_ro (#1973, the nightly test identity, db/migrate_202612241900) each have dbt_runner's
    # scope exactly (every database, every address, scram-sha-256), in that order, before the reject; `record admit-tcp-roles` inserts the same lines
    assert written == ["host all dbt_runner all scram-sha-256", "host all pgdt_migrator all scram-sha-256",
                       "host all pgdt_engine all scram-sha-256", "host all dbt_dev_runner all scram-sha-256",
                       "host all pgdt_verify_ro all scram-sha-256", "host all all all reject"]
    assert written == [*d.TCP_ROLE_LINES, d.HBA_REJECT]
    # Flyway's MIGRATOR_ROLE is held to its line in tests/unit/test_restore_drill.py; the dev target's login to dbt/profiles.yml and grants.yml;
    # the nightly's login to dt/db/logins.py, which sets its password
    from dt.db import client, logins
    assert [line.split()[2] for line in d.TCP_ROLE_LINES] == [d.DBT_ROLE, "pgdt_migrator", client.ENGINE_ROLE, d.DBT_DEV_ROLE, *logins.MACHINE_LOGINS]
    dbt = REPO / "dbt"
    assert yaml.safe_load((dbt / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]["outputs"]["dev"]["user"] == d.DBT_DEV_ROLE
    assert yaml.safe_load((dbt / "grants.yml").read_text(encoding="utf-8"))["dev_role"] == d.DBT_DEV_ROLE
    assert d.RECORD.login == (d.DBT_ROLE,), "dbt_dev_runner is made through Flyway (migrate_081), after the restore: the roles file has no such role"
    assert all(line.replace(line.split()[2], d.DBT_ROLE) == written[0] for line in d.TCP_ROLE_LINES)
    assert "grep -E '^[[:space:]]*local[[:space:]]'" in hba and "exit 1" in hba
    assert "trust" not in "".join(written) and "md5" not in hba


# ---- pg_hba.conf's rule, record_check.sql's CTE hba, evaluated on pg_hba_file_rules rows faked in DuckDB

LOCAL = "local all all trust"
RUNNER_HBA, MIGRATOR_HBA, ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA = d.TCP_ROLE_LINES
RECORD_HBA = [LOCAL, *d.TCP_ROLE_LINES, d.HBA_REJECT]            # what record_hba.sh writes
OLD_RECORD_HBA = [LOCAL, RUNNER_HBA, d.HBA_REJECT]                # what it wrote before #552's line
MIGRATOR_RECORD_HBA = [LOCAL, RUNNER_HBA, MIGRATOR_HBA, d.HBA_REJECT]   # what it wrote, or #552's step left, before #807's line
ENGINE_RECORD_HBA = [LOCAL, RUNNER_HBA, MIGRATOR_HBA, ENGINE_HBA, d.HBA_REJECT]   # what it wrote, or #807's step left, before #808's line
DEV_RECORD_HBA = [LOCAL, RUNNER_HBA, MIGRATOR_HBA, ENGINE_HBA, DEV_RUNNER_HBA, d.HBA_REJECT]   # what it wrote, or #808's step left, before #1973's line


def hba_problems(lines, errors=()):
    """The `problems` row of d.hba_rule_sql() over pg_hba_file_rules as PostgreSQL 16 shows `lines` (1-based line numbers in `errors` are in error),
    run in DuckDB: printf for format, and %d since every value the rule formats is a count."""
    import duckdb
    con = duckdb.connect()
    con.execute("CREATE TABLE pg_hba_file_rules (line_number int, type text, database text[], user_name text[], address text, auth_method text, error text)")
    for n, line in enumerate(lines, 1):
        f = line.split()
        if f[0] == "local":
            row = (n, "local", [f[1]], [f[2]], None, f[3])
        else:
            row = (n, f[0], [f[1]], [f[2]], f[3], f[4])
        con.execute("INSERT INTO pg_hba_file_rules VALUES (?, ?, ?, ?, ?, ?, ?)", [*row, "invalid" if n in errors else None])
    out = con.execute(d.hba_rule_sql().replace("format(", "printf(").replace("%s", "%d")).fetchall()
    assert len(out) == 1 and len(out[0]) == 1
    return out[0][0]


def test_the_hba_rule_accepts_what_record_hba_writes_and_still_refuses_any_other_tcp_role():
    assert hba_problems(RECORD_HBA) == ""
    no_migrator = "pg_hba.conf has no scram-sha-256 line for pgdt_migrator before the reject"
    no_engine = "pg_hba.conf has no scram-sha-256 line for pgdt_engine before the reject"
    no_dev_runner = "pg_hba.conf has no scram-sha-256 line for dbt_dev_runner before the reject"
    no_verify = "pg_hba.conf has no scram-sha-256 line for pgdt_verify_ro before the reject"
    assert hba_problems(OLD_RECORD_HBA) == f"{no_migrator}; {no_engine}; {no_dev_runner}; {no_verify}"
    assert hba_problems(MIGRATOR_RECORD_HBA) == f"{no_engine}; {no_dev_runner}; {no_verify}"
    assert hba_problems(ENGINE_RECORD_HBA) == f"{no_dev_runner}; {no_verify}"
    assert hba_problems(DEV_RECORD_HBA) == no_verify
    another = hba_problems([*RECORD_HBA[:6], "host all pgdt_ci_ro all scram-sha-256", d.HBA_REJECT])
    assert another == "pg_hba.conf admits TCP for another role or by another method in 1 lines"
    assert "another role or by another method in 1 lines" in hba_problems([*RECORD_HBA[:2], "host all pgdt_migrator all trust", ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA, d.HBA_REJECT])
    assert "another role or by another method in 1 lines" in hba_problems([*RECORD_HBA[:3], "host all pgdt_engine all trust", DEV_RUNNER_HBA, VERIFY_HBA, d.HBA_REJECT])
    assert "another role or by another method in 1 lines" in hba_problems([*RECORD_HBA[:4], "host all dbt_dev_runner all trust", VERIFY_HBA, d.HBA_REJECT])
    assert "another role or by another method in 1 lines" in hba_problems([*RECORD_HBA[:5], "host all pgdt_verify_ro all trust", d.HBA_REJECT])
    assert "another role or by another method in 1 lines" in hba_problems([*RECORD_HBA[:6], "host all postgres all scram-sha-256", d.HBA_REJECT])
    assert hba_problems([*RECORD_HBA[:2], ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA, d.HBA_REJECT, MIGRATOR_HBA]) == no_migrator
    assert hba_problems([*RECORD_HBA[:3], DEV_RUNNER_HBA, VERIFY_HBA, d.HBA_REJECT, ENGINE_HBA]) == no_engine
    assert hba_problems([*RECORD_HBA[:4], VERIFY_HBA, d.HBA_REJECT, DEV_RUNNER_HBA]) == no_dev_runner
    assert hba_problems([*RECORD_HBA[:5], d.HBA_REJECT, VERIFY_HBA]) == no_verify
    assert hba_problems(RECORD_HBA[:6]) == "pg_hba.conf has no line rejecting every other TCP connection"
    assert hba_problems(RECORD_HBA, errors=(3,)) == "pg_hba.conf has 1 lines in error"


def test_record_check_runs_the_hba_rule_as_one_part_of_its_problems():
    check = (d.INIT / "record_check.sql").read_text(encoding="utf-8")
    assert "nullif(hba.problems, '')" in check and "FROM missing, extra, secured, runner, hba" in check
    assert "pg_hba_file_rules" in d.hba_rule_sql()
    assert all(f"ARRAY['{line.split()[2]}']" in d.hba_rule_sql() for line in d.TCP_ROLE_LINES), "the rule names every TCP role"


# ---- `record admit-tcp-roles` (#552, #807, #808): the TCP roles' lines on a record whose pg_hba.conf predates them


def test_the_tcp_role_lines_go_before_the_reject_in_record_hbas_order_and_a_second_pass_changes_nothing():
    old = "\n".join(OLD_RECORD_HBA) + "\n"
    new, inserted = d.with_tcp_role_lines(old)
    assert inserted == (MIGRATOR_HBA, ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA) and new == "\n".join(RECORD_HBA) + "\n"
    assert d.with_tcp_role_lines(new) == (new, ())
    # a record that #552's step already gave pgdt_migrator's line: the later three are inserted, after it
    new, inserted = d.with_tcp_role_lines("\n".join(MIGRATOR_RECORD_HBA) + "\n")
    assert inserted == (ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA) and new == "\n".join(RECORD_HBA) + "\n"
    # a record that #807's step already gave pgdt_engine's line: dbt_dev_runner's and pgdt_verify_ro's are inserted, after it
    new, inserted = d.with_tcp_role_lines("\n".join(ENGINE_RECORD_HBA) + "\n")
    assert inserted == (DEV_RUNNER_HBA, VERIFY_HBA) and new == "\n".join(RECORD_HBA) + "\n"
    # a record that #808's step already gave dbt_dev_runner's line: pgdt_verify_ro's alone is inserted, after it (#1973)
    new, inserted = d.with_tcp_role_lines("\n".join(DEV_RECORD_HBA) + "\n")
    assert inserted == (VERIFY_HBA,) and new == "\n".join(RECORD_HBA) + "\n"
    # pgdt_engine's line there without pgdt_migrator's: the migrator's goes before it, so the order stays record_hba.sh's
    new, inserted = d.with_tcp_role_lines("\n".join([LOCAL, RUNNER_HBA, ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA, d.HBA_REJECT]) + "\n")
    assert inserted == (MIGRATOR_HBA,) and new == "\n".join(RECORD_HBA) + "\n"
    spaced = new.replace(MIGRATOR_HBA, "host   all\tpgdt_migrator  all  scram-sha-256")
    assert d.with_tcp_role_lines(spaced) == (spaced, ())
    with pytest.raises(w.Failure, match="no line `host all all all reject`"):
        d.with_tcp_role_lines("\n".join(RECORD_HBA[:6]) + "\n")
    for late in (MIGRATOR_HBA, ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA):
        with pytest.raises(w.Failure, match=f"`{late}` after the reject"):
            d.with_tcp_role_lines("\n".join([*OLD_RECORD_HBA, late]) + "\n")


class HbaDocker:
    """The docker CLI of admit_tcp_roles, as a Docker: a container's pg_hba.conf, read and written as postgres. `sql` is its superuser session:
    SHOW hba_file, the reloads, and pg_hba_file_rules read through the rule in DuckDB."""
    PATH = "/var/lib/postgresql/data/pg_hba.conf"

    def __init__(self, text, broken=False):
        self.text, self.broken, self.calls, self.writes, self.reloads, self.statements = text, broken, [], [], 0, []

    def __call__(self, *args, feed=None, what=None):
        self.calls.append(args)
        assert args[:4] == ("exec", "-i", "-u", "postgres") or args[:3] == ("exec", "-u", "postgres")
        assert "psql" not in args, "the statements go through `sql`, never a psql of this module's own"
        if "cat" in args:
            assert args[-1] == self.PATH
            return self.text
        assert args[-5:] == ("sh", "-c", d.HBA_WRITE, "sh", self.PATH)
        self.text = feed.decode("utf-8")
        self.writes.append(self.text)
        return ""

    def sql(self, statement):
        self.statements.append(statement)
        if statement == "SHOW hba_file;":
            return self.PATH + "\n"
        if statement == "SELECT pg_reload_conf();":
            self.reloads += 1
            return "t\n"
        assert statement == d.hba_rule_sql()
        return hba_problems(self.text.splitlines(), errors=(3,) if self.broken else ()) + "\n"


def test_admit_tcp_roles_inserts_reloads_reads_back_and_is_idempotent():
    docker, said = HbaDocker("\n".join(OLD_RECORD_HBA) + "\n"), []
    assert d.admit_tcp_roles(docker, "pgdt-db", said.append, docker.sql) == (MIGRATOR_HBA, ENGINE_HBA, DEV_RUNNER_HBA, VERIFY_HBA)
    assert docker.text == "\n".join(RECORD_HBA) + "\n" and len(docker.writes) == 1 and docker.reloads == 1
    assert {a[a.index("postgres") + 1] for a in docker.calls} == {"pgdt-db"}, "only the container named"
    assert docker.statements == ["SHOW hba_file;", "SELECT pg_reload_conf();", d.hba_rule_sql()], "reload, then the read-back"
    first = docker.text
    assert d.admit_tcp_roles(docker, "pgdt-db", said.append, docker.sql) == ()      # a second run changes nothing
    assert docker.text == first and len(docker.writes) == 1
    assert any("inserted before" in s for s in said) and any("unchanged" in s for s in said)
    assert said[-1].startswith("read back through pg_hba_file_rules in pgdt-db")


def test_admit_tcp_roles_puts_both_lines_before_the_reject_in_a_fixed_order_and_a_second_run_changes_nothing():
    # one pass admits pgdt_migrator, pgdt_engine, dbt_dev_runner and pgdt_verify_ro together, whichever of them the record lacks
    for start in (OLD_RECORD_HBA, MIGRATOR_RECORD_HBA, ENGINE_RECORD_HBA, DEV_RECORD_HBA):
        docker = HbaDocker("\n".join(start) + "\n")
        d.admit_tcp_roles(docker, "pgdt-db", lambda line: None, docker.sql)
        lines = docker.text.splitlines()
        reject = lines.index(d.HBA_REJECT)
        assert lines.index(RUNNER_HBA) < lines.index(MIGRATOR_HBA) < lines.index(ENGINE_HBA) < lines.index(DEV_RUNNER_HBA) < lines.index(VERIFY_HBA) < reject
        assert lines == RECORD_HBA and len(docker.writes) == 1
        assert hba_problems(lines) == ""
        assert d.admit_tcp_roles(docker, "pgdt-db", lambda line: None, docker.sql) == ()
        assert docker.text.splitlines() == RECORD_HBA and len(docker.writes) == 1 and docker.reloads == 2


def test_admit_tcp_roles_puts_the_old_file_back_when_the_read_back_fails():
    old = "\n".join(OLD_RECORD_HBA) + "\n"
    docker = HbaDocker(old, broken=True)
    with pytest.raises(w.Failure, match="1 lines in error; the old file is back and reloaded"):
        d.admit_tcp_roles(docker, "pgdt-db", lambda line: None, docker.sql)
    assert docker.text == old and len(docker.writes) == 2 and docker.reloads == 2


def test_record_admit_tcp_roles_reads_through_dt_db_s_logged_superuser_route_and_puts_the_environment_back(monkeypatch, tmp_path):
    from dt import db
    seen = []
    for name in ("DT_DB_CONTAINER", "DT_DB_SUPERUSER", "DT_AUDIT_LOG_DIR", "PGDT_STATE_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(d.pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(db, "text", lambda sql: seen.append({k: os.environ.get(k) for k in ("DT_DB_CONTAINER", "DT_DB_SUPERUSER", "DT_AUDIT_LOG_DIR")}) or "t")
    assert d.db_text("pgdt-db", "SELECT pg_reload_conf();", superuser=True) == "t"
    assert seen == [{"DT_DB_CONTAINER": "pgdt-db", "DT_DB_SUPERUSER": "1", "DT_AUDIT_LOG_DIR": str(tmp_path / "pgdt" / "logs")}]
    assert not {"DT_DB_CONTAINER", "DT_DB_SUPERUSER", "DT_AUDIT_LOG_DIR"} & set(os.environ)
    seen.clear()
    d.db_text("pgdt-db", "select 1")
    assert seen == [{"DT_DB_CONTAINER": "pgdt-db", "DT_DB_SUPERUSER": None, "DT_AUDIT_LOG_DIR": None}], "a read is not the superuser's"
    # the command: docker answers, then the same function on pgdt-db, its statements through db_text as the superuser
    calls = []
    monkeypatch.setattr(d, "esi_docker", lambda args: (lambda *a, **k: calls.append(a) or "27.3.1\n"))
    monkeypatch.setattr(d, "admit_tcp_roles", lambda docker, container, log, sql: calls.append((container, sql("SHOW hba_file;"))) or (ENGINE_HBA,))
    monkeypatch.setattr(d, "db_text", lambda container, sql, superuser=False: f"{container} {superuser}")
    from dt.db import retired_names
    monkeypatch.setattr(retired_names, "live", lambda name: name)
    assert w.main(["record", "admit-tcp-roles"]) == 0
    assert calls[0][0] == "version" and calls[1] == ("pgdt-db", "pgdt-db True")
    calls.clear()                                                  # dt.db would reach another container than docker: refused before any change
    monkeypatch.setattr(retired_names, "live", lambda name: "another-db")
    assert w.main(["record", "admit-tcp-roles"]) == 1 and [c for c in calls if c[0] != "version"] == []


def test_admit_tcp_roles_is_the_records_alone_and_has_no_check(capsys):
    with pytest.raises(SystemExit) as e:
        w.main(["devdb", "admit-tcp-roles"])
    assert e.value.code == 2 and "admit-tcp-roles is the record's alone" in capsys.readouterr().err
    for extra, message in ((["--check"], "--check is for record upgrade"), (["--container", "pgdt-other"], "unrecognized arguments: --container")):
        with pytest.raises(SystemExit) as e:
            w.main(["record", "admit-tcp-roles", *extra])
        assert e.value.code == 2 and message in capsys.readouterr().err    # it acts on the record's own container alone


# ---- the warehouse of record: record upgrade (pgBackRest, decision 0062)


class UpgradeDocker:
    """The ESI account's docker CLI for `record upgrade`: containers (name -> volumes, running), volumes, and the commands' argv."""

    def __init__(self, containers=None, volumes=("pgdt-db-data",), images=(d.PITR_IMAGE,), settings=None, ident=d.SYSTEM_IDENTIFIER, runs=d.IMAGE):
        self.containers = {k: {"volumes": list(v), "running": r, "image": runs} for k, (v, r) in (containers or {}).items()}
        self.volumes, self.images, self.calls, self.envs = set(volumes), set(images), [], {}
        self.settings = {s.split("=", 1)[0]: s.split("=", 1)[1] for s in d.PITR_SETTINGS} if settings is None else settings
        self.settings = {**{"archive_timeout": "300"}, **self.settings}
        self.ident = ident

    def __call__(self, cmd, **kw):
        cmd = list(cmd)
        assert cmd[0] == "docker" and kw["timeout"] > 0 and "shell" not in kw
        self.calls.append(cmd)
        verb, rest = cmd[1], cmd[2:]
        if verb == "version":
            return done(cmd, b"27.3.1\n")
        if verb == "info":
            return done(cmd, b"/nonexistent-docker-root\n")
        if verb == "image":
            return done(cmd, rc=0 if rest[-1] in self.images else 1)
        if verb == "volume":
            op, name = rest[0], rest[-1]
            if op == "inspect":
                return done(cmd, rc=0 if name in self.volumes else 1)
            (self.volumes.add if op == "create" else self.volumes.discard)(name)
            return done(cmd)
        if verb == "ps":
            volume = rest[rest.index("--filter") + 1].split("=", 1)[1]
            return done(cmd, "".join(f"{n}\n" for n, c in self.containers.items() if c["running"] and volume in c["volumes"]).encode())
        if verb == "container":
            if rest[0] == "ls":
                return done(cmd, "".join(f"{n}\n" for n in self.containers).encode())
            name = rest[-1]
            if name not in self.containers:
                return done(cmd, rc=1, err=b"No such container")
            c = self.containers[name]
            if "{{range .Mounts}}{{.Name}} {{end}}" in rest:
                return done(cmd, " ".join(c["volumes"]).encode())
            if "{{.State.Running}}" in rest:
                return done(cmd, b"true" if c["running"] else b"false")
            if "{{.Config.Image}}" in rest:
                return done(cmd, f"{c['image']}\n".encode())
            if "{{.State.Status}} {{.State.ExitCode}}" in rest:
                return done(cmd, b"running 0" if c["running"] else b"exited 1")
            return done(cmd)
        if verb == "stop":
            self.containers[rest[-1]]["running"] = False
            return done(cmd)
        if verb == "rename":
            self.containers[rest[1]] = self.containers.pop(rest[0])
            return done(cmd)
        if verb == "create":
            name = rest[rest.index("--name") + 1]
            self.containers[name] = {"volumes": [rest[i + 1].split(":")[0] for i, a in enumerate(rest) if a == "--volume"], "running": False,
                                     "image": next(a for a in rest if a.startswith("pgdt-postgis-h3:"))}
            self.envs[name] = kw["env"]
            return done(cmd, b"c0ffee\n")
        if verb == "exec":
            assert "pg_isready" in rest, f"no psql through docker here: the read-back goes through dt.db ({cmd})"
            return done(cmd, rc=0 if self.containers[rest[0]]["running"] else 2)
        raise AssertionError(f"unexpected docker call {cmd}")   # in particular no `rm` and no `volume rm`

    def rows(self):
        """What the read-back's query returns from the server that serves."""
        return "".join(f"{k}={v}\n" for k, v in [*self.settings.items(), ("system_identifier", self.ident)])

    def verbs(self, verb):
        return [c for c in self.calls if c[1] == verb]


KEY = "k3y-of-the-repository"


@pytest.fixture
def pitr(tmp_path, monkeypatch):
    """A record's secrets folder, a .env with the key, and systemctl that stops and starts the unit's container."""
    keys = tmp_path / "config" / "db"
    keys.mkdir(parents=True)
    for name in ("superuser", d.DBT_ROLE):
        (keys / name).write_text("pw-" + name + "\n", encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text(f"{w.KEY_NAME}={KEY}\n", encoding="utf-8")
    monkeypatch.setenv(d.RECORD.dir_env, str(keys))
    monkeypatch.setenv(w.ENV_FILE_SETTING, str(env))
    monkeypatch.setattr(d, "POLL_S", 0)
    state = {"units": [], "fake": None, "fail": None}

    def systemctl(*a):
        state["units"].append(a)
        if a[0] == state["fail"]:
            return False
        fake = state["fake"]
        if a[0] == "start" and "pgdt-db" in fake.containers:
            fake.containers["pgdt-db"]["running"] = True
        if a[0] == "stop" and "pgdt-db" in fake.containers:
            fake.containers["pgdt-db"]["running"] = False
        return True

    monkeypatch.setattr(d, "systemctl", systemctl)
    return state, env


def upgrade_run(state, fake, monkeypatch, *args):
    state["fake"] = fake
    monkeypatch.setattr(w.subprocess, "run", fake)
    monkeypatch.setattr(d, "db_text", lambda container, sql: (state.setdefault("reads", []).append((container, sql)), fake.rows())[1])
    return w.main(["record", "upgrade", "--docker", "docker", *args])


LIVE = {"pgdt-db": (["pgdt-db-data"], True)}


def test_pitr_settings_are_the_records_alone_and_are_not_compose_s_or_the_restore_s(esi, monkeypatch):
    import yaml
    command = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["db"]["command"]
    assert not set(d.PITR_SETTINGS) & set(command) and not set(d.PITR_SETTINGS) & set(d.RECORD.settings + d.DEVDB.settings)
    assert d.PITR_SETTINGS == ("wal_level=replica", "archive_mode=on", "archive_command=pgbackrest --stanza=pgdt-warehouse archive-push %p",
                               "archive_timeout=300")
    setup, _keys, _logs, _units = esi
    fake = FakeDocker()
    assert restore(setup, fake, monkeypatch) == 0
    assert not [a for a in fake.verbs("create")[0] if "archive" in a and a != "-c"], "a restore's container is made without them"
    assert "upgrade" not in dir(d.DEVDB) and d.PITR_IMAGE.startswith(d.IMAGE + "-pgbackrest")


def test_the_system_identifier_is_the_one_dbt_pins():
    import yaml
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert str(project["vars"]["pinned_system_identifier"]) == d.SYSTEM_IDENTIFIER


def test_the_image_tag_the_profile_names_is_the_dockerfile_s_and_its_pin_is_the_tags(esi):
    text = (REPO / "db" / "pgbackrest" / "Dockerfile").read_text(encoding="utf-8")
    assert f"-t {d.PITR_IMAGE} " in text and text.startswith(f"ARG BASE={d.IMAGE}\n")   # the 16 image unless a build names another base
    assert "\nFROM ${BASE} AS build\n" in text and "\nFROM ${BASE}\nCOPY --from=build " in text   # compiled in its own stage, on the same base
    version = d.PITR_IMAGE.rsplit("-pgbackrest", 1)[1]
    assert re.search(rf"\bversion={re.escape(version)};", text) and re.search(r"\bsha256=[0-9a-f]{64};", text) and "sha256sum -c -" in text
    assert "apt-archive.postgresql.org" in text


def test_upgrade_check_reports_only_and_writes_nothing(pitr, monkeypatch, capsys):
    state, _env = pitr
    fake = UpgradeDocker(LIVE)
    assert upgrade_run(state, fake, monkeypatch, "--check") == 0
    out = capsys.readouterr().out
    assert "exists on pgdt-db-data" in out and f"the image {d.PITR_IMAGE} exists" in out and "will be made" in out
    assert f"{w.KEY_NAME} is readable" in out and "free space on Docker's data root" in out and KEY not in out
    assert not state["units"] and not fake.verbs("rename") and not fake.verbs("create") and not fake.verbs("stop")
    assert "pgdt-db-pgbackrest" not in fake.volumes


@pytest.mark.parametrize("fake, message", [
    (UpgradeDocker(), "does not exist on the volume pgdt-db-data"),
    (UpgradeDocker(LIVE, images=()), "does not exist: docker build"),
    (UpgradeDocker({**LIVE, "pgdt-db-before-20261201_100000": (["pgdt-db-data"], False)}), "still there from an earlier upgrade"),
    (UpgradeDocker(LIVE, runs=d.PITR_IMAGE), "runs no server image"),                                    # upgraded already
    (UpgradeDocker(LIVE, runs=d.SERVERS["18"].image), "PostgreSQL 18, whose pgBackRest image is not pinned yet"),
])
def test_upgrade_check_blocks_on_what_is_missing(pitr, monkeypatch, capsys, fake, message):
    state, _env = pitr
    assert upgrade_run(state, fake, monkeypatch, "--check") == 1
    assert message in capsys.readouterr().out


def test_upgrade_check_blocks_on_a_key_that_is_not_there(pitr, monkeypatch, capsys):
    state, env = pitr
    env.write_text("OTHER=1\n", encoding="utf-8")
    assert upgrade_run(state, UpgradeDocker(LIVE), monkeypatch, "--check") == 1
    assert "BLOCKED" in capsys.readouterr().out


def test_the_upgrade_renames_aside_creates_on_the_same_volume_starts_and_reads_back(pitr, monkeypatch, capsys):
    state, _env = pitr
    fake = UpgradeDocker(LIVE)
    assert upgrade_run(state, fake, monkeypatch) == 0, capsys.readouterr().err
    out = capsys.readouterr().out
    (rename,) = fake.verbs("rename")
    assert rename[2] == "pgdt-db" and re.fullmatch(r"pgdt-db-before-\d{8}_\d{6}", rename[3])
    assert state["units"][0] == ("stop", "pgdt-db.service") and state["units"][-1] == ("start", "pgdt-db.service")
    create = fake.verbs("create")[0]
    assert fake.calls.index(rename) < fake.calls.index(create), "the old container is out of the way first"
    assert create[create.index("--name") + 1] == "pgdt-db" and d.PITR_IMAGE in create
    volumes = [create[i + 1] for i, a in enumerate(create) if a == "--volume"]
    assert volumes == ["pgdt-db-data:/var/lib/postgresql/data", "pgdt-db-pgbackrest:/var/lib/pgbackrest"]
    settings = [create[i + 1] for i, a in enumerate(create) if a == "-c"]
    assert all(s in settings for s in (*d.PITR_SETTINGS, *d.RECORD_SETTINGS, *d.TUNING))
    assert create[create.index("--network") + 1] == "pgdt-svc" and "127.0.0.1:15432:5432" in create
    assert "PGBACKREST_REPO1_CIPHER_PASS" in create and KEY not in " ".join(create), "the key by name, never on the command line"
    assert fake.envs["pgdt-db"]["PGBACKREST_REPO1_CIPHER_PASS"] == KEY
    assert "pgdt-db-pgbackrest" in fake.volumes and "system_identifier equals dbt's pin" in out and KEY not in out
    assert fake.containers[rename[3]]["running"] is False and fake.containers["pgdt-db"]["running"] is True


def test_the_read_back_asks_for_the_four_settings_and_the_identifier_through_dt_db_in_the_new_container(pitr, monkeypatch):
    state, _env = pitr
    fake = UpgradeDocker(LIVE)
    assert upgrade_run(state, fake, monkeypatch) == 0
    (container, sql), = state["reads"]
    assert container == "pgdt-db" and sql == d.READ_BACK_SQL
    assert re.findall(r"'(\w+)'", sql.split(" in (")[1].split(")")[0]) == [s.split("=", 1)[0] for s in d.PITR_SETTINGS]
    assert "select" in sql and "insert" not in sql.lower() and "update" not in sql.lower() and "pg_control_system()" in sql


def test_db_text_points_dt_db_at_the_container_for_the_one_read_and_puts_the_environment_back(monkeypatch):
    from dt import db
    seen = []
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.delenv("DT_DB_ROLE", raising=False)                  # the read-only role is a DSN session too
    monkeypatch.setenv("DT_DB_CONTAINER", "before")
    monkeypatch.setattr(db, "text", lambda sql: seen.append((os.environ["DT_DB_CONTAINER"], sql)) or "rows")
    assert d.db_text("pgdt-db", "select 1") == "rows" and seen == [("pgdt-db", "select 1")] and os.environ["DT_DB_CONTAINER"] == "before"
    monkeypatch.delenv("DT_DB_CONTAINER")
    d.db_text("pgdt-db", "select 1")
    assert "DT_DB_CONTAINER" not in os.environ
    monkeypatch.setenv("DT_DSN", "host=elsewhere")
    with pytest.raises(w.Failure, match="DT_DSN is set"):
        d.db_text("pgdt-db", "select 1")


def test_the_upgrade_never_removes_a_container_or_a_volume_and_leaves_the_data_volume_alone(pitr, monkeypatch):
    state, _env = pitr
    fake = UpgradeDocker(LIVE, volumes=("pgdt-db-data", "pgdt-db-pgbackrest"))
    assert upgrade_run(state, fake, monkeypatch) == 0
    assert not fake.verbs("rm") and not [c for c in fake.calls if c[1:3] == ["volume", "rm"]]
    assert not [c for c in fake.verbs("volume") if c[2] == "create"], "an existing repository volume is not made again"
    assert not [c for c in fake.calls if "pgdt-db-data" in c and c[1] != "create" and c[1] != "ps" and c[1] != "container"]


def test_an_upgrade_whose_settings_read_back_wrong_fails_and_names_the_undo(pitr, monkeypatch, capsys):
    state, _env = pitr
    fake = UpgradeDocker(LIVE, settings={"archive_mode": "off"})
    assert upgrade_run(state, fake, monkeypatch) == 1
    err = capsys.readouterr().err
    assert "archive_mode is 'off'" in err and "record upgrade --undo" in err and not fake.verbs("rm")


def test_a_wrong_system_identifier_fails_the_upgrade(pitr, monkeypatch, capsys):
    state, _env = pitr
    assert upgrade_run(state, UpgradeDocker(LIVE, ident="1"), monkeypatch) == 1
    assert "system_identifier is not the warehouse's pin" in capsys.readouterr().err


def test_a_unit_that_will_not_stop_changes_nothing(pitr, monkeypatch, capsys):
    state, _env = pitr
    state["fail"] = "stop"
    fake = UpgradeDocker(LIVE)
    assert upgrade_run(state, fake, monkeypatch) == 1
    assert not fake.verbs("rename") and not fake.verbs("create") and "nothing was changed" in capsys.readouterr().err


ASIDE_NAME = "pgdt-db-before-20261207_030000"
UPGRADED = {"pgdt-db": (["pgdt-db-data", "pgdt-db-pgbackrest"], True), ASIDE_NAME: (["pgdt-db-data"], False)}


def test_undo_renames_the_new_container_aside_and_the_old_one_back_and_touches_no_volume(pitr, monkeypatch, capsys):
    state, _env = pitr
    fake = UpgradeDocker(UPGRADED, volumes=("pgdt-db-data", "pgdt-db-pgbackrest"))
    assert upgrade_run(state, fake, monkeypatch, "--undo") == 0, capsys.readouterr().err
    first, second = fake.verbs("rename")
    assert first[2] == "pgdt-db" and re.fullmatch(r"pgdt-db-upgraded-\d{8}_\d{6}", first[3]) and second[2:] == [ASIDE_NAME, "pgdt-db"]
    assert state["units"][0] == ("stop", "pgdt-db.service") and state["units"][-1] == ("start", "pgdt-db.service")
    assert fake.containers["pgdt-db"]["volumes"] == ["pgdt-db-data"] and fake.containers["pgdt-db"]["running"]
    assert first[3] in fake.containers and not fake.verbs("rm") and not fake.verbs("volume") and fake.volumes == {"pgdt-db-data", "pgdt-db-pgbackrest"}
    assert not [c for c in fake.calls if "pgdt-db-pgbackrest" in c]


def test_undo_refuses_when_both_containers_would_run_on_the_volume_and_when_there_is_nothing_to_undo(pitr, monkeypatch, capsys):
    state, _env = pitr
    both = UpgradeDocker({"pgdt-db": (["pgdt-db-data"], False), ASIDE_NAME: (["pgdt-db-data"], True)})
    assert upgrade_run(state, both, monkeypatch, "--undo") == 1
    assert "is running: refused" in capsys.readouterr().err and not both.verbs("rename")
    assert upgrade_run(state, UpgradeDocker(LIVE), monkeypatch, "--undo") == 1
    assert "no upgrade to undo" in capsys.readouterr().err


def test_a_start_with_another_container_running_on_the_volume_is_refused(pitr, monkeypatch, capsys):
    state, _env = pitr
    fake = UpgradeDocker({**LIVE, "intruder": (["pgdt-db-data"], True)})
    assert upgrade_run(state, fake, monkeypatch) == 1
    assert "two servers on one volume" in capsys.readouterr().err and ("start", "pgdt-db.service") not in state["units"]


def test_upgrade_is_the_records_alone_and_undo_needs_it(capsys):
    for argv in (["devdb", "upgrade"], ["record", "--undo"], ["record", "upgrade", "--undo", "--check"]):
        with pytest.raises(SystemExit) as e:
            w.main(argv)
        assert e.value.code == 2
    capsys.readouterr()


def test_wait_initialised_waits_through_created_and_stops_on_an_exited_container():
    """`created` is the state between `systemctl start` and `docker start -a`: the wait goes on; `exited` stops it."""

    class Docker:
        def __init__(self, states):
            self.states, self.ready = list(states), False

        def __call__(self, *args):
            state = self.states.pop(0) if self.states else "running 0"
            self.ready = state.startswith("running")
            return state

        def ok(self, *args):
            return self.ready

    d.wait_initialised(Docker(["created 0", "created 0", "running 0"]), target="pgdt-db", sleep=lambda s: None)
    with pytest.raises(w.Failure, match="ended \\(exited 1\\) before its server answered"):
        d.wait_initialised(Docker(["created 0", "exited 1"]), target="pgdt-db", sleep=lambda s: None)
