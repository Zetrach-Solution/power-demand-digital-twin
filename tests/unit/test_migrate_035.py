"""migrate_035 (public_data.input_coverage, the freshness page's "loaded" side): what needs no database.

The database side is rehearsed on a throwaway copy and recorded in the pull request: the view appears with the seven
columns, one row per utility and fiscal year, the catalog row says `reference`, and the closing assertion stops a wrong
column list.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

SQL = (REPO / "db" / "migrate_035_input_coverage.sql").read_text(encoding="utf-8")
COLUMNS = ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at"]


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _view():
    code = _code(SQL)
    i = code.index("CREATE OR REPLACE VIEW public_data.input_coverage")
    return code[i:code.index(";", i) + 1]


def test_the_view_has_exactly_the_agreed_columns_in_order():
    sel = _view()
    sel = sel[sel.index("SELECT") + len("SELECT"):sel.index("FROM")]
    names = [c.strip().split(" AS ")[-1].strip() for c in re.split(r",\s*(?![^()]*\))", sel) if c.strip()]
    assert names == COLUMNS
    assert "'" + ",".join(COLUMNS) + "'" in SQL                     # the closing assertion names the same list


def test_it_reads_the_estimation_input_view_and_nothing_else():
    view = _view()
    assert re.findall(r"(?:FROM|JOIN)\s+([a-z_]+\.[a-z_0-9]+)", view) == ["public_data.flow_estimation_input"]


def test_it_is_a_reference_row_and_the_view_is_closed_to_public():
    code = _code(SQL)
    assert "'reference'" in code and "evaluation_only" not in code and "'source'" not in code
    assert "REVOKE ALL ON public_data.input_coverage FROM PUBLIC" in code


def test_it_carries_no_transaction_control_and_names_its_reversal():
    code = _code(SQL)
    assert not re.search(r"\b(COMMIT|ROLLBACK)\b|\bBEGIN\s*;", code)       # the BEGIN inside the closing DO block is not control
    assert "Reversal: DROP VIEW public_data.input_coverage" in SQL


def test_the_default_privileges_of_public_data_are_taken_back_and_checked():
    """public_data's default privileges give researcher_rw and pi_admin writes on a new view; REVOKE ... FROM PUBLIC leaves them."""
    code = _code(SQL)
    assert "FOREACH r IN ARRAY ARRAY['researcher_rw', 'pi_admin']" in code
    assert "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public_data.input_coverage FROM %I" in code
    guard = code[code.index("DECLARE writers text"):]
    assert "a.grantee <> c.relowner" in guard and "'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE'" in guard
    assert "RAISE EXCEPTION 'migrate_035: public_data.input_coverage grants a write" in guard
    assert code.index("REVOKE INSERT, UPDATE") > code.index("REVOKE ALL ON public_data.input_coverage FROM PUBLIC")
    assert code.index("DECLARE writers text") < code.index("INSERT INTO metadata.table_catalog")     # the guard stops it before the catalog row
