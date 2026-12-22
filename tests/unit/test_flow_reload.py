"""The flow loaders' reload guard (dt/ingest/flow_reload.py) and the three loaders that use it.

Why it is tested this hard: a reload used to drop a whole utility partition (every fiscal year) and
reinsert every row at is_lt_truth = false, and the FY2024 loader dropped the parent table itself.
No loader sets is_lt_truth, so that silently erased a utility's answer key and moved its devices
into flow_estimation_input, which no contract could see. These tests pin: no loader can drop the
parent or a utility partition; a planted flag set survives a reload exactly; a planted mismatch
rolls everything back; other utilities and other fiscal years are never touched. A reload names the
one fiscal year it replaces: rows spilling into an adjacent year replace only that load's own source
files' rows there, and never another year that was loaded on its own (2026-10-24).

The database tests run inside one transaction that is rolled back, in a throwaway schema, so they
persist nothing wherever DT_DB_CONTAINER points; they skip when no database is reachable.
"""
import ast
import pathlib
import re
import sys
import uuid

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt import db  # noqa: E402
from dt.ingest import flow_reload as fr  # noqa: E402

# every database test runs in a schema named for this process, so two copies of the suite cannot collide (IWA-150)
SCH = "fr_test_" + uuid.uuid4().hex[:8]
H1, H2 = "1" * 64, "2" * 64          # two source_sha256 values: the same file name with different bytes

LOADERS = ["ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py"]


def _src(name):
    return (REPO / "dt" / "ingest" / name).read_text(encoding="utf-8")


