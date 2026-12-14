"""The contracts fast tier: which database contracts a change can affect. Used by `check_contracts.py --changed-from BASE`.

The database contracts (C1, C2, C4, C8, C14, C15, C21, C28, C30 to C34, C37, C42, C43) check what the database holds against what the repository says. A pull request does not write the database,
so it can change their answer only through the repository files they read or the code that defines them. A change that touches nothing but the places in
SKIP_DB_PREFIXES (the web front end, documents, the orchestration scripts, the tests, the workflows, the gateway configuration) cannot, and its database contracts are
reported as skipped and counted, not run. Anything else, a change that cannot be listed, or no change at all runs every contract. A change to a file that pins the
libraries (DEPENDENCY_FILES) always runs them: every contract computes its answer with those libraries, and that rule outranks the safe places. The whole set runs nightly on main
and before a release (the nightly job gives no --changed-from), so database drift is still found, by main's own run and not by an unrelated pull request.

The file-only contracts always run. The skipped sections are cut out of the runner's source with line numbers kept; a section that a kept section reads a variable
from is kept too (found by reading the source, not listed by hand), so a skip can never leave a name undefined.
"""
import ast
import fnmatch
import json
import pathlib
import re
import subprocess
import tomllib

DB_CONTRACTS = frozenset({"C1", "C2", "C4", "C8", "C14", "C15", "C21", "C28",
                          "C30", "C32", "C33", "C34", "C37", "C42", "C43"})
# A change confined to these cannot change a database contract. docs/key_numbers.json is read by C15 and by C28, so it is not in.
SKIP_DB_PREFIXES = ("web/", "docs/", "orchestration/", "tests/", ".github/", "conf/gateway/")      # not conf/: conf/model and conf/run are the engine's own configuration
SKIP_DB_EXCEPT = ("docs/key_numbers.json",)
SKIP_DB_FILES = frozenset({"governance/as_app.py", "governance/verify.py", "governance/contract_scope.py", "governance/contracts_lock.py"})
# The files that pin the libraries every contract and every engine run on. A change to one can change any contract's answer, so it runs the database contracts, and so the
# database job, whatever else it touches, even if a safe place above listed it. tests/unit/test_lock_change_gates.py drops each from this rule and checks that is caught.
DEPENDENCY_FILES = frozenset({"requirements_lock.txt", "pyproject.toml"})
# The files that define what the database job checks. A change to one of them runs the database job whatever else it touches (db_job_needed).
DB_JOB_GATE_FILES = frozenset({".github/workflows/gates.yml", "governance/check_contracts.py", "governance/contract_scope.py", "governance/golden.py"})
HEADING = re.compile(r"^# (C\d+[a-z]?)(?=[  ])", re.M)
# The line that closes the last section. What follows it in the runner (timings, summary, the exit status) is in no section, so no cut can blank it. HEADING does not match it.
END_MARKER = re.compile(r"^# end of contracts\b", re.M)
END = "end"         # the name dependencies() and instrument() give the closing code after END_MARKER


def db_contracts_needed(paths):
    """True when the database contracts must run for a change of these paths: a file that pins the libraries (DEPENDENCY_FILES), any path outside the safe places, no
    paths, or paths that could not be read (None)."""
    if not paths:
        return True
    for p in paths:
        p = str(p).replace(chr(92), "/").removeprefix("./")
        if p in DEPENDENCY_FILES:
            return True
        if p in SKIP_DB_FILES:
            continue
        if p.startswith(SKIP_DB_PREFIXES) and p not in SKIP_DB_EXCEPT:
            continue
        return True
    return False


def db_job_needed(paths):
    """True when the database job (contracts, golden) must run for a pull request that changes these paths: a path a database contract can read (db_contracts_needed, the
    lock and pyproject.toml among them), or one of the files that define what the job checks (DB_JOB_GATE_FILES). Nothing listed, or unreadable, runs it."""
    if not paths:
        return True
    changed = {str(p).replace(chr(92), "/").removeprefix("./") for p in paths}
    return bool(changed & DB_JOB_GATE_FILES) or db_contracts_needed(paths)


