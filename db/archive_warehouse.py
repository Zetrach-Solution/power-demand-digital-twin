#!/usr/bin/env python3
"""Nightly backup of the warehouse database: pg_dump and the cluster's roles in its container, copied out, encrypted into one 7-Zip archive.

    python db/archive_warehouse.py                       # one backup: <DT_BACKUP_DIR>/<db>_<yyyyMMdd_HHmmss>.7z
    python db/archive_warehouse.py --check               # preflight only: the .env, the key, 7-Zip, the folder, Docker, the container; writes nothing
    python db/archive_warehouse.py --log <file>          # also append every line it prints to <file> (for a run with no console)
    python db/archive_warehouse.py --container pgdt_airflow_db --database airflow --user airflow --min-bytes <n>
                                                         # Airflow's metadata database, by the same steps (pgdt-airflow-db-backup of pgdt-svc)
    python db/archive_warehouse.py --healthcheck <name>  # also ping that Healthchecks check: start, then success or fail by the exit code
    python db/archive_warehouse.py --print-key | 7zz t <archive>
                                                         # the .env's key, read by read_env as the backup reads it, for a 7-Zip test
                                                         # (the off-site copy check of pgdt-svc); refused on a terminal
    python db/archive_warehouse.py offsite [...]         # the off-site copy of the backups instead (db/archive_offsite.py; its docstring)
    python db/archive_warehouse.py devdb [...]           # the development database on ESI instead (db/dev_database.py; its docstring)
    python db/archive_warehouse.py record [...]          # the warehouse of record on ESI instead (db/dev_database.py, its profile record)
    python db/archive_warehouse.py freeze [...]          # the Windows warehouse's freeze at T0 instead (db/e13_freeze.py; its docstring)
    python db/archive_warehouse.py restic <kind>         # a small store (airflow on pgdt-svc; keycloak, pub on pgdt-prd) into the account's restic
                                                         # repository instead, then its retention (db/restic_store.py, decision 0071);
                                                         # `restic check` and `restic snapshots <kind>` too

The same program backs up Airflow's metadata database (the container pgdt_airflow_db of docker-compose.yml): --container,
--database and --user name it in place of the warehouse, and --min-bytes gives its own floor, because that database is small. The
.env still gives the key and the retention, the archive lands in the same folder as <database>_<stamp>.7z, and the retention counts
each database's archives apart by that name.

It replaces lab_database's backup/backup.ps1 and does what that script does, in the same order and with the same names:
  1. reads POSTGRES_USER, POSTGRES_DB, BACKUP_ENCRYPT_PASSWORD, BACKUP_KEEP_DAILY and BACKUP_KEEP_MONTHS from the database
     checkout's .env (`NAME=value`, trimmed, `#` lines ignored); its BACKUP_DIR is not read (the folder is a host setting, below);
  2. checks that the Docker daemon answers and the container runs, each within 60 s;
  3. runs `pg_dump -Fc` inside the container into its /tmp (a dump piped through a console is corrupted, so it is copied, not
     streamed), within 3600 s;
  4. copies it out with `docker cp` to <db>_<stamp>.dump in the run's private working copy (below), within 1800 s, and removes the
     copy in the container;
  5. encrypts it with 7-Zip (AES, file names encrypted, `-mhe=on`) into <DT_BACKUP_DIR>, opens the archive with the key (`7z t`),
     and only then removes the working copy;
  6. applies the retention of backup.ps1: the newest BACKUP_KEEP_DAILY (7) archives, and the newest of each of the last
     BACKUP_KEEP_MONTHS (12) months, by the time each file was written; nothing else of that name pattern is kept.

The roles (issue 1835: a restore on a host without them failed 333 commands with `role "X" does not exist`, among them the 12
row-level security policies on lab_data.substation_master and lab_data.estimation_run, and 302 grants). Right after pg_dump,
`pg_dumpall --globals-only --no-role-passwords` writes the cluster's roles, their memberships and settings, and its tablespaces
inside the container, by the same `docker exec` route and as the same user as pg_dump, within 600 s. It is copied out to
<db>_<stamp>.globals.sql beside the dump in the working copy (before the dump, so a failure at this step copies no plain dump out)
and goes into the same archive, so one .7z holds both; a restore runs it before pg_restore (RUNBOOK "The lab_database restore drill").
It holds no password hash: --no-role-passwords leaves every PASSWORD clause out, and a globals file that carries one anyway, or
has no CREATE ROLE, stops the backup before anything is encrypted and is removed.

What it does that backup.ps1 did not (incident of 2026-11-26: Docker was down at 02:00, no dump was written, and the task's last
result was still 0):
  - **every failure is a non-zero exit with one line saying why**: Docker unreachable or hung, the container missing or stopped,
    pg_dump, docker cp, 7-Zip or its test failing, a dump or an archive missing or under the floor (`backup.min_bytes` in
    conf/deploy/default.yaml, or --min-bytes), the new archive failing judge() (check_backup_fresh.assess_files: encrypted, and not
    under MIN_RATIO of the one before, which is what a run cut short leaves), the retention failing. Anything unexpected is a failure too;
  - no 7-Zip or no key is a failure found before anything is dumped (backup.ps1 warned and left a plain dump, exit 0): there is
    no unencrypted fallback;
  - the archive is written as `<name>.7z.partial` and renamed only after `7z t` has opened it, so the freshness check
    (governance/check_backup_fresh.py) never sees a partial archive. A failed run removes its own partial archive and nothing
    else in the folder;
  - the plain files (the dump and the roles) are written only into a private working copy, private_staging(), and removed
    whatever happens, a failed encryption included: no plain file is ever left in the backup folder. Under Linux (WSL) the
    working copy is a folder of the system's temp folder, made by tempfile.mkdtemp on the Linux filesystem, whose mode 0700 the
    kernel enforces, and the run refuses to go on when it is not 0700; it is never under the backup folder, which under WSL is
    /mnt/<drive>, where chmod is not enforced. On Windows it is <folder>/.staging_<name>/ on the backup's own drive, restricted to
    the account by icacls. db/archive_keycloak.py and db/pub/archive_pub.py stage through the same helper;
  - the retention runs only after a good archive is in place, so a failing night never deletes an older archive;
  - every external command has a timeout and runs from an argument list (no shell). On Windows each runs with
    CREATE_NO_WINDOW, so a run with no console opens no window and the exit code is the script's own.

It runs on Windows and on Linux (WSL): paths are pathlib paths, 7-Zip is found through PGDT_SEVEN_ZIP, then `7z`, `7zz` or
`7za` on PATH, then the 7-Zip folder under ProgramFiles on Windows. The .env and the folder are host settings (dt/paths.py: the
environment, else the host env file), as they are for db/pub/archive_pub.py: PGDT_BACKUP_ENV_FILE, and DT_BACKUP_DIR, the folder
governance/check_backup_fresh.py judges, so the writer and the check cannot name two folders. --env-file and --dir name others for
one run; unset, the backup stops. The folder must be absolute on the host that runs it. The container is --container, else the
deployment's database container (DT_DB_CONTAINER wins).

The key reaches 7-Zip on its standard input, never on its command line (key_stdin): on a shared server every account can read
another's command lines in the process list. `7z a -p` and `7z t` (and `7z x`, db/pub/restore_drill.py) ask for the key and read it
from standard input, on Windows as under Linux; the line is written twice, since p7zip's 7z asks again to verify when it creates an
archive and 7-Zip's own reads the first, and under POSIX the command runs in a session of its own, with no terminal to read from
instead. The key must be printable ASCII: 7-Zip decodes a key it reads by the console's code page and one on its command line
otherwise, so any other character would make an archive that the same key typed at a restore does not open. It is never printed,
and it is cut out of any 7-Zip error text.

The dead-man ping. With --healthcheck <name> (a file key of infra/terraform/healthchecks local.checks; the systemd user timer
pgdt-warehouse-backup-wsl still gives warehouse-backup-wsl, a retired check that liveness_ping answers `failed` without a call)
the run pings that check through
orchestration/liveness_ping.py's ping, the one ping function: `start` before
anything else, then a success ping after the `ok:` line or a `fail` ping after the FAILED line, as the state folder's ping wrappers do
for the jobs that do not ping themselves. The fail ping's body is the exit code and the step, never the failure text (a command's
output stays in the log). The ping's result is logged as `ping <name>: ok|failed|no url file` and never changes the exit code; a
missing ping is what the check alarms on. --check sends no ping: a preflight is not a night's backup.

Exit codes: 0 the archive is in place and opens with the key; 1 anything else.
"""
import argparse
import contextlib
import datetime as dt
import getpass
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from dt import paths  # noqa: E402  (standard library only)

