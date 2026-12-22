"""The station roster: the rules that turn the facts, the tier file and the municipality into pub.station and pub_internal.station_internal
(dt/publish/station_roster.py), and the loader's guards (db/pub/load_station_roster.py). The SQL is run on a real Postgres by PGDT_state/platform/roster_rehearse.py."""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_station_roster as loader  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import station_roster as roster  # noqa: E402


def fact(key, utility="A", name="n", opcap=40.0, layer="z1", neg=False, fallback=False, radius=0.9772050238058398):
    return {"key": key, "utility": utility, "name": name, "opcap_mva": opcap, "layer": layer, "neg_gross": neg, "series_fallback": fallback, "radius_km": radius}


def entry(series="own", tier="T3_proxy"):
    return {"series": series, "tier_code": tier}


def derive(**kw):
    return roster.derive(fact("A/1", **{k: v for k, v in kw.items() if k in ("opcap", "layer", "neg", "fallback", "radius")}), entry(kw.get("series", "own"), kw.get("tier", "T3_proxy")), kw.get("municipality"), kw.get("municipality_code"))


def test_a_station_with_its_own_series_no_negative_demand_and_no_measurement_is_eligible_for_both_sets():
    st, si = derive()
    assert st["rank_eligible_member"] is True and si["rank_eligible_strict"] is True and si["ineligible_reason"] is None
    assert st["operating_capacity_mw"] == 40.0 and st["operating_capacity_source"] == "opcap_mva" and si["validation_tier"] == "T3" and si["layer"] == "z1"


def test_a_validated_station_stays_in_the_member_set_and_leaves_the_strict_set_with_its_reason():
    st, si = derive(tier="T1_measured")
    assert st["rank_eligible_member"] is True and si["rank_eligible_strict"] is False
    assert si["ineligible_reason"] == "compared-with-measurements" and si["validation_tier"] == "T1"


def test_negative_total_demand_leaves_both_sets_and_a_series_that_is_not_its_own_leaves_both_first():
    st, si = derive(neg=True)
    assert (st["rank_eligible_member"], si["rank_eligible_strict"], si["ineligible_reason"]) == (False, False, "negative-demand")
    for series in ("shared", "not_available"):
        st, si = derive(series=series, neg=True, tier="T1_measured")
        assert (st["rank_eligible_member"], si["rank_eligible_strict"], si["ineligible_reason"]) == (False, False, "no-own-series")      # the filter's order: series first
    st, si = derive(neg=True, tier="T1_measured")
    assert si["ineligible_reason"] == "compared-with-measurements"                                                                  # then the tier, then negative demand


def test_a_covariate_less_fallback_is_in_neither_set_has_no_headroom_and_its_reason_is_internal():
    """The Validator's ruling of 2026-10-23: layer z2, no mesh allocation and PV zero in every hour (the fact series_fallback) means no series of its own."""
    st, si = derive(layer="z2", fallback=True)
    assert (st["rank_eligible_member"], si["rank_eligible_strict"], st["reverse_eligible"], si["load_eligible"]) == (False, False, False, False)
    assert si["ineligible_reason"] == "no-covariates"
    assert derive(layer="z2", fallback=True, tier="T1_measured")[1]["ineligible_reason"] == "no-covariates"                         # before the tier
    assert derive(layer="z2", fallback=True, neg=True)[1]["ineligible_reason"] == "no-covariates"                                   # before negative demand
    for series in ("shared", "not_available"):
        assert derive(layer="z2", fallback=True, series=series)[1]["ineligible_reason"] == "no-own-series"                         # after the series test
    assert derive(layer="z2", fallback=False)[0]["rank_eligible_member"] is True                                                   # a z2 station with covariates is a member as before
    for key in ("series_fallback", "radius_km"):
        with pytest.raises(KeyError):
            roster.derive({k: v for k, v in fact("A/1").items() if k != key}, entry(), None, None)                                      # a facts line made before the ruling has none


def test_the_internal_row_carries_the_radius_and_a_negative_or_nan_radius_stops():
    assert derive()[1]["radius_km"] == 0.9772050238058398 and derive(radius=0)[1]["radius_km"] == 0.0                                 # no inhabited mesh: 0, and the station is kept
    for bad in (-0.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="radius_km"):
            derive(radius=bad)


