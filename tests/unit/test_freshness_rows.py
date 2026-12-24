"""freshness_rows (data freshness as key numbers): the status rule and its band edges, the rows from the view's rows, and the file.

Nothing here reads a database: the rows are given. What the rule must do: a missing figure gives status 0 and is left out (never a guess); a year that is published and not loaded is
neutral; the estimation year missing or partial is critical; the Kyushu January-March rows are read through the view, so a utility's year is the one the view says.
"""
import datetime
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.core import disclosure_rules as dr  # noqa: E402
from dt.publish import freshness_rows as fr  # noqa: E402

KEYS = json.loads((REPO / "docs" / "key_numbers.json").read_text(encoding="utf-8"))


def _row(u, fy, lo=None, hi=None, loaded="2026-07-16 18:00:00+09"):
    lo = lo or f"{fy}-04-01 00:00:00+09"
    hi = hi or f"{fy + 1}-03-31 23:00:00+09"
    return [u, fy, 100, 10, lo, hi, loaded]


PUB = {"A": {"published_through": 2025}, "B": {"published_through": 2024}, "C": {"published_through": 2026, "checked": "2026-10-21"}}


def test_the_edges_are_five_with_one_reason_each_and_cover_every_status_once():
    assert [e[0] for e in fr.EDGES] == [fr.UNKNOWN, fr.CRITICAL, fr.WARN, fr.NEUTRAL, fr.OK] and sorted(e[0] for e in fr.EDGES) == [0, 1, 2, 3, 4]
    assert all(len(e) == 3 and e[1].strip() and len(e[2]) > 60 for e in fr.EDGES)
    assert "not every hour present" in dict((e[0], e[2]) for e in fr.EDGES)[fr.OK]          # the Validator's wording on Zetrach-Solution/power-grid-dt-history#1596: whole means the span, not every hour         # an edge with no stated reason is not an edge


@pytest.mark.parametrize("loaded, whole, published, est, want, edge", [
    (2024, True, 2024, True, fr.OK, 4),                    # the two columns agree and the year is whole
    (2025, True, 2025, True, fr.OK, 4),
    (2024, True, 2025, True, fr.NEUTRAL, 3),               # a published year not yet loaded: the intake is by area and unscheduled
    (2024, True, 2026, True, fr.WARN, 2),                  # two years beyond the loaded one
    (2025, False, 2025, True, fr.WARN, 2),                 # a later year half loaded, FY2024 whole
    (2023, True, 2024, None, fr.CRITICAL, 1),              # no FY2024 row: the loaded years end before the estimation year
    (2024, False, 2024, False, fr.CRITICAL, 1),            # the FY2024 row is not whole
    (2025, True, 2025, None, fr.CRITICAL, 1),              # FY2025 loaded and whole, no FY2024 row at all: a later year does not stand in for it
    (2025, True, 2025, False, fr.CRITICAL, 1),             # FY2025 whole beside an FY2024 row that is half loaded
    (None, False, 2025, None, fr.CRITICAL, 1),             # the view was read and holds nothing of the utility
    (None, False, None, None, fr.UNKNOWN, 0),              # nothing to compare either way
    (2024, True, None, True, fr.UNKNOWN, 0),               # no hand-checked record
    (2025, True, 2024, True, fr.UNKNOWN, 0),               # loaded beyond what the last hand check listed: the page is behind the load
])
def test_the_status_and_the_edge_that_set_it(loaded, whole, published, est, want, edge):
    assert fr.status_of(loaded, whole, published, est) == (want, edge)


def test_the_critical_edge_reads_fy2024_itself_not_the_latest_loaded_year():
    """The Validator's condition on Zetrach-Solution/power-grid-dt-history#1596: FY2025 loaded and whole with FY2024 half loaded is critical; so is FY2025 loaded with no FY2024 row."""
    pub = {"A": {"published_through": 2025}}
    half = fr.rows([_row("A", 2024, hi="2024-12-31 23:00:00+09"), _row("A", 2025)], pub, "2026-10-20", 2024)
    assert half["A"]["loaded_through_fy"] == 2025 and half["A"]["status"] == fr.CRITICAL
    none = fr.rows([_row("A", 2025)], pub, "2026-10-20", 2024)
    assert none["A"]["loaded_through_fy"] == 2025 and none["A"]["status"] == fr.CRITICAL
    both = fr.rows([_row("A", 2024), _row("A", 2025)], pub, "2026-10-20", 2024)
    assert both["A"]["status"] == fr.OK                                                  # the control: both whole


