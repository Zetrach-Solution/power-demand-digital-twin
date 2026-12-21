"""parse_chubu_combined_xlsx: CHUBU's workbooks before FY2024, read from synthetic workbooks in each of their two sheet
layouts. parse_tohoku_csv: the Tohoku-layout csv, read from a synthetic file in code page 932.

dt/ingest/ingest_flow_measured_fy2024.py runs a database load at import, so the parser and what it calls are taken
out of its source text (never a hand-copied second version), as test_flow_chubu_scope.py does.

The publisher's header terms are written as escapes (the language rule). In English: LINE_NO "transmission line
No", TR_NO "substation No", MEASURED_AT "measuring end", KV "voltage (kV)", KV1/KV2 "primary/secondary voltage (kV)",
LINE_NAME "line name", DIRECTION "positive flow direction", SUB_NAME "substation name".
"""
import ast
import csv
import datetime
import io
import os
import pathlib
import re

import openpyxl
import pytest

SRC = pathlib.Path(__file__).resolve().parents[2] / "dt" / "ingest" / "ingest_flow_measured_fy2024.py"
_tree = ast.parse(SRC.read_text(encoding="utf-8"))
_keep = [n for n in _tree.body
         if (isinstance(n, ast.FunctionDef) and n.name in ("val", "parse_chubu_combined_xlsx", "header_row", "parse_tohoku_csv"))
         or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ("_num", "_CHUBU_NO", "_CHUBU_TR_NO")
                                                for t in n.targets))]
_ns = {"re": re, "os": os, "io": io, "csv": csv, "datetime": datetime, "openpyxl": openpyxl}
exec(compile(ast.Module(body=_keep, type_ignores=[]), str(SRC), "exec"), _ns)
parse = _ns["parse_chubu_combined_xlsx"]

LINE_NO = "\u9001\u96fb\u7ddaNo.\u2192"
TR_NO = "\u5909\u96fb\u6240No.\u2192"
MEASURED_AT = "\u6e2c\u5b9a\u7aef\u2192"
TILDE = "\uff5e"
END_A, END_B = "\u4e09\u91cd", "\u7a32\u6ca2"
D = datetime.datetime


def _combined(ws, header, ends, days, values):
    """The combined layout: six blank rows, the number header in column D (row 7), an optional measuring-end row,
    then per hour: date in column A on the day's first row, start time in B, a tilde in C, end time in D, values
    from E."""
    for _ in range(6):
        ws.append([None])
    ws.append([None, None, None] + header)
    if ends is not None:
        ws.append([None, None, None, MEASURED_AT] + ends)
    i = 0
    for day in days:
        for hr in range(24):
            ws.append([day if hr == 0 else None, datetime.time(hr), TILDE, datetime.time((hr + 1) % 24)] + values(i))
            i += 1


def _book(tmp_path, fill):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    fill(wb)
    fp = tmp_path / "rule_00.xlsx"
    wb.save(fp)
    return str(fp)


def test_a_combined_line_sheet_reads_the_measuring_end_as_the_direction_and_dates_each_hour_by_its_start(tmp_path):
    def fill(wb):
        _combined(wb.create_sheet("s275"), [LINE_NO, 10, 20], [END_A, END_B],
                  [D(2018, 4, 1), D(2018, 4, 2)], lambda i: [-i, "\u2212" if i == 5 else i * 0.5])
    out = parse(_book(tmp_path, fill), "chubu_combined_line")
    assert [(o[0], o[1], o[2], o[3], o[4], o[5], o[6], o[7]) for o in out] == [
        ("line", 4, "10", "", None, None, END_A, "s275#4"), ("line", 5, "20", "", None, None, END_B, "s275#5")]
    first, second = out[0][8], out[1][8]
    assert len(first) == 48
    assert first[0] == (D(2018, 4, 1, 0), 0.0)
    assert first[23] == (D(2018, 4, 1, 23), -23.0)            # the date is carried down the day's rows
    assert first[24] == (D(2018, 4, 2, 0), -24.0)             # and replaced on the next day's first row
    assert second[5] == (D(2018, 4, 1, 5), None)               # the publisher's minus sign alone is a missing value


def test_a_combined_transformer_sheet_has_no_measuring_end_row_and_every_sheet_with_a_number_header_is_read(tmp_path):
    def fill(wb):
        _combined(wb.create_sheet("t275"), [TR_NO, 1, 2], None, [D(2018, 4, 1)], lambda i: [i, 2 * i])
        _combined(wb.create_sheet("t154"), [TR_NO, 1013], None, [D(2018, 4, 1)], lambda i: [7])
        wb.create_sheet("notes").append(["not data"])
    out = parse(_book(tmp_path, fill), "chubu_combined_tr")
    assert [(o[0], o[2], o[6], o[7], len(o[8])) for o in out] == [
        ("transformer", "1", None, "t275#4", 24), ("transformer", "2", None, "t275#5", 24),
        ("transformer", "1013", None, "t154#4", 24)]
    assert out[1][8][3] == (D(2018, 4, 1, 3), 6.0)


