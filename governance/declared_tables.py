"""The declared-table contract, C43 (decision 0049, rule 3): every table and view in the warehouse schemas and the publish schema is declared in dbt.

Every table in the warehouse and publish schemas is declared in dbt, as a source or a model. A table that is not declared, and is not on the baseline
list, fails. The baseline list may shrink and never grow.

Layer: governance (a contract). Single source: dbt, the row "Dataset definition" of decision 0049. This module reads the declarations and never
writes one.

The two sets it compares:
  the catalogue   the relations (tables, partitioned tables, views, materialized views, foreign tables) of the warehouse database, read
                  read-only through dt/db by the contract runner (CATALOGUE_SQL). information_schema.tables lists only what the reading role
                  holds a privilege on, and lists no materialized view, so the query reads pg_class beside it and marks each relation that
                  information_schema hides from the role: a hidden relation is still a relation, and a check that could not see it would
                  let it through. The verdict line says how many were hidden. To it are added the
                  relations of the publish schema, `pub` of the publication database pgdt_pub, as db/pub/grants.yml lists them (`pub_tables`): dt/db
                  reaches only the development database and CI's database role has no route to pgdt_pub, so its live catalogue cannot be read
                  here. grants.yml is the file the pgdt_pub grants migration is generated from, and unit tests hold it equal to the migrations
                  (tests/unit/test_dbt_project.py and the pub migration tests).
  the declared    dbt's sources and its models, seeds and snapshots, from the manifest that `dbt parse` writes (dbt's own locked environment,
                  dbt/.venv; `dbt parse` reads no database). A parse names one target's schema (the default, dev's dbt_dev), and dbt
                  builds the same models into each target's schema of dbt/profiles.yml (dev's dbt_dev and prod's dbt_prod), so a model
                  is declared in every one of them (TARGET_SCHEMAS). A source of the publication database is a source named `pgdt_pub` or whose
                  source meta says `served_from: pgdt_pub`, since dbt-postgres reads one database per connection and that source names no
                  database of its own.

Relations are named database.schema.table, so a schema of the same name in the two databases cannot be confused.

Out of scope, each with its reason (OUT_OF_SCOPE_SCHEMAS, and the four rules after it): the validation schema, the
server's own schemas, an extension's own objects, the migration ledger (MIGRATION_LEDGER: the release tool's own bookkeeping), a partition
(its parent is what is declared), and a relation the catalogue marks evaluation_only or source.

The baseline list (governance/undeclared_tables_baseline.txt): the relations undeclared on the day this contract landed, each with its
owner, a role of governance/policies/roles.yaml. A listed relation that has since been declared, or no longer exists, fails until its line
is deleted, so the list shrinks as the work is done. A line that the list's first committed version did not hold fails too: the list never
grows (first_version reads that version from git). On the development copy, told by its own mark (COPY_SQL), which the warehouse never carries, a
baseline line of a withheld schema the copy lacks is not judged gone, and the verdict says how many were set aside (unheld).
"""
import contextlib
import functools
import hashlib
import importlib.util
import json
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
BASELINE = ROOT / "governance" / "undeclared_tables_baseline.txt"
PUB_GRANTS = ROOT / "db" / "pub" / "grants.yml"
ROLES = ROOT / "governance" / "policies" / "roles.yaml"
PROFILES = ROOT / "dbt" / "profiles.yml"
DBT_PROJECT = ROOT / "dbt" / "dbt_project.yml"


def target_schemas(path=PROFILES, project=DBT_PROJECT):
    """The schema of each target of dbt's profile (dbt/profiles.yml) that builds, sorted: where dbt builds its models, one schema per target. A target
    builds when dbt_project.yml's var target_schemas names it (dev, prod); the ci target runs `dbt test` alone (dbt/macros/guards.sql), so its schema
    holds nothing and a relation found there is undeclared."""
    profile = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))["pgdt"]
    building = yaml.safe_load(pathlib.Path(project).read_text(encoding="utf-8"))["vars"]["target_schemas"]
    return tuple(sorted({out["schema"] for name, out in profile["outputs"].items() if name in building}))


TARGET_SCHEMAS = target_schemas()

