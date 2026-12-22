"""pub.station.primary_kv set by dbt (#1504, epic #1395): the source pub_inputs.station_primary_kv, the stage dbt/models/pub_build/stg_pub__station_primary_kv.py
(a Python model over dt/publish/station_search.py), the model pub_station_primary_kv (an incremental merge that sets the one column), the tests of
dbt/tests/pub_build/ and the migration that extends pub_build_w to the column. dbt is not in the engine's lock, so the SQL files are compiled here the way
dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy writes it from the model's merge_clauses, and the Python model is called with
a DuckDB session and the export read as its source reads it.

Parity: the stage's rows are the retired loader's, db/pub/load_station_primary_kv.py at the commit before it was deleted ({key: parse_primary_kv(text)}
over its read_input), on the loader test's fixture and on a corpus of every pri_kv form the rule's docstrings name: the same rows, count and
md5-of-md5s fingerprint (make_snapshot.fingerprint_sql's), and the same refusals. The loader is read from git; a clone without that commit skips."""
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
import apply_pub  # noqa: E402
import migrate  # noqa: E402

from dt.publish import station_search  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__station_primary_kv.py"
MODEL = DBT / "models" / "pub_build" / "pub_station_primary_kv.sql"
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__station_primary_kv_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_station_primary_kv_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612221500_station_primary_kv_build.sql"
EXPORT_SQL = REPO / "db" / "pub" / "station_primary_kv_input.sql"
RULE = REPO / "dt" / "publish" / "station_search.py"
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
LOADER_COMMIT = "7afc748d7ed0b269bb8f656b9662e1b94865e6ff"                       # main before #1504 deleted the loader
LOADER_PATH = "db/pub/load_station_primary_kv.py"


def _stage():
    spec = importlib.util.spec_from_file_location("stg_pub__station_primary_kv", STAGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _stage()


def u(*codes):
    return "".join(chr(c) for c in codes)


FIXTURE = [{"key": "A/1", "pri_kv": "66kV"}, {"key": "A/2", "pri_kv": "110kV/66kV"}, {"key": "A/3", "pri_kv": u(0x4E0D, 0x660E)}, {"key": "B/1", "pri_kv": "22kV"}]
FORMS = ["66kV", "154kV", "22kV", "500kV", "110kV/66kV", "66kV/22kV", "154kV/6kV", "6.6kV", "0kV", "00kV", "066kV", "66 kV", " 66kV ", "66KV", "66kv", "66Kv",
         u(0x3000) + "66kV" + u(0x3000), "66" + u(0x3000) + "kV", u(0xA0) + "66kV", u(0x2003) + "66kV", "66kV" + u(0x2009), "\t66kV\n",
         u(0xFF16, 0xFF16) + "kV", "66" + u(0xFF4B, 0xFF36), u(0x4E0D, 0x660E), u(0x8981, 0x78BA, 0x8A8D), u(0x8ABF, 0x67FB, 0x4E2D), "-", "kV", "66", "66kVA",
         "66kV,22kV", "", None]
CORPUS = [{"key": f"{area}/{n}", "pri_kv": text} for n, text in enumerate(FORMS) for area in ("TEPCO",)] + [{"key": u(0x6771, 0x4EAC) + "/1", "pri_kv": "66kV"}]


def write(path, objects):
    path.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objects), encoding="utf-8")
    return path


def export_lines(path):
    """The export's lines as the source hands them over: read_ndjson_objects, one JSON text per line."""
    return [r[0] for r in duckdb.connect().sql(f"select * from read_ndjson_objects('{path}')").fetchall()]


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)


