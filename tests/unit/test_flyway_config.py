"""Flyway's configuration for the warehouse and pgdt_pub (decision 0064, slice 2), the entry point db/flyway/migrate.py, and the rule every
migration above the baseline keeps so that Flyway's role can run it: no statement only a superuser runs. Flyway is never run here and no database is touched."""

import importlib.util
import json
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


# ---- the report mode: pgdt_verify's drift check (#2061) ---------------------------------------------------------------------------------
# Flyway's `info -outputType=json`, written from its field names (`migrations[].version`, `.state`): no fixture of a real run is in the repository.

def _info(*rows):
    return json.dumps({"schemaName": "metadata", "migrations": [
        {"category": "Versioned", "version": v, "description": "x", "type": "SQL", "state": s} for v, s in rows]})


ALL_SUCCESS = _info(("072", "Baseline"), ("073", "Success"), ("202612151630", "Success"), ("001", "Below Baseline"))
PENDING = _info(("072", "Baseline"), ("073", "Success"), ("202612241500", "Pending"))
FAILED = _info(("073", "Success"), ("074", "Failed"))
MISSING = _info(("073", "Missing"), ("074", "Success"), ("075", "Failed (Future)"))


@pytest.mark.parametrize("stdout, sent", [
    (ALL_SUCCESS, []),
    (PENDING, ["pgdt.migration_drift.warehouse.pending"]),
    (FAILED, ["pgdt.migration_drift.warehouse.failed"]),
    (MISSING, ["pgdt.migration_drift.warehouse.failed_future", "pgdt.migration_drift.warehouse.missing"]),
])
def test_the_report_sends_one_gauge_per_drifted_state_and_returns_0_on_any_verdict(stdout, sent, capsys):
    got = []
    assert migrate.report("warehouse", stdout, got.append) == 0
    assert got == sent
    drifted = [line for line in capsys.readouterr().out.splitlines() if line.startswith("drift: ")]
    assert len(drifted) == len(json.loads(stdout)["migrations"]) - sum(m["state"] in migrate.HEALTHY for m in json.loads(stdout)["migrations"])


@pytest.mark.parametrize("state, label", [("Pending", "pending"), ("Failed (Future)", "failed_future"), ("Out of Order", "out_of_order"),
                                          ("Ignored", "ignored"), ("Above Target", "above_target")])
def test_a_state_becomes_a_label_of_the_freshness_reporters_alphabet(state, label):
    from dt.publish import freshness_rows
    assert migrate.state_label(state) == label and freshness_rows.LABEL.fullmatch(label)


@pytest.mark.parametrize("stdout", ["", "Flyway OSS Edition", "[]", '{"error": {"message": "x"}}', '{"migrations": [{"version": "1"}]}',
                                    json.dumps({"migrations": [{"version": "1", "state": "???"}]})])
def test_output_that_is_not_flyways_info_json_is_a_fault(stdout):
    assert migrate.report("warehouse", stdout, lambda n: pytest.fail("a gauge was sent")) == 1


def test_the_report_connection_is_read_only(monkeypatch, tmp_path):
    f = tmp_path / "dsn"
    f.write_text("host=h port=5433 dbname=pgdt_pub user=pgdt_migrator\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_PUB_MIGRATOR_DSN_FILE", str(f))
    assert migrate.connection("pub", read_only=True)[0] == "jdbc:postgresql://h:5433/pgdt_pub?options=-c%20default_transaction_read_only=on"
    assert migrate.connection("pub")[0] == "jdbc:postgresql://h:5433/pgdt_pub"


