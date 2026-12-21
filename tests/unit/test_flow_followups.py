"""Follow-ups from the reviews of Zetrach-Solution/power-grid-dt-history#139 and Zetrach-Solution/power-grid-dt-history#141 (IWA-162, IWA-163).

* a batch that does not finish is marked 'failed', never left 'partial' as if it were still running;
* the FY2024 loader's catalogue note keeps the full list of hashes, not the first 400 characters;
* chubu's rule_79/80 are in data/MANIFEST.yaml, so verified_sha256 accepts them;
* importing any module under dt/ingest does no work: no lock, no psql, no subprocess, no network, no write, even
  with a utility named in sys.argv (Zetrach-Solution/power-grid-dt-history#970, Zetrach-Solution/power-grid-dt-history#979). Decided from the source first; only a module that passes is imported.
"""
import ast
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from srcnorm import norm  # noqa: E402

from dt.ingest import flow_reload as fr  # noqa: E402
from dt.ingest import flow_source_hash as fsh  # noqa: E402

LOADERS = ["ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py"]


@pytest.fixture(autouse=True)
def _clean():
    fr._open_batches.clear()
    yield
    fr._open_batches.clear()


def _src(name):
    return (REPO / "dt" / "ingest" / name).read_text(encoding="utf-8")


def test_an_unfinished_batch_is_marked_failed_and_only_if_it_is_still_partial():
    seen = []
    fr.track_batch(seen.append, 41)
    fr._mark_open_batches_failed()
    assert seen == ["UPDATE metadata.raw_ingestion SET status = 'failed' WHERE ingestion_id = 41 AND status = 'partial'"]
    fr._mark_open_batches_failed()                       # done once: not again
    assert len(seen) == 1


def test_a_finished_batch_is_left_alone():
    seen = []
    fr.track_batch(seen.append, 42)
    fr.batch_succeeded(42)
    fr._mark_open_batches_failed()
    assert seen == []


def test_a_psql_that_exits_at_shutdown_does_not_break_the_marker():
    def dies(sql):
        raise SystemExit(1)
    fr.track_batch(dies, 43)
    fr._mark_open_batches_failed()                       # must not raise
    assert not fr._open_batches


def test_a_real_process_that_dies_marks_its_batch_and_one_that_finishes_does_not():
    code = (f"import sys; sys.path.insert(0, {str(REPO)!r})\n"
            "from dt.ingest import flow_reload as fr\n"
            "fr.track_batch(lambda sql: print('SQL:', sql), 7)\n"
            "if sys.argv[1] == 'ok': fr.batch_succeeded(7)\n"
            "elif sys.argv[1] == 'raise': raise RuntimeError('refused')\n")
    ran = {m: subprocess.run([sys.executable, "-c", code, m], capture_output=True, text=True)
           for m in ("ok", "raise", "exit")}
    assert "SQL:" not in ran["ok"].stdout
    assert "status = 'failed' WHERE ingestion_id = 7" in ran["raise"].stdout and ran["raise"].returncode != 0
    assert "status = 'failed' WHERE ingestion_id = 7" in ran["exit"].stdout


@pytest.mark.parametrize("name", LOADERS)
def test_every_loader_tracks_its_batch_before_the_reload_and_clears_it_after_success(name):
    src = norm(_src(name))
    t = src.index(norm("flow_reload.track_batch(psql, bid)"))
    r = src.index(norm("flow_reload.run_reload("))
    c = src.index(norm("flow_reload.batch_succeeded(bid)"))
    assert t < r < c, name
    # the 'success' write is part of the reload's transaction (finish_sql), no separate call afterwards
    assert norm("finish_sql(sid, bid, util)") in src and norm("status='success'") not in src, name


def test_the_fy2024_note_keeps_every_hash():
    src = _src("ingest_flow_measured_fy2024.py")
    assert "shas[:" not in src and "sha256={shas}" in src


def test_chubus_backbone_files_are_in_the_committed_manifest_and_verify_when_the_data_is_here():
    man = fsh.load_manifest(REPO)
    for fn, sha in (("rule_79.xlsm", "952231e63a3c15bc7cd50b21c44f590f0662bf8a1e354ad97a5a1d68970fe2c8"),
                    ("rule_80.xlsm", "772d2d57b8f7eea54ebf74299a8fbcf0b0672c9d03830ec7927f760c98acfe2e")):
        assert man[f"chubu/raw/fy2024/{fn}"][1] == sha
    raw = REPO / "data" / "chubu" / "raw" / "fy2024"
    if not (raw / "rule_79.xlsm").exists():
        pytest.skip("raw data is not on this host (it is outside version control)")
    for f in sorted(raw.glob("*.xls*")):
        assert len(fsh.verified_sha256(f, REPO, man)) == 64


