"""The shape of orchestration/dags/ (Reviewer's must-fix on Zetrach-Solution/power-grid-dt-history#218): one DAG per file, no DAG file imports another, and the
pins every DAG shares live in a module that is not a DAG file. The Airflow-free stubs of the DAG tests cannot show this:
a real parse of pgdt_heartbeat that imported pgdt_verify would run verify's `with DAG(...)` too.

And the conventions every task holds (orchestration/README.md, "Adding a task"): each DAG file is loaded against stand-ins for Airflow, as
the per-DAG tests load theirs, and each task it builds is read."""
import ast
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import pytest

ORCH = pathlib.Path(__file__).resolve().parents[2] / "orchestration"
DAGS = sorted((ORCH / "dags").glob("*.py"))


def _tree(p):
    return ast.parse(p.read_text(encoding="utf-8"))


def _dag_calls(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "DAG"]


def test_there_are_dag_files_and_each_defines_exactly_one_dag():
    assert len(DAGS) >= 3
    for p in DAGS:
        assert len(_dag_calls(_tree(p))) == 1, p.name


def test_no_dag_file_imports_another_dag_file():
    names = {p.stem for p in DAGS}
    for p in DAGS:
        for n in ast.walk(_tree(p)):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
            for m in mods:
                assert m.split(".")[0] not in names, f"{p.name} imports the DAG file {m}"


def test_the_shared_pins_module_is_not_a_dag_file_and_does_not_import_airflow():
    pins = ORCH / "pgdt_pins.py"
    assert pins.exists() and pins.parent.name == "orchestration"
    tree = _tree(pins)
    for n in ast.walk(tree):
        mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
        if any(m.split(".")[0] in ("airflow", "pendulum") for m in mods):
            # the one exception: enable() imports the OpenLineage provider when called, inside Airflow, and is a no-op where it is missing
            enable = next(f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name == "enable")
            assert n in ast.walk(enable) and mods == ["airflow.providers.openlineage.utils.selective_enable"], mods
    assert not _dag_calls(_tree(pins))


def test_airflow_reads_the_dags_through_a_local_dag_bundle_and_no_task_moves_the_clone():
    """#1057: Airflow's own DAG bundle over the clone's orchestration/dags, which the deploy alone moves to a release tag; no DAG pulls a ref."""
    env = (ORCH / "wsl" / "airflow_env.sh").read_text(encoding="utf-8")
    assert "export AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST=" in env and "DAGS_FOLDER" not in env
    assert '"classpath": "airflow.dag_processing.bundles.local.LocalDagBundle"' in env and "GitDagBundle" not in env
    assert '"name": "dags-folder"' in env and '"path": "\'"$PGDT_REPO"\'/orchestration/dags"' in env
    assert not (ORCH / "wsl" / "sync_clone.sh").exists()
    for p in [ORCH / "pgdt_pins.py", ORCH / "pgdt_loaders.py", *sorted((ORCH / "dags").glob("*.py"))]:
        text = p.read_text(encoding="utf-8")
        assert "sync_clone" not in text and "SYNC_MINUTES" not in text and "sync_command" not in text, p.name


def test_the_night_runs_the_contracts_once_and_gives_them_the_time_they_take():
    text = (ORCH / "dags" / "pgdt_verify.py").read_text(encoding="utf-8")
    assert 'step("check_contracts", "governance/check_contracts.py", 45, role=READ_ROLE)' in text   # about 24 min in full; 20 killed the 2026-11-05 run
    assert 'step("verify", "governance/verify.py --no-contracts", 30)' in text              # verify.py's own flag: its contracts stage would run them a second time
    assert 'step("verify", "governance/verify.py", 30)' not in text


# ---- the conventions every task holds (the golden path, backlog row 56; orchestration/README.md, "Adding a task") ---------------------------

