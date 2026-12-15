"""The loader of pub.station.primary_kv (db/pub/load_station_primary_kv.py): what it refuses, what it checks before it writes, what the dry run and the apply send.

The SQL itself is run on a real throwaway Postgres by PGDT_state/platform/loader_rehearse.py; here the database is a recorder, so the guards are the subject.
"""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_station_primary_kv as loader  # noqa: E402

from dt.db import bind  # noqa: E402

KEYS = ["A/1", "A/2", "A/3", "B/1"]
LINES = [{"key": "A/1", "pri_kv": "66kV"}, {"key": "A/2", "pri_kv": "110kV/66kV"}, {"key": "A/3", "pri_kv": "\u4e0d\u660e"}, {"key": "B/1", "pri_kv": "22kV"}]
EXPECTED = {"A/1": 66, "A/2": None, "A/3": None, "B/1": 22}


class Recorder:
    """Stands in for apply_pub.psql: answers the key query and the script runs the way the database would, and records everything sent."""

    def __init__(self, keys=KEYS, committed=None, left="0"):
        self.keys, self.sent, self.committed, self.left = list(keys), [], committed, left
        self.stored = None                                    # {key: int or None} as the last committed script's COPY block gave it: what the table holds after the commit

    @staticmethod
    def block_values(text):
        """The values the script's COPY block sends, parsed back: a fault on the send side (a dropped row, a wrong number, a token other than the whole value) shows here."""
        start = "COPY kv_in (station_key, primary_kv) FROM STDIN;" + chr(10)
        body = text.split(start, 1)[1].split(chr(92) + "." + chr(10), 1)[0]
        out = {}
        for line in body.split(chr(10)):
            if line:
                key, value = line.split(chr(9))
                out[key] = None if value == chr(92) + "N" else int(value)
        return out

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        self.sent.append((name, sql, data))
        if sql is not None and "primary_kv IS NOT NULL" in sql:
            return self.left + "\n"
        if sql is not None and sql.startswith("SELECT station_key FROM pub.station"):
            return "\n".join(self.keys) + "\n"
        if sql is not None and sql.startswith("SELECT station_key || chr(9)"):
            table = (self.stored if self.stored is not None else EXPECTED) if self.committed is None else self.committed
            return "".join(f"{k}\t{'NULL' if v is None else v}\n" for k, v in table.items())
        if data is not None and b"COPY kv_in" in data:
            values = self.block_values(data.decode("utf-8"))
            if data.decode("utf-8").rstrip().endswith("COMMIT;"):
                self.stored = values
            return "BEGIN\nSET\nCOPY 4\nUPDATE 4\n" + "".join(f"readback\t{k}\t{'NULL' if v is None else v}\n" for k, v in sorted(values.items())) + "ROLLBACK\n"
        return ""

    def writes(self):
        return [d for _, _, d in self.sent if d is not None]


@pytest.fixture
def input_file(tmp_path):
    path = tmp_path / "in.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in LINES) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def pub(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    rec = Recorder()
    monkeypatch.setattr(apply_pub, "psql", rec)
    return rec


def test_the_dry_run_rehearses_inside_a_transaction_that_rolls_back_and_commits_nothing(pub, input_file, capsys):
    assert loader.main(["--run-id", "r1", "--input", str(input_file)]) == 0
    (script,) = pub.writes()
    text = script.decode("utf-8")
    assert text.rstrip().endswith("ROLLBACK;") and not text.rstrip().endswith("COMMIT;") and chr(10) + "COMMIT;" not in text
    assert "dry run: nothing was written" in capsys.readouterr().out


def test_the_apply_commits_reads_the_committed_table_back_and_reports_the_null_count(pub, input_file, capsys, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"]) == 0
    scripts = [d.decode("utf-8") for d in pub.writes()]
    assert len(scripts) == 2 and scripts[0].rstrip().endswith("ROLLBACK;") and scripts[1].rstrip().endswith("COMMIT;")        # rehearsal first, then the commit
    assert "'station_primary_kv_nulls', '2'" in scripts[1] and "station_primary_kv_source', 'canonical.haihen_roster.pri_kv'" in scripts[1]
    assert "station_primary_kv_nulls = 2" in capsys.readouterr().out


def test_a_compound_and_a_non_value_are_null_and_never_the_first_token(pub, input_file):
    loader.main(["--run-id", "r1", "--input", str(input_file)])
    block = pub.writes()[0].decode("utf-8").split("COPY kv_in (station_key, primary_kv) FROM STDIN;\n")[1].split("\\.\n")[0]
    assert block == "A/1\t66\nA/2\t\\N\nA/3\t\\N\nB/1\t22\n"


def test_writing_modes_are_refused_without_the_opt_in_before_the_container_is_reached(monkeypatch, input_file):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(["--run-id", "r1", "--input", str(input_file), mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "0")
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])


@pytest.mark.parametrize("name", ["pgdt-db", "frozen_baseline", "something_else"])
def test_it_never_reaches_the_development_database_or_any_container_not_named_pgdt_pub(monkeypatch, input_file, name):
    monkeypatch.setenv("DT_PUB_CONTAINER", name)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    with pytest.raises(SystemExit, match="refusing container"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])


