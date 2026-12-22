"""The register's municipality column and sources table: the largest-overlap rule, the file reader's stops and the sources parser."""
import json
import pathlib
import re

import pytest

from dt.publish import register_municipality as rm
from dt.publish import register_sources as rs

# ---- the rule -------------------------------------------------------------------------------------------------------------------------

def test_the_largest_overlap_wins_and_a_tie_goes_to_the_lower_code_whatever_order_the_rows_arrive_in():
    rows = [("TEPCO", "a", "13102", "Chuo", "500"), ("TEPCO", "a", "13101", "Chiyoda", "900"),
            ("TEPCO", "b", "13104", "Shinjuku", "700"), ("TEPCO", "b", "13103", "Minato", "700"),
            ("KANSAI", "c", "27100", "Osaka", "5")]
    want = {"TEPCO/a": {"code": "13101", "name": "Chiyoda"}, "TEPCO/b": {"code": "13103", "name": "Minato"}, "KANSAI/c": {"code": "27100", "name": "Osaka"}}
    assert rm.pick(rows) == want
    assert rm.pick(list(reversed(rows))) == want
    assert rm.pick(rows[2:] + rows[:2]) == want


def test_a_ten_digit_overlap_is_compared_as_a_number_not_as_text():
    rows = [("TEPCO", "a", "01101", "Small", "99"), ("TEPCO", "a", "01102", "Large", "1000")]
    assert rm.pick(rows)["TEPCO/a"]["name"] == "Large"          # as text "99" > "1000"


def test_the_query_is_read_only_goes_through_the_bridge_by_key_and_reads_no_estimate_or_validation_value():
    sql = rm.SQL.lower()
    assert "select" in sql and not re.search(r"\b(insert|update|delete|drop|alter|create|truncate)\b", sql)
    assert "validation.station_key_map" in sql and "k.kind = 'master'" in sql and "k.src_name = cs.station_id" in sql
    for forbidden in ("estimated_demand", "canonical.demand", "tier", "truth", "measured"):
        assert forbidden not in sql, forbidden
    assert "order by" in sql
    assert sql.count("validation.") == 1                                         # no validation table other than the bridge (not a bank, a scalar or a tier table)
    assert set(re.findall(r"\bk\.(\w+)", sql)) == {"kind", "utility", "src_name"}   # the bridge is read for its keys: no other column of it is named
    head = sql.split(" from ")[0]
    assert "k." not in head and "station_key" not in head                         # nothing from the bridge reaches the SELECT list


# ---- the reader -----------------------------------------------------------------------------------------------------------------------

def _file(tmp_path, stations):
    p = tmp_path / "m.json"
    p.write_text(json.dumps(rm.document(stations)), encoding="utf-8")
    return p


def test_the_reader_keeps_register_stations_only_and_stops_on_a_missing_empty_nameless_or_foreign_file(tmp_path):
    reg = {"TEPCO/t1", "KANSAI/k1"}
    p = _file(tmp_path, {"TEPCO/t1": {"code": "13101", "name": "Chiyoda"}, "TEPCO/not-in-register": {"code": "1", "name": "x"}})
    assert rm.load(p, reg) == {"TEPCO/t1": "Chiyoda"}
    with pytest.raises(SystemExit, match="is missing"):
        rm.load(tmp_path / "none.json", reg)
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot be read"):
        rm.load(tmp_path / "bad.json", reg)
    with pytest.raises(SystemExit, match="holds no stations"):
        rm.load(_file(tmp_path, {}), reg)
    with pytest.raises(SystemExit, match="no name for TEPCO/t1"):
        rm.load(_file(tmp_path, {"TEPCO/t1": {"code": "1", "name": " "}}), reg)
    with pytest.raises(SystemExit, match="another basis"):
        rm.load(_file(tmp_path, {"OTHER/x": {"code": "1", "name": "x"}}), reg)


# ---- the sources parser ---------------------------------------------------------------------------------------------------------------

NL = chr(10)


def _sources_text(drop=None, extra_ja=True):
    head = "| Source | Publisher | What it provides | Terms of use | Date read |\n|---|---|---|---|---|\n"
    util = "".join(f"| [Flow records](https://u/{k}) · [terms](https://u/{k}/t) | Pub {k} | Flow | Terms {k} | 2026-10-16 |\n" for k in rs.UTILITY_KEYS)
    other = "".join(f"| [{rs.MARKERS[k][1]}](https://o/{k.replace(" ", "_")}) · [terms](https://o/{k.replace(" ", "_")}/t) | Pub {k} | Gives {k} | Terms {k} | 2026-10-17 |\n" for k in rs.OTHER_KEYS)
    other = other.replace("[supply-and-demand](https://o/Curtailment) · [terms](https://o/Curtailment/t)", "Area supply-and-demand records")
    ja = ["Utilities, What it provides: 潮流"]  # cjk-ok: ja-ui
    for k in rs.UTILITY_KEYS:
        ja += [f"{k}, Source: [潮流実績]・[規約]", f"{k}, Publisher: 公表元{k}", f"{k}, Terms: 条件{k}"]  # cjk-ok: ja-ui
    for k in rs.OTHER_KEYS:
        src = "曲線記録" if k == "Curtailment" else f"[{k}の出典]・[規約]"  # cjk-ok: ja-ui
        ja += [f"{k}, Source: {src}", f"{k}, Publisher: 公表元{k}", f"{k}, What it provides: 内容{k}", f"{k}, Terms: 条件{k}"]  # cjk-ok: ja-ui
    if drop:
        ja = [x for x in ja if not x.startswith(drop)]
    return "# t\n\n" + head + util + "\n## g\n\n" + head + other + "\n```text\n" + "\n".join(ja) + "\n```\n"


