"""A year of measured flows is decided before it is estimated or compared (migrate_041; the Validator's ruling of 2026-10-24, section 4).

What needs no database: the judgement the contracts apply (governance/flow_year.py) with planted years put in front of it, the wiring of that
judgement into C1 and C33, and the text of the migration. The SQL that fetches the sets, and the migration itself, are exercised in an
Operator rehearsal window; this file says so rather than implying it.
"""
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import flow_year as fy  # noqa: E402

MIG = (REPO / "db" / "migrate_041_flow_truth_year.sql").read_text(encoding="utf-8")
M29 = (REPO / "db" / "migrate_029_flow_input_hold.sql").read_text(encoding="utf-8")
RB = (REPO / "db" / "rollback" / "041_view_before.sql").read_text(encoding="utf-8")
CC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")

RULE_KIND = {("TOHOKU", "tohoku_explicit"): "explicit_list", ("HOKKAIDO", "hokkaido_empty"): "empty",
             ("KYUSHU", "kyushu_explicit"): "explicit_list", ("TEPCO", "tepco_fy2024_explicit"): "explicit_list"}


def sound():
    """A consistent state: four years loaded and decided, one area empty, one area absent from FY2025."""
    return dict(
        loaded={("TOHOKU", 2024), ("KYUSHU", 2024), ("HOKKAIDO", 2024), ("TEPCO", 2024)},
        declared={("TOHOKU", 2024): ("tohoku_explicit", "explicit_list"), ("KYUSHU", 2024): ("kyushu_explicit", "explicit_list"),
                  ("HOKKAIDO", 2024): ("hokkaido_empty", "empty"), ("TEPCO", 2024): ("tepco_fy2024_explicit", "explicit_list")},
        member_count={("TOHOKU", 2024): 40, ("KYUSHU", 2024): 30, ("TEPCO", 2024): 3608},
        input_years={("TOHOKU", 2024), ("KYUSHU", 2024), ("HOKKAIDO", 2024), ("TEPCO", 2024)},
        rule_kind=dict(RULE_KIND))


def judged(state):
    p = fy.judge(**state)
    return p, fy.bad(p, fy.C1_NAMES), fy.bad(p, fy.C33_NAMES)


def test_a_sound_state_passes_both_contracts():
    p, c1, c33 = judged(sound())
    assert c1 == [] and c33 == [], p
    assert all(v == [] for v in p.values())


def test_a_year_that_is_not_loaded_is_nothing_even_without_a_declaration():
    s = sound()                                                 # TEPCO and Kyushu have no FY2025 rows: nothing is declared, nothing is wrong
    assert ("TEPCO", 2025) not in s["loaded"] and judged(s)[2] == []


def test_a_loaded_year_with_no_declaration_passes_both_contracts_while_it_stays_out_of_the_input():
    # #1511 (the Lead's ruling of 2026-12-22): a released year publishes into flow_measured after its audit; whether it is used is the
    # consumer's job. C33 judges declared years; C1 fails only when an undeclared year reaches the estimation input.
    s = sound()
    s["loaded"].add(("TOHOKU", 2025))
    p, c1, c33 = judged(s)
    assert c1 == [] and c33 == [] and all(v == [] for v in p.values()), p
    s["input_years"].add(("TOHOKU", 2025))
    assert judged(s)[1] == [("input_undeclared", [("TOHOKU", 2025)])]


def test_an_undeclared_year_in_the_estimation_input_fails_c1():
    s = sound()
    s["input_years"].add(("TOHOKU", 2025))
    _p, c1, _c33 = judged(s)
    assert c1 == [("input_undeclared", [("TOHOKU", 2025)])]


def test_a_year_declared_empty_that_has_members_fails_c33():
    s = sound()
    s["member_count"][("HOKKAIDO", 2024)] = 1
    _p, _c1, c33 = judged(s)
    assert ("empty_with_members", [("HOKKAIDO", 2024)]) in c33


def test_a_loaded_year_declared_derived_with_no_members_fails_c33():
    # the case the old contracts passed: nothing to compare a year with, so nothing was wrong
    s = sound()
    s["member_count"].pop(("TOHOKU", 2024))
    _p, _c1, c33 = judged(s)
    assert ("nonempty_without_members", [("TOHOKU", 2024)]) in c33


