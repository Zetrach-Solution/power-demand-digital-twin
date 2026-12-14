"""`eccodes` is imported only through dt/core/eccodes_import.py (psycopg first), because the other order segfaulted at exit on Linux (rc 139;
PGDT_state/control_plane/linux_verify_segfault_20261027.md) and stays the rule until repeated Linux runs confirm the locked findlibs avoids it. The ban
on a direct import is ruff's (TID251, pyproject.toml's banned-api); this file proves the rule bites and keeps the order test, which ruff cannot express.
The subprocess tests of the two import orders are in test_eccodes_import_order.py."""
import ast
import pathlib
import subprocess
import sys
import tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
CHOKE = REPO / "dt" / "core" / "eccodes_import.py"


def test_ruff_tid251_bans_a_direct_eccodes_import(tmp_path):
    lint = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
    assert "TID251" in lint["select"] and "eccodes" in lint["flake8-tidy-imports"]["banned-api"]
    assert not any("TID" in code for codes in lint.get("per-file-ignores", {}).values() for code in codes)  # the choke point's line noqa is the one exemption
    (tmp_path / "a.py").write_text("def f():\n    import eccodes as ec\n    return ec\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("from eccodes import codes_get\n", encoding="utf-8")
    (tmp_path / "c.py").write_text("from dt.core import eccodes_import as ec\n", encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "ruff", "check", "--config", str(REPO / "pyproject.toml"), "--select", "TID251", "--output-format", "concise",
                        "--no-cache", "a.py", "b.py", "c.py"], cwd=tmp_path, capture_output=True, text=True)
    found = sorted(line.split(":", 2)[0] for line in r.stdout.splitlines() if "TID251" in line)
    assert r.returncode == 1 and found == ["a.py", "b.py"], r.stdout + r.stderr


def test_the_choke_point_imports_psycopg_before_eccodes():
    tree = ast.parse(CHOKE.read_text(encoding="utf-8"))
    names = [a.name for n in tree.body if isinstance(n, ast.Import) for a in n.names]
    assert names.index("psycopg") < names.index("eccodes")
