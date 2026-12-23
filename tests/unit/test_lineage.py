"""Lineage on ESI (decision 0082 point 3, decision 0049 slices 7 and 8): the OpenLineage client's one configuration, the provider's settings in
airflow_env.sh, the code version facet and the lineage switch of orchestration/pgdt_pins.py, and the provider's pin file. File-only: nothing starts
Airflow, Docker or Marquez. That every asset a DAG declares names a table dbt's YAML declares is tests/unit/test_dag_files.py's."""
import importlib.util
import pathlib
import re
import subprocess
import sys
import types

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
ORCH = ROOT / "orchestration"
CONFIG = ORCH / "lineage" / "openlineage.yml"
ENV_SH = ORCH / "wsl" / "airflow_env.sh"


@pytest.fixture
def pins(monkeypatch):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    for name in ("DBT_PORT", "DBT_DBNAME"):                                  # the pins' own defaults, not a caller's
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delitem(sys.modules, "pgdt_pins", raising=False)
    monkeypatch.delitem(sys.modules, "pgdt_loaders", raising=False)
    monkeypatch.syspath_prepend(str(ORCH))
    import pgdt_pins
    return pgdt_pins


def _env(name):
    m = re.search(r"^export " + name + r"=(.*)$", ENV_SH.read_text(encoding="utf-8"), re.M)
    assert m, f"{name} is not set in airflow_env.sh"
    return m.group(1)


def test_one_client_configuration_sends_to_marquez_on_the_loopback_for_both_emitters():
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert cfg["transport"] == {"type": "http", "url": "http://127.0.0.1:15000", "endpoint": "api/v1/lineage", "timeout": 5}
    assert _env("AIRFLOW__OPENLINEAGE__CONFIG_PATH") == '"${AIRFLOW__OPENLINEAGE__CONFIG_PATH:-$PGDT_REPO/orchestration/lineage/openlineage.yml}"'
    assert _env("OPENLINEAGE_CONFIG") == '"${OPENLINEAGE_CONFIG:-$AIRFLOW__OPENLINEAGE__CONFIG_PATH}"'          # dbt-ol in a task reads the same file
    text = ENV_SH.read_text(encoding="utf-8")
    assert "AIRFLOW__OPENLINEAGE__TRANSPORT" not in text and "0.0.0.0:15000" not in text and "localhost:15000" not in text


def test_the_warehouse_is_one_namespace_for_airflows_asset_uri_and_dbts_profile(pins):
    import pgdt_loaders
    (resolver,) = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))["dataset"]["namespace_resolvers"].values()
    assert resolver["type"] == "hostList" and resolver["schema"] == "postgres"
    authority, database = re.fullmatch(r"postgres://([^/]+)/([^/]+)", pgdt_loaders.WAREHOUSE).groups()
    profile = yaml.safe_load((ROOT / "dbt" / "profiles.yml").read_text(encoding="utf-8"))["pgdt"]["outputs"]["prod"]
    assert "DBT_HOST', '127.0.0.1'" in profile["host"] and "DBT_DBNAME" in profile["dbname"]
    assert sorted(resolver["hosts"]) == sorted([authority, f"127.0.0.1:{pins.DBT_ENV['DBT_PORT']}"])     # the loader's outlet and dbt's source
    assert database == pins.DBT_ENV["DBT_DBNAME"]                                                       # the asset's database is dbt's dbname
    assert pgdt_loaders.asset_uri("public_data.jepx_spot") == f"postgres://{authority}/{database}/public_data/jepx_spot"


def test_the_provider_sends_no_source_code_and_no_task_info_and_only_from_the_dags_that_enable_it():
    assert _env("AIRFLOW__OPENLINEAGE__DISABLE_SOURCE_CODE") == "True"
    assert _env("AIRFLOW__OPENLINEAGE__INCLUDE_FULL_TASK_INFO") == "False"
    assert _env("AIRFLOW__OPENLINEAGE__SELECTIVE_ENABLE") == "True"
    assert _env("AIRFLOW__OPENLINEAGE__CUSTOM_RUN_FACETS") == '"pgdt_pins.code_version_facet"'


