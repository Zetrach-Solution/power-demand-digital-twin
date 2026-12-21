"""Reuse the golden reference's last pass when nothing it depends on has changed.

Mainstream equivalent: the remote cache of Bazel or Nx, keyed on the hash of a task's inputs. Not used directly because those tools need a declared build graph; here the
inputs are found by watching the one run that produced the result.

The golden reference (governance/golden.py --check) reads the stored tables and a few files and runs nothing else, so its answer can change only if the database changed or a
file it read changed. A pass is recorded with
  - the database fingerprint taken AFTER the run (see below): pg_current_wal_lsn() (every write to a logged table advances it), the postmaster start time (a restart is a new epoch), and
    the count of unlogged tables (their writes are not in the WAL: any means no caching at all);
  - the container name;
  - the files the check opened (an audit hook watches the one run), the directories it listed, and GOLDEN_INPUTS (its own code, the reference, what it imports, the lock and the
    engine code) with the engine's input files golden.py hashes, present or not, hashed after the run.
A later run reuses the pass only when the fingerprint and every hash are equal. Anything else, and any doubt, runs the check for real.

Reasons not to record a run (it writes nothing, the old record is removed): the check failed; it started a process other than `docker exec ... psql`, opened a file for writing,
touched the network, or used a call this module does not watch. The fingerprint is taken after the run because the run itself advances the WAL (page pruning on read: 1.1 MB across
one full run, 2026-11-05), so one taken before it never matches again. What guards the run is a second reading: the database's own count of rows inserted, updated and deleted
(pg_stat_user_tables; the database-wide counter also counts catalog rows; reads do not move it) is taken before and after, and a pass is recorded only when the two are equal
("the database was written during the run" otherwise). A record older than MAX_AGE_S is not reused either.

The gates workflow's database job sets PGDT_GOLDEN_CACHE to the record's path and keeps the record between jobs in GitHub's cache (each job's container is new): restored before the
check, saved after a pass that wrote a new one. A pull request's run reads its own saves and main's, never another pull request's. A record of one kind is never reused for another.
"""
import hashlib
import json
import os
import pathlib
import re
import sys
import time

VERSION = 1
MAX_AGE_S = 24 * 3600
FINGERPRINT_SQL = ("select pg_current_wal_lsn()::text, pg_postmaster_start_time()::text, "
                   "(select count(*) from pg_class where relpersistence = 'u' and relkind in ('r', 'm')), "
                   "(select coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0)::bigint from pg_stat_user_tables)")
