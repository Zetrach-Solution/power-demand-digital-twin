"""The findings loader (db/pub/load_findings.py) around the rules of dt/publish/findings.py (tested in test_rank_findings.py).
The SQL, including the check inside the database, is run on a real Postgres by PGDT_state/platform/findings_rehearse.py; here the database is a recorder whose read-back echoes the COPY
block that was sent, so a fault in what the loader sends shows in the read-back.

What each check is compared with, and the mutant that makes it fail:
  the bodies built      the bodies worked out by hand from the fixture (series 1 MW apart, all positive: the lowest hour is hour 0)   a wrong hour, a set mixed up
  strict-only keys      MEMBER_HIDDEN and the strict-only key, in any depth of a member body                                      `reason` put into the member body
  the read-back         the bodies the rule gives, parsed (json.dumps of the body, not the sent text)                              as_json changed to alter a field; a stored body that differs
"""
import hashlib
import json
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
import load_findings as loader  # noqa: E402
from test_station_series import NOTES, block, export  # noqa: E402,F401  (the fake export fixture)

from dt.api import disclose  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.publish import findings  # noqa: E402

# key: (utility, capacity MW, member, strict). The fixture's series are ramps 1 MW apart: t1 lowest, then t2, then k1, so hour 0 has the lowest national sum and nobody is below zero.
ROSTER = {"TEPCO/t1": ("TEPCO", 30.0, 1, 0), "TEPCO/t2": ("TEPCO", 10.0, 1, 1), "KANSAI/k1": ("KANSAI", 25.0, 1, 1), "KANSAI/k2": ("KANSAI", 5.0, 0, 0), "KANSAI/k3": ("KANSAI", 5.0, 0, 0)}
DEFS = {"opening_finding_margin_pp": "2", "opening_finding_agreed": "1", "share_below_zero_rule_agreed": "1"}


def unescape(text):
    return text.replace("\\\\", "\x00").replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\x00", "\\")


class Db:
    def __init__(self, build=True, roster=None, series=None, defs=None, areas=("KANSAI", "TEPCO"), tamper=None, after_commit_only=False):
        self.build, self.areas, self.tamper, self.after_commit_only = build, list(areas), tamper or {}, after_commit_only
        self.roster = dict(ROSTER if roster is None else roster)
        self.series = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] if series is None else list(series)
        self.defs = dict(DEFS if defs is None else defs)
        self.scripts = []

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
            return f"loaded\t{len(lines)}\n" + self.stored(table.group(1), lines, committed=text.rstrip().endswith("COMMIT;"))
        if "FROM metadata.build_info" in sql:
            return "1\n" if self.build else "0\n"
        if "rank_eligible_strict::int" in sql:
            return "".join(f"{k}\t{u}\t{m}\t{s}\n" for k, (u, c, m, s) in self.roster.items())
        if "FROM metadata.build_definition" in sql:
            return "".join(f"{n}\t{v}\n" for n, v in self.defs.items())
        if "FROM pub.area" in sql:
            return "\n".join(self.areas) + "\n"
        if "SELECT station_key FROM pub.station_series" in sql:
            return "\n".join(self.series) + "\n"
        raise AssertionError(sql)

    def stored(self, table, lines, committed):
        """What the table would hold: the bodies of the COPY block that was sent, then a tamper if the test asks for one (jsonb text: parsed equal, not byte equal)."""
        out = ""
        for line in lines:
            key, field = line.split("\t", 1)
            body = unescape(field)
            if committed or not self.after_commit_only:
                body = self.tamper.get((table, key), lambda b: b)(body)
            out += f"stored\t{key}\t{body}\n"
        return out


def sent(script):
    """{key: parsed body} of the COPY block of a script."""
    body = script.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return {line.split("\t", 1)[0]: json.loads(unescape(line.split("\t", 1)[1])) for line in body.split("\n") if line}


def highest_hour(bases):
    """The first hour of the highest national sum of the fixture's ramps, worked out here from the files' float16 values (the ramps flatten at large values, so it is not hour 8759)."""
    total = sum(np.frombuffer(block(b)[:17520], dtype="<f2").astype(np.float64) for b in bases)
    return int(np.argmax(np.round(total, 3)))


def run(export, monkeypatch, *extra, **kwargs):  # noqa: F811  (export is the fixture imported above)
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    return db, loader.main(export + list(extra))


