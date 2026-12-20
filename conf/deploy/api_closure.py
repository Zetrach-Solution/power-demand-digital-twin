#!/usr/bin/env python3
"""What the API image holds, derived from the repository and from requirements_lock.txt, in the image build's builder stage (Zetrach-Solution/power-grid-dt-history#1649).

The lock stays the only file anyone edits for dependencies. This script reads what dt/api imports, finds the distributions those imports need, follows each one's own
requirements through the wheel metadata, and writes the lock's own lines for exactly that set. The image installs them with --require-hashes, so every file comes
from the lock's hashes. If something the API needs is not in the lock, the build fails and names it: nothing is guessed and nothing is left out.

    python conf/deploy/api_closure.py --out /out        # the image build: writes /out/app, /out/requirements.txt and /out/wheels, downloads with hashes
    python conf/deploy/api_closure.py --list            # read-only: the modules, files and distributions it would use (needs no network)

What it writes under --out:
    app/                the repository files the API imports at their import path (dt/..., pddt_scenarios/...), plus the data files in DATA_FILES, at their repository paths
    requirements.txt    the lock's own lines (version and hashes) of every distribution the API needs
    build-requirements.txt  the lock's lines of BUILD_DISTS: the builder builds the repository's wheel with them, for its entry points (api.Dockerfile)
    wheels/             those distributions, downloaded against the hashes of the lock (pip download --require-hashes --no-deps --only-binary)

The Python files come from the import graph of ENTRY (static: `import` and `from ... import`, including those inside functions), so a lazy import is followed too. A
third-party name has to map to a distribution: DIST_FOR_IMPORT names the ones whose import name differs from the distribution's, and any other name must be a lock entry
itself, or the script stops and says which name needs a line.
"""

import argparse
import ast
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOCK = ROOT / "requirements_lock.txt"
# The import roots: the repository (dt) and the scenario engine's sources (pddt_scenarios, decision 0081), whose spec model is the write route's body.
SOURCE_ROOTS = {"dt": "", "pddt_scenarios": "packages/scenario-engine/src"}
# The modification types are loaded through the entry-point group, not imported: the modules the root pyproject.toml registers there are entries too.
ENTRY_POINT_GROUPS = ["pddt.scenarios"]
BUILD_DISTS = ["setuptools"]


def entry_point_modules(root):
    eps = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["entry-points"]
    return sorted({v.split(":")[0] for g in ENTRY_POINT_GROUPS for v in eps[g].values()})


ENTRY = ["dt.api.main", "dt.api.app", *entry_point_modules(ROOT)]
# files the API reads at run time by path (not imports): the disclosure policy, the key numbers, the scheduling declarations (each check's expected interval,
# dt/publish/check_result.py expected(): the host tasks, the ESI accounts' timer and service files, and the Airflow DAG files, read as text and never imported), and everything next to the API's own modules
# (the OpenAPI contract, the register file)
DATA_FILES = ["governance/policies/disclosure.yaml", "docs/key_numbers.json", "conf/deploy/host_tasks.yaml"]
DATA_GLOBS = ["orchestration/dags/*.py", "conf/deploy/systemd/*/pgdt-*"]
DATA_DIRS = ["dt/api"]
# the server the image runs, which no module imports, and the import names whose distribution is named differently
EXTRA_DISTS = ["uvicorn"]
# jwt: PyJWT verifies RS256 only when cryptography is installed, and lists it as an optional extra (pyjwt[crypto]), so no import and no required dependency reaches it;
# without it every valid token is refused inside the image (MissingCryptographyError). Its own requirements (cffi, pycparser) follow from its metadata.
# opentelemetry: a namespace shared by many distributions; dt/api/telemetry.py imports the SDK, the OTLP HTTP exporter and the FastAPI instrumentation
# (decision 0058), and the API, proto and instrumentation packages they need follow from their metadata.
DIST_FOR_IMPORT = {"yaml": ["pyyaml"], "jwt": ["pyjwt", "cryptography"], "psycopg": ["psycopg", "psycopg-binary"],
                   "opentelemetry": ["opentelemetry-sdk", "opentelemetry-exporter-otlp-proto-http", "opentelemetry-instrumentation-fastapi"]}
LOCAL_TOPS = tuple(SOURCE_ROOTS)


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text):
    """{normalised name: {"version": str, "lines": [the lock's own lines for the pin, hashes included]}}. A comment or a blank line ends nothing: a pin starts at `name==version`."""
    pins, current = {}, None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", line)
        if m and not line.startswith(" "):
            current = norm(m.group(1))
            pins[current] = {"version": m.group(2), "lines": [line]}
        elif current and line.startswith(" "):
            pins[current]["lines"].append(line)
    return pins


def _module_file(root, module):
    base = pathlib.Path(root, SOURCE_ROOTS.get(module.split(".")[0], ""), *module.split("."))
    if base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    return None


def import_closure(root, entries):
    """(sorted repository files, sorted third-party top-level names) reached from the entry modules. Static: an import inside a function counts."""
    std = set(sys.stdlib_module_names)
    files, third, seen = {}, set(), set()

    def visit(module):
        if module in seen:
            return
        seen.add(module)
        path = _module_file(root, module)
        if path is None:
            return
        files[module] = path
        parts = module.split(".")
        for i in range(1, len(parts)):
            visit(".".join(parts[:i]))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                top = name.split(".")[0]
                if top in LOCAL_TOPS:
                    visit(name)
                elif top not in std:
                    third.add(top)

    for entry in entries:
        visit(entry)
    return sorted(pathlib.Path(p).relative_to(root).as_posix() for p in files.values()), sorted(third)


