#!/usr/bin/env python3
"""Fail when the newest archive of a nightly database backup is stale, shrunken or unencrypted, or the sealed copy is stale or not intact.

On 2026-09-11 the nightly backup had not run for two nights, and nothing said so. A
Windows Update restart left no session for the account the task runs as, and the
task runs only inside one (IWA-88). The task still read "Ready", and its last
result was still 0 from the run before. The age of the newest archive is the one
signal that does not depend on the job reporting its own failure.

TWINS are the backup writers whose folders the off-site copy reads: the warehouse database (db/archive_warehouse.py), the members' site
Keycloak (db/archive_keycloak.py, stack lan, decision 0053: one encrypted lan-<UTC stamp>.7z per run), the publication database
(db/pub/archive_pub.py) and Airflow's metadata database (db/archive_warehouse.py on pgdt_airflow_db). A twin is judged here while the
WSL timers of the Ubuntu account (conf/deploy/host_tasks.yaml, wsl_timers) declare it, enabled (judged_twins): Airflow's metadata database
is backed up only by a timer of the ESI account pgdt-svc (svc_host_timers), whose folder this host cannot read, so the warehouse (the
frozen Windows copy), publication and Keycloak backups are judged here. No Windows task writes a backup; the Windows account's folders
of the same settings keep the archives of the retired tasks and are not judged. For each judged WSL folder it fails when:
  - the folder is not named, is the Windows account's own folder, or cannot be read, or holds no archive of its kind;
  - the newest archive is older than MAX_AGE: 26 hours, the nightly run plus slack, so a check made while that night's run is still
    writing does not fail;
  - the newest archive is under MIN_RATIO of the previous one of the same kind, which is what a run killed partway through leaves;
  - the newest archive is a plain .dump: encryption was skipped.
The folders are named by the settings DT_BACKUP_DIR, DT_KEYCLOAK_BACKUP_DIR and DT_PUB_BACKUP_DIR of the WSL account's host env file:
the check reads that file under PGDT_WSL_HOME (governance/host_tasks.py wsl_resolver) and reads a /mnt/<drive>/... value as
<drive>:/... (db/archive_keycloak.py host_path). A timer is not readable from here; its Healthchecks check reports a failed or missed
run. Read-only: it lists files and reads them.

Since 2026-10-15 it judges the sealed copy (the host setting DT_SEALED_DIR, written by the SYSTEM task PGDT_SealBackups, read-only for
the agents' account) by its FILES: the newest encrypted sealed archive must be under SEALED_MAX_AGE old and MANIFEST.sha256 must list
it with the hash it really has. The sealing task copies the warehouse archives of the folder its script
(governance/guardrails/seal_backups.ps1) reads as the host setting DT_SEAL_SOURCE_DIR of this account; the check fails unless that is
the WSL account's DT_BACKUP_DIR, the folder the warehouse backup writes. The task itself cannot be read by the agents' account (a
SYSTEM task is invisible to a standard user), so its existence rests on the elevated apply of 2026-10-15 and this check says so.
SEALED_MAX_AGE is the one place the bound lives: the 0029 probe imports it.

header_encrypted(path) proves from a 7z file's own header, without the key, that it is encrypted the way the backups encrypt (AES, file
names included: -mhe=on). This check judges archives by their names; db/archive_offsite.py, which sends archives off the host, refuses any
that fails the proof.

The warehouse of record on ESI (decision 0062) is judged on Linux by its pgBackRest repository: `--pgbackrest <container>`, or the host
setting PGDT_PITR_CONTAINER, reads `pgbackrest --stanza=pgdt-warehouse --output=json info` through `docker exec` in that container and
pg_stat_archiver through dt.db (both reads) and fails when: the stanza is missing or its status code is not 0; there is no backup; the newest backup of any type is
older than MAX_AGE; the newest full is older than FULL_MAX_AGE (8 days); the repository cipher is none; last_failed_time is later than
last_archived_time; or archive_mode is not on. It prints the newest full, differential and incremental, the WAL range and the archive's lag.
On Windows nothing of this changes.

A small store's restic repository (decision 0071) is judged with `--restic <kind>` (airflow, keycloak, pub): resticprofile's profile of the kind
(conf/deploy/restic/profiles.yaml) reads `restic snapshots --tag <kind> --json` in the account's repository with the backups' key, and the check
fails when the repository cannot be read, the kind has no snapshot, or its newest snapshot is older than MAX_AGE. It prints the newest
snapshot's age. Without the option nothing of the above changes.

Exit codes: 0 passed, 1 failed, 2 not applicable (the sealed copy and the WSL account's folders are read through the
Windows host's settings; a non-Windows host with neither --pgbackrest nor PGDT_PITR_CONTAINER gets this, not a FAIL — see verify.py's own
summary, which counts the two apart).

    python governance/check_backup_fresh.py
    python governance/check_backup_fresh.py --pgbackrest pgdt-db       # Linux: the pgBackRest repository of the warehouse of record
    python governance/check_backup_fresh.py --restic <kind>            # Linux: the restic repository's snapshots of a small store
"""
import datetime as dt
import hashlib
import ntpath
import os
import pathlib
import posixpath
import re
import struct
import sys
import zlib
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from dt import paths  # noqa: E402  (standard library only)