def test_headroom_eligibility_is_the_member_filter_plus_a_capacity_and_load_adds_layer_z1():
    assert derive(layer="z1")[1]["load_eligible"] is True and derive(layer="z1s")[1]["load_eligible"] is False and derive(layer="z2")[1]["load_eligible"] is False
    assert all(derive(layer=layer)[0]["reverse_eligible"] for layer in ("z1", "z1s", "z2"))
    st, si = derive(opcap=None)
    assert st["operating_capacity_mw"] is None and st["operating_capacity_source"] is None and st["reverse_eligible"] is False and si["load_eligible"] is False
    assert derive(opcap=0)[0]["operating_capacity_mw"] is None and derive(opcap=-3)[0]["operating_capacity_mw"] is None
    assert derive(layer="z9")[0]["reverse_eligible"] is True and derive(layer="z9")[1]["layer"] is None               # a layer outside z1, z1s, z2 is stored as none; reverse does not read it
    # not the member set: no own series, or an hour of negative total demand, means no headroom record, whatever the capacity and layer
    for kw in ({"series": "shared"}, {"series": "not_available"}, {"neg": True}):
        st, si = derive(**kw)
        assert st["reverse_eligible"] is False and si["load_eligible"] is False, kw
    # a validated station is in the member set, so it keeps headroom, though it leaves the strict set
    st, si = derive(tier="T1_measured")
    assert st["reverse_eligible"] is True and si["load_eligible"] is True and si["rank_eligible_strict"] is False


def test_a_population_with_the_recorded_proportions_gives_the_counts_the_rules_give():
    """The Validator's recorded data: 5,968 stations, member 4,092, strict 3,078, reverse 4,092 and load 924. The population here is built from the same shares
    (hand-counted); the real figures are checked by the Validator on the real query."""
    kinds = [  # (count, series, tier, neg_gross, layer)
        (40, "own", "T3_proxy", False, "z1"), (20, "own", "T3_proxy", False, "z2"), (15, "own", "T3_proxy", True, "z2"), (10, "own", "T1_measured", False, "z1"),
        (8, "own", "T1_measured", False, "z1s"), (5, "own", "T1_measured", True, "z1"), (12, "shared", None, False, "z1"), (6, "not_available", None, False, "z2")]
    facts, tiers = [], {}
    for n, (count, series, tier, neg, layer) in enumerate(kinds):
        for i in range(count):
            key = f"A/{n}-{i}"
            facts.append(fact(key, layer=layer, neg=neg))
            tiers[key] = entry(series, tier)
    stations, internals = roster.build(facts, tiers, {}, {})
    assert len(stations) == 116
    assert sum(s["rank_eligible_member"] for s in stations) == 40 + 20 + 10 + 8 == 78
    assert sum(i["rank_eligible_strict"] for i in internals) == 40 + 20 == 60
    assert sum(s["reverse_eligible"] for s in stations) == 78
    assert sum(i["load_eligible"] for i in internals) == 40 + 10 == 50                      # reverse-eligible and layer z1; the z1 with negative demand and the shared z1 are out


def test_taking_the_fallback_stations_out_moves_the_counts_the_way_the_ruling_says():
    """The ruling: member 4,092 -> 4,046 and strict 3,078 -> 3,059 (46 of the z2 members, 27 of them T1, 19 T3), reverse 4,046, load 924 unchanged. The same shape at small scale:
    a population of z2 members, 6 of which are fallback stations (4 T1, 2 T3) next to 3 z1 members."""
    facts, tiers = [], {}
    for n, (count, tier, layer, fallback) in enumerate([(10, "T3_proxy", "z2", False), (4, "T1_measured", "z2", True), (2, "T3_proxy", "z2", True), (6, "T1_measured", "z2", False),
                                                          (3, "T3_proxy", "z1", False)]):
        for i in range(count):
            key = f"A/{n}-{i}"
            facts.append(fact(key, layer=layer, fallback=fallback))
            tiers[key] = entry("own", tier)
    stations, internals = roster.build(facts, tiers, {}, {})
    assert len(stations) == 25
    assert sum(s["rank_eligible_member"] for s in stations) == 10 + 6 + 3 == 19                  # was 25 before the fallback
    assert sum(i["rank_eligible_strict"] for i in internals) == 10 + 3 == 13                      # was 10 + 3 + 2 = 15 (the 2 T3 fallback)
    assert sum(s["reverse_eligible"] for s in stations) == 19 and sum(i["load_eligible"] for i in internals) == 3
    assert sum(1 for i in internals if i["ineligible_reason"] == "no-covariates") == 6