if str(ROOT / "orchestration") not in sys.path:
    sys.path.append(str(ROOT / "orchestration"))                # appended: no other module of that folder can shadow a name
import liveness_ping  # noqa: E402  (standard library only; the one ping function of the alerting concern)

if str(ROOT / "governance") not in sys.path:
    sys.path.append(str(ROOT / "governance"))
import check_backup_fresh  # noqa: E402  (standard library only; the judge of the archives, run by each producer on its own new one)

STAMP = "%Y%m%d_%H%M%S"
KEY_NAME = "BACKUP_ENCRYPT_PASSWORD"
KEEP_DAILY, KEEP_MONTHS = 7, 12                        # backup.ps1's defaults when the .env sets none
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # 0 off Windows, where creationflags must be 0
SEVEN_ZIP_ENV = "PGDT_SEVEN_ZIP"
DIR_SETTING = "DT_BACKUP_DIR"                          # the host setting of the folder, which check_backup_fresh.py reads too
ENV_FILE_SETTING = "PGDT_BACKUP_ENV_FILE"              # the host setting of the .env, which db/pub/archive_pub.py reads too
TIMEOUT = {"docker version": 60, "docker inspect": 60, "pg_dump": 3600, "pg_dumpall": 600, "docker cp": 1800, "rm": 120,
           "7z a": 3600, "7z t": 1800, "icacls": 60}
