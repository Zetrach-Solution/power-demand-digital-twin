"""The findings built by dbt (#1605, epic #1395): the stage dbt/models/pub_build/stg_pub__finding.py (a Python model over dt/publish/findings.py and
dt/api/disclose.py, loaded by path), the models pub_finding and pub_finding_internal (incremental merges on run_id and key that update body), their tests
in dbt/tests/pub_build/ and the migration that extends pub_build_w to both tables. dbt is not in the engine's lock, so the SQL files are compiled here the
way dbt renders them and run in DuckDB, the merges as dbt-duckdb's merge strategy writes them from the models' merge_clauses, and the Python model is
called with a DuckDB session and without the dt package.

Parity: the stage's bodies are the retired loader's, db/pub/load_findings.py over the rule at BASE, both read through git show. The loader's main() is
driven in its dry run with apply_pub.psql replaced by a fake database that answers from the fixture, and each table's bodies are read from the COPY it
sent; on the stage's side the same fixture sits in DuckDB tables. Both are equal as parsed JSON for both tables: key order is the only difference allowed.
A clone without BASE skips."""
import contextlib
import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import numpy as np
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
from test_pub_station_roster import VARS, CompilerError, compiled, merge_sql  # noqa: E402

import dt.publish  # noqa: E402
from dt.api import disclose  # noqa: E402
from dt.db import bind  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__finding.py"
MODELS = {"member": DBT / "models" / "pub_build" / "pub_finding.sql", "internal": DBT / "models" / "pub_build" / "pub_finding_internal.sql"}
NAMES = {"member": "pub_finding", "internal": "pub_finding_internal"}
TABLES = {"member": "pgdt_pub.pub.finding", "internal": "pgdt_pub.pub_internal.finding"}
PROPS = DBT / "models" / "pub_build" / "pub_build.yml"
STOPS = DBT / "tests" / "pub_build" / "stg_pub__finding_stops.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_finding_is_the_stage.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612230600_finding_build.sql"
PUB = VARS["pub_target"]
BASE = "cc8d5ffc87b772902bf6e7925dc7709d325bedf9"                              # main before #1605 retired the loader
RULE, DISCLOSE = DBT / PUB["findings_file"], DBT / PUB["disclose_file"]
HOURS = 8760
KEYS = ("opening_finding", "peak_finder", "share_below_zero")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load("stg_pub__finding", STAGE)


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


# ---- the fixture: two areas out of byte order, a tie at the lowest national hour, NaN hours, a member-only station, non-members, lower-case keys, and
# ---- the opening station's value under 1e-4 ----------------------------------------------------------------------------------------------------------

def _fixture():
    rng = np.random.default_rng(1605)

    def spread():
        return rng.uniform(5, 50, HOURS).astype("<f2")
    nets = {k: spread() for k in ("TEPCO/t2", "TEPCO/T3", "TEPCO/t1", "KANSAI/K2", "kansai/a1", "KANSAI/k3", "TEPCO/x9")}
    for hour in (100, 200):                                                     # the lowest national sum, twice: the earlier hour is the finding's
        for key, value in (("TEPCO/t2", -6e-5), ("TEPCO/T3", 0.5), ("TEPCO/t1", -1.0), ("KANSAI/K2", 0.25), ("kansai/a1", -0.5), ("KANSAI/k3", 1.0)):
            nets[key][hour] = value
    nets["TEPCO/t2"][300:320] = np.nan                                          # NaN hours: neither counted nor summed
    nets["kansai/a1"][0] = np.nan
    # key: (utility, member, strict, net or None for no series)
    return {"TEPCO/t2": ("TEPCO", 1, 1, nets["TEPCO/t2"]), "TEPCO/T3": ("TEPCO", 1, 1, nets["TEPCO/T3"]),
            "TEPCO/t1": ("TEPCO", 1, 0, nets["TEPCO/t1"]), "TEPCO/x9": ("TEPCO", 0, 0, nets["TEPCO/x9"]),         # held back; not a member
            "KANSAI/K2": ("KANSAI", 1, 1, nets["KANSAI/K2"]), "kansai/a1": ("KANSAI", 1, 1, nets["kansai/a1"]),
            "KANSAI/k3": ("KANSAI", 1, 0, nets["KANSAI/k3"]), "KANSAI/k4": ("KANSAI", 0, 0, None)}


