"""db/pub/make_snapshot.py and db/pub/pub-restore.sh (the data snapshot of the release bundle, Zetrach-Solution/power-grid-dt-history#1649): what needs no database.

The tool is run against the real publication database and the restore against a throwaway server, and both are recorded in the pull request. These tests hold the rules that keep
the snapshot to one sealed run and to content: which tables are copied, left out or refused; that the proof's queries are the ones the source answers; that the restore reads its
secrets only from the environment; and that the two sides render text the same way.
"""

import hashlib
import io
import json
import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO))
import archive_pub  # noqa: E402
import make_snapshot as ms  # noqa: E402

SCRIPT = (REPO / "db" / "pub" / "pub-restore.sh").read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))


def _grant_tables():
    out = [f"pub.{t}" for t in GRANTS["pub_tables"]] + [f"pub_internal.{t}" for t in GRANTS["pub_internal_tables"]]
    for key in ("moved", "added"):
        section = GRANTS.get(key) or {}
        out += [f"pub.{t}" for t in (section if isinstance(section, list) else section.keys())]
    return sorted(set(out))


def test_every_table_the_grants_file_lists_has_a_rule_and_is_copied_as_the_runs_rows():
    tables = _grant_tables()
    assert "pub.station" in tables and "pub_internal.station_internal" in tables
    classes = ms.classify(set(tables) | {"metadata.build_info", "metadata.build_definition"},
                          set(tables) | {"metadata.build_info", "metadata.build_definition", "metadata.access_log", "metadata.check_result", "tenancy.tenant", *ms.REFERENCE_TABLES})
    modes = dict(classes)
    assert all(modes[t] == "run" for t in tables)
    assert modes["metadata.access_log"] == "none" and modes["metadata.check_result"] == "none" and modes["tenancy.tenant"] == "none"
    assert all(modes[t] == "whole" for t in ms.REFERENCE_TABLES)


def test_a_table_with_no_rule_stops_the_snapshot_and_names_it():
    with pytest.raises(SystemExit, match="pub.new_table"):
        ms.classify({"pub.station"}, {"pub.station", "pub.new_table"})


def test_the_request_log_and_the_tenants_are_left_out_and_say_why():
    assert set(ms.EXCLUDED_DATA) == {"metadata.access_log", "metadata.check_result", "tenancy.tenant", "scenario.scenario_run", "scenario.scenario_result_kpi",
                                    "scenario.scenario_result_hourly"}
    assert all(reason for reason in ms.EXCLUDED_DATA.values())
    # the scenario tables have a run_id column (a scenario run's uuid, not a release run): the exclusion comes first, so their rows are never copied
    both = {"scenario.scenario_run", "scenario.scenario_result_kpi", "pub.station"}
    assert ms.classify(both, both) == [("pub.station", "run"), ("scenario.scenario_result_kpi", "none"), ("scenario.scenario_run", "none")]
    classes = [("metadata.access_log", "none"), ("metadata.check_result", "none"), ("pub.station", "run")]
    assert "access_log" not in ms.checks_sql(classes, "R1") and "access_log" not in ms.extra_sql(classes, "R1")
    assert "check_result" not in ms.checks_sql(classes, "R1") and "check_result" not in ms.extra_sql(classes, "R1")


def test_every_table_declaring_a_column_of_a_personal_data_class_is_left_out_of_the_snapshot():
    """Column-level classification (#1780): a table of pgdt_pub whose dbt declaration (the sources of dbt/models/published/) gives any column a
    personal-data class other than `none` has its rows left out, so the hand list EXCLUDED_DATA is tied to the classified data."""
    classified = set()
    for path in sorted((REPO / "dbt" / "models" / "published").glob("*.yml")):
        for s in yaml.safe_load(path.read_text(encoding="utf-8"))["sources"]:
            for t in s["tables"]:
                if any(((c.get("config") or {}).get("meta") or {}).get("personal_data") not in (None, "none") for c in t.get("columns") or []):
                    classified.add(f"{s['schema']}.{t.get('identifier') or t['name']}")
    assert {"metadata.access_log", "scenario.scenario_run"} <= classified
    assert classified <= set(ms.EXCLUDED_DATA), sorted(classified - set(ms.EXCLUDED_DATA))
    modes = dict(ms.classify(classified, classified))           # a run_id column (scenario_run has one) never brings the rows back
    assert set(modes.values()) == {"none"}


