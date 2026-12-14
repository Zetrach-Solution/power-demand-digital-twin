"""Off-site copy of the nightly backups: the newest encrypted archive of each WSL backup, copied to the project lead's OneDrive with rclone.

    python db/archive_warehouse.py offsite                       # copy, verify, prune: exit 0 when each backup's newest archive is on the remote
    python db/archive_warehouse.py offsite --dry-run             # reads the settings, the archives and the remote; uploads, deletes, pings nothing
    python db/archive_warehouse.py offsite --log <file>          # also append every line it prints to <file> (for a run with no console)
    python db/archive_warehouse.py offsite --healthcheck <name>  # also ping that Healthchecks check: start, then success or fail by the exit code

It runs through the backups' entry point, db/archive_warehouse.py, whose first argument `offsite` hands the rest to main() here: the off-site
copy extends the canonical backup mechanism (docs/architecture/model.yaml, concern backups) and adds no runnable script of its own.

The ruling (the project lead, 2026-12-01, gap S4; decision 0054; RUNBOOK "Off-site copy (OneDrive)"): the backups' off-site copy goes to the
project lead's OneDrive (about 1 TB), **encrypted archives only**: no plain file, no extract, no other service. So:

  - only the newest `*.7z` of each backup is copied (check_backup_fresh.TWINS: the warehouse and the Airflow database in DT_BACKUP_DIR,
    the publication database in DT_PUB_BACKUP_DIR, the members' site Keycloak in DT_KEYCLOAK_BACKUP_DIR, its stack lan or, on the production
    account of ESI, prd: check_backup_fresh.KEYCLOAK_STACKS), chosen by its kind's name
    pattern; a .dump, a .sql, a log or a partial archive is never chosen. PGDT_OFFSITE_KINDS, a comma list of kinds (KIND_FOLDERS'
    values), names the kinds this host copies, for a host that holds only some of the backups; unset or empty, all four. A kind not
    named is neither copied nor pruned, and its folder setting is not needed;
  - each is proven encrypted before it goes (check_backup_fresh.header_encrypted: its 7z header is encrypted with AES, read without the
    key, with both header CRCs whole) and one that is not is refused; the key is never read here;
  - before any kind, the remote is asked what it is: rclone must be MIN_RCLONE or later, the remote must be in the configuration (its
    backend type from `rclone listremotes --long`), and it must offer a hash (`rclone backend features`, its Hashes; OneDrive offers
    QuickXorHash alone, never MD5). A remote that offers none is refused, never verified by size alone: older copies are deleted only
    after the newest verifies, and a size-only check that passed a damaged copy would trade good copies for it;
  - the remote's free space (`rclone about --json`) is read before each upload, and an upload that would leave less than FREE_MARGIN free
    is refused;
  - each copy is verified by its size and by the remote's hash, the remote's own listing (`rclone lsjson --hash-type`) against the same
    hash of the local file (`rclone hashsum`); a copy that does not verify is deleted from the remote, and nothing else is;
  - the newest PGDT_OFFSITE_KEEP archives of each kind (KEEP_DEFAULT when unset) stay on the remote; older ones are deleted only after the
    newest has verified, and a file outside its kind's name pattern is never touched. A deletion skips the remote's recycle bin or trash
    where its backend allows (DELETE_FLAGS: OneDrive's hard delete), which would still count against the quota; on another backend the run
    says so, and the free-space refusal still holds. The local folders keep their own archives (the newest 7 and one a month for 12
    months; 14 for the publication database);
  - PGDT_OFFSITE_RETENTION names who deletes on the remote: `client` (the default) is the pruning above; `storage` is the append-only copy
    (RUNBOOK, "Append-only mode"; #486): the remote's own retention policy deletes, never this run. In `storage` mode no rclone command
    that deletes is built: no pruning, no removal of a copy that does not verify (the run fails and names it; the policy expires it), and
    neither DELETE_FLAGS nor UPLOAD_FLAGS is passed (--onedrive-no-versions removes an overwritten version). The remote may be a SharePoint
    document library (rclone's onedrive backend, drive_type documentLibrary): probe() reads the backend's type, never the drive type.

The remote layout is <PGDT_OFFSITE_REMOTE>:<PGDT_OFFSITE_FOLDER>/<kind>/<archive name>, with kind one of KIND_FOLDERS. The rclone
configuration (the remote and its OAuth token, made once by the project lead with `rclone config`) is the file PGDT_RCLONE_CONFIG_FILE names,
in the account's secrets folder; under POSIX it must belong to the account that runs this and be open to it alone (mode 0600), or the run
stops before rclone is called. rclone rewrites the file when it refreshes the token, so the account must be able to write it and its folder.
The configuration is never printed: rclone's error text is cut to its last line, with every value of the configuration file but the
plain ones (PLAIN_KEYS), whatever follows the word token and every run of 32 or more token characters taken out (`redact`; a heuristic by
value and by shape).

Each kind is done on its own: a refusal or a failure of one (its folder, no archive, a plain archive, its hash, no room, the upload, the
verification, the pruning) does not stop the others, and the run exits 1 naming each. A missing or malformed setting stops the run before
rclone is called. rclone is the one on PATH (rclone's own release, pinned by version and checksum, which
orchestration/wsl/install_dev_prereqs_root.sh installs; Ubuntu 24.04's is too old); every call has a timeout and an argument list, never a
shell. Nothing is written locally but the --log file.

The dead-man ping: --healthcheck <name> pings start, then success, or fail with a body naming the kinds and the steps that failed (never a
path or rclone's text), through archive_warehouse.pinger. --dry-run sends no ping. The scheduled copies of ESI do not pass it: their units
ping offsite-backup-svc (pgdt-svc) and offsite-backup-prd (pgdt-prd) by the unit's result. The WSL timer pgdt-offsite-backup-wsl (until
#744) passes offsite-backup-wsl, a check kept while it copies the serving site's backups (liveness_ping.WSL_UNTIL_EXIT).

Exit codes: 0 every kind's newest archive is on the remote and verified (with --dry-run: would be copied, and fits); 1 anything else.
"""
import argparse
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "db", ROOT / "governance"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import check_backup_fresh as fresh  # noqa: E402  (the judge of the archives: their kinds, their names, their encryption)
from archive_warehouse import NO_WINDOW, Failure, Log, pinger, stop  # noqa: E402  (the backups' run log, failure and ping)