OUT_OF_SCOPE_SCHEMAS = {
    "validation": "the evaluation data: dbt holds no grant on the schema (dbt/grants.yml), so dbt cannot declare it",
    "information_schema": "the SQL standard's catalogue views: the server's own",
}
SYSTEM_PREFIX = "pg_"            # pg_catalog, pg_toast and a session's temporary schemas (pg_temp_N): the server's own
WHY_EXTENSION = "an extension's own object (PostGIS's spatial_ref_sys and its column views): the extension defines it, not this project"
# The migration ledger: written only by the release step (governance/host_tasks.py migrate), read by Flyway and db/flyway/migrate.py, and not a
# data product (#552). Flyway's history table, the frozen pre-Flyway ledger migrate_077 renamed, and the view over both. Exact names, never a pattern.
MIGRATION_LEDGER = frozenset({("metadata", "flyway_schema_history"), ("metadata", "schema_migrations_before_flyway"), ("metadata", "schema_migrations")})
WHY_LEDGER = "the migration ledger (Flyway's history, the pre-Flyway ledger and the view over both): the release tool's own bookkeeping, not data"
WHY_PARTITION = "a partition: its partitioned parent is the relation that is declared"
WHY_EVALUATION = ("marked evaluation_only or source in the catalogue (metadata.table_catalog, decision 0020): dbt holds no grant on it (dbt/grants.yml), "
                  "so dbt does not declare it")

# One row per relation of the warehouse database: schema, name, kind, whether it is a partition, whether an extension owns it, whether
# information_schema.tables lists it to the reading role, and whether the catalogue marks it evaluation_only or source. Partitions, extension objects
# and marked relations are read so they can be counted out by name. The
# schemas out of scope are left out in the query itself, so no name of a validation table leaves the database here. The list
# and the prefix are bound as values (CATALOGUE_PARAMS, through the runner's q(sql, params) and dt.db's binding), never formatted in (#345).
CATALOGUE_SQL = """
SELECT n.nspname, c.relname, c.relkind::text, c.relispartition,
       EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e'),
       EXISTS (SELECT 1 FROM information_schema.tables t WHERE t.table_schema = n.nspname AND t.table_name = c.relname),
       EXISTS (SELECT 1 FROM metadata.table_catalog k WHERE k.schema_name = n.nspname AND k.table_name = c.relname
                                                        AND k.usage IN ('evaluation_only', 'source'))
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
   AND n.nspname <> ALL(%s) AND left(n.nspname, %s) <> %s
 ORDER BY 1, 2""".strip()
CATALOGUE_PARAMS = (sorted(OUT_OF_SCOPE_SCHEMAS), len(SYSTEM_PREFIX), SYSTEM_PREFIX)

