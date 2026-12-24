"""migrate_202612181610 (dbt owns the views readers read over its models: the fourteen views of migrate_062 to migrate_071 pass to dbt_runner, #1245): what
needs no database.

The database side is not run here: the rehearsal inside a rolled-back transaction and Flyway's apply on the warehouse of record prove it. These tests
keep the file in the form both run, keep the refusal and the preconditions before the hand-off, hold the file's lists equal to the reader models in
dbt/models/reader_views/ (schema and alias, the model each reads, the grants), hold each model to the view a migration created (columns, in order, and
the types the migration pinned), hold that the file works whether or not migrate_202612181130 has dropped its eight views (one of them absent, with
181130's record, is skipped; the next pgdt_dbt run rebuilds it, #1247), and hold that no Flyway migration after this change creates a view over a
dbt_prod relation.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]

VERSION = "202612181610"
FILE = REPO / "db" / f"migrate_{VERSION}_dbt_owns_reader_views.sql"
ROLLBACK_FILE = REPO / "db" / "rollback" / f"{VERSION}_dbt_owns_reader_views_before.sql"
SQL = FILE.read_text(encoding="utf-8")
ROLLBACK = ROLLBACK_FILE.read_text(encoding="utf-8")
DBT = REPO / "dbt"
READER_VIEWS = DBT / "models" / "reader_views"
RECORD_ID = "7715257019992313899"
SCHEMAS = ["canonical", "grid", "public_data", "staging"]
# The migrations that created a view over a dbt_prod relation before dbt owned them: history, frozen in Flyway's checksums. The set never grows.
HISTORICAL = {"062", "063", "064", "066", "067", "069", "070", "071"}
# A view of the fourteen whose reader model a later change deleted, with the migration that dropped the view: this file is history and still names it
# (the pattern of DROPPED_LATER in test_migrate_065.py).
DROPPED_LATER = {"staging.fit_pv_city_solar": "202612242000", "canonical.substation_mesh": "202612242110",
                 "canonical.source_catalog": "202612250001"}


def _code(sql):
    return "\n".join(re.sub(r"--.*$", "", line) for line in sql.splitlines())


def _array(name, block):
    m = re.search(rf"\b{name} constant text\[\] := ARRAY\[(.*?)\];", block, re.S)
    return re.findall(r"'([^']*)'", m.group(1))


def _models():
    return {m["name"]: m for m in yaml.safe_load((READER_VIEWS / "_reader_views__models.yml").read_text(encoding="utf-8"))["models"]}


def _select(name):
    """The model's columns in order and the relation it reads, from its SQL."""
    body = re.sub(r"--[^\n]*", "", (READER_VIEWS / f"{name}.sql").read_text(encoding="utf-8"))
    m = re.fullmatch(r"\s*select\s+(.*?)\s+from\s+\{\{\s*ref\('(\w+)'\)\s*\}\}\s*", body, re.S)
    assert m, name
    return [c.strip() for c in m.group(1).split(",")], m.group(2)


def _created_views():
    """Every view a Flyway migration creates, with the relation(s) it reads: (file, view, statement), comments aside, string literals included."""
    files = sorted((REPO / "db").glob("migrate_*.sql")) + sorted((REPO / "db" / "pub").glob("migrate_pub_*.sql"))
    for path in files:
        code = _code(path.read_text(encoding="utf-8"))
        for m in re.finditer(r"\bcreate\s+(?:or\s+replace\s+)?(?:materialized\s+)?view\s+(?:if\s+not\s+exists\s+)?([\w.\"%]+)\s+as\b([^;]*)", code, re.I):
            yield path, m.group(1).lower(), m.group(2)


def _version(path):
    return re.match(r"migrate_(?:pub_)?(\d+)_", path.name).group(1)


def test_the_version_is_a_timestamp_after_every_earlier_migration():
    # Flyway runs with outOfOrder off: a later migration's pull request changes max(numbers) here to the greatest version below its own.
    numbers = [int(re.match(r"migrate_(\d+)_", p.name).group(1)) for p in (REPO / "db").glob("migrate_*.sql")]
    assert numbers.count(int(VERSION)) == 1 and int(VERSION) == max(n for n in numbers if n < 202612181620)


def test_the_committed_files_are_lf_and_have_no_placeholder():
    for f in (FILE, ROLLBACK_FILE):
        assert b"\r" not in f.read_bytes(), f.name
    assert "{" not in SQL and "}" not in SQL


