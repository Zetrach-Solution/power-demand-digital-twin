"""Flyway's configuration for the warehouse and pgdt_pub (decision 0064, slice 2), the entry point db/flyway/migrate.py, and the rule every
migration above the baseline must keep so that Flyway can run it. Flyway is never run here and no database is touched."""

import importlib.util
import os
import pathlib
import re
import sys
import tomllib

import pytest
import yaml
from psycopg.conninfo import conninfo_to_dict

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.db import client  # noqa: E402

FLYWAY = REPO / "db" / "flyway"
_spec = importlib.util.spec_from_file_location("flyway_migrate", FLYWAY / "migrate.py")
migrate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migrate)


def _config(name):
    return tomllib.loads((FLYWAY / f"{name}.toml").read_text(encoding="utf-8"))["flyway"]


# ---- the configuration ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, prefix, baseline", [("warehouse", "migrate_", "072"), ("pub", "migrate_pub_", "011")])
def test_the_configuration_states_the_facts_of_the_tree(name, prefix, baseline):
    c = _config(name)
    assert c["sqlMigrationPrefix"] == prefix and c["sqlMigrationSeparator"] == "_" and c["sqlMigrationSuffixes"] == [".sql"]
    assert c["baselineVersion"] == baseline and c["baselineOnMigrate"] is False and c["outOfOrder"] is False
    assert c["cleanDisabled"] is True and c["createSchemas"] is False and c["validateMigrationNaming"] is True
    assert c["defaultSchema"] == "metadata" and c["table"] == "flyway_schema_history"


@pytest.mark.parametrize("name", ["warehouse", "pub"])
def test_the_configuration_holds_no_url_user_or_secret_and_no_location(name):
    text = (FLYWAY / f"{name}.toml").read_text(encoding="utf-8")
    keys = set(re.findall(r"^\s*(\w+)\s*=", text, re.M))
    assert not keys & {"url", "user", "password", "locations", "environments"}
    assert "jdbc:" not in text and "[environments" not in text


def _version(target, p):
    return int(migrate.TARGETS[target]["pattern"].match(p.name).group(1))


def test_the_baselines_are_the_ledgers_last_applied_versions():
    # The warehouse: 072 is the newest version metadata.schema_migrations records on the warehouse of record, read on 2026-12-10. 073, 074 and 075
    # are in db/ and not applied there, so they are the first files above the baseline, in this order, and Flyway's first migrate applies them.
    assert migrate.baseline_of(FLYWAY / "warehouse.toml") == 72
    assert len(list((REPO / "db").glob("migrate_072_*.sql"))) == 1
    assert [_version("warehouse", p) for p in migrate.files_above_baseline("warehouse")][:3] == [73, 74, 75]
    # pgdt_pub: pub_011 (decision 0064). The baseline names a file of its own set and is pinned, not followed: a pub_012 is pending, not baselined.
    assert migrate.baseline_of(FLYWAY / "pub.toml") == 11
    assert len(list((REPO / "db" / "pub").glob("migrate_pub_011_*.sql"))) == 1


def test_c26_flyway_is_never_handed_the_incident_migrations_013_and_014():
    # Contract C26, the seal on the incident migrations (2026-08-05). 013 is the incident of 2026-07-28 itself and 014 its reversal. Replaying 013
    # would move the 40 leaf partitions of the live SSOT into the archive schema, documented as safe to drop, and every contract would keep passing
    # (SET SCHEMA does not detach a partition). Flyway is the only route that applies a migration (decision 0064) and is handed only the files
    # above the baseline, so the seal is that both stay at or below it. The files themselves stay: they are the evidence of the incident.
    for version in ("013", "014"):
        assert list((REPO / "db").glob(f"migrate_{version}_*.sql")), f"migrate_{version} is gone from db/"
    assert migrate.baseline_of(FLYWAY / "warehouse.toml") >= 14
    handed = {_version("warehouse", p) for p in migrate.files_above_baseline("warehouse")}
    assert not handed & {13, 14}, f"Flyway would apply {sorted(handed & {13, 14})}"


@pytest.mark.parametrize("target", ["warehouse", "pub"])
def test_no_two_files_above_a_baseline_share_a_version(target):
    versions = [_version(target, p) for p in migrate.files_above_baseline(target)]
    assert versions == sorted(set(versions))