def distributions_for(imports, pins):
    """The distribution names (normalised) the imports and EXTRA_DISTS need. Stops, naming the import, when one has no entry in the lock."""
    out, missing = set(), []
    for name in imports:
        dists = [norm(d) for d in DIST_FOR_IMPORT.get(name, [name])]
        for d in dists:
            (out.add(d) if d in pins else missing.append(f"{name} (looked for {d})"))
    for d in EXTRA_DISTS:
        (out.add(norm(d)) if norm(d) in pins else missing.append(f"{d} (looked for {norm(d)})"))
    if missing:
        raise SystemExit("[api_closure] not in requirements_lock.txt, add a line there or a DIST_FOR_IMPORT entry here: " + ", ".join(sorted(missing)))
    return out


def _markers():
    try:
        from packaging import markers, requirements
    except ImportError:  # the image's Python has pip, which vendors it
        from pip._vendor.packaging import markers, requirements
    return markers, requirements


def requires_of(metadata_text):
    """[normalised name] of the Requires-Dist lines whose marker holds here (extras are not asked for, so `extra == ...` is false)."""
    markers, requirements = _markers()
    env = {**markers.default_environment(), "extra": ""}
    names = []
    for line in metadata_text.splitlines():
        if not line.startswith("Requires-Dist:"):
            continue
        req = requirements.Requirement(line.split(":", 1)[1].strip())
        if req.marker is None or req.marker.evaluate(env):
            names.append(norm(req.name))
    return names


def closure(roots, pins, metadata_of):
    """Every distribution reachable from the roots through `metadata_of(name) -> metadata text`. Stops, naming it, when one is not in the lock."""
    todo, done = sorted(roots), set()
    while todo:
        name = todo.pop(0)
        if name in done:
            continue
        done.add(name)
        for dep in requires_of(metadata_of(name)):
            if dep not in pins:
                raise SystemExit(f"[api_closure] {name} needs {dep}, which is not in requirements_lock.txt")
            if dep not in done:
                todo.append(dep)
    return sorted(done)


def _download(names, pins, wheels):
    """Download each distribution at its lock pin against the lock's hashes; wheels only."""
    wheels.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join("\n".join(pins[n]["lines"]) for n in names) + "\n")
        req = fh.name
    subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--require-hashes", "--only-binary=:all:", "--disable-pip-version-check", "-r", req, "-d", str(wheels)], check=True, timeout=1500)


def _wheel_metadata(wheels, name):
    for path in sorted(wheels.glob("*.whl")):
        if norm(path.name.split("-")[0]) == name:
            with zipfile.ZipFile(path) as z:
                meta = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
                return z.read(meta[0]).decode("utf-8")
    raise SystemExit(f"[api_closure] no wheel was downloaded for {name}")


def image_path(rel):
    """Where a repository file goes under app/: its import path for a module of a source root, else its repository path."""
    return next((rel[len(s) + 1:] for s in SOURCE_ROOTS.values() if s and rel.startswith(s + "/")), rel)


def copy_files(root, out, files):
    for rel in files:
        dest = out / image_path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, dest)


def data_files(root):
    found = list(DATA_FILES)
    for g in DATA_GLOBS:
        found += sorted(p.relative_to(root).as_posix() for p in root.glob(g) if p.is_file())
    for d in DATA_DIRS:
        found += sorted(p.relative_to(root).as_posix() for p in (root / d).iterdir() if p.is_file() and p.suffix != ".py" and p.name != "__pycache__")
    missing = [f for f in found if not (root / f).is_file()]
    if missing:
        raise SystemExit("[api_closure] data files the API reads are missing from the build context: " + ", ".join(missing))
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description="Derive what the API image holds from the repository and requirements_lock.txt. Read-only without --out.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=pathlib.Path, help="write app/, requirements.txt and wheels/ here (downloads, the image build)")
    mode.add_argument("--list", action="store_true", help="print the files and distributions, change nothing and fetch nothing")
    ap.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = args.root
    pins = parse_lock((root / "requirements_lock.txt").read_text(encoding="utf-8"))
    files, imports = import_closure(root, ENTRY)
    roots = distributions_for(imports, pins)
    if args.list:
        print("files:", *files, sep="\n  ")
        print("data:", *data_files(root), sep="\n  ")
        print("imports:", ", ".join(imports))
        print("root distributions:", ", ".join(sorted(roots)))
        return 0
    out = args.out
    wheels = out / "wheels"

    def metadata_of(name):
        if not any(norm(w.name.split("-")[0]) == name for w in wheels.glob("*.whl")):
            _download([name], pins, wheels)          # a requirement of a requirement: fetched at its lock pin, against the lock's hashes
        return _wheel_metadata(wheels, name)

    names = closure(roots, pins, metadata_of)
    (out / "requirements.txt").write_text("\n".join("\n".join(pins[n]["lines"]) for n in names) + "\n", encoding="utf-8", newline="\n")
    (out / "build-requirements.txt").write_text("\n".join("\n".join(pins[norm(n)]["lines"]) for n in BUILD_DISTS) + "\n", encoding="utf-8", newline="\n")
    copy_files(root, out / "app", files + data_files(root))
    print(f"[api_closure] {len(files)} python files, {len(data_files(root))} data files, {len(names)} distributions: {', '.join(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
