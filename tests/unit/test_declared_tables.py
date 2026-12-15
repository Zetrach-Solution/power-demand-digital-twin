"""C43, the declared-table contract (decision 0049, rule 3): governance/declared_tables.py on a fake catalogue and a fake manifest.

An undeclared table fails, a declared one does not, the baseline list cannot grow, and a copy of the module with the comparison removed is caught.
No database and no dbt: the catalogue rows have CATALOGUE_SQL's shape and the manifest has the shape `dbt parse` writes."""
import importlib.util
import pathlib
import subprocess
import sys
import types

import pytest
import yaml
from filelock import FileLock, Timeout

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import declared_tables as dtb  # noqa: E402

LAB, PUB = dtb.LAB, dtb.PUB


def row(schema, name, kind="r", partition="f", extension="f", listed="t", evaluation="f"):
    """One row as CATALOGUE_SQL returns it through the runner's q(): every field a string."""
    return [schema, name, kind, partition, extension, listed, evaluation]


def manifest(sources=(), models=()):
    """A manifest of the shape `dbt parse` writes: sources as (source_name, schema, identifier), models as (schema, alias, materialized)."""
    return {"sources": {f"source.pgdt.{s}.{i}": {"resource_type": "source", "source_name": s, "schema": sc, "name": i, "identifier": i, "source_meta": {}}
                        for s, sc, i in sources},
            "nodes": {f"model.pgdt.{a}": {"resource_type": "model", "schema": sc, "name": a, "alias": a, "config": {"materialized": m}} for sc, a, m in models}
            | {"test.pgdt.t1": {"resource_type": "test", "schema": "dbt_dev", "name": "t1", "alias": "t1", "config": {"materialized": "test"}}}}


CATALOGUE = [row("canonical", "node"), row("canonical", "demand"), row("dbt_dev", "substation_pv", listed="f")]
MANIFEST = manifest(sources=[("canonical", "canonical", "node"), ("canonical", "canonical", "demand"), ("pgdt_pub", "pub", "station")],
                    models=[("dbt_dev", "substation_pv", "table")])
GRANTS = {"pub_tables": ["station"]}


def verdict(rows=CATALOGUE, mani=MANIFEST, grants=GRANTS, baseline=None, first=None, owners=("platform", "estimation")):
    lab, _, _ = dtb.lab_catalogue(rows)
    return dtb.judge(lab | dtb.publish_catalogue(grants), dtb.declared(mani), baseline or {}, first, owners)


# ---- an undeclared table fails, a declared one does not ---------------------------------------------------------------------------------------
def test_a_catalogue_that_dbt_declares_whole_is_clean():
    assert verdict() == {}


def test_an_undeclared_lab_table_fails():
    assert verdict(rows=CATALOGUE + [row("lab_data", "planted")]) == {"undeclared": [f"{LAB}.lab_data.planted"]}


def test_an_undeclared_view_and_materialized_view_fail_too():
    got = verdict(rows=CATALOGUE + [row("grid", "v_planted", kind="v"), row("public_data", "m_planted", kind="m", listed="f")])
    assert got == {"undeclared": [f"{LAB}.grid.v_planted", f"{LAB}.public_data.m_planted"]}


def test_an_undeclared_publish_table_fails():
    assert verdict(grants={"pub_tables": ["station", "planted"]}) == {"undeclared": [f"{PUB}.pub.planted"]}


def test_a_table_declared_as_a_source_or_as_a_model_does_not_fail():
    rows = CATALOGUE + [row("public_data", "new_input"), row("dbt_dev", "new_model")]
    mani = manifest(sources=[("canonical", "canonical", "node"), ("canonical", "canonical", "demand"), ("public_data", "public_data", "new_input"), ("pgdt_pub", "pub", "station")],
                    models=[("dbt_dev", "substation_pv", "table"), ("dbt_dev", "new_model", "table")])
    assert verdict(rows=rows, mani=mani) == {}


def test_a_source_declares_its_identifier_not_its_name():
    mani = manifest(sources=[("canonical", "canonical", "node"), ("canonical", "canonical", "demand"), ("pgdt_pub", "pub", "station")], models=[("dbt_dev", "substation_pv", "table")])
    src = next(s for s in mani["sources"].values() if s["identifier"] == "node")
    src["name"], src["identifier"] = "the_node_dataset", "node"
    assert verdict(mani=mani) == {}


