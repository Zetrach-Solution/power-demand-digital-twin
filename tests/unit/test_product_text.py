"""The one reader of the copy files (issue 782): the shape it accepts, what it refuses, and that every real copy file reads through it."""

import json
import pathlib

import pytest

from dt.publish import product_text
from tests.unit.product_text_fixture import copy_text

REPO = pathlib.Path(__file__).resolve().parents[2]
COPY_DIR = REPO / "docs" / "product" / "copy"
NL = chr(10)


def test_it_reads_the_english_table_and_the_japanese_fence_keyed_by_the_row_name():
    c = product_text.parse(copy_text({"A": "one", "B, with: punctuation (`b`)": "two {kn:x.y}"}, {"A": "ichi", "B, with: punctuation (`b`)": "ni {kn:x.y}"}))
    assert c.en == {"A": "one", "B, with: punctuation (`b`)": "two {kn:x.y}"}                  # a key may hold commas, colons and backticks
    assert c.ja == {"A": "ichi", "B, with: punctuation (`b`)": "ni {kn:x.y}"}
    assert c.en_only == [] and c.ja_only == []
    assert c.nested() == {"en": c.en, "ja": c.ja}


def test_tables_with_another_header_and_fences_not_marked_as_japanese_copy_are_skipped():
    text = NL.join(["| Where | Line |", "|---|---|", "| x | y |", "", "| Key | EN |", "|---|---|", "| K | v |", "",
                    "```text", "| not | copy |", "```", "", "JA UI copy (the same items):", "", "```text", "| K | w |", "```", ""])
    c = product_text.parse(text)
    assert c.en == {"K": "v"} and c.ja == {"K": "w"}


def test_several_sections_add_up_and_a_key_in_one_language_only_is_listed_not_refused():
    text = copy_text({"A": "a"}, {"A": "a-ja", "Only JA": "x"}) + NL + copy_text({"B": "b", "Only EN": "y"}, {"B": "b-ja"})
    c = product_text.parse(text)
    assert list(c.en) == ["A", "B", "Only EN"] and list(c.ja) == ["A", "Only JA", "B"]
    assert c.en_only == ["Only EN"] and c.ja_only == ["Only JA"]


def test_a_duplicate_key_stops_the_read_in_either_language_and_names_the_line():
    with pytest.raises(SystemExit, match="English key 'A' is in the file twice"):
        product_text.parse(copy_text([("A", "x"), ("A", "y")], [("A", "z")]))
    with pytest.raises(SystemExit, match="Japanese key 'A' is in the file twice"):
        product_text.parse(copy_text([("A", "x")], [("A", "z"), ("A", "w")]))
    with pytest.raises(SystemExit, match="twice"):
        product_text.parse(copy_text({"A": "x"}, {"A": "z"}) + NL + copy_text({"A": "x2"}, {"B": "z"}))       # across sections too


def test_a_row_with_a_pipe_inside_a_cell_or_an_unclosed_fence_stops_the_read():
    with pytest.raises(SystemExit, match="no pipe inside a cell"):
        product_text.parse(copy_text({"A": "x | y"}, {"A": "z"}))
    with pytest.raises(SystemExit, match="no pipe inside a cell"):
        product_text.parse(copy_text({"A": "x"}, {"A": "z | w"}))
    with pytest.raises(SystemExit, match="never closed"):
        product_text.parse("JA UI copy:" + NL + NL + "```text" + NL + "| A | z |" + NL)


def test_crlf_and_the_separator_row_are_handled():
    text = copy_text({"A": "x"}, {"A": "z"}).replace(NL, chr(13) + NL)
    assert product_text.parse(text).en == {"A": "x"}


def test_need_names_every_missing_row_and_language():
    c = product_text.parse(copy_text({"A": "x", "B": "y"}, {"A": "z"}), "t.md")
    c.need(["A"])
    with pytest.raises(SystemExit, match=r"lacks .*B \(ja\)"):
        c.need(["A", "B"])
    with pytest.raises(SystemExit, match=r"C \(en\).*C \(ja\)"):
        c.need(["C"])


# ---- the real files

# Rows that exist in one language only, by file, as the product manager listed them (PGDT_state/pm/copy_shape_782_plan.md). A new one-language row fails here until it is listed.
# grid-web (five) and headroom (two): singular forms (keys ending _one: "Ranking, left out_one", "Map note, not drawn_one", "Map note, not drawn, all_one", "Mark, flow exceeds capacity_one"), added to main after the plan. English has a singular
# and a plural; Japanese has one form, so these rows have no Japanese row by design.
# workbench (one) and headroom (two): the laptop frame's "Profile, bar, below zero_one", "Strip, bar, with a value_one" and "Inspector, head, with a value_one" (2026-11-19, Zetrach-Solution/power-grid-dt-history#1589).
# headroom (one): "Card, nearby, no value, of total_one", the singular of the count line with its denominator (2026-11-21, Zetrach-Solution/power-grid-dt-history#1682 follow-up).
# shell (one): "Map, place names note", shown in the English interface only, because the map's place names are Japanese in both (2026-11-11, Zetrach-Solution/power-grid-dt-history#1307).
# workbench-controls (six): the export panel's singular forms ("Export, scope, list_one", "Export, count_one", "Export, count, series fewer_one"), 2026-11-11, the grid's order count ("Grid, order, headroom, count_one", "Grid, order, headroom, count, all_one"), 2026-11-19, and the time dock's "Time dock, substations_one", 2026-11-24 (#349).
# data-platform: its key lines are English only (the catalogue is), one per catalogue table; public_data.fit_area_pv's came with dbt's grant (#1548), public_data.jepx_spot's with its read (#2082).
EN_ONLY = {"data-platform": 27, "grid-web": 5, "headroom": 12, "shell": 1, "workbench": 7, "workbench-controls": 6}
JA_ONLY = {"freshness": 1, "shell": 7}