BACKUP_SETTING = "DT_BACKUP_DIR"                       # the host setting that names the warehouse backup's folder
SEALED_SETTING = "DT_SEALED_DIR"                       # the host setting of the sealed copy: the agents' account can read it and cannot change it
SEAL_TASK = "PGDT_SealBackups"                       # SYSTEM, 02:30, copies each new archive into the sealed folder (gap (b), 2026-10-15)
SEAL_SOURCE_SETTING = "DT_SEAL_SOURCE_DIR"           # the folder that task seals from: the WSL account's DT_BACKUP_DIR as this host reads it
MAX_AGE = dt.timedelta(hours=26)
SEALED_MAX_AGE = dt.timedelta(hours=52)     # the sealed copy: two nightly runs and slack. Control Plane's 0029 probe imports this, so the two cannot drift
SEALED_MANIFEST = "MANIFEST.sha256"
MIN_RATIO = 0.8
PITR_SETTING = "PGDT_PITR_CONTAINER"                # the host setting that names the container whose pgBackRest repository is judged (Linux)
PGBACKREST_STANZA = "pgdt-warehouse"               # the warehouse's stanza (decision 0062; db/dev_database.py PITR_STANZA)
FULL_MAX_AGE = dt.timedelta(days=8)                # the newest full: weekly on Saturday, plus a day of slack
NAME = re.compile(r"^lab_database_\d{8}_\d{6}\.(7z|dump)$")
PUB_SETTING = "DT_PUB_BACKUP_DIR"                    # the host setting of the publication database's backup (db/pub/archive_pub.py), encrypted archives only
PUB_NAME = re.compile(r"^pgdt_pub_\d{8}_\d{6}\.7z$")
KEYCLOAK_SETTING = "DT_KEYCLOAK_BACKUP_DIR"         # the host setting of the gateway Keycloak's backups (db/archive_keycloak.py)
KEYCLOAK_STACK = "lan"                             # the stack the WSL timer's nightly backup saves: its archives are lan-<stamp>.7z
# The stacks with a nightly Keycloak backup: the WSL timer's lan, and prd, production on ESI (conf/deploy/host_tasks.yaml prd_host_timers).
# Each account's DT_KEYCLOAK_BACKUP_DIR holds its own stack's archives only; the off-site copy takes the kind keycloak by this name.
KEYCLOAK_STACKS = (KEYCLOAK_STACK, "prd")
KEYCLOAK_NAME = re.compile(rf"^(?:{'|'.join(KEYCLOAK_STACKS)})-\d{{8}}T\d{{6}}Z\.7z$")   # db/archive_keycloak.py archive_pattern(); a test holds them together
AIRFLOW_NAME = re.compile(r"^airflow_\d{8}_\d{6}\.7z$")    # db/archive_warehouse.py on pgdt_airflow_db: <database>_<stamp>.7z
# The timers that write a backup folder (conf/deploy/host_tasks.yaml, wsl_timers or svc_host_timers): (the timer's entry there, the setting of
# the account that names its folder, the archives it writes). The warehouse and Airflow database backups share one folder, told apart by name.
TWINS = (
    ("Keycloak backup", KEYCLOAK_SETTING, KEYCLOAK_NAME),
    ("warehouse backup", BACKUP_SETTING, NAME),
    ("publication backup", PUB_SETTING, PUB_NAME),
    ("Airflow database backup", BACKUP_SETTING, AIRFLOW_NAME),
)


class Archive(NamedTuple):
    name: str
    mtime: dt.datetime
    size: int


