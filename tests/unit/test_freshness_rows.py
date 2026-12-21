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
from orchestration import freshness as page  # noqa: E402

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
    half = fr.rows([_row("A", 2024, hi="2024-12-31 23:00:00+09"), _row("A", 2025)], pub, "2026-10-20")
    assert half["A"]["loaded_through_fy"] == 2025 and half["A"]["status"] == fr.CRITICAL
    none = fr.rows([_row("A", 2025)], pub, "2026-10-20")
    assert none["A"]["loaded_through_fy"] == 2025 and none["A"]["status"] == fr.CRITICAL
    both = fr.rows([_row("A", 2024), _row("A", 2025)], pub, "2026-10-20")
    assert both["A"]["status"] == fr.OK                                                  # the control: both whole


def test_rows_state_the_five_integers_from_the_given_rows_and_the_files_dates():
    raw = [_row("A", 2024), _row("B", 2023), _row("B", 2024, loaded="2026-10-14 09:42:42.5+09"), _row("C", 2024, hi="2025-03-10 23:00:00+09")]
    got = fr.rows(raw, PUB, "2026-10-20")
    assert got["A"] == {"loaded_through_fy": 2024, "loaded_on": 20260716, "published_through_fy": 2025, "checked_on": 20261020, "status": fr.NEUTRAL}
    assert got["B"] == {"loaded_through_fy": 2024, "loaded_on": 20261014, "published_through_fy": 2024, "checked_on": 20261020, "status": fr.OK}      # the latest loaded year, and its own load date
    assert got["C"] == {"loaded_through_fy": 2024, "loaded_on": 20260716, "published_through_fy": 2026, "checked_on": 20261021, "status": fr.CRITICAL}   # its own `checked` wins; FY2024 is not whole
    assert all(type(v) is int for r in got.values() for v in r.values())


def test_a_view_that_could_not_be_read_gives_status_0_and_no_loaded_figure_never_a_guess():
    got = fr.rows(None, PUB, "2026-10-20")
    assert set(got) == set(PUB)
    for u, r in got.items():
        assert r["status"] == fr.UNKNOWN and "loaded_through_fy" not in r and "loaded_on" not in r
        assert r["published_through_fy"] == PUB[u]["published_through"] and "checked_on" in r      # the hand-kept facts are still facts


def test_a_utility_the_view_has_no_row_for_is_left_without_loaded_figures_and_is_critical_because_the_view_was_read():
    got = fr.rows([_row("A", 2024)], PUB, "2026-10-20")
    assert got["B"]["status"] == fr.CRITICAL and "loaded_through_fy" not in got["B"]


def test_a_utility_with_no_hand_checked_record_lacks_the_published_figure_and_is_unknown():
    got = fr.rows([_row("A", 2024)], {"A": {"page": "x"}}, "2026-10-20")
    assert got["A"]["status"] == fr.UNKNOWN and "published_through_fy" not in got["A"] and got["A"]["loaded_through_fy"] == 2024


def test_the_kyushu_january_to_march_rows_are_read_through_the_view_so_the_year_is_the_views():
    """The statement reads public_data.input_coverage, never the physical partition that holds Kyushu's January-March rows under FY2023."""
    assert fr.VIEW == "public_data.input_coverage" and fr.VIEW in fr.SELECT
    assert "flow_measured" not in fr.SELECT and "FROM public_data.input_coverage" in fr.SELECT
    got = fr.rows([_row("KYUSHU", 2024)], {"KYUSHU": {"published_through": 2024}}, "2026-10-20")
    assert got["KYUSHU"]["loaded_through_fy"] == 2024 and got["KYUSHU"]["status"] == fr.OK
    short = fr.rows([_row("KYUSHU", 2024, lo="2024-04-01 00:00:00+09", hi="2024-12-31 23:00:00+09")], {"KYUSHU": {"published_through": 2024}}, "2026-10-20")
    assert short["KYUSHU"]["status"] == fr.CRITICAL                                         # the year the view gives, as far as it goes: not whole


def test_the_statement_and_the_wholeness_rule_agree_with_the_freshness_page():
    assert fr.SELECT == page.SELECT and fr.COLUMNS == page.COLUMNS and fr.EDGE == page.EDGE
    samples = [
        _row("A", 2024), _row("A", 2025, hi="2026-02-01 23:00:00+09"), _row("A", 2024, lo="2024-04-02 01:00:00+09"), _row("A", 2024, lo="2024-04-01 01:00:00+09"),
        _row("A", 2024, lo="", hi=""), _row("A", 2025, lo="2025-04-01 00:00:00+09", hi="2025-04-01 00:00:00+09"),
    ]
    for r in samples:
        d = dict(zip(fr.COLUMNS, r, strict=False))
        fy = d["fiscal_year"]
        assert fr.is_whole(d, fy) == (page.coverage(d, fy) == "full"), r


def test_the_catalogue_record_is_read_as_it_is_and_every_utility_in_it_gets_a_row():
    checked, utilities = fr.published_through()
    assert datetime.date.fromisoformat(checked).isoformat() == checked and len(utilities) == 10
    assert all(set(i) <= {"published_through", "checked"} and type(i["published_through"]) is int for i in utilities.values())   # a utility may carry its own date
    got = fr.rows(None, utilities, checked)
    assert set(got) == set(utilities) and all(r["status"] == fr.UNKNOWN for r in got.values())


def test_the_check_and_the_page_read_one_record_and_no_other_file_types_the_year():
    """Decision 0049: the published year is a fact of the catalogue (dbt/models/sources.yml), read by the freshness check; the page reads it through the check's reader."""
    assert page.CATALOGUE == fr.CATALOGUE == REPO / "dbt" / "models" / "sources.yml"
    _, mine = fr.published_through()
    _, shown = page.load_published()
    assert {u: i["published_through"] for u, i in shown.items()} == {u: i["published_through"] for u, i in mine.items()}
    assert not hasattr(fr, "load_published") and not hasattr(fr, "PUBLISHED")         # the check no longer reads the hand-typed file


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
