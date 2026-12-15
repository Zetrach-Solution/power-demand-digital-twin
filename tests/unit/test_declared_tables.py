"""C43, the declared-table contract (decision 0049, rule 3).

The warehouse half is dbt's test dbt/tests/contracts/c43_every_relation_is_declared_or_on_the_baseline.sql. Here it is rendered with a fake graph, and
its own predicate (the rendered declarations, the rendered baseline lines and the final select, verbatim) is run in DuckDB on planted catalogues: an
undeclared relation, a listed relation that is now declared and a listed relation that is gone each return a row, a clean catalogue none. The catalogue
query itself reads pg_class and runs in the gates workflow's database job and in pgdt_verify.

The repository half is governance/declared_tables.py, with no database: the publish schema of db/pub/grants.yml against the pgdt_pub sources, the
baseline list (var c43_undeclared_baseline of dbt/dbt_project.yml) against its first committed version, and every owner a role. Each fault is planted,
and a copy of the module with the comparison removed is caught."""
import pathlib
import re
import subprocess
import sys
import types

import duckdb
import jinja2
import pytest
import yaml
from filelock import FileLock, Timeout

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import declared_tables as dtb  # noqa: E402

LAB, PUB = dtb.LAB, dtb.PUB
DBT_TEST = REPO / "dbt" / "tests" / "contracts" / "c43_every_relation_is_declared_or_on_the_baseline.sql"
VARS = yaml.safe_load(dtb.DBT_PROJECT.read_text(encoding="utf-8"))["vars"]


# ---- the warehouse half: the dbt test ---------------------------------------------------------------------------------------------------------
def graph(sources=(), models=()):
    """dbt's graph at execute time: sources as (source_name, schema, name, identifier, served_from), models as (schema, alias, materialized)."""
    return {"sources": {f"source.pgdt.{s}.{n}": {"resource_type": "source", "source_name": s, "schema": sc, "name": n, "identifier": i,
                                                  "source_meta": {"served_from": f} if f else {}} for s, sc, n, i, f in sources},
            "nodes": {f"model.pgdt.{a}": {"resource_type": "model", "schema": sc, "name": a, "alias": a, "config": {"materialized": m}} for sc, a, m in models}
            | {"test.pgdt.t1": {"resource_type": "test", "schema": "dbt_ci", "name": "t1", "alias": "t1", "config": {"materialized": "test"}}}}


GRAPH = graph(sources=[("canonical", "canonical", "node", "node", None), ("inputs", "public_data", "the_input", "flow_input", None),
                       ("pgdt_pub", "pub", "station_register", "station", "pgdt_pub"), ("published_sets", "metadata", "build_info", "build_info", "pgdt_pub")],
              models=[("dbt_ci", "substation_pv", "table"), ("dbt_ci", "scratch", "ephemeral")])


class Rel(str):
    """What source() gives a template: the relation's name, with its schema. The estimates source's schema is est_schema here."""

    def __new__(cls, source_name, table):
        rel = super().__new__(cls, f"{'est_schema' if source_name == 'estimates' else 'canonical'}.{table}")
        rel.schema = rel.split(".")[0]
        return rel


def render(g=GRAPH, listed=None, execute=True):
    """The dbt test, rendered. `listed`: the warehouse part of the list, {schema: {table: owner}}."""
    env = jinja2.Environment(extensions=["jinja2.ext.do"])
    base = {"warehouse": {"canonical": {"demand": "platform"}} if listed is None else listed, "pgdt_pub": {"pub": {"area_series": "platform"}}}
    values = {**VARS, "c43_undeclared_baseline": base}
    return env.from_string(DBT_TEST.read_text(encoding="utf-8")).render(execute=execute, graph=g, var=lambda key: values[key], source=Rel)


def _cte(sql, name, following):
    m = re.search(rf"\n{name} as \(\n(.*?)\n\),\n{following} as \(", sql, re.S)
    assert m, name
    return m.group(1)


def run(catalogue, listed=None, g=GRAPH, set_aside=()):
    """The rendered test's own predicate on a planted catalogue, in DuckDB: (problem, relation) rows, sorted."""
    sql = render(g, listed)
    final = sql[sql.index("\nselect 'undeclared"):]
    planted = lambda rels: "select unnest([" + ", ".join(f"'{r}'" for r in rels) + "]::varchar[]) as rel"     # noqa: E731
    query = (f"with catalogue as ({planted(catalogue)}),\ndeclared as ({_cte(sql, 'declared', 'listed')}),\n"
             f"listed as ({_cte(sql, 'listed', 'set_aside')}),\nset_aside as ({planted(set_aside)})" + final)
    return sorted(duckdb.connect().execute(query).fetchall(), key=str)