STAGING = ".staging_"                                  # a run's plain working copy, .staging_<name>/: private_staging()
STAGING_ROOT = "pgdt_backup_"                          # under POSIX, the private temp folder (mkdtemp) that holds it
PRIVATE = 0o700                                        # the only mode a POSIX working copy may have
GLOBALS_SUFFIX = ".globals.sql"                        # <db>_<stamp>.globals.sql, the roles beside <db>_<stamp>.dump
PASSWORD_CLAUSE = re.compile(r"\bPASSWORD\s+'", re.IGNORECASE)   # the form a role line takes when it carries a hash
ROLE_STATEMENT = "CREATE ROLE"                         # what each role of the roles file starts with: looked for, counted and named in messages
# The small stores restic backs up (decision 0071): {kind: the dump command restic runs and reads, --stdin-from-command}; pub is added by
# main() with apply_pub's role. The retention is KEEP_DAILY and KEEP_MONTHS, the 7-Zip archives' own numbers. A dump is uncompressed (-Z 0):
# restic compresses it and deduplicates one night's against the last, which a compressed dump defeats.
RESTIC_STORES = {"airflow": ["docker", "exec", "pgdt_airflow_db", "pg_dump", "-Fc", "-Z", "0", "-U", "airflow", "airflow"],
                 "keycloak": ["docker", "exec", "pgdt-prd-kcdb", "pg_dump", "-Fc", "-Z", "0", "-U", "keycloak", "keycloak"]}
PUB_SCHEMAS = ("pub", "pub_internal", "metadata", "tenancy")   # db/pub/archive_pub.py SCHEMAS: what the publication database's backup holds


class Failure(Exception):
    """A step failed. main() prints the message as one line and returns 1."""


def stop(message):
    raise Failure(message)


class Log:
    """Prints a line, and appends it with a time to the --log file when there is one. Under pythonw there is no stdout, and the
    file is then the only record; a log that cannot be written never changes the exit code."""

    def __init__(self, path=None):
        self.path = pathlib.Path(path) if path else None

    def __call__(self, line, err=False):
        stream = sys.stderr if err else sys.stdout
        if stream is not None:
            print(line, file=stream, flush=True)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {line}\n")
            except OSError:
                pass


def run(cmd, timeout, what, cwd=None, secret=None, stdin=None, stdout=None, env=None, merge=False, feed=None):
    """Run an argument list with a timeout and no window. Not found, timed out or a non-zero exit stops the backup with a message
    naming the step; `secret` is cut out of the error text, and the arguments are never part of the message. `stdin` and `stdout`
    are open binary files for a stream that is not decoded (db/archive_keycloak.py: a tar or a dump written straight to a file, and
    a dump read back); with `stdout` given, the function returns an empty string. `env` is the command's whole environment:
    db/dev_database.py hands a password to Docker there, since any account of a shared server can read a command line in the
    process list. `feed` is bytes written to the command's standard input (the key for 7-Zip, key_stdin), in place of `stdin`;
    under POSIX the command then runs in a new session, so it has no terminal to read a key from. With `merge`, the error stream
    is returned with the output (a container's log, whose server writes to it)."""
    given = {"stdin": subprocess.DEVNULL if stdin is None else stdin} if feed is None else \
            {"input": feed, "start_new_session": os.name != "nt"}
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE if stdout is None else stdout, stderr=subprocess.STDOUT if merge else subprocess.PIPE,
                           timeout=timeout, cwd=cwd, env=env, creationflags=NO_WINDOW, **given)
    except FileNotFoundError:
        stop(f"{what}: the program {pathlib.Path(cmd[0]).name} was not found")
    except subprocess.TimeoutExpired:
        stop(f"{what} did not finish in {timeout} s and was killed (a hung Docker daemon is suspected; a hang is a failure, not a wait)")
    except OSError as e:
        stop(f"{what} could not be started: {e}")
    if r.returncode != 0:
        detail = (r.stderr or b"").decode("utf-8", "replace")
        if secret:
            detail = detail.replace(secret, "***")
        detail = " ".join(detail.split())[-300:]
        stop(f"{what} failed (exit {r.returncode})" + (f": {detail}" if detail else ""))
    return (r.stdout or b"").decode("utf-8", "replace")


