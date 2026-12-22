"""migrate_202612221700 (three empty tables for the frozen snapshot of the Tokyo circuit tables, the engine's inputs rows 22 to 24; #1434) and the three
contracted models over them: what needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove the migration,
and the Lead's load and `dbt build` prove the rows. These tests hold each table's columns to the engine's own schema (substation_load.schemas) plus
the snapshot's two columns, keep the refusal and the preconditions first, grant the tables to dbt's layer role alone, keep each model a projection of
the latest snapshot granted to the engine's login alone on the prod target, and run the three models on a synthetic fixture of three invented rows
per table in DuckDB, through the engine's schema check. No row of the real snapshot is in this repository.
"""

import pathlib
import re
import sys

import duckdb
import yaml

from dt.registry import model_inputs as M
from substation_load import inputs

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
from test_dbt_project import retired_sensitivity  # noqa: E402

ID = "202612221700"
FILE = REPO / "db" / f"migrate_{ID}_tokyo_circuit_snapshot.sql"
SQL = FILE.read_text(encoding="utf-8")
GRANTS = yaml.safe_load((REPO / "dbt" / "grants.yml").read_text(encoding="utf-8"))
RECORD_ID = "7715257019992313899"          # the warehouse of record on ESI
MODELS_DIR = REPO / "dbt" / "models" / "engine_inputs" / "substation_load"
TABLES = ("tokyo_circuit_members", "tokyo_circuit_grades", "tokyo_circuit_connections")
SNAPSHOT = [("snapshot_version", "text", True), ("manifest_sha256", "text", True)]
ENGINE_SCHEMAS = {file.removesuffix(".parquet"): schema for _, file, schema in inputs.INPUT_FILES}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _tables():
    """{table: [(column, type, not null)]} from the file's CREATE TABLE statements."""
    out = {}
    for name, body in re.findall(r"CREATE TABLE public_data\.(\w+) \((.*?)\n\);", _code(SQL), re.S):
        cols = []
        for line in body.strip().splitlines():
            m = re.match(r"\s*(\w+)\s+(text|double precision)\b(.*?),?$", line)
            cols.append((m[1], m[2], "NOT NULL" in m[3]))
        out[name] = cols
    return out


def _expected(table):
    """The engine's columns of the file (Text: text not null; String: text; Float: double precision), then the snapshot's two."""
    cols = []
    for name, column in ENGINE_SCHEMAS[table].columns.items():
        kind = "double precision" if str(column.dtype) == "float64" else "text"
        cols.append((name, kind, not column.nullable))
    return cols + SNAPSHOT


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one():
    assert mer.refusals(SQL) == []


def test_its_version_is_unique_and_the_latest():
    # a later migration's pull request bounds this to the versions below its own: 202612221800 (#1502) came after it
    versions = [re.match(r"migrate_(\d+)_", p.name).group(1) for p in (REPO / "db").glob("migrate_*.sql")]
    assert versions.count(ID) == 1 and max((v for v in versions if int(v) < 202612221800), key=int) == ID


def test_the_committed_file_is_lf_and_has_no_placeholder():
    assert b"\r" not in FILE.read_bytes()
    assert "{" not in SQL and "}" not in SQL


def test_the_header_names_its_reversal_where_and_why():
    header = SQL[: SQL.index("-- 0. the refusal")]
    assert "-- Reversal: DROP TABLE public_data.tokyo_circuit_members, public_data.tokyo_circuit_grades, public_data.tokyo_circuit_connections;" in header
    for ref in ("#1434", "#1453", "84b97bf", "2026-10-09", "forbids reproduction", "pgdt_migrator cannot create a schema"):
        assert ref in header, ref


def test_the_refusal_comes_first_then_the_lock_timeout_then_the_preconditions():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first : first + 400] and RECORD_ID in code[first : first + 400]
    first_change = code.index("CREATE TABLE")
    assert first < code.index("SET LOCAL lock_timeout = '10s';") < first_change
    for message in ("the role pgdt_transform does not exist", "metadata.table_catalog does not exist", "cannot create in public_data",
                    "these tables exist already"):
        assert code.index(message) < first_change, message