def no_db_ids(src):
    """The contracts that read no database: every section of the runner that is not in DB_CONTRACTS. Derived, never listed: the two sets partition the sections."""
    return [cid for cid, _, _ in sections(src) if cid not in DB_CONTRACTS]


def end_line(src):
    """The 1-based line of the runner's END_MARKER, or None when the source has none."""
    m = END_MARKER.search(src)
    return src.count("\n", 0, m.start()) + 1 if m else None


def sections(src):
    """[(contract id, first line, last line)] (1-based, inclusive) of every contract section, in file order. A section runs from its `# Cn` heading to the line before the
    next heading; the last one runs to the line before END_MARKER, so the closing code after it is in no section and a cut never blanks it. A source with a heading and
    no single END_MARKER after the last one is refused (ValueError): when the last section ran to the end of the file, the database tier cut C27, the summary and
    `sys.exit(1)` went with it, and that job could not fail (2026-12-04)."""
    heads = [(m.group(1), src.count("\n", 0, m.start()) + 1) for m in HEADING.finditer(src)]
    end = end_line(src)
    if heads and (end is None or len(END_MARKER.findall(src)) != 1 or end <= heads[-1][1]):
        raise ValueError("contract_scope: the runner needs one '# end of contracts' line after its last contract heading, so a cut cannot reach its closing code")
    return [(cid, start, (heads[i + 1][1] - 1) if i + 1 < len(heads) else end - 1) for i, (cid, start) in enumerate(heads)]


def _names(node, ctx):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ctx)}


def _stored(node, exported=False):
    """The names a statement binds. `exported`: only those another section can read: a comprehension's loop variable (`for x in ...` inside `[...]`) is local to it."""
    local = {id(n) for c in ast.walk(node) if exported and isinstance(c, ast.comprehension) for n in ast.walk(c.target)}
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and id(n) not in local}


def dependencies(src, secs):
    """{id: the ids of other sections whose variables it reads}. A name counts as read from section B when this section loads it, does not store it itself, no code before
    the first heading stores it, and B stores it. Conservative: a function body's loads count as the section's own. The closing code after END_MARKER is read the same way,
    under the name END, so plan() keeps every section it reads from."""
    tree = ast.parse(src)
    end = end_line(src)
    stores = {"": set()}
    exports = {"": set()}
    loads = {}
    for node in tree.body:
        owner = ""
        for cid, a, b in secs:
            if a <= node.lineno <= b:
                owner = cid
        if end is not None and node.lineno > end:
            owner = END
        stores.setdefault(owner, set())
        exports.setdefault(owner, set())
        if owner or not isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):     # code before the first heading counts only when it runs on every path: a name stored inside an `if` there (`_root`, 2026-11-24) is not defined for a run that does not take it
            stores[owner].update(_stored(node) | {getattr(node, "name", "")} - {""})
            exports[owner].update(_stored(node, exported=True) | {getattr(node, "name", "")} - {""})
            for n in ast.walk(node):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    stores[owner].update((a.asname or a.name).split(".")[0] for a in n.names)
                    exports[owner].update((a.asname or a.name).split(".")[0] for a in n.names)
        loads.setdefault(owner, set()).update(_names(node, ast.Load))
    header = stores.get("", set())
    deps = {}
    for cid in [c for c, _, _ in secs] + ([END] if end is not None else []):
        need = loads.get(cid, set()) - stores.get(cid, set()) - header
        deps[cid] = {other for other, st in exports.items() if other and other != cid and (need & st)}
    return deps


