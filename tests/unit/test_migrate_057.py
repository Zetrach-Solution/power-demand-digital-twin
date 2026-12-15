"""migrate_057 (what dbt_runner may read of public_data for the input coverage model: public_data.input_coverage): what needs no database.

The database side is not run here. These tests keep the committed file tied to what dbt/grants.yml says, keep the refusal, the lock timeout and the preconditions before the grant,
pin the one relation and SELECT alone, and keep the assertions that the role can neither execute the refresh function nor act as the view's owner.
"""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_057_dbt_input_coverage.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
SELECT = GRANTS["select_by_migration"]["057"]
REL = "public_data.input_coverage"
REFRESH = "public_data.refresh_input_coverage()"


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == []


def test_the_hash_the_ledger_records_is_the_hash_of_the_committed_lf_blob_on_an_lf_or_a_crlf_checkout():
    # the ledger (metadata.schema_migrations, up to Flyway's baseline) recorded the file's hash with CRLF read as LF, and .gitattributes keeps *.sql as text, so the committed blob is LF: the hash a GO names
    # (sha256 of the blob) is the ledger's on any checkout. The Windows runner checks *.sql out with CRLF, so the working file is normalised first, as the ledger does.
    norm = FILE.read_bytes().replace(b"\r\n", b"\n")
    assert b"\r" not in norm                                                                  # a lone CR would survive the ledger's normalisation
    assert re.search(r"^\*\.sql\s+text\s*$", (REPO / ".gitattributes").read_text(encoding="utf-8"), re.M)
    assert "{" not in SQL and "}" not in SQL                                                # every placeholder of the template was filled


def test_the_first_statement_refuses_any_server_but_the_development_one_and_the_preconditions_come_before_the_grant():
    code = _code(SQL)
    first = code.index("DO $$")
    assert "pg_control_system()" in code[first : first + 400] and "RAISE EXCEPTION" in code[first : first + 700]
    assert code[:first].strip() == ""
    grant = code.index("GRANT SELECT")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < code.index("PERFORM 1 FROM public_data.input_coverage LIMIT 1;") < grant
    assert code.index("the role dbt_runner does not exist") < grant
    assert code.index("has no USAGE on public_data") < grant
    assert code.index("does not exist yet") < grant
    assert code.index("is not the materialized view of migrate_054") < grant
    assert code.index("public_data.refresh_input_coverage() does not exist") < grant


def test_it_grants_select_on_the_one_relation_and_nothing_else():
    code = _code(SQL)
    assert SELECT == [REL]
    assert re.findall(r"GRANT USAGE", code) == []                                          # USAGE on public_data came from 030
    assert re.findall(r"GRANT (?!SELECT ON)\w+", code) == [] and len(re.findall(r"GRANT", code)) == 1
    statements = re.findall(r"^\s*([A-Z]+)\b", code, re.M)
    assert not set(statements) & {"REVOKE", "ALTER", "DROP", "CREATE", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFRESH", "COMMENT", "COPY"}      # grants only: no data change, no drop, no refresh
    assert "REFRESH MATERIALIZED" not in code and "INSERT INTO" not in code and "DELETE FROM" not in code
    start = code.index("GRANT SELECT ON")
    assert re.findall(r"[a-z_0-9]+\.[a-z_0-9]+", code[start : code.index("TO dbt_runner;", start)]) == [REL]
    assert "PUBLIC" not in code.split("-- 3. the assertions")[0]                          # and nothing to PUBLIC
    assert not (GRANTS.get("usage_by_migration") or {}).get("057") and "057" not in (GRANTS.get("views_by_migration") or {}) and "057" not in (GRANTS.get("policies_by_migration") or {})


def test_the_assertions_check_the_declared_relations_of_public_data_no_write_no_refresh_and_the_rows_as_the_role():
    code = _code(SQL)
    declared = sorted(set([t for t in GRANTS["select"] if t.startswith("public_data.")] + [t for m, rels in GRANTS["select_by_migration"].items() if m <= "057" for t in rels if t.startswith("public_data.")]))
    assert REL in declared and "public_data.flow_estimation_input" in declared
    pairs = re.findall(r"\('public_data', '([a-z_0-9]+)'\)", code)
    assert sorted(pairs) == sorted(t.split(".")[1] for t in declared)                      # the 'not declared' list is every public_data relation grants.yml grants, this one included
    assert "SET LOCAL ROLE dbt_runner" in code and "RESET ROLE" in code and "reads no row of it" in code      # readable, not only granted (migrate_048's lesson)
    assert "INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER" in code and "can create objects in public_data" in code
    assert f"has_function_privilege('dbt_runner', '{REFRESH}', 'EXECUTE')" in code            # the refresh stays pgdt_platform's (migrate_055)
    assert "pg_has_role('dbt_runner', c.relowner, 'USAGE')" in code                           # and the role cannot act as the owner, whom REFRESH needs
    assert "s NOT IN ('lab_data')" in code                                                 # the schema 047 opened by name is left out of the no-USAGE check, and only that one


def test_the_source_is_declared_once_as_an_internal_input_riding_057_and_left_the_undeclared_list():
    inputs = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    owning = [s for s in inputs if any(f"{s['schema']}.{t['name']}" == REL for t in s["tables"])]
    assert len(owning) == 1 and owning[0]["meta"] == {"grant_migration": "057"} and len(owning[0]["tables"]) == 1
    cols = [c["name"] for c in owning[0]["tables"][0]["columns"]]
    assert cols == ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at"]          # migrate_054's columns, in its order
    catalogue = yaml.safe_load((REPO / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))["sources"]
    assert not any(f"{s['schema']}.{t['name']}" == REL for s in catalogue for t in s["tables"])          # not a catalogue entry
    baseline = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["c43_undeclared_baseline"]
    assert "lab_database.public_data.input_coverage" not in baseline                                   # C43: a declared relation leaves the list in the same change