def test_a_station_with_no_decision_layer_node_has_no_tier_and_the_municipality_and_its_code_are_carried_as_they_are():
    st, si = roster.derive(fact("A/1"), {"series": "not_available", "tier_code": None}, "Shibuya", "13113")
    assert si["validation_tier"] is None and st["municipality"] == "Shibuya" and st["municipality_code"] == "13113"
    none = roster.derive(fact("A/1"), entry(), None, None)[0]
    assert none["municipality"] is None and none["municipality_code"] is None


def test_a_code_without_a_name_is_refused_and_two_towns_of_one_name_keep_their_own_codes():
    with pytest.raises(ValueError, match="code without a municipality name"):
        roster.derive(fact("A/1"), entry(), None, "13113")
    facts = [fact("A/1"), fact("A/2")]
    stations, _ = roster.build(facts, {"A/1": entry(), "A/2": entry()}, {"A/1": "Ikeda", "A/2": "Ikeda"}, {"A/1": "27204", "A/2": "28585"})
    assert [(s["municipality"], s["municipality_code"]) for s in stations] == [("Ikeda", "27204"), ("Ikeda", "28585")]


def test_the_rows_come_in_byte_order_of_the_key_whatever_order_the_facts_came_in():
    facts = [fact("B/2", "B"), fact("A/10", "A"), fact("A/2", "A"), fact("A/1", "A")]
    tiers = {f["key"]: entry() for f in facts}
    stations, internals = roster.build(facts, tiers, {}, {})
    assert [s["station_key"] for s in stations] == ["A/1", "A/10", "A/2", "B/2"] == [i["station_key"] for i in internals]


def test_the_roster_is_unfit_when_the_count_the_tier_file_the_areas_or_the_names_are_wrong():
    facts = [fact("A/1"), fact("A/2")]
    tiers = {"A/1": entry(), "A/2": entry()}
    assert roster.problems(facts, tiers, ["A"], 2) == []
    assert "published register coverage is 3" in roster.problems(facts, tiers, ["A"], 3)[0]
    assert "no entry in the tier file" in roster.problems(facts, {"A/1": entry()}, ["A"], 2)[0]
    assert "not in the facts" in roster.problems(facts, {**tiers, "Z/9": entry()}, ["A"], 2)[0]
    assert "pub.area does not hold" in roster.problems(facts, tiers, ["B"], 2)[0]
    assert "repeated station keys" in roster.problems(facts + [fact("A/1")], tiers, ["A"], 2)[0]
    assert "does not start with its area" in roster.problems([fact("A/1", "B")], {"A/1": entry()}, ["B"], 1)[0]
    assert "no name" in " ".join(roster.problems([fact("A/1", name="")], {"A/1": entry()}, ["A"], 1))
    assert "tab or a line break" in " ".join(roster.problems([fact("A/1", name="a\tb")], {"A/1": entry()}, ["A"], 1))
    assert "layers other than" in " ".join(roster.problems([fact("A/1", layer=None)], {"A/1": entry()}, ["A"], 1))


# ---- the loader ---------------------------------------------------------------------------------------------------------------------------------
FACTS = [fact("A/1", "A", "one", 40.0, "z1"), fact("A/2", "A", "two", None, "z2", True), fact("B/1", "B", "three", 5.5, "z1s")]
TIERS = {"A/1": entry("own", "T1_measured"), "A/2": entry("own", "T3_proxy"), "B/1": entry("shared", None)}