def test_the_proof_has_a_line_per_copied_table_then_the_privileges_and_the_seal():
    classes = [("pub.station", "run"), ("metadata.flyway_schema_history", "whole"), ("tenancy.tenant", "none")]
    lines = ms.checks_sql(classes, "fill9.2026-01-01").strip().splitlines()
    assert len(lines) == 4 and lines[0].startswith("SELECT 'pub.station'") and "WHERE t.run_id = 'fill9.2026-01-01'" in lines[0]
    assert lines[1].startswith("SELECT 'metadata.flyway_schema_history'") and "WHERE" not in lines[1]
    assert lines[2].startswith("SELECT 'privileges'") and "aclexplode" in lines[2] and lines[3].startswith("SELECT 'seal'")
    assert all(line.endswith(";") for line in lines)
    assert "md5(string_agg(md5(t::text), '' ORDER BY md5(t::text)))" in lines[0]               # the fingerprint of db/pub/hash_fill1.py, over the whole row as text


def test_the_other_run_check_counts_only_tables_that_have_a_run_id():
    classes = [("pub.station", "run"), ("metadata.flyway_schema_history", "whole")]
    text = ms.extra_sql(classes, "R1")
    assert "pub.station" in text and "run_id <> 'R1'" in text and "flyway_schema_history" not in text


def test_the_migration_records_are_copied_whole_as_tables_and_the_view_is_gone():
    # #2011: Flyway's history and the record up to its baseline are tables a restore can COPY into; the view metadata.schema_migrations took no INSERT
    records = {"metadata.flyway_schema_history", "metadata.schema_migrations_before_flyway"}
    assert ms.classify(set(), records) == [(t, "whole") for t in sorted(records)]
    assert records <= set(ms.REFERENCE_TABLES) and "metadata.schema_migrations" not in ms.REFERENCE_TABLES


PUB_RUNS = ["grid-0.5.2_fy2024", "fill1.2026-12-01"]


def quoted(table):
    """schema.table as psycopg's sql.Identifier renders it."""
    return '"' + table.replace(".", '"."') + '"'


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_snapshot_copy_quotes_the_table_and_binds_the_run(run, monkeypatch, tmp_path):
    cmds = []

    class Proc:
        def __init__(self, cmd, **kw):
            cmds.append(cmd)
            self.stdout, self.stderr, self.returncode = io.BytesIO(b""), io.BytesIO(b""), 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(ms.subprocess, "Popen", Proc)
    ms.dump_rows("pgdt_pub", "pub.station", "run", run, tmp_path / "a.gz")
    ms.dump_rows("pgdt_pub", "metadata.table_catalog", "whole", run, tmp_path / "b.gz")
    assert [c[-1] for c in cmds] == [f"COPY (SELECT * FROM {quoted('pub.station')} WHERE run_id = '{run}') TO STDOUT", f"COPY (SELECT * FROM {quoted('metadata.table_catalog')}) TO STDOUT"]


def test_the_snapshot_schemas_are_the_archives():
    assert ms.SCHEMAS == archive_pub.SCHEMAS


def test_a_run_that_is_not_sealed_is_refused(monkeypatch):
    monkeypatch.setattr(ms, "read", lambda name, sql: "seal\t0\t\n")
    with pytest.raises(SystemExit, match="not sealed"):
        ms.preflight("pgdt_pub", "fill9.2026-01-01")


def test_a_run_id_with_a_quote_is_refused_before_anything_is_read(monkeypatch):
    monkeypatch.setattr(ms, "read", lambda name, sql: pytest.fail("a query was sent"))
    with pytest.raises(SystemExit, match="run id"):
        ms.preflight("pgdt_pub", "x'; DROP TABLE pub.station; --")


@pytest.mark.parametrize("name", ["pgdt-db", "frozen_baseline", "postgres"])
def test_the_tool_refuses_any_container_that_is_not_the_publication_database(monkeypatch, name):
    monkeypatch.setenv("DT_PUB_CONTAINER", name)
    with pytest.raises(SystemExit, match="refusing container"):
        ms.main(["--check"])