def read_env(path):
    """NAME=value pairs of a .env file, parsed as backup.ps1 does. A missing file stops the backup."""
    path = pathlib.Path(path)
    if not path.is_file():
        stop(f"the .env file {path} does not exist (--env-file or the host setting {ENV_FILE_SETTING} names another)")
    out = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(r"^\s*([^#=]+)=(.*)$", line)
        if m:
            out[m.group(1).strip()] = m.group(2).strip()
    return out


def positive_int(values, name, default):
    """backup.ps1's rule: unset, empty, zero or negative means the default. A value that is not a whole number stops."""
    raw = values.get(name, "")
    if raw == "":
        return default
    try:
        n = int(raw)
    except ValueError:
        stop(f"{name}={raw!r} in the .env is not a whole number")
    return n if n > 0 else default


def find_seven_zip(environ=None):
    """PGDT_SEVEN_ZIP, then 7z, 7zz or 7za on PATH, then the 7-Zip folder under ProgramFiles (winget installs it there and does
    not touch PATH, which is how backup.ps1 once skipped encryption for months)."""
    environ = os.environ if environ is None else environ
    named = environ.get(SEVEN_ZIP_ENV)
    if named:
        found = named if pathlib.Path(named).is_file() else shutil.which(named)
        if found:
            return str(found)
        stop(f"{SEVEN_ZIP_ENV} names {named}, which is neither a file nor a program on PATH")
    candidates = [shutil.which(n) for n in ("7z", "7zz", "7za")]
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if environ.get(var):
            candidates.append(str(pathlib.Path(environ[var]) / "7-Zip" / "7z.exe"))
    for c in candidates:
        if c and pathlib.Path(c).is_file():
            return c
    stop(f"7-Zip was not found (set {SEVEN_ZIP_ENV}, or install it: winget install 7zip.7zip, apt install 7zip); there is no unencrypted fallback")


def archive_name(db, when):
    """<db>_<yyyyMMdd_HHmmss>, the stem backup.ps1 gives the dump and the archive."""
    return f"{db}_{when.strftime(STAMP)}"


def name_pattern(db):
    return re.compile(rf"^{re.escape(db)}_\d{{8}}_\d{{6}}\.(dump|7z)$")


def to_drop(files, keep_daily=KEEP_DAILY, keep_months=KEEP_MONTHS):
    """The names to delete, from (name, written time) pairs: everything but the newest `keep_daily` and the newest of each of the
    newest `keep_months` months (backup.ps1's retention, which groups by the month a file was written)."""
    newest_first = sorted(files, key=lambda f: f[1], reverse=True)
    keep = {name for name, _ in newest_first[:keep_daily]}
    month_newest = {}
    for name, when in newest_first:
        month_newest.setdefault(when.strftime("%Y-%m"), name)
    for month in sorted(month_newest, reverse=True)[:keep_months]:
        keep.add(month_newest[month])
    return [name for name, _ in newest_first if name not in keep]


def at_least(path, floor, what):
    """The size of `path`; a missing file or one under the floor stops the backup."""
    if not path.is_file():
        stop(f"{what} {path} is missing")
    size = path.stat().st_size
    if size < floor:
        stop(f"{what} {path.name} is {size:,} bytes, under the floor of {floor:,} bytes")
    return size


def check_globals(path):
    """The roles file is there, creates at least one role, and carries no password: a missing or empty file, one with no CREATE
    ROLE, or one with a PASSWORD '...' clause (a hash, which --no-role-passwords must have left out) stops the backup."""
    if not path.is_file():
        stop(f"the roles file {path} is missing")
    text = path.read_text(encoding="utf-8", errors="replace")
    if ROLE_STATEMENT not in text:
        stop(f"the roles file {path.name} has no {ROLE_STATEMENT}: a restore from it would still fail on every grant and policy")
    if PASSWORD_CLAUSE.search(text):
        stop(f"the roles file {path.name} carries a PASSWORD clause; no password hash may be written, and the file is removed")
    return text.count(ROLE_STATEMENT)


def dump_argv(container, user, db, target, schemas=(), extensions=()):
    """`pg_dump -Fc` of `db` into `target`, a path inside `container`. With `schemas`, only those schemas, the named `extensions` (a dump
    of named schemas holds no extension otherwise) and no large objects: db/dev_database.py's allowlist, where what is not named stays."""
    only = [*[f"--schema={s}" for s in schemas], *[f"--extension={e}" for e in extensions], "--no-large-objects"] if schemas else []
    return ["docker", "exec", container, "pg_dump", "-U", user, "-d", db, "-Fc", *only, "-f", target]