@pytest.fixture(scope="module")
def loader(tmp_path_factory):
    """The retired loader as it was at LOADER_COMMIT, imported from a copy of its file."""
    got = git("show", f"{LOADER_COMMIT}:{LOADER_PATH}")
    if got.returncode != 0:
        pytest.skip(f"this clone does not hold {LOADER_COMMIT}")
    path = tmp_path_factory.mktemp("loader") / "load_station_primary_kv_at_base.py"
    path.write_text(got.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("load_station_primary_kv_at_base", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fingerprint(values, run="r1"):
    """(count, md5 of the sorted md5s of each row's text) as make_snapshot.fingerprint_sql computes it in Postgres, over (run_id, station_key, primary_kv),
    the row text as record_out writes it (a null is an empty field)."""
    def field(v):
        if v is None:
            return ""
        v = str(v)
        if v == "" or any(c in v for c in '"\\(),') or any(c.isspace() for c in v):
            return '"' + v.replace("\\", "\\\\").replace('"', '""') + '"'
        return v
    md5s = sorted(hashlib.md5(("(" + ",".join(field(v) for v in (run, k, pk)) + ")").encode("utf-8")).hexdigest() for k, pk in values.items())
    return len(md5s), hashlib.md5("".join(md5s).encode("ascii")).hexdigest()


# ---- parity with the retired loader -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("objects", [FIXTURE, CORPUS], ids=["loader_fixture", "pri_kv_corpus"])
def test_the_stage_is_the_retired_loaders_values_on_its_fixture_and_on_every_pri_kv_form(objects, loader, tmp_path):
    path = write(tmp_path / "in.jsonl", objects)
    old = {k: station_search.parse_primary_kv(t) for k, t in loader.read_input(path).items()}
    got = stage.rows(export_lines(path), RULE)
    new = {k: pk for k, _t, pk in got}
    assert set(new.items()) ^ set(old.items()) == set() and len(new) == len(old) == len(objects)
    assert fingerprint(new) == fingerprint(old)
    assert [k for k, _t, _pk in got] == sorted(old, key=lambda k: k.encode("utf-8")) and {k: t for k, t, _pk in got} == loader.read_input(path)


def test_the_corpus_holds_numbers_and_nulls_and_never_takes_the_first_token_of_a_compound(tmp_path):
    got = {k: pk for k, _t, pk in stage.rows(export_lines(write(tmp_path / "in.jsonl", CORPUS)), RULE)}
    by_text = {o["pri_kv"]: got[o["key"]] for o in CORPUS}
    assert by_text["66kV"] == 66 and by_text["066kV"] == 66 and by_text[u(0x3000) + "66kV" + u(0x3000)] == 66 and by_text["66KV"] == 66
    assert all(by_text[t] is None for t in ("110kV/66kV", "6.6kV", "0kV", "00kV", "", None, u(0x4E0D, 0x660E), "66"))
    assert 0 < sum(v is None for v in got.values()) < len(got)


@pytest.mark.parametrize("body", [
    "not json\n", json.dumps({"key": "A/1"}) + "\n", json.dumps({"key": "A/1", "pri_kv": 66}) + "\n", json.dumps({"key": "A/1", "pri_kv": ["66kV"]}) + "\n",
    json.dumps({"key": "A/1", "pri_kv": None}) + "\n" + json.dumps({"key": "A/1", "pri_kv": "66kV"}) + "\n", json.dumps({"key": "", "pri_kv": "66kV"}) + "\n",
    json.dumps({"key": "A\t1", "pri_kv": "66kV"}) + "\n", json.dumps({"key": "A\n1", "pri_kv": "66kV"}) + "\n", json.dumps({"key": "A\r1", "pri_kv": "66kV"}) + "\n",
    json.dumps({"key": "A\\1", "pri_kv": "66kV"}) + "\n", json.dumps({"key": 7, "pri_kv": "66kV"}) + "\n", json.dumps(["A/1", "66kV"]) + "\n"])
def test_the_stage_refuses_every_line_the_retired_loader_refused(body, loader, tmp_path):
    path = tmp_path / "in.jsonl"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(SystemExit):
        loader.read_input(path)
    with pytest.raises(ValueError, match="primary-voltage export, line"):
        stage.values(body.splitlines())


def test_an_export_with_no_line_stops_the_stage():
    for lines in ([], ["", "  "]):
        with pytest.raises(ValueError, match="holds no line"):
            stage.values(lines)


def test_the_stops_messages_name_what_is_wrong():
    for lines, message in (([json.dumps({"key": "A/1", "pri_kv": 66})], "text or null"), ([json.dumps({"key": "A\\1", "pri_kv": "x"})], "backslash"),
                           ([json.dumps({"key": "A/1", "pri_kv": None})] * 2, "appears twice"), (["{"], 'not a {"key", "pri_kv"} line')):
        with pytest.raises(ValueError, match=re.escape(message)):
            stage.values(lines)


# ---- the Python model and its source ------------------------------------------------------------------------------------------------------------

def test_the_python_model_reads_its_source_and_returns_the_rows_as_a_relation(tmp_path):
    path = write(tmp_path / "in.jsonl", FIXTURE)
    seen, asked = {}, []

    class Config:                                                                  # dbt's `dbt.config`: called with the model's config, and read with get
        def __call__(self, **kw):
            seen.update(kw)

        def get(self, name):
            return {"station_search_file": str(RULE)}[name]

    session = duckdb.connect()
    location = source_table()["config"]["meta"]["external_location"].replace("{{ env_var('PGDT_PUB_PRIMARY_KV_INPUT', '') }}", str(path))

    def source(name, table):
        asked.append((name, table))
        return session.sql(f"select * from {location}")

    relation = stage.model(types.SimpleNamespace(config=Config(), source=source), session)
    assert relation.fetchall() == [("A/1", "66kV", 66), ("A/2", "110kV/66kV", None), ("A/3", u(0x4E0D, 0x660E), None), ("B/1", "22kV", 22)]
    assert asked == [("pub_inputs", "station_primary_kv")] and seen == {"materialized": "table", "database": "memory"}
    cfg = next(m["config"] for m in props()["models"] if m["name"] == "stg_pub__station_primary_kv")
    assert cfg["station_search_file"] == "{{ var('pub_target').station_search_file }}" and (DBT / VARS["pub_target"]["station_search_file"]).resolve() == RULE
    assert "database='memory'" in STAGE.read_text(encoding="utf-8")                                         # the stage never reaches pgdt_pub


def test_the_stage_imports_nothing_but_the_standard_library_and_loads_the_rule_by_path():
    for path in (STAGE, RULE):
        imported = set(re.findall(r"(?m)^\s*(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names), (path.name, imported - set(sys.stdlib_module_names))


def test_every_python_model_passes_through_dbts_jinja_unchanged():
    """dbt parse renders a Python model as a Jinja template: a `{{`, `{%` or `{#` in its source (an f-string's escaped brace) stops the parse (#1515)."""
    models = sorted((DBT / "models").rglob("*.py"))
    assert STAGE in models
    for path in models:
        text = path.read_text(encoding="utf-8")
        assert jinja2.Environment(keep_trailing_newline=True).from_string(text).render() == text, path.name


def props():
    return yaml.safe_load(PROPS.read_text(encoding="utf-8"))


def source_table():
    (src,) = [s for s in props()["sources"] if s["name"] == "pub_inputs"]
    return next(t for t in src["tables"] if t["name"] == "station_primary_kv")


def test_the_source_is_the_pub_targets_alone_and_reads_the_file_the_environment_names():
    (src,) = [s for s in props()["sources"] if s["name"] == "pub_inputs"]
    assert src["config"]["enabled"] == "{{ (target.name == 'pub') | as_bool }}"
    assert source_table()["config"]["meta"]["external_location"] == "read_ndjson_objects('{{ env_var('PGDT_PUB_PRIMARY_KV_INPUT', '') }}')"
    assert "{" not in source_table()["config"]["meta"]["external_location"].replace("{{ env_var(", "").replace(") }}", "")    # dbt-duckdb formats the location
    assert "station_primary_kv_input.sql" in source_table()["description"] and "pgdt_ops_ro" in source_table()["description"]


# ---- the model and its tests, compiled and run in DuckDB ----------------------------------------------------------------------------------------

class CompilerError(Exception):
    pass


def compiled(path, refs, run="r1", incremental=True, captured=None):
    def config(**kw):
        (captured if captured is not None else {}).update(kw)
        return ""
    return jinja2.Environment().from_string(path.read_text(encoding="utf-8")).render(
        var=VARS.__getitem__, config=config, ref=refs.get, env_var=lambda k, d="": {VARS["pub_target"]["run_id_var"]: run}.get(k, d),
        is_incremental=lambda: incremental, execute=True, modules=types.SimpleNamespace(re=re),
        exceptions=types.SimpleNamespace(raise_compiler_error=lambda m: (_ for _ in ()).throw(CompilerError(m))))


def model_config():
    captured = {}
    compiled(MODEL, {"stg_pub__station_primary_kv": "stg"}, captured=captured)
    return captured | next(m["config"] for m in props()["models"] if m["name"] == "pub_station_primary_kv")


def merge_sql(target, source, config):
    """The statement dbt-duckdb's merge strategy runs for the model's config: the unique key as the join, then each clause of merge_clauses. The model
    uses an explicit update and an error alone; any other clause fails here, so a change to the clauses is a change to this test."""
    on = " and ".join(f"DBT_INTERNAL_SOURCE.{k} = DBT_INTERNAL_DEST.{k}" for k in config["unique_key"])
    parts = [f"merge into {target} as DBT_INTERNAL_DEST using {source} as DBT_INTERNAL_SOURCE on ({on})"]
    for clause in config["merge_clauses"]["when_matched"]:
        assert set(clause) == {"action", "mode", "update"} and (clause["action"], clause["mode"]) == ("update", "explicit"), clause
        parts.append("when matched then update set " + ", ".join(f"{c} = {e}" for c, e in clause["update"].items()))
    for clause in config["merge_clauses"]["when_not_matched"]:
        assert set(clause) == {"action", "error_message"} and clause["action"] == "error", clause
        parts.append("when not matched then error '" + clause["error_message"].replace("'", "''") + "'")
    return "\n".join(parts)


def register_columns():
    """pub.station's columns as the published register reads them (dbt/models/published/station_register.yml, meta.from), with the run id."""
    doc = yaml.safe_load((DBT / "models" / "published" / "station_register.yml").read_text(encoding="utf-8"))
    table = next(t for s in doc["sources"] for t in s["tables"] if t["name"] == "station_register")
    return ["run_id"] + [c["meta"]["from"] for c in table["columns"]]


def database(stage_rows):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: pub.station holding two runs, r0 (another run, sealed or not) and r1."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.pub")
    columns = register_columns()
    con.execute("create table pgdt_pub.pub.station (" + ", ".join(f"{c} {'integer' if c == 'primary_kv' else 'varchar'}" for c in columns) + ")")
    for run in ("r0", "r1"):
        for i, (key, _t, _pk) in enumerate(stage_rows):
            row = {c: f"{run}-{c}-{i}" for c in columns} | {"run_id": run, "station_key": key, "primary_kv": 7 if run == "r0" else None}
            con.execute("insert into pgdt_pub.pub.station values (" + ", ".join("?" for _ in columns) + ")", [row[c] for c in columns])
    con.execute("create table stg_pub__station_primary_kv (station_key varchar, pri_kv varchar, primary_kv integer)")
    con.executemany("insert into stg_pub__station_primary_kv values (?, ?, ?)", stage_rows)
    return con


REFS = {"stg_pub__station_primary_kv": "stg_pub__station_primary_kv", "pub_station_primary_kv": "pgdt_pub.pub.station"}


def run_model(con, run="r1"):
    con.execute("create or replace temp table pub_station_primary_kv__dbt_tmp as " + compiled(MODEL, REFS, run))
    con.execute(merge_sql("pgdt_pub.pub.station", "pub_station_primary_kv__dbt_tmp", model_config()))


def table(con):
    return con.execute("select * from pgdt_pub.pub.station order by run_id, station_key").fetchall()


def test_the_merge_sets_the_runs_primary_kv_alone_and_changes_no_other_column_or_run(tmp_path):
    rows = stage.rows(export_lines(write(tmp_path / "in.jsonl", CORPUS)), RULE)
    con = database(rows)
    before = table(con)
    assert con.execute(compiled(STOPS, REFS)).fetchall() == []                    # the stops pass before the merge
    run_model(con)
    after = table(con)
    kv = register_columns().index("primary_kv")
    assert len(after) == len(before) == 2 * len(rows)
    assert [r[:kv] + r[kv + 1:] for r in after] == [r[:kv] + r[kv + 1:] for r in before]                     # every other column of every row
    assert [r for r in after if r[0] == "r0"] == [r for r in before if r[0] == "r0"]                         # the other run, whole
    assert {r[1]: r[kv] for r in after if r[0] == "r1"} == {k: pk for k, _t, pk in rows}
    assert con.execute(compiled(SERVED, REFS)).fetchall() == []
    run_model(con)                                                                                           # a second build changes nothing
    assert table(con) == after


def test_a_station_the_run_does_not_hold_is_an_error_and_nothing_is_written(tmp_path):
    rows = stage.rows(export_lines(write(tmp_path / "in.jsonl", FIXTURE)), RULE)
    con = database(rows)
    con.execute("insert into stg_pub__station_primary_kv values ('Z/9', '66kV', 66)")
    before = table(con)
    assert con.execute(compiled(STOPS, REFS)).fetchall() == [("a primary_kv entry is for a station that is not published", "Z/9")]
    with pytest.raises(duckdb.Error, match="the export holds a station the run's pub.station does not"):
        run_model(con)
    assert table(con) == before


def test_the_tests_catch_a_missing_station_a_bad_value_and_a_served_difference(tmp_path):
    rows = stage.rows(export_lines(write(tmp_path / "in.jsonl", FIXTURE)), RULE)
    con = database(rows)
    con.execute("delete from stg_pub__station_primary_kv where station_key = 'B/1'")
    con.execute("update stg_pub__station_primary_kv set primary_kv = 0 where station_key = 'A/1'")
    assert sorted(con.execute(compiled(STOPS, REFS)).fetchall()) == [("a primary_kv that is not a positive integer", "A/1"),
                                                                      ("a published station has no primary_kv entry", "B/1")]
    con = database(rows)
    run_model(con)
    con.execute("update pgdt_pub.pub.station set primary_kv = 6 where run_id = 'r1' and station_key = 'A/1'")
    assert sorted(con.execute(compiled(SERVED, REFS)).fetchall()) == [("in the export, not served", "A/1", 66), ("served, not in the export", "A/1", 6)]
    con.execute("insert into stg_pub__station_primary_kv values ('A/1', '66kV', 6)")
    assert ("the run holds another number of stations than the export", None, None) in con.execute(compiled(SERVED, REFS)).fetchall()


def test_the_model_merges_on_the_run_and_the_station_never_creates_the_table_and_has_no_enforced_contract():
    config = model_config()
    assert (config["materialized"], config["incremental_strategy"], config["unique_key"], config["alias"]) == ("incremental", "merge", ["run_id", "station_key"], "station")
    assert config["full_refresh"] is False and "on_schema_change" not in config and "contract" not in config
    assert [c["update"] for c in config["merge_clauses"]["when_matched"]] == [{"primary_kv": "DBT_INTERNAL_SOURCE.primary_kv"}]
    assert [c["action"] for c in config["merge_clauses"]["when_not_matched"]] == ["error"]
    assert config["grants"] == {"select": ["pub_api_ro", "pub_api_internal", "pub_scenario_runner"]}            # test_pub_db holds them to grants.yml
    with pytest.raises(CompilerError, match="never creates the table"):
        compiled(MODEL, REFS, incremental=False)
    with pytest.raises(CompilerError, match="not a publication run id"):
        compiled(MODEL, REFS, run="r1'; drop")


# ---- the export query ---------------------------------------------------------------------------------------------------------------------------

def test_the_export_query_is_read_only_never_reads_the_register_voltage_and_names_the_source():
    sql = EXPORT_SQL.read_text(encoding="utf-8")
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert code.lstrip().startswith("BEGIN READ ONLY;") and code.rstrip().endswith("ROLLBACK;")
    assert "voltage_kv" not in code and "pri_kv" in code and "haihen_roster" in code
    assert 'ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"' in code          # where the bridge is one-to-many the choice cannot depend on row order
    assert not any(word in code.upper() for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "GRANT "))
    assert "pub_inputs.station_primary_kv" in sql and "PGDT_PUB_PRIMARY_KV_INPUT" in sql


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

CODE = "\n".join(re.sub(r"--.*$", "", line) for line in MIGRATION.read_text(encoding="utf-8").splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_below_the_sensitivity_rename_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612221801 (#1502) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612221500" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612221801"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612221801_sensitivity_internal.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_and_the_one_column_and_adds_the_trigger_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT ON pub.station TO pub_build_w;", "GRANT UPDATE (primary_kv) ON pub.station TO pub_build_w;"]
    assert "CREATE OR REPLACE FUNCTION" not in FLAT and "CREATE FUNCTION" not in FLAT and "CREATE ROLE" not in FLAT and "metadata.build_definition TO" not in FLAT
    assert ("CREATE TRIGGER station_build_refuses_sealed_run BEFORE UPDATE OF primary_kv ON pub.station FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE TRIGGER") < FLAT.index("RESET ROLE;")
    function = (REPO / "db" / "pub" / "migrate_pub_202612221200_product_text_build.sql").read_text(encoding="utf-8")
    assert "run text := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;" in function     # an UPDATE is checked on its new row's run


def test_the_closing_assertions_read_the_roles_exact_holdings_and_three_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = yaml.safe_load((REPO / "db" / "pub" / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert role["update"] == {"pub.station": ["primary_kv"]} and "has_column_privilege('pub_build_w', 'pub.station', 'primary_kv', 'UPDATE')" in tail
    assert "a.attname <> 'primary_kv' AND has_column_privilege('pub_build_w', 'pub.station', a.attname, 'UPDATE')" in tail
    for p in ("INSERT", "DELETE", "UPDATE"):
        assert f"has_table_privilege('pub_build_w', 'pub.station', '{p}')" in tail
    assert "unnest(ARRAY['key_number', 'product_copy', 'station'])" in tail and "tgname = t || '_build_refuses_sealed_run' AND tgenabled = 'O'" in tail
    reversal = MIGRATION.read_text(encoding="utf-8").split("Reversal", 1)[1].split("\n\n", 1)[0]
    assert "DROP TRIGGER station_build_refuses_sealed_run ON pub.station;" in reversal and "REVOKE UPDATE (primary_kv) ON pub.station FROM pub_build_w;" in reversal