def test_a_row_between_the_header_and_the_first_date_that_is_not_a_measuring_end_row_stops_the_parse(tmp_path):
    def fill(wb):
        ws = wb.create_sheet("t")
        _combined(ws, [TR_NO, 1], [END_A], [D(2018, 4, 1)], lambda i: [i])   # a transformer sheet has no such row
    with pytest.raises(ValueError, match="measuring-end"):
        parse(_book(tmp_path, fill), "chubu_combined_tr")


def test_a_sheet_in_the_fy2024_layout_one_column_to_the_right_is_read_with_its_kv_name_and_direction(tmp_path):
    def fill(wb):
        ws = wb.create_sheet("l77")
        ws.append([None, "\u9001\u96fb\u7ddaNo", 11031, 11035])
        ws.append([None, "\u96fb\u5727(kV)", 77, 77])
        ws.append([None, "\u9001\u96fb\u7dda\u540d", "n1", "n2"])
        ws.append([None, "\u6f6e\u6d41\u6b63\u65b9\u5411", "a>b", "b>a"])
        for hr in range(3):
            ws.append([None, D(2023, 4, 1, hr, 0, 0, 3), -14.5 + hr, 0])
        ws = wb.create_sheet("t77")
        ws.append([None, "\u5909\u96fb\u6240No", 1031])
        ws.append([None, "\u4e00\u6b21\u96fb\u5727(kV)", 77])
        ws.append([None, "\u4e8c\u6b21\u96fb\u5727(kV)", 33])
        ws.append([None, "\u5909\u96fb\u6240\u540d", "s1"])
        ws.append([None, D(2023, 4, 1, 0), 5.04])
    out = parse(_book(tmp_path, fill), "chubu_combined_line")
    assert [o[:8] for o in out] == [("line", 2, "11031", "n1", 77, None, "a>b", "l77#2"),
                                    ("line", 3, "11035", "n2", 77, None, "b>a", "l77#3"),
                                    ("transformer", 2, "1031", "s1", 77, 33, None, "t77#2")]
    assert out[0][8] == [(D(2023, 4, 1, 0), -14.5), (D(2023, 4, 1, 1), -13.5), (D(2023, 4, 1, 2), -12.5)]


def test_a_day_dated_by_a_formula_is_read_from_the_value_the_publishers_save_cached(tmp_path):
    """FY2022 and FY2023 date each day after the first by =A9+1. openpyxl writes no cached values, so the workbook is
    built here with the formula's value in place, as the publisher's file carries it; without data_only the parser would
    see the formula text, which the next test shows stops it."""
    def fill(wb):
        _combined(wb.create_sheet("s"), [LINE_NO, 10], [END_A], [D(2022, 4, 1), D(2022, 4, 2)], lambda i: [i])
    out = parse(_book(tmp_path, fill), "chubu_combined_line")
    assert out[0][8][24] == (D(2022, 4, 2, 0), 24.0)


def test_a_cell_in_column_a_that_is_not_a_date_stops_the_parse(tmp_path):
    def fill(wb):
        ws = wb.create_sheet("s")
        _combined(ws, [LINE_NO, 10], [END_A], [D(2022, 4, 1), D(2022, 4, 2)], lambda i: [i])
        ws.cell(row=8 + 1 + 24, column=1, value="2022/4/2")     # the second day's first row, as text
    with pytest.raises(ValueError, match="not a date"):
        parse(_book(tmp_path, fill), "chubu_combined_line")



# ---- KYUSHU's td_<token> files before FY2024 (parse_kyushu_td) ---------------------------------------------------------
# The same extraction, for the Kyushu parser and scope_of. Header labels as escapes; in English: KY_LINE_NO "transmission
# line No" (full-width), KY_SUB_NO "substation No" (full-width), KY_SUB_NO_CSV "substation No.", KY_AREA "grid area",
# KY_KV "voltage", KY_KV1/KY_KV2 "primary/secondary voltage" (workbook spelling), KY_KV1_CSV/KY_KV2_CSV the csv spelling,
# KY_LINE_NAME "transmission line name", KY_SUB "substation", KY_SUB_NAME "substation name", KY_DIR "flow direction",
# DOWN and RIGHT the arrows, MISSING the publisher's missing mark.
import csv  # noqa: E402
import io  # noqa: E402

_ky_keep = [n for n in _tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in ("val", "_ky_text", "parse_kyushu_td", "scope_of"))
            or (isinstance(n, ast.Assign) and any(
                (isinstance(t, ast.Name) and (t.id == "_num" or t.id.startswith("_KY")))
                or (isinstance(t, ast.Tuple) and any(getattr(e, "id", "").startswith("_KY") for e in t.elts))
                for t in n.targets))]
