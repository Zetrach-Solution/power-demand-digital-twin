"""The rank loader (db/pub/load_station_rank.py) around the rule of dt/publish/station_rank.py (tested in test_rank_findings.py).
The SQL, including the check inside the database, is run on a real Postgres by PGDT_state/platform/rank_rehearse.py; here the database is a recorder whose read-back echoes what
was sent: an error in what the loader sends shows in the read-back, and a canned answer cannot hide it.

What each check is compared with, and the mutant that makes it fail:
  the bytes sent        the ranks worked out by hand from the fixture (a ramp 1 MW apart: no ties)      reversed bytes in the COPY block; a rank off by one
  every area            an area with one member station has member rows too                              an area left out of a table
  the sets              the flags the roster holds                                                       the strict set ranked among the member set
  the direct count      a count made without the rule's sort                                             an ordinal rank instead of the competition rank
  the read-back         the md5 of the bytes the rule gives from the files                               a stored rank that differs by one bit, or is missing
"""
import hashlib
import pathlib
import re
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import load_station_rank as loader  # noqa: E402
from test_station_series import NOTES, export  # noqa: E402,F401  (the fake export fixture)

from dt.db import bind  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_rank  # noqa: E402

HOURS = he.HOURS
# key: (utility, member, strict). TEPCO/t1 is the held-back station: in the member set, not in the strict set. KANSAI has one member station.
FLAGS = {"TEPCO/t1": ("TEPCO", 1, 0), "TEPCO/t2": ("TEPCO", 1, 1), "KANSAI/k1": ("KANSAI", 1, 1), "KANSAI/k2": ("KANSAI", 0, 0), "KANSAI/k3": ("KANSAI", 0, 0)}


def ranks_of(value):
    return np.full(HOURS, value, dtype="<u2").tobytes()


class Db:
    def __init__(self, build=True, flags=None, series=None, stray=None, counts=None, tamper=None, after_commit_only=False, loaded_off=0):
        self.loaded_off = loaded_off
        self.build, self.tamper, self.after_commit_only = build, tamper or {}, after_commit_only
        self.flags = dict(FLAGS if flags is None else flags)
        self.series = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] if series is None else list(series)
        self.stray, self.counts, self.scripts = stray or {}, counts or {}, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            text = data.decode("utf-8")
            self.scripts.append(text)
            table = re.search(r"INSERT INTO (\S+)", text)
            if table is None:
                return ""
            body = text.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
            lines = [x for x in body.split("\n") if x]
            return "loaded\t" + str(len(lines) - self.loaded_off) + "\n" + self.stored(table.group(1), lines, committed=text.rstrip().endswith("COMMIT;"))
        if "FROM metadata.build_info" in sql:
            return "1\n" if self.build else "0\n"
        if "rank_eligible_strict::int" in sql:
            return "".join(f"{k}\t{u}\t{m}\t{s}\n" for k, (u, m, s) in self.flags.items())
        if "SELECT station_key FROM pub.station_series" in sql:
            return "\n".join(self.series) + "\n"
        for table in ("pub_internal.station_rank_strict", "pub.station_rank"):
            if f"SELECT station_key FROM {table} " in sql:
                return "\n".join(self.stray.get(table, [])) + "\n"
            if f"count(*) FROM {table} " in sql:
                return f"{self.counts.get(table, self.expected_count(table))}\n"
        raise AssertionError(sql)

    @staticmethod
    def expected_count(table):
        return 3 if table == "pub.station_rank" else 2

    def stored(self, table, lines, committed):
        """What the table would hold: exactly the rows of the COPY block that was sent, as md5 and length of the bytes, then a tamper if the test asks for one."""
        out = ""
        for line in lines:
            key, field, _ = line.split("\t")
            data = bytes.fromhex(field[3:])                                             # the doubled backslash of the COPY text and the x
            digest, length = hashlib.md5(data).hexdigest(), str(len(data))
            if committed or not self.after_commit_only:
                digest = self.tamper.get((table, key), digest)
            out += "\t".join(("stored", key, digest, length)) + "\n"
        return out


def copied(script):
    """{key: bytes} of the COPY block of a script."""
    body = script.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return {line.split("\t")[0]: bytes.fromhex(line.split("\t")[1][3:]) for line in body.split("\n") if line}


