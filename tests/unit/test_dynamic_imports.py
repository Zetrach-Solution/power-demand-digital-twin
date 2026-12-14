"""Every dynamic import named by a string literal resolves (#876).

mypy holds the static imports (pyproject.toml, [tool.mypy]) but does not read the string of `importlib.import_module("...")` or `__import__("...")`.
sync_canonical once loaded a moved coverage_reconcile through importlib inside a function, and nothing noticed until the pipeline ran; the import
probe that caught this form, governance/check_imports.py, retired with #876. This test reads the syntax tree of every tracked file under dt/,
pipelines/, orchestration/ and governance/, takes each such call whose first argument is a string literal, and asks importlib.util.find_spec for it.
A name built at run time (dt/engine/registry.py's registry entries) is not a literal and is not read.
"""
import ast
import importlib.machinery
import importlib.util
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDERS = ("dt", "pipelines", "orchestration", "governance")


def literal_targets(src, filename="<src>"):
    """(line, module name, package or None) for each import_module(...) / importlib.import_module(...) / __import__(...) with a literal name."""
    out = []
    for node in ast.walk(ast.parse(src, filename)):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        f = node.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if name not in ("import_module", "__import__"):
            continue
        first = node.args[0]
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            continue
        package = None
        for kw in node.keywords:
            if kw.arg == "package" and isinstance(kw.value, ast.Constant):
                package = kw.value.value
        if name == "import_module" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
            package = node.args[1].value
        out.append((node.lineno, first.value, package))
    return out


def resolves(name, package, path):
    """True when the import system finds `name`, as from the repository root or, for a top-level name, beside the file (a script's own folder
    is first on sys.path when it runs)."""
    try:
        if importlib.util.find_spec(name, package) is not None:
            return True
    except (ImportError, ValueError):
        pass
    return "." not in name and importlib.machinery.PathFinder.find_spec(name, [str(path.parent)]) is not None


def unresolved(path, src):
    return [f"{path.relative_to(ROOT).as_posix()}:{line}: {name!r} does not resolve"
            for line, name, package in literal_targets(src, str(path)) if not resolves(name, package, path)]


def _tracked():
    listed = subprocess.run(["git", "ls-files", "--", *(f"{d}/*.py" for d in FOLDERS)], cwd=ROOT, capture_output=True, text=True, check=True)
    return [ROOT / f for f in listed.stdout.split() if (ROOT / f).exists()]


def test_every_literal_dynamic_import_resolves():
    files = _tracked()
    assert len(files) > 100                                                                     # the listing found the folders
    bad = [msg for f in files for msg in unresolved(f, f.read_text(encoding="utf-8", errors="replace"))]
    assert not bad, "\n".join(bad)


def test_each_form_is_read_and_a_planted_bad_name_fails():
    src = ('import importlib\nfrom importlib import import_module\n'
           'a = importlib.import_module("dt.no_such_module_876")\n'
           'b = import_module("dt.paths")\n'
           'c = __import__("no_such_package_876")\n'
           'd = importlib.import_module(".paths", "dt")\n'
           'e = importlib.import_module(some_variable)\n')
    assert literal_targets(src) == [(3, "dt.no_such_module_876", None), (4, "dt.paths", None), (5, "no_such_package_876", None), (6, ".paths", "dt")]
    bad = unresolved(ROOT / "dt" / "planted.py", src)
    assert bad == ["dt/planted.py:3: 'dt.no_such_module_876' does not resolve", "dt/planted.py:5: 'no_such_package_876' does not resolve"]