from dt import paths  # noqa: E402  (standard library only)

REMOTE_SETTING = "PGDT_OFFSITE_REMOTE"                 # the rclone remote's name, as `rclone config` made it
FOLDER_SETTING = "PGDT_OFFSITE_FOLDER"                 # the folder on that remote that holds a folder per kind
CONFIG_SETTING = "PGDT_RCLONE_CONFIG_FILE"             # the rclone configuration file, in the account's secrets folder
KEEP_SETTING = "PGDT_OFFSITE_KEEP"                     # archives of each kind kept on the remote
KINDS_SETTING = "PGDT_OFFSITE_KINDS"                   # the kinds this host copies, a comma list of KIND_FOLDERS' values; unset or empty, all
RETENTION_SETTING = "PGDT_OFFSITE_RETENTION"           # who deletes on the remote: client (this run prunes) or storage (the remote's policy)
RETENTION_MODES = ("client", "storage")                # the first is the default while any host writes the personal OneDrive
KEEP_DEFAULT = 3                                      # the ruling left the count to the pull request; the remote must hold this many of each
                                                       # kind and one archive more during an upload (RUNBOOK, Off-site copy), or a night pages
FREE_MARGIN = 1 << 30                                  # bytes an upload must leave free on the remote: 1 GiB, so a full remote is refused, not hit
MIN_RCLONE = (1, 67)                                   # the first rclone with --onedrive-hard-delete (its changelog, v1.67.0); Ubuntu 24.04 ships 1.60.1
# Per backend type (`rclone listremotes --long`), the flags that keep a deletion out of a recycle bin or trash that counts against the quota,
# and an upload over an existing name from leaving its old version behind, which counts too (rclone's OneDrive page, "Versions"). A backend
# type that is not here gets no flag; the run says that its deletions may land in its trash.
DELETE_FLAGS = {"onedrive": ("--onedrive-hard-delete",)}
UPLOAD_FLAGS = {"onedrive": ("--onedrive-no-versions",)}
# The folder of each kind on the remote, by its entry in check_backup_fresh.TWINS (a test holds the two together).
KIND_FOLDERS = {"Keycloak backup": "keycloak", "warehouse backup": "warehouse", "publication backup": "pub",
                "Airflow database backup": "airflow"}
