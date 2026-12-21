"""orchestration/freshness.py: the data-platform-0.1.0 freshness page. Offline: rows are given, the database is never reached."""
import hashlib
import importlib.util
import json
import pathlib
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("freshness_for_test", ROOT / "orchestration" / "freshness.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)

CHECKED, SHIPPED = fr.load_published()
# the page tests below start from the shipped dates and pages with the licence terms taken off, so "nothing recorded" is what they see
PUB = {u: {k: v for k, v in d.items() if k not in ("terms", "terms_read", "condition")} for u, d in SHIPPED.items()}
ROWS = [{"utility": "TEPCO", "fiscal_year": 2024, "n_rows": 8760000, "n_devices": 1000,
         "min_ts": "2024-04-01T00:00:00", "max_ts": "2025-03-31T23:00:00", "loaded_at": "2026-07-16T10:00:00+09:00"}]


def _catalogue(tmp_path, utilities, checked="2026-10-20"):
    """A sources.yml with the flow source alone and its `published_through` record, in the shape dbt/models/sources.yml carries it."""
    f = tmp_path / "sources.yml"
    table = {"name": "flow_estimation_input", "config": {"meta": {"published_through": {"checked": checked, "utilities": utilities}}}}
    f.write_text(yaml.safe_dump({"version": 2, "sources": [{"name": "public_data", "tables": [table]}]}), encoding="utf-8")
    return f


def test_the_published_file_covers_the_ten_utilities_with_a_date_a_year_and_an_https_page():
    assert set(PUB) == {"HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA"}
    assert str(CHECKED) == "2026-10-20"
    for u, info in PUB.items():
        assert info["published_through"] in (2024, 2025), u
        assert info["page"].startswith("https://"), u
    # the two the 2026-10-20 hand check still found without FY2025 (Tohoku moved to 2025 that day)
    assert {u for u, i in PUB.items() if i["published_through"] == 2024} == {"TEPCO", "KYUSHU"}


def test_two_separate_columns_and_the_banner_in_both_languages():
    page = fr.render(ROWS, PUB, CHECKED, "now")
    assert fr.HEAD_LOADED in page and "Published by the utility (checked by hand)" in page
    assert "Internal preview — not for publication" in page and "内部プレビュー — 公表不可" in page  # cjk-ok: ja-ui
    assert page.count("<tr>") == (1 + 10 * len(fr.YEARS)) + (1 + 10)   # the main table, and the sources table below it


def test_a_measured_row_shows_its_numbers_and_a_missing_one_says_nothing_loaded():
    page = fr.render(ROWS, PUB, CHECKED, "now")
    assert "8,760,000 rows" in page and "1,000 devices" in page and "2024-04-01 00:00" in page
    assert "nothing loaded" in page                                # every other utility-year
    assert page.count("nothing loaded") == 10 * len(fr.YEARS) - 1


def test_the_published_column_follows_the_file_by_fiscal_year():
    page = fr.render(ROWS, PUB, CHECKED, "now")
    tepco = page[page.index("<td>TEPCO (東京電力パワーグリッド)</td><td>FY2025"):].split("</tr>")[0]  # cjk-ok: source-term
    assert "Not published yet" in tepco and f"lists up to FY2024, checked {CHECKED}" in tepco
    assert "The utility's page</a>" in tepco                                             # the link is its own phrase, not part of the status
    hokkaido = page[page.index("<td>Hokkaido (北海道電力ネットワーク)</td><td>FY2025"):].split("</tr>")[0]  # cjk-ok: source-term
    assert 'class="yes">Published</span>' in hokkaido and "Listed on <a " in hokkaido and f"checked {CHECKED}" in hokkaido


def test_without_rows_the_measured_column_says_not_measured_and_no_number_is_invented():
    page = fr.render(None, PUB, CHECKED, "now", problem="public_data.input_coverage could not be read (RuntimeError)")
    assert fr.NOTE_UNREAD in page and "could not be read" in page
    assert page.count(fr.CELL_UNREAD) >= 10 * len(fr.YEARS) and "not measured" not in page and "canonical" not in page.lower()
    assert "rows ·" not in page and "nothing loaded" not in page
    assert 'class="yes">Published' in page                         # the hand-read column does not depend on the database


def test_values_from_the_database_are_escaped_and_odd_rows_are_skipped_not_guessed():
    evil = [{"utility": "<b>X</b>", "fiscal_year": 2024, "n_rows": "<script>"},
            {"utility": "TEPCO"}, {"fiscal_year": 2024}, ("KANSAI", 2024, 5, 2, "2024-04-01", "2025-03-31", None)]
    page = fr.render(evil, PUB, CHECKED, "now")
    assert "<script>" not in page and "<b>X" not in page
    kansai = page[page.index("<td>Kansai (関西電力送配電)</td><td>FY2024"):].split("</tr>")[0]  # cjk-ok: source-term
    assert "5 rows" in kansai and "last loaded —" in kansai       # a NULL loaded_at is a dash


def test_a_non_https_page_is_never_made_a_link():
    page = fr.render([], {"X": {"published_through": 2024, "page": "javascript:alert(1)"}}, CHECKED, "now")
    assert "href" not in page and "<a " not in page
    assert "Listed on the utility's page, checked" in page                      # the same words, without a link


def test_a_utility_with_no_record_says_so_in_the_product_managers_words():
    page = fr.render([], {}, CHECKED, "now")
    assert "No record of the utility's page" not in page                      # no utility rows at all: nothing to say
    assert fr._published(None, 2024, CHECKED).count("No record of the utility's page") == 1


def test_the_right_columns_wording_is_the_copy_files_wording():
    """docs/product/copy/freshness.md is the product manager's copy; the constants in orchestration/freshness.py are placed from it as given."""
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[2] / "docs" / "product" / "copy" / "freshness.md").read_text(encoding="utf-8")
    english = text[:text.index("JA UI copy")]
    for const in (fr.HEAD_PUBLISHED, fr.HEAD_ASOF, fr.PUBLISHED_STATUS, fr.NOT_PUBLISHED_STATUS, fr.NO_RECORD, fr.FOOT_RIGHT):
        assert const in english, const
    assert "Listed on [the utility's page], checked {date}" in english and "[The utility's page] lists up to FY{fy}, checked {date}" in english
    assert "{date}; lists up to FY{fy}" in english


