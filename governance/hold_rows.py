"""What every row that holds something back must carry (contract C34): a reason, a decider and an explicit fiscal year; and, once migrate_041 is applied,
a year declared in validation.flow_truth_year, and a rule description for every held year.

The Validator's ruling of 2026-10-24 (on migrate_029): new-year holds are written by a recorded script, and a later contract checks that every hold row has a
reason and a declared year. This file is that check's statements, one place for the contract and its tests. Each returns one number; zero is the pass.
Blank means nothing but whitespace (spaces, tabs, newlines, the full-width space U+3000): a reason of spaces is no reason. The earlier test, coalesce(reason,'') = '', let it through, and btrim
alone would too, since it strips spaces only.
"""

# migrate_029's per-device holds
BLANK = r"""SELECT count(*) FROM public_data.flow_input_hold
            WHERE coalesce(reason, '') ~ '^[\s\u3000]*$' OR coalesce(decided_by, '') ~ '^[\s\u3000]*$'"""
BAD_YEAR = """SELECT count(*) FROM public_data.flow_input_hold
               WHERE fiscal_year IS NULL OR fiscal_year NOT BETWEEN 2000 AND 2100"""
COUNT = "SELECT count(*) FROM public_data.flow_input_hold"
# after migrate_041: a hold names a year that is declared (any kind), and a held year's rule says why
UNDECLARED = """SELECT count(*) FROM public_data.flow_input_hold h
                 WHERE NOT EXISTS (SELECT 1 FROM validation.flow_truth_year y WHERE y.utility = h.utility AND y.fiscal_year = h.fiscal_year)"""
HELD_WITHOUT_WHY = r"""SELECT count(*) FROM validation.flow_truth_year y
                       JOIN validation.flow_truth_rule r ON r.utility = y.utility AND r.rule = y.rule AND r.kind = y.kind
                       WHERE y.kind = 'held' AND coalesce(r.description, '') ~ '^[\s\u3000]*$'"""
HELD_RULE_MISSING = """SELECT count(*) FROM validation.flow_truth_year y
                        WHERE y.kind = 'held' AND NOT EXISTS (SELECT 1 FROM validation.flow_truth_rule r
                                                              WHERE r.utility = y.utility AND r.rule = y.rule AND r.kind = y.kind)"""
DECLARATION_TABLE = "SELECT to_regclass('validation.flow_truth_year') IS NOT NULL"


def verdict(n_holds, blank, bad_year, undeclared=None, held_without_why=None, held_rule_missing=None):
    """(ok, detail). `undeclared`, `held_without_why` and `held_rule_missing` are None while migrate_041 is not applied: those parts are PENDING and say so."""
    parts = [f"held {n_holds}; without a reason or a decider {blank}; without an explicit year {bad_year}"]
    bad = [blank, bad_year]
    if undeclared is None:
        parts.append("year declaration PENDING (migrate_041 not applied)")
    else:
        parts.append(f"in a year nobody declared {undeclared}; held years whose rule says nothing {held_without_why}; held years without a rule {held_rule_missing}")
        bad += [undeclared, held_without_why, held_rule_missing]
    return all(str(b) == "0" for b in bad), "; ".join(parts)
