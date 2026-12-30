"""dt/publish/check_result.py and db/pub/load_check_results.py: a row the table accepts, a row it refuses, and the load that appends it (no database)."""

import json
import pathlib
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db" / "pub"))

import load_check_results as loader  # noqa: E402

from dt.publish import check_result as cr  # noqa: E402


def row(**kw):
    base = dict(check_id="C31", subject="publication", status="pass", producer="check_contracts@abc1234", source="contract")
    base.update(kw)
    return cr.result(base.pop("check_id"), base.pop("subject"), base.pop("status"), base.pop("producer"), base.pop("source"), **base)


def test_a_plain_row_is_accepted_and_has_every_column():
    r = row(scope={"area": "KYUSHU", "fy": 2024}, column_name="net_mw", failures=0, duration_ms=12)
    assert tuple(r) == cr.COLUMNS and cr.problems(r) == []
    assert r["scope"] == {"area": "KYUSHU", "fy": 2024} and r["checked_at"].endswith("Z")


@pytest.mark.parametrize(
    "bad",
    [
        dict(check_id="has space"),
        dict(subject="Upper"),
        dict(subject="tepco.fy2024.x" * 10),
        dict(status="error"),
        dict(source="hand"),
        dict(audience="public"),
        dict(producer="a person's name!"),
        dict(measured="x" * 501),
        dict(failures=-1),
        dict(duration_ms=-5),
        dict(column_name=""),
    ],
)
def test_a_row_that_breaks_a_rule_is_refused_with_the_rule_named(bad):
    with pytest.raises(ValueError):
        row(**bad)


@pytest.mark.parametrize(
    "statuses, code",
    [((), 0), (("pass",), 0), (("pass", "warn", "skipped"), 0), (("pass", "fail"), 1), (("fail", "warn"), 1)],
)
def test_a_producer_exits_1_only_when_a_row_it_wrote_is_fail(statuses, code):
    assert cr.exit_code([row(status=s) for s in statuses]) == code


def test_area_and_year_are_scope_not_subject():
    assert cr.problems({**row(), "subject": "flow_measured.kyushu.2024"}) == []          # the subject pattern allows dots, but see below
    r = cr.freshness_results({"KYUSHU": {"status": 1, "loaded_through_fy": 2024, "published_through_fy": 2024}}, "freshness_rows@abc")[0]
    assert r["subject"] == "flow_measured" and r["scope"] == {"area": "KYUSHU", "fy": 2024} and r["source"] == "freshness"


def test_a_freshness_row_is_internal_while_the_disclosure_rules_hold_freshness_back(monkeypatch):
    from dt.core import disclosure_rules as dr

    block = {"KYUSHU": {"status": 1, "loaded_through_fy": 2024, "published_through_fy": 2024}, "TEPCO": {"status": 3, "loaded_through_fy": 2024}}
    assert dr.key_number_listed("freshness", dr.KEY_NUMBERS_HELD_BACK)
    assert {r["audience"] for r in cr.freshness_results(block, "freshness_rows@abc")} == {"internal"}
    monkeypatch.setattr(dr, "KEY_NUMBERS_HELD_BACK", tuple(k for k in dr.KEY_NUMBERS_HELD_BACK if k != "freshness"))   # the Validator lifts the hold
    assert {r["audience"] for r in cr.freshness_results(block, "freshness_rows@abc")} == {"member"}


def test_a_member_row_of_a_held_back_family_is_refused_when_made_read_or_loaded(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="holds back from members"):
        row(check_id=cr.FRESHNESS_CHECK, subject=cr.FRESHNESS_SUBJECT, source="freshness", audience="member")
    made = row(check_id=cr.FRESHNESS_CHECK, subject=cr.FRESHNESS_SUBJECT, source="freshness")
    assert made["audience"] == "internal"
    text = json.dumps({**made, "audience": "member"}) + "\n"                          # a hand-edited file
    with pytest.raises(ValueError, match="line 1: .*holds back from members"):
        cr.loads(text)
    f = tmp_path / "member_freshness.jsonl"
    f.write_text(text, encoding="utf-8")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(loader.apply_pub, "container", lambda: (_ for _ in ()).throw(AssertionError("must not reach the container")))
    with pytest.raises(SystemExit, match="holds back from members"):
        loader.main([str(f), "--apply"])


