#!/usr/bin/env python3
"""Backup of one gateway stack's Keycloak: nightly for the members' site, and by hand before a change to the gateway (G14; issue 1855).

    python db/archive_keycloak.py <stack>                   # one backup: <DT_KEYCLOAK_BACKUP_DIR>/<stack>-<UTC stamp>.7z, then the retention
    python db/archive_keycloak.py <stack> --check           # preflight only: Docker, the containers, their mounts, the folder, 7-Zip, the key,
                                                            #   and the newest archive of <stack> opened with the key; writes nothing
    python db/archive_keycloak.py <stack> --dest <folder>   # another folder for one run
    python db/archive_keycloak.py <stack> --env-file <file> # another .env for the key, for one run
    python db/archive_keycloak.py <stack> --log <file>      # also append every line it prints to <file> (for a run with no console)
    python db/archive_keycloak.py <stack> --healthcheck <name>   # also ping that Healthchecks check: start, then success or fail by the exit code

The scheduled runs: on ESI, the production account's timer pgdt-prd-keycloak-backup of conf/deploy/host_tasks.yaml (prd_host_timers) runs
`prd --log ~/pgdt/logs/archive_keycloak.log` nightly at 01:45 into its own folder, and its unit pings the check keycloak-backup-prd (start,
then success or fail by the unit's result). A backup by
hand before a gateway change is the same command without --log and --healthcheck, into the same folder, encrypted the same way and counted by the same retention
(decision 0053, which amends 0052 point 6).

<stack> is a committed identity of conf/gateway/env/ (drill, lan, members, prd, staging). Its file names the compose project, the Keycloak
volume and the compose file; the compose file's Keycloak service says which store it uses (KC_DB: dev-file or postgres) and, for
Postgres, the database service, the database and the user. Nothing about a stack is written here, so a new identity needs no change.
The containers are found by their compose labels (project and service), never by a name built in code; the production units of ESI,
which compose does not start, carry the labels of their identity prd for this reason.

What it reads (it changes no running configuration and stops nothing):
  * a logical export through the admin API, by `docker exec` of kcadm.sh in the Keycloak container, signed in with the container's own
    bootstrap variables (the pattern invite.sh used): the realm, its clients, groups, users and each user's groups, as JSON. Password
    hashes are NOT in this export (the admin API does not return them);
  * for a stack on the embedded file store (KC_DB dev-file): a tar of the Keycloak volume, read through a READ-ONLY mount. A helper
    container is created (never started) from the running Keycloak container's own image, with the volume mounted read-only at
    /opt/keycloak/data and no other mount and no network; `docker cp` streams that folder out of the helper as a tar, and the helper
    is removed. The tar holds the password hashes and the realm keys, so it is the file that makes a restore complete. It is read
    while Keycloak runs; the embedded database is crash-safe but a copy of a live file is not guaranteed consistent, and the JSON
    export is the consistent half;
  * for a stack on Postgres: pg_dump -Fc of Keycloak's database, streamed out of the database container by `docker exec`, which is
    consistent.

Why the helper (issue 1855): the Keycloak container itself bind-mounts the repository's realm file at /opt/keycloak/data/import/.
`docker cp` from that container walks into the bind mount, so when the bind's source is gone from the host (the retired dry-run
stack, 2026-11-25) the copy fails, although the volume is whole. Nothing here copies from a container that has a bind mount. Each bind
mount of the Keycloak container is still looked at: one whose source is not found on this host is named in a warning and in the
manifest, and in the failure line if a later step fails. The realm file is in the repository; the backup does not need it.

Where it writes: one encrypted archive <dest>/<stack>-<UTC stamp>.7z, with <dest> from --dest or the host setting DT_KEYCLOAK_BACKUP_DIR
(dt/paths.py); it must be an absolute path outside every git repository. The plain working copy .staging_<stack>-<stamp>/ is made by
archive_warehouse.private_staging, the one place the backups write plain files: readable by the current account only before anything
is written into it, and removed whatever happens (on Windows <dest>/.staging_<stack>-<stamp>/ restricted by icacls; under Linux a
folder of the system's temp folder whose mode 0700 is read back, never under <dest>, and the run refuses when it is not 0700).
Its files, which the archive holds: realm.json, clients.json, groups.json, users.json,
memberships.json, and data.tar (file store) or keycloak.dump (Postgres), plus manifest.json (names, sizes, sha256, counts, the volume
and the bind mounts; no secret).

The encryption is the warehouse backup's step, archive_warehouse.encrypt: 7-Zip AES with encrypted file names (-mhe=on) and the key
BACKUP_ENCRYPT_PASSWORD from the .env the host setting PGDT_BACKUP_ENV_FILE names (--env-file names another for one run), the key the
warehouse and publication backups use. The archive is written as <name>.7z.partial, opened with the key (`7z t`), and only then
renamed into <dest>, so the freshness check never sees a partial archive; only after that is the working copy removed. No 7-Zip or no key is a
failure found before anything is read from Keycloak: there is no unencrypted fallback. The key reaches 7-Zip on its standard input,
never on its command line (archive_warehouse.key_stdin), as it does for the other two backups; it is never printed, and it is cut out
of any error text. 7-Zip is found as the warehouse backup
finds it (archive_warehouse.find_seven_zip).

Checked before it finishes: every file is non-empty, the JSON parses, the realm is `pgdt`, the tar opens and holds the embedded
database (h2/keycloakdb.mv.db), the dump has a table of contents with tables (pg_restore -l), and the archive opens with the key. A
failed check removes the working copy and any partial archive. A run starts by removing what a killed run of this stack left (its
working copies, by private_staging, and its <stack>-<stamp>.7z.partial); nothing else is touched, and the plain backup folders <stack>-<stamp>/ of the
version before encryption are neither counted nor removed.

The retention, after the new archive is in place: the warehouse backup's rule (archive_warehouse.to_drop, with its defaults KEEP_DAILY 7
and KEEP_MONTHS 12) over this stack's archives <stack>-<stamp>.7z, by the time each was written: the newest 7, and the newest of each of
the newest 12 months; every other one is removed. A backup taken by hand counts as one of them, so a pre-change copy that must outlive
the week is copied elsewhere. A failing night never removes an older archive, because the retention runs only after the new one is in place.

The dead-man ping. With --healthcheck <name> (a file key of infra/terraform/healthchecks local.checks; no scheduled unit gives a live one: pgdt-prd's unit pings its own)
the run pings that check through archive_warehouse.pinger, which calls orchestration/liveness_ping.py's ping, the one ping function:
`start` before anything else, then a success ping after the `ok:` line or a `fail` ping after the FAILED line. The fail ping's body
is the exit code and the step, never the failure text. The ping's result is logged and never changes the exit code. --check sends
no ping: a preflight is not a night's backup.

It follows db/archive_warehouse.py, the warehouse's backup, and uses its run(), Failure, stop(), Log, read_env(), find_seven_zip(),
encrypt(), verify(), pinger() and to_drop(): every failure is exit 1 with one line `FAILED: <step>: <what failed, and Docker's own
message>`, and every external command has a timeout and runs from an argument list. It does not restore anything; a restore is a
separate, reviewed step.

Exit codes: 0 the archive is in place and opens with the key and the retention ran (or, with --check, the preflight held and the
newest archive, if any, opens); 1 anything else, the retention included (its FAILED line says the new archive is in place).
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys
import tarfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "db"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from archive_warehouse import (  # noqa: E402
    ENV_FILE_SETTING,
    KEEP_DAILY,
    KEEP_MONTHS,
    KEY_NAME,
    STAGING,
    Failure,
    Log,
    encrypt,
    find_seven_zip,
    judge,
    pinger,  # (the canonical backup's helpers)
    private_staging,
    read_env,
    run,
    stop,
    to_drop,
    verify,
)

from dt import paths  # noqa: E402  (standard library only)

GATEWAY = ROOT / "conf" / "gateway"
DIR_SETTING = "DT_KEYCLOAK_BACKUP_DIR"
REALM = "pgdt"
DATA = "/opt/keycloak/data"                            # where the Keycloak image keeps its file store
EMBEDDED_DB = "h2/keycloakdb.mv.db"                    # the embedded database, under DATA
KCADM = "/opt/keycloak/bin/kcadm.sh"
SIGN_IN = ('KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" ' + KCADM + " config credentials --server http://localhost:8080/auth "
           '--realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME"')
HELPER_LABEL = "pgdt.purpose=keycloak-backup"
TIMEOUT = {"docker version": 60, "docker ps": 60, "docker inspect": 60, "kcadm": 120, "docker create": 120, "docker cp": 1800,
           "docker rm": 120, "pg_dump": 1800, "pg_restore": 600}
INSPECT = '{"running":{{json .State.Running}},"image":{{json .Image}},"mounts":{{json .Mounts}}}'   # no environment: it holds the admin password
MOUNTED_DRIVE = re.compile(r"^(?:/run/desktop/mnt/host|/mnt)/([A-Za-z])(/.*)?$")   # how Docker Desktop, or WSL, names a folder of a Windows drive
DRIVE_PATH = re.compile(r"^([A-Za-z]):[\\/](.*)$")                          # a Windows drive path, either slash; Docker reports a bind so when the stack was started from Windows


MANIFEST = "manifest.json"                             # written last into the working copy, and archived with it


def stacks(gateway=GATEWAY):
    """The committed identities: the names of conf/gateway/env/*.env."""
    return sorted(p.stem for p in (gateway / "env").glob("*.env"))


def stack_settings(name, gateway=GATEWAY):
    """What a stack is, from its identity file and its compose file. Stops on what cannot be read or is not a known store."""
    ident_file = gateway / "env" / f"{name}.env"
    if not ident_file.is_file():
        stop(f"no identity file {ident_file} (the stacks are {', '.join(stacks(gateway))})")
    ident = paths.parse(ident_file.read_text(encoding="utf-8-sig"))
    project, volume = ident.get("GATEWAY_PROJECT"), ident.get("KEYCLOAK_VOLUME")
    if not project or not volume:
        stop(f"{ident_file.name} names no GATEWAY_PROJECT or no KEYCLOAK_VOLUME")
    compose_file = gateway / ident.get("GATEWAY_COMPOSE_FILE", "compose.yaml")
    try:
        env = yaml.safe_load(compose_file.read_text(encoding="utf-8"))["services"]["keycloak"]["environment"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
        stop(f"the Keycloak service of {compose_file.name} cannot be read: {type(e).__name__}: {e}")
    s = {"stack": name, "project": project, "volume": volume, "compose": compose_file.name, "kc_db": env.get("KC_DB")}
    if s["kc_db"] == "dev-file":
        s["store"] = "file"
    elif s["kc_db"] == "postgres":
        s.update(store="postgres", db_service=env.get("KC_DB_URL_HOST"), db=env.get("KC_DB_URL_DATABASE"), db_user=env.get("KC_DB_USERNAME"))
        if not all((s["db_service"], s["db"], s["db_user"])):
            stop(f"{compose_file.name} sets KC_DB postgres without KC_DB_URL_HOST, KC_DB_URL_DATABASE and KC_DB_USERNAME")
    else:
        stop(f"{compose_file.name} sets KC_DB to {s['kc_db']!r}, a store this backup does not know (dev-file or postgres)")
    return s


def host_path(source, windows=None):
    """A path of a Windows drive as this host reads it: a bind mount's source as Docker reports it, or a folder that a host setting of a
    WSL account names. Docker Desktop's /run/desktop/mnt/host/<drive>/... and WSL's /mnt/<drive>/... become <drive>:/... on Windows, and
    /mnt/<drive>/..., where WSL mounts that drive, under Linux (a run there would otherwise report the bind of the realm file missing). A
    Windows drive path (<drive>:\\... or <drive>:/..., which Docker reports when the compose stack was started from Windows) is left as it
    is on Windows and becomes /mnt/<drive>/... with forward slashes under Linux. Any other path (a UNC or a relative one included) is
    returned unchanged. `windows` defaults to this host's."""
    on_windows = os.name == "nt" if windows is None else windows
    m = MOUNTED_DRIVE.fullmatch(source)
    if m:
        if on_windows:
            return f"{m.group(1).upper()}:{m.group(2) or '/'}"
        return f"/mnt/{m.group(1).lower()}{m.group(2) or ''}"
    m = DRIVE_PATH.match(source)
    if m and not on_windows:
        return f"/mnt/{m.group(1).lower()}/{m.group(2).replace(chr(92), '/')}"
    return source


def bind_mounts(mounts, exists=os.path.exists):
    """[{destination, source, found}] for each bind mount: `found` is False when its source is not on this host."""
    out = []
    for m in mounts or []:
        if m.get("Type") == "bind":
            source = host_path(str(m.get("Source", "")))
            out.append({"destination": m.get("Destination"), "source": source, "found": bool(exists(source))})
    return out


def find_container(project, service):
    """The one container of the compose service, found by its labels."""
    names = run(["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={project}",
                 "--filter", f"label=com.docker.compose.service={service}", "--format", "{{.Names}}"],
                TIMEOUT["docker ps"], f"docker ps (looking for the {service} container of {project})").split()
    if len(names) != 1:
        stop(f"the project {project} has {len(names)} containers of the service {service} ({', '.join(names) or 'none'}); one is needed")
    return names[0]


def inspect(container):
    """{running, image, mounts} of a container, read without its environment."""
    out = run(["docker", "inspect", "--format", INSPECT, container], TIMEOUT["docker inspect"], f"docker inspect {container}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        stop(f"docker inspect {container} gave no readable answer: {e}")


def preflight(s, log):
    """The daemon answers, the containers run, the volume is the identity's. Records the bind mounts; one with no source is a warning."""
    run(["docker", "version", "--format", "{{.Server.Version}}"], TIMEOUT["docker version"], "docker version (the Docker daemon does not answer)")
    s["keycloak"] = find_container(s["project"], "keycloak")
    kc = inspect(s["keycloak"])
    if kc.get("running") is not True:
        stop(f"the container {s['keycloak']} is not running: the admin API export needs it")
    s["image"] = kc.get("image")
    s["binds"] = bind_mounts(kc.get("mounts"))
    for b in s["binds"]:
        if not b["found"]:
            log(f"warning: the bind source {b['source']} of {s['keycloak']} (mounted at {b['destination']}) is missing on this host; "
                f"the backup does not read it", err=True)
    if s["store"] == "file":
        at_data = [m for m in kc.get("mounts") or [] if m.get("Destination") == DATA]
        if not at_data or at_data[0].get("Type") != "volume":
            stop(f"{s['keycloak']} has no volume at {DATA}, so there is no file store to back up")
        if at_data[0].get("Name") != s["volume"]:
            stop(f"{s['keycloak']} mounts the volume {at_data[0].get('Name')} at {DATA}, not {s['volume']}, the one {s['stack']}.env names")
    else:
        s["db_container"] = find_container(s["project"], s["db_service"])
        if inspect(s["db_container"]).get("running") is not True:
            stop(f"the database container {s['db_container']} is not running")


def missing_binds(s):
    return [b for b in s.get("binds", []) if not b["found"]]


def kc_get(container, path, *args):
    what = f"reading {path} from the admin API (kcadm get in {container})"
    out = run(["docker", "exec", container, KCADM, "get", path, *args], TIMEOUT["kcadm"], what)
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        stop(f"{what}: the answer is not JSON ({e})")


def logical_export(container, folder, log):
    """The realm, clients, groups, users and memberships as JSON files. Returns their counts."""
    run(["docker", "exec", container, "bash", "-c", SIGN_IN], TIMEOUT["kcadm"],
        f"signing in to the admin API in {container} (kcadm config credentials, as the bootstrap admin)")
    try:
        realm = kc_get(container, f"realms/{REALM}")
        clients = kc_get(container, "clients", "-r", REALM, "-q", "max=10000")
        groups = kc_get(container, "groups", "-r", REALM, "-q", "max=10000")
        users = kc_get(container, "users", "-r", REALM, "-q", "max=10000")
        memberships = {u["id"]: [g["path"] for g in kc_get(container, f"users/{u['id']}/groups", "-r", REALM)] for u in users}
    finally:
        try:
            run(["docker", "exec", container, "bash", "-c", "rm -rf ~/.keycloak"], TIMEOUT["kcadm"],
                f"removing the cached admin session in {container}")
        except Failure as e:
            log(f"warning: {e}", err=True)
    if not isinstance(realm, dict) or realm.get("realm") != REALM:
        stop(f"the realm export is not {REALM}")
    for name, body in (("realm.json", realm), ("clients.json", clients), ("groups.json", groups), ("users.json", users),
                       ("memberships.json", memberships)):
        (folder / name).write_bytes(json.dumps(body, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"))
    return {"users": len(users), "groups": len(groups), "clients": len(clients)}


def copy_file_store(s, folder, stamp, log):
    """data.tar: the volume, read through a read-only mount in a helper container that has no bind mount (issue 1855)."""
    helper = f"pgdt_kc_backup_{s['stack']}_{stamp}".lower()
    run(["docker", "create", "--name", helper, "--label", HELPER_LABEL, "--network", "none", "-v", f"{s['volume']}:{DATA}:ro", s["image"]],
        TIMEOUT["docker create"], f"docker create of the helper {helper} (the volume {s['volume']} read-only at {DATA}, from image {s['image']})")
    tar = folder / "data.tar"
    try:
        with open(tar, "wb") as f:
            run(["docker", "cp", f"{helper}:{DATA}", "-"], TIMEOUT["docker cp"],
                f"the tar of the volume {s['volume']} through the read-only mount of {helper} (docker cp {helper}:{DATA})", stdout=f)
    finally:
        try:
            run(["docker", "rm", "-f", "-v", helper], TIMEOUT["docker rm"], f"docker rm of the helper {helper}")
        except Failure as e:
            log(f"warning: {e}; remove it with docker rm -f {helper}", err=True)
    try:
        with tarfile.open(tar) as t:
            names = t.getnames()
    except (tarfile.TarError, OSError) as e:
        stop(f"the tar of the volume {s['volume']} ({tar}) does not open: {e}")
    want = f"{pathlib.PurePosixPath(DATA).name}/{EMBEDDED_DB}"
    if not any(n.lstrip("./") == want for n in names):
        stop(f"the tar of the volume {s['volume']} holds no {DATA}/{EMBEDDED_DB} ({len(names)} entries): the embedded database is missing, "
             "and a restore from it would be empty")
    return len(names)


def dump_postgres(s, folder):
    """keycloak.dump: pg_dump -Fc streamed out by docker exec, then its table of contents read back with pg_restore -l."""
    dump = folder / "keycloak.dump"
    with open(dump, "wb") as f:
        run(["docker", "exec", s["db_container"], "pg_dump", "-U", s["db_user"], "-Fc", s["db"]], TIMEOUT["pg_dump"],
            f"pg_dump of the database {s['db']} in {s['db_container']}", stdout=f)
    with open(dump, "rb") as f:
        toc = run(["docker", "exec", "-i", s["db_container"], "pg_restore", "-l"], TIMEOUT["pg_restore"],
                  f"pg_restore -l of {dump.name} in {s['db_container']} (its table of contents)", stdin=f)
    if "TABLE" not in toc:
        stop(f"the dump {dump} has no table in its table of contents")


def destination(args):
    try:
        dest = pathlib.Path(args.dest or paths.setting(DIR_SETTING))
    except paths.Unset as e:
        stop(f"{e} (--dest names another folder for one run)")
    if not dest.is_absolute():
        stop(f"the backup folder {str(dest)!r} is not an absolute path on this host (set --dest, or the host setting {DIR_SETTING})")
    resolved = dest.resolve()
    for parent in (resolved, *resolved.parents):
        if (parent / ".git").exists():
            stop(f"the backup folder {dest} is inside the git repository {parent}; it holds password hashes and belongs outside")
    return dest


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def encryption(args):
    """(key, 7-Zip) from the .env (--env-file, else the host setting PGDT_BACKUP_ENV_FILE) and archive_warehouse.find_seven_zip.
    Stops when either is missing: there is no unencrypted fallback."""
    try:
        env_file = args.env_file or paths.setting(ENV_FILE_SETTING)
    except paths.Unset as e:
        stop(f"{e} (--env-file names another for one run); the key is needed, there is no unencrypted fallback")
    key = read_env(env_file).get(KEY_NAME, "")
    if not key:
        stop(f"{KEY_NAME} is not set in {env_file}: there is no unencrypted fallback")
    return key, find_seven_zip()


def stamp_of(now=None):
    """The UTC stamp of a run, <yyyymmdd>T<hhmmss>Z: in the names of its working copy, its helper container and its archive."""
    return (now or dt.datetime.now(dt.UTC)).strftime("%Y%m%dT%H%M%SZ")


def backup(s, folder, log, now=None):
    """One backup into `folder`, the run's private working copy (archive_warehouse.private_staging, which removes it whatever happens).
    Returns that folder; any failure raises Failure. seal() turns it into the archive."""
    stamp = stamp_of(now)
    counts = logical_export(s["keycloak"], folder, log)
    if s["store"] == "file":
        counts["tar_entries"] = copy_file_store(s, folder, stamp, log)
    else:
        dump_postgres(s, folder)
    for f in sorted(folder.iterdir()):
        if f.stat().st_size == 0:
            stop(f"{f.name} is empty")
    manifest = {"stack": s["stack"], "project": s["project"], "taken_utc": stamp, "store": s["store"], "counts": counts,
                "keycloak_container": s["keycloak"], "volume": s["volume"] if s["store"] == "file" else None,
                "database_container": s.get("db_container"), "bind_mounts_not_copied": s.get("binds", []),
                "note": "password hashes and realm keys are only in data.tar / keycloak.dump, never in the JSON files",
                "files": {f.name: {"bytes": f.stat().st_size, "sha256": sha256(f)} for f in sorted(folder.iterdir())}}
    (folder / MANIFEST).write_bytes(json.dumps(manifest, indent=1, sort_keys=True).encode("utf-8"))
    return folder


def seal(work, dest, key, seven):
    """The working copy .staging_<stack>-<stamp>/ into one encrypted archive <dest>/<stack>-<stamp>.7z, through archive_warehouse.encrypt
    (opened with the key before the rename). A partial archive is removed on a failure; the working copy is private_staging's to
    remove. Returns (archive, bytes)."""
    name = work.name[len(STAGING):]
    partial, final = dest / f"{name}.7z.partial", dest / f"{name}.7z"
    try:
        size = encrypt(seven, key, work, sorted(f.name for f in work.iterdir()), partial, final, 1)
    except BaseException:
        if partial.exists():
            partial.unlink()
        raise
    return final, size


def archive_pattern(stack):
    """The name of an archive of `stack`: <stack>-<yyyymmdd>T<hhmmss>Z.7z, the stamp backup() gives it."""
    return re.compile(rf"^{re.escape(stack)}-\d{{8}}T\d{{6}}Z\.7z$")


def archives(dest, stack):
    """(name, written time) of each archive of `stack` in `dest`, oldest first; none when `dest` does not exist yet."""
    if not dest.is_dir():
        return []
    pattern = archive_pattern(stack)
    found = [(p.name, dt.datetime.fromtimestamp(p.stat().st_mtime)) for p in dest.iterdir() if p.is_file() and pattern.match(p.name)]
    return sorted(found, key=lambda a: a[1])


def run_names(stack):
    """A regular expression of the run names of `stack`, <stack>-<yyyymmdd>T<hhmmss>Z: its working copies and partial archives."""
    return rf"{re.escape(stack)}-\d{{8}}T\d{{6}}Z"


def clear_leftovers(dest, stack, log):
    """Removes the partial archives <stack>-<stamp>.7z.partial a killed run of `stack` left in `dest`; its working copies are removed by
    private_staging when the next one is made."""
    if not dest.is_dir():
        return
    partial = re.compile(rf"^{run_names(stack)}\.7z\.partial$")
    for p in sorted(dest.iterdir()):
        if p.is_file() and partial.match(p.name):
            p.unlink()
            log(f"removed the leftover of an earlier run: {p.name}")


def retain(dest, stack, log, keep_daily=KEEP_DAILY, keep_months=KEEP_MONTHS):
    """The warehouse backup's retention over the archives of `stack` in `dest`, by the time each was written. Returns (removed, kept);
    nothing but this stack's archives is looked at."""
    found = archives(dest, stack)
    drop = to_drop(found, keep_daily, keep_months)
    for name in drop:
        (dest / name).unlink()
        log(f"  retention removed {name}")
    return len(drop), len(found) - len(drop)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("stack", choices=stacks())
    ap.add_argument("--dest", help=f"the folder the backup goes under (default: the host setting {DIR_SETTING})")
    ap.add_argument("--check", action="store_true", help="preflight only, and the newest archive opened with the key; writes nothing")
    ap.add_argument("--env-file", help=f"the .env that holds {KEY_NAME} (default: the host setting {ENV_FILE_SETTING})")
    ap.add_argument("--log", help="also append each line to this file")
    ap.add_argument("--healthcheck", help="the Healthchecks check this run pings: start, then success or fail (a file key of infra/terraform/healthchecks local.checks)")
    args = ap.parse_args(argv)
    log = Log(args.log)
    for stream in (sys.stdout, sys.stderr):                          # a cp932 console must not turn a path into a crash
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ping = pinger(None if args.check else args.healthcheck, log)
    ping("start")
    step, s, key = "the preflight", {}, None
    try:
        s = stack_settings(args.stack)
        dest = destination(args)
        key, seven = encryption(args)
        preflight(s, log)
        if args.check:
            found = archives(dest, args.stack)
            if found:
                verify(seven, key, dest / found[-1][0])
            opened = f"the newest archive {found[-1][0]} opens with the key" if found else f"no archive of {args.stack} yet"
            log(f"ok: {s['keycloak']} is running ({s['store']} store), {len(missing_binds(s))} bind source(s) missing, 7-Zip is at {seven}, "
                f"the key is set, {opened}; nothing was written")
            return 0
        clear_leftovers(dest, args.stack, log)
        step = f"the backup of {args.stack}"
        now = dt.datetime.now(dt.UTC)
        with private_staging(dest, f"{args.stack}-{stamp_of(now)}", run_names(args.stack), log) as work:   # the plain files go only there
            backup(s, work, log, now=now)
            members = sorted(f.name for f in work.iterdir())
            step = f"the encryption of {work.name}"
            final, size = seal(work, dest, key, seven)
        step = f"the check of the archive {final.name} (it stays in place; the retention did not run)"
        judge(dest, archive_pattern(args.stack))
        step = f"the retention (the archive {final.name} is in place)"
        removed, kept = retain(dest, args.stack, log)
    except Exception as e:                                          # anything unforeseen is a failure too, never a silent 0
        reason = str(e) if isinstance(e, Failure) else f"unexpected {type(e).__name__}: {e}"
        if key:
            reason = reason.replace(key, "***")                     # whatever a command echoed, the key is never printed
        gone = missing_binds(s)
        if gone:
            reason += "; the bind source(s) missing on this host: " + ", ".join(f"{b['source']} (at {b['destination']})" for b in gone)
        log(f"FAILED: {step}: {reason}", err=True)
        ping("fail", body=f"exit 1: {step}")
        return 1
    log(f"ok: {final} ({size:,} bytes, opens with the key, holding {', '.join(members)}); the working copy is removed; "
        f"retention removed {removed}, kept {kept}")
    ping()
    return 0


if __name__ == "__main__":
    sys.exit(main())
