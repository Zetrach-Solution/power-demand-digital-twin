"""migrate_036 (reword the station_key column comment so the /dbt/ catalogue can carry it): what needs no database.

The database side is rehearsed on a throwaway copy and recorded in the pull request: the comment is replaced, still carries the
note about the 57 unresolved substations, and the closing assertion stops a comment that names the validation layer.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

SQL = (REPO / "db" / "migrate_036_station_key_comment.sql").read_text(encoding="utf-8")
M027 = (REPO / "db" / "migrate_027_grid_crosswalks.sql").read_text(encoding="utf-8")


def _code(sql):
    # whole-line comments only: the comment text itself contains " -- " inside its string
    return "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))


def _comment_text(code):
    i = code.index("COMMENT ON COLUMN grid.crosswalk_substation.station_key IS")
    j = code.index("';", i)
    return code[i:j].split("IS", 1)[1].strip().lstrip("'").replace("''", "'")


def test_it_changes_one_comment_and_nothing_else():
    code = _code(SQL)
    statements = [s.strip() for s in re.split(r";\s*(?:\n|$)", re.sub(r"DO \$\$.*?\$\$", "", code, flags=re.S)) if s.strip()]
    assert len(statements) == 1 and statements[0].startswith("COMMENT ON COLUMN grid.crosswalk_substation.station_key IS")
    assert not re.search(r"\b(COMMIT|ROLLBACK|INSERT|UPDATE|DELETE|ALTER|DROP|GRANT|REVOKE|CREATE)\b", code)


def test_the_new_comment_keeps_the_57_and_names_no_validation_object():
    text = _comment_text(_code(SQL))
    assert "57 of 6,105" in text and "56 TOHOKU, 1 KYUSHU" in text and "never dropped" in text
    assert "validation" not in text.lower() and "station_key_map" not in text


def test_the_reversal_restores_the_text_migrate_027_wrote():
    old = _comment_text(_code(M027))                            # migrate_027's own comment, read from the file
    assert old.startswith("validation.station_key_map (kind=master) key")
    reversal = [l for l in SQL.splitlines() if l.startswith("--     'validation.station_key_map")][0][len("--     '"):].rstrip()
    assert reversal.endswith("';")
    assert reversal[:-2].replace("''", "'") == old
    assert "DELETE FROM metadata.schema_migrations WHERE version = '036'" in SQL


def test_the_closing_assertion_checks_both_properties():
    assert "NOT LIKE '%57 of 6,105%'" in SQL and "ILIKE '%validation%'" in SQL
