"""The loader DAGs (orchestration/dags/pgdt_load_*.py, declared in orchestration/pgdt_loaders.py; issue #743), without Airflow.

CI has no Airflow, so each DAG file is loaded against stand-ins for the names it imports, and what it builds is read: one DAG per family and one
family per DAG file; due >> the loaders in order; each loader's tables as its asset outlets and the family's source as its inlet;
every writer in the one pool, which start_airflow.sh sets; the lock checked before each loader; ALLOW_DB_WRITE=1 on the gated loaders alone; the
cadence read from the catalogue, every table of a family given one cadence by migrate_076 and no cadence typed in the DAG files; pgdt_dbt
scheduled on the tables a dbt source reads. The due task and a loader task are also run in bash against a stand-in Python.
"""
import ast
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
ORCH = REPO / "orchestration"
DAGS = ORCH / "dags"
# The migrations that write a loader table's cadence: migrate_076 for the tables it found, and the migration that creates a later family's tables.
CADENCE_MIGRATIONS = ("migrate_076_loader_cadence.sql", "migrate_202612161200_ksj_railway.sql",
                      "migrate_202612161600_estat_econ_census_2021.sql", "migrate_202612161800_ksj_zoning.sql",
                      "migrate_202612162000_estat_municipal_stats.sql", "migrate_202612162100_plateau_buildings.sql",
                      "migrate_202612162200_estat_pop_census_2020.sql", "migrate_202612231100_egc_sales_cadence.sql",
                      "migrate_202612232000_area_supply_cadence.sql")
MIGRATION = "\n".join((REPO / "db" / name).read_text(encoding="utf-8") for name in CADENCE_MIGRATIONS)


class _Dag:
    made: list = []

    def __init__(self, **kw):
        self.kw = kw
        _Dag.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Op:
    made: list = []
    edges: list = []

    def __init__(self, task_id, **kw):
        self.task_id, self.kw = task_id, kw
        _Op.made.append(self)

    def __rshift__(self, other):
        _Op.edges.append((self.task_id, other.task_id))
        return other


class _Asset:
    def __init__(self, name, uri):
        self.name, self.uri = name, uri


