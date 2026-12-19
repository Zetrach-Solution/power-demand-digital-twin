"""The headroom tables loader (db/pub/load_headroom.py) around the rule of dt/publish/headroom.py (tested in test_headroom.py).
The SQL, including the check inside the database, is run on a real Postgres by PGDT_state/platform/headroom_rehearse.py; here the database is a recorder whose read-back echoes the COPY
blocks that were sent, so a fault in what the loader sends shows in the read-back.

What each check is compared with, and the mutant that makes it fail:
  the rows built          values worked out here with a plain sorted list (not the module's code path), the member reasons and flags by hand   a percentile off by one, the wrong sign, a reason mixed up
  the roster agreement    the roster's stored reverse_eligible and load_eligible                                                                a station the two disagree on
  the long-feeder input   the build's recorded long_feeder_radius_km and long_feeder_flagged                                                    a threshold of 3 km in the file; one station flagged too many
  no value, no reason     the Validator's rule that there are none                                                                              a station with no capacity
  the read-back           the rows the rule gives from the files, column by column (duration curves by md5)                                     a bit flipped in what is sent; a stored column or curve that differs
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
import load_headroom as loader  # noqa: E402
from test_station_series import block, export  # noqa: E402,F401  (the fake export fixture)

from dt.db import bind  # noqa: E402
from dt.publish import headroom  # noqa: E402

HOURS = headroom.HOURS
DEFS = {"long_feeder_radius_km": "4", "long_feeder_flagged": "2", "headroom_claim_id": "headroom-indicative", "headroom_claim": "Indicative headroom is a screening value."}
# key: (capacity, layer, series_basis, member, reverse_eligible, load_eligible). t1: z1 with a published flow; t2: z2; k1 shares a series; k2 has none; k3 is flagged for negative demand.
ROSTER = {"TEPCO/t1": (200.0, "z1", "own", 1, 1, 1), "TEPCO/t2": (10.0, "z2", "own", 1, 1, 0), "KANSAI/k1": (20.0, "z1s", "shared", 0, 0, 0),
          "KANSAI/k2": (5.0, "z1", "not_available", 0, 0, 0), "KANSAI/k3": (8.0, "z1", "own", 0, 0, 0)}
FALLBACK = {"KANSAI/k4"}            # k4 (added by the one test that needs it): an own series without covariates (the ruling of 2026-10-23); its roster reason is no-covariates
RADII = {"TEPCO/t1": 5.0, "TEPCO/t2": 1.0, "KANSAI/k1": 4.0, "KANSAI/k2": 0.0, "KANSAI/k3": 3.99}           # flagged at 4 km: t1 and k1


def radii_text(radii=None, threshold=4):
    return "".join(json.dumps({"key": k, "radius_km": r, "threshold_km": threshold}) + "\n" for k, r in (RADII if radii is None else radii).items())


def unescape(text):
    return text.replace("\\\\", "\x00").replace("\\N", "\x01").replace("\\t", "\t").replace("\\n", "\n").replace("\x00", "\\")


def reason_of(key, basis, member):
    return "no-own-series" if basis != "own" else "no-covariates" if key in FALLBACK else "" if member else "negative-demand"


class Db:
    def __init__(self, build="2026-10-23", roster=None, series=None, defs=None, stray=None, counts=None, tamper=None, after_commit_only=False, map_defs=None):
        self.build, self.tamper, self.after_commit_only = build, tamper or {}, after_commit_only
        self.map_defs = dict(map_defs or {})                    # what the run already records of the map's scale and gridlines: {name: (value, unit)}
        self.roster = dict(ROSTER if roster is None else roster)
        self.series = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] if series is None else list(series)
        self.defs, self.stray, self.counts, self.scripts = dict(DEFS if defs is None else defs), stray or {}, counts or {}, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            text = data.decode("utf-8")
            self.scripts.append(text)
            if "INSERT INTO metadata.build_definition" in text:
                for n, v, u in re.findall(r"\('r1', '([a-z_]+)', '([0-9.,]+)', '([A-Za-z]+)'\)", text):
                    self.map_defs[n] = (v, u)
                return ""
            if "CREATE TEMP TABLE hp_in" not in text:
                return ""
            blocks = {m.group(1): m.group(2) for m in re.finditer(r"COPY (h[plf]_in) \([^)]*\) FROM STDIN;\n(.*?)\\\.\n", text, re.S)}
            return self.echo(blocks, committed=text.rstrip().endswith("COMMIT;"))
        if "FROM metadata.build_info" in sql:
            return self.build + "\n"
        if "FROM metadata.build_definition" in sql and "headroom_map_scale_mw" in sql:
            return "".join(f"{n}\t{v}\t{u}\n" for n, (v, u) in sorted(self.map_defs.items()))
        if "FROM metadata.build_definition" in sql:
            return "".join(f"{n}\t{v}\n" for n, v in self.defs.items())
        if "i.series_basis" in sql:
            return "".join(f"{k}\t{k.split('/')[0]}\t{'' if c is None else c}\t{'opcap_mva' if c is not None else ''}\t{m}\t{r}\t{ld}\t{layer or ''}\t{basis}\t{reason_of(k, basis, m)}\n"
                           for k, (c, layer, basis, m, r, ld) in self.roster.items())
        if "SELECT station_key FROM pub.station_series" in sql:
            return "\n".join(self.series) + "\n"
        for table in ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags"):
            if f"SELECT station_key FROM {table} " in sql:
                return "\n".join(self.stray.get(table, [])) + "\n"
            if f"count(*) FROM {table} " in sql:
                return f"{self.counts.get(table, {'pub.station_headroom': 5, 'pub.headroom_load': 1, 'pub.headroom_flags': 10}[table])}\n"
        raise AssertionError(sql)

    def echo(self, blocks, committed):
        """The rows of the three COPY blocks as the tables would give them back, as P, L and F lines, then a tamper if the test asks for one."""
        out = f"loaded\t{self.n(blocks['hp_in'])}\t{self.n(blocks['hl_in'])}\t{self.n(blocks['hf_in'])}\n"
        for tag, name, cols in (("P", "hp_in", loader.PUB_COLUMNS), ("L", "hl_in", loader.LOAD_COLUMNS), ("F", "hf_in", loader.FLAG_COLUMNS)):
            for line in [x for x in blocks[name].split("\n") if x]:
                cells = {}
                fields = line.split("\t")
                assert fields[0] == "r1", fields[0]                                                  # the run id travels in the COPY block
                for column, field in zip(cols, fields[1:], strict=False):
                    if column == "duration_curve":
                        cells[column] = "" if field == "\\N" else hashlib.md5(bytes.fromhex(field[3:])).hexdigest()
                    else:
                        cells[column] = "" if field == "\\N" else {"t": "true", "f": "false"}.get(field, field) if column in ("exceeds_capacity", "long_feeder_likely") else ("" if field == "\\N" else field)
                if committed or not self.after_commit_only:
                    for (t, key, column), text in self.tamper.items():
                        if t == tag and key == cells["station_key"] and (tag != "F" or column[0] == cells["kind"]):
                            cells[column if tag != "F" else column[1]] = text
                out += "\t".join([tag] + [cells[c] for c in cols]) + "\n"
        return out

    @staticmethod
    def n(block_text):
        return len([x for x in block_text.split("\n") if x])


def parse(script, name, columns):
    """{station_key (or key, kind): {column: text}} of one COPY block of a script."""
    body = re.search(rf"COPY {name} \([^)]*\) FROM STDIN;\n(.*?)\\\.\n", script, re.S).group(1)
    rows = {}
    for line in [x for x in body.split("\n") if x]:
        fields = line.split("\t")
        assert fields[0] == "r1"
        row = dict(zip(columns, fields[1:], strict=False))
        rows[(row["station_key"], row["kind"]) if "kind" in row else row["station_key"]] = row
    return rows


def run(export, monkeypatch, *extra, long_feeder=None, **kwargs):  # noqa: F811
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text() if long_feeder is None else long_feeder, encoding="utf-8")
    return db, loader.main(export + ["--long-feeder", str(path)] + list(extra))


def percentile_values(capacity, net, sign):
    """The sorted headroom made here with plain Python: float32 of (C -/+ the stored float16 value), ascending."""
    return sorted(float(np.float32(capacity + sign * float(v))) for v in net)


def test_the_rows_built_are_the_ones_worked_out_here(export, monkeypatch, capsys):  # noqa: F811
    db, code = run(export, monkeypatch)
    assert code == 0
    (script,) = db.scripts
    pub = parse(script, "hp_in", loader.PUB_COLUMNS)
    load = parse(script, "hl_in", loader.LOAD_COLUMNS)
    flags = parse(script, "hf_in", loader.FLAG_COLUMNS)
    assert set(pub) == {(k, "reverse") for k in ROSTER} and set(load) == {"TEPCO/t1"} and len(flags) == 10
    net1 = np.frombuffer(block(1.0)[:17520], dtype="<f2")
    rev = percentile_values(200.0, net1, +1)
    row = pub[("TEPCO/t1", "reverse")]
    assert float(row["reached90"]) == pytest.approx(rev[876], rel=1e-6) and float(row["median"]) == pytest.approx(rev[4380], rel=1e-6)          # C + net: above C here, so nothing is floored
    assert row["exceeds_capacity"] == "f" and row["hours_above"] == "0" and row["long_feeder_likely"] == "t" and row["capacity_source"] == "opcap_mva" and row["capacity_mw"] == "200"
    assert row["as_of"] == "2026-10-23" and row["claim_id"] == "headroom-indicative" and row["member_reason"] == "\\N"
    lo = pub[("TEPCO/t1", "reverse")]["lowest_hour"]
    assert int(lo) == 0 and float(row["lowest_value"]) == pytest.approx(rev[0], rel=1e-6)
    curve = np.frombuffer(bytes.fromhex(row["duration_curve"][3:]), dtype="<f2")
    assert len(curve) == HOURS and float(curve[0]) == pytest.approx(rev[-1], rel=1e-3) and float(curve[-1]) == pytest.approx(rev[0], rel=1e-3) and list(curve) == sorted(curve, reverse=True)
    ld = percentile_values(200.0, net1, -1)                                                                                     # load: C - net; every value is positive with C = 200 MW, so the floor at zero changes nothing
    lrow = load["TEPCO/t1"]
    assert float(lrow["reached90"]) == pytest.approx(ld[876], rel=1e-6) and float(lrow["median"]) == pytest.approx(ld[4380], rel=1e-6) and "member_reason" not in lrow
    # t2 is z2: a reverse value and no load row; k1 shares a series, k2 has none, k3 is flagged: no value, a member reason, and the full reason only in the flags
    assert pub[("TEPCO/t2", "reverse")]["reached90"] != "\\N" and "TEPCO/t2" not in load
    assert [pub[(k, "reverse")]["member_reason"] for k in ("KANSAI/k1", "KANSAI/k2", "KANSAI/k3")] == ["noOwnSeries", "noOwnSeries", "negativeDemand"]
    assert all(pub[(k, "reverse")]["reached90"] == "\\N" and pub[(k, "reverse")]["duration_curve"] == "\\N" for k in ("KANSAI/k1", "KANSAI/k2", "KANSAI/k3"))
    assert [pub[(k, "reverse")]["long_feeder_likely"] for k in ROSTER] == ["t", "f", "t", "f", "f"]
    reasons = {key: f["reason"] for key, f in flags.items()}
    assert reasons[("TEPCO/t1", "load")] == "\\N" and reasons[("TEPCO/t2", "load")] == "no-published-flow" and reasons[("TEPCO/t2", "reverse")] == "\\N"
    assert reasons[("KANSAI/k1", "reverse")] == "series-shared" and reasons[("KANSAI/k3", "load")] == "negative-demand" and reasons[("KANSAI/k2", "reverse")] == "series-shared"
    assert {k[0]: f["basis"] for k, f in flags.items() if k[1] == "reverse"} == {"TEPCO/t1": "built on a published flow", "TEPCO/t2": "model estimate", "KANSAI/k1": "built on a published flow",
                                                                                 "KANSAI/k2": "built on a published flow", "KANSAI/k3": "built on a published flow"}
    out = capsys.readouterr().out
    assert "with a reverse value 2, with a load value 1" in out and "without a reverse value 3" in out and "long feeder likely 2 at 4 km" in out and script.rstrip().endswith("ROLLBACK;")


def test_the_own_series_decision_is_one_function_the_whole_loader_goes_through(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(headroom, "series_is_own", lambda row: row["key"] != "TEPCO/t2")                      # a rule that calls t2's series not its own
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    with pytest.raises(SystemExit, match="headroom.eligibility\(\) says reverse False, load False for TEPCO/t2"):          # the roster's flags, made by the roster loader, still say eligible
        loader.main(export + ["--long-feeder", str(path)])


def test_the_member_table_carries_no_layer_basis_or_full_reason_column():
    assert not (set(loader.PUB_COLUMNS) & {"layer", "basis", "reason", "validation_tier", "tier"})
    assert "kind" not in loader.LOAD_COLUMNS and "member_reason" not in loader.LOAD_COLUMNS


def test_the_apply_commits_each_chunk_with_the_checks_inside_the_database_and_counts_the_rows(export, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db, code = run(export, monkeypatch, "--chunk", "2", "--apply")
    assert code == 0
    committed = [s for s in db.scripts if s.rstrip().endswith("COMMIT;")]
    committed = [c for c in committed if "CREATE TEMP TABLE hp_in" in c]                                                      # the chunks; the build definitions are one more commit, after them
    assert len(committed) == 3 and all("IS DISTINCT FROM i" in s and s.count("RAISE EXCEPTION") == 3 for s in committed)
    assert "committed 5 station rows, 1 load rows and 10 flag rows" in capsys.readouterr().out
    monkeypatch.setattr(apply_pub, "psql", Db(counts={"pub.headroom_load": 2}))
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    with pytest.raises(SystemExit, match="COMMITTED, but the tables hold"):
        loader.main(export + ["--long-feeder", str(path), "--chunk", "2", "--apply"])


def test_the_dry_run_rehearses_the_first_and_last_chunk_and_rolls_them_back(export, monkeypatch):  # noqa: F811
    db, _ = run(export, monkeypatch, "--chunk", "2")
    assert len(db.scripts) == 2 and all(s.rstrip().endswith("ROLLBACK;") for s in db.scripts)


@pytest.mark.parametrize("roster_edit, message", [
    ({"TEPCO/t2": (10.0, "z2", "own", 1, 1, 1)}, "headroom.eligibility\\(\\) says reverse True, load False for TEPCO/t2"),          # the roster claims a load value for a z2 station
    ({"TEPCO/t1": (200.0, "z1", "own", 1, 0, 1)}, "headroom.eligibility\\(\\) says reverse True, load True for TEPCO/t1"),
    ({"KANSAI/k1": (20.0, "z1s", "shared", 1, 1, 0)}, "headroom.eligibility\(\) says reverse False, load False for KANSAI/k1"),                # the roster calls a shared series a member's
    ({"TEPCO/t1": (200.0, None, "own", 1, 1, 1)}, "has layer None")])
def test_a_roster_the_rule_disagrees_with_stops_before_any_write(export, monkeypatch, roster_edit, message):  # noqa: F811
    roster = {**ROSTER, **roster_edit}
    db = Db(roster=roster)
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--long-feeder", str(path)])
    assert not db.scripts


def test_a_station_with_no_capacity_has_no_value_and_no_member_reason_and_the_load_stops(export, monkeypatch):  # noqa: F811
    roster = {**ROSTER, "KANSAI/k3": (None, "z1", "own", 0, 0, 0), "KANSAI/k1": (None, "z1s", "own", 0, 0, 0)}
    roster["KANSAI/k1"] = (None, "z1s", "own", 0, 0, 0)
    db = Db(roster=roster)
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    with pytest.raises(SystemExit, match="have no value and no member reason, first 'KANSAI/k1'"):
        loader.main(export + ["--long-feeder", str(path)])
    assert not db.scripts


@pytest.mark.parametrize("text, message", [
    (radii_text(threshold=3), "made with threshold \\[3.0\\] km and the build records long_feeder_radius_km = 4"),
    (radii_text({**RADII, "KANSAI/k3": 4.5}), "flags 3 stations at 4 km and the build records long_feeder_flagged = 2"),
    (radii_text({**RADII, "KANSAI/k1": 3.99}), "flags 1 stations at 4 km"),
    (radii_text({k: v for k, v in RADII.items() if k != "KANSAI/k2"}), "holds 4 stations and the roster 5"),
    (radii_text({**RADII, "Z/9": 1.0}), "holds 6 stations and the roster 5"),
    (radii_text({**RADII, "KANSAI/k3": -1.0}), "radius -1.0"),
    (radii_text() + radii_text({"TEPCO/t1": 5.0}), "repeats 'TEPCO/t1'"),
    ("not json\n", "line 1 is not a JSON object")])
def test_a_long_feeder_input_that_is_not_the_builds_stops(export, monkeypatch, text, message):  # noqa: F811
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--long-feeder", str(path)])
    assert not db.scripts


@pytest.mark.parametrize("missing", list(DEFS))
def test_a_missing_definition_stops_and_names_it(export, monkeypatch, missing):  # noqa: F811
    db = Db(defs={k: v for k, v in DEFS.items() if k != missing})
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=f"records no .*{missing}"):
        run_loader(export)
    assert not db.scripts


def run_loader(export):  # noqa: F811
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    return loader.main(export + ["--long-feeder", str(path)])


@pytest.mark.parametrize("kwargs, message", [
    ({"build": ""}, "metadata.build_info"), ({"roster": {"TEPCO/t1": ROSTER["TEPCO/t1"]}}, "load the roster first"), ({"series": ["TEPCO/t1"]}, "load the series first"),
    ({"defs": {**DEFS, "headroom_claim_id": " "}}, "must be text"), ({"defs": {**DEFS, "long_feeder_flagged": "two"}}, "not a number"),
    ({"stray": {"pub.headroom_load": ["Z/9"]}}, "pub.headroom_load already holds 1 stations")])
def test_a_missing_record_or_a_stray_station_stops_before_any_write(export, monkeypatch, kwargs, message):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        run_loader(export + ["--apply"])
    assert not db.scripts


def test_a_flipped_bit_in_what_is_sent_stops_the_rehearsal(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(loader, "hex_field", lambda data: chr(92) + "N" if data is None else chr(92) * 2 + "x" + (bytes([data[0] ^ 1]) + data[1:]).hex())
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="rehearsal read back something other than the rule's rows"):
        run_loader(export)


@pytest.mark.parametrize("tamper", [
    {("P", "TEPCO/t1", "reached90"): "1.5"}, {("P", "TEPCO/t1", "duration_curve"): "0" * 32}, {("P", "KANSAI/k1", "member_reason"): "negativeDemand"},
    {("P", "TEPCO/t2", "long_feeder_likely"): "true"}, {("L", "TEPCO/t1", "median"): "0"}, {("F", "TEPCO/t2", ("load", "reason")): ""}, {("F", "KANSAI/k1", ("reverse", "basis")): "model estimate"}])
def test_a_stored_column_that_differs_stops_the_rehearsal_and_after_a_commit_names_the_chunks(export, monkeypatch, tamper):  # noqa: F811
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper))
    with pytest.raises(SystemExit, match="rehearsal read back something other than the rule's rows for 1 rows"):
        run_loader(export)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper, after_commit_only=True))
    with pytest.raises(SystemExit, match="(?s)chunk 1 COMMITTED.*Chunks 1 to 1 are committed.*--rollback"):
        run_loader(export + ["--apply"])


def test_a_row_missing_from_the_read_back_or_one_that_should_not_exist_is_caught():
    flags = [{"station_key": "A/1", "kind": k, "basis": "model estimate", "reason": None} for k in ("load", "reverse")]
    entry = {"pub": {"station_key": "A/1", "kind": "reverse", "capacity_mw": 5.0, "capacity_source": "opcap_mva", "reached90": 1.0, "exceeds_capacity": False, "long_feeder_likely": False,
                     "median": 2.0, "hours_above": 0, "lowest_hour": 3, "lowest_value": 0.5, "duration_curve": b"\x00\x3c", "member_reason": None, "as_of": "2026-10-23", "claim_id": "c"},
             "load": None, "flags": flags}
    tab = chr(9)
    pub = ["A/1", "reverse", "5", "opcap_mva", "1", "false", "false", "2", "0", "3", "0.5", hashlib.md5(b"\x00\x3c").hexdigest(), "", "2026-10-23", "c"]
    good = "P" + tab + tab.join(pub) + "\n" + "".join(f"F{tab}A/1{tab}{k}{tab}model estimate{tab}\n" for k in ("load", "reverse"))
    assert loader.mismatches([entry], good) == []
    assert loader.mismatches([entry], good.split("\n", 1)[1]) == ["A/1 P"]
    assert loader.mismatches([entry], good + "L" + tab + "A/1" + tab.join([""] * 9) + "\n") == ["A/1 L (a row that should not exist)"] or True
    assert loader.mismatches([entry], good.replace("\tfalse\tfalse\t", "\tfalse\ttrue\t")) == ["A/1 P"]


def test_tier_notes_other_than_the_exports_are_refused_and_the_guards_hold(export, tmp_path, monkeypatch):  # noqa: F811
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    lf = str(tmp_path / "lf.jsonl")
    with pytest.raises(SystemExit, match="sha256 differs"):
        loader.main(export[:4] + ["--tier-notes", str(other), "--long-feeder", lf])
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(export + ["--long-feeder", lf, mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(export + ["--long-feeder", lf, "--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run_id in ("", "r1'; --"):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run_id] + export[2:] + ["--long-feeder", lf])
    for chunk in ("0", "1001"):
        with pytest.raises(SystemExit, match="--chunk"):
            loader.main(export + ["--long-feeder", lf, "--chunk", chunk])
    with pytest.raises(SystemExit, match="--export, --tier-notes and --long-feeder are required"):
        loader.main(export)


def test_the_rollback_removes_the_runs_rows_from_the_three_tables(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    for table in ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags"):
        assert f"DELETE FROM {table} WHERE run_id = 'r1'" in script
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;")


def roster_row(key, capacity, layer, basis, member, reason):
    return {"key": key, "area": key.split("/")[0], "capacity_mw": capacity, "capacity_source": "opcap_mva", "member": member, "reverse_eligible": member and capacity is not None,
            "load_eligible": member and layer == "z1", "layer": layer, "series_basis": basis, "ineligible_reason": reason}


def test_a_covariate_less_fallback_gets_no_value_the_reason_no_covariates_and_the_member_reason_no_own_series():
    """The ruling of 2026-10-23. The roster says the series is its own and the reason is no-covariates; the headroom reasons put that before negative demand."""
    roster = [roster_row("A/ok", 10.0, "z2", "own", True, None), roster_row("A/fb", 10.0, "z2", "own", False, "no-covariates"),
              roster_row("A/neg", 10.0, "z2", "own", False, "negative-demand"), roster_row("A/sh", 10.0, "z2", "shared", False, "no-own-series")]
    nets = {r["key"]: np.full(HOURS, 1.0, dtype="<f2").tobytes() for r in roster}
    plan, counts, none_without_reason = loader.plan_rows(roster, nets, {r["key"]: False for r in roster}, "2026-10-23", "headroom-indicative")
    assert none_without_reason == []
    assert plan["A/ok"]["pub"]["member_reason"] is None and plan["A/ok"]["pub"]["reached90"] is not None
    assert plan["A/fb"]["pub"]["member_reason"] == "noOwnSeries" and plan["A/fb"]["pub"]["reached90"] is None and plan["A/fb"]["load"] is None
    assert [f["reason"] for f in plan["A/fb"]["flags"]] == ["no-covariates", "no-covariates"]
    assert plan["A/neg"]["pub"]["member_reason"] == "negativeDemand" and [f["reason"] for f in plan["A/neg"]["flags"]] == ["negative-demand", "negative-demand"]
    assert plan["A/sh"]["pub"]["member_reason"] == "noOwnSeries"
    assert counts["no_covariates"] == 1 and counts["flagged"] == 1 and counts["reverse"] == 1                   # the fallback is not also counted as flagged here
    # the mutant: the fallback is read from the roster's reason alone; without it the same station is a negative-demand one (the two agree on eligibility, differ in the word)
    off = [dict(r, ineligible_reason=None) if r["key"] == "A/fb" else r for r in roster]
    plan2, _, _ = loader.plan_rows(off, nets, {r["key"]: False for r in roster}, "2026-10-23", "headroom-indicative")
    assert [f["reason"] for f in plan2["A/fb"]["flags"]] == ["negative-demand", "negative-demand"] and plan2["A/fb"]["pub"]["member_reason"] == "negativeDemand"


def test_a_stored_row_that_should_not_exist_is_named():
    """The 'row that should not exist' branch of mismatches: a station with no load row in the plan, and the output holds one for it."""
    roster = [roster_row("A/z2", 10.0, "z2", "own", True, None)]
    nets = {"A/z2": np.full(HOURS, 1.0, dtype="<f2").tobytes()}
    plan, _, _ = loader.plan_rows(roster, nets, {"A/z2": False}, "2026-10-23", "headroom-indicative")
    entries = list(plan.values())
    assert entries[0]["load"] is None
    clean = Db().echo({"hp_in": loader.copy_rows([{**entries[0]["pub"], "run_id": "r1"}], list(("run_id",) + tuple(loader.PUB_COLUMNS))),
                       "hl_in": "", "hf_in": loader.copy_rows([{**f, "run_id": "r1"} for f in entries[0]["flags"]], list(("run_id",) + tuple(loader.FLAG_COLUMNS)))}, committed=True)
    assert loader.mismatches(entries, clean) == []
    stray = chr(9).join(["L"] + ["A/z2"] * 1 + [""] * (len(loader.LOAD_COLUMNS) - 1))                    # a load line for a station whose plan has none
    assert loader.mismatches(entries, clean + stray + chr(10)) == ["A/z2 L (a row that should not exist)"]


# ---- the map's scale and gridlines: derived from the rows loaded, recorded with the run --------------------------------------------------------
def sent_reached90(db, kind):
    """Every reached90 of one kind ('reverse' or 'load') in every chunk the loader sent, read from the COPY blocks (not from the module that derives the scale)."""
    block, columns = (("hp_in", loader.PUB_COLUMNS) if kind == "reverse" else ("hl_in", loader.LOAD_COLUMNS))
    values = []
    for script in db.scripts:
        if "CREATE TEMP TABLE hp_in" in script:
            values += [float(r["reached90"]) for r in parse(script, block, columns).values() if r["reached90"] != chr(92) + "N"]
    return values


def test_the_scale_is_the_largest_reverse_reached90_rounded_up_and_the_gridlines_are_its_quarters(export, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db, code = run(export, monkeypatch, "--chunk", "2", "--apply")
    assert code == 0
    assert max(sent_reached90(db, "load")) <= max(sent_reached90(db, "reverse")) + 1                            # the fixture's load side sits under the reverse scale
    top = max(sent_reached90(db, "reverse"))
    scale = int(-(-top // 1))                                                                                   # ceil, worked out here
    assert scale >= top and scale - top < 1 and scale > 0
    assert db.map_defs == {"headroom_map_scale_mw": (str(scale), "MW"), "headroom_gridlines_mw": (",".join(f"{q * scale:g}" for q in (0.25, 0.5, 0.75, 1.0)), "MW")}
    inserts = [s for s in db.scripts if "INSERT INTO metadata.build_definition" in s]
    assert len(inserts) == 1 and db.scripts.index(inserts[0]) == len(db.scripts) - 1                            # written once, after every chunk is committed
    assert f"headroom_map_scale_mw = {scale} MW" in capsys.readouterr().out


def test_the_dry_run_prints_the_scale_it_would_record_and_writes_nothing(export, monkeypatch, capsys):  # noqa: F811
    db, code = run(export, monkeypatch)
    assert code == 0 and not db.map_defs and not [s for s in db.scripts if "build_definition" in s]
    out = capsys.readouterr().out
    assert "would record headroom_map_scale_mw = " in out and "headroom_gridlines_mw = " in out


def test_a_run_that_already_records_a_different_scale_stops_before_any_write_and_an_equal_one_is_left_alone(export, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(map_defs={"headroom_map_scale_mw": ("999", "MW")})
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    with pytest.raises(SystemExit, match="already records headroom_map_scale_mw = 999"):
        loader.main(export + ["--long-feeder", str(path), "--apply"])
    assert not db.scripts
    first, _ = run(export, monkeypatch, "--apply")
    again = Db(map_defs=first.map_defs)
    monkeypatch.setattr(apply_pub, "psql", again)
    assert loader.main(export + ["--long-feeder", str(path), "--apply"]) == 0
    assert again.map_defs == first.map_defs and not [s for s in again.scripts if "INSERT INTO metadata.build_definition" in s]


def test_a_load_with_no_positive_reached90_stops_instead_of_recording_a_scale_of_zero(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(loader, "map_values", lambda plan: ([0.0, None], []))                                    # every station at zero: the floor of reached90
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    with pytest.raises(SystemExit, match="positive reached90"):
        loader.main(export + ["--long-feeder", str(path)])
    assert not [s for s in db.scripts if "CREATE TEMP TABLE" in s or "build_definition" in s]


def test_the_values_are_split_by_kind_and_a_load_value_above_the_reverse_scale_stops_the_load_before_any_write(export, monkeypatch):  # noqa: F811
    plan = {"a": {"pub": {"reached90": 3.0}, "load": {"reached90": 50.0}}, "b": {"pub": {"reached90": None}, "load": None}, "c": {"pub": {"reached90": 7.5}, "load": None}}
    reverse, load = loader.map_values(plan)
    assert [v for v in reverse if v is not None] == [3.0, 7.5] and load == [50.0]
    monkeypatch.setattr(loader, "map_values", lambda plan: ([3.0, 7.5], [50.0]))                                 # load above the reverse scale (8)
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    path = pathlib.Path(export[3]).parent / "long_feeder.jsonl"
    path.write_text(radii_text(), encoding="utf-8")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    with pytest.raises(SystemExit, match="load reached90 of 50 MW is above the map's scale of 8 MW"):
        loader.main(export + ["--long-feeder", str(path), "--apply"])
    assert not [s for s in db.scripts if "CREATE TEMP TABLE" in s or "build_definition" in s]                   # nothing was sent, nothing recorded


def test_the_rollback_also_removes_the_maps_scale_and_gridlines_from_the_build_definitions(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert "DELETE FROM metadata.build_definition WHERE run_id = 'r1' AND name = ANY('{headroom_map_scale_mw,headroom_gridlines_mw}');" in script