def globals_argv(container, user, db, target):
    """`pg_dumpall --globals-only --no-role-passwords` (the roles, with no password hash) into `target`, a path inside `container`."""
    return ["docker", "exec", container, "pg_dumpall", "-U", user, "-l", db, "--globals-only", "--no-role-passwords", "-f", target]


def settings(args, environ=None):
    """Everything a run needs, resolved in the documented order; stops on what cannot work."""
    environ = os.environ if environ is None else environ
    from dt import config
    deploy = config.deploy()
    backup = deploy.get("backup", {})
    database = deploy.get("database", {})
    try:
        env_file = args.env_file or paths.setting(ENV_FILE_SETTING, environ=environ)
        folder = pathlib.Path(args.dir or paths.setting(DIR_SETTING, environ=environ))
    except paths.Unset as e:
        stop(f"{e} (--env-file and --dir name others for one run)")
    values = read_env(env_file)
    if not folder.is_absolute():
        stop(f"the backup folder {str(folder)!r} is not an absolute path on this host (set --dir, or the host setting {DIR_SETTING})")
    container = args.container or database.get("container")
    if not container:
        stop("no container is named (--container, DT_DB_CONTAINER or database.container in conf/deploy)")
    key = values.get(KEY_NAME, "")
    if not key:
        stop(f"{KEY_NAME} is not set in {env_file}: there is no unencrypted fallback")
    floor = args.min_bytes if args.min_bytes is not None else int(backup.get("min_bytes", 0))
    if floor < 1:
        stop("the size floor must be at least 1 byte (backup.min_bytes in conf/deploy, or --min-bytes)")
    return {"user": args.user or values.get("POSTGRES_USER") or database.get("user") or "postgres",
            "db": args.database or values.get("POSTGRES_DB") or database.get("name"),       # conf/deploy names it, by the name it carries today
            "folder": folder, "container": container, "key": key, "floor": floor,
            "keep_daily": positive_int(values, "BACKUP_KEEP_DAILY", KEEP_DAILY),
            "keep_months": positive_int(values, "BACKUP_KEEP_MONTHS", KEEP_MONTHS),
            "seven": find_seven_zip(environ)}


def preflight(s):
    """The folder is writable, the daemon answers and the container runs. Nothing heavy starts before these hold."""
    try:
        s["folder"].mkdir(parents=True, exist_ok=True)
        probe = s["folder"] / ".write_probe"
        probe.write_text("x", encoding="ascii")
        probe.unlink()
    except OSError as e:
        stop(f"the backup folder {s['folder']} cannot be written: {e}")
    run(["docker", "version", "--format", "{{.Server.Version}}"], TIMEOUT["docker version"], "docker version (the Docker daemon does not answer)")
    state = run(["docker", "inspect", "--format", "{{.State.Running}}", s["container"]], TIMEOUT["docker inspect"],
                f"docker inspect {s['container']} (the container is missing or does not answer)").strip()
    if state != "true":
        stop(f"the container {s['container']} is not running (state {state or 'unknown'})")


def seven_arg(path, cwd):
    """A path as 7-Zip is given it: its bare name when it lies in `cwd`, else the whole path."""
    path = pathlib.Path(path)
    return path.name if cwd is not None and path.parent == pathlib.Path(cwd) else str(path)


def key_stdin(key):
    """The key as 7-Zip reads it from its standard input when it asks for one: the line twice (p7zip's 7z asks again to verify when it
    creates an archive; 7-Zip's own reads the first). Never its command line, which every account of a shared server can read. A key
    that is not printable ASCII raises Failure: 7-Zip decodes a key read from standard input by the console's code page, so another
    character would make an archive the same key does not open on a command line. The message never holds the key."""
    if not key or not key.isascii() or not key.isprintable():
        stop(f"the key ({KEY_NAME}) must be printable ASCII: 7-Zip reads it from its standard input by the console's code page, and "
             "an archive made with any other character would not open with the same key typed at a restore")
    return f"{key}\n{key}\n".encode("ascii")


def verify(seven, key, archive, cwd=None):
    """`7z t` of `archive` with the key on 7-Zip's standard input (key_stdin): it opens and every member checks out. A failure raises
    Failure; the key is cut out of the text."""
    run([seven, "t", seven_arg(archive, cwd)], TIMEOUT["7z t"], "7z t (the archive does not open with the key)", cwd=cwd, secret=key,
        feed=key_stdin(key))