def test_the_location_holds_only_files_above_the_baseline_and_no_other_folder():
    warehouse = migrate.files_above_baseline("warehouse")
    pub = migrate.files_above_baseline("pub")
    assert warehouse and all(p.parent == REPO / "db" and not p.name.startswith("migrate_pub_") for p in warehouse)
    assert all(int(p.name.split("_")[1]) > 72 for p in warehouse)
    assert all(p.parent == REPO / "db" / "pub" for p in pub) and all(int(p.name.split("_")[2]) > 11 for p in pub)


@pytest.mark.parametrize("target, glob", [("warehouse", "migrate_*.sql"), ("pub", "migrate_pub_*.sql")])
def test_every_migration_file_has_a_three_digit_or_a_timestamp_version(target, glob):
    # A file the pattern misses is never staged, so Flyway would not see it either: the naming rule is checked here instead.
    t = migrate.TARGETS[target]
    names = [p.name for p in t["folder"].glob(glob)]
    assert names and not [n for n in names if not t["pattern"].match(n)]


def test_a_timestamp_version_sorts_after_the_numbered_ones_and_before_a_later_timestamp(tmp_path, monkeypatch):
    src = tmp_path / "db"
    src.mkdir()
    for name in ("migrate_202612151631_later.sql", "migrate_089_last_numbered.sql", "migrate_202612151630_first.sql", "migrate_086_x.sql",
                 "migrate_20261215T1630_no.sql", "migrate_2026121516_no.sql"):        # not Flyway versions of the rule: never staged
        (src / name).write_text("SELECT 1;", encoding="utf-8")
    monkeypatch.setitem(migrate.TARGETS["warehouse"], "folder", src)
    assert [p.name for p in migrate.files_above_baseline("warehouse")] == [
        "migrate_086_x.sql", "migrate_089_last_numbered.sql", "migrate_202612151630_first.sql", "migrate_202612151631_later.sql"]


def test_staging_copies_the_files_and_the_script_configuration_beside_them(tmp_path, monkeypatch):
    src = tmp_path / "db"
    src.mkdir()
    (src / "migrate_072_old.sql").write_text("SELECT 1;", encoding="utf-8")                  # the baseline itself is not copied
    (src / "migrate_073_new.sql").write_text("SELECT 2;", encoding="utf-8")
    (src / "migrate_074_idx.sql").write_text("SELECT 3;", encoding="utf-8")
    (src / "migrate_074_idx.sql.conf").write_text("executeInTransaction=false\n", encoding="utf-8")
    (src / "migrate_pub_099_x.sql").write_text("SELECT 4;", encoding="utf-8")
    (src / "rollback").mkdir()
    (src / "rollback" / "migrate_099_x.sql").write_text("SELECT 5;", encoding="utf-8")
    monkeypatch.setitem(migrate.TARGETS["warehouse"], "folder", src)
    out = tmp_path / "out"
    out.mkdir()
    migrate.stage("warehouse", out)
    assert sorted(p.name for p in out.iterdir()) == ["migrate_073_new.sql", "migrate_074_idx.sql", "migrate_074_idx.sql.conf"]


def test_the_entry_point_names_the_settings_and_pins_the_warehouse_of_record_as_dbt_does():
    assert migrate.TARGETS["warehouse"]["setting"] == "PGDT_MIGRATOR_DSN_FILE"
    assert migrate.TARGETS["pub"]["setting"] == "PGDT_PUB_MIGRATOR_DSN_FILE"
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert migrate.WAREHOUSE_SYSTEM_IDENTIFIER == "7715257019992313899" == str(project["vars"]["pinned_system_identifier"])
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert re.search(r"^PGDT_MIGRATOR_DSN_FILE=", template, re.M) and re.search(r"^PGDT_PUB_MIGRATOR_DSN_FILE=", template, re.M)