def test_the_utility_column_the_consent_column_and_the_left_footnote_are_the_copy_files(tmp_path):
    """data-platform-0.1.3: docs/product/copy/freshness.md (the new rows) and the glossary's source-term column."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    english = (root / "docs" / "product" / "copy" / "freshness.md").read_text(encoding="utf-8")
    for const in (fr.HEAD_CONSENT, fr.CONSENT_CELL, fr.CONSENT_NOTE):
        assert const in english, const
    # the left footnote is section 4 of the data console's copy file
    console = (root / "docs" / "product" / "copy" / "data-platform.md").read_text(encoding="utf-8")
    assert fr.FOOT_LEFT in console[console.index("## 4. "):]
    assert "{area name} ({publisher})" in english
    glossary = (root / "docs" / "GLOSSARY.md").read_text(encoding="utf-8")
    assert len(fr.AREA) == 10
    for name, publisher in fr.AREA.values():
        assert publisher in glossary, publisher                               # the company name is the glossary's source term
        assert name == name.title() or name == "TEPCO"                          # never the upper-case code
    page = fr.render(ROWS, _with_terms(), CHECKED, "now")
    assert "Kansai (関西電力送配電)" in page and "<td>KANSAI</td>" not in page  # cjk-ok: source-term
    assert page.count(fr.CONSENT_CELL) >= 1 and fr.CONSENT_NOTE in page and f"<th>{fr.HEAD_CONSENT}</th>" in page
    assert "input_coverage" not in page and fr.FOOT_LEFT in page


def test_the_left_columns_wording_is_the_copy_files_wording():
    """docs/product/copy/freshness.md, section data-platform-0.1.4: the heading, the unreadable note and the unreadable cell are placed as given."""
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[2] / "docs" / "product" / "copy" / "freshness.md").read_text(encoding="utf-8")
    section = text[text.index("## data-platform-0.1.4"):text.index("JA UI copy", text.index("## data-platform-0.1.4"))]
    for const in (fr.HEAD_LOADED, fr.NOTE_UNREAD, fr.CELL_UNREAD):
        assert const in section, const


def _line(page):
    import re
    found = re.findall(r'<p class="sub" data-pgdt-checked>(.*?)</p>', page)
    assert len(found) == 1, found                                  # exactly once
    return found[0]


def test_the_right_columns_as_of_line_is_the_files_date_once_and_under_the_sub_paragraph():
    one_date = {u: {k: v for k, v in d.items() if k != "checked"} for u, d in PUB.items()}     # no utility with its own date (the range: the next test)
    page = fr.render(ROWS, one_date, CHECKED, "now")
    assert _line(page) == fr.LINE_CHECKED.format(checked=str(CHECKED)) == f"Right column checked by hand on {CHECKED}."
    assert page.index("Fiscal years run April to March.") < page.index("data-pgdt-checked") < page.index("<table>")


def test_the_as_of_line_says_between_when_two_utilities_carry_different_dates_and_never_only_the_newest():
    pub = {u: dict(d) for u, d in PUB.items()}
    pub["TOHOKU"]["checked"] = "2026-10-21"
    pub["KYUSHU"]["checked"] = "2026-10-19"
    line = _line(fr.render(ROWS, pub, CHECKED, "now"))
    assert line == "Right column checked by hand between 2026-10-19 and 2026-10-21." == fr.LINE_CHECKED_RANGE.format(oldest="2026-10-19", newest="2026-10-21")
    assert "on 2026-10-21" not in line
    page = fr.render(ROWS, pub, CHECKED, "now")                        # the cells and the Sources table show each utility's own date
    tohoku = page[page.index("<td>Tohoku (東北電力ネットワーク)</td><td>FY2025"):].split("</tr>")[0]  # cjk-ok: source-term
    assert "checked 2026-10-21" in tohoku
    assert "2026-10-19; lists up to FY2024" in page
    same = {u: dict(d, checked=str(CHECKED)) for u, d in PUB.items()}      # a per-utility date equal to the file's is one date, not a range
    assert _line(fr.render(ROWS, same, CHECKED, "now")) == fr.LINE_CHECKED.format(checked=str(CHECKED))


def test_a_missing_or_malformed_checked_date_stops_the_build_instead_of_printing_a_line_without_one(tmp_path):
    import pytest
    for bad in (None, "", "yesterday", "2026-10-20T09:00:00", "20261020", "2026-13-40", 20261020):
        with pytest.raises(ValueError):
            fr.render(ROWS, PUB, bad, "now")
    pub = {u: dict(d) for u, d in PUB.items()}
    pub["TEPCO"]["checked"] = "soon"
    with pytest.raises(ValueError):
        fr.render(ROWS, pub, CHECKED, "now")
    # the loader refuses a catalogue record without its date, and one with a bad per-utility date
    f = tmp_path / "p.yaml"
    f.write_text("utilities:\n  TEPCO: {page: 'https://x/'}\n", encoding="utf-8")
    for checked, tepco in ((None, {"fiscal_year": 2024}), ("2026-10-20", {"fiscal_year": 2024, "checked": "later"})):
        with pytest.raises(ValueError, match="checked"):
            fr.load_published(f, catalogue=_catalogue(tmp_path, {"TEPCO": tepco}, checked))


def test_the_year_and_its_date_are_read_from_the_catalogue_and_a_typed_copy_or_a_missing_year_is_refused(tmp_path):
    """Decision 0049: the year each utility's page lists is a fact of the catalogue, held once in dbt/models/sources.yml, and the page reads it there."""
    catalogue = yaml.safe_load(fr.CATALOGUE.read_text(encoding="utf-8"))
    [flow] = [t for s in catalogue["sources"] if s["name"] == "public_data" for t in s["tables"] if t["name"] == "flow_estimation_input"]
    record = flow["config"]["meta"]["published_through"]
    assert record["checked"] == str(CHECKED)
    assert {u: i["published_through"] for u, i in SHIPPED.items()} == {u: v["fiscal_year"] for u, v in record["utilities"].items()}
    typed = [line for line in fr.PUBLISHED.read_text(encoding="utf-8").splitlines() if not line.startswith("#")]
    assert not any("published_through" in line or "checked" in line for line in typed)          # the published file carries neither
    one = _catalogue(tmp_path, {"TEPCO": {"fiscal_year": 2024}})
    f = tmp_path / "p.yaml"
    for text in ("checked: 2026-10-20\nutilities:\n  TEPCO: {page: 'https://x/'}\n",                 # a typed date, for the file
                 "utilities:\n  TEPCO: {published_through: 2024, page: 'https://x/'}\n",                # a typed year
                 "utilities:\n  TEPCO: {checked: '2026-10-20', page: 'https://x/'}\n"):                  # a typed date, for one utility
        f.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError, match="is typed in p.yaml; it lives in dbt/models/sources.yml"):
            fr.load_published(f, catalogue=one)
    f.write_text("utilities:\n  TEPCO: {page: 'https://x/'}\n  KYUSHU: {page: 'https://y/'}\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"differ: \['KYUSHU'\]"):                                        # a utility with no year on record
        fr.load_published(f, catalogue=one)
    for bad in ({"TEPCO": {}}, {"TEPCO": {"fiscal_year": "2024"}}, {"TEPCO": {"fiscal_year": True}}, {"TEPCO": 2024},
                {"TEPCO": {"fiscal_year": 2024, "page": "x"}}, {}):
        with pytest.raises(ValueError, match="flow_estimation_input"):
            fr.load_published(f, catalogue=_catalogue(tmp_path, bad))
    f.write_text("utilities:\n  TEPCO: {page: 'https://x/'}\n", encoding="utf-8")
    checked, got = fr.load_published(f, catalogue=_catalogue(tmp_path, {"TEPCO": {"fiscal_year": 2025, "checked": "2026-11-02"}}))
    assert checked == "2026-10-20" and got["TEPCO"]["published_through"] == 2025 and got["TEPCO"]["checked"] == "2026-11-02"


def test_the_as_of_lines_wording_is_the_copy_files_wording():
    """docs/product/copy/freshness.md, section data-platform-0.1.5: both forms are placed as given."""
    text = (ROOT / "docs" / "product" / "copy" / "freshness.md").read_text(encoding="utf-8")
    section = text[text.index("## data-platform-0.1.5"):]
    section = section.split("\n## ", 1)[0]          # the section itself, to the next heading: its rows may sit after a JA fence
    assert f"| {fr.LINE_CHECKED} |" in section and f"| {fr.LINE_CHECKED_RANGE} |" in section


def test_the_one_statement_is_a_select_of_the_view_in_the_agreed_column_order():
    assert fr.SELECT == ("SELECT utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at "
                         "FROM public_data.input_coverage ORDER BY utility, fiscal_year")
    assert fr.SELECT.upper().startswith("SELECT ") and ";" not in fr.SELECT and all(ord(c) < 128 for c in fr.SELECT)


def test_main_with_rows_exits_0_and_without_the_view_writes_the_page_but_exits_2(tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps(ROWS), encoding="utf-8")
    out = tmp_path / "demo" / "freshness.html"
    assert fr.main(["--out", str(out), "--rows-json", str(rows)]) == 0
    assert "8,760,000 rows" in out.read_text(encoding="utf-8")
    assert fr.main(["--out", str(out)], fetch=lambda: (None, "view absent")) == 2
    text = out.read_text(encoding="utf-8")
    assert fr.CELL_UNREAD in text and "view absent" in text and "8,760,000" not in text
    assert not (tmp_path / "demo" / "freshness.html.tmp").exists()


def test_an_empty_result_or_a_wrong_shaped_row_is_not_a_measurement(tmp_path):
    """The Reviewer's must-fix on Zetrach-Solution/power-grid-dt-history#219: [] used to print "measured column filled" and exit 0, and a row of the wrong
    length used to be dropped silently; a column change in the view would then show an empty platform as green."""
    assert "no rows" in fr.check_rows([])
    assert "6 columns, expected 7" in fr.check_rows([("TEPCO", 2024, 1, 1, "a", "b")])
    assert "8 columns" in fr.check_rows([("TEPCO", 2024, 1, 1, "a", "b", None, "extra")])
    assert "lacks the column(s) loaded_at" in fr.check_rows([{c: 1 for c in fr.COLUMNS if c != "loaded_at"}])
    assert "not a row" in fr.check_rows(["TEPCO"])
    assert fr.check_rows(ROWS) is None and fr.check_rows([("TEPCO", 2024, 1, 1, "a", "b", None)]) is None
    out = tmp_path / "f.html"
    assert fr.main(["--out", str(out)], fetch=lambda: (None, fr.check_rows([]))) == 2
    assert fr.NOTE_UNREAD in out.read_text(encoding="utf-8")
    empty = tmp_path / "rows.json"
    empty.write_text("[]", encoding="utf-8")
    assert fr.main(["--out", str(out), "--rows-json", str(empty)]) == 2
    text = out.read_text(encoding="utf-8")
    assert "returned no rows" in text and "nothing loaded" not in text
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([["TEPCO", 2024]]), encoding="utf-8")
    assert fr.main(["--out", str(out), "--rows-json", str(bad)]) == 2


