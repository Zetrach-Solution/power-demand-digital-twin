"""The station roster built by dbt (#1524, epic #1395): the sources pub_inputs.station_roster, tier_notes and register_municipality, the stage
dbt/models/pub_build/stg_pub__station_roster.py (a Python model over dt/publish/station_roster.py and register_municipality.py), the models pub_station
and pub_station_internal (incremental merges on run_id and station_key), the tests of dbt/tests/pub_build/ and the migration that extends pub_build_w to
both tables. dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, each merge as dbt-duckdb's
merge strategy writes it from the model's merge_clauses, and the Python model is called with a DuckDB session and the files read as its sources read them.

Parity: the stage's rows are the retired loader's, db/pub/load_station_roster.py with dt/publish/station_roster.py at BASE (read_facts, read_tier_notes,
build and the read-back's expected_lines), on the loader test's fixture and on a corpus of every branch of the rule: the same rows, count and
md5-of-md5s fingerprint (make_snapshot.fingerprint_sql's, over the columns the roster writes), and the same refusals. Both files are read from git; a
clone without BASE skips."""
import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import jinja2
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "db" / "flyway"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from pub_build_role import before_series  # noqa: E402
from test_dbt_project import _Refused, _schema_for  # noqa: E402

from dt.publish import register_municipality  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__station_roster.py"
STATION = DBT / "models" / "pub_build" / "pub_station.sql"
INTERNAL = DBT / "models" / "pub_build" / "pub_station_internal.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__station_roster_stops.sql"
KV_STOPS = DBT / "tests" / "pub_build" / "stg_pub__station_primary_kv_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_station_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612222000_station_roster_build.sql"
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
PUB = VARS["pub_target"]
BASE = "56c86ad270d7343d0cfa6cad90a732859afe2cfd"                              # main before #1524 deleted the loader


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__station_roster", STAGE)
RULES = (str(DBT / PUB["station_roster_file"]), str(DBT / PUB["register_municipality_file"]))


def fact(key, utility, name="n", opcap=40.0, layer="z1", neg=False, fallback=False, radius=0.9772050238058398):
    return {"key": key, "utility": utility, "name": name, "opcap_mva": opcap, "layer": layer, "neg_gross": neg, "series_fallback": fallback, "radius_km": radius}


def entry(series="own", tier="T3_proxy"):
    return {"series": series, "tier_code": tier}


# the retired loader test's fixture, and a corpus of every branch of the rule and every kind of value
FIXTURE = ([fact("A/1", "A", "one", 40.0, "z1"), fact("A/2", "A", "two", None, "z2", True), fact("B/1", "B", "three", 5.5, "z1s")],
           {"A/1": entry("own", "T1_measured"), "A/2": entry("own", "T3_proxy"), "B/1": entry("shared", None)},
           {"A/1": {"code": "13113", "name": "Shibuya"}})
CORPUS = ([fact("TEPCO/1", "TEPCO", "a\\b", 0.3), fact("TEPCO/10", "TEPCO", "x'); drop table pub.station; --", 1234.5, "z1s", radius=0.0),
           fact("TEPCO/2", "TEPCO", "".join(chr(c) for c in (0x6E0B, 0x8C37)), 12.345678, "z2", fallback=True), fact("TEPCO/3", "TEPCO", "c", 0, "z2", neg=True),
           fact("KANSAI/1", "KANSAI", "d", -3, "z1", radius=17.25), fact("KANSAI/2", "KANSAI", "e", 66.0, "z1"), fact("KANSAI/3", "KANSAI", "f", 0.1, "z1s", True),
           fact("KANSAI/4", "KANSAI", "g", 99999.9, "z2", radius=3.3333333333333335)],
          {"TEPCO/1": entry(), "TEPCO/10": entry("own", "T1_measured"), "TEPCO/2": entry("own", "T1_measured"), "TEPCO/3": entry("not_available", None),
           "KANSAI/1": entry("own", "T2_aggregate"), "KANSAI/2": entry("shared", "T3_proxy"), "KANSAI/3": entry("own", "T3_proxy"), "KANSAI/4": entry()},
          {"TEPCO/1": {"code": "13113", "name": "Shibuya"}, "KANSAI/2": {"code": "27204", "name": "Ikeda"}, "KANSAI/4": {"code": "28585", "name": "Ikeda"},
           "OTHER/9": {"code": "01101", "name": "Chuo"}})


