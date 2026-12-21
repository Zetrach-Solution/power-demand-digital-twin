#!/usr/bin/env python3
"""Fail when the newest archive or snapshot of a nightly database backup is stale, shrunken or unencrypted.

On 2026-09-11 the nightly backup had not run for two nights, and nothing said so. A
Windows Update restart left no session for the account the task runs as, and the
task runs only inside one (IWA-88). The task still read "Ready", and its last
result was still 0 from the run before. The age of the newest archive is the one
signal that does not depend on the job reporting its own failure.

TWINS are the backup writers whose folders the off-site copy reads (db/archive_offsite.py): the warehouse database (db/archive_warehouse.py),
the members' site Keycloak (db/archive_keycloak.py, decision 0053: one encrypted <stack>-<UTC stamp>.7z per run), the publication database
(db/pub/archive_pub.py) and Airflow's metadata database (db/archive_warehouse.py on pgdt_airflow_db). The backups of record run on ESI
(conf/deploy/systemd/svc and conf/deploy/systemd/prd); until the #468 cut-over plus its rollback window, the WSL timers of
the transition backups (wsl_timers) also back up the stores the members' site serves on the Windows host. Each has its own Healthchecks check, and no
folder of the Windows host is judged here (#744). assess_files judges a folder's archives by their files alone: it fails when the folder holds no archive of
its kind, when the newest is older than MAX_AGE (26 hours, the nightly run plus slack, so a check made while that night's run is still
writing does not fail), when it is under MIN_RATIO of the previous one of the same kind (what a run killed partway through leaves), or
when it is a plain .dump (encryption was skipped). Read-only: it lists files and reads them.

header_encrypted(path) proves from a 7z file's own header, without the key, that it is encrypted the way the backups encrypt (AES, file names included:
-mhe=on). This check judges archives by their names; db/archive_offsite.py, which sends archives off the host, refuses any that fails the proof.

The warehouse of record on ESI (decision 0062) is judged on Linux by its pgBackRest repository: `--pgbackrest <container>`, or the host
setting PGDT_PITR_CONTAINER, reads `pgbackrest --stanza=pgdt-warehouse --output=json info` through `docker exec` in that container and
pg_stat_archiver through dt.db (both reads) and fails when: the stanza is missing or its status code is not 0; there is no backup; the newest backup of any type is
older than MAX_AGE; the newest full is older than FULL_MAX_AGE (8 days); the repository cipher is none; last_failed_time is later than
last_archived_time; or archive_mode is not on. It prints the newest full, differential and incremental, the WAL range and the archive's lag.

A small store's restic repository (decision 0071) is judged with `--restic <kind>` (airflow, lineage, keycloak, pub): resticprofile's profile of the kind
(conf/deploy/restic/profiles.yaml) reads `restic snapshots --tag <kind> --json` in the account's repository with the backups' key, and the check
fails when the repository cannot be read, the kind has no snapshot, or its newest snapshot is older than MAX_AGE. It prints the newest
snapshot's age. Without the option nothing of the above changes.

Exit codes: 0 passed, 1 failed, 2 not applicable (a host with neither --pgbackrest, PGDT_PITR_CONTAINER nor --restic, such as the
Windows host, whose folders are not judged since the Windows exit (#744), gets this, not a FAIL; verify.py's summary counts the two apart).

    python governance/check_backup_fresh.py
    python governance/check_backup_fresh.py --pgbackrest pgdt-db       # Linux: the pgBackRest repository of the warehouse of record
    python governance/check_backup_fresh.py --restic <kind>            # Linux: the restic repository's snapshots of a small store
"""
import datetime as dt
import os
import pathlib
import re
import struct
import sys
import zlib
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from dt import paths  # noqa: E402  (standard library only)
from dt.db import retired_names  # noqa: E402  (the names the warehouse database answers to on this host, #1373)

BACKUP_SETTING = "DT_BACKUP_DIR"                       # the host setting that names the warehouse backup's folder
MAX_AGE = dt.timedelta(hours=26)
MIN_RATIO = 0.8
SEALED_MAX_AGE = dt.timedelta(hours=52)  # kept for Control Plane's 0029 probe, which imports it; goes when that probe retires
PITR_SETTING = "PGDT_PITR_CONTAINER"                # the host setting that names the container whose pgBackRest repository is judged (Linux)
PGBACKREST_STANZA = "pgdt-warehouse"               # the warehouse's stanza (decision 0062; db/dev_database.py PITR_STANZA)
FULL_MAX_AGE = dt.timedelta(days=8)                # the newest full: weekly on Saturday, plus a day of slack
NAME = re.compile(rf"^(?:{'|'.join(map(re.escape, sorted(retired_names.names_of('pgdt_db'))))})_\d{{8}}_\d{{6}}\.(7z|dump)$")   # pgdt_db, PGDT_DB_NAME's
PUB_SETTING = "DT_PUB_BACKUP_DIR"                    # the host setting of the publication database's backup (db/pub/archive_pub.py), encrypted archives only
PUB_NAME = re.compile(r"^pgdt_pub_\d{8}_\d{6}\.7z$")
KEYCLOAK_SETTING = "DT_KEYCLOAK_BACKUP_DIR"         # the host setting of the gateway Keycloak's backups (db/archive_keycloak.py)
KEYCLOAK_STACK = "lan"                             # the members' site's stack on the Windows host: its archives are lan-<stamp>.7z
# The stacks whose Keycloak archives the kind keycloak holds: lan, and prd, production on ESI (conf/deploy/systemd/prd).
# Each account's DT_KEYCLOAK_BACKUP_DIR holds its own stack's archives only; the off-site copy takes the kind keycloak by this name.
KEYCLOAK_STACKS = (KEYCLOAK_STACK, "prd")
KEYCLOAK_NAME = re.compile(rf"^(?:{'|'.join(KEYCLOAK_STACKS)})-\d{{8}}T\d{{6}}Z\.7z$")   # db/archive_keycloak.py archive_pattern(); a test holds them together
AIRFLOW_NAME = re.compile(r"^airflow_\d{8}_\d{6}\.7z$")    # db/archive_warehouse.py on pgdt_airflow_db: <database>_<stamp>.7z
# The timers that write a backup folder (conf/deploy/systemd/svc or conf/deploy/systemd/prd): (the timer's name, the
# setting of the account that names its folder, the archives it writes). The warehouse and Airflow database backups share one folder, told apart by name.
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


def main(argv=()):
    """`argv` is the command line (the entry point passes sys.argv[1:])."""
    sys.stdout.reconfigure(encoding="utf-8")
    kind = next((a.split("=", 1)[1] if "=" in a else (argv[i + 1] if i + 1 < len(argv) else "") for i, a in enumerate(argv)
                 if a == "--restic" or a.startswith("--restic=")), None)
    if kind is not None:
        if not kind:
            print("  FAIL  --restic needs a kind (airflow, lineage, keycloak, pub)")
            return 1
        return main_restic(kind)
    container = next((a.split("=", 1)[1] if "=" in a else argv[i + 1] for i, a in enumerate(argv)
                      if a == "--pgbackrest" or a.startswith("--pgbackrest=")), None) or paths.setting(PITR_SETTING, required=False)
    if container:
        return main_pgbackrest(container)
    print(f"  N/A   no backup is judged on this host: give --pgbackrest, --restic or the host setting {PITR_SETTING}")
    return 2


if __name__ == "__main__":
    sys.exit(main(argv=sys.argv[1:]))
