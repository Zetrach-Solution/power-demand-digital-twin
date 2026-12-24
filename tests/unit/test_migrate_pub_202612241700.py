"""db/pub/migrate_pub_202612241700_build_info_fiscal_year.sql: a build records its fiscal year in metadata.build_info (#1924). Read as text; nothing
runs against a database.

What is held here: the version is the newest of both databases and Flyway takes it; the file refuses any database but pgdt_pub, a table that already has
the column, and recorded runs whose net series is not 8,760 hours (the stop rule of the 2024 backfill); as the owner it adds the column, backfills 2024 and
sets NOT NULL, in that order, and changes no grant; the closing assertions read the column, the backfill and the build role's privileges back; the reversal
is written."""

import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402

FILE = PUB / "migrate_pub_202612241700_build_info_fiscal_year.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612242000 (#1974) came after it
    assert apply_pub.version_of(FILE) == "pub_202612241700" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612242000"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612241700) == 1 and max(v for v in versions if v < 202612241700) == 202612241600   # migrate_202612241600, the newest on main when written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612242000_retention_role.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_once_and_refuses_a_backfill_the_stored_series_contradict():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    refusal = FLAT[:FLAT.index("SET ROLE pub_owner;")]
    assert "column_name = 'fiscal_year'" in refusal
    assert "JOIN metadata.build_info b ON b.run_id = s.run_id WHERE length(s.net) <> 2 * 8760" in refusal and "string_agg(DISTINCT s.run_id" in refusal
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)


def test_as_the_owner_it_adds_the_column_backfills_2024_then_sets_not_null_and_grants_nothing():
    statements = [s for s in re.findall(r"(?m)^([A-Z]+(?: [A-Z]+)?)\b", CODE) if s in ("DO", "SET ROLE", "ALTER TABLE", "UPDATE", "RESET ROLE", "GRANT", "REVOKE")]
    assert statements == ["DO", "SET ROLE", "ALTER TABLE", "UPDATE", "ALTER TABLE", "RESET ROLE", "DO"]
    body = FLAT[FLAT.index("SET ROLE pub_owner;"):FLAT.index("RESET ROLE;")]
    assert body.index("ADD COLUMN fiscal_year integer;") < body.index("UPDATE metadata.build_info SET fiscal_year = 2024;") < body.index(
        "ALTER COLUMN fiscal_year SET NOT NULL;")
    assert "DEFAULT" not in body and "WHERE" not in body                       # every recorded row, and no default a later build could fall back on


def test_the_closing_assertions_read_the_column_and_the_grants_back_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    assert "is_nullable = 'NO'" in tail and "fiscal_year IS DISTINCT FROM 2024" in tail
    assert all(f"has_column_privilege('pub_build_w', 'metadata.build_info', 'fiscal_year', '{p}')" in tail for p in ("SELECT", "INSERT"))
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    assert "ALTER TABLE metadata.build_info DROP COLUMN fiscal_year;" in reversal


def test_the_committed_file_is_lf_and_ascii():
    assert b"\r" not in FILE.read_bytes() and SQL.isascii()
