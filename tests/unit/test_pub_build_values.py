"""The build values built by dbt (#1791, epic #1395): the stage dbt/models/pub_build/stg_pub__build_values.py (a Python model over
dt/publish/build_record.py and dt/publish/hourly_export.py, loaded by path), its rows in pub_build_definition (the incremental merge on run_id and name
that never overwrites), pub_build_definition_is_the_stage and stg_pub__build_values_stops (the retired loader's "left" check). dbt is not in the engine's
lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, the merge as dbt-duckdb's merge strategy writes it from the model's
merge_clauses, and the Python model is called with a DuckDB session and without the dt package.

Parity: the stage's rows are the retired definition path's, db/pub/load_build_record.py at BASE, read through git show. The loader's main() is driven in
its dry run with apply_pub.psql replaced by a fake database, and its definitions are read from the COPY it sent; the stage reads the same files. Both are
equal as sets of (name, value, unit), and both stop alike. A clone without BASE skips."""
import contextlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
from test_pub_legend_scale import merge_sql  # noqa: E402
from test_pub_station_roster import VARS, compiled  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import build_record as br  # noqa: E402

DBT = REPO / "dbt"
PB = DBT / "models" / "pub_build"
STAGE, MODEL, FINDING, PROPS = PB / "stg_pub__build_values.py", PB / "pub_build_definition.sql", PB / "stg_pub__finding.py", PB / "pub_build.yml"
SERVED = DBT / "tests" / "pub_build" / "pub_build_definition_is_the_stage.sql"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__build_values_stops.sql"
PUB = VARS["pub_target"]
BASE = "bb3c8146ba8b1914e674a70e5efa0a16f19adb89"                              # main before #1791 moved the definitions to dbt
RULE, EXPORT, CHANGELOG = DBT / PUB["build_record_file"], DBT / PUB["hourly_export_file"], DBT / PUB["estimate_changelog_file"]
CALENDAR = DBT / PUB["fiscal_calendar_file"]
RECORDED = REPO / "db" / "pub" / "build_values_out_2026-10-22.txt"
OTHERS = ("stg_pub__legend_scale", "stg_pub__service_area_definition", "stg_pub__frames_definition", "stg_pub__lens_definition", "stg_pub__headroom_definition")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__build_values", STAGE)


@contextlib.contextmanager
def without_dt():
    """sys.modules without the dt package, as in dbt's environment; what was there is put back after."""
    def ours():
        return [k for k in sys.modules if k == "dt" or k.startswith("dt.")]
    saved = {k: sys.modules.pop(k) for k in ours()}
    try:
        yield
    finally:
        for k in ours():
            del sys.modules[k]
        sys.modules.update(saved)


# ---- the fixture cases ------------------------------------------------------------------------------------------------------------------------------

