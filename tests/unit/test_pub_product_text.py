"""pub.product_copy built by dbt (#1483, epic #1395): the stage dbt/models/pub_build/stg_pub__product_text.py (a Python model over the one reader,
dt/publish/product_text.py), the model pub_product_text, the tests of dbt/tests/pub_build/ and the migration that extends pub_build_w to the table.
dbt is not in the engine's lock, so the SQL files are compiled here the way dbt renders them and run in DuckDB, and the Python model is called with a
DuckDB session, as dbt-duckdb calls it.

Parity: the stage's rows are the rows of the retired Python loader of db/pub/, whose rule now lives unchanged in product_text.published_rows
and meta_rows. Before it was deleted, the stage and the loader's expected_rows() gave the same rows, count and md5-of-md5s fingerprint on the copy at HEAD
and at its previous commit (the pull request of #1483 names them); here the stage, loaded by path as dbt loads it, is held to the package's reader on the
same two inputs. The loader's refusals are tests of published_rows."""
import hashlib
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import jinja2
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "db" / "flyway"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from product_text_fixture import copy_text  # noqa: E402
from pub_build_role import before_series  # noqa: E402

from dt.core import disclosure_rules as rules  # noqa: E402
from dt.publish import product_text  # noqa: E402

DBT = REPO / "dbt"
STAGE = DBT / "models" / "pub_build" / "stg_pub__product_text.py"
MODEL = DBT / "models" / "pub_build" / "pub_product_text.sql"
SERVED = DBT / "tests" / "pub_build" / "pub_product_text_is_the_stage.sql"
ROWS = DBT / "tests" / "pub_build" / "pub_product_text_rows.sql"
MIGRATION = REPO / "db" / "pub" / "migrate_pub_202612221200_product_text_build.sql"
COPY_DIR = REPO / "docs" / "product" / "copy"
VARS = yaml.safe_load((DBT / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
SHA = "a" * 40
JA_HELLO = "".join(chr(c) for c in (0x3053, 0x3093, 0x306B, 0x3061, 0x306F))


def _stage():
    spec = importlib.util.spec_from_file_location("stg_pub__product_text", STAGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _stage()


def reader_rows(copy_dir, order=7, commit=SHA):
    """The package reader's rows of a run, as (key, lang, text) in byte order of key then language."""
    every = product_text.published_rows(copy_dir, rules)[0] + product_text.meta_rows(order, commit, rules)
    return sorted(((r["key"], r["lang"], r["text"]) for r in every), key=lambda r: (r[0].encode("utf-8"), r[1]))


def fingerprint(rows, run="r1"):
    """(count, md5 of the sorted md5s of each row's text) as make_snapshot.fingerprint_sql computes it in Postgres, the row text as record_out writes it."""
    def field(v):
        if v == "" or any(c in v for c in '"\\(),') or any(c.isspace() for c in v):
            return '"' + v.replace("\\", "\\\\").replace('"', '""') + '"'
        return v
    md5s = sorted(hashlib.md5(("(" + ",".join(field(v) for v in (run, *r)) + ")").encode("utf-8")).hexdigest() for r in rows)
    return len(rows), hashlib.md5("".join(md5s).encode("ascii")).hexdigest()


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


# ---- parity -------------------------------------------------------------------------------------------------------------------------------------

def test_the_stage_is_the_readers_rows_on_the_copy_at_head():
    new, old = stage.rows(COPY_DIR, order=(7, SHA)), reader_rows(COPY_DIR)
    assert set(new) ^ set(old) == set() and new == old and fingerprint(new) == fingerprint(old)
    assert sum(1 for k, _l, _t in new if k.startswith(rules.COPY_META_STEM + ".")) == 4


def test_the_stage_is_the_readers_rows_on_the_copy_at_its_previous_commit(tmp_path):
    commits = git(REPO, "log", "-2", "--format=%H", "--", "docs/product/copy").split()
    if len(commits) < 2:
        pytest.skip("this clone holds one commit of docs/product/copy")
    for path in git(REPO, "ls-tree", "--name-only", commits[1], "docs/product/copy/").split():
        (tmp_path / pathlib.Path(path).name).write_text(git(REPO, "show", f"{commits[1]}:{path}") + "\n", encoding="utf-8")
    new, old = stage.rows(tmp_path, repo=REPO, order=(3, commits[1])), reader_rows(tmp_path, 3, commits[1])
    assert set(new) ^ set(old) == set() and fingerprint(new) == fingerprint(old) and len(new) > 1000


def test_the_stage_reads_the_copy_order_from_the_git_checkout_that_holds_the_folder(tmp_path):
    folder = tmp_path / "docs" / "product" / "copy"
    folder.mkdir(parents=True)
    git(tmp_path, "init", "-q", "-b", "main")
    for p in COPY_DIR.glob("*.md"):
        (folder / p.name).write_bytes(p.read_bytes())
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "one")
    (tmp_path / "README.md").write_text("a", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "not the copy")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    last = git(tmp_path, "log", "-1", "--format=%H", "--", "docs/product/copy")
    got = stage.rows(folder, repo=REPO)
    assert got == reader_rows(COPY_DIR, 1, last)


def test_the_python_model_returns_the_rows_as_a_relation_from_its_config_value(monkeypatch):
    seen = {}

    class Config:                                                                  # dbt's `dbt.config`: called with the model's config, and read with get
        def __call__(self, **kw):
            seen.update(kw)

        def get(self, name):
            return {"copy_dir": str(COPY_DIR)}[name]

    dbt = types.SimpleNamespace(config=Config())
    monkeypatch.setattr(stage, "rows", lambda copy_dir: [("a.B", "en", "x"), ("a.B", "ja", "y")] if copy_dir == str(COPY_DIR) else pytest.fail(copy_dir))
    relation = stage.model(dbt, duckdb.connect())
    assert relation.fetchall() == [("a.B", "en", "x"), ("a.B", "ja", "y")] and seen == {"materialized": "table", "database": "memory"}
    props = yaml.safe_load((DBT / "models" / "pub_build" / "pub_build.yml").read_text(encoding="utf-8"))
    cfg = next(m["config"] for m in props["models"] if m["name"] == "stg_pub__product_text")
    assert cfg["copy_dir"] == "{{ var('pub_target').copy_dir }}" and (DBT / VARS["pub_target"]["copy_dir"]).resolve() == COPY_DIR
    assert "database='memory'" in STAGE.read_text(encoding="utf-8")                                         # the stage never reaches pgdt_pub


def test_the_stage_imports_nothing_but_the_standard_library_and_loads_the_reader_by_path():
    for path in (STAGE, REPO / "dt" / "publish" / "product_text.py"):
        imported = set(re.findall(r"(?m)^\s*(?:import|from) (\w+)", path.read_text(encoding="utf-8")))
        assert imported <= set(sys.stdlib_module_names), (path.name, imported - set(sys.stdlib_module_names))


# ---- the reader's refusals (the retired loader's tests) -----------------------------------------------------------------------------------------

@pytest.fixture
def copy_dir(tmp_path, monkeypatch):
    """Three stems: pub (published), hidden (held back whole) and mixed (published, with one row held back and one risk-word row confirmed)."""
    (tmp_path / "pub.md").write_text(copy_text([("Headline", "Hello {run}"), ("Back, slash", "a b\\c")], [("Headline", JA_HELLO + " {run}"), ("Back, slash", "x")]), encoding="utf-8")
    (tmp_path / "hidden.md").write_text(copy_text([("Secret", "internal words")], [("Secret", "x")]), encoding="utf-8")
    (tmp_path / "mixed.md").write_text(copy_text([("Fine", "ok"), ("Basis marker", "basis words"), ("Load failed", "could not load")],
                                                 [("Fine", "y"), ("Basis marker", "z"), ("Load failed", "w")]), encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_PUBLISHED_STEMS", ("pub", "mixed"))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_STEMS", ("hidden",))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker",))
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ("mixed.Load failed",))
    return tmp_path


def test_the_rows_are_keyed_by_stem_in_byte_order_with_the_held_back_ones_left_out(copy_dir):
    rows, held = product_text.published_rows(copy_dir, rules)
    assert [(r["key"], r["lang"]) for r in rows] == [("mixed.Fine", "en"), ("mixed.Fine", "ja"), ("mixed.Load failed", "en"), ("mixed.Load failed", "ja"),
                                                      ("pub.Back, slash", "en"), ("pub.Back, slash", "ja"), ("pub.Headline", "en"), ("pub.Headline", "ja")]
    assert held == 4                                                               # hidden.Secret in two languages and mixed.Basis marker in two
    assert {r["text"] for r in rows if r["key"] == "pub.Headline"} == {"Hello {run}", JA_HELLO + " {run}"}      # placeholders are left as they are
    assert {r["text"] for r in rows if r["key"] == "pub.Back, slash" and r["lang"] == "en"} == {"a b\\c"}


def test_a_stem_in_neither_list_a_missing_listed_row_a_risk_word_and_an_empty_text_each_stop(copy_dir, monkeypatch):
    (copy_dir / "new.md").write_text(copy_text([("A", "b")], [("A", "c")]), encoding="utf-8")
    with pytest.raises(SystemExit, match=r"new\.md is in neither"):
        product_text.published_rows(copy_dir, rules)
    (copy_dir / "new.md").unlink()
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker", "mixed.Renamed row"))
    with pytest.raises(SystemExit, match="no copy file has that row"):
        product_text.published_rows(copy_dir, rules)
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())                          # the Basis marker row now publishes under its own name, which holds a risk word
    with pytest.raises(SystemExit, match="holds a risk word"):
        product_text.published_rows(copy_dir, rules)
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker",))
    (copy_dir / "pub.md").write_text(copy_text([("Headline", " ")], [("Headline", "x")]), encoding="utf-8")
    with pytest.raises(SystemExit, match="empty en text"):
        product_text.published_rows(copy_dir, rules)