FIXTURE = _fixture()
AREAS = {"TEPCO": 3, "KANSAI": 6}                                               # north to south: TEPCO first, against byte order
DEFS = {"opening_finding_margin_pp": "2", "opening_finding_agreed": "1", "share_below_zero_rule_agreed": "0"}


def case_with(**changes):
    return {**FIXTURE, **{k.replace("__", "/"): v for k, v in changes.items()}}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The loader and its rule as they were at BASE, imported from copies; the loader imports the rule at BASE."""
    folder, files = tmp_path_factory.mktemp("base"), {}
    for name, path in (("findings", "dt/publish/findings.py"), ("load_findings", "db/pub/load_findings.py")):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode != 0:
            pytest.skip(f"this clone does not hold {BASE}")
        files[name] = folder / f"{name}_at_base.py"
        files[name].write_text(got.stdout, encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        rule = _load("findings_at_base", files["findings"])
        mp.setattr(dt.publish, "findings", rule, raising=False)
        mp.setitem(sys.modules, "dt.publish.findings", rule)
        loader = _load("load_findings_at_base", files["load_findings"])
    assert loader.findings is rule
    return types.SimpleNamespace(rule=rule, loader=loader)


def unescape(text):
    return text.replace("\\\\", "\x00").replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\x00", "\\")


def copied(script):
    """{key: body text} of the COPY block of a script."""
    body = script.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
    return {line.split("\t", 1)[0]: unescape(line.split("\t", 1)[1]) for line in body.split("\n") if line}


class Db:
    """The retired loader's database, answering from a case: the record, the roster's flags, the definitions, the areas and the series' keys; each
    script sent is kept, and its read-back echoes the bodies of the COPY block it carried."""

    def __init__(self, case, defs, areas):
        self.case, self.defs, self.areas, self.scripts = case, defs, areas, []

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            sent = copied(self.scripts[-1])
            return f"loaded\t{len(sent)}\n" + "".join(f"stored\t{k}\t{b}\n" for k, b in sent.items())
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "rank_eligible_strict::int" in sql:
            return "".join(f"{k}\t{u}\t{m}\t{s}\n" for k, (u, m, s, _) in self.case.items())
        if "FROM metadata.build_definition" in sql:
            return "".join(f"{n}\t{v}\n" for n, v in self.defs.items())
        if "FROM pub.area" in sql:
            return "".join(f"{a}\n" for a in sorted(self.areas, key=lambda a: (self.areas[a], a.encode())))
        if "SELECT station_key FROM pub.station_series" in sql:
            return "".join(f"{k}\n" for k, (*_, net) in self.case.items() if net is not None)
        raise AssertionError(sql)


def old(base, case, tmp_path, monkeypatch, defs=DEFS, areas=AREAS):
    """{audience: {key: parsed body}} as the retired loader sent them in its dry run."""
    notes = tmp_path / "tier_notes.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(base.loader.sc, "load_notes", lambda path: {"stations": {k: {} for k in case}})
    monkeypatch.setattr(base.loader.station_series, "plan", lambda notes, files, read: [{"key": k, "net": net.tobytes()}
                                                                                           for k, (*_, net) in case.items() if net is not None])
    fake = Db(case, defs, areas)
    monkeypatch.setattr(apply_pub, "psql", fake)
    assert base.loader.main(["--run-id", "r1", "--export", str(tmp_path), "--tier-notes", str(notes)]) == 0
    member, internal = fake.scripts
    assert "INSERT INTO pub.finding " in member and "INSERT INTO pub_internal.finding " in internal
    return {"member": {k: json.loads(b) for k, b in copied(member).items()}, "internal": {k: json.loads(b) for k, b in copied(internal).items()}}


# ---- the stage, called as dbt calls it, on DuckDB tables standing for pgdt_pub ----------------------------------------------------------------------

class Config:                                                                       # dbt's `dbt.config`: called with the model's config, and read with get
    def __init__(self, run="r1"):
        self.seen, self.values = {}, {"run_id": run, "findings_file": str(RULE), "disclose_file": str(DISCLOSE)}

    def __call__(self, **kw):
        self.seen.update(kw)

    def get(self, name):
        return self.values[name]


def database(case=FIXTURE, defs=DEFS, areas=AREAS, build=True):
    """An in-memory DuckDB with pgdt_pub attached as the pub target attaches it: run r1 from the case, and another run r0 with a station, its series,
    its record and a finding in both tables."""
    con = duckdb.connect()
    con.execute("attach ':memory:' as pgdt_pub")
    for schema in ("pub", "pub_internal", "metadata"):
        con.execute(f"create schema pgdt_pub.{schema}")
    con.execute("create table pgdt_pub.metadata.build_info (run_id varchar primary key)")
    con.execute("create table pgdt_pub.metadata.build_definition (run_id varchar, name varchar, value varchar, unit varchar, primary key (run_id, name))")
    con.execute("create table pgdt_pub.pub.area (run_id varchar, utility varchar, north_south smallint, primary key (run_id, utility))")
    con.execute("create table pgdt_pub.pub.station (run_id varchar, station_key varchar, utility varchar, rank_eligible_member boolean, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub_internal.station_internal (run_id varchar, station_key varchar, rank_eligible_strict boolean, primary key (run_id, station_key))")
    con.execute("create table pgdt_pub.pub.station_series (run_id varchar, station_key varchar, net blob, gross blob, pv blob, primary key (run_id, station_key))")
    for table in TABLES.values():
        con.execute(f"create table {table} (run_id varchar not null, key varchar not null, body json not null, primary key (run_id, key))")
        con.execute(f"insert into {table} values ('r0', 'opening_finding', '{{\"hour\": null}}')")  # noqa: S608 (the test's tables)
    con.execute("insert into pgdt_pub.metadata.build_info values ('r0')" + (", ('r1')" if build else ""))
    con.executemany("insert into pgdt_pub.metadata.build_definition values ('r0', ?, ?, null)", list(DEFS.items()))   # another run's: not read
    con.execute("create table stg_pub__build_values (name varchar, value varchar, unit varchar)")                     # the run's definitions (#1791)
    con.executemany("insert into stg_pub__build_values values (?, ?, null)", list(defs.items()))
    for run, a, n in [("r0", a, n) for a, n in AREAS.items()] + [("r1", a, n) for a, n in areas.items()]:
        con.execute("insert into pgdt_pub.pub.area values (?, ?, ?)", [run, a, n])
    rows = [("r0", "TEPCO/t2", "TEPCO", 1, 1, np.zeros(HOURS, dtype="<f2").tobytes())]
    rows += [("r1", k, u, m, s, None if net is None else net.tobytes()) for k, (u, m, s, net) in case.items()]
    for run, key, utility, member, strict, net in reversed(rows):                  # inserted out of key order
        con.execute("insert into pgdt_pub.pub.station values (?, ?, ?, ?)", [run, key, utility, bool(member)])
        con.execute("insert into pgdt_pub.pub_internal.station_internal values (?, ?, ?)", [run, key, bool(strict)])
        if net is not None:
            con.execute("insert into pgdt_pub.pub.station_series values (?, ?, ?, ?, ?)", [run, key, net, net, net])
    return con


def run_stage(con, run="r1"):
    refs = {"pub_station": "pgdt_pub.pub.station", "pub_station_internal": "pgdt_pub.pub_internal.station_internal", "pub_area": "pgdt_pub.pub.area",
            "stg_pub__build_values": "stg_pub__build_values"}
    sources = {"build_info": "pgdt_pub.metadata.build_info", "estimated_net_flow": "pgdt_pub.pub.station_series"}
    dbt = types.SimpleNamespace(config=Config(run), ref=lambda name: con.table(refs[name]),
                                source=lambda s, t: con.table(sources[t]) if s == "pgdt_pub" else pytest.fail(s))
    with without_dt():
        return stage.model(dbt, con), dbt.config


def new_text(con):
    relation, _ = run_stage(con)
    out = {"member": {}, "internal": {}}
    for audience, key, body in relation.fetchall():
        out[audience][key] = body
    return out


def new(case=FIXTURE, defs=DEFS, areas=AREAS):
    return {a: {k: json.loads(b) for k, b in bodies.items()} for a, bodies in new_text(database(case, defs, areas)).items()}


def jsonb_ordered(value):
    """Whether every object of the value has its keys in jsonb's order."""
    if isinstance(value, dict):
        keys = [(len(k.encode()), k.encode()) for k in value]
        return keys == sorted(keys) and all(jsonb_ordered(v) for v in value.values())
    return all(jsonb_ordered(v) for v in value) if isinstance(value, list) else True


