"""dt/publish/retention.py, the DAG pgdt_record_retention and migrate_pub_202612242100 (#1974): record retention of the publication database.

On fixtures, through a fake dt/db session that keeps the two tables in memory and answers the task's statements: the batching, the cutoff, the
order of the two steps, idempotence, the redaction of a run's spec and its re-keyed hash, the periods read from the tables' meta, and the
refusal of another role. The DAG's task, its environment and its failure without the host setting. Then, with Docker and the pgdt-postgis-h3
image, the same task as pub_retention on a throwaway pgdt_pub with every pub migration applied: old and new rows seeded, what remains asserted.
"""

import copy
import datetime
import json
import pathlib
import re
import subprocess
import sys
import time

import pytest
import yaml

from dt.db import client
from dt.publish import retention as r
from pddt_scenarios.spec import document_hash

REPO = pathlib.Path(__file__).resolve().parents[2]
NOW = datetime.datetime(2026, 12, 24, 19, 20, tzinfo=datetime.UTC)
CUTOFF = NOW - datetime.timedelta(days=365)
OLD, NEW = CUTOFF - datetime.timedelta(seconds=1), CUTOFF + datetime.timedelta(seconds=1)


def _spec(note="call me on 090-0000-0000"):
    return {"base_case": {"model": "pgdt-engine", "alias": "champion", "weather_year": 2024}, "modifications": [],
            "parameters": {"note": note, "label": "ours", "horizon": 3, "share": 0.25, "strict": True}}


class FakeDb:
    """dt/db's text(), over two in-memory tables, for exactly the statements retention.py sends."""

    def __init__(self, user=r.ROLE, now=NOW):
        self.user, self.now, self.runs, self.log, self.calls = user, now, [], [], []

    def run(self, n, subject, created, **kw):
        spec = kw.pop("spec", _spec())
        self.runs.append({"run_id": f"00000000-0000-0000-0000-{n:012d}", "subject": subject, "created_at": created, "spec_json": spec,
                          "spec_hash": document_hash(spec), "display_name": kw.pop("display_name", "my study"), "anonymised_at": None})

    def request(self, n, subject, at):
        self.log.append({"entry_id": n, "subject": subject, "at": at})

    def _quiet(self, row, cutoff):
        return (row["created_at"] < cutoff and row["anonymised_at"] is None
                and not any(e["subject"] == row["subject"] and e["at"] >= cutoff for e in self.log))

    def text(self, sql, options=None, *, params=None):
        self.calls.append((sql, params))
        p = params or {}
        cutoff = datetime.datetime.fromisoformat(p["cutoff"]) if "cutoff" in p else None
        if sql == r.WHOAMI:
            return self.user
        if sql == r.NOW:
            return self.now.isoformat(timespec="microseconds")
        if sql == r.PICK:
            picked = sorted((x for x in self.runs if self._quiet(x, cutoff)), key=lambda x: x["run_id"])[: p["limit"]]
            return json.dumps([{"run_id": x["run_id"], "spec": x["spec_json"]} for x in picked])
        if sql == r.ANONYMISE:
            n = 0
            for v in json.loads(p["batch"]):
                for x in self.runs:
                    if x["run_id"] == v["run_id"] and self._quiet(x, cutoff):
                        x.update(subject=p["anonymised"], display_name=None, spec_json=v["spec_json"], spec_hash=v["spec_hash"], anonymised_at=self.now)
                        n += 1
            return f"UPDATE {n}"
        if sql == r.DELETE:
            gone = sorted((e for e in self.log if e["at"] < cutoff), key=lambda e: e["at"])[: p["limit"]]
            self.log = [e for e in self.log if e not in gone]
            return f"DELETE {len(gone)}"
        raise AssertionError(f"retention sent a statement the fake does not know: {sql[:80]}")

    def kinds(self):
        names = {r.WHOAMI: "whoami", r.NOW: "now", r.PICK: "pick", r.ANONYMISE: "anonymise", r.DELETE: "delete"}
        return [names[sql] for sql, _ in self.calls]


def test_both_steps_run_in_batches_that_end_at_the_first_empty_one_anonymise_first(capsys):
    db = FakeDb()
    for n in range(12):
        db.run(n, f"member-{n}", OLD)
    for n in range(23):
        db.request(n, "gone", OLD)
    assert r.run(db, limit=5) == {r.RUNS: (12, 3), r.LOG: (23, 5)}
    kinds = db.kinds()
    assert kinds[:2] == ["whoami", "now"]                                                                # who, then the one now()
    assert kinds[2:] == ["pick", "anonymise"] * 3 + ["pick"] + ["delete"] * 6                           # anonymise, then delete; each loop's last batch is empty
    assert all(len(json.loads(p["batch"])) <= 5 for sql, p in db.calls if sql == r.ANONYMISE)
    assert all(p["limit"] == 5 for sql, p in db.calls if sql in (r.PICK, r.DELETE))
    assert r.BATCH == 5000
    err = capsys.readouterr().err.splitlines()
    assert err == [f"retention store=scenario.scenario_run rule=last_request cutoff={CUTOFF.isoformat()} rows=12 batches=3",
                   f"retention store=metadata.access_log rule=age cutoff={CUTOFF.isoformat()} rows=23 batches=5"]