def test_the_setting_is_read_from_the_host_env_file_when_the_environment_has_none(monkeypatch, tmp_path):
    f = tmp_path / "dsn"
    f.write_text("host=h port=5433 dbname=pgdt_pub user=pgdt_migrator\n", encoding="utf-8")
    host_env = tmp_path / "host.env"
    host_env.write_text(f"PGDT_PUB_MIGRATOR_DSN_FILE={f}\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.setenv("PGDT_PUB_MIGRATOR_DSN_FILE", "")             # unset, and restored after the test: connection() exports what it read
    assert migrate.connection("pub", read_only=True)[1] == "pgdt_migrator"
    assert os.environ["PGDT_PUB_MIGRATOR_DSN_FILE"] == str(f)


@pytest.mark.parametrize("command", ["validate", "migrate", "baseline"])
def test_report_is_refused_with_any_command_but_info(command, monkeypatch):
    monkeypatch.setattr(migrate, "connection", lambda *a, **k: pytest.fail("a connection was read"))
    with pytest.raises(SystemExit) as e:
        migrate.main(["--target", "warehouse", "--report", command])
    assert e.value.code == 2


def _flyway(monkeypatch, rc, stdout):
    ran = []
    monkeypatch.setattr(migrate, "connection", lambda target, read_only=False: (f"jdbc:postgresql://127.0.0.1:5432/w?ro={read_only}", "pgdt_migrator"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run",
                        lambda a, **k: ran.append((a, k)) or type("R", (), {"returncode": rc, "stdout": stdout, "stderr": ""})())
    return ran


@pytest.mark.parametrize("rc, stdout, want, sent", [
    (0, PENDING, 0, ["pgdt.migration_drift.warehouse.pending"]),
    (0, ALL_SUCCESS, 0, []),
    (1, '{"error": {"errorCode": "ERROR", "message": "connection refused"}}', 1, []),
    (0, "not json", 1, []),
])
def test_main_reports_through_the_statsd_sender_and_exits_1_only_for_a_fault(monkeypatch, rc, stdout, want, sent):
    from dt.publish import freshness_rows
    got = []
    monkeypatch.setattr(freshness_rows, "statsd_sender", lambda: got.append)
    ran = _flyway(monkeypatch, rc, stdout)
    assert migrate.main(["--target", "warehouse", "--report", "info"]) == want and got == sent
    (argv, kw), = ran
    assert argv[-2:] == ["-outputType=json", "info"] and "-url=jdbc:postgresql://127.0.0.1:5432/w?ro=True" in argv and kw["capture_output"]


def test_main_exits_1_when_the_sender_cannot_be_built(monkeypatch):
    monkeypatch.delenv("AIRFLOW__METRICS__STATSD_HOST", raising=False)
    ran = _flyway(monkeypatch, 0, PENDING)
    assert migrate.main(["--target", "warehouse", "--report", "info"]) == 1 and not ran


def test_the_pub_target_is_skipped_when_its_setting_has_no_value(monkeypatch, capsys):
    monkeypatch.delenv("PGDT_PUB_MIGRATOR_DSN_FILE", raising=False)
    with pytest.raises(SystemExit, match="PGDT_PUB_MIGRATOR_DSN_FILE is not set"):   # an operator's own call still refuses
        migrate.main(["--target", "pub", "info"])
    ran = _flyway(monkeypatch, 0, PENDING)
    assert migrate.main(["--target", "pub", "--report", "info"]) == 0 and not ran
    assert "skipped" in capsys.readouterr().out


# ---- the rule for every migration above the baseline ---------------------------------------------------------------------------------

_DOLLAR = re.compile(r"(\$\w*\$).*?\1", re.S)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"--[^\n]*")
_STRING = re.compile(r"'(?:[^']|'')*'")
_SUPERUSER = re.compile(r"\bFOR\s+ROLE\s+postgres\b|\bCREATE\s+ROLE\b[^;]*\bSUPERUSER\b|\bBYPASSRLS\b", re.I)


def code_of(sql: str) -> str:
    """The SQL with its comments, string literals and dollar-quoted bodies blanked."""
    sql = _BLOCK_COMMENT.sub(" ", sql)
    sql = _LINE_COMMENT.sub("", sql)
    sql = _DOLLAR.sub("$$ $$", sql)
    return _STRING.sub("''", sql)


def needs_a_superuser(path: pathlib.Path) -> bool:
    return bool(_SUPERUSER.search(code_of(path.read_text(encoding="utf-8"))))


def test_no_migration_above_a_baseline_needs_a_superuser():
    # Flyway's role is pgdt_migrator, not a superuser. Transaction control, CONCURRENTLY, ALTER SYSTEM and psql meta-commands are Squawk's and
    # the migration-not-in-a-transaction hook's (db/squawk.toml, .pre-commit-config.yaml); neither has a rule for these three statements.
    files = migrate.files_above_baseline("warehouse") + migrate.files_above_baseline("pub")
    assert not [p.name for p in files if needs_a_superuser(p)]


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 1;\n", False),
    ("ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA a GRANT SELECT ON TABLES TO b;\n", True),
    ("CREATE ROLE x LOGIN SUPERUSER;\n", True),
    ("ALTER ROLE x BYPASSRLS;\n", True),
    ("-- no BYPASSRLS here\nSELECT 1;\n", False),
])
def test_the_superuser_rule_sees_a_statement_only_a_superuser_runs(tmp_path, sql, expected):
    f = tmp_path / "migrate_900_x.sql"
    f.write_text(sql, encoding="utf-8")
    assert needs_a_superuser(f) is expected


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


