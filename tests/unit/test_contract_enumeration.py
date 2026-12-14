"""C28 enumerates tables through pg_class, so the count does not depend on the role that runs it.

information_schema.tables lists only what the current role can use. As pgdt_platform (the default role since Zetrach-Solution/power-grid-dt-history#183)
a contract that enumerated through it saw none of the tables the role holds no grant on, and passed: a check that quietly
looked at nothing. The static tests hold the runner and C28's dbt test (dbt/tests/contracts/c28_*.sql, its only form since #941) to pg_class; the throwaway test proves the counts agree between the
owner and the default role (skipped unless PGDT_THROWAWAY_CONTAINER names a pgdt_ throwaway; it creates its table
inside a transaction and rolls back).
"""
import os
import pathlib
import re
import subprocess
import uuid

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")


def _code_lines(src):
    return [l for l in src.splitlines() if not l.lstrip().startswith("#")]


def test_no_contract_enumerates_tables_through_the_information_schema():
    hits = [l.strip() for l in _code_lines(SRC) if "information_schema.tables" in l]
    assert hits == [], hits


def test_c28_uses_pg_class_with_the_relkinds_the_old_query_covered():
    # C28 is a dbt test since #941 (#492): its only form is the file below, which reads the catalogue through canonical.v_table_classification
    c28 = re.sub(r"--[^\n]*", "", (REPO / "dbt" / "tests" / "contracts" / "c28_publication_tables_are_classified.sql").read_text(encoding="utf-8"))
    assert "from pg_catalog.pg_class c" in c28 and "information_schema" not in c28
    assert "c.relkind in ('r', 'p')" in c28
    assert "n.nspname in ('{{ source('canonical_catalog', 'v_table_classification').schema }}', 'release')" in c28


def _psql(container, sql):
    p = subprocess.run(["docker", "exec", "-i", container, "psql", "-U", "postgres", "-d", "lab_database", "-v", "ON_ERROR_STOP=1", "-q", "-At"],
                       input=sql.encode("utf-8"), capture_output=True, timeout=120)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    return p.stdout.decode("utf-8").split()


@pytest.mark.skipif(not re.fullmatch(r"pgdt_[a-z0-9_]+", os.environ.get("PGDT_THROWAWAY_CONTAINER", "")),
                    reason="needs PGDT_THROWAWAY_CONTAINER=<a pgdt_ throwaway>")
def test_the_count_is_the_same_for_the_owner_and_for_the_default_role():
    c = os.environ["PGDT_THROWAWAY_CONTAINER"]
    q28 = "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='canonical' AND c.relkind IN ('r','p');"
    tok = uuid.uuid4().hex[:8]                  # two copies of this test must not share a name (test_db_test_isolation)
    # migrate_018's default privileges give pgdt_platform SELECT on every new table in canonical, so the grant is taken back by name too:
    # the planted table is one the default role holds no privilege on, the case the information schema hides
    plant = (f"BEGIN; CREATE TABLE canonical.zz_planted_{tok} (x int); "
             f"REVOKE ALL ON canonical.zz_planted_{tok} FROM PUBLIC, pgdt_platform; ")
    before = _psql(c, "BEGIN; " + q28 + "ROLLBACK;")
    owner = _psql(c, plant + q28 + "ROLLBACK;")
    default = _psql(c, plant + "SET LOCAL ROLE pgdt_platform; " + q28 + "ROLLBACK;")
    assert int(owner[0]) == int(before[0]) + 1, (before, owner)       # the owner's count holds the planted table
    assert default == owner, (owner, default)                         # and the default role's count is the same
    # and the old query is what hid it: the information schema, run as the default role, does not see the planted table
    old = _psql(c, plant + "SET LOCAL ROLE pgdt_platform; SELECT count(*) FROM information_schema.tables "
                f"WHERE table_schema='canonical' AND table_name='zz_planted_{tok}'; ROLLBACK;")
    assert old == ["0"], old
