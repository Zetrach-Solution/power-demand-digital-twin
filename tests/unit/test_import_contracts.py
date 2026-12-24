"""The code's structure rules: import-linter's contracts of pyproject.toml (`[tool.importlinter]`, code_structure_rules, decision 0059) are kept,
and contract C23, the layer-write rule: a module of dt/ or pipelines/ writes to a schema only where governance/policies/layering.yaml declares it.
The contracts are db-layer and db-leaf (only dt.db reaches a database driver) and api-no-model-code (decision 0081 point 5.2: dt.api imports
none of the scenario engine's model code, PyIceberg or MLflow, directly or through another module), api-no-loader (#1844: dt.api imports no dlt), persist-engine-seam (decision 0034:
pipelines.persist_stage2_fy2024 imports no module of dt.engine.estimate) and engine-no-validator (dt/README.md: dt.engine imports no module of
dt.validate, directly or through another module); `root_packages` holds dt, pddt_scenarios and pipelines.

The unit job runs this on every pull request that changes pyproject.toml, governance/policies/layering.yaml or a module of a package
import-linter reads, dt/, packages/scenario-engine/src/pddt_scenarios/ or pipelines/ (governance/contract_scope.py, `tests_scope`, selects it
by the name `lint-imports` for a module of any package in `[tool.importlinter].root_packages`, and by the policy's path below;
tests/unit/test_contract_scope.py pins that a change to pipelines/ alone selects it). The tool's own report is import-linter's failure message;
its logic is its own to test.
"""

import pathlib
import re
import subprocess
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
LAYERING = REPO / "governance" / "policies" / "layering.yaml"


def test_import_contracts_kept():
    lint_imports = pathlib.Path(sys.executable).parent / ("lint-imports.exe" if sys.platform == "win32" else "lint-imports")
    run = subprocess.run([str(lint_imports), "--no-cache", "--no-logo"], cwd=REPO, capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stdout + run.stderr


# ---- C23, the direction of writes between layers (Phase 8, 2026-08-01) -----------------------------------------------------------------
#
# Why: 66 modules write to 6 schemas, and nowhere said which pairs were meant. Whether "the estimating side writes to an evidence schema" was a
# considered exception or an accident could not be told. It is also the seam of the tenant boundary: once users run their own scenarios, that code
# writes to a tenant schema and never to ours. Adding a boundary to code that grew without one is expensive; declare it while there is one tenant.

_WRITE = re.compile(r"(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|COPY|CREATE\s+(?:TABLE|VIEW|MATERIALIZED\s+VIEW)"
                    r"|TRUNCATE|DROP\s+TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]+)\.([a-z_0-9]+)", re.I)


def _module(path: pathlib.Path, root: pathlib.Path) -> str:
    p = path.relative_to(root).as_posix().replace("/", ".")
    return p[:-3] if p.endswith(".py") else p


def undeclared_writes(policy: dict, root: pathlib.Path) -> list[str]:
    """Every write of a module under root/dt and root/pipelines to a schema that `policy` (layering.yaml's form) does not declare for it."""
    bad = []
    for py in sorted(list((root / "dt").rglob("*.py")) + list((root / "pipelines").rglob("*.py"))):
        mod = _module(py, root)
        text = py.read_text(encoding="utf-8", errors="replace")
        for schema, table in sorted({(s.lower(), t.lower()) for s, t in _WRITE.findall(text)}):
            spec = policy["schemas"].get(schema)
            if spec is None:
                bad.append(f"{mod} -> {schema} (schema not declared)")
                continue
            writers = spec.get("writers", [])
            if "*" in writers or any(mod == w or mod.startswith(w + ".") for w in writers):
                continue
            # An append-only audit table may be written from any layer: an audit record that only privileged code can write misses what it
            # should record. The policy declares it, so the rule follows.
            if f"{schema}.{table}" in spec.get("append_only_from_anywhere", []):
                continue
            if any(e.get("who") == mod and e.get("writes", "").endswith(table) for e in spec.get("exceptions", [])):
                continue
            bad.append(f"{mod} -> {schema}.{table}")
    return bad


def test_c23_writes_between_layers_go_only_where_declared():
    bad = undeclared_writes(yaml.safe_load(LAYERING.read_text(encoding="utf-8")), REPO)
    assert bad == [], f"{len(bad)} undeclared writes (governance/policies/layering.yaml): {bad[:3]}"


def test_c23_names_an_undeclared_write(tmp_path):
    policy = {"schemas": {"validation": {"writers": ["dt.validate"], "append_only_from_anywhere": ["validation.audit"],
                                         "exceptions": [{"who": "dt.engine.allowed", "writes": "validation.ok"}]}}}
    (tmp_path / "dt" / "engine").mkdir(parents=True)
    (tmp_path / "dt" / "validate").mkdir()
    (tmp_path / "dt" / "validate" / "own.py").write_text('SQL = "INSERT INTO validation.x VALUES (1)"\n', encoding="utf-8")
    (tmp_path / "dt" / "engine" / "audit.py").write_text('SQL = "INSERT INTO validation.audit VALUES (1)"\n', encoding="utf-8")
    (tmp_path / "dt" / "engine" / "allowed.py").write_text('SQL = "UPDATE validation.ok SET a = 1"\n', encoding="utf-8")
    assert undeclared_writes(policy, tmp_path) == []
    (tmp_path / "dt" / "engine" / "stray.py").write_text('SQL = "INSERT INTO validation.x VALUES (1); DELETE FROM grid.y"\n', encoding="utf-8")
    assert undeclared_writes(policy, tmp_path) == ["dt.engine.stray -> grid (schema not declared)", "dt.engine.stray -> validation.x"]
