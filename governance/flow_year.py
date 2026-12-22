"""Which years of the measured flows have been decided (the Validator's ruling of 2026-10-24, section 4; #235-adjacent platform work).

`validation.flow_truth_year` holds one row per (utility, fiscal_year) that someone has decided: the rule that governs the year and its kind
(derived, explicit_list, empty, held). A year with no row is closed, not open: absence of membership rows never means "no answer key", it means
"undecided". This module is the judgement the contracts apply to what the database returns, kept free of the database so that a planted year
can be put in front of it in a unit test. The SQL that fetches the sets lives in check_contracts.py and is exercised in an Operator window.

`held` is a year decided to wait (for example a year of spill rows alone, with no honest rule yet): excluded from the input like an undeclared year,
replaced by the real rule later. A held year may keep membership rows it already has (evidence, not an answer key in use); it must not reach the input,
which C1 checks.

The year is the year the views give: Kyushu's January-March rows that sit in the FY2023 partition already count in 2024. A year that holds only
such rows (a spill-only year) is loaded all the same, and is counted here.
"""

NONEMPTY = ("derived", "explicit_list")
HELD = "held"
KINDS = NONEMPTY + ("empty", HELD)


def judge(loaded, declared, member_count, input_years, rule_kind=None):
    """Return {problem name: sorted list} for every way a year can be wrong; all lists empty means the years are sound.

    loaded        set of (utility, year): every year flow_measured holds a row for, as the views give the year (spill-only years included)
    declared      dict (utility, year) -> (rule, kind): the rows of validation.flow_truth_year
    member_count  dict (utility, year) -> number of devices in validation.flow_truth_membership
    input_years   set of (utility, year): the years flow_estimation_input returns a row for
    rule_kind     optional dict (utility, rule) -> kind from validation.flow_truth_rule; when given, a declaration must agree with it
    """
    out = {
        "input_undeclared": sorted(set(input_years) - set(declared)),
        "members_undeclared": sorted(k for k, n in member_count.items() if n and k not in declared),
        "empty_with_members": sorted(k for k, (_r, kind) in declared.items() if kind == "empty" and member_count.get(k, 0)),
        "nonempty_without_members": sorted(k for k, (_r, kind) in declared.items()
                                           if kind in NONEMPTY and k in loaded and not member_count.get(k, 0)),
        "held_in_input": sorted(k for k, (_r, kind) in declared.items() if kind == HELD and k in input_years),
        "unknown_kind": sorted(k for k, (_r, kind) in declared.items() if kind not in KINDS),
        "kind_disagrees_with_rule": [],
    }
    if rule_kind is not None:
        out["kind_disagrees_with_rule"] = sorted(k for k, (r, kind) in declared.items() if rule_kind.get((k[0], r)) != kind)
    return out


def bad(problems, names):
    """The (name, items) pairs among `names` that are not empty."""
    return [(n, problems[n]) for n in names if problems[n]]


def describe(problems, names):
    found = bad(problems, names)
    if not found:
        return "every year with members is declared; no empty year has members; every non-empty year loaded has members"
    return "; ".join(f"{n}: {[f'{u} {y}' for u, y in items]}" for n, items in found)


# which problems each contract answers for. A loaded year with no declaration is no fault: C1 keeps it out of the estimation input (#1511)
C1_NAMES = ("input_undeclared", "held_in_input")
C33_NAMES = ("members_undeclared", "empty_with_members", "nonempty_without_members", "unknown_kind",
             "kind_disagrees_with_rule")
