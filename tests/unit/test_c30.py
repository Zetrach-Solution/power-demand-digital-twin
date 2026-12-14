"""C30 (a measured device with a secondary voltage is a transformer): the contract's source holds its shape.

The predicate itself is proved against the database by the contract's own self-test (synthetic VALUES rows, run first by
governance/check_contracts.py); these tests keep the source from losing the properties that make it bite.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
C30 = SRC[SRC.index("# C30 "):SRC.index("# C33 ")]


def test_the_type_test_is_null_safe():
    assert "equipment_type IS DISTINCT FROM 'transformer'" in C30
    assert "<> 'transformer'" not in C30.replace("`<> 'transformer'`", "")          # a plain <> misses a NULL type


def test_the_self_test_runs_before_the_live_query_and_covers_each_case():
    assert C30.index("_c30_bites =") < C30.index("_c30_bad, _c30_seen =")
    for case in ("'line', 33.0)", "NULL, 33.0)", "'transformer', 33.0)", "'line', NULL)", "('X', 2025, 'a', 'line', 33.0)", "('Y', 2024, 'a', 'line', 33.0)"):
        assert case in C30, case
    assert "_c30_bites and _c30_bad == 0" in C30                                    # a self-test that does not bite fails the contract


def test_the_contract_must_examine_devices_and_says_so_when_it_does_not():
    assert "_c30_seen >= 100" in C30 and "looking at (almost) nothing" in C30


def test_it_looks_at_the_measured_table_per_device_not_per_row():
    assert "FROM public_data.flow_measured" in C30 and "GROUP BY utility, fiscal_year, equipment_id" in C30


def test_one_scan_answers_both_numbers_and_the_self_test_runs_that_same_statement():
    assert C30.count("q(") == 1 and "count(DISTINCT" not in C30                       # one statement, one scan, groups instead of count(DISTINCT)
    assert "def _c30_violations(source):" in C30 and "return _c30_counts(source)[0]" in C30      # the self-test's function is the live read's
    assert '_c30_bad, _c30_seen = _c30_counts("SELECT utility, fiscal_year, equipment_id, equipment_type, voltage_kv_sec FROM public_data.flow_measured")' in C30


def test_it_sits_before_c32_and_the_documents_carry_the_new_count():
    assert SRC.index("# C30 ") < SRC.index("# C33 ") < SRC.index("# C27 ")
    # the count itself is C27's: it holds these mentions to the runner's own total, so it is read here, not typed
    n = re.search(r"\|\s*contracts\s*\|\s*(\d+)\s*\|", (REPO / "README.md").read_text(encoding="utf-8")).group(1)
    claude = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    assert f"{n} contracts" in claude and f"{n} of them" in claude