def test_publishing_a_held_back_row_takes_a_change_to_disclosure_rules_and_never_just_a_file_edit(copy_dir, monkeypatch):
    def keys():
        return {r["key"] for r in product_text.published_rows(copy_dir, rules)[0]}
    assert "mixed.Basis marker" not in keys() and "hidden.Secret" not in keys()
    (copy_dir / "hidden.md").write_text(copy_text([("Secret", "internal words"), ("Another", "more")], [("Secret", "x"), ("Another", "y")]), encoding="utf-8")
    assert not keys() & {"hidden.Secret", "hidden.Another"}                        # a new row in a held-back file stays out
    renamed = copy_text([("Fine", "ok"), ("Basis marker, renamed", "basis words"), ("Load failed", "could not load")],
                        [("Fine", "y"), ("Basis marker, renamed", "z"), ("Load failed", "w")])
    original = (copy_dir / "mixed.md").read_text(encoding="utf-8")
    (copy_dir / "mixed.md").write_text(renamed, encoding="utf-8")
    with pytest.raises(SystemExit, match="no copy file has that row"):            # a renamed held-back row stops
        product_text.published_rows(copy_dir, rules)
    (copy_dir / "mixed.md").write_text(original, encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ("mixed.Load failed", "mixed.Basis marker"))
    assert "mixed.Basis marker" in keys()                                         # only a change to the lists lets the row out