def test_fetch_rows_turns_a_short_row_and_an_empty_result_into_a_problem(monkeypatch):
    import sys
    import types
    for result, expect in (([], "no rows"), ([("TEPCO", 2024)], "2 columns"), (RuntimeError("no such relation"), "could not be read")):
        def rows(sql, _r=result):
            if isinstance(_r, Exception):
                raise _r
            return _r
        stub = types.ModuleType("dt.db")
        stub.rows = rows
        pkg = types.ModuleType("dt")
        pkg.db = stub
        monkeypatch.setitem(sys.modules, "dt", pkg)
        monkeypatch.setitem(sys.modules, "dt.db", stub)
        got, why = fr.fetch_rows()
        assert got is None and expect in why


# ---- the hold trigger from the client hearing (2026-10-16): a year that is only partly loaded must not read as "loaded" ----------
FY25_ONE_HOUR = {"utility": "KANSAI", "fiscal_year": 2025, "n_rows": 3, "n_devices": 3,
                 "min_ts": "2025-04-01T00:00:00", "max_ts": "2025-04-01T00:00:00", "loaded_at": "2026-10-01T10:00:00+09:00"}


def _cell(page, utility, fy):
    return page[page.index(f"<td>{fr._utility(utility)}</td><td>FY{fy}"):].split("</tr>")[0]


