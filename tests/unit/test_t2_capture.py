"""dt/validate/t2_capture.py must never write the published capture column.

lab_data.estimation_run.t2_capture_pct is published as `capture_fy2024` and has one
producer, coverage_reconcile via publish_capture. t2_capture computes a capture on a
different basis (one representative month against METI 6-1), and it used to write
that onto every non-winter run, published runs included (validator, 2026-10-19).

No test here reaches a database. subprocess.run is replaced by a function that fails
the test, and the module's readers are stubbed, so a write would show up as a failure.
"""
import ast
import importlib
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
SRC = REPO / "dt" / "validate" / "t2_capture.py"

# C23's write pattern (tests/unit/test_import_contracts.py), applied to the module's code.
WRITE = re.compile(r"(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|COPY|CREATE\s+(?:TABLE|VIEW|MATERIALIZED\s+VIEW)"
                   r"|TRUNCATE|DROP\s+TABLE|ALTER\s+TABLE)\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_]+)\.([a-z_0-9]+)", re.I)


def _no_subprocess(*a, **k):
    pytest.fail(f"t2_capture reached subprocess: {a!r}")


@pytest.fixture
def mod(monkeypatch):
    """The module, imported with subprocess.run failing the test: importing it does nothing."""
    monkeypatch.setattr(subprocess, "run", _no_subprocess)
    sys.modules.pop("dt.validate.t2_capture", None)
    m = importlib.import_module("dt.validate.t2_capture")
    yield m
    sys.modules.pop("dt.validate.t2_capture", None)


def test_importing_the_module_runs_nothing(mod):
    # The old module ran its loop, and its UPDATE, at import time.
    assert callable(mod.main)


def test_write_is_refused_before_any_database_access(mod, monkeypatch):
    def reader_called(*a, **k):
        pytest.fail("a reader ran before the refusal")
    for name in ("psql", "est_mean", "area_mean_meti", "area_mean_denki", "area_mean_occto"):
        monkeypatch.setattr(mod, name, reader_called)
    with pytest.raises(mod.SharedFieldWriteRefused, match="t2_capture_pct"):
        mod.main(["--write"])
    with pytest.raises(mod.SharedFieldWriteRefused, match="coverage_reconcile"):
        mod.main(["TEPCO", "--write"])


def test_a_report_run_issues_reads_only(mod, monkeypatch, capsys):
    sent = []

    def fake_psql(sql):
        sent.append(sql)
        return "1000" if "estimated_demand" in sql else "744000"

    monkeypatch.setattr(mod, "psql", fake_psql)
    assert mod.main(["TOHOKU", "OKINAWA"]) == 0
    assert sent and all(sql.lstrip().upper().startswith("SELECT") for sql in sent), sent
    assert not any(WRITE.search(sql) for sql in sent), sent
    out = capsys.readouterr().out
    assert "not written" in out and "Not capture_fy2024" in out


def _code_strings(path):
    """Every string in the module's syntax tree except docstrings."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
                docs.add(id(node.body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_the_module_holds_no_sql_write():
    hits = [s for s in _code_strings(SRC) if WRITE.search(s)]
    assert not hits, f"t2_capture holds a SQL write again: {hits}"


def test_the_static_check_bites_on_the_old_write(tmp_path):
    # The statement this module used to send, planted in a copy: the check must see it.
    planted = tmp_path / "t2_capture_planted.py"
    planted.write_text(SRC.read_text(encoding="utf-8") + (
        "\nsubprocess.run(['docker', 'exec', '-i', 'pgdt-db', 'psql', '-c',\n"
        "    f\"UPDATE lab_data.estimation_run SET t2_capture_pct={1} WHERE utility='TEPCO';\"])\n"),
        encoding="utf-8")
    assert [s for s in _code_strings(planted) if WRITE.search(s)]
