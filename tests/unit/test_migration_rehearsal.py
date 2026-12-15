"""db/rehearsal/migration_rehearsal.sh and migration_touches.py: what the one-command rehearsal refuses, and what it reads.

The rehearsal script is code that starts containers and dumps the live database, so each rule that keeps it from touching
anything but a throwaway is proved by planting the violation and checking that docker was never asked to do anything.
The full path (snapshot, rehearsal, report) needs the live database and is run by hand; see the pull request.
"""
import os
import pathlib
import subprocess
import sys

import pytest
from bash_support import usable_bash

REPO = pathlib.Path(__file__).resolve().parents[2]
REHEARSAL = REPO / "db" / "rehearsal"
sys.path.insert(0, str(REHEARSAL))
import migration_touches as mt  # noqa: E402

SCRIPT = (REHEARSAL / "migration_rehearsal.sh").read_text(encoding="utf-8")
BASH = usable_bash()


def test_qualified_names_ignore_comments_and_strings():
    sql = """-- touches canonical.in_a_comment
    /* public_data.in_a_block */
    INSERT INTO canonical.real_one SELECT 'public_data.in_a_string' FROM public_data.other;
    DO $$ BEGIN PERFORM 1 FROM lab_data.in_a_body; END $$;"""
    assert mt.qualified_names(sql) == {"canonical.real_one", "public_data.other"}


def test_qualified_names_are_lowercased_and_function_calls_are_not_relations():
    assert mt.qualified_names("SELECT * FROM Public_Data.Flow_Measured; SELECT pg_catalog.now(); SELECT metadata.fn(1)") == {
        "public_data.flow_measured"}


def test_unqualified_names_are_reported_not_guessed():
    assert mt.unqualified_names("UPDATE devices SET a = 1; SELECT * FROM x.y JOIN zed ON true; SELECT * FROM generate_series(1, 2)") \
        == {"devices", "zed"}


def test_the_script_only_reads_the_live_database_through_the_guarded_functions():
    # lib.sh rule 5: the live database is read with pg_dump / pg_dumpall through reh_from_live, never with psql, and the script
    # starts, stops and removes containers only through the labelled-throwaway functions.
    assert "docker " not in SCRIPT.replace("a throwaway", "")
    assert "pgdt-db" not in SCRIPT
    assert "reh_from_live pg_dump " in SCRIPT and "reh_from_live psql" not in SCRIPT
    assert "ALLOW_DB_WRITE" not in SCRIPT and "apply_migrations" not in SCRIPT   # #553: no hand-written runner; Flyway applies live
    assert 'say "live: Flyway applies it in the release step (db/flyway/migrate.py' in SCRIPT and "--rehearse-handover" in SCRIPT


def test_the_script_stops_on_a_failed_migration_or_a_second_run_that_changes_anything():
    for needle in ("the migration failed on the throwaway", "the migration is not idempotent", "the second run changed table contents",
                   "relations that existed before are gone", "run again with --include-big"):
        assert needle in SCRIPT, needle
    assert SCRIPT.rstrip().endswith("exit 1")                                # the verdict is the exit code