def test_each_table_is_the_engines_file_and_the_snapshots_two_columns():
    tables = _tables()
    assert tuple(tables) == TABLES
    for table, cols in tables.items():
        assert cols == _expected(table), table
        # the migration's own assertion pins the same columns
        pinned = ",".join(f"{c} {t}{'!' if nn else ''}" for c, t, nn in cols)
        assert f"('public_data.{table}',\n       '{pinned}')" in SQL, table
    assert _code(SQL).count("CHECK (snapshot_version ~ '^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')") == 3
    assert _code(SQL).count("CHECK (manifest_sha256 ~ '^[0-9a-f]+$' AND length(manifest_sha256) = 64)") == 3


def test_it_creates_structure_only_and_grants_select_to_dbts_layer_role_alone():
    code = _code(SQL)
    assert "CREATE SCHEMA" not in code                                # pgdt_migrator cannot (#1453)
    assert re.findall(r"INSERT INTO ([\w.]+)", code) == ["metadata.table_catalog"]
    assert not re.search(r"\b(COPY|UPDATE|DELETE FROM|TRUNCATE)\b", code)
    grants = re.findall(r"^\s*GRANT ([^;]*);", code, re.M)
    assert grants == [f"SELECT ON {', '.join(f'public_data.{t}' for t in TABLES)} TO {GRANTS['layer_role']}"]
    assert "a table holds a row; this migration creates structure only" in code
    assert "a grant on a snapshot table is not pgdt_transform''s SELECT" in code


def test_grants_yml_declares_the_three_tables_under_the_migration_and_nothing_else():
    assert GRANTS["select_by_migration"][ID] == [f"public_data.{t}" for t in TABLES]
    for key in ("views_by_migration", "usage_by_migration", "policies_by_migration"):
        assert ID not in (GRANTS.get(key) or {}), key


def _source():
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (src,) = [s for s in sources if s["name"] == "reference"]
    return src


def test_the_source_is_reference_with_the_snapshots_limits_and_lab_catalogue_rows():
    src = _source()
    assert src["schema"] == "public_data" and src["meta"] == {"grant_migration": ID}
    for limit in ("5 distribution substations hang from no circuit", "37 circuits are held but not traced", "107 edges serve an unknown kind",
                  "coverage is Tokyo 66 kV only", "the reading cannot be rerun"):
        assert limit in src["description"], limit
    assert [t["name"] for t in src["tables"]] == list(TABLES)
    rows = re.search(r"INSERT INTO metadata\.table_catalog[^;]*;", _code(SQL)).group(0)
    for t, cols in zip(src["tables"], _tables().values(), strict=True):
        assert [c["name"] for c in t["columns"]] == [c for c, _, _ in cols], t["name"]
        # the internal value: never public, and not the NDA data. The rows are written with the retired value, which migrate_202612221800 rewrites (#1502)
        assert t["config"]["meta"] == {"sensitivity": "internal", "usage": "source", "owner": "platform", "update_freq": "once", "source": f"migrate_{ID}"}
        assert re.search(rf"\('public_data', '{t['name']}', 'once', 'source',\s*'[^']*(''[^']*)*',\s*'migrate_{ID}', '{retired_sensitivity()}', 'platform'\)", rows), t["name"]


def _properties():
    spec = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))["models"]
    return {m["name"]: m for m in spec if m["name"].removeprefix("substation_load_") in TABLES}


