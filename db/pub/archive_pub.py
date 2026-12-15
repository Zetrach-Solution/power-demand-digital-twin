#!/usr/bin/env python3
"""Nightly backup of the publication database (pgdt_pub): one encrypted 7z archive per run, the newest 14 kept.

    python db/pub/archive_pub.py            # take a backup into <DT_PUB_BACKUP_DIR>/pgdt_pub_YYYYMMDD_HHMMSS.7z
    python db/pub/archive_pub.py --check    # preflight only: Docker, the container, 7-Zip, the key and the folder; writes nothing

What the archive holds (opened with the key, `7z e`): `pgdt_pub_<stamp>.dump` (pg_dump -Fc of the schemas pub, pub_internal, metadata, tenancy and scenario: the set
db/pub/restore_check.py uses; the image's PostGIS schemas are not content), `roles.sql` (CREATE ROLE for each role named in db/pub/grants.yml, no passwords: a role lives
outside a database dump and the passwords are set out of band) and `manifest.json` (the stamp, the source container and image, the dump's size and sha256, the schemas, the
roles and the migrations applied, `version|sha256`, apply_pub.applied: Flyway's above its baseline as `version|`). How to restore it: RUNBOOK.md ("The publication database backup").

The method is the lab_database one (lab_database/backup/backup.ps1): 7-Zip AES with encrypted file names (`-mhe=on`), the password BACKUP_ENCRYPT_PASSWORD read from the .env of
the lab_database checkout (the file the host setting PGDT_BACKUP_ENV_FILE names; the value is never printed or written anywhere), the archive proved with `7z t` before anything plain is
removed, all through archive_warehouse.encrypt, which hands 7-Zip the key on its standard input and never on its command line (archive_warehouse.key_stdin), and the plain files exist only in a private working copy that is deleted whatever happens: archive_warehouse.private_staging, the one
place the backups write plain files (under Linux a folder of the system's temp folder whose mode 0700 is read back, never the backup folder, and the run
refuses when it is not 0700; on Windows <folder>/.staging_<name>/ restricted to the account by icacls). Unlike that script it has no unencrypted fallback: no 7-Zip or no key is a failure
with no file left behind. The archive is written under a temporary name and renamed only after it has been tested, so the freshness check never sees a partial file.

Every external call has a timeout and a failure is a non-zero exit, so a dead Docker daemon fails loudly instead of waiting for the scheduler to cut it off. It refuses any
container not named pgdt_pub*, and it only reads the database.

The folder and the key file are host settings (dt/paths.py: the environment, else the host env file): DT_PUB_BACKUP_DIR, the folder that
governance/check_backup_fresh.py judges too, and PGDT_BACKUP_ENV_FILE. --dir and --env-file name others for one run. Unset, the backup stops.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import apply_pub  # noqa: E402

sys.path.insert(0, str(HERE.parents[1]))
from dt import paths  # noqa: E402  (standard library only)

sys.path.insert(0, str(HERE.parent))
from archive_warehouse import Failure, encrypt, judge, key_stdin, private_staging  # noqa: E402, F401  (plain files only there; the encryption; the judge; key_stdin for restore_drill)
from archive_warehouse import find_seven_zip as warehouse_seven_zip  # noqa: E402  (the backups' one 7-Zip lookup)

DIR_SETTING = "DT_PUB_BACKUP_DIR"        # the host setting of the backup folder
KEY_FILE_SETTING = "PGDT_BACKUP_ENV_FILE"  # the host setting of the lab_database .env that holds the key
KEY_NAME = "BACKUP_ENCRYPT_PASSWORD"
SCHEMAS = ("pub", "pub_internal", "metadata", "tenancy", "scenario")
KEEP = 14
ARCHIVE = re.compile(r"^pgdt_pub_\d{8}_\d{6}\.7z$")
STAMP = "%Y%m%d_%H%M%S"
RUN_NAMES = r"(?:pgdt_pub_)?\d{8}_\d{6}"   # the working copies of this backup: .staging_pgdt_pub_<stamp>/, and .staging_<stamp>/ of the layout before


class BackupStop(SystemExit):
    """A step failed; nothing is left behind and the exit code is not zero."""


def stop(message):
    raise BackupStop(f"backup stopped: {message}")


def run(cmd, timeout, what, stdout=None, stdin=None, secret=False, feed=None):
    """Run a command with a timeout. A failure or a timeout stops the backup; the message names the step, and never the error text of a command that is handed the key.
    `feed` is bytes for the command's standard input in place of `stdin` (the key for 7-Zip, key_stdin: db/pub/restore_drill.py's `7z x`); under POSIX the command then runs in a
    new session, with no terminal to read a key from."""
    pipes = {"capture_output": True} if stdout is None else {"stdout": stdout, "stderr": subprocess.PIPE}
    given = {"stdin": stdin} if feed is None else {"input": feed, "start_new_session": os.name != "nt"}
    try:
        r = subprocess.run(cmd, timeout=timeout, **pipes, **given)
    except subprocess.TimeoutExpired:
        stop(f"{what} did not finish in {timeout} s (a dead daemon is suspected: this is a failure, not a wait)")
    if r.returncode != 0:
        detail = "" if secret else ": " + (r.stderr or b"").decode("utf-8", "replace").strip()[-500:]
        stop(f"{what} failed (exit {r.returncode}){detail}")
    return r.stdout


def read_password(env_file):
    """BACKUP_ENCRYPT_PASSWORD from a .env file, parsed as backup.ps1 does (`NAME=value`, trimmed, `#` lines ignored). Stops when it is missing or empty."""
    path = pathlib.Path(env_file)
    if not path.is_file():
        stop(f"the key file {path} does not exist (the host setting {KEY_FILE_SETTING} names another)")
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([^#=]+)=(.*)$", line)
        if m and m.group(1).strip() == KEY_NAME and m.group(2).strip():
            return m.group(2).strip()
    stop(f"{KEY_NAME} is not set in {path}: there is no unencrypted fallback")


def find_seven_zip():
    """7-Zip as every backup finds it (archive_warehouse.find_seven_zip): PGDT_SEVEN_ZIP, then 7z, 7zz (7-Zip's own Linux build, which
    orchestration/host/install_user_env.sh puts in ~/.local/bin for the accounts that take backups) or 7za on PATH, then the 7-Zip folder under
    ProgramFiles. None found stops the backup: there is no unencrypted fallback."""
    try:
        return warehouse_seven_zip()
    except Failure as e:
        stop(str(e))


def roles_sql(grants_path=HERE / "grants.yml"):
    """CREATE ROLE statements for the roles named in grants.yml, in its order. No passwords: they are set out of band after a restore."""
    spec = yaml.safe_load(pathlib.Path(grants_path).read_text(encoding="utf-8"))["roles"]
    lines = ["-- Roles of the publication database, from db/pub/grants.yml. No passwords: set them after the restore (ALTER ROLE ... PASSWORD ...)."]
    for role, s in spec.items():
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", role):
            stop(f"role name {role!r} in grants.yml is not a plain identifier")
        lines.append(f"CREATE ROLE {role} {'LOGIN' if s.get('login') else 'NOLOGIN'};")
    return "\n".join(lines) + "\n"


def to_delete(names, keep=KEEP):
    """The archives beyond the newest `keep` (by the stamp in the name). Only names of the pattern pgdt_pub_YYYYMMDD_HHMMSS.7z are ever considered."""
    if keep < 1:
        stop("--keep must be at least 1")
    mine = sorted((n for n in names if ARCHIVE.fullmatch(n)), reverse=True)
    return mine[keep:]


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def preflight(container, seven, password_file, folder):
    """The folder is writable (first, as archive_warehouse.preflight: a folder that cannot be written is one line, never a traceback), the
    daemon answers, the container runs and the key is set."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write_probe"
        probe.write_text("x", encoding="ascii")
        probe.unlink()
    except OSError as e:
        stop(f"the backup folder {folder} cannot be written: {e}")
    run(["docker", "version", "--format", "{{.Server.Version}}"], 60, "docker version")
    state = run(["docker", "inspect", "--format", "{{.State.Running}}", container], 60, f"docker inspect {container}").decode().strip()
    if state != "true":
        stop(f"container {container} is not running")
    read_password(password_file)
    return seven