def _load(monkeypatch, path, repo=None):
    """The DAG file at `path`, loaded against the stand-ins: (its DAG's arguments, {task_id: task}, edges, the pgdt_loaders it read). `repo`, when
    given, is the checkout the tasks run in (PGDT_REPO): a test that runs a command passes a throwaway one, never this checkout."""
    stubs = {
        "airflow": {}, "airflow.providers": {}, "airflow.providers.standard": {}, "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": _Op},
        "airflow.sdk": {"DAG": _Dag, "Asset": _Asset, "AssetOrTimeSchedule": lambda **kw: types.SimpleNamespace(**kw),
                        "Param": lambda default=None, **kw: types.SimpleNamespace(default=default, **kw),
                        "CronTriggerTimetable": lambda cron, **kw: types.SimpleNamespace(cron=cron, **kw)},
        "pendulum": {"datetime": lambda *a, **k: ("start", a, k)},
    }
    for name, attrs in stubs.items():
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    for name in ("PGDT_REPO", "PGDT_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    if repo is not None:
        monkeypatch.setenv("PGDT_REPO", pathlib.Path(repo).as_posix())
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    for name in ("pgdt_pins", "pgdt_loaders"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.syspath_prepend(str(ORCH))
    _Dag.made, _Op.made, _Op.edges = [], [], []
    spec = importlib.util.spec_from_file_location(f"{path.stem}_under_test", path)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    (dag,) = _Dag.made
    import pgdt_loaders
    return dag.kw, {t.task_id: t for t in _Op.made}, list(_Op.edges), pgdt_loaders


@pytest.fixture
def loaders(monkeypatch):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    monkeypatch.delitem(sys.modules, "pgdt_pins", raising=False)
    monkeypatch.delitem(sys.modules, "pgdt_loaders", raising=False)
    monkeypatch.syspath_prepend(str(ORCH))
    import pgdt_loaders
    return pgdt_loaders


def _cadences():
    """{table: cadence} from migrate_076's VALUES list and the later migrations' rows, inserted or updated (the EGC's, #1629; the area
    supply-demand tables', #1764)."""
    out = {f"{s}.{t}": c for s, t, c in re.findall(r"\('(\w+)', '(\w+)',\s*'([^']+)',", MIGRATION)}
    updated = r"UPDATE metadata\.table_catalog SET update_freq = '([^']+)'[^;]*? WHERE schema_name = '(\w+)' AND table_name = '(\w+)';"
    return out | {f"{s}.{t}": c for c, s, t in re.findall(updated, MIGRATION)}


def test_there_is_one_dag_file_per_family_and_one_family_per_loader_dag_file(loaders):
    files = sorted(p.stem for p in DAGS.glob("pgdt_load_*.py"))
    assert files == sorted(f.dag_id for f in loaders.FAMILIES.values())
    for key, family in loaders.FAMILIES.items():
        text = (DAGS / f"{family.dag_id}.py").read_text(encoding="utf-8")
        assert f'pgdt_loaders.FAMILIES["{key}"]' in text and "pgdt_loaders.build(FAMILY, BashOperator, Asset)" in text


@pytest.mark.parametrize("dag_file", sorted(p.name for p in DAGS.glob("pgdt_load_*.py")))
def test_each_loader_dag_runs_due_then_its_loaders_in_order(monkeypatch, dag_file):
    kw, tasks, edges, loaders = _load(monkeypatch, DAGS / dag_file)
    family = loaders.FAMILIES[kw["dag_id"].removeprefix("pgdt_load_")]
    order = ["due"] + [loader.task_id for loader in family.loaders]       # no task moves the clone: the deploy does (#1057)
    # a loader after one that can skip (a year loader, #1418) also waits on due, and runs unless something upstream failed
    after_skip = [b.task_id for a, b in zip(family.loaders, family.loaders[1:], strict=False) if a.fiscal_year]
    chain = list(zip(order, order[1:], strict=False))
    if family.wap:                                                          # Write-Audit-Publish (#1460): every staging loader >> audit >> publish
        chain += [(loader.task_id, "audit") for loader in family.loaders if loader.writes] + [("audit", "publish")]
        order += ["audit", "publish"]
    assert list(tasks) == order and sorted(edges) == sorted(chain + [("due", t) for t in after_skip])
    for task_id in order[1:]:
        rule = "none_failed" if task_id == "audit" else "none_failed_min_one_success" if task_id in after_skip else None
        assert tasks[task_id].kw.get("trigger_rule") == rule
    if family.yearly:                                                     # #1418: the year a person names on a manual run; none by default
        params = kw["params"]
        assert params["fiscal_year"].default is None and params["fiscal_year"].type == ["null", "integer"]
        assert ("utilities" in params) is bool(family.utilities)
        if family.utilities:
            assert params["utilities"].default is None and params["utilities"].items["enum"] == list(family.utilities)
    else:
        assert "params" not in kw
    schedule = kw["schedule"]
    if family.on_release:                                                # CLOCK, or a release of its own source (#1408), whichever comes first
        assert (schedule.timetable.cron, schedule.timetable.timezone) == (loaders.CLOCK, "Asia/Tokyo")
        assert (schedule.assets.name, schedule.assets.uri) == loaders.source_asset(family)
    else:
        assert schedule == loaders.CLOCK
    assert loaders.CLOCK == "0 15 * * *" and kw["catchup"] is True and kw["max_active_runs"] == 1
    assert kw["start_date"][2] == {"tz": "Asia/Tokyo"} and kw["default_args"] == {"owner": "platform"}
    assert "loader" in kw["tags"] and kw["doc_md"]
    assert tasks["due"].kw["skip_on_exit_code"] == 99 and "pool" not in tasks["due"].kw              # due only reads; its 99 skips the loaders
    assert "dt.ingest.cadence import main" in tasks["due"].kw["bash_command"]
    assert tasks["due"].kw["bash_command"].endswith(f'--run-id "${{AIRFLOW_CTX_DAG_RUN_ID:-}}" {" ".join(family.source_tables)}')


@pytest.mark.parametrize("dag_file", sorted(p.name for p in DAGS.glob("pgdt_load_*.py")))
def test_each_loader_declares_its_tables_as_outlets_and_its_source_as_inlet_and_writes_in_the_pool(monkeypatch, dag_file):
    kw, tasks, _, loaders = _load(monkeypatch, DAGS / dag_file)
    family = loaders.FAMILIES[kw["dag_id"].removeprefix("pgdt_load_")]
    for loader in family.loaders:
        t = tasks[loader.task_id]
        database = sys.modules["pgdt_pins"].DBT_ENV["DBT_DBNAME"]                                  # the dbt profile's database: one dataset with dbt's source
        writes = (loaders.AUDIT_TABLE,) if family.wap and loader.writes else loader.writes          # a wap family's loaders stage (#1460); a landing does not
        names = [loaders.asset_name(n) for n in writes]                                             # the estimates schema as the warehouse names it
        assert [(a.name, a.uri) for a in t.kw["outlets"]] == [(n, f"postgres://pgdt-db:5432/{database}/{n.replace('.', '/')}") for n in names]
        assert [(a.name, a.uri) for a in t.kw["inlets"]] == [(f"source.{family.key}", f"pgdt-source://{family.key}")]
        assert t.kw["pool"] == loaders.POOL and t.kw["skip_on_exit_code"] == (99 if loader.fiscal_year else None)
        cmd = t.kw["bash_command"]
        # a module run with -m, or a callable 'pkg.mod:name' (pgdt_pins.call), as the loader names it
        how = f"-m {loader.run}" if ":" not in loader.run else "from {} import {}".format(*loader.run.split(":"))
        lock, run = cmd.index("-m dt.db.lock --status"), cmd.index(how)
        assert lock < cmd.index("refusing to write") < run                                          # the lock is FREE before the loader starts
        assert ("ALLOW_DB_WRITE=1 " in cmd) is loader.gated and cmd.count("ALLOW_DB_WRITE=1") <= 1
        assert t.kw["env"]["DLT_USE_JSON"] == "simplejson"                                         # dlt never loads orjson (#1844)
        assert t.kw["env"]["ALLOW_DB_WRITE"] == "" and t.kw["execution_timeout"].total_seconds() == loader.minutes * 60
        assert cmd.rstrip().endswith(sys.modules["pgdt_pins"].call(loader.run, loaders.loader_args(loader, family.wap)))
        assert ('--fiscal-year "$FY"' in cmd) is loader.fiscal_year and ("$MINE" in cmd) is bool(loader.utilities)
        assert (" --stage " in cmd) is (family.wap and bool(loader.writes))


def test_every_loader_is_a_module_of_the_checkout_that_runs_with_dash_m_or_a_callable_of_one(loaders):
    for family in loaders.FAMILIES.values():
        for loader in family.loaders:
            module, _, name = loader.run.partition(":")
            path = REPO / (module.replace(".", "/") + ".py")
            text = path.read_text(encoding="utf-8")
            if name:                                         # new work: a callable, no __main__ guard (the entry-point hook)
                assert re.search(rf"^def {name}\(argv=None\):", text, re.M) and 'if __name__ == "__main__"' not in text, loader.run
            else:
                assert 'if __name__ == "__main__"' in text, loader.run
            if loader.gated:
                assert "ALLOW_DB_WRITE" in text and loader.args.split()[-1:] in (["--load"], ["--apply"]), loader.run    # the loaders whose write is gated by it


def test_every_writing_ingest_module_is_a_loader_here_or_named_with_its_reason(loaders):
    """The inventory: each dt/ingest module that writes the warehouse runs in a family, or the module's docstring says why it does not."""
    run = {loader.run.partition(":")[0].rsplit(".", 1)[-1] for f in loaders.FAMILIES.values() for loader in f.loaders}
    writers = {p.stem for p in (REPO / "dt" / "ingest").glob("*.py")
               if re.search(r"\b(INSERT INTO|COPY) (public_data|lab_[a-z]+)\.",p.read_text(encoding="utf-8"))
               or p.stem.startswith("ingest_flow_measured")}
    doc = ast.get_docstring(ast.parse((ORCH / "pgdt_loaders.py").read_text(encoding="utf-8")))
    # the modules each bullet of "What is not here" excludes: the names before the bullet's first colon
    heads = [line[2:].split(":", 1)[0] for line in doc.split("What is not here", 1)[1].splitlines() if line.startswith("- dt/ingest/")]
    excluded = {name for head in heads for name in re.findall(r"(\w+)\.py", head)}
    assert excluded == writers - run                                                             # every writer is run or excluded, with its reason
    assert not run & excluded                                                                    # and none is both


def test_every_table_a_loader_writes_has_one_cadence_in_migrate_076(loaders):
    """That the cadence reader reads each word is tests/unit/test_cadence.py's."""
    cadences = _cadences()
    tables = {t for f in loaders.FAMILIES.values() for t in f.source_tables}                 # a derived table follows its family's sources
    assert set(cadences) == tables
    for family in loaders.FAMILIES.values():
        assert len({cadences[t] for t in family.source_tables}) == 1, family.key              # one DAG loads on one cadence


def test_no_cadence_is_typed_in_a_dag_file_or_in_the_declarations(loaders):
    words = set(_cadences().values()) | {"weekly", "@daily", "@monthly", "@yearly", "@quarterly"}
    for path in [ORCH / "pgdt_loaders.py", *DAGS.glob("pgdt_load_*.py")]:
        code = "\n".join(line.split("#", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith(('"""', "'''")))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)} - {ast.get_docstring(tree)}
        assert not {s for s in strings if s in words}, path.name
        assert "cron" not in code.lower() or path.name == "pgdt_loaders.py"
    assert loaders.CLOCK == "0 15 * * *"                                                       # the one clock: when the DAG asks the catalogue


def test_the_pool_is_set_on_every_airflow_start_with_its_one_slot(loaders):
    start = (ORCH / "wsl" / "start_airflow.sh").read_text(encoding="utf-8")
    assert f"airflow pools set {loaders.POOL} {loaders.POOL_SLOTS} " in start
    assert start.index("airflow db migrate") < start.index("airflow pools set") < start.index("start scheduler")


def test_asset_names_refuse_anything_but_schema_table(loaders):
    for bad in ("flow_measured", "a.b; drop", "Public.x", "a.b.c"):
        with pytest.raises(ValueError):
            loaders.asset_uri(bad)
    database = sys.modules["pgdt_pins"].DBT_ENV["DBT_DBNAME"]
    assert loaders.asset_uri("public_data.jepx_spot") == f"postgres://pgdt-db:5432/{database}/public_data/jepx_spot"
    assert loaders.asset_name("validation.station_key_map") == "validation.station_key_map"     # decision 0082: no refusal list; dbt's YAML decides
    import yaml
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (schema,) = [s["schema"] for s in sources if s["name"] == "estimates"]
    assert loaders.asset_name("estimates.estimated_demand") == f"{schema}.estimated_demand"     # the pgdt name, as the warehouse names the schema


def test_a_publication_database_table_is_named_by_the_same_function_and_never_meets_a_warehouse_name(loaders):
    kpi = "pgdt_pub.scenario.scenario_result_kpi"
    assert loaders.asset_name("scenario.scenario_result_kpi", database="pgdt_pub") == kpi == loaders.asset_name(kpi)
    assert loaders.asset_uri(kpi) == "postgres://pgdt_pub:5432/pgdt_pub/scenario/scenario_result_kpi"
    assert loaders.asset_uri("metadata.build_info", database="pgdt_pub") == "postgres://pgdt_pub:5432/pgdt_pub/metadata/build_info"
    assert loaders.asset_name("metadata.build_info") == "metadata.build_info" != loaders.asset_name("metadata.build_info", database="pgdt_pub")
    assert loaders.asset_name("estimates.x", database="pgdt_pub") == "pgdt_pub.estimates.x"     # the warehouse's schema rename is the warehouse's alone
    for bad, database in (("pgdt_pub.a.b.c", None), ("a", "pgdt_pub"), ("a.b", "pgdt"), ("other.a.b", None)):
        with pytest.raises(ValueError):
            loaders.asset_uri(bad, database)


def test_pgdt_dbt_is_fed_by_tables_the_loaders_write(loaders):
    written = {t for f in loaders.FAMILIES.values() for t in f.tables}
    assert set(loaders.DBT_FEEDS) <= written and loaders.FLOW in loaders.DBT_FEEDS
    (fit_area,) = loaders.FAMILIES["fit_area"].loaders                                        # a FIT area-table load rebuilds the capacity model (#1397)
    assert fit_area.run == "dt.ingest.fit_area_tables" and "public_data.fit_area_pv" in fit_area.writes
    assert fit_area.args == "--fetch --load" and fit_area.gated                                 # one task lands the new quarters, then loads (#1734)
    assert loaders.DBT_FEEDS["public_data.fit_area_pv"] == "public_data.fit_area_pv"
    assert loaders.dbt_selection().split() == [f"source:{s}+" for s in loaders.DBT_FEEDS.values()]
    text = (DAGS / "pgdt_dbt.py").read_text(encoding="utf-8")
    assert "schedule=AssetAny(*FEEDS)" in text and "*/15" not in text and re.search(r"BashOperator\(\s*\*\*dbt_task\(", text)
    assert sys.modules["pgdt_pins"].dbt_task("t", "build", 1)["pool"] == loaders.POOL == "pgdt_warehouse_write"     # every dbt task runs in the loaders' pool


def test_the_flow_family_never_runs_the_kansai_apply_or_the_project_leads_syscapa_load(loaders):
    runs = {loader.run: loader.args for f in loaders.FAMILIES.values() for loader in f.loaders}
    assert runs["dt.ingest.ingest_kansai_official_roster"] == ""                               # without `apply`: the station register untouched
    assert "dt.ingest.ingest_official_syscapa" not in runs
    assert all(t.startswith("public_data.") for f in loaders.FAMILIES.values() for t in f.source_tables)   # public data only
    derived = {t for f in loaders.FAMILIES.values() for loader in f.loaders if loader.derived for t in loader.writes}
    assert derived == {"estimates.pv_regional_gen", "public_data.pv_capacity_commercial_cells"}  # and the partitions built from them (#1522, #1963)


def test_the_msm_family_builds_the_years_potential_pv_after_its_weather(loaders):
    msm = loaders.FAMILIES["msm"]
    assert [loader.task_id for loader in msm.loaders] == ["msm_weather", "pv_potential"]
    pv = msm.loaders[1]
    assert (pv.run, pv.args, pv.gated, pv.fiscal_year, pv.derived) == ("dt.foundation.pv_potential:main", "--apply", True, True, True)
    assert pv.writes == ("estimates.pv_regional_gen",) and "--replace" not in pv.args       # no task replaces a stored year
    assert msm.source_tables == ("public_data.msm_weather",) and msm.tables == ("public_data.msm_weather", "estimates.pv_regional_gen")


# ---- the commands, run in bash against a stand-in Python ---------------------------------------------------------------------------------------

def _fake_repo(tmp_path, lock, stub_loaders=False):
    """A checkout whose .venv/bin/python records its arguments, exits `lock` for `-m dt.db.lock --status`, and runs the real cadence module.
    With `stub_loaders`, a year loader (flow, METI, MSM, the area records) is recorded and exits 0 instead of running."""
    py = tmp_path / ".venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text(
        "#!/bin/bash\n"
        'echo "$*" >> "$SEEN"\n'
        f'case "$*" in *dt.db.lock*) exit {lock} ;; esac\n'
        + ('case "$*" in *dt.ingest.ingest_flow_measured*|*dt.ingest.ingest_meti_fy2024*|*dt.ingest.ingest_egc_voltage*|*dt.ingest.ingest_fit_setsubi_national*|*dt.ingest.etl_msm_gpv*|*dt.ingest.ingest_area_jukyu*) exit 0 ;; esac\n'
           if stub_loaders else "")
        +
        f'exec "{sys.executable}" "$@"\n', encoding="utf-8")
    py.chmod(0o755)
    return py