def test_a_year_with_a_single_hour_is_labelled_partial_with_its_period_and_the_incompleteness():
    page = fr.render(ROWS + [FY25_ONE_HOUR], PUB, CHECKED, "now")
    cell = _cell(page, "KANSAI", 2025)
    assert "Partial" in cell and "the year is incomplete" in cell and "One hour only" in cell
    assert "2025-04-01 00:00 → 2026-03-31 23:00" in cell                      # the fiscal year it should have covered
    assert "3 rows" in cell                                                   # the numbers stay, beside the label
    assert "Partial" not in _cell(page, "TEPCO", 2024)                        # a whole year is not flagged
    assert "are within a day of both ends of the year; gaps inside are not checked" in _cell(page, "TEPCO", 2024)


def test_coverage_is_judged_from_the_two_edges_of_the_fiscal_year():
    full = {"min_ts": "2024-04-01 00:00:00+09", "max_ts": "2025-03-31 23:00:00+09"}
    assert fr.coverage(full, 2024) == "full"
    assert fr.coverage({"min_ts": "2024-04-01", "max_ts": "2024-09-30"}, 2024) == "partial"           # the first half only
    assert fr.coverage({"min_ts": "2024-04-20", "max_ts": "2025-03-31"}, 2024) == "partial"           # starts late
    assert fr.coverage({"min_ts": "2024-04-01", "max_ts": "2025-03-10"}, 2024) == "partial"           # stops early
    assert fr.coverage({"min_ts": "2024-04-01T00:00:00", "max_ts": "2025-03-31T01:00:00"}, 2024) == "full"   # within a day of the edge
    assert fr.coverage({"min_ts": "2024-04-01", "max_ts": "2025-03-31"}, 2025) == "partial"           # the wrong fiscal year
    assert fr.coverage({"min_ts": None, "max_ts": None}, 2024) == "unknown"
    assert fr.coverage({"min_ts": "yesterday", "max_ts": "2025-03-31"}, 2024) == "unknown"