def test_the_estimation_year_is_the_one_the_caller_names():
    """The generator of another year's figures reads that year's row: FY2025 whole and FY2024 half loaded is critical for FY2024 and not for FY2025."""
    pub, raw = {"A": {"published_through": 2025}}, [_row("A", 2024, hi="2024-12-31 23:00:00+09"), _row("A", 2025)]
    assert fr.rows(raw, pub, "2026-10-20", 2024)["A"]["status"] == fr.CRITICAL
    assert fr.rows(raw, pub, "2026-10-20", 2025)["A"]["status"] == fr.OK                 # FY2025's own row is whole, and so is the latest year


def test_rows_state_the_five_integers_from_the_given_rows_and_the_files_dates():
    raw = [_row("A", 2024), _row("B", 2023), _row("B", 2024, loaded="2026-10-14 09:42:42.5+09"), _row("C", 2024, hi="2025-03-10 23:00:00+09")]
    got = fr.rows(raw, PUB, "2026-10-20", 2024)
    assert got["A"] == {"loaded_through_fy": 2024, "loaded_on": 20260716, "published_through_fy": 2025, "checked_on": 20261020, "status": fr.NEUTRAL}
    assert got["B"] == {"loaded_through_fy": 2024, "loaded_on": 20261014, "published_through_fy": 2024, "checked_on": 20261020, "status": fr.OK}      # the latest loaded year, and its own load date
    assert got["C"] == {"loaded_through_fy": 2024, "loaded_on": 20260716, "published_through_fy": 2026, "checked_on": 20261021, "status": fr.CRITICAL}   # its own `checked` wins; FY2024 is not whole
    assert all(type(v) is int for r in got.values() for v in r.values())


def test_a_view_that_could_not_be_read_gives_status_0_and_no_loaded_figure_never_a_guess():
    got = fr.rows(None, PUB, "2026-10-20", 2024)
    assert set(got) == set(PUB)
    for u, r in got.items():
        assert r["status"] == fr.UNKNOWN and "loaded_through_fy" not in r and "loaded_on" not in r
        assert r["published_through_fy"] == PUB[u]["published_through"] and "checked_on" in r      # the hand-kept facts are still facts


def test_a_utility_the_view_has_no_row_for_is_left_without_loaded_figures_and_is_critical_because_the_view_was_read():
    got = fr.rows([_row("A", 2024)], PUB, "2026-10-20", 2024)
    assert got["B"]["status"] == fr.CRITICAL and "loaded_through_fy" not in got["B"]


def test_a_utility_with_no_hand_checked_record_lacks_the_published_figure_and_is_unknown():
    got = fr.rows([_row("A", 2024)], {"A": {"page": "x"}}, "2026-10-20", 2024)
    assert got["A"]["status"] == fr.UNKNOWN and "published_through_fy" not in got["A"] and got["A"]["loaded_through_fy"] == 2024


def test_the_kyushu_january_to_march_rows_are_read_through_the_view_so_the_year_is_the_views():
    """The statement reads public_data.input_coverage, never the physical partition that holds Kyushu's January-March rows under FY2023."""
    assert fr.VIEW == "public_data.input_coverage" and fr.VIEW in fr.SELECT
    assert "flow_measured" not in fr.SELECT and "FROM public_data.input_coverage" in fr.SELECT
    got = fr.rows([_row("KYUSHU", 2024)], {"KYUSHU": {"published_through": 2024}}, "2026-10-20", 2024)
    assert got["KYUSHU"]["loaded_through_fy"] == 2024 and got["KYUSHU"]["status"] == fr.OK
    short = fr.rows([_row("KYUSHU", 2024, lo="2024-04-01 00:00:00+09", hi="2024-12-31 23:00:00+09")], {"KYUSHU": {"published_through": 2024}}, "2026-10-20", 2024)
    assert short["KYUSHU"]["status"] == fr.CRITICAL                                         # the year the view gives, as far as it goes: not whole