def _run(task, tmp_path, extra=None):
    cmd = task.kw["bash_command"]
    assert f'cd "{tmp_path.as_posix()}"' in cmd and str(REPO) + '"' not in cmd                  # the throwaway checkout, never this one
    env = {"PATH": "/usr/bin:/bin", "SEEN": str(tmp_path / "seen"), "PYTHONPATH": str(REPO), **task.kw["env"], **(extra or {})}
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env=env, cwd=tmp_path)


def test_a_loader_does_not_start_unless_the_lock_is_free(monkeypatch, tmp_path):
    _fake_repo(tmp_path, lock=1)
    _, tasks, _, _ = _load(monkeypatch, DAGS / "pgdt_load_jepx.py", repo=tmp_path)
    r = _run(tasks["jepx_spot"], tmp_path)
    assert r.returncode == 1 and "lock is not FREE" in r.stderr
    assert "jepx_spot" not in (tmp_path / "seen").read_text()                                   # the loader never started


def test_a_manual_run_is_due_and_a_run_that_names_no_day_is_red(monkeypatch, tmp_path):
    _fake_repo(tmp_path, lock=0)
    _, tasks, _, _ = _load(monkeypatch, DAGS / "pgdt_load_holidays.py", repo=tmp_path)
    r = _run(tasks["due"], tmp_path, {"AIRFLOW_CTX_DAG_RUN_ID": "manual__2026-12-11T05:00:00+00:00"})
    assert r.returncode == 0 and "a manual run loads" in r.stdout
    r = _run(tasks["due"], tmp_path, {"AIRFLOW_CTX_DAG_RUN_ID": ""})
    assert r.returncode == 1 and "cannot be judged" in r.stderr