@pytest.mark.parametrize("target", ["warehouse", "pub"])
def test_without_the_dsn_file_setting_it_stops_before_flyway_and_names_it(target, monkeypatch):
    setting = migrate.TARGETS[target]["setting"]
    monkeypatch.delenv(setting, raising=False)
    monkeypatch.setattr(migrate.subprocess, "run", lambda *a, **k: pytest.fail("Flyway was started"))
    with pytest.raises(SystemExit) as e:
        migrate.main(["--target", target, "info"])
    assert f"{setting} is not set" in str(e.value)


def test_flyway_runs_without_a_shell_and_with_no_secret():
    argv = migrate.flyway_argv("pub", "info", pathlib.Path("/tmp/x"), "jdbc:postgresql://h:5432/pgdt_pub", "pgdt_migrator")
    assert argv[0] == "flyway" and argv[-1] == "info" and not any("password" in a.lower() for a in argv)
    assert any(a.startswith("-configFiles=") and a.endswith("pub.toml") for a in argv) and "-locations=filesystem:/tmp/x" in argv


def test_the_releases_validate_admits_pending_migrations_and_nothing_else():
    # #552's production run of 2026-12-11: the release's validate failed on 073 to 080, `Detected resolved migration not applied to database`.
    assert migrate.RELEASE_FLAGS == {"validate": ("-ignoreMigrationPatterns=*:pending",)}
    assert migrate.release_flags("validate") == ("-ignoreMigrationPatterns=*:pending",)
    assert [migrate.release_flags(c) for c in ("info", "migrate", "baseline")] == [(), (), ()], "validateOnMigrate and the rest stay Flyway's"
    url, loc = "jdbc:postgresql://127.0.0.1:5432/w", pathlib.Path("/tmp/x")
    release = migrate.flyway_argv("warehouse", "validate", loc, url, "pgdt_migrator", release=True)
    assert release[-2:] == ["-ignoreMigrationPatterns=*:pending", "validate"]
    assert not [a for a in migrate.flyway_argv("warehouse", "validate", loc, url, "pgdt_migrator") if "ignoreMigrationPatterns" in a], \
        "an operator's own validate still reports pending migrations"
    for command in ("info", "migrate", "baseline"):
        assert migrate.flyway_argv("warehouse", command, loc, url, "pgdt_migrator", release=True) == \
            migrate.flyway_argv("warehouse", command, loc, url, "pgdt_migrator")


@pytest.mark.parametrize("name", ["warehouse", "pub"])
def test_no_toml_admits_pending_migrations_for_every_validate(name):
    assert not [k for k in _config(name) if k.lower().startswith("ignoremigrationpatterns")]


@pytest.mark.parametrize("argv, flag", [(["--target", "warehouse", "--release", "validate"], True), (["--target", "warehouse", "validate"], False)])
def test_main_passes_the_release_flag_to_flyway_only_when_asked(monkeypatch, argv, flag):
    ran = []
    monkeypatch.setattr(migrate, "connection", lambda target: ("jdbc:postgresql://127.0.0.1:5432/w", "pgdt_migrator"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run", lambda a, **k: ran.append(a) or type("R", (), {"returncode": 0})())
    assert migrate.main(argv) == 0
    assert len(ran) == 1 and ran[0][-1] == "validate" and ("-ignoreMigrationPatterns=*:pending" in ran[0]) is flag


def test_a_pub_dsn_for_another_database_is_refused(monkeypatch, tmp_path):
    f = tmp_path / "dsn"
    f.write_text("host=h port=5432 dbname=some_database user=pgdt_migrator\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_PUB_MIGRATOR_DSN_FILE", str(f))
    with pytest.raises(SystemExit) as e:
        migrate.connection("pub")
    assert "pgdt_pub" in str(e.value)


@pytest.mark.parametrize(
    "dsn, word",
    [
        ("dbname=x user=pgdt_migrator", "explicit host and port"),
        ("host=h dbname=x user=pgdt_migrator", "explicit host and port"),
        ("port=5432 dbname=x user=pgdt_migrator", "explicit host and port"),
        ("host=/var/run/postgresql port=5432 dbname=x user=pgdt_migrator", "one TCP host"),
        ("host=a,b port=5432 dbname=x user=pgdt_migrator", "one TCP host"),
        ("host=h port=5432 user=pgdt_migrator", "no dbname"),
    ],
)
def test_a_dsn_that_leaves_the_server_to_a_fallback_is_refused_before_any_connection(monkeypatch, tmp_path, dsn, word):
    f = tmp_path / "dsn"
    f.write_text(dsn + "\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", str(f))
    monkeypatch.setattr(client, "_driver_run", lambda *a, **k: pytest.fail("a server was contacted"))
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: pytest.fail("a server was contacted"))
    with pytest.raises(SystemExit) as e:
        migrate.connection("warehouse")
    assert word in str(e.value)


def _answers(monkeypatch, rc, out, err=b""):
    """dt/db's driver, faked: every statement gets (rc, out, err), and no docker exec is allowed."""
    monkeypatch.setattr(client, "_driver_run", lambda sql, options=None, **kw: (rc, out, err))
    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: pytest.fail("docker exec was used"))