# Calls that make a run's result depend on something this module does not hash.
UNWATCHED = ("os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "socket.connect", "socket.bind", "ctypes.dlopen", "ctypes.call_function")
# The golden reference's: its code and its reference, the modules it imported before the run was watched (dt/db, dt/publish for the hash rule, data_files), the lock, and the engine code,
# which the check does not run (IWA-102: it reads the stored tables) but whose change is the change it exists to watch, so an engine change reads the tables again.
GOLDEN_ENV_PATH = "PGDT_GOLDEN_CACHE"
GOLDEN_KIND = "golden"
GOLDEN_INPUTS = ("governance/golden.py", "governance/state_cache.py", "governance/data_files.py", "artifacts/golden/fy2024.json", "requirements_lock.txt",
                 "dt/db/", "dt/publish/", "dt/engine/")
PSQL_CLIENT = re.compile(r"^psql(\.exe)?$", re.I)     # the client program's file name: dt/db's DSN route runs the local client itself (dt/db/client.py)


def docker_query(container, user):
    """A `query(sql)` for fingerprint(): the same route as the contracts' own q() (`docker exec psql`, or dt.db's DSN route when DT_DSN is set), read-only."""
    import subprocess

    def query(sql):
        from dt.db import client as _client
        if _client.dsn():
            p = _client.psql(["-tA", "-F", "|", "-c", sql], options="-c default_transaction_read_only=on", capture_output=True)
        else:
            p = subprocess.run(["docker", "exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on", "-i", container, "psql", "-U", user, "-d", _client.DEFAULT_DB,
                                "-tA", "-F", "|", "-c", sql], capture_output=True)
        if p.returncode:
            raise RuntimeError(p.stderr.decode("utf-8", "replace")[:200])
        return [ln.split("|") for ln in p.stdout.decode("utf-8", "replace").strip().splitlines() if ln]
    return query


def route(env=None):
    """(target, query) for the database dt/db reaches: on the DSN route the target names the DSN by its sha256 (it holds no password, and it is not written down), else
    the container; `query` is docker_query's, which takes the same route."""
    from dt.db import client as _client
    dsn = _client.dsn()
    if dsn:
        return "dsn " + hashlib.sha256(dsn.encode("utf-8")).hexdigest()[:16], docker_query("", "")
    from dt.db import retired_names
    container = retired_names.live((env or os.environ).get("DT_DB_CONTAINER") or "pgdt-db")     # by the name it carries today
    return container, docker_query(container, _client.user())


def fingerprint(query):
    """{"lsn", "started", "unlogged"} from `query(sql) -> [[cell, ...]]`, or None when it cannot be read or any unlogged table exists (then nothing is cached). Pure."""
    try:
        rows = query(FINGERPRINT_SQL)
        lsn, started, unlogged, writes = rows[0][0], rows[0][1], int(rows[0][2]), int(rows[0][3])
    except Exception:                                  # any failure to read the database is a reason to run, never a reason to reuse
        return None
    if unlogged or not lsn or not started:
        return None
    return {"lsn": lsn, "started": started, "unlogged": unlogged, "writes": writes}


def core(fp):
    """What a record stores and a lookup compares: the position and epoch of the WAL. The write counts are only the guard around a run."""
    return {k: fp[k] for k in ("lsn", "started", "unlogged")} if fp else None


def _norm(data):
    return data.replace(b"\r\n", b"\n")                # a checkout's line endings are not a change


def _file_hash(path):
    try:
        return hashlib.sha256(_norm(pathlib.Path(path).read_bytes())).hexdigest()
    except OSError:
        return "absent"


def _expand(root, entries):
    """Files for a list of repository paths; an entry ending in / is every file under it."""
    out = set()
    for e in entries:
        p = root / e
        if e.endswith("/"):
            out.update(x.relative_to(root).as_posix() for x in p.rglob("*") if x.is_file() and "__pycache__" not in x.parts)
        else:
            out.add(e)
    return out


def hash_inputs(root, files, dirs):
    """One hash over the content of every file and the names in every directory. Paths are relative to `root` when inside it, else absolute. Pure given the disk."""
    root = pathlib.Path(root)
    h = hashlib.sha256()
    for f in sorted(files):
        p = pathlib.Path(f) if os.path.isabs(f) else root / f
        h.update(f"F {f} {_file_hash(p)}\n".encode())
    for d in sorted(dirs):
        p = pathlib.Path(d) if os.path.isabs(d) else root / d
        try:
            names = sorted(x.name for x in p.iterdir())
        except OSError:
            names = ["absent"]
        h.update(f"D {d} {hashlib.sha256(chr(10).join(names).encode()).hexdigest()}\n".encode())
    return h.hexdigest()


def decide(record, fp, container, root, now_hash=None, now=None, kind=None):
    """(reuse?, why). Pure given the disk. `record` is what was written after a passing run, or None; `kind` is the record's kind (None: the default kind)."""
    if not isinstance(record, dict) or record.get("v") != VERSION:
        return False, "no usable record of a passing run"
    if record.get("kind") != kind:
        return False, "the record is of another kind"
    if fp is None:
        return False, "the database fingerprint could not be read (or an unlogged table exists)"
    if record.get("container") != container:
        return False, "the record is for another database container"
    if record.get("fingerprint") != core(fp):
        return False, "the database has been written since the recorded pass"
    age = (now if now is not None else time.time()) - float(record.get("at_epoch") or 0)
    if not 0 <= age <= MAX_AGE_S:
        return False, "the recorded pass is older than a day (or dated in the future): the state contracts run in full"
    files, dirs = record.get("files") or [], record.get("dirs") or []
    if not files:
        return False, "the record lists no input files"
    if (now_hash or hash_inputs(root, files, dirs)) != record.get("hash"):
        return False, "a file the state contracts read has changed"
    return True, f"reused the pass of {record.get('at')} (database and inputs unchanged)"


def load(path):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class Recorder:
    """Watches one run: which repository files and directories the watched sections touch, and whether anything made the result uncacheable. Install with
    `sys.addaudithook(rec.hook)` and call `rec.enter(cid)` as each section starts."""

    def __init__(self, state_ids, root):
        self.state_ids, self.root = set(state_ids), pathlib.Path(root).resolve()
        self.cur, self.files, self.dirs, self.uncacheable, self.seen = None, set(), set(), [], set()
        self._env_dirs = [pathlib.Path(p).resolve() for p in {sys.prefix, sys.base_prefix}]

    def enter(self, cid):
        self.cur = cid
        if cid in self.state_ids:
            self.seen.add(cid)

    def _inside_environment(self, p):
        return any(e in p.parents or p == e for e in self._env_dirs) or "site-packages" in p.parts or "__pycache__" in p.parts

    def _rel(self, p):
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            return p.as_posix()

    def hook(self, event, args):
        # Limit: this sees files opened while a watched section runs. A module already imported before the hook was installed is not opened
        # again, so it is not recorded; it must be listed in the `inputs` given to finish(), or a change to it is invisible here until the 24 h limit.
        # tests/unit/test_state_cache.py pins this.
        if self.cur not in self.state_ids:
            return
        try:
            if event == "open":
                path, mode, flags = args[0], args[1], args[2]
                if not isinstance(path, (str, bytes, os.PathLike)):
                    return
                p = pathlib.Path(os.fsdecode(path)).resolve()
                if os.name == "nt" and str(p).lower() in ("nul", "\\\\.\\nul") or p.as_posix() == "/dev/null":
                    return
                writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT))
                if writing:
                    self.uncacheable.append(f"{self.cur} opened {self._rel(p)} for writing")
                elif p.is_file() and not self._inside_environment(p):
                    self.files.add(self._rel(p))
            elif event in ("os.listdir", "os.scandir"):
                if args and args[0] is not None:
                    p = pathlib.Path(os.fsdecode(args[0])).resolve()
                    if not self._inside_environment(p):
                        self.dirs.add(self._rel(p))
            elif event == "subprocess.Popen":
                raw = args[1] if len(args) > 1 else ""        # a list on POSIX, the joined command line (a str) on Windows
                argv = [str(x) for x in raw] if isinstance(raw, (list, tuple)) else str(raw).split()
                if not ((argv[:2] == ["docker", "exec"] and "psql" in argv) or (argv and PSQL_CLIENT.match(pathlib.PurePath(argv[0]).name))):
                    self.uncacheable.append(f"{self.cur} started a process: {' '.join(argv)[:80] or repr(args)[:80]}")
            elif any(event == u or event.startswith(u) for u in UNWATCHED):
                self.uncacheable.append(f"{self.cur} used {event}")
        except Exception as e:                         # a hook that cannot tell must say so, never let a run be cached on its guess
            self.uncacheable.append(f"{self.cur}: the audit hook failed on {event}: {type(e).__name__}")

    def finish(self, path, fp, container, failed_ids, fp_after=None, extra_files=None, now=None, *, inputs, kind=None):
        """Write the record when every watched section that ran passed and nothing made the run uncacheable; remove it otherwise. Returns (written?, why). `inputs` are
        the repository paths hashed beside what the run opened; `kind` is written into the record (None: the default kind)."""
        p = pathlib.Path(path)
        why = None
        if failed_ids:
            why = ("a state contract failed: " if kind is None else "the check failed: ") + ", ".join(sorted(failed_ids))
        elif self.uncacheable:
            why = "not cacheable: " + "; ".join(self.uncacheable[:3])
        elif fp is None or fp_after is None:
            why = "the database fingerprint could not be read before or after the run"
        elif fp["writes"] != fp_after["writes"]:
            why = "the database was written during the run"
        elif not self.seen >= self.state_ids:
            why = "not every state contract ran"
        if why is None:
            files = sorted(set(self.files) | _expand(self.root, inputs) | set(extra_files or ()))
            dirs = sorted(self.dirs)
            rec = {"v": VERSION, "container": container, "fingerprint": core(fp_after), "files": files, "dirs": dirs, "hash": hash_inputs(self.root, files, dirs),
                   "passed": sorted(self.seen), "at": now or time.strftime("%Y-%m-%dT%H:%M:%S%z"), "at_epoch": time.time()}
            if kind is not None:
                rec["kind"] = kind
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_name(p.name + ".tmp")
                tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8", newline="\n")
                os.replace(tmp, p)
                return True, "recorded"
            except OSError as e:
                why = f"the record could not be written: {e}"
        try:
            p.unlink()
        except OSError:
            pass
        return False, why