def test_enable_is_a_no_op_where_the_provider_is_missing(pins):
    sentinel = object()
    assert pins.enable(sentinel) is sentinel


def test_the_repository_is_the_product_repository_as_governance_as_app_names_it(pins):
    spec = importlib.util.spec_from_file_location("pgdt_as_app", ROOT / "governance" / "as_app.py")
    aa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(aa)
    assert pins.REPOSITORY == f"https://github.com/{aa.full_name()}"


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
                        "HOME": str(cwd), "PATH": "/usr/bin:/bin"})


def test_the_commit_is_the_clones_head_and_none_outside_a_clone(pins, tmp_path):
    _git("init", "-q", cwd=tmp_path)
    _git("commit", "-q", "--allow-empty", "-m", "x", cwd=tmp_path)
    head = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert pins.commit(str(tmp_path)) == head
    assert pins.commit(str(tmp_path / "absent")) is None


def _fake_openlineage(monkeypatch):
    """The OpenLineage client's RunFacet, as an attrs class with the client's two private fields."""
    import attr

    @attr.define
    class RunFacet:
        _producer: str = attr.field(default="", kw_only=True)
        _schemaURL: str = attr.field(default="", kw_only=True)

    for name, attrs in (("openlineage", {}), ("openlineage.client", {}), ("openlineage.client.facet_v2", {"RunFacet": RunFacet})):
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    return RunFacet


def test_every_task_run_carries_the_clones_commit_and_the_repository(pins, monkeypatch):
    base = _fake_openlineage(monkeypatch)
    sha = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setattr(pins, "commit", lambda repo=None: sha)
    facets = pins.code_version_facet(object(), "running")                     # the provider's call: (task_instance, ti_state)
    (facet,) = facets.values()
    assert list(facets) == [pins.CODE_VERSION_FACET] and isinstance(facet, base)
    assert (facet.commit, facet.repository) == (sha, pins.REPOSITORY)


def test_no_facet_when_git_cannot_name_the_commit_or_the_client_is_missing(pins, monkeypatch):
    _fake_openlineage(monkeypatch)
    monkeypatch.setattr(pins, "commit", lambda repo=None: None)
    assert pins.code_version_facet(object(), "running") is None
    monkeypatch.setattr(pins, "commit", lambda repo=None: "0" * 40)
    monkeypatch.setitem(sys.modules, "openlineage.client.facet_v2", None)    # not installed: the import fails
    assert pins.code_version_facet(object(), "running") is None


def test_the_pin_file_has_exact_versions_only_and_the_installer_uses_it_with_the_airflow_constraints():
    lines = [ln.strip() for ln in (ORCH / "wsl" / "airflow_lineage_requirements.txt").read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.startswith("#")]
    assert len(lines) == 6 and all(re.fullmatch(r"[A-Za-z0-9_.-]+==\d+(\.\d+)*", ln) for ln in lines), lines
    for name in ("apache-airflow-providers-openlineage", "apache-airflow-providers-docker", "docker"):
        assert any(ln.startswith(f"{name}==") for ln in lines), name
    install = (ORCH / "wsl" / "install_airflow.sh").read_text(encoding="utf-8")
    assert '-r "$here/airflow_lineage_requirements.txt" --constraint "$constraints"' in install
    assert '"apache-airflow[postgres,statsd]==${AIRFLOW_VERSION}"' in install       # the postgres provider: it turns a warehouse asset into a dataset


def test_dbt_ol_takes_the_providers_namespace_and_the_lineage_switch():
    assert _env("OPENLINEAGE_NAMESPACE") == '"${OPENLINEAGE_NAMESPACE:-$AIRFLOW__OPENLINEAGE__NAMESPACE}"'      # dbt-ol's job namespace (default "dbt")
    off = re.search(r"^\s*off\) (.*) ;;$", ENV_SH.read_text(encoding="utf-8"), re.M).group(1)
    assert off == "export AIRFLOW__OPENLINEAGE__DISABLED=True OPENLINEAGE_DISABLED=true"                       # the provider and dbt-ol's client