def test_the_wrong_server_and_an_unreadable_one_are_refused(monkeypatch, tmp_path):
    f = tmp_path / "dsn"
    f.write_text("host=h port=5432 dbname=some_database user=pgdt_migrator\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", str(f))
    _answers(monkeypatch, 0, b"1\n")
    with pytest.raises(SystemExit) as e:
        migrate.connection("warehouse")
    assert "not the warehouse of record" in str(e.value)
    _answers(monkeypatch, 2, b"", b"connection refused")                      # a server that cannot be read is not shown to be the record
    with pytest.raises(SystemExit) as e:
        migrate.connection("warehouse")
    assert "connection refused" in str(e.value)
    _answers(monkeypatch, 0, migrate.WAREHOUSE_SYSTEM_IDENTIFIER.encode() + b"\n")
    url, user = migrate.connection("warehouse")
    assert url == "jdbc:postgresql://h:5432/some_database" and user == "pgdt_migrator"


def test_the_pub_target_reads_no_warehouse_identity(monkeypatch, tmp_path):
    f = tmp_path / "dsn"
    f.write_text("host=h port=5433 dbname=pgdt_pub user=pgdt_migrator\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_PUB_MIGRATOR_DSN_FILE", str(f))
    monkeypatch.setattr(client, "_driver_run", lambda *a, **k: pytest.fail("a server was contacted"))
    assert migrate.connection("pub") == ("jdbc:postgresql://h:5433/pgdt_pub", "pgdt_migrator")


@pytest.mark.parametrize("line, timeout", [("host=h port=5432 dbname=some_database user=pgdt_migrator", "60"),
                                           ("host=h port=5432 dbname=some_database user=pgdt_migrator connect_timeout=5", "5")])
def test_the_identity_is_read_from_the_dsn_even_when_a_container_is_named(monkeypatch, tmp_path, line, timeout):
    f = tmp_path / "dsn"
    f.write_text(line + "\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", str(f))
    monkeypatch.setenv("DT_DB_CONTAINER", "some-other-container")
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_platform")
    seen = []

    def driver(sql, options=None, **kw):
        seen.append((sql, client.dsn(), os.environ.get("DT_DB_CONTAINER")))
        return 0, migrate.WAREHOUSE_SYSTEM_IDENTIFIER.encode(), b""

    def no_docker(*a, **kw):
        raise AssertionError("the identity was read through docker exec, from a container, not from the DSN")

    monkeypatch.setattr(client, "_driver_run", driver)
    monkeypatch.setattr(client.subprocess, "run", no_docker)
    migrate.connection("warehouse")
    expected = {"host": "h", "port": "5432", "dbname": "some_database", "user": "pgdt_migrator", "connect_timeout": timeout}
    assert len(seen) == 1 and seen[0][0] == "SELECT system_identifier FROM pg_control_system()"
    assert conninfo_to_dict(seen[0][1]) == expected and seen[0][2] is None
    # the process's own environment is restored afterwards
    assert os.environ["DT_DB_CONTAINER"] == "some-other-container" and os.environ["DT_DB_ROLE"] == "pgdt_platform"
    assert "DT_DSN" not in os.environ or os.environ["DT_DSN"] != seen[0][1]


# ---- the rule for every migration above the baseline ---------------------------------------------------------------------------------