# ---- the privileged lane (#2192): the grants only an administrative login makes, before the warehouse's own lane -----------------------------

PRIVILEGED = FLYWAY / "privileged"
ADMIN_DSN = "host=127.0.0.1 port=15432 dbname=w user=pgdt_admin password=s3cr3t-value"


def test_the_privileged_lane_has_its_own_configuration_history_and_folder():
    c = _config("privileged")
    assert c["table"] == "flyway_schema_history_privileged" != _config("warehouse")["table"] and c["defaultSchema"] == "metadata"
    assert c["sqlMigrationPrefix"] == "migrate_" and c["baselineVersion"] == "0" and c["baselineOnMigrate"] is True   # no by-hand baseline
    assert c["outOfOrder"] is False and c["cleanDisabled"] is True and c["createSchemas"] is False and c["validateMigrationNaming"] is True
    text = (FLYWAY / "privileged.toml").read_text(encoding="utf-8")
    assert not set(re.findall(r"^\s*(\w+)\s*=", text, re.M)) & {"url", "user", "password", "locations", "environments"} and "jdbc:" not in text
    t = migrate.TARGETS[migrate.PRIVILEGED]
    assert t["folder"] == PRIVILEGED and t["config"] == FLYWAY / "privileged.toml" and t["setting"] == migrate.ADMIN_DSN == "PGDT_DB_ADMIN_DSN"
    names = sorted(p.name for p in PRIVILEGED.iterdir())
    assert names and all(t["pattern"].match(n) for n in names) and [p.name for p in migrate.files_above_baseline("privileged")] == names
    assert not set(names) & {p.name for p in migrate.files_above_baseline("warehouse")}, "the ordinary lane never stages a privileged file"


def _statements(path):
    import sqlglot

    return sqlglot.parse(path.read_text(encoding="utf-8"), read="postgres", error_level=sqlglot.ErrorLevel.RAISE)


# The grants the warehouse's migrate_202612181410 and migrate_202612181600 ask of pgdt_migrator in their preconditions (their headers' Needs).
EXPECTED_GRANTS = {
    "migrate_202612250609_migrator_validation_calibration.sql": [
        "GRANT CREATE ON SCHEMA validation TO pgdt_migrator",
        "GRANT USAGE ON SCHEMA validation TO pgdt_migrator WITH GRANT OPTION",
        "GRANT SELECT ON validation.tepco_bank_fy2024_full TO pgdt_migrator WITH GRANT OPTION",
    ],
    "migrate_202612250610_migrator_station_key_map_insert.sql": [
        "GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION",
    ],
}


@pytest.mark.parametrize("name", sorted(EXPECTED_GRANTS))
def test_each_grant_file_parses_grants_exactly_its_declared_rights_and_asserts_them(name):
    import sqlglot.expressions as exp

    path = PRIVILEGED / name
    statements = _statements(path)
    grants = [e.sql("postgres", comments=False) for e in statements if isinstance(e, exp.Grant)]
    assert grants == EXPECTED_GRANTS[name]                                       # each GRANT is one sqlglot parsed, not a fallback
    # every other statement is a DO block, the lock timeout or the temporary table of the sequences (sqlglot keeps the last two as text)
    others = [e for e in statements if not isinstance(e, exp.Grant)]
    assert all(isinstance(e, (exp.Command, exp.Set)) for e in others), [type(e).__name__ for e in others]
    assert all(e.sql("postgres", comments=False).startswith(("DO $$", "CREATE TEMP TABLE p2")) for e in others if isinstance(e, exp.Command))
    sql = path.read_text(encoding="utf-8")
    code = code_of(sql)
    # the refusal of any server but the warehouse of record comes first, as in every warehouse migration
    assert code.lstrip().startswith("DO $$") and f"'{migrate.WAREHOUSE_SYSTEM_IDENTIFIER}'" in sql.split("END $$;")[0]
    # the result is asserted in a DO block after the grants: each right granted is read back with has_*_privilege
    proof = sql[sql.rindex("DO $$"):]
    for grant in EXPECTED_GRANTS[name]:
        privilege = grant.split()[1] + (" WITH GRANT OPTION" if grant.endswith("WITH GRANT OPTION") else "")
        assert f"'{privilege}')" in proof, (name, privilege)
    assert "RAISE EXCEPTION" in proof
    # no transaction control (Flyway's transaction), no role made or changed, nothing revoked, and no role but pgdt_migrator receives a right
    assert not re.search(r"^\s*(BEGIN|START\s+TRANSACTION|COMMIT|ROLLBACK|END)\s*;", code, re.I | re.M)
    assert set(re.findall(r"\bTO\s+(\w+)", code, re.I)) == {"pgdt_migrator"}
    assert not re.search(r"\bREVOKE\b|\bCREATE\s+ROLE\b|\bALTER\s+ROLE\b|\bPASSWORD\b", code, re.I)


