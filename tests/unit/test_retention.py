"""dt/publish/retention.py, the DAG pgdt_record_retention and migrate_pub_202612242100 (#1974): record retention of the publication database.

On fixtures, through a fake dt/db session that keeps the access log in memory and answers the task's statements: the batching, the cutoff,
idempotence, the period read from the table's meta, and the refusal of another role. The DAG's task, its environment and its failure without
the host setting. Then, with Docker and the pgdt-postgis-h3 image, the same task as pub_retention on a throwaway pgdt_pub with every pub
migration applied: old and new rows seeded, what remains asserted, and the role refused every scenario run.
"""

import datetime
import pathlib
import re
import subprocess
import sys
import time

import pytest
import yaml

from dt.db import client
from dt.publish import retention as r

REPO = pathlib.Path(__file__).resolve().parents[2]
NOW = datetime.datetime(2026, 12, 24, 19, 20, tzinfo=datetime.UTC)
CUTOFF = NOW - datetime.timedelta(days=365)
OLD, NEW = CUTOFF - datetime.timedelta(seconds=1), CUTOFF + datetime.timedelta(seconds=1)


class FakeDb:
    """dt/db's text(), over an in-memory access log, for exactly the statements retention.py sends."""

    def __init__(self, user=r.ROLE, now=NOW):
        self.user, self.now, self.log, self.calls = user, now, [], []

    def request(self, n, at):
        self.log.append({"entry_id": n, "at": at})

    def text(self, sql, options=None, *, params=None):
        self.calls.append((sql, params))
        p = params or {}
        if sql == r.WHOAMI:
            return self.user
        if sql == r.NOW:
            return self.now.isoformat(timespec="microseconds")
        if sql == r.DELETE:
            cutoff = datetime.datetime.fromisoformat(p["cutoff"])
            gone = sorted((e for e in self.log if e["at"] < cutoff), key=lambda e: e["at"])[: p["limit"]]
            self.log = [e for e in self.log if e not in gone]
            return f"DELETE {len(gone)}"
        raise AssertionError(f"retention sent a statement the fake does not know: {sql[:80]}")

    def kinds(self):
        names = {r.WHOAMI: "whoami", r.NOW: "now", r.DELETE: "delete"}
        return [names[sql] for sql, _ in self.calls]


def test_the_deletion_runs_in_batches_that_end_at_the_first_empty_one(capsys):
    db = FakeDb()
    for n in range(23):
        db.request(n, OLD)
    assert r.run(db, limit=5) == (23, 5)
    assert db.kinds() == ["whoami", "now"] + ["delete"] * 6                     # who, the one now(), then the loop; its last batch is empty
    assert all(p["limit"] == 5 for sql, p in db.calls if sql == r.DELETE)
    assert r.BATCH == 5000
    assert capsys.readouterr().err.splitlines() == [f"retention store=metadata.access_log rule=age cutoff={CUTOFF.isoformat()} rows=23 batches=5"]


def test_the_cutoff_is_the_databases_now_less_the_period_and_a_row_at_it_is_kept():
    db = FakeDb()
    db.request(1, CUTOFF)
    db.request(2, OLD)
    db.request(3, NEW)
    r.run(db)
    assert sorted(e["entry_id"] for e in db.log) == [1, 3]                        # the row before the cutoff is deleted, the one at it is kept
    assert {p["cutoff"] for _, p in db.calls if p and "cutoff" in p} == {CUTOFF.isoformat()}


def test_a_second_run_touches_nothing(capsys):
    db = FakeDb()
    db.request(1, OLD)
    assert r.run(db) == (1, 1)
    capsys.readouterr()
    assert r.run(db) == (0, 0)
    assert capsys.readouterr().err.strip().endswith("rows=0 batches=0")


@pytest.mark.parametrize("user", ["pub_scenario_runner", "pub_log_w", "postgres", "pgdt_platform"])
def test_a_session_that_is_not_pub_retention_is_refused_before_anything_is_read(user):
    db = FakeDb(user=user)
    db.request(1, OLD)
    with pytest.raises(SystemExit, match=f"the session is '{user}', not pub_retention"):
        r.main(db=db)
    assert db.kinds() == ["whoami"] and len(db.log) == 1


def test_main_runs_the_task_and_exits_0():
    db = FakeDb()
    assert r.main([], db=db) == 0 and db.kinds()[-1] == "delete"


def test_an_unexpected_command_tag_is_refused():
    for tag in ("UPDATE 1", "DELETE", "DELETE x"):
        with pytest.raises(RuntimeError, match="unexpected command tag"):
            r._count(tag)


