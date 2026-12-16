"""migrate_029 (the hold on the four undecided 275/33 kV Chubu transformers): what needs no database.

The database side is proved on the full-size throwaway copy of the write-window rehearsal.
"""
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

MIG = (REPO / "db" / "migrate_029_flow_input_hold.sql").read_text(encoding="utf-8")
M28 = (REPO / "db" / "migrate_028_usage_and_truth_membership.sql").read_text(encoding="utf-8")
RB = (REPO / "db" / "rollback" / "029_view_before.sql").read_text(encoding="utf-8")


def _view(sql):
    i = sql.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input")
    return sql[i:sql.index(";", i) + 1]


def test_it_can_be_rehearsed_in_a_rolled_back_transaction():
    assert mer.refusals(MIG) == []


def test_the_rollback_is_exactly_the_view_migrate_028_defined():
    assert _view(RB) == _view(M28)


def test_the_new_view_is_the_028_view_plus_the_hold_and_nothing_else():
    new, old = _view(MIG), _view(M28)
    assert new.startswith(old[:old.rindex("WHERE NOT EXISTS")])
    assert "public_data.flow_input_hold" in new and "validation.flow_truth_membership" in new
    assert new.count("NOT EXISTS") == 2


def test_it_holds_exactly_the_four_and_the_closing_check_says_four():
    ids = re.findall(r"'(chubu_kikan_tr#275kV以上バンク公表用#(\d+))'", MIG)  # cjk-ok: data
    assert sorted(n for _, n in ids) == ["24", "25", "26", "27"]
    assert "<> 4 THEN" in MIG


def test_a_hold_is_not_an_answer_key_and_the_file_says_so():
    assert "NOT a member of the truth membership" in MIG or "not an answer key" in MIG.lower()
    assert "members of the truth membership; a hold is not an answer key" in MIG     # the closing check


def test_the_hold_table_is_reference_usage():
    assert "'reference')" in MIG and "evaluation_only" not in MIG and "'source'" not in MIG


def test_the_migration_stops_on_a_hold_that_matches_nothing_before_it_switches_anything():
    i = MIG.index("held ids that match no measured row")
    assert i < MIG.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input")
    assert "apply this after the Chubu reload" in MIG


def test_c34_asserts_that_every_hold_matches_a_measured_row():
    """C34 is a dbt test that reads labelled data as the read layer since #1230 (dbt/tests/label_contracts/)."""
    (path,) = (REPO / "dbt" / "tests" / "label_contracts").glob("c34_*.sql")
    c34 = path.read_text(encoding="utf-8")
    assert "'a hold matches no measured row'" in c34 and "select 1 from public_data.flow_measured f" in c34
    assert "f.utility = h.utility and f.fiscal_year = h.fiscal_year and f.equipment_id = h.equipment_id" in c34