def test_a_publish_source_does_not_declare_a_lab_table_of_the_same_name():
    """pgdt_pub's `pub.station` is not lab_database's: a schema of the same name in the other database stays undeclared."""
    assert verdict(rows=CATALOGUE + [row("pub", "station")]) == {"undeclared": [f"{LAB}.pub.station"]}


def test_a_source_marked_served_from_pgdt_pub_is_a_publish_declaration():
    mani = manifest(sources=[("canonical", "canonical", "node"), ("canonical", "canonical", "demand"), ("published_sets", "pub", "station")],
                    models=[("dbt_dev", "substation_pv", "table")])
    next(s for s in mani["sources"].values() if s["schema"] == "pub")["source_meta"] = {"served_from": "pgdt_pub"}
    assert verdict(mani=mani) == {}


def test_a_model_is_declared_in_every_targets_schema_and_nowhere_else():
    """dbt/profiles.yml has two targets (dev writes dbt_dev, prod writes dbt_prod): a parse of the default target names dbt_dev only, and the prod build
    of the same model is declared too. A relation in dbt_prod that is no model is still undeclared."""
    assert dtb.TARGET_SCHEMAS == ("dbt_dev", "dbt_prod") == dtb.target_schemas()
    assert "ci" in yaml.safe_load(dtb.PROFILES.read_text(encoding="utf-8"))["pgdt"]["outputs"]      # the ci target builds nothing: a relation in its schema is undeclared
    assert f"{LAB}.dbt_prod.substation_pv" in dtb.declared(MANIFEST) and f"{LAB}.dbt_dev.substation_pv" in dtb.declared(MANIFEST)
    prod = CATALOGUE + [row("dbt_prod", "substation_pv", listed="f")]
    assert verdict(rows=prod) == {}
    assert verdict(rows=prod + [row("dbt_prod", "planted", listed="f")]) == {"undeclared": [f"{LAB}.dbt_prod.planted"]}
    ci = verdict(rows=prod + [row("dbt_ci", "substation_pv", listed="f")])
    assert list(ci) == ["undeclared"] and len(ci["undeclared"]) == 1 and ci["undeclared"][0].endswith(".dbt_ci.substation_pv")
    assert f"{LAB}.dbt_prod.substation_pv" not in dtb.declared(MANIFEST, schemas=())            # without the profile's schemas, only the parsed one
    assert f"{LAB}.dbt_prod.t1" not in dtb.declared(MANIFEST)                                    # a test builds no relation in any target


def test_an_ephemeral_model_and_a_test_declare_no_table():
    mani = manifest(sources=[("canonical", "canonical", "node"), ("canonical", "canonical", "demand"), ("pgdt_pub", "pub", "station")], models=[("dbt_dev", "substation_pv", "ephemeral")])
    assert verdict(mani=mani) == {"undeclared": [f"{LAB}.dbt_dev.substation_pv"]}
    assert f"{LAB}.dbt_dev.t1" not in dtb.declared(mani)


def test_a_relation_hidden_from_the_reading_role_is_still_judged():
    lab, _, hidden = dtb.lab_catalogue(CATALOGUE + [row("digital_twin", "v_planted", kind="v", listed="f")])
    assert f"{LAB}.digital_twin.v_planted" in lab and hidden == {f"{LAB}.dbt_dev.substation_pv", f"{LAB}.digital_twin.v_planted"}


# ---- what is out of scope, and only that ------------------------------------------------------------------------------------------------------
def test_the_out_of_scope_relations_are_left_out_with_their_reason():
    rows = CATALOGUE + [row("validation", "flow_truth_rule"), row("pg_temp_3", "scratch"), row("information_schema", "tables", kind="v"),
                        row("public", "spatial_ref_sys", extension="t"), row("lab_data", "estimated_demand_fy2024_tepco", partition="t"), row("public_data", "meti_demand_stats", evaluation="t")]
    lab, left, _ = dtb.lab_catalogue(rows)                     # the catalogue marks public_data.meti_demand_stats evaluation_only
    assert lab == {f"{LAB}.canonical.node", f"{LAB}.canonical.demand", f"{LAB}.dbt_dev.substation_pv"}
    assert sum(left.values()) == 6 and left[dtb.WHY_EVALUATION] == 1 and left[dtb.WHY_PARTITION] == 1 and left[dtb.WHY_EXTENSION] == 1