def test_a_member_row_of_a_family_not_held_back_is_unaffected():
    for check_id, source in (("C31", "contract"), ("restore.key_numbers", "restore"), ("stations.headline", "contract")):
        r = row(check_id=check_id, source=source, audience="member")
        assert r["audience"] == "member" and cr.problems(r) == []
        assert cr.loads(cr.dumps([r])) == [r]


def test_a_check_that_reads_restricted_schemas_carries_a_status_only():
    ok = row(reads_restricted=True)
    assert ok["measured"] is None and ok["audience"] == "internal"
    for field, value in (("measured", "12 MW"), ("threshold", "5"), ("detail", "APE 8%"), ("failures", 3)):
        with pytest.raises(ValueError, match="status only"):
            row(reads_restricted=True, **{field: value})
    with pytest.raises(ValueError, match="internal only"):
        row(reads_restricted=True, audience="member")


def test_the_restricted_rule_holds_when_a_row_is_read_from_a_file_too():
    text = json.dumps({**row(reads_restricted=True), "measured": "7.5"}) + "\n"
    with pytest.raises(ValueError, match="line 1"):
        cr.loads(text)


def test_dumps_and_loads_round_trip_and_loads_names_the_bad_line():
    rows = [row(), row(check_id="C32", status="fail", detail="a table is missing")]
    assert cr.loads(cr.dumps(rows)) == rows
    with pytest.raises(ValueError, match="line 2: not JSON"):
        cr.loads(cr.dumps(rows[:1]) + "{oops\n")
    with pytest.raises(ValueError, match="unknown column"):
        cr.loads(json.dumps({**rows[0], "extra": 1}) + "\n")


def test_freshness_statuses_map_to_the_status_words():
    rows = {"A": {"status": 0}, "B": {"status": 1, "loaded_through_fy": 2024, "published_through_fy": 2024}, "C": {"status": 2, "loaded_through_fy": 2023, "published_through_fy": 2024},
            "D": {"status": 3, "loaded_through_fy": 2024}, "E": {"status": 4, "loaded_through_fy": 2023}}
    got = {r["scope"]["area"]: r["status"] for r in cr.freshness_results(rows, "p")}
    assert got == {"A": "skipped", "B": "pass", "C": "pass", "D": "warn", "E": "fail"}


def test_the_copy_block_escapes_and_writes_null_and_json():
    r = row(detail="two\tlines\nand a back\\slash", scope={"a": "b"})
    block = cr.copy_block([r])
    assert block.count("\n") == 1 and "two\\tlines\\nand a back\\\\slash" in block and '{"a": "b"}' in block and "\\N" in block
    assert block.split("\t")[0] == r["result_id"] and len(block.rstrip("\n").split("\t")) == len(cr.COLUMNS)


def test_the_load_is_one_transaction_that_inserts_only_and_ignores_a_repeat():
    rows = [row(), row(check_id="C32")]
    sql = loader.sql_text(rows, commit=False)
    assert sql.startswith("BEGIN;") and sql.rstrip().endswith("ROLLBACK;") and "ON CONFLICT (result_id) DO NOTHING" in sql
    assert "COPY cr_in" in sql and "\\.\n" in sql
    assert loader.sql_text(rows, commit=True).rstrip().endswith("COMMIT;")
    for word in ("UPDATE ", "DELETE ", "TRUNCATE", "DROP "):
        assert word not in sql.upper().replace("DROP", "DROP ") or word == "DROP "                          # nothing but INSERT writes
    assert "UPDATE" not in sql.upper() and "DELETE" not in sql.upper() and "TRUNCATE" not in sql.upper()
    assert loader.counts("added\t2\npresent\t2\n") == {"added": 2, "present": 2} and loader.counts("noise\n") == {}