def test_a_run_a_release_started_is_due_and_its_loaders_get_the_year(monkeypatch, tmp_path):
    """#1408: an asset-triggered run (Airflow 3 names it by when it was queued, with a random suffix) is due like a manual one."""
    _fake_repo(tmp_path, lock=0)
    _, tasks, _, loaders = _load(monkeypatch, DAGS / "pgdt_load_jepx.py", repo=tmp_path)
    r = _run(tasks["due"], tmp_path, {"AIRFLOW_CTX_DAG_RUN_ID": "asset_triggered__2026-12-22T06:00:12.345+00:00_Xy7Qa9Lp"})
    assert r.returncode == 0 and "a release started" in r.stdout
    assert tasks["jepx_spot"].kw["env"][loaders.RELEASE_YEAR_ENV] == loaders.RELEASE_YEAR           # rendered by Airflow from the event's extra
    assert loaders.RELEASE_YEAR_ENV not in tasks["due"].kw["env"]
    _, holidays, _, _ = _load(monkeypatch, DAGS / "pgdt_load_holidays.py", repo=tmp_path)
    assert loaders.RELEASE_YEAR_ENV not in holidays["national_holidays"].kw["env"]                   # a family not on_release gets no year


# ---- one fiscal year per run (#1418) -------------------------------------------------------------------------------------------------------------

# What Airflow renders into a year loader's environment: the release event's extra, and the DAG's Params.
NO_EVENT = {"PGDT_RELEASE_FISCAL_YEAR": "", "PGDT_RELEASE_UTILITY": "", "PGDT_FISCAL_YEAR": "", "PGDT_UTILITIES": ""}


def _seen(tmp_path):
    seen = tmp_path / "seen"
    return seen.read_text() if seen.exists() else ""


def _year_tasks(monkeypatch, tmp_path, family):
    _fake_repo(tmp_path, lock=0, stub_loaders=True)
    return _load(monkeypatch, DAGS / f"pgdt_load_{family}.py", repo=tmp_path)[1]


def test_a_release_of_one_utility_loads_that_year_in_its_loader_and_skips_the_others(monkeypatch, tmp_path):
    tasks = _year_tasks(monkeypatch, tmp_path, "flow")
    event = {**NO_EVENT, "PGDT_RELEASE_FISCAL_YEAR": "2025", "PGDT_RELEASE_UTILITY": "CHUBU"}
    r = _run(tasks["flow"], tmp_path, event)
    assert r.returncode == 0, r.stderr
    assert "-m dt.ingest.ingest_flow_measured_fy2024 --stage --fiscal-year 2025 CHUBU\n" in _seen(tmp_path)   # staged, held year or not
    for task_id, module in (("flow_rest", "ingest_flow_measured_rest"), ("flow_tepco", "ingest_flow_measured_tepco")):
        r = _run(tasks[task_id], tmp_path, event)
        assert r.returncode == 99 and "loads none of CHUBU" in r.stderr, task_id
        assert module not in _seen(tmp_path)                                                       # never started