def encrypt(seven, key, cwd, members, partial, final, floor):
    """The encrypt step: `members` (names under `cwd`) into `partial` with 7-Zip AES and encrypted file names (-mhe=on), opened with the
    key (verify), held to `floor` bytes, and only then renamed to `final`, so no reader ever sees a partial archive. The key goes to
    7-Zip on its standard input (`-p` with no value makes it ask; key_stdin), never on its command line and never into a message.
    Returns the archive's size; a failure raises Failure (or OSError) and leaves `partial` for the caller to remove.
    db/archive_keycloak.py and db/pub/archive_pub.py encrypt through it too."""
    run([seven, "a", "-t7z", "-mhe=on", "-p", seven_arg(partial, cwd), *members], TIMEOUT["7z a"], "7z a", cwd=cwd, secret=key,
        feed=key_stdin(key))
    verify(seven, key, partial, cwd)
    size = at_least(partial, floor, "the archive")
    os.replace(partial, final)
    return size


def dir_mode(path):
    """The permission bits of a folder, st_mode & 0o777."""
    return pathlib.Path(path).stat().st_mode & 0o777


def _clear_staging_leftovers(folder, leftover, log, windows):
    """Removes the working copies a killed run of this job left: <folder>/.staging_<name>/ (where Windows stages, and where every
    platform staged before), and under POSIX each <temp>/pgdt_backup_*/ of this account that holds a .staging_<name>/. `leftover`
    is a regular expression of this job's run names, so another job's working copy is never touched."""
    names = re.compile(rf"^{re.escape(STAGING)}(?:{leftover})$")
    if folder.is_dir():
        for p in sorted(folder.iterdir()):
            if p.is_dir() and names.match(p.name):
                shutil.rmtree(p)
                log(f"removed the leftover of an earlier run: {p.name}")
    if windows:
        return
    uid = getattr(os, "getuid", None)
    for top in sorted(pathlib.Path(tempfile.gettempdir()).glob(STAGING_ROOT + "*")):  # reads only: the mkdtemp folders private_staging made
        try:
            if not top.is_dir() or (uid is not None and top.stat().st_uid != uid()):
                continue
            held = [c.name for c in top.iterdir() if names.match(c.name)]
        except OSError:
            continue
        if held:
            shutil.rmtree(top)
            log(f"removed the leftover of an earlier run: {held[0]} (in {top})")


@contextlib.contextmanager
def private_staging(folder, name, leftover, log, windows=None):
    """The one place a backup writes plain files before they are encrypted: yields a new, empty working copy .staging_<name>/ that
    only this account can read, and removes it whatever happens. db/archive_warehouse.py, db/archive_keycloak.py and
    db/pub/archive_pub.py stage through it; only the encrypted archive is written into `folder`.

    Under POSIX the working copy is <temp>/pgdt_backup_<random>/.staging_<name>/: tempfile.mkdtemp in the system's temp folder
    (TMPDIR, else /tmp), on the platform's own filesystem, never under `folder` (under WSL the backup folders are /mnt/<drive>, a
    Windows drive where chmod has no effect unless it is mounted with the metadata option). Both folders must have mode 0700
    (st_mode & 0o777), read back after they are made; any other mode, or a temp folder under `folder`, refuses the run before a
    plain byte is written. On Windows (`windows`, default this host's) it is <folder>/.staging_<name>/, on the backup's own drive
    so a large dump never fills the system drive, restricted to the current account by icacls (/inheritance:r, a full-control grant
    to that account only); an icacls failure refuses the run.

    Before it is made, the leftovers of a killed run of this job (`leftover`: a regular expression of its run names) are removed.
    When the block ends normally and the working copy cannot be removed, the run fails: the archive is in place, but the plain
    copy is still on disk."""
    windows = os.name == "nt" if windows is None else windows
    folder = pathlib.Path(folder)
    _clear_staging_leftovers(folder, leftover, log, windows)
    if windows:
        folder.mkdir(parents=True, exist_ok=True)
        top = work = folder / f"{STAGING}{name}"
        work.mkdir()
    else:
        top = pathlib.Path(tempfile.mkdtemp(prefix=STAGING_ROOT))
        work = top / f"{STAGING}{name}"
    try:
        if windows:
            run(["icacls", str(work), "/inheritance:r", "/grant:r", f"{getpass.getuser()}:(OI)(CI)F"], TIMEOUT["icacls"],
                f"icacls (restricting the working copy {work} to the current account)")
        else:
            work.mkdir(mode=PRIVATE)
            resolved = top.resolve()
            if folder.resolve() in (resolved, *resolved.parents):
                stop(f"the temp folder {top} is inside the backup folder {folder}: plain files never go there (set TMPDIR to a folder of "
                     "this host's own filesystem)")
            for d in (top, work):
                if dir_mode(d) != PRIVATE:
                    stop(f"the working copy {d} has mode {dir_mode(d):o}, not {PRIVATE:o}: this filesystem does not enforce it, and the "
                         "plain files would be readable by others (set TMPDIR to a folder of this host's own filesystem)")
    except BaseException:
        shutil.rmtree(top, ignore_errors=True)
        raise
    try:
        yield work
    finally:
        shutil.rmtree(top, ignore_errors=True)
        if top.exists():
            log(f"warning: the plain working copy {work} could not be removed: remove it", err=True)
    if top.exists():
        stop(f"the plain working copy {work} could not be removed; it holds the unencrypted files: remove it")