def test_the_first_statement_refuses_any_server_but_the_warehouse_of_record_and_the_preconditions_come_before_the_hand_off():
    code = _code(SQL)
    first = code.index("DO $$")
    assert code[:first].strip() == ""
    assert "pg_control_system()" in code[first:first + 400] and RECORD_ID in code[first:first + 400]
    assert code.index("SET LOCAL lock_timeout = '10s'") < code.index("GRANT USAGE, CREATE")
    hand_off = code.index("GRANT USAGE, CREATE")
    for precondition in ("the role dbt_runner does not exist", "may not SET ROLE dbt_runner", "of the readers'' grants do not exist", "does not exist",
                         "is not a view (relkind", "neither % nor dbt_runner", "expected % alone", "would drop them with CASCADE",
                         "grants more than SELECT, or anything to PUBLIC", "correct the model''s grants"):
        assert code.index(precondition) < hand_off, precondition
    assert hand_off < code.index("ALTER VIEW %s OWNER TO dbt_runner")


def test_a_view_migrate_202612181130_dropped_is_skipped_when_absent_with_its_record_and_every_other_view_must_exist():
    """#1247: dbt, not a later migration, builds again the eight views 181130 drops. Flyway applies 181130 before this file, so the eight are absent on
    the warehouse of record; a copy without 181130 still has them. Absent is allowed for those eight alone, and in the preconditions only with 181130's
    line in canonical.correction_log; nothing else is relaxed."""
    dropped = _array("stored", _code((REPO / "db" / "migrate_202612181130_fit_month_drop_pv_models.sql").read_text(encoding="utf-8")))
    blocks = _code(SQL).split("DO $$")
    pre, post = blocks[2], blocks[3]
    rebuilt = _array("rebuilt", pre)
    assert rebuilt == sorted(dropped) and _array("rebuilt", post) == rebuilt and _array("rebuilt", _code(ROLLBACK)) == rebuilt
    assert set(rebuilt) < set(_array("views", pre))
    skip = ("IF views[i] = ANY (rebuilt) AND EXISTS (SELECT 1 FROM canonical.correction_log l WHERE l.actor = 'migrate_202612181130' "
            "AND l.target = views[i]) THEN")
    assert pre.count("CONTINUE;") == 1 and pre.count(skip) == 1
    absent = pre.index("IF to_regclass(views[i]) IS NULL THEN")
    assert absent < pre.index(skip) < pre.index("CONTINUE;") < pre.index("does not exist, and it is not a view migrate_202612181130 dropped") \
        < pre.index("is not a view (relkind")
    assert "IF to_regclass(views[i]) IS NOT NULL AND (SELECT c.relowner::regrole::text" in pre        # the hand-off touches only what exists
    assert post.count("CONTINUE;") == 1 and post.index("IF to_regclass(views[i]) IS NULL AND views[i] = ANY (rebuilt) THEN") < post.index("CONTINUE;") \
        < post.index("is not a view owned by dbt_runner")
    header = re.sub(r"\n-- ", " ", SQL[: SQL.index("-- 0. the refusal")])
    assert "whether or not 181130 has been applied" in header and "the next pgdt_dbt run rebuilds it (#1247)" in header


def test_the_hand_off_transfers_ownership_and_drops_nothing():
    code = _code(SQL).lower()
    assert not re.search(r"\b(drop|truncate|delete|insert|update|create\s+(or\s+replace\s+)?view)\b", code.replace("dbt''s next build of it would drop", ""))
    bare = re.sub(r"'(?:[^']|'')*'", "''", code)                                      # string literals out
    assert not re.search(r"\balter\s+view\b", bare)                                  # a view by name only through format(), from the list
    assert "execute format('alter view %s owner to dbt_runner', views[i])" in code
    assert "execute format('grant usage, create on schema %i to dbt_runner', s)" in code
    assert not re.search(r"\b(grant|revoke)\b", bare)
    assert "cascade" not in bare


def test_the_files_lists_are_the_reader_models():
    blocks = _code(SQL).split("DO $$")
    views, reads, readers = _array("views", blocks[2]), _array("reads", blocks[2]), _array("readers", blocks[2])
    assert views == sorted(views) and len(views) == len(set(views)) == len(reads) == len(readers) == 14
    assert _array("views", blocks[3]) == views                                     # the assertions check the same fourteen
    assert _array("reader_schemas", blocks[2]) == _array("reader_schemas", blocks[3]) == SCHEMAS
    expected = {}
    for name, model in _models().items():
        config = model["config"]
        _, ref = _select(name)
        expected[f"{config['schema']}.{config['alias']}"] = (f"dbt_prod.{ref}", ",".join(sorted(config["grants"]["select"])))
        assert name == f"reader_{config['alias']}", name
    listed = dict(zip(views, zip(reads, readers, strict=True), strict=True))
    for view, mig in DROPPED_LATER.items():                                        # the applied file keeps it; the folder no longer has its model
        assert view in listed and view not in expected and any((REPO / "db").glob(f"migrate_{mig}_*.sql")), view
    assert {v: r for v, r in listed.items() if v not in DROPPED_LATER} == expected
    for i, view in enumerate(views):
        assert reads[i] == "dbt_prod." + view.split(".")[1], view                  # the assertions read dbt_prod.<the view's name>
        grantees = readers[i].split(",")
        assert grantees == sorted(grantees, key=lambda g: g.encode()) and "PUBLIC" not in grantees, view


