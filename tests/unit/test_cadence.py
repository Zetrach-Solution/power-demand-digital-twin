"""dt/ingest/cadence.py: whether a loader DAG's run loads, from the catalogue's cadence (issue #743). No database: dt/db is a stand-in."""
import datetime as dt
import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.ingest import cadence  # noqa: E402

D = dt.date


class FakeDb:
    """dt/db's rows(): the rows it is given, or the exit dt/db makes when a query fails."""

    def __init__(self, out="", code=0):
        self.out, self.code, self.calls = out, code, []

    def rows(self, sql, sep="|", options=None, *, params=None):
        self.calls.append((sql, params))
        if self.code:
            raise SystemExit("[db] query failed: permission denied")
        return [line.split(sep) for line in self.out.splitlines() if line]


@pytest.mark.parametrize("word, day, due", [
    ("daily", D(2026, 12, 11), True),
    ("monthly", D(2026, 12, 1), True), ("monthly", D(2026, 12, 2), False),
    ("quarterly", D(2027, 1, 1), True), ("quarterly", D(2027, 4, 1), True), ("quarterly", D(2027, 2, 1), False), ("quarterly", D(2027, 4, 2), False),
    ("yearly in April", D(2027, 4, 1), True), ("yearly in April", D(2027, 5, 1), False), ("yearly in March", D(2027, 3, 1), True),
    ("irregular", D(2027, 4, 1), False), ("once", D(2027, 1, 1), False),
])
def test_each_word_names_the_days_it_loads(word, day, due):
    assert cadence.is_due(word, day) is due


OLD_WORD = "\u5e74\u6b21"  # the catalogue's earlier free text for "yearly", the Japanese word the init files wrote (escaped: the language rule)


@pytest.mark.parametrize("word", ["", "Monthly", "yearly", "yearly in april", "yearly in Smarch", OLD_WORD, "weekly"])
def test_a_word_outside_the_vocabulary_is_refused(word):
    with pytest.raises(ValueError):
        cadence.is_due(word, D(2027, 1, 1))


@pytest.mark.parametrize("run_id, kind, day", [
    ("manual__2026-12-11T05:00:00.123456+00:00", "manual", None),
    ("scheduled__2026-12-11T06:00:00+00:00", "scheduled", D(2026, 12, 11)),     # 15:00 in Tokyo
    ("scheduled__2026-11-30T15:00:00+00:00", "scheduled", D(2026, 12, 1)),      # midnight in Tokyo is the next day
    ("backfill__2026-12-31T06:00:00+00:00", "scheduled", D(2026, 12, 31)),
    ("asset_triggered__2026-12-11T06:00:00+00:00", "asset", None),              # a release started it (#1408): due, like a manual run
    ("asset_triggered__2026-12-11T06:00:00.5+00:00_Xy7Qa9Lp", "asset", None),   # Airflow 3's form, with its random suffix
])
def test_the_runs_day_is_read_from_its_id_in_tokyo_time(run_id, kind, day):
    assert cadence.run_kind(run_id) == (kind, day)


def test_a_run_a_release_started_is_due_without_reading_the_catalogue():
    assert cadence.main(["--run-id", "asset_triggered__2026-12-11T06:00:00+00:00", "public_data.jepx_spot"], db=object()) == cadence.DUE


@pytest.mark.parametrize("run_id", ["", "scheduled__tomorrow", "manual", "asset_triggered", "dataset_triggered__2026-12-11T06:00:00+00:00"])
def test_a_run_id_that_names_no_day_cannot_be_judged(run_id):
    with pytest.raises(ValueError):
        cadence.run_kind(run_id)