_DOLLAR = re.compile(r"(\$\w*\$).*?\1", re.S)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_STRING = re.compile(r"'(?:[^']|'')*'")
_META = re.compile(r"^[ \t]*\\", re.M)
_SUPERUSER = re.compile(r"\bFOR\s+ROLE\s+postgres\b|\bALTER\s+SYSTEM\b|\bCREATE\s+ROLE\b[^;]*\bSUPERUSER\b|\bBYPASSRLS\b", re.I)
_TXN = re.compile(r"^[ \t]*(BEGIN|START\s+TRANSACTION|COMMIT|ROLLBACK|END)[ \t]*(;|TRANSACTION\b|WORK\b|ISOLATION\b|READ\b|AND\b|$)", re.I | re.M)
_CONCURRENTLY = re.compile(r"\bCONCURRENTLY\b", re.I)


def code_of(sql: str) -> str:
    """The SQL with its comments, string literals and dollar-quoted bodies (a DO block's BEGIN ... END is not transaction control) blanked."""
    sql = _BLOCK_COMMENT.sub(" ", sql)
    sql = _LINE_COMMENT.sub("", sql)
    sql = _DOLLAR.sub("$$ $$", sql)
    return _STRING.sub("''", sql)


def problems(path: pathlib.Path) -> list[str]:
    raw = path.read_text(encoding="utf-8")
    code = code_of(raw)
    out = []
    if _META.search(code_of_lines(raw)):
        out.append("a psql meta-command")
    if _SUPERUSER.search(code):
        out.append("a statement that needs a superuser")
    if _TXN.search(code):
        out.append("transaction control")
    if _CONCURRENTLY.search(code) and not path.with_name(path.name + ".conf").is_file():
        out.append("CONCURRENTLY without a script configuration file beside it")
    return out


def code_of_lines(sql: str) -> str:
    """The SQL with its block comments and dollar-quoted bodies blanked, line structure kept (a meta-command is a line that starts with a backslash)."""
    sql = _BLOCK_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), sql)
    return _DOLLAR.sub(lambda m: "\n" * m.group(0).count("\n"), sql)


def test_every_migration_above_a_baseline_can_run_under_flyway():
    files = migrate.files_above_baseline("warehouse") + migrate.files_above_baseline("pub")
    bad = {p.name: problems(p) for p in files if problems(p)}
    assert not bad, bad


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 1;\n", []),
    ("\\set ON_ERROR_STOP on\nSELECT 1;\n", ["a psql meta-command"]),
    ("-- \\set in a comment\nSELECT 1;\n", []),
    ("ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA a GRANT SELECT ON TABLES TO b;\n", ["a statement that needs a superuser"]),
    ("ALTER SYSTEM SET work_mem = '1MB';\n", ["a statement that needs a superuser"]),
    ("CREATE ROLE x LOGIN SUPERUSER;\n", ["a statement that needs a superuser"]),
    ("ALTER ROLE x BYPASSRLS;\n", ["a statement that needs a superuser"]),
    ("-- no BYPASSRLS here\nSELECT 1;\n", []),
    ("BEGIN;\nSELECT 1;\nCOMMIT;\n", ["transaction control"]),
    ("DO $$\nBEGIN\n  PERFORM 1;\nEND $$;\n", []),
    ("CREATE INDEX CONCURRENTLY i ON t (a);\n", ["CONCURRENTLY without a script configuration file beside it"]),
])
def test_the_rule_sees_what_flyway_cannot_run(tmp_path, sql, expected):
    f = tmp_path / "migrate_900_x.sql"
    f.write_text(sql, encoding="utf-8")
    assert problems(f) == expected


def test_a_concurrent_statement_with_its_script_configuration_file_passes(tmp_path):
    f = tmp_path / "migrate_900_x.sql"
    f.write_text("CREATE INDEX CONCURRENTLY i ON t (a);\n", encoding="utf-8")
    (tmp_path / "migrate_900_x.sql.conf").write_text("executeInTransaction=false\n", encoding="utf-8")
    assert problems(f) == []