def test_every_view_a_migration_created_over_dbt_prod_is_a_reader_model_with_its_columns_types_contract_descriptions_and_grants():
    models = _models()
    by_view = {f"{m['config']['schema']}.{m['config']['alias']}": n for n, m in models.items()}
    created = {view: (path, stmt) for path, view, stmt in _created_views() if re.search(r"\bdbt_prod\.", stmt) and view not in DROPPED_LATER}
    assert set(created) == set(by_view)
    pinned = set()
    for path in {p for p, _ in created.values()}:
        m = re.search(r"\btyped constant text(\[\])? := (.*?);", _code(path.read_text(encoding="utf-8")), re.S)
        if m:
            literals = re.findall(r"'([^']*)'", m.group(2))
            pinned |= set(literals) if m.group(1) else {"".join(literals)}
    for view, (path, stmt) in created.items():
        name = by_view[view]
        model = models[name]
        columns, ref = _select(name)
        m = re.fullmatch(r"\s*select\s+(.*?)\s+from\s+dbt_prod\.(\w+)\s*", stmt, re.S | re.I)
        assert m, view
        assert columns == [c.strip() for c in m.group(1).split(",")] and ref == m.group(2), view
        assert [c["name"] for c in model["columns"]] == columns, view
        assert all(c.get("data_type") and c.get("description") for c in model["columns"]), view
        assert model.get("description"), view
        assert model["config"]["grants"]["select"], view
        if _version(path) != "062":                                                # 062 repointed a view and pinned no types
            assert ", ".join(f"{c['name']} {c['data_type']}" for c in model["columns"]) in pinned, view
    assert set(models) == {p.stem for p in READER_VIEWS.glob("*.sql")}


def test_no_flyway_migration_after_this_change_creates_a_view_over_a_dbt_prod_relation():
    """#1245: dbt builds the views readers read over its models. A migration that creates one again would take the chain back from dbt."""
    over_prod = {_version(path) for path, _view, stmt in _created_views() if re.search(r"\bdbt_prod\b", stmt, re.I)}
    assert over_prod == HISTORICAL
    later = [p.name for p in (REPO / "db").glob("migrate_*.sql") if int(_version(p)) >= int(VERSION) and "dbt_prod" in _code(p.read_text(encoding="utf-8"))
             and re.search(r"\bcreate\s+(?:or\s+replace\s+)?view\b", _code(p.read_text(encoding="utf-8")), re.I)]
    assert later == []


def test_dbt_runner_may_create_in_exactly_the_reader_schemas_and_dbt_says_so():
    grants = yaml.safe_load((DBT / "grants.yml").read_text(encoding="utf-8"))
    assert grants["reader_schemas_by_migration"] == {VERSION: SCHEMAS}
    assert yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["reader_schemas"] == SCHEMAS
    # staging lost its one reader model with DROPPED_LATER; dbt_runner's CREATE there and staging in reader_schemas end in a follow-up (#1965)
    assert {m["config"]["schema"] for m in _models().values()} == set(SCHEMAS) - {"staging"}
    tail = _code(SQL)[_code(SQL).rindex("DO $$"):]
    assert "has_schema_privilege('dbt_runner', s, 'CREATE')" in tail and "ARRAY['pgdt_transform', 'dbt_dev_runner']" in tail


def test_the_closing_assertions_check_owner_reads_grants_and_schemas():
    tail = _code(SQL)[_code(SQL).rindex("DO $$"):]
    for asserted in ("is not a view owned by dbt_runner", "not its dbt_prod relation alone", "cannot read the relation under it",
                     "grants more than SELECT, or anything to PUBLIC", "lacks USAGE or CREATE on", "only the prod login dbt_runner may"):
        assert asserted in tail, asserted


def test_the_header_names_the_reversal():
    assert f"db/rollback/{VERSION}_dbt_owns_reader_views_before.sql" in SQL


def test_the_rollback_returns_the_views_to_flyway_and_takes_back_the_schema_grants():
    code = _code(ROLLBACK)
    assert code.count(RECORD_ID) >= 1 and code.index("pg_control_system()") < code.index("OWNER TO pgdt_migrator")
    assert "ALTER VIEW %s OWNER TO pgdt_migrator" in code
    assert "REVOKE USAGE, CREATE ON SCHEMA %I FROM dbt_runner" in code
    assert _array("views", code) == _array("views", _code(SQL).split("DO $$")[2])
    assert "Revert the pull request of migrate_202612181610 first" in ROLLBACK and "AFTER the code of this pull request is reverted" in SQL