def test_members_in_a_year_nobody_declared_fail_c33():
    s = sound()
    s["member_count"][("TOHOKU", 2025)] = 12
    _p, _c1, c33 = judged(s)
    assert ("members_undeclared", [("TOHOKU", 2025)]) in c33


def test_a_declaration_whose_kind_disagrees_with_its_rule_fails_c33():
    s = sound()
    s["declared"][("TOHOKU", 2024)] = ("tohoku_explicit", "derived")
    _p, _c1, c33 = judged(s)
    assert ("kind_disagrees_with_rule", [("TOHOKU", 2024)]) in c33


def test_an_unknown_kind_fails_c33():
    s = sound()
    s["declared"][("TOHOKU", 2024)] = ("tohoku_explicit", "guess")
    assert ("unknown_kind", [("TOHOKU", 2024)]) in judged(s)[2]


def test_each_planted_year_is_caught_by_the_contract_that_owns_it_and_a_mutant_that_forgets_the_check_is_not():
    """Every problem name is owned by C1 or C33, so a planted year of any kind makes one of them fail. The mutant drops the name from the
    contract's list and the same planted year passes, which is what the contract would be without the check."""
    owned = set(fy.C1_NAMES) | set(fy.C33_NAMES)
    assert owned == set(fy.judge(**sound()))
    s = sound()
    s["member_count"][("TOHOKU", 2025)] = 12
    p = fy.judge(**s)
    assert fy.bad(p, fy.C33_NAMES) and not fy.bad(p, tuple(n for n in fy.C33_NAMES if n != "members_undeclared"))


def test_c1_and_c33_use_this_judgement_and_fail_on_it():
    c1 = CC[CC.index("# C1 "):CC.index("# C14 ")]
    assert "_fy.bad(_year_problems, _fy.C1_NAMES)" in c1 and "and not _c1_years" in c1
    c33 = CC[CC.index("# C33 "):CC.index("# C34 ")]
    assert "_fy.bad(_year_problems, _fy.C33_NAMES)" in c33 and "_ok33" in c33
    assert re.search(r"_ok33 = .*?and not _fy\.bad\(_year_problems, _fy\.C33_NAMES\)\n", c33, re.S)


def test_c1_and_c33_judge_the_years_on_every_run_and_never_ask_which_migrations_are_applied():
    # Flyway's history, baselined at 072, records 028, 029 and 041 as applied on every target: no branch of the runner may skip the years for a missing migration
    assert "schema_migrations" not in CC and "PENDING" not in CC[CC.index("# C1 "):CC.index("# C42 ")]
    assert "\n_year_problems = _fy.judge(" in CC                         # at the top level, not under an if


def test_the_loaded_years_are_read_with_the_views_year_so_spill_rows_count():
    block = CC[CC.index("import flow_year as _fy"):CC.index("# C14 ")]            # read inside C1 (a pull request in CI runs neither C1 nor C33)
    # every (utility, year) of the primary key whose rows keep their year, and Kyushu 2024 when a spill row exists: DISTINCT (utility, {_KY}) without reading every row
    assert "({_KY_SPILL}) IS NOT TRUE" in block and "SELECT 'KYUSHU', 2024 WHERE EXISTS (SELECT 1 FROM public_data.flow_measured WHERE {_KY_SPILL})" in block
    assert '_KY = _sql.SQL("CASE WHEN {_KY_SPILL} THEN 2024 ELSE fiscal_year END").format(_KY_SPILL=_KY_SPILL)' in block   # one text, composed (#345)
    assert "jisseki_local00_line_2024_09.csv" in block                   # the Kyushu correction is the one the views apply
    assert "_KY =" not in CC[CC.index("# C33 "):]                        # one definition, not two that can drift


# the migration -----------------------------------------------------------------------------------

def _view(sql):
    i = sql.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input")
    return sql[i:sql.index(";", i) + 1]


def _lf(s):
    return s.replace("\r\n", "\n")


def test_the_rollback_is_exactly_the_view_migrate_029_defined():
    assert _lf(_view(RB)) == _lf(_view(M29))


def test_the_new_view_is_the_029_view_plus_the_year_must_be_decided_and_nothing_else():
    new, old = _lf(_view(MIG)), _lf(_view(M29))
    assert new.startswith(old[:-1])                                       # everything migrate_029 had, unchanged
    tail = new[len(old) - 1:]
    assert "EXISTS (SELECT 1 FROM validation.flow_truth_year y" in tail and tail.count("EXISTS") == 1 and "NOT EXISTS" not in tail


