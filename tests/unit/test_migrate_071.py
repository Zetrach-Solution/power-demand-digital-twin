"""migrate_071 (canonical.source_catalog becomes a view over the prod target's build of the dbt seed, dbt_prod.source_catalog), its rollback file and the
seed itself: what needs no database.

The database side is not run here. These tests keep the refusal, the lock timeout and every precondition before the DROP, the guard (the seed and the
builder's table equal on all eight columns both ways but for six named cells, each of which must differ, at the pinned count), pin the one view the swap creates to the builder's eight columns over dbt_prod,
keep the seed's types (a full refresh rebuilds the reader view dbt builds over it, models/reader_views/), keep the seed's ids the ones the register's src_* columns hold, and keep the
builder from writing the table again.
"""

import csv
import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402

FILE = REPO / "db" / "migrate_071_source_catalog_from_dbt_prod.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / "071_source_catalog_from_dbt_prod_before.sql"
SEED = REPO / "dbt" / "seeds" / "source_catalog.csv"
SEED_YML = REPO / "dbt" / "seeds" / "source_catalog.yml"
BUILDER = REPO / "dt" / "foundation" / "build_canonical_roster.py"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
COLUMNS = ["source_id", "kind", "title", "publisher", "doc_date", "url", "local_path", "note"]
TYPED = "source_id text, kind text, title text, publisher text, doc_date date, url text, local_path text, note text"   # the builder's CREATE TABLE
AGATE_NULLS = {"", "na", "n/a", "none", "null", "."}      # what agate, which dbt loads a seed with, reads as NULL in a text column


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _norm(text):
    return re.sub(r"\s+", " ", _code(text)).strip().lower()


def _strings_out(text):
    return re.sub(r"'(?:[^']|'')*'", "''", text)


def _seed():
    with SEED.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    return rows[0], rows[1:]


def _seed_config():
    return next(s for s in yaml.safe_load(SEED_YML.read_text(encoding="utf-8"))["seeds"] if s["name"] == "source_catalog")


def test_it_can_be_rehearsed_in_a_rolled_back_transaction_and_is_applied_in_one_with_its_ledger_row():
    assert mer.refusals(SQL) == [] and mer.refusals(ROLLBACK) == []


def test_no_other_file_claims_the_number():
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(71) == 1


def test_the_seed_has_the_builders_columns_and_types_and_is_never_fully_refreshed():
    header, rows = _seed()
    assert header == COLUMNS
    config = _seed_config()["config"]
    assert ", ".join(f"{c} {config['column_types'][c]}" for c in COLUMNS) == TYPED
    assert "full_refresh" not in config                                            # a column change ships with dbt build --full-refresh -s source_catalog+, which rebuilds the reader view too
    blocks = _code(SQL).split("DO $$")
    for block in (blocks[2], blocks[3]):                                           # the preconditions and the closing assertions
        assert f"typed constant text := '{TYPED}';" in block


def test_the_seed_rows_are_what_the_guard_pins_and_load_as_written():
    _, rows = _seed()
    pinned = int(re.search(r"pinned constant bigint := (\d+);", SQL).group(1))
    assert len(rows) == pinned == 18
    assert all(len(r) == len(COLUMNS) for r in rows)
    ids = [r[0] for r in rows]
    assert len(set(ids)) == len(ids) and all(ids)
    assert {r[1] for r in rows} <= {"official", "thirdparty", "geocode", "internal"}
    for r in rows:
        assert r[4] == "" or re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[4]), r[0]
        for v in r:
            assert v == "" or (v.strip().lower() not in AGATE_NULLS and v == v.strip()), (r[0], v)   # empty is NULL, as the builder's None was; nothing else is


def test_the_seed_describes_exactly_the_ids_the_builder_writes_and_the_builder_no_longer_writes_the_table():
    src = BUILDER.read_text(encoding="utf-8")
    written = set(re.findall(r"[\"']([A-Z]{1,3}[0-9])[\"']", src))
    assert written == {r[0] for r in _seed()[1]}
    assert "canonical.source_catalog(" not in src and "CAT = [" not in src
    assert not re.search(r"(INSERT INTO|CREATE TABLE[^(]*)\s*canonical\.source_catalog", src)