# A hash name as rclone takes it in --hash-type and hashsum, by its reduced form (hash_key) where the two differ.
HASH_ARG = {"quickxorhash": "quickxor"}
REMOTE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")             # a remote's name alone: no colon, no path
REMOTE_FOLDER = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]*(/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*$")   # relative, no `..`, no empty part
TIMEOUT = {"version": 60, "listremotes": 60, "features": 120, "about": 120, "hashsum": 1800, "lsjson": 600, "copyto": 9000,
           "deletefile": 300}                          # seconds; the upload's fits the unit's 3-hour limit
NOT_FOUND = 3                                          # rclone's exit code for a directory that is not there (a kind's first night)
TOKEN_RUN = re.compile(r"[A-Za-z0-9_+=-]{32,}")
SECRET_MIN = 8                                         # a configuration value this long or longer is taken out of rclone's text by value
PLAIN_KEYS = {"type", "drive_type", "region", "scope", "access_scopes", "hash_type"}   # configuration keys whose values are not secrets
HEX = re.compile(r"^[0-9a-f]+$")


class Refused(Failure):
    """One kind could not be copied; `step` names where, for the fail ping's body."""

    def __init__(self, step, message):
        super().__init__(message)
        self.step = step


def refuse(step, message):
    raise Refused(step, message)


def settings(environ=None):
    """{remote, folder, config, keep, retention, kinds}, kinds a list of (kind folder, entry, setting, pattern, local folder) in TWINS' order, of the
    kinds PGDT_OFFSITE_KINDS names (all when it is unset or empty). Every setting that is missing or malformed is named in one failure,
    raised before rclone is called; the folder setting of a kind not named is not needed."""
    def get(name):
        return paths.setting(name, required=False, environ=environ)

    problems = []
    remote, folder, config, keep_raw = get(REMOTE_SETTING), get(FOLDER_SETTING), get(CONFIG_SETTING), get(KEEP_SETTING)
    if not remote:
        problems.append(f"{REMOTE_SETTING} is not set")
    elif not REMOTE_NAME.match(remote):
        problems.append(f"{REMOTE_SETTING} must be a remote's name alone (letters, digits, _ . -; no colon and no path)")
    if not folder:
        problems.append(f"{FOLDER_SETTING} is not set")
    elif not REMOTE_FOLDER.match(folder) or ".." in folder.split("/"):
        problems.append(f"{FOLDER_SETTING} must be a relative folder (letters, digits, _ . - and /; no ..)")
    if not config:
        problems.append(f"{CONFIG_SETTING} is not set")
    elif not pathlib.Path(config).is_absolute():
        problems.append(f"{CONFIG_SETTING} must be an absolute path")
    keep = KEEP_DEFAULT
    if keep_raw:
        try:
            keep = int(keep_raw)
        except ValueError:
            keep = 0
        if keep < 1:
            problems.append(f"{KEEP_SETTING} must be a whole number of 1 or more (empty for {KEEP_DEFAULT})")
    retention = (get(RETENTION_SETTING) or "").strip().lower() or RETENTION_MODES[0]
    if retention not in RETENTION_MODES:
        problems.append(f"{RETENTION_SETTING} must be {' or '.join(RETENTION_MODES)} (empty for {RETENTION_MODES[0]})")
    wanted = [k.strip() for k in (get(KINDS_SETTING) or "").split(",") if k.strip()] or list(KIND_FOLDERS.values())
    unknown = [k for k in wanted if k not in KIND_FOLDERS.values()]
    if unknown:
        problems.append(f"{KINDS_SETTING} names {', '.join(unknown)}, not a kind (one or more of {', '.join(KIND_FOLDERS.values())}, "
                        "separated by commas; empty for all)")
    kinds, unset = [], []
    for entry, setting, pattern in fresh.TWINS:
        if KIND_FOLDERS[entry] not in wanted:
            continue
        local = get(setting)
        if not local:
            if setting not in unset:
                unset.append(setting)
                problems.append(f"{setting} is not set")
            continue
        kinds.append((KIND_FOLDERS[entry], entry, setting, pattern, pathlib.Path(local)))
    if problems:
        stop("; ".join(problems) + " (conf/deploy/host.env.template; RUNBOOK, Off-site copy (OneDrive)); nothing was copied")
    return {"remote": remote, "folder": folder, "config": pathlib.Path(config), "keep": keep, "retention": retention, "kinds": kinds}


def config_problem(path, stat_of=os.stat, uid=None, posix=None):
    """"" when the rclone configuration at `path` may be used, else why not: it must be a file, and under POSIX belong to this account and
    be open to it alone (no bit for the group or others). `stat_of`, `uid` and `posix` are the tests'."""
    posix = os.name == "posix" if posix is None else posix
    try:
        st = stat_of(path)
    except OSError:
        return f"the rclone configuration {path} ({CONFIG_SETTING}) does not exist or cannot be read"
    if not stat.S_ISREG(st.st_mode):
        return f"the rclone configuration {path} ({CONFIG_SETTING}) is not a file"
    if posix:
        uid = os.geteuid() if uid is None else uid
        if st.st_uid != uid:
            return f"the rclone configuration {path} belongs to another account; it must be this account's, mode 0600"
        if st.st_mode & 0o077:
            return f"the rclone configuration {path} is open to the group or others (mode {stat.S_IMODE(st.st_mode):04o}); it must be 0600"
    return ""


def secrets_of(text):
    """The values of an rclone configuration's text that `redact` takes out by value: each `key = value` value at least SECRET_MIN long, and
    each string of a JSON value (the token) at least that long; the values of PLAIN_KEYS (the remote's type, its drive type) stay."""
    out = set()
    for line in text.splitlines():
        if "=" not in line or line.lstrip().startswith(("#", ";", "[")):
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key.lower() in PLAIN_KEYS:
            continue
        if len(value) >= SECRET_MIN:
            out.add(value)
        if value.startswith("{"):
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            out |= {v for v in parsed.values() if isinstance(v, str) and len(v) >= SECRET_MIN} if isinstance(parsed, dict) else set()
    return out


def redact(text, secrets=()):
    """The last non-empty line of rclone's text with every known secret, whatever follows the word token, and every run of 32 or more token
    characters taken out, cut to 300 characters."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    line = lines[-1] if lines else ""
    for s in sorted(secrets, key=len, reverse=True):
        line = line.replace(s, "[secret]")
    line = re.sub(r"(?i)(token).*$", r"\1 [cut]", line)
    line = TOKEN_RUN.sub("[cut]", line)
    line = " ".join(line.split())
    return line[:300]


class Rclone:
    """Runs rclone with the configuration file, an argument list and a timeout. A code outside `ok` stops with the step and rclone's last
    line, redacted; the configuration is never part of a message."""

    def __init__(self, exe, config, secrets=(), env=None):
        self.exe, self.config, self.secrets, self.env = exe, str(config), set(secrets), env

    def __call__(self, args, what, timeout, step, ok=(0,)):
        cmd = [self.exe, "--config", self.config, *args]
        try:
            r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, creationflags=NO_WINDOW, env=self.env)
        except FileNotFoundError:
            refuse(step, f"{what}: rclone was not found")
        except subprocess.TimeoutExpired:
            refuse(step, f"{what} did not finish in {timeout} s and was killed")
        except OSError as e:
            refuse(step, f"{what} could not be started ({type(e).__name__})")
        if r.returncode not in ok:
            detail = redact((r.stderr or b"").decode("utf-8", "replace"), self.secrets)
            refuse(step, f"{what} failed (rclone exit {r.returncode})" + (f": {detail}" if detail else ""))
        return r.returncode, (r.stdout or b"").decode("utf-8", "replace")


def hash_key(name):
    """A hash's name as rclone writes it in one place or another (`quickxor`, `QuickXorHash`, `MD5`, `SHA-1`), reduced for comparison."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def version_of(text):
    """(major, minor) from `rclone version`'s first line (`rclone v1.75.2`, `rclone v1.60.1-DEV`), or None."""
    m = re.match(r"\s*rclone v(\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def probe(rc, remote):
    """What the remote is, asked of rclone before any kind: {type, hash, delete, upload}. Refused (step "remote") when rclone is older
    than MIN_RCLONE, when the remote is not in the configuration, or when it offers no hash: a copy that cannot be verified by its
    content is never made, so no older copy is ever deleted on the strength of a size alone."""
    _, out = rc(["version"], "rclone's version", TIMEOUT["version"], "remote")
    have = version_of(out)
    if have is None or have < MIN_RCLONE:
        found = ".".join(map(str, have)) if have else "unknown"
        refuse("remote", f"rclone {found} is older than {'.'.join(map(str, MIN_RCLONE))}, the first with --onedrive-hard-delete "
                         "(orchestration/wsl/install_dev_prereqs_root.sh installs the pinned release); nothing was copied")
    _, out = rc(["listremotes", "--long"], "the configuration's remotes", TIMEOUT["listremotes"], "remote")
    types = {parts[0][:-1]: parts[1] for parts in (ln.split() for ln in out.splitlines()) if len(parts) >= 2 and parts[0].endswith(":")}
    if remote not in types:
        refuse("remote", f"the remote {remote} ({REMOTE_SETTING}) is not in the rclone configuration ({CONFIG_SETTING}); nothing was copied")
    backend = types[remote].lower()
    _, out = rc(["backend", "features", f"{remote}:"], "the remote's features", TIMEOUT["features"], "remote")
    try:
        info = json.loads(out or "null")
    except ValueError:
        info = None
    hashes = [h for h in ((info.get("Hashes") if isinstance(info, dict) else None) or []) if isinstance(h, str) and hash_key(h)]
    if not hashes:
        refuse("remote", f"the {backend} remote {remote} offers no hash (rclone backend features), so no copy could be verified by its "
                         "content; refused rather than verified by size alone (its hash_type must not be none); nothing was copied")
    return {"type": backend, "hash": HASH_ARG.get(hash_key(hashes[0]), hash_key(hashes[0])), "delete": list(DELETE_FLAGS.get(backend, ())),
            "upload": list(UPLOAD_FLAGS.get(backend, ()))}


def local_hash(rc, path, kind):
    """The hash `kind` of a local file, lower-case hex, by rclone (`rclone hashsum` hashes a local file with any of its hash types)."""
    _, out = rc(["hashsum", kind, str(path)], f"the {kind} hash of {path.name}", TIMEOUT["hashsum"], "hash")
    first = (out.split() or [""])[0].lower()
    if not HEX.match(first):
        refuse("hash", f"rclone gave no {kind} hash of {path.name}; nothing was copied")
    return first


def free_bytes(about):
    """The remote's free bytes from `rclone about --json`: its `free`, else `total` less `used`; None when it states neither."""
    if not isinstance(about, dict):
        return None
    if isinstance(about.get("free"), int):
        return about["free"]
    if isinstance(about.get("total"), int) and isinstance(about.get("used"), int):
        return about["total"] - about["used"]
    return None


def listing(rc, where, kind):
    """{name: (size, its hash `kind` in lower-case hex, or None)} of the files in the remote folder `where`; {} when the folder is not
    there yet."""
    code, out = rc(["lsjson", "--files-only", "--hash-type", kind, where], f"the listing of {where}", TIMEOUT["lsjson"], "listing",
                   ok=(0, NOT_FOUND))
    if code == NOT_FOUND:
        return {}
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        refuse("listing", f"the listing of {where} is not JSON")
    found = {}
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get("Name"), str):
            hashes = {hash_key(k): v for k, v in (row.get("Hashes") or {}).items() if isinstance(v, str)}
            found[row["Name"]] = (row.get("Size"), hashes.get(hash_key(kind), "").lower() or None)
    return found


def copy_kind(rc, s, kind, dry_run=False):
    """Copies, verifies and (in client retention) prunes one kind; raises Refused naming the step that failed. Returns a line for the log.
    In storage retention no deleting command is built: the remote's retention policy is the only deleter."""
    name, entry, setting, pattern, local = kind
    client = s.get("retention", RETENTION_MODES[0]) == "client"
    try:
        files = [a for a in fresh.archives(local, pattern) if a.name.endswith(".7z")]
    except OSError as e:
        refuse("folder", f"its folder {local} ({setting}) cannot be read ({type(e).__name__})")
    if not files:
        refuse("archive", f"no {entry} archive (*.7z) in {local}; nothing was copied")
    archive = files[-1]
    path = local / archive.name
    ok, why = fresh.header_encrypted(path)
    if not ok:
        refuse("encryption", f"{archive.name} is refused: {why}; nothing was copied (encrypted archives only, the ruling of 2026-12-01)")
    kind_hash = s["hash"]
    size, digest = path.stat().st_size, local_hash(rc, path, kind_hash)
    where = f"{s['remote']}:{s['folder']}/{name}"
    target = f"{where}/{archive.name}"
    have = listing(rc, where, kind_hash)
    if have.get(archive.name) == (size, digest):
        done = f"{archive.name} is already on the remote, verified"
    else:
        _, out = rc(["about", f"{s['remote']}:", "--json"], "the remote's free space", TIMEOUT["about"], "space")
        try:
            free = free_bytes(json.loads(out or "null"))
        except ValueError:
            free = None
        if free is None:
            refuse("space", "the remote states no free space (rclone about --json), so the copy is refused; nothing was copied or deleted")
        if free - size < FREE_MARGIN:
            refuse("space", f"{archive.name} ({size:,} bytes) would leave {free - size:,} bytes free on the remote, under the margin of "
                            f"{FREE_MARGIN:,}; nothing was copied or deleted")
        if dry_run:
            have = {**have, archive.name: (size, digest)}
            done = f"would copy {archive.name} ({size:,} bytes; {free:,} bytes free)"
        else:
            rc(["copyto", str(path), target, "--checksum", *(s["upload"] if client else ())], f"the upload of {archive.name}",
               TIMEOUT["copyto"], "upload")
            have = listing(rc, where, kind_hash)
            if have.get(archive.name) != (size, digest):
                if not client:
                    refuse("verification", f"{archive.name} on the remote does not match its size and {kind_hash} hash ({size:,} bytes); "
                                           "it is left for the storage's retention policy to expire, and nothing was deleted")
                if archive.name in have:
                    rc(["deletefile", *s["delete"], target], f"the removal of the unverified {archive.name}", TIMEOUT["deletefile"],
                       "verification")
                refuse("verification", f"{archive.name} on the remote does not match its size and {kind_hash} hash ({size:,} bytes); "
                                       "the copy was removed and no older copy was deleted")
            done = f"copied {archive.name} ({size:,} bytes), verified by size and {kind_hash}"
    if not client:
        return f"{name}: {done}; retention: by the storage's policy"
    ours =sorted(n for n in have if pattern.match(n) and n.endswith(".7z"))
    drop = [n for n in ours[:-s["keep"]] if n != archive.name]
    for n in drop:
        if not dry_run:
            rc(["deletefile", *s["delete"], f"{where}/{n}"], f"the removal of the older {n}", TIMEOUT["deletefile"], "pruning")
    verb = "would delete" if dry_run else "deleted"
    return f"{name}: {done}; {verb} {len(drop)} older ({', '.join(drop) or 'none'}), keeping the newest {s['keep']}"


def main(argv=None, environ=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="read the settings, the archives and the remote; copy, delete and ping nothing")
    ap.add_argument("--log", help="also append each line to this file")
    ap.add_argument("--healthcheck",
                    help="the Healthchecks check this run pings: start, then success or fail (a file key of infra/terraform/healthchecks local.checks)")
    args = ap.parse_args(argv)
    environ = os.environ if environ is None else environ
    log = Log(args.log)
    for stream in (sys.stdout, sys.stderr):                          # a cp932 console must not turn a path into a crash
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ping = pinger(None if args.dry_run else args.healthcheck, log)
    ping("start")
    secrets = set()
    try:
        s = settings(environ)
        problem = config_problem(s["config"])
        if problem:
            stop(problem + "; nothing was copied")
        try:
            secrets = secrets_of(s["config"].read_text(encoding="utf-8", errors="replace"))
        except OSError:
            stop(f"the rclone configuration {s['config']} cannot be read; nothing was copied")
        exe = shutil.which("rclone", path=environ.get("PATH"))
        if not exe:
            stop("rclone is not on PATH (orchestration/wsl/install_dev_prereqs_root.sh installs the pinned release); nothing was copied")
        rc = Rclone(exe, s["config"], secrets, env=dict(environ))
        s.update(probe(rc, s["remote"]))
        log(f"the remote {s['remote']} ({s['type']}): copies verified by size and {s['hash']}; "
            + ("retention: by the storage's policy; this run deletes nothing" if s["retention"] == "storage" else
               "deletions skip its recycle bin" if s["delete"] else
               "its deletions may land in its trash, which can count against the quota (RUNBOOK, Off-site copy)"))
    except Exception as e:                                          # anything unforeseen is a failure too, never a silent 0
        reason = str(e) if isinstance(e, Failure) else f"unexpected {type(e).__name__}"
        log(f"FAILED: the preflight: {reason}", err=True)
        ping("fail", body="exit 1: the preflight")
        return 1
    failed = []
    for kind in s["kinds"]:
        try:
            log(copy_kind(rc, s, kind, args.dry_run))
        except Refused as e:
            log(f"FAILED: {kind[0]}: {e}", err=True)
            failed.append(f"{kind[0]} ({e.step})")
        except Exception as e:                                      # noqa: BLE001  (one kind's surprise must not stop the others)
            log(f"FAILED: {kind[0]}: unexpected {type(e).__name__}: {redact(str(e), secrets)}", err=True)
            failed.append(f"{kind[0]} (unexpected)")
    if failed:
        log(f"FAILED: {len(failed)} of {len(s['kinds'])} kinds: {', '.join(failed)}", err=True)
        ping("fail", body=f"exit 1: {', '.join(failed)}")
        return 1
    log(f"ok: the newest archive of each of the {len(s['kinds'])} kinds is on {s['remote']}:{s['folder']}"
        + (" (dry run: nothing was copied or deleted)" if args.dry_run else ", verified"))
    ping()
    return 0