def test_the_migration_ledger_is_left_out_and_its_neighbours_are_not():
    # #552: Flyway's history, the pre-Flyway ledger and the view over both are the release tool's, by exact name; another metadata relation stays in scope
    ledger = [row("metadata", "flyway_schema_history"), row("metadata", "schema_migrations_before_flyway"), row("metadata", "schema_migrations", kind="v")]
    kept, left, _ = dtb.lab_catalogue(ledger + [row("metadata", "dataset_owner"), row("metadata", "flyway_schema_history_copy")])
    assert left == {dtb.WHY_LEDGER: 3}
    assert {rel.split(".", 1)[1] for rel in kept} == {"metadata.dataset_owner", "metadata.flyway_schema_history_copy"}
    assert dtb.out_of_scope("staging", name="schema_migrations") is None          # the name alone, in another schema, is in scope


def test_the_baseline_no_longer_lists_the_migration_ledger():
    text = (REPO / "governance" / "undeclared_tables_baseline.txt").read_text(encoding="utf-8")
    assert not any(line.split()[0].endswith(".metadata.schema_migrations") for line in text.splitlines() if line.strip() and not line.startswith("#"))


def test_a_new_schema_is_in_scope_without_anyone_listing_it():
    lab, _, _ = dtb.lab_catalogue([row("tenant_a", "scenario")])
    assert lab == {f"{LAB}.tenant_a.scenario"}


def test_the_query_leaves_the_validation_schema_out_itself():
    """No name of a table in those schemas leaves the database: the filter is in the SQL, built from the same list the module judges by."""
    sql, params = dtb.CATALOGUE_SQL, dtb.CATALOGUE_PARAMS
    assert "n.nspname <> ALL(%s) AND left(n.nspname, %s) <> %s" in sql            # bound as values, never formatted in (#345)
    assert set(params[0]) == {"validation", "information_schema"} == set(dtb.OUT_OF_SCOPE_SCHEMAS) and params[1:] == (3, "pg_")
    from dt.db import client as dbc  # the statement the server receives, bound by dt.db
    bound = dbc._statement(sql, params)
    assert "n.nspname <> ALL('{information_schema,validation}') AND left(n.nspname, 3) <> 'pg_'" in bound
    assert "information_schema.tables" in sql and "relispartition" in sql and "deptype = 'e'" in sql
    assert "metadata.table_catalog" in sql and "usage IN ('evaluation_only', 'source')" in sql


# ---- the baseline list: shrinks, never grows ---------------------------------------------------------------------------------------------------
def test_a_listed_undeclared_table_does_not_fail():
    rows = CATALOGUE + [row("lab_data", "old")]
    base = {f"{LAB}.lab_data.old": "estimation"}
    assert verdict(rows=rows, baseline=base, first=base) == {}


def test_the_list_cannot_grow():
    rows = CATALOGUE + [row("lab_data", "old"), row("lab_data", "new")]
    first = {f"{LAB}.lab_data.old": "estimation"}
    grown = {**first, f"{LAB}.lab_data.new": "estimation"}
    assert verdict(rows=rows, baseline=grown, first=first) == {"the list grew": [f"{LAB}.lab_data.new"]}


def test_a_listed_table_that_is_declared_or_gone_must_leave_the_list():
    base = {f"{LAB}.canonical.node": "platform", f"{LAB}.lab_data.dropped": "estimation"}
    assert verdict(baseline=base, first=base) == {"declared now, delete the line": [f"{LAB}.canonical.node"],
                                                  "gone from the catalogue, delete the line": [f"{LAB}.lab_data.dropped"]}


def test_an_owner_must_be_a_role():
    rows = CATALOGUE + [row("lab_data", "old")]
    base = {f"{LAB}.lab_data.old": "somebody"}
    assert verdict(rows=rows, baseline=base, first=base) == {"owner is not a role": [f"{LAB}.lab_data.old"]}