def test_the_load_names_every_column_as_a_quoted_identifier_in_column_order():
    sql = loader.sql_text([row()], commit=False)
    cols = ", ".join('"' + c + '"' for c in cr.COLUMNS)
    assert f"COPY cr_in ({cols}) FROM STDIN;\n" in sql
    assert f"INSERT INTO metadata.check_result ({cols}) SELECT {cols} FROM cr_in" in sql
    assert sql.index("COPY cr_in") < sql.index(loader.END_OF_DATA) < sql.index("WITH ins AS")


def test_the_read_back_after_the_commit_binds_the_ids_as_one_array(monkeypatch):
    seen = []

    def fake(name, sql=None, data=None, single_transaction=False, read_only=None, params=None):
        seen.append((name, sql, params, read_only))
        return "2\n"

    monkeypatch.setattr(loader.apply_pub, "psql", fake)
    rows = [row(), row(check_id="C32")]
    assert loader.committed_present("pgdt_pub", rows) == 2
    name, sql, params, read_only = seen[0]
    assert sql == "SELECT count(*) FROM metadata.check_result WHERE result_id = ANY(%s::uuid[])" and read_only is True
    assert params == [[rows[0]["result_id"], rows[1]["result_id"]]]
    assert rows[0]["result_id"] not in sql


def test_a_restore_step_carries_its_status_as_given():
    for status in cr.STATUSES:
        r = cr.restore_result("key_numbers", status, "restore_check@abc1234", "not compared", "r1")
        assert (r["check_id"], r["status"], r["subject"], r["source"], r["run_id"]) == ("restore.key_numbers", status, "publication", "restore", "r1")
    with pytest.raises(ValueError):
        cr.restore_result("dump", True, "restore_check@abc1234", "x")                       # a bool is not a status


def test_a_dbt_test_row_has_the_source_of_decision_0049():
    assert row(source="dbt")["source"] == "dbt" and "dbt" in cr.SOURCES and "dbt_test" not in cr.SOURCES


def test_the_loader_refuses_without_the_write_opt_in_and_never_reaches_the_database_in_this_test(tmp_path, monkeypatch):
    f = tmp_path / "r.jsonl"
    f.write_text(cr.dumps([row()]), encoding="utf-8")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(loader.apply_pub, "container", lambda: (_ for _ in ()).throw(AssertionError("must not reach the container")))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
        loader.main([str(f), "--apply"])
    g = tmp_path / "dup.jsonl"
    r = row()
    g.write_text(cr.dumps([r, r]), encoding="utf-8")
    with pytest.raises(SystemExit, match="twice"):
        loader.read_rows([str(g)])


# ---- what is expected: the checks each producer writes and the interval its declared schedule gives (#352) ---------------------------------------------------------------
@pytest.mark.parametrize(
    "trigger, interval",
    [
        ("daily 02:45", "P1D"),
        ("every PT5M", "PT5M"),
        ("every PT10M", "PT10M"),
        ("at logon, every PT5M", "PT5M"),
        ("daily 01:00, every PT1H", "PT1H"),
        ("daily 01:00, every PT1H for PT6H", "P1D"),                 # a repetition that ends leaves the day's gap
        ("at logon, every PT5M for PT1H", None),
        ("at logon", None),
        ("at logon, delay PT1M", None),
        ("at logon of any user", None),
        ("at startup", None),
        ("daily 02:50, Persistent=true (a missed run starts when the account's systemd next runs)", "P1D"),   # prose after the phrase is not read
        ("every 5 minutes", None),                                     # not the grammar: unknown, never a guess
        ("every PT0S", None),
    ],
)
def test_a_trigger_phrase_gives_the_time_between_two_runs_or_none(trigger, interval):
    assert cr.every(trigger) == interval