def backup(s, log, now=None):
    """One backup into s['folder']. Returns the archive's path; any failure raises Failure."""
    folder, container, db, key, seven = s["folder"], s["container"], s["db"], s["key"], s["seven"]
    for old in folder.glob(f"{db}_*.7z.partial"):                  # what a killed run left; nothing else is touched here
        old.unlink()
        log(f"removed the partial archive of an earlier run: {old.name}")
    name = archive_name(db, now or dt.datetime.now())
    partial, final = folder / f"{name}.7z.partial", folder / f"{name}.7z"
    in_container, roles_in_container = f"/tmp/{name}.dump", f"/tmp/{name}{GLOBALS_SUFFIX}"
    log(f"backup of {db} in {container} started: {final}")
    with private_staging(folder, name, rf"{re.escape(db)}_\d{{8}}_\d{{6}}", log) as work:   # the plain files go only there
        dump, roles = work / f"{name}.dump", work / f"{name}{GLOBALS_SUFFIX}"
        try:
            run(dump_argv(container, s["user"], db, in_container), TIMEOUT["pg_dump"], "pg_dump")
            run(globals_argv(container, s["user"], db, roles_in_container), TIMEOUT["pg_dumpall"], "pg_dumpall --globals-only (the roles)")
            run(["docker", "cp", f"{container}:{roles_in_container}", str(roles)], TIMEOUT["docker cp"], "docker cp of the roles")
            role_count = check_globals(roles)
            run(["docker", "cp", f"{container}:{in_container}", str(dump)], TIMEOUT["docker cp"], "docker cp")
        finally:
            try:
                run(["docker", "exec", container, "rm", "-f", in_container, roles_in_container], TIMEOUT["rm"],
                    "removing the dump and the roles inside the container")
            except Failure as e:
                log(f"warning: {e}", err=True)
        dump_size = at_least(dump, s["floor"], "the dump")
        log(f"dump written: {dump.name} ({dump_size:,} bytes); roles written: {roles.name} ({role_count} {ROLE_STATEMENT}, no passwords)")
        try:
            size = encrypt(seven, key, work, [dump.name, roles.name], partial, final, s["floor"])
        except (Failure, OSError) as e:
            if partial.exists():
                partial.unlink()
            stop(f"{e}; the plain dump and roles are removed with the working copy, and the next run takes a new dump")
    log(f"archive written and opened with the key: {final.name} ({size:,} bytes), holding {dump.name} and {roles.name}; the plain files are removed")
    return final


def retain(s, log):
    """backup.ps1's retention over <db>_<stamp>.dump and .7z in the folder. Returns (removed, kept)."""
    pattern = name_pattern(s["db"])
    files = [(p.name, dt.datetime.fromtimestamp(p.stat().st_mtime)) for p in s["folder"].iterdir() if p.is_file() and pattern.match(p.name)]
    drop = to_drop(files, s["keep_daily"], s["keep_months"])
    for name in drop:
        (s["folder"] / name).unlink()
        log(f"  retention removed {name}")
    return len(drop), len(files) - len(drop)


def judge(folder, pattern, now=None):
    """governance/check_backup_fresh.py assess_files on the archives of `pattern` in `folder`, run by a producer once its new archive is in
    place: the newest is there, encrypted, and not under MIN_RATIO of the one before. A problem raises Failure, so the run ends with a fail
    ping and never a success one. db/pub/archive_pub.py and db/archive_keycloak.py judge theirs through it too."""
    problems = check_backup_fresh.assess_files(check_backup_fresh.archives(folder, pattern), now or dt.datetime.now(), where=str(folder))
    if problems:
        stop("; ".join(problems))


def pinger(check, log):
    """The run's dead-man ping: ping(signal, body) sends it to the Healthchecks check `check` (a file key of infra/terraform/healthchecks local.checks)
    through liveness_ping.ping and logs `ping <check>[ <signal>]: <result>`; with no check it does nothing. It never raises and never
    changes an exit code. db/archive_keycloak.py pings through it too."""
    def ping(signal="", body=""):
        if check:
            log(f"ping {check}{' ' + signal if signal else ''}: {liveness_ping.ping(check, signal=signal, body=body)}")
    return ping


