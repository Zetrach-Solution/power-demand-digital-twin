"""C30 (a measured device with a secondary voltage is a transformer): the dbt test that is the contract's only form holds its shape.

The predicate itself is proved against the database by the test's own self-test (inline VALUES rows, judged by the same grouping as the live rows, as
dbt/tests/strangler_tolerance_selftest.sql does); these tests keep the source from losing the properties that make it bite. The null-voltage case is the
filter of the view the test reads (migrate_085), which tests/unit/test_migrate_085.py pins.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
TEST = REPO / "dbt" / "tests" / "contracts" / "c30_a_device_with_a_secondary_voltage_is_a_transformer.sql"
TEXT = TEST.read_text(encoding="utf-8")
CODE = re.sub(r"--[^\n]*", "", TEXT)
RUNNER = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")


def test_the_contract_left_the_runner_for_the_dbt_test():
    assert not re.search(r"^# C30\b", RUNNER, re.M) and "_c30" not in RUNNER and "voltage_kv_sec" not in RUNNER
    assert "This test is C30's only form (#492)." in " ".join(re.sub(r"^-- ?", "", TEXT, flags=re.M).split())


def test_it_reads_the_view_and_never_the_table():
    assert CODE.count("{{ source('canonical_flow', 'v_flow_secondary_voltage') }}") == 1
    assert "flow_measured" not in CODE and "voltage_kv_sec" not in CODE                      # the view's filter is the null-voltage case


def test_the_type_test_is_null_safe():
    assert "bool_or(equipment_type is distinct from 'transformer')" in CODE
    assert "<> 'transformer'" not in CODE                                                     # a plain <> misses a NULL type


def test_it_groups_per_device_and_the_self_test_runs_through_the_same_grouping():
    assert CODE.count("group by test_case, utility, fiscal_year, equipment_id") == 1           # one grouping for the synthetic rows and the live ones
    assert "from self_test_rows\n    union all\n" in CODE


def test_the_self_test_covers_each_case_with_its_expected_count():
    rows = re.search(r"self_test_rows \(test_case, utility, fiscal_year, equipment_id, equipment_type\) as \(\s*values (.*?)\n\),", CODE, re.S).group(1)
    assert re.findall(r"\('([a-z ]+)', '([A-Z])', (\d+), '([a-z])', (null::text|'[a-z]+')\)", rows) == [
        ("line", "X", "2024", "a", "'line'"),
        ("null type", "X", "2024", "a", "null::text"),
        ("transformer", "X", "2024", "a", "'transformer'"),
        ("per device", "X", "2024", "a", "'line'"),                                          # three rows that differ by year or utility: three devices
        ("per device", "X", "2025", "a", "'line'"),
        ("per device", "Y", "2024", "a", "'line'"),
    ]
    assert "values ('line', 1), ('null type', 1), ('transformer', 0), ('per device', 3)" in CODE
    assert "left join devices d on d.test_case = e.test_case" in CODE and "where found <> expected" in CODE   # a case with no device still fails


def test_it_returns_each_violating_device_and_fails_when_it_looks_at_almost_nothing():
    assert "where test_case is null and not_a_transformer" in CODE
    assert re.search(r"where test_case is null\s+having count\(\*\) < 100\s*$", CODE)


def test_the_documents_carry_the_runners_count():
    # the count itself is C27's: it holds these mentions to the runner's own total, so it is read here, not typed
    n = re.search(r"\|\s*contracts\s*\|\s*(\d+)\s*\|", (REPO / "README.md").read_text(encoding="utf-8")).group(1)
    claude = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    assert f"{n} contracts" in claude and f"{n} of them" in claude
    assert "c30_a_device_with_a_secondary_voltage_is_a_transformer.sql" in (REPO / "dbt" / "tests" / "contracts" / "README.md").read_text(encoding="utf-8")