def test_the_bodies_sent_are_the_ones_worked_out_by_hand(export, monkeypatch):  # noqa: F811
    db, code = run(export, monkeypatch)
    assert code == 0
    member, internal = (sent(s) for s in db.scripts)
    assert set(member) == set(internal) == {"opening_finding", "peak_finder", "share_below_zero"}
    # member set: t1, t2, k1. The lowest national sum is hour 0 (6 MW); nobody is below zero, so both areas share 0 and both are listed, in the order of pub.area.
    # The lowest station in the listed areas at hour 0 is t1 (1 MW).
    assert member["opening_finding"] == {"hour": {"index": 0, "label_key": "opening.hourLabel"}, "areas": [{"area": "KANSAI", "share": 0.0}, {"area": "TEPCO", "share": 0.0}],
                                         "station": {"key": "TEPCO/t1", "net_mw": 1.0}, "rule_code": "lowest_total_net_flow", "station_rule": "lowest_in_listed_areas",
                                         "eligible": 3, "margin_pp": 2, "build_id": "r1", "agreed": True}
    # strict set: t2, k1. The lowest is t2 (2 MW), whatever its capacity: a small station is named like any other.
    assert internal["opening_finding"]["station"] == {"key": "TEPCO/t2", "net_mw": 2.0} and internal["opening_finding"]["eligible"] == 2
    assert member["peak_finder"]["lowest"] == {"hour": 0, "sum_mw": 6.0} and member["peak_finder"]["highest"]["hour"] == highest_hour((1.0, 2.0, 3.0)) and member["peak_finder"]["eligible"] == 3
    assert internal["peak_finder"]["lowest"] == {"hour": 0, "sum_mw": 5.0} and internal["peak_finder"]["eligible"] == 2
    share = member["share_below_zero"]
    assert set(share["areas"]) == {"KANSAI", "TEPCO"} and all(v == 0.0 for a in share["areas"].values() for v in a) and len(share["areas"]["TEPCO"]) == 8760
    assert share["eligible"] == 3 and share["left_out"] == 2 and share["rule_agreed"] is True and internal["share_below_zero"]["eligible"] == 2
    assert all(s.rstrip().endswith("ROLLBACK;") for s in db.scripts)


def test_a_member_body_never_carries_reason_or_a_strict_only_key():
    body = findings.opening_finding([{"key": "A/1", "area": "A", "values": [-1.0] * 8760}], ["A"], margin_pp=2, agreed=True, build_id="r1")
    assert "reason" not in body and "rule_code" in body and loader.leaks(body) == []
    assert not (set(body) & disclose.MEMBER_HIDDEN)
    for path in ({"nested": [{"tier": "T1"}]}, {"a": {"strict": 3}}, {"reason": "x"}, {"x": {"y": {"validationTier": "T1"}}}):
        assert loader.leaks(path), path


def test_a_strict_only_key_in_a_member_body_stops_before_any_write(export, monkeypatch):  # noqa: F811
    real = findings.opening_finding
    monkeypatch.setattr(loader.findings, "opening_finding", lambda *a, **k: {**real(*a, **k), "reason": "x"})              # a strict-only key in the member body
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="only the strict side may carry: body.opening_finding.reason"):
        loader.main(export)
    assert not db.scripts


@pytest.mark.parametrize("name, value, message", [("opening_finding_agreed", "yes", "must be 0 or 1"),
                                                  ("share_below_zero_rule_agreed", "2", "must be 0 or 1"), ("opening_finding_margin_pp", "x", "not a number")])
def test_a_definition_that_is_not_of_its_kind_stops(export, monkeypatch, name, value, message):  # noqa: F811
    db = Db(defs={**DEFS, name: value})
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(export)
    assert not db.scripts


@pytest.mark.parametrize("missing", list(DEFS))
def test_a_missing_definition_stops_and_names_it(export, monkeypatch, missing):  # noqa: F811
    db = Db(defs={k: v for k, v in DEFS.items() if k != missing})
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=f"records no .*{missing}"):
        loader.main(export)
    assert not db.scripts