# `dbt parse` renders the profile and never connects, so the connection settings are placeholders (the same ones conf/deploy/build_bundle.py uses). It also
# renders the on-run-start guard (dbt/macros/guards.sql), whose checks of the host, the port and the target refuse anything but the warehouse of record even in a
# parse; its check of the server's identity runs only when dbt executes. So the placeholder host and port are the record's: the port read from dbt's own pin
# (pinned_port in dbt/dbt_project.yml), never typed here. The guard is unchanged, and a run, build or seed still meets every check.
PARSE_ENV = {"DBT_PROFILES_DIR": ".", "DBT_HOST": "127.0.0.1",
             "DBT_PORT": re.search(r"^\s+pinned_port:\s*(\d+)\s*$", (ROOT / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"), re.M).group(1),
             "DBT_ENV_SECRET_PASSWORD": "", "DBT_DBNAME": "parse_only"}
DBT_RESOURCES = ("model", "seed", "snapshot")          # what dbt builds; a test or an operation builds no relation


class ManifestError(RuntimeError):
    """dbt's manifest could not be made or read."""


def out_of_scope(schema, partition=False, extension=False, evaluation=False, name=None):
    """Why a relation of `schema` is outside the contract, or None when it is in scope. `evaluation`: the catalogue marks it evaluation_only or source.
    `name`: the relation, for the migration ledger (MIGRATION_LEDGER)."""
    if schema in OUT_OF_SCOPE_SCHEMAS:
        return OUT_OF_SCOPE_SCHEMAS[schema]
    if schema.startswith(SYSTEM_PREFIX):
        return "the server's own schema"
    if extension:
        return WHY_EXTENSION
    if (schema, name) in MIGRATION_LEDGER:
        return WHY_LEDGER
    if partition:
        return WHY_PARTITION
    if evaluation:
        return WHY_EVALUATION
    return None


def _flag(value):
    return value in (True, "t", "true", "True")


def lab_catalogue(rows):
    """(the in-scope relations as database.schema.table, {reason: count} of those left out, the in-scope relations information_schema hides).

    `rows` are CATALOGUE_SQL's: (schema, name, kind, partition, extension, listed, evaluation)."""
    found, left_out, hidden = set(), {}, set()
    for schema, name, _kind, partition, extension, listed, evaluation in rows:
        why = out_of_scope(schema, _flag(partition), _flag(extension), _flag(evaluation), name)
        if why:
            left_out[why] = left_out.get(why, 0) + 1
            continue
        rel = f"{LAB}.{schema}.{name}"
        found.add(rel)
        if not _flag(listed):
            hidden.add(rel)
    return found, left_out, hidden


def publish_catalogue(grants):
    """The publish schema's relations as database.schema.table, from db/pub/grants.yml (parsed). Empty `pub_tables` is a problem the caller sees."""
    return {f"{PUB}.{PUBLISH_SCHEMA}.{t}" for t in (grants or {}).get("pub_tables") or []}


def declared(manifest, schemas=None):
    """Every relation dbt declares, as database.schema.table: its sources, and the models, seeds and snapshots it builds (an ephemeral model
    builds none), each in the schema the parse named and in every target's schema (`schemas`, by default TARGET_SCHEMAS)."""
    schemas = TARGET_SCHEMAS if schemas is None else tuple(schemas)
    out = set()
    for s in (manifest.get("sources") or {}).values():
        pub = s.get("source_name") == PUB or (s.get("source_meta") or {}).get("served_from") == PUB
        out.add(f"{PUB if pub else LAB}.{s.get('schema')}.{s.get('identifier') or s.get('name')}")
    for n in (manifest.get("nodes") or {}).values():
        if n.get("resource_type") in DBT_RESOURCES and (n.get("config") or {}).get("materialized") != "ephemeral":
            for schema in {n.get("schema"), *schemas}:
                out.add(f"{LAB}.{schema}.{n.get('alias') or n.get('name')}")
    return out


_AS_OF = re.compile(r"^#\s*as of (\d{4}-\d{2}-\d{2})\b", re.M)


def read_baseline(text):
    """(the date the list was taken, {relation: owner}, problems) of the baseline list's text."""
    m = _AS_OF.search(text)
    entries, problems = {}, []
    if not m:
        problems.append("the baseline list carries no '# as of YYYY-MM-DD' line")
    for i, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 2 or parts[0].count(".") != 2:
            problems.append(f"line {i} is not 'database.schema.table owner': {line!r}")
            continue
        if parts[0] in entries:
            problems.append(f"line {i} lists {parts[0]} a second time")
        entries[parts[0]] = parts[1]
    return (m.group(1) if m else None), entries, problems


def first_version(path=BASELINE, root=ROOT):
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


# The development database on ESI (db/dev_database.py), which the gates workflow's database job reads, is the warehouse less the schemas it
# withholds (WITHHELD_SCHEMAS there: archive, exp_estimation). A baseline line in one of those cannot be judged "gone" there: on the
# copy it was withheld, not removed. The server says it is the copy by a positive mark, the database setting check.sql sets on every restored
# copy and nowhere else (COPY_SQL; dev_database.COPY_SETTING = COPY_VALUE). Only on a server that carries it are the lines of a withheld schema
# it does not have set aside (`unheld`) and named in the verdict; they are judged on the warehouse (verify.py's runs). A server without the mark
# is judged as before, line for line: a withheld schema dropped from the warehouse still fails as gone.
COPY_SQL = "SELECT current_setting(%s, true)"
PRESENT_SQL = "SELECT nspname FROM pg_namespace WHERE nspname = ANY(%s) ORDER BY 1"


@functools.lru_cache(maxsize=1)
def _dev_database():
    spec = importlib.util.spec_from_file_location("_dev_database_for_c43", ROOT / "db" / "dev_database.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def withheld_schemas():
    """db/dev_database.py's WITHHELD_SCHEMAS, read from that module, so the two cannot drift."""
    return tuple(sorted(_dev_database().WITHHELD_SCHEMAS))


def copy_setting():
    """(setting, value) of the copy's mark, from db/dev_database.py: COPY_SQL is run with the setting, and the server is the copy when it answers the value."""
    return _dev_database().COPY_SETTING, _dev_database().COPY_VALUE


def on_copy(rows, value):
    """True when COPY_SQL's rows say the server carries the copy's mark. On a server without it, current_setting(.., true) answers NULL, which
    psql prints as an empty line and the contracts' q() drops, so no row at all means "not the copy" (the warehouse of record, whose
    pgdt_verify crashed here with IndexError on 2026-12-11)."""
    return bool(rows) and bool(rows[0]) and rows[0][0] == value


def unheld(baseline, absent, on_copy):
    """The baseline lines set aside: on the copy alone (`on_copy`, its mark read), the lines of the warehouse database (not the publication
    database's) in a schema of `absent`, the withheld schemas it does not have; sorted. Off the copy, none."""
    if not on_copy:
        return []
    return sorted(r for r in baseline if r.split(".")[0] != PUB and r.split(".")[1] in set(absent))


def judge(catalogue, dbt_declared, baseline, first=None, owners=(), unjudged=()):
    """The verdict of the contract. `baseline` is {relation: owner} of the list as it is; `first` the same of its first committed version (None:
    not committed yet, so the list as it is counts as the first); `owners` the roles an owner may be; `unjudged` the lines `unheld` sets aside,
    which are not judged gone (every other rule still holds for them).

    Returns {problem kind: sorted relations}; an empty dict is a clean verdict."""
    undeclared = sorted(catalogue - dbt_declared - set(baseline))
    out = {
        "undeclared": undeclared,
        "declared now, delete the line": sorted(set(baseline) & dbt_declared),
        "gone from the catalogue, delete the line": sorted(set(baseline) - catalogue - dbt_declared - set(unjudged)),
        "the list grew": sorted(set(baseline) - set(baseline if first is None else first)),
        "owner is not a role": sorted(r for r, o in baseline.items() if owners and o not in owners),
    }
    return {k: v for k, v in out.items() if v}


def self_test():
    """(ok, lines): plants each fault the contract must see and requires each to fail, and a clean case to stay clean."""
    cat = {f"{LAB}.canonical.node", f"{LAB}.canonical.demand", f"{PUB}.pub.station"}
    dec = {f"{LAB}.canonical.node", f"{PUB}.pub.station"}
    base = {f"{LAB}.canonical.demand": "platform"}
    withheld = {r.replace(".canonical.", ".exp_estimation."): o for r, o in base.items()}     # the same database, a schema the copy withholds
    cases = [
        ("a clean catalogue", judge(cat, dec, base, base, ("platform",)), None),
        ("an undeclared table", judge(cat | {f"{LAB}.canonical.planted"}, dec, base, base, ("platform",)), "undeclared"),
        ("an undeclared publish table", judge(cat | {f"{PUB}.pub.planted"}, dec, base, base, ("platform",)), "undeclared"),
        ("a listed table that is now declared", judge(cat, dec | {f"{LAB}.canonical.demand"}, base, base, ("platform",)), "declared now, delete the line"),
        ("a listed table that is gone", judge(cat - {f"{LAB}.canonical.demand"}, dec, base, base, ("platform",)), "gone from the catalogue, delete the line"),
        ("a listed table gone from a schema the server has", judge(cat - set(base), dec, base, base, ("platform",),
                                                                   unheld(base, ("exp_estimation",), True)), "gone from the catalogue, delete the line"),
        ("a listed table of a withheld schema the copy lacks", judge(cat, dec, {**base, **withheld}, {**base, **withheld}, ("platform",),
                                                                     unheld(withheld, ("exp_estimation",), True)), None),
        ("the same schema gone from a server without the copy's mark", judge(cat, dec, {**base, **withheld}, {**base, **withheld}, ("platform",),
                                                                             unheld(withheld, ("exp_estimation",), False)),
         "gone from the catalogue, delete the line"),
        ("a list that grew", judge(cat | {f"{LAB}.canonical.planted"}, dec, {**base, f"{LAB}.canonical.planted": "platform"}, base, ("platform",)), "the list grew"),
        ("an owner that is not a role", judge(cat, dec, {f"{LAB}.canonical.demand": "somebody"}, {f"{LAB}.canonical.demand": "somebody"}, ("platform",)), "owner is not a role"),
    ]
    ok, lines = True, []
    for label, got, want in cases:
        bites = (not got) if want is None else (want in got)
        ok = ok and bites
        lines.append(f"  {'ok' if bites else 'FAILED'}: {label} -> {sorted(got) or 'clean'}")
    return ok, lines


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
    unpacks it again, so a parse or an `ls` that ran beside it, as two pytest workers of verify.py do, could find no dbt_utils and fail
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


def parse_manifest(root=ROOT, timeout=600):
    """dbt's manifest of this working tree: `dbt deps` (packages_installed), then `dbt parse --no-partial-parse` with dbt's own locked
    environment, into a fresh folder, so a manifest left in dbt/target by an earlier parse can never answer. Raises ManifestError."""
    with packages_installed(root, timeout) as exe, tempfile.TemporaryDirectory(prefix="pgdt_c43_") as tmp:
        p = subprocess.run([str(exe), "parse", "--no-partial-parse", "--target-path", tmp, "--log-path", tmp],
                           cwd=str(pathlib.Path(root) / "dbt"), env={**os.environ, **PARSE_ENV, "DBT_LOG_PATH": tmp}, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
        if p.returncode:
            raise ManifestError(f"dbt parse failed (exit {p.returncode}): {(p.stdout + p.stderr).strip()[-400:]}")
        try:
            return json.loads((pathlib.Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ManifestError(f"dbt parse wrote no readable manifest: {e}") from e


def roles(path=ROLES):
    return tuple(yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8")).get("owners") or ())