CLEAN = ["canonical.node", "canonical.demand", "public_data.flow_input", "dbt_prod.substation_pv", "dbt_dev.substation_pv"]


def test_the_dbt_test_passes_a_catalogue_that_is_declared_or_listed():
    assert run(CLEAN) == []


def test_the_dbt_test_fails_an_undeclared_relation():
    assert run(CLEAN + ["est_schema.planted"]) == [("undeclared, and not on the baseline list", "est_schema.planted")]


def test_the_dbt_test_reads_the_estimates_key_as_the_estimates_sources_schema():
    listed = {"canonical": {"demand": "platform"}, "estimates": {"champion": "platform"}}
    assert run(CLEAN + ["est_schema.champion"], listed) == []
    assert "'est_schema.champion'" in render(listed=listed) and "'estimates.champion'" not in render(listed=listed)


def test_the_dbt_test_fails_a_listed_relation_that_is_declared_now_or_gone():
    listed = {"canonical": {"demand": "platform", "node": "platform"}, "estimates": {"dropped": "estimation"}}
    assert run(CLEAN, listed) == [("on the baseline list and declared now: take its line off", "canonical.node"),
                                  ("on the baseline list and gone from the catalogue: take its line off", "est_schema.dropped")]


def test_the_dbt_test_sets_aside_a_withheld_line_only_when_the_copy_says_so():
    listed = {"canonical": {"demand": "platform"}, "exp_estimation": {"trial": "estimation"}}
    assert run(CLEAN, listed, set_aside=["exp_estimation.trial"]) == []
    assert run(CLEAN, listed) == [("on the baseline list and gone from the catalogue: take its line off", "exp_estimation.trial")]


def test_the_dbt_test_fails_when_it_would_look_at_nothing():
    assert ("the catalogue or the declarations are empty: the test would be looking at nothing", None) in run([], g=graph())


def test_a_model_is_declared_in_every_targets_schema_a_source_by_its_identifier_and_a_publish_source_not_at_all():
    assert run(CLEAN + ["dbt_ci.substation_pv"]) == []                                       # the schema this run names, besides dbt_dev and dbt_prod
    assert run(CLEAN + ["dbt_prod.planted"]) == [("undeclared, and not on the baseline list", "dbt_prod.planted")]
    assert run(CLEAN + ["public_data.the_input"]) == [("undeclared, and not on the baseline list", "public_data.the_input")]
    assert run(CLEAN + ["pub.station", "metadata.build_info"]) == [("undeclared, and not on the baseline list", "metadata.build_info"),
                                                                   ("undeclared, and not on the baseline list", "pub.station")]
    assert run(CLEAN + ["dbt_dev.scratch", "dbt_dev.t1"]) == [("undeclared, and not on the baseline list", "dbt_dev.scratch"),
                                                              ("undeclared, and not on the baseline list", "dbt_dev.t1")]


def test_the_dbt_test_judges_only_the_warehouse_lines_of_the_list():
    sql = render()                                              # the list's pgdt_pub part holds pub.area_series
    assert "'canonical.demand'" in sql and "area_series" not in sql


def test_the_dbt_test_renders_at_parse_time_with_no_declaration():
    sql = render(execute=False)
    assert "array[]::text[]" in sql and "canonical.v_table_classification" in sql


def test_the_dbt_tests_catalogue_reads_pg_class_and_leaves_out_what_is_out_of_scope():
    code = re.sub(r"--[^\n]*", "", DBT_TEST.read_text(encoding="utf-8"))
    for needle in ("from pg_catalog.pg_class c", "c.relkind in ('r', 'p', 'v', 'm', 'f')", "n.nspname not in ('validation', 'information_schema')",
                   "left(n.nspname, 3) <> 'pg_'", "not c.relispartition", "d.deptype = 'e'", "('metadata', 'flyway_schema_history')",
                   "('metadata', 'schema_migrations_before_flyway')", "('metadata', 'schema_migrations')",
                   "{{ source('canonical_catalog', 'v_table_classification') }}", "k.usage in ('evaluation_only', 'source')",
                   "current_setting('{{ var(\"ci_target\").copy_setting }}', true) = '{{ var(\"ci_target\").copy_value }}'",
                   "var('c43_withheld_on_copy')", "pg_catalog.pg_namespace"):
        assert needle in code, needle
    assert "information_schema.tables" not in code                     # it hides what the role holds no grant on