@pytest.mark.parametrize("kwargs, message", [
    ({"build": False}, "metadata.build_info"), ({"roster": {"TEPCO/t1": ("TEPCO", 30.0, 1, 0)}}, "load the roster first"), ({"series": ["TEPCO/t1"]}, "load the series first"),
    ({"areas": ()}, "pub.area holds no area"), ({"areas": ("TEPCO",)}, "not among the register's areas"),
    ({"roster": {**ROSTER, "KANSAI/k2": ("KANSAI", 5.0, 0, 1)}}, "strict set but not in the member set"),
    ({"roster": {**ROSTER, "KANSAI/k3": ("KANSAI", 5.0, 1, 0)}}, "the export has no series for it")])
def test_a_missing_record_a_wrong_set_or_an_unknown_area_stops_before_any_write(export, monkeypatch, kwargs, message):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--apply"])
    assert not db.scripts


def test_the_apply_commits_both_tables_and_the_scripts_check_inside_the_database(export, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db, code = run(export, monkeypatch, "--apply")
    assert code == 0
    committed = [s for s in db.scripts if s.rstrip().endswith("COMMIT;")]
    assert len(committed) == 2 and all("t.body <> i.body" in s and "RAISE EXCEPTION" in s for s in committed)
    assert "INSERT INTO pub.finding " in committed[0] and "INSERT INTO pub_internal.finding " in committed[1]
    out = capsys.readouterr().out
    assert "member set 3 stations, strict set 2" in out and "pub.finding: 3 findings committed" in out


def tamper_hour(body):
    parsed = json.loads(body)
    parsed["hour"] = {"index": 5, "label_key": "opening.hourLabel"}
    return json.dumps(parsed)


def test_a_stored_body_that_differs_stops_the_rehearsal_and_after_a_commit_names_the_tables(export, monkeypatch):  # noqa: F811
    tamper = {("pub.finding", "opening_finding"): tamper_hour}
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper))
    with pytest.raises(SystemExit, match="rehearsal of pub.finding read back something other than the rule's bodies for opening_finding"):
        loader.main(export)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper, after_commit_only=True))
    with pytest.raises(SystemExit, match="(?s)pub.finding COMMITTED.*opening_finding.*--rollback"):
        loader.main(export + ["--apply"])


def test_a_key_missing_from_the_read_back_or_a_float_that_moved_is_caught():
    bodies = {"opening_finding": {"a": 1}, "peak_finder": {"x": 0.1}, "share_below_zero": {"s": [None, 0.2727272727272727]}}
    tab = chr(9)

    def lines(edit=None):
        return "".join(f"stored{tab}{k}{tab}{json.dumps(edit(k, b) if edit else b)}\n" for k, b in bodies.items())
    assert loader.mismatches(bodies, lines()) == []
    assert loader.mismatches(bodies, "".join(lines().splitlines(True)[1:])) == ["opening_finding"]
    assert loader.mismatches(bodies, lines(lambda k, b: {"s": [None, 0.2727272727272728]} if k == "share_below_zero" else b)) == ["share_below_zero"]
    assert loader.mismatches(bodies, lines(lambda k, b: {"x": 0.1, "extra": 1} if k == "peak_finder" else b)) == ["peak_finder"]


def test_a_change_made_while_building_the_text_is_caught_by_the_read_back_not_by_itself(export, monkeypatch):  # noqa: F811
    real = loader.as_json
    monkeypatch.setattr(loader, "as_json", lambda body: real({**body, "eligible": body["eligible"] + 1}) if "eligible" in body else real(body))                 # a fault on the way out
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="read back something other than the rule's bodies"):
        loader.main(export)


def test_the_json_is_plain_text_with_no_nan(export, monkeypatch):  # noqa: F811
    with pytest.raises(ValueError):
        loader.as_json({"x": float("nan")})
    assert loader.as_json({"a": "\u00e9", "b": [1, None]}) == '{"a":"\u00e9","b":[1,null]}'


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
    for run_id in ("", "r1'; --"):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run_id] + export[2:])


def test_the_rollback_removes_only_the_three_findings_of_the_run_from_both_tables(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert "DELETE FROM pub.finding WHERE run_id = 'r1' AND key = ANY('{opening_finding,peak_finder,share_below_zero}')" in script
    assert "DELETE FROM pub_internal.finding WHERE run_id = 'r1' AND key = ANY('{opening_finding,peak_finder,share_below_zero}')" in script
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;") and hashlib.md5(b"").hexdigest()
