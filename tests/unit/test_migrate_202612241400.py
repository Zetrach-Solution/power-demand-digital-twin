"""migrate_202612241400: EXECUTE on metadata.premake_fiscal_year_partitions moves from the login pgdt_platform to its layer role pgdt_ingest (#479, #1904).

Without a database: the house shape (the refusal first, lock_timeout before the move, preconditions before it and assertions after it), that its
version is the highest, that it grants exactly EXECUTE to pgdt_ingest and revokes exactly EXECUTE from pgdt_platform, and that it creates no role,
login or password.
"""

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
FILE = REPO / "db" / "migrate_202612241400_ingest_premake_execute.sql"
SQL = FILE.read_text(encoding="utf-8")
FN = "metadata.premake_fiscal_year_partitions(int, text)"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_migration_has_the_house_shape_and_its_number_is_the_highest():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == "" and "pg_control_system()" in code[first : first + 400]
    assert "7715257019992313899" in code[first : first + 400]
    grant = code.index("GRANT EXECUTE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("is a superuser") < grant
    assert code.index("does not own") < grant and code.index("m.inherit_option") < grant
    assert code.rindex("DO $$") > code.index("REVOKE EXECUTE") > grant                    # the assertions last
    assert "aclexplode(p.proacl)" in code and f"has_function_privilege('pgdt_platform', fn, 'EXECUTE')" in code
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)                          # no transaction control (plpgsql's BEGIN has no ;)
    assert "CREATE OR REPLACE FUNCTION" not in code                                        # the function body is left as it is
    numbers = sorted(int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql"))
    assert numbers[-1] == 202612241400 and numbers.count(202612241400) == 1
    assert "{" not in SQL and "}" not in SQL and b"\r" not in FILE.read_bytes()


def test_exactly_one_grant_to_the_layer_role_and_one_revoke_from_the_login():
    code = _code(SQL)
    assert re.findall(r"\bGRANT\b[^;]*;", code) == [f"GRANT EXECUTE ON FUNCTION {FN} TO pgdt_ingest;"]
    assert re.findall(r"\bREVOKE\b[^;]*;", code) == [f"REVOKE EXECUTE ON FUNCTION {FN} FROM pgdt_platform;"]


def test_it_creates_no_role_login_or_password():
    code = _code(SQL).upper()
    for word in ("CREATE ROLE", "PASSWORD", "LOGIN", "ALTER ROLE"):
        assert word not in code, word