class _Dag:
    current = None
    made: list = []

    def __init__(self, **kw):
        self.kw = kw
        _Dag.made.append(self)

    def __enter__(self):
        _Dag.current = self
        return self

    def __exit__(self, *exc):
        _Dag.current = None
        return False


class _Out:
    """The stand-in for a task's XCom result (`task.output`, or what a TaskFlow call returns): `resolve()` computes it from the stand-in
    results of what it was built from. A BashOperator's result is its last line of output, here a JSON list of one name."""

    def __init__(self, op, compute):
        self.op, self.compute = op, compute

    def resolve(self):
        return self.compute()

    def __rshift__(self, other):
        return self.op >> other


class _Op:
    made: list = []

    def __init__(self, task_id, **kw):
        self.task_id, self.kw, self.dag, self.upstream = task_id, kw, _Dag.current, []
        self.mapped = ()                                     # the arguments Airflow maps over (expand), when the task is mapped
        self.is_teardown = self.on_failure_fail_dagrun = False
        _Op.made.append(self)

    def __rshift__(self, other):
        (other.op if isinstance(other, _Out) else other).upstream.append(self.task_id)
        return other

    def __rrshift__(self, others):                          # [a, b] >> self
        self.upstream.extend(o.task_id for o in others)
        return self

    def as_teardown(self, *, setups=None, on_failure_fail_dagrun=False):
        """What Airflow 3.3.1's as_teardown does to a task with no setup: mark it and set the teardown's trigger rule."""
        assert setups is None, "the stand-in wires no setup"
        self.is_teardown, self.on_failure_fail_dagrun = True, on_failure_fail_dagrun
        self.kw["trigger_rule"] = "all_done_setup_success"
        return self

    @property
    def output(self):
        return _Out(self, lambda: '["stand-in-area"]')

    @classmethod
    def partial(cls, **kw):
        return _Partial(cls, kw)


class _Partial:
    """The stand-in for `Operator.partial(...)`: `expand(...)` builds the one task, from the partial arguments and the first value of each mapped one
    (a stand-in XCom result is resolved first), so that the mapped task is held to the conventions as any other is."""

    def __init__(self, cls, kw):
        self.cls, self.kw = cls, kw

    def expand(self, **mapped):
        assert not set(mapped) & set(self.kw), "an argument is both partial and mapped"
        first = {k: (v.resolve() if isinstance(v, _Out) else v)[0] for k, v in mapped.items()}
        t = self.cls(**self.kw, **first)
        t.mapped = tuple(sorted(mapped))
        t.upstream.extend(v.op.task_id for v in mapped.values() if isinstance(v, _Out))
        return t

    def expand_kwargs(self, mapped):
        """Each mapped value is a dict of arguments; the stand-in result is not resolved (a per-DAG test calls its producer itself)."""
        t = self.cls(**self.kw)
        t.mapped = ("kwargs",)
        t.upstream.append(mapped.op.task_id)
        return t


def _taskflow(**decorator_kw):
    """The stand-in for airflow.sdk.task(...): calling the decorated function builds one task and returns its stand-in result."""
    def decorate(fn):
        def call(*args):
            kw = dict(decorator_kw)
            op = _Op(kw.pop("task_id", fn.__name__), **kw)
            op.upstream.extend(a.op.task_id for a in args if isinstance(a, _Out))
            return _Out(op, lambda: fn(*(a.resolve() if isinstance(a, _Out) else a for a in args)))
        return call
    return decorate


_taskflow.branch = _taskflow                                 # airflow.sdk.task.branch(...): a TaskFlow task whose result names the path to follow
_taskflow.short_circuit = _taskflow                          # airflow.sdk.task.short_circuit(...): a falsy result skips what follows


class _Param:
    """The stand-in for airflow.sdk.Param."""

    def __init__(self, default=None, **kw):
        self.default, self.kw = default, kw


class _Bash(_Op):
    """The stand-in for BashOperator."""


class _Asset:
    """The stand-in for airflow.sdk.Asset."""

    def __init__(self, name, uri):
        self.name, self.uri = name, uri