def test_the_sequence_grant_is_usage_with_grant_option_to_pgdt_migrator_alone():
    sql = (PRIVILEGED / "migrate_202612250610_migrator_station_key_map_insert.sql").read_text(encoding="utf-8")
    assert sql.count("EXECUTE format(") == 1 and "'GRANT USAGE ON SEQUENCE %s TO pgdt_migrator WITH GRANT OPTION'" in sql
    assert "has_sequence_privilege('pgdt_migrator', oid, 'USAGE WITH GRANT OPTION')" in sql


def test_without_the_admin_dsn_the_privileged_lane_stops_naming_the_secret(monkeypatch, tmp_path):
    monkeypatch.delenv("PGDT_DB_ADMIN_DSN", raising=False)
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_DB_ADMIN_DSN=host=127.0.0.1 port=15432 dbname=w user=pgdt_admin\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))                             # never the host env file's
    monkeypatch.setattr(migrate.subprocess, "run", lambda *a, **k: pytest.fail("Flyway was started"))
    monkeypatch.setattr(client, "_driver_run", lambda *a, **k: pytest.fail("a server was contacted"))
    for step in ("validate", "migrate", "info"):
        with pytest.raises(SystemExit) as e:
            migrate.main(["--target", "privileged", "--release", step])
        assert "PGDT_DB_ADMIN_DSN is not set" in str(e.value) and "never skipped" in str(e.value)
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", "   ")
    with pytest.raises(SystemExit, match="PGDT_DB_ADMIN_DSN is not set"):
        migrate.connection("privileged")


def test_the_privileged_lane_refuses_any_server_but_the_record_and_a_dsn_that_is_not_one_without_echoing_it(monkeypatch):
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", ADMIN_DSN)
    _answers(monkeypatch, 0, b"1\n")
    with pytest.raises(SystemExit) as e:
        migrate.connection("privileged")
    assert "not the warehouse of record" in str(e.value) and "s3cr3t" not in str(e.value)
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", "host=127.0.0.1 port=15432 dbname=w password=s3cr3t junk")
    with pytest.raises(SystemExit) as e:
        migrate.connection("privileged")
    assert "not a libpq connection string" in str(e.value) and "s3cr3t" not in str(e.value) and "junk" not in str(e.value)
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", "host=127.0.0.1 dbname=w user=pgdt_admin")
    with pytest.raises(SystemExit, match="explicit host and port"):
        migrate.connection("privileged")


def test_the_admin_password_reaches_flyway_by_its_environment_variable_never_the_command_line(monkeypatch):
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", ADMIN_DSN)
    _answers(monkeypatch, 0, migrate.WAREHOUSE_SYSTEM_IDENTIFIER.encode() + b"\n")
    ran = []
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run", lambda a, **k: ran.append((a, k)) or type("R", (), {"returncode": 0})())
    assert migrate.main(["--target", "privileged", "--release", "migrate"]) == 0
    (argv, kw), = ran
    assert "-url=jdbc:postgresql://127.0.0.1:15432/w" in argv and "-user=pgdt_admin" in argv and argv[-1] == "migrate"
    assert any(a.startswith("-configFiles=") and a.endswith("privileged.toml") for a in argv)
    assert not any("s3cr3t" in a or a.lower().startswith("-password") for a in argv)
    assert kw["env"]["FLYWAY_PASSWORD"] == "s3cr3t-value" and "PGDT_DB_ADMIN_DSN" not in kw["env"]


def test_the_ordinary_lanes_flyway_never_holds_the_admin_dsn_or_its_password(monkeypatch):
    monkeypatch.setenv("PGDT_DB_ADMIN_DSN", ADMIN_DSN)
    monkeypatch.delenv("FLYWAY_PASSWORD", raising=False)
    ran = []
    monkeypatch.setattr(migrate, "connection", lambda target: ("jdbc:postgresql://127.0.0.1:5432/w", "pgdt_migrator"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run", lambda a, **k: ran.append(k) or type("R", (), {"returncode": 0})())
    for target in ("warehouse", "pub"):
        assert migrate.main(["--target", target, "--release", "migrate"]) == 0
    assert len(ran) == 2 and all("PGDT_DB_ADMIN_DSN" not in k["env"] and "FLYWAY_PASSWORD" not in k["env"] for k in ran)
