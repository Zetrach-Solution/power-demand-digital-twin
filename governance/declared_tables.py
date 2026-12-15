"""The declared-table contract, C43 (decision 0049, rule 3), the repository half: every relation of the publish schema is declared in dbt, and the
baseline list of the relations undeclared when the contract landed only shrinks.

Layer: governance (a contract). Single source: dbt, the row "Dataset definition" of decision 0049. This module reads the declarations and never
writes one.

The warehouse half is dbt's own test, dbt/tests/contracts/c43_every_relation_is_declared_or_on_the_baseline.sql: it reads the warehouse's catalogue
and dbt's graph, and holds every relation declared or listed. What it cannot see is judged here, with no database:
  the publish schema  `pub` of the publication database pgdt_pub, as db/pub/grants.yml lists it (`pub_tables`): no role of the warehouse has a route
                      to pgdt_pub, and grants.yml is the file its grants are generated from. Its declarations are the sources of
                      dbt/models/published/, each named pgdt_pub with `served_from: pgdt_pub` (tests/unit/test_dbt_project.py holds that shape).
  the list            the baseline, var c43_undeclared_baseline in dbt/dbt_project.yml, read as {database.schema.table: owner}. It never grows: a line that
                      the list's first committed version did not hold fails (first_version reads that version from git; the list was first
                      committed as governance/undeclared_tables_baseline.txt). Every owner is a role of governance/policies/roles.yaml.

The faults it must catch are planted in tests/unit/test_declared_tables.py.
"""
import contextlib
import hashlib
import os
import pathlib
import re
import subprocess
import tempfile

import yaml
from filelock import FileLock

ROOT = pathlib.Path(__file__).resolve().parent.parent
LAB = "lab_database"
PUB = "pgdt_pub"
PUBLISH_SCHEMA = "pub"
DBT_PROJECT = ROOT / "dbt" / "dbt_project.yml"
BASELINE_VAR = "c43_undeclared_baseline"
FIRST_BASELINE = ROOT / "governance" / "undeclared_tables_baseline.txt"     # where the list was first committed; read from git, never from the tree
PUBLISHED_SOURCES = ROOT / "dbt" / "models" / "published"
PUB_GRANTS = ROOT / "db" / "pub" / "grants.yml"
ROLES = ROOT / "governance" / "policies" / "roles.yaml"

# `dbt parse` and `dbt ls` render the profile and never connect, so the connection settings are placeholders (the same ones conf/deploy/build_bundle.py
# uses). They also render the on-run-start guard (dbt/macros/guards.sql), whose checks of the host, the port and the target refuse anything but the warehouse
# of record even then; its check of the server's identity runs only when dbt executes. So the placeholder host and port are the record's: the port read
# from dbt's own pin (pinned_port in dbt/dbt_project.yml), never typed here. The guard is unchanged, and a run, build or seed still meets every check.
PARSE_ENV = {"DBT_PROFILES_DIR": ".", "DBT_HOST": "127.0.0.1",
             "DBT_PORT": re.search(r"^\s+pinned_port:\s*(\d+)\s*$", DBT_PROJECT.read_text(encoding="utf-8"), re.M).group(1),
             "DBT_ENV_SECRET_PASSWORD": "", "DBT_DBNAME": "parse_only"}


class ManifestError(RuntimeError):
    """dbt's packages could not be installed."""


def baseline(path=DBT_PROJECT):
    """{database.schema.table: owner} of the baseline list, var c43_undeclared_baseline of dbt/dbt_project.yml: {warehouse|pgdt_pub: {schema:
    {table: owner}}}, the schema `estimates` standing for the warehouse's estimates schema (the schema of source('estimates'))."""
    from dt.db.client import ESTIMATES_SCHEMA
    var = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))["vars"][BASELINE_VAR] or {}
    return {f"{LAB if db == 'warehouse' else db}.{ESTIMATES_SCHEMA if (db, schema) == ('warehouse', 'estimates') else schema}.{table}": owner
            for db, schemas in var.items() for schema, tables in (schemas or {}).items() for table, owner in (tables or {}).items()}


def read_baseline(text):
    """{relation: owner} of the list's first committed text, governance/undeclared_tables_baseline.txt: one 'database.schema.table owner' a line."""
    return dict(line.split("#", 1)[0].split()[:2] for line in text.splitlines() if len(line.split("#", 1)[0].split()) == 2)


