"""migrate_028 (decision 0020, IWA-W1): what can be checked without a database.

The database side is proved on a full-size throwaway copy (the write-window rehearsal); these tests hold
what the file itself must keep true: it can be rehearsed in a rolled-back transaction, every usage it
declares is one the check constraint allows, the views keep their columns, and the rollback file really
is the previous definition.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

MIG = REPO / "db" / "migrate_028_usage_and_truth_membership.sql"
ROLLBACK = REPO / "db" / "rollback" / "028_views_before.sql"
SQL = MIG.read_text(encoding="utf-8")


def _catalog_usage():
    """(schema.table -> usage) as the migration declares it: the INSERT's VALUES and the UPDATE's."""
    use = {}
    ins = SQL[SQL.index("INSERT INTO metadata.table_catalog"):SQL.index("-- rows that already existed")]
    for m in re.finditer(r"\('(\w+)',\s*'(\w+)',\s*'[^']*',\s*'(?:public|lab|proprietary)',\s*'(\w+)'\)", ins):
        use[f"{m.group(1)}.{m.group(2)}"] = m.group(3)
    upd = SQL[SQL.index("-- rows that already existed"):SQL.index("-- 4. the two views")]
    for m in re.finditer(r"\('(\w+)',\s*'(\w+)',\s*'(\w+)'\)", upd):
        use[f"{m.group(1)}.{m.group(2)}"] = m.group(3)
    return use


def test_every_usage_is_one_the_check_constraint_allows():
    allowed = set(re.search(r"usage IN \(([^)]*)\)", SQL).group(1).replace("'", "").replace(" ", "").split(","))
    assert set(_catalog_usage().values()) <= allowed


def test_the_flow_base_table_is_a_source_and_the_input_view_an_estimation_input():
    use = _catalog_usage()
    assert use["public_data.flow_measured"] == "source"
    assert use["public_data.flow_estimation_input"] == "estimation_input"
    assert use["validation.flow_truth_membership"] == "evaluation_only"


def _view_columns(sql, view):
    body = sql[sql.index(f"CREATE OR REPLACE VIEW {view} AS"):]
    sel = body[body.index("SELECT") : body.index("FROM")]
    return [c.strip().split(" AS ")[-1].split(".")[-1] for c in re.split(r",\s*(?![^()]*\))", sel[len("SELECT"):]) if c.strip()]


def _old_columns(sql, view):
    body = sql[sql.index(f"CREATE OR REPLACE VIEW {view} AS"):]
    body = body[:body.index("WHERE")]
    flat = re.sub(r"CASE.*?END AS (\w+)", r"\1", body, flags=re.S)       # the two CASE columns
    flat = flat[flat.index("SELECT") + len("SELECT"):flat.index("FROM public_data.flow_measured")]
    return [c.strip() for c in flat.split(",") if c.strip()]


def test_the_views_keep_their_columns_so_no_reader_changes():
    rb = ROLLBACK.read_text(encoding="utf-8")
    for view in ("validation.flow_lt_truth", "public_data.flow_estimation_input"):
        old = _old_columns(rb, view)
        assert len(old) == 18 and old[-1] == "is_lt_truth", (view, old)
        new = _view_columns(SQL, view)
        assert new == old, (view, new, old)


def test_the_views_read_the_membership_and_no_longer_the_flag():
    for view in ("validation.flow_lt_truth", "public_data.flow_estimation_input"):
        body = SQL[SQL.index(f"CREATE OR REPLACE VIEW {view} AS"):]
        body = body[:body.index(";")]
        assert "validation.flow_truth_membership" in body
        assert not re.search(r"\bis_lt_truth\b(?!\s*$)", body.replace("AS is_lt_truth", "")), view


def test_the_rollback_restores_the_flag_reading_definitions_and_is_not_a_migration():
    rb = ROLLBACK.read_text(encoding="utf-8")
    assert "WHERE is_lt_truth;" in rb and "WHERE NOT is_lt_truth;" in rb
    assert not re.match(r"migrate_\d+", ROLLBACK.name)          # Flyway reads db/migrate_*.sql only (db/flyway/migrate.py)
    assert ROLLBACK.parent.name == "rollback"


def test_nothing_is_switched_before_the_membership_has_been_proved_equal_to_the_flag():
    assert SQL.index("does not reproduce the flag") < SQL.index("CREATE OR REPLACE VIEW validation.flow_lt_truth")


def test_the_new_tables_are_revoked_from_public_and_follow_decision_0003():
    assert "REVOKE ALL ON validation.flow_truth_rule, validation.flow_truth_membership FROM PUBLIC;" in SQL
    assert "FROM pgdt_estimation" not in SQL      # decision 0003: the role reads all of validation (check_role_grants)