def test_a_year_a_person_names_is_passed_to_every_year_loader(monkeypatch, tmp_path):
    flow = _year_tasks(monkeypatch, tmp_path, "flow")
    param = {**NO_EVENT, "PGDT_FISCAL_YEAR": "2024"}
    assert _run(flow["flow"], tmp_path, param).returncode == 0
    assert "-m dt.ingest.ingest_flow_measured_fy2024 --stage --fiscal-year 2024 CHUGOKU SHIKOKU KYUSHU CHUBU\n" in _seen(tmp_path)    # its own set
    assert _run(flow["flow_tepco"], tmp_path, {**param, "PGDT_UTILITIES": "tepco KANSAI"}).returncode == 0
    assert "-m dt.ingest.ingest_flow_measured_tepco --stage --fiscal-year 2024 TEPCO\n" in _seen(tmp_path)  # KANSAI is flow_rest's
    for family, task_id, module in (("meti", "meti_demand", "ingest_meti_fy2024"), ("msm", "msm_weather", "etl_msm_gpv")):
        tasks = _load(monkeypatch, DAGS / f"pgdt_load_{family}.py", repo=tmp_path)[1]
        assert "PGDT_RELEASE_UTILITY" not in tasks[task_id].kw["env"]
        assert _run(tasks[task_id], tmp_path, param).returncode == 0
        assert f"-m dt.ingest.{module} --fiscal-year 2024\n" in _seen(tmp_path)
    tasks = _load(monkeypatch, DAGS / "pgdt_load_egc.py", repo=tmp_path)[1]                    # gated: --load, with ALLOW_DB_WRITE=1 on its command
    assert "ALLOW_DB_WRITE=1 " in tasks["egc_sales"].kw["bash_command"] and _run(tasks["egc_sales"], tmp_path, param).returncode == 0
    assert "-m dt.ingest.ingest_egc_voltage --load --fiscal-year 2024\n" in _seen(tmp_path)
    tasks = _load(monkeypatch, DAGS / "pgdt_load_fit_facilities.py", repo=tmp_path)[1]         # gated too (#1684)
    assert "ALLOW_DB_WRITE=1 " in tasks["fit_setsubi"].kw["bash_command"] and _run(tasks["fit_setsubi"], tmp_path, param).returncode == 0
    assert "-m dt.ingest.ingest_fit_setsubi_national --load --fiscal-year 2024\n" in _seen(tmp_path)


def test_a_run_that_names_no_year_skips_every_year_loader_before_it_starts(monkeypatch, tmp_path):
    for family in ("flow", "meti", "egc", "fit_facilities", "msm"):
        tasks = _year_tasks(monkeypatch, tmp_path / family, family)
        for task_id, task in tasks.items():
            if task_id in ("due", "audit", "publish", "flow_land", "egc_land", "fit_setsubi_land"):  # audit and publish drain what is staged; a landing task loads no year
                continue
            if task_id in ("isj_land", "isj"):                                                     # nor does the location reference (#2075)
                continue
            r = _run(task, tmp_path / family, NO_EVENT)
            assert r.returncode == 99 and "no fiscal year named: a clock run loads only a year an event or a person names" in r.stderr
            assert _seen(tmp_path / family) == ""                                                  # neither the lock check nor the loader ran


def test_a_year_or_a_utility_that_is_not_one_is_red(monkeypatch, tmp_path):
    tasks = _year_tasks(monkeypatch, tmp_path, "flow")
    r = _run(tasks["flow"], tmp_path, {**NO_EVENT, "PGDT_RELEASE_FISCAL_YEAR": "2025; rm -rf /"})
    assert r.returncode == 1 and "is not a year" in r.stderr
    r = _run(tasks["flow"], tmp_path, {**NO_EVENT, "PGDT_FISCAL_YEAR": "2025", "PGDT_UTILITIES": "CHUBU NARNIA"})
    assert r.returncode == 1 and "NARNIA is not a utility this family loads" in r.stderr
    assert _seen(tmp_path) == ""


def test_the_templates_read_the_event_extra_and_the_params(loaders):
    family = loaders.FAMILIES["flow"]
    env = loaders.loader_task(family.loaders[1], family.on_release, family.utilities)["env"]   # [0] is the landing, flow_land
    assert env["PGDT_RELEASE_FISCAL_YEAR"] == loaders.RELEASE_YEAR and "extra.get('fiscal_year'" in loaders.RELEASE_YEAR
    assert env["PGDT_RELEASE_UTILITY"] == loaders.RELEASE_UTILITY and "extra.get('utility'" in loaders.RELEASE_UTILITY
    assert "params.fiscal_year" in env["PGDT_FISCAL_YEAR"] and "params.utilities" in env["PGDT_UTILITIES"]
    meti = loaders.loader_task(loaders.FAMILIES["meti"].loaders[0])["env"]
    assert meti["PGDT_RELEASE_FISCAL_YEAR"] == "" and "params.fiscal_year" in meti["PGDT_FISCAL_YEAR"]    # not on_release: a Param only
    for key in ("meti", "egc", "fit_facilities", "msm"):                                                # on_release by `held` (#1581, #1684)
        family = loaders.FAMILIES[key]
        assert family.on_release and loaders.loader_task(family.loaders[0], family.on_release)["env"]["PGDT_RELEASE_FISCAL_YEAR"] == loaders.RELEASE_YEAR


