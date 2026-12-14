#!/usr/bin/env python3
"""The host's scheduled tasks as code (architecture review of 2026-11-26, section D item 4): conf/deploy/host_tasks.yaml, the live host compared with it, and the
PowerShell that would register a task as declared. The shape is governance/runner_labels.py's: a declared file, a read-only `compare`, and the Lead applies.

    schtasks /query /xml ONE | python -I governance/host_tasks.py compare        # the live tasks against the declared file; read-only, no elevation
    python -I governance/host_tasks.py compare --file tasks.xml                   # the same, from a saved `schtasks /query /xml ONE` (or one task's export)
    python -I governance/host_tasks.py render PGDT_Retention                      # prints the Register-ScheduledTask commands for one task
    python -I governance/host_tasks.py render --all                               # ... or for every declared task
    python -I governance/host_tasks.py render pgdt-pub-backup-wsl.service         # prints one WSL unit's text as it is to be installed
    python -I governance/host_tasks.py render --units                             # prints the bash that installs every WSL unit (run in WSL)
    python -I governance/host_tasks.py render --system-units                      # ... the same units, and the services, as the service account's system units
    python -I governance/host_tasks.py checkout --to <commit>                     # moves the jobs checkout to a merged commit, with its venv and a smoke import
    python -I governance/host_tasks.py checkout --back                            # undoes the last recorded move (jobs and ops checkouts)
    python -I governance/host_tasks.py checkout --show                            # where the jobs checkout is, and the recorded moves (read-only)
    python -I governance/host_tasks.py checkout --target ops --to <commit>        # the same for the ops checkout, a clone of pgdt-ops (--back, --show too)
    python -I governance/host_tasks.py checkout --target clone --role user|svc|prd --to <tag>   # ~/pgdt/repo of an ESI account, at a release tag (Linux only; --show too)
    python -I governance/host_tasks.py migrate                                    # the release's Flyway step on each database this account owns

No mode registers, changes or runs a task or a unit: `compare` reads XML and files, `render` prints text, `checkout` moves one folder, `migrate`
applies merged migrations. The Lead reads the comparison and runs what `render` printed.

compare     Reads the output of `schtasks /query /xml ONE` (the root `Tasks`, one `Task` per task) or of `schtasks /query /xml /tn NAME` and
            `Export-ScheduledTask` (the root `Task`), as UTF-16 with a byte order mark, UTF-8, or the console's code page; only the XML structure is
            read, so a description in another code page does no harm. The tasks it holds to the file are the live tasks whose name begins with one
            of the file's `scope` prefixes. For each task it compares: enabled or not, the triggers, the account, the logon type, the run level, the
            execution time limit, and each action's command, arguments and working directory. It prints one line per task (`same`, `differs`,
            `declared only`, `live only`, or `not declared` for a task the file records as not PGDT's) and exits 1 on any difference, 2 when there
            is no task list on its input or a placeholder of the file has no value here.
            Paths and commands are compared without regard to case (Windows paths are case-insensitive). A trigger is compared as a short phrase
            (`daily 02:45`, `every PT5M`, `at logon, delay PT1M`): the date a trigger was first registered and a repetition's
            StopAtDurationEnd are left out, and a logon trigger is `at logon` when it names a user and `at logon of any user` when it does not.
            An account is SYSTEM, LOCAL SERVICE or NETWORK SERVICE by its well-known identifier; any other account is a role of the file's
            `accounts` (the repository holds no account identifier), and compare checks that every task of one role runs as one live account and
            that two roles are two accounts.
            When the file declares WSL units (wsl_timers: units), it then compares each with the file installed in the WSL account's
            ~/.config/systemd/user, read through that account's home as Windows reads it (the host setting PGDT_WSL_HOME; off Windows, the home
            folder): the text, with its placeholders resolved from that account's settings, must be the same byte for byte, and a timer must be
            linked in timers.target.wants exactly when it is declared enabled. A pgdt- unit installed but not declared is `live only`. It reads
            files only and never calls wsl; a home it cannot read, or a unit placeholder with no value, exits 2.
            When a task declares installed_files (a script it runs from outside every checkout, such as PGDT_SealBackups's two guardrail
            scripts under Program Files), it compares each installed file with its repository copy, the source of truth: the bytes must be
            the same, carriage returns and a byte order mark included. A file that is not there is `declared only`; one that is there but
            cannot be read, or a placeholder of its path with no value, exits 2.
render      Prints, for one declared task or all of them, the PowerShell that saves the live task's XML and then registers the task as declared
            (`Register-ScheduledTask ... -Force`). Placeholders become PowerShell expressions resolved when the Lead runs it, in the main checkout:
            a host setting through dt/paths.py, a Windows variable or PGDT_STATE_DIR through $env:. It never runs PowerShell itself. The
            settings compare does not read are fixed: a new run is ignored while one runs, a missed run starts when the host is next
            available, and the battery is ignored. A task that names the jobs checkout is not registered while that checkout has no venv,
            and one that names the ops checkout is not registered while there is no clone there.
            For a WSL unit's file name it prints that unit's text, its placeholders resolved, ready to be written to the unit's file; with
            --units, the bash that saves each installed unit beside it and writes the declared text, then reloads the account's systemd. It
            enables, disables, starts and stops nothing.
            With --system-units, the bash (for sudo, in Ubuntu) that installs the system form of the same units in
            /etc/systemd/system, for the runtime's own account pgdt (migration step A4): `%h/pgdt`, the runtime's folder (~/pgdt of
            the personal account in the user form), becomes that account's home /var/lib/pgdt; each .service gains User=pgdt, Group=pgdt,
            UMask=0027 (its files readable by the group pgdt, which the personal account joins, and by no one else) and After=docker.service,
            and one that sets a backup folder of SYSTEM_MOUNTS in an Environment= line gains RequiresMountsFor= that folder: in the system
            form the folder is a mount (install_dev_prereqs_root.sh --service-account), which systemd then makes before each run, after a
            restart of the distribution too, and a run whose folder cannot be mounted fails rather than write into the disk image;
            a .timer is unchanged. Each installed unit is saved first as <unit>.before_<stamp>, systemd reloads, and the script prints its own
            rollback. It enables, starts and stops nothing. Its placeholders come from the service account's host env file
            (/var/lib/pgdt/.config/pgdt/host.env, readable by the group pgdt) or --set, never from the account that runs render.
            For a unit's file name of user_host_timers, user_host_services, svc_host_timers, svc_host_services, prd_host_timers or
            prd_host_services (the user-space host: a Linux account with no sudo, RUNBOOK "A user-space host (no sudo)"; the svc_ sections are
            the units of the service account pgdt-svc there, to-do E13, the prd_ ones those of the production account pgdt-prd) it prints
            that unit's text as declared; such a unit holds no placeholder.
            orchestration/host/install_user_env.sh reads it so and installs the units of its role (HOST_ROLES), and enables each timer
            declared enabled; a long-running service is enabled by hand (RUNBOOK names the step); compare does not read that host.
checkout    Moves the jobs checkout (the host setting PGDT_JOBS_CHECKOUT), the code every task of the file runs, apart from the main checkout,
            which the Lead moves after each merge and api_lan serves from; the pattern of the release checkouts of decision 0051, slice 1.
            It is a worktree of the repository this script runs from (the main checkout), detached and locked against `git worktree prune`.
            `--to <commit>` refuses, before it changes anything, a commit this repository does not know, one not on origin/main (fetch
            first: only merged code runs on a schedule), a jobs checkout with any change or untracked file, one that is another
            repository's, and a run from the jobs checkout itself. Then: the worktree is added or checked out at the commit; its .venv is
            made from requirements_lock.txt with the package editable (the commands of CLAUDE.md); and a smoke import loads, in that venv,
            every script an enabled declared task runs from the jobs checkout, and checks that `dt` is the checkout's own. A
            failure after the checkout puts the previous commit back with its venv. Each run appends one JSON line to
            $PGDT_STATE_DIR/operator/jobs_checkout.jsonl: the time (UTC), the commit it was at, the commit it moved to, and the outcome.
            `--back` moves to the commit the newest successful move came from. It runs no job and touches no task: a task picks the new code
            up at its next run. Python's bytecode caches (__pycache__) are not a change: a job writes them, and they are derived.
            `--target ops` moves the ops checkout (the host setting PGDT_OPS_CHECKOUT) the same way: the code of the private repository pgdt-ops
            that a task runs (PGDT_Retention runs orchestration/retention.py). It is a git clone of pgdt-ops, not a worktree, made once through
            governance/as_app.py (RUNBOOK, "The ops checkout"); this script never clones or fetches it, so it never holds a credential. `--to`
            refuses, before it changes anything, a missing folder, a folder that is not a clone of pgdt-ops, a commit the clone does not know
            or that is not on the clone's origin/main (fetch first, through as_app.py), a clone with any change or untracked file, and a jobs
            checkout with no venv. The ops checkout has no venv of its own: pgdt-ops keeps no lock, so its scripts run in the jobs checkout's
            venv, built from this repository's requirements_lock.txt (one dependency truth), and the smoke import loads OPS_WRAPPED_SCRIPTS in
            that venv. A failed smoke import puts the previous commit back. The moves are recorded in $PGDT_STATE_DIR/operator/ops_checkout.jsonl,
            beside the jobs checkout's record and in its form, so `--back` and `--show` read one checkout's moves only.
            `--target clone --role user|svc|prd` moves ~/pgdt/repo of an ESI account (Linux only; refused on Windows) to a release tag. `--to`
            refuses, before it changes anything, an origin that is not GitHub's Zetrach-Solution/power-grid-digital-twin (HTTPS or SSH), a name
            that is not a conf/deploy/promote.py TAG, a tag the clone does not know or whose commit is not on origin/main, and a clone with any
            change or untracked file. Then `git checkout --detach <tag>`, orchestration/wsl/install_linux_env.sh --env, the private data root
            from the private store (data_manifest.py --restore-private: a missing or unequal file fails the move, before Flyway), and an import
            of every script the role's units run (user_host_units, unit_scripts); any failure puts the previous commit back and exits 1. One JSON line per run goes to ~/pgdt/logs/clone_checkout.jsonl (time, role, from,
            to, tag, outcome); `--show` reads it. orchestration/wsl/sync_clone.sh reads it too: a clone detached at the commit of the newest
            successful line is pinned and that script moves nothing. No `--back`: a rollback is promote.yml `rollback`'s deploy job (decision 0073).
migrate     The release's migration step (decision 0064), run by pgdt-svc after `checkout --target clone` and install_user_env.sh. For each target the
            host declares (MIGRATE_TARGETS, in order: the warehouse always, over the DSN file the host setting PGDT_MIGRATOR_DSN_FILE names;
            pgdt_pub when the host setting PGDT_PUB_MIGRATOR_DSN_FILE is set), db/flyway/migrate.py --target <target> --release runs `validate`
            (pending migrations admitted), then `migrate`, then `info`, as pgdt_migrator over that DSN, which must connect to 127.0.0.1 (a database
            this account owns). Each target's steps hold dt/db/lock.py's write lock over its own DSN, in PGDT_STATE_DIR or else the host setting
            PGDT_DAG_STATE_DIR (where the account's Airflow tasks take it). It refuses (exit 2), before any target is migrated, without the
            warehouse's setting or a state folder, or when a declared target's DSN is refused; a failed step exits 1 at once, naming its target,
            no later target runs, and nothing retries.

Placeholders. The file writes no path of this host. A path is `${NAME}` plus the rest: NAME is a host setting of conf/deploy/host.env.template
(resolved by dt/paths.py: the environment, then the host env file), PGDT_STATE_DIR (an environment variable of the account, as the template
says), or one of Windows's own variables in WINDOWS_VARIABLES (from the environment). `--set NAME=VALUE` gives a value for one run (tests, or a
comparison from another checkout). In a WSL unit's text a placeholder is a host setting of the WSL account and nothing else: on Windows it is
read from that account's host env file under PGDT_WSL_HOME (~/.config/pgdt/host.env), never from this account's settings; inside that
account, through dt/paths.py.
"""
import argparse
import datetime
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECLARED = ROOT / "conf" / "deploy" / "host_tasks.yaml"
CHECKS_FILE = ROOT / "infra" / "terraform" / "healthchecks" / "main.tf"

NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
WINDOWS_VARIABLES = frozenset({"SystemRoot", "ProgramFiles", "USERPROFILE"})
ACCOUNT_VARIABLES = frozenset({"PGDT_STATE_DIR"})
WELL_KNOWN = {"S-1-5-18": "SYSTEM", "S-1-5-19": "LOCAL SERVICE", "S-1-5-20": "NETWORK SERVICE",
              "SYSTEM": "SYSTEM", "NT AUTHORITY\\SYSTEM": "SYSTEM", "LOCAL SERVICE": "LOCAL SERVICE",
              "NT AUTHORITY\\LOCAL SERVICE": "LOCAL SERVICE", "NETWORK SERVICE": "NETWORK SERVICE", "NT AUTHORITY\\NETWORK SERVICE": "NETWORK SERVICE"}
SERVICE_ACCOUNTS = frozenset({"SYSTEM", "LOCAL SERVICE", "NETWORK SERVICE"})
LOGON_TYPES = frozenset({"InteractiveToken", "S4U", "ServiceAccount"})            # the ones render can register; a Password logon needs a person
RUN_LEVELS = frozenset({"LeastPrivilege", "HighestAvailable"})
DEFAULT_TIME_LIMIT = "PT72H"                                                      # Task Scheduler's default when the XML names none
TASK_FIELDS = {"purpose", "enabled", "triggers", "account", "logon_type", "run_level", "time_limit", "actions", "healthchecks", "installed_files"}
INSTALLED_FIELDS = {"installed", "repository"}                                    # one entry of a task's installed_files
TRIGGER = re.compile(r"^(daily \d\d:\d\d|every PT\w+|at logon|at logon of any user|at startup)(, every PT\w+( for P\w+)?)?(, delay PT\w+)?$")
ISO_DURATION = re.compile(r"^P(?!$)(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+S)?)?$")

# The systemd user units of the WSL account (wsl_timers: units). A `${NAME}` in a unit's text is a host setting of that account.
WSL_HOME_SETTING = "PGDT_WSL_HOME"                                                # that account's Linux home as Windows reads it
TIMER_FIELDS = {"schedule", "command", "healthchecks", "enabled", "units"}
UNIT_NAME = re.compile(r"^pgdt-[a-z0-9-]+\.(service|timer)$")
UNIT_DIR = (".config", "systemd", "user")                                         # under the Linux home
UNIT_WANTS = "timers.target.wants"                                                # an enabled timer is linked here
UNIT_HOST_ENV = (".config", "pgdt", "host.env")                                   # dt/paths.py's default host env file, under that home
UNIT_ENVIRONMENT = re.compile(r"^Environment=(.*)$", re.M)
UNIT_CALENDAR = re.compile(r"^OnCalendar=(.+)$", re.M)                           # a .timer unit's calendar line
UNIT_SCRIPT = re.compile(r"(?<![\w./-])((?:[\w-]+/)+[\w-]+\.py)(?![\w.])")      # a repository script an Exec line runs, by its relative path
UNIT_END = "PGDT_UNIT_END"                                                        # the heredoc delimiter of render --units

# The systemd user units of the user-space host (user_host_timers and user_host_services: units), installed by orchestration/host/install_user_env.sh.
# No placeholder. A service of user_host_services runs long, has no timer, and is enabled by hand (RUNBOOK names the step for each).
USER_HOST_SECTION = "user_host_timers"
USER_HOST_SERVICES = "user_host_services"
# The same kind of units for the data platform account pgdt-svc of that host (to-do E13: the warehouse, Airflow and the nightly backups), by the
# same rules. A unit's file name is one text on that host whichever account installs it, so the names of all its sections are distinct.
SVC_HOST_SECTION = "svc_host_timers"
SVC_HOST_SERVICES = "svc_host_services"
# And for the production account pgdt-prd (to-do E21b, RUNBOOK "Production on ESI"): the members' site, by the same rules.
PRD_HOST_SECTION = "prd_host_timers"
PRD_HOST_SERVICES = "prd_host_services"
# install_user_env.sh --role <role>: the sections whose units the account of that role installs, in order. user_host_timers is the
# housekeeping of every such account (Docker hygiene, the disk budget), so every role has it.
HOST_ROLES = {"user": (USER_HOST_SECTION, USER_HOST_SERVICES), "svc": (USER_HOST_SECTION, SVC_HOST_SECTION, SVC_HOST_SERVICES),
              "prd": (USER_HOST_SECTION, PRD_HOST_SECTION, PRD_HOST_SERVICES)}
HOST_TIMER_SECTIONS = (USER_HOST_SECTION, SVC_HOST_SECTION, PRD_HOST_SECTION)
HOST_SERVICE_SECTIONS = (USER_HOST_SERVICES, SVC_HOST_SERVICES, PRD_HOST_SERVICES)

# The system form of the same units (render --system-units): the runtime's own account (migration step A4).
SERVICE_ACCOUNT = "pgdt"
SERVICE_HOME = "/var/lib/pgdt"                                                    # its home, made by install_dev_prereqs_root.sh --service-account
SYSTEM_UNIT_DIR = "/etc/systemd/system"
SERVICE_FIELDS = {"command", "units"}
RUNTIME_HOME = re.compile(r"%h/pgdt(?![\w.-])")                                  # the runtime's folder in a unit's text: ~/pgdt in the user form
SYSTEM_ADD = {"Unit": ("After=docker.service",),                                  # the lines the system form adds at the end of a .service's sections
              "Service": (f"User={SERVICE_ACCOUNT}", f"Group={SERVICE_ACCOUNT}", "UMask=0027")}
# The host settings that are mounts in the system form: a .service that sets one (Environment=NAME=${NAME}) gains RequiresMountsFor=${NAME}
# in [Unit]. The same names as BACKUP_SETTINGS of orchestration/wsl/install_dev_prereqs_root.sh, which mounts them.
SYSTEM_MOUNTS = ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR")

# The jobs checkout (`checkout`).
JOBS_SETTING = "PGDT_JOBS_CHECKOUT"
MAIN_REF = "origin/main"
RECORD_PARTS = ("operator", "jobs_checkout.jsonl")                               # under PGDT_STATE_DIR, beside render's saved task XML
JOB_SCRIPT = re.compile(r"\$\{" + JOBS_SETTING + r"\}[\\/]([^\"\s]+\.py)")
_LOAD = """\
for i, rel in enumerate(sys.argv[1:]):
    spec = importlib.util.spec_from_file_location("pgdt_smoke_%d" % i, root / rel)
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
"""
# Run in the jobs checkout's venv, from the checkout: every script named on the command line is loaded as a module (each is guarded by
# `if __name__ == "__main__"`, so nothing runs), and `dt` must be the checkout's own editable install, not another checkout's.
SMOKE = """\
import importlib.util, pathlib, sys
root = pathlib.Path.cwd().resolve()
import dt
where = pathlib.Path(dt.__file__).resolve()
if root not in where.parents:
    sys.exit("dt is imported from " + str(where) + ", not from this checkout")
""" + _LOAD + """\
print("smoke import: dt and %d scripts" % (len(sys.argv) - 1))
"""
# Git pathspecs that leave Python's bytecode caches out of the clean check: a job's run writes them, and pgdt-ops has no .gitignore.
DERIVED = (":(exclude,glob)**/__pycache__/**",)

# The ops checkout (`checkout --target ops`): a clone of the private repository pgdt-ops, run in the jobs checkout's venv.
OPS_SETTING = "PGDT_OPS_CHECKOUT"


def _origins() -> dict:
    """The origins of the two checkouts, from governance/as_app.py, loaded on first use and not at import: the API image loads this module
    as the reader of the declared units (dt/publish/check_result.py) and carries no GitHub tool (2026-12-10, staging's API stopped at its start)."""
    if not _ORIGINS:
        spec = importlib.util.spec_from_file_location("pgdt_as_app", ROOT / "governance" / "as_app.py")
        as_app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(as_app)
        ops, clone = as_app.full_name(as_app.OPS_REPOSITORY), as_app.full_name(as_app.REPOSITORY)  # owner/name, written once there
        _ORIGINS.update(
            OPS_ORIGIN_NAME=ops,
            OPS_ORIGIN=re.compile(r"github\.com[:/]" + re.escape(ops) + r"(\.git)?/?$", re.I),
            CLONE_ORIGIN_NAME=clone,
            CLONE_ORIGIN=re.compile(r"^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)" + re.escape(clone) + r"(\.git)?/?$", re.I),
        )
    return _ORIGINS


_ORIGINS: dict = {}


def __getattr__(name: str):
    """OPS_ORIGIN_NAME, OPS_ORIGIN, CLONE_ORIGIN_NAME and CLONE_ORIGIN as module attributes, computed on first access."""
    if name in ("OPS_ORIGIN_NAME", "OPS_ORIGIN", "CLONE_ORIGIN_NAME", "CLONE_ORIGIN"):
        return _origins()[name]
    raise AttributeError(name)


OPS_RECORD_PARTS = ("operator", "ops_checkout.jsonl")
# The scripts PGDT_Retention's ping wrapper (pw_retention.cmd, given the ops checkout by the declared action) runs from the ops checkout;
# each must be there. Retires with the wrapper (review B3): once the action runs retention.py itself, the declared file names it.
OPS_WRAPPED_SCRIPTS = ("orchestration/retention.py", "orchestration/living_space.py")
# Run in the jobs checkout's venv, from the ops checkout, without writing bytecode: every script is loaded as a module, with its folder first on
# sys.path as `python <script>` puts it (living_space.py imports retention by name). No `dt` check: pgdt-ops never imports this repository's package.
OPS_SMOKE = """\
import importlib.util, pathlib, sys
root = pathlib.Path.cwd().resolve()
for rel in sys.argv[1:]:
    sys.path.insert(0, str((root / rel).parent))
""" + _LOAD + """\
print("smoke import: %d scripts of pgdt-ops" % (len(sys.argv) - 1))
"""

# The clone of an ESI account (`checkout --target clone`): ~/pgdt/repo, moved to a release tag of GitHub's origin, with its record in
# ~/pgdt/logs (the account's own, not the state folder: those accounts have none). orchestration/wsl/sync_clone.sh reads the record.
CLONE_PARTS = ("pgdt", "repo")
CLONE_RECORD_PARTS = ("pgdt", "logs", "clone_checkout.jsonl")


class Unresolved(Exception):
    """A placeholder with no value on this host: the comparison cannot be made."""


# ---- the declared file