def print_key(env_file, out=None):
    """--print-key: the key of `env_file`, read by read_env exactly as the backup reads it, on one line for 7-Zip's standard input, so a
    check that opens an archive (`7zz t`) uses the key the archive was made with. It is refused on a terminal, so it never lands on a
    screen, and a key the backup would refuse (unset, or not printable ASCII: key_stdin) stops it with a message that never holds it."""
    out = sys.stdout if out is None else out
    if out is None or out.isatty():
        stop("--print-key writes the key to its standard output only when that is a pipe or a file, never to a terminal")
    key = read_env(env_file).get(KEY_NAME, "")
    if not key:
        stop(f"{KEY_NAME} is not set in {env_file}")
    key_stdin(key)                                                  # the backup's own rule for a key 7-Zip reads from standard input
    out.write(f"{key}\n")
    out.flush()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["offsite"]:                                     # the off-site copy, which extends this entry point (db/archive_offsite.py)
        import archive_offsite
        return archive_offsite.main(argv[1:])
    if argv[:1] in (["devdb"], ["record"]):                         # the development database and the warehouse of record on ESI, which
        import dev_database  # extend it too: one module, a profile each (db/dev_database.py)
        return dev_database.main(argv[1:], verb=argv[0])
    if argv[:1] == ["freeze"]:                                      # the Windows warehouse's freeze at T0 (to-do E13; db/e13_freeze.py)
        import e13_freeze
        return e13_freeze.main(argv[1:])
    if argv[:1] == ["restic"]:                                      # the small stores' restic repository (db/restic_store.py, decision 0071)
        import restic_store
        sys.path.append(str(ROOT / "db" / "pub"))                   # pub's administrative role and database, named settings (decision 0023)
        import apply_pub
        pub = ["docker", "exec", "pgdt_pub_prd", "pg_dump", "-Fc", "-Z", "0", "-U", apply_pub.ADMIN, "-d", apply_pub.DATABASE,
               *(a for s in PUB_SCHEMAS for a in ("-n", s))]
        return restic_store.main(argv[1:], stores={**RESTIC_STORES, "pub": pub}, keep=(KEEP_DAILY, KEEP_MONTHS))
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="preflight only; writes nothing")
    ap.add_argument("--env-file", help=f"the database checkout's .env (default: the host setting {ENV_FILE_SETTING})")
    ap.add_argument("--dir", help=f"the backup folder (default: the host setting {DIR_SETTING})")
    ap.add_argument("--container", help="the database container (default: the deployment's, DT_DB_CONTAINER wins)")
    ap.add_argument("--database", help="the database in that container (default: POSTGRES_DB of the .env)")
    ap.add_argument("--user", help="the role pg_dump and pg_dumpall run as inside the container (default: POSTGRES_USER of the .env)")
    ap.add_argument("--min-bytes", type=int, help="the size floor of the dump and the archive (default: backup.min_bytes in conf/deploy)")
    ap.add_argument("--log", help="also append each line to this file")
    ap.add_argument("--healthcheck", help="the Healthchecks check this run pings: start, then success or fail (a file key of infra/terraform/healthchecks local.checks)")
    ap.add_argument("--print-key", action="store_true", help="print the .env's key for 7-Zip's standard input (to a pipe or a file only) and stop")
    args = ap.parse_args(argv)
    if args.print_key:
        try:
            print_key(args.env_file or paths.setting(ENV_FILE_SETTING))
        except (Failure, paths.Unset) as e:
            print(f"FAILED: --print-key: {e}", file=sys.stderr)
            return 1
        return 0
    log = Log(args.log)
    for stream in (sys.stdout, sys.stderr):                          # a cp932 console must not turn a path into a crash
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ping = pinger(None if args.check else args.healthcheck, log)
    ping("start")
    step, s = "the preflight", {}
    try:
        s = settings(args)
        preflight(s)
        if args.check:
            log(f"ok: {s['container']} is running, 7-Zip is at {s['seven']}, the key is set, {s['folder']} is writable; nothing was written")
            return 0
        step = "the backup"
        final = backup(s, log)
        step = f"the check of the archive {final.name} (it stays in place; the retention did not run)"
        judge(s["folder"], name_pattern(s["db"]))
        step = f"the retention (the archive {final.name} is in place)"
        removed, kept = retain(s, log)
    except Exception as e:                                          # anything unforeseen is a failure too, never a silent 0
        reason = str(e) if isinstance(e, Failure) else f"unexpected {type(e).__name__}: {e}"
        if s.get("key"):
            reason = reason.replace(s["key"], "***")                # whatever a command echoed, the key is never printed
        log(f"FAILED: {step}: {reason}", err=True)
        ping("fail", body=f"exit 1: {step}")
        return 1
    log(f"ok: {final} ({final.stat().st_size:,} bytes); retention removed {removed}, kept {kept}")
    ping()
    return 0


if __name__ == "__main__":
    sys.exit(main())