def test_each_flow_loader_records_the_utilities_its_module_loads(loaders):
    # the modules by name: this file tests the DAGs, and the ownership reader (test_policy.py) keeps it with them
    flow, rest = (importlib.import_module(f"dt.ingest.{m}") for m in ("ingest_flow_measured_fy2024", "ingest_flow_measured_rest"))
    by_task = {loader.task_id: loader.utilities for loader in loaders.FAMILIES["flow"].loaders}
    assert set(by_task["flow"]) == set(flow.REGIONS)
    assert set(by_task["flow_rest"]) == set(rest.REGIONS)
    assert by_task["flow_tepco"] == ("TEPCO",)
    assert 'util = "TEPCO"' in (REPO / "dt" / "ingest" / "ingest_flow_measured_tepco.py").read_text(encoding="utf-8")
    assert all(loader.fiscal_year for loader in loaders.FAMILIES["flow"].loaders if loader.writes) and loaders.FAMILIES["flow"].on_release


def test_each_flow_loaders_command_line_parses_with_its_parser(loaders):
    """loader_args as the task renders it, with a year for "$FY" and the loader's utilities for $MINE, through the loader's own argparse
    parser (flow_declaration.parser): the same year, stage flag and names. A fault is a usage error, exit 2: red, like any exit but 99."""
    import shlex

    fd = importlib.import_module("dt.ingest.flow_declaration")    # by name, as above: the ownership reader keeps this file with the DAGs
    family = loaders.FAMILIES["flow"]
    for loader in (loader for loader in family.loaders if loader.writes):     # the landing, flow_land, has its own parser
        parser = fd.parser(loader.run.rsplit(".", 1)[-1], loader.utilities, rebuild_schema=loader.task_id == "flow")
        line = loaders.loader_args(loader, family.wap).replace('"$FY"', "2025").replace("$MINE", " ".join(loader.utilities))
        a = parser.parse_args(shlex.split(line))
        assert (a.fiscal_year, a.stage, a.utilities) == (2025, True, list(loader.utilities)), loader.task_id
        for bad in (line.replace("--fiscal-year 2025", ""), line.replace("2025", "next"), line + " NOWHERE"):
            with pytest.raises(SystemExit) as e:
                parser.parse_args(shlex.split(bad))
            assert e.value.code == 2 != loaders.SKIPPED, (loader.task_id, bad)


# ---- the area supply-demand records (#1764): land, then load one utility's year ---------------------------------------------------------------

def test_the_area_family_lands_then_loads_the_named_utilities_year(loaders):
    family = loaders.FAMILIES["area_supply"]
    land, load = family.loaders
    assert [loader.task_id for loader in family.loaders] == ["area_supply_land", "area_supply"]
    assert (land.run, land.args, land.writes, land.fiscal_year, land.utilities, land.gated) == ("dt.ingest.ingest_area_jukyu", "--fetch", (), False, (), False)
    assert (load.run, load.args, load.fiscal_year, load.gated) == ("dt.ingest.ingest_area_jukyu", "", True, False)   # the module reads no ALLOW_DB_WRITE
    assert load.writes == ("public_data.occto_supply_demand", "public_data.pv_curtailment") == family.source_tables
    jukyu = importlib.import_module("dt.ingest.ingest_area_jukyu")
    assert "ALLOW_DB_WRITE" not in (REPO / "dt" / "ingest" / "ingest_area_jukyu.py").read_text(encoding="utf-8")
    assert len(load.utilities) == 10 and set(load.utilities) == {jukyu.utility(a) for a in jukyu.AREA}   # pv_curtailment's names for the areas
    assert family.on_release and family.yearly and not family.wap
    assert not set(family.tables) & set(loaders.DBT_FEEDS)                                          # both tables are catalogue_only: no pgdt_dbt run


def test_the_area_dag_runs_due_then_landing_then_the_load(monkeypatch):
    kw, tasks, edges, _ = _load(monkeypatch, DAGS / "pgdt_load_area_supply.py")
    assert list(tasks) == ["due", "area_supply_land", "area_supply"]
    assert sorted(edges) == [("area_supply_land", "area_supply"), ("due", "area_supply_land")]
    assert kw["params"]["fiscal_year"].default is None and kw["params"]["utilities"].default is None
    land = tasks["area_supply_land"].kw
    assert land["outlets"] == [] and land["skip_on_exit_code"] is None                              # it writes no table and never skips
    assert land["bash_command"].rstrip().endswith("-m dt.ingest.ingest_area_jukyu --fetch")


def test_a_clock_run_lands_files_and_skips_the_load(monkeypatch, tmp_path):
    tasks = _year_tasks(monkeypatch, tmp_path, "area_supply")
    assert _run(tasks["area_supply_land"], tmp_path, NO_EVENT).returncode == 0
    assert "-m dt.ingest.ingest_area_jukyu --fetch\n" in _seen(tmp_path)
    r = _run(tasks["area_supply"], tmp_path, NO_EVENT)
    assert r.returncode == 99 and "no fiscal year named: a clock run loads only a year an event or a person names" in r.stderr
    assert _seen(tmp_path).count("ingest_area_jukyu") == 1                                          # the load never started


def test_a_release_of_one_utility_loads_that_utilitys_year_alone(monkeypatch, tmp_path):
    tasks = _year_tasks(monkeypatch, tmp_path, "area_supply")
    event = {**NO_EVENT, "PGDT_RELEASE_FISCAL_YEAR": "2025", "PGDT_RELEASE_UTILITY": "SHIKOKU"}
    r = _run(tasks["area_supply"], tmp_path, event)
    assert r.returncode == 0, r.stderr
    assert "-m dt.ingest.ingest_area_jukyu --fiscal-year 2025 SHIKOKU\n" in _seen(tmp_path)
    assert "ALLOW_DB_WRITE=1" not in tasks["area_supply"].kw["bash_command"]


def test_the_flow_family_lands_first_with_no_stage_and_no_outlet(monkeypatch):
    """#2025: flow_land fetches the declared files the data root lacks; it writes no table, so it neither stages nor declares AUDIT_TABLE."""
    _, tasks, edges, loaders = _load(monkeypatch, DAGS / "pgdt_load_flow.py")
    land = loaders.FAMILIES["flow"].loaders[0]
    assert (land.task_id, land.run, land.args, land.writes, land.fiscal_year, land.gated) == (
        "flow_land", "dt.ingest.fetch_flow_sources", "--land", (), False, False)
    assert loaders.loader_args(land, stage=True) == "--land"
    kw = tasks["flow_land"].kw
    assert kw["outlets"] == [] and kw["skip_on_exit_code"] is None and " --stage" not in kw["bash_command"]
    assert kw["bash_command"].rstrip().endswith("-m dt.ingest.fetch_flow_sources --land")
    assert ("due", "flow_land") in edges and ("flow_land", "flow") in edges and ("flow_land", "audit") not in edges