def test_the_sums_file_covers_every_other_file_with_its_sha256(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "data" / "b.txt").write_text("b")
    assert ms.write_sums(tmp_path) == 2
    lines = (tmp_path / "SHA256SUMS").read_text().splitlines()
    assert lines == [f"{hashlib.sha256(b'a').hexdigest()}  a.txt", f"{hashlib.sha256(b'b').hexdigest()}  data/b.txt"]


def test_the_two_sides_render_text_the_same_way():
    """The fingerprints hash t::text, which depends on the session's time zone and output settings; the restore sets the options the tool sets."""
    export = re.search(r'^export PGOPTIONS="([^"]*)"', SCRIPT, re.M).group(1)
    assert export == ms.SESSION_OPTIONS and "timezone=UTC" in export
    assert ms.READ_ONLY_SESSION.startswith("PGOPTIONS=-c default_transaction_read_only=on ")


def test_the_restore_reads_every_secret_from_the_environment_and_never_writes_one_out():
    for name in ("PUB_DB_PASSWORD", "PUB_API_RO_PASSWORD", "PUB_API_INTERNAL_PASSWORD", "PUB_LOG_W_PASSWORD"):
        assert f":?[pub-restore] {name} is not set" in SCRIPT                                    # a missing one stops it, naming the variable
    code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))
    bs = chr(92)
    allowed = [
        r'^PGPASSWORD="[$][{]PUB_DB_PASSWORD:[?][^}]*[}]"$',
        r'^export PGPASSWORD$',
        r'^: "[$][{]PUB_[A-Z_]+_PASSWORD:[?][^}]*[}]"$',
        r'^export PUB_API_RO_PASSWORD PUB_API_INTERNAL_PASSWORD PUB_LOG_W_PASSWORD$',
        '^' + bs + bs + r'getenv [a-z_]+ PUB_[A-Z_]+_PASSWORD$',
        r"^ALTER ROLE [a-z_]+ PASSWORD :'[a-z_]+';$",
    ]
    for line in (ln for ln in code.splitlines() if 'PASSWORD' in ln):
        assert any(re.fullmatch(pattern, line) for pattern in allowed), line          # a password appears only as a variable read from the environment, never on a command line or in a message
    assert "set -eu" in code and "SET log_statement = 'none'" in code and "scram-sha-256" in code
    assert "-W" not in code.split() and "echo $PUB" not in code and "echo \"$PUB" not in code


def test_the_restore_proves_before_it_hands_over_and_cleans_up_after_a_failure():
    code = "\n".join(line for line in SCRIPT.splitlines() if not line.lstrip().startswith("#"))
    assert code.index("sha256sum -c SHA256SUMS") < code.index("pg_isready") < code.index("-f \"$SNAP/schema.sql\"") < code.index("the proof") < code.index("ALTER ROLE pub_api_ro")
    assert "DROP SCHEMA IF EXISTS pub, pub_internal, metadata, tenancy, scenario CASCADE" in code and "trap cleanup EXIT" in code
    assert "nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario')" in code       # the schemas it drops are the ones "empty" is decided on
    assert "holds data that is not this snapshot" in code                                      # a database with anything else in it stops the restore, it never restores over it


def test_the_restore_checks_the_basemap_against_the_sha256_in_the_sums_file():
    assert "sha256sum \"$BASEMAP_DIR/$name\"" in SCRIPT and "has no line in SHA256SUMS" in SCRIPT and ".part" in SCRIPT


def test_a_manifest_names_the_run_the_way_the_restore_reads_it(tmp_path):
    text = json.dumps({"run_id": "fill9.2026-01-01", "basemap": None, "format": 1, "schemas": ["pub"]}, indent=2, sort_keys=True) + chr(10)
    assert re.search(r'^  "run_id": "([^"]*)",$', text, re.M).group(1) == "fill9.2026-01-01"
    assert not re.search(r'^  "basemap": [{]', text, re.M)
    assert 'sed -n \'s/^  "run_id": "\\([^"]*\\)",$/\\1/p\'' in SCRIPT


# ---- the restore is run, not only read: a fake psql answers from the environment and logs every call ----

import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