class Db:
    """A recorder in place of apply_pub.psql: answers the state queries and echoes, for each script, the read-back the rule gives."""

    def __init__(self, build=True, areas=("A", "B"), have=(), dependents=0, tamper=None):
        self.build, self.areas, self.have, self.dependents, self.sent, self.tamper = build, list(areas), list(have), dependents, [], tamper
        stations, internals = roster.build(FACTS, TIERS, {"A/1": "Shibuya"}, {"A/1": "13113"})
        self.lines = loader.expected_lines(stations, internals)            # before a script is sent; after one, the lines are what that script's COPY blocks hold

    @staticmethod
    def unescape(field):
        out, i = "", 0
        while i < len(field):
            if field[i] == chr(92) and i + 1 < len(field) and field[i + 1] in "tnr" + chr(92):
                out += {"t": chr(9), "n": chr(10), "r": chr(13), chr(92): chr(92)}[field[i + 1]]
                i += 2
            else:
                out += field[i]
                i += 1
        return out

    def echo(self, script):
        """The read-back the tables would give for what this script SENT: the COPY blocks parsed back, booleans printed as the database prints them, rows in key order."""
        def block(table, columns):
            header = script.split(f"COPY {table} (", 1)[1].split(")", 1)[0]
            columns = [c.strip() for c in header.split(",")]                                  # the columns the script NAMES, not the loader's constant
            body = script.split(f"COPY {table} (", 1)[1].split("FROM STDIN;" + chr(10), 1)[1].split(chr(92) + "." + chr(10), 1)[0]
            rows = [dict(zip(columns, [None if f == chr(92) + "N" else self.unescape(f) for f in line.split(chr(9))], strict=False)) for line in body.split(chr(10)) if line]
            return sorted(rows, key=lambda r: r["station_key"].encode("utf-8"))

        def text(value, column=None):
            if value is None:
                return chr(92) + "N"
            if column in ("operating_capacity_mw", "radius_km"):                                         # a real or a double prints as the shortest text that reads back
                return loader.format_real(float(value), column == "radius_km")
            return {"t": "true", "f": "false"}.get(value, value)
        return (["station" + chr(9) + chr(9).join(text(r[c], c) for c in loader.STATION_COLUMNS) for r in block("st_in", loader.STATION_COLUMNS)]
                + ["internal" + chr(9) + chr(9).join(text(r[c], c) for c in loader.INTERNAL_COLUMNS) for r in block("si_in", loader.INTERNAL_COLUMNS)])

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        self.sent.append((sql, data))
        if data is not None and b"COPY st_in" in data:
            self.lines = self.echo(data.decode("utf-8"))
            if self.tamper:
                index, old, new = self.tamper
                self.lines[index] = self.lines[index].replace(old, new)
        if sql is not None:
            if "FROM metadata.build_info" in sql:
                return "1\n" if self.build else "0\n"
            if "FROM pub.area" in sql:
                return "\n".join(self.areas) + "\n"
            if sql.startswith("SELECT station_key FROM pub.station"):
                return "\n".join(self.have) + "\n"
            if sql.startswith("SELECT count(*)"):
                return f"{self.dependents}\n"
            if "'station'" in sql:
                return "\n".join(self.lines) + "\n"
        return "BEGIN\nCOPY 3\nINSERT 0 3\n" + "\n".join(self.lines) + "\nROLLBACK\n"

    def scripts(self):
        return [d.decode("utf-8") for _, d in self.sent if d is not None]