def test_the_first_statement_refuses_any_server_but_the_development_one_and_every_precondition_comes_before_the_drop():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and "'7652183840304943142'" in code[first:first + 700]
    drop = code.index("DROP TABLE canonical.source_catalog;")
    assert code.index("SET LOCAL lock_timeout = '10s'") < drop
    for precondition in ("apply migrate_061 first", "dbt_prod.source_catalog does not exist", "expected the table dbt_runner loads from the seed",
                         "PERFORM 1 FROM dbt_prod.source_catalog", "which is not a superuser", "the builder created", "has row-level security",
                         "the trigger(s)", "depend(s) on canonical.source_catalog", "the foreign key(s)",
                         "LOCK TABLE canonical.source_catalog IN SHARE ROW EXCLUSIVE MODE", "IF n_seed <> pinned OR n_ids <> pinned OR n_stored <> pinned",
                         "IF rows_differ <> 0 THEN"):
        assert code.index(precondition) < drop, precondition
    assert code.index("already the view over dbt_prod.source_catalog") < drop and "RETURN;" in code[:drop]
    assert code.index("PERFORM 1 FROM dbt_prod.source_catalog") < code.index("LOCK TABLE canonical.source_catalog")


ALLOWED = {("L1", "kind"), ("L1", "title"), ("L1", "publisher"), ("M1", "title"), ("M1", "publisher"), ("B1", "publisher")}   # the Lead's ruling, 2026-12-01


def _allowed():
    block = re.search(r"allowed constant text\[\] := ARRAY\[([^\]]*)\];", SQL).group(1)
    return {tuple(c.split(".")) for c in re.findall(r"'([^']*)'", block)}


def _guard(seed, table, allowed):
    """The refusal of migrate_071's guard over rows given as dicts, the way its SQL reads: the pinned count on both sides, every row equal both ways
    once its named cells are set aside, and every named cell different. None when the swap may go ahead."""
    pinned = int(re.search(r"pinned constant bigint := (\d+);", SQL).group(1))
    if not len(seed) == len({r["source_id"] for r in seed}) == len(table) == pinned:
        return "count"
    def masked(rows):
        return {tuple((c, r[c]) for c in COLUMNS if (r["source_id"], c) not in allowed) for r in rows}
    if masked(seed) ^ masked(table):
        return "rows differ"
    by_id = {r["source_id"]: r for r in table}
    if sum(1 for sid, c in allowed if sid in by_id and any(r["source_id"] == sid and r[c] != by_id[sid][c] for r in seed)) != len(allowed):
        return "named cells"
    return None


def test_the_guard_allows_exactly_the_named_cells_and_refuses_any_other_difference():
    assert _allowed() == ALLOWED
    code = _code(SQL)
    rows = code[code.index("SELECT count(*) INTO rows_differ"):code.index("IF rows_differ <> 0")]
    assert rows.count("EXCEPT") == 2 and rows.count("unnest(allowed) n(cell)") == 4            # each side, the named cells of its own row set aside
    assert rows.count("FROM dbt_prod.source_catalog d") == 2 and rows.count("FROM canonical.source_catalog c") == 2
    assert "IF cells_differ <> cardinality(allowed) THEN" in code and code.index("IF cells_differ") < code.index("DROP TABLE canonical.source_catalog;")
    header, body = _seed()
    seed = [dict(zip(header, r, strict=True)) for r in body]
    today = [dict(r, **{c: "the builder's wording" for sid, c in ALLOWED if sid == r["source_id"]}) for r in seed]
    assert _guard(seed, today, _allowed()) is None
    planted = [dict(r, url="https://elsewhere.example/") if r["source_id"] == "T1" else r for r in today]   # one difference no cell names
    assert _guard(seed, planted, _allowed()) == "rows differ"
    unchanged = [dict(r, publisher=next(s["publisher"] for s in seed if s["source_id"] == "B1")) if r["source_id"] == "B1" else r for r in today]
    assert _guard(seed, unchanged, _allowed()) == "named cells"                                  # a named cell that no longer differs is another state
    assert _guard(seed, today[:-1], _allowed()) == "count"