def test_a_published_row_whose_text_calls_the_site_an_internal_preview_stops_in_either_language(tmp_path, monkeypatch):
    ja_preview = "".join(chr(c) for c in (0x5185, 0x90E8, 0x30D7, 0x30EC, 0x30D3, 0x30E5, 0x30FC))
    monkeypatch.setattr(rules, "COPY_PUBLISHED_STEMS", ("pub",))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_STEMS", ())
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ())
    for en, ja in (("This is an Internal Preview of the estimate", "x"), ("fine", ja_preview + "x")):
        (tmp_path / "pub.md").write_text(copy_text([("Note", en)], [("Note", ja)]), encoding="utf-8")
        with pytest.raises(SystemExit, match="internal preview"):
            product_text.published_rows(tmp_path, rules)
    (tmp_path / "pub.md").write_text(copy_text([("Note", "an internal preview"), ("Fine", "ok")], [("Note", "x"), ("Fine", "y")]), encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("pub.Note",))                  # held back by name, the row no longer stops
    rows, held = product_text.published_rows(tmp_path, rules)
    assert [r["key"] for r in rows] == ["pub.Fine", "pub.Fine"] and held == 2


def test_the_real_copy_files_are_all_classified_and_their_counts_are_pinned():
    """2424 rows published and 216 held back (#2082 added data-platform.md's key line of public_data.jepx_spot). A new row or file in docs/product/copy
    changes them on purpose: the product manager's change then shows here, and the Validator sees it with the lists. The history of the counts is in git."""
    rows, held = product_text.published_rows(COPY_DIR, rules)
    nested = product_text.nested_all(COPY_DIR)
    assert set(nested) <= set(rules.COPY_PUBLISHED_STEMS) | set(rules.COPY_HELD_BACK_STEMS)
    assert len(rows) + held == sum(len(v["en"]) + len(v["ja"]) for v in nested.values())        # every row is published or held back, none is lost
    assert not {r["key"] for r in rows} & set(rules.COPY_HELD_BACK_KEYS)
    assert (len(rows), held) == (2424, 216)


