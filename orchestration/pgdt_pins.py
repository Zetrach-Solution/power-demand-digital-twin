"""pgdt_pins: the pins every PGDT Airflow DAG shares, in a module that is not a DAG file (orchestration/, not dags/).

Two DAG files must not import each other: importing a DAG file runs its `with DAG(...)`, so one file's parse error
would break the other and Airflow could see one DAG from two files. The pins live here instead; pgdt_verify and
pgdt_heartbeat both import them, and nothing in this file imports Airflow. Moved unchanged from pgdt_verify.py.

A new task is `BashOperator(**task(...))`, at the end: the golden path of orchestration/README.md, "Adding a task".

Host paths come from the host settings of dt/paths.py (the environment, else the host env file of the Airflow host), loaded here by
its file: Airflow's own Python has no PGDT package, and that module uses the standard library only (Zetrach-Solution/power-grid-dt-history#1841).
"""
import datetime
import importlib.util
import os
import pathlib
import re
import subprocess


def _load(name, relative):
    """A standard-library module of the checkout this file is in, by its file, as a module."""
    spec = importlib.util.spec_from_file_location(name, pathlib.Path(__file__).resolve().parents[1] / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


paths = _load("pgdt_host_paths", "dt/paths.py")
retired_names = _load("pgdt_retired_names", "dt/db/retired_names.py")  # the warehouse database's name on the hosts until the cut-over

# The checkout whose scripts run: PGDT_REPO, or the checkout this file is in.
REPO = os.environ.get("PGDT_REPO") or str(pathlib.Path(__file__).resolve().parents[1])


# The Linux project environment in that checkout, and only that (decision 0009).
PYTHON = os.environ.get("PGDT_PYTHON") or f"{REPO}/.venv/bin/python"


def _interop(path):
    """Why `path` would run Windows code through WSL interop, or None: /mnt/ is a Windows
    drive, and a .exe is a Windows program. Tasks run in Ubuntu only (decision 0009 §1)."""
    p = str(path)
    if p.startswith("/mnt/"):
        return f"{p} is on a Windows drive (/mnt/)"
    if p.lower().endswith(".exe"):
        return f"{p} is a Windows program (.exe)"
    return None


# An override of PGDT_REPO or PGDT_PYTHON into Windows makes every task fail, saying why.
REFUSED = _interop(REPO) or _interop(PYTHON)

# The target is the warehouse, pgdt-db, through `docker exec`, and nothing else (dt/db gives it the name the host setting
# PGDT_DB_CONTAINER_NAME of the Airflow host gives it). DT_DSN and
# ALLOW_DB_WRITE are pinned empty, so neither can arrive from whoever started Airflow:
# a DSN would move the checks to another database (the frozen one included), and
# ALLOW_DB_WRITE=1 would unlock the scripts that write. Every script reads an empty
# value as unset (dt/db/client.py, the ALLOW_DB_WRITE != "1" gates). DT_DB_ROLE and PGDT_ENGINE_DSN_FILE are pinned empty for the
# same reason: a role and its DSN file would move a task to another login (dt/db/client.py, DSN_FILE_ROLES). The two tasks that run as
# the engine's login, pgdt_pipeline's estimate and estimate_run's plan, set both on their own command line (AS_ENGINE, below).
#
# WSLENV lists every pinned variable, in case anything a task starts is a Windows program. Such a
# program takes a listed variable from Linux, and an empty one arrives unset; an unlisted
# one it takes from the Windows side, the environment of whoever ran wsl.exe (seen on
# 2026-09-13: an unlisted DT_DSN arrived as the caller's DSN).
#
# BASH_ENV is pinned empty too: bash runs the file it names before every task command,
# where it could export DT_DSN or ALLOW_DB_WRITE again.
PINNED = ("DT_DB_CONTAINER", "DT_DSN", "ALLOW_DB_WRITE", "PYTHONUTF8", "DT_DB_ROLE", "PGDT_ENGINE_DSN_FILE")

# The state directory the superuser opt-in log is written under (Zetrach-Solution/power-grid-dt-history#183): the project's state folder as this host sees it,
# the host setting PGDT_DAG_STATE_DIR. Pinned, not taken from the caller's PGDT_STATE_DIR, so the log cannot be redirected;
# see pgdt_verify's docstring for why it is not the clone's own. Unset, every task refuses, saying so.
STATE_DIR = paths.setting("PGDT_DAG_STATE_DIR", required=False) or ""
if not STATE_DIR and not REFUSED:
    REFUSED = ("the host setting PGDT_DAG_STATE_DIR (the state folder as this host sees it) is not set, "
               "in the environment or in the host env file (conf/deploy/host.env.template)")
ENV = {"DT_DB_CONTAINER": "pgdt-db", "DT_DSN": "", "ALLOW_DB_WRITE": "", "PYTHONUTF8": "1",
       "DT_DB_ROLE": "", "PGDT_ENGINE_DSN_FILE": "", "DT_DB_SUPERUSER": "", "PGDT_STATE_DIR": STATE_DIR,
       "BASH_ENV": "", "WSLENV": ":".join(PINNED),
       # dlt (the dt/ingest loaders) serializes with simplejson, never orjson: orjson has open advisories with no patched release
       # (GHSA-x24x-6cph-g679, GHSA-8w9h-qcf8-jg86, GHSA-gxwc-9pfr-x84p, GHSA-xx49-6mph-j9xm). dlt reads it when it is imported, so it is
       # set here, in the task environment, never inside a loader. Remove it when orjson publishes a fixed release and requirements_lock.txt takes it.
       "DLT_USE_JSON": "simplejson"}

# The read layer's docker exec login, a member of pgdt_read (db/migrate_202612181620_ops_read_role.sql); a read-only task sets it on its command line.
READ_ROLE = "pgdt_ops_ro"

# The engine's login (db/migrate_080): pgdt_engine, over the DSN in a file by path, the host setting PGDT_ENGINE_DSN_FILE (dt/db/client.py,
# DSN_FILE_ROLES). Read when a DAG file is parsed; the file itself is read by dt/db in the task's own process. A task that runs as it puts
# AS_ENGINE before its command, and runs NO_ENGINE_DSN instead when the setting is unset.
ENGINE_DSN_FILE = paths.setting("PGDT_ENGINE_DSN_FILE", required=False) or ""
AS_ENGINE = f'DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="{ENGINE_DSN_FILE}"'
NO_ENGINE_DSN = (
    "echo \"refusing to run: the host setting PGDT_ENGINE_DSN_FILE (the file that holds pgdt_engine's DSN) is not set, in the environment "
    'or in the host env file (conf/deploy/host.env.template)" >&2; exit 1'
)


def read_secret_file(var, path, what):
    """The shell fragment that sets and exports `var` from the first line of the file at `path`, at run time, inside the task's own shell.

    The value goes into one variable of that shell and, exported, into the environment of what the task starts next. It is never an argument
    of any command, and the shell never traces (set +x), so only the path is in the logged command. A UTF-8 BOM and CR/LF are stripped. A
    missing, unreadable or empty file stops the task (exit 1) before anything else starts, naming `what` the file holds, never its value.
    A DAG that uses it pins `var` empty in its task environment and lists it in WSLENV, so an inherited value cannot be used."""
    if not var.isidentifier():
        raise ValueError(f"{var!r} is not a shell variable name")
    return (
        f'set +x; PWF="{path}"; '
        f'if [ ! -r "$PWF" ]; then echo "{what} file is missing or unreadable; refusing to run" >&2; exit 1; fi; '
        f'{var}="$(head -n 1 "$PWF" | sed \'1s/^\\xef\\xbb\\xbf//\' | tr -d \'\\r\\n\')"; '    # one line; a UTF-8 BOM and CR/LF stripped
        f'if [ -z "${var}" ]; then echo "{what} file is empty; refusing to run" >&2; exit 1; fi; '
        f'export {var}'
    )


# The landing folder of check results: pgdt_check_results' freshness and pgdt_pipeline's hand-back leave their rows there as files, and the production
# account pgdt-prd, which owns the publication database, loads them (its unit pgdt-prd-check-results; RUNBOOK, "Production on ESI", "Check results").
# No task of this account writes that database. The host setting is read when the DAG file is parsed; its age-based retention is install_user_env.sh's.
LANDING_SETTING = "PGDT_CHECK_LANDING_DIR"
LANDING_DIR = paths.setting(LANDING_SETTING, required=False) or ""


def landing_names(prefix):
    """The shell commands that set `landed`, the file a task leaves in the landing folder (<prefix>_<UTC stamp>_<run id>.jsonl), and `landing`, a
    temporary name in the same folder that the intake never reads (a dot file, not *.jsonl): a task writes `landing`, then renames it to `landed`, so
    the intake never reads half a file. Their exit status is 1, saying why, when the host setting is unset or names no writable folder."""
    return (
        f'land_dir="{LANDING_DIR}"; '
        'if [ -z "$land_dir" ] || [ ! -d "$land_dir" ] || [ ! -w "$land_dir" ]; then '
        f'echo "refusing to run: the landing folder of check results, the host setting {LANDING_SETTING}, is not set or not a writable folder '
        '(conf/deploy/host.env.template)" >&2; false; else '
        'land_run="{{ run_id }}"; '                                         # Airflow renders the run's id; anything but [A-Za-z0-9_.-] becomes _
        f'landed="$land_dir/{prefix}_$(date -u +%Y%m%dT%H%M%SZ)_${{land_run//[^A-Za-z0-9_.-]/_}}.jsonl"; '
        'landing="$land_dir/.${landed##*/}.tmp"; fi'
    )


# Who answers for a task: the platform engineer owns orchestration/ (decision 0007, point 5). Every DAG sets it in default_args.
OWNER = "platform"

# The run's ids, for a task that opens an MLflow run (dt/registry/tracking.py tags it with them): pgdt_pipeline's estimate and estimate_run's
# plan. Airflow renders them into that task's environment alone, never into a command. The OpenLineage run id is the provider's macro, empty
# where the provider's plugin is not loaded (PGDT_LINEAGE=off).
LINEAGE_RUN_ID = (
    "{{ macros.OpenLineageProviderPlugin.lineage_run_id(task_instance) "
    "if macros is defined and macros.OpenLineageProviderPlugin is defined else '' }}"
)
ENGINE_RUN_ENV = {"PGDT_DAG_RUN_ID": "{{ run_id }}", "PGDT_LINEAGE_RUN_ID": LINEAGE_RUN_ID}
# dbt-ol's parent (this task run) and root parent (the DAG run), each "namespace/job/run_id" from the provider's macros and guarded the same way. dbt-ol
# 1.52.0 reads the parent only when OPENLINEAGE_PARENT_ID is set and not empty (openlineage/dbt/__init__.py:274-280): empty, its jobs have no parent.
DBT_LINEAGE_ENV = {
    f"OPENLINEAGE_{name.upper()}": "{{ macros.OpenLineageProviderPlugin.lineage_" + name + "(task_instance) "
    "if macros is defined and macros.OpenLineageProviderPlugin is defined else '' }}"
    for name in ("parent_id", "root_parent_id")
}


# ---- lineage: the OpenLineage provider (orchestration/lineage/openlineage.yml; RUNBOOK, "Lineage on ESI (Marquez)") ---------------------------------------
# The product repository on GitHub (owner/name as governance/as_app.py names it): the code version facet's repository.
REPOSITORY = "https://github.com/Zetrach-Solution/power-demand-digital-twin"
CODE_VERSION_FACET = "pgdt_code_version"


def enable(dag):
    """Turn lineage on for this DAG. The provider is set to selective_enable (airflow_env.sh), so a DAG that does not call this emits nothing.
    Returns the DAG; a no-op where the provider is not installed."""
    try:
        from airflow.providers.openlineage.utils.selective_enable import enable_lineage
    except Exception:
        return dag
    enable_lineage(dag)
    return dag


def commit(repo=None):
    """The clone's commit, `git -C <repo> rev-parse HEAD` (40 hex), or None when git cannot say."""
    try:
        out = subprocess.run(["git", "-C", repo or REPO, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    sha = out.stdout.strip()
    return sha if out.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def code_version_facet(task_instance=None, ti_state=None):
    """The provider's custom run facet (AIRFLOW__OPENLINEAGE__CUSTOM_RUN_FACETS, airflow_env.sh): {CODE_VERSION_FACET: the clone's commit and the
    repository} on every task run's events, so a run in Marquez names the code that ran; a dbt run started by the task inherits it through its parent.
    None where the OpenLineage client is not installed or git cannot name the commit: the event goes without it."""
    sha = commit()
    if sha is None:
        return None
    try:
        import attr
        from openlineage.client.facet_v2 import RunFacet
    except Exception:
        return None

    @attr.define
    class CodeVersionRunFacet(RunFacet):
        commit: str
        repository: str

    return {CODE_VERSION_FACET: CodeVersionRunFacet(commit=sha, repository=REPOSITORY)}


def in_repo(body):
    """The body from the checkout's root, after the checks every DAG here makes; or the refusal, saying why. Moved unchanged from pgdt_pipeline.py."""
    if REFUSED:
        return (
            f'echo "refusing to run: {REFUSED}. Tasks run in the Linux clone and its '
            f'.venv, never through interop (decision 0009)" >&2; exit 1'
        )
    return (
        f'cd "{REPO}" || exit 1; '
        f'if [ ! -x "{PYTHON}" ]; then '
        f'echo "no Linux project environment at {PYTHON}: run orchestration/wsl/install_linux_env.sh" >&2; exit 1; fi; '
        'echo "running $(git rev-parse --abbrev-ref HEAD) at $(git rev-parse --short HEAD)"; '
        f"{body}"
    )


RUNNABLE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?::[A-Za-z_]\w*)?")


def call(run, args=""):
    """The command that runs `run` of the checkout with `args`, in the Linux project environment.

    `run` names a callable, "pkg.mod:name", imported and called with `args` in sys.argv[1:] and its return value as the exit code, so new
    work needs no `__main__` guard (the entry-point hook of .pre-commit-config.yaml); or a module that is already an entry point,
    "pkg.mod", run as `python -m pkg.mod args`. A path to a script is refused."""
    if not RUNNABLE.fullmatch(run) or run.partition(":")[0].endswith(".py"):
        raise ValueError(f"{run!r}: a task runs a callable ('pkg.mod:name') or a module ('pkg.mod') of the checkout, never a script path")
    module, _, name = run.partition(":")
    how = f"-c 'import sys; from {module} import {name}; sys.exit({name}())'" if name else f"-m {module}"
    return f'"{PYTHON}" {how} {args}'.rstrip()


def task(task_id, run, minutes, *, args="", env=None, skip=None):
    """The keyword arguments of one task of the checkout's code, for `BashOperator(**task(...))`.

    `run` and `args` are call()'s. The command runs in_repo; the environment is ENV, or a DAG's own ENV built on it; the task is judged by
    its exit code alone (`skip`, when given, is the one code read as skipped) and stopped after `minutes`. orchestration/README.md,
    "Adding a task", has the example."""
    command = call(run, args)
    if not minutes > 0:
        raise ValueError(f"{task_id}: a task needs a time limit, in minutes")
    return {
        "task_id": task_id,
        "bash_command": in_repo(command),
        "env": ENV if env is None else env,
        "append_env": True,  # keep PATH and HOME; ENV's values win over the caller's
        "skip_on_exit_code": skip,  # None: every non-zero exit fails; 99 must not read as "skipped"
        "execution_timeout": datetime.timedelta(minutes=minutes),
    }


# ---- dbt: the one way a DAG runs it (IWA-123) ---------------------------------------------------------------------------------------------------------
# dbt is not in requirements_lock.txt (dbt-adapters needs protobuf<7, the engine's lock has protobuf 7): it has its own uv project in the checkout's dbt/,
# built with `cd dbt && uv sync --frozen`, and a task calls that venv's dbt, never the engine's Python. Three DAGs run it, through dbt_task alone: pgdt_dbt
# builds the prod target, and pgdt_verify runs the contracts' tests on it, read only, both as the prod target's dbt_runner (dbt/profiles.yml); scenario_run
# builds the lake target, as pub_scenario_runner.

# The one Airflow pool every writer of the warehouse runs in, one slot (orchestration/pgdt_loaders.py, "The database lock and the pool"). Every dbt task runs
# in it too: two dbt runs at once can exceed dbt_runner's connection limit (2) and share the project's target folder.
POOL = "pgdt_warehouse_write"

DBT_DIR = f"{REPO}/dbt"
DBT = os.environ.get("PGDT_DBT") or f"{DBT_DIR}/.venv/bin/dbt"
DBT_BIN = DBT.rpartition("/")[0]
DBT_OL = f"{DBT_BIN}/dbt-ol"  # openlineage-dbt's wrapper, beside DBT; it spawns the bare name `dbt` from PATH (openlineage/dbt/__init__.py:345)
DBT_REFUSED = _interop(REPO) or _interop(DBT) or _interop(PYTHON)  # PYTHON: the lock check, and an engine task of a dbt DAG
DBT_PASSWORD_FILE = paths.setting("PGDT_DBT_PASSWORD_FILE", required=False) or ""
DBT_UNSET = [name for name, value in (("PGDT_DAG_STATE_DIR", STATE_DIR), ("PGDT_DBT_PASSWORD_FILE", DBT_PASSWORD_FILE)) if not value]
DBT_TARGET = "prod"  # dbt/profiles.yml: schema dbt_prod; dbt/macros/guards.sql admits it in pgdt_dbt, and in pgdt_verify for `dbt test` on a read-only session

# PGOPTIONS is pinned empty, so a caller's server options never reach dbt; the read-only task sets READ_ONLY there. libpq sends it with the login, and the
# server makes every transaction of the session read only: a write, a stored failure among them, fails at the server.
READ_ONLY = "-c default_transaction_read_only=on"
DBT_PINNED = tuple(dict.fromkeys(("DT_DSN", "ALLOW_DB_WRITE", "DBT_PROFILES_DIR", "DBT_ENV_SECRET_PASSWORD", "DBT_ENV_SECRET_PUB_DSN_RUNNER", "PGOPTIONS")
                                 + PINNED))
# DT_DB_CONTAINER and DT_DB_SUPERUSER are the pins of the dt/db route above: an engine task of a dbt DAG reads pgdt-db through it as the default read-only
# role. dbt does not read them. The connection is DBT_PORT and DBT_DBNAME, each overridable from the scheduler's environment; DBT_HOST defaults to 127.0.0.1.
DBT_ENV = {
    "DT_DSN": "",
    "ALLOW_DB_WRITE": "",
    "PYTHONUTF8": "1",
    "DBT_PROFILES_DIR": DBT_DIR,
    "DT_DB_CONTAINER": ENV["DT_DB_CONTAINER"],
    "DT_DB_SUPERUSER": "",
    "BASH_ENV": "",
    "WSLENV": ":".join(DBT_PINNED),
    "DBT_PORT": os.environ.get("DBT_PORT") or "15432",
    "DBT_DBNAME": os.environ.get("DBT_DBNAME") or retired_names.live("pgdt_db"),
    "DBT_ENV_SECRET_PASSWORD": "",  # pinned empty: only the password file can supply it, never the scheduler's environment
    "DBT_ENV_SECRET_PUB_DSN_RUNNER": "",  # the lake target's DSN, pinned empty the same way: only its file supplies it
    "PGOPTIONS": "",
    "PGDT_STATE_DIR": STATE_DIR,
}
DBT_READ_PASSWORD = read_secret_file("DBT_ENV_SECRET_PASSWORD", DBT_PASSWORD_FILE, "the dbt_runner password")
# The lake target (dbt/profiles.yml, #1400): dbt-duckdb, which never touches the warehouse. Its one secret is pub_scenario_runner's DSN, from the file the
# host setting PGDT_PUB_DSN_RUNNER_FILE names, never the dbt_runner password; it checks no warehouse lock.
LAKE_TARGET = "lake"
PUB_DSN_RUNNER_FILE = paths.setting("PGDT_PUB_DSN_RUNNER_FILE", required=False) or ""
# The estimate target (dbt/profiles.yml, #1389): dbt-duckdb on a file of the state folder, which checks one estimate run's output. It touches neither
# the warehouse nor pgdt_pub, so it reads no secret (None below) and checks no lock; it needs the state folder alone.
DBT_ESTIMATE_TARGET = "estimate"
# The verify_read target (dbt/profiles.yml, #1482): the tests that read labelled data, nightly, as the nightly test identity pgdt_verify_ro. Its password
# file is the one the release step makes (dt/db/logins.py, the host setting PGDT_VERIFY_RO_PASSWORD_FILE or that module's default), read through
# read_secret_file into the variable dbt reads; never dbt_runner's. It runs read only, and only read only.
VERIFY_READ_TARGET = "verify_read"
VERIFY_RO_PASSWORD_FILE = str(_load("pgdt_logins", "dt/db/logins.py").password_file(
    "pgdt_verify_ro", lambda name: paths.setting(name, required=False)))
DBT_SECRETS = {  # target: (the host setting naming its secret's file, that file, the fragment that reads it), or None for a target with no secret
    DBT_TARGET: ("PGDT_DBT_PASSWORD_FILE", DBT_PASSWORD_FILE, DBT_READ_PASSWORD),
    VERIFY_READ_TARGET: ("PGDT_VERIFY_RO_PASSWORD_FILE", VERIFY_RO_PASSWORD_FILE,
                         read_secret_file("DBT_ENV_SECRET_PASSWORD", VERIFY_RO_PASSWORD_FILE, "the pgdt_verify_ro password")),
    LAKE_TARGET: ("PGDT_PUB_DSN_RUNNER_FILE", PUB_DSN_RUNNER_FILE,
                  read_secret_file("DBT_ENV_SECRET_PUB_DSN_RUNNER", PUB_DSN_RUNNER_FILE, "the pub_scenario_runner DSN")),
    DBT_ESTIMATE_TARGET: None,
}
# A run that writes takes no part while the development database's lock is held: the merge gate, a loader or a migration is using it. dt.db.lock --status
# exits 0 only for FREE (1 held, 2 stale, 3 unusable). Read-only work neither takes nor checks it (dt/db/lock.py).
DBT_CHECK_LOCK = (
    f'cd "{REPO}" && PGDT_STATE_DIR="{STATE_DIR}" "{PYTHON}" -m dt.db.lock --status >&2 || '
    '{ echo "the development database lock is not FREE; refusing to run dbt" >&2; exit 1; }; '
    f'cd "{DBT_DIR}"'
)
# A run's kind, from the run id Airflow gives every task: manual=1 for `manual__...` only; anything else, an empty value included, is a run a load started.
RUN_KIND = 'case "${AIRFLOW_CTX_DAG_RUN_ID:-}" in manual__*) manual=1 ;; *) manual=0 ;; esac'


def dbt_task(task_id, args, minutes, *, scheduled=None, read_only=False, target=DBT_TARGET, then=None, lineage=False):
    """The keyword arguments of one dbt task, for `BashOperator(**dbt_task(...))`: `dbt deps`, then `dbt <args> --target <target>` from the dbt project's
    folder, judged by its exit code, in POOL. `scheduled`, when given, is the command a run that is not manual runs instead. `read_only` is for a command
    that writes nothing: its session is read only (READ_ONLY) and it does not check the lock; otherwise the lock must be FREE. `target` is a key of
    DBT_SECRETS: prod, which reads the dbt_runner password; lake (LAKE_TARGET), which reads pub_scenario_runner's DSN instead and checks no warehouse
    lock, as it never touches the warehouse, and is neither read only nor scheduled; estimate (DBT_ESTIMATE_TARGET), a DuckDB file of the state
    folder, which reads no secret and checks no lock; or verify_read (VERIFY_READ_TARGET), read only alone, which reads pgdt_verify_ro's password. Every
    target needs the state folder (PGDT_DAG_STATE_DIR); prod, lake and verify_read need their secret's file too.
    `then`, when given, is a command of the checkout (call()) that judges dbt's results instead of dbt's exit: it runs from the checkout's root, in the
    same shell and environment, after dbt exits 0 or 1 (a result dbt reports), and its exit is the task's; dbt's own failure (exit 2 or more) is 1.
    `lineage`, for the prod target alone, runs the command (not `dbt deps`) through DBT_OL with DBT_BIN first on PATH, so the dbt it spawns is the locked
    one, and adds DBT_LINEAGE_ENV: each model becomes an OpenLineage job whose parent is this task run. dbt-ol returns dbt's own exit code."""
    if target not in DBT_SECRETS or (target == LAKE_TARGET and (read_only or scheduled is not None)):
        raise ValueError(f"{task_id}: a DAG runs dbt on the target prod, lake, estimate or verify_read, and lake neither read only nor scheduled, "
                         f"not {target!r} as asked")
    if target == VERIFY_READ_TARGET and not read_only:
        raise ValueError(f"{task_id}: the verify_read target runs read only (read_only=True) alone")
    if lineage and target != DBT_TARGET:
        raise ValueError(f"{task_id}: dbt-ol runs on the prod target alone, not {target!r}")
    exe = f'PATH="{DBT_BIN}:$PATH" "{DBT_OL}"' if lineage else f'"{DBT}"'
    secret = DBT_SECRETS[target]  # (the host setting naming its secret's file, that file, the fragment that reads it), or None: no secret
    unset = [name for name, value in (("PGDT_DAG_STATE_DIR", STATE_DIR), *([secret[:2]] if secret else [])) if not value]
    if DBT_REFUSED:
        command = f'echo "refusing to run: {DBT_REFUSED}. dbt runs in its own Linux venv, never through interop (decision 0009)" >&2; exit 1'
    elif unset:
        command = (f'echo "refusing to run: the host setting {" and ".join(unset)} is not set, in the environment or in the '
                   f'host env file (conf/deploy/host.env.template)" >&2; exit 1')
    else:
        run = (f'{exe} {args} --target {target}' if scheduled is None else
               f'{{ {RUN_KIND}; }} && if [ "$manual" = 1 ]; then set -- {args}; else set -- {scheduled}; fi && {exe} "$@" --target {target}')
        if then:
            run = (f'{{ {run}; rc=$?; if [ "$rc" -ge 2 ]; then echo "dbt itself failed (exit $rc)" >&2; exit 1; fi; '
                   f'cd "{REPO}" && {then}; }}')
        command = (
            f'cd "{DBT_DIR}" && '
            f'if [ ! -x "{DBT}" ]; then echo "no dbt environment at {DBT}: run  cd dbt && uv sync --frozen" >&2; exit 1; fi && '
            + (f'if [ ! -x "{DBT_OL}" ]; then echo "no dbt-ol at {DBT_OL}: run  cd dbt && uv sync --frozen" >&2; exit 1; fi && ' if lineage else "")
            + ("" if read_only or target != DBT_TARGET else f"{DBT_CHECK_LOCK} && ")
            + (f"{secret[2]} && " if secret else "")
            + f'"{DBT}" deps && '
            + run
        )
    if not minutes > 0:
        raise ValueError(f"{task_id}: a task needs a time limit, in minutes")
    return {
        "task_id": task_id,
        "bash_command": command,
        "env": {**DBT_ENV, **({"PGOPTIONS": READ_ONLY} if read_only else {}), **(DBT_LINEAGE_ENV if lineage else {})},
        "append_env": True,
        "skip_on_exit_code": None,
        "execution_timeout": datetime.timedelta(minutes=minutes),
        "pool": POOL,  # one at a time with the loaders and with every other dbt task
    }