CHATTER = "# a comment\nBEGIN\nSET\nlong_feeder_radius_km|4|km\nlong_feeder_stations|5968|stations\nROLLBACK\n"
CASES = {
    "psql chatter": CHATTER,
    "capture footer rc 0": CHATTER + "\n--- stderr (NOTICE lines) ---\nNOTICE: x\n\nrc 0\n",
    "empty unit": "share_x|0.25|\nlong_feeder_stations|5968|stations\n",
    "the Operator's recorded output": RECORDED.read_text(encoding="utf-8"),
}
STOP_CASES = {
    "a footer that is not 0": (CHATTER + "--- stderr ---\nrc 3\n", "exit code"),
    "a repeated name": ("a|1|u\na|2|u\n", "appears twice"),
    "a NAMED clash": (CHATTER + "opening_finding_margin_pp|3|pp\n", "is a named definition of the build"),
}
CLAIM = "Indicative headroom, as in estimate-0.6.5."


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader as it was at BASE, imported from a copy; it imports today's build_record, whose rule is BASE's (checked below)."""
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:db/pub/load_build_record.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode != 0:
        pytest.skip(f"this clone does not hold {BASE}")
    path = tmp_path_factory.mktemp("base") / "load_build_record_at_base.py"
    path.write_text(got.stdout, encoding="utf-8")
    return _load("load_build_record_at_base", path)


def unescape(field):
    return None if field == "\\N" else field.replace("\\\\", "\x00").replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\x00", "\\")


class Db:
    """The retired loader's database for a first load: no record and no definition of the run; a script's read-back echoes its info row and its COPY."""

    def __init__(self):
        self.scripts = []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        if data is not None:
            text = data.decode("utf-8")
            self.scripts.append(text)
            info = text.split("VALUES (", 1)[1].split(", now())", 1)[0].replace("'", "").split(", ")
            return "\n".join(["info\t" + "\t".join(info)] + ["definition\t" + line for line in self.copied(text)]) + "\n"
        if "FROM metadata.build_info WHERE" in sql or "FROM metadata.build_definition WHERE" in sql:
            return "\n"
        raise AssertionError(sql)

    @staticmethod
    def copied(text):
        return [line for line in text.split("COPY bd_in (name, value, unit) FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0].split("\n") if line]


def old(base, values, tmp_path, monkeypatch, changelog=None):
    """{(name, value, unit)} the retired loader sent in its dry run."""
    for name, text in (("values.txt", values), ("tier.json", "{}"), ("kn.json", "{}")):
        (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(br, "champion_provenance", lambda engine, client=None: ("a" * 40, f"{engine}.3"))
    real = br.info                                                              # BASE's info had no year (#1924 added it): the loader gets BASE's five fields
    monkeypatch.setattr(br, "info", lambda *a: {k: v for k, v in real(*a, 2024).items() if k != "fiscal_year"})
    fake = Db()
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.main(["--run-id", "r1", "--values", str(tmp_path / "values.txt"), "--tier-notes", str(tmp_path / "tier.json"),
                      "--key-numbers", str(tmp_path / "kn.json"), "--changelog", str(changelog or CHANGELOG), "--engine", "national_estimate"]) == 0
    (script,) = fake.scripts
    return {tuple(unescape(f) for f in line.split("\t")) for line in Db.copied(script)}


class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, values_file, run="r1", rule=RULE, changelog=CHANGELOG):
        self.seen = {}
        self.values = {"run_id": run, "values_file": values_file, "build_record_file": str(rule), "hourly_export_file": str(EXPORT),
                       "estimate_changelog_file": str(changelog), "fiscal_calendar_file": str(CALENDAR)}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(runs=("r0", "r1")):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: the runs in metadata.build_info and an empty metadata.build_definition."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    con.execute("create schema pgdt_pub.metadata")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key)")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar not null, name varchar not null, value varchar not null, unit varchar,"
                " primary key (run_id, name))")
    for run in runs:
        con.execute("insert into pgdt_pub.metadata.build_info values (?)", [run])
    for name in OTHERS:                                                              # the other definitions: held by their own tests
        con.execute(f"create table {name} (name varchar, value varchar, unit varchar)")
    return con


def run_stage(con, values_file, run="r1", **kw):
    dbt = types.SimpleNamespace(config=Config(str(values_file), run, **kw), ref=pytest.fail,
                                source=lambda s, t: con.table("pgdt_pub.metadata.build_info") if (s, t) == ("pgdt_pub", "build_info") else pytest.fail(t))
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new(values, tmp_path, con=None, **kw):
    path = tmp_path / "stage_values.txt"
    path.write_text(values, encoding="utf-8")
    relation, _ = run_stage(con or database(), path, **kw)
    return set(relation.fetchall())


# ---- parity with the retired loader -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", sorted(CASES))
def test_the_stage_is_the_retired_loaders_definitions_as_a_set(case, base, tmp_path, monkeypatch):
    want, got = old(base, CASES[case], tmp_path, monkeypatch), new(CASES[case], tmp_path)
    assert got == want and len(got) == len(br.parse_values(CASES[case])) + len(br.NAMED) + 2
    names = {n: (v, u) for n, v, u in got}
    assert names["opening_finding_margin_pp"] == ("2", "percentage points") and names["headroom_claim"] == (br.NAMED["headroom_claim"][0], None)
    assert len(names["estimate_run_ids"][0].split(";")) == 10 and len(names["estimate_changelog_sha256"][0]) == 64
    if case == "empty unit":
        assert names["share_x"] == ("0.25", None)


@pytest.mark.parametrize("case", sorted(STOP_CASES))
def test_both_stop_alike(case, base, tmp_path, monkeypatch):
    values, message = STOP_CASES[case]
    with pytest.raises(SystemExit) as was:
        old(base, values, tmp_path, monkeypatch)
    with pytest.raises(ValueError) as now:
        new(values, tmp_path)
    assert message in str(was.value) and str(was.value) == str(now.value)


def test_both_stop_alike_on_a_claim_naming_an_estimate_tag(base, tmp_path, monkeypatch):
    rule = tmp_path / "build_record_claim.py"
    text = RULE.read_text(encoding="utf-8")
    rule.write_text(text.replace('"Indicative headroom is a screening value', f'"{CLAIM} Indicative headroom is a screening value', 1), encoding="utf-8")
    assert rule.read_text(encoding="utf-8") != text
    monkeypatch.setitem(br.NAMED, "headroom_claim", (CLAIM, None))
    with pytest.raises(SystemExit) as was:
        old(base, CHATTER, tmp_path, monkeypatch)
    with pytest.raises(ValueError) as now:
        new(CHATTER, tmp_path, rule=rule)
    assert "names the estimate tag 'estimate-0.6.5'" in str(was.value) and str(was.value) == str(now.value)


def test_both_stop_alike_on_a_changelog_the_parser_refuses(base, tmp_path, monkeypatch):
    changelog = tmp_path / "estimate.md"
    changelog.write_text("# Changelog: estimate\n\nno run ids here\n", encoding="utf-8")
    with pytest.raises(SystemExit) as was:
        old(base, CHATTER, tmp_path, monkeypatch, changelog=changelog)
    with pytest.raises(ValueError) as now:
        new(CHATTER, tmp_path, changelog=changelog)
    assert "no '### Run ids' section" in str(was.value) and str(was.value) == str(now.value)


def test_the_stage_stops_on_a_run_without_a_record_no_values_file_and_a_bad_run_id(tmp_path):
    with pytest.raises(ValueError, match="run r1 is not in metadata.build_info"):
        new(CHATTER, tmp_path, con=database(runs=("r0",)))
    with pytest.raises(ValueError, match="PGDT_PUB_BUILD_VALUES names no file"):
        run_stage(database(), "")
    with pytest.raises(ValueError, match="not a publication run id"):
        new(CHATTER, tmp_path, run="r1'; drop")


def test_the_rule_is_bases_and_the_stage_loads_on_the_standard_library_and_numpy():
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:dt/publish/build_record.py"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode == 0:                                                     # the docstring changed, and #1924 added the record's year; no other line did
        from test_build_record import without_the_records_year
        assert got.stdout.split('\n"""\n', 1)[1] == without_the_records_year(RULE.read_text(encoding="utf-8"))
    for path in (STAGE, RULE, EXPORT):
        imported = {line.split()[1] for line in path.read_text(encoding="utf-8").splitlines() if line.startswith(("import ", "from "))}
        own = {"dt.core.fiscal_calendar"} if path == EXPORT else set()             # the one dt module hourly_export imports, which the stage places first
        assert {m.split(".")[0] for m in imported - own} <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)