# ---- Write-Audit-Publish (#1460): the loaders stage, `audit` tests the stage, only `publish` writes flow_measured --------------------------------

def _events(tasks, states):
    """The asset events of a run: a task records one per outlet only when it succeeds (a skipped or failed task, or one never run, records none),
    as Airflow does. `states` is {task_id: success | failed | skipped}; a task not in it ran by its trigger rule from its upstream states."""
    out = set()
    for task_id, task in tasks.items():
        if states.get(task_id) == "success":
            out |= {a.name for a in task.kw.get("outlets") or []}
    return out


def _run_state(task_id, tasks, edges, states):
    """What Airflow's trigger rule makes of a task from its upstream states: all_success (the default) runs only on all green;
    none_failed_min_one_success on no failure and one green; none_failed on no failure, every upstream skipped included."""
    up = [states[a] for a, b in edges if b == task_id]
    rule = tasks[task_id].kw.get("trigger_rule") or "all_success"
    if rule == "all_success":
        return "run" if up and all(s == "success" for s in up) else "not run"
    if rule == "none_failed":
        return "run" if "failed" not in up else "not run"
    assert rule == "none_failed_min_one_success"
    return "run" if "failed" not in up and "success" in up else "not run"


def test_only_the_flow_family_stages_and_only_its_publish_has_flow_measured_as_outlet(monkeypatch):
    _, tasks, edges, loaders = _load(monkeypatch, DAGS / "pgdt_load_flow.py")
    assert [f.key for f in loaders.FAMILIES.values() if f.wap] == ["flow"]
    outlets = {t: {a.name for a in task.kw.get("outlets") or []} for t, task in tasks.items()}
    assert [t for t, names in outlets.items() if loaders.FLOW in names] == ["publish"]
    assert all(outlets[loader.task_id] == {loaders.AUDIT_TABLE} for loader in loaders.FAMILIES["flow"].loaders if loader.writes)
    assert [a for a, b in edges if b == "publish"] == ["audit"] and [a for a, b in edges if b == "audit"] == ["flow", "flow_rest", "flow_tepco"]
    audit, publish = tasks["audit"].kw, tasks["publish"].kw
    assert audit["pool"] == publish["pool"] == loaders.POOL and audit["env"]["PGOPTIONS"] == sys.modules["pgdt_pins"].READ_ONLY
    assert loaders.AUDIT_TESTS == "test --select source:public_data_audit.flow_measured_audit tag:audit"
    assert publish["skip_on_exit_code"] == 99 and "trigger_rule" not in publish
    cmd = publish["bash_command"]
    run = "from {} import {}".format(*loaders.PUBLISH.split(":"))                                  # dt/ingest's flow_publish, its main
    assert loaders.PUBLISH.endswith("flow_publish:main") and cmd.index("-m dt.db.lock --status") < cmd.index("refusing to write") < cmd.index(run)
    assert loaders.FLOW in loaders.DBT_FEEDS                                                         # the event that starts pgdt_dbt


def test_a_red_audit_leaves_publish_not_run_and_pgdt_dbt_not_triggered(monkeypatch):
    _, tasks, edges, loaders = _load(monkeypatch, DAGS / "pgdt_load_flow.py")
    staged = {"due": "success", "flow": "success", "flow_rest": "skipped", "flow_tepco": "skipped"}
    assert _run_state("audit", tasks, edges, staged) == "run"                                       # one loader staged, the others skipped
    red = {**staged, "audit": "failed"}
    assert _run_state("publish", tasks, edges, red) == "not run"
    assert loaders.FLOW not in _events(tasks, red) and loaders.AUDIT_TABLE in _events(tasks, red)
    held = {**staged, "audit": "success", "publish": "skipped"}                                     # a held year: publish exits 99
    assert _run_state("publish", tasks, edges, held) == "run" and loaders.FLOW not in _events(tasks, held)
    green = {**held, "publish": "success"}
    assert set(loaders.DBT_FEEDS) & _events(tasks, green) == {loaders.FLOW}                         # only a green publish feeds pgdt_dbt
    loader_red = {**staged, "flow_rest": "failed"}
    assert _run_state("audit", tasks, edges, loader_red) == "not run"                               # a red loader stops audit and publish


def test_a_run_whose_loaders_all_skip_still_audits_and_publishes_what_is_staged(monkeypatch):
    """#1473: a staged batch drains on the next run. A clock run that names no year skips every loader; `audit` runs all the same, and
    `publish` writes what an earlier run staged (an event of flow_measured), or exits 99 with nothing staged (no event)."""
    _, tasks, edges, loaders = _load(monkeypatch, DAGS / "pgdt_load_flow.py")
    for due in ("success", "skipped"):                                                              # a due day, or not: the loaders skip
        clock = dict.fromkeys(("flow", "flow_rest", "flow_tepco"), "skipped") | {"due": due}
        assert _run_state("audit", tasks, edges, clock) == "run"
        drained = {**clock, "audit": "success"}
        assert _run_state("publish", tasks, edges, drained) == "run"
        assert loaders.FLOW in _events(tasks, {**drained, "publish": "success"})                     # something was staged: published
        assert loaders.FLOW not in _events(tasks, {**drained, "publish": "skipped"})                 # nothing staged: exit 99, no event
        red = {**clock, "audit": "failed"}
        assert _run_state("publish", tasks, edges, red) == "not run" and loaders.FLOW not in _events(tasks, red)