def _paths_module():
    """dt/paths.py, loaded by its file so the script needs neither the package installed nor anything outside the standard library and PyYAML."""
    spec = importlib.util.spec_from_file_location("pgdt_host_paths", ROOT / "dt" / "paths.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def host_setting_names():
    return frozenset(_paths_module().names())


def check_names():
    """The Healthchecks file keys: the keys of local.checks in infra/terraform/healthchecks/main.tf, read as text (no HCL parser is locked)."""
    text = CHECKS_FILE.read_text(encoding="utf-8")
    block = text.split("\n  checks = {", 1)[1].split("\n  }\n", 1)[0]
    return frozenset(re.findall(r'^\s{4}"([a-z0-9-]+)" = \{$', block, re.M))


def load(path=DECLARED):
    """The declared file, checked for shape: {accounts, scope, not_pgdt, tasks, pending_checks, wsl_timers, user_host_timers,
    user_host_services, svc_host_timers, svc_host_services, prd_host_timers, prd_host_services}. Raises ValueError naming the first fault."""
    doc = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8")) or {}
    accounts = doc.get("accounts") or {}
    scope = doc.get("scope") or []
    tasks = doc.get("tasks") or {}
    if not isinstance(accounts, dict) or not isinstance(scope, list) or not scope or not isinstance(tasks, dict) or not tasks:
        raise ValueError(f"{path}: needs `accounts` (a mapping), `scope` (a list of name prefixes) and `tasks` (a mapping)")
    for name, task in tasks.items():
        where = f"{path}: task {name}"
        if not isinstance(task, dict):
            raise ValueError(f"{where}: not a mapping")
        if set(task) - TASK_FIELDS:
            raise ValueError(f"{where}: unknown fields {sorted(set(task) - TASK_FIELDS)}")
        if not any(str(name).startswith(p) for p in scope):
            raise ValueError(f"{where}: its name begins with none of the scope prefixes, so compare would never look at it")
        if not isinstance(task.get("enabled"), bool):
            raise ValueError(f"{where}: `enabled` must be true or false")
        acct = task.get("account")
        if acct not in SERVICE_ACCOUNTS and acct not in accounts:
            raise ValueError(f"{where}: account {acct!r} is neither a service account nor a role of `accounts`")
        if task.get("logon_type") not in LOGON_TYPES:
            raise ValueError(f"{where}: logon_type must be one of {sorted(LOGON_TYPES)}")
        if task.get("run_level") not in RUN_LEVELS:
            raise ValueError(f"{where}: run_level must be one of {sorted(RUN_LEVELS)}")
        if not ISO_DURATION.match(str(task.get("time_limit", ""))):
            raise ValueError(f"{where}: time_limit must be an ISO 8601 duration such as PT3H, PT0S for none")
        trig = task.get("triggers")
        if not isinstance(trig, list) or not trig or not all(isinstance(t, str) and TRIGGER.match(t) for t in trig):
            raise ValueError(f"{where}: triggers must be a list of phrases such as 'daily 02:45', 'every PT5M', 'at logon, delay PT1M'")
        acts = task.get("actions")
        if not isinstance(acts, list) or not acts or not all(isinstance(a, dict) and a.get("command") for a in acts):
            raise ValueError(f"{where}: actions must be a list, each with a command")
        for a in acts:
            if set(a) - {"command", "arguments", "working_directory"}:
                raise ValueError(f"{where}: an action has unknown fields {sorted(set(a) - {'command', 'arguments', 'working_directory'})}")
        hc = task.get("healthchecks", [])
        if not isinstance(hc, list):
            raise ValueError(f"{where}: healthchecks must be a list of file keys of local.checks in infra/terraform/healthchecks/main.tf")
        for f in task.get("installed_files", []) if isinstance(task.get("installed_files", []), list) else [None]:
            if not isinstance(f, dict) or set(f) != INSTALLED_FIELDS or not all(isinstance(f[k], str) for k in INSTALLED_FIELDS):
                raise ValueError(f"{where}: installed_files must be a list, each with `installed` and `repository` and nothing else")
            if not f["installed"].startswith("${"):
                raise ValueError(f"{where}: installed file {f['installed']!r} must begin with a placeholder (no path of this host is written here)")
            rel = pathlib.PurePosixPath(f["repository"])
            if rel.is_absolute() or ".." in rel.parts or "\\" in f["repository"] or not (ROOT / rel).is_file():
                raise ValueError(f"{where}: {f['repository']!r} is not a file of this repository (a relative path with forward slashes)")
    for name in doc.get("not_pgdt") or {}:
        if name in tasks:
            raise ValueError(f"{path}: {name} is both a task and not PGDT's")
    # One set of unit names per host: the WSL account's (wsl_timers) and the user-space host's (its six sections). Within a host a name is
    # one text; the two hosts may each have a unit of one name, which render tells apart by section.
    seen_units = {"wsl": set(), "user-space": set()}

    def check_unit(where, unit, text, host="wsl"):
        if not UNIT_NAME.match(str(unit)):
            raise ValueError(f"{where}: unit {unit!r} is not named pgdt-<name>.service or pgdt-<name>.timer")
        if unit in seen_units[host]:
            raise ValueError(f"{where}: unit {unit} is declared twice")
        seen_units[host].add(unit)
        if not isinstance(text, str) or not text.endswith("\n") or "\r" in text or not text.isascii():
            raise ValueError(f"{where}: the text of {unit} must be ASCII with LF line ends, ending in a line end")
        foreign = set(PLACEHOLDER.findall(text)) - host_setting_names()
        if foreign:
            raise ValueError(f"{where}: {unit} names {sorted(foreign)}, which are not host settings (a unit's placeholder is one of the WSL account)")

    for section, what in (("wsl_timers", "WSL timer"), (USER_HOST_SECTION, "user-space host timer"), (SVC_HOST_SECTION, "data platform account timer"),
                          (PRD_HOST_SECTION, "production account timer")):
        for name, timer in (doc.get(section) or {}).items():
            where = f"{path}: {what} {name}"
            if not isinstance(timer, dict) or not timer.get("schedule") or not timer.get("command") or not isinstance(timer.get("healthchecks", []), list):
                raise ValueError(f"{where} needs a schedule, a command and a list of healthchecks")
            if set(timer) - TIMER_FIELDS:
                raise ValueError(f"{where}: unknown fields {sorted(set(timer) - TIMER_FIELDS)}")
            if not isinstance(timer.get("enabled"), bool):
                raise ValueError(f"{where}: `enabled` must be true or false (whether its timer is linked in {UNIT_WANTS})")
            units = timer.get("units")
            if not isinstance(units, dict) or not any(str(u).endswith(".timer") for u in units):
                raise ValueError(f"{where}: `units` must map each unit file name to its text, a .timer among them")
            for unit, text in units.items():
                check_unit(where, unit, text, "wsl" if section == "wsl_timers" else "user-space")
                if section in HOST_TIMER_SECTIONS and PLACEHOLDER.search(text):
                    raise ValueError(f"{where}: {unit} names a placeholder; the user-space host's units are installed as declared, so they name none")
    for section, what in ((USER_HOST_SERVICES, "user-space host service"), (SVC_HOST_SERVICES, "data platform account service"), (PRD_HOST_SERVICES, "production account service")):
        for name, service in (doc.get(section) or {}).items():
            where = f"{path}: {what} {name}"
            if not isinstance(service, dict) or set(service) != SERVICE_FIELDS:
                raise ValueError(f"{where}: needs exactly {sorted(SERVICE_FIELDS)}")
            units = service["units"]
            if not isinstance(units, dict) or not units or not all(str(u).endswith(".service") for u in units):
                raise ValueError(f"{where}: `units` must map each .service file name to its text (a long-running service has no timer)")
            for unit, text in units.items():
                check_unit(where, unit, text, "user-space")
                if PLACEHOLDER.search(text):
                    raise ValueError(f"{where}: {unit} names a placeholder; the user-space host's units are installed as declared, so they name none")
    return {"accounts": accounts, "scope": [str(p) for p in scope], "not_pgdt": dict(doc.get("not_pgdt") or {}), "tasks": tasks,
            "pending_checks": dict(doc.get("pending_checks") or {}), "wsl_timers": dict(doc.get("wsl_timers") or {}),
            **{section: dict(doc.get(section) or {}) for section in (*HOST_TIMER_SECTIONS, *HOST_SERVICE_SECTIONS)}}


def placeholders(declared):
    """Every placeholder name the declared tasks and timers use, in their bodies and in the task names and scope prefixes."""
    found = set()
    for name in [*declared["tasks"], *(declared.get("scope") or []), *(declared.get("not_pgdt") or {})]:
        found.update(PLACEHOLDER.findall(str(name)))

    def walk(x):
        if isinstance(x, str):
            found.update(PLACEHOLDER.findall(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(declared["tasks"])
    walk(declared["wsl_timers"])
    return found


def resolver(overrides=None, environ=None):
    """A function NAME -> value: --set first, then a Windows or account variable from the environment, then a host setting through dt/paths.py."""
    import os
    environ = os.environ if environ is None else environ
    overrides = dict(overrides or {})
    paths = None

    def value(name):
        nonlocal paths
        if name in overrides:
            v = overrides[name]
        elif name in WINDOWS_VARIABLES or name in ACCOUNT_VARIABLES:
            v = environ.get(name) or next((environ[k] for k in environ if k.lower() == name.lower()), None)
        else:
            paths = paths or _paths_module()
            if name not in paths.names():
                raise Unresolved(f"${{{name}}} is not a host setting: list it in conf/deploy/host.env.template first")
            v = paths.setting(name, required=False, environ=environ)
        if not v:
            raise Unresolved(f"${{{name}}} has no value here: set it in the environment or the host env file, or pass --set {name}=VALUE")
        return str(v).rstrip("\\/")
    return value


def expand(text, value):
    return PLACEHOLDER.sub(lambda m: value(m.group(1)), text) if text else text


def resolve_names(declared, value):
    """The declared file with the placeholders in its scope prefixes, task names and not_pgdt names resolved, as an action's are: a name a
    host gives an object the repository does not write (the database stack's own tasks, ${PGDT_LEGACY_TASK_PREFIX}). Raises Unresolved."""
    return {**declared, "scope": [expand(p, value) for p in declared["scope"]],
            "tasks": {expand(n, value): t for n, t in declared["tasks"].items()},
            "not_pgdt": {expand(n, value): v for n, v in declared["not_pgdt"].items()}}


def declared_record(task, value):
    """The comparable form of one declared task, with every placeholder resolved."""
    return {"enabled": task["enabled"], "triggers": sorted(task["triggers"]), "account": task["account"], "logon_type": task["logon_type"],
            "run_level": task["run_level"], "time_limit": str(task["time_limit"]),
            "actions": [{"command": expand(a["command"], value), "arguments": expand(a.get("arguments") or "", value),
                         "working_directory": expand(a.get("working_directory") or "", value)} for a in task["actions"]]}


# ---- the WSL units


def units(declared):
    """{unit file name: (timer name, declared text)} of every unit of wsl_timers, in the file's order."""
    return {u: (name, text) for name, timer in declared["wsl_timers"].items() for u, text in timer["units"].items()}


def user_host_units(declared, role="user"):
    """{unit file name: (entry name, declared text)} of the user-space host: the units the account of `role` installs (HOST_ROLES: for
    "user", user_host_timers then user_host_services), section by section in the file's order; role None, every unit of the host's sections."""
    sections = HOST_ROLES[role] if role else (*HOST_TIMER_SECTIONS, *HOST_SERVICE_SECTIONS)
    return {u: (name, text) for section in sections
            for name, entry in (declared.get(section) or {}).items() for u, text in entry["units"].items()}


def enabled_host_timers(declared, role):
    """The .timer file names the account of `role` enables: each timer of its sections whose entry is declared enabled, in order."""
    return [u for section in HOST_ROLES[role] if section in HOST_TIMER_SECTIONS
            for entry in (declared.get(section) or {}).values() if entry["enabled"] for u in entry["units"] if u.endswith(".timer")]


def timer_calendars(entry):
    """The calendar expressions of one timer entry of a user-space host section: the value of every OnCalendar= line of its .timer units, in
    order (dt/publish/check_result.py's calendar_gap() reads a dead-man check's period from them)."""
    return [m.group(1).strip() for u, text in (entry.get("units") or {}).items() if str(u).endswith(".timer")
            for m in UNIT_CALENDAR.finditer(str(text))]


def unit_environment(text):
    """The names a unit's Environment= lines set, in order. A line that sets anything but one NAME=value raises ValueError: systemd would
    read quotes and several assignments its own way, and the declared names must be plain to be checked against the code."""
    out = []
    for m in UNIT_ENVIRONMENT.finditer(text):
        one = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*)", m.group(1))
        if not one:
            raise ValueError(f"Environment={m.group(1)}: one NAME=value per line, with no space or quote in the value")
        out.append(one.group(1))
    return out


def unit_scripts(text):
    """The repository scripts a unit's Exec lines run, as paths relative to the checkout, in order."""
    found = []
    for line in text.splitlines():
        if line.startswith("Exec"):
            found += [s for s in UNIT_SCRIPT.findall(line) if s not in found]
    return found


def wsl_home(overrides=None, environ=None, nt=None):
    """The WSL account's Linux home as this process reads it: --set PGDT_WSL_HOME, else the host setting PGDT_WSL_HOME, else, off Windows
    (run inside that account), the home folder. Raises Unresolved on Windows when it has no value."""
    nt = (os.name == "nt") if nt is None else nt
    named = dict(overrides or {}).get(WSL_HOME_SETTING) or _paths_module().setting(WSL_HOME_SETTING, required=False, environ=environ)
    if named:
        return pathlib.Path(named)
    if not nt:
        return pathlib.Path.home()
    raise Unresolved(f"${{{WSL_HOME_SETTING}}} has no value here: set it in the host env file to the WSL account's home as Windows reads it, "
                     f"or give --set {WSL_HOME_SETTING}=VALUE")


def wsl_resolver(overrides=None, environ=None, nt=None):
    """A function NAME -> value for a unit's placeholders, from the WSL account's settings, never this Windows account's: --set first; then on
    Windows that account's host env file, read under wsl_home(); off Windows (render run inside that account) dt/paths.py, the environment
    and then the host env file."""
    nt = (os.name == "nt") if nt is None else nt
    overrides = dict(overrides or {})
    cache = {}

    def value(name):
        if name in overrides:
            v = overrides[name]
        elif nt:
            if "file" not in cache:
                f = pathlib.Path(wsl_home(overrides, environ, nt), *UNIT_HOST_ENV)
                try:
                    cache["file"] = _paths_module().parse(f.read_text(encoding="utf-8-sig"))
                except OSError as e:
                    raise Unresolved(f"the WSL account's host env file {f} cannot be read ({type(e).__name__})") from None
            v = cache["file"].get(name)
        else:
            v = _paths_module().setting(name, required=False, environ=environ)
        if not v:
            raise Unresolved(f"${{{name}}} has no value for the WSL account: set it in that account's host env file, or give --set {name}=VALUE")
        return str(v).rstrip("\\/")
    return value


def render_units(declared, value):
    """The bash that installs every declared unit as its text says, in the WSL account: each installed file is saved first, then systemd
    reloads. It enables, disables, starts and stops nothing."""
    out = ["# Printed by governance/host_tasks.py render --units from conf/deploy/host_tasks.yaml. Nothing has been installed.",
           "# Run it with bash in the Ubuntu (WSL) account. Each installed unit is saved first as <unit>.before_<stamp> beside it;",
           "# undo: move the saved file back over the unit and run systemctl --user daemon-reload. No unit is enabled, disabled, started or stopped.",
           "set -euo pipefail",
           'dir="$HOME/' + "/".join(UNIT_DIR) + '"',
           'stamp="$(date +%Y%m%d_%H%M%S)"',
           'mkdir -p "$dir"']
    for unit, (timer, text) in units(declared).items():
        body = expand(text, value)
        if UNIT_END in body.splitlines():
            raise ValueError(f"{unit}: its text holds the line {UNIT_END}, the end of the heredoc")
        out += ["", f"# ---- {unit} ({timer})",
                f'if [ -e "$dir/{unit}" ]; then cp -p "$dir/{unit}" "$dir/{unit}.before_$stamp"; fi',
                f"cat > \"$dir/{unit}\" <<'{UNIT_END}'", body.rstrip("\n"), UNIT_END]
    out += ["", "systemctl --user daemon-reload", "systemctl --user list-timers 'pgdt-*' --no-pager"]
    return "\n".join(out) + "\n"


def system_text(unit, text):
    """A declared unit's text in the system form: `%h/pgdt` becomes the service account's home (systemd's %h in a system unit is root's,
    whatever User= says); a .service gains the lines of SYSTEM_ADD at the end of their sections, and RequiresMountsFor= each folder of
    SYSTEM_MOUNTS it sets at the end of [Unit], each only where it is not there already; a .timer is otherwise unchanged. Raises ValueError
    for a %h it cannot place, for a .service that names an account of its own and for one that needs a mount but has no [Unit]."""
    text = RUNTIME_HOME.sub(lambda m: SERVICE_HOME, text)
    if "%h" in text:
        raise ValueError(f"{unit}: %h names a folder other than the runtime's (%h/pgdt), which the system form cannot place")
    if unit.endswith(".timer"):
        return text
    if re.search(r"^(User|Group|DynamicUser)=", text, re.M):
        raise ValueError(f"{unit}: names an account; the system form sets it ({SERVICE_ACCOUNT})")
    mounts = tuple(f"RequiresMountsFor=${{{n}}}" for n in unit_environment(text) if n in SYSTEM_MOUNTS)
    if mounts and not re.search(r"^\[Unit\]$", text, re.M):
        raise ValueError(f"{unit}: sets a backup folder that is a mount in the system form, but has no [Unit] for its RequiresMountsFor=")
    add = dict(SYSTEM_ADD, Unit=SYSTEM_ADD["Unit"] + mounts)
    out, section, start = [], None, 0

    def close():
        if section is None:
            return
        extra = [x for x in add.get(section, ()) if x not in out[start:]]
        at = len(out)
        while at > start and not out[at - 1].strip():
            at -= 1                                                              # before the blank lines that end the section
        out[at:at] = extra
    for line in text.splitlines():
        if line.startswith("["):
            close()
            section, start = line.strip()[1:-1], len(out)
        out.append(line)
    close()
    return "\n".join(out) + "\n"


def service_resolver(overrides=None, home=None):
    """A function NAME -> value for the system form's placeholders: --set first, then the service account's host env file
    (<home>/.config/pgdt/host.env), never the settings of the account that runs render. Raises Unresolved when neither has a value."""
    overrides = dict(overrides or {})
    cache = {}

    def value(name):
        if name in overrides:
            v = overrides[name]
        else:
            if "file" not in cache:
                f = pathlib.PurePosixPath(home or SERVICE_HOME, *UNIT_HOST_ENV)
                try:
                    cache["file"] = _paths_module().parse(pathlib.Path(f).read_text(encoding="utf-8-sig"))
                except OSError as e:
                    raise Unresolved(f"the service account's host env file {f} cannot be read ({type(e).__name__}): render --system-units "
                                     f"in Ubuntu, as a member of the group {SERVICE_ACCOUNT}, or give --set {name}=VALUE") from None
            v = cache["file"].get(name)
        if not v:
            raise Unresolved(f"${{{name}}} has no value for the service account {SERVICE_ACCOUNT}: set it in its host env file, or give --set {name}=VALUE")
        return str(v).rstrip("\\/")
    return value


def render_system_units(declared, value):
    """The bash, for sudo in Ubuntu, that installs the system form of every unit of wsl_timers in SYSTEM_UNIT_DIR: each installed file is
    saved first, then systemd reloads and the rollback is printed. It enables, disables, starts and stops nothing."""
    declared_units = units(declared)
    out = ["# Printed by governance/host_tasks.py render --system-units from conf/deploy/host_tasks.yaml. Nothing has been installed.",
           f"# Run it with sudo bash in Ubuntu (WSL), after reading it: it writes the units of the service account {SERVICE_ACCOUNT} to {SYSTEM_UNIT_DIR},",
           "# saving each installed unit first as <unit>.before_<stamp> beside it, reloads systemd and prints how to undo it.",
           "# No unit is enabled, disabled, started or stopped.",
           "set -euo pipefail",
           f'[ "$(id -u)" = 0 ] || {{ echo "run it with sudo: it writes {SYSTEM_UNIT_DIR}" >&2; exit 1; }}',
           f'getent passwd {SERVICE_ACCOUNT} > /dev/null || {{ echo "no account {SERVICE_ACCOUNT}: run install_dev_prereqs_root.sh --service-account first" >&2; exit 1; }}',
           f"dir={SYSTEM_UNIT_DIR}",
           'stamp="$(date +%Y%m%d_%H%M%S)"']
    for unit, (entry, text) in declared_units.items():
        body = expand(system_text(unit, text), value)
        if UNIT_END in body.splitlines():
            raise ValueError(f"{unit}: its text holds the line {UNIT_END}, the end of the heredoc")
        out += ["", f"# ---- {unit} ({entry})",
                f'if [ -e "$dir/{unit}" ]; then cp -p "$dir/{unit}" "$dir/{unit}.before_$stamp"; fi',
                f"cat > \"$dir/{unit}\" <<'{UNIT_END}'", body.rstrip("\n"), UNIT_END]
    out += ["", "systemctl daemon-reload", "systemctl list-timers 'pgdt-*' --all --no-pager",
            'echo "rollback, as root: each replaced unit back from its saved copy, each new one disabled and removed, then a reload:"',
            "for u in " + " ".join(declared_units) + "; do",
            '  if [ -e "$dir/$u.before_$stamp" ]; then echo "  mv $dir/$u.before_$stamp $dir/$u"; else echo "  systemctl disable --now $u; rm $dir/$u"; fi',
            "done",
            'echo "  systemctl daemon-reload"']
    return "\n".join(out) + "\n"


def _first_difference(want, got):
    a, b = want.splitlines(), got.splitlines()
    differing = [i for i in range(max(len(a), len(b))) if (a[i] if i < len(a) else None) != (b[i] if i < len(b) else None)]
    if not differing:
        return "the line ends differ"
    i = differing[0]
    return (f"line {i + 1} declared {a[i] if i < len(a) else '(none)'!r}, live {b[i] if i < len(b) else '(none)'!r}"
            + (f" ({len(differing)} lines differ)" if len(differing) > 1 else ""))


def compare_units(declared, home, value):
    """(lines, same) for the WSL units: each declared unit against the file installed under `home`, its text after the placeholders are
    resolved and whether its timer is enabled; and each pgdt- unit installed but not declared. Reads files only. Raises Unresolved when
    the folder cannot be read or a placeholder has no value."""
    folder = pathlib.Path(home, *UNIT_DIR)
    try:
        present = {p.name for p in folder.iterdir()}
    except OSError as e:
        raise Unresolved(f"the WSL units cannot be read at {folder} ({type(e).__name__}): is {WSL_HOME_SETTING} that account's home?") from None
    try:
        wants = {p.name for p in (folder / UNIT_WANTS).iterdir()} if UNIT_WANTS in present else set()
    except OSError as e:
        raise Unresolved(f"{folder / UNIT_WANTS} cannot be read ({type(e).__name__})") from None
    declared_units = units(declared)
    wanted = {u: expand(text, value) for u, (_, text) in declared_units.items()}       # every placeholder resolves before anything is said
    lines, same = [], True
    for unit, (timer, _) in declared_units.items():
        if unit not in present:
            lines.append(f"declared only  unit {unit} (not installed)")
            same = False
            continue
        got = (folder / unit).read_bytes().decode("utf-8", "replace")           # bytes: a carriage return is a difference, not translated away
        diffs = [] if got == wanted[unit] else [f"text: {_first_difference(wanted[unit], got)}"]
        if unit.endswith(".timer") and (unit in wants) != declared["wsl_timers"][timer]["enabled"]:
            diffs.append(f"enabled declared {str(declared['wsl_timers'][timer]['enabled']).lower()}, live {str(unit in wants).lower()}")
        lines += [f"differs        unit {unit}: {d}" for d in diffs] or [f"same           unit {unit}"]
        same = same and not diffs
    for unit in sorted(n for n in present | wants if UNIT_NAME.match(n) and n not in declared_units):
        lines.append(f"live only      unit {unit} (not in {DECLARED.relative_to(ROOT).as_posix()})")
        same = False
    return lines, same


def installed_files(declared):
    """[(task name, installed path with its placeholders, repository path)] for every task's installed_files, in the file's order."""
    return [(name, f["installed"], f["repository"]) for name, task in declared["tasks"].items() for f in task.get("installed_files") or []]


def compare_files(declared, value, root=ROOT):
    """(lines, same) for the files the tasks run from outside every checkout: each installed file against its repository copy, the
    source of truth, byte for byte except line ends: CRLF and LF compare the same, since a Windows checkout may write either and
    PowerShell runs both alike (a byte order mark or any other byte is a difference). Reads files only.
    Raises Unresolved when a placeholder of a path has no value or an installed file is there but cannot be read."""
    wanted = [(name, expand(installed, value), rel) for name, installed, rel in installed_files(declared)]   # every placeholder first
    lines, same = [], True
    for name, where, rel in wanted:
        want = pathlib.Path(root, rel).read_bytes().replace(b"\r\n", b"\n")
        try:
            got = pathlib.Path(where).read_bytes().replace(b"\r\n", b"\n")
        except FileNotFoundError:
            lines.append(f"declared only  file {rel} of {name} (not installed at {where})")
            same = False
            continue
        except OSError as e:
            raise Unresolved(f"the installed file {where} cannot be read ({type(e).__name__})") from None
        if got == want:
            lines.append(f"same           file {rel} of {name}")
        else:
            diff = _first_difference(want.decode("utf-8", "replace"), got.decode("utf-8", "replace"))
            lines.append(f"differs        file {rel} of {name}: installed at {where}, {diff}")
            same = False
    return lines, same


# ---- the live tasks


def decode(raw):
    """Text from the bytes schtasks or Export-ScheduledTask wrote. A byte order mark decides; else UTF-8; else Latin-1, which keeps the XML's ASCII structure."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _strip(elem):
    for e in elem.iter():
        if isinstance(e.tag, str):
            e.tag = e.tag.replace(NS, "")
    return elem


def _time(boundary):
    m = re.search(r"T(\d\d:\d\d)", boundary or "")
    return m.group(1) if m else "??:??"


def trigger_phrase(t):
    """A trigger as the short phrase the declared file uses."""
    kind = t.tag
    if kind == "CalendarTrigger":
        days = t.findtext("ScheduleByDay/DaysInterval")
        if t.find("ScheduleByDay") is not None:
            base = f"daily {_time(t.findtext('StartBoundary'))}" if (days or "1") == "1" else f"every {days} days {_time(t.findtext('StartBoundary'))}"
        elif t.find("ScheduleByWeek") is not None:
            wd = t.find("ScheduleByWeek/DaysOfWeek")
            base = f"weekly {','.join(d.tag[:3] for d in wd) if wd is not None else ''} {_time(t.findtext('StartBoundary'))}"
        else:
            base = f"calendar {_time(t.findtext('StartBoundary'))}"
    elif kind == "TimeTrigger":
        interval = t.findtext("Repetition/Interval")
        base = f"every {interval}" if interval else f"once {t.findtext('StartBoundary')}"
    elif kind == "LogonTrigger":
        base = "at logon" if t.findtext("UserId") else "at logon of any user"
    elif kind == "BootTrigger":
        base = "at startup"
    else:
        base = kind.lower()
    interval = t.findtext("Repetition/Interval")
    if interval and kind != "TimeTrigger":
        base += f", every {interval}"
    duration = t.findtext("Repetition/Duration")
    if interval and duration:
        base += f" for {duration}"
    if t.findtext("Delay"):
        base += f", delay {t.findtext('Delay')}"
    if (t.findtext("Enabled") or "true").lower() == "false":
        base += " (disabled)"
    return base


def live_record(task):
    """The comparable form of one live task (an element with the namespace stripped). The account stays the identifier schtasks prints."""
    p = task.find("Principals/Principal")
    who = ((p.findtext("UserId") or p.findtext("GroupId")) if p is not None else "") or ""
    service = WELL_KNOWN.get(who.upper() if not who.startswith("S-") else who)
    logon = (p.findtext("LogonType") if p is not None else None) or ("ServiceAccount" if service else "(unset)")
    actions = []
    for a in task.find("Actions") if task.find("Actions") is not None else []:
        if a.tag == "Exec":
            actions.append({"command": (a.findtext("Command") or "").strip(), "arguments": (a.findtext("Arguments") or "").strip(),
                            "working_directory": (a.findtext("WorkingDirectory") or "").strip()})
        else:
            actions.append({"command": f"({a.tag})", "arguments": "", "working_directory": ""})
    triggers = task.find("Triggers")
    return {"enabled": (task.findtext("Settings/Enabled") or "true").lower() != "false",
            "triggers": sorted(trigger_phrase(t) for t in (triggers if triggers is not None else [])),
            "account": service or who, "logon_type": logon,
            "run_level": (p.findtext("RunLevel") if p is not None else None) or "LeastPrivilege",
            "time_limit": task.findtext("Settings/ExecutionTimeLimit") or DEFAULT_TIME_LIMIT,
            "actions": actions}


def live_tasks(text):
    """{task name: live record} from schtasks or Export-ScheduledTask XML. The name is the task's URI without the leading backslash, or the
    `<!-- \\name -->` comment schtasks writes before each task when the URI is missing."""
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text.lstrip("\ufeff").strip())
    if not text:
        return {}
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = _strip(ET.fromstring(text, parser=parser))
    elems = [root] if root.tag == "Task" else list(root)
    out, pending = {}, None
    for e in elems:
        if e.tag is ET.Comment:
            pending = (e.text or "").strip()
            continue
        if e.tag != "Task":
            continue
        name = (e.findtext("RegistrationInfo/URI") or pending or "").strip().lstrip("\\")
        pending = None
        if name:
            out[name] = live_record(e)
    return out


# ---- the comparison


def _fold(x):
    if isinstance(x, str):
        return x.casefold()
    if isinstance(x, list):
        return [_fold(v) for v in x]
    if isinstance(x, dict):
        return {k: _fold(v) for k, v in x.items()}
    return x


def _show(field, value):
    if field == "account" and str(value).startswith("S-1-"):
        return "a user account"                                      # no account identifier in any output
    if field == "actions":
        return " ; ".join(" ".join(x for x in (a["command"], a["arguments"], f"(in {a['working_directory']})" if a["working_directory"] else "") if x)
                          for a in value) or "(none)"
    return str(value)


def compare(declared, live, value):
    """(lines, same): one line per difference or per task, and whether the in-scope live tasks are exactly the declared ones."""
    declared = resolve_names(declared, value)
    tasks, scope, not_pgdt = declared["tasks"], declared["scope"], declared["not_pgdt"]
    in_scope = {n: r for n, r in live.items() if any(n.startswith(p) for p in scope)}
    lines, same = [], True
    accounts = {}                                                    # declared role -> {live account}
    for name in sorted(set(tasks) | set(in_scope)):
        if name in not_pgdt:
            lines.append(f"not declared   {name}: not PGDT's ({not_pgdt[name]})" + ("" if name in in_scope else "; not registered either"))
            continue
        if name not in in_scope:
            lines.append(f"declared only  {name} (not registered)")
            same = False
            continue
        if name not in tasks:
            lines.append(f"live only      {name} (not in {DECLARED.relative_to(ROOT).as_posix()})")
            same = False
            continue
        want, got = declared_record(tasks[name], value), in_scope[name]
        if want["account"] not in SERVICE_ACCOUNTS and got["account"] not in SERVICE_ACCOUNTS:
            accounts.setdefault(want["account"], set()).add(got["account"])
            got = {**got, "account": want["account"]}
        diffs = [f for f in ("enabled", "triggers", "account", "logon_type", "run_level", "time_limit", "actions") if _fold(want[f]) != _fold(got[f])]
        if not diffs:
            lines.append(f"same           {name}")
        for f in diffs:
            lines.append(f"differs        {name}: {f} declared {_show(f, want[f])}, live {_show(f, got[f])}")
            same = False
    owner = {}
    for role, seen in sorted(accounts.items()):
        if len(seen) > 1:
            lines.append(f"differs        account {role}: its tasks run as {len(seen)} different live accounts")
            same = False
        for acct in seen:
            if acct in owner and owner[acct] != role:
                lines.append(f"differs        accounts {owner[acct]} and {role} are one live account")
                same = False
            owner.setdefault(acct, role)
    return lines, same


# ---- render


def _ps(text, ref):
    """A PowerShell double-quoted string for `text`, its placeholders as subexpressions and every other character literal."""
    out, last = [], 0
    for m in PLACEHOLDER.finditer(text):
        out.append(_ps_literal(text[last:m.start()]))
        out.append("$(" + ref(m.group(1)) + ")")
        last = m.end()
    out.append(_ps_literal(text[last:]))
    return '"' + "".join(out) + '"'


def _ps_literal(s):
    return s.replace("`", "``").replace('"', '`"').replace("$", "`$")


def _ps_name(name):
    """A task name for PowerShell: single-quoted, or a double-quoted string that resolves its placeholders at run time."""
    return _ps(name, _ps_ref) if PLACEHOLDER.search(name) else f"'{name}'"


def _ps_ref(name):
    if name in WINDOWS_VARIABLES or name in ACCOUNT_VARIABLES:
        return f"$env:{name}"
    return f"$hs['{name}']"


def _ps_trigger(phrase, account_expr):
    m = TRIGGER.match(phrase)
    base, rep, _, delay = m.group(1), m.group(2), m.group(3), m.group(4)
    if base.startswith("daily "):
        expr = f"New-ScheduledTaskTrigger -Daily -At '{base.split()[1]}'"
    elif base.startswith("every "):
        expr = f"New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval ([System.Xml.XmlConvert]::ToTimeSpan('{base.split()[1]}'))"
    elif base == "at logon":
        expr = f"New-ScheduledTaskTrigger -AtLogOn -User {account_expr}"
    elif base == "at logon of any user":
        expr = "New-ScheduledTaskTrigger -AtLogOn"
    else:
        expr = "New-ScheduledTaskTrigger -AtStartup"
    steps = [f"$t = {expr}"]
    if rep:
        interval = rep.split("every ", 1)[1].split(" for ", 1)
        steps.append(f"$t.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval ([System.Xml.XmlConvert]::ToTimeSpan('{interval[0]}'))"
                     + (f" -RepetitionDuration ([System.Xml.XmlConvert]::ToTimeSpan('{interval[1]}'))" if len(interval) > 1 else "") + ").Repetition")
    if delay:
        steps.append(f"$t.Delay = '{delay.split('delay ', 1)[1]}'")
    steps.append("$triggers += $t")
    return steps


def render(declared, names):
    """The PowerShell text that saves each named task's live XML and registers it as declared. Raises KeyError for a name the file does not declare."""
    tasks = declared["tasks"]
    for n in names:
        if n not in tasks:
            raise KeyError(n)
    used = sorted({p for n in names for p in placeholders({"tasks": {n: tasks[n]}, "wsl_timers": {}})} - WINDOWS_VARIABLES - ACCOUNT_VARIABLES)
    out = ["# Printed by governance/host_tasks.py render from conf/deploy/host_tasks.yaml. Nothing has been registered.",
           "# The Lead runs it in PowerShell from the main checkout; a SYSTEM task or a HighestAvailable run level needs an elevated shell.",
           "# Each block saves the live task's XML first, then replaces the task (-Force). Undo: Register-ScheduledTask -Xml (Get-Content <saved> -Raw) -TaskName <name> -Force.",
           "$ErrorActionPreference = 'Stop'",
           "$repo = (Resolve-Path .).Path",
           "$py = Join-Path $repo '.venv\\Scripts\\python.exe'",
           "function Get-HostSetting([string]$Name) {",
           "  $value = & $py -I (Join-Path $repo 'dt\\paths.py') $Name",
           "  if ($LASTEXITCODE -ne 0 -or -not $value) { throw \"host setting $Name is not set (conf/deploy/host.env.template)\" }",
           "  return ($value | Select-Object -First 1)",
           "}",
           "$hs = @{}"]
    out += [f"$hs['{n}'] = Get-HostSetting '{n}'" for n in used]
    if JOBS_SETTING in used:
        out.append(f"if (-not (Test-Path (Join-Path $hs['{JOBS_SETTING}'] '.venv\\Scripts\\python.exe'))) "
                   "{ throw 'the jobs checkout has no venv: move it first (governance/host_tasks.py checkout --to <commit>)' }")
    if OPS_SETTING in used:
        out.append(f"if (-not (Test-Path (Join-Path $hs['{OPS_SETTING}'] '.git'))) "
                   "{ throw 'the ops checkout is missing: clone pgdt-ops there and move it first (governance/host_tasks.py checkout --target ops --to <commit>)' }")
    out += ["if (-not $env:PGDT_STATE_DIR) { throw 'PGDT_STATE_DIR is not set for this account' }",
            "$operator = \"$env:USERDOMAIN\\$env:USERNAME\"   # the role `operator`: the account running this shell",
            "$saved = Join-Path $env:PGDT_STATE_DIR ('operator\\host_tasks_before_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))",
            "New-Item -ItemType Directory -Force $saved | Out-Null"]
    for n in names:
        t = tasks[n]
        acct = t["account"]
        account_expr = {"SYSTEM": "'NT AUTHORITY\\SYSTEM'", "LOCAL SERVICE": "'NT AUTHORITY\\LOCAL SERVICE'",
                        "NETWORK SERVICE": "'NT AUTHORITY\\NETWORK SERVICE'"}.get(acct, "$operator" if acct == "operator" else None)
        out += ["", f"# ---- {n}: {t.get('purpose', '').strip()}"]
        if account_expr is None:
            out.append(f"# account role {acct!r}: set $account_{acct.replace('-', '_')} to that account before this block")
            account_expr = f"$account_{acct.replace('-', '_')}"
        out.append(f"Export-ScheduledTask -TaskName {_ps_name(n)} -ErrorAction SilentlyContinue | Out-File -Encoding unicode (Join-Path $saved {_ps_name(n + '.xml')})")
        out.append("$actions = @()")
        for a in t["actions"]:
            parts = [f"-Execute {_ps(a['command'], _ps_ref)}"]
            if a.get("arguments"):
                parts.append(f"-Argument {_ps(a['arguments'], _ps_ref)}")
            if a.get("working_directory"):
                parts.append(f"-WorkingDirectory {_ps(a['working_directory'], _ps_ref)}")
            out.append("$actions += New-ScheduledTaskAction " + " ".join(parts))
        out.append("$triggers = @()")
        for phrase in t["triggers"]:
            out += _ps_trigger(phrase, account_expr)
        logon = {"InteractiveToken": "Interactive", "S4U": "S4U", "ServiceAccount": "ServiceAccount"}[t["logon_type"]]
        level = {"LeastPrivilege": "Limited", "HighestAvailable": "Highest"}[t["run_level"]]
        out.append(f"$principal = New-ScheduledTaskPrincipal -UserId {account_expr} -LogonType {logon} -RunLevel {level}")
        out.append("$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                   f"-ExecutionTimeLimit ([System.Xml.XmlConvert]::ToTimeSpan('{t['time_limit']}'))" + ("" if t["enabled"] else " -Disable"))
        desc = _ps_literal(str(t.get("purpose", "")).strip())
        out.append(f"Register-ScheduledTask -TaskName {_ps_name(n)} -Description \"{desc}\" -Action $actions -Trigger $triggers -Principal $principal -Settings $settings -Force | Out-Null")
        out.append(f"Get-ScheduledTask -TaskName {_ps_name(n)} | Select-Object TaskName, State | Format-Table -AutoSize")
    return "\n".join(out) + "\n"


# ---- the jobs checkout


class Refused(Exception):
    """A check of `checkout` said no, before anything was changed."""


class MoveFailed(Exception):
    """A step of `checkout` failed after the worktree was changed."""


def _clean_env():
    """The caller's environment without what would point a child at another venv or Python."""
    return {k: v for k, v in os.environ.items() if k.upper() not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT")}


def _run(argv, cwd=None):
    """(exit code, output and error together) of one program; a program that is not there is exit 127."""
    try:
        p = subprocess.run([str(a) for a in argv], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=_clean_env())
    except FileNotFoundError as e:
        return 127, str(e)
    return p.returncode, (p.stdout + p.stderr).strip()


def _git(repo, *args, run=_run):
    return run(["git", "-C", repo, *args])


def _same_path(a, b):
    return os.path.normcase(str(pathlib.Path(a).resolve())) == os.path.normcase(str(pathlib.Path(b).resolve()))


def venv_python(checkout):
    checkout = pathlib.Path(checkout)
    return checkout / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def job_scripts(checkout):
    """The scripts the smoke import loads: each one an enabled declared task runs from the jobs checkout, as the checkout's own
    conf/deploy/host_tasks.yaml declares them; repository paths with forward slashes."""
    checkout = pathlib.Path(checkout)
    found = set()
    declared = checkout / "conf" / "deploy" / "host_tasks.yaml"
    doc = yaml.safe_load(declared.read_text(encoding="utf-8")) if declared.is_file() else None
    for task in ((doc or {}).get("tasks") or {}).values():
        if isinstance(task, dict) and task.get("enabled") is True:
            for a in task.get("actions") or []:
                if str(a.get("command", "")).startswith("${" + JOBS_SETTING + "}"):
                    found |= {m.replace("\\", "/") for m in JOB_SCRIPT.findall(str(a.get("arguments") or ""))}
    return sorted(found)


def run_steps(checkout, steps, run=_run):
    """Run each (what, argv) of `steps` in `checkout`, in order: the last line each printed. Raises MoveFailed naming the first that failed."""
    said = []
    for what, argv in steps:
        rc, out = run(argv, cwd=checkout)
        if rc != 0:
            raise MoveFailed(f"{what} failed (exit {rc}): {out[-600:]}")
        said.append(out.splitlines()[-1] if out else f"{what}: done")
    return said


def prepare_env(checkout, run=_run):
    """The checkout's .venv from its requirements_lock.txt, the package editable, then the smoke import. Raises MoveFailed naming the step."""
    checkout = pathlib.Path(checkout)
    py = venv_python(checkout)
    steps = [] if py.is_file() else [("make the venv", ["uv", "venv", ".venv"])]
    steps += [("install the lock", ["uv", "pip", "install", "-p", py, "-r", "requirements_lock.txt"]),
              ("install the package", ["uv", "pip", "install", "-p", py, "-e", ".", "--no-deps", "--no-build-isolation"]),
              ("smoke import", [py, "-I", "-c", SMOKE, *job_scripts(checkout)])]
    return run_steps(checkout, steps, run)


def read_records(record_file):
    path = pathlib.Path(record_file)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(record_file, entry):
    path = pathlib.Path(record_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def back_target(records):
    """The commit the newest successful move came from: what `--back` moves to; a run that stayed on its commit is not a move. Refused when
    there is none."""
    for r in reversed(records):
        if r.get("outcome") == "moved" and r.get("from") != r.get("to"):
            if not r.get("from"):
                raise Refused("the newest move made the jobs checkout: there is no earlier commit to go back to")
            return r["from"]
    raise Refused("no successful move is recorded: there is nothing to go back from")


def move(source, target, ref, record_file, prepare=prepare_env, run=_run, now=None):
    """Move the jobs checkout `target`, a worktree of the repository `source`, to `ref`; record it. (entry, lines to print).
    Refused: nothing was changed. MoveFailed: the change was undone as far as it could be, and the record says how far."""
    source, target = pathlib.Path(source), pathlib.Path(target)
    if _same_path(source, target) or pathlib.Path(source).resolve() in target.resolve().parents:
        raise Refused(f"the jobs checkout {target} is the repository this runs from, or inside it: name a folder of its own")
    sha = _on_main(source, ref, run, "fetch")
    previous = None
    if target.exists() and any(target.iterdir()):
        rc, toplevel = _git(target, "rev-parse", "--show-toplevel", run=run)
        if rc != 0 or not _same_path(toplevel, target):
            raise Refused(f"{target} exists and is not a checkout of its own: move it aside or name another folder")
        common = [_git(p, "rev-parse", "--path-format=absolute", "--git-common-dir", run=run) for p in (source, target)]
        if any(c[0] != 0 for c in common) or not _same_path(common[0][1], common[1][1]):
            raise Refused(f"{target} is a checkout of another repository, not a worktree of {source}")
        previous = _clean_head(target, "jobs checkout", run)
    return _switch(source, target, sha, previous, record_file, prepare, run, now, "jobs checkout")


def move_ops(source, target, runner, ref, record_file, prepare=None, run=_run, now=None):
    """Move the ops checkout `target`, a clone of pgdt-ops, to `ref` on its origin/main; its scripts run in the venv of the jobs checkout
    `runner`. `source` is the repository this runs from, which the clone must not be or be inside. (entry, lines to print), as move()."""
    source, target, runner = pathlib.Path(source), pathlib.Path(target), pathlib.Path(runner)
    if _same_path(source, target) or source.resolve() in target.resolve().parents:
        raise Refused(f"the ops checkout {target} is the repository this runs from, or inside it: name a folder of its own")
    if not target.is_dir() or not any(target.iterdir()):
        raise Refused(f"there is no ops checkout at {target}: clone pgdt-ops there first, through governance/as_app.py "
                      "(RUNBOOK, \"The ops checkout\"); this script never clones")
    rc, toplevel = _git(target, "rev-parse", "--show-toplevel", run=run)
    if rc != 0 or not _same_path(toplevel, target):
        raise Refused(f"{target} exists and is not a checkout of its own: move it aside or name another folder")
    rc, url = _git(target, "remote", "get-url", "origin", run=run)
    if rc != 0 or not _origins()["OPS_ORIGIN"].search(url.strip()):
        raise Refused(f"{target} is not a clone of pgdt-ops: its origin is not github.com/{_origins()['OPS_ORIGIN_NAME']}")
    if not venv_python(runner).is_file():
        raise Refused(f"the jobs checkout {runner} has no venv, and the ops checkout runs in it: move the jobs checkout first")
    sha = _on_main(target, ref, run, "fetch the ops checkout through governance/as_app.py with PGDT_APP_REPO=pgdt-ops")
    previous = _clean_head(target, "ops checkout", run)
    if prepare is None:
        def prepare(checkout):
            return prepare_ops(checkout, runner, run=run)
    return _switch(source, target, sha, previous, record_file, prepare, run, now, "ops checkout")


def ops_scripts():
    return sorted(OPS_WRAPPED_SCRIPTS)


def prepare_ops(checkout, runner, run=_run):
    """The smoke import of the ops checkout's scripts in the jobs checkout `runner`'s venv, from the ops checkout. Raises MoveFailed."""
    rc, out = run([venv_python(runner), "-I", "-B", "-c", OPS_SMOKE, *ops_scripts()], cwd=pathlib.Path(checkout))
    if rc != 0:
        raise MoveFailed(f"smoke import failed (exit {rc}): {out[-600:]}")
    return [out.splitlines()[-1] if out else "smoke import: done"]


def clone_scripts(checkout, role):
    """The repository scripts the units of `role` run (user_host_units, unit_scripts), as the clone's own conf/deploy/host_tasks.yaml
    declares them; repository paths with forward slashes."""
    declared = pathlib.Path(checkout) / "conf" / "deploy" / "host_tasks.yaml"
    doc = yaml.safe_load(declared.read_text(encoding="utf-8")) if declared.is_file() else None
    found = []
    for _name, text in user_host_units(doc or {}, role).values():
        found += [s for s in unit_scripts(text) if s not in found]
    return found


def prepare_clone(checkout, role, run=_run):
    """The clone's environments from its locks (orchestration/wsl/install_linux_env.sh --env), the private data root from the private store
    (governance/data_manifest.py --restore-private), then an import of every script the role's units run, in the clone's .venv. Raises MoveFailed naming the step."""
    checkout = pathlib.Path(checkout)
    steps = [("rebuild the environments", ["bash", "orchestration/wsl/install_linux_env.sh", "--env"]),
             ("restore the private data root", [venv_python(checkout), "-I", "governance/data_manifest.py", "--restore-private"]),
             ("import the scripts", [venv_python(checkout), "-I", "-B", "-c", SMOKE, *clone_scripts(checkout, role)])]
    return run_steps(checkout, steps, run)


def move_clone(target, role, ref, record_file, prepare=None, run=_run, now=None):
    """Move the clone `target` of an ESI account to the release tag `ref` (a conf/deploy/promote.py TAG, known to the clone, its commit on
    origin/main) and record it. (entry, lines to print), as move(). Windows is refused first, before anything is read; clone_main checked `role`."""
    target = pathlib.Path(target)
    if os.name == "nt" or not target.is_dir():
        raise Refused("the clone of an ESI account is a Linux folder: this does not run on Windows" if os.name == "nt" else f"there is no clone at {target}")
    rc, toplevel = _git(target, "rev-parse", "--show-toplevel", run=run)
    if rc != 0 or not _same_path(toplevel, target):
        raise Refused(f"{target} is not a git clone of its own")
    rc, url = _git(target, "remote", "get-url", "origin", run=run)
    if rc != 0 or not _origins()["CLONE_ORIGIN"].search(url.strip()):
        name = _origins()["CLONE_ORIGIN_NAME"]
        raise Refused(f"the origin of {target} is not github.com/{name}; re-point it first: "
                      f"git -C {target} remote set-url origin git@github.com:{name}.git")
    if not _promote().TAG.fullmatch(ref or ""):
        raise Refused(f"{ref!r} is not a release tag name (conf/deploy/promote.py TAG: grid-X.Y.Z or data-platform-X.Y.Z)")
    sha = _on_main(target, f"refs/tags/{ref}", run, f"git -C {target} fetch --tags origin")
    previous = _clean_head(target, "clone", run)
    if prepare is None:
        def prepare(checkout):
            return prepare_clone(checkout, role, run=run)
    return _switch(None, target, sha, previous, record_file, prepare, run, now, "clone", extra={"role": role, "tag": ref})


def _promote():
    spec = importlib.util.spec_from_file_location("pgdt_promote", ROOT / "conf" / "deploy" / "promote.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _status(checkout, run=_run):
    """(exit code, output) of git status in `checkout`: every change and untracked file, bytecode caches left out (DERIVED)."""
    return _git(checkout, "status", "--porcelain", "--untracked-files=all", "--", *DERIVED, run=run)


def _on_main(repo, ref, run, fetch):
    """The full sha of `ref` in `repo`, refused unless it is on the repository's origin/main. `fetch` says how to fetch."""
    rc, sha = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", run=run)
    if rc != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Refused(f"{ref!r} is not a commit this repository knows ({fetch} first if it is new)")
    rc, out = _git(repo, "merge-base", "--is-ancestor", sha, MAIN_REF, run=run)
    if rc == 1:
        raise Refused(f"{sha[:10]} is not on {MAIN_REF}: the scheduled tasks run merged code only")
    if rc != 0:
        raise Refused(f"cannot tell whether {sha[:10]} is on {MAIN_REF} ({out or 'exit ' + str(rc)}): {fetch} first")
    return sha


def _clean_head(target, label, run):
    """The commit the checkout `target` is at, refused when it has a change or an untracked file."""
    rc, dirty = _status(target, run=run)
    if rc != 0 or dirty:
        raise Refused(f"the {label} has changes or untracked files; nothing was moved:\n{dirty}" if rc == 0
                      else f"git status failed in the {label}: {dirty}")
    previous = _git(target, "rev-parse", "HEAD", run=run)[1]
    if not re.fullmatch(r"[0-9a-f]{40}", previous):
        raise Refused(f"cannot read the commit the {label} is at: {previous}")
    return previous


def _switch(source, target, sha, previous, record_file, prepare, run, now, label, extra=None):
    """Put the checkout `target` at `sha` (a new locked worktree of `source` when `previous` is None), prepare it and record the outcome;
    when preparing fails, put `previous` back and prepare it again. `extra` is added to every record line."""
    stamp = (now or datetime.datetime.now(datetime.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = {"time": stamp, "checkout": str(target), "from": previous, "to": sha, **(extra or {})}
    if previous is None:
        rc, out = _git(source, "worktree", "add", "--detach", "--lock", "--reason",
                       "the jobs checkout: moved only by governance/host_tasks.py checkout", target, sha, run=run)
    else:
        rc, out = _git(target, "checkout", "--quiet", "--detach", sha, run=run)
    if rc != 0:
        _append(record_file, {**entry, "outcome": "refused by git", "detail": out[-600:]})
        raise MoveFailed(f"git could not put the {label} at {sha[:10]}: {out}")
    try:
        said = prepare(target)
    except Exception as raised:                                      # any failure here leaves the tasks on new code: undo it
        e = raised if isinstance(raised, MoveFailed) else MoveFailed(f"{type(raised).__name__}: {raised}")
        if previous is None:
            _append(record_file, {**entry, "outcome": "failed", "detail": str(e)})
            raise MoveFailed(f"{e}\nThe new jobs checkout is at {sha[:10]} without a working venv; no task should point at it yet.") from raised
        rc, out = _git(target, "checkout", "--quiet", "--detach", previous, run=run)
        try:
            if rc != 0:
                raise MoveFailed(f"git could not put {previous[:10]} back: {out}")
            prepare(target)
        except Exception as again:
            _append(record_file, {**entry, "outcome": "failed, not restored", "detail": f"{e} | restoring: {again}"})
            raise MoveFailed(f"{e}\nRestoring {previous[:10]} failed too: {again}\nThe tasks that run the {label} are broken until a move succeeds.") from again
        _append(record_file, {**entry, "outcome": "failed, restored", "detail": str(e)})
        raise MoveFailed(f"{e}\nThe {label} is back at {previous[:10]}" + (", with its venv." if label == "jobs checkout" else ".")) from raised
    entry["outcome"] = "moved"
    _append(record_file, entry)
    return entry, said


def show(target, record_file, run=_run, last=10, label="jobs checkout"):
    """Lines saying where the checkout is and the newest recorded moves; changes nothing. Only the jobs checkout has a venv of its own."""
    target = pathlib.Path(target)
    lines = []
    if not target.exists():
        lines.append(f"no {label} at {target} yet")
    else:
        rc, head = _git(target, "rev-parse", "HEAD", run=run)
        _, dirty = _status(target, run=run)
        lines.append(f"{label} at {head if rc == 0 else '(not a checkout)'}" + (", with changes" if dirty else ", clean") +
                     ("" if label != "jobs checkout" or venv_python(target).is_file() else ", no venv"))
    records = read_records(record_file)
    lines.append(f"{len(records)} recorded moves" + (f", the newest {min(last, len(records))}:" if records else ""))
    lines += [f"  {r['time']}  {(r.get('from') or '(new)')[:10]} -> {r['to'][:10]}  {r['outcome']}" for r in records[-last:]]
    return lines


def clone_main(a):
    if os.name == "nt":
        print("refused: the clone of an ESI account is a Linux folder: this does not run on Windows")
        return 2
    home = pathlib.Path.home()
    target, record_file = home.joinpath(*CLONE_PARTS), home.joinpath(*CLONE_RECORD_PARTS)
    if a.show:
        print("\n".join(show(target, record_file, label="clone")))
        return 0
    if a.back or not a.role:
        print("refused: the clone has no --back: a rollback is promote.yml rollback's deploy job (decision 0073)" if a.back else "refused: --role user|svc|prd is needed to move the clone")
        return 2
    if not shutil.which("git"):
        print("cannot move: git is not on PATH")
        return 2
    try:
        entry, said = move_clone(target, a.role, a.to, record_file)
    except Refused as e:
        print(f"refused: {e}")
        return 2
    except MoveFailed as e:
        print(f"failed: {e}")
        return 1
    print("\n".join(said))
    print(f"moved the clone from {entry['from']} to {entry['to']} (tag {entry['tag'] or 'none'}) at {entry['time']}; recorded in {record_file}")
    return 0


def checkout_main(a):
    if a.target == "clone":
        return clone_main(a)
    paths = _paths_module()
    ops = a.target == "ops"
    label = "ops checkout" if ops else "jobs checkout"
    try:
        target = pathlib.Path(paths.setting(OPS_SETTING if ops else JOBS_SETTING))
        runner = pathlib.Path(paths.setting(JOBS_SETTING)) if ops and not a.show else None     # the venv the ops checkout runs in
    except paths.Unset as e:
        print(f"cannot move: {e}")
        return 2
    state = os.environ.get("PGDT_STATE_DIR")
    if not state:
        print("cannot move: PGDT_STATE_DIR is not set for this account, and the moves are recorded there")
        return 2
    record_file = pathlib.Path(state, *(OPS_RECORD_PARTS if ops else RECORD_PARTS))
    if a.show:
        print("\n".join(show(target, record_file, label=label)))
        return 0
    for program in ("git",) if ops else ("git", "uv"):
        if not shutil.which(program):
            print(f"cannot move: {program} is not on PATH")
            return 2
    try:
        ref = back_target(read_records(record_file)) if a.back else a.to
        entry, said = move_ops(ROOT, target, runner, ref, record_file) if ops else move(ROOT, target, ref, record_file)
    except Refused as e:
        print(f"refused: {e}")
        return 2
    except MoveFailed as e:
        print(f"failed: {e}")
        return 1
    print("\n".join(said))
    print(f"moved the {label} from {entry['from'] or '(new)'} to {entry['to']} at {entry['time']}; recorded in {record_file}")
    return 0


# ---- the release's migration step (`migrate`): Flyway on each database this account owns, over 127.0.0.1


# {target: the host setting naming its pgdt_migrator DSN file}, in the order the release migrates them: db/flyway/migrate.py TARGETS' settings (a test
# holds them equal). The warehouse is always migrated; any other target only when the host sets its setting.
MIGRATE_TARGETS = {"warehouse": "PGDT_MIGRATOR_DSN_FILE", "pub": "PGDT_PUB_MIGRATOR_DSN_FILE"}
REQUIRED_TARGET = "warehouse"
MIGRATOR_SETTING = MIGRATE_TARGETS[REQUIRED_TARGET]
MIGRATOR_ROLE = "pgdt_migrator"
MIGRATE_STEPS = ("validate", "migrate", "info")                                  # in this order; the first failure stops the release
MIGRATE_HOST = "127.0.0.1"                                                        # the account migrates the database it owns, on this host
LOCK_STATE_SETTING = "PGDT_DAG_STATE_DIR"     # the state folder the account's Airflow tasks take the database lock in, when PGDT_STATE_DIR is unset
# Run as `python -I -c MIGRATE_LAUNCHER <db/flyway> --target <target> --release <step>`: migrate.py has no __main__ guard (the entry-point hook).
MIGRATE_LAUNCHER = "import sys; sys.path.insert(0, sys.argv.pop(1)); import migrate; sys.exit(migrate.main(sys.argv[1:]))"


def target_setting(target):
    """The host setting of a release target's DSN file; ValueError for a target the release does not know."""
    if target not in MIGRATE_TARGETS:
        raise ValueError(f"{target!r} is not one of {tuple(MIGRATE_TARGETS)}")
    return MIGRATE_TARGETS[target]


def migrate_argv(step, python=None, root=ROOT, target=REQUIRED_TARGET):
    """The command line of one Flyway step through db/flyway/migrate.py, the one entry point to Flyway, for one target. `--release` makes
    migrate.py add its release_flags: `validate` admits the pending migrations the release is about to apply (#552), nothing else changes."""
    if step not in MIGRATE_STEPS:
        raise ValueError(f"{step!r} is not one of {MIGRATE_STEPS}")
    target_setting(target)
    return [str(python or sys.executable), "-I", "-c", MIGRATE_LAUNCHER, str(pathlib.Path(root, "db", "flyway")), "--target", target, "--release", step]


def migrate_env(dsn_file, environ=None, home=None, target=REQUIRED_TARGET):
    """The environment of each step: the target's DSN file setting (dt/db reads it from the environment only), no other database route, the
    account's ~/.local/bin first on PATH (install_user_env.sh puts Flyway's wrapper there), and Redgate's telemetry off."""
    env = dict(os.environ if environ is None else environ)
    for name in ("DT_DB_ROLE", "DT_DSN", "DT_DB_CONTAINER"):
        env.pop(name, None)
    env[target_setting(target)] = str(dsn_file)
    local_bin = str(pathlib.Path(home or pathlib.Path.home(), ".local", "bin"))
    if local_bin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = local_bin + (os.pathsep + env["PATH"] if env.get("PATH") else "")
    env["REDGATE_DISABLE_TELEMETRY"] = "true"
    return env


def migrator_dsn(dsn_file, target=REQUIRED_TARGET):
    """The DSN in `dsn_file`, read by dt/db's one DSN-file reader (no password, user pgdt_migrator; it stops the process otherwise), refused
    unless it names MIGRATE_HOST: an account migrates only the databases it owns, on its own loopback."""
    from psycopg.conninfo import conninfo_to_dict

    from dt.db import client
    setting = target_setting(target)
    saved = os.environ.get(setting)
    os.environ[setting] = str(dsn_file)
    try:
        dsn = client.read_only_dsn(setting, MIGRATOR_ROLE)
    finally:
        if saved is None:
            os.environ.pop(setting, None)
        else:
            os.environ[setting] = saved
    if conninfo_to_dict(dsn).get("host") != MIGRATE_HOST:
        raise Refused(f"the DSN in the file {setting} names does not connect to {MIGRATE_HOST}: the release migrates only this account's "
                      "own databases, over its loopback")
    return dsn


def migrate_targets(setting):
    """[(target, its DSN file)] in MIGRATE_TARGETS' order, `setting(name)` giving a host setting's value or nothing: the warehouse always
    (Refused when its setting is unset), any other target only when its setting has a value."""
    found = []
    for target, name in MIGRATE_TARGETS.items():
        dsn_file = setting(name)
        if dsn_file:
            found.append((target, dsn_file))
        elif target == REQUIRED_TARGET:
            raise Refused(f"the host setting {name} is not set (conf/deploy/host.env.template): it names the file of {MIGRATOR_ROLE}'s DSN")
    return found


def run_migration(dsn, dsn_file, lock, run=None, say=print, target=REQUIRED_TARGET):
    """validate, migrate and info on one target, in order, under the database write lock (dt/db/lock.py: the file and the advisory lock, taken
    over `dsn`, the database migrated). 0 when all three pass; 1 at the first failure, which nothing retries."""
    target_setting(target)
    run = run or (lambda argv, env: subprocess.run(argv, cwd=ROOT, env=env, check=False).returncode)
    saved = {k: os.environ.get(k) for k in ("DT_DB_ROLE", "DT_DSN", "DT_DB_CONTAINER")}
    os.environ.pop("DT_DB_ROLE", None)
    os.environ.pop("DT_DB_CONTAINER", None)
    os.environ["DT_DSN"] = dsn                                                    # the lock's advisory half on the database Flyway migrates
    try:
        try:
            token = lock.acquire("host_tasks.py migrate", kind="writer", phase="flyway")
        except lock.LockError as e:
            say(f"failed: the database write lock: {e}")
            return 1
        try:
            env = migrate_env(dsn_file, target=target)
            for step in MIGRATE_STEPS:
                say(f"== flyway {step} ({target}, as {MIGRATOR_ROLE}, over {MIGRATE_HOST})")
                rc = run(migrate_argv(step, target=target), env)
                if rc != 0:
                    say(f"failed: flyway {step} on {target} exited {rc}; the release stops here and nothing retries "
                        "(RUNBOOK, \"Migrations through Flyway\")")
                    return 1
        finally:
            lock.release(token)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    say(f"migrated {target}: flyway validate, migrate and info passed; info above lists the applied versions")
    return 0


def migrate_main(a, lock=None, run=None):
    """Every declared target (migrate_targets): each DSN is read and accepted before any target is migrated, then the targets run in order,
    each under its own lock; the first target that fails stops the step, and no later target is run."""
    paths = _paths_module()
    try:
        targets = migrate_targets(lambda name: paths.setting(name, required=False))
    except Refused as e:
        print(f"refused: {e}")
        return 2
    state = os.environ.get("PGDT_STATE_DIR") or paths.setting(LOCK_STATE_SETTING, required=False)
    if not state:
        print(f"refused: neither PGDT_STATE_DIR nor the host setting {LOCK_STATE_SETTING} is set, and the database write lock is taken there")
        return 2
    os.environ["PGDT_STATE_DIR"] = state
    try:
        dsns = [(target, migrator_dsn(dsn_file, target=target), dsn_file) for target, dsn_file in targets]
    except Refused as e:
        print(f"refused: {e}")
        return 2
    if lock is None:
        from dt.db import lock

    def say(line):
        print(line, flush=True)

    names = [target for target, _, _ in dsns]
    say("release migration targets, in order: " + ", ".join(names))
    for i, (target, dsn, dsn_file) in enumerate(dsns):
        if run_migration(dsn, dsn_file, lock, run=run, say=say, target=target) != 0:
            say(f"failed: the release's migration stopped at {target}" + (f"; not run: {', '.join(names[i + 1:])}" if names[i + 1:] else ""))
            return 1
    return 0


# ---- the command line


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    c = sub.add_parser("compare", help="the live tasks (schtasks /query /xml ONE) against the declared file; read-only")
    c.add_argument("--file", help="read the XML from this file instead of standard input")
    c.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a placeholder's value for this run")
    c.add_argument("--declared", default=str(DECLARED), help=argparse.SUPPRESS)
    r = sub.add_parser("render", help="print the PowerShell that would register a task as declared, or a WSL unit's text; installs nothing")
    r.add_argument("task", nargs="?", help="the task name, or a WSL or user-space host unit's file name")
    r.add_argument("--all", action="store_true", help="every declared task")
    r.add_argument("--units", action="store_true", help="the bash that installs every declared WSL unit")
    r.add_argument("--system-units", action="store_true",
                   help="the bash (for sudo) that installs those units as the service account's system units")
    r.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="a unit placeholder's value for this run")
    r.add_argument("--declared", default=str(DECLARED), help=argparse.SUPPRESS)
    k = sub.add_parser("checkout", help="move the jobs checkout (PGDT_JOBS_CHECKOUT) or the ops checkout (PGDT_OPS_CHECKOUT) to a merged "
                                        "commit, or show where it is")
    k.add_argument("--target", choices=("jobs", "ops", "clone"), default="jobs",
                   help="jobs: this repository's worktree (the default); ops: the clone of pgdt-ops, run in the jobs checkout's venv; "
                        "clone: ~/pgdt/repo of an ESI account, moved to a release tag (Linux only; needs --role)")
    k.add_argument("--role", choices=tuple(HOST_ROLES), help="with --target clone: the account's role, whose units' scripts are imported")
    which = k.add_mutually_exclusive_group(required=True)
    which.add_argument("--to", metavar="COMMIT", help="a commit on that repository's origin/main: a sha, or a release tag (with --target clone, a release tag only)")
    which.add_argument("--back", action="store_true", help="the commit the newest successful move came from (not for --target clone)")
    which.add_argument("--show", action="store_true", help="where the checkout is, and the recorded moves")
    sub.add_parser("migrate", help="the release's migration step: flyway validate, migrate and info on each declared target (the warehouse; "
                                   "pgdt_pub when PGDT_PUB_MIGRATOR_DSN_FILE is set), over 127.0.0.1, under the database write lock")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.mode == "migrate":
        return migrate_main(a)
    if a.mode == "checkout":
        return checkout_main(a)
    declared = load(a.declared)
    if a.mode == "render":
        if [bool(a.task), a.all, a.units, a.system_units].count(True) != 1:
            print("name one task or WSL unit, or --all, --units or --system-units")
            return 2
        declared_units = units(declared)
        if a.task in user_host_units(declared, None):
            print(user_host_units(declared, None)[a.task][1], end="")        # declared with no placeholder: printed as it is
            return 0
        try:
            if a.system_units:
                print(render_system_units(declared, service_resolver(dict(x.split("=", 1) for x in a.set if "=" in x))), end="")
            elif a.units or a.task in declared_units:
                value = wsl_resolver(dict(x.split("=", 1) for x in a.set if "=" in x))
                print(render_units(declared, value) if a.units else expand(declared_units[a.task][1], value), end="")
            else:
                print(render(declared, sorted(declared["tasks"]) if a.all else [a.task]), end="")
        except KeyError as e:
            print(f"{e.args[0]} is not a task, a WSL unit or a user-space host unit of {DECLARED.relative_to(ROOT).as_posix()}")
            return 2
        except Unresolved as e:
            print(f"cannot render: {e}", file=sys.stderr)          # on stderr: the output may be redirected into a unit file
            return 2
        return 0
    raw = pathlib.Path(a.file).read_bytes() if a.file else sys.stdin.buffer.read()
    try:
        live = live_tasks(decode(raw))
    except ET.ParseError as e:
        print(f"the input is not task XML ({e})")
        return 2
    if not live:
        print("no task list on the input: the schtasks /query /xml call before the pipe failed or printed nothing")
        return 2
    overrides = dict(x.split("=", 1) for x in a.set if "=" in x)
    value = resolver(overrides)
    try:
        for n in declared["tasks"]:
            declared_record(declared["tasks"][n], value)
        resolve_names(declared, value)
    except Unresolved as e:
        print(f"cannot compare: {e}")
        return 2
    lines, same = compare(declared, live, value)
    what = "tasks"
    if installed_files(declared):
        what = "tasks and installed files"
        try:
            file_lines, files_same = compare_files(declared, value)
        except Unresolved as e:
            print("\n".join(lines))
            print(f"cannot compare the installed files: {e}")
            return 2
        lines, same = lines + file_lines, same and files_same
    if units(declared):
        what = what.replace(" and ", ", ") + " and WSL units"
        try:
            unit_lines, units_same = compare_units(declared, wsl_home(overrides), wsl_resolver(overrides))
        except Unresolved as e:
            print("\n".join(lines))
            print(f"cannot compare the WSL units: {e}")
            return 2
        lines, same = lines + unit_lines, same and units_same
    print("\n".join(lines))
    print(f"the live {what} are the declared ones" if same else f"the live {what} differ from the declared ones")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