def test_every_trigger_of_the_declared_file_is_read_by_the_same_grammar_governance_checks():
    """governance/host_tasks.py TRIGGER is the grammar of the phrases; every phrase it accepts in the repository's file reads here, periodic ones as an interval."""
    sys.path.insert(0, str(REPO / "governance"))
    import host_tasks

    declared = host_tasks.load()
    phrases = {t for task in declared["tasks"].values() for t in task["triggers"]}
    assert phrases and all(host_tasks.TRIGGER.match(t) for t in phrases)
    for t in phrases:
        periodic = t.startswith(("daily ", "every ")) or (", every " in t and " for " not in t)
        assert (cr.every(t) is not None) == periodic, t


def task(script="db/pub/restore_check.py", triggers=("daily 04:10",), enabled=True, flag=True):
    args = '"${PGDT_JOBS_CHECKOUT}\\' + script.replace("/", "\\") + '"' + (" --results-jsonl out.jsonl" if flag else "")
    return {"enabled": enabled, "triggers": list(triggers), "actions": [{"command": "${PGDT_JOBS_CHECKOUT}\\.venv\\Scripts\\pythonw.exe", "arguments": args}]}


def test_the_interval_comes_from_the_enabled_task_that_runs_the_producer_with_the_results_file():
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"PGDT_RestoreCheck": task()}}) == ("P1D", "PGDT_RestoreCheck")
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"T": task(enabled=False)}}) == (None, None)          # a disabled task runs nothing
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"T": task(flag=False)}}) == (None, None)             # run without the file, it writes no row
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"T": task(triggers=("at logon",))}}) == (None, None)  # fires once
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"T": task(script="db/pub/restore_check_x.py")}}) == (None, None)
    assert cr.schedule_of("dt/publish/freshness_rows.py", {"tasks": {"T": task()}}) == (None, None)
    two = {"tasks": {"A": task(triggers=("daily 04:10",)), "B": task(triggers=("at logon", "every PT6H"))}}
    assert cr.schedule_of("db/pub/restore_check.py", two) == ("PT6H", "B")                                       # the most frequent run sets it


def test_the_expected_checks_are_what_each_producer_writes_on_a_whole_run_ordered_like_the_rows(tmp_path):
    path = tmp_path / "host_tasks.yaml"
    path.write_text("tasks: {}\n", encoding="utf-8")
    (tmp_path / "dags").mkdir()
    (tmp_path / "units").mkdir()                                                                   # no timer file either (decision 0079)
    got = cr.expected(path, tmp_path / "dags", tmp_path / "units")
    assert [(e["subject"], e["check_id"]) for e in got] == sorted((e["subject"], e["check_id"]) for e in got)
    assert {e["check_id"] for e in got} == {cr.FRESHNESS_CHECK, cr.HAND_BACK_CHECK} | {"restore." + s for s in cr.RESTORE_STEPS}
    assert "restore." + cr.RESTORE_STOPPED not in {e["check_id"] for e in got}                    # written only when a step stops the run
    assert all(e["expected_every"] is None and e["scheduled_by"] is None for e in got)
    with pytest.raises(OSError):
        cr.expected(tmp_path / "missing.yaml", tmp_path / "dags", tmp_path / "units")
    with pytest.raises(OSError):
        cr.expected(path, tmp_path / "no_dag_folder", tmp_path / "units")                         # an image without the DAG files serves no guess


def test_the_restore_steps_are_the_ones_restore_check_writes_and_no_other_is_accepted():
    source = (REPO / "db" / "pub" / "restore_check.py").read_text(encoding="utf-8")
    import re

    written = set(re.findall(r'steps\.append\(\("([a-z_]+)"', source))
    assert written == set(cr.RESTORE_STEPS) | {cr.RESTORE_STOPPED}
    with pytest.raises(ValueError, match="restore step"):
        cr.restore_result("vacuum", "pass", "restore_check@abc1234", "x")