def test_the_list_text_needs_its_date_and_one_owner_per_line():
    date, entries, problems = dtb.read_baseline("# as of 2026-11-26\nlab_database.a.b  platform\nlab_database.a.c\na.b platform\nlab_database.a.b  platform\n")
    assert date == "2026-11-26" and entries == {"lab_database.a.b": "platform"} and len(problems) == 3
    assert dtb.read_baseline("lab_database.a.b platform\n")[2] == ["the baseline list carries no '# as of YYYY-MM-DD' line"]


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
    assert dtb.first_version(f, repo) is None                              # not committed yet: the working copy counts as the first version
    f.write_text("# as of 2026-11-26\nlab_database.lab_data.old  estimation\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "baseline")
    f.write_text("# as of 2026-11-26\nlab_database.lab_data.old  estimation\nlab_database.lab_data.new  estimation\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "a later change adds a line")
    first = dtb.read_baseline(dtb.first_version(f, repo))[1]
    now = dtb.read_baseline(f.read_text(encoding="utf-8"))[1]
    assert first == {"lab_database.lab_data.old": "estimation"}
    rows = CATALOGUE + [row("lab_data", "old"), row("lab_data", "new")]
    assert verdict(rows=rows, baseline=now, first=first) == {"the list grew": ["lab_database.lab_data.new"]}


# ---- the planted faults, and a mutant without the comparison -----------------------------------------------------------------------------------
def planted(m):
    """{id: (verdict, the problem kind it must hold, or None where it must be clean)}, judged by the module `m` (declared_tables or its mutant)."""
    cat = {f"{LAB}.canonical.node", f"{LAB}.canonical.demand", f"{PUB}.pub.station"}
    dec = {f"{LAB}.canonical.node", f"{PUB}.pub.station"}
    base = {f"{LAB}.canonical.demand": "platform"}
    withheld = {r.replace(".canonical.", ".exp_estimation."): o for r, o in base.items()}     # the same database, a schema the copy withholds
    both, own = {**base, **withheld}, ("platform",)
    gone = "gone from the catalogue, delete the line"
    return {
        "a clean catalogue": (m.judge(cat, dec, base, base, own), None),
        "an undeclared table": (m.judge(cat | {f"{LAB}.canonical.planted"}, dec, base, base, own), "undeclared"),
        "an undeclared publish table": (m.judge(cat | {f"{PUB}.pub.planted"}, dec, base, base, own), "undeclared"),
        "a listed table that is now declared": (m.judge(cat, dec | {f"{LAB}.canonical.demand"}, base, base, own), "declared now, delete the line"),
        "a listed table that is gone": (m.judge(cat - {f"{LAB}.canonical.demand"}, dec, base, base, own), gone),
        "a listed table gone from a schema the server has": (m.judge(cat - set(base), dec, base, base, own, m.unheld(base, ("exp_estimation",), True)), gone),
        "a listed table of a withheld schema the copy lacks": (m.judge(cat, dec, both, both, own, m.unheld(withheld, ("exp_estimation",), True)), None),
        "the same schema gone from a server without the copy's mark": (m.judge(cat, dec, both, both, own, m.unheld(withheld, ("exp_estimation",), False)), gone),
        "a list that grew": (m.judge(cat | {f"{LAB}.canonical.planted"}, dec, {**base, f"{LAB}.canonical.planted": "platform"}, base, own), "the list grew"),
        "an owner that is not a role": (m.judge(cat, dec, {f"{LAB}.canonical.demand": "somebody"}, {f"{LAB}.canonical.demand": "somebody"}, own),
                                        "owner is not a role"),
    }


def caught(got, want):
    return (not got) if want is None else (want in got)


@pytest.mark.parametrize("label", list(planted(dtb)))
def test_the_contract_catches_each_planted_fault(label):
    got, want = planted(dtb)[label]
    assert caught(got, want), got


# ---- the development copy on ESI, which withholds schemas (db/dev_database.py) ------------------------------------------------------------------
def test_the_withheld_schemas_and_the_copy_s_mark_are_the_development_copy_s():
    sys.path.insert(0, str(REPO / "db"))
    import dev_database
    assert dtb.withheld_schemas() == tuple(sorted(dev_database.WITHHELD_SCHEMAS)) == ("archive", "exp_estimation")
    assert dtb.copy_setting() == (dev_database.COPY_SETTING, dev_database.COPY_VALUE) == ("pgdt.copy", "development")
    assert dtb.PRESENT_SQL.count("%s") == 1 and "pg_namespace" in dtb.PRESENT_SQL
    assert dtb.COPY_SQL == "SELECT current_setting(%s, true)"                 # missing_ok: a server without the mark answers NULL, never an error


def test_a_baseline_line_of_a_withheld_schema_is_set_aside_on_the_copy_alone():
    db = next(iter(dtb.lab_catalogue(CATALOGUE)[0])).split(".")[0]      # the warehouse database's name, as the catalogue gives it
    base = {f"{db}.exp_estimation.trial": "estimation", f"{db}.canonical.gone": "platform", "pgdt_pub.exp_estimation.x": "platform"}
    assert dtb.unheld(base, ("exp_estimation",), True) == [f"{db}.exp_estimation.trial"]
    assert dtb.unheld(base, (), True) == []
    # the warehouse, or any server without the copy's mark: nothing is set aside, even with the schema gone (a DROP SCHEMA stays red)
    assert dtb.unheld(base, ("exp_estimation",), False) == []
    v = dtb.judge(set(), set(), base, base, ("platform", "estimation"), dtb.unheld(base, ("exp_estimation",), False))
    assert f"{db}.exp_estimation.trial" in v["gone from the catalogue, delete the line"]
    v = dtb.judge(set(), set(), base, base, ("platform", "estimation"), dtb.unheld(base, ("exp_estimation",), True))
    assert v["gone from the catalogue, delete the line"] == sorted([f"{db}.canonical.gone", "pgdt_pub.exp_estimation.x"])


def test_the_runner_reads_the_copy_s_mark_before_it_sets_anything_aside():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    c43 = src[src.index("# C43 "):src.index("# end of contracts")]
    assert "_c43_copy = _dtb.on_copy(q(_dtb.COPY_SQL, (_c43_setting,)), _c43_value)" in c43
    assert c43.index("_c43_copy = ") < c43.index("if _c43_copy:") < c43.index("_dtb.PRESENT_SQL") < c43.index("_dtb.unheld(_c43_base, _c43_absent, _c43_copy)")
    # a server without the mark (the warehouse of record) is named in the verdict line with the setting it lacks, never an error (#853)
    assert '("" if _c43_copy else f"; the copy\'s mark {_c43_setting} is not set on this server' in c43


COMPARISON = "    undeclared = sorted(catalogue - dbt_declared - set(baseline))\n"


def mutant():
    """declared_tables with the comparison removed: nothing is ever undeclared."""
    src = (REPO / "governance" / "declared_tables.py").read_text(encoding="utf-8")
    assert src.count(COMPARISON) == 1
    mod = types.ModuleType("declared_tables_mutant")
    mod.__file__ = str(REPO / "governance" / "declared_tables.py")
    exec(compile(src.replace(COMPARISON, "    undeclared = []\n"), mod.__file__, "exec"), mod.__dict__)
    return mod


def test_a_mutant_without_the_comparison_is_caught_by_the_planted_faults_and_by_these_tests():
    m = mutant()
    missed = [label for label, (got, want) in planted(m).items() if not caught(got, want)]
    assert "an undeclared table" in missed
    lab, _, _ = m.lab_catalogue(CATALOGUE + [row("lab_data", "planted")])
    assert m.judge(lab, m.declared(MANIFEST), {}, None, ()) == {}           # the mutant lets the planted table through, which the tests above refuse
    with pytest.raises(AssertionError):
        assert m.judge(lab, m.declared(MANIFEST), {}, None, ()) == {"undeclared": [f"{LAB}.lab_data.planted"]}


# ---- the real files ----------------------------------------------------------------------------------------------------------------------------
def test_the_real_baseline_list_is_well_formed_dated_and_owned():
    date, entries, problems = dtb.read_baseline(dtb.BASELINE.read_text(encoding="utf-8"))
    assert not problems and date == "2026-11-26" and entries
    assert set(entries.values()) <= set(dtb.roles())
    assert all(r.split(".")[0] in (LAB, PUB) for r in entries)
    assert not any(r.split(".")[1] in dtb.OUT_OF_SCOPE_SCHEMAS or r.split(".")[1].startswith("pg_") for r in entries)
    assert all(r.split(".")[1] == dtb.PUBLISH_SCHEMA for r in entries if r.startswith(PUB + "."))


def test_the_publish_schema_is_read_from_the_pub_grants_file():
    pub = dtb.publish_catalogue(yaml.safe_load(dtb.PUB_GRANTS.read_text(encoding="utf-8")))
    assert {f"{PUB}.pub.station", f"{PUB}.pub.station_series", f"{PUB}.pub.station_headroom"} <= pub


def test_the_parse_placeholders_are_the_bundle_s():
    spec = importlib.util.spec_from_file_location("build_bundle_for_c43", REPO / "conf" / "deploy" / "build_bundle.py")
    bb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bb)
    assert dtb.PARSE_ENV == bb.PARSE_ENV


@pytest.mark.skipif(dtb.dbt_executable(REPO) is None, reason="dbt/.venv holds no dbt here (uv sync --frozen in dbt/)")
def test_dbt_parse_with_the_placeholders_writes_a_manifest_despite_the_guard(monkeypatch):
    """The real parse C43 runs, with dbt's locked environment: the on-run-start guard renders in it (2026-12-04: it refused the old placeholder port 5432)."""
    for name in ("DBT_HOST", "DBT_PORT", "DBT_TARGET"):
        monkeypatch.delenv(name, raising=False)
    manifest = dtb.parse_manifest(REPO)
    assert any(k.startswith("model.") for k in manifest["nodes"])


def _stand_in_dbt(tmp_path, monkeypatch, fail=None):
    """A checkout whose dbt/.venv holds a dbt that writes an empty manifest on `parse` and exits 1 on the command `fail`; returns the commands run."""
    exe = tmp_path / "dbt" / ".venv" / "bin" / "dbt"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    ran = []

    def fake_run(cmd, cwd, env, **kw):
        ran.append(cmd[1:])
        if cmd[1] == "parse":
            target = pathlib.Path(cmd[cmd.index("--target-path") + 1])
            (target / "manifest.json").write_text('{"nodes": {}}', encoding="utf-8")
        assert cwd == str(tmp_path / "dbt") and env["DBT_DBNAME"] == "parse_only" and env["DBT_LOG_PATH"]
        return subprocess.CompletedProcess(cmd, 1 if cmd[1] == fail else 0, "", "no package")

    monkeypatch.setattr(dtb.subprocess, "run", fake_run)
    return ran


def test_the_locked_packages_are_installed_before_the_parse(tmp_path, monkeypatch):
    """dbt/package-lock.yml's packages (dbt_utils) are what a parse of models/schema.yml needs: `dbt deps` runs first, and a failed one stops C43."""
    ran = _stand_in_dbt(tmp_path, monkeypatch)
    assert dtb.parse_manifest(tmp_path) == {"nodes": {}}
    assert [c[0] for c in ran] == ["deps", "parse"] and ran[0] == ["deps"]
    ran = _stand_in_dbt(tmp_path / "again", monkeypatch, fail="deps")
    with pytest.raises(dtb.ManifestError, match="dbt deps failed"):
        dtb.parse_manifest(tmp_path / "again")
    assert ran == [["deps"]]


def test_no_other_dbt_deps_can_run_while_the_packages_are_in_use(tmp_path, monkeypatch):
    """`dbt deps` removes a package before it unpacks it again: while one command uses the packages, another process cannot take the lock
    (pgdt_verify's manual run of 2026-12-10 failed the C36 `dbt ls` test beside C43's parse in another pytest worker)."""
    ran = _stand_in_dbt(tmp_path, monkeypatch)

    def free():
        try:
            with FileLock(dtb.lock_path(tmp_path), timeout=0):       # a separate lock object and file handle: blocked by the holder's
                return True
        except Timeout:
            return False

    with dtb.packages_installed(tmp_path) as exe:
        assert exe == dtb.dbt_executable(tmp_path) and ran == [["deps"]]
        assert not free()
    assert free()
    assert dtb.lock_path(tmp_path) != dtb.lock_path(tmp_path / "other") and not dtb.lock_path(REPO).is_relative_to(REPO)    # never a file of the tree


def test_a_missing_dbt_environment_is_an_error_not_an_empty_declaration(tmp_path):
    with pytest.raises(dtb.ManifestError) as err:
        dtb.parse_manifest(tmp_path)
    assert "uv sync --frozen" in str(err.value)


def test_the_runner_section_is_a_database_contract_that_runs_no_self_test():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    import contract_scope as cs
    sec = src[src.index("# C43 "):src.index("# end of contracts")]
    assert "C43" in cs.DB_CONTRACTS and "C43" not in cs.STATE_CONTRACTS
    assert src.index("# C43 ") < src.index("# end of contracts")
    assert "q(_dtb.CATALOGUE_SQL, _dtb.CATALOGUE_PARAMS)" in sec and "_dtb.judge(" in sec
    assert "_dtb.first_version(" in sec and "_dtb.roles()" in sec and "a set is empty" in sec
    assert "self_test(" not in sec


def test_a_server_without_the_copys_mark_is_not_the_copy():
    """The warehouse of record has no mark: COPY_SQL answers NULL, which reaches C43 as no row at all (2026-12-11, IndexError on pgdt-svc)."""
    setting, value = dtb.copy_setting()
    assert setting and value
    assert dtb.on_copy([], value) is False
    assert dtb.on_copy([[]], value) is False
    assert dtb.on_copy([["something else"]], value) is False
    assert dtb.on_copy([[value]], value) is True

