"""The empty-key check (governance/empty_keys.py, IWA-105), on synthetic rows.

The cases are the real ones found on 2026-09-12: Tohoku stations whose official name
is a number, and Kyushu's Nakama substation, whose name is the word for "intermediate".
"""
import pathlib
import re
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import empty_keys as ek  # noqa: E402


def test_norm2_empties_the_names_that_were_dropped():
    # If this ever fails, norm2 has changed, and the ledger and the engine both need a look.
    for name in ("4707", "6103変電所", "中間変電所", "中間"):  # cjk-ok: data
        assert ek.norm2(name) == ""
    assert ek.norm2("東浜変電所") != ""  # cjk-ok: data


def test_empty_keys_are_keyed_by_id_on_each_side():
    found = ek.empty_keys([("TOHOKU", "0740", "4707"), ("TOHOKU", "0401", "瀬辺地変電所")],  # cjk-ok: data
                          [("TOHOKU", "20693", "7306"), ("KYUSHU", "30001", "中間")])  # cjk-ok: data
    assert found == {("register", "TOHOKU", "0740"): "4707", ("roster", "TOHOKU", "20693"): "7306",
                     ("roster", "KYUSHU", "30001"): "中間"}  # cjk-ok: data


def test_two_stations_with_the_same_empty_name_are_two_entries():
    found = ek.empty_keys([("TOHOKU", "0740", "4707"), ("TOHOKU", "0999", "4707")], [])
    assert len(found) == 2


def test_an_unlisted_empty_key_fails():
    probs = ek.problems({("register", "TOHOKU", "0740"): "4707"}, {})
    assert len(probs) == 1 and "dropped silently" in probs[0] and "0740" in probs[0]


def test_a_listed_empty_key_passes():
    row = {("register", "TOHOKU", "0740"): "4707"}
    assert ek.problems(row, dict(row)) == []


def test_a_stale_ledger_line_fails():
    probs = ek.problems({}, {("roster", "TOHOKU", "20693"): "7306"})
    assert len(probs) == 1 and "delete its line" in probs[0]


def test_the_side_matters():
    # Listed for the roster, but found on the register side: that is a new drop and a stale line.
    assert len(ek.problems({("register", "TOHOKU", "0740"): "4707"}, {("roster", "TOHOKU", "0740"): "4707"})) == 2


def test_the_ledger_needs_a_side_an_id_and_a_reason(tmp_path):
    p = tmp_path / "ledger.txt"
    p.write_text("# comment\nregister\tTOHOKU\t0740\t4707\tofficial name is a number\n", encoding="utf-8")
    assert ek.read_ledger(p) == {("register", "TOHOKU", "0740"): "4707"}
    for bad in ("register\tTOHOKU\t0740\t4707\n",            # no reason
                "master\tTOHOKU\t0740\t4707\treason\n",      # unknown side
                "register\tTOHOKU\t\t4707\treason\n",         # no id
                "register\tTOHOKU\t0740\t4707\tr\nregister\tTOHOKU\t0740\t4707\tr\n"):   # listed twice
        p.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            ek.read_ledger(p)


# The planted faults that were empty_keys.self_test() (#956): real register names, and the ledger each case judges against. The two
# Japanese names (Nakama's "intermediate substation" and Sebechi substation) are written as escapes, so this file gains no CJK character.
_NAKAMA, _SEBECHI = "\u4e2d\u9593\u5909\u96fb\u6240", "\u702c\u8fba\u5730\u5909\u96fb\u6240"
_REG = [("X", "0740", "4707"), ("X", "9320", _NAKAMA), ("X", "0401", _SEBECHI)]
_FOUND = ek.empty_keys(_REG, [("X", "20693", "7306")])
_LISTED = {("register", "X", "0740"): "4707", ("register", "X", "9320"): _NAKAMA, ("roster", "X", "20693"): "7306"}
PLANTED = [
    ("every empty key is found, and only those", lambda: _FOUND == _LISTED),
    ("nothing listed: all fail", lambda: len(ek.problems(_FOUND, {})) == 3),
    ("all listed: passes", lambda: ek.problems(_FOUND, _LISTED) == []),
    ("a stale line fails", lambda: len(ek.problems(_FOUND, {**_LISTED, ("roster", "X", "1"): "gone"})) == 1),
]


@pytest.mark.parametrize("holds", [c[1] for c in PLANTED], ids=[c[0] for c in PLANTED])
def test_the_check_catches_each_planted_fault(holds):
    assert holds()


def test_the_runner_section_keeps_its_data_checks_and_runs_no_self_test():
    src = (ek.ROOT / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    sec = src[src.index("# C14 "):src.index("# C15 ")]
    assert "_ek.collect(" in sec and "_ek.problems(_ek_found, _ek_ledger)" in sec
    assert "len(_ek_ledger) != _EK_LEDGER_MAX" in sec and "_EK_MIN_REGISTER" in sec and "_EK_MIN_ROSTER" in sec
    assert "self_test(" not in sec


def test_one_parser_for_every_caller():
    lines = {"reg": ["TOHOKU\t4707\t0740", "X\tA|B変電所\t1", "X\t\t2"], "ros": ["KYUSHU\t中間\t90048"]}  # cjk-ok: data

    def lines_of(sql):
        return lines["reg"] if "substation_master" in sql else lines["ros"]

    found, nreg, nros = ek.collect(lines_of)
    assert (nreg, nros) == (3, 1)
    assert set(found) == {("register", "TOHOKU", "0740"), ("register", "X", "2"), ("roster", "KYUSHU", "90048")}
    # C14's q() splits psql's lines on '|' and C14 joins them back: the same rows come out.
    assert ek.collect(lambda sql: ["|".join(l.split("|")) for l in lines_of(sql)]) == (found, nreg, nros)
    with pytest.raises(ValueError):
        ek.parse("TOHOKU\t0740")


def test_the_ledger_size_is_pinned_in_check_contracts():
    # C14 needs the database; this is its ratchet on the files alone. Deleting a ledger line
    # must lower _EK_LEDGER_MAX in the same commit, and no line can come back under a ceiling.
    src = (ek.ROOT / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    cap = int(re.search(r"^_EK_LEDGER_MAX = (\d+)", src, re.M).group(1))
    assert cap == len(ek.read_ledger())
    assert "len(_ek_ledger) != _EK_LEDGER_MAX" in src


def test_the_real_ledger_reads_and_every_name_is_empty_today():
    ledger = ek.read_ledger()
    assert ledger and {s for s, _, _ in ledger} <= set(ek.SIDES)
    assert all(ek.norm2(n) == "" for n in ledger.values())