SH = shutil.which("sh") or next((p for p in ("C:/Program Files/Git/usr/bin/sh.exe", "/bin/sh") if os.path.exists(p)), None)
FAKE_PSQL = """#!/bin/sh
echo "psql $*" >> "$FAKE_LOG"
case "$*" in
  *pg_namespace*) echo "$FAKE_NS" ;;
  *to_regclass*) echo "$FAKE_PRESENT" ;;
  *schema.sql*) [ -z "$FAKE_FAIL_SCHEMA" ] || exit 1 ;;
  *extra.sql*) printf '%s' "$FAKE_EXTRA" ;;
esac
exit 0
"""


def _w(path, text):
    path.write_text(text, newline=chr(10))


def _run_restore(tmp_path, ns, present, extra="", fail_schema=False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    snap = tmp_path / "snap"
    bindir = tmp_path / "bin"
    (snap / "data").mkdir(parents=True)
    bindir.mkdir()
    _w(snap / "manifest.json", '{\n  "run_id": "R1",\n  "format": 1\n}\n')
    _w(snap / "roles.sql", "")
    _w(snap / "schema.sql", "-- schema\n")
    _w(snap / "checks.sql", "SELECT 1;\n")
    _w(snap / "expected.tsv", "")
    _w(snap / "extra.sql", "SELECT 'pub.a' || chr(9) || count(*) FROM pub.a WHERE run_id <> 'R1';\nSELECT 'pub.b' || chr(9) || count(*) FROM pub.b WHERE run_id <> 'R1';\n")
    _w(snap / "SHA256SUMS", f"{hashlib.sha256(b'-- schema' + bytes([10])).hexdigest()}  schema.sql\n")
    (bindir / "psql").write_text(FAKE_PSQL, newline="\n")
    (bindir / "pg_isready").write_text("#!/bin/sh\nexit 0\n", newline="\n")
    # the harness runs these by name from PATH, so they need the execute bit: Windows ignores it, Linux (the nightly runs in WSL Ubuntu) refuses without it
    for fake in ("psql", "pg_isready"):
        (bindir / fake).chmod(0o755)
    env = dict(os.environ, SNAPSHOT_DIR=snap.as_posix(), FAKE_LOG=(tmp_path / "log").as_posix(), FAKE_NS=str(ns), FAKE_PRESENT=present,
               FAKE_EXTRA=extra, FAKE_FAIL_SCHEMA="1" if fail_schema else "",
               PATH=bindir.as_posix() + os.pathsep + str(pathlib.Path(SH).parent) + os.pathsep + os.environ["PATH"],
               PUB_DB_PASSWORD="x", PUB_API_RO_PASSWORD="x", PUB_API_INTERNAL_PASSWORD="x", PUB_LOG_W_PASSWORD="x")
    done = subprocess.run([SH, str(REPO / "db" / "pub" / "pub-restore.sh")], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return done, log


needs_sh = pytest.mark.skipif(SH is None, reason="no POSIX sh on this machine")


@needs_sh
def test_a_database_with_some_of_the_four_schemas_but_not_a_restore_is_left_untouched(tmp_path):
    done, log = _run_restore(tmp_path, ns=2, present="f")
    assert done.returncode != 0 and "nothing was changed" in done.stderr
    assert "DROP SCHEMA" not in log and "schema.sql" not in log


@needs_sh
def test_a_restore_that_fails_before_the_proof_removes_only_what_it_created(tmp_path):
    done, log = _run_restore(tmp_path, ns=0, present="f", fail_schema=True)
    assert done.returncode != 0
    assert "DROP SCHEMA IF EXISTS pub, pub_internal, metadata, tenancy, scenario CASCADE" in log


@needs_sh
def test_the_other_run_check_fails_when_psql_gives_no_answers_and_when_a_table_holds_rows(tmp_path):
    done, _ = _run_restore(tmp_path / "a", ns=4, present="t", extra="")
    assert done.returncode != 0 and "asked 2 questions and got 0 answers" in done.stderr
    done, _ = _run_restore(tmp_path / "b", ns=4, present="t", extra="pub.a" + chr(9) + "0" + chr(10) + "pub.b" + chr(9) + "3" + chr(10))
    assert done.returncode != 0 and "pub.b" in done.stderr
    done, _ = _run_restore(tmp_path / "c", ns=4, present="t", extra="pub.a" + chr(9) + "0" + chr(10) + "pub.b" + chr(9) + "0" + chr(10))
    assert done.returncode == 0, done.stderr