def first_version(path=FIRST_BASELINE, root=ROOT):
    """The text of the file as its first commit added it, None when no commit holds it yet. Raises RuntimeError when git cannot answer."""
    rel = pathlib.Path(path).resolve().relative_to(pathlib.Path(root).resolve()).as_posix()
    log = subprocess.run(["git", "-C", str(root), "log", "--diff-filter=A", "--reverse", "--format=%H", "--", rel],
                         capture_output=True, text=True, encoding="utf-8")
    if log.returncode:
        raise RuntimeError(f"git log of {rel} failed: {log.stderr.strip()[:200]}")
    shas = log.stdout.split()
    if not shas:
        return None
    show = subprocess.run(["git", "-C", str(root), "show", f"{shas[0]}:{rel}"], capture_output=True, text=True, encoding="utf-8")
    if show.returncode:
        raise RuntimeError(f"git show {shas[0][:12]}:{rel} failed: {show.stderr.strip()[:200]}")
    return show.stdout


def publish_catalogue(grants):
    """The publish schema's relations as database.schema.table, from db/pub/grants.yml (parsed)."""
    return {f"{PUB}.{PUBLISH_SCHEMA}.{t}" for t in (grants or {}).get("pub_tables") or []}


def publish_declared(docs):
    """The publish schema's relations that dbt declares, as database.schema.table, from the parsed files of dbt/models/published/: each table of a
    source named pgdt_pub or whose meta says served_from: pgdt_pub, in the source's schema (by default its name), under its identifier (by default its name)."""
    out = set()
    for doc in docs:
        for s in (doc or {}).get("sources") or []:
            if s.get("name") == PUB or (s.get("meta") or {}).get("served_from") == PUB:
                out |= {f"{PUB}.{s.get('schema') or s['name']}.{t.get('identifier') or t['name']}" for t in s.get("tables") or []}
    return out


def published_docs(folder=PUBLISHED_SOURCES):
    return [yaml.safe_load(p.read_text(encoding="utf-8")) for p in sorted(pathlib.Path(folder).glob("*.yml"))]


def judge(publish, declared, listed, first, owners=()):
    """The repository half's verdict. `publish`: the publish schema's relations; `declared`: those dbt declares; `listed`: {relation: owner} of the
    list as it is; `first`: the same of its first committed version (None: not committed yet, so the list as it is counts as the first); `owners` the
    roles an owner may be. Returns {problem kind: sorted relations}; an empty dict is a clean verdict."""
    pub_listed = {r for r in listed if r.startswith(PUB + ".")}
    out = {
        "undeclared": sorted(publish - declared - set(listed)),
        "declared now, delete the line": sorted(pub_listed & declared),
        "gone from the publish schema, delete the line": sorted(pub_listed - publish - declared),
        "the list grew": sorted(set(listed) - set(listed if first is None else first)),
        "owner is not a role": sorted(r for r, o in listed.items() if owners and o not in owners),
        "not a relation of the two databases": sorted(r for r in listed if r.count(".") != 2 or r.split(".")[0] not in (LAB, PUB)),
    }
    return {k: v for k, v in out.items() if v}


def roles(path=ROLES):
    return tuple(yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8")).get("owners") or ())


def dbt_executable(root=ROOT):
    folder = pathlib.Path(root) / "dbt" / ".venv"
    return next((p for p in (folder / "Scripts" / "dbt.exe", folder / "bin" / "dbt") if p.is_file()), None)


def lock_path(root=ROOT):
    """The file of the checkout's dbt lock (_checkout_lock): in the temporary folder, keyed by the checkout, so it is never a file of the tree."""
    key = hashlib.sha256(str(pathlib.Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return pathlib.Path(tempfile.gettempdir()) / f"pgdt_dbt_{key}.lock"


@contextlib.contextmanager
def _checkout_lock(root):
    """One dbt command at a time in a checkout's dbt/ folder, across processes. `dbt deps` deletes dbt/dbt_packages/<package> before it
    unpacks it again, so an `ls` that ran beside it, as two pytest workers of verify.py do, could find no dbt_utils and fail
    (pgdt_verify, manual run of 2026-12-10)."""
    with FileLock(lock_path(root)):
        yield


@contextlib.contextmanager
def packages_installed(root=ROOT, timeout=600):
    """dbt's executable, with the packages of dbt/package-lock.yml installed by `dbt deps` (a parse or an `ls` needs them), and the checkout's
    dbt lock held until the block ends, so no other `dbt deps` removes them under the command run in it. Raises ManifestError."""
    exe = dbt_executable(root)
    if exe is None:
        raise ManifestError("dbt/.venv holds no dbt: run `uv sync --frozen` in dbt/ once (it installs dbt/uv.lock)")
    with _checkout_lock(root), tempfile.TemporaryDirectory(prefix="pgdt_dbt_deps_") as log:
        p = subprocess.run([str(exe), "deps"], cwd=str(pathlib.Path(root) / "dbt"), env={**os.environ, **PARSE_ENV, "DBT_LOG_PATH": log},
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if p.returncode:
            raise ManifestError(f"dbt deps failed (exit {p.returncode}): {(p.stdout + p.stderr).strip()[-400:]}")
        yield exe
