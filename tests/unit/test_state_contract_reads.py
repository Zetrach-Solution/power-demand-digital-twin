"""The state contracts' reads of the estimation input and of the measured years: their shape, held in the runner's source.

C1, C33 and C34 judge the estimation input, a view whose fiscal_year is a CASE (Kyushu's spill rows), so no filter on it prunes a partition and every read of it scans all
of flow_measured. They share one read in C1's section, one hash aggregate over the view itself. C2's FY2024 fill rate, the one part that counted hours, is the dbt test
dbt/tests/contracts/c02_*.sql (#492). C1's measured years come from a skip scan of the primary key, not from every row. The equality of old and new results was proved on the warehouse
(the pull request that made the change); these tests keep the source from drifting back, and run the read's builder without a database.
"""
import ast
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import contract_scope as cs  # noqa: E402

from dt.db import sql  # noqa: E402

SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
SECTIONS = {cid: "\n".join(SRC.split("\n")[a - 1:b]) for cid, a, b in cs.sections(SRC)}
STATE = {cid: SECTIONS[cid] for cid in cs.STATE_CONTRACTS}
VIEW = "FROM public_data.flow_estimation_input"


def _builder():
    """The runner's _input_read, with the two fragments it reads, executed alone: no database, no runner. The fragments are psycopg.sql compositions (#345);
    the year rule is returned as the text the server receives."""
    ns = {"_sql": sql}
    for node in ast.parse(SRC).body:
        names = {t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)} | {getattr(node, "name", "")}
        if names & {"_KY_SPILL", "_KY", "_input_read"}:
            exec(compile(ast.Module([node], []), "check_contracts.py", "exec"), ns)
    return ns["_input_read"], ns["_KY"].as_string()


def test_no_state_contract_counts_distinct_values():
    for cid, text in STATE.items():
        code = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith("#"))
        assert "count(DISTINCT" not in code, cid                                    # a sort per group, single-threaded: groups are counted instead


def test_c1_reads_the_view_once_for_three_contracts_and_copies_none_of_its_rules():
    assert SECTIONS["C1"].count("q(_input_read(") == 1
    read, _ky = _builder()
    sql = read()
    assert sql.count(VIEW) == 1                                                     # the view itself, read once
    for rule in ("flow_truth_year", "NOT EXISTS", "is_lt_truth"):                    # its exclusions stay in the view: a copy here would check the ledger against itself
        assert rule not in sql, rule
    assert "SELECT utility, fiscal_year, equipment_id FROM public_data.flow_estimation_input GROUP BY 1, 2, 3" in sql      # one group per area, year and device, one hash
    # the view is named in the state sections only there: C1's flag branch for a warehouse without the ledger is gone with migrate_028's gate (#1761)
    assert sum(t.count(VIEW) for t in STATE.values()) == 1
    assert "is_lt_truth" not in "\n".join(line for line in SECTIONS["C1"].split("\n") if not line.lstrip().startswith("#"))


def test_c1_measured_years_come_from_a_skip_scan_with_the_spill_rule_not_from_every_row():
    c1 = SECTIONS["C1"]
    assert "WITH RECURSIVE p AS" in c1 and "ORDER BY 1, 2 LIMIT 1" in c1
    assert "({_KY_SPILL}) IS NOT TRUE" in c1 and "SELECT 'KYUSHU', 2024 WHERE EXISTS (SELECT 1 FROM public_data.flow_measured WHERE {_KY_SPILL})" in c1
    assert "SELECT DISTINCT utility, {_KY} FROM public_data.flow_measured" not in c1
    _read, ky = _builder()
    assert ky.startswith("CASE WHEN utility = 'KYUSHU' AND source_file IN (") and ky.endswith(" THEN 2024 ELSE fiscal_year END")


def test_the_read_counts_no_hour_because_c2_left_the_runner_for_dbt():
    """C2's FY2024 fill rate was the one part of the read that counted rows under their hour. It is the dbt test c02_*.sql now (#492), so the read groups devices alone."""
    sql = _builder()[0]()
    assert "'fill'" not in sql and "LATERAL" not in sql and "per = " not in sql and "i.ts" not in sql
    assert "C2" not in SECTIONS and (REPO / "dbt" / "tests" / "contracts" / "c02_fy2024_fill_rate_is_at_least_99_5_in_ten_areas.sql").is_file()


def test_c33_leak_is_members_in_the_read_that_are_measured_devices():
    c33 = SECTIONS["C33"]
    assert VIEW not in c33 and '_leak = str(_input_n["leak"])' in c33
    read, ky = _builder()
    sql = read()
    assert "SELECT 'leak'" in sql and f"AND {ky} = g.fiscal_year" in sql and "FROM public_data.flow_measured k WHERE k.utility = g.utility" in sql


def test_c34_reach_is_held_devices_in_the_read():
    c34 = SECTIONS["C34"]
    assert VIEW not in c34 and '_h_reach = str(_input_n["hold"])' in c34
    assert "JOIN public_data.flow_input_hold h USING (utility, fiscal_year, equipment_id)" in _builder()[0]()


def test_the_read_holds_every_part_on_every_run():
    """Every target is past 028 and 041 (#1761): the read asks no catalogue whether the ledger or the hold table exists, and always holds all four parts."""
    read, _ky = _builder()
    sql = read()
    for part in ("SELECT 'year'::text", "SELECT 'member'", "SELECT 'leak'", "SELECT 'hold'"):
        assert part in sql, part
    assert "to_regclass" not in sql
    for cid, text in STATE.items():                                                 # C42's probe of its own residual table is not a migration gate and stays
        assert "to_regclass" not in text and "schema_migrations" not in text, cid


def test_a_cut_that_keeps_c33_or_c34_keeps_the_read():
    deps = cs.dependencies(SRC, cs.sections(SRC))
    for cid in ("C33", "C34"):
        assert "C1" in deps[cid], cid
