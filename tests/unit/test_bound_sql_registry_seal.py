"""The run registry and the seal bind their values (#345, slice 2 of docs/proposals/2026-12-15_db_client_psycopg.md): level 1 of the plan's proof.

For every statement the slice converted, the statement as bound (dt.db.bind, which text, rows, frame and apply_pub.psql use) is compared with the
text the old code built by interpolation, for the values production passes: recorded-looking run ids, every utility of conf/run/fy2024.yaml, a
reason with an apostrophe. The old text is written out here from the old code, with `old_lit`, a copy of the deleted `runs.lit()`.
Where the text changes on purpose the test says so: a value holding a backslash is bound as an E'' string with the backslash doubled (other text,
the same value); the pull request lists those statements for the Lead's level-2 and level-3 proof. No database."""
import json
import pathlib
import sys
import types

import numpy as np
import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db" / "pub"))
import apply_pub  # noqa: E402
import seal_run  # noqa: E402

from dt.core import seal  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.db.client import ESTIMATES_SCHEMA as E  # noqa: E402  (the estimates schema, named once: the naming registry retires its spelling)
from dt.registry import fingerprint, run_record, runs  # noqa: E402

UTILITIES = yaml.safe_load((ROOT / "conf" / "run" / "fy2024.yaml").read_text(encoding="utf-8"))["regions"]
RUN_IDS = ["stage2_pvaware_fy2024_tepco", "trial_0911_kansai", "stage2_pvaware_fy2024_okinawa"]
REASON = "the Lead's GO on #345: the champion's inputs were reloaded after the 2026-09 revision"
PUB_RUNS = ["grid-0.5.2_fy2024", "fill1.2026-12-01"]