def write(tmp, facts, tiers, municipality, facts_text=None):
    paths = (tmp / "station_roster_input.jsonl", tmp / "tier_notes.json", tmp / "register_municipality.json")
    paths[0].write_text(facts_text if facts_text is not None else "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8")
    paths[1].write_text(json.dumps({"stations": tiers}), encoding="utf-8")
    paths[2].write_text(json.dumps({"version": 1, "stations": municipality}, ensure_ascii=False), encoding="utf-8")
    return paths


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The retired loader and the rule as they were at BASE, imported from copies of their files."""
    folder, out = tmp_path_factory.mktemp("base"), {}
    for name, path in (("loader", "db/pub/load_station_roster.py"), ("rule", "dt/publish/station_roster.py")):
        got = git("show", f"{BASE}:{path}")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        (folder / f"{name}_at_base.py").write_text(got.stdout, encoding="utf-8")
        out[name] = _load(f"station_roster_{name}_at_base", folder / f"{name}_at_base.py")
    return types.SimpleNamespace(**out)


def source_tables():
    (src,) = [s for s in props()["sources"] if s["name"] == "pub_inputs"]
    return {t["name"]: t for t in src["tables"]}


def props():
    return yaml.safe_load(PROPS.read_text(encoding="utf-8"))


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self):
        self.seen = {}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return dict(zip(("station_roster_file", "register_municipality_file"), RULES, strict=True))[name]


def run_stage(paths, session=None, coverage="3", asked=None):
    """The Python model called as dbt calls it: each source is its external_location rendered with the files in the environment, and
    stg_pub__key_number a table holding stations.headline."""
    session = session or duckdb.connect()
    env = dict(zip(("PGDT_PUB_ROSTER_INPUT", "PGDT_PUB_TIER_NOTES", "PGDT_PUB_MUNICIPALITY"), map(str, paths), strict=True))
    session.execute("create or replace table key_number_stage (key varchar, value varchar)")
    session.executemany("insert into key_number_stage values (?, ?)", [("stations.headline", coverage), ("stations.estimated", "1")])

    def source(name, table):
        (asked if asked is not None else []).append((name, table))
        location = jinja2.Environment().from_string(source_tables()[table]["config"]["meta"]["external_location"]).render(env_var=lambda k, d="": env.get(k, d))
        return session.sql(f"select * from {location}")

    config = Config()
    relation = stage.model(types.SimpleNamespace(config=config, source=source, ref=lambda name: session.table("key_number_stage")), session)
    return relation, config


def stage_dicts(relation):
    columns = stage.STATION_COLUMNS + stage.INTERNAL_COLUMNS
    out = [dict(zip(columns, row, strict=True)) for row in relation.fetchall()]
    return out, [{"station_key": r["station_key"]} | {c: r[c] for c in stage.INTERNAL_COLUMNS} for r in out]


def old_rows(base, paths):
    facts = base.loader.read_facts(paths[0])
    tiers, _sha = base.loader.read_tier_notes(paths[1])
    keys = {f["key"] for f in facts}
    return base.rule.build(facts, tiers, register_municipality.load(paths[2], keys), register_municipality.load_codes(paths[2], keys))


def fingerprint(lines, prefix, run="r1"):
    """(count, md5 of the sorted md5s of each row's text) as make_snapshot.fingerprint_sql computes it in Postgres, over (run_id and the columns the
    roster writes), the row text as record_out writes it: a null is an empty field, a boolean t or f, a real as PostgreSQL prints it."""
    def field(v):
        v = {"\\N": None, "true": "t", "false": "f"}.get(v, v)
        if v is None:
            return ""
        if v == "" or any(c in v for c in '"\\(),') or any(c.isspace() for c in v):
            return '"' + v.replace("\\", "\\\\").replace('"', '""') + '"'
        return v
    rows = [line.split("\t")[1:] for line in lines if line.startswith(prefix + "\t")]
    md5s = sorted(hashlib.md5(("(" + ",".join(field(v) for v in [run, *r]) + ")").encode("utf-8")).hexdigest() for r in rows)
    return len(md5s), hashlib.md5("".join(md5s).encode("ascii")).hexdigest()


# ---- parity with the retired loader -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", [FIXTURE, CORPUS], ids=["loader_fixture", "rule_corpus"])
def test_the_stage_is_the_retired_loaders_rows_on_its_fixture_and_on_every_branch_of_the_rule(case, base, tmp_path):
    paths = write(tmp_path, *case)
    want = base.loader.expected_lines(*old_rows(base, paths))
    relation, _ = run_stage(paths, coverage=str(len(case[0])))
    got = base.loader.expected_lines(*stage_dicts(relation))                     # the read-back's text: a real as PostgreSQL prints a real
    assert set(got) ^ set(want) == set() and len(got) == len(want) == 2 * len(case[0])
    assert got == want                                                            # the same order too: byte order of the key
    for prefix in ("station", "internal"):
        assert fingerprint(got, prefix) == fingerprint(want, prefix)


def test_the_corpus_reaches_every_reason_and_both_sides_of_every_flag(tmp_path):
    stations, internals = stage_dicts(run_stage(write(tmp_path, *CORPUS), coverage="8")[0])
    assert {i["ineligible_reason"] for i in internals} == {None, "no-own-series", "no-covariates", "compared-with-measurements", "negative-demand"}
    for rows, flags in ((stations, ("rank_eligible_member", "reverse_eligible")), (internals, ("rank_eligible_strict", "load_eligible"))):
        assert all({r[f] for r in rows} == {True, False} for f in flags)
    assert {s["operating_capacity_mw"] is None for s in stations} == {True, False} and {s["municipality"] is None for s in stations} == {True, False}


@pytest.mark.parametrize("body", ["not json\n", json.dumps(["A/1", "A"]) + "\n", "7\n", json.dumps({"key": "A/1"}) + "\n",
                                  json.dumps({k: v for k, v in fact("A/1", "A").items() if k != "series_fallback"}) + "\n",
                                  json.dumps({k: v for k, v in fact("A/1", "A").items() if k != "radius_km"}) + "\n"])
def test_the_stage_refuses_every_facts_line_the_retired_loader_refused(body, base, tmp_path):
    paths = write(tmp_path, [], {}, {"A/1": {"code": "13113", "name": "x"}}, facts_text=body)
    with pytest.raises(SystemExit, match="not a roster fact line"):
        base.loader.read_facts(paths[0])
    with pytest.raises(ValueError, match="line 1: not a roster fact line"):
        stage.rows(body.splitlines(), paths[1].read_text(encoding="utf-8"), str(paths[2]), 1, *RULES)


@pytest.mark.parametrize("text", ["not json", json.dumps({"tiers": {}})])
def test_the_stage_refuses_every_tier_file_the_retired_loader_refused(text, base, tmp_path):
    path = tmp_path / "tier_notes.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit, match="not a tier file"):
        base.loader.read_tier_notes(path)
    with pytest.raises(ValueError, match="not a tier file"):
        stage.rows([json.dumps(fact("A/1", "A"))], text, str(path), 1, *RULES)


def test_every_stop_of_the_rule_stops_the_stage_with_the_rules_words(base, tmp_path):
    facts, tiers, municipality = FIXTURE
    cases = [(facts, tiers, 4), (facts, {k: v for k, v in tiers.items() if k != "B/1"}, 3), (facts, {**tiers, "Z/9": entry()}, 3),
             (facts + [facts[0]], tiers, 3), ([fact("A/1", "B")], {"A/1": entry()}, 1), ([fact("A/1", "A", name="")], {"A/1": entry()}, 1),
             ([fact("A/1", "A", name="a\tb")], {"A/1": entry()}, 1), ([fact("A/1", "A", layer=None)], {"A/1": entry()}, 1)]
    for case_facts, case_tiers, coverage in cases:
        lines = [json.dumps(f) for f in case_facts]
        found = base.rule.problems(case_facts, case_tiers, {f["utility"] for f in case_facts}, coverage)
        assert found, case_facts
        with pytest.raises(ValueError, match="unfit to build") as stop:
            stage.rows(lines, json.dumps({"stations": case_tiers}), str(write(tmp_path, [], {}, municipality)[2]), coverage, *RULES)
        assert all(p in str(stop.value) for p in found)


def test_a_municipality_code_that_is_not_five_digits_and_a_file_of_another_basis_stop_the_stage(tmp_path):
    facts, tiers, _ = FIXTURE
    for municipality, message in (({"A/1": {"code": "131", "name": "Shibuya"}}, "5-digit code"), ({"Z/1": {"code": "13113", "name": "x"}}, "another basis")):
        paths = write(tmp_path, facts, tiers, municipality)
        with pytest.raises(ValueError, match=message):
            stage.rows(paths[0].read_text(encoding="utf-8").splitlines(), paths[1].read_text(encoding="utf-8"), str(paths[2]), 3, *RULES)


def test_the_headline_is_one_integer_of_the_key_numbers():
    assert stage.headline(["5968"]) == 5968
    for values in ([], ["5968", "5968"], ["5968.0"], [None]):
        with pytest.raises(ValueError, match="stations.headline"):
            stage.headline(values)


# ---- the Python model and its sources -----------------------------------------------------------------------------------------------------------

def test_the_python_model_reads_its_three_sources_and_the_headline_and_returns_both_tables_columns(tmp_path):
    asked = []
    relation, config = run_stage(write(tmp_path, *FIXTURE), asked=asked)
    assert sorted(asked) == [("pub_inputs", "register_municipality"), ("pub_inputs", "station_roster"), ("pub_inputs", "tier_notes")]
    assert config.seen == {"materialized": "table", "database": "memory"} and "database='memory'" in STAGE.read_text(encoding="utf-8")
    assert relation.columns == list(stage.STATION_COLUMNS + stage.INTERNAL_COLUMNS)
    assert {c: str(t) for c, t in zip(relation.columns, relation.types, strict=True)}["operating_capacity_mw"] == "FLOAT"
    assert [r[:5] for r in relation.fetchall()] == [("A/1", "A", "one", "Shibuya", "13113"), ("A/2", "A", "two", None, None), ("B/1", "B", "three", None, None)]
    with pytest.raises(ValueError, match="published register coverage is 4"):
        run_stage(write(tmp_path, *FIXTURE), coverage="4")
    cfg = next(m["config"] for m in props()["models"] if m["name"] == "stg_pub__station_roster")
    for key in ("station_roster_file", "register_municipality_file"):
        assert cfg[key] == "{{ var('pub_target')." + key + " }}"
    assert [pathlib.Path(p).resolve() for p in RULES] == [REPO / "dt" / "publish" / "station_roster.py", REPO / "dt" / "publish" / "register_municipality.py"]


def test_the_stage_and_its_rules_import_nothing_but_the_standard_library():
    for path in (STAGE, *map(pathlib.Path, RULES)):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names), (path.name, imported - set(sys.stdlib_module_names))
    text = STAGE.read_text(encoding="utf-8")
    assert not re.search(r"\{[{%#]|[#}%]\}", text)          # one of dbt's render characters and dbt parse renders it as Jinja, which drops its last newline


def test_the_sources_are_the_pub_targets_alone_and_read_the_files_the_environment_names():
    tables = source_tables()
    assert {k: tables[k]["config"]["meta"]["external_location"] for k in ("station_roster", "tier_notes", "register_municipality")} == {
        "station_roster": "read_ndjson_objects('{{ env_var('PGDT_PUB_ROSTER_INPUT', '') }}')",
        "tier_notes": "read_text('{{ env_var('PGDT_PUB_TIER_NOTES', '') }}')",
        "register_municipality": "read_text('{{ env_var('PGDT_PUB_MUNICIPALITY', '') }}')"}
    assert "station_roster_input.sql" in tables["station_roster"]["description"] and "pgdt_ops_ro" in tables["station_roster"]["description"]


# ---- the models and their tests, compiled and run in DuckDB -------------------------------------------------------------------------------------

class CompilerError(Exception):
    pass


CALENDAR = jinja2.Environment().from_string((DBT / "macros" / "fiscal_calendar.sql").read_text(encoding="utf-8")).module   # the project's macro, as dbt offers it


def compiled(path, refs, run="r1", incremental=True, captured=None):
    def config(**kw):
        (captured if captured is not None else {}).update(kw)
        return ""
    return jinja2.Environment().from_string(path.read_text(encoding="utf-8")).render(
        fiscal_year_hours=CALENDAR.fiscal_year_hours, pub_run_fiscal_year=CALENDAR.pub_run_fiscal_year,
        var=VARS.__getitem__, config=config, ref=refs.get, env_var=lambda k, d="": {PUB["run_id_var"]: run}.get(k, d),
        is_incremental=lambda: incremental, execute=True, modules=types.SimpleNamespace(re=re),
        exceptions=types.SimpleNamespace(raise_compiler_error=lambda m: (_ for _ in ()).throw(CompilerError(m))))


REFS = {"stg_pub__station_roster": "stg_pub__station_roster", "stg_pub__station_primary_kv": "stg_pub__station_primary_kv",
        "pub_station": "pgdt_pub.pub.station", "pub_station_internal": "pgdt_pub.pub_internal.station_internal", "pub_area": "pgdt_pub.pub.area"}
MODELS = {"pub_station": (STATION, "pgdt_pub.pub.station"), "pub_station_internal": (INTERNAL, "pgdt_pub.pub_internal.station_internal")}


def model_config(name):
    captured = {}
    compiled(MODELS[name][0], REFS, captured=captured)
    return captured | next(m["config"] for m in props()["models"] if m["name"] == name)


def merge_sql(target, source, config):
    """The statement dbt-duckdb's merge strategy runs for the model's config: the unique key as the join, then each clause of merge_clauses. The models
    use an explicit update and an insert by name alone; any other clause fails here, so a change to the clauses is a change to this test."""
    on = " and ".join(f"DBT_INTERNAL_SOURCE.{k} = DBT_INTERNAL_DEST.{k}" for k in config["unique_key"])
    parts = [f"merge into {target} as DBT_INTERNAL_DEST using {source} as DBT_INTERNAL_SOURCE on ({on})"]
    for clause in config["merge_clauses"]["when_matched"]:
        assert set(clause) == {"action", "mode", "update"} and (clause["action"], clause["mode"]) == ("update", "explicit"), clause
        parts.append("when matched then update set " + ", ".join(f"{c} = {e}" for c, e in clause["update"].items()))
    for clause in config["merge_clauses"]["when_not_matched"]:
        assert clause == {"action": "insert", "mode": "by_name"}, clause
        parts.append("when not matched then insert by name")
    return "\n".join(parts)


STATION_TYPES = {"operating_capacity_mw": "real", "rank_eligible_member": "boolean", "reverse_eligible": "boolean", "primary_kv": "integer"}
INTERNAL_TYPES = {"rank_eligible_strict": "boolean", "load_eligible": "boolean", "radius_km": "double"}
STATION_COLUMNS = ("run_id", *stage.STATION_COLUMNS, "primary_kv")
INTERNAL_COLUMNS = ("run_id", "station_key", *stage.INTERNAL_COLUMNS)


def database(tmp_path):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it, the two stages built, and two runs: r0 (another run, whole) and r1
    (the run being built), which holds one station already, with values the stage changes."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "pub_internal"):
        con.execute(f"create schema pgdt_pub.{schema}")
    for table, columns, kinds in (("pub.station", STATION_COLUMNS, STATION_TYPES), ("pub_internal.station_internal", INTERNAL_COLUMNS, INTERNAL_TYPES)):
        con.execute(f"create table pgdt_pub.{table} (" + ", ".join(f"{c} {kinds.get(c, 'varchar')}" for c in columns) + ", primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.area (run_id varchar, utility varchar)")
    con.execute("insert into pgdt_pub.pub.area values ('r0', 'A'), ('r0', 'B'), ('r1', 'A'), ('r1', 'B')")
    run_stage(write(tmp_path, *FIXTURE), session=con)
    con.execute("create table stg_pub__station_roster as select * from stg_pub__station_roster_rows")
    con.execute("create table stg_pub__station_primary_kv (station_key varchar, pri_kv varchar, primary_kv integer)")
    con.execute("insert into stg_pub__station_primary_kv values ('A/1', '66kV', 66), ('A/2', '110kV/66kV', null), ('B/1', '22kV', 22)")
    con.execute("insert into pgdt_pub.pub.station select 'r0', " + ", ".join(stage.STATION_COLUMNS) + ", 7 from stg_pub__station_roster")
    con.execute("insert into pgdt_pub.pub_internal.station_internal select 'r0', station_key, " + ", ".join(stage.INTERNAL_COLUMNS) + " from stg_pub__station_roster")
    con.execute("insert into pgdt_pub.pub.station select 'r1', station_key, utility, 'stale', municipality, municipality_code, 1.5, 'opcap_mva', false, false, 99"
                " from stg_pub__station_roster where station_key = 'A/1'")
    con.execute("insert into pgdt_pub.pub_internal.station_internal values ('r1', 'A/1', 'T3', 'z2', 'shared', null, true, true, 5.0)")
    return con


def run_models(con, run="r1"):
    for name, (path, target) in MODELS.items():
        con.execute(f"create or replace temp table {name}__dbt_tmp as " + compiled(path, REFS, run))
        con.execute(merge_sql(target, f"{name}__dbt_tmp", model_config(name)))


def tables(con):
    return [con.execute(f"select * from pgdt_pub.{t} order by run_id, station_key").fetchall() for t in ("pub.station", "pub_internal.station_internal")]


def test_the_merge_inserts_and_updates_the_named_runs_roster_alone_and_a_second_build_changes_nothing(tmp_path):
    con = database(tmp_path)
    before = tables(con)
    assert con.execute(compiled(STOPS, REFS)).fetchall() == [] and con.execute(compiled(KV_STOPS, REFS)).fetchall() == []
    assert con.execute(compiled(SERVED, REFS)).fetchall() != []                                         # r1 is not the stage yet
    run_models(con)
    after = tables(con)
    for old, new in zip(before, after, strict=True):
        assert [r for r in new if r[0] == "r0"] == [r for r in old if r[0] == "r0"]                    # the other run, whole
        assert len([r for r in old if r[0] == "r1"]) == 1 and len([r for r in new if r[0] == "r1"]) == 3  # two inserted
    a1 = next(r for r in after[0] if r[:2] == ("r1", "A/1"))
    assert (a1[3], a1[6], a1[-1]) == ("one", 40.0, 66)                                                 # and the one there updated, primary_kv with it
    assert next(r for r in after[1] if r[:2] == ("r1", "A/1"))[2:] == ("T1", "z1", "own", "compared-with-measurements", False, True, 0.9772050238058398)
    assert con.execute(compiled(SERVED, REFS)).fetchall() == []
    run_models(con)
    assert tables(con) == after


def test_the_stops_catch_a_stray_station_and_an_area_the_run_does_not_hold_and_the_served_test_a_difference(tmp_path):
    con = database(tmp_path)
    con.execute("insert into pgdt_pub.pub.station (run_id, station_key, utility, name) values ('r1', 'Z/9', 'Z', 'z')")
    con.execute("delete from pgdt_pub.pub.area where run_id = 'r1' and utility = 'B'")
    assert sorted(con.execute(compiled(STOPS, REFS)).fetchall()) == [("a station is in an area the run's pub.area does not hold", "B/1"),
                                                                     ("the run's pub.station holds a station the roster does not", "Z/9")]
    con = database(tmp_path)
    run_models(con)
    con.execute("update pgdt_pub.pub.station set primary_kv = 6 where run_id = 'r1' and station_key = 'A/1'")
    con.execute("update pgdt_pub.pub_internal.station_internal set radius_km = 1 where run_id = 'r1' and station_key = 'B/1'")
    assert sorted(con.execute(compiled(SERVED, REFS)).fetchall()) == [("pub.station: served, not staged", "A/1"), ("pub.station: staged, not served", "A/1"),
                                                                      ("station_internal: served, not staged", "B/1"), ("station_internal: staged, not served", "B/1")]
    con.execute("insert into pgdt_pub.pub_internal.station_internal (run_id, station_key) values ('r1', 'Z/9')")
    assert ("station_internal holds another number of stations than the roster", None) in con.execute(compiled(SERVED, REFS)).fetchall()


def test_the_primary_voltage_stops_read_the_roster_stage(tmp_path):
    con = database(tmp_path)
    con.execute("delete from stg_pub__station_primary_kv where station_key = 'B/1'")
    con.execute("update stg_pub__station_primary_kv set primary_kv = 0 where station_key = 'A/1'")
    con.execute("insert into stg_pub__station_primary_kv values ('Z/9', '66kV', 66)")
    assert sorted(con.execute(compiled(KV_STOPS, REFS)).fetchall()) == [("a primary_kv entry is for a station that is not published", "Z/9"),
                                                                        ("a primary_kv that is not a positive integer", "A/1"),
                                                                        ("a published station has no primary_kv entry", "B/1")]


def test_the_models_merge_on_the_run_and_the_station_never_create_their_table_and_write_where_the_guard_admits():
    for name, alias in (("pub_station", "station"), ("pub_station_internal", "station_internal")):
        config = model_config(name)
        assert (config["materialized"], config["incremental_strategy"], config["unique_key"], config["alias"]) == ("incremental", "merge", ["run_id", "station_key"], alias)
        assert config["full_refresh"] is False and "on_schema_change" not in config and "contract" not in config
        assert set(config["merge_clauses"]["when_matched"][0]["update"]) == set((STATION_COLUMNS if alias == "station" else INTERNAL_COLUMNS)[2:])
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(MODELS[name][0], REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(MODELS[name][0], REFS, run="r1'; drop")
    assert model_config("pub_station_internal")["schema"] == PUB["internal_schema"] == "pub_internal" and "schema" not in model_config("pub_station")
    # dbt names the schema of a disabled node too when it parses: the folder is off but on pub (dbt_project.yml), so a parse of any other target
    # meets the model and must not stop (#1527: the bundle's `dbt parse` on dev did)
    for target in ("pub", "dev", "prod", "ci", "ci_read", "lake", "estimate"):
        assert _schema_for(target, custom="pub_internal", fqn=("pgdt", "pub_build", "pub_station_internal")) == "pub_internal", target
    for kw in ({"fqn": ("pgdt", "substation_pv", "x")}, {"fqn": ("pgdt", "reader_views", "x")}, {"fqn": ("pgdt", "pub_build", "x"), "package": "dbt_utils"},
               {"fqn": ("pgdt", "pub_build", "x"), "resource_type": "seed"}):
        for target in ("pub", "prod"):
            with pytest.raises(_Refused, match="a model writes only its target's schema"):
                _schema_for(target, custom="pub_internal", **kw)
    with pytest.raises(_Refused, match="a model writes only its target's schema"):
        _schema_for("pub", custom="pub", fqn=("pgdt", "pub_build", "pub_station_internal"))     # the internal schema alone, not any name


# ---- the COPY helpers, moved unchanged into apply_pub ---------------------------------------------------------------------------------------------

def test_the_copy_helpers_escape_and_print_reals_as_the_loader_did(base):
    rows = [{"a": "x\\y\tz\nw\rv", "b": None, "c": True, "d": False, "e": 1.5}]
    assert apply_pub.copy_block(rows, "abcde") == base.loader.copy_block(rows, "abcde") == "x\\\\y\\tz\\nw\\rv\t\\N\tt\tf\t1.5\n"
    assert [apply_pub.format_real(v) for v in (40.0, 12.5, 5.5, 0.3, 1234.5, 66.0)] == ["40", "12.5", "5.5", "0.3", "1234.5", "66"]
    assert [apply_pub.format_real(v, True) for v in (0.0, 2.0, 0.9772050238058398)] == ["0", "2", "0.9772050238058398"]      # radius_km is a double


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612222201 (#1549) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612222000" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612222201"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612222201_area_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    # a later warehouse migration's pull request bounds this to the versions below its own: 202612222100 (#1542) came after it
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612222100) < 202612222000
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_insert_and_the_written_columns_never_delete_and_replaces_the_trigger_on_the_existing_function():
    station = ", ".join(STATION_COLUMNS[2:-1])
    assert re.findall(r"(?m)^GRANT .*$", CODE) == [
        "GRANT USAGE ON SCHEMA pub_internal TO pub_build_w;", "GRANT SELECT ON pub.area TO pub_build_w;", "GRANT INSERT ON pub.station TO pub_build_w;",
        f"GRANT UPDATE ({station}) ON pub.station TO pub_build_w;", "GRANT SELECT, INSERT ON pub_internal.station_internal TO pub_build_w;",
        f"GRANT UPDATE ({', '.join(INTERNAL_COLUMNS[2:])}) ON pub_internal.station_internal TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    assert "metadata.build_definition TO" not in FLAT
    for table, trigger in (("pub.station", "station"), ("pub_internal.station_internal", "station_internal")):
        assert (f"CREATE TRIGGER {trigger}_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {table} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert (FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("DROP TRIGGER station_build_refuses_sealed_run ON pub.station;")
            < FLAT.index("CREATE TRIGGER") < FLAT.index("RESET ROLE;"))


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_four_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    later = {("pub.area", "INSERT"), ("pub.area", "UPDATE")} | {("pub.station_series", "SELECT"), ("metadata.build_definition", "INSERT")} | {("pub.station_typical", "SELECT"), ("pub.station_typical", "INSERT"), ("pub.station_typical", "UPDATE")} | {("pub.service_area", "SELECT"), ("pub.service_area", "INSERT"), ("pub.service_area", "UPDATE")} | {(t, p) for t in ("pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT", "UPDATE")}   # 202612222201, 202612222300, 202612230100, 202612230300, 202612230400, 202612230500
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - later
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in ("pub.area", "pub.station_typical", "pub.service_area", "pub.frames", "pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for c in cs}
    assert "a.attname IN ('run_id', 'station_key')" in tail and set(role["usage"]) == {"pub", "metadata", "pub_internal"}
    assert "unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal'])" in tail and "tgenabled = 'O'" in tail
    reversal = " ".join(line.removeprefix("--").strip() for line in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER station_internal_build_refuses_sealed_run ON pub_internal.station_internal;", "DROP TRIGGER station_build_refuses_sealed_run ON pub.station;",
                 "REVOKE ALL ON pub_internal.station_internal FROM pub_build_w;", "REVOKE INSERT ON pub.station FROM pub_build_w;",
                 "REVOKE USAGE ON SCHEMA pub_internal FROM pub_build_w;", "REVOKE SELECT ON pub.area FROM pub_build_w;"):
        assert step in reversal, step