# ---- a schema a migration checks for "no access" may not exist (#552) -----------------------------------------------------------------
#
# #552's rehearsal stopped at migrate_073: has_schema_privilege raises "schema does not exist" on a name, and the warehouse of record has no
# proprietary since the NDA data left it (#728). A "no access" check holds trivially for a schema that is not there, so it must ask the function
# only of a schema that exists: inside CASE WHEN to_regnamespace(<name>) IS NULL THEN false ELSE ... END (an AND may be evaluated in any order),
# or by the schema's oid from pg_namespace, or behind IF EXISTS (... pg_namespace WHERE nspname = <name>) or IF to_regnamespace(<name>) IS NOT
# NULL THEN (migrate_080's form) in the same block. A GRANT or REVOKE on
# the schema sits behind that IF EXISTS. A schema a migration needs (a literal other than proprietary, or a column of a declared view) stays
# unguarded: its absence stops the migration, as it should.

ARCHIVED_SCHEMA = "proprietary"
_SCHEMA_CALL = re.compile(r"has_schema_privilege\(\s*([^,()]+?)\s*,\s*([^,()]+?)\s*,", re.I)
_VALUES = re.compile(r"\bVALUES\s*\(", re.I)
_SCHEMA_GRANT = re.compile(r"\b(?:GRANT|REVOKE)\b[^;]*\bSCHEMA\s+[^;]*\b" + ARCHIVED_SCHEMA + r"\b", re.I)


def _exists_guard(name):
    return re.compile(r"\bIF\s+EXISTS\s*\(\s*SELECT\s+1\s+FROM\s+pg_namespace\b[^)]*\bnspname\s*=\s*" + re.escape(name) + r"\s*\)", re.I)


def unguarded_schema_names(sql: str) -> list[str]:
    """What `sql` asks of a schema that may not exist without a guard: has_schema_privilege on the literal proprietary or on a column of an inline
    VALUES list, a statement naming 'proprietary' with no pg_namespace or to_regnamespace (outside the value list of a sensitivity CHECK, where it is
    the data classification label), or a GRANT or REVOKE on proprietary outside IF EXISTS."""
    code = _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", sql))
    out = []
    for stmt in code.split(";"):
        if re.match(r"\s*COMMENT\s+ON\b", stmt, re.I):
            continue
        for m in _SCHEMA_CALL.finditer(stmt):
            name = m.group(2)
            if re.fullmatch(r"(?:\w+\.)?oid", name):                               # an oid read from pg_namespace: the schema exists
                continue
            if name.startswith("'") and name != f"'{ARCHIVED_SCHEMA}'":             # a schema the migration needs
                continue
            if not name.startswith("'") and not _VALUES.search(stmt):              # a column of a view the migration declares
                continue
            case = re.search(r"\bCASE\s+WHEN\s+to_regnamespace\(\s*" + re.escape(name) + r"\s*\)\s+IS\s+NULL\s+THEN\s+false\b", stmt, re.I)
            exists = _exists_guard(name).search(stmt)
            regns = re.search(r"\bIF\s+to_regnamespace\(\s*" + re.escape(name) + r"\s*\)\s+IS\s+NOT\s+NULL\s+THEN\b", stmt, re.I)
            if not any(g and g.start() < m.start() for g in (case, exists, regns)):
                out.append(f"has_schema_privilege({m.group(1)}, {name}, ...) with no guard")
        bare = re.sub(r"\bCHECK\s*\(\s*sensitivity\s+IN\s*\([^)]*\)\s*\)", "", stmt, flags=re.I)   # a data classification label, not a schema (#1502)
        if f"'{ARCHIVED_SCHEMA}'" in bare and not re.search(r"\bpg_namespace\b|\bto_regnamespace\(", stmt, re.I):
            out.append(f"a statement naming '{ARCHIVED_SCHEMA}' with no pg_namespace or to_regnamespace")
    for m in _SCHEMA_GRANT.finditer(code):
        block = code[code.rfind("DO $$", 0, m.start()) if "DO $$" in code[: m.start()] else 0 : m.start()]
        if not _exists_guard(f"'{ARCHIVED_SCHEMA}'").search(block):
            out.append(f"{m.group(0).split()[0]} on {ARCHIVED_SCHEMA} outside IF EXISTS")
    return out


