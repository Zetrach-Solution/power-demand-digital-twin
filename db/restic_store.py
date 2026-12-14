#!/usr/bin/env python3
"""restic for the small stores (decision 0071): the one wrapper every small store's backup, freshness check and restore drill goes through.

    python db/archive_warehouse.py restic <kind> [--log FILE]   # a small store (airflow; keycloak, pub on pgdt-prd) into the repository, then the retention
    python db/archive_warehouse.py restic check [--log FILE]    # the weekly integrity check: `check --read-data-subset=10%`
    python db/archive_warehouse.py restic snapshots <kind>      # the snapshots of one kind, newest last: time, id, size

The repository is local, one per account: REPOSITORY, ~/pgdt/backups/restic. restic is the binary of ~/.local/bin (RESTIC), which
orchestration/host/install_user_env.sh installs for the roles svc and prd from its pin. Every call runs restic from an argument list, with a
timeout, and no shell; the repository is named on the command line (`--repo`), which holds nothing secret.

The key is the backups' existing key, BACKUP_ENCRYPT_PASSWORD of the .env that the host setting PGDT_BACKUP_ENV_FILE names, read as
db/archive_warehouse.py reads it (read_env). It reaches restic only as RESTIC_PASSWORD in the child's environment (environment()): never on
a command line, which every account of a shared server can read in the process list, and never printed; any error text restic writes has it
cut out (archive_warehouse.run's `secret`). A RESTIC_PASSWORD_FILE, RESTIC_PASSWORD_COMMAND or RESTIC_REPOSITORY of the caller's own
environment is dropped, so the key and the repository are always these.

  - init(): `restic init`, once, when the repository has no config file yet (ensure_init: the first backup makes it);
  - backup(kind, argv): `restic backup --stdin-from-command --stdin-filename <kind>.dump --tag <kind> -- <argv>`: restic runs the dump
    command itself and reads its standard output, so no plain dump is ever written to disk, and a dump command that exits non-zero leaves
    no snapshot;
  - forget(kind, keep_daily, keep_monthly): `restic forget --tag <kind> --keep-daily N --keep-monthly M --prune`, the tool's own retention,
    one kind at a time; the numbers are db/archive_warehouse.py's KEEP_DAILY and KEEP_MONTHS, given by the caller;
  - check(): `restic check --read-data-subset=10%`: the repository's structure, and a tenth of its data read back and verified;
  - snapshots(kind): `restic snapshots --tag <kind> --json`, read into Snapshot tuples, oldest first;
  - dump_into(kind, consumer): `restic dump latest <kind>.dump --tag <kind>` streamed into the standard input of the consumer command (the
    restore drill's pg_restore), again with no plain file on disk.

Exit codes of main(): 0 done, 1 anything else, with one line saying why.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
from typing import NamedTuple

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import archive_warehouse as aw  # noqa: E402  (run, read_env, Failure, Log: the backups' one way to run a command and read the key)

from dt import paths  # noqa: E402

RESTIC = pathlib.Path.home() / ".local" / "bin" / "restic"           # install_user_env.sh backup_tools puts it there, checked against its pin
REPOSITORY = pathlib.Path.home() / "pgdt" / "backups" / "restic"     # one local repository per account
KEY_ENV = "RESTIC_PASSWORD"                                           # the one name the key reaches restic by
DROPPED_ENV = ("RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND", "RESTIC_REPOSITORY", "RESTIC_REPOSITORY_FILE")
CHECK_SUBSET = "10%"                                                  # the weekly check reads back this share of the data
TIMEOUT = {"init": 300, "backup": 3600, "forget": 3600, "check": 6 * 3600, "snapshots": 300, "dump": 3600}


class Snapshot(NamedTuple):
    id: str
    time: dt.datetime                                                 # timezone-aware, as restic records it
    size: int | None                                                  # bytes the backup read (its summary), None when restic recorded none


def stdin_filename(kind):
    """The name a kind's dump carries inside its snapshots: <kind>.dump."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", kind or ""):
        aw.stop(f"the kind {kind!r} is not a plain lower-case name")
    return f"{kind}.dump"