# ---- parity with the retired loader -----------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_retired_loaders_bodies_as_parsed_json_for_both_tables_and_its_keys_are_in_jsonbs_order(base, tmp_path, monkeypatch):
    want, text = old(base, FIXTURE, tmp_path, monkeypatch), new_text(database())
    got = {a: {k: json.loads(b) for k, b in bodies.items()} for a, bodies in text.items()}
    assert got == want and list(got["member"]) == list(KEYS)
    assert all(jsonb_ordered(json.loads(b)) for bodies in text.values() for b in bodies.values())
    assert list(want["member"]["opening_finding"]) != list(got["member"]["opening_finding"])            # the order is jsonb's, not the rule's
    member, internal = got["member"], got["internal"]
    opening = member["opening_finding"]
    assert opening["hour"]["index"] == 100 and member["peak_finder"]["lowest"]["hour"] == 100                    # the tie goes to the earlier hour
    assert [a["area"] for a in internal["opening_finding"]["areas"]] == ["TEPCO", "KANSAI"]                      # north to south, against byte order
    assert opening["station"] == {"key": "TEPCO/t1", "net_mw": -1.0} and internal["opening_finding"]["station"]["key"] == "kansai/a1"
    assert [a["area"] for a in opening["areas"]] == ["TEPCO"] and internal["share_below_zero"]["areas"]["TEPCO"][100] == 0.5
    assert (opening["eligible"], internal["opening_finding"]["eligible"], member["share_below_zero"]["left_out"]) == (6, 4, 2)   # 8 stations in the roster
    assert member["share_below_zero"]["rule_agreed"] is False and opening["margin_pp"] == 2 and opening["build_id"] == "r1"
    assert member["share_below_zero"]["areas"]["KANSAI"][0] == 0.0 and internal["share_below_zero"]["areas"]["KANSAI"][0] == 0.0   # a1's NaN hour: K2 alone