def test_the_declaration_names_the_rule_and_its_kind_and_the_pair_must_be_a_rule():
    assert "FOREIGN KEY (utility, rule, kind) REFERENCES validation.flow_truth_rule (utility, rule, kind)" in MIG
    assert "UNIQUE (utility, rule, kind)" in MIG
    assert "CHECK (kind IN ('derived', 'explicit_list', 'empty', 'held'))" in MIG
    assert "PRIMARY KEY (utility, fiscal_year)" in MIG


def test_a_loaded_year_nothing_seeded_is_held_not_refused_and_before_the_view_is_switched():
    # a stop here is a dead end: the Validator cannot declare before this migration creates the table (the Validator's finding on Zetrach-Solution/power-grid-dt-history#874)
    seed = MIG.index("-- 4b. every loaded year nothing above seeded is HELD")
    assert seed < MIG.index("CREATE OR REPLACE VIEW public_data.flow_estimation_input")
    block = MIG[seed:MIG.index("-- 6. the catalog")]
    assert "lower(l.utility) || '_held'" in block and "'held'" in block and "not one of the years the Validator has decided; held until the Validator opens it" in block
    assert "still without a declaration after seeding" in block                         # the sanity stop remains, as an assertion
    assert "_m041_loaded" in MIG[:seed]                                                  # spill rows counted: the years are the views' years


def test_the_loaded_years_use_the_views_kyushu_correction():
    loaded = MIG[MIG.index("CREATE TEMP TABLE _m041_loaded"):MIG.index("-- 4. seed")]
    assert "KYUSHU" in loaded and "jisseki_local00_tr_2024_09.csv" in loaded and "THEN 2024" in loaded


def test_the_years_that_stay_do_not_move_the_years_that_leave_are_listed_and_fy2024_never_leaves():
    assert "CREATE TEMP TABLE _m041_before" in MIG
    close = MIG[MIG.index("-- 8. the closing assertions"):]
    assert len(re.findall(r"^\s*EXCEPT\s*$", close, re.M)) == 2                         # stay: both directions
    assert "that stay; this migration must change no estimate" in close
    assert "RAISE NOTICE 'migrate_041: these years leave the estimation input because they are held" in close
    assert "b.fiscal_year = 2024 OR (b.utility = 'TEPCO' AND b.fiscal_year = 2023)" in close           # both carve-outs by name
    assert "those must not move" in close
    assert "the estimation input gained rows" in close and "undecided or held (utility, year) pairs reach" in close


def test_years_already_decided_are_seeded_from_the_membership_and_a_split_year_stops_it():
    assert "HAVING count(DISTINCT rule) > 1" in MIG and "FROM validation.flow_truth_membership m" in MIG


def test_the_table_is_reference_usage_and_the_loaders_can_read_it():
    cat = MIG[MIG.index("-- 6. the catalog"):MIG.index("-- 7. the view")]
    assert "'reference')" in cat and "evaluation_only" not in cat and "'source'" not in cat


def test_it_adds_no_privilege_and_writes_no_comment_that_names_a_person():
    assert not re.search(r"\bGRANT\b", MIG) and "REVOKE ALL ON validation.flow_truth_year FROM PUBLIC" in MIG


# the fourth kind: held ---------------------------------------------------------------------------

def spill_only():
    """A year of spill rows alone (one fiscal year's 1 April 00:00 hour that belongs to the next): loaded, no honest rule yet."""
    s = sound()
    s["loaded"].add(("CHUGOKU", 2025))
    s["rule_kind"][("CHUGOKU", "chugoku_held")] = "held"
    s["declared"][("CHUGOKU", 2025)] = ("chugoku_held", "held")
    return s


def test_a_spill_only_year_declared_held_passes_both_contracts():
    _p, c1, c33 = judged(spill_only())
    assert c1 == [] and c33 == []


def test_the_same_year_declared_empty_derived_or_undeclared_fails():
    for kind, rule_kind, name in (("empty", "empty", "chugoku_empty"), ("derived", "derived", "chugoku_derived")):
        s = spill_only()
        s["rule_kind"][("CHUGOKU", name)] = rule_kind
        s["declared"][("CHUGOKU", 2025)] = (name, kind)
        _p, _c1, c33 = judged(s)
        assert kind == "empty" or ("nonempty_without_members", [("CHUGOKU", 2025)]) in c33           # empty here would be a false claim of no answer key
    s = spill_only()
    del s["declared"][("CHUGOKU", 2025)]
    assert judged(s)[2] == []                                                         # undeclared: C33 is silent (#1511)
    s["input_years"].add(("CHUGOKU", 2025))
    assert judged(s)[1] == [("input_undeclared", [("CHUGOKU", 2025)])]               # C1 is not, once it reaches the input