_ky = {"re": re, "os": os, "io": io, "csv": csv, "datetime": datetime, "openpyxl": openpyxl}
exec(compile(ast.Module(body=_ky_keep, type_ignores=[]), str(SRC), "exec"), _ky)
parse_td = _ky["parse_kyushu_td"]

KY_LINE_NO, KY_SUB_NO, KY_SUB_NO_CSV = ("\u9001\u96fb\u7dda\uff2e\uff4f", "\u5909\u96fb\u6240\uff2e\uff4f",
                                        "\u5909\u96fb\u6240No.")
KY_AREA, KY_KV = "\u96fb\u529b\u7cfb\u7d71\u5206\u5272\u30a8\u30ea\u30a2", "\u96fb\u5727"
KY_KV1, KY_KV2 = "\u96fb\u5727\u4e00\u6b21", "\u96fb\u5727\u4e8c\u6b21"
KY_KV1_CSV, KY_KV2_CSV = "\u4e00\u6b21\u96fb\u5727(kV)", "\u4e8c\u6b21\u96fb\u5727(kV)"
KY_LINE_NAME, KY_SUB, KY_SUB_NAME = "\u9001\u96fb\u7dda\u540d", "\u5909\u96fb\u6240", "\u5909\u96fb\u6240\u540d"
KY_DIR, DOWN, RIGHT, MISSING = "\u6f6e\u6d41\u65b9\u5411", "\u2193", "\u2192", "\u30fc"