# Contracts that check what the database HOLDS, with no input from the repository's code: C1 (no evaluation-set row in the estimation input), C2 (fill rate), C30 (a measured
# device with a secondary voltage is a transformer), C33 (the answer-key membership agrees with the flag and the rule), C34 (devices held out of the estimation input are not
# answer-key members). A code pull request does not write the database, so it cannot change their answer; they re-check an unchanged database (about six minutes
# together on the development host, three full scans of the measured flows: RUNBOOK, "Contracts that check database state").
# They are not run for a pull request in CI. They run in full where the database can have changed: verify.py after a write and the slots' runs, post-merge verify,
# and the daily 05:00 run of the pgdt_verify job (gates.yml runs on pull requests and by hand only). C15 stays on every pull request.
STATE_CONTRACTS = frozenset({"C1", "C2", "C30", "C33", "C34"})


STATE_ALWAYS_INPUTS = ("governance/check_contracts.py", "governance/contract_scope.py", "dt/db/")      # the runner, the cut itself, and what q() connects through


def _module_files(name, root, bases=None):
    """The repository files a module name stands for, looked up in `bases` (by default governance/ and the root, the runner's sys.path): the module's file, or its
    package's __init__.py, and the __init__.py of every package above it."""
    parts = name.split(".")
    for base in bases or (root / "governance", root):
        f = base.joinpath(*parts).with_suffix(".py")
        if not f.is_file():
            f = base.joinpath(*parts) / "__init__.py"
        if f.is_file():
            return [f] + [i for k in range(1, len(parts)) if (i := base.joinpath(*parts[:k]) / "__init__.py").is_file()]
    return []