def _raised(key, value):
    """The case's series of `key` with `value` at the two lowest hours."""
    net = FIXTURE[key][3].copy()
    net[[100, 200]] = value
    return net


TINY = case_with(TEPCO__t1=("TEPCO", 1, 0, _raised("TEPCO/t1", 1.0)), kansai__a1=("KANSAI", 1, 1, _raised("kansai/a1", 0.5)))


def test_a_float_under_1e_4_as_the_opening_station_matches_the_loader_too(base, tmp_path, monkeypatch):
    want, got = old(base, TINY, tmp_path, monkeypatch), new(TINY)
    assert got == want
    station = got["member"]["opening_finding"]["station"]
    assert station["key"] == "TEPCO/t2" and 0 < -station["net_mw"] < 1e-4 and got["member"]["opening_finding"]["hour"]["index"] == 100


@pytest.mark.parametrize("change, defs, message", [
    ({"KANSAI__k4": ("KANSAI", 0, 1, None)}, DEFS, "stop: KANSAI/k4 is in the strict set but not in the member set"),
    ({"KANSAI__k4": ("KANSAI", 1, 0, None)}, DEFS, "stop: KANSAI/k4 is in the member set and "),
    ({}, {**DEFS, "opening_finding_agreed": "yes"}, "stop: opening_finding_agreed must be 0 or 1, not 'yes'"),
    ({}, {**DEFS, "opening_finding_margin_pp": "x"}, "stop: a build definition is not a number"),
    ({}, {k: v for k, v in DEFS.items() if k != "share_below_zero_rule_agreed"}, "stop: the run records no share_below_zero_rule_agreed: a named build definition"),
    ({}, {**DEFS, "opening_finding_margin_pp": "101"}, "stop: opening_finding_margin_pp must be a number from 0 to 100, not 101")])