@pytest.mark.parametrize(
    "schedule,interval",
    [
        ("20 4 * * *", "P1D"),
        ("0 5 * * *", "P1D"),
        ("15 * * * *", "PT1H"),
        ("*/10 * * * *", "PT10M"),
        ("0 */6 * * *", "PT6H"),
        ("@daily", "P1D"),
        ("@weekly", "P7D"),
        (None, None),                                                  # run by hand
        ("0 5 * * 1-5", None),                                         # weekdays only: not evenly spaced, never a guess
        ("0 5 1 * *", None),
        ("*/7 * * * *", None),                                         # the gap at the hour differs
        ("0 4,16 * * *", None),
        ("not cron", None),
    ],
)
def test_an_airflow_schedule_gives_the_time_between_two_runs_or_none(schedule, interval):
    assert cr.cron_every(schedule) == interval


DAG_TEXT = '''"""A DAG whose docstring names dt/publish/freshness_rows.py --results-jsonl without running it."""
SCHEDULE = "{schedule}"
SCRIPT = "{script}"
with DAG(dag_id="{dag_id}", schedule=SCHEDULE) as dag:
    BashOperator(task_id="t", bash_command=f"python {{SCRIPT}} --results-jsonl out.jsonl")
'''


def test_a_dag_file_is_read_as_text_for_its_id_its_schedule_and_its_code_not_its_docstring():
    got = cr.read_dag(DAG_TEXT.format(schedule="20 4 * * *", script="db/pub/restore_check.py", dag_id="d1"))
    assert (got["dag_id"], got["schedule"], got["schedule_kind"]) == ("d1", "20 4 * * *", "cron")
    assert "db/pub/restore_check.py" in got["code"] and "freshness_rows" not in got["code"]
    assert cr.read_dag('with DAG(dag_id="m", schedule=None) as dag:\n    x = 1\n')["schedule"] is None


@pytest.mark.parametrize(
    "schedule, kind",
    [
        ('schedule="0 6 * * *"', "cron"),
        ("schedule=SCHEDULE", "cron"),                                 # a module string constant
        ("schedule=None", "none"),                                     # triggered
        ("schedule=AssetAny(*FEEDS)", "asset"),
        ("schedule=sdk.AssetOrTimeSchedule(timetable=t, assets=a)", "asset"),
        ("schedule=pgdt_loaders.assets(Asset, TABLE)", "asset"),       # the warehouse tables as assets (#1431)
        ("schedule=Timetable()", "other"),
        ("schedule=UNKNOWN", "other"),                                 # a name that is no string constant
        ("**dag_kwargs(FAMILY, __doc__)", "other"),                    # not resolved from the text
    ],
)
def test_a_dag_files_schedule_is_read_as_cron_none_asset_or_other(schedule, kind):
    got = cr.read_dag(f'SCHEDULE = "0 4 * * *"\nwith DAG(dag_id="d", {schedule}) as dag:\n    x = 1\n')
    assert got["schedule_kind"] == kind
    assert (got["schedule"] is not None) == (kind == "cron")
    with pytest.raises(SyntaxError):
        cr.read_dag("with DAG(:\n")


def test_the_interval_comes_from_the_dag_whose_code_runs_the_producer_with_the_results_file(tmp_path):
    dags = tmp_path / "dags"
    dags.mkdir()
    (dags / "a.py").write_text(DAG_TEXT.format(schedule="20 4 * * *", script="db/pub/restore_check.py", dag_id="nightly"), encoding="utf-8")
    (dags / "b.py").write_text(DAG_TEXT.format(schedule="0 5 * * 1-5", script="dt/publish/freshness_rows.py", dag_id="weekdays"), encoding="utf-8")
    read = cr.read_dags(dags)
    assert cr.schedule_of("db/pub/restore_check.py", {}, read) == ("P1D", "nightly")
    assert cr.schedule_of("dt/publish/freshness_rows.py", {}, read) == (None, None)      # run on an uneven schedule, and named in a docstring: no interval
    assert cr.schedule_of("db/pub/restore_check.py", {"tasks": {"T": task(triggers=("every PT6H",))}}, read) == ("PT6H", "T")   # the most frequent run sets it
    plain = DAG_TEXT.format(schedule="20 4 * * *", script="db/pub/restore_check.py", dag_id="x").replace(" --results-jsonl out.jsonl", "")
    assert cr.schedule_of("db/pub/restore_check.py", {}, {"c.py": cr.read_dag(plain)}) == (None, None)       # run without the file, it writes no row


