"""migrate_202612241800: public_data.pv_capacity_commercial_cells, partitioned RANGE (fiscal_year), with public_data.pv_com_mesh_1km attached in
place as its FY2024 leaf (#1963).

Without a database: the house shape (the refusal first, lock_timeout, the preconditions before anything changes, the assertions last), that its
version appears once and the next one above it, if any, is 202612241900, that the leaf is attached in place (no DROP, no rename, no view recreated), that its rows and fingerprint are recorded
before and compared after, and that the one grant is grants.yml's.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
ID = "202612241800"
FILE = REPO / "db" / f"migrate_{ID}_pv_commercial_cells_by_year.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
PARENT = "public_data.pv_capacity_commercial_cells"
LEAF = "public_data.pv_com_mesh_1km"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_the_migration_has_the_house_shape_and_its_version_is_unique_and_followed_by_202612241900():
    code = _code(SQL)
    first = code.index("DO $$")
    assert (
        code[:first].strip() == ""
        and "pg_control_system()" in code[first : first + 400]
        and "7715257019992313899" in code[first : first + 400]
    )
    create = code.index(f"CREATE TABLE {PARENT}")
    assert (
        first
        < code.index("SET LOCAL lock_timeout = '10s';")
        < code.index("already has a fiscal_year column")
        < create
    )
    assert (
        code.index("set_config('pgdt.pv_com_before'")
        < create
        < code.index("ATTACH PARTITION")
        < code.rindex("DO $$")
    )
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", code)  # Flyway's one transaction
    numbers = sorted(
        int(re.match(r"migrate_(\d+)_", p.name).group(1))
        for p in (REPO / "db").glob("migrate_*.sql")
    )
    # Flyway runs with outOfOrder off: nothing may come between this version and the next one, #1973's 202612241900.
    later = [n for n in numbers if n > int(ID)]
    assert numbers.count(int(ID)) == 1 and (not later or min(later) == 202612241900)
    assert b"\r" not in FILE.read_bytes() and SQL.isascii()
    assert (
        f"-- Reversal: ALTER TABLE {PARENT} DETACH PARTITION {LEAF};" in SQL
        and "#1963" in SQL[:300]
    )


def test_the_leaf_is_attached_in_place_as_fy2024_and_nothing_is_dropped_or_renamed():
    code = _code(SQL)
    assert f"ALTER TABLE {PARENT} ATTACH PARTITION {LEAF} FOR VALUES FROM (2024) TO (2025);" in code
    assert (
        ") PARTITION BY RANGE (fiscal_year);" in code
        and "PRIMARY KEY (fiscal_year, mesh_1km)" in code
    )
    assert (
        "ADD COLUMN fiscal_year int NOT NULL DEFAULT 2024" in code
        and "ALTER COLUMN fiscal_year DROP DEFAULT" in code
    )
    assert not re.search(
        r"\bDROP\s+(TABLE|VIEW|MATERIALIZED|INDEX)\b|\bRENAME\b|\bCREATE\s+(OR\s+REPLACE\s+)?(MATERIALIZED\s+)?VIEW\b",
        code,
    )
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|COPY)\b", code)  # no row is written


def test_the_rows_and_fingerprint_are_compared_on_the_leaf_and_the_parents_fy2024():
    tail = _code(SQL)[_code(SQL).rindex("DO $$") :]
    fingerprint = "coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0)"
    assert _code(SQL).count(fingerprint) == 3
    assert f"FROM (SELECT mesh_1km, pv_com_kw, n_sites, source FROM {LEAF}) q" in tail
    assert (
        f"FROM (SELECT mesh_1km, pv_com_kw, n_sites, source FROM {PARENT} WHERE fiscal_year = 2024) q"
        in tail
    )
    assert (
        "the rows or the fingerprint of public_data.pv_com_mesh_1km moved" in tail
        and "FOR VALUES FROM (2024) TO (2025)" in tail
    )


def test_the_one_grant_is_grants_ymls():
    assert GRANTS["select_by_migration"][ID] == [PARENT]
    assert re.findall(r"^\s*GRANT ([^;]*);", _code(SQL), re.M) == [
        f"SELECT ON {PARENT} TO {GRANTS['layer_role']}"
    ]
    for key in ("views_by_migration", "usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key