def test_the_cutoff_is_the_databases_now_less_each_period_and_a_member_seen_since_keeps_their_runs():
    db = FakeDb()
    db.run(1, "quiet", OLD)
    db.run(2, "quiet", NEW)                                                    # a run younger than the period stays as it is
    db.run(3, "active", OLD)
    db.request(1, "active", CUTOFF)                                            # a request at the cutoff counts: their old run stays
    db.request(2, "quiet", OLD)
    r.run(db)
    by = {x["run_id"][-1]: x for x in db.runs}
    assert by["1"]["subject"] == r.ANONYMISED and by["2"]["subject"] == "quiet" and by["3"]["subject"] == "active"
    assert [e["entry_id"] for e in db.log] == [1]                              # the row before the cutoff is deleted, the one at it is kept
    assert {p["cutoff"] for _, p in db.calls if p and "cutoff" in p} == {CUTOFF.isoformat()}


def test_anonymising_removes_the_members_text_and_re_keys_the_hash_over_the_redacted_spec():
    db = FakeDb()
    db.run(1, "quiet", OLD)
    before = copy.deepcopy(db.runs[0])
    r.run(db)
    after = db.runs[0]
    params = after["spec_json"]["parameters"]
    assert not [v for v in params.values() if isinstance(v, str)]                                   # no string parameter value remains
    assert params == {"note": None, "label": None, "horizon": 3, "share": 0.25, "strict": True}       # the numbers and the flag stay
    assert after["spec_hash"] == document_hash(after["spec_json"]) != before["spec_hash"]
    assert {k: after["spec_json"][k] for k in ("base_case", "modifications")} == {k: before["spec_json"][k] for k in ("base_case", "modifications")}
    assert after["subject"] == "anonymised" and after["display_name"] is None and after["anonymised_at"] == NOW
    assert after["run_id"] == before["run_id"] and after["created_at"] == before["created_at"]       # the run and what keys its results stay
    assert r.redact({"base_case": {}}) == {"base_case": {}}


def test_a_second_run_touches_nothing(capsys):
    db = FakeDb()
    db.run(1, "quiet", OLD)
    db.request(1, "gone", OLD)
    assert r.run(db) == {r.RUNS: (1, 1), r.LOG: (1, 1)}
    capsys.readouterr()
    assert r.run(db) == {r.RUNS: (0, 0), r.LOG: (0, 0)}
    assert all(line.endswith("rows=0 batches=0") for line in capsys.readouterr().err.splitlines())


@pytest.mark.parametrize("user", ["pub_scenario_runner", "pub_log_w", "postgres", "pgdt_platform"])
def test_a_session_that_is_not_pub_retention_is_refused_before_anything_is_read(user):
    db = FakeDb(user=user)
    db.run(1, "quiet", OLD)
    with pytest.raises(SystemExit, match=f"the session is '{user}', not pub_retention"):
        r.main(db=db)
    assert db.kinds() == ["whoami"] and db.runs[0]["subject"] == "quiet"


def test_main_runs_the_task_and_exits_0():
    db = FakeDb()
    assert r.main([], db=db) == 0 and db.kinds()[-1] == "delete"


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


