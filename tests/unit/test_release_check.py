"""The release watcher (#1408): dt/ingest/release_check.py reads a publisher's page for its latest fiscal year, and pgdt_release_check's
`announce` turns a newer year into one asset event. No web, no Airflow: the pages are hand-made fixtures that mirror each case
(tests/fixtures/release_check/), and the DAG file is loaded against stand-ins, its inlet events faked."""

import datetime
import importlib.util
import json
import pathlib
import sys
import types

import pytest

from dt.ingest import release_check as rc

REPO = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests" / "fixtures" / "release_check"
DAG_FILE = REPO / "orchestration" / "dags" / "pgdt_release_check.py"
WESTERN = {"pattern": r"(20\d{2})\s*\U00005e74\U00005ea6", "era": "western"}  # the flow pages' rule, as the dbt sources write it
REIWA = {"pattern": r"\U00004ee4\U0000548c(\d+|\U00005143)\U00005e74\U00005ea6", "era": "reiwa"}
TODAY = datetime.date(2026, 12, 22)


def _page(name, status=200):
    return rc.Page(status, (FIXTURES / name).read_bytes(), {"Content-Type": "text/html", "ETag": f'"{name}"'})


def _row(release=WESTERN, held=2024, family="flow", utility="KYUSHU"):
    return {"inventory": family, "family": family, "utility": utility, "page": "https://example.invalid/records", "release": release,
            "held": held, "problem": None}


def _check(name, status=200, **row):
    [got] = rc.check([_row(**row)], get=lambda url: _page(name, status), today=TODAY)
    return got


def test_a_page_listing_fy2024_is_read_as_fy2024_and_carries_what_the_server_said():
    got = _check("fy2024.html")
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2024 and got["held"] == 2024
    assert got["checked"] == "2026-12-22" and got["etag"] == '"fy2024.html"' and got["last_modified"] is None
    assert set(got) == {"inventory", "family", "utility", "page", "status", "fiscal_year", "held", "etag", "last_modified", "checked"}


def test_the_same_page_listing_fy2025_is_the_highest_year():
    assert _check("fy2025.html")["fiscal_year"] == 2025


def test_a_reiwa_7_page_is_fy2025():
    got = _check("reiwa7.html", release=REIWA)
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2025                         # Reiwa 7, in a full-width digit
    assert sorted(rc.fiscal_years(rc.decode(_page("reiwa7.html")), REIWA["pattern"], "reiwa")) == [2019, 2024, 2025]   # the first year too


@pytest.mark.parametrize(("name", "status", "expected"), [("http_403.html", 403, "http_403"), ("no_match.html", 200, rc.NO_MATCH)])
def test_a_refused_page_and_a_page_without_a_match_are_rows_with_no_year(name, status, expected):
    got = _check(name, status)
    assert got["status"] == expected and got["fiscal_year"] is None


def test_a_page_nothing_answered_for_is_unreachable_and_a_page_in_shift_jis_is_decoded():
    [got] = rc.check([_row()], get=lambda url: rc.Page(0), today=TODAY)
    assert got["status"] == rc.UNREACHABLE and got["fiscal_year"] is None
    body = "<p>2025\U00005e74\U00005ea6</p>".encode("cp932")
    assert rc.fiscal_years(rc.decode(rc.Page(200, body, {"Content-Type": "text/html; charset=Shift_JIS"})), WESTERN["pattern"], "western") == [2025, 2025]   # markup, text


def test_a_row_with_rule_none_is_not_read_and_a_row_without_a_rule_is_refused():
    seen = []
    assert rc.check([_row(release={"none": "a portal home page"})], get=seen.append, today=TODAY) == [] and seen == []
    with pytest.raises(ValueError):
        rc.check([{**_row(), "problem": "no `release` rule"}], get=seen.append, today=TODAY)


def test_main_prints_the_json_list_as_its_last_line_and_exits_0_whatever_the_pages_said(monkeypatch, capsys):
    monkeypatch.setattr(rc, "rules", lambda: [_row(), _row(utility="TEPCO")])
    monkeypatch.setattr(rc, "fetch", lambda url: rc.Page(403))
    assert rc.main([]) == 0
    rows = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [r["status"] for r in rows] == ["http_403", "http_403"]