class _AssetAlias:
    """The stand-in for airflow.sdk.AssetAlias."""

    def __init__(self, name):
        self.name = name


class _Cron:
    """The stand-in for airflow.sdk.CronTriggerTimetable."""

    def __init__(self, cron, *, timezone):
        self.cron, self.timezone = cron, timezone


class _AssetOrTime:
    """The stand-in for airflow.sdk.AssetOrTimeSchedule."""

    def __init__(self, *, timetable, assets):
        self.timetable, self.assets = timetable, assets


class _Trigger(_Op):
    """The stand-in for TriggerDagRunOperator: it runs no command and has no environment of its own."""


class _Docker(_Op):
    """The stand-in for the Docker provider's DockerOperator: it runs an image, not the checkout's code."""


class _Mount:
    """The stand-in for docker.types.Mount."""

    def __init__(self, target, source, type="volume", read_only=False, **kw):
        self.target, self.source, self.type, self.read_only, self.kw = target, source, type, read_only, kw


def _load_dag_files(monkeypatch, files=DAGS):
    """{"dag_id.task_id": task} for every task the DAG files build (every DAG file, by default), and the pins module those files read."""
    stubs = {
        "airflow": {}, "airflow.providers": {}, "airflow.providers.standard": {}, "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": _Bash},
        "airflow.providers.standard.operators.trigger_dagrun": {"TriggerDagRunOperator": _Trigger},
        "airflow.providers.docker": {}, "airflow.providers.docker.operators": {},
        "airflow.providers.docker.operators.docker": {"DockerOperator": _Docker},
        "docker": {}, "docker.types": {"Mount": _Mount},
        "airflow.sdk": {"DAG": _Dag, "Param": _Param, "Asset": _Asset, "AssetAny": lambda *a: a, "task": _taskflow, "AssetAlias": _AssetAlias,
                        "AssetOrTimeSchedule": _AssetOrTime, "CronTriggerTimetable": _Cron},
        "pendulum": {"datetime": lambda *a, **k: None},
    }
    for name, attrs in stubs.items():
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    for name in ("PGDT_REPO", "PGDT_PYTHON", "PGDT_DBT"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (("PGDT_DAG_STATE_DIR", "/srv/pgdt_state"), ("PGDT_DBT_PASSWORD_FILE", "/srv/secrets/dbt.txt"),
                        ("PGDT_PUB_DSN_RO_FILE", "/srv/secrets/pub_dsn.txt"),
                        ("PGDT_ENGINE_DSN_FILE", "/srv/secrets/pgdt_engine.dsn"), ("PGDT_ENGINE_TRUTH_DIR", "/srv/truth"),
                        ("PGDT_PUB_DSN_RUNNER_FILE", "/srv/secrets/pub_runner.dsn")):   # stand-ins no host has: every task builds its real command
        monkeypatch.setenv(name, value)
    monkeypatch.delitem(sys.modules, "pgdt_pins", raising=False)    # the pins are read from the environment at import
    monkeypatch.delitem(sys.modules, "pgdt_loaders", raising=False)  # and the loaders' tasks are built from them
    monkeypatch.syspath_prepend(str(ORCH))
    import pgdt_pins
    tasks = {}
    for p in files:
        _Op.made, _Dag.made = [], []
        spec = importlib.util.spec_from_file_location(f"{p.stem}_conventions", p)
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
        (dag,) = _Dag.made
        tasks.update({f"{dag.kw['dag_id']}.{t.task_id}": t for t in _Op.made})
    return tasks, pgdt_pins


# A Python interpreter given a path to a script, not `-m module` or `-c`.
SCRIPT_PATH = re.compile(r"""python"?\s+(?!-)[^\s;&|'"]+\.py\b""")
PINNED_EMPTY_OR_FIXED = ("DT_DB_CONTAINER", "DT_DSN", "ALLOW_DB_WRITE", "DT_DB_SUPERUSER", "PYTHONUTF8", "BASH_ENV")
IN_WSLENV = {"DT_DB_CONTAINER", "DT_DSN", "ALLOW_DB_WRITE"}


def _gaps(t, pins):
    """The conventions task `t` does not hold, as a sorted tuple."""
    gaps = []
    if t.dag is None:
        gaps.append("outside its DAG")                       # built before `with DAG(...)`: Airflow never runs it
    if not t.kw.get("execution_timeout"):
        gaps.append("no time limit")
    if (t.kw.get("owner") or ((t.dag.kw if t.dag else {}).get("default_args") or {}).get("owner")) != pins.OWNER:
        gaps.append("no owner")
    if isinstance(t, _Bash):
        env = t.kw.get("env") or {}
        if (any(env.get(k) != pins.ENV[k] for k in PINNED_EMPTY_OR_FIXED) or not IN_WSLENV <= set(env.get("WSLENV", "").split(":"))
                or t.kw.get("append_env") is not True or "skip_on_exit_code" not in t.kw):
            gaps.append("environment not pinned")
        if SCRIPT_PATH.search(t.kw.get("bash_command", "")):
            gaps.append("runs a script path")
    return tuple(sorted(gaps))


# The tasks that do not yet hold every convention, and what each misses. The list only shrinks: a new task holds them all (build it with
# pgdt_pins.task), and a task that comes to hold them leaves the list in the same change, or this test fails.
KNOWN_GAPS = {
    **{f"pgdt_verify.{t}": ("runs a script path",) for t in ("check_contracts", "golden_check", "verify")},
    "pgdt_check_results.freshness": ("runs a script path",),
    "pgdt_dbt.confirm_fresh": ("runs a script path",),
    **{f"pgdt_pipeline.{t}": ("runs a script path",) for t in ("estimate", "sync_canonical", "publish_capture", "monthly_blend", "key_numbers",
                                                                "claims_accounts", "check_contracts")},
}


def test_every_dag_task_holds_the_conventions_or_is_a_known_gap(monkeypatch):
    tasks, pins = _load_dag_files(monkeypatch)
    assert len(tasks) >= 20
    found = {name: gaps for name, t in tasks.items() if (gaps := _gaps(t, pins))}
    assert found == KNOWN_GAPS


def test_the_task_helper_builds_a_task_that_holds_every_convention(monkeypatch):
    _, pins = _load_dag_files(monkeypatch)
    with _Dag(default_args={"owner": pins.OWNER}):
        for run, args in (("dt.publish.example:main", "--fy 2024"), ("dt.db.lock", "--status")):
            t = _Bash(**pins.task("example", run, 5, args=args))
            assert _gaps(t, pins) == (), run
            assert f'"{pins.PYTHON}" ' in t.kw["bash_command"] and t.kw["bash_command"].endswith(args)
    assert t.kw["bash_command"].endswith(f'"{pins.PYTHON}" -m dt.db.lock --status')   # a module that is an entry point runs as -m


def test_the_task_helper_refuses_a_script_path_and_a_task_without_a_time_limit(monkeypatch):
    _, pins = _load_dag_files(monkeypatch)
    for run in ("dt/publish/example.py", "dt.publish.example.py", "python dt/x.py", "dt.x:main()", "dt.x:main --fy", ""):
        with pytest.raises(ValueError):
            pins.task("example", run, 5)
    with pytest.raises(ValueError):
        pins.task("example", "dt.db.lock", 0)


# ---- lineage: every warehouse table a task declares is one dbt's YAML declares (decision 0049 slice 7; orchestration/pgdt_loaders.py, "Lineage") ----------

def _dbt_declared():
    """Every relation dbt's YAML declares: each source table (schema.identifier) and each model, in its own schema (else the prod target's) under its
    alias (else its name)."""
    import yaml

    dbt = ORCH.parent / "dbt"
    prod = yaml.safe_load((dbt / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["target_schemas"]["prod"]
    declared = set()
    for p in (dbt / "models").rglob("*.yml"):
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for s in doc.get("sources") or []:
            declared |= {f"{s.get('schema', s['name'])}.{t.get('identifier', t['name'])}" for t in s.get("tables") or []}
        for m in doc.get("models") or []:
            config = m.get("config") or {}
            declared.add(f"{config.get('schema', prod)}.{config.get('alias', m['name'])}")
    return declared


def _pub_declared():
    """Every relation dbt declares on the publication database, as pgdt_pub.schema.table: each model of models/pub_build/ in its own schema (else the
    pub target's) under its alias (its SQL's config, else its name), each source of models/published/metadata.yml, and each model of models/scenario/
    in the lake target's schema."""
    import yaml

    dbt = ORCH.parent / "dbt"
    targets = yaml.safe_load((dbt / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
    declared = set()
    for m in yaml.safe_load((dbt / "models" / "pub_build" / "pub_build.yml").read_text(encoding="utf-8"))["models"]:
        code = [p for p in (dbt / "models" / "pub_build").rglob(f"{m['name']}.*") if p.suffix in (".sql", ".py")]
        assert len(code) == 1, m["name"]                                         # the model's SQL or Python
        alias = re.search(r"alias='([a-z0-9_]+)'", code[0].read_text(encoding="utf-8"))
        declared.add(f"{(m.get('config') or {}).get('schema', targets['pub_target']['schema'])}.{alias.group(1) if alias else m['name']}")
    for s in yaml.safe_load((dbt / "models" / "published" / "metadata.yml").read_text(encoding="utf-8"))["sources"]:
        declared |= {f"{s.get('schema', s['name'])}.{t.get('identifier', t['name'])}" for t in s.get("tables") or []}
    for m in yaml.safe_load((dbt / "models" / "scenario" / "scenario.yml").read_text(encoding="utf-8"))["models"]:
        declared.add(f"{targets['lake_target']['schema']}.{m['name']}")
    return {f"pgdt_pub.{r}" for r in declared}


def test_every_warehouse_asset_a_task_declares_is_a_table_dbt_declares(monkeypatch):
    tasks, _ = _load_dag_files(monkeypatch)
    import pgdt_loaders
    declared, pub = _dbt_declared(), _pub_declared()
    seen, seen_pub = {}, {}
    for name, t in tasks.items():
        for a in list(t.kw.get("inlets") or ()) + list(t.kw.get("outlets") or ()):
            if getattr(a, "uri", "").startswith("postgres://"):               # an AssetAlias has no URI
                assert a.uri == pgdt_loaders.asset_uri(a.name), (name, a.name)     # named by asset_name and asset_uri alone
                if a.uri.startswith(pgdt_loaders.PUB + "/"):
                    seen_pub.setdefault(a.name, name)                         # the publication database's (#2049)
                else:
                    assert a.uri.startswith(pgdt_loaders.WAREHOUSE + "/"), (name, a.name)
                    seen.setdefault(a.name, name)
    assert {n: task for n, task in seen.items() if n not in declared} == {}
    assert {n: task for n, task in seen_pub.items() if n not in pub} == {}
    assert set(seen_pub.values()) <= {f"scenario_run.{t}" for t in ("plan", "run_area", "base_case_headroom", "serve", "succeed", "fail")}
    assert "pgdt_pub.scenario.scenario_result_kpi" in seen_pub and "pgdt_pub.pub.station_series" in seen_pub
    assert len(seen) >= 40                                                       # the loaders' outlets and the script tasks' tables are all here
    for task_id in ("pgdt_pipeline.estimate", "pgdt_pipeline.sync_canonical", "pgdt_pipeline.check_contracts", "pgdt_verify.check_contracts",
                    "pgdt_verify.golden_check", "pgdt_verify.verify", "pgdt_check_results.freshness", "estimate_run.plan"):
        assert tasks[task_id].kw.get("inlets"), task_id                         # each script task named in #1367 declares what it reads
    outlets = {pgdt_loaders.asset_name(t) for t in ("estimates.estimated_demand", "estimates.estimation_run")}   # the estimates schema, as the warehouse names it
    assert {a.name for a in tasks["pgdt_pipeline.estimate"].kw["outlets"]} == outlets
    assert {a.name for a in tasks["estimate_run.plan"].kw["inlets"]} == {n for n in declared if n.startswith("dbt_prod.substation_load_")}


def test_an_asset_that_names_a_table_dbt_does_not_declare_fails_the_check(monkeypatch):
    _load_dag_files(monkeypatch, files=())
    import pgdt_loaders
    declared = _dbt_declared()
    assert "public_data.jepx_spot" in declared and "dbt_prod.station_features" in declared and "canonical.station_features" in declared
    assert "public_data.no_such_table" not in declared and pgdt_loaders.asset_name("estimates.champion") not in declared
    pub = _pub_declared()                                                    # the publication database's, by alias, source and lake model (#2049)
    assert {"pgdt_pub.pub.station_series", "pgdt_pub.pub_internal.station_internal", "pgdt_pub.metadata.build_info",
            "pgdt_pub.scenario.scenario_run", "pgdt_pub.scenario.scenario_result_kpi"} <= pub
    for undeclared in ("pgdt_pub.pub.pub_station_series", "pgdt_pub.pub.no_such_table", "pgdt_pub.scenario.base_case_headroom"):
        assert undeclared not in pub, undeclared                           # a model's name is not its relation; the lake's own tables are not pgdt_pub's
    assert pgdt_loaders.asset_uri("pgdt_pub.metadata.build_info") != pgdt_loaders.asset_uri("metadata.build_info")   # the two databases never meet
    assert pgdt_loaders.asset_name("metadata.build_info", database="pgdt_pub") not in declared


# ---- the release watcher (#1408): pgdt_release_check announces a release as an event of a source asset; a family on_release is scheduled on it ----

def test_the_release_check_dag_reads_the_pages_then_announces_through_the_alias(monkeypatch):
    tasks, pins = _load_dag_files(monkeypatch, files=(ORCH / "dags" / "pgdt_release_check.py",))
    import pgdt_loaders
    (dag,) = _Dag.made
    assert dag.kw["schedule"] == "0 6 * * *" and dag.kw["catchup"] is False and dag.kw["default_args"] == {"owner": pins.OWNER}
    assert sorted(t for t in tasks if t.startswith("pgdt_release_check.")) == ["pgdt_release_check.announce", "pgdt_release_check.check"]
    check, announce = (tasks[f"pgdt_release_check.{t}"] for t in ("check", "announce"))
    assert "--report" in check.kw["bash_command"]                       # an unread page is the metrics store's incident (#1885), not a red task
    assert isinstance(check, _Bash) and "pool" not in check.kw and check.kw["skip_on_exit_code"] is None    # it writes nothing: no lock, no pool
    assert "dt.ingest.release_check" in check.kw["bash_command"] and "import main" in check.kw["bash_command"] and "dt.db.lock" not in check.kw["bash_command"]
    assert [a.name for a in announce.kw["outlets"]] == ["source-release"] and isinstance(announce.kw["outlets"][0], _AssetAlias)
    sources = sorted((f"source.{k}", f"pgdt-source://{k}") for k in pgdt_loaders.FAMILIES)
    assert sorted((a.name, a.uri) for a in announce.kw["inlets"]) == sources                  # every source.<family>: it reads what it announced
    assert announce.upstream == ["check"]


def test_a_family_on_release_is_scheduled_on_its_source_asset_or_the_clock(monkeypatch):
    _load_dag_files(monkeypatch, files=())
    import pgdt_loaders
    on = [f for f in pgdt_loaders.FAMILIES.values() if f.on_release]
    # flow from #1418; the rest but jepx by `held` (#1581, #1684), area_supply by `held` per utility (#1764)
    assert [f.key for f in on] == ["flow", "jepx", "fit_facilities", "meti", "egc", "msm", "area_supply"]
    for family in pgdt_loaders.FAMILIES.values():
        _Dag.made = []
        tasks, _ = _load_dag_files(monkeypatch, files=(ORCH / "dags" / f"{family.dag_id}.py",))
        (dag,) = _Dag.made
        schedule = dag.kw["schedule"]
        if family.yearly:                                                                         # #1418: a manual run names its year
            assert isinstance(dag.kw["params"]["fiscal_year"], _Param) and dag.kw["params"]["fiscal_year"].default is None
        if not family.on_release:
            assert schedule == pgdt_loaders.CLOCK, family.key
            continue
        assert isinstance(schedule, _AssetOrTime) and isinstance(schedule.timetable, _Cron)
        assert (schedule.timetable.cron, schedule.timetable.timezone) == (pgdt_loaders.CLOCK, "Asia/Tokyo")    # keeps CLOCK
        assert (schedule.assets.name, schedule.assets.uri) == pgdt_loaders.source_asset(family)             # its own source asset
        for loader in family.loaders:
            env = tasks[f"{family.dag_id}.{loader.task_id}"].kw["env"]
            assert "triggering_asset_events" in env["PGDT_RELEASE_FISCAL_YEAR"] and "fiscal_year" in env["PGDT_RELEASE_FISCAL_YEAR"]
    area = pgdt_loaders.FAMILIES["area_supply"]                                                   # #1764: land, then load the year named
    _Dag.made = []
    tasks, _ = _load_dag_files(monkeypatch, files=(ORCH / "dags" / "pgdt_load_area_supply.py",))
    (dag,) = _Dag.made
    assert [t.removeprefix("pgdt_load_area_supply.") for t in tasks] == ["due", "area_supply_land", "area_supply"]
    assert "fiscal_year" in dag.kw["params"] and "utilities" in dag.kw["params"]
    assert tasks["pgdt_load_area_supply.area_supply_land"].kw["bash_command"].rstrip().endswith("-m dt.ingest.ingest_area_jukyu --fetch")
    assert area.loaders[0].args == "--fetch" and not area.loaders[0].writes
    _Dag.made = []                                                                                # land, load the year named, the location reference, then its PV cells (#1963, #2075)
    tasks, _ = _load_dag_files(monkeypatch, files=(ORCH / "dags" / "pgdt_load_fit_facilities.py",))
    assert [t.removeprefix("pgdt_load_fit_facilities.") for t in tasks] == ["due", "fit_setsubi_land", "fit_setsubi", "isj_land", "isj", "pv_com_mesh"]
    assert tasks["pgdt_load_fit_facilities.fit_setsubi_land"].kw["bash_command"].rstrip().endswith("-m dt.ingest.ingest_fit_setsubi_national --fetch")
    with pytest.raises(ValueError):
        pgdt_loaders.dag_kwargs(on[0], "doc")                                                   # a DAG file that forgets airflow.sdk is refused
    with pytest.raises(ValueError):
        pgdt_loaders.dag_kwargs(pgdt_loaders.FAMILIES["meti"], "doc")                           # and so is a yearly family's, for its Param


def test_every_dag_with_a_script_task_turns_lineage_on():
    for p in DAGS:
        assert re.search(r"^    enable\(dag\)", p.read_text(encoding="utf-8"), re.M), p.name


def test_a_callable_task_exits_with_what_the_callable_returns(monkeypatch):
    _, pins = _load_dag_files(monkeypatch)
    for run, code in (("builtins:int", 0), ("builtins:object", 1)):    # int() returns 0; sys.exit of an object prints it and exits 1
        cmd = pins.task("example", run, 5)["bash_command"]
        source = re.search(r"-c '([^']+)'", cmd).group(1)
        assert subprocess.run([sys.executable, "-c", source], capture_output=True).returncode == code, run