def test_both_stop_alike_on_a_strict_station_outside_the_member_set_a_member_without_a_series_and_a_bad_definition(base, tmp_path, monkeypatch,
                                                                                                                   change, defs, message):
    with pytest.raises(SystemExit) as was:
        old(base, case_with(**change), tmp_path, monkeypatch, defs=defs)
    with pytest.raises(ValueError) as now:
        new(case_with(**change), defs=defs)
    assert message in str(was.value) and message in str(now.value)


def test_the_stage_stops_on_a_run_without_a_record_no_area_and_an_area_the_order_does_not_hold():
    with pytest.raises(ValueError, match="run r1 is not in metadata.build_info"):
        run_stage(database(build=False))
    with pytest.raises(ValueError, match="pub.area holds no area for run r1"):
        run_stage(database(areas={}))
    with pytest.raises(ValueError, match="stop: KANSAI/K2 is in area 'KANSAI', which is not among the register's areas"):
        run_stage(database(areas={"TEPCO": 3}))


def test_a_member_body_holding_a_strict_only_key_stops_and_the_check_is_the_loaders(base):
    with without_dt():
        rule, hidden = stage.rule(str(RULE), str(DISCLOSE))
        hidden = hidden.MEMBER_HIDDEN
    assert hidden == disclose.MEMBER_HIDDEN
    for body in ({"nested": [{"tier": "T1"}]}, {"a": {"Strict": 3}}, {"reason": "x"}, {"x": {"y": {"validationTier": "T1"}}}, {"buildId": "r"},
                 {"rule_code": "x", "areas": [{"area": "A"}]}):
        assert stage.leaks(body, hidden) == base.loader.leaks(body), body
    real = rule.opening_finding
    leaky = types.SimpleNamespace(FindingStop=rule.FindingStop, peak_finder=rule.peak_finder, share_below_zero=rule.share_below_zero,
                                  opening_finding=lambda *a, **k: {**real(*a, **k), "notes": [{"tierNote": 1}]})
    flags = [(k, u, bool(m), bool(s)) for k, (u, m, s, _) in FIXTURE.items()]
    nets = {k: net.tobytes() for k, (*_, net) in FIXTURE.items() if net is not None}
    with pytest.raises(ValueError, match=r"stop: a member body holds a key only the strict side may carry: body.opening_finding.notes\[0\].tierNote"):
        stage.rows(leaky, hidden, flags, nets, list(AREAS), DEFS, "r1")


def test_the_series_are_read_in_chunks_in_key_order_for_the_run_alone():
    con = database()
    run_stage(con)
    got = stage.series(con, "r1", chunk=2)
    assert list(got) == sorted((k for k, (*_, net) in FIXTURE.items() if net is not None), key=str.encode) and stage.CHUNK == 250
    assert all(got[k] == FIXTURE[k][3].tobytes() for k in got)                       # r0's TEPCO/t2 is not read