def test_a_held_year_in_the_estimation_input_fails_c1():
    s = spill_only()
    s["input_years"].add(("CHUGOKU", 2025))
    assert judged(s)[1] == [("held_in_input", [("CHUGOKU", 2025)])]


def test_a_held_year_may_keep_members_as_evidence_and_still_passes_while_out_of_the_input():
    # the Validator's ruling of 2026-10-25: migrate_028's spill membership for a year is kept when the year is held
    s = spill_only()
    s["member_count"][("CHUGOKU", 2025)] = 2
    _p, c1, c33 = judged(s)
    assert c1 == [] and c33 == []
    s["input_years"].add(("CHUGOKU", 2025))
    assert judged(s)[1] == [("held_in_input", [("CHUGOKU", 2025)])]


def test_the_view_excludes_a_held_year_like_an_undeclared_one_and_the_closing_check_says_so():
    tail = _lf(_view(MIG))
    assert "y.kind <> 'held'" in tail
    assert "'derived', 'explicit_list', 'empty', 'held'" in MIG and MIG.count("'held'") >= 4
    close = MIG[MIG.index("-- 8. the closing assertions"):]
    assert "y.kind <> 'held'" in close and "undecided or held" in close


def test_a_held_declaration_needs_a_rule_row_of_kind_held_so_the_foreign_key_holds():
    assert "flow_truth_rule_kind_check CHECK (kind IN ('derived', 'explicit_list', 'empty', 'held'))" in MIG


def test_only_every_2024_and_tepco_2023_are_seeded_decided_and_the_migration_asserts_it():
    seed = MIG[MIG.index("INSERT INTO validation.flow_truth_year (utility, fiscal_year, rule, kind, declared_by)"):MIG.index("-- 4b.")]
    assert "WHERE m.fiscal_year = 2024 OR (m.utility = 'TEPCO' AND m.fiscal_year = 2023)" in seed        # from the membership
    assert "WHERE l.fiscal_year = 2024" in seed                                                          # Hokkaido's empty rule
    assert "decided years it may not (only every 2024 and TEPCO 2023 are seeded decided)" in MIG        # and the assertion that holds the line


def test_a_year_with_membership_that_is_not_2024_or_tepco_2023_is_held_not_decided():
    # CHUGOKU 2025 and TOHOKU 2025 carry migrate_028 spill membership: they are seeded held, and a held year with members passes both contracts
    block = MIG[MIG.index("-- 4b."):MIG.index("-- 5. the checks")]
    assert "lower(l.utility) || '_held', 'held'" in block and "whatever membership it has" in block
    s = spill_only()
    s["member_count"][("CHUGOKU", 2025)] = 59
    _p, c1, c33 = judged(s)
    assert c1 == [] and c33 == []
    s["declared"][("CHUGOKU", 2025)] = ("chugoku_explicit", "explicit_list")                              # the same year seeded decided is the mistake
    s["rule_kind"][("CHUGOKU", "chugoku_explicit")] = "explicit_list"
    s["input_years"].add(("CHUGOKU", 2025))                                                              # ... and its rows would then flow into the input
    assert ("CHUGOKU", 2025) in s["input_years"] and ("CHUGOKU", 2025) not in {k for k, (_r, kind) in sound()["declared"].items()}


def test_kyushu_january_to_march_rows_in_the_2023_partition_stay_in_the_input_because_everything_uses_the_views_year():
    # the Lead's trap: holding 'Kyushu 2023' by the physical partition year would drop FY2024 rows. The loaded years, the view's derived year,
    # and so the declaration join all use the same CASE; the migration states it and the rehearsal shows Kyushu 2024 unchanged.
    loaded = MIG[MIG.index("CREATE TEMP TABLE _m041_loaded"):MIG.index("-- 4. seed")]
    assert "THEN 2024" in loaded and "jisseki_local00_line_2024_09.csv" in loaded
    view = _view(MIG)
    assert view.count("THEN 2024") == 1 and "y.fiscal_year = f.fiscal_year" in view                      # the join is on the derived column of the inner select
    assert "never on the physical partition year" in MIG