# ---- Zetrach-Solution/power-grid-dt-history#970 and Zetrach-Solution/power-grid-dt-history#979: importing a module under dt/ingest does nothing; a load runs only as a script ----
# Static first (the Lead, 2026-11-01): the source is read, never run, to decide whether an import of it is inert. Only a
# module that passes is then imported, with every route to the database, a subprocess and the network patched to fail.
# An unguarded import once took the writer lock (2026-10-30, Zetrach-Solution/power-grid-dt-history#970) and once fetched 583,500,184 bytes from MLIT
# (2026-11-01, PGDT_state/data_engineer/incident_2026-11-01_import_probe.md).
INGEST = REPO / "dt" / "ingest"
INGEST_MODULES = sorted(p.name for p in INGEST.glob("*.py"))
INGEST_MODULES_AT_LEAST = 33     # dt/ingest on 2026-12-03, after P12 deleted three dead loaders; the walk may grow, never shrink without this line changing

# What a module may call while it is imported: builders of paths, patterns and constants, and read-only looks at the
# file system. Anything else at module level (the database, a subprocess, the network, a write) is refused. A call to
# one of the module's own functions passes only if that function's body passes too.
INERT_CALLS = frozenset({
    "str", "int", "float", "bool", "tuple", "list", "dict", "set", "frozenset", "range", "sorted", "enumerate", "zip",
    "len", "min", "max", "isinstance", "RuntimeError", "ValueError", "SystemExit",
    "re.compile", "pathlib.Path", "pathlib.PurePosixPath", "os.path.join", "os.path.dirname", "os.path.abspath",
    "os.environ.get", "glob.glob", "dt.core.repo.repo_root", "sys.path.insert", "warnings.filterwarnings", "sys.stdout.reconfigure",
    "datetime.date", "datetime.datetime", "datetime.timedelta", "functools.lru_cache", "yaml.safe_load", "sys.exit",
    # pyarrow's type and schema constructors build values; they read and write nothing
    "pyarrow.schema", "pyarrow.field", "pyarrow.timestamp", "pyarrow.string", "pyarrow.int16", "pyarrow.int32",
    "pyarrow.int64", "pyarrow.float32", "pyarrow.float64", "pyarrow.bool_",
    "dt.ingest.polite_http.PoliteClient",                                    # PoliteClient(): __init__ stores attributes
})
# A method passes only on a value the module built, never on an imported module (so requests.get is refused).
INERT_METHODS = frozenset({"resolve", "with_name", "exists", "join", "upper", "lower", "strip", "split"})
INERT_IMPORTS = frozenset({"pathlib", "os"})                                   # __import__("pathlib") and the like


def _calls(node):
    """Every call evaluated when `node` runs at module level: not inside a function or lambda body, but including a
    def's decorators and defaults, and a class body."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        parts = node.decorator_list + node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
        return [c for p in parts for c in _calls(p)]
    if isinstance(node, ast.Lambda):
        return [c for d in node.args.defaults for c in _calls(d)]
    out = [node] if isinstance(node, ast.Call) else []
    for child in ast.iter_child_nodes(node):
        out += _calls(child)
    return out


def _calls_in_body(node):
    """Every call in a function body that runs when the function is called (nested defs excluded)."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        return []
    out = [node] if isinstance(node, ast.Call) else []
    for child in ast.iter_child_nodes(node):
        out += _calls_in_body(child)
    return out