def test_judge_needs_one_known_cadence_for_every_table():
    assert cadence.judge({"a.x": "monthly"}, D(2027, 1, 1))[0] == cadence.DUE
    assert cadence.judge({"a.x": "monthly", "a.y": "monthly"}, D(2027, 1, 2))[0] == cadence.NOT_DUE
    code, why = cadence.judge({"a.x": "once"}, D(2027, 1, 1))
    assert code == cadence.NOT_DUE and "manual run" in why
    code, why = cadence.judge({"a.x": "monthly", "a.y": None}, D(2027, 1, 1))
    assert code == cadence.CANNOT_JUDGE and "a.y" in why and "migrate_076" in why                  # a missing row is red, never a guess
    code, why = cadence.judge({"a.x": "monthly", "a.y": "quarterly"}, D(2027, 1, 1))
    assert code == cadence.CANNOT_JUDGE and "more than one cadence" in why
    assert cadence.judge({"a.x": OLD_WORD}, D(2027, 1, 1))[0] == cadence.CANNOT_JUDGE                # the catalogue's old free text is not read as a cadence


def test_the_query_reads_the_catalogue_alone_binds_the_names_and_refuses_a_name_that_is_not_schema_table():
    sql = cadence.CADENCE_SQL
    assert "FROM metadata.table_catalog" in sql and "= ANY(%s::text[])" in sql and "'" + "public_data" not in sql
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|GRANT)\b", sql)
    assert cadence.checked(["public_data.b", "public_data.a", "public_data.a"]) == ["public_data.a", "public_data.b"]
    for bad in (["x"], ["a.b; DROP TABLE x"], ["a.b'"], []):
        with pytest.raises(ValueError):
            cadence.checked(bad)


def test_main_reads_the_catalogue_for_a_scheduled_run_and_gives_the_exit_code(capsys):
    db = FakeDb("public_data.jepx_spot|yearly in April\n")
    assert cadence.main(["--run-id", "scheduled__2027-04-01T06:00:00+00:00", "public_data.jepx_spot"], db=db) == cadence.DUE
    assert cadence.main(["--run-id", "scheduled__2027-04-02T06:00:00+00:00", "public_data.jepx_spot"], db=db) == cadence.NOT_DUE
    assert db.calls == [(cadence.CADENCE_SQL, [["public_data.jepx_spot"]])] * 2                       # the names bound by dt/db, never written in
    assert cadence.main(["--run-id", "scheduled__2027-04-01T06:00:00+00:00", "public_data.flow_measured"], db=db) == cadence.CANNOT_JUDGE   # no row


def test_a_manual_run_always_loads_and_reads_nothing():
    db = FakeDb()
    assert cadence.main(["--run-id", "manual__2026-12-11T05:00:00+00:00", "public_data.jepx_spot"], db=db) == cadence.DUE
    assert db.calls == []


def test_an_unreadable_catalogue_a_bad_run_id_or_bad_arguments_cannot_be_judged():
    run = "scheduled__2027-04-01T06:00:00+00:00"
    assert cadence.main(["--run-id", run, "public_data.jepx_spot"], db=FakeDb(code=2)) == cadence.CANNOT_JUDGE
    assert cadence.main(["--run-id", "", "public_data.jepx_spot"], db=FakeDb()) == cadence.CANNOT_JUDGE
    assert cadence.main(["--run-id", run, "not-a-table"], db=FakeDb()) == cadence.CANNOT_JUDGE
    assert cadence.main(["public_data.jepx_spot"], db=FakeDb()) == cadence.CANNOT_JUDGE


def test_every_cadence_migrate_076_writes_is_a_word_this_module_reads():
    sql = (REPO / "db" / "migrate_076_loader_cadence.sql").read_text(encoding="utf-8")
    words = re.findall(r"\('public_data', '\w+',\s*'([^']+)',", sql)
    assert len(words) == 15
    for word in words:
        cadence.is_due(word, D(2027, 4, 1))                                                   # raises ValueError for a word it does not read
    assert "daily, monthly, quarterly, yearly in <Month>, irregular, once" in sql             # the column's comment names the same words
    assert set(cadence.CADENCES) == {"daily", "monthly", "quarterly", "yearly in <Month>", "irregular", "once"}


