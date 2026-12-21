"""The lineage emitter's guards (orchestration/lineage_datasets.py, airflow_env.sh, the DAG files, the pin file). File-only: nothing starts Airflow or Docker."""
import ast
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ORCH = ROOT / "orchestration"
sys.path.insert(0, str(ORCH))
import lineage_datasets as ld  # noqa: E402


def test_a_name_on_the_list_passes_and_any_other_name_is_refused():
    assert ld.check(ld.DB_NAMESPACE, "canonical.demand") == (ld.DB_NAMESPACE, "canonical.demand")
    for namespace, name in [(ld.DB_NAMESPACE, "canonical.some_other_table"), ("postgres://elsewhere", "canonical.demand"), (ld.FILE_NAMESPACE, "../secrets")]:
        with pytest.raises(ValueError, match="not on the approved list"):
            ld.check(namespace, name)


def test_the_repository_dataset_is_the_product_repository_as_governance_as_app_names_it():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pgdt_as_app", ROOT / "governance" / "as_app.py")
    aa = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(aa)
    assert ld.REPOSITORY_DATASET == aa.full_name() + "@main" and ld.REPOSITORY_DATASET in ld.ALLOWED[ld.GIT_NAMESPACE]


def test_the_answer_key_is_refused_even_if_someone_adds_it_to_the_list(monkeypatch):
    for bad in ("validation.flow_lt_truth", "validation.run_scores", "validation.station_key_map", "validation.tepco_bank_fy2024"):
        monkeypatch.setitem(ld.ALLOWED, ld.DB_NAMESPACE, ld.ALLOWED[ld.DB_NAMESPACE] | {bad})
        with pytest.raises(ValueError, match="forbidden"):
            ld.check(ld.DB_NAMESPACE, bad)


def test_without_the_openlineage_client_the_helpers_declare_nothing_but_still_check_the_names(monkeypatch):
    monkeypatch.setattr(ld, "_dataset_class", lambda: None)
    assert ld.tables("canonical.demand") == [] and ld.clone() == [] and ld.repository() == []
    with pytest.raises(ValueError):
        ld.tables("canonical.not_listed")                       # a bad name fails in tests and on machines without the client, not only on the one that has it


def test_the_helpers_build_datasets_with_the_namespace_and_name_when_the_client_exists(monkeypatch):
    class Dataset:
        def __init__(self, namespace, name):
            self.namespace, self.name = namespace, name
    monkeypatch.setattr(ld, "_dataset_class", lambda: Dataset)
    got = ld.tables("canonical.demand", "canonical.flow")
    assert [(d.namespace, d.name) for d in got] == [(ld.DB_NAMESPACE, "canonical.demand"), (ld.DB_NAMESPACE, "canonical.flow")]


def test_enable_is_a_no_op_where_the_provider_is_missing():
    sentinel = object()
    assert ld.enable(sentinel) is sentinel


def _lineage_calls(path):
    """Every call `lineage.<name>(...)` in a DAG file: (name, [string arguments])."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "lineage":
            out.append((node.func.attr, [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]))
    return out


def test_every_table_a_dag_declares_is_on_the_list_and_only_pgdt_verify_enables_lineage():
    enabled = []
    for dag in sorted((ORCH / "dags").glob("*.py")):
        calls = _lineage_calls(dag)
        for attr, names in calls:
            if attr == "tables":
                for n in names:
                    ld.check(ld.DB_NAMESPACE, n)
        if any(attr == "enable" for attr, _ in calls):
            enabled.append(dag.name)
    assert enabled == ["pgdt_verify.py"], "a DAG joins the lineage view only when its docstring, inlets and outlets have been looked at: add it here on purpose"


def _env(name):
    text = (ORCH / "wsl" / "airflow_env.sh").read_text(encoding="utf-8")
    m = re.search(r"^export " + name + r"=(.*)$", text, re.M)
    assert m, f"{name} is not set in airflow_env.sh"
    return m.group(1)


def _bash():
    if os.name == "nt":
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if os.path.exists(p):
                return p
        return None                                  # the WSL launcher (System32\bash.exe) is not a POSIX bash for these paths
    return shutil.which("bash")


BASH = _bash()


def _sourced(name, times, preset=None):
    """The value of `name` after a bash sources airflow_env.sh `times` times (a shell that sourced it before is the second time)."""
    env = dict(os.environ, HOME=str(ORCH))                      # a home that exists; the script only reads it
    if preset is not None:
        env[name] = preset
    script = "; ".join([". '" + (ORCH / "wsl" / "airflow_env.sh").as_posix() + "'"] * times + ['printf %s "$' + name + '"'])
    out = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_transport_is_valid_json_however_many_times_the_file_is_sourced_and_whether_or_not_it_was_set():
    name = "AIRFLOW__OPENLINEAGE__TRANSPORT"
    once, twice = _sourced(name, 1), _sourced(name, 2)
    assert json.loads(once) == json.loads(twice)                              # the second source (a shell that sourced it before) must not append anything
    good = json.dumps({"type": "http", "url": "http://127.0.0.1:15000", "endpoint": "api/v1/lineage", "timeout": 9})
    assert json.loads(_sourced(name, 1, preset=good)) == json.loads(good)     # a value set by the caller is kept exactly, with no stray character
    assert json.loads(_sourced(name, 2, preset=good)) == json.loads(good)
    parsed = json.loads(once)
    assert parsed["url"] == "http://127.0.0.1:15000" and parsed["type"] == "http" and parsed["endpoint"] == "api/v1/lineage"


def test_the_emitter_sends_to_loopback_only_and_leaves_source_code_and_task_info_out():
    text = (ORCH / "wsl" / "airflow_env.sh").read_text(encoding="utf-8")
    assert "http://127.0.0.1:15000" in text and "0.0.0.0:15000" not in text and "localhost:15000" not in text
    assert _env("AIRFLOW__OPENLINEAGE__DISABLE_SOURCE_CODE") == "True"
    assert _env("AIRFLOW__OPENLINEAGE__INCLUDE_FULL_TASK_INFO") == "False"
    assert _env("AIRFLOW__OPENLINEAGE__SELECTIVE_ENABLE") == "True"


def test_the_pin_file_has_exact_versions_only_and_the_installer_uses_it_with_the_airflow_constraints():
    lines = [ln.strip() for ln in (ORCH / "wsl" / "airflow_provider_requirements.txt").read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert len(lines) == 6 and all(re.fullmatch(r"[A-Za-z0-9_.-]+==\d+(\.\d+)*", ln) for ln in lines), lines
    for name in ("apache-airflow-providers-openlineage", "apache-airflow-providers-docker", "docker"):
        assert any(ln.startswith(f"{name}==") for ln in lines), name
    install = (ORCH / "wsl" / "install_airflow.sh").read_text(encoding="utf-8")
    assert '-r "$here/airflow_provider_requirements.txt" --constraint "$constraints"' in install
    assert not (ORCH / "wsl" / "airflow_lineage_requirements.txt").exists()