def dump_to(container, target):
    args = ["docker", "exec", container, "pg_dump", "-U", apply_pub.ADMIN, "-d", apply_pub.DATABASE, "-Fc", "-Z", "6"]
    for s in SCHEMAS:
        args += ["-n", s]
    with open(target, "wb") as f:
        run(args, 1800, "pg_dump", stdout=f)
    if target.stat().st_size == 0:
        stop("pg_dump wrote an empty file")
    with open(target, "rb") as f:                                           # the table of contents must read back, with every schema of SCHEMAS the source holds in it
        toc = run(["docker", "exec", "-i", container, "pg_restore", "-l"], 300, "pg_restore -l", stdin=f).decode("utf-8", "replace")
    missing = [s for held in [apply_pub.psql(container, "SELECT nspname FROM pg_namespace", read_only=True).split()] for s in SCHEMAS if s in held and not re.search(rf"\bSCHEMA - {s}\b", toc)]  # scenario: not there before its migration
    if missing:
        stop(f"the dump's table of contents has no schema {', '.join(missing)}")


def say(line, err=False):
    """A line for private_staging, printed as the rest of this program prints."""
    print(line, file=sys.stderr if err else sys.stdout)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dir", default="", help=f"default: the host setting {DIR_SETTING}")
    ap.add_argument("--env-file", default="", help=f"default: the host setting {KEY_FILE_SETTING}")
    ap.add_argument("--keep", type=int, default=KEEP)
    args = ap.parse_args(argv)
    container = apply_pub.container()
    try:
        folder = pathlib.Path(args.dir or paths.setting(DIR_SETTING))
        env_file = args.env_file or paths.setting(KEY_FILE_SETTING)
    except paths.Unset as e:
        stop(str(e))
    seven = find_seven_zip()
    if args.keep < 1:
        stop("--keep must be at least 1")
    preflight(container, seven, env_file, folder)
    if args.check:
        print(f"ok: container {container} is running, 7-Zip is at {seven}, the key is set, {folder} is writable; nothing was written")
        return 0
    password = read_password(env_file)
    for old in folder.glob("pgdt_pub_*.7z.partial"):         # what a killed run left; its working copy goes in private_staging; nothing else is touched
        old.unlink()
        print(f"removed the leftover of an earlier run: {old.name}")
    stamp = dt.datetime.now().strftime(STAMP)
    name = f"pgdt_pub_{stamp}"
    partial = folder / f"{name}.7z.partial"
    final = folder / f"{name}.7z"
    try:
        with private_staging(folder, name, RUN_NAMES, say) as staging:     # the plain files go only there, and it is removed whatever happens
            try:
                dump = staging / f"{name}.dump"
                dump_to(container, dump)
                migrations = [f"{v}|{h}" for v, h in sorted(apply_pub.applied(container).items())]
                image = run(["docker", "inspect", "--format", "{{.Config.Image}}", container], 60, "docker inspect").decode().strip()
                (staging / "roles.sql").write_text(roles_sql(), encoding="utf-8")
                manifest = {"stamp": stamp, "container": container, "image": image, "database": apply_pub.DATABASE, "schemas": list(SCHEMAS), "dump": dump.name,
                            "dump_bytes": dump.stat().st_size, "dump_sha256": sha256_of(dump),
                            "roles": list(yaml.safe_load((HERE / "grants.yml").read_text(encoding="utf-8"))["roles"]), "migrations": migrations}
                (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
                encrypt(seven, password, staging, sorted(p.name for p in staging.iterdir()), partial, final, 1)   # opened with the key, then renamed
            except BaseException:
                if partial.exists():
                    partial.unlink()
                raise
    except Failure as e:                                       # the working copy could not be made private or removed, or 7-Zip failed
        stop(str(e))
    try:
        judge(folder, ARCHIVE)                                 # a non-zero exit: the unit sends fail, never success
    except Failure as e:
        stop(f"{e}; the archive {final.name} stays in place, the retention did not run")
    removed = to_delete([p.name for p in folder.iterdir()], args.keep)
    for old in removed:
        (folder / old).unlink()
    print(f"ok: {final} ({final.stat().st_size:,} bytes, dump {manifest['dump_bytes']:,} bytes, {len(manifest['migrations'])} migrations); kept {args.keep}, removed {len(removed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
