"""Hokuriku's flow files before FY2023 (choryuYYYY.csv for lines, juyouYYYY.csv for substations), read by the rest
loader's parse_labeled and named by its scope_of.

dt/ingest/ingest_flow_measured_rest.py runs a database load at import, so the functions are taken out of its source
text (never a hand-copied second version), as test_rest_scope.py does.

The publisher's labels are written as escapes (the language rule). In English: UNIT "[unit: MW]", LINE_NUMBER "line
number", SUB_NUMBER "substation number", NAME "name"; the names themselves are placeholders.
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

SRC = pathlib.Path(__file__).resolve().parents[2] / "dt" / "ingest" / "ingest_flow_measured_rest.py"
_tree = ast.parse(SRC.read_text(encoding="utf-8"))
_NAMES = ("_num", "_TS", "_NUMBER_ROW", "_NAME_ROW", "_OK_DATE", "_OK_DATETIME", "_OK_LINE", "_OK_SUB", "_OK_ARROW",
          "_OK_NUMBER", "_ZIP_MEMBER", "_UTF8_BOM")
_keep = [n for n in _tree.body
         if (isinstance(n, ast.FunctionDef) and n.name in ("clean", "val", "kv_of", "ts_of", "_encoding_of", "parse_labeled", "scope_of",
                                                           "_ok_key", "parse_okinawa_xlsx", "zip_members", "zip_member_rows",
                                                           "parsed_units"))
         or (isinstance(n, ast.Assign) and any(n2.id in _NAMES for t in n.targets
                                                for n2 in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(n2, ast.Name)))]
_ns = {"re": re, "io": io, "csv": csv, "datetime": datetime, "os": os, "openpyxl": openpyxl}
exec(compile(ast.Module(body=_keep, type_ignores=[]), str(SRC), "exec"), _ns)
parse, scope_of = _ns["parse_labeled"], _ns["scope_of"]

UNIT = "\uff3b\u5358\u4f4d\uff1aMW\uff3d"
LINE_NUMBER = "\u9001\u96fb\u7dda\u756a\u53f7"
SUB_NUMBER = "\u5909\u96fb\u6240\u756a\u53f7"
NAME = "\u540d\u79f0"
D = datetime.datetime


def _file(tmp_path, name, number_label, ids, names, hours=3):
    rows = [[UNIT] + [""] * len(ids), [number_label] + ids, [NAME] + names]
    for h in range(hours):
        rows.append([f"2019/4/1 {h}:00"] + [str(h * 10 + i) for i in range(len(ids))])
    rows.append([""] * (len(ids) + 1))                         # the files end in rows of empty cells
    fp = tmp_path / name
    with open(fp, "w", encoding="cp932", newline="") as fh:
        csv.writer(fh, lineterminator="\r\n").writerows(rows)
    return str(fp)


def test_a_line_file_before_fy2023_is_read_by_its_line_number_row_with_the_names_under_it(tmp_path):
    out = parse(_file(tmp_path, "choryu2019.csv", LINE_NUMBER, ["H002", "H050-1"], ["a", "b"]))
    assert [o[:7] for o in out] == [("line", 1, "H002", "a", None, None, ""), ("line", 2, "H050-1", "b", None, None, "")]
    assert out[1][7] == [(D(2019, 4, 1, 0), 1.0), (D(2019, 4, 1, 1), 11.0), (D(2019, 4, 1, 2), 21.0)]


def test_a_substation_file_before_fy2023_is_typed_transformer_by_its_number_row(tmp_path):
    out = parse(_file(tmp_path, "juyou2019.csv", SUB_NUMBER, ["HSS001", "HSS002"], ["s1", "s2"]))
    assert [(o[0], o[2], o[3]) for o in out] == [("transformer", "HSS001", "s1"), ("transformer", "HSS002", "s2")]
    assert all(len(o[7]) == 3 for o in out)


def test_a_file_with_a_utf8_byte_order_mark_is_read_as_utf8(tmp_path):
    # Tohoku's FY2025 files: read as Shift_JIS, the labels decoded to replacement characters and no device was found
    sjis = parse(_file(tmp_path, "choryu2019.csv", LINE_NUMBER, ["H002", "H050-1"], [LINE_NUMBER + "a", "b"]))
    fp = tmp_path / "choryu2019.csv"
    utf8 = tmp_path / "utf8" / "choryu2019.csv"
    utf8.parent.mkdir()
    utf8.write_bytes(fp.read_bytes().decode("shift_jis").encode("utf-8-sig"))
    assert len(sjis) == 2 and parse(str(utf8)) == sjis
    assert _ns["zip_member_rows"](utf8.read_bytes()) == _ns["zip_member_rows"](fp.read_bytes())


def test_a_label_in_code_page_932s_nec_row_is_read_as_written(tmp_path):
    # a circled digit and the numero sign are in code page 932 only; strict Shift_JIS read them as replacement characters
    names = ["\u2460a", "b\u21162"]
    fp = _file(tmp_path, "choryu2019.csv", LINE_NUMBER, ["H002", "H050-1"], names)
    assert [o[3] for o in parse(fp)] == names
    assert _ns["zip_member_rows"](pathlib.Path(fp).read_bytes())[2][1:] == names


def test_the_files_before_fy2023_take_the_publishers_name_without_its_year_as_their_scope():
    assert [scope_of(f"choryu{y}.csv") for y in (2019, 2020, 2021, 2022)] == ["choryu"] * 4
    assert [scope_of(f"juyou{y}.csv") for y in (2019, 2020, 2021, 2022)] == ["juyou"] * 4
    assert scope_of("choryu2019_old.csv") == "choryu2019_old"     # the exact names only; anything else as before


# ---- Okinawa's workbooks before FY2024 (parse_okinawa_xlsx) ---------------------------------------------------------
# Escapes, in English: OK_DATE "date", OK_HOUR "hour", OK_DATETIME "date and time", OK_LINES "transmission lines",
# OK_SUBS "substations", OK_LINE_NO "transmission line No.", OK_SUB_NO "substation No.", the arrow between a flow's ends.
OK_DATE, OK_HOUR, OK_DATETIME = "\u65e5\u4ed8", "\u6642", "\u65e5\u6642"
OK_LINES, OK_SUBS = "\u9001\u96fb\u7dda", "\u5909\u96fb\u6240"
OK_LINE_NO, OK_SUB_NO, ARROW = OK_LINES + "No.", OK_SUBS + "No.", "\u2192"


def _okinawa(tmp_path, name, fill):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    fill(wb)
    fp = tmp_path / name
    wb.save(fp)
    return str(fp)


def _list_sheet(wb):
    ws = wb.create_sheet("list")
    ws.append([OK_LINE_NO, "kV", None, "name", "dir"])
    ws.append(["(1)", 132, None, "L1", "A", ARROW, "B"])
    ws.append(["(3)", 132, None, "L3", "C", ARROW, "D"])
    ws.append([None])
    ws.append([OK_SUB_NO, "kV", None, "name", "dir"])
    ws.append(["4", 132, 66, "S4", "\u203b1"])
    ws.append(["\u203b1 a note"])


def test_the_backbone_workbook_dates_each_hour_and_takes_kv_name_and_direction_from_its_list(tmp_path):
    def fill(wb):
        _list_sheet(wb)
        ws = wb.create_sheet(OK_LINES)
        ws.append(["title"])
        ws.append([OK_DATE, OK_HOUR, OK_DATETIME, "No.(1)", "(3)L3"])
        for h in range(3):
            ws.append([datetime.datetime(2021, 4, 1), datetime.time(h), datetime.datetime(2021, 4, 1, h), 1.0 + h, "\u2212"])
        ws = wb.create_sheet(OK_SUBS)
        ws.append(["title"])
        ws.append([OK_DATE, OK_HOUR, "No.4"])
        ws.append([datetime.datetime(2021, 4, 1), datetime.time(0), 5.5])
    out = _ns["parse_okinawa_xlsx"](_okinawa(tmp_path, "tyoryujisseki_2021.xlsx", fill))
    assert [o[:7] for o in out] == [("line", 3, "(1)", "L1", 132, None, "A" + ARROW + "B"),
                                    ("line", 4, "(3)", "L3", 132, None, "C" + ARROW + "D"),
                                    ("transformer", 2, "4", "S4", 132, 66, "")]
    assert out[0][7] == [(datetime.datetime(2021, 4, 1, h), 1.0 + h) for h in range(3)]   # the date-and-time column is no device
    assert out[1][7][0] == (datetime.datetime(2021, 4, 1, 0), None)
    assert out[2][7] == [(datetime.datetime(2021, 4, 1, 0), 5.5)]


def test_the_local_workbook_takes_numbers_from_the_row_above_and_rounds_each_stamp_to_its_hour(tmp_path):
    def fill(wb):
        ws = wb.create_sheet("list")
        ws.append([OK_SUB_NO, "kV", None, "name"])
        ws.append(["9 -1", 66, 22, "T4"])
        ws.append(["9 -1", 66, 22, "T5"])
        ws = wb.create_sheet(OK_SUBS)
        ws.append(["title"])
        ws.append([None, None, "9 -1", "9 -1"])
        ws.append([OK_DATE, OK_HOUR, "T4", "T5"])
        for t in (datetime.datetime(2022, 4, 1, 0), datetime.datetime(2022, 4, 1, 0, 59, 59, 900000)):
            ws.append([t, t, 1.0, 2.0])
    out = _ns["parse_okinawa_xlsx"](_okinawa(tmp_path, "tyoryu_2022.xlsx", fill))
    assert [o[:6] for o in out] == [("transformer", 2, "9 -1", "T4", 66, 22), ("transformer", 3, "9 -1", "T5", 66, 22)]
    assert [ts for ts, _ in out[0][7]] == [datetime.datetime(2022, 4, 1, 0), datetime.datetime(2022, 4, 1, 1)]


def test_a_stamp_a_minute_or_more_off_its_hour_or_a_stray_row_stops_the_parse(tmp_path):
    def off(wb):
        ws = wb.create_sheet(OK_SUBS)
        ws.append(["title"]); ws.append([None, None, "1 -1"]); ws.append([OK_DATE, OK_HOUR, "T"])
        t = datetime.datetime(2022, 4, 1, 0, 58)
        ws.append([t, t, 1.0])
    with pytest.raises(ValueError, match="within a minute"):
        _ns["parse_okinawa_xlsx"](_okinawa(tmp_path, "a.xlsx", off))

    def stray(wb):
        ws = wb.create_sheet(OK_LINES)
        ws.append(["title"]); ws.append([OK_DATE, OK_HOUR, "(1)L1"]); ws.append(["a note", None, None])
    with pytest.raises(ValueError, match="where a date and an hour belong"):
        _ns["parse_okinawa_xlsx"](_okinawa(tmp_path, "b.xlsx", stray))


def test_okinawas_workbooks_take_a_scope_named_for_their_kind_without_the_year():
    assert scope_of("tyoryujisseki_200501.xlsx") == scope_of("tyoryujisseki_2023.xlsx") == "tyoryujisseki_book"
    assert scope_of("tyoryu_2022.xlsx") == "tyoryu_book"
    assert scope_of("tyoryu_2024_1.csv") == "tyoryu_2024"                 # FY2024's csv keeps the scope it was loaded with


# ---- Hokkaido's archives (zip_members, parsed_units) -------------------------------------------------------------------
def _archive(tmp_path, members):
    import zipfile
    fp = tmp_path / "tide_results_transformer.zip"
    with zipfile.ZipFile(fp, "w") as z:
        z.writestr("folder/", b"")
        for name, data in members.items():
            z.writestr(f"folder/{name}", data)
    return str(fp)


def _csv_bytes(fy):
    rows = [UNIT, f"{SUB_NUMBER},HSS001", f"{NAME},s1"] + [f"{fy}/4/1 {h}:00,{h}" for h in range(2)]
    return ("\r\n".join(rows) + "\r\n").encode("shift_jis")


def test_an_archive_gives_only_the_member_of_the_year_loaded_parsed_as_the_same_file_on_disk_would_be(tmp_path):
    zp = _archive(tmp_path, {"jisseki_kikan01_tr_2023_01.csv": _csv_bytes(2023), "jisseki_kikan01_tr_2024_01.csv": _csv_bytes(2024)})
    units = _ns["parsed_units"](zp, 2023)
    assert [u for u, _ in units] == ["jisseki_kikan01_tr_2023_01.csv"] and scope_of(units[0][0]) == "kikan01"
    disk = tmp_path / "jisseki_kikan01_tr_2023_01.csv"
    disk.write_bytes(_csv_bytes(2023))
    assert units[0][1] == parse(str(disk))                       # decoded as io.open decodes the file on disk
    assert units[0][1][0][7] == [(datetime.datetime(2023, 4, 1, h), float(h)) for h in range(2)]


def test_an_archive_with_a_stray_member_or_no_member_of_the_year_is_refused(tmp_path):
    stray = _archive(tmp_path, {"jisseki_kikan01_tr_2023_01.csv": _csv_bytes(2023), "readme.txt": b"x"})
    with pytest.raises(SystemExit, match="not a yearly flow file"):
        _ns["zip_members"](stray, 2023)
    (tmp_path / "tide_results_transformer.zip").unlink()
    only = _archive(tmp_path, {"jisseki_kikan01_tr_2023_01.csv": _csv_bytes(2023)})
    with pytest.raises(SystemExit, match="no member for FY2022"):
        _ns["zip_members"](only, 2022)