def test_the_withheld_schemas_are_the_development_copys():
    sys.path.insert(0, str(REPO / "db"))
    import dev_database
    assert VARS["c43_withheld_on_copy"] == sorted(dev_database.WITHHELD_SCHEMAS) == ["archive", "exp_estimation"]


# ---- the repository half ----------------------------------------------------------------------------------------------------------------------
PUBLISH = {f"{PUB}.pub.station", f"{PUB}.pub.area"}
DOCS = [{"version": 2, "sources": [{"name": "pgdt_pub", "schema": "pub", "meta": {"served_from": "pgdt_pub"},
                                    "tables": [{"name": "station_register", "identifier": "station"}, {"name": "area"}]}]},
        {"version": 2, "sources": [{"name": "canonical", "tables": [{"name": "station"}]}]}]


def test_the_publish_declarations_are_the_pgdt_pub_sources_by_identifier():
    assert dtb.publish_declared(DOCS) == PUBLISH
    other = [{"sources": [{"name": "published_sets", "schema": "pub", "meta": {"served_from": "pgdt_pub"}, "tables": [{"name": "area"}]}]}]
    assert dtb.publish_declared(other) == {f"{PUB}.pub.area"}


def planted(m):
    """{id: (verdict, the problem kind it must hold, or None where it must be clean)}, judged by the module `m` (declared_tables or its mutant)."""
    dec = {f"{PUB}.pub.station"}
    base = {f"{PUB}.pub.area": "platform", f"{LAB}.canonical.demand": "platform"}
    own = ("platform",)
    return {
        "a clean publish schema": (m.judge(PUBLISH, dec, base, base, own), None),
        "an undeclared publish table": (m.judge(PUBLISH | {f"{PUB}.pub.planted"}, dec, base, base, own), "undeclared"),
        "a listed table that is now declared": (m.judge(PUBLISH, dec | {f"{PUB}.pub.area"}, base, base, own), "declared now, delete the line"),
        "a listed table that is gone": (m.judge(PUBLISH - {f"{PUB}.pub.area"}, dec, base, base, own), "gone from the publish schema, delete the line"),
        "a list that grew": (m.judge(PUBLISH, dec, {**base, f"{LAB}.canonical.planted": "platform"}, base, own), "the list grew"),
        "an owner that is not a role": (m.judge(PUBLISH, dec, {**base, f"{LAB}.canonical.demand": "somebody"}, base, own), "owner is not a role"),
        "a line of another database": (m.judge(PUBLISH, dec, {**base, "elsewhere.canonical.demand": "platform"}, None, own),
                                       "not a relation of the two databases"),
    }


def caught(got, want):
    return (not got) if want is None else (want in got)


@pytest.mark.parametrize("label", list(planted(dtb)))
def test_the_contract_catches_each_planted_fault(label):
    got, want = planted(dtb)[label]
    assert caught(got, want), got


COMPARISON = '        "undeclared": sorted(publish - declared - set(listed)),\n'