def test_each_period_is_read_from_its_tables_meta_and_a_meta_that_does_not_name_this_task_is_refused(tmp_path):
    assert r.periods() == {r.RUNS: 365, r.LOG: 365}
    path = _metadata(tmp_path, **{r.RUNS: {"period_days": 30}})
    db = FakeDb()
    db.run(1, "quiet", NOW - datetime.timedelta(days=31))
    r.run(db, path=path)
    assert db.runs[0]["subject"] == r.ANONYMISED                                # 31 days old is past a 30-day period: the meta decides, not the code
    for change, match in (({r.LOG: {"enforced_by": None}}, "does not name"), ({r.RUNS: {"rule": "age"}}, "does not name"),
                          ({r.LOG: {"period_days": 0}}, "positive whole number"), ({r.LOG: {"period_days": True}}, "positive whole number"),
                          ({r.LOG: {"period_days": 30}}, "less than")):
        with pytest.raises(ValueError, match=match):
            r.periods(_metadata(tmp_path, **change))
    assert "365" not in pathlib.Path(r.__file__).read_text(encoding="utf-8")       # no period is typed in the code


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
        "CONNECT ON DATABASE pgdt_pub TO pub_retention", "USAGE ON SCHEMA metadata, scenario TO pub_retention",
        "SELECT (entry_id, at, subject), DELETE ON metadata.access_log TO pub_retention",
        "SELECT (run_id, subject, created_at, spec_json, anonymised_at) ON scenario.scenario_run TO pub_retention",
        "UPDATE (subject, display_name, spec_json, spec_hash, anonymised_at) ON scenario.scenario_run TO pub_retention"]
    assert "CREATE INDEX access_log_subject_at ON metadata.access_log (subject, at);" in FLAT
    assert FLAT.index("SET LOCAL lock_timeout") < FLAT.index("CREATE INDEX")
    assert "FOR SELECT TO pub_retention USING (true);" in FLAT and "FOR UPDATE TO pub_retention USING (true);" in FLAT
    assert "ADD COLUMN anonymised_at timestamptz;" in FLAT and "pub_log_w" not in FLAT.split("RESET ROLE;")[0]   # pub_log_w's grants untouched
    grants = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_retention"]
    assert grants["update"] == {r.RUNS: ["subject", "display_name", "spec_json", "spec_hash", "anonymised_at"]} and grants["delete"] == [r.LOG]
    for statement, columns in ((r.PICK, ("run_id", "spec_json", "created_at", "anonymised_at", "subject")), (r.DELETE, ("entry_id", "at"))):
        assert all(c in statement for c in columns)
    assert "DELETE FROM scenario" not in " ".join((r.PICK, r.ANONYMISE, r.DELETE))                    # never a run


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
def test_on_a_real_pgdt_pub_retention_anonymises_the_quiet_members_old_runs_and_deletes_the_old_log_rows():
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
        spec = json.dumps(_spec())
        seed = f"""
          INSERT INTO scenario.scenario_run (run_id, spec_hash, spec_json, organisation, subject, stations, modifications, created_at, display_name) VALUES
            ('00000000-0000-0000-0000-000000000001', '{document_hash(_spec())}', '{spec}', 'org', 'quiet', 0, 0, now() - interval '400 days', 'mine'),
            ('00000000-0000-0000-0000-000000000002', '{document_hash(_spec())}', '{spec}', 'org', 'quiet', 0, 0, now() - interval '10 days', 'new'),
            ('00000000-0000-0000-0000-000000000003', '{document_hash(_spec())}', '{spec}', 'org', 'active', 0, 0, now() - interval '400 days', 'kept');
          INSERT INTO metadata.access_log (at, audience, method, path, status, subject) VALUES
            (now() - interval '400 days', 'authenticated', 'GET', '/old', 200, 'quiet'),
            (now() - interval '5 days', 'authenticated', 'GET', '/new', 200, 'active');
        """
        rc, _, err = _psql(name, seed)
        assert rc == 0, err[-300:]
        session = DockerSession(name)
        assert r.run(session) == {r.RUNS: (1, 1), r.LOG: (1, 1)}
        assert r.run(session) == {r.RUNS: (0, 0), r.LOG: (0, 0)}                                     # a second run touches nothing
        rc, out, err = _psql(name, "SELECT run_id::text, subject, coalesce(display_name, '-'), anonymised_at IS NOT NULL, spec_hash, spec_json::text "
                                   "FROM scenario.scenario_run ORDER BY run_id")
        assert rc == 0, err[-300:]
        rows = [line.split("|", 5) for line in out.splitlines()]
        assert [(x[1], x[2], x[3]) for x in rows] == [("anonymised", "-", "t"), ("quiet", "new", "f"), ("active", "kept", "f")]
        redacted = json.loads(rows[0][5])
        assert not [v for v in redacted["parameters"].values() if isinstance(v, str)] and rows[0][4] == document_hash(redacted)
        assert rows[1][4] == rows[2][4] == document_hash(_spec())
        rc, out, _ = _psql(name, "SELECT string_agg(path, ',' ORDER BY at) FROM metadata.access_log")
        assert out == "/new"
        rc, _, err = _psql(name, "DELETE FROM scenario.scenario_run", user=r.ROLE)                    # never a run: the role cannot
        assert rc != 0 and "permission denied" in err
        rc, _, err = _psql(name, "INSERT INTO metadata.access_log (at, audience, method, path, status) VALUES (now(), 'public', 'GET', '/', 200)", user=r.ROLE)
        assert rc != 0 and "permission denied" in err
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=120)