def old_lit(v):
    """runs.lit() as it was: the quoting the old statements used."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (dict, list)):
        return old_lit(runs.canonical_json(v)) + "::jsonb"
    return "'" + str(v).replace("'", "''") + "'"


class Recorder:
    """dt.db for the registry: binds as dt.db does, keeps every statement, answers from `answer(statement)`."""

    def __init__(self, answer=lambda s: "", psql_out=b"42\n"):
        self.seen, self.answer, self.psql_out = [], answer, psql_out

    def text(self, sql, params=None):
        s = bind(sql, params)
        self.seen.append(s)
        return self.answer(s)

    def rows(self, sql, params=None):
        out = self.text(sql, params)
        return out if isinstance(out, list) else [line.split("|") for line in out.splitlines() if line]

    def psql(self, args, **kw):
        self.seen.append(args[args.index("-c") + 1])
        return types.SimpleNamespace(returncode=0, stdout=self.psql_out, stderr=b"")


# ---- dt/registry/runs.py ------------------------------------------------------------------------------------------------------------------------------
SMALL, VIEW, BASE = "public_data.census_mesh_1km", "public_data.flow_estimation_input", "public_data.flow_measured"


def _inputs_db():
    def answer(s):
        if "to_regclass" in s:
            return "t"
        if s.startswith("SELECT count(*), max(ts)::text"):
            return [["10", "2025-03-31 23:00:00+09", "2026-09-01 00:00:00+00"]]
        if s == f"SELECT count(*) FROM {SMALL}":
            return "3"
        if s == f"SELECT count(*) FROM {VIEW}":
            return "10"
        if "information_schema.columns" in s:
            return "1"
        if s.startswith("SELECT max(ts)::text"):
            return "2025-03-31 23:00:00+09"
        if s.startswith("SELECT md5("):
            return "abc"
        if f"{E}.latest_ingestion" in s:
            return [["src", "2026-10-01 00:00:00+00"]]
        if "pg_rewrite" in s:
            return [[BASE]]
        raise AssertionError(s)
    return Recorder(answer)


@pytest.fixture
def two_tables(monkeypatch):
    """One table hashed exactly and the estimation view, too large to hash; no file or model is read."""
    from dt import config
    monkeypatch.setattr(fingerprint, "ENGINE_TABLES", (SMALL, VIEW))
    monkeypatch.setattr(fingerprint, "files", lambda rule: {})
    monkeypatch.setattr(fingerprint, "data_manifest", lambda: {"present": False})
    monkeypatch.setattr(config, "fingerprint", lambda version: {"model_sha256": "m"})
    monkeypatch.setattr(runs, "EXACT_MAX_ROWS", 5)


def _old_latest_load(table):
    s, t = table.split(".", 1)
    return f"""SELECT source_id, loaded_at::text FROM {E}.latest_ingestion
                    WHERE target_schema = {old_lit(s)} AND target_table = {old_lit(t)}
                    ORDER BY loaded_at DESC, source_id LIMIT 1"""


def _old_base_tables(relation):
    return f"""SELECT DISTINCT n.nspname || '.' || c.relname
                    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid
                    JOIN pg_class c ON c.oid = d.refobjid JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE w.ev_class = {old_lit(relation)}::regclass AND c.oid <> w.ev_class
                      AND c.relkind IN ('r', 'p') ORDER BY 1"""


def test_the_input_digest_statements_are_the_old_text(two_tables):
    db = _inputs_db()
    runs.collect_inputs("v6_5", db)
    t = VIEW
    assert db.seen == [
        f"SELECT to_regclass({old_lit(SMALL)}) IS NOT NULL",
        f"SELECT count(*) FROM {SMALL}",
        _old_latest_load(SMALL),
        f"SELECT md5(coalesce(string_agg(x::text, E'\\n' ORDER BY x::text), '')) FROM {SMALL} x",
        f"SELECT to_regclass({old_lit(VIEW)}) IS NOT NULL",
        f"SELECT count(*) FROM {VIEW}",
        _old_latest_load(VIEW),
        f"""SELECT count(*) FROM information_schema.columns
                                     WHERE table_schema = {old_lit(t.split(".")[0])}
                                       AND table_name = {old_lit(t.split(".")[1])} AND column_name = 'ts'""",
        f"SELECT max(ts)::text FROM {VIEW}",
        _old_base_tables(VIEW),
        _old_latest_load(BASE),
    ]


def test_the_scoped_input_digest_statements_are_the_old_text(two_tables):
    db = _inputs_db()
    fy = 2024
    runs.collect_inputs("v6_5", db, fy)
    assert db.seen[4:] == [
        f"SELECT to_regclass({old_lit(VIEW)}) IS NOT NULL",
        f"SELECT count(*), max(ts)::text, max(ingested_at)::text FROM {VIEW} WHERE fiscal_year = {fy}",
    ]


REG = {"reg_id": 7, "run_id": "stage2_pvaware_fy2024_tepco", "utility": "TEPCO", "code_commit": "abc", "code_in_repo": True, "code_dirty": False,
       "code_diff_sha256": None, "model_version": "v6_5", "model_sha256": "m", "params_sha256": "p", "parent_run_id": None, "parent_reg_id": None,
       "data_digest": "d", "input_change": None, "derived": {}}


def _registry_db(utility="TEPCO", champion=()):
    def answer(s):
        if "to_regclass" in s:
            return "t"
        if f"FROM {E}.run_registration" in s:
            return json.dumps(dict(REG, utility=utility))
        if f"FROM {E}.run_input" in s:
            return "[]"
        if f"FROM {E}.estimation_run" in s:
            return json.dumps({"utility": utility, "git_commit": "abc", "engine": "e", "created_at": "2026-08-01", "is_published": True})
        if f"{E}.champion" in s:
            return json.dumps(list(champion))
        raise AssertionError(s)
    return Recorder(answer)


@pytest.mark.parametrize("run_id", RUN_IDS)
def test_the_latest_registration_statements_are_the_old_text(run_id):
    db = _registry_db()
    runs.latest(run_id, db)
    assert db.seen[1:] == [
        f"""SELECT row_to_json(r) FROM (
                      SELECT * FROM {E}.run_registration WHERE run_id = {old_lit(run_id)}
                      ORDER BY reg_id DESC LIMIT 1) r""",
        f"""SELECT coalesce(json_agg(i ORDER BY kind, name), '[]') FROM {E}.run_input i
                      WHERE reg_id = {REG["reg_id"]}""",
    ]


@pytest.mark.parametrize("utility", UTILITIES)
@pytest.mark.parametrize("decision_ref", [None, "IWA-75"])
def test_promote_is_the_old_text_with_an_apostrophe_in_the_reason(utility, decision_ref):
    db = _registry_db(utility)
    run_id = f"stage2_pvaware_fy2024_{utility.lower()}"
    assert runs.promote(utility, run_id, REASON, decision_ref, db) == REG["reg_id"]
    assert db.seen[-1] == (
        f"BEGIN; UPDATE {E}.champion SET retired_at = now() "
        f"WHERE utility = {old_lit(utility)} AND retired_at IS NULL; "
        f"INSERT INTO {E}.champion (utility, run_id, reg_id, reason, decision_ref) "
        f"VALUES ({old_lit(utility)}, {old_lit(run_id)}, {REG['reg_id']}, {old_lit(REASON)}, {old_lit(decision_ref)}); COMMIT;"
    )
    assert "'the Lead''s GO on #345" in db.seen[-1]


@pytest.mark.parametrize("utility", UTILITIES)
def test_the_trail_statements_are_the_old_text(utility):
    run_id = f"stage2_pvaware_fy2024_{utility.lower()}"
    db = _registry_db(utility, champion=[{"run_id": run_id, "promoted_at": "2026-09-11", "reason": REASON}])
    runs.trail_run(run_id, db)
    assert f"""SELECT row_to_json(e) FROM (SELECT utility, git_commit, engine, created_at::text,
                       is_published FROM {E}.estimation_run WHERE run_id = {old_lit(run_id)}) e""" in db.seen
    assert f"""SELECT coalesce(json_agg(c), '[]') FROM {E}.champion c
                            WHERE utility = {old_lit(utility)} AND retired_at IS NULL""" in db.seen


INPUTS = [
    {"kind": "file", "name": "conf/model/v6_5/params.yaml", "digest": "sha256-lf:" + "a" * 64},
    {"kind": "manifest", "name": "data/MANIFEST.yaml", "digest": None, "rows": None},
    {"kind": "table", "name": SMALL, "digest": "md5:abc", "rows": 3, "source_id": "census_2020", "loaded_at": "2026-10-01 00:00:00+00"},
    {"kind": "table", "name": VIEW, "digest": "coarse:rows=10,latest=2025-03-31 23:00:00+09,loaded=2026-09-01", "rows": 94_000_000,
     "latest": "2025-03-31 23:00:00+09"},
]
PARAMS = {"engine": "dt.engine.estimate.v6_5", "fiscal_year": 2024, "period": {"start": "2024-04-01", "hours": 8760}, "z1_gate": [0.5, 3],
          "level": "capacity x LF_REAL x area adjustment"}
DERIVED = {"LF_REAL": 0.61, "PLOAD_SCALE": 1.02, "code_dirty_known": True}


@pytest.mark.parametrize("utility", UTILITIES)
@pytest.mark.parametrize("accept", [None, "census reloaded after the 2026-09 revision, the Lead's call"])
def test_register_is_the_old_text(utility, accept, monkeypatch):
    from dt import config
    from dt.registry import derived
    run_id, parent = f"trial_0911_{utility.lower()}", f"stage2_pvaware_fy2024_{utility.lower()}"
    code = {"commit": "0123456789abcdef0123456789abcdef01234567", "in_repo": True, "dirty": False, "diff_sha256": None}
    monkeypatch.setattr(runs, "code_state", lambda: code)
    monkeypatch.setattr(runs, "collect_inputs", lambda model_version, db, fiscal_year=None: INPUTS)
    monkeypatch.setattr(config, "fingerprint", lambda version: {"model_sha256": "m" * 64})
    monkeypatch.setattr(derived, "values", lambda version: DERIVED)
    parent_reg = dict(REG, reg_id=5, run_id=parent, inputs=INPUTS[:2])          # a parent with other inputs: the change is recorded with its reason
    monkeypatch.setattr(runs, "latest", lambda rid, db: parent_reg if rid == parent else None)
    db = Recorder(lambda s: "t")
    if accept is None:
        with pytest.raises(SystemExit, match="its inputs differ"):
            runs.register(run_id, utility, "v6_5", PARAMS, parent_run_id=parent, accept_input_change=accept, db=db)
        return
    assert runs.register(run_id, utility, "v6_5", PARAMS, parent_run_id=parent, accept_input_change=accept, db=db) == 42
    reg_cols = dict(run_id=run_id, utility=utility, code_commit=code["commit"], code_in_repo=code["in_repo"], code_dirty=code["dirty"],
                    code_diff_sha256=code["diff_sha256"], model_version="v6_5", model_sha256="m" * 64,
                    params_sha256=runs.sha256_text(runs.canonical_json(PARAMS)), params=PARAMS, parent_run_id=parent, parent_reg_id=5,
                    data_digest=runs.data_digest(INPUTS), input_change=accept, derived=DERIVED)
    values = ", ".join("(" + ", ".join(old_lit(i.get(k)) for k in ("kind", "name", "digest", "rows", "latest", "source_id", "loaded_at")) + ")"
                       for i in INPUTS)
    assert db.seen[-1] == (
        f"WITH r AS (INSERT INTO {E}.run_registration ({', '.join(reg_cols)}) "
        f"VALUES ({', '.join(old_lit(v) for v in reg_cols.values())}) RETURNING reg_id), "
        f"i AS (INSERT INTO {E}.run_input (reg_id, kind, name, digest, rows, latest, source_id, loaded_at) "
        f"SELECT r.reg_id, v.kind, v.name, v.digest, v.rows::bigint, v.latest, v.source_id, v.loaded_at::timestamptz "
        f"FROM r, (VALUES {values}) AS v(kind, name, digest, rows, latest, source_id, loaded_at) RETURNING 1) "
        f"SELECT reg_id FROM r, (SELECT count(*) FROM i) n;"
    )


def test_a_value_with_a_backslash_is_bound_as_an_e_string_the_named_change():
    """The one way the bound text differs from runs.lit(): psycopg writes a backslash doubled in an E'' string. The server reads the same value
    (standard_conforming_strings is on, so the old '...' kept the backslash as it was). No production value of this slice is known to hold one."""
    assert bind("SELECT %s", ["a\\b"]) == "SELECT  E'a\\\\b'" and old_lit("a\\b") == "'a\\b'"
    assert bind("SELECT %s", ["O'Neill"]) == f"SELECT {old_lit("O'Neill")}"
    assert bind("SELECT %s, %s, %s, %s", [None, True, False, 3]) == "SELECT NULL, true, false, 3"


# ---- dt/registry/fingerprint.py and run_record.py -----------------------------------------------------------------------------------------------------
def test_the_fingerprint_statements_are_the_old_text(monkeypatch):
    monkeypatch.setattr(fingerprint, "ENGINE_TABLES", (SMALL, VIEW))
    db = Recorder(lambda s: "1" if "information_schema" in s else [["3", "2025-03-31 23:00:00+09"]])
    fingerprint.tables(db)
    expected = []
    for t in (SMALL, VIEW):
        expected += ["SELECT count(*) FROM information_schema.columns "
                     f"WHERE table_schema=split_part('{t}','.',1) "
                     f"AND table_name=split_part('{t}','.',2) AND column_name='ts'",
                     f"SELECT count(*), max(ts)::text FROM {t}"]
    assert db.seen == expected


def test_the_run_record_statements_are_the_old_text():
    assert run_record.LOAD_SQL == (
        f"SELECT coalesce(json_object_agg(run_id, persist_record), '{{}}'::json) FROM {E}.estimation_run "
        "WHERE persist_record IS NOT NULL AND (persist_record->>'fiscal_year')::int = " + str(run_record.FISCAL_YEAR))
    assert run_record.FRESH_SQL == (
        "SELECT coalesce(json_agg(json_build_object('run_id', run_id, 'utility', utility, 'station_id', station_id, 'src', src, 'n', n)), '[]'::json) "
        "FROM (SELECT run_id, utility, station_id, coalesce(max(src), '') AS src, count(*) AS n FROM " + run_record.TABLE
        + " WHERE fiscal_year = " + str(run_record.FISCAL_YEAR) + " GROUP BY run_id, utility, station_id) t")


# ---- db/pub/seal_run.py and apply_pub.py ---------------------------------------------------------------------------------------------------------------
@pytest.fixture
def pub(monkeypatch):
    """apply_pub.psql, binding as it does; records each statement."""
    seen = []

    def psql(name, sql=None, data=None, single_transaction=False, read_only=None, params=None):
        seen.append(sql if params is None else bind(sql, params))
        return "0\n"
    monkeypatch.setattr(apply_pub, "psql", psql)
    return seen


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_seal_reads_are_the_old_text(run, pub):
    from dt.api import store
    seal_run.sealed("pgdt_pub", run)
    seal_run.resolves("pgdt_pub", run)
    seal_run.history_count("pgdt_pub", run)
    seal_run.rows_missing("pgdt_pub", run)
    seal_run.definitions_missing("pgdt_pub", run)
    names = ", ".join("'" + n + "'" for n in seal_run.REQUIRED_DEFINITIONS)
    like = seal_run.HISTORY_PREFIX.replace("_", chr(92) + "_")
    assert pub == [
        f"SELECT count(*) FROM metadata.build_definition WHERE run_id = '{run}' AND name = '{seal.SEAL_NAME}' AND value = '{run}'",
        store.KNOWN_RUN.replace("%s", f"'{run}'"),
        f"SELECT count(*) FROM metadata.build_definition WHERE run_id = '{run}' AND name LIKE '{like}%'",
        *[f"SELECT count(*) FROM {table} WHERE run_id = '{run}'" for table in seal.FILL_1_TABLES],
        f"SELECT name FROM metadata.build_definition WHERE run_id = '{run}' AND name IN ({names})",
    ]


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_loaders_question_whether_a_run_is_sealed_is_the_old_text(run, pub):
    apply_pub.refuse_if_sealed(run, "pgdt_pub")
    assert pub == [f"SELECT count(*) FROM metadata.build_definition WHERE run_id = '{run}' AND name = '{seal.SEAL_NAME}' AND value = '{run}'"]


@pytest.mark.parametrize("run", PUB_RUNS)
@pytest.mark.parametrize("event", ["rollback", "seal"])
def test_the_history_row_is_the_old_text(run, event):
    reason = "Add the legend scale and the headroom keys (#1050, #1008)"
    like = seal_run.HISTORY_PREFIX.replace("_", chr(92) + "_")
    assert seal_run.history_insert(run, event, reason) == (
        f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run}', '{seal_run.HISTORY_PREFIX}' || (count(*) + 1), "
        f"'{event} ' || to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI\"Z\"') || ': {reason}', NULL "
        f"FROM metadata.build_definition WHERE run_id = '{run}' AND name LIKE '{like}%'")


def test_the_reason_allowlist_still_refuses_a_quote_before_anything_is_bound():
    with pytest.raises(SystemExit, match="the reason must be"):
        seal_run.history_insert("r1", "rollback", "the Lead's GO, recorded on #345")


# ---- pipelines/persist_stage2_fy2024.py: the callers of the deleted runs.lit() ------------------------------------------------------------------------
OLD_SLOT_SQL = """INSERT INTO {schema}.estimation_run
  (run_id, utility, method, period_start, period_end, params, git_commit, created_by, created_at,
   is_published, notes, metrics, season, fy, rep_week, engine, level_method, persist_record)
  VALUES ({run_id}, {utility}, 'stage2_pvaware_unified', {start}, {end}, {params}, {commit},
          current_user, now(), false, {notes}, '{{}}'::jsonb, 'fullyear', {fy}, NULL,
          {engine}, 'capacity_structuralLF_sectorcurve', {persist_record})
  ON CONFLICT (run_id) DO UPDATE SET
    params = EXCLUDED.params, git_commit = EXCLUDED.git_commit, created_by = EXCLUDED.created_by,
    created_at = EXCLUDED.created_at, notes = EXCLUDED.notes, engine = EXCLUDED.engine,
    level_method = EXCLUDED.level_method, persist_record = EXCLUDED.persist_record,
    metrics = CASE WHEN {schema}.estimation_run.metrics = '{{}}'::jsonb THEN '{{}}'::jsonb
                   ELSE jsonb_build_object('superseded', {schema}.estimation_run.metrics,
                                           'superseded_at', now()::text,
                                           'reason', 'rows replaced by a re-run of persist; '
                                                     'awaiting the validator''s scorer') END"""


@pytest.fixture(scope="module")
def persist():
    import importlib.util
    spec = importlib.util.spec_from_file_location("persist_stage2_fy2024_bound", ROOT / "pipelines" / "persist_stage2_fy2024.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _old_slot_sql(persist, row, reg_id, params, commit):
    L = old_lit
    slot = {**params, "registration": reg_id, "z1_stations": row["z1"], "sector_curve_source": row["f_src"]}
    persist_record = L(json.dumps(row["record"], sort_keys=True, ensure_ascii=True, separators=(",", ":"))) + "::jsonb"
    notes = ("FY2024 full year, hourly; net flow, total demand and PV; one engine for every area; "
             "no examiner statistic in the estimate. Scores are attached by the validator's scorer.")
    params_sql = L(json.dumps(slot, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)) + "::jsonb"
    return OLD_SLOT_SQL.format(run_id=L(row["run_id"]), utility=L(row["utility"]),
                               start=L(str(persist.IDX[0].date())), end=L(str(persist.IDX[-1].date())), params=params_sql,
                               commit=L((commit or "")[:7]), notes=L(notes), fy=L(f"FY{persist.FY}"), engine=L(persist.ENGINE_ID),
                               persist_record=persist_record, schema=E)


@pytest.mark.parametrize("utility", UTILITIES)
def test_the_run_record_is_the_old_text_for_ascii_station_ids(persist, utility):
    row = dict(run_id=f"stage2_pvaware_fy2024_{utility.lower()}", utility=utility, z1=12, f_src="TEPCO calibration",
               record=dict(fiscal_year=2024, stations=2, rows=2 * 8760, by_src={"z1": [[utility, "S0012"]], "z2": [[utility, "S0013"]]}))
    params = persist.build_params(utility, persist.PUBLISHED_TABLE)
    for commit in ("0123456789abcdef", None):
        assert persist.slot_sql(row, 7, params, commit) == _old_slot_sql(persist, row, 7, params, commit)


def test_a_run_record_whose_json_holds_an_escape_is_the_same_value_in_other_text(persist):
    """The named change: a station id outside ASCII is a \\uXXXX escape in the record's JSON, so that literal is bound as an E'' string."""
    row = dict(run_id="stage2_pvaware_fy2024_kansai", utility="KANSAI", z1=1, f_src="x",
               record=dict(fiscal_year=2024, stations=1, rows=8760, by_src={"z1": [["KANSAI", chr(0x5317)]]}))
    params = persist.build_params("KANSAI", persist.PUBLISHED_TABLE)
    new, old = persist.slot_sql(row, 7, params, "abc"), _old_slot_sql(persist, row, 7, params, "abc")
    assert new != old and new.isascii()
    old_literal = old_lit(json.dumps(row["record"], sort_keys=True, ensure_ascii=True, separators=(",", ":")))
    assert new == old.replace(old_literal, " E" + old_literal.replace("\\", "\\\\"))