def test_a_period_that_cannot_be_read_is_not_called_a_full_year():
    row = dict(FY25_ONE_HOUR, min_ts=None, max_ts=None)
    cell = _cell(fr.render([row], PUB, CHECKED, "now"), "KANSAI", 2025)
    assert "do not read this as a full year" in cell and "reach both ends" not in cell


def test_a_partial_year_in_the_main_page_flows_through_the_command(tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps(ROWS + [FY25_ONE_HOUR]), encoding="utf-8")
    out = tmp_path / "f.html"
    assert fr.main(["--out", str(out), "--rows-json", str(rows)]) == 0
    assert "One hour only" in out.read_text(encoding="utf-8")


def test_each_source_shows_its_url_its_as_of_and_its_licence_or_says_it_is_unrecorded():
    page = fr.render(ROWS, PUB, CHECKED, "now")
    sources = page[page.index("<h2>Sources</h2>"):]
    assert sources.count("<tr>") == 1 + 10
    kansai = sources[sources.index("<td>Kansai ("):].split("</tr>")[0]
    assert PUB["KANSAI"]["page"] in kansai and 'rel="noopener noreferrer"' in kansai
    assert f"{CHECKED}; lists up to FY2025" in kansai
    assert "licence not yet recorded" in kansai                               # nothing is recorded in the file today: said, not guessed
    assert sources.count("licence not yet recorded") == 10
    pub = {**PUB, "KANSAI": {**PUB["KANSAI"], "licence": "CC BY 4.0 <b>x</b>"}}
    sources = fr.render(ROWS, pub, CHECKED, "now")
    assert "CC BY 4.0 &lt;b&gt;x&lt;/b&gt;" in sources and "<b>x</b>" not in sources     # a recorded licence is shown, escaped
    assert sources.count("licence not yet recorded") == 9