# --- the real dbt-ol of dbt/.venv, over a stand-in dbt (#1853) ----------------------------------------------------------------------------------------
DBT_BIN = ROOT / "dbt" / ".venv" / "bin"
NEEDS_DBT_OL = pytest.mark.skipif(not ((DBT_BIN / "dbt").is_file() and (DBT_BIN / "dbt-ol").is_file()),
                                  reason="dbt/.venv holds no dbt-ol here (uv sync --frozen --project dbt, on Linux)")
PARENT = "pgdt/pgdt_dbt.dbt_build/01942f6e-0000-7000-8000-000000000001"     # the provider's lineage_parent_id: namespace/job/run id
ROOT_PARENT = "pgdt/pgdt_dbt/01942f6e-0000-7000-8000-000000000002"          # lineage_root_parent_id: the DAG run
CONNECTION = {"DBT_PROFILES_DIR": str(ROOT / "dbt"), "DBT_PORT": "15432", "DBT_DBNAME": "parse_only", "DBT_ENV_SECRET_PASSWORD": "",
              "DO_NOT_TRACK": "1"}


def _clean_env(**extra):
    import os
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENLINEAGE", "DBT_"))}
    return {**env, **CONNECTION, **extra}


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    """A one-model dbt project on the prod output of dbt/profiles.yml, parsed by the real dbt into target/manifest.json, and a stand-in dbt that
    writes one model's run_results.json beside it and exits $STANDIN_RC."""
    import json
    tmp = tmp_path_factory.mktemp("dbt_ol")
    project = tmp / "project"
    (project / "models").mkdir(parents=True)
    (project / "dbt_project.yml").write_text("name: lineage_probe\nversion: '1.0'\nconfig-version: 2\nprofile: pgdt\n", encoding="utf-8")
    (project / "models" / "probe.sql").write_text("select 1 as id\n", encoding="utf-8")
    p = subprocess.run([str(DBT_BIN / "dbt"), "parse", "--target", "prod"], cwd=project, env=_clean_env(), capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, (p.stdout + p.stderr)[-800:]
    node = json.loads((project / "target" / "manifest.json").read_text(encoding="utf-8"))["nodes"]["model.lineage_probe.probe"]
    timing = [{"name": n, "started_at": "2026-12-23T00:00:00Z", "completed_at": "2026-12-23T00:00:01Z"} for n in ("compile", "execute")]
    results = tmp / "run_results.json"
    results.write_text(json.dumps({
        "metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/run-results/v6.json", "dbt_version": "1.12.8",
                     "generated_at": "2026-12-23T00:00:01Z", "invocation_id": "01942f6e-0000-7000-8000-000000000003", "env": {}},
        "results": [{"unique_id": node["unique_id"], "status": "success", "timing": timing, "thread_id": "Thread-1", "execution_time": 1.0,
                     "adapter_response": {}, "message": "SELECT 1", "failures": None, "compiled": True, "compiled_code": "select 1 as id",
                     "relation_name": node["relation_name"]}],
        "elapsed_time": 1.0, "args": {"which": "build", "profiles_dir": str(ROOT / "dbt"), "target": "prod"}}), encoding="utf-8")
    stand_in = tmp / "bin" / "dbt"
    stand_in.parent.mkdir()
    stand_in.write_text('#!/bin/sh\ncp "$STANDIN_RESULTS" target/run_results.json && echo "stand-in dbt $*" && exit "${STANDIN_RC:-0}"\n',
                        encoding="utf-8")
    stand_in.chmod(0o755)
    return types.SimpleNamespace(project=project, node=node, results=results, bin=stand_in.parent, tmp=tmp)