# ---- #1885: --report sends one gauge per page or folder not read; the exit is 1 for a pipeline fault alone ----

def _report(rows):
    sent = []
    return rc.report(rows, sent.append), sent


def test_a_refused_an_unmatched_and_an_unreachable_page_each_send_one_gauge_and_a_found_page_none():
    rows = [{"inventory": "flow", "utility": "HOKURIKU", "status": "http_403"}, {"inventory": "jepx", "utility": None, "status": rc.NO_MATCH},
            {"inventory": "flow", "utility": "KANSAI", "status": rc.UNREACHABLE}, {"inventory": "flow", "utility": "CHUBU", "status": rc.FOUND},
            {"inventory": "msm", "utility": None, "status": rc.NO_MATCH}]                       # a held folder with no year, as a page
    assert _report(rows) == (0, ["pgdt.release_unread.flow.HOKURIKU.http_403", "pgdt.release_unread.jepx.all.no_match",
                                 "pgdt.release_unread.flow.KANSAI.unreachable", "pgdt.release_unread.msm.all.no_match"])


def test_a_bad_label_part_sends_nothing_and_a_raising_sender_exits_1():
    assert _report([{"inventory": "flow", "utility": "a.b", "status": "http_404"}]) == (1, [])

    def boom(name):
        raise OSError("no route")

    assert rc.report([{"inventory": "flow", "utility": "KANSAI", "status": "http_404"}], boom) == 1


def test_main_report_exits_0_with_a_404_sends_its_gauge_and_keeps_the_json_last(monkeypatch, capsys):
    from dt.publish import freshness_rows

    sent = []
    monkeypatch.setattr(freshness_rows, "statsd_sender", lambda: sent.append)
    monkeypatch.setattr(rc, "rules", lambda: [_row(utility="HOKURIKU")])
    monkeypatch.setattr(rc, "fetch", lambda url: rc.Page(404))
    assert rc.main(["--report"]) == 0 and sent == ["pgdt.release_unread.flow.HOKURIKU.http_404"]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])[0]["status"] == "http_404"


def test_main_report_exits_1_without_statsd_settings_or_for_a_row_without_a_rule(monkeypatch):
    from dt.publish import freshness_rows

    monkeypatch.delenv("AIRFLOW__METRICS__STATSD_HOST", raising=False)
    monkeypatch.setattr(rc, "rules", lambda: [_row()])
    assert rc.main(["--report"]) == 1
    monkeypatch.setattr(freshness_rows, "statsd_sender", lambda: [].append)
    monkeypatch.setattr(rc, "rules", lambda: [{**_row(), "problem": "no `release` rule"}])
    assert rc.main(["--report"]) == 1


def test_the_rules_are_the_dbt_sources_own():
    rows = rc.rules()
    assert rows and all(r["problem"] is None for r in rows) and any("pattern" in r["release"] for r in rows)
    held = {r["family"]: r["release"]["held"] for r in rows if "held" in r["release"]}
    assert held == {"meti": "dt.ingest.ingest_meti_fy2024:held_years", "msm": "dt.ingest.etl_msm_gpv:held_years",
                    "egc": "dt.ingest.ingest_egc_voltage:held_years", "fit_facilities": "dt.ingest.ingest_fit_setsubi_national:held_years",
                    "area_supply": "dt.ingest.ingest_area_jukyu:held_years"}


def test_a_held_rule_with_utilities_gives_one_row_per_utility_with_no_request(tmp_path):
    """#1764: the area records' rule names its utilities; each row is asked for its own utility's years, so one area held is one release."""
    from dt.ingest import ingest_area_jukyu as jukyu

    rows = [r for r in rc.rules() if r["inventory"] == "area_supply"]
    assert [r["utility"] for r in rows] == ["HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA"]
    assert all(r["family"] == "area_supply" and r["held"] == 2024 and r["problem"] is None for r in rows)
    names = [f"eria_jukyu_{ym}_08.csv" for ym in jukyu.fiscal_months(2025)]                     # Shikoku's twelve months of FY2025, and nobody else's
    got = rc.check(rows, get=_never, today=TODAY, listing=_files(tmp_path, *names))
    assert len(got) == 10 and all(g["page"] == "data/_area_jukyu" for g in got)
    assert [(g["utility"], g["fiscal_year"]) for g in got if g["status"] == rc.FOUND] == [("SHIKOKU", 2025)]
    assert all(g["status"] == rc.NO_MATCH for g in got if g["utility"] != "SHIKOKU")