def test_the_catalogue_record_is_read_as_it_is_and_every_utility_in_it_gets_a_row():
    checked, utilities = fr.published_through()
    assert datetime.date.fromisoformat(checked).isoformat() == checked and len(utilities) == 10
    assert all(set(i) <= {"published_through", "checked"} and type(i["published_through"]) is int for i in utilities.values())   # a utility may carry its own date
    got = fr.rows(None, utilities, checked, 2024)
    assert set(got) == set(utilities) and all(r["status"] == fr.UNKNOWN for r in got.values())


def test_the_check_reads_the_one_record_the_catalogue_holds():
    """Decision 0049: the published year is a fact of the catalogue (dbt/models/sources.yml), read by the freshness check."""
    assert fr.CATALOGUE == REPO / "dbt" / "models" / "sources.yml"


@pytest.mark.parametrize("record", [
    None, {"utilities": {"A": {"fiscal_year": 2024}}}, {"checked": "2026-10-20", "utilities": {}},
    {"checked": "2026-10-20", "utilities": {"A": {"fiscal_year": 2024}}, "extra": 1}, {"checked": "20261020", "utilities": {"A": {"fiscal_year": 2024}}},
])
def test_a_record_without_its_date_or_its_years_is_refused(tmp_path, record):
    f = tmp_path / "sources.yml"
    meta = {} if record is None else {"meta": {"published_through": record}}
    f.write_text(json.dumps({"version": 2, "sources": [{"name": "public_data", "tables": [{"name": "flow_estimation_input", "config": meta}]}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="sources.yml, source public_data.flow_estimation_input"):
        fr.published_through(f)


def test_the_committed_key_numbers_carry_the_block_in_the_shape_and_it_is_held_back_until_ruled():
    block = KEYS["freshness"]
    assert len(block) == 10 and set(block) == set(KEYS["capture_fy2024"]["by_region"])
    for u, r in block.items():
        assert list(r) == list(fr.FIELDS), u
        assert all(type(v) is int for v in r.values()), u
        assert r["status"] in range(5)
        for k in ("loaded_on", "checked_on"):
            datetime.date.fromisoformat(f"{str(r[k])[:4]}-{str(r[k])[4:6]}-{str(r[k])[6:]}")    # a real date, as YYYYMMDD
        assert 2000 < r["loaded_through_fy"] <= r["published_through_fy"] < 2100
    assert dr.key_number_listed("freshness.TEPCO.status", dr.KEY_NUMBERS_HELD_BACK)
    assert not dr.key_number_listed("freshness.TEPCO.status", dr.KEY_NUMBERS_PUBLISHED)


def test_the_committed_block_is_what_the_rule_gives_for_its_own_figures():
    """The status in the file follows from the figures beside it; whether the loaded year was whole is the view's reading, which the file does not carry, so either reading may be the one."""
    for u, r in KEYS["freshness"].items():
        assert r["status"] in {fr.status_of(r["loaded_through_fy"], w, r["published_through_fy"], e)[0] for w in (True, False) for e in (True, False, None)}, u


# ---- --report-sources (#1816): dbt's result file reported per partition, with a fake reader and sender ------------------------------------------------
SOURCES_JSON = REPO / "tests" / "fixtures" / "dbt_sources_freshness.json"     # dbt 1.12's sources.json: area supply error, the flow input warn, FIT pass
NOW = datetime.datetime(2026, 12, 23, 20, 30, tzinfo=datetime.UTC)
# The per-area query's rows for area supply: KANSAI and KYUSHU hold nothing after March 2025 (their month after it, April, ended on 1 May 2025),
# TEPCO is a month behind, inside 93 days.
AREAS = [["KANSAI", "2025-05-01 00:00:00+09"], ["KYUSHU", "2025-05-01 00:00:00+09"], ["TEPCO", "2026-12-01 00:00:00+09"]]


def _fake(rows=AREAS):
    read, sent = [], []
    return read, sent, (lambda statement: read.append(statement.as_string()) or rows), sent.append


def _variant(tmp_path, **changes):
    """The fixture with results changed by unique_id's last two parts, written to tmp_path."""
    doc = json.loads(SOURCES_JSON.read_text(encoding="utf-8"))
    for r in doc["results"]:
        r.update(changes.get(".".join(r["unique_id"].split(".")[2:]), {}))
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_two_areas_past_the_monthly_error_threshold_give_two_gauges_and_the_warn_and_pass_none():
    read, sent, reader, send = _fake()
    assert fr.report(SOURCES_JSON, reader, send, now=NOW) == 0                 # a data verdict is the store's alert, never a red task
    assert sent == ["pgdt.source_stale.canonical_engine_inputs.v_pv_curtailment.KANSAI.2025-04",
                    "pgdt.source_stale.canonical_engine_inputs.v_pv_curtailment.KYUSHU.2025-04"]
    [statement] = read                                                         # one read, of the errored completeness source alone
    assert statement.startswith("select utility, (date_trunc('month', newest) + interval '2 months') at time zone 'Asia/Tokyo' from ")
    assert '"canonical"."v_pv_curtailment"' in statement and "min(" not in statement


def test_the_period_is_the_first_missing_one_of_the_cadence():
    end = datetime.datetime.fromisoformat("2026-04-01 00:00:00+09")
    assert fr.first_missing(end, monthly=False) == "FY2025"                    # make_timestamptz(newest + 2, 4, 1): newest FY2024
    assert fr.first_missing(end, monthly=True) == "2026-03"
    assert fr.first_missing(datetime.datetime.fromisoformat("2026-01-01 00:00:00+09"), monthly=True) == "2025-12"


def test_an_error_on_a_load_time_source_is_one_gauge_for_all_utilities_dated_by_its_load(tmp_path):
    path = _variant(tmp_path, **{"canonical_engine_inputs.v_pv_curtailment": {"status": "pass"},
                                 "public_data.fit_area_pv": {"status": "error", "max_loaded_at": "2026-01-31T16:00:00+00:00"}})
    read, sent, reader, send = _fake()
    assert fr.report(path, reader, send, now=NOW) == 0
    assert sent == ["pgdt.source_stale.public_data.fit_area_pv.ALL.loaded-20260201"] and read == []   # the date in JST, nothing read


@pytest.mark.parametrize("status", ["runtime error", "skipped"])
def test_a_result_dbt_could_not_judge_fails_the_task_and_the_errors_are_still_reported(tmp_path, capsys, status):
    path = _variant(tmp_path, **{"public_data.fit_area_pv": {"status": status, "error": "relation does not exist"}})
    _, sent, reader, send = _fake()
    assert fr.report(path, reader, send, now=NOW) == 1
    assert len(sent) == 2 and "public_data.fit_area_pv" in capsys.readouterr().err


def test_a_missing_stale_or_unreadable_file_fails_the_task_and_sends_nothing(tmp_path):
    _, sent, reader, send = _fake()
    assert fr.report(tmp_path / "absent.json", reader, send, now=NOW) == 1
    assert fr.report(SOURCES_JSON, reader, send, now=NOW + datetime.timedelta(hours=2)) == 1   # an earlier run's file
    (tmp_path / "torn.json").write_text("{\"metadata\":", encoding="utf-8")
    assert fr.report(tmp_path / "torn.json", reader, send, now=NOW) == 1
    assert sent == []


def test_a_row_of_the_wrong_shape_or_label_is_a_fault_never_a_gauge():
    for rows in ([["KANSAI"]], [["KAN.SAI", "2025-05-01 00:00:00+09"]], [["KANSAI", "2025-05-01 00:00:00"]]):
        _, sent, reader, send = _fake(rows)
        assert fr.report(SOURCES_JSON, reader, send, now=NOW) == 1 and sent == [], rows


def test_the_rendering_refuses_a_query_not_of_the_rules_shape():
    with pytest.raises(ValueError):
        fr.area_query("select max(loaded_at) from {{ this }}")


def test_the_reader_logs_in_as_the_dbt_targets_user_through_dt_db_with_its_password_apart(monkeypatch):
    from dt import db
    for name, value in (("DBT_PORT", "15432"), ("DBT_DBNAME", "pgdt_db"), ("DBT_ENV_SECRET_PASSWORD", "s3cret"), ("DT_DSN", ""), ("PGPASSWORD", ""),
                        ("DT_DB_ROLE", "pgdt_ci_ro")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("DBT_HOST", raising=False)
    got = []
    monkeypatch.setattr(db, "rows", lambda statement: got.append(fr.os.environ["DT_DSN"]) or [])
    assert fr.dbt_reader("prod")("select 1") == []
    [dsn] = got
    assert "user=dbt_runner" in dsn and "host=127.0.0.1" in dsn and "port=15432" in dsn and "dbname=pgdt_db" in dsn
    assert "s3cret" not in dsn and fr.os.environ["PGPASSWORD"] == "s3cret" and fr.os.environ["DT_DB_ROLE"] == ""


def test_the_sender_sends_a_gauge_of_one_to_airflows_own_statsd_settings(monkeypatch):
    import types
    calls = []

    class Client:
        def __init__(self, host, port):
            calls.append((host, port))

        def gauge(self, name, value):
            calls.append((name, value))

    monkeypatch.setitem(sys.modules, "statsd", types.SimpleNamespace(StatsClient=Client))
    monkeypatch.setenv("AIRFLOW__METRICS__STATSD_HOST", "127.0.0.1")
    monkeypatch.setenv("AIRFLOW__METRICS__STATSD_PORT", "19125")
    fr.statsd_sender()("pgdt.source_stale.a.b.KANSAI.2025-04")
    assert calls == [("127.0.0.1", 19125), ("pgdt.source_stale.a.b.KANSAI.2025-04", 1)]
    monkeypatch.delenv("AIRFLOW__METRICS__STATSD_PORT")
    with pytest.raises(fr.ReportError):
        fr.statsd_sender()


# ---- --report-warnings (#2019): dbt's run_results.json, a warned test a gauge, a blocking one a red task ------------------------------------------------
ANOMALY = "test.pgdt.estimate_run_area_totals_within_past_runs.1a2b3c4d5e"


def _run_results(tmp_path, *statuses, generated=NOW):
    """A run_results.json of dbt's shape: the anomaly test with the first status, then one not_null test per further status."""
    ids = [ANOMALY] + [f"test.pgdt.not_null_estimate_run_area_totals_run_id.{i:010d}" for i in range(1, len(statuses))]
    doc = {"metadata": {"dbt_version": "1.12.8", "generated_at": generated.isoformat().replace("+00:00", "Z")},
           "results": [{"unique_id": u, "status": s, "message": f"Got {s}"} for u, s in zip(ids, statuses, strict=True)]}
    path = tmp_path / "run_results.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_a_warned_test_sends_its_gauge_and_the_task_stays_green(tmp_path):
    sent = []
    assert fr.report_warnings(_run_results(tmp_path, "warn", "pass"), "estimate_run", sent.append, now=NOW) == 0
    assert sent == ["pgdt.dbt_test_warned.estimate_run.estimate_run_area_totals_within_past_runs"]
    sent.clear()
    assert fr.report_warnings(_run_results(tmp_path, "pass", "success"), "estimate_run", sent.append, now=NOW) == 0 and sent == []


@pytest.mark.parametrize("blocking", ["fail", "error", "runtime error"])
def test_a_blocking_result_beside_a_warn_sends_the_warn_and_fails_the_task(tmp_path, capsys, blocking):
    sent = []
    assert fr.report_warnings(_run_results(tmp_path, "warn", blocking), "estimate_run", sent.append, now=NOW) == 1
    assert sent == ["pgdt.dbt_test_warned.estimate_run.estimate_run_area_totals_within_past_runs"]
    assert f": {blocking}: " in capsys.readouterr().err


def test_a_missing_stale_or_torn_run_results_fails_the_task_and_sends_nothing(tmp_path):
    sent = []
    assert fr.report_warnings(tmp_path / "absent.json", "estimate_run", sent.append, now=NOW) == 1
    stale = _run_results(tmp_path, "warn", generated=NOW - datetime.timedelta(hours=2))      # an earlier run's file
    assert fr.report_warnings(stale, "estimate_run", sent.append, now=NOW) == 1
    (tmp_path / "torn.json").write_text("{\"metadata\":", encoding="utf-8")
    assert fr.report_warnings(tmp_path / "torn.json", "estimate_run", sent.append, now=NOW) == 1
    assert sent == []


def test_a_label_that_is_not_label_raises_and_fails_the_task(tmp_path):
    for dag_id, uid in (("estimate.run", ANOMALY), ("estimate_run", "test"), ("estimate_run", "test.pgdt.a:b.1")):
        with pytest.raises(fr.ReportError):
            fr.warned_gauge(dag_id, uid)
    sent = []
    assert fr.report_warnings(_run_results(tmp_path, "warn"), "estimate|run", sent.append, now=NOW) == 1 and sent == []


def test_the_flag_needs_its_dag(capsys):
    with pytest.raises(SystemExit):
        fr.main(["--report-warnings", "run_results.json"])
    assert "--dag" in capsys.readouterr().err