def test_a_source_that_is_not_https_is_text_and_a_utility_without_a_record_says_so():
    page = fr.render([], {"X": {"published_through": 2024, "page": "javascript:alert(1)"}}, CHECKED, "now")
    sources = page[page.index("<h2>Sources</h2>"):]
    assert "<a " not in sources and "javascript:alert(1)" in sources
    page = fr.render([("Y", 2024, 1, 1, "2024-04-01", "2025-03-31", None)], {}, CHECKED, "now")
    assert "not on record" in page[page.index("<h2>Sources</h2>"):]


# ---- the licence column as the Lead ruled it (2026-10-16): stated as fact, permits nothing ---------------------------------------------
def _with_terms(**extra):
    return {**PUB, "KANSAI": {**PUB["KANSAI"], "terms": "https://example.jp/terms", "terms_read": "2026-10-16", **extra}}


def test_a_utility_with_terms_states_the_ruled_licence_sentence_the_link_and_the_read_date():
    page = fr.render(ROWS, _with_terms(), CHECKED, "now")
    kansai = page[page.index("<h2>Sources</h2>"):]
    kansai = kansai[kansai.index("<td>Kansai ("):].split("</tr>")[0]
    assert "Licence: none stated; all rights reserved; reuse beyond private use needs the utility&#x27;s consent" in kansai
    assert 'href="https://example.jp/terms"' in kansai and "read 2026-10-16" in kansai
    assert "licence not yet recorded" not in kansai
    assert page.count("licence not yet recorded") == 9                       # the others still say so: nothing is filled in