def test_disclose_is_unchanged_since_base_and_the_stage_loads_on_the_standard_library_and_numpy():
    """findings.py is not BASE's byte for byte since #1397: it takes the year's length from its series rather than a constant. The parity tests above
    run the retired loader at BASE beside the stage on the same FY2024 fixture and hold the bodies and the stops equal."""
    for path in ("dt/api/disclose.py",):
        got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{path}"], capture_output=True, text=True, encoding="utf-8")
        if got.returncode == 0:
            assert got.stdout == (REPO / path).read_text(encoding="utf-8"), path
    for path in (STAGE, RULE, DISCLOSE):
        imported = set(re.findall(r"(?m)^(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names) | {"numpy"}, (path.name, imported)
    assert stage.KEYS == KEYS and stage.DEFINITIONS == ("opening_finding_margin_pp", "opening_finding_agreed", "share_below_zero_rule_agreed")


def test_the_python_model_its_config_and_its_columns():
    relation, config = run_stage(database())
    assert config.seen == {"materialized": "table", "database": "memory"}
    assert relation.columns == ["audience", "key", "body"] and [str(t) for t in relation.types] == ["VARCHAR"] * 3
    assert [r[:2] for r in relation.fetchall()] == [(a, k) for a in ("member", "internal") for k in KEYS]
    assert "dt" in sys.modules and sys.modules["dt"] is dt and sys.modules["dt.api.disclose"] is disclose
    models = {m["name"]: m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"]}
    assert models["stg_pub__finding"]["findings_file"] == "{{ var('pub_target').findings_file }}"
    assert models["stg_pub__finding"]["disclose_file"] == "{{ var('pub_target').disclose_file }}"
    assert (RULE.resolve(), DISCLOSE.resolve()) == (REPO / "dt" / "publish" / "findings.py", REPO / "dt" / "api" / "disclose.py")
    assert models["stg_pub__finding"]["run_id"] == "{{ env_var(var('pub_target').run_id_var, '') }}"
    assert all(models[n]["tags"] == ["pub_after_series"] for n in ("stg_pub__finding", *NAMES.values()))
    assert stage.RUN_ID.pattern == PUB["run_id_pattern"].strip("^$")
    with pytest.raises(ValueError, match="not a publication run id"):
        run_stage(database(), run="r1'; drop")


# ---- the models and their tests, compiled and run in DuckDB --------------------------------------------------------------------------------------

REFS = {"stg_pub__finding": "stg_pub__finding", **{NAMES[a]: TABLES[a] for a in TABLES}}


def model_config(audience):
    captured = {}
    compiled(MODELS[audience], REFS, captured=captured)
    return captured | next(m["config"] for m in yaml.safe_load(PROPS.read_text(encoding="utf-8"))["models"] if m["name"] == NAMES[audience])


def build(con, run="r1"):
    """Step 5's findings for the run: the stage, then each model's merge as dbt-duckdb runs it. Returns the merge counts."""
    run_stage(con, run)
    con.execute("create or replace table stg_pub__finding as select * from stg_pub__finding_rows")
    counts = {}
    for audience, table in TABLES.items():
        con.execute(f"create or replace temp table {NAMES[audience]}__dbt_tmp as " + compiled(MODELS[audience], REFS, run))
        counts[audience] = con.execute(merge_sql(table, f"{NAMES[audience]}__dbt_tmp", model_config(audience))).fetchone()[0]
    return counts


def table(con, audience, run=None):
    where = "" if run is None else f" where run_id = '{run}'"
    return con.execute(f"select run_id, key, cast(body as varchar) from {TABLES[audience]}{where} order by run_id, key").fetchall()  # noqa: S608


def problems(con, *tests):
    return sorted(r for t in tests for r in con.execute(compiled(t, REFS)).fetchall())


def test_the_merge_inserts_a_second_build_changes_nothing_a_changed_definition_updates_the_runs_bodies_alone_and_the_other_run_stays_equal():
    con = database()
    other = {a: table(con, a, "r0") for a in TABLES}
    assert build(con) == {"member": 3, "internal": 3} and problems(con, STOPS, SERVED) == []
    after = {a: table(con, a) for a in TABLES}
    assert build(con) == {"member": 3, "internal": 3} and {a: table(con, a) for a in TABLES} == after     # a second build changes nothing
    con.execute("update stg_pub__build_values set value = '100' where name = 'opening_finding_margin_pp'")
    build(con)
    for a in TABLES:
        was, now = ({k: b for run, k, b in rows if run == "r1"} for rows in (after[a], table(con, a)))
        assert set(now) == set(was) == set(KEYS) and {k for k in now if now[k] != was[k]} == {"opening_finding"}, a
        assert json.loads(now["opening_finding"])["margin_pp"] == 100 and table(con, a, "r0") == other[a]
    assert problems(con, STOPS, SERVED) == []


def test_the_served_test_reads_json_values_so_jsonbs_number_text_and_spacing_are_no_difference():
    con = database(TINY)
    build(con)
    member = dict((k, b) for _, k, b in table(con, "member", "r1"))
    assert re.search(r"\d+e-0?5", member["opening_finding"])                                              # json.dumps prints the tiny value with an exponent
    for key, body in member.items():                                                                      # as jsonb prints it: numbers in plain decimals
        text = json.dumps(json.loads(body), indent=1)
        text = re.sub(r"-?\d+(?:\.\d+)?e-?\d+", lambda m: np.format_float_positional(float(m.group(0)), unique=True, trim="-"), text)
        con.execute("update pgdt_pub.pub.finding set body = ? where run_id = 'r1' and key = ?", [text, key])
    con.execute("update pgdt_pub.pub_internal.finding set body = ? where run_id = 'r1' and key = 'peak_finder'",
                [json.dumps(json.loads(dict((k, b) for _, k, b in table(con, "internal", "r1"))["peak_finder"]), separators=(",", ":"))])
    assert problems(con, SERVED) == []
    con.execute("update pgdt_pub.pub.finding set body = json_merge_patch(body, '{\"eligible\": 7}') where run_id = 'r1' and key = 'peak_finder'")
    assert problems(con, SERVED) == [("finding: served, not staged", "member", "peak_finder"), ("finding: staged, not served", "member", "peak_finder")]


def test_the_stops_catch_a_stray_key_a_missing_key_and_a_strict_only_key_in_a_member_body():
    con = database()
    build(con)
    con.execute("insert into pgdt_pub.pub_internal.finding values ('r1', 'stray', '{}')")
    con.execute("delete from pgdt_pub.pub.finding where run_id = 'r1' and key = 'share_below_zero'")
    con.execute("update pgdt_pub.pub.finding set body = json_merge_patch(body, '{\"station\": {\"validationTier\": \"T1\"}}') where run_id = 'r1' and key = 'opening_finding'")
    con.execute("update pgdt_pub.pub_internal.finding set body = json_merge_patch(body, '{\"reason\": \"x\"}') where run_id = 'r1' and key = 'peak_finder'")
    assert problems(con, STOPS) == [("pub.finding: a member body holds a key only the strict side may carry", "opening_finding"),
                                    ("pub.finding: the keys are not exactly opening_finding, peak_finder and share_below_zero", "share_below_zero"),
                                    ("pub_internal.finding: the keys are not exactly opening_finding, peak_finder and share_below_zero", "stray")]
    con.execute("update stg_pub__finding set body = json_merge_patch(body, '{\"areas\": [{\"reason\": 1}]}') where audience = 'member' and key = 'opening_finding'")
    assert ("stg_pub__finding member: a member body holds a key only the strict side may carry", "opening_finding") in problems(con, STOPS)


def test_the_models_merge_on_the_key_after_the_series_and_never_create_their_tables():
    for audience in TABLES:
        config = model_config(audience)
        assert (config["materialized"], config["incremental_strategy"], config["alias"]) == ("incremental", "merge", "finding")
        assert config["unique_key"] == ["run_id", "key"] and config["full_refresh"] is False
        assert config.get("schema") == (None if audience == "member" else "pub_internal") and config["tags"] == ["pub_after_series"]
        assert config["merge_clauses"]["when_matched"] == [{"action": "update", "mode": "explicit", "update": {"body": "DBT_INTERNAL_SOURCE.body"}}]
        with pytest.raises(CompilerError, match="never creates the table"):
            compiled(MODELS[audience], REFS, incremental=False)
        with pytest.raises(CompilerError, match="not a publication run id"):
            compiled(MODELS[audience], REFS, run="r1'; drop")
    assert model_config("member")["grants"] == {"select": ["pub_api_internal", "pub_api_ro"]} and "grants" not in model_config("internal")
    for test in (STOPS, SERVED):
        assert "config(tags=['pub_after_series'])" in test.read_text(encoding="utf-8"), test.name


def test_the_runbook_builds_the_findings_in_step_5_and_the_build_records_rollback_removes_them():
    text = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    section = text[text.index("## Building pub.key_number"):text.index("## Warehouse of record on ESI")]
    assert "pub_finding_internal" in section and "stg_pub__finding_stops" in section and MIGRATION.name in section and "load_findings" not in text
    assert "stg_pub__finding" in section[section.index("# 5. each run"):]
    record = (REPO / "db" / "pub" / "seal_run.py").read_text(encoding="utf-8")           # the run's discard (--discard)
    assert "table_name NOT IN ('area', 'service_area', 'frames', 'finding', 'lens_frame', 'lens_unit'," in record
    assert record.index("DELETE FROM pub.finding ") < record.index("DELETE FROM pub_internal.finding ") < record.index("DELETE FROM pub.frames ")


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

SQL = MIGRATION.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", x) for x in SQL.splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"
FOUND = ("pub.finding", "pub_internal.finding")


def test_the_migration_is_the_newest_of_both_databases_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612230800 (#1609) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612230600" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612230800"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612230800_lens_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    assert max(n for p in (REPO / "db").glob("migrate_*.sql") if (n := int(re.match(r"migrate_(\d+)_", p.name)[1])) < 202612231100) < 202612230600  # migrate_202612231100 (#1629) came after it
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_select_insert_and_body_never_delete_and_adds_both_triggers_on_the_existing_function():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT ON pub.finding, pub_internal.finding TO pub_build_w;",
                                                    "GRANT UPDATE (body) ON pub.finding, pub_internal.finding TO pub_build_w;"]
    assert "DELETE ON" not in FLAT and "FUNCTION metadata" not in FLAT.replace(f"EXECUTE FUNCTION {FUNCTION}", "") and "CREATE ROLE" not in FLAT
    for t in FOUND:
        assert (f"CREATE OR REPLACE TRIGGER finding_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON {t} FOR EACH ROW "
                f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE OR REPLACE TRIGGER") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "202612230600.'" in FLAT


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_thirteen_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    lenses = ("pub.lens_unit", "pub.lens_frame")                                                       # migrate_pub_202612230800 (#1609)
    held = {(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]} - {(t, p) for t in lenses for p in ("SELECT", "INSERT", "UPDATE")}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_]+)'\)", tail)) == {(t, c) for t, cs in role["update"].items() if t not in lenses for c in cs}
    for t in FOUND:
        assert role["update"][t] == ["body"] and t not in role["delete"] and t in role["select"] and t in role["insert"]
    triggered = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t WHERE NOT EXISTS \(SELECT 1 FROM pg_trigger", tail)[1]
    assert len(re.findall(r"'[a-z_.]+'", triggered)) == 13 and all(f"'{t}'" in triggered for t in FOUND) and "tgenabled = 'O'" in tail
    assert "unnest(ARRAY['run_id', 'key'])" in tail                                                    # no key column may be updated
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    for step in ("DROP TRIGGER finding_build_refuses_sealed_run ON pub.finding;", "DROP TRIGGER finding_build_refuses_sealed_run ON pub_internal.finding;",
                 "REVOKE UPDATE (body) ON pub.finding, pub_internal.finding FROM pub_build_w;",
                 "REVOKE SELECT, INSERT ON pub.finding, pub_internal.finding FROM pub_build_w;"):
        assert step in reversal, step