# ---- no loader can drop the parent or a utility partition -------------------------------------
def _executable_strings(src):
    """Every string literal in the program that is not a docstring (comments are not in the AST).
    SQL text a loader sends is among them; prose explaining why a statement was removed is not."""
    tree = ast.parse(src)
    docs = set()
    for node in ast.walk(tree):
        if (isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)):
            docs.add(id(node.body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


@pytest.mark.parametrize("name", LOADERS)
def test_no_loader_drops_a_flow_measured_table(name):
    bad = [t for t in _executable_strings(_src(name)) if re.search(r"DROP\s+TABLE", t, re.I)]
    assert not bad, (name, bad[:1])


@pytest.mark.parametrize("name", LOADERS)
def test_every_loader_goes_through_the_guarded_reload(name):
    assert "flow_reload.run_reload(" in _src(name)
    assert "COPY public_data.flow_measured" not in _src(name)


@pytest.mark.parametrize("name", LOADERS)
def test_every_loader_declares_the_one_fiscal_year_it_replaces(name):
    # run_reload(db, util, rows, fiscal_year, ...): the year is the loader's FY, never inferred from the rows
    assert re.search(r"flow_reload\.run_reload\(\s*_db,\s*util,\s*\w+,\s*FY,", _src(name)), name


def test_the_generated_script_drops_nothing_and_truncates_only_the_declared_leaf():
    script = fr.build_script("TEPCO", 2024, "x\n")
    assert not re.search(r"DROP\s+TABLE", script, re.I)      # (ON COMMIT DROP on the temp table is fine)
    assert script.count("TRUNCATE") == 1
    assert "TRUNCATE public_data.flow_measured_tepco_fy2024;" in script
    assert "DELETE FROM public_data.flow_measured_tepco" not in script
    kyushu = fr.build_script("KYUSHU", 2024, "x\n", {2023: [("jisseki_local00_line_2024_09.csv", H1)]})
    assert kyushu.count("TRUNCATE") == 1 and "TRUNCATE public_data.flow_measured_kyushu_fy2024;" in kyushu
    assert ("DELETE FROM public_data.flow_measured_kyushu_fy2023 WHERE utility = 'KYUSHU' AND (source_file, source_sha256) IN "
            f"(('jisseki_local00_line_2024_09.csv', '{H1}'));") in kyushu
    assert "fiscal_year IN (2023,2024)" in kyushu              # flags captured and verified in both leaves


def test_the_spill_plan_names_each_adjacent_year_and_its_own_files():
    def row(fy, src, sha=H1):
        return ("CHUGOKU", fy, "line", "a#1", "2025-04-01 00:00:00", "1", "", "", "", "", "", "s", src, "t", sha, 1)
    rows = [row(2024, "a_2024_07.csv"), row(2025, "a_2024_07.csv"), row(2025, "b_2024_07.csv"), row(2023, "b_2024_07.csv")]
    assert fr.spill_plan(2024, rows) == {2023: [("b_2024_07.csv", H1)],
                                         2025: [("a_2024_07.csv", H1), ("b_2024_07.csv", H1)]}
    assert fr.spill_plan(2024, [row(2024, "a.csv")]) == {}
    # a year-less name reused with other bytes is another file
    assert fr.spill_plan(2024, [row(2024, "kikan00_line.csv"), row(2025, "kikan00_line.csv", H2)]) == {
        2025: [("kikan00_line.csv", H2)]}


def test_a_spill_two_years_away_or_no_row_of_the_declared_year_is_refused():
    def row(fy):
        return ("TEPCO", fy, "line", "a#1", "2024-04-01 00:00:00", "1", "", "", "", "", "", "s", "f.csv", "t", H1, 1)
    with pytest.raises(ValueError, match="not adjacent"):
        fr.spill_plan(2023, [row(2023), row(2025)])
    with pytest.raises(ValueError, match="no row belongs"):
        fr.spill_plan(2025, [row(2024)])
    with pytest.raises(ValueError, match="not adjacent"):
        fr.build_script("TEPCO", 2023, "x\n", {2025: [("f.csv", H1)]})


def test_a_spill_file_name_that_is_not_plain_or_has_no_sha256_is_refused():
    bad = ("TEPCO", 2025, "line", "a#1", "2025-04-01 00:00:00", "1", "", "", "", "", "", "s", "f'); DROP--", "t", H1, 1)
    ok = ("TEPCO", 2024, "line", "a#1", "2024-04-01 00:00:00", "1", "", "", "", "", "", "s", "f.csv", "t", H1, 1)
    with pytest.raises(ValueError, match="not a plain name"):
        fr.spill_plan(2024, [ok, bad])
    for sha in ("", "abc", H1[:-1] + "'"):
        unhashed = ok[:1] + (2025,) + ok[2:14] + (sha, 1)
        with pytest.raises(ValueError, match="not a plain name with a sha256"):
            fr.spill_plan(2024, [ok, unhashed])
    with pytest.raises(ValueError, match="not plain"):
        fr.build_script("TEPCO", 2024, "x\n", {2025: [("f'); DROP--", H1)]})
    with pytest.raises(ValueError, match="not plain"):
        fr.build_script("TEPCO", 2024, "x\n", {2025: ["f.csv"]})            # a bare name, no sha256
    with pytest.raises(ValueError):
        fr.build_script("TEPCO", 2024, "x\n", {2025: []})


def test_years_without_a_leaf_are_refused_not_sent_to_the_default_partition():
    with pytest.raises(ValueError):
        fr.build_script("TEPCO", 2026, "x\n")
    with pytest.raises(ValueError):
        fr.build_script("TEPCO", 2025, "x\n", {2026: ["f.csv"]})


def test_a_utility_or_schema_that_is_not_a_plain_name_is_refused():
    with pytest.raises(ValueError):
        fr.build_script("TEPCO'; DROP", 2024, "x\n")
    with pytest.raises(ValueError):
        fr.build_script("TEPCO", 2024, "x\n", schema="public_data; drop")


def test_rows_carry_the_flag_for_flagged_pairs_only():
    r1 = ("T", 2024, "line", "a#1", "2024-04-01 00:00:00", "1.0", "n", "m", "", "", "", "s", "f", "t", "", 1)
    r2 = ("T", 2024, "line", "b#1", "2024-04-01 00:00:00", "1.0", "n", "m", "", "", "", "s", "f", "t", "", 1)
    lines = fr.rows_to_csv([r1, r2], {(2024, "a#1")}).splitlines()
    assert lines[0].endswith(",t") and lines[1].endswith(",f")


class _FakeDb:
    def __init__(self, flagged, rc=0):
        self.flagged, self.rc, self.script = flagged, rc, None

    def rows(self, sql):
        return [[str(a), b] for a, b in self.flagged]

    def psql(self, args, input=None, capture_output=True):
        self.script = input.decode("utf-8")

        class P:
            returncode, stderr = self.rc, b"boom"
        return P()


def test_run_reload_carries_the_database_flags_into_the_script_and_reports_failure():
    row = ("T", 2024, "line", "a#1", "2024-04-01 00:00:00", "1.0", "n", "m", "", "", "", "s", "f", "t", H1, 1)
    d = _FakeDb([(2024, "a#1")])
    years, n = fr.run_reload(d, "TEPCO", [row], 2024)
    assert years == [2024] and n == 1 and ",t\n" in d.script and d.script.startswith("BEGIN;")
    with pytest.raises(RuntimeError):
        fr.run_reload(_FakeDb([], rc=3), "TEPCO", [row], 2024)
    spill = row[:1] + (2025,) + row[2:]
    d = _FakeDb([])
    years, _ = fr.run_reload(d, "TEPCO", [row, spill], 2024)
    assert years == [2024, 2025] and "TRUNCATE public_data.flow_measured_tepco_fy2024;" in d.script
    assert "TRUNCATE public_data.flow_measured_tepco_fy2025" not in d.script
    assert ("DELETE FROM public_data.flow_measured_tepco_fy2025 WHERE utility = 'TEPCO' AND (source_file, source_sha256) IN "
            f"(('f', '{H1}'));") in d.script


# ---- a year other than FY2024 waits for the Validator's declaration (the Validator on Zetrach-Solution/power-grid-dt-history#870) ------
def test_a_year_other_than_fy2024_is_refused_first_unless_the_validator_declared_it():
    script = fr.build_script("TOHOKU", 2025, "x\n", {2024: [("f.csv", H1)]})
    g = script.index("DO $declared$")
    assert g < script.index("DO $require$") < script.index("CREATE TEMP TABLE _others_before")   # before anything else
    assert "TRUNCATE" not in script                                                          # only its own rows go (own_year_sql)
    guard = script[g:script.index("END $declared$;")]
    assert "to_regclass('validation.flow_truth_year') IS NULL" in guard and "RAISE EXCEPTION" in guard
    assert "unnest(ARRAY[2025])" in guard and "d.utility = 'TOHOKU' AND d.fiscal_year = y" in guard   # the FY2024 spill needs none
    assert "unnest(ARRAY[2023])" in fr.build_script("TEPCO", 2023, "x\n", {2024: [("f.csv", H1)]})
    other = fr.build_script("TOHOKU", 2025, "x\n", declaration="fr_test.flow_truth_year")
    assert "to_regclass('fr_test.flow_truth_year')" in other and "FROM fr_test.flow_truth_year d" in other
    assert "validation." not in other
    with pytest.raises(ValueError):
        fr.build_script("TOHOKU", 2025, "x\n", declaration="validation.t; DROP")


def test_fy2024_keeps_its_script_without_the_declaration_check():
    for spill in (None, {2023: [("a.csv", H1)]}, {2025: [("a.csv", H1)]}):
        assert "flow_truth_year" not in fr.build_script("KYUSHU", 2024, "x\n", spill)
        assert "$declared$" not in fr.build_script("KYUSHU", 2024, "x\n", spill)


def test_run_reload_checks_the_declaration_and_no_loader_can_name_another_table():
    row = ("T", 2025, "line", "a#1", "2025-04-01 00:00:00", "1.0", "n", "m", "", "", "", "s", "f", "t", H1, 1)
    d = _FakeDb([])
    fr.run_reload(d, "TOHOKU", [row], 2025)
    assert "to_regclass('validation.flow_truth_year') IS NULL" in d.script
    for name in LOADERS:
        assert not re.search(r"declaration\s*=", _src(name)) and "flow_truth_year" not in _src(name), name


# ---- the FY2024 loader's schema step -----------------------------------------------------------
def _take(name):
    m = re.search(rf"^def {name}\(.*?(?=^\S)", _src("ingest_flow_measured_fy2024.py"), re.DOTALL | re.MULTILINE)
    assert m, name
    ns = {}
    exec(compile(m.group(0), name, "exec"), ns)
    return ns[name]


schema_step, selected_utilities = _take("schema_step"), _take("selected_utilities")
REGIONS = {"CHUGOKU": 1, "SHIKOKU": 1, "KYUSHU": 1, "CHUBU": 1}


def test_a_run_with_no_names_refuses_when_the_table_exists():
    with pytest.raises(SystemExit):
        schema_step(True, False, [], False)


def test_named_utilities_never_touch_the_schema():
    assert schema_step(True, False, ["CHUBU"], False) == "skip"


def test_rebuild_needs_the_flag_an_empty_table_and_no_names():
    assert schema_step(True, True, [], True) == "drop-and-create"
    with pytest.raises(SystemExit):
        schema_step(True, True, [], False)            # holds rows
    with pytest.raises(SystemExit):
        schema_step(True, True, ["CHUBU"], True)      # a name with a rebuild


def test_an_absent_table_is_created():
    assert schema_step(False, False, [], False) == "create"
    assert schema_step(False, False, ["CHUBU"], False) == "create"


def test_utility_names_are_checked_and_flags_are_not_names():
    assert selected_utilities(["chubu"], REGIONS) == ["CHUBU"]
    assert selected_utilities(["--rebuild-schema"], REGIONS) == []
    with pytest.raises(SystemExit):
        selected_utilities(["TEPCO"], REGIONS)


# ---- database behaviour, in a transaction that is rolled back --------------------------------
@pytest.fixture(scope="module")
def live_db(throwaway_db):
    try:
        db.rows("SELECT 1")
    except (SystemExit, OSError, FileNotFoundError) as e:
        pytest.skip(f"no reachable database: {e}")


@pytest.fixture(autouse=True)
def _superuser_for_the_throwaway_schema(monkeypatch):
    # CREATE SCHEMA needs more than the default role has. The opt-in is explicit and logged (dt/db/client.py),
    # in the per-test state directory the shared conftest sets. Reading, as in live_db above, needs nothing.
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")


SETUP = """
CREATE SCHEMA fr_test;
CREATE TABLE fr_test.flow_measured (
  utility text NOT NULL, fiscal_year int NOT NULL, equipment_type text NOT NULL, equipment_id text NOT NULL,
  ts timestamptz NOT NULL, flow_mw numeric, equipment_no text, equipment_name text, voltage_kv int,
  voltage_kv_sec int, flow_positive_dir text, scope text, source_file text NOT NULL, publication_tag text,
  source_sha256 text, load_batch_id bigint, ingested_at timestamptz NOT NULL DEFAULT now(),
  is_lt_truth boolean NOT NULL DEFAULT false,
  PRIMARY KEY (utility, fiscal_year, equipment_id, ts)) PARTITION BY LIST (utility);
"""


def _plant(util, fy, eid, flagged, n=2, src="old.csv", start="2024-04-01", sha=H1, batch="NULL"):
    return (f"INSERT INTO fr_test.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, "
            f"source_file, source_sha256, load_batch_id, is_lt_truth) SELECT '{util}', {fy}, 'line', '{eid}', "
            f"'{start} 00:00:00+00'::timestamptz + g * interval '1 hour', 1, '{src}', '{sha}', {batch}, {str(flagged).lower()} "
            f"FROM generate_series(1, {n}) g;")


def _spill_row(util="CHUGOKU", eid="c#1", ts="2025-04-01 00:00:00+00", batch=9):
    """The FY2024 file's last hour, 24:00 of 31 March, in the FY2025 leaf."""
    return (f"INSERT INTO fr_test.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, source_file, "
            f"source_sha256, load_batch_id) VALUES ('{util}', 2025, 'line', '{eid}', '{ts}', 1, 'fy2024.csv', '{H1}', {batch});")


# the batches a load other than FY2024 tells apart (own_year_sql): 1 is the new rows' batch (_row), 5 an earlier load of
# Chugoku's FY2025, 9 the FY2024 load whose last hour spilled into the FY2025 leaf
OWN_BATCHES = ("CREATE TABLE fr_test.raw_ingestion (ingestion_id bigint PRIMARY KEY, source_id text NOT NULL, status text, rows_loaded bigint);",
               "INSERT INTO fr_test.raw_ingestion (ingestion_id, source_id) VALUES (1, 'tso_flow_chugoku_fy2025'), "
               "(5, 'tso_flow_chugoku_fy2025'), (9, 'tso_flow_chugoku_fy2024');")


def _row(util, fy, eid, i, src="new.csv", day="2024-04-01", sha=H1):
    return (util, fy, "line", eid, f"{day} 0{i}:00:00+00", "2.0", "n", "m", "", "", "", "s", src, "t", sha, 1)


def _partitions(util, schema="fr_test"):
    """What migrate_074 declares for one utility, as DDL local to this file: the throwaway schema has its own partitions."""
    ul = util.lower()
    ddl = [f"CREATE TABLE {schema}.flow_measured_{ul} PARTITION OF {schema}.flow_measured FOR VALUES IN ('{util}') PARTITION BY RANGE (fiscal_year);"]
    ddl += [f"CREATE TABLE {fr.leaf(util, y, schema)} PARTITION OF {schema}.flow_measured_{ul} FOR VALUES FROM ({y}) TO ({y + 1});" for y in fr.LEAF_YEARS]
    ddl.append(f"CREATE TABLE {schema}.flow_measured_{ul}_rest PARTITION OF {schema}.flow_measured_{ul} DEFAULT;")
    return "\n".join(ddl)


def _run(statements, expect_error=False):
    ensure = "\n".join(_partitions(u) for u in ("TEPCO", "KANSAI", "KYUSHU", "CHUGOKU"))
    script = ("BEGIN;\n" + SETUP + ensure + "\n" + "\n".join(statements) + "\nROLLBACK;\n").replace("fr_test", SCH)
    assert not re.search(r"fr_test(?!_[0-9a-f]{8})", script)      # never the bare, shared schema name
    p = db.psql(["-q", "-tA", "-v", "ON_ERROR_STOP=0"], input=script.encode("utf-8"), capture_output=True)
    return p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def _reload_stmts(util, rows, flagged, label, fy=2024):
    body = fr.build_script(util, fy, fr.rows_to_csv(rows, flagged), fr.spill_plan(fy, rows), schema="fr_test",
                           transaction=False, declaration="fr_test.flow_truth_year", meta_schema="fr_test")
    return [f"SAVEPOINT {label};", body, ]


def _q(label, sql):
    return f"SELECT '{label}=' || ({sql});"


def _facts(out):
    return dict(l.split("=", 1) for l in out.splitlines() if re.match(r"^[a-z_0-9]+=", l))


def test_a_reload_replaces_one_leaf_keeps_the_flags_and_touches_nothing_else(live_db):
    plant = [
        _plant("TEPCO", 2023, "rescued#1", True), _plant("TEPCO", 2023, "rescued#2", True),
        _plant("TEPCO", 2024, "a#1", True), _plant("TEPCO", 2024, "b#1", False),
        _plant("KANSAI", 2024, "k#1", True),
    ]
    rows = [_row("TEPCO", 2024, e, i) for e in ("a#1", "b#1", "c#1") for i in (1, 2, 3)]
    out, err = _run(plant + _reload_stmts("TEPCO", rows, {(2024, "a#1")}, "s1") + [
        _q("tepco23", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND fiscal_year=2023"),
        _q("tepco23_flagged", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND fiscal_year=2023 AND is_lt_truth"),
        _q("tepco24", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND fiscal_year=2024"),
        _q("tepco24_new", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND fiscal_year=2024 AND source_file='new.csv'"),
        _q("tepco24_flagged_ids", "SELECT string_agg(DISTINCT equipment_id, ',') FROM fr_test.flow_measured WHERE utility='TEPCO' AND fiscal_year=2024 AND is_lt_truth"),
        _q("kansai", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='KANSAI'"),
    ])
    f = _facts(out)
    assert f["tepco23"] == "4" and f["tepco23_flagged"] == "4", (out, err)      # another year untouched
    assert f["tepco24"] == "9" and f["tepco24_new"] == "9", (out, err)          # the leaf is replaced
    assert f["tepco24_flagged_ids"] == "a#1", (out, err)                         # flags carried, none gained
    assert f["kansai"] == "2", (out, err)                                        # another utility untouched


def test_a_flagged_device_missing_from_the_new_rows_rolls_the_whole_reload_back(live_db):
    plant = [_plant("TEPCO", 2024, "a#1", True), _plant("TEPCO", 2024, "z#1", True), _plant("TEPCO", 2024, "b#1", False)]
    rows = [_row("TEPCO", 2024, e, i) for e in ("a#1", "b#1") for i in (1, 2)]    # z#1 is gone
    out, err = _run(plant + _reload_stmts("TEPCO", rows, {(2024, "a#1")}, "s2") + [
        "ROLLBACK TO SAVEPOINT s2;",
        _q("old_rows", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND source_file='old.csv'"),
        _q("new_rows", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='TEPCO' AND source_file='new.csv'"),
        _q("flagged_ids", "SELECT string_agg(DISTINCT equipment_id, ',' ORDER BY equipment_id) FROM fr_test.flow_measured WHERE is_lt_truth"),
    ])
    assert "is_lt_truth set changed" in err and "1 lost" in err, err
    f = _facts(out)
    assert f["old_rows"] == "6" and f["new_rows"] == "0" and f["flagged_ids"] == "a#1,z#1", (out, err)


def test_a_gained_flag_also_rolls_back(live_db):
    # the rows say a#1 is flagged although the database never had it flagged: a flag out of nowhere
    plant = [_plant("TEPCO", 2024, "a#1", False)]
    rows = [_row("TEPCO", 2024, "a#1", i) for i in (1, 2)]
    out, err = _run(plant + _reload_stmts("TEPCO", rows, {(2024, "a#1")}, "s3") + [
        "ROLLBACK TO SAVEPOINT s3;",
        _q("old_rows", "SELECT count(*) FROM fr_test.flow_measured WHERE source_file='old.csv'"),
    ])
    assert "1 gained" in err, err
    assert _facts(out)["old_rows"] == "2"


def test_a_load_spilling_into_an_adjacent_year_replaces_only_its_own_rows_there(live_db):
    # Kyushu: the January-February rows of the FY2024 files sit in the FY2023 leaf. A reload of FY2024 replaces
    # those rows (same source file) and nothing else in FY2023 (another file's FY2023 rows) or in FY2025.
    plant = [_plant("KYUSHU", 2023, "k#1", True, src="new.csv"), _plant("KYUSHU", 2023, "fy23#1", False, src="fy2023.csv"),
             _plant("KYUSHU", 2024, "k#1", True, src="new.csv"), _plant("KYUSHU", 2025, "keep#1", False, src="fy2025.csv")]
    rows = [_row("KYUSHU", 2023, "k#1", 5), _row("KYUSHU", 2024, "k#1", 5)]
    out, err = _run(plant + _reload_stmts("KYUSHU", rows, {(2023, "k#1"), (2024, "k#1")}, "s4") + [
        _q("new", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='KYUSHU' AND source_file='new.csv'"),
        _q("fy23_other", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='KYUSHU' AND source_file='fy2023.csv'"),
        _q("fy25", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='KYUSHU' AND fiscal_year=2025"),
        _q("flagged_pairs", "SELECT count(DISTINCT (fiscal_year, equipment_id)) FROM fr_test.flow_measured WHERE utility='KYUSHU' AND is_lt_truth"),
    ])
    f = _facts(out)
    assert f["new"] == "2" and f["fy23_other"] == "2" and f["fy25"] == "2" and f["flagged_pairs"] == "2", (out, err)


def test_reloading_a_year_never_wipes_a_neighbouring_year_loaded_on_its_own(live_db):
    # Chugoku: its hour-ending FY2024 file ends on 2025-04-01 00:00, which falls in FY2025. The old reload
    # truncated the FY2025 leaf with it; now a loaded FY2025 survives a FY2024 reload.
    plant = [_plant("CHUGOKU", 2024, "c#1", False, src="fy2024.csv"),
             _plant("CHUGOKU", 2025, "c#1", False, n=3, src="fy2025.csv", start="2025-04-01")]   # 01:00..03:00
    rows = [_row("CHUGOKU", 2024, "c#1", 5, src="fy2024.csv"),
            _row("CHUGOKU", 2025, "c#1", 0, src="fy2024.csv", day="2025-04-01")]                  # the boundary hour
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "s5") + [
        _q("fy25_own", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 AND source_file='fy2025.csv'"),
        _q("fy25_spill", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 AND source_file='fy2024.csv'"),
        _q("fy24", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2024"),
    ])
    f = _facts(out)
    assert f["fy25_own"] == "3" and f["fy25_spill"] == "1" and f["fy24"] == "1", (out, err)


def test_a_reused_file_name_from_another_year_keeps_its_rows(live_db):
    # Chugoku publishes year-less names (kikan00_line.csv) every year. FY2025 was loaded from its
    # kikan00_line.csv (bytes H2); FY2024 is then reloaded from its own kikan00_line.csv (bytes H1), whose
    # last hour, 2025-04-01 00:00, spills into FY2025. Only that spill row may be replaced there.
    plant = [_plant("CHUGOKU", 2024, "c#1", False, src="kikan00_line.csv", sha=H1),
             _plant("CHUGOKU", 2025, "c#1", False, n=3, src="kikan00_line.csv", start="2025-04-01", sha=H2),   # 01:00..03:00
             # the previous FY2024 load's spill hour, 2025-04-01 00:00
             "INSERT INTO fr_test.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, source_file, "
             f"source_sha256) VALUES ('CHUGOKU', 2025, 'line', 'c#1', '2025-04-01 00:00:00+00', 1, 'kikan00_line.csv', '{H1}');"]
    rows = [_row("CHUGOKU", 2024, "c#1", 5, src="kikan00_line.csv"),
            _row("CHUGOKU", 2025, "c#1", 0, src="kikan00_line.csv", day="2025-04-01")]
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "s10") + [
        _q("fy25_h2", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 "
                      f"AND source_sha256='{H2}'"),
        _q("fy25_h1", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 "
                      f"AND source_sha256='{H1}' AND flow_mw = 2"),
        _q("fy24", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2024"),
    ])
    f = _facts(out)
    assert f["fy25_h2"] == "3" and f["fy25_h1"] == "1" and f["fy24"] == "1", (out, err)


def test_a_spill_row_that_collides_with_another_files_row_stops_the_load(live_db):
    # the neighbouring year holds the same device and hour from its own file: the spill must not replace it
    plant = [_plant("CHUGOKU", 2024, "c#1", False, src="fy2024.csv"),
             _plant("CHUGOKU", 2025, "c#1", False, n=2, src="fy2025.csv", start="2025-04-01")]      # 01:00, 02:00
    rows = [_row("CHUGOKU", 2024, "c#1", 5, src="fy2024.csv"),
            _row("CHUGOKU", 2025, "c#1", 1, src="fy2024.csv", day="2025-04-01")]                    # 01:00 again
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "s6") + [
        "ROLLBACK TO SAVEPOINT s6;",
        _q("fy25_own", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 AND source_file='fy2025.csv'"),
        _q("fy24_old", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2024"),
    ])
    assert "duplicate key" in err, err
    f = _facts(out)
    assert f["fy25_own"] == "2" and f["fy24_old"] == "2", (out, err)


def test_a_year_loads_only_once_the_validator_has_declared_it(live_db):
    # FY2025 of Chugoku, three times: with no declaration table, with the table but no row for the year,
    # and with the row. Only the last loads; the first two raise before a row is touched.
    plant = [*OWN_BATCHES, _plant("CHUGOKU", 2025, "c#1", False, src="old.csv", start="2025-04-01", batch=5)]
    rows = [_row("CHUGOKU", 2025, "c#1", i, src="fy2025.csv", day="2025-05-01") for i in (1, 2, 3)]
    count = "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025"
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "s7", fy=2025) + [
        "ROLLBACK TO SAVEPOINT s7;", _q("absent", count),
        "CREATE TABLE fr_test.flow_truth_year (utility text, fiscal_year int, rule text, kind text);",
        "INSERT INTO fr_test.flow_truth_year VALUES ('CHUGOKU', 2024, 'r', 'explicit_list'), ('TOHOKU', 2025, 'r', 'explicit_list');",
    ] + _reload_stmts("CHUGOKU", rows, set(), "s8", fy=2025) + [
        "ROLLBACK TO SAVEPOINT s8;", _q("no_row", count),
        "INSERT INTO fr_test.flow_truth_year VALUES ('CHUGOKU', 2025, 'r', 'explicit_list');",
    ] + _reload_stmts("CHUGOKU", rows, set(), "s9", fy=2025) + [
        _q("declared", count),
        _q("declared_new", count + " AND source_file='fy2025.csv'"),
    ])
    assert "flow_truth_year does not exist" in err and "fiscal year 2025 has no row" in err, err
    f = _facts(out)
    assert f["absent"] == "2" and f["no_row"] == "2" and f["declared"] == "3" and f["declared_new"] == "3", (out, err)


# ---- a year other than FY2024 replaces only its own earlier rows (own_year_sql; the Validator, 2026-10-30) -------
DECLARED_2025 = ("CREATE TABLE fr_test.flow_truth_year (utility text, fiscal_year int, rule text, kind text);",
                 "INSERT INTO fr_test.flow_truth_year VALUES ('CHUGOKU', 2025, 'r', 'held');")


def test_a_fy2025_reload_keeps_the_fy2024_spill_and_any_other_load_and_replaces_its_own(live_db):
    plant = [*OWN_BATCHES, *DECLARED_2025, _spill_row(),
             _plant("CHUGOKU", 2025, "c#1", False, n=3, src="old.csv", start="2025-05-01", batch=5),
             _plant("CHUGOKU", 2025, "x#1", False, n=2, src="unbatched.csv", start="2025-06-01")]
    rows = [_row("CHUGOKU", 2025, "c#1", i, src="fy2025.csv", day="2025-05-01") for i in (1, 2)]
    count = "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025"
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "o1", fy=2025) + [
        _q("spill", count + " AND source_file='fy2024.csv' AND load_batch_id=9"),
        _q("own_old", count + " AND source_file='old.csv'"),
        _q("other", count + " AND source_file='unbatched.csv'"),
        _q("new", count + " AND source_file='fy2025.csv'"),
    ])
    f = _facts(out)
    assert f["spill"] == "1" and f["own_old"] == "0" and f["other"] == "2" and f["new"] == "2", (out, err)
    assert "ERROR" not in err, err


def test_a_new_row_on_the_fy2024_spill_hour_stops_the_load_and_keeps_the_spill(live_db):
    plant = [*OWN_BATCHES, *DECLARED_2025, _spill_row()]
    rows = [_row("CHUGOKU", 2025, "c#1", 0, src="fy2025.csv", day="2025-04-01")]                         # 04-01 00:00 again
    out, err = _run(plant + _reload_stmts("CHUGOKU", rows, set(), "o2", fy=2025) + [
        "ROLLBACK TO SAVEPOINT o2;",
        _q("spill", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025 AND load_batch_id=9"),
    ])
    assert "duplicate key" in err, err
    assert _facts(out)["spill"] == "1", (out, err)


def test_the_others_check_raises_when_a_row_of_another_load_changed(live_db):
    replace, check = fr.own_year_sql("CHUGOKU", 2025, schema="fr_test", meta_schema="fr_test")
    out, err = _run([*OWN_BATCHES, _spill_row(),
                     "SAVEPOINT c1;", replace, check, _q("unchanged", "SELECT 1"), "ROLLBACK TO SAVEPOINT c1;",
                     "SAVEPOINT c2;", replace, "UPDATE fr_test.flow_measured SET flow_mw = 9 WHERE load_batch_id = 9;", check,
                     "ROLLBACK TO SAVEPOINT c2;"])
    assert _facts(out).get("unchanged") == "1", (out, err)
    assert "rows of other loads in the FY2025 leaf changed" in err, err


def test_own_year_sql_names_its_own_source_and_refuses_a_schema_that_is_not_a_plain_name():
    replace, check = fr.own_year_sql("TOHOKU", 2023)
    assert "r.source_id = 'tso_flow_tohoku_fy2023'" in replace and "metadata.raw_ingestion" in replace
    assert replace.index("CREATE TEMP TABLE _others_before") < replace.index("DELETE FROM public_data.flow_measured_tohoku_fy2023 m")
    assert "TRUNCATE" not in replace and "RAISE EXCEPTION" in check
    script = fr.build_script("TOHOKU", 2023, "x\n", {2024: [("f.csv", H1)]})
    assert script.index("COPY") < script.index("END $verify$;") < script.index("DO $others$")
    with pytest.raises(ValueError):
        fr.own_year_sql("TOHOKU", 2025, meta_schema="metadata; DROP")


# ---- the follow-up the Validator asked for on Zetrach-Solution/power-grid-dt-history#870 (load_plan.md, section 5 (f)) -----------------------
# migrate_041's declaration table with its real columns (Platform's Zetrach-Solution/power-grid-dt-history#874), and the rule table it references (migrate_028's
# columns, the kind check widened to held and the unique key the foreign key needs).
TRUTH_TABLES_041 = """
CREATE TABLE fr_test.flow_truth_rule (utility text NOT NULL, rule text NOT NULL, rule_version integer NOT NULL,
  kind text NOT NULL CHECK (kind IN ('derived', 'explicit_list', 'empty', 'held')), description text NOT NULL, caveat text,
  PRIMARY KEY (utility, rule), UNIQUE (utility, rule, kind));
CREATE TABLE fr_test.flow_truth_year (utility text NOT NULL, fiscal_year integer NOT NULL, rule text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('derived', 'explicit_list', 'empty', 'held')), declared_by text NOT NULL,
  declared_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (utility, fiscal_year),
  FOREIGN KEY (utility, rule, kind) REFERENCES fr_test.flow_truth_rule (utility, rule, kind));
"""


def test_the_year_guard_asks_only_whether_a_row_exists_never_its_kind():
    sql = fr.declared_year_sql("CHUGOKU", [2025, 2023])
    probe = sql.split("WHERE NOT EXISTS", 1)[1]
    assert probe.strip().startswith("(SELECT 1 FROM validation.flow_truth_year d WHERE d.utility = 'CHUGOKU' AND d.fiscal_year = y)")
    assert "kind" not in sql and "rule" not in probe


def test_require_names_the_needed_partitions_and_issues_no_ddl():
    sql = fr.require_sql("TOHOKU", [2024, 2023], "fr_test")
    assert sql.startswith("DO $require$") and sql.rstrip().endswith("END $require$;")
    for name in ("fr_test.flow_measured_tohoku", fr.leaf("TOHOKU", 2023, "fr_test"), fr.leaf("TOHOKU", 2024, "fr_test")):
        assert f"'{name}'" in sql
    assert fr.leaf("TOHOKU", 2025, "fr_test") not in sql          # only the leaves the load needs
    assert "migrate_074" in sql and "RAISE EXCEPTION" in sql
    assert not re.search(r"\b(CREATE|ALTER|DROP|EXECUTE|TRUNCATE|INSERT|DELETE|UPDATE)\b", sql)
    with pytest.raises(ValueError):
        fr.require_sql("TOHOKU", [2030])                          # a year outside LEAF_YEARS is refused


def test_a_held_year_loads_and_so_does_every_other_declared_kind(live_db):
    # With migrate_041's real columns: a row of any kind, held included, declares the year for the loader. Whether a
    # held year reaches the estimation input is the view's business (migrate_041), not the loader's.
    rows = [_row("CHUGOKU", 2025, "c#1", i, src="fy2025.csv", day="2025-05-01") for i in (1, 2, 3)]
    count = "SELECT count(*) FROM fr_test.flow_measured WHERE utility='CHUGOKU' AND fiscal_year=2025"
    stmts = [TRUTH_TABLES_041, *OWN_BATCHES]
    for i, kind in enumerate(("held", "derived", "explicit_list", "empty")):
        stmts += [f"SAVEPOINT k{i};",
                  f"INSERT INTO fr_test.flow_truth_rule VALUES ('CHUGOKU', 'r_{kind}', 1, '{kind}', 'test rule', NULL);",
                  f"INSERT INTO fr_test.flow_truth_year (utility, fiscal_year, rule, kind, declared_by) "
                  f"VALUES ('CHUGOKU', 2025, 'r_{kind}', '{kind}', 'validator');"]
        stmts += _reload_stmts("CHUGOKU", rows, set(), f"l{i}", fy=2025)
        stmts += [_q(f"loaded_{kind}", count), f"ROLLBACK TO SAVEPOINT k{i};"]
    out, err = _run(stmts)
    f = _facts(out)
    assert {k: f.get(f"loaded_{k}") for k in ("held", "derived", "explicit_list", "empty")} == dict.fromkeys(
        ("held", "derived", "explicit_list", "empty"), "3"), (out, err)
    assert "ERROR" not in err, err


def test_a_reload_into_existing_partitions_needs_no_create_privilege(live_db):
    # The loader role has no DDL (loader_role_privileges note). Once the partitions exist, require_sql runs as a role
    # with USAGE only and succeeds; with one leaf missing it raises the migrate_074 message, not a privilege error.
    role = SCH + "_noddl"
    out, err = _run([
        f"CREATE ROLE {role} NOLOGIN;", f"GRANT USAGE ON SCHEMA fr_test TO {role};",
        f"SET ROLE {role};", fr.require_sql("CHUGOKU", [2024, 2025], "fr_test"), "SELECT 'existing=ok';", "RESET ROLE;",
        "SAVEPOINT m1;", f"DROP TABLE {fr.leaf('CHUGOKU', 2025, 'fr_test')};",
        f"SET ROLE {role};", fr.require_sql("CHUGOKU", [2024, 2025], "fr_test"), "SELECT 'missing=passed';",
        "ROLLBACK TO SAVEPOINT m1;", "RESET ROLE;",
    ])
    f = _facts(out)
    assert f.get("existing") == "ok", (out, err)
    assert "missing" not in f and "migrate_074" in err and "flow_measured_chugoku_fy2025" in err, (out, err)
    assert "permission denied" not in err, (out, err)


# ---- --rebuild-schema: what it may drop and what it must give back -----------------------------
def _fy2024_ns():
    """The fy2024 loader's pure pieces (constants and rebuild_blockers), taken from its source text."""
    src = _src("ingest_flow_measured_fy2024.py")
    a = src.index("REBUILT_VIEWS = ")
    b = src.index("# area -> its files (scope = system tier)")
    ns = {}
    exec(compile(src[a:b], "rebuild_pieces", "exec"), ns)
    return ns


def test_rebuild_refuses_when_a_dependent_view_cannot_be_recreated_from_the_repository():
    ns = _fy2024_ns()
    ns["rebuild_blockers"]([])
    ns["rebuild_blockers"](["public_data.flow_estimation_input", "validation.flow_lt_truth"])
    with pytest.raises(SystemExit) as e:
        ns["rebuild_blockers"](["canonical.v_flow_canon", "public_data.flow_estimation_input"])
    assert "canonical.v_flow_canon" in str(e.value)


def test_rebuild_restores_the_column_and_both_views(live_db):
    ns = _fy2024_ns()
    m2 = (REPO / "db" / "migrate_002_flow_measured.sql").read_text(encoding="utf-8")
    a = m2.index("CREATE TABLE public_data.flow_measured (")
    create = m2[a:m2.index("PARTITION BY LIST (utility);", a) + len("PARTITION BY LIST (utility);")]
    m4 = (REPO / "db" / "migrate_004_kyushu_datefix.sql").read_text(encoding="utf-8")
    to_test = lambda t: t.replace("public_data.", "fr_test.").replace("validation.", "fr_test.")
    script = chr(10).join([
        "BEGIN;", "CREATE SCHEMA fr_test;",
        to_test(create) + ";",                         # migrate_002's table: no is_lt_truth
        to_test(ns["RESTORE_COLUMN_SQL"]) + ";",
        to_test(m4),                                   # migrate_004's two views
        _partitions("TEPCO"),
        "INSERT INTO fr_test.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, source_file, is_lt_truth) "
        "VALUES ('TEPCO', 2024, 'line', 'a#1', '2024-05-01', 1, 'f', true), ('TEPCO', 2024, 'line', 'b#1', '2024-05-01', 1, 'f', false);",
        "SELECT 'column=' || count(*) FROM information_schema.columns WHERE table_schema='fr_test' AND table_name='flow_measured' AND column_name='is_lt_truth';",
        "SELECT 'input=' || count(*) || ':' || min(equipment_id) FROM fr_test.flow_estimation_input;",
        "SELECT 'truth=' || count(*) || ':' || min(equipment_id) FROM fr_test.flow_lt_truth;",
        "ROLLBACK;"])
    p = db.psql(["-q", "-tA", "-v", "ON_ERROR_STOP=1"], input=script.replace("fr_test", SCH).encode("utf-8"), capture_output=True)
    f = _facts(p.stdout.decode("utf-8", "replace"))
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")[:400]
    assert f["column"] == "1" and f["input"] == "1:b#1" and f["truth"] == "1:a#1", f



def test_the_loader_restores_the_column_then_the_views_after_the_table_and_checks_they_exist():
    src = _src("ingest_flow_measured_fy2024.py")
    i2 = src.index("migrate_002_flow_measured.sql\", encoding")
    ic = src.index("psql(RESTORE_COLUMN_SQL)")
    i4 = src.index("migrate_004_kyushu_datefix.sql\", encoding")
    im = re.search(r"_missing = \[\s*v for v in REBUILT_VIEWS", src).start()
    assert i2 < ic < i4 < im
    assert "rebuild_blockers([r for r in psql(DEPENDENTS_SQL)" in src


# ---- review of Zetrach-Solution/power-grid-dt-history#139: the verification is tested without a database, the old batch outlives a refusal ----
def test_the_verification_compares_the_flagged_set_in_both_directions_and_raises():
    """Without a database (so the Linux job sees a mutation too): the generated script must contain a
    lost-direction check, a gained-direction check, a raise on either, and nothing may neutralise it."""
    script = fr.build_script("TEPCO", 2024, "x\n")
    verify = script[script.index("DO $verify$"):script.index("END $verify$;")]
    # lost: a captured pair with no flagged row after the load
    assert "FROM _flagged f" in verify and "NOT EXISTS (SELECT 1 FROM public_data.flow_measured m" in verify
    assert "m.is_lt_truth" in verify
    # gained: a flagged pair after the load that was not captured
    assert "NOT EXISTS (SELECT 1 FROM _flagged f WHERE f.fiscal_year = n.fiscal_year" in verify
    assert "IF lost > 0 OR gained > 0 THEN" in verify and "RAISE EXCEPTION" in verify
    # it runs after the COPY and before anything that follows it commits
    assert script.index("FROM STDIN") < script.index("DO $verify$") < script.index("COMMIT;")
    assert "IF false" not in verify and "IF true" not in verify


def test_after_sql_runs_inside_the_transaction_after_the_verification():
    script = fr.build_script("TEPCO", 2024, "x\n", after_sql="SELECT 'AFTER';")
    assert script.index("END $verify$;") < script.index("SELECT 'AFTER';") < script.index("COMMIT;")


def test_the_superseded_batch_sql_keeps_a_batch_still_named_by_a_row_and_validates_its_input():
    sql = fr.superseded_batches_sql("tso_flow_tepco_fy2024", 12, "TEPCO")
    assert "r.ingestion_id <> 12" in sql and "NOT EXISTS (SELECT 1 FROM public_data.flow_measured m" in sql
    assert "m.load_batch_id = r.ingestion_id" in sql
    with pytest.raises(ValueError):
        fr.superseded_batches_sql("x'; DROP", 1, "TEPCO")


BATCH_SETUP = ("CREATE TABLE fr_test.raw_ingestion (ingestion_id bigint PRIMARY KEY, source_id text NOT NULL, status text, rows_loaded bigint);",
               "INSERT INTO fr_test.raw_ingestion (ingestion_id, source_id, status) VALUES (1, 'src', 'success'), (7, 'src', 'success'), (9, 'other', 'success'), (2, 'src', 'partial');")


def _plant_batch(util, fy, eid, flagged, batch):
    return (f"INSERT INTO fr_test.flow_measured (utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw, "
            f"source_file, load_batch_id, is_lt_truth) VALUES ('{util}', {fy}, 'line', '{eid}', '2024-04-01', 1, 'old.csv', "
            f"{batch}, {str(flagged).lower()});")


def _row_b(util, fy, eid, batch):
    return (util, fy, "line", eid, "2024-04-01 01:00:00+00", "2.0", "n", "m", "", "", "", "s", "new.csv", "t", "", batch)


def test_a_refused_reload_leaves_the_old_batch_row_in_place(live_db):
    plant = [*BATCH_SETUP, _plant_batch("TEPCO", 2024, "a#1", True, 1), _plant_batch("TEPCO", 2024, "z#1", True, 1)]
    rows = [_row_b("TEPCO", 2024, "a#1", 2)]                                   # z#1 is gone: the reload is refused
    body = fr.build_script("TEPCO", 2024, fr.rows_to_csv(rows, {(2024, "a#1")}), schema="fr_test", transaction=False,
                           after_sql=fr.superseded_batches_sql("src", 2, "TEPCO", schema="fr_test", meta_schema="fr_test"))
    out, err = _run(plant + ["SAVEPOINT sb;", body, "ROLLBACK TO SAVEPOINT sb;",
                             _q("batches", "SELECT string_agg(ingestion_id::text, ',' ORDER BY ingestion_id) FROM fr_test.raw_ingestion"),
                             _q("rows_pointing_at_1", "SELECT count(*) FROM fr_test.flow_measured WHERE load_batch_id = 1")])
    assert "is_lt_truth set changed" in err, err
    f = _facts(out)
    assert f["batches"] == "1,2,7,9" and f["rows_pointing_at_1"] == "2", (out, err)    # nothing deleted, nothing dangling


def test_a_successful_reload_removes_the_superseded_batch_but_not_one_a_row_still_names(live_db):
    # batch 1 is named only by rows this reload replaces; batch 7 by a row in a leaf it does not touch
    plant = [*BATCH_SETUP, _plant_batch("TEPCO", 2024, "a#1", True, 1), _plant_batch("TEPCO", 2023, "r#1", False, 7)]
    rows = [_row_b("TEPCO", 2024, "a#1", 2)]
    body = fr.build_script("TEPCO", 2024, fr.rows_to_csv(rows, {(2024, "a#1")}), schema="fr_test", transaction=False,
                           after_sql=fr.superseded_batches_sql("src", 2, "TEPCO", schema="fr_test", meta_schema="fr_test"))
    out, err = _run(plant + ["SAVEPOINT sb;", body,
                             _q("batches", "SELECT string_agg(ingestion_id::text, ',' ORDER BY ingestion_id) FROM fr_test.raw_ingestion")])
    assert _facts(out)["batches"] == "2,7,9", (out, err)    # 1 removed, 7 kept (still named), 9 another source, 2 is the new batch


def test_kyushus_shifted_january_february_rows_in_the_fy2023_leaf_keep_their_flags(live_db):
    # the two FY2024 Kyushu files put their January-February rows in the FY2023 leaf (migrate_004's shift); the
    # 75 flagged transformers are there, and a reload must capture and reapply them with the FY2024 leaf's
    plant = [_plant("KYUSHU", 2023, "kt#1", True, src="new.csv"), _plant("KYUSHU", 2023, "kl#1", False, src="new.csv"),
             _plant("KYUSHU", 2024, "kt#1", True, src="new.csv"), _plant("KYUSHU", 2024, "kl#1", False, src="new.csv")]
    rows = [_row("KYUSHU", y, e, 1) for y in (2023, 2024) for e in ("kt#1", "kl#1")]
    out, err = _run(plant + _reload_stmts("KYUSHU", rows, {(2023, "kt#1"), (2024, "kt#1")}, "sk") + [
        _q("flag23", "SELECT string_agg(DISTINCT equipment_id, ',') FROM fr_test.flow_measured WHERE utility='KYUSHU' AND fiscal_year=2023 AND is_lt_truth"),
        _q("flag24", "SELECT string_agg(DISTINCT equipment_id, ',') FROM fr_test.flow_measured WHERE utility='KYUSHU' AND fiscal_year=2024 AND is_lt_truth"),
        _q("n23", "SELECT count(*) FROM fr_test.flow_measured WHERE utility='KYUSHU' AND fiscal_year=2023"),
    ])
    f = _facts(out)
    assert f["flag23"] == "kt#1" and f["flag24"] == "kt#1" and f["n23"] == "2", (out, err)   # the old spill replaced


@pytest.mark.parametrize("name", LOADERS)
def test_no_loader_deletes_its_old_batch_outside_the_reload_transaction(name):
    bad = [t for t in _executable_strings(_src(name)) if re.search(r"DELETE\s+FROM\s+metadata\.raw_ingestion", t, re.I)]
    assert not bad, (name, bad[:1])
    assert "finish_sql(sid, bid, util)" in _src(name)


def test_the_fy2024_loader_leaves_an_existing_table_catalog_row_untouched():
    strings = _executable_strings(_src("ingest_flow_measured_fy2024.py"))
    assert not [t for t in strings if re.search(r"DELETE\s+FROM\s+metadata\.table_catalog", t, re.I)]
    ins = [t for t in strings if "INSERT INTO metadata.table_catalog" in t]
    assert ins and all("WHERE NOT EXISTS" in t for t in ins)


def test_finish_sql_marks_the_batch_success_with_its_row_count_then_drops_the_superseded_ones():
    sql = fr.finish_sql("src", 2, "TEPCO", schema="fr_test", meta_schema="fr_test")
    assert sql.index("status = 'success'") < sql.index("DELETE FROM")
    assert "m.load_batch_id = 2" in sql and "rows_loaded = (SELECT count(*)" in sql


def test_success_is_committed_with_the_rows_and_a_refusal_leaves_the_batch_partial(live_db):
    after = fr.finish_sql("src", 2, "TEPCO", schema="fr_test", meta_schema="fr_test")
    plant = [*BATCH_SETUP, _plant_batch("TEPCO", 2024, "a#1", True, 1), _plant_batch("TEPCO", 2024, "z#1", True, 1)]
    ok_rows = [_row_b("TEPCO", 2024, "a#1", 2), _row_b("TEPCO", 2024, "z#1", 2)]
    bad_rows = [_row_b("TEPCO", 2024, "a#1", 2)]                  # z#1 is gone: refused
    flagged = {(2024, "a#1"), (2024, "z#1")}
    good = fr.build_script("TEPCO", 2024, fr.rows_to_csv(ok_rows, flagged), schema="fr_test", transaction=False, after_sql=after)
    bad = fr.build_script("TEPCO", 2024, fr.rows_to_csv(bad_rows, flagged & {(2024, "a#1")}), schema="fr_test",
                          transaction=False, after_sql=after)
    out, err = _run(plant + ["SAVEPOINT s_ok;", good,
                             _q("ok_status", "SELECT status || ':' || rows_loaded FROM fr_test.raw_ingestion WHERE ingestion_id = 2"),
                             "ROLLBACK TO SAVEPOINT s_ok;", "SAVEPOINT s_bad;", bad, "ROLLBACK TO SAVEPOINT s_bad;",
                             _q("bad_status", "SELECT status || ':' || coalesce(rows_loaded::text, 'null') FROM fr_test.raw_ingestion WHERE ingestion_id = 2")])
    f = _facts(out)
    assert f["ok_status"] == "success:2", (out, err)               # the count and the status commit with the rows
    assert f["bad_status"] == "partial:null", (out, err)           # a refused reload leaves the batch as it was


# ---- what a load other than FY2024 does not load, and its duplicates (no database) -------------------------------
def _r(fy, eid, ts, flow="1.0", src="f.csv"):
    return ("TOHOKU", fy, "line", eid, ts, flow, "n", "m", "", "", "", "s", src, "t", H1, 1)


def test_a_load_other_than_fy2024_drops_its_fy2024_rows_and_a_last_hour_with_no_leaf():
    fy23 = [_r(2023, "a#1", "2024-03-31 23:00:00"), _r(2024, "a#1", "2024-04-01 00:00:00")]   # Tohoku's FY2023 last hour
    kept, dropped = fr.outside_the_year(2023, fy23)
    assert kept == fy23[:1] and dropped == fy23[1:]
    fy25 = [_r(2025, "a#1", "2026-03-31 23:00:00"), _r(2026, "a#1", "2026-04-01 00:00:00"),
            _r(2026, "a#1", "2026-04-01 01:00:00")]
    kept, dropped = fr.outside_the_year(2025, fy25)
    assert dropped == fy25[1:2] and kept == [fy25[0], fy25[2]]     # an hour past the boundary is still refused (_check)
    assert fr.outside_the_year(2024, fy23 + fy25) == (fy23 + fy25, [])          # FY2024 keeps everything


def test_a_row_dated_in_fy2024_that_is_not_the_years_last_hour_is_refused_not_dropped():
    """The Reviewer's case on Zetrach-Solution/power-grid-dt-history#962: an FY2025 file labelling January to March 2026 as 2025 puts those rows in FY2024,
    where they would have been dropped with a sha256 instead of stopping the load as spill_plan stops any other."""
    fy25 = [_r(2025, "a#1", "2025-12-31 23:00:00"), _r(2024, "a#1", "2025-01-01 00:00:00"),
            _r(2024, "a#1", "2025-03-31 23:00:00")]
    with pytest.raises(ValueError, match="2 rows of a FY2025 load are dated in FY2024"):
        fr.outside_the_year(2025, fy25)
    fy23 = [_r(2023, "a#1", "2024-03-31 23:00:00"), _r(2024, "a#1", "2024-04-01 01:00:00")]  # past the last hour
    with pytest.raises(ValueError, match="not its last hour .2024-04-01 00:00:00."):
        fr.outside_the_year(2023, fy23)
    fy22 = [_r(2022, "a#1", "2023-03-31 23:00:00"), _r(2024, "a#1", "2024-06-01 00:00:00")]
    with pytest.raises(ValueError, match="dated in FY2024"):
        fr.outside_the_year(2022, fy22)


def test_rows_digest_ignores_order_and_sees_a_changed_value():
    a, b = _r(2025, "a#1", "2025-04-01 01:00:00"), _r(2025, "b#1", "2025-04-01 01:00:00")
    assert fr.rows_digest([a, b]) == fr.rows_digest([b, a])
    assert fr.rows_digest([a, b]) != fr.rows_digest([a, _r(2025, "b#1", "2025-04-01 01:00:00", flow="2.0")])


def test_identical_repeats_collapse_and_a_differing_one_stops_a_year_other_than_fy2024():
    a = _r(2025, "a#1", "2026-02-01 01:00:00")
    kept, n, sha = fr.collapse_duplicates([a, _r(2025, "b#1", "2026-02-01 01:00:00"), a], 2025)
    assert len(kept) == 2 and n == 1 and sha == fr.rows_digest([a])
    assert fr.collapse_duplicates([a, _r(2025, "a#1", "2026-02-01 01:00:00", src="other.csv")], 2025)[1] == 1  # the file may differ
    with pytest.raises(ValueError, match="different values"):
        fr.collapse_duplicates([a, _r(2025, "a#1", "2026-02-01 01:00:00", flow="2.0")], 2025)
    first = _r(2024, "a#1", "2024-05-01 01:00:00")
    kept, n, _ = fr.collapse_duplicates([first, _r(2024, "a#1", "2024-05-01 01:00:00", flow="2.0")], 2024)
    assert kept == [first] and n == 1                                           # FY2024 keeps the first, as it always did
    assert fr.collapse_duplicates([], 2025) == ([], 0, "")


# ---- Write-Audit-Publish (#1460): the stage, the read-back and the publish -------------------------------------------------------------------
def _staged(fy=2025, flow="2.0", eid="a#1", hour=1, batch="7"):
    return ("CHUGOKU", fy, "line", eid, f"{fy}-05-01 0{hour}:00:00", flow, "n", "m", "", "", "", "s", "f.csv", "t", H1, batch)


def test_the_stage_writes_only_the_audit_table_with_no_flag_capture_no_declaration_check_and_no_ddl():
    rows = [_staged(), _staged(eid="b#1")]
    script = fr.stage_script("CHUGOKU", 2025, rows)
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;")
    assert script.index("DELETE FROM public_data.flow_measured_audit WHERE utility = 'CHUGOKU' AND declared_fiscal_year = 2025;") \
        < script.index("COPY public_data.flow_measured_audit (") < script.index("\\.\n") < script.index("UPDATE metadata.raw_ingestion")
    assert "declared_fiscal_year) FROM STDIN" in script and ",2025\n" in script
    assert f"'{fr.DIGEST_KEY}'::text, '{fr.staged_digest(rows)}'::text" in script and "WHERE ingestion_id IN (7)" in script
    for absent in ("_flagged", "is_lt_truth", "flow_truth_year", "$declared$", "$require$", "TRUNCATE", "CREATE", "ALTER", "DROP"):
        assert absent not in script, absent
    assert not re.search(r"public_data\.flow_measured(?!_audit)", script)


def test_run_reload_with_stage_reads_no_flags_and_sends_the_stage_with_its_after_sql():
    class Db(_FakeDb):
        def rows(self, sql):
            raise AssertionError("a stage reads no flags")
    d = Db([])
    years, n = fr.run_reload(d, "CHUGOKU", [_staged()], 2025, after_sql="SELECT 'AFTER';", stage=True)
    assert (years, n) == ([2025], 0) and "COPY public_data.flow_measured_audit" in d.script
    assert d.script.index("UPDATE metadata.raw_ingestion") < d.script.index("SELECT 'AFTER';") < d.script.index("COMMIT;")
    with pytest.raises(ValueError, match="not adjacent"):                                       # the rows are checked as a reload checks them
        fr.run_reload(Db([]), "CHUGOKU", [_staged(), _staged(fy=2023)], 2025, stage=True)
    with pytest.raises(RuntimeError, match="flow stage failed"):
        fr.run_reload(Db([], rc=3), "CHUGOKU", [_staged()], 2025, stage=True)


def test_the_staged_digest_is_the_same_for_the_loaders_text_and_the_numeric_read_back():
    loaded = [_staged(flow="5"), _staged(eid="b#1", flow="1e-05"), _staged(eid="c#1", flow=""), _staged(eid="d#1", flow="12.25")]
    read_back = [_staged(flow="5"), _staged(eid="b#1", flow="0.00001"), _staged(eid="c#1", flow=""), _staged(eid="d#1", flow="12.25")]
    assert fr.staged_digest(loaded) == fr.staged_digest(read_back)
    assert fr.staged_digest(loaded) != fr.staged_digest([*read_back[:3], _staged(eid="d#1", flow="12.5")])


class _PublishDb:
    """dt.db as the publish sees it: the staged batches, the staged rows read back, and the scripts it sends."""

    def __init__(self, batches, staged=()):
        self.batches, self.staged, self.scripts = batches, staged, []

    def rows(self, sql):
        return [list(b) for b in self.batches] if "flow_measured_audit" in sql else []

    def psql(self, args, input=None, capture_output=True):
        text = input.decode("utf-8")
        self.scripts.append(text)
        out = "".join(",".join(map(str, r)) + "\n" for r in self.staged) if text.startswith("COPY (SELECT") else ""

        class P:
            returncode, stdout, stderr = 0, out.encode("utf-8"), b""
        return P()


def test_a_held_chubu_fy2025_is_staged_and_its_publish_skips_with_the_hold_text_and_writes_nothing(capsys):
    from dt.ingest import flow_declaration as fd
    from dt.ingest import flow_publish as fp
    d = _PublishDb([("CHUBU", "2025", "7", "tso_flow_chubu_fy2025", "x")])
    assert fp.publish(d, fd.load()) == fd.SKIPPED == 99
    assert "CHUBU FY2025: declared for collection and held from load" in capsys.readouterr().err
    assert d.scripts == []                                                                       # nothing read back, nothing written
    assert fp.publish(_PublishDb([]), fd.load()) == 99                                           # nothing staged: no event either


def test_the_publish_checks_the_digest_then_reloads_through_run_reload_and_unstages_in_the_same_transaction():
    from dt.ingest import flow_publish as fp
    rows = [_staged(), _staged(eid="b#1", flow="1e-05")]
    back = [tuple(str(v) for v in r) for r in rows]                                              # as the CSV read-back gives them
    back[1] = (*back[1][:5], "0.00001", *back[1][6:])                                            # numeric's text of 1e-05
    declared = {"collection": {"CHUGOKU": {}}, "sources": [{"utility": "CHUGOKU", "fiscal_year": 2025}]}
    d = _PublishDb([("CHUGOKU", "2025", "7", "tso_flow_chugoku_fy2025", fr.staged_digest(rows))], back)
    assert fp.publish(d, declared) == 0
    read, reload = d.scripts
    assert read.startswith("COPY (SELECT") and "declared_fiscal_year = 2025" in read
    assert reload.startswith("BEGIN;") and "COPY public_data.flow_measured (" in reload and "$declared$" in reload
    assert reload.index("END $verify$;") < reload.index("status = 'success'") \
        < reload.index("DELETE FROM public_data.flow_measured_audit WHERE utility = 'CHUGOKU' AND declared_fiscal_year = 2025;") < reload.index("COMMIT;")
    bad = _PublishDb([("CHUGOKU", "2025", "7", "tso_flow_chugoku_fy2025", "0" * 64)], back)
    with pytest.raises(SystemExit, match="do not match the digest"):
        fp.publish(bad, declared)
    assert len(bad.scripts) == 1                                                                 # read back, never reloaded
    with pytest.raises(SystemExit, match="more than one staged batch"):
        fp.batches(_PublishDb([("CHUGOKU", "2025", "7", "s", "x"), ("CHUGOKU", "2025", "8", "s", "x")]))


def _letters(n=8):
    import random
    import string
    return "".join(random.choice(string.ascii_lowercase) for _ in range(n))


def _wap_schema(schema):
    """flow_measured, its CHUGOKU partitions, the batches, the declaration and the audit table (as migrate_202612221200 makes it), in `schema`."""
    return "\n".join([
        SETUP.replace("fr_test", schema), _partitions("CHUGOKU", schema),
        f"CREATE TABLE {schema}.raw_ingestion (ingestion_id bigint PRIMARY KEY, source_id text NOT NULL, status text, rows_loaded bigint, load_spec jsonb);",
        f"INSERT INTO {schema}.raw_ingestion (ingestion_id, source_id, status) VALUES (5, 'tso_flow_chugoku_fy2025', 'success'), "
        "(1, 'tso_flow_chugoku_fy2025', 'partial');",
        f"CREATE TABLE {schema}.flow_truth_year (utility text, fiscal_year int, rule text, kind text);",
        f"INSERT INTO {schema}.flow_truth_year VALUES ('CHUGOKU', 2025, 'r', 'explicit_list');",
        f"CREATE TABLE {schema}.flow_measured_audit (LIKE {schema}.flow_measured INCLUDING DEFAULTS, "
        "declared_fiscal_year int NOT NULL, staged_at timestamptz NOT NULL DEFAULT now());",
        _plant("CHUGOKU", 2025, "c#1", True, n=3, src="old.csv", start="2025-05-01", batch=5).replace("fr_test", schema),
    ])


def test_stage_then_publish_leaves_flow_measured_and_the_flags_as_a_direct_reload_does_and_the_audit_empty(live_db):
    direct, staged = "fr_wap_direct_" + _letters(), "fr_wap_staged_" + _letters()
    from dt.ingest import flow_publish as fp
    rows = [("CHUGOKU", 2025, "line", e, f"2025-05-01 0{i}:00:00", v, "n", "m", "66", "", "", "s", "fy2025.csv", "t", H1, "1")
            for e in ("c#1", "d#1") for i, v in ((1, "2.0"), (2, "1e-05"), (3, ""), (4, "7"))]
    snapshot = ("SELECT utility, fiscal_year, equipment_type, equipment_id, ts, flow_mw::text, equipment_name, voltage_kv, source_file, "
                "source_sha256, load_batch_id, is_lt_truth FROM {s}.flow_measured ORDER BY equipment_id, ts")
    flags = "SELECT DISTINCT fiscal_year, equipment_id FROM {s}.flow_measured WHERE is_lt_truth ORDER BY 1, 2"
    try:
        for s in (direct, staged):
            p = db.psql(["-q", "-v", "ON_ERROR_STOP=1"], input=f"CREATE SCHEMA {s};\n{_wap_schema(s)}\n".encode(), capture_output=True)
            assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
        sid = "tso_flow_chugoku_fy2025"
        fr.run_reload(db, "CHUGOKU", rows, 2025, schema=direct, after_sql=fr.finish_sql(sid, 1, "CHUGOKU", direct, direct),
                      declaration=f"{direct}.flow_truth_year", meta_schema=direct)
        fr.run_reload(db, "CHUGOKU", rows, 2025, schema=staged, meta_schema=staged, stage=True)
        before = "SELECT count(*) || ':' || string_agg(DISTINCT source_file, ',') FROM {s}.flow_measured"
        assert db.text(before.format(s=staged)) == "3:old.csv"                                     # the stage wrote nothing there
        assert db.text(f"SELECT count(*) FROM {staged}.flow_measured_audit WHERE declared_fiscal_year = 2025 AND NOT is_lt_truth") == "8"
        ((batch, source_id, digest),) = fp.batches(db, staged, staged).values()
        assert (batch, source_id, digest) == (1, sid, fr.staged_digest(rows))
        fp.publish_one(db, "CHUGOKU", 2025, batch, source_id, digest, schema=staged, meta_schema=staged,
                       declaration=f"{staged}.flow_truth_year")
        assert db.rows(snapshot.format(s=staged)) == db.rows(snapshot.format(s=direct))
        assert db.rows(flags.format(s=staged)) == db.rows(flags.format(s=direct)) == [["2025", "c#1"]]
        assert db.text(f"SELECT count(*) FROM {staged}.flow_measured_audit") == "0"
        status = "SELECT string_agg(ingestion_id || ':' || status || ':' || coalesce(rows_loaded::text, ''), ',' ORDER BY 1) FROM {s}.raw_ingestion"
        assert db.text(status.format(s=staged)) == db.text(status.format(s=direct)) == "1:success:8"
    finally:
        db.psql(["-q"], input=f"DROP SCHEMA IF EXISTS {direct} CASCADE; DROP SCHEMA IF EXISTS {staged} CASCADE;".encode(), capture_output=True)


# ---- the leaf years: FY2018 to FY2025 ---------------------------------------------------------------------------------
def test_every_collected_year_from_fy2018_to_fy2025_has_a_leaf_and_the_years_around_them_are_refused():
    assert fr.LEAF_YEARS == tuple(range(2018, 2026))
    fr._check("CHUBU", list(range(2018, 2026)), "public_data")                    # no error
    for outside in (2017, 2026):
        with pytest.raises(ValueError, match="no leaf partition"):
            fr._check("CHUBU", [outside], "public_data")
    sql = fr.require_sql("CHUBU", list(range(2018, 2026)), "fr_test")
    assert all(fr.leaf("CHUBU", y, "fr_test") in sql for y in range(2018, 2026))
    assert fr.leaf("CHUBU", 2017, "fr_test") not in sql and fr.leaf("CHUBU", 2026, "fr_test") not in sql


def test_an_older_years_last_hour_is_kept_as_a_spill_into_the_next_leaf_and_only_fy2025s_is_dropped():
    fy22 = [_r(2022, "a#1", "2023-03-31 23:00:00"), _r(2023, "a#1", "2023-04-01 00:00:00")]  # Tohoku's FY2022, hour-ending
    assert fr.outside_the_year(2022, fy22) == (fy22, [])
    assert fr.spill_plan(2022, fy22) == {2023: [("f.csv", H1)]}
    fy25 = [_r(2025, "a#1", "2026-03-31 23:00:00"), _r(2026, "a#1", "2026-04-01 00:00:00")]
    assert fr.outside_the_year(2025, fy25) == (fy25[:1], fy25[1:])



def test_a_load_of_a_year_other_than_fy2024_refuses_rows_dated_outside_it_but_its_last_hour():
    """Shikoku's FY2022 prefecture files date January-March 2023 as 2022: those rows fall in FY2021, the adjacent year,
    and the spill plan once took them as a spill. Only the hour-ending label of the last hour may spill."""
    rows = [_r(2022, "a#1", "2022-04-01 00:00:00"), _r(2023, "a#1", "2023-04-01 00:00:00")]
    assert fr.spill_plan(2022, rows) == {2023: [("f.csv", H1)]}
    for stray in (_r(2021, "a#1", "2022-01-01 00:00:00"), _r(2023, "a#1", "2023-04-01 01:00:00")):
        with pytest.raises(ValueError, match="dated outside it"):
            fr.spill_plan(2022, rows + [stray])
    kyushu = [_r(2024, "a#1", "2024-04-01 00:00:00"), _r(2023, "a#1", "2024-01-01 00:00:00")]
    assert fr.spill_plan(2024, kyushu) == {2023: [("f.csv", H1)]}      # FY2024 keeps its loads as they were