def _metadata(tmp_path, **changes):
    doc = yaml.safe_load(r.METADATA.read_text(encoding="utf-8"))
    for s in doc["sources"]:
        for t in s.get("tables") or []:
            rel = f"{s['schema']}.{t['name']}"
            if rel in changes:
                t["config"]["meta"]["retention"].update(changes[rel])
    path = tmp_path / "metadata.yml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def test_the_period_is_read_from_the_tables_meta_and_a_meta_that_does_not_name_this_task_is_refused(tmp_path):
    assert r.period() == 365
    db = FakeDb()
    db.request(1, NOW - datetime.timedelta(days=31))
    r.run(db, path=_metadata(tmp_path, **{r.LOG: {"period_days": 30}}))
    assert not db.log                                                             # 31 days old is past a 30-day period: the meta decides, not the code
    for change, match in (({"enforced_by": None}, "does not name"), ({"rule": "last_request"}, "does not name"),
                          ({"period_days": 0}, "positive whole number"), ({"period_days": True}, "positive whole number")):
        with pytest.raises(ValueError, match=match):
            r.period(_metadata(tmp_path, **{r.LOG: change}))
    assert "365" not in pathlib.Path(r.__file__).read_text(encoding="utf-8")       # no period is typed in the code


def test_a_members_scenario_runs_are_never_touched_until_a_trigger_is_approved():
    """The ruling starts a run's period when the member leaves, which pgdt_pub cannot read; no trigger it can read is approved (follow-up (f))."""
    code = pathlib.Path(r.__file__).read_text(encoding="utf-8").split('"""', 2)[2]
    assert "scenario" not in code and "UPDATE" not in r.DELETE
    meta = yaml.safe_load(r.METADATA.read_text(encoding="utf-8"))
    (runs,) = [t for s in meta["sources"] if s["schema"] == "scenario" for t in s["tables"] if t["name"] == "scenario_run"]
    assert runs["config"]["meta"]["retention"] == {"period_days": None, "enforced_by": None}


# ---- the DAG ---------------------------------------------------------------------------------------------------------------------------------

def test_the_dag_runs_one_daily_task_as_pub_retention_outside_the_writers_pool(monkeypatch):
    from test_dag_files import _Dag, _gaps, _load_dag_files

    monkeypatch.setenv("PGDT_PUB_RETENTION_DSN_FILE", "/srv/secrets/pub_retention.dsn")
    tasks, pins = _load_dag_files(monkeypatch, files=[REPO / "orchestration" / "dags" / "pgdt_record_retention.py"])
    (dag,) = _Dag.made
    assert list(tasks) == ["pgdt_record_retention.pub_retention"]
    t = tasks["pgdt_record_retention.pub_retention"]
    assert dag.kw["schedule"] == "20 4 * * *" and dag.kw["max_active_runs"] == 1 and dag.kw["catchup"] is False
    assert "Retire condition:" in dag.kw["doc_md"] and _gaps(t, pins) == ()
    assert "pool" not in t.kw and t.kw["execution_timeout"] == datetime.timedelta(minutes=30)
    assert "from dt.publish.retention import main" in t.kw["bash_command"]
    env = t.kw["env"]
    assert env["DT_DB_ROLE"] == "pub_retention" and env["PGDT_PUB_RETENTION_DSN_FILE"] == "/srv/secrets/pub_retention.dsn"
    assert {"DT_DB_ROLE", "PGDT_PUB_RETENTION_DSN_FILE"} <= set(env["WSLENV"].split(":"))
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert "\nPGDT_PUB_RETENTION_DSN_FILE= # the file whose first line is pub_retention's DSN" in template


def test_with_the_setting_unset_the_task_fails_naming_it(monkeypatch):
    monkeypatch.setenv("DT_DB_ROLE", "pub_retention")
    monkeypatch.delenv("PGDT_PUB_RETENTION_DSN_FILE", raising=False)
    with pytest.raises(SystemExit, match="PGDT_PUB_RETENTION_DSN_FILE is not set"):
        r.main()