@pytest.mark.parametrize("run_id", ["", "r1'; DROP TABLE pub.station; --", "r 1", "a" * 65, "r1\n"])
def test_a_run_id_outside_the_strict_pattern_is_refused_before_anything_else(pub, input_file, run_id):
    with pytest.raises(SystemExit, match="refusing run id"):
        loader.main(["--run-id", run_id, "--input", str(input_file)])
    assert not pub.sent


def test_a_station_without_an_input_line_or_a_line_for_a_station_that_is_not_there_stops_it_before_any_write(monkeypatch, input_file, tmp_path):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    rec = Recorder(keys=KEYS + ["C/9"])                                                    # the table has a station the input does not
    monkeypatch.setattr(apply_pub, "psql", rec)
    with pytest.raises(SystemExit, match="no primary_kv entry"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])
    rec2 = Recorder(keys=KEYS[:3])                                                         # the input has a station the table does not
    monkeypatch.setattr(apply_pub, "psql", rec2)
    with pytest.raises(SystemExit, match="not published"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])
    assert not rec.writes() and not rec2.writes()


def test_a_run_with_no_stations_yet_stops_and_says_the_station_table_comes_first(monkeypatch, input_file):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setattr(apply_pub, "psql", Recorder(keys=[]))
    with pytest.raises(SystemExit, match="no stations in pub.station"):
        loader.main(["--run-id", "r1", "--input", str(input_file)])


def test_a_rehearsal_that_reads_back_other_than_the_rule_stops_before_the_commit(monkeypatch, input_file):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    rec = Recorder()
    original = rec.__call__

    def tampered(name, sql=None, data=None, single_transaction=False, params=None):
        out = original(name, sql, data, single_transaction, params)
        return out.replace("readback\tA/2\tNULL", "readback\tA/2\t66")                        # the secondary-for-primary failure: a null that became a number
    monkeypatch.setattr(apply_pub, "psql", tampered)
    with pytest.raises(SystemExit, match="rehearsal read back"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])
    assert len(rec.writes()) == 1                                                          # only the rolled-back rehearsal was sent


def test_a_commit_whose_readback_differs_says_so_and_points_to_the_rollback(monkeypatch, input_file):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Recorder(committed={**EXPECTED, "A/1": 6}))
    with pytest.raises(SystemExit, match="COMMITTED, but the committed table differs.*--rollback"):
        loader.main(["--run-id", "r1", "--input", str(input_file), "--apply"])


def test_no_value_from_the_input_becomes_sql_text_and_a_key_the_copy_block_cannot_carry_is_refused(pub, tmp_path):
    for key in ("A\t1", "A\n1", "A\\1", ""):
        bad = tmp_path / "bad.jsonl"
        bad.write_text(json.dumps({"key": key, "pri_kv": "66kV"}) + "\n", encoding="utf-8")
        with pytest.raises(SystemExit, match="COPY block"):
            loader.read_input(bad)
    hostile = tmp_path / "hostile.jsonl"
    hostile.write_text(json.dumps({"key": "A/1'; DROP TABLE pub.station; --", "pri_kv": "66kV'); DELETE"}) + "\n", encoding="utf-8")
    values = {k: __import__("dt.publish.station_search", fromlist=["x"]).parse_primary_kv(t) for k, t in loader.read_input(hostile).items()}
    assert values == {"A/1'; DROP TABLE pub.station; --": None}
    script = loader.update_script("r1", values, commit=False)
    statements = script.split("\\.\n")[1]                                                  # everything after the COPY block
    assert "DROP" not in statements and "DELETE" not in statements                         # a key lives only inside the COPY block


def test_malformed_and_repeated_input_lines_are_refused(tmp_path):
    for body, message in (("not json\n", "not a"), (json.dumps({"key": "A/1"}) + "\n", "not a"), (json.dumps({"key": "A/1", "pri_kv": 66}) + "\n", "text or null"),
                          (json.dumps({"key": "A/1", "pri_kv": None}) + "\n" + json.dumps({"key": "A/1", "pri_kv": "66kV"}) + "\n", "twice")):
        path = tmp_path / "x.jsonl"
        path.write_text(body, encoding="utf-8")
        with pytest.raises(SystemExit, match=message):
            loader.read_input(path)


def test_the_rollback_sets_the_run_back_to_null_and_removes_its_two_definitions_in_one_transaction(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    rec = Recorder()
    monkeypatch.setattr(apply_pub, "psql", rec)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = [d.decode("utf-8") for d in rec.writes()]
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;")
    assert "SET primary_kv = NULL WHERE run_id = 'r1'" in script and "station_primary_kv_nulls" in script and "station_primary_kv_source" in script


def test_the_rollback_reads_back_and_stops_if_any_station_still_holds_a_voltage(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Recorder(left="3"))
    with pytest.raises(SystemExit, match="3 stations of run r1 still hold a primary voltage"):
        loader.main(["--run-id", "r1", "--rollback"])


def test_the_input_query_is_read_only_and_never_reads_the_register_voltage():
    sql = (REPO / "db" / "pub" / "station_primary_kv_input.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert code.lstrip().startswith("BEGIN READ ONLY;") and code.rstrip().endswith("ROLLBACK;")
    assert "voltage_kv" not in code and "pri_kv" in code and "haihen_roster" in code
    assert 'ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"' in code          # where the bridge is one-to-many the choice cannot depend on row order (Reviewer, Zetrach-Solution/power-grid-dt-history#823)
    assert not any(word in code.upper() for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "GRANT "))