def test_the_ranks_sent_are_the_ones_worked_out_by_hand_and_the_sets_hold(export, monkeypatch):  # noqa: F811
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "1000"]) == 0
    member, strict = db.scripts
    assert "INSERT INTO pub.station_rank " in member and "INSERT INTO pub_internal.station_rank_strict " in strict
    # TEPCO: t1 is the lower series (rank 1), t2 the higher (rank 2); KANSAI has one member station and it has a member row too: alone in its area, rank 1
    assert copied(member) == {"KANSAI/k1": ranks_of(1), "TEPCO/t1": ranks_of(1), "TEPCO/t2": ranks_of(2)}
    # the strict set leaves out the held-back t1: t2 is alone in it and ranks 1; k1 is alone in KANSAI and ranks 1
    assert copied(strict) == {"KANSAI/k1": ranks_of(1), "TEPCO/t2": ranks_of(1)}
    assert member.rstrip().endswith("ROLLBACK;") and strict.rstrip().endswith("ROLLBACK;")


def test_the_dry_run_rehearses_the_first_and_last_chunk_of_each_table(export, monkeypatch, capsys):  # noqa: F811
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "1"]) == 0
    assert len(db.scripts) == 4 and all(s.rstrip().endswith("ROLLBACK;") for s in db.scripts)             # the first and the last chunk of each table
    out = capsys.readouterr().out
    assert "member rows 3, strict rows 2" in out and "TEPCO: member 2, strict 1" in out and "KANSAI: member 1, strict 1" in out
    assert "dry run: nothing was written" in out


def test_the_apply_commits_each_chunk_with_the_check_inside_the_database_and_counts_the_rows(export, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "1", "--apply"]) == 0
    committed = [s for s in db.scripts if s.rstrip().endswith("COMMIT;")]
    assert len(committed) == 5 and all("md5(t.rank) <> i.md5" in s and "RAISE EXCEPTION" in s for s in committed)
    assert "committed 3 member rows and 2 strict rows" in capsys.readouterr().out
    monkeypatch.setattr(apply_pub, "psql", Db(counts={"pub_internal.station_rank_strict": 1}))
    with pytest.raises(SystemExit, match="COMMITTED, but pub_internal.station_rank_strict holds 1 rows for 2"):
        loader.main(export + ["--chunk", "1", "--apply"])


@pytest.mark.parametrize("kwargs, message", [
    ({"build": False}, "metadata.build_info"), ({"flags": {"TEPCO/t1": ("TEPCO", 1, 0)}}, "load the roster first"), ({"series": ["TEPCO/t1"]}, "load the series first"),
    ({"stray": {"pub.station_rank": ["Z/9"]}}, "pub.station_rank already holds 1 stations"), ({"stray": {"pub_internal.station_rank_strict": ["Z/9"]}}, "station_rank_strict already holds 1"),
    ({"flags": {**FLAGS, "KANSAI/k2": ("KANSAI", 0, 1)}}, "strict set but not in the member set"),
    ({"flags": {**FLAGS, "KANSAI/k3": ("KANSAI", 1, 0)}}, "the export has no series for it")])
def test_a_missing_record_a_wrong_set_or_a_stray_station_stops_before_any_write(export, monkeypatch, kwargs, message):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--apply"])
    assert not db.scripts


def test_a_rank_rule_that_differs_from_a_direct_count_stops_before_any_write(export, monkeypatch):  # noqa: F811
    real = station_rank.competition_ranks
    monkeypatch.setattr(station_rank, "competition_ranks", lambda values: (real(values) + 1).astype("<u2"))                  # every rank one too high
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="differ from a direct count"):
        loader.main(export)
    assert not db.scripts


def test_the_direct_count_tells_a_competition_rank_from_an_ordinal_one():
    def station(key, values):
        return {"key": key, "area": "A", "member": True, "strict": True, "net": np.asarray(values, dtype="<f2").tobytes()}
    flat = [-3.0] * HOURS
    stations = [station("A/1", flat), station("A/2", flat), station("A/3", [0.0] * HOURS)]
    member, strict, _ = station_rank.plan(stations)
    assert loader.reference_problems(stations, member, strict) == []
    assert np.frombuffer(member["A/3"], dtype="<u2")[0] == 3 and np.frombuffer(member["A/1"], dtype="<u2")[0] == 1 == np.frombuffer(member["A/2"], dtype="<u2")[0]        # ties share a rank
    ordinal = {"A/1": ranks_of(1), "A/2": ranks_of(2), "A/3": ranks_of(3)}                                                       # a tie broken by key
    assert loader.reference_problems(stations, ordinal, {}) and "member A/2 hour 0: rank 2, direct count 1" in loader.reference_problems(stations, ordinal, {})[0]
    assert loader.reference_problems(stations, {**member, "A/3": ranks_of(2)}, strict)                                           # a rank that skipped wrongly