def test_the_task_takes_dt_dbs_dsn_route_for_pub_retention_and_a_dsn_of_another_user_is_refused(monkeypatch, tmp_path):
    dsn = tmp_path / "dsn"
    monkeypatch.setenv("DT_DB_ROLE", "pub_retention")
    monkeypatch.setenv("PGDT_PUB_RETENTION_DSN_FILE", str(dsn))
    dsn.write_text("host=127.0.0.1 dbname=pgdt_pub user=pub_retention\n", encoding="utf-8")
    assert client.dsn() == "host=127.0.0.1 dbname=pgdt_pub user=pub_retention"
    dsn.write_text("host=127.0.0.1 dbname=pgdt_pub user=pub_scenario_runner\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="not pub_retention"):
        client.dsn()


# ---- the migration, as text ------------------------------------------------------------------------------------------------------------------

MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612242100_retention_role.sql"
SQL = MIGRATION.read_text(encoding="utf-8")
FLAT = " ".join("\n".join(line.split("--")[0] for line in SQL.splitlines()).split())


def test_the_migration_is_the_newest_of_both_databases_and_grants_exactly_what_grants_yml_declares():
    sys.path.insert(0, str(REPO / "db" / "pub"))
    import apply_pub

    assert apply_pub.version_of(MIGRATION) == "pub_202612242100" == [apply_pub.version_of(p) for p in apply_pub.files()][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612242100) == 1 and max(v for v in versions if v < 202612242100) == 202612242000   # migrate_202612242000 (#1965)
    assert FLAT.index("current_database() <> 'pgdt_pub'") < FLAT.index("CREATE ROLE pub_retention LOGIN NOINHERIT;")
    assert re.findall(r"(?<=; )GRANT ([^;]+);", FLAT[FLAT.index("SET ROLE pub_owner;"):FLAT.index("RESET ROLE;")]) == [
        "CONNECT ON DATABASE pgdt_pub TO pub_retention", "USAGE ON SCHEMA metadata TO pub_retention",
        "SELECT (entry_id, at), DELETE ON metadata.access_log TO pub_retention"]
    assert "CREATE INDEX access_log_at ON metadata.access_log (at);" in FLAT
    assert FLAT.index("SET LOCAL lock_timeout") < FLAT.index("CREATE INDEX")
    before = FLAT.split("RESET ROLE;")[0]
    assert "pub_log_w" not in before and "scenario" not in before.replace("'scenario'", "")   # pub_log_w's grants and the runs untouched
    assert "ALTER TABLE" not in FLAT and "CREATE POLICY" not in FLAT
    grants = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_retention"]
    assert grants == {"login": True, "usage": ["metadata"], "select": [{r.LOG: ["entry_id", "at"]}], "delete": [r.LOG]}
    assert all(c in r.DELETE for c in ("entry_id", "at"))


# ---- end to end on a throwaway pgdt_pub ------------------------------------------------------------------------------------------------------

def _psql(name, sql, user="postgres", quiet=True):
    p = subprocess.run(["docker", "exec", "-i", name, "psql", "-U", user, "-d", "pgdt_pub", "-X", *(["-q"] if quiet else []), "-At", "-v", "ON_ERROR_STOP=1"],
                       input=sql.encode("utf-8"), capture_output=True, timeout=300)
    return p.returncode, p.stdout.decode("utf-8").strip(), p.stderr.decode("utf-8")


class DockerSession:
    """dt/db's text() as pub_retention over the container's local socket, each statement its own transaction; values bound by dt/db's bind."""

    def __init__(self, name):
        self.name = name

    def text(self, sql, options=None, *, params=None):
        from dt import db

        rc, out, err = _psql(self.name, db.bind(sql, params) + ";\n", user=r.ROLE, quiet=False)   # psql prints the command tag, as dt/db does
        assert rc == 0, err[-300:]
        return out


def _docker_ready():
    from test_archive_pub import docker_ready

    return docker_ready()


@pytest.mark.skipif(not _docker_ready(), reason="needs Docker and the pgdt-postgis-h3 image (DT_SKIP_CONTAINER_TESTS=1 skips it)")
def test_on_a_real_pgdt_pub_retention_deletes_the_old_log_rows_and_cannot_touch_a_run():
    sys.path.insert(0, str(REPO / "db" / "pub"))
    import apply_pub
    from test_archive_pub import IMAGE, container_name

    name = container_name().replace("backup", "retention")
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=x" + name[-8:], "-e", "POSTGRES_DB=pgdt_pub", IMAGE],
                   capture_output=True, check=True, timeout=300)
    try:
        for _ in range(60):
            time.sleep(2)
            logs = subprocess.run(["docker", "logs", name], capture_output=True)
            if (logs.stdout + logs.stderr).count(b"ready to accept connections") >= 2:
                break
        for f in sorted((REPO / "db" / "pub").glob("migrate_pub_*.sql")):
            record = (f"\nINSERT INTO metadata.schema_migrations(version, filename, sha256) "
                      f"VALUES ('{apply_pub.version_of(f)}', '{f.name}', '{apply_pub.sha256(f)}');\n")
            p = subprocess.run(["docker", "exec", "-i", name, "psql", "-U", "postgres", "-d", "pgdt_pub", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-1"],
                               input=f.read_bytes() + record.encode("utf-8"), capture_output=True, timeout=300)
            assert p.returncode == 0, (f.name, p.stderr[-300:])
        seed = """
          INSERT INTO metadata.access_log (at, audience, method, path, status, subject) VALUES
            (now() - interval '400 days', 'authenticated', 'GET', '/old', 200, 'quiet'),
            (now() - interval '5 days', 'authenticated', 'GET', '/new', 200, 'active');
        """
        rc, _, err = _psql(name, seed)
        assert rc == 0, err[-300:]
        session = DockerSession(name)
        assert r.run(session) == (1, 1)
        assert r.run(session) == (0, 0)                                                                # a second run touches nothing
        rc, out, _ = _psql(name, "SELECT string_agg(path, ',' ORDER BY at) FROM metadata.access_log")
        assert out == "/new"
        for sql in ("SELECT 1 FROM scenario.scenario_run", "UPDATE scenario.scenario_run SET subject = 'x'", "DELETE FROM scenario.scenario_run",
                    "SELECT subject FROM metadata.access_log",
                    "INSERT INTO metadata.access_log (at, audience, method, path, status) VALUES (now(), 'public', 'GET', '/', 200)"):
            rc, _, err = _psql(name, sql, user=r.ROLE)
            assert rc != 0 and "permission denied" in err, sql
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=120)
