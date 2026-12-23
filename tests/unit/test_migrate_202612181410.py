"""migrate_202612181410 (the estimate's calibration step reads as pgdt_engine: TEPCO's truth through one TEPCO-only view, and SELECT on what
dt/training/p0_phantom_lf.py reads beyond migrate_080; #479 slice 1): what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests keep
the file in the form both run, keep the refusal, the lock timeout and the preconditions first, hold the grants to the step's own reads and to pgdt_engine
alone, keep the view TEPCO-only and a security_barrier view, keep the closing assertions, and tie the migration to the module, which reads the view only in a later change.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
from renamed_relations import forward  # noqa: E402
from test_migrate_080 import _python_code  # noqa: E402

FILE = REPO / "db" / "migrate_202612181410_engine_calibration_reads.sql"
SQL = FILE.read_text(encoding="utf-8")
VERSION = "202612181410"
M080 = (REPO / "db" / "migrate_080_engine_role.sql").read_text(encoding="utf-8")
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
WINDOWS_ID = "7652183840304943142"         # the retired Windows server: no new migration is pinned to it
VIEW = "validation.v_tepco_truth_key"
BRIDGE = "validation.station_key_map"
# p0_phantom_lf.py and the modules of this repository it imports: regen_check, derived, and the v6_5 engine through qdf
CLOSURE = ["dt/training/p0_phantom_lf.py", "dt/training/regen_check.py", "dt/registry/derived.py", "dt/engine/estimate/v6_5/__init__.py",
           "dt/engine/estimate/v6_5/engine.py"]
# The warehouse's schemas, from the catalogue facts the repository keeps: every schema governance/policies/layering.yaml declares or plans, and every
# schema dbt/grants.yml keeps dbt out of (no_access). A relation is any schema.relation token whose schema is one of them; the lookahead finds a token
# at every word boundary, so one inside a longer dotted name is found too.
_LAYERING = yaml.safe_load((REPO / "governance" / "policies" / "layering.yaml").read_text(encoding="utf-8"))
SCHEMAS = set(_LAYERING["schemas"]) | set(_LAYERING.get("future") or {}) \
    | set(yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))["no_access"])
_TOKEN = re.compile(r"(?=\b([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)\b)")
_GRANT = re.compile(r"^GRANT (SELECT|USAGE) ON (?:SCHEMA )?([\w.]+) TO (\w+);", re.M)


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _header():
    return SQL[: SQL.index("-- 0. the refusal")]


def _granted(sql, priv="SELECT"):
    return {rel for p, rel, _ in _GRANT.findall(_code(sql)) if p == priv}


def _relations(text):
    """Every schema.relation token of the text whose schema is one of the warehouse's."""
    return {f"{schema}.{rel}" for schema, rel in _TOKEN.findall(text) if schema in SCHEMAS}


def test_the_schema_list_holds_every_schema_the_two_migrations_grant_on():
    granted = _granted(SQL) | _granted(M080) | _granted(SQL, "USAGE") | _granted(M080, "USAGE")
    assert granted and {rel.split(".")[0] for rel in granted} <= SCHEMAS
    assert {"public_data", "canonical", "metadata", "validation", "grid", "proprietary"} <= SCHEMAS
    assert _relations("x.validation.station_key_map, re.compile, self.grid") == {"validation.station_key_map"}


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert not re.search(r"^\s*(BEGIN|COMMIT|ROLLBACK)\s*;", _code(SQL), re.M | re.I)


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a version below one already applied is skipped and fails validation. The version sorts after
    # 202612181400, the latest on main when it was rebased, and no file may take a version between the two
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and max(n for n in numbers if n < int(VERSION)) == 202612181400


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert RECORD_ID in code[first : first + 400] and WINDOWS_ID not in SQL
    lock = code.index("SET LOCAL lock_timeout = '10s';")
    assert code[code.index("END $$;", first) + len("END $$;") : lock].strip() == ""            # the second statement
    change = code.index("CREATE VIEW")
    for message in ("these roles do not exist", "these relations do not exist", "lacks the columns the view is written for",
                    "already exists; this migration never replaces a view", "cannot create in validation",
                    "cannot grant SELECT on", "pgdt_engine cannot read what migrate_080 gives the step"):
        assert lock < code.index(message) < change, message


def test_the_view_is_tepco_truth_only_and_a_security_barrier_view():
    code = _code(SQL)
    view = code[code.index(f"CREATE VIEW {VIEW}") :]
    view = " ".join(view[: view.index(";")].split())
    assert view == (f"CREATE VIEW {VIEW} WITH (security_barrier) AS SELECT utility, kind, src_name, key FROM validation.station_key_map "
                    "WHERE utility = 'TEPCO' AND kind = 'truth'")
    assert "REVOKE ALL ON validation.v_tepco_truth_key FROM %s" in code                         # every default grant stripped but the owner's
    assert "security_barrier=true" in code and "'pgdt_migrator'::regrole" in code