def _dbt_cadences():
    """{schema.table: update_freq} of every source table dbt declares (dbt/models/sources.yml and sources_inputs.yml, config meta; #1172)."""
    import yaml

    out = {}
    for name in ("sources.yml", "sources_inputs.yml"):
        for src in yaml.safe_load((REPO / "dbt" / "models" / name).read_text(encoding="utf-8"))["sources"]:
            for t in src["tables"]:
                out[f"{src['schema']}.{t.get('identifier') or t['name']}"] = ((t.get("config") or {}).get("meta") or {}).get("update_freq")
    return out


def test_every_table_a_loader_family_writes_has_a_dbt_cadence_the_module_reads(monkeypatch):
    """#1345: dbt declares each table of orchestration/pgdt_loaders.py FAMILIES with an update_freq of CADENCES, so the catalogue dbt generates
    (models/catalogue/table_catalog.sql) gives every loader DAG the cadence it reads."""
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    for name in ("pgdt_pins", "pgdt_loaders"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(REPO / "orchestration"))
    import pgdt_loaders

    declared = _dbt_cadences()
    tables = [t for family in pgdt_loaders.FAMILIES.values() for t in family.source_tables]
    assert tables
    missing = sorted(t for t in tables if declared.get(t) is None)
    assert not missing, missing
    for t in tables:
        cadence.is_due(declared[t], D(2027, 4, 1))                                            # raises ValueError for a word outside CADENCES


def test_the_tables_of_migrate_076_carry_its_cadence_words_in_dbt_exactly():
    sql = (REPO / "db" / "migrate_076_loader_cadence.sql").read_text(encoding="utf-8")
    words = dict(re.findall(r"\('public_data', '(\w+)',\s*'([^']+)',", sql))
    assert len(words) == 15
    # a later migration that sets a row's cadence (migrate_202612232200: fit_setsubi_pv, monthly) wins, in version order
    later = sorted((REPO / "db").glob("migrate_2*.sql"), key=lambda p: int(p.name.split("_")[1]))
    for p in later:
        for word, table in re.findall(r"UPDATE metadata\.table_catalog SET update_freq = '([^']+)'[^;]*?table_name = '(\w+)';", p.read_text(encoding="utf-8")):
            if table in words:
                words[table] = word
    assert words["fit_setsubi_pv"] == "monthly"
    declared = _dbt_cadences()
    assert {t: declared.get(f"public_data.{t}") for t in words} == words


ONCE = "public_data.estat_pop_census_2020_mesh500_housing"
CLOCK_RUN = "scheduled__2027-04-02T06:00:00+00:00"


class Probe:
    """The injected "is the table loaded" probe (#2165): the answer it is given, or the RuntimeError a failed read raises."""

    def __init__(self, loaded=None, error=False):
        self.loaded, self.error, self.calls = loaded or {}, error, []

    def __call__(self, tables, db):
        self.calls.append(list(tables))
        if self.error:
            raise RuntimeError("the completed loads could not be read ([db] query failed)")
        return {t: self.loaded.get(t, False) for t in tables}


@pytest.mark.parametrize("word", ["once", "irregular"])
def test_a_scheduled_run_materialises_a_table_with_no_completed_load(word, capsys):
    db = FakeDb(f"{ONCE}|{word}\npublic_data.estat_pop_census_2020_indicator|{word}\n")
    probe = Probe({"public_data.estat_pop_census_2020_indicator": True})
    assert cadence.main(["--run-id", CLOCK_RUN, ONCE, "public_data.estat_pop_census_2020_indicator"], db=db, probe=probe) == cadence.DUE
    assert probe.calls == [["public_data.estat_pop_census_2020_indicator", ONCE]]
    assert ONCE in capsys.readouterr().out


@pytest.mark.parametrize("word", ["once", "irregular"])
def test_a_scheduled_run_skips_a_family_whose_every_table_has_a_completed_load(word):
    assert cadence.main(["--run-id", CLOCK_RUN, ONCE], db=FakeDb(f"{ONCE}|{word}\n"), probe=Probe({ONCE: True})) == cadence.NOT_DUE