# ---- a `held` rule (#1581): the loader's own folder, listed; no request -------------------------------------------------------------------

METI = "dt.ingest.ingest_meti_fy2024:held_years"


def _never(url):
    raise AssertionError(f"a held row made a request: {url}")


def _held_row(rule=METI, family="meti", held=2024):
    return {"inventory": family, "family": family, "utility": None, "page": "not recorded", "release": {"held": rule}, "held": held,
            "problem": None}


def _files(tmp_path, *names):
    for n in names:
        (tmp_path / n).write_bytes(b"")
    return lambda folder: list(tmp_path.iterdir())


def test_a_meti_year_needs_both_workbooks_and_the_row_names_the_folder(tmp_path):
    listing = _files(tmp_path, "6-1-2024.xlsx", "6-2-2024.xlsx", "6-1-2025.xlsx", "notes.txt")
    [got] = rc.check([_held_row()], get=_never, today=TODAY, listing=listing)
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2024 and got["page"] == "data/meti_demand"   # FY2025 lacks 6-2
    assert set(got) == {"inventory", "family", "utility", "page", "status", "fiscal_year", "held", "etag", "last_modified", "checked"}
    [got] = rc.check([_held_row()], get=_never, today=TODAY, listing=_files(tmp_path, "6-2-2025.xlsx"))
    assert got["fiscal_year"] == 2025
    [got] = rc.check([_held_row()], get=_never, today=TODAY, listing=lambda folder: [])
    assert got["status"] == rc.NO_MATCH and got["fiscal_year"] is None


def test_an_msm_row_is_read_from_its_folder_with_no_request(tmp_path):
    from dt.ingest import etl_msm_gpv as etl

    for y, m in etl.fiscal_months(2025):
        for _, utc in etl._iter_inits(y, m):
            with open(tmp_path / etl._fname(utc), "wb") as f:
                f.truncate(etl.HELD_BYTES + 1)
    [got] = rc.check([_held_row("dt.ingest.etl_msm_gpv:held_years", "msm")], get=_never, today=TODAY,
                     listing=lambda folder: list(tmp_path.iterdir()))
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2025 and got["page"] == "data/msm/grib"


def test_an_egc_year_needs_its_twelve_monthly_workbooks_and_the_row_names_the_folder(tmp_path):
    from dt.ingest import ingest_egc_voltage as egc

    rule = "dt.ingest.ingest_egc_voltage:held_years"
    names = [n for _, n in egc.workbooks(2025)]
    [got] = rc.check([_held_row(rule, "egc")], get=_never, today=TODAY, listing=_files(tmp_path, *names[:11]))
    assert got["status"] == rc.NO_MATCH and got["fiscal_year"] is None and got["page"] == "data/electricity_survey/egc"   # March 2026 missing
    [got] = rc.check([_held_row(rule, "egc")], get=_never, today=TODAY, listing=_files(tmp_path, names[11]))
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2025


def test_a_fit_year_is_its_year_end_edition_held_and_the_row_names_the_folder(tmp_path):
    # imported here, so its tests are not collected twice
    from test_ingest_loader_binds import JUNE_9, fit_edition

    rule = "dt.ingest.ingest_fit_setsubi_national:held_years"
    fit_edition(tmp_path, JUNE_9, skip=(46,))
    [got] = rc.check([_held_row(rule, "fit_facilities", None)], get=_never, today=TODAY, listing=lambda folder: list(tmp_path.iterdir()))
    assert got["status"] == rc.NO_MATCH and got["fiscal_year"] is None and got["page"] == "data/fit_setsubi"      # 46 of 47
    fit_edition(tmp_path, JUNE_9)
    [got] = rc.check([_held_row(rule, "fit_facilities", None)], get=_never, today=TODAY, listing=lambda folder: list(tmp_path.iterdir()))
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2025 and got["family"] == "fit_facilities"   # saved 2026-06-09