def test_a_mutant_without_the_comparison_is_caught_by_the_planted_faults():
    src = pathlib.Path(dtb.__file__).read_text(encoding="utf-8")
    assert src.count(COMPARISON) == 1
    mod = types.ModuleType("declared_tables_mutant")
    mod.__file__ = dtb.__file__
    exec(compile(src.replace(COMPARISON, '        "undeclared": [],\n'), mod.__file__, "exec"), mod.__dict__)
    assert [label for label, (got, want) in planted(mod).items() if not caught(got, want)] == ["an undeclared publish table"]


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_growth_is_judged_against_the_first_commit_of_the_list(tmp_path):
    repo = tmp_path / "repo"
    (repo / "governance").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")
    (repo / "README.md").write_text("a repository with history\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "start")
    f = repo / "governance" / "undeclared_tables_baseline.txt"
    assert dtb.first_version(f, repo) is None
    f.write_text("# as of 2026-11-26\nlab_database.lab_data.old  estimation\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "baseline")
    _git(repo, "rm", "-q", str(f))
    _git(repo, "commit", "-q", "-m", "the list moved")                                    # gone from the tree, still read from git
    first = dtb.read_baseline(dtb.first_version(f, repo))
    assert first == {"lab_database.lab_data.old": "estimation"}
    assert dtb.judge(set(), set(), {**first, "lab_database.lab_data.new": "estimation"}, first)["the list grew"] == ["lab_database.lab_data.new"]


# ---- the real files ---------------------------------------------------------------------------------------------------------------------------
def _shallow():
    return subprocess.run(["git", "-C", str(REPO), "rev-parse", "--is-shallow-repository"], capture_output=True, text=True).stdout.strip() == "true"


def test_the_real_list_and_publish_schema_are_clean():
    if _shallow():
        pytest.skip("a shallow clone holds no first version of the list")
    first_text = dtb.first_version()
    assert first_text is not None, "the list's first committed version is not in this repository's history"
    listed = dtb.baseline()
    assert listed and all(r.split(".")[0] in (LAB, PUB) for r in listed)
    assert all(r.split(".")[1] == dtb.PUBLISH_SCHEMA for r in listed if r.startswith(PUB + "."))
    publish = dtb.publish_catalogue(yaml.safe_load(dtb.PUB_GRANTS.read_text(encoding="utf-8")))
    assert {f"{PUB}.pub.station", f"{PUB}.pub.station_series", f"{PUB}.pub.station_headroom"} <= publish
    assert dtb.judge(publish, dtb.publish_declared(dtb.published_docs()), listed, dtb.read_baseline(first_text), dtb.roles()) == {}


def test_the_list_no_longer_holds_the_migration_ledger_or_an_out_of_scope_schema():
    assert not any(r.endswith(".metadata.schema_migrations") for r in dtb.baseline())
    assert not any(r.split(".")[1] in ("validation", "information_schema") or r.split(".")[1].startswith("pg_") for r in dtb.baseline())


def test_the_contract_left_the_runner():
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    import contract_scope as cs
    assert "C43" not in runner and "declared_tables" not in runner and "C43" not in cs.DB_CONTRACTS
    assert DBT_TEST.name in (REPO / "dbt" / "tests" / "contracts" / "README.md").read_text(encoding="utf-8")


# ---- dbt's packages, for the `dbt ls` of the contracts' tests ---------------------------------------------------------------------------------
def test_the_parse_placeholders_are_the_bundle_s():
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_bundle_for_c43", REPO / "conf" / "deploy" / "build_bundle.py")
    bb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bb)
    assert dtb.PARSE_ENV == bb.PARSE_ENV


def _stand_in_dbt(tmp_path, monkeypatch, fail=None):
    """A checkout whose dbt/.venv holds a dbt that exits 1 on the command `fail`; returns the commands run."""
    exe = tmp_path / "dbt" / ".venv" / "bin" / "dbt"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    ran = []

    def fake_run(cmd, cwd, env, **kw):
        ran.append(cmd[1:])
        assert cwd == str(tmp_path / "dbt") and env["DBT_DBNAME"] == "parse_only" and env["DBT_LOG_PATH"]
        return subprocess.CompletedProcess(cmd, 1 if cmd[1] == fail else 0, "", "no package")

    monkeypatch.setattr(dtb.subprocess, "run", fake_run)
    return ran


def test_a_failed_dbt_deps_stops_the_command(tmp_path, monkeypatch):
    ran = _stand_in_dbt(tmp_path, monkeypatch, fail="deps")
    with pytest.raises(dtb.ManifestError, match="dbt deps failed"), dtb.packages_installed(tmp_path):
        pass
    assert ran == [["deps"]]


def test_no_other_dbt_deps_can_run_while_the_packages_are_in_use(tmp_path, monkeypatch):
    """`dbt deps` removes a package before it unpacks it again: while one command uses the packages, another process cannot take the lock
    (pgdt_verify's manual run of 2026-12-10 failed the C36 `dbt ls` test beside a parse in another pytest worker)."""
    ran = _stand_in_dbt(tmp_path, monkeypatch)

    def free():
        try:
            with FileLock(dtb.lock_path(tmp_path), timeout=0):
                return True
        except Timeout:
            return False

    with dtb.packages_installed(tmp_path) as exe:
        assert exe == dtb.dbt_executable(tmp_path) and ran == [["deps"]]
        assert not free()
    assert free()
    assert dtb.lock_path(tmp_path) != dtb.lock_path(tmp_path / "other") and not dtb.lock_path(REPO).is_relative_to(REPO)


def test_a_missing_dbt_environment_is_an_error(tmp_path):
    with pytest.raises(dtb.ManifestError) as err, dtb.packages_installed(tmp_path):
        pass
    assert "uv sync --frozen" in str(err.value)