def test_the_repository_runs_every_producer_daily_in_one_place():
    """Backlog row 30: the freshness producer is scheduled in Airflow (orchestration/dags/pgdt_check_results.py), the hand-back's row in the production
    pipeline (orchestration/dags/pgdt_pipeline.py, backlog row 60), and the restore check by the production account's own timer (conf/deploy/systemd/prd,
    pgdt-prd-check-results, #494: the account that owns the publication database checks it), so every expected check has an interval, and no producer is
    run by a second DAG."""
    got = cr.expected()
    by = {e["check_id"]: (e["expected_every"], e["scheduled_by"]) for e in got}
    assert by.pop(cr.HAND_BACK_CHECK) == ("P1D", "pgdt_pipeline")
    assert by.pop(cr.FRESHNESS_CHECK) == ("P1D", "pgdt_check_results")
    assert set(by) == {f"restore.{s}" for s in cr.RESTORE_STEPS} and set(by.values()) == {("P1D", "pgdt-prd-check-results")}
    declared = yaml.safe_load(cr.SCHEDULES.read_text(encoding="utf-8"))
    assert cr.schedule_of("db/pub/restore_check.py", declared, cr.read_dags(), cr.read_units()) == ("P1D", "pgdt-prd-check-results")
    dags = cr.read_dags()
    assert {s: [n for n, d in dags.items() if cr._runs(d["code"], s)] for s in cr.producers()} == {
        "db/pub/restore_check.py": [],
        "dt/publish/freshness_rows.py": ["pgdt_check_results.py"],
        cr.HAND_BACK_PRODUCER: ["pgdt_pipeline.py"],
    }


@pytest.mark.parametrize(
    "outcome,files,patch,status",
    [
        ("clean", 0, None, "pass"),
        ("stamp", 3, None, "pass"),
        ("kept", 4, "pgdt_pipeline/20261202T221500Z_7dca0c0.patch", "warn"),
        ("unsaved", 4, None, "fail"),
        ("unrestored", 4, "pgdt_pipeline/20261202T221500Z_7dca0c0.patch", "fail"),
        ("unrestored", 2, None, "fail"),
    ],
)
def test_a_hand_back_row_carries_its_outcome_as_a_status_and_names_a_kept_patch(outcome, files, patch, status):
    row = cr.hand_back_result(outcome, "pgdt_pipeline.hand_back@abc1234", files=files, patch=patch, run_id="scheduled__2026-12-02")
    assert (row["check_id"], row["subject"], row["source"], row["audience"], row["status"]) == ("pipeline.hand_back", "pipeline", "probe", "internal", status)
    assert row["measured"] == f"changed files: {files}" and row["run_id"] == "scheduled__2026-12-02"
    assert (patch in row["detail"]) if patch else ".patch" not in row["detail"]
    assert cr.problems(row) == []


@pytest.mark.parametrize(
    "outcome,patch,files",
    [
        ("kept", None, 1),                                                          # a kept patch is named
        ("lost", None, 1),                                                          # an outcome the DAG never records
        ("kept", "/home/x/pgdt_state/pgdt_pipeline/a.patch", 1),                    # a host path, not one relative to the state folder
        ("kept", "pgdt_pipeline/../a.patch", 1),
        ("kept", "pgdt_pipeline/a.diff", 1),
        ("clean", None, -1),
        ("clean", None, True),
    ],
)
def test_a_hand_back_row_that_names_no_kept_patch_or_a_path_outside_the_state_folder_is_refused(outcome, patch, files):
    with pytest.raises(ValueError):
        cr.hand_back_result(outcome, "pgdt_pipeline.hand_back", files=files, patch=patch)


# ---- the user-space host's timers (issue #740): a dead-man period read from a .timer unit's OnCalendar= lines