def test_a_swap_in_what_is_sent_stops_the_rehearsal(export, monkeypatch):  # noqa: F811
    # the fixture's ranks are constant over the hours, so reversing the bytes would change nothing: flip one bit of the first byte instead
    monkeypatch.setattr(loader, "hex_field", lambda data: chr(92) * 2 + "x" + (bytes([data[0] ^ 1]) + data[1:]).hex())
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="rehearsal of pub.station_rank read back something other than the rule's bytes"):
        loader.main(export + ["--chunk", "1000"])


def test_a_stored_rank_that_differs_stops_the_rehearsal_and_after_a_commit_names_the_chunks(export, monkeypatch):  # noqa: F811
    wrong = {("pub.station_rank", "TEPCO/t2"): hashlib.md5(ranks_of(3)).hexdigest()}
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=wrong))
    with pytest.raises(SystemExit, match="rehearsal of pub.station_rank read back something other than the rule's bytes for 1 stations, first 'TEPCO/t2'"):
        loader.main(export + ["--chunk", "1000"])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=wrong, after_commit_only=True))
    with pytest.raises(SystemExit, match="(?s)pub.station_rank chunk 1 COMMITTED.*--rollback"):
        loader.main(export + ["--chunk", "1000", "--apply"])


def test_a_row_missing_from_the_read_back_or_a_wrong_length_is_caught():
    rows = [("A/1", ranks_of(1)), ("A/2", ranks_of(2))]
    tab = chr(9)

    def lines(edit=None):
        return "".join(tab.join(("stored", k, hashlib.md5(r).hexdigest(), str(len(r)))) + chr(10) for k, r in rows if edit is None or edit(k))
    assert loader.mismatches(rows, lines()) == []
    assert loader.mismatches(rows, lines(lambda k: k != "A/2")) == ["A/2"]
    assert loader.mismatches(rows, lines().replace(str(HOURS * 2), "17518")) == ["A/1", "A/2"]


def test_tier_notes_other_than_the_exports_are_refused_and_the_guards_hold(export, tmp_path, monkeypatch):  # noqa: F811
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    with pytest.raises(SystemExit, match="sha256 differs"):
        loader.main(export[:4] + ["--tier-notes", str(other)])
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(export + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(export + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --"):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + export[2:])
    for chunk in ("0", "1001"):
        with pytest.raises(SystemExit, match="--chunk"):
            loader.main(export + ["--chunk", chunk])


def test_the_rollback_removes_the_runs_ranks_from_both_tables(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert script.startswith("BEGIN;") and "DELETE FROM pub.station_rank WHERE run_id = 'r1'" in script and "DELETE FROM pub_internal.station_rank_strict WHERE run_id = 'r1'" in script
    assert script.rstrip().endswith("COMMIT;")


def test_the_value_ranked_is_the_net_flow_and_not_the_gross_or_the_pv(export, monkeypatch):  # noqa: F811
    real = loader.station_series.plan

    def swapped(notes, files, fetch):
        rows = real(notes, files, fetch)
        for r in rows:                                                     # gross and pv in the opposite order of net: t1 lowest net, highest of the others
            r["gross"] = r["pv"] = np.asarray(-np.frombuffer(r["net"], dtype="<f2"), dtype="<f2").tobytes()
        return rows
    monkeypatch.setattr(loader.station_series, "plan", swapped)
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    loader.main(export + ["--chunk", "1000"])
    assert copied(db.scripts[0]) == {"KANSAI/k1": ranks_of(1), "TEPCO/t1": ranks_of(1), "TEPCO/t2": ranks_of(2)}


def test_a_chunk_that_reports_fewer_rows_loaded_than_were_sent_stops(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(apply_pub, "psql", Db(loaded_off=1))
    with pytest.raises(SystemExit, match="did not report its rows loaded"):
        loader.main(export + ["--chunk", "1000"])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    with pytest.raises(SystemExit, match="did not report its rows loaded"):
        loader.main(export + ["--chunk", "1000", "--apply"])
