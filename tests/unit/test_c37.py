"""C37 (the factorised PV store holds): the dbt test that is the contract's only form holds its shape.

The predicates are proved against the database by the test's own self-test (inline VALUES rows, judged by the same predicates as the live rows, as
c30_*.sql does); these tests keep the source from losing the properties that make it bite. The checks it judges are computed by the view
canonical.v_pv_weight_check, which migrate_202612221500 and tests/unit/test_migrate_202612221500.py pin.
"""
import pathlib
import re

from dt.db.client import ESTIMATES_SCHEMA

REPO = pathlib.Path(__file__).resolve().parents[2]
TEST = REPO / "dbt" / "tests" / "contracts" / "c37_the_factorised_pv_store_holds.sql"
TEXT = TEST.read_text(encoding="utf-8")
CODE = re.sub(r"--[^\n]*", "", TEXT)
RUNNER = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")


def test_the_contract_left_the_runner_for_the_dbt_test():
    assert not re.search(r"^# C37 ", RUNNER, re.M) and "_C37" not in RUNNER and "pv_station_weight" not in RUNNER
    assert "This test is C37's only form (#492)." in " ".join(re.sub(r"^-- ?", "", TEXT, flags=re.M).split())


def test_it_reads_the_view_and_no_relation_behind_it():
    assert re.findall(r"\{\{\s*(\w+)\(", CODE) == ["source"]                                  # sources only: no ref(), no other macro
    assert CODE.count("{{ source('canonical_pv_check', 'v_pv_weight_check') }}") == 1
    for behind in ("pv_station_weight", "pv_weight_report", "v_pv_generation_station", "pv1_totalgen_regional", "grid.", f"{ESTIMATES_SCHEMA}."):
        assert behind not in CODE, behind


def test_the_self_test_runs_through_the_same_predicates_with_its_expected_counts():
    assert "select null, item, utility, observed, n\n    from {{ source(" in CODE                  # the live rows join the planted ones in one relation
    assert "from expected e\n    cross join good_rows g" in CODE and "from planted\n" in CODE
    expected = dict(re.findall(r"\('([a-z ]+)', (\d)\)", re.search(r"expected \(test_case, violations\) as \((.*?)\n\),", CODE, re.S).group(1)))
    assert expected == {"good": "0", "share sum off": "1", "per area": "2", "no share sum": "1", "weight rows without the caveat": "1",
                        "view rows without the caveat": "1", "sampled gap too large": "1", "sampled gap null": "1", "nothing sampled": "1",
                        "sampled gap missing": "1", "stored gap too large": "1", "stored gap null": "1", "stored gap missing": "1"}
    assert "('share_sum_grid', 'Y', null, 0)" in CODE                                         # an area with no station on a basis is allowed
    assert "left join violations v on v.test_case = e.test_case" in CODE and "where found <> expected" in CODE   # a case with no violation still fails


def test_each_predicate_of_the_runner_is_there():
    assert "item in ('share_sum_pv1', 'share_sum_grid') and observed is not null and observed <> 1" in CODE
    assert "item in ('weight_rows_without_caveat', 'view_first_hour_rows_without_caveat') and (observed is null or observed > 0)" in CODE
    assert "item = 'sampled_gap_mw' and (observed is null or observed > 1e-6 or coalesce(n, 0) = 0)" in CODE
    assert "item = 'stored_gap_mw' and (observed is null or observed > 1e-6)" in CODE
    assert "(values ('share_sum_'), ('sampled_gap_mw'), ('stored_gap_mw')) m(prefix)" in CODE      # a missing check fails, for the live rows too
    assert "select null::text\n" in CODE and "j.test_case is not distinct from c.test_case" in CODE
    assert re.search(r"from violations\s+where test_case is null\s*$", CODE)


def test_the_dbt_contracts_readme_names_the_test():
    readme = (REPO / "dbt" / "tests" / "contracts" / "README.md").read_text(encoding="utf-8")
    assert "c37_the_factorised_pv_store_holds.sql" in readme
    assert "C37 is not in `governance/check_contracts.py`: this test is its only form (#492)" in readme