def test_the_audit_selection_names_a_declared_source_and_tagged_tests():
    import yaml
    sources = yaml.safe_load((REPO / "dbt" / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (src,) = [s for s in sources if s["name"] == "public_data_audit"]
    table, *catalogued = src["tables"]
    assert (src["schema"], table["name"]) == ("public_data", "flow_measured_audit") and src["meta"]["grant_migration"] == "202612221200"
    assert [(t["name"], t["config"]["meta"]["catalogue_only"]) for t in catalogued] == [("flow_input_hold", True), ("flow_measured", True)]   # #1500
    tests = list(table["data_tests"]) + [t for c in table["columns"] for t in c.get("data_tests") or []]
    assert tests and all("audit" in (next(iter(t.values())).get("config") or {}).get("tags", []) for t in tests)
    (key,) = [t for t in table["data_tests"] if "dbt_utils.unique_combination_of_columns" in t]
    assert key["dbt_utils.unique_combination_of_columns"]["arguments"]["combination_of_columns"] == ["utility", "fiscal_year", "equipment_id", "ts"]
    audit = sorted(p.name for p in (REPO / "dbt" / "tests" / "audit").glob("*.sql"))
    assert audit == ["staged_devices_are_mostly_the_published_ones.sql", "staged_devices_cover_nine_tenths_of_their_year.sql"]
    project = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["data_tests"]["pgdt"]["audit"]["+tags"] == ["audit"]
    models = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "dbt" / "models").rglob("*.sql"))
    assert "public_data_audit" not in models and "flow_measured_audit" not in models                 # no model selects from it


# ---- the EGC report (#1784): land the ended months, then load a year ---------------------------------------------------------------------------

def test_the_egc_family_lands_first_with_no_outlets(loaders, monkeypatch):
    land, load = loaders.FAMILIES["egc"].loaders
    assert (land.task_id, land.run, land.args, land.writes, land.fiscal_year, land.gated) == ("egc_land", "dt.ingest.ingest_egc_voltage", "--fetch", (), False, False)
    assert (load.task_id, load.args, load.fiscal_year, load.gated) == ("egc_sales", "--load", True, True)
    _, tasks, edges, _ = _load(monkeypatch, DAGS / "pgdt_load_egc.py")
    assert list(tasks) == ["due", "egc_land", "egc_sales"] and ("egc_land", "egc_sales") in edges
    assert tasks["egc_land"].kw["outlets"] == [] and "ALLOW_DB_WRITE=1" not in tasks["egc_land"].kw["bash_command"]
    assert tasks["egc_land"].kw["bash_command"].rstrip().endswith("-m dt.ingest.ingest_egc_voltage --fetch")


def test_the_fit_facilities_family_lands_first_with_no_outlets(loaders, monkeypatch):
    family = loaders.FAMILIES["fit_facilities"]
    land, load, isj_land, isj, cells = family.loaders
    assert (land.task_id, land.run, land.args, land.writes, land.fiscal_year, land.gated) == (
        "fit_setsubi_land", "dt.ingest.ingest_fit_setsubi_national", "--fetch", (), False, False)
    assert (load.task_id, load.args, load.fiscal_year, load.gated) == ("fit_setsubi", "--load", True, True)
    # MLIT's location reference, the geocoder of the cells (#2075): landed, then loaded on the family's cadence, which due judges without it
    assert (isj_land.task_id, isj_land.run, isj_land.args, isj_land.writes, isj_land.fiscal_year, isj_land.gated, isj_land.reference) == (
        "isj_land", "dt.ingest.isj_location_reference:main","--fetch", (), False, False, True)
    assert (isj.task_id, isj.run, isj.args, isj.gated, isj.fiscal_year, isj.reference, isj.derived) == (
        "isj", "dt.ingest.isj_location_reference:main","--load", True, False, True, False)
    assert isj.writes == ("public_data.isj_chomoku", "public_data.isj_city")
    # the year's commercial PV cells, derived from the facility list (#1963): no task replaces a stored year
    assert (cells.task_id, cells.run, cells.args, cells.gated, cells.fiscal_year, cells.derived) == (
        "pv_com_mesh", "dt.foundation.build_pv_com_mesh:main", "--apply", True, True, True)
    assert cells.writes == ("public_data.pv_capacity_commercial_cells",) and family.source_tables == ("public_data.fit_setsubi_pv",)
    _, tasks, edges, _ = _load(monkeypatch, DAGS / "pgdt_load_fit_facilities.py")
    assert list(tasks) == ["due", "fit_setsubi_land", "fit_setsubi", "isj_land", "isj", "pv_com_mesh"] and ("due", "fit_setsubi_land") in edges
    assert {("fit_setsubi_land", "fit_setsubi"), ("fit_setsubi", "isj_land"), ("isj_land", "isj"), ("isj", "pv_com_mesh")} <= set(edges)
    assert ("due", "isj_land") in edges and tasks["isj_land"].kw["outlets"] == [] and "ALLOW_DB_WRITE=1 " in tasks["isj"].kw["bash_command"]
    assert "ALLOW_DB_WRITE=1 " in tasks["pv_com_mesh"].kw["bash_command"]
    assert tasks["fit_setsubi_land"].kw["outlets"] == [] and "ALLOW_DB_WRITE=1" not in tasks["fit_setsubi_land"].kw["bash_command"]
    assert tasks["fit_setsubi_land"].kw["bash_command"].rstrip().endswith("-m dt.ingest.ingest_fit_setsubi_national --fetch")


def test_the_jepx_family_lands_first_with_no_outlets(loaders, monkeypatch):
    land, load = loaders.FAMILIES["jepx"].loaders
    assert (land.task_id, land.run, land.args, land.writes, land.fiscal_year, land.gated) == ("jepx_land", "dt.ingest.jepx_spot", "--fetch", (), False, False)
    assert (load.task_id, load.args, load.gated) == ("jepx_spot", "--load", True)
    _, tasks, edges, _ = _load(monkeypatch, DAGS / "pgdt_load_jepx.py")
    assert list(tasks) == ["due", "jepx_land", "jepx_spot"] and ("jepx_land", "jepx_spot") in edges
    assert tasks["jepx_land"].kw["outlets"] == [] and "ALLOW_DB_WRITE=1" not in tasks["jepx_land"].kw["bash_command"]
    assert tasks["jepx_land"].kw["bash_command"].rstrip().endswith("-m dt.ingest.jepx_spot --fetch")