def archives(folder, pattern=NAME):
    """Backup archives in `folder`, oldest first by the time they were finished, then by name: every pattern puts a fixed-width stamp in
    the name. Two archives written within a few milliseconds can carry the same time (Linux takes file times from a coarse clock), and
    the order a folder lists them in is the filesystem's, so without the name the newest would depend on the host."""
    out = []
    for p in pathlib.Path(folder).iterdir():
        if p.is_file() and pattern.match(p.name):
            st = p.stat()
            out.append(Archive(p.name, dt.datetime.fromtimestamp(st.st_mtime), st.st_size))
    return sorted(out, key=lambda a: (a.mtime, a.name))


def assess_files(files, now, where="the directory"):
    """Problems as sentences for the archives alone: there is one, the newest is under MAX_AGE old, encrypted, and not shrunken."""
    problems = []
    if not files:
        problems.append(f"no backup archive in {where}")
    else:
        newest = files[-1]
        age = now - newest.mtime
        if age > MAX_AGE:
            problems.append(f"the newest archive, {newest.name}, is {age.total_seconds() / 3600:.0f} h old "
                            f"(limit {MAX_AGE.total_seconds() / 3600:.0f} h)")
        kind = newest.name.rsplit(".", 1)[1]
        if kind == "dump":
            problems.append(f"the newest archive, {newest.name}, is not encrypted")
        same = [f for f in files[:-1] if f.name.endswith("." + kind)]
        if same and newest.size < MIN_RATIO * same[-1].size:
            problems.append(f"the newest archive is {newest.size / same[-1].size:.0%} of the one before "
                            f"({newest.size:,} against {same[-1].size:,} bytes): a run cut short?")
    return problems


def read_manifest(folder):
    """{archive name: sha256} from MANIFEST.sha256 in `folder` (sha256sum format: hash, two spaces or ' *', name)."""
    out = {}
    for line in pathlib.Path(folder, SEALED_MANIFEST).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([0-9a-fA-F]{64}) [ *](.+)$", line.strip())
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def assess_sealed(files, manifest, now, hash_of):
    """Problems as sentences for the sealed copy; empty when its newest encrypted archive is fresh, listed and intact.

    `manifest` is {name: sha256} or None when it could not be read; `hash_of(name)` hashes the sealed file of that name."""
    seven = [f for f in files if f.name.endswith(".7z")]      # only encrypted archives count; a plain .dump is not a seal
    if not seven:
        return ["no sealed encrypted archive"]
    newest = seven[-1]
    problems = []
    age = now - newest.mtime
    if age > SEALED_MAX_AGE:
        problems.append(f"the newest sealed archive, {newest.name}, is {age.total_seconds() / 3600:.0f} h old "
                        f"(limit {SEALED_MAX_AGE.total_seconds() / 3600:.0f} h)")
    if manifest is None:
        problems.append(f"{SEALED_MANIFEST} cannot be read")
    elif newest.name not in manifest:
        problems.append(f"the newest sealed archive, {newest.name}, is not listed in {SEALED_MANIFEST}")
    elif hash_of(newest.name) != manifest[newest.name]:
        problems.append(f"the newest sealed archive, {newest.name}, does not match its hash in {SEALED_MANIFEST}")
    return problems


# The 7-Zip header, read without the key (7-Zip's 7zFormat.txt): a 32-byte signature header, then the next header at its stated offset, whose
# first byte says whether the archive's own header is stored plainly (kHeader) or packed as a stream (kEncodedHeader). With -mhe=on, the form every
# backup writes (archive_warehouse.encrypt, db/pub/archive_pub.py), that stream is encrypted, and its coders, which are stored in the clear, name AES.
# A plain 7z archive packs its header too, with LZMA alone, so the coder is what tells the two apart, not the header kind.
SEVEN_ZIP_SIGNATURE = bytes.fromhex("377abcaf271c")      # "7z" and four bytes
SEVEN_ZIP_AES = bytes.fromhex("06f10701")              # 7zAES: AES-256 with a SHA-256 key derivation
K_HEADER, K_ENCODED_HEADER = 0x01, 0x17
K_END, K_PACK_INFO, K_UNPACK_INFO, K_SIZE, K_CRC, K_FOLDER = 0x00, 0x06, 0x07, 0x09, 0x0A, 0x0B
NEXT_HEADER_MAX = 64 << 20                              # a next header larger than this is not one a backup writes


def _number(b, i):
    """(value, next index) of a 7z NUMBER at b[i]: the leading one bits of the first byte count the bytes that follow, little-endian."""
    first, i, mask, value = b[i], i + 1, 0x80, 0
    for n in range(8):
        if not first & mask:
            return value | ((first & (mask - 1)) << (8 * n)), i
        value |= b[i] << (8 * n)
        i, mask = i + 1, mask >> 1
    return value, i