def read_key(env_file=None, environ=None):
    """BACKUP_ENCRYPT_PASSWORD of the .env file `env_file`, else of the one the host setting PGDT_BACKUP_ENV_FILE names (archive_warehouse.read_env).
    A missing file, setting or key raises Failure; the message never holds the key."""
    try:
        env_file = env_file or paths.setting(aw.ENV_FILE_SETTING, environ=environ)
    except paths.Unset as e:
        aw.stop(f"{e} (--env-file names another for one run)")
    key = aw.read_env(env_file).get(aw.KEY_NAME, "")
    if not key:
        aw.stop(f"{aw.KEY_NAME} is not set in {env_file}: restic has no key to open the repository with")
    return key


def environment(key, base=None):
    """The child's whole environment: the caller's (`base`, default os.environ: PATH and DOCKER_HOST for the dump command), without any other
    restic key or repository setting, and the key as RESTIC_PASSWORD."""
    env = {k: v for k, v in (os.environ if base is None else base).items() if k not in DROPPED_ENV and k != KEY_ENV}
    env[KEY_ENV] = key
    return env


class Store:
    """The repository `repository` (default REPOSITORY) opened with `key` by the restic binary `restic` (default RESTIC). `runner` is
    archive_warehouse.run's signature (the tests' to give); `base` is the environment the child's is made from."""

    def __init__(self, key, repository=None, restic=None, runner=None, base=None):
        if not key:
            aw.stop(f"no key: {aw.KEY_NAME} is empty")
        self.key = key
        self.repository, self.restic = pathlib.Path(repository or REPOSITORY), pathlib.Path(restic or RESTIC)
        self.runner = runner or aw.run
        self.base = base

    def argv(self, *args):
        return [str(self.restic), "--repo", str(self.repository), *args]

    def found(self):
        if not self.restic.is_file():
            aw.stop(f"restic was not found at {self.restic} (install_user_env.sh --role svc puts it there from its pin)")

    def run(self, args, step, what):
        self.found()
        return self.runner(self.argv(*args), TIMEOUT[step], what, secret=self.key, env=environment(self.key, self.base))

    def initialised(self):
        return (self.repository / "config").is_file()

    def init(self):
        return self.run(["init"], "init", f"restic init of {self.repository}")

    def ensure_init(self, log):
        """init() when the repository has no config file yet; True when it made one."""
        if self.initialised():
            return False
        self.init()
        log(f"restic repository made: {self.repository}")
        return True

    def backup(self, kind, argv):
        """One snapshot of the dump command `argv`'s standard output, as <kind>.dump with the tag <kind>."""
        if not argv:
            aw.stop("backup: no dump command")
        return self.run(["backup", "--stdin-from-command", "--stdin-filename", stdin_filename(kind), "--tag", kind, "--", *argv], "backup",
                        f"restic backup of {kind}")

    def forget(self, kind, keep_daily, keep_monthly):
        """The tool's own retention over the snapshots of `kind` alone, then the prune of what no snapshot needs."""
        stdin_filename(kind)
        if keep_daily < 1 or keep_monthly < 1:
            aw.stop("forget: keep at least one daily and one monthly snapshot")
        return self.run(["forget", "--tag", kind, "--keep-daily", str(keep_daily), "--keep-monthly", str(keep_monthly), "--prune"], "forget",
                        f"restic forget of {kind}")

    def check(self, subset=CHECK_SUBSET):
        return self.run(["check", f"--read-data-subset={subset}"], "check", "restic check")

    def snapshots(self, kind):
        """[Snapshot] of `kind`, oldest first, from `restic snapshots --tag <kind> --json`."""
        stdin_filename(kind)
        return parse_snapshots(self.run(["snapshots", "--tag", kind, "--json"], "snapshots", f"restic snapshots of {kind}"))

    def dump_argv(self, kind):
        return self.argv("dump", "latest", stdin_filename(kind), "--tag", kind)

    def dump_into(self, kind, consumer, timeout=TIMEOUT["dump"]):
        """Stream the newest snapshot of `kind` into the standard input of the command `consumer`: (restic's exit code, the consumer's exit code,
        restic's error text with the key cut out, the consumer's error text). No file is written."""
        self.found()
        source = subprocess.Popen(self.dump_argv(kind), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=environment(self.key, self.base))
        try:
            sink = subprocess.run(consumer, stdin=source.stdout, capture_output=True, timeout=timeout)
        finally:
            source.stdout.close()
            try:
                _, err = source.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                source.kill()
                _, err = source.communicate()
        text = (err or b"").decode("utf-8", "replace").replace(self.key, "***")
        return source.returncode, sink.returncode, " ".join(text.split())[-300:], sink.stderr.decode("utf-8", "replace")