def test_every_grant_is_to_pgdt_engine_and_names_the_module_that_reads_it():
    code = _code(SQL)
    grants = re.findall(r"^\s*GRANT\b[^;]*;", code, re.M)
    assert grants and all(re.search(r"\bTO pgdt_engine;$", g) for g in grants), grants
    assert not re.search(r"\bGRANT\s+ALL\b|WITH GRANT OPTION TO|\bPUBLIC\b\s*;", code)
    for line in SQL.splitlines():
        if line.startswith("GRANT "):
            assert re.search(r"-- .*\bdt/[\w/]+\.py\b", line), line
    assert "CREATE POLICY" not in code and "ENABLE ROW LEVEL SECURITY" not in code.upper()
    assert not re.search(r"\bGRANT\s+[A-Z, ]*\b(INSERT|UPDATE|DELETE|TRUNCATE|CREATE)\b", code)


def _as_engine(relations):
    """What the step reads once its truth queries read the view: the bridge's place is the view's (the later change of #479 slice 1)."""
    return relations - {BRIDGE} | ({VIEW} if BRIDGE in relations else set())


def test_the_read_list_is_the_codes():
    """Every relation the step's SQL names is granted to pgdt_engine here or by migrate_080, and this file grants nothing the step does not read."""
    read = set()
    for path in CLOSURE:
        read |= _relations(_python_code(path))
    read = _as_engine(read)
    mine, theirs = _granted(SQL), forward(_granted(M080))                                      # 080's grants under today's names
    assert read <= mine | theirs, sorted(read - mine - theirs)
    assert mine <= read and mine == {"validation.tepco_bank_fy2024_full", VIEW, "public_data.area_demand_by_voltage"}
    assert not mine & theirs                                                                   # 080's grants are asserted, not granted again
    assert _granted(SQL, "USAGE") == {"validation"}
    declared = re.findall(r"[(]'([a-z_0-9.]+)'[)]", _code(SQL)[_code(SQL).index("m202612181410_step_reads (rel)") :].split(";")[0])
    p0 = _as_engine(_relations(_python_code("dt/training/p0_phantom_lf.py")))
    assert set(declared) == p0                                                                 # the assertions hold the step's own list


def test_nothing_reads_the_view_until_it_is_applied():
    """The reader change merges after the migration is applied (review of #1234): the step still reads the bridge, as pgdt_platform."""
    code = _python_code("dt/training/p0_phantom_lf.py")
    assert VIEW not in code and code.count(BRIDGE) == 4                                       # the two truth queries, each joined twice
    dag = (REPO / "orchestration" / "dags" / "pgdt_pipeline.py").read_text(encoding="utf-8")
    assert VIEW not in dag and "migrate_202612181410" not in dag


def test_the_header_carries_the_reversal_the_decision_and_which_answer():
    header = _header()
    assert "Reversal: REVOKE SELECT ON validation.tepco_bank_fy2024_full, public_data.area_demand_by_voltage FROM pgdt_engine;" in header
    assert "REVOKE USAGE ON SCHEMA validation FROM pgdt_engine;" in header and f"DROP VIEW {VIEW};" in header
    assert re.findall(r"history row for (\d+)", header) == [VERSION]
    assert "DECISION: area_demand_by_voltage" in header and "implements the default: SELECT on the whole relation" in header
    assert "decision 0075" in header and "#479" in header
    marked = [line for line in SQL.splitlines() if "DECISION: area_demand_by_voltage" in line and not line.startswith("--")]
    assert len(marked) == 1 and marked[0].startswith("GRANT SELECT ON public_data.area_demand_by_voltage TO pgdt_engine;")


def test_the_closing_assertions_are_there():
    code = _code(SQL.split("-- 5. the assertions")[1])
    for message in ("cannot read what the calibration step reads", "cannot use the schema validation",
                    "can read the whole naming bridge validation.station_key_map", "can read other relations of validation",
                    "can write more than the estimate writes", "can create objects in",
                    "holds a privilege on the schema proprietary", "holds a privilege on relations in proprietary",
                    "does not hold exactly the TEPCO truth rows", "is not a security_barrier view owned by pgdt_migrator",
                    "pgdt_engine is a member of a role", "is granted to more than pgdt_engine",
                    "as pgdt_engine validation.v_tepco_truth_key has", "as pgdt_engine validation.station_key_map was not refused"):
        assert message in code, message
    assert "EXCEPT ALL" in code and "insufficient_privilege" in code
    grant = code.index("GRANT pgdt_engine TO %I WITH INHERIT FALSE, SET TRUE")
    assert grant < code.index("SET LOCAL ROLE pgdt_engine;") < code.index("RESET ROLE;") < code.index("REVOKE pgdt_engine FROM %I")


def test_the_temporary_objects_are_dropped_at_the_end():
    code = _code(SQL)
    made = re.findall(r"CREATE TEMP VIEW (\w+)", code)
    tail = code[code.index("DROP VIEW m202612181410_") :]
    assert made and all(re.search(rf"\b{name}\b", tail) for name in made)
