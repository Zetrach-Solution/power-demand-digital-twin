"""db/pub/migrate_pub_202612221801_sensitivity_internal.sql: pgdt_pub's catalogue calls its internal class internal (the expand step, #1502). Read as
text; nothing runs against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub and a second run; its CHECK keeps the
retired value beside internal for one release; it rewrites every row that holds it as pub_owner and nothing else; it ends on the assertion that none
is left; the Reversal is written out. The retired value is read from the naming registry, never spelled here.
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
from test_dbt_project import retired_sensitivity  # noqa: E402

FILE = PUB / "migrate_pub_202612221801_sensitivity_internal.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())
RETIRED = retired_sensitivity()


def test_the_version_is_the_newest_below_the_station_roster_build_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612222000 (#1524) came after it
    assert apply_pub.version_of(FILE) == "pub_202612221801" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612222000"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(FILE.name) == above.index("migrate_pub_202612222000_station_roster_build.sql") - 1 and migrate.TARGETS["pub"]["pattern"].match(FILE.name)
    warehouse = [int(re.match(r"migrate_(\d+)_", p.name)[1]) for p in (REPO / "db").glob("migrate_*.sql")]
    # above the warehouse's too (outOfOrder = false), but for the later ones: 202612222100 (#1542) came after it
    assert max(n for n in warehouse if n < 202612222100) < 202612221801


def test_it_runs_only_in_pgdt_pub_once_and_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first : first + 300]
    pre = FLAT[: FLAT.index("SET ROLE pub_owner;")]
    assert "has no CHECK named table_catalog_sensitivity_check" in pre and "already accepts internal" in pre
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE)


def test_the_check_accepts_internal_beside_the_retired_value_for_one_release_and_the_rows_are_rewritten_as_the_owner():
    m = re.search(r"ADD CONSTRAINT table_catalog_sensitivity_check CHECK \(sensitivity IN \(([^)]*)\)\)", FLAT)
    assert re.findall(r"'([^']*)'", m[1]) == ["public", "internal", RETIRED]
    update = f"UPDATE metadata.table_catalog SET sensitivity = 'internal' WHERE sensitivity = '{RETIRED}';"
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("ALTER TABLE metadata.table_catalog") < FLAT.index(update) < FLAT.index("RESET ROLE;")
    assert len(re.findall(r"(?m)^(ALTER|UPDATE) ", CODE)) == 2
    for word in ("GRANT", "REVOKE", "DROP TABLE", "INSERT", "DELETE", "CREATE"):
        assert word not in CODE, word


def test_it_ends_on_the_assertion_that_no_row_holds_the_retired_value():
    tail = FLAT[FLAT.index("RESET ROLE;") :]
    assert f"IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE sensitivity = '{RETIRED}') THEN" in tail and "LIKE '%''internal''%'" in tail


def test_the_reversal_rewrites_the_rows_back_before_the_old_check():
    reversal = " ".join(line.removeprefix("--").strip() for line in SQL[SQL.index("-- Reversal:") :].splitlines() if line.startswith("--"))
    back = f"UPDATE metadata.table_catalog SET sensitivity = '{RETIRED}' WHERE sensitivity = 'internal';"
    old = f"CHECK (sensitivity IN ('public','{RETIRED}'))"
    assert back in reversal and old in reversal and reversal.index(back) < reversal.index(old)