def test_a_meti_year_announced_again_replaces_that_year_in_one_transaction():
    from dt.ingest import ingest_meti_fy2024 as meti

    script = meti.load_script(2025, "")
    assert script.startswith("BEGIN;\n" + meti.delete_sql(2025)) and script.endswith("COMMIT;\n") and "'2025-04-01'" in script


# ---- announce: a year above the held year and the last announced one, once -------------------------------------------------------------------

class _Event:
    def __init__(self, extra):
        self.extra = extra


class _Ctx:
    """The stand-in for airflow.sdk.DAG: a context that builds nothing."""

    def __init__(self, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def dag(monkeypatch):
    """The DAG file's module, loaded against stand-ins for Airflow."""
    stub = types.SimpleNamespace
    mods = {
        "airflow": {}, "airflow.providers": {}, "airflow.providers.standard": {}, "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": lambda **kw: stub(output="[]", **kw)},
        "airflow.sdk": {"DAG": _Ctx, "Asset": lambda name, uri: stub(name=name, uri=uri),
                        "AssetAlias": lambda name: stub(name=name), "task": lambda **kw: (lambda fn: (lambda *a: None))},
        "pendulum": {"datetime": lambda *a, **k: None},
    }
    for name, attrs in mods.items():
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    for name in ("pgdt_pins", "pgdt_loaders"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(REPO / "orchestration"))
    spec = importlib.util.spec_from_file_location("pgdt_release_check_under_test", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _found(year, family="jepx", utility=None, held=None):
    return {"inventory": family, "family": family, "utility": utility, "page": "https://example.invalid/", "status": rc.FOUND,
            "fiscal_year": year, "held": held}


def test_fy2025_over_a_held_fy2024_is_a_release(dag):
    row = _found(2025, held=2024)
    assert dag.releases([row], lambda family: []) == [row]
    assert dag.releases([_found(2024, held=2024)], lambda family: []) == []                 # the year held is not a release


def test_the_same_year_twice_is_announced_once(dag):
    events = {"jepx": []}
    first = dag.releases([_found(2025, held=2024)], lambda family: events[family])
    events["jepx"].extend(_Event(r) for r in first)                                         # Airflow records what announce added
    assert len(first) == 1 and dag.releases([_found(2025, held=2024)], lambda family: events[family]) == []
    assert dag.releases([_found(2026, held=2024)], lambda family: events[family]) != []      # the next year is a new release


def test_a_page_of_a_family_is_compared_with_its_own_last_event(dag):
    events = [_Event({"utility": "TOHOKU", "fiscal_year": 2025}), _Event({"utility": "KYUSHU", "fiscal_year": 2024})]
    rows = [_found(2025, "flow", "TOHOKU", 2024), _found(2025, "flow", "KYUSHU", 2024)]
    assert [r["utility"] for r in dag.releases(rows, lambda family: events)] == ["KYUSHU"]


def test_a_held_year_is_announced_once_and_the_next_morning_announces_nothing(dag, tmp_path):
    listing = _files(tmp_path, "6-1-2025.xlsx", "6-2-2025.xlsx")
    events = {"meti": []}
    morning = rc.check([_held_row()], get=_never, today=TODAY, listing=listing)
    first = dag.releases(morning, lambda family: events[family])
    assert [(r["family"], r["fiscal_year"]) for r in first] == [("meti", 2025)]
    events["meti"].extend(_Event(r) for r in first)
    again = rc.check([_held_row()], get=_never, today=TODAY + datetime.timedelta(days=1), listing=listing)
    assert dag.releases(again, lambda family: events[family]) == []


def test_a_failed_row_or_a_publisher_no_family_loads_is_never_announced(dag):
    rows = [{**_found(2030), "status": "http_403", "fiscal_year": None}, {**_found(2030), "family": None, "inventory": "osm"}]
    assert dag.releases(rows, lambda family: []) == []