def test_every_migration_above_the_warehouse_baseline_guards_a_schema_that_may_not_exist():
    files = migrate.files_above_baseline("warehouse")
    bad = {p.name: unguarded_schema_names(p.read_text(encoding="utf-8")) for p in files}
    assert not {k: v for k, v in bad.items() if v}, bad
    # the rule saw the two "no access" checks it was written for
    for name in ("migrate_073_dbt_c36_inputs.sql", "migrate_079_transform_layer.sql"):
        assert name in [p.name for p in files], name
        assert "CASE WHEN to_regnamespace(" in (REPO / "db" / name).read_text(encoding="utf-8"), name


@pytest.mark.parametrize("sql, expected", [
    # migrate_073 as #552's rehearsal ran it: proprietary reaches has_schema_privilege
    ("SELECT string_agg(s, ', ') INTO bad FROM (VALUES ('validation'), ('proprietary')) v(s)\n"
     " WHERE (has_schema_privilege('dbt_runner', s, 'USAGE') OR has_schema_privilege('dbt_runner', s, 'CREATE'));", 3),
    # migrate_079 before #552: to_regnamespace in an AND, which the planner may evaluate after the call
    ("SELECT 1 FROM (VALUES ('validation'), ('proprietary')) s(nsp)\n"
     " WHERE to_regnamespace(s.nsp) IS NOT NULL AND (has_schema_privilege('r', s.nsp, 'USAGE'));", 1),
    ("SELECT has_schema_privilege('r', 'proprietary', 'USAGE');", 2),
    ("SELECT 1 FROM pg_class WHERE relname = 'proprietary';", 1),
    ("ALTER TABLE metadata.table_catalog ADD CONSTRAINT c CHECK (sensitivity IN ('public','proprietary')) WHERE 'proprietary' = 'x';", 1),
    ("GRANT USAGE ON SCHEMA proprietary TO r;", 1),
    ("REVOKE ALL ON ALL TABLES IN SCHEMA proprietary FROM r;", 1),
    # the guarded forms
    ("SELECT string_agg(s, ', ') INTO bad FROM (VALUES ('validation'), ('proprietary')) v(s)\n"
     " WHERE CASE WHEN to_regnamespace(s) IS NULL THEN false\n"
     "            ELSE has_schema_privilege('dbt_runner', s, 'USAGE') OR has_schema_privilege('dbt_runner', s, 'CREATE') END;", 0),
    ("SELECT 1 FROM pg_namespace n WHERE n.nspname IN ('validation', 'proprietary') AND has_schema_privilege('r', n.oid, 'USAGE');", 0),
    ("DO $$\nBEGIN\n  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'proprietary') THEN\n"
     "    IF has_schema_privilege('r', 'proprietary', 'USAGE') THEN RAISE EXCEPTION 'x'; END IF;\n"
     "    REVOKE ALL ON SCHEMA proprietary FROM r;\n  END IF;\nEND $$;", 0),
    # migrate_080's form: IF to_regnamespace(<name>) IS NOT NULL THEN, in a DO block
    ("DO $$\nBEGIN\n  IF to_regnamespace('proprietary') IS NOT NULL THEN\n"
     "    IF has_schema_privilege('r', 'proprietary', 'USAGE') THEN RAISE EXCEPTION 'x'; END IF;\n  END IF;\nEND $$;", 0),
    # a call before that IF is not guarded by it
    ("SELECT 1 WHERE has_schema_privilege('r', 'proprietary', 'USAGE') AND to_regnamespace('proprietary') IS NOT NULL;", 1),
    # what needs no guard: a schema the migration requires, a declared view's column, the name in a comment or a message, the sensitivity label
    ("ALTER TABLE metadata.table_catalog ADD CONSTRAINT c CHECK (sensitivity IN ('public','internal','proprietary'));", 0),
    ("SELECT has_schema_privilege('dbt_runner', 'grid', 'USAGE');", 0),
    ("SELECT string_agg(d.nsp, ', ') FROM m079_declared_usage d WHERE NOT has_schema_privilege('dbt_runner', d.nsp, 'USAGE');", 0),
    ("-- nothing on proprietary: has_schema_privilege('r', 'proprietary', 'USAGE')\nCOMMENT ON ROLE r IS 'reads every schema but proprietary';", 0),
])
def test_the_schema_guard_rule_sees_an_unguarded_check(sql, expected):
    assert len(unguarded_schema_names(sql)) == expected, unguarded_schema_names(sql)