def _dbt_ol(probe, transport, rc=0, **extra):
    """The real dbt-ol, as dbt_build runs it, with the stand-in first on PATH; the client is openlineage.yml with `transport` in place of its own."""
    import os
    cfg = {**yaml.safe_load(CONFIG.read_text(encoding="utf-8")), "transport": transport}
    config = probe.tmp / "openlineage.yml"
    config.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    env = _clean_env(PATH=f"{probe.bin}:{os.environ['PATH']}", OPENLINEAGE_CONFIG=str(config), OPENLINEAGE_NAMESPACE="pgdt",
                     OPENLINEAGE_PARENT_ID=PARENT, OPENLINEAGE_ROOT_PARENT_ID=ROOT_PARENT, STANDIN_RESULTS=str(probe.results), STANDIN_RC=str(rc),
                     **extra)
    return subprocess.run([str(DBT_BIN / "dbt-ol"), "build", "--target", "prod"], cwd=probe.project, env=env, capture_output=True, text=True,
                          timeout=600)


@NEEDS_DBT_OL
def test_dbt_ol_writes_the_models_output_in_the_warehouse_namespace_under_the_task_run(probe):
    import json
    out = probe.tmp / "events.jsonl"
    out.unlink(missing_ok=True)
    r = _dbt_ol(probe, {"type": "file", "log_file_path": str(out), "append": True})
    assert r.returncode == 0 and "stand-in dbt build --target prod" in r.stdout, r.stdout[-800:] + r.stderr[-800:]
    events = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    wrapper = [e for e in events if e["job"]["name"] == "dbt-run-lineage_probe"]
    assert {e["eventType"] for e in wrapper} == {"START", "COMPLETE"}
    for e in wrapper:                                                              # the dbt run's parent is the task run given
        parent = e["run"]["facets"]["parent"]
        assert f'{parent["job"]["namespace"]}/{parent["job"]["name"]}/{parent["run"]["runId"]}' == PARENT
        assert f'{parent["root"]["job"]["namespace"]}/{parent["root"]["job"]["name"]}/{parent["root"]["run"]["runId"]}' == ROOT_PARENT
    model = [e for e in events if e["job"]["name"].endswith(".build.run")]
    assert model and all(e["job"]["namespace"] == "pgdt" for e in model)
    name = ".".join((probe.node["database"], probe.node["schema"], probe.node["alias"]))
    for e in model:
        assert [(o["namespace"], o["name"]) for o in e["outputs"]] == [("postgres://pgdt-db", name)]      # 127.0.0.1:15432 resolved to the warehouse
        assert e["run"]["facets"]["parent"]["root"]["run"]["runId"] == ROOT_PARENT.rsplit("/", 1)[1]
        assert e["run"]["facets"]["parent"]["run"]["runId"] == wrapper[0]["run"]["runId"]


@NEEDS_DBT_OL
def test_a_send_that_fails_leaves_dbts_own_exit_code(probe):
    import socket
    with socket.socket() as s:                                                     # a loopback port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    for rc in (0, 1):
        r = _dbt_ol(probe, {"type": "http", "url": f"http://127.0.0.1:{port}", "endpoint": "api/v1/lineage", "timeout": 1}, rc=rc)
        assert r.returncode == rc and "stand-in dbt build" in r.stdout, r.stdout[-800:] + r.stderr[-800:]


@NEEDS_DBT_OL
def test_the_off_switch_writes_nothing(probe):
    out = probe.tmp / "disabled.jsonl"
    r = _dbt_ol(probe, {"type": "file", "log_file_path": str(out), "append": True}, OPENLINEAGE_DISABLED="true")
    assert r.returncode == 0 and "stand-in dbt build" in r.stdout, r.stderr[-800:]
    assert not out.exists() or not out.read_text(encoding="utf-8").strip()


def test_lineage_datasets_is_gone_and_nothing_names_it():
    assert not (ORCH / "lineage_datasets.py").exists()
    for p in [ORCH / "pgdt_pins.py", ORCH / "pgdt_loaders.py", ENV_SH, *sorted((ORCH / "dags").glob("*.py"))]:
        assert "lineage_datasets" not in p.read_text(encoding="utf-8"), p.name