def test_a_probe_that_fails_cannot_be_judged(capsys):
    assert cadence.main(["--run-id", CLOCK_RUN, ONCE], db=FakeDb(f"{ONCE}|once\n"), probe=Probe(error=True)) == cadence.CANNOT_JUDGE
    assert "completed load" in capsys.readouterr().err


def test_the_probe_is_asked_only_for_an_on_missing_cadence_and_never_in_a_manual_run():
    probe = Probe()
    assert cadence.main(["--run-id", "manual__2026-12-11T05:00:00+00:00", ONCE], db=FakeDb(), probe=probe) == cadence.DUE
    assert cadence.main(["--run-id", CLOCK_RUN, "public_data.jepx_spot"], db=FakeDb("public_data.jepx_spot|yearly in April\n"), probe=probe) == cadence.NOT_DUE
    assert cadence.main(["--run-id", CLOCK_RUN, ONCE], db=FakeDb(), probe=probe) == cadence.CANNOT_JUDGE            # no catalogue row: red, no probe
    assert probe.calls == []


class ProbeDb(FakeDb):
    """dt/db's rows() for completed_loads: the catalogue's answer to RELATIONS_SQL, then one boolean per table read."""

    def __init__(self, relations, answers):
        super().__init__()
        self.relations, self.answers = relations, list(answers)

    def rows(self, sql, sep="|", options=None, *, params=None):
        self.calls.append((sql, params))
        if sql == cadence.RELATIONS_SQL:
            return [line.split(sep) for line in self.relations.splitlines() if line]
        return [[self.answers.pop(0)]]


def test_completed_loads_reads_the_system_catalogue_then_one_exists_per_table():
    db = ProbeDb(f"{ONCE}|t\npublic_data.census_mesh_1km|f\n", ["t", "f"])
    loaded = cadence.completed_loads([ONCE, "public_data.census_mesh_1km", "public_data.missing"], db=db)
    assert loaded == {"public_data.census_mesh_1km": True, ONCE: False, "public_data.missing": False}   # a missing table has no load
    assert db.calls[0] == (cadence.RELATIONS_SQL, [["public_data.census_mesh_1km", ONCE, "public_data.missing"]])
    assert len(db.calls) == 3                                                                         # nothing read of a table that is not there
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|GRANT|CREATE)\b", cadence.RELATIONS_SQL)
    assert "'" + "public_data" not in cadence.RELATIONS_SQL and "= ANY(%s::text[])" in cadence.RELATIONS_SQL


def test_the_read_of_a_completed_load_joins_dlts_record_of_completed_loads():
    pytest.importorskip("psycopg")
    dlt, plain = repr(cadence.loaded_sql(ONCE, True)), repr(cadence.loaded_sql("public_data.census_mesh_1km", False))
    assert "_dlt_loads" in dlt and "status = 0" in dlt and "_dlt_load_id" in dlt and "estat_pop_census_2020_mesh500_housing" in dlt
    assert "_dlt_loads" not in plain and "census_mesh_1km" in plain
    with pytest.raises(ValueError):
        cadence.loaded_sql("a.b; DROP TABLE x", True)


def test_completed_loads_that_cannot_be_read_raise():
    with pytest.raises(RuntimeError):
        cadence.completed_loads([ONCE], db=FakeDb(code=2))
    with pytest.raises(RuntimeError):
        cadence.completed_loads([ONCE], db=ProbeDb(f"{ONCE}|t\n", ["3"]))                               # not one boolean


def test_the_exit_codes_are_the_ones_the_dags_read():
    assert (cadence.DUE, cadence.NOT_DUE, cadence.CANNOT_JUDGE) == (0, 99, 1)          # 99: pgdt_loaders.SKIPPED, the task's skip_on_exit_code