def _encoded_header_coders(b):
    """[codec id bytes] of every coder of every folder of an encoded header (b[0] is kEncodedHeader). Raises IndexError or ValueError when the
    bytes are not the shape 7-Zip writes."""
    i = 1
    if b[i] != K_PACK_INFO:
        raise ValueError("no pack info")
    _, i = _number(b, i + 1)                                # the pack position
    streams, i = _number(b, i)
    while b[i] != K_END:
        prop, i = b[i], i + 1
        if prop == K_SIZE:
            for _ in range(streams):
                _, i = _number(b, i)
        elif prop == K_CRC:
            defined, i = b[i], i + 1
            count = streams if defined else sum(bin(x).count("1") for x in b[i:i + (streams + 7) // 8])
            i += 0 if defined else (streams + 7) // 8
            i += 4 * count
        else:
            raise ValueError("unknown pack info property")
    i += 1
    if b[i] != K_UNPACK_INFO or b[i + 1] != K_FOLDER:
        raise ValueError("no folder")
    folders, i = _number(b, i + 2)
    if b[i] != 0:
        raise ValueError("external folders")
    i += 1
    out = []
    for _ in range(folders):
        coders, i = _number(b, i)
        ins = outs = 0
        for _ in range(coders):
            flags, i = b[i], i + 1
            size = flags & 0x0F
            out.append(bytes(b[i:i + size]))
            i += size
            if flags & 0x10:
                n_in, i = _number(b, i)
                n_out, i = _number(b, i)
            else:
                n_in = n_out = 1
            ins, outs = ins + n_in, outs + n_out
            if flags & 0x20:
                props, i = _number(b, i)
                i += props
        for _ in range(outs - 1):                           # the bind pairs
            _, i = _number(b, i)
            _, i = _number(b, i)
        if ins - (outs - 1) > 1:                            # the packed streams' indexes
            for _ in range(ins - (outs - 1)):
                _, i = _number(b, i)
        if not out:
            raise ValueError("a folder with no coder")
    return out


def header_encrypted(path):
    """(True, "") when the file at `path` is a 7z archive whose header is encrypted with AES (-mhe=on), read without the key; else (False, why).
    The two CRCs of the header must hold, so a cut or corrupted file is refused, not guessed at. Neither the names inside nor the content can be
    read without the key from an archive that passes; one whose header is plain lists its file names to anyone, and is refused."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if len(head) < 32 or head[:6] != SEVEN_ZIP_SIGNATURE:
                return False, "not a 7z archive (no 7z signature)"
            start_crc, offset, size, next_crc = struct.unpack("<IQQI", head[8:32])
            if zlib.crc32(head[12:32]) != start_crc:
                return False, "its start header fails its CRC (a cut or corrupted file)"
            if not 0 < size <= NEXT_HEADER_MAX:
                return False, "its header has no plausible size"
            f.seek(32 + offset)
            nxt = f.read(size)
    except OSError as e:
        return False, f"it cannot be read ({type(e).__name__})"
    if len(nxt) != size or zlib.crc32(nxt) != next_crc:
        return False, "its header fails its CRC (a cut or corrupted file)"
    if nxt[0] == K_HEADER:
        return False, "its header is not encrypted: the file names inside are readable (written without -mhe=on)"
    if nxt[0] != K_ENCODED_HEADER:
        return False, "its header is of an unknown kind"
    try:
        coders = _encoded_header_coders(nxt)
    except (IndexError, ValueError):
        return False, "its header's coders cannot be read"
    if SEVEN_ZIP_AES not in coders:
        return False, "its header is packed without AES: a plain archive, or one written without -mhe=on, whose file names are readable"
    return True, ""


def same_folder(a, b, windows=True):
    """True when two paths of this host name one folder: Windows compares them without regard to case or slash."""
    mod = ntpath if windows else posixpath
    return mod.normcase(mod.normpath(a)) == mod.normcase(mod.normpath(b))


def judged_twins(declared=None):
    """The entries of TWINS whose WSL timer conf/deploy/host_tasks.yaml declares enabled (`declared`, its loaded form; None reads the file).
    A disabled or undeclared timer writes no archive here, so its folder would only grow old: it is not judged."""
    _, host_tasks = _twin_helpers()
    timers = (declared if declared is not None else host_tasks.load())["wsl_timers"]
    return tuple(twin for twin in TWINS if timers.get(twin[0], {}).get("enabled"))


def twin_folders(value, windows_value, windows=True, twins=TWINS):
    """[(entry, setting, pattern, folder or None, problem or None)] for each of `twins` (TWINS, or judged_twins()). `value(setting)` is
    the WSL account's setting (governance/host_tasks.py wsl_resolver, which raises Unresolved) and `windows_value(setting)` this account's, or None. The folder is
    the WSL account's value as this host reads it (db/archive_keycloak.py host_path: /mnt/<drive>/... is <drive>:/... on Windows). A
    folder that is not named, or that is the Windows account's own, is a problem; when the WSL account's home or host env file cannot be
    read at all, the one problem stands for every folder."""
    host_path, host_tasks = _twin_helpers()
    out = []
    for entry, setting, pattern in twins:
        try:
            raw = value(setting)
        except host_tasks.Unresolved as e:
            if setting not in str(e):                       # the home or the host env file of that account, not this one setting
                return [("backups", setting, pattern, None, f"their folders are not named: {e}")]
            out.append((entry, setting, pattern, None, f"its folder is not named: {e}"))
            continue
        folder = host_path(raw, windows=windows)
        own = windows_value(setting)
        if own and same_folder(folder, host_path(own, windows=windows), windows):
            out.append((entry, setting, pattern, folder, f"its folder {folder} ({setting} of the WSL account) is the Windows account's own "
                                                         f"folder; a WSL timer writes a folder of its own (conf/deploy/host_tasks.yaml)"))
            continue
        out.append((entry, setting, pattern, folder, None))
    return out


def _twin_helpers():
    """(db/archive_keycloak.py host_path, the module governance/host_tasks.py), imported only when the twins are judged: both modules
    read PyYAML, which the rest of this check does not need."""
    for p in (pathlib.Path(__file__).resolve().parents[1] / "db", pathlib.Path(__file__).resolve().parent):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import archive_keycloak
    import host_tasks
    return archive_keycloak.host_path, host_tasks


def assess_twins(now, value, windows_value, windows=True, read=archives, twins=TWINS):
    """(problems, lines to print) for the WSL timers' folders, judged by their files alone (assess_files): a systemd timer of the WSL
    account cannot be read from here, and its Healthchecks check reports a failed or missed run. A folder that is not there yet, or
    cannot be read, is a failure that names it."""
    problems, lines = [], []
    for entry, setting, pattern, folder, problem in twin_folders(value, windows_value, windows, twins):
        if problem:
            problems.append(f"{entry} (WSL): {problem}")
            continue
        try:
            files = read(folder, pattern)
        except OSError as e:
            problems.append(f"{entry} (WSL): its folder {folder} ({setting} of the WSL account) does not exist or cannot be read: {e}")
            continue
        lines.append(f"=== {len(files)} archive(s) of the {entry} (WSL) in {folder}")
        if files:
            lines.append(f"        newest {files[-1].name}, finished {files[-1].mtime:%Y-%m-%d %H:%M}, {files[-1].size:,} bytes")
        problems += [f"{entry} (WSL): {m}" for m in assess_files(files, now, where=f"its folder {folder}")]
    return problems, lines


def assess_seal_source(source, value, windows=True):
    """Problems as sentences for the sealing task's source, `source` (this account's DT_SEAL_SOURCE_DIR, or None): it must be the WSL
    account's DT_BACKUP_DIR (`value`, governance/host_tasks.py wsl_resolver) as this host reads it. When that setting cannot be read,
    the WSL folders' own problem names it, and nothing is said here."""
    if not source:
        return [f"its source is not named: {SEAL_SOURCE_SETTING} is not set (conf/deploy/host.env.template)"]
    host_path, host_tasks = _twin_helpers()
    try:
        wsl = host_path(value(BACKUP_SETTING), windows=windows)
    except host_tasks.Unresolved:
        return []
    if not same_folder(source, wsl, windows):
        return [f"its source {source} ({SEAL_SOURCE_SETTING}) is not the warehouse backup's folder {wsl} ({BACKUP_SETTING} of the WSL account)"]
    return []


def _age(seconds):
    return f"{seconds / 3600:.1f} h" if seconds < 48 * 3600 else f"{seconds / 86400:.1f} d"


def assess_pgbackrest(info, archiver, now):
    """(problems, lines to print) for the warehouse's pgBackRest repository (decision 0062), from `pgbackrest --output=json info` (`info`,
    loaded) and the row of pg_stat_archiver with archive_mode (`archiver`, a dict: archive_mode, last_archived_time, last_failed_time,
    last_archived_wal, now; times as epoch seconds or None). `now` is epoch seconds. One bound, MAX_AGE, for the newest backup of any
    kind; the newest full has FULL_MAX_AGE. Problems are sentences; nothing here reads or writes anything."""
    problems, lines = [], []
    stanza = next((s for s in info if isinstance(s, dict) and s.get("name") == PGBACKREST_STANZA), None)
    if stanza is None:
        problems.append(f"the stanza {PGBACKREST_STANZA} is missing from `pgbackrest info` (stanza-create has not run, or the repository is another)")
    else:
        status = stanza.get("status", {})
        if status.get("code") != 0:
            problems.append(f"the stanza {PGBACKREST_STANZA} has status code {status.get('code')}: {status.get('message', 'no message')}")
        if stanza.get("cipher", "none") == "none":
            problems.append("the repository is not encrypted (cipher none)")
        backups = sorted(stanza.get("backup", []), key=lambda b: b["timestamp"]["stop"])
        if not backups:
            problems.append(f"the stanza {PGBACKREST_STANZA} has no backup")
        for kind in ("full", "diff", "incr"):
            same = [b for b in backups if b.get("type") == kind]
            if same:
                b = same[-1]
                lines.append(f"        newest {kind}: {b['label']}, {_age(now - b['timestamp']['stop'])} old, database "
                             f"{b['info']['size']:,} bytes, repository {b['info']['repository']['size']:,} bytes")
            else:
                lines.append(f"        newest {kind}: none")
        if backups:
            newest = backups[-1]
            age = now - newest["timestamp"]["stop"]
            if age > MAX_AGE.total_seconds():
                problems.append(f"the newest backup, {newest['label']} ({newest['type']}), is {_age(age)} old (limit {MAX_AGE.total_seconds() / 3600:.0f} h)")
            fulls = [b for b in backups if b.get("type") == "full"]
            if fulls and now - fulls[-1]["timestamp"]["stop"] > FULL_MAX_AGE.total_seconds():
                problems.append(f"the newest full, {fulls[-1]['label']}, is {_age(now - fulls[-1]['timestamp']['stop'])} old "
                                f"(limit {FULL_MAX_AGE.days} d)")
            elif not fulls:
                problems.append("there is no full backup")
        wal = stanza.get("archive") or []
        if wal:
            lines.append(f"        WAL range: {wal[-1].get('min', '?')} to {wal[-1].get('max', '?')}")
    if archiver.get("archive_mode") != "on":
        problems.append(f"archive_mode is {archiver.get('archive_mode')!r}, not 'on': WAL is not archived")
    archived, failed = archiver.get("last_archived_time"), archiver.get("last_failed_time")
    if archived is None:
        problems.append("no WAL has been archived yet (pg_stat_archiver.last_archived_time is empty)")
    else:
        lines.append(f"        archive lag: {_age(archiver['now'] - archived)} since the last archived WAL {archiver.get('last_archived_wal') or '?'}")
    if failed is not None and (archived is None or failed > archived):
        problems.append("the last archive attempt failed after the last success (pg_stat_archiver.last_failed_time is later than last_archived_time)")
    return problems, lines


ARCHIVER_QUERY = ("select current_setting('archive_mode'), extract(epoch from last_archived_time), extract(epoch from last_failed_time), "
                  "coalesce(last_archived_wal, ''), extract(epoch from now()) from pg_stat_archiver")


def _archiver_row(container, sql):
    """The archiver's row through dt.db (its docker route, the role dt.db gives a session: pg_stat_archiver is readable by every role), pointed at
    `container` for this one read. A session with DT_DSN set is refused: dt.db would then read the server that names, not `container`."""
    from dt import db
    if db.dsn():
        raise ValueError("DT_DSN is set: dt.db would read the server it names, not the container; unset it")
    saved = os.environ.get("DT_DB_CONTAINER")
    os.environ["DT_DB_CONTAINER"] = container
    try:
        return db.text(sql)
    except SystemExit as e:                                  # dt.db ends the process on a failed query; here it is a failure to report
        raise ValueError(f"the read of pg_stat_archiver failed: {e}") from e
    finally:
        if saved is None:
            os.environ.pop("DT_DB_CONTAINER", None)
        else:
            os.environ["DT_DB_CONTAINER"] = saved


def read_pgbackrest(container, run=None, query=None):
    """(info, archiver) read in `container`: pgBackRest's info through `docker exec` as postgres, and pg_stat_archiver through dt.db. A read,
    no write. `run(argv)` returns the output text and raises OSError, subprocess.SubprocessError or ValueError on failure; `query(container, sql)`
    returns the archiver's row as text (both are the tests' to give)."""
    import json
    import subprocess

    def default(argv):
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=False, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise ValueError(f"{' '.join(argv[:5])} ... exited {r.returncode}: {' '.join(r.stderr.split())[-200:]}")
        return r.stdout

    run = run or default
    info = json.loads(run(["docker", "exec", "-u", "postgres", container, "pgbackrest", f"--stanza={PGBACKREST_STANZA}", "--output=json", "info"]))
    row = (query or _archiver_row)(container, ARCHIVER_QUERY).strip().split("|")
    if len(row) != 5:
        raise ValueError("pg_stat_archiver returned no row")
    num = lambda v: float(v) if v else None  # noqa: E731
    return info, {"archive_mode": row[0], "last_archived_time": num(row[1]), "last_failed_time": num(row[2]),
                  "last_archived_wal": row[3], "now": float(row[4])}


def main_pgbackrest(container, now=None, run=None, query=None):
    """The pgBackRest judge: prints what it saw and returns 0 or 1."""
    import time
    problems, lines = [], []
    try:
        info, archiver = read_pgbackrest(container, run, query)
    except (OSError, ValueError, KeyError, TypeError) as e:     # JSONDecodeError is a ValueError; a timeout is a SubprocessError, below
        problems.append(f"pgBackRest in {container} could not be read: {e}")
    except Exception as e:                                       # a hung docker is a failure too, never a crash or a pass
        problems.append(f"pgBackRest in {container} could not be read: {type(e).__name__}")
    else:
        problems, lines = assess_pgbackrest(info, archiver, time.time() if now is None else now)
    print(f"=== pgBackRest stanza {PGBACKREST_STANZA} in {container}")
    for line in lines:
        print(line)
    if not problems:
        print(f"  PASS  the newest backup is under {MAX_AGE.total_seconds() / 3600:.0f} h old, the newest full under {FULL_MAX_AGE.days} d, "
              "the repository is encrypted and WAL archiving works")
    for p in problems:
        print(f"  FAIL  {p}")
    print(f"\n{'all passed' if not problems else f'{len(problems)} FAILED'}")
    return 1 if problems else 0


def assess_restic(kind, snaps, now):
    """(problems, lines to print) for `kind`'s rows of `restic snapshots --json` (a list of objects with `time` and `short_id`) at `now` (aware)."""
    if not snaps:
        return [f"the restic repository holds no snapshot of {kind}"], []
    newest = max(snaps, key=lambda s: dt.datetime.fromisoformat(s["time"]))
    age = (now - dt.datetime.fromisoformat(newest["time"])).total_seconds()
    lines = [f"        {len(snaps)} snapshot(s) of {kind}; newest {newest.get('short_id')}, {_age(max(0.0, age))} old"]
    if age > MAX_AGE.total_seconds():
        return [f"the newest snapshot of {kind}, {newest.get('short_id')}, is {_age(age)} old (limit {MAX_AGE.total_seconds() / 3600:.0f} h)"], lines
    return [], lines


def main_restic(kind, now=None, run=None):
    """The restic judge of one kind: `resticprofile --name <kind> snapshots --tag <kind> --json` (conf/deploy/restic/profiles.yaml, which holds
    the repository and the key's reference); prints what it saw and returns 0 or 1. `run` is subprocess.run's signature (the tests' to give)."""
    import json
    import subprocess
    run, problems, lines = run or subprocess.run, [], []
    profiles = pathlib.Path(__file__).resolve().parents[1] / "conf" / "deploy" / "restic" / "profiles.yaml"
    try:
        r = run([str(pathlib.Path.home() / ".local" / "bin" / "resticprofile"), "--quiet", "--config", str(profiles), "--name", kind, "snapshots", "--tag", kind, "--json"],
                capture_output=True, text=True, timeout=300)     # resticprofile by path: a unit's PATH holds no ~/.local/bin
        if r.returncode != 0:
            raise RuntimeError(f"resticprofile exit {r.returncode}: {' '.join(r.stderr.split())[-300:]}")
        snaps = json.loads(next(line for line in reversed(r.stdout.splitlines()) if line.startswith("[")))
    except Exception as e:                                       # a missing binary, key or repository, a refusal or a timeout: a failure, never a pass
        problems.append(f"the restic repository cannot be read: {type(e).__name__}: {e}")
    else:
        problems, lines = assess_restic(kind, snaps, now or dt.datetime.now(dt.UTC))
    print(f"=== restic snapshots of {kind} (resticprofile profile {kind})")
    for line in lines:
        print(line)
    if not problems:
        print(f"  PASS  the newest snapshot of {kind} is under {MAX_AGE.total_seconds() / 3600:.0f} h old")
    for p in problems:
        print(f"  FAIL  {p}")
    print(f"\n{'all passed' if not problems else f'{len(problems)} FAILED'}")
    return 1 if problems else 0


def main(is_windows=None, argv=()):
    """is_windows is injected by the tests, so no test has to patch os.name (that changes pathlib for the whole process). `argv` is the
    command line (the entry point passes sys.argv[1:])."""
    sys.stdout.reconfigure(encoding="utf-8")
    kind = next((a.split("=", 1)[1] if "=" in a else (argv[i + 1] if i + 1 < len(argv) else "") for i, a in enumerate(argv)
                 if a == "--restic" or a.startswith("--restic=")), None)
    if kind is not None:
        if not kind:
            print("  FAIL  --restic needs a kind (airflow, keycloak, pub)")
            return 1
        return main_restic(kind)
    if is_windows is None:
        is_windows = os.name == "nt"
    if not is_windows:
        container = next((a.split("=", 1)[1] if "=" in a else argv[i + 1] for i, a in enumerate(argv)
                          if a == "--pgbackrest" or a.startswith("--pgbackrest=")), None) \
            or paths.setting(PITR_SETTING, required=False)
        if container:
            return main_pgbackrest(container)
        print("  N/A   the sealed copy and the WSL account's backup folders are read through the Windows host's settings; "
              "not applicable on this host")
        return 2
    # The WSL timers' backups (conf/deploy/host_tasks.yaml, wsl_timers), those declared enabled: each folder as the WSL account's host env
    # file names it, read here.
    _, host_tasks = _twin_helpers()
    wsl_value = host_tasks.wsl_resolver(nt=is_windows)
    problems, twin_lines = assess_twins(dt.datetime.now(), wsl_value, lambda n: paths.setting(n, required=False), windows=is_windows,
                                        twins=judged_twins())
    for line in twin_lines:
        print(line)
    # The sealed copy is judged by its files, not by its task: the sealing task is SYSTEM's and invisible to this account.
    problems += [f"sealed copy: {m}" for m in assess_seal_source(paths.setting(SEAL_SOURCE_SETTING, required=False), wsl_value, windows=is_windows)]
    sealed_dir = paths.setting(SEALED_SETTING, required=False)
    sealed = None
    if not sealed_dir:
        problems.append(f"the sealed backup directory is not named: {SEALED_SETTING} is not set (conf/deploy/host.env.template)")
    else:
        try:
            sealed = archives(sealed_dir)
        except OSError as e:
            problems.append(f"the sealed backup directory {sealed_dir} cannot be read: {e}")
    if sealed is not None:
        print(f"=== {len(sealed)} sealed archive(s) in {sealed_dir}")
        print(f"        this account cannot read the task {SEAL_TASK} (a SYSTEM task); that it exists was proven by the elevated apply "
              f"of 2026-10-15, and this check judges the sealed files instead: the newest .7z under "
              f"{SEALED_MAX_AGE.total_seconds() / 3600:.0f} h old, listed in {SEALED_MANIFEST} with its real hash")
        try:
            manifest = read_manifest(sealed_dir)
        except (OSError, ValueError):             # unreadable, or not text (UnicodeDecodeError is a ValueError): assess_sealed reports a missing manifest
            manifest = None
        problems += [f"sealed copy: {m}" for m in assess_sealed(sealed, manifest, dt.datetime.now(),
                                                                 lambda n: sha256_of(pathlib.Path(sealed_dir, n)))]
    if not problems:
        print(f"  PASS  each judged WSL backup's newest archive is under {MAX_AGE.total_seconds() / 3600:.0f} h old, encrypted and whole, "
              "and the sealed copy is fresh and listed in its manifest with its real hash")
    for p in problems:
        print(f"  FAIL  {p}")
    print(f"\n{'all passed' if not problems else f'{len(problems)} FAILED'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(argv=sys.argv[1:]))