def test_the_sources_parser_reads_every_row_with_links_in_both_languages_and_the_date_unchanged():
    got = rs.load_sources(_sources_text())
    assert len(got) == len(rs.UTILITY_KEYS) + len(rs.OTHER_KEYS)
    tepco = got[2]
    assert tepco["en"][0] == [["Flow records", "https://u/TEPCO"], [" · ", None], ["terms", "https://u/TEPCO/t"]]
    assert tepco["ja"][0] == [["潮流実績", "https://u/TEPCO"], ["・", None], ["規約", "https://u/TEPCO/t"]]  # cjk-ok: ja-ui
    assert tepco["en"][4] == tepco["ja"][4] == [["2026-10-16", None]]
    assert tepco["ja"][2] == [["潮流", None]]                                   # the utilities share one line for what they provide; cjk-ok: ja-ui
    cur = got[len(rs.UTILITY_KEYS) + rs.OTHER_KEYS.index("Curtailment")]
    assert cur["en"][0] == [["Area supply-and-demand records", None]] and cur["ja"][0] == [["曲線記録", None]]      # a row with no link has none in either language; cjk-ok: ja-ui


def test_the_sources_parser_stops_on_a_missing_row_a_missing_japanese_cell_or_links_that_do_not_pair():
    with pytest.raises(SystemExit, match="Japanese cell 'Kansai, Source'"):
        rs.load_sources(_sources_text(drop="Kansai, Source"))
    with pytest.raises(SystemExit, match="Japanese cell 'Census, What it provides'"):
        rs.load_sources(_sources_text(drop="Census, What it provides"))
    text = _sources_text()
    with pytest.raises(SystemExit, match="rows where"):
        rs.load_sources(text.replace("| [openstreetmap](https://o/OSM) · [terms](https://o/OSM/t) | Pub OSM | Gives OSM | Terms OSM | 2026-10-17 |\n", ""))
    with pytest.raises(SystemExit, match="1 bracketed link"):
        rs.load_sources(text.replace("TEPCO, Source: [潮流実績]・[規約]", "TEPCO, Source: [潮流実績]"))  # cjk-ok: ja-ui
    with pytest.raises(SystemExit, match="two tables"):
        rs.load_sources("| Source | P | W | T | D |\n|---|---|---|---|---|\n")
    with pytest.raises(SystemExit, match="no Japanese text block"):
        rs.load_sources(text.split("```text")[0])


def test_a_swapped_or_reordered_row_stops_the_build_instead_of_pairing_the_wrong_japanese_terms():
    text = _sources_text()
    lines = text.splitlines()
    n03 = next(i for i, x in enumerate(lines) if "[n03](" in x)
    isj = next(i for i, x in enumerate(lines) if "[location reference](" in x)
    lines[n03], lines[isj] = lines[isj], lines[n03]                                  # two government rows swap: the counts still agree
    with pytest.raises(SystemExit, match="'N03' should hold 'n03'"):
        rs.load_sources(NL.join(lines))
    lines = text.splitlines()
    a, b = (next(i for i, x in enumerate(lines) if f"| Pub {k} |" in x) for k in ("Kansai", "Chugoku"))
    lines[a], lines[b] = lines[b], lines[a]                                          # two utilities swap
    with pytest.raises(SystemExit, match="swapped"):
        rs.load_sources(NL.join(lines))
    assert rs.load_sources(text)                                                      # the unswapped file still loads


def test_every_row_key_has_a_marker_and_the_real_copy_file_pairs_each_key_with_its_own_row():
    assert set(rs.MARKERS) == set(rs.UTILITY_KEYS) | set(rs.OTHER_KEYS)
    text = (pathlib.Path(rs.__file__).parents[2] / rs.SOURCES_FILE).read_text(encoding="utf-8")
    assert len(rs.load_sources(text)) == len(rs.UTILITY_KEYS) + len(rs.OTHER_KEYS)


def test_the_real_sources_copy_file_has_the_rows_the_page_expects_in_english():
    text = (pathlib.Path(rs.__file__).parents[2] / rs.SOURCES_FILE).read_text(encoding="utf-8")
    tables = rs._tables(text)
    assert [len(t) for t in tables] == [len(rs.UTILITY_KEYS), len(rs.OTHER_KEYS)]
    assert all(len(r) == 5 for t in tables for r in t)