# ---- the model and its tests, compiled and run in DuckDB ----------------------------------------------------------------------------------------

def compiled(path, refs, run="r1"):
    return jinja2.Environment().from_string(path.read_text(encoding="utf-8")).render(
        var=VARS.__getitem__, config=lambda **kw: "", ref=refs.get, env_var=lambda k, d="": {VARS["pub_target"]["run_id_var"]: run}.get(k, d),
        execute=True, modules=types.SimpleNamespace(re=re), exceptions=types.SimpleNamespace(raise_compiler_error=lambda m: pytest.fail(m)))


def test_the_model_serves_the_stage_for_the_run_and_the_tests_catch_a_difference_a_duplicate_and_an_empty_text():
    con = duckdb.connect()
    con.execute("create table stg_pub__product_text (key varchar, lang varchar, text varchar)")
    con.executemany("insert into stg_pub__product_text values (?, ?, ?)", stage.rows(COPY_DIR, order=(7, SHA)))
    refs = {"stg_pub__product_text": "stg_pub__product_text", "pub_product_text": "product_copy"}
    con.execute("create table product_copy as " + compiled(MODEL, refs))
    con.execute("insert into product_copy values ('r0', 'shell.Title', 'en', 'another run')")
    served, whole = compiled(SERVED, refs), compiled(ROWS, refs)
    assert con.execute(served).fetchall() == [] and con.execute(whole).fetchall() == []
    assert con.execute("select count(*) from product_copy where run_id = 'r1'").fetchone()[0] == len(stage.rows(COPY_DIR, order=(7, SHA)))
    con.execute("update product_copy set text = 'changed' where run_id = 'r1' and key = '_copy.order' and lang = 'en'")
    assert sorted(r[:3] for r in con.execute(served).fetchall()) == [("in the files, not served", "_copy.order", "en"), ("served, not in the files", "_copy.order", "en")]
    con.execute("insert into product_copy values ('r1', '_copy.order', 'en', ' ')")
    assert sorted(con.execute(whole).fetchall()) == [("a key held twice in a language", "_copy.order", "en"), ("an empty text", "_copy.order", "en")]


def test_the_model_replaces_one_run_under_an_enforced_contract_and_is_never_fully_refreshed():
    text = MODEL.read_text(encoding="utf-8")
    for fragment in ("incremental_strategy='delete+insert'", "unique_key='run_id'", "full_refresh=false", "on_schema_change='fail'", "alias='product_copy'"):
        assert fragment in text, fragment
    props = yaml.safe_load((DBT / "models" / "pub_build" / "pub_build.yml").read_text(encoding="utf-8"))
    model = next(m for m in props["models"] if m["name"] == "pub_product_text")
    assert model["config"]["contract"] == {"enforced": True} and model["config"]["on_schema_change"] == "fail"
    assert [(c["name"], c["data_type"]) for c in model["columns"]] == [(c, "varchar") for c in ("run_id", "key", "lang", "text")]