def _imported(tree):
    """The absolute module names a parsed module imports: `import a.b` gives a.b, `from a import b` gives a and a.b (b may be a module)."""
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names += [x.name for x in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            names += [n.module] + [f"{n.module}.{x.name}" for x in n.names]
    return names


def import_closure(names, root, bases=None, cache=None):
    """Every repository file the modules `names` stand for, and every repository module those import, to the end (relative paths with /). A file that cannot be read
    or parsed adds "*unreadable*", which a caller reads as "cannot tell". `cache`, a dict the caller keeps, remembers what each file imports (None: unreadable), so a
    caller that asks many times parses each file once."""
    work, files, seen = list(names), set(), set()
    cache = {} if cache is None else cache
    while work:
        name = work.pop()
        if name in seen:
            continue
        seen.add(name)
        for f in _module_files(name, root, bases):
            rel = f.relative_to(root).as_posix()
            if rel not in files:
                files.add(rel)
                if rel not in cache:
                    try:
                        cache[rel] = _imported(ast.parse(f.read_text(encoding="utf-8")))
                    except (OSError, SyntaxError, UnicodeDecodeError):
                        cache[rel] = None
                if cache[rel] is None:
                    files.add("*unreadable*")
                else:
                    work += cache[rel]
    return files


# Test impact analysis (E18, slice 2): the test files a pull request's change can affect, by the import graph. The merge queue and full_suite.yml run everything.
_TEST_PATTERNS = ("test_*.py", "*_test.py")       # pytest's default python_files, as tests/ci_shard.py has them


def _norm(p):
    return str(p).replace(chr(92), "/").removeprefix("./")


def _is_test_name(name):
    return any(fnmatch.fnmatchcase(name, p) for p in _TEST_PATTERNS)


def import_roots(root):
    """The folders the suite's sys.path resolves a module name in, besides each test file's own folder (pytest puts it first: the tests have no __init__.py): the package
    roots pyproject.toml declares (`tool.setuptools.packages.find.where`, the repository root by default: the editable install), tests/ when tests/conftest.py is there (its
    folder is on the path, `import ci_shard`), governance/ (the tests and the runner put it on the path), and every other top-level folder that holds a module of its own
    (db/pub, the orchestration scripts): a folder too many only adds edges, so the selection can only grow."""
    root = pathlib.Path(root)
    roots = [root]
    try:
        find = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("tool", {}).get("setuptools", {}).get("packages", {}).get("find", {})
        roots += [root / w for w in find.get("where", [])]
    except (OSError, ValueError):
        pass
    if (root / "tests" / "conftest.py").is_file():
        roots.append(root / "tests")
    roots.append(root / "governance")
    try:
        for d in sorted(root.iterdir()):
            if d.is_dir() and not d.name.startswith((".", "_")) and d.name not in ("node_modules", "web", "archive", "output") and any(d.glob("*.py")):
                roots.append(d)
        roots.append(root / "db" / "pub")
    except OSError:
        pass
    seen, out = set(), []
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def tests_scope(paths, root=None):
    """(test files, why): the test files to run for a change of `paths`, sorted, repository-relative; or None for "the whole suite", with the reason.

    The whole suite when a path is under tests/ without being a test file (conftest.py, ci_shard.py, a fixture), or is in DEPENDENCY_FILES; when there are no paths or
    they could not be read (None); or when an import closure reports `*unreadable*`. Otherwise a test file is selected when it changed itself, when the import closure of
    its imports (resolved as the suite's sys.path does: import_roots, and its own folder) holds a changed file, or when its text names a changed file by path or by dotted
    module name, or by its file name in quotes (`ROOT / "governance" / "x.py"`): a test that reads a module as text. A module of import-linter's `root_package`
    (pyproject.toml) also selects the tests that name `lint-imports`, which read that whole package. A file that is not Python (a workflow, a document, a
    policy) selects the tests that name it by path or by file name in quotes, or name its folder in quotes (a test that globs `.github/workflows`); until 2026-12-09 it
    meant the whole suite, which 22 of the last 25 merges ran for a RUNBOOK or workflow line. full_suite.yml runs everything after each merge. No stored state."""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    if not paths:
        return None, "the change could not be listed or is empty"
    changed = sorted({_norm(p) for p in paths})
    for p in changed:
        if p in DEPENDENCY_FILES:
            return None, f"{p} pins the libraries"
        if p.startswith("tests/") and not _is_test_name(p.rsplit("/", 1)[-1]):
            return None, f"{p} is shared test code"
    try:
        tests = sorted(p.relative_to(root).as_posix() for pat in _TEST_PATTERNS for p in (root / "tests").rglob(pat) if p.is_file() and "__pycache__" not in p.parts)
    except OSError:
        return None, "the tests could not be listed"
    roots, cache = import_roots(root), {}
    try:
        linted = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("tool", {}).get("importlinter", {}).get("root_package")
    except (OSError, ValueError):
        linted = None
    needles = []
    for p in changed:
        name = p.rsplit("/", 1)[-1]
        needles += [p, f'"{name}"', f"'{name}'"]
        if p.endswith(".py"):
            needles.append(p[:-3].removesuffix("/__init__").replace("/", "."))
            if linted and p.split("/", 1)[0] == linted:
                needles.append("lint-imports")      # a module of the package import-linter reads (`[tool.importlinter]`): the test that runs it reads the whole package
        elif "/" in p:
            folder = p.rsplit("/", 2)[-2]
            needles += [f'"{folder}"', f"'{folder}'"]
    picked = []
    for t in tests:
        if t in changed:
            picked.append(t)
            continue
        try:
            text = (root / t).read_text(encoding="utf-8")
            tree = ast.parse(text)
        except (OSError, SyntaxError, UnicodeDecodeError):
            return None, f"{t} could not be read"
        closure = import_closure(_imported(tree), root, [(root / t).parent] + roots, cache)
        if "*unreadable*" in closure:
            return None, "a module a test imports could not be read"
        if closure & set(changed) or any(n in text for n in needles):
            picked.append(t)
    return picked, ""


def tests_needed(paths, root=None):
    """The test files to run for a change of `paths` (tests_scope), or None for the whole suite."""
    return tests_scope(paths, root)[0]


def state_inputs(src, root=None):
    """The repository files whose change means a state contract may have changed with it: the runner and the cut (STATE_ALWAYS_INPUTS), and every repository module the state
    sections import, with the modules those import. Found in the source, so a contract that starts to import another module is covered without anyone editing a list."""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    secs = {cid: (a, b) for cid, a, b in sections(src) if cid in STATE_CONTRACTS}
    work = []
    for st in ast.parse(src).body:
        if any(a <= st.lineno <= b for a, b in secs.values()):
            work += _imported(st)
    return import_closure(work, root)


# What the front end reads beyond web/, for gates.yml's `web` job and e2e.yml's end-to-end shards: the product copy, read by the copy loader's own rule in Python
# (web/scripts/publishedCopy.ts runs web/scripts/bundle_rows.py, which puts db/pub and the repository root on sys.path), the API description web/'s types are
# generated from (dt/api/openapi.yaml), the environment both jobs build (the setup action, the lock), this rule, and the workflow file that defines the job asking
# (FRONT_END_JOB_FILES: a change to gates.yml runs the `web` job, not the end-to-end shards, and a change to e2e.yml the shards, not the `web` job). The Python
# modules are found from bundle_rows.py's imports (import_closure), never listed, so a loader that starts to import another module is covered without anyone
# editing a list. The `changes` jobs check out only the base's copy of what this reads (FRONT_END_SPARSE, their sparse-checkout list): with less, the closure
# cannot be read, the answer is "in doubt", and every pull request ran both jobs (2026-12-04).
FRONT_END_PREFIXES = ("web/", "docs/product/copy/", "dt/api/")
FRONT_END_FILES = frozenset({".github/actions/setup-pgdt/action.yml", "governance/contract_scope.py", "requirements_lock.txt"})
FRONT_END_JOB_FILES = {"web": ".github/workflows/gates.yml", "e2e": ".github/workflows/e2e.yml"}
FRONT_END_SPARSE = ("/governance/contract_scope.py", "/web/scripts/bundle_rows.py", "/db/pub/*.py", "/dt/**/*.py")
FRONT_END_ENTRY = "web/scripts/bundle_rows.py"
FRONT_END_PATH = ("db/pub", "")                 # bundle_rows.py's sys.path, in its order


def front_end_inputs(root=None):
    """The repository files the front end's Python reads: the entry script and the closure of its imports over its own sys.path."""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    try:
        tree = ast.parse((root / FRONT_END_ENTRY).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return {FRONT_END_ENTRY, "*unreadable*"}
    return {FRONT_END_ENTRY} | import_closure(_imported(tree), root, [root / p if p else root for p in FRONT_END_PATH])


def front_end_needed(paths, root=None, job="web"):
    """True when a front-end job (`job`: "web", the types, lint and unit tests of gates.yml; "e2e", the end-to-end specs of e2e.yml) must run for a pull request that
    changes these paths: anything under web/, the product copy or the API description, a module the copy loader imports, the environment, this rule, the workflow file
    that defines that job, or a change that cannot be listed (no paths, or None)."""
    if not paths:
        return True
    inputs = front_end_inputs(root)
    if "*unreadable*" in inputs:
        return True
    for p in paths:
        p = str(p).replace(chr(92), "/").removeprefix("./")
        if p.startswith(FRONT_END_PREFIXES) or p in FRONT_END_FILES or p == FRONT_END_JOB_FILES[job] or p in inputs:
            return True
    return False


def _touches(path, inputs):
    return any(path == f or (f.endswith("/") and path.startswith(f)) for f in inputs)


def state_off(argv, env):
    """True when this run is a pull request in CI that may cut the state contracts: `--skip-state`, or GITHUB_EVENT_NAME=pull_request inside GitHub Actions. PGDT_CONTRACTS_FULL=1,
    set by verify.py for the contracts it runs, wins over both signals the environment could carry in from a shell, so a full run is never cut by a variable it inherited."""
    if env.get("PGDT_CONTRACTS_FULL") == "1":
        return False
    return "--skip-state" in argv or (env.get("GITHUB_EVENT_NAME") == "pull_request" and env.get("GITHUB_ACTIONS") == "true")


_SHA = re.compile(r"[0-9a-f]{40}")


def change_base(env):
    """What the runner lists a change against when it is given no --changed-from: `origin/<base branch>` for a pull request; inside GitHub Actions, for a push, the branch's
    previous head (`before` in the event file, so a merge to main is listed as what it brought). '' when there is none: a push that created the branch (`before` is all zeros),
    an event file that is missing or unreadable, any other event. '' means the change cannot be listed, and the state cut cuts nothing.

    A push run cuts the state contracts only when it asks for the cut (`--skip-state`) and its merge touches none of their inputs (plan); a merge does not write the database,
    which is the pull request's reason too. A push run superseded before it ran is not listed by the next one: that merge's own pull request ran the state contracts if it
    touched their inputs (the same rule), and the daily full run covers it."""
    if env.get("GITHUB_EVENT_NAME") == "pull_request" and env.get("GITHUB_BASE_REF"):
        return "origin/" + env["GITHUB_BASE_REF"]
    if env.get("GITHUB_EVENT_NAME") != "push" or env.get("GITHUB_ACTIONS") != "true" or not env.get("GITHUB_EVENT_PATH"):
        return ""
    try:
        before = str(json.loads(pathlib.Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")).get("before") or "")
    except (OSError, ValueError, AttributeError):
        return ""
    return before if _SHA.fullmatch(before) and before.strip("0") else ""


def plan(src, paths, state=False, fast=True, root=None, tier=None):
    """(skipped ids, reason). The sections to cut, after keeping every section a kept one reads from: the state contracts when `state` (a pull request in CI) and the change does not
    touch a state contract itself (its section in the runner, a module it calls: state_inputs) or cannot be listed; and the database contracts a change of `paths` cannot affect
    when `fast`. ([], reason) means run everything."""
    secs = sections(src)
    deps = dependencies(src, secs)
    skip, why = set(), []
    if state and paths is not None:
        changed = [str(x).replace(chr(92), "/").removeprefix("./") for x in paths]
        inputs = set(STATE_ALWAYS_INPUTS) | state_inputs(src, root)
        hit = [c for c in changed if _touches(c, inputs)]
        if hit or "*unreadable*" in inputs:
            why.append("the change touches a state contract or what it calls (" + ", ".join(hit[:3]) + "): they run")
        else:
            skip |= {cid for cid, _, _ in secs if cid in STATE_CONTRACTS}
            why.append("a pull request or a merge does not change the database state the state contracts check")
    if fast and paths is not None and not db_contracts_needed(paths):
        skip |= {cid for cid, _, _ in secs if cid in DB_CONTRACTS}
        why.append("the change touches only paths no database contract reads")
    if tier == "no-db":
        skip |= {cid for cid, _, _ in secs if cid in DB_CONTRACTS}
        why.append("the no-database tier: the contracts that read the database run in the database job")
    elif tier == "db-only":
        skip |= set(no_db_ids(src))
        why.append("the database tier: the contracts that read no database ran in the unit job")
    if not skip:
        return [], "; ".join(why) or "the change touches paths a database contract can read, or could not be listed: every contract runs"
    changed_ = True
    while changed_:
        changed_ = False
        for cid in [c for c, _, _ in secs if c not in skip] + [END]:
            for d in deps.get(cid, ()):
                if d in skip:
                    skip.discard(d)
                    changed_ = True
    return sorted(skip, key=lambda c: int(re.match(r"C(\d+)", c).group(1))), "; ".join(why)


def run_paths(argv, env, root=None):
    """The files a check_contracts.py run with these arguments lists as changed: `git diff --name-only --no-renames` against `--changed-from BASE`, or else against
    change_base(env). None when there is no base or git cannot list it: the change cannot be listed."""
    root = pathlib.Path(root) if root else pathlib.Path(__file__).resolve().parent.parent
    if "--changed-from" in argv:
        i = argv.index("--changed-from")
        base = argv[i + 1] if i + 1 < len(argv) else ""
    else:
        base = change_base(env)          # a pull request: its base branch; a push in Actions: the previous head. The job checks out full history; the state cut needs what changed
    if not base:
        return None
    d = subprocess.run(["git", "diff", "--name-only", "--no-renames", base], cwd=str(root), capture_output=True, text=True, encoding="utf-8")
    return [line for line in d.stdout.splitlines() if line.strip()] if d.returncode == 0 else None


def run_plan(src, argv, env, root=None):
    """plan() for a check_contracts.py run with these arguments in this environment: the one rule the runner cuts by.
    The change is listed only when a cut needs it (the state cut or the fast tier)."""
    state, fast = state_off(argv, env), "--changed-from" in argv
    tier = "no-db" if "--no-db" in argv else "db-only" if "--db-only" in argv else None
    return plan(src, run_paths(argv, env, root) if (state or fast) else None, state=state, fast=fast, root=root, tier=tier)


def cut(src, skip, label="fast tier", state_ids=(), state_label="database state, not run on a pull request: it runs when the database is written and daily on main"):
    """The source with each skipped section replaced by one check() call that records the contract as passed-by-skip, and blank lines for the rest of its range, so line
    numbers and the runner's own count of contracts (C27) do not move. A section may hold more than one check() call only in branches, of which one runs. The closing
    code after END_MARKER is in no section (sections()), so it runs whatever is cut."""
    lines = src.split("\n")
    for cid, a, b in sections(src):
        if cid in skip:
            if cid in state_ids:
                lines[a - 1] = f'check("{cid} ({state_label})", True, "skipped")'
            else:
                lines[a - 1] = f'check("{cid} (database contract, skipped by the {label}: nothing this change touches can alter it)", True, "skipped")'
            for i in range(a, b):
                lines[i] = ""
    return "\n".join(lines)


def instrument(src, hook="_SC_REC.enter"):
    """The source with a call to `hook(cid)` at each contract heading and `hook(END)` at END_MARKER (each line stays as a trailing comment), so a recorder knows which
    section is running and that the closing code is in none. Line numbers do not move."""
    lines = src.split("\n")
    for cid, a, _b in sections(src):
        lines[a - 1] = f'{hook}("{cid}")  # ' + lines[a - 1][2:]
    end = end_line(src)
    if end is not None:
        lines[end - 1] = f'{hook}("{END}")  # ' + lines[end - 1][2:]
    return "\n".join(lines)


def main(argv=None):
    """`contract_scope.py --needs-db-job` (the database job), `--needs-front-end` (gates.yml's `web` job) or `--needs-e2e` (e2e.yml's end-to-end shards): prints `true`
    or `false`, read from the JSON list of changed files in $CHANGED_FILES_JSON (what a workflow's `changes` step hands it). Anything it cannot read, and an empty list,
    answers `true`: when in doubt, the job runs."""
    import json
    import os
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    rules = {"--needs-db-job": db_job_needed, "--needs-front-end": front_end_needed, "--needs-e2e": lambda files: front_end_needed(files, job="e2e")}
    if len(argv) != 1 or argv[0] not in rules:
        sys.exit("usage: contract_scope.py --needs-db-job | --needs-front-end | --needs-e2e   (changed files as a JSON list in $CHANGED_FILES_JSON)")
    try:
        files = json.loads(os.environ.get("CHANGED_FILES_JSON") or "null")
        files = [str(x) for x in files] if isinstance(files, list) else None
    except ValueError:
        files = None
    print("true" if rules[argv[0]](files) else "false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
