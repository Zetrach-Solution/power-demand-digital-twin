"""db/pub/migrate_pub_202612212359_operating_capacity_names.sql: pub.station, pub.station_headroom and pub.headroom_load say operating_capacity_mw and
operating_capacity_source (#1452). Read as text; nothing runs against a database.

What is held here: the version is the newest; the file refuses any database but pgdt_pub, asserts the old columns and that no view or routine depends on them;
it renames exactly the six columns as pub_owner and nothing else; the Reversal is written out; the closing assertions read the new names, the old ones' absence
and pub.station's CHECK back.
"""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402

FILE = PUB / "migrate_pub_202612212359_operating_capacity_names.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
TABLES = ("pub.station", "pub.station_headroom", "pub.headroom_load")
RENAMES = [(t, old, f"operating_{old}") for t in TABLES for old in ("capacity_mw", "capacity_source")]


def test_the_version_is_the_newest_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612221200 (#1483) came after it
    assert apply_pub.version_of(FILE) == "pub_202612212359" == [v for v in map(apply_pub.version_of, apply_pub.files()) if v < "pub_202612221200"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) == above.index("migrate_pub_202612221200_product_text_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_on_the_old_columns_with_nothing_depending_on_them_and_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == ""
    assert "current_database() <> 'pgdt_pub'" in CODE[first : first + 400]
    pre = FLAT[: FLAT.index("SET ROLE pub_owner;")]
    assert "unnest(ARRAY['station', 'station_headroom', 'headroom_load']) t, unnest(ARRAY['capacity_mw', 'capacity_source']) c" in pre
    assert "pg_depend" in pre and "'pg_rewrite'::regclass, 'pg_proc'::regclass" in pre and "p.prosrc ~ '\\mcapacity_(mw|source)\\M'" in pre
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)


def test_it_renames_exactly_the_six_columns_as_their_owner():
    got = re.findall(r"(?m)^ALTER TABLE (\S+) RENAME COLUMN (\w+) TO (\w+);", CODE)
    assert got == RENAMES
    assert len(re.findall(r"(?m)^ALTER ", CODE)) == 6
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE") < FLAT.index("RESET ROLE;")
    for word in ("GRANT", "REVOKE", "DROP", "UPDATE pub", "INSERT", "CREATE"):
        assert word not in CODE, word


def test_the_reversal_renames_each_column_back():
    reversal = SQL[SQL.index("Reversal") :]
    for table, old, new in RENAMES:
        assert f"ALTER TABLE {table} RENAME COLUMN {new} TO {old};" in reversal


def test_the_closing_assertions_read_the_new_names_the_old_ones_absence_and_the_check_back():
    tail = FLAT[FLAT.index("RESET ROLE;") :]
    for fragment in ("unnest(ARRAY['operating_capacity_mw', 'operating_capacity_source']) c",
                     "CASE c WHEN 'operating_capacity_mw' THEN 'real' ELSE 'text' END",
                     "column_name IN ('capacity_mw', 'capacity_source')",
                     "LIKE '%operating_capacity_mw > %'"):
        assert fragment in tail, fragment