# ---- the migration, as text ---------------------------------------------------------------------------------------------------------------------

CODE = "\n".join(re.sub(r"--.*$", "", line) for line in MIGRATION.read_text(encoding="utf-8").splitlines())
FLAT = " ".join(CODE.split())
FUNCTION = "metadata.key_number_build_refuses_sealed_run()"


def test_the_migration_is_the_newest_below_the_primary_voltages_and_runs_only_in_pgdt_pub_without_transaction_control():
    # a later migration's pull request bounds this to the versions below its own: pub_202612221500 (#1504) came after it
    assert apply_pub.version_of(MIGRATION) == "pub_202612221200" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612221500"][-1]
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above.index(MIGRATION.name) == above.index("migrate_pub_202612221500_station_primary_kv_build.sql") - 1
    assert migrate.TARGETS["pub"]["pattern"].match(MIGRATION.name)
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_the_table_and_replaces_the_one_function_with_messages_that_name_the_table():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT SELECT, INSERT, DELETE ON pub.product_copy TO pub_build_w;"]
    assert FLAT.count(f"CREATE OR REPLACE FUNCTION {FUNCTION}") == 1 and "CREATE FUNCTION" not in FLAT and "CREATE ROLE" not in FLAT
    body = FLAT[FLAT.index("CREATE OR REPLACE FUNCTION"):FLAT.index("CREATE TRIGGER")]
    raw = MIGRATION.read_text(encoding="utf-8")                                    # a message holds `--rollback`, which the comment strip above cuts
    assert raw[raw.index("CREATE OR REPLACE FUNCTION"):raw.index("CREATE TRIGGER")].count("', TG_TABLE_SCHEMA, TG_TABLE_NAME, ") == 2
    assert "SECURITY DEFINER" not in body and "SET search_path = pg_catalog" in body
    assert "d.run_id = run AND d.name = 'run_sealed' AND d.value = run" in body and "pub.key_number" not in body
    assert ("CREATE TRIGGER product_copy_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.product_copy FOR EACH ROW "
            f"WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION {FUNCTION};") in FLAT
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("CREATE TRIGGER") < FLAT.index("RESET ROLE;")


def test_the_closing_assertions_read_the_roles_exact_holdings_and_both_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_series()                                                       # grants.yml without migrate_pub_202612230900 (#1613)
    held = {(t, p.upper()) for p in ("select", "insert", "delete") for t in role[p]} - {("pub.station", "SELECT")} - {   # pub.station: migrate_pub_202612221500
        ("pub.station", "INSERT"), ("pub_internal.station_internal", "SELECT"), ("pub_internal.station_internal", "INSERT"), ("pub.area", "SELECT")} - {  # 202612222000
        ("pub.area", "INSERT")} - {("pub.station_series", "SELECT"), ("metadata.build_definition", "INSERT")} - {                                                 # 202612222201, 202612222300
        ("pub.station_typical", "SELECT"), ("pub.station_typical", "INSERT")} - {                                                                                 # 202612230100
        ("pub.service_area", "SELECT"), ("pub.service_area", "INSERT")} - {("pub.frames", "SELECT"), ("pub.frames", "INSERT")} - {                                # 202612230300, 202612230400
        (t, p) for t in ("pub.station_rank", "pub_internal.station_rank_strict", "pub.finding", "pub_internal.finding", "pub.lens_unit", "pub.lens_frame") for p in ("SELECT", "INSERT")}                                                    # 202612230500
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    assert "unnest(ARRAY['key_number', 'product_copy'])" in tail and "tgname = t || '_build_refuses_sealed_run' AND tgenabled = 'O'" in tail
    reversal = MIGRATION.read_text(encoding="utf-8").split("Reversal", 1)[1].split("\n\n", 1)[0]
    assert "DROP TRIGGER product_copy_build_refuses_sealed_run ON pub.product_copy;" in reversal and "REVOKE ALL ON pub.product_copy FROM pub_build_w;" in reversal
