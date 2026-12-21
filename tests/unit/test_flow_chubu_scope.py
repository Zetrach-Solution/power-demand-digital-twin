"""The CHUBU scope declaration and the guard that checks it against the data.

dt/ingest/ingest_flow_measured_fy2024.py runs a database load at import, so these tests take the
two functions under test out of its source text (never a hand-copied second version) and run
them on synthetic parsed items shaped like parse_chubu_xlsx()'s output:
(equipment_type, column, no, name, kv, kv_sec, direction, id_suffix, series).

Why both directions are tested: the first version of the guard only refused a line file mapped
to a '_tr' scope. The defect the change exists to prevent is the other way round -- rule_80's
transformers landing as line-scope -- and that passed silently. A guard's self-test must
exercise the failure the change is for, not only the one the guard happens to catch.
"""
import pathlib
import re

import pytest

SRC = (pathlib.Path(__file__).resolve().parents[2] / "dt" / "ingest" / "ingest_flow_measured_fy2024.py"
       ).read_text(encoding="utf-8")


def _take(name):
    m = re.search(rf"^def {name}\(.*?(?=^\S)", SRC, re.DOTALL | re.MULTILINE)
    assert m, f"could not find {name}() in the ingest script"
    ns = {"re": re}
    exec(compile(m.group(0), name, "exec"), ns)
    return ns[name]


check = _take("check_scope_matches_type")
scope_of = _take("scope_of")


def _item(etype, kv_sec=None):
    return (etype, 1, "1001", "n", 275, kv_sec, None, "s#1", [])


def test_a_line_file_in_a_transformer_scope_is_refused():
    with pytest.raises(AssertionError):
        check("rule_82.xlsx", "chubu_tr", [_item("line")])


def test_a_transformer_file_in_a_line_scope_is_refused():
    # the direction the first version of the guard missed
    with pytest.raises(AssertionError):
        check("rule_80.xlsm", "chubu_kikan_line", [_item("transformer", 33)])
    with pytest.raises(AssertionError):
        check("rule_83.xlsx", "chubu_line", [_item("transformer", 66)])


def test_consistent_files_pass():
    check("rule_79.xlsm", "chubu_kikan_line", [_item("line")])
    check("rule_80.xlsm", "chubu_kikan_tr", [_item("transformer", 33), _item("transformer", None)])


def test_a_secondary_voltage_on_a_line_is_refused_even_in_a_line_scope():
    with pytest.raises(AssertionError):
        check("rule_79.xlsm", "chubu_kikan_line", [_item("line", 33)])


def test_one_bad_device_among_many_is_found():
    with pytest.raises(AssertionError):
        check("rule_80.xlsm", "chubu_kikan_tr", [_item("transformer", 33)] * 61 + [_item("line")])


def test_the_four_chubu_files_have_the_declared_scopes():
    assert scope_of("rule_82.xlsx") == "chubu_line"
    assert scope_of("rule_83.xlsx") == "chubu_tr"
    assert scope_of("rule_79.xlsm") == "chubu_kikan_line"
    assert scope_of("rule_80.xlsm") == "chubu_kikan_tr"


def test_an_unknown_chubu_file_is_refused_not_guessed():
    for fn in ("rule_84.xlsx", "rule_79.xlsx", "rule_80.xlsm.bak"):
        with pytest.raises(ValueError):
            scope_of(fn)


def test_the_two_files_loaded_before_the_backbone_keep_their_original_scope_names():
    """Their scope is inside every equipment_id and the answer key is carried by id: renaming them changed
    all 826 ids and the reload guard refused the reload (58 flagged devices lost). Frozen."""
    assert scope_of("rule_82.xlsx") == "chubu_line" and scope_of("rule_83.xlsx") == "chubu_tr"


def test_each_chugoku_archive_file_takes_the_scope_of_the_fy2024_file_of_its_tier():
    """The archive files carry the FY2024 file's columns at the same positions (2026-10-30: headers matched, and the
    archive's FY2024 hours equal the loaded file's), so an equipment_id names one device in every year."""
    tiers = {"": "kikan00", "_tori": "local10", "_shima": "local20", "_oka": "local30", "_hiro": "local40", "_yama": "local50"}
    for suffix, scope in tiers.items():
        for kind in ("line", "tr"):
            assert scope_of(f"tyouryuujisseki2024_{kind}{suffix}.csv") == scope
            assert scope_of(f"jisseki_{scope}_{kind}_2024_07.csv") == scope          # the FY2024 file of the same tier
    with pytest.raises(ValueError, match="unrecognised"):
        scope_of("tyouryuujisseki2024_line_fukuoka.csv")                          # no such tier: refused, not guessed



def test_fy2025_files_take_the_scopes_of_the_fy2024_files_of_their_tier_and_type():
    """FY2025 publishes the FY2024 layout, one file per tier and type. A shared scope does not make the ids agree
    across years (the publisher reorders columns); the device crosswalk does that."""
    assert [scope_of(f) for f in ("rule_88.xlsm", "rule_89.xlsm", "rule_91.xlsx", "rule_92.xlsx")] == [
        "chubu_kikan_line", "chubu_kikan_tr", "chubu_line", "chubu_tr"]


def test_the_files_before_fy2024_take_a_scope_named_for_their_layout_that_the_type_guard_reads_correctly():
    lines, trs = (29, 41, 44, 48, 59, 71, 74), (30, 42, 45, 49, 60, 72, 75)
    assert {scope_of(f"rule_{n}.xlsx") for n in lines} == {"chubu_combined_line"}
    assert {scope_of(f"rule_{n}.xlsx") for n in trs} == {"chubu_combined_tr"}
    check("rule_74.xlsx", "chubu_combined_line", [_item("line")])
    check("rule_75.xlsx", "chubu_combined_tr", [_item("transformer", 33)])
    with pytest.raises(AssertionError):
        check("rule_30.xlsx", "chubu_combined_line", [_item("transformer")])
    with pytest.raises(ValueError):
        scope_of("rule_29.xlsm")                      # the declared name only, never a near miss


def test_shikokus_files_before_fy2024_take_the_name_without_type_and_year_and_each_tokushima_half_its_own_scope():
    assert {scope_of(f"{k}_chouryu_{y}.csv") for k in ("line", "tr") for y in range(2019, 2024)} == {"chouryu"}
    for pref in ("ehime", "kagawa", "kochi", "tokushima"):
        assert scope_of(f"line_chouryu_{pref}_2023.csv") == scope_of(f"tr_chouryu_{pref}_2023.csv") == f"chouryu_{pref}"
    assert scope_of("line_chouryu_tokushima_202204-11.csv") == "chouryu_tokushima_04-11"
    assert scope_of("line_chouryu_tokushima_202212-03.csv") == "chouryu_tokushima_12-03"
    with pytest.raises(ValueError):
        scope_of("line_chouryu_2023.xlsx")
