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


def test_lineage_datasets_is_gone_and_nothing_names_it():
    assert not (ORCH / "lineage_datasets.py").exists()
    for p in [ORCH / "pgdt_pins.py", ORCH / "pgdt_loaders.py", ENV_SH, *sorted((ORCH / "dags").glob("*.py"))]:
        assert "lineage_datasets" not in p.read_text(encoding="utf-8"), p.name