@pytest.mark.skipif(BASH is None, reason="no bash")
@pytest.mark.parametrize("args,env,why", [
    (["35"], {"PGDT_STATE_DIR": "x"}, "three digits"),
    (["abc"], {"PGDT_STATE_DIR": "x"}, "three digits"),
    (["035", "--bogus"], {"PGDT_STATE_DIR": "x"}, "unknown argument"),
    (["035", "--name", "pgdt-db"], {"PGDT_STATE_DIR": "x"}, "throwaway name"),
    (["035", "--name", "frozen_baseline"], {"PGDT_STATE_DIR": "x"}, "throwaway name"),
    (["035"], {"PGDT_STATE_DIR": ""}, "PGDT_STATE_DIR"),
    (["999"], {"PGDT_STATE_DIR": "x"}, "exactly one"),
    (["209912312359"], {"PGDT_STATE_DIR": "x"}, "exactly one"),                # a timestamp version is accepted, then looked for
    (["2099123123590"], {"PGDT_STATE_DIR": "x"}, "three digits"),
    (["20991231T2359"], {"PGDT_STATE_DIR": "x"}, "three digits"),
    (["013"], {"PGDT_STATE_DIR": "x"}, "at or below Flyway's baseline"),          # the incident migration: Flyway never applies it
    (["072"], {"PGDT_STATE_DIR": "x"}, "at or below Flyway's baseline 072"),
])
def test_it_refuses_before_docker_is_asked_anything(tmp_path, args, env, why):
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")
    fake = tmp_path / "fake_docker"
    fake.write_text('#!/bin/bash\necho "$@" >> "$FAKE_LOG"\nexit 0\n', encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    e = {**os.environ, "REH_DOCKER": fake.as_posix(), "FAKE_LOG": log.as_posix(), **env}
    if env.get("PGDT_STATE_DIR") == "x":
        e["PGDT_STATE_DIR"] = (tmp_path / "state").as_posix()
    p = subprocess.run([BASH, (REHEARSAL / "migration_rehearsal.sh").as_posix(), *args], env=e, capture_output=True, text=True)
    assert p.returncode == 2, p.stderr
    assert why in p.stderr, p.stderr
    assert log.read_text(encoding="utf-8") == ""                            # docker was never called


def test_a_rehearsal_that_looked_at_nothing_cannot_pass():
    # 2026-10-15: the first proof run said PASS while touching 0 tables (the closure query had failed and psql still exited 0).
    assert "-v ON_ERROR_STOP=1 -v \"names=$NAMED\"" in SCRIPT
    assert "found 0 relations to copy" in SCRIPT and "--creates-only" in SCRIPT
    assert '[ -s "$OUT/named.txt" ] &&' not in SCRIPT                        # the guard must not depend on a qualified name being present
    assert "could not fingerprint" in SCRIPT and "could not list the relations" in SCRIPT


def test_the_throwaway_is_removed_whatever_happens_unless_kept():
    assert "trap '[ \"$KEEP\" = 1 ] || reh_rm \"$N\"' EXIT" in SCRIPT


def test_the_report_separates_changed_rows_from_a_changed_definition_or_comment():
    assert "tables whose ROWS changed" in SCRIPT and "tables whose definition or comments changed" in SCRIPT


LIB = (REHEARSAL / "lib.sh").as_posix()


@pytest.mark.skipif(BASH is None, reason="no bash")
@pytest.mark.parametrize("text,refused", [
    ('ERROR:  extension "h3" is not available\n', True),
    ('ERROR:  extension "h3_postgis" does not exist\n', True),
    ('ERROR:  type "public.h3index" does not exist\n', True),
    ('ERROR:  role "x" already exists\n', False),
    ("", False),
])
def test_a_grid_dump_on_an_image_without_h3_is_refused(tmp_path, text, refused):
    f = tmp_path / "schema.err"
    f.write_text(text, encoding="utf-8")
    p = subprocess.run([BASH, "-c", f'. "{LIB}"; reh_h3_guard "{f.as_posix()}"'], capture_output=True, text=True)
    assert (p.returncode == 2) is refused, p.stderr
    if refused:
        assert "pgdt-rehearsal-h3:w1" in p.stderr


def test_both_grid_paths_call_the_guard_right_after_the_schema_load():
    assert SCRIPT.index("reh_h3_guard") < SCRIPT.index('say "schema loaded')
    grid = (REHEARSAL / "grid_rehearsal.sh").read_text(encoding="utf-8")
    assert grid.index("reh_h3_guard") < grid.index('echo "schema ')


@pytest.mark.skipif(BASH is None, reason="no bash")
@pytest.mark.parametrize("name,ok", [("pgdt_mig_036", True), ("pgdt-db", False), ("frozen_baseline", False), ("somethingelse", False)])
def test_reh_restore_only_ever_reaches_a_throwaway_name(tmp_path, name, ok):
    log = tmp_path / "calls.log"
    fake = tmp_path / "fake_docker"
    fake.write_text('#!/bin/bash\necho "$@" >> "$FAKE_LOG"\nexit 0\n', encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    env = {**os.environ, "REH_DOCKER": fake.as_posix(), "FAKE_LOG": log.as_posix()}
    p = subprocess.run([BASH, "-c", f'. "{LIB}"; reh_restore {name} /tmp/x.dump'], env=env, capture_output=True, text=True)
    calls = log.read_text(encoding="utf-8") if log.exists() else ""
    if ok:
        assert p.returncode == 0 and "exec pgdt_mig_036 pg_restore" in calls and "--data-only" in calls
    else:
        assert p.returncode == 2 and calls == ""


FAKE_DOCKER = r"""#!/bin/bash
# a docker that answers just enough for the script to reach the touch-set guard: a labelled throwaway that is ready, and a live schema
# in which no relation the migration names exists (every query returns nothing)
echo "$@" >> "$FAKE_LOG"
case "$1" in
  inspect) [ "$2" = "-f" ] && echo true; exit 0 ;;
  logs) echo "init process complete"; exit 0 ;;
esac
exit 0
"""


def _run_rehearsal(tmp_path, migration_sql, *flags):
    root = tmp_path / "root"
    (root / "db").mkdir(parents=True)
    (root / "db" / "migrate_998_probe.sql").write_text(migration_sql, encoding="utf-8")
    fake, log = tmp_path / "fake_docker", tmp_path / "calls.log"
    fake.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    log.write_text("", encoding="utf-8")
    e = {**os.environ, "REH_DOCKER": fake.as_posix(), "FAKE_LOG": log.as_posix(), "REH_MIGRATION_ROOT": root.as_posix(),
         "PGDT_STATE_DIR": (tmp_path / "state").as_posix(), "REH_PYTHON": sys.executable.replace("\\", "/")}
    p = subprocess.run([BASH, (REHEARSAL / "migration_rehearsal.sh").as_posix(), "998", *flags], env=e, capture_output=True, text=True)
    return p, log.read_text(encoding="utf-8")


@pytest.mark.skipif(BASH is None, reason="no bash")
@pytest.mark.parametrize("sql,why", [
    ("INSERT INTO widgets SELECT * FROM gadgets;\n", "only unqualified names"),
    ("SELECT 1;\n", "no table name at all"),
    ("ALTER TABLE canonical.not_there ADD COLUMN x int;\n", "a qualified name that does not exist"),
])
def test_an_empty_touch_set_fails_whatever_the_migration_names(tmp_path, sql, why):
    p, calls = _run_rehearsal(tmp_path, sql)
    assert p.returncode == 1, (why, p.stderr[-600:])
    assert "found 0 relations to copy" in p.stderr, (why, p.stderr[-600:])
    assert "stopping before the dump" in p.stderr
    assert "-Fc" not in calls and "--data-only" not in calls                  # it stopped before the data dump (only the schema was read)


@pytest.mark.skipif(BASH is None, reason="no bash")
def test_creates_only_lets_an_empty_touch_set_through_the_guard(tmp_path):
    p, _ = _run_rehearsal(tmp_path, "CREATE TABLE no_such_schema.brand_new (x int);\n", "--creates-only")
    assert "found 0 relations to copy" not in p.stderr, p.stderr[-600:]