def test_a_specific_condition_is_shown_escaped_and_a_recorded_licence_still_wins():
    page = fr.render(ROWS, _with_terms(condition="written <b>consent</b> required"), CHECKED, "now")
    assert "written &lt;b&gt;consent&lt;/b&gt; required" in page and "<b>consent</b>" not in page
    page = fr.render(ROWS, _with_terms(licence="CC BY 4.0"), CHECKED, "now")
    sources = page[page.index("<h2>Sources</h2>"):]
    kansai = sources[sources.index("<td>Kansai ("):].split("</tr>")[0]
    assert "CC BY 4.0" in kansai and "none stated" not in kansai


def test_terms_that_are_not_https_are_text_not_a_link():
    page = fr.render(ROWS, _with_terms(terms="javascript:alert(1)"), CHECKED, "now")
    kansai = page[page.index("<h2>Sources</h2>"):]
    kansai = kansai[kansai.index("<td>Kansai ("):].split("</tr>")[0]
    assert "<a href=\"javascript" not in kansai and "javascript:alert(1)" in kansai


def test_the_shipped_file_carries_the_four_ruled_conditions_and_all_ten_terms_urls(tmp_path):
    checked, published = fr.load_published()
    assert all(str(v.get("terms", "")).startswith("https://") and v.get("terms_read") == "2026-10-16" for v in published.values())
    # the terms address is written once, in data/flow_sources.yaml's collection block, and the loader takes it from there
    collection = yaml.safe_load(fr.FLOW_SOURCES.read_text(encoding="utf-8"))["collection"]
    assert {u: v["terms"] for u, v in published.items()} == {u: collection[u]["terms"] for u in published}
    assert "terms:" not in "\n".join(line for line in fr.PUBLISHED.read_text(encoding="utf-8").splitlines() if not line.startswith("#"))
    one = _catalogue(tmp_path, {"TEPCO": {"fiscal_year": 2024}})
    f = tmp_path / "p.yaml"                                                                      # a typed copy is refused, not merged
    f.write_text("utilities:\n  TEPCO: {page: 'https://x/', terms: 'https://x/terms'}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="collection.TEPCO.terms"):
        fr.load_published(f, catalogue=one)
    f.write_text("utilities:\n  TEPCO: {page: 'https://x/', terms_read: '2026-10-16'}\n", encoding="utf-8")
    d = tmp_path / "flow_sources.yaml"                                                           # a read date with no address is refused, not shown blank
    d.write_text("collection:\n  TEPCO: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no collection.TEPCO.terms"):
        fr.load_published(f, declared=d, catalogue=one)
    cond ={u: v["condition"] for u, v in published.items() if v.get("condition")}
    assert cond == {"TEPCO": "prior written consent required",
                    "KANSAI": "licence obtained beforehand; the utility's copyright notice must be shown unchanged",
                    "CHUBU": "derived works named as needing permission",
                    "KYUSHU": "mechanical collection requires prior approval"}


# ---- data-platform-0.2.0, item 4: the order FY2025 flow is loaded in --------------------------------------------------------
def _copy_row(label):
    sys.path.insert(0, str(ROOT))
    from dt.publish import product_text
    return product_text.load(ROOT / "docs" / "product" / "copy" / "freshness.md").en[label]


def test_the_fy2025_order_line_is_the_copy_rows_wording():
    assert fr.LINE_FY2025_ORDER == _copy_row("FY2025 load order")


def test_the_fy2025_order_line_sits_once_between_the_table_and_the_sources_table_whatever_the_rows():
    for rows in (ROWS, None, []):
        page = fr.render(rows, PUB, CHECKED, "now", problem="x" if rows is None else None)
        assert page.count(fr.LINE_FY2025_ORDER) == 1 and page.count("data-pgdt-fy2025-order") == 1
        assert page.index("</table></div>") < page.index("data-pgdt-fy2025-order") < page.index("<h2>Sources</h2>")


def test_the_fy2025_order_line_states_a_rule_with_no_date_and_no_count():
    line = fr.LINE_FY2025_ORDER
    assert "No date is set." in line and "shows where it is loaded" in line
    import re
    assert re.findall(r"[0-9]+", line) == ["2025"]                  # the fiscal year, nothing else: no date, no count


# ---- the fiscal years loaded per utility (#252): derived from the rows the page counts, never typed ----------------------------------------------

def _row(u, fy, lo, hi):
    return {"utility": u, "fiscal_year": fy, "n_rows": 10, "n_devices": 1, "min_ts": lo, "max_ts": hi, "loaded_at": "2026-10-01 00:00:00"}


YEARS_ROWS = [_row("TEPCO", 2024, "2024-04-01 00:00:00", "2025-03-31 23:00:00"),
              _row("TOHOKU", 2024, "2024-04-01 00:00:00", "2025-03-31 23:00:00"),
              _row("TOHOKU", 2025, "2025-04-01 00:00:00", "2025-04-01 00:00:00"),
              _row("KYUSHU", 2024, None, None)]


def test_loaded_years_say_which_years_and_how_much_of_each_and_why_when_none():
    got = fr.loaded_years(YEARS_ROWS, ["TEPCO", "TOHOKU", "KYUSHU", "OKINAWA"])
    assert got["TEPCO"] == f"FY2024, {fr.COVERAGE_WORDS['full']}"
    assert got["TOHOKU"] == f"FY2024, {fr.COVERAGE_WORDS['full']}; FY2025, {fr.COVERAGE_WORDS['partial']}"
    assert got["KYUSHU"] == f"FY2024, {fr.COVERAGE_WORDS['unknown']}"
    assert got["OKINAWA"] == fr.NOT_LOADED and fr.NOT_LOADED     # nothing loaded is stated, not left blank


def test_the_years_file_is_written_from_the_rows_with_the_page_it_was_written_with(tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps(YEARS_ROWS), encoding="utf-8")
    out, page = tmp_path / "years.yaml", tmp_path / "freshness.html"
    assert fr.main(["--rows-json", str(rows), "--out", str(page), "--years-out", str(out)]) == 0
    doc = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert doc["page_sha256"] == hashlib.sha256(page.read_bytes()).hexdigest()             # the link between the two files is the page's content
    assert doc["view"] == fr.VIEW and set(doc["utilities"]) >= {"TEPCO", "TOHOKU"} and doc["recorded"]
    assert doc["utilities"]["TOHOKU"] == f"FY2024, {fr.COVERAGE_WORDS['full']}; FY2025, {fr.COVERAGE_WORDS['partial']}"
    assert doc["not_loaded"] == fr.NOT_LOADED                                                     # the statement the catalogue compares against, written with the file
    assert "Do not edit by hand" in out.read_text(encoding="utf-8")


def test_nothing_is_written_to_the_years_file_when_the_rows_cannot_be_read(tmp_path):
    out = tmp_path / "years.yaml"
    assert fr.main(["--years-out", str(out)], fetch=lambda: (None, "the view is absent")) == 2
    assert not out.exists()                                                                     # a failed read leaves the last good record in place


def test_a_years_file_without_a_page_to_record_is_refused(tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps(YEARS_ROWS), encoding="utf-8")
    with pytest.raises(SystemExit):
        fr.main(["--rows-json", str(rows), "--years-out", str(tmp_path / "years.yaml")])        # no --out: nothing to record the hash of
    assert not (tmp_path / "years.yaml").exists()


def test_the_freshness_module_names_no_years_file_inside_the_repository():
    assert "flow_loaded_years" not in (ROOT / "orchestration" / "freshness.py").read_text(encoding="utf-8")      # it is written next to the built page, outside the tree