def _read_only(call):
    """open(path) or open(path, "r"/"rb"/"rt", ...): a read. A mode that is not a literal counts as a write."""
    mode = call.args[1] if len(call.args) > 1 else next((k.value for k in call.keywords if k.arg == "mode"), None)
    return mode is None or (isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt"))


def _is_main_guard(node):
    return (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
            and ast.unparse(node.test).replace('"', "'") == "__name__ == '__main__'")


def _aliases(tree):
    """{name bound by an import: the dotted name it stands for}, so `import datetime as dt` reads dt.timedelta as
    datetime.timedelta and `from requests import get` reads get as requests.get."""
    out = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            for a in n.names:
                out[a.asname or a.name] = f"{n.module}.{a.name}"
    return out


def _dotted(f, aliases):
    """The canonical dotted name of a call's target, or None when it is not a plain name or attribute chain."""
    parts = []
    while isinstance(f, ast.Attribute):
        parts.append(f.attr)
        f = f.value
    if (isinstance(f, ast.Call) and ast.unparse(f.func) == "__import__" and f.args
            and isinstance(f.args[0], ast.Constant) and f.args[0].value in INERT_IMPORTS):
        head = f.args[0].value                                                 # __import__("pathlib").Path
    elif isinstance(f, ast.Name):
        head = aliases.get(f.id, f.id)
    else:
        return None
    return ".".join([head] + parts[::-1])


def _names_a_module(node, aliases):
    """True when `node` is a name an import bound, or an attribute of one (requests, os.path), not a value."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id in aliases


def import_problems(src, name="<module>"):
    """[reason] for each call that importing this source would make outside the inert set. Empty when an import of
    the module does nothing but define names. The source is parsed, never run."""
    tree = ast.parse(src)
    local = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    aliases = _aliases(tree)
    seen, out = set(), []

    def check(call, where):
        f = call.func
        dotted = _dotted(f, aliases) or ast.unparse(f)
        if dotted in INERT_CALLS:
            return
        if (dotted == "__import__" and call.args and isinstance(call.args[0], ast.Constant)
                and call.args[0].value in INERT_IMPORTS):
            return
        if isinstance(f, ast.Attribute) and f.attr in INERT_METHODS and not _names_a_module(f.value, aliases):
            return
        if dotted == "open" and _read_only(call):
            return
        if isinstance(f, ast.Name) and f.id in local:
            if f.id not in seen:
                seen.add(f.id)
                for stmt in local[f.id].body:
                    for c in _calls_in_body(stmt):
                        check(c, f", inside {f.id}()")
            return
        out.append(f"{name}:{call.lineno}: {dotted}() runs at import{where}")

    for stmt in tree.body:
        if _is_main_guard(stmt):
            continue
        for c in _calls(stmt):
            check(c, "")
    return out


def test_politeclient_is_allowed_only_because_its_constructor_opens_nothing():
    """INERT_CALLS trusts PoliteClient() by name; this checks the reason (the Lead, 2026-11-01). Its __init__ body and
    the defaults it is given are read by the same rules as a module's top level: no connection, no I/O."""
    src = (INGEST / "polite_http.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PoliteClient")
    init = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    imports = [ast.unparse(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    defaults = [f"_default_{i} = {ast.unparse(d)}" for i, d in enumerate(init.args.defaults)]
    body = [ast.unparse(s) for s in init.body]
    assert init.body and import_problems(chr(10).join(imports + defaults + body), "PoliteClient.__init__") == []
    assert all(isinstance(s, ast.Assign) and all(isinstance(x, (ast.Attribute, ast.Tuple)) for x in s.targets)
               for s in init.body), "__init__ only stores attributes"
    for mutant in ("self._robots = self._open('https://example.invalid/robots.txt', 1)",
                   "urllib.request.urlopen('https://example.invalid/')"):   # the check bites on a constructor that fetches
        assert import_problems(chr(10).join(imports + defaults + body + [mutant]), "mutant"), mutant


def test_the_walk_sees_every_ingest_module_and_never_fewer_than_today():
    assert len(INGEST_MODULES) >= INGEST_MODULES_AT_LEAST, INGEST_MODULES
    assert {"ingest_flow_measured_rest.py", "ingest_landuse_mesh_national.py", "etl_msm_gpv.py"} <= set(INGEST_MODULES)


def test_no_ingest_module_acts_at_import():
    found = [p for name in INGEST_MODULES for p in import_problems((INGEST / name).read_text(encoding="utf-8"), name)]
    assert found == [], found[:10]


# Planted modules, as source text only: each must be caught without being run.
PLANTED = {
    "a module-level requests.get": "import requests\nr = requests.get('https://example.invalid/a.zip')\n",
    "a requests call under an alias": "import requests as rq\nS = rq.Session()\n",
    "a from-import of get": "from requests import get\nget('https://example.invalid/')\n",
    "a module-level psql": "from dt import db as _db\n_db.psql(['-c', 'DELETE FROM x'])\n",
    "a psql call hidden in a local function": "from dt import db\ndef load():\n    db.psql(['-c', 'x'])\nload()\n",
    "a call in a decorator": "import requests\ndef deco(x):\n    return lambda f: f\n@deco(requests.get('u'))\ndef f():\n    pass\n",
    "a call in a default": "import subprocess\ndef f(x=subprocess.run(['git', 'status'])):\n    pass\n",
    "a call in a class body": "import requests\nclass C:\n    page = requests.get('u')\n",
    "a write": "open('out.csv', 'w').write('x')\n",
    "a directory made": "import pathlib\npathlib.Path('data/x').mkdir(parents=True)\n",
    "the lock, under an alias": "import dt.db.lock as lk\nlk.acquire_for_process('t')\n",
    # a module-level loop whose body calls psql: the shape the first text scan missed (Zetrach-Solution/power-grid-dt-history#979)
    "a loop that loads": "from dt import db\nfor f in ['a']:\n    db.psql(['-f', f])\n",
}
INERT = {
    "paths, patterns and constants": "import re, pathlib\nROOT = pathlib.Path(__file__).resolve().parents[2]\nP = re.compile('x')\n",
    "work under the guard": "import requests\ndef main():\n    requests.get('u')\nif __name__ == '__main__':\n    main()\n",
    "a read of a declaration": "import yaml\ndef page():\n    with open('d.yaml', encoding='utf-8') as fh:\n        return yaml.safe_load(fh)\nP = page()\n",
    "a function that is defined, not called": "from dt import db\ndef load():\n    db.psql(['-c', 'x'])\n",
}


@pytest.mark.parametrize("label", sorted(PLANTED))
def test_the_static_check_catches_planted_work_without_running_it(label):
    assert import_problems(PLANTED[label], label), label


@pytest.mark.parametrize("label", sorted(INERT))
def test_the_static_check_passes_inert_modules(label):
    assert import_problems(INERT[label], label) == [], label


@pytest.mark.parametrize("name", INGEST_MODULES)
def test_importing_an_ingest_module_calls_no_lock_psql_subprocess_or_network(name, monkeypatch):
    """Each dt/ingest module, imported with a utility and a year in sys.argv as a load would be. A module that fails
    the static check is refused here, never imported. Every route to the database, the lock, a subprocess and the
    network fails the test if it is called."""
    import importlib.util

    import numpy  # noqa: F401  imported before subprocess and sockets are patched
    import openpyxl  # noqa: F401
    import pandas  # noqa: F401
    import requests  # noqa: F401
    problems = import_problems((INGEST / name).read_text(encoding="utf-8"), name)
    assert problems == [], f"refused, not imported: {problems[:3]}"
    calls = []

    def refuse(what):
        def f(*a, **k):
            calls.append(what)
            raise AssertionError(f"{name}: {what} called at import")
        return f
    # by dotted path, as pytest's monkeypatch resolves it: the routes the loaders reach through `from dt import db`,
    # a subprocess and the network
    for target in ("dt.db.lock.acquire", "dt.db.lock.acquire_for_process", "dt.db.psql", "dt.db.client.psql",
                   "subprocess.run", "subprocess.Popen", "subprocess.check_output", "urllib.request.urlopen",
                   "requests.Session.request", "socket.socket.connect", "socket.create_connection"):
        monkeypatch.setattr(target, refuse(target))
    monkeypatch.setattr(sys, "argv", [name, "CHUGOKU", "--fiscal-year", "2025"])
    spec = importlib.util.spec_from_file_location(f"_import_probe_{name[:-3]}", INGEST / name)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    assert calls == [], name


# The three flow loaders keep the shape Zetrach-Solution/power-grid-dt-history#970 gave them: the load in main(), under the guard.
IMPORT_SAFE = ["ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py"]


@pytest.mark.parametrize("name", IMPORT_SAFE)
def test_a_loader_runs_its_load_only_under_its_main_guard(name):
    import ast
    tree = ast.parse(_src(name))
    guard = tree.body[-1]
    assert isinstance(guard, ast.If) and ast.unparse(guard) == "if __name__ == '__main__':\n    main()", name
    top = [ast.unparse(n) for n in tree.body if isinstance(n, (ast.Expr, ast.Assign, ast.For, ast.If, ast.With))]
    for marker in ("acquire_for_process", "psql(", "fiscal_year_arg(sys.argv", "rev-parse", "reconfigure("):
        assert not any(marker in s for s in top[:-1]), (name, marker)