@pytest.mark.parametrize("utility", UTILITIES)
def test_the_persist_reads_are_the_old_text(persist, utility):
    db = Recorder(lambda s: "")
    persist._columns(db, persist.TRIAL_TABLE)
    persist.champion(utility, db)
    s, t = persist.TRIAL_TABLE.split(".")
    assert db.seen == [
        f"""SELECT string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
                       FROM information_schema.columns
                       WHERE table_schema = {old_lit(s)} AND table_name = {old_lit(t)}""",
        f"SELECT run_id FROM {E}.champion WHERE utility = {old_lit(utility)} AND retired_at IS NULL",
    ]


@pytest.mark.parametrize("utility", UTILITIES)
def test_the_replace_of_an_areas_rows_is_the_old_text(persist, utility, tmp_path):
    run_id = f"stage2_pvaware_fy2024_{utility.lower()}"
    hours = len(persist.IDX)
    r = {"stations": np.array(["S0012"]), "net": np.zeros((1, hours)), "gross": np.zeros((1, hours)), "pv": np.zeros((1, hours)),
         "src": np.array(["z1"]), "f_src": "x"}
    calls = []
    db = types.SimpleNamespace(psql=lambda args, **kw: calls.append(list(args)))
    persist.write_rows(utility, run_id, r, persist.PUBLISHED_TABLE, db, tmp_path)
    where = f"utility = {old_lit(utility)} AND fiscal_year = {persist.FY} AND run_id = {old_lit(run_id)}"
    (args,) = calls
    commands = [args[i + 1] for i, a in enumerate(args) if a == "-c"]
    assert commands[0] == persist.DELETE_SQL[persist.PUBLISHED_TABLE].format(where=where)
    assert f"FROM {persist.PUBLISHED_TABLE} WHERE {where};" in commands[2]