def test_the_seed_names_no_person_and_no_lab():
    for r in _seed()[1]:
        assert r[1] != "lab", r[0]
        for v in r[1:4]:                                                                         # kind, title, publisher
            assert "\u7814\u7a76\u5ba4" not in v and "\u6c0f" not in v, (r[0], v)   # the words for a lab and a personal honorific


def test_the_swap_drops_the_table_alone_and_creates_one_view_of_the_eight_columns_with_the_readers_grants():
    code = _norm(SQL)
    view = "create view canonical.source_catalog as select " + ", ".join(COLUMNS) + " from dbt_prod.source_catalog;"
    assert code.count(view) == 1
    assert re.findall(r"\bdrop (\w+) ([\w.()]+)", _strings_out(code)) == [("table", "canonical.source_catalog")]
    assert "cascade" not in _strings_out(code)
    assert "alter view canonical.source_catalog owner to %i" in code
    assert "on schema dbt_prod" not in code and not re.search(r"grant [^;]* on [^;]*dbt_prod", code)
    assert "revoke all on canonical.source_catalog from public" in code
    assert "revoke insert, update, delete, truncate, references, trigger on canonical.source_catalog from %i" in code
    assert "grant select on canonical.source_catalog to %i" in code
    assert re.findall(r"insert into ([\w.]+)", code) == ["canonical.correction_log"]


def test_the_closing_assertions_check_the_view_and_its_readers():
    tail = _code(SQL)[_code(SQL).rindex("DO $$"):]
    for asserted in ("is not a view (relkind", "is not owned by a superuser", "security_invoker", "expected dbt_prod.source_catalog alone",
                     "expected the builder''s", "grants more than SELECT, or anything to PUBLIC", "PUBLIC holds a privilege on dbt_prod.source_catalog",
                     "holds a privilege on the schema dbt_prod", "SET LOCAL ROLE %I", "reads no row of it", "dbt_runner owns canonical.source_catalog",
                     "dbt_runner can create objects in canonical", "holds no row", "has no line for migrate_071"):
        assert asserted in tail, asserted


def test_no_nda_data_is_named():
    for text in (SQL, ROLLBACK):
        code = _code(text)
        assert "proprietary" not in code
    reads = set(re.findall(r"\b(?:from|join)\s+([a-z_]{3,}\.[a-z_0-9]+)", _code(SQL), re.I))
    assert reads <= {"dbt_prod.source_catalog", "canonical.source_catalog", "metadata.table_catalog", "canonical.correction_log"}, reads


def test_the_rollback_restores_the_builders_table_and_runs_before_the_code_is_reverted():
    start = ROLLBACK.index("CREATE TABLE canonical.source_catalog (")
    body = ROLLBACK[start:ROLLBACK.index(");", start)]
    cols = re.findall(r"^\s+(\w+)\s+(text|date)(?: PRIMARY KEY)?,?$", body, re.M)
    assert ", ".join(f"{c} {t}" for c, t in cols) == TYPED and "source_id  text PRIMARY KEY" in body
    assert _norm(ROLLBACK).count("select " + ", ".join(COLUMNS) + " from dbt_prod.source_catalog;") == 1
    assert "cascade" not in _strings_out(_norm(ROLLBACK))
    assert ROLLBACK.count("7715257019992313899") == 2 and "7652183840304943142" not in ROLLBACK   # the guard names the record
    assert "DELETE FROM metadata.schema_migrations WHERE version = '071'" in ROLLBACK
    assert ROLLBACK.index("pg_control_system()") < ROLLBACK.index("DROP VIEW")
    assert "db/rollback/071_source_catalog_from_dbt_prod_before.sql" in SQL