def parse_time(text):
    """A restic time (RFC 3339 with up to nine digits of a second, `Z` or an offset) as an aware datetime."""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", text.strip())
    if not m:
        raise ValueError(f"not a restic time: {text!r}")
    frac = (m.group(2) or "")[:6].ljust(6, "0")
    zone = "+00:00" if m.group(3) == "Z" else m.group(3)
    return dt.datetime.fromisoformat(f"{m.group(1)}.{frac}{zone}")


def parse_snapshots(text):
    """[Snapshot], oldest first, from the JSON list `restic snapshots --json` prints. A list that is not restic's raises ValueError."""
    rows = json.loads(text or "[]")
    if not isinstance(rows, list):
        raise ValueError("restic snapshots --json did not print a list")
    out = []
    for r in rows:
        size = (r.get("summary") or {}).get("total_bytes_processed")
        out.append(Snapshot(str(r.get("short_id") or r["id"][:8]), parse_time(r["time"]), int(size) if size is not None else None))
    return sorted(out, key=lambda s: s.time)


def main(argv=None, stores=None, keep=None):
    """`restic <kind>`, `restic check` and `restic snapshots <kind>` of db/archive_warehouse.py. `stores` is {kind: dump argv} and `keep` is
    (keep daily, keep monthly): archive_warehouse gives both from its own constants."""
    stores = stores or {}
    ap = argparse.ArgumentParser(prog="archive_warehouse.py restic", description=__doc__.split("\n")[0])
    ap.add_argument("what", choices=[*stores, "check", "snapshots"], help="a store's kind to back up, `check`, or `snapshots`")
    ap.add_argument("kind", nargs="?", help="snapshots: the kind")
    ap.add_argument("--env-file", help=f"the .env that holds the key (default: the host setting {aw.ENV_FILE_SETTING})")
    ap.add_argument("--log", help="also append each line to this file")
    a = ap.parse_args(argv)
    if (a.what == "snapshots") != bool(a.kind):
        ap.error("a kind goes with `snapshots` and only with it")
    log = aw.Log(a.log)
    key = None
    try:
        key = read_key(a.env_file)
        store = Store(key)
        if a.what == "snapshots":
            for s in store.snapshots(a.kind):
                log(f"{s.time:%Y-%m-%d %H:%M:%S %z}  {s.id}  {'?' if s.size is None else f'{s.size:,}'} bytes")
            return 0
        if a.what == "check":
            if not store.initialised():
                aw.stop(f"the repository {store.repository} has no config file: no backup has made it yet")
            store.check()
            log(f"ok: restic check of {store.repository} with {CHECK_SUBSET} of the data read back")
            return 0
        made = store.ensure_init(log)
        store.backup(a.what, stores[a.what])
        snaps = store.snapshots(a.what)
        if not snaps:
            aw.stop(f"restic backup of {a.what} ended, but the repository holds no snapshot of it")
        store.forget(a.what, *keep)
        kept = store.snapshots(a.what)
        newest = kept[-1] if kept else snaps[-1]
        log(f"ok: {a.what} snapshot {newest.id} in {store.repository}{' (made by this run)' if made else ''}, "
            f"{'?' if newest.size is None else f'{newest.size:,}'} bytes read; forget --keep-daily {keep[0]} --keep-monthly {keep[1]} "
            f"--prune kept {len(kept)} of {len(snaps)}")
        return 0
    except Exception as e:                                          # anything unforeseen is a failure too, never a silent 0
        reason = str(e) if isinstance(e, aw.Failure) else f"unexpected {type(e).__name__}: {e}"
        if key:
            reason = reason.replace(key, "***")
        log(f"FAILED: restic {a.what}: {reason}", err=True)
        return 1