def test_the_python_model_its_config_and_its_columns(tmp_path):
    path = tmp_path / "v.txt"
    path.write_text(CHATTER, encoding="utf-8")
    relation, config = run_stage(database(), path)
    assert config.seen == {"materialized": "table", "database": "memory"} and relation.columns == ["name", "value", "unit"]
    assert [r[0] for r in relation.fetchall()] == sorted((r[0] for r in relation.fetchall()), key=str.encode)
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    cfg = models["stg_pub__build_values"]
    assert cfg["values_file"] == "{{ env_var('PGDT_PUB_BUILD_VALUES', '') }}" and cfg["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}"
    assert all(cfg[k] == f"{{{{ var('pub_target').{k} }}}}" for k in ("build_record_file", "hourly_export_file", "estimate_changelog_file", "fiscal_calendar_file"))
    assert (RULE.resolve(), CHANGELOG.resolve()) == (REPO / "dt" / "publish" / "build_record.py", REPO / "docs" / "changelog" / "estimate.md")
    assert CALENDAR.resolve() == REPO / "dt" / "core" / "fiscal_calendar.py"
    assert cfg["tags"] == ["pub_after_series"] and stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    assert "dt" in sys.modules and sys.modules["dt.publish.build_record"] is br                     # the stage's empty dt modules did not stay


def test_the_findings_read_their_three_definitions_from_the_stage():
    text = FINDING.read_text(encoding="utf-8")
    assert 'dbt.ref("stg_pub__build_values")' in text and '"build_definition"' not in text
    assert set(_load("stg_pub__finding_names", FINDING).DEFINITIONS) <= set(br.NAMED)


# ---- pub_build_definition over two runs, compiled and run in DuckDB ----------------------------------------------------------------------------

REFS = {"stg_pub__build_values": "stg_pub__build_values", "pub_build_definition": "pgdt_pub.metadata.build_definition", **{n: n for n in OTHERS}}


def model_config():
    captured = {}
    compiled(MODEL, REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == "pub_build_definition")


def build(con, path, run):
    """Step 6's definitions for the run: the stage, then the model's merge as dbt-duckdb runs it. Returns the merge count."""
    run_stage(con, path, run)
    con.execute("create or replace table stg_pub__build_values as select * from stg_pub__build_values_rows")
    con.execute("create or replace temp table pub_build_definition__dbt_tmp as " + compiled(MODEL, REFS, run))
    return con.execute(merge_sql("pgdt_pub.metadata.build_definition", "pub_build_definition__dbt_tmp", model_config())).fetchone()[0]


def table(con, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select * from pgdt_pub.metadata.build_definition{where} order by run_id, name").fetchall()  # noqa: S608 (the test's table)


def problems(con, run="r1", *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS, run)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_another_run_stays_and_the_tests_catch_a_changed_value_and_a_stray(tmp_path):
    con, path = database(), tmp_path / "v.txt"
    path.write_text(CASES["the Operator's recorded output"], encoding="utf-8")
    n = build(con, path, "r0")
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r0', 'run_sealed', 'r0', null), ('r0', 'stray_of_r0', '1', null)")
    other = table(con, "r0")
    assert build(con, path, "r1") == n == len(br.parse_values(path.read_text(encoding="utf-8"))) + len(br.NAMED) + 2      # insert
    after = table(con)
    assert problems(con, "r1", SERVED, STOPS) == [] and table(con, "r0") == other
    assert build(con, path, "r1") == 0 and table(con) == after                                                           # a second build changes nothing
    con.execute("update pgdt_pub.metadata.build_definition set value = '1' where run_id = 'r1' and name = 'long_feeder_stations'")
    assert problems(con, "r1", SERVED) == [("build_definition: the run records another value than the stage", "long_feeder_stations")]
    assert build(con, path, "r1") == 0 and problems(con, "r1", SERVED)                                                  # never overwritten
    con.execute("update pgdt_pub.metadata.build_definition set value = (select value from stg_pub__build_values where name = 'long_feeder_stations')"
                " where run_id = 'r1' and name = 'long_feeder_stations'")
    con.execute("insert into pgdt_pub.metadata.build_definition values ('r1', 'stray_x', '1', null), ('r1', 'run_sealed', 'r1', null),"
                " ('r1', 'station_primary_kv_nulls', '3', null)")
    assert problems(con, "r1", SERVED, STOPS) == [("build_definition: the run records a definition no stage gives", "stray_x")]
    con.execute("insert into stg_pub__legend_scale values ('stray_x', '1', null)")                                        # another stage's name is not a stray
    assert problems(con, "r1", STOPS) == [] and problems(con, "r0", STOPS) == [("build_definition: the run records a definition no stage gives", "stray_of_r0")]


def test_the_stops_test_runs_in_step_6_and_the_model_and_the_served_test_read_the_stage():
    assert "config(tags=['pub_after_headroom'])" in STOPS.read_text(encoding="utf-8") and model_config()["tags"] == ["pub_after_headroom"]
    for path in (MODEL, SERVED, STOPS):
        assert "ref('stg_pub__build_values')" in path.read_text(encoding="utf-8"), path.name


# ---- the definitions are dbt's alone (the record is too, tests/unit/test_build_record.py), and the runbook -------------------------------------

def test_no_loader_writes_a_definition_and_the_runbook_hands_the_values_to_dbt():
    assert not list((REPO / "db" / "pub").glob("load_build*.py"))
    discard = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")
    assert "DELETE FROM metadata.build_definition WHERE run_id = %(run)s;" in discard                                       # the run's discard
    assert "COPY" not in discard and "INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT" in discard  # the seal history alone
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "--values" not in text
    steps = dict(re.findall(r"(?ms)^# (\d)\. (.*?)(?=^# \d\. |^```)", section))
    for n in ("2", "5", "6"):
        assert "PGDT_PUB_BUILD_VALUES=" in steps[n], n
    for n in ("2", "6"):                                                        # step 5 selects the stage by its tag, pub_after_series
        assert "stg_pub__build_values" in steps[n].split(".venv/bin/dbt build")[1], n
    assert "--select tag:pub_after_series" in steps["5"]
    assert "PGDT_PUB_BUILD_VALUES" not in steps["4"] and "--exclude tag:pub_after_series" in steps["4"]