@pytest.mark.parametrize(
    "lines,gap",
    [
        (["*-*-* 02:00:00 Asia/Tokyo"], "P1D"),
        (["Sat *-*-* 20:00:00 Asia/Tokyo"], "P7D"),
        (["Sun,Mon..Fri *-*-* 00:30:00 Asia/Tokyo"], "P2D"),  # Friday to Sunday
        (["*-*-* 08:30:00 Asia/Tokyo", "*-*-* 14:30:00 Asia/Tokyo", "Sun,Mon..Fri *-*-* 20:30:00 Asia/Tokyo"], "PT18H"),  # Sat 14:30 to Sun 08:30
        (["*-*-* *:20:00 Asia/Tokyo"], "PT1H"),
        (["Sun *-*-01..07 06:00:00 Asia/Tokyo"], "P35D"),  # five weeks between two first Sundays
        (["*-*-* 06:00"], "P1D"),
    ],
)
def test_a_timers_period_is_the_longest_gap_between_two_of_its_runs(lines, gap):
    assert cr.calendar_gap(lines) == gap and cr.seconds(gap)


def test_a_timer_with_no_calendar_expression_has_no_period():
    assert cr.calendar_gap([]) is None


@pytest.mark.parametrize("line", ["daily", "*-*-* 02:00:00/5", "2027-01-01 02:00:00", "Sun..Fri *-*-* 00:30:00", "Mon *-*-* 25:00:00"])
def test_an_oncalendar_line_the_reader_does_not_take_raises_and_is_never_guessed(line):
    with pytest.raises(ValueError):
        cr.calendar_gap([line])


def test_a_timer_file_whose_service_pings_a_check_or_runs_a_producer_sets_its_period_by_its_calendar_lines(tmp_path):
    """Decision 0079: a timer of conf/deploy/systemd/<folder> sets the period of the check its service pings (liveness_ping.py <check>) and of the
    producer its service runs with --results-jsonl; a timer whose service does neither is never read, and a timer without its service fails."""
    svc = tmp_path / "svc"
    svc.mkdir()
    for stem, calendar, run in (("pgdt-a", "*-*-* *:20:00 Asia/Tokyo", "python orchestration/liveness_ping.py c start"),
                                ("pgdt-b", "Sat *-*-* 20:00:00", "python orchestration/liveness_ping.py c-other"),
                                ("pgdt-r", "*-*-* 04:30:00", "python db/pub/restore_check.py --results-jsonl x.jsonl"),
                                ("pgdt-x", "not read", "python db/other.py")):
        (svc / f"{stem}.timer").write_text(f"[Timer]\nOnCalendar={calendar}\n", encoding="utf-8")
        (svc / f"{stem}.service").write_text(f"[Service]\nExecStart={run}\n", encoding="utf-8")
    units = cr.read_units(tmp_path)
    assert cr.ping_schedule("c", {}, None, units) == ("PT1H", "pgdt-a") and cr.ping_schedule("d", {}, None, units) == (None, None)
    assert cr.schedule_of("db/pub/restore_check.py", {}, None, units) == ("P1D", "pgdt-r")
    (svc / "pgdt-x.service").unlink()
    with pytest.raises(FileNotFoundError):
        cr.read_units(tmp_path)
    with pytest.raises(FileNotFoundError):
        cr.read_units(tmp_path / "none")                                                       # an image without the folder serves no guess


def test_the_one_reader_of_main_tf_returns_its_15_checks_in_the_file_s_order():
    """#2186: the reader moved here from tests/unit/healthchecks_tf.py, unchanged; the tests' names still reach it."""
    import healthchecks_tf

    checks = cr.healthchecks_checks()
    assert len(checks) == 15 and healthchecks_tf.checks() == checks and healthchecks_tf.MAIN_TF == cr.HEALTHCHECKS_TF
    assert all(name.startswith("pgdt-") and timeout > 0 and grace > 0 for name, timeout, grace, _ in checks.values())
    assert list(checks) == cr.KEY_LINE.findall(cr.HEALTHCHECKS_TF.read_text(encoding="utf-8"))