def _workbook(tmp_path, name, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    fp = tmp_path / name
    wb.save(fp)
    return str(fp)


def _csv(tmp_path, name, rows):
    fp = tmp_path / name
    with open(fp, "w", encoding="cp932", newline="") as fh:
        csv.writer(fh).writerows(rows)
    return str(fp)


def test_a_backbone_line_workbook_keeps_its_hour_ending_stamps_and_writes_each_direction_from_arrow_to(tmp_path):
    fp = _workbook(tmp_path, "td_Abc12345.xlsx", [
        [None, None, None],
        [KY_LINE_NO, 1, 2],
        [KY_KV, 500, 220],
        [KY_LINE_NAME, "L1", "L2"],
        [KY_DIR, "1A", "2B"],
        [None, DOWN, DOWN],
        [None, "C", "D"],
        ["meter", "A", "B"],
        ["23/04/01 01", 10, 20.5],
        ["23/04/01 24", 11, None],
        [None, None, None]])
    out = parse_td(fp)
    assert [o[:7] for o in out] == [("line", 1, "1", "L1", 500, None, "1A" + RIGHT + "C"),
                                    ("line", 2, "2", "L2", 220, None, "2B" + RIGHT + "D")]
    assert out[0][7] == [(D(2023, 4, 1, 1), 10.0), (D(2023, 4, 2, 0), 11.0)]   # 24 is the next day's 0:00, kept as written
    assert out[1][7][1] == (D(2023, 4, 2, 0), None)


def test_a_transformer_workbook_spans_a_number_over_its_transformers_and_keeps_a_numbered_column_without_a_voltage(tmp_path):
    fp = _workbook(tmp_path, "td_Tr123456.xlsx", [
        [KY_SUB_NO, 1, None, 15, None, 2],
        [KY_SUB, "S1", None, "other", None, "S2"],
        [KY_KV1, 500, 500, None, None, 220],
        [KY_KV2, 220, 66, None, None, 66],
        ["23/04/01 01", 1, 2, 0, None, 3]])
    out = parse_td(fp)
    assert [o[:7] for o in out] == [("transformer", 1, "1", "S1", 500, 220, None), ("transformer", 2, "1", "S1", 500, 66, None),
                                    ("transformer", 3, "15", "other", None, None, None),
                                    ("transformer", 5, "2", "S2", 220, 66, None)]          # column 4 has neither: no device


def test_a_local_line_csv_numbers_each_line_within_its_area_and_reads_the_missing_mark_as_missing(tmp_path):
    fp = _csv(tmp_path, "td_Loc12345.csv", [
        ["publisher", ""], ["notes", ""], [KY_AREA, "1 area", "2 area"], [KY_LINE_NO, "5", "5"], [KY_KV, "66", "110"],
        [KY_LINE_NAME, "La", "Lb"], [KY_DIR, "X", " Y"], ["", DOWN, DOWN], ["", "P", "Q"],
        ["2023/4/1 0:00", "7", MISSING], ["2023/4/1 1:00", "-2.5", "3"]])
    out = parse_td(fp)
    assert [o[:7] for o in out] == [("line", 1, "1 area5", "La", 66, None, "X" + RIGHT + "P"),
                                    ("line", 2, "2 area5", "Lb", 110, None, "Y" + RIGHT + "Q")]
    assert out[1][7] == [(D(2023, 4, 1, 0), None), (D(2023, 4, 1, 1), 3.0)]


def test_a_local_substation_csv_reads_both_voltages_and_its_names(tmp_path):
    fp = _csv(tmp_path, "td_Sub12345.csv", [
        [KY_AREA, "1 area"], [KY_SUB_NO_CSV, "8(1)"], [KY_KV1_CSV, "66"], [KY_KV2_CSV, "22"], [KY_SUB_NAME, "S(22kV)"],
        ["2023/4/1 0:00", "2"]])
    assert [o[:7] for o in parse_td(fp)] == [("transformer", 1, "8(1)", "S(22kV)", 66, 22, None)]


def test_a_value_in_a_column_that_is_no_device_or_beyond_the_header_stops_the_parse(tmp_path):
    """The Reviewer on Zetrach-Solution/power-grid-dt-history#968: a skipped column must not drop values without a word. Measured 2026-10-30 on the ten td
    files: 0 of 1,446 header columns skipped and no value beyond the header, so no published file is refused."""
    head = [[KY_SUB_NO, 1, None], [KY_SUB, "S", None], [KY_KV1, 500, None], [KY_KV2, 220, None]]
    assert len(parse_td(_workbook(tmp_path, "td_Ok123456.xlsx", head + [["23/04/01 01", 1, None]]))) == 1
    for rows, msg in ((head + [["23/04/01 01", 1, None], ["23/04/01 02", 1, 7]], "column 2: no number and no voltage"),
                      (head + [["23/04/01 01", 1, None, 4]], "column 3: no number and no voltage")):  # a workbook pads its rows
        with pytest.raises(ValueError, match=msg):
            parse_td(_workbook(tmp_path, "td_Bad12345.xlsx", rows))
    local = [[KY_SUB_NO_CSV, "8"], [KY_KV1_CSV, "66"], [KY_KV2_CSV, "22"], [KY_SUB_NAME, "S"]]
    with pytest.raises(ValueError, match="row 6: a value beyond the header's 2 columns"):
        parse_td(_csv(tmp_path, "td_Bad12345.csv", local + [["2023/4/1 0:00", "2"], ["2023/4/1 1:00", "2", "9"]]))


def test_a_stray_row_an_hour_outside_01_to_24_or_a_missing_header_row_stops_the_parse(tmp_path):
    head = [[KY_SUB_NO, 1], [KY_SUB, "S"], [KY_KV1, 500], [KY_KV2, 220]]
    for rows, msg in ((head + [["23/04/01 01", 1], ["note", None]], "where an hour belongs"),
                      (head + [["23/04/01 25", 1]], "outside 01 to 24"),
                      (head[:1] + head[2:] + [["23/04/01 01", 1]], "no device number, voltage or name row"),
                      ([[KY_LINE_NO, 1], [KY_KV, 500], [KY_LINE_NAME, "L"], ["23/04/01 01", 1]], "flow direction")):
        with pytest.raises(ValueError, match=msg):
            parse_td(_workbook(tmp_path, "td_Bad12345.xlsx", rows))


def test_kyushus_td_files_take_a_scope_of_their_own_without_year_or_token_and_fy2024_keeps_its_scopes():
    scope_of = _ky["scope_of"]
    assert scope_of("td_e8qvsn63.xlsx") == scope_of("td_Ym5Wshft.xlsx") == "td_kikan"
    assert scope_of("td_cY5dWLDa.csv") == scope_of("td_Vh56bf7v.csv") == "td_local"
    assert scope_of("jisseki_kikan00_line_2024_09.csv") == "kikan00"
    assert scope_of("jisseki_local00_tr_2024_09.csv") == "local00"


def test_a_tohoku_layout_csv_reads_a_label_in_code_page_932s_nec_row_as_written(tmp_path):
    # a circled digit is in code page 932 only; strict Shift_JIS read it as a replacement character
    name, direction = "\u2460a", "A\u2460B"
    rows = [["MW"], [LINE_NO, "1"], ["kV", "154"], ["name", name], ["dir", direction],
            ["2024/4/1 1:00", "3"], ["2024/4/1 2:00", "5"]]
    fp = tmp_path / "jisseki_local01_line_2024_04.csv"
    with open(fp, "w", encoding="cp932", newline="") as fh:
        csv.writer(fh, lineterminator="\r\n").writerows(rows)
    assert _ns["parse_tohoku_csv"](str(fp), "local01") == [
        ("line", 1, "1", name, 154, None, direction,
         [(datetime.datetime(2024, 4, 1, 1), 3.0), (datetime.datetime(2024, 4, 1, 2), 5.0)])]