def test_every_real_copy_file_reads_and_only_the_listed_files_have_rows_in_one_language():
    found = product_text.all_copy(COPY_DIR)
    assert "register-sources" not in found and {"register", "shell", "hourly-lead-view", "station-card", "grid-page", "area-lines", "development-preview"} <= set(found)
    for stem, c in found.items():
        assert c.en, stem
        assert len(c.en_only) == EN_ONLY.get(stem, 0), (stem, c.en_only[:3])
        assert len(c.ja_only) == JA_ONLY.get(stem, 0), (stem, c.ja_only[:3])


def test_the_api_shape_is_the_nested_json_with_the_raw_rows_and_survives_a_round_trip():
    nested = product_text.nested_all(COPY_DIR)
    assert nested["shell"]["en"]["Headline"].count("{kn:") == 1                                  # placeholders are left unresolved
    again = json.loads(json.dumps(nested, ensure_ascii=False))
    assert again == nested and all(set(v) == {"en", "ja"} for v in nested.values())


# ---- what looks like copy but is not exact stops the read (the Validator's review of Zetrach-Solution/power-grid-dt-history#798: nothing may be skipped silently)

GOOD_EN = NL.join(["| Key | EN |", "|---|---|", "| A | x |", ""])
GOOD_JA = NL.join(["JA UI copy:", "", "```text", "| A | y |", "```", ""])


@pytest.mark.parametrize(
    "text, why",
    [
        (GOOD_EN.replace("| Key | EN |", "| Key | Text |") + GOOD_JA, "not exactly"),                         # a header typo
        (GOOD_EN.replace("| Key | EN |", "| Key | EN | Note |").replace("|---|---|", "|---|---|---|") + GOOD_JA, "not exactly"),   # an extra column
        (GOOD_EN.replace("| Key | EN |", "| key | en |") + GOOD_JA, "not exactly"),                            # another case
        (GOOD_EN.replace("| Key | EN |", "| Item | EN |") + GOOD_JA, "not exactly"),                          # the old header
        (GOOD_EN + GOOD_JA.replace("JA UI copy", "ja ui copy"), "must begin the line"),
        (GOOD_EN + GOOD_JA.replace("JA UI copy:", "  JA UI copy:"), "must begin the line"),
        (GOOD_EN + GOOD_JA.replace("JA UI copy:", "JA UI copy (the same items, composed in" + NL + "Japanese):"), "must be followed"),    # the marker wraps onto a second line
        (GOOD_EN + GOOD_JA.replace("```text", "```md"), "must be followed"),                                  # not a text fence
        (GOOD_EN + GOOD_JA.replace("| A | y |", "A: y"), "Japanese row"),                                      # the old row shape inside the fence
        (GOOD_EN + GOOD_JA.replace("| A | y |", "  | A | y |"), "Japanese row"),                              # an indented row inside the fence
        (GOOD_EN + "  | B | z |" + NL + GOOD_JA, "indented row"),                                            # an indented row after an English table
        (GOOD_EN.replace("| A | x |", "| A | x |" + NL + NL + "| B | z |") + GOOD_JA, "outside any table"),   # a blank line inside a table orphans the rows after it
        (GOOD_EN + "| B | z | w |" + NL + GOOD_JA, "no pipe inside a cell"),                              # a pipe inside a cell
    ],
)
def test_what_looks_like_copy_but_is_not_exact_stops_the_read(text, why):
    with pytest.raises(SystemExit, match=why):
        product_text.parse(text)


def test_a_key_at_the_limit_is_read_and_every_longer_key_stops_the_read_named_in_one_stop():
    at = "k" * product_text.KEY_MAX
    assert product_text.KEY_MAX == 80
    c = product_text.parse(copy_text({at: "x"}, {at: "y"}))
    assert c.en == {at: "x"} and c.ja == {at: "y"}
    over_en, over_ja = "e" * (product_text.KEY_MAX + 1), "j" * (product_text.KEY_MAX + 5)
    with pytest.raises(SystemExit, match="at most 80 characters") as stop:
        product_text.parse(copy_text({"A": "x", over_en: "x"}, {"A": "y", over_ja: "y"}), "t.md")
    msg = str(stop.value)
    assert msg.count(" characters)") == 2 and f"t.md, line 6: the English key {over_en!r} (81 characters)" in msg and f"the Japanese key {over_ja!r} (85 characters)" in msg


def test_data_tables_and_fences_of_other_languages_are_skipped_whole_not_mistaken_for_copy():
    text = NL.join(["| Where | Line |", "|---|---|", "| x | y |", "| z | w |", "", "```bash", "| not | a table |", "echo hi", "```", ""]) + GOOD_EN + GOOD_JA
    c = product_text.parse(text)
    assert c.en == {"A": "x"} and c.ja == {"A": "y"}


# The row counts of every real file, pinned: a row the reader drops would change a count (and a silent drop is what this reader exists to prevent).
REAL_COUNTS = {"account": (13, 13), "claims": (2, 2), "grid-web": (29, 24), "headroom": (420, 408), "workbench": (414, 407), "workbench-controls": (202, 196), "area-lines": (10, 10), "data-platform": (28, 1), "development-preview": (2, 2), "freshness": (19, 20), "grid-page": (15, 15), "hourly-lead-view": (61, 61),
               "register": (52, 52), "shell": (63, 69), "station-card": (26, 26)}


def test_the_row_counts_of_the_real_files_are_pinned():
    found = product_text.all_copy(COPY_DIR)
    for stem, want in REAL_COUNTS.items():
        assert (len(found[stem].en), len(found[stem].ja)) == want, stem