@pytest.fixture
def files(tmp_path, monkeypatch):
    facts = tmp_path / "facts.jsonl"
    facts.write_text("\n".join(json.dumps(f) for f in FACTS) + "\n", encoding="utf-8")
    tiers = tmp_path / "tier_notes.json"
    tiers.write_text(json.dumps({"stations": TIERS}), encoding="utf-8")
    muni = tmp_path / "muni.json"
    muni.write_text(json.dumps({"version": 1, "stations": {"A/1": {"code": "13113", "name": "Shibuya"}}}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(loader.service_areas, "register_count", lambda: 3)
    return ["--run-id", "r1", "--facts", str(facts), "--tier-notes", str(tiers), "--municipality", str(muni)]


@pytest.fixture
def db(monkeypatch):
    recorder = Db()
    monkeypatch.setattr(apply_pub, "psql", recorder)
    return recorder


def test_the_dry_run_rehearses_in_a_transaction_that_rolls_back_and_prints_the_counts(db, files, capsys):
    assert loader.main(files) == 0
    (script,) = db.scripts()
    assert script.rstrip().endswith("ROLLBACK;") and chr(10) + "COMMIT;" not in script
    out = capsys.readouterr().out
    assert "3 stations; member-eligible 1, strict-eligible 0, reverse-eligible 1, load-eligible 1, with a capacity 2" in out and "dry run: nothing was written" in out


def test_the_apply_commits_after_the_rehearsal_and_reads_the_committed_tables_back(db, files, monkeypatch, capsys):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert loader.main(files + ["--apply"]) == 0
    first, second = db.scripts()
    assert first.rstrip().endswith("ROLLBACK;") and second.rstrip().endswith("COMMIT;")
    assert "the committed tables were read back and equal the rule's rows" in capsys.readouterr().out
    assert "primary_kv" not in second                                  # the voltage is another loader's; a re-run never touches it


def test_the_municipality_code_goes_beside_the_name_into_the_copy_block_and_the_read_back(db, files):
    assert loader.main(files) == 0
    (script,) = db.scripts()
    block = script.split("COPY st_in (", 1)[1]
    assert block.startswith(", ".join(loader.STATION_COLUMNS) + ")") and "municipality_code" in loader.STATION_COLUMNS
    assert chr(9).join(["A/1", "A", "one", "Shibuya", "13113"]) + chr(9) in block
    assert "municipality_code = EXCLUDED.municipality_code" in script and "coalesce(municipality_code, " in script


def test_a_municipality_entry_whose_code_is_not_five_digits_stops_before_anything_is_sent(files, monkeypatch):
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    muni = pathlib.Path(files[files.index("--municipality") + 1])
    muni.write_text(json.dumps({"version": 1, "stations": {"A/1": {"code": "131", "name": "Shibuya"}}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="5-digit code"):
        loader.main(files)


def test_values_go_as_escaped_copy_blocks_and_never_as_sql_text():
    rows = [{"station_key": "A/1", "utility": "A", "name": "a\\b\tc\nd\re", "municipality": None, "municipality_code": None, "operating_capacity_mw": 1.5, "operating_capacity_source": "opcap_mva",
             "rank_eligible_member": True, "reverse_eligible": False}]
    block = loader.copy_block(rows, loader.STATION_COLUMNS)
    assert block == "A/1\tA\ta\\\\b\\tc\\nd\\re\t\\N\t\\N\t1.5\topcap_mva\tt\tf\n"
    hostile = [fact("A/1", "A", "x'); DROP TABLE pub.station; --")]
    stations, internals = roster.build(hostile, {"A/1": entry()}, {}, {})
    script = loader.sql_text("r1", stations, internals, commit=False)
    assert "DROP TABLE" in script.split("COPY st_in")[1].split("\\.\n")[0] and "DROP TABLE" not in script.split("\\.\n")[2]      # only inside the COPY block


def test_writing_modes_need_the_opt_in_the_container_name_and_a_strict_run_id_before_anything_is_sent(files, monkeypatch):
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(files + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(files + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + files[2:])


def test_a_missing_build_record_or_missing_areas_or_a_stray_station_stops_it_before_any_write(files, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for kwargs, message in (({"build": False}, "metadata.build_info"), ({"areas": ()}, "pub.area first"), ({"areas": ("A",)}, "pub.area does not hold"),
                            ({"have": ("A/1", "Z/9")}, "not in the facts")):
        recorder = Db(**kwargs)
        monkeypatch.setattr(apply_pub, "psql", recorder)
        with pytest.raises(SystemExit, match=message):
            loader.main(files + ["--apply"])
        assert not recorder.scripts(), kwargs


def test_a_rehearsal_that_reads_back_other_than_the_rule_stops_before_the_commit(files, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    recorder = Db(tamper=(0, "one", "uno"))                               # the database echoes a row that is not the rule's
    monkeypatch.setattr(apply_pub, "psql", recorder)
    with pytest.raises(SystemExit, match="rehearsal read back"):
        loader.main(files + ["--apply"])
    assert len(recorder.scripts()) == 1                                   # only the rolled-back rehearsal was sent


def test_the_rollback_removes_the_roster_but_is_refused_while_another_table_holds_rows_for_the_run(files, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    busy = Db(dependents=5)
    monkeypatch.setattr(apply_pub, "psql", busy)
    with pytest.raises(SystemExit, match="other tables hold rows"):
        loader.main(["--run-id", "r1", "--rollback"])
    assert not busy.scripts()
    free = Db(dependents=0)
    monkeypatch.setattr(apply_pub, "psql", free)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = free.scripts()
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;") and "DELETE FROM pub.station WHERE run_id = 'r1'" in script


def test_real_values_print_as_postgresql_prints_them():
    assert [loader.format_real(v) for v in (40.0, 12.5, 5.5, 0.3, 1234.5, 66.0)] == ["40", "12.5", "5.5", "0.3", "1234.5", "66"]
    assert [loader.format_real(v, True) for v in (0.0, 2.0, 0.9772050238058398)] == ["0", "2", "0.9772050238058398"]      # radius_km is a double: no float32 rounding


def test_the_facts_query_is_read_only_names_the_register_basis_and_the_published_runs_and_reads_no_tier_or_voltage():
    sql = (REPO / "db" / "pub" / "station_roster_input.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert code.lstrip().startswith("BEGIN READ ONLY;") and code.rstrip().endswith("ROLLBACK;")
    assert "is_published" in code and "stage2_pvaware_fy2024_%" in code and "kind = 'master'" in code and "node_type = 'haihen'" in code
    assert "voltage_kv" not in code and "valid_tier" not in code and "canonical.demand" not in code
    assert 'ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"' in code        # the register station keeps the smallest estimate key: no dependence on row order
    assert not any(word in code.upper() for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "GRANT "))


def test_a_facts_line_without_series_fallback_stops_the_loader_and_the_dry_run_prints_the_counts_per_area(files, tmp_path, monkeypatch, capsys):
    old = tmp_path / "old_facts.jsonl"
    for key in ("series_fallback", "radius_km"):                                              # a facts file made before the ruling, or before the radius moved into the roster
        lines = [{k: v for k, v in f.items() if k != key} for f in FACTS]
        old.write_text(chr(10).join(json.dumps(x) for x in lines) + chr(10), encoding="utf-8")
        with pytest.raises(SystemExit, match="not a roster fact line"):
            loader.main(files[:2] + ["--facts", str(old)] + files[4:])
    monkeypatch.setattr(apply_pub, "psql", Db())
    assert loader.main(files) == 0
    out = capsys.readouterr().out
    assert "A: member 1, strict 0, series fallback 0 of which 0 taken out of the member set" in out and "B: member 0, strict 0, series fallback 0 of which 0" in out and "series fallback in all: 0, taken out of the member set: 0" in out


def test_the_area_counts_separate_the_fallback_stations_a_member_filter_would_have_kept_from_the_ones_it_would_not():
    """The ruling's numbers are 50 stations with the fact and 46 of them taken out of the member set (the other 4 are out for negative demand). The same split at small scale."""
    facts = [fact("A/1", "A", fallback=True, layer="z2"), fact("A/2", "A", fallback=True, layer="z2"), fact("A/3", "A", fallback=True, layer="z2", neg=True),
             fact("A/4", "A"), fact("B/1", "B", fallback=True, layer="z2"), fact("B/2", "B", fallback=True, layer="z2")]
    tiers = {f["key"]: entry() for f in facts}
    tiers["B/2"] = entry("shared")                                                           # a fallback station whose series is not its own anyway
    stations, internals = roster.build(facts, tiers, {}, {})
    assert loader.area_counts(facts, stations, internals, tiers) == [
        "A: member 1, strict 1, series fallback 3 of which 2 taken out of the member set",
        "B: member 0, strict 0, series fallback 2 of which 1 taken out of the member set",
        "series fallback in all: 5, taken out of the member set: 3"]