def test_each_model_is_the_engines_file_granted_to_the_engines_login_alone_on_prod():
    props = _properties()
    assert sorted(props) == sorted(f"substation_load_{t}" for t in TABLES)
    for name, m in props.items():
        table = name.removeprefix("substation_load_")
        assert m["config"]["meta"]["engine_input"] == f"{table}.parquet"
        assert [c["name"] for c in m["columns"]] == list(ENGINE_SCHEMAS[table].columns)
        assert m["config"]["grants"] == {"select": "{{ (['pgdt_engine'] if target.name == 'prod' else []) | as_native }}"}
    others = yaml.safe_load(M.MODELS_FILE.read_text(encoding="utf-8"))["models"]
    assert not [m["name"] for m in others if m["name"] not in props and (m.get("config") or {}).get("grants")]


def test_each_model_reads_only_its_snapshot_table_and_only_the_latest_version():
    for table in TABLES:
        query = re.sub(r"--[^\n]*", "", (MODELS_DIR / f"substation_load_{table}.sql").read_text(encoding="utf-8"))
        assert re.findall(r"\{\{\s*(\w+)\(([^)]*)\)\s*\}\}", query) == [("source", f"'reference', '{table}'")] * 2
        assert f"where snapshot_version = (select max(snapshot_version collate \"C\") from {{{{ source('reference', '{table}') }}}})" in query
        assert "*" not in query and "manifest_sha256" not in query


def test_no_row_of_the_snapshot_is_in_the_repository():
    """The diagrams' publisher forbids reproduction: no seed, fixture or data file of these tables (the amendment of #1434)."""
    for folder in ("dbt", "artifacts", "tests", "data", "docs"):
        root = REPO / folder
        if root.exists():
            hits = [p for p in root.rglob("*tokyo_circuit*") if p.suffix.lower() in {".csv", ".parquet", ".tsv", ".json", ".xlsx"}]
            assert not hits, hits


def _rendered(table):
    """The model's SQL with its source as the DuckDB table. DuckDB compares text byte by byte by default, as PostgreSQL's "C" does, so the
    collation is dropped."""
    query = (MODELS_DIR / f"substation_load_{table}.sql").read_text(encoding="utf-8")
    query = re.sub(r"\{\{\s*source\('reference', '(\w+)'\)\s*\}\}", r"\1", query)
    return query.replace(' collate "C"', "")


# Three invented rows per table: two of a newer snapshot and one of an older one, which the model must leave out.
SHA = "0" * 64
FIXTURE = {
    "tokyo_circuit_members": [("BUS-A", "Line 1", "SUB-X"), ("BUS-A", "Line 1", None), ("BUS-B", "Line 2", "SUB-Y")],
    "tokyo_circuit_grades": [("BUS-A", "Line 1", "to_substations", "confirmed"), ("BUS-B", "Line 2", "unknown", "held"),
                             ("BUS-A", "Line 1", "to_substations", "held")],
    "tokyo_circuit_connections": [("BUS-A", "Line 1", 0.0, None), ("BUS-B", "Line 2", 3.0, 1.0), ("BUS-A", "Line 1", 9.0, 9.0)],
}
VERSIONS = ["2026-10-09", "2026-10-09", "2026-01-01"]


def test_the_models_return_the_latest_snapshot_which_the_engines_schema_accepts():
    con = duckdb.connect()
    tables = _tables()
    for table in TABLES:
        cols = ", ".join(f'"{c}" {"DOUBLE" if t == "double precision" else "VARCHAR"}{" NOT NULL" if nn else ""}' for c, t, nn in tables[table])
        con.execute(f"CREATE TABLE {table} ({cols})")
        for row, version in zip(FIXTURE[table], VERSIONS, strict=True):
            con.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(tables[table]))})", [*row, version, SHA])
    models = {m.name: m for m in M.models()}
    for table in TABLES:
        model = models[f"substation_load_{table}"]
        frame = con.execute(_rendered(table)).df()
        assert list(frame.columns) == model.names, table
        assert len(frame) == 2, table                               # the older snapshot's row is left out
        typed = M._frame(M._table(frame, model, M._arrow_schema(model)))
        M._check(typed, ENGINE_SCHEMAS[table])                      # the engine's own check, as the export runs it
