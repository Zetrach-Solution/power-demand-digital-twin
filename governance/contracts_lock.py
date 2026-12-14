"""A bounded number of contract runs at a time on this machine (two slots).

check_contracts.py runs the whole unit-test suite, many `docker exec psql` queries and the engine's inputs. Two runs at once (a gate, the nightly job, a
session testing its own branch, verify.py's child) once ended with one of them returning no output at all (2026-11-02, 09:59 JST). The cause was never found
in the checker (each run keeps its scratch space in its own temp directory and its tests isolate their state), and two runs side by side were reproduced to
finish with output (RUNBOOK.md, "Contract runs: two slots"). The lock stays, as a cap: a run takes a free slot first, waits for one when both are taken
and says so, and a killed holder frees its slot by itself (a slot is an operating-system byte-range lock, so a crash cannot leave it set).

    from contracts_lock import acquire
    hold = acquire()            # waits, printing who it waits for; returns a handle that releases the slot when closed or when the process ends

Slots: `contracts.lock` and `contracts.1.lock` in the state directory's locks folder (SLOTS of them; PGDT_CONTRACTS_SLOTS=1 restores one at a time).

No state directory (CI) means no shared machine to protect: acquire() returns at once.

The merge gate takes a slot once, for its whole run, right after the database lock, and names itself in INHERIT_ENV for its children. A child's acquire()
then returns at once when a slot's info file names that pid as the holder. So a gate's contracts, verify.py and the contracts inside it never queue behind a CI
job, and the wait happens once, before any time limit starts (2026-11-02: Zetrach-Solution/power-grid-dt-history#986 was failed twice by waiting for a lock CI held).
"""
import json
import os
import pathlib
import sys
import time

from filelock import FileLock, Timeout

WAIT_S = 2700            # a run that cannot start within 45 minutes is reported, not waited for forever
CI_WAIT_S = 900          # in CI the wait is bounded well below the job's 45-minute timeout, which also has to hold the setup and the run itself: a job that waited longer
                         # was cancelled by the timeout inside acquire() with no message (2026-11-03, Zetrach-Solution/power-grid-dt-history#1018, behind the merge gate's hold of this lock since Zetrach-Solution/power-grid-dt-history#1029).
                         # Failing at 15 minutes frees the runner and says who holds the lock; a rerun after the gate finishes clears it.


def default_wait():
    return CI_WAIT_S if os.environ.get("GITHUB_ACTIONS") == "true" else WAIT_S
POLL_S = 3
INHERIT_ENV = "PGDT_CONTRACTS_LOCK_HELD_BY"   # set by the process that holds the lock, for the processes it starts
SAY_EVERY_S = 60
SLOTS = 2                # contract runs allowed at once; see the module docstring


def slots():
    v = os.environ.get("PGDT_CONTRACTS_SLOTS", "")
    return int(v) if v.isdigit() and int(v) >= 1 else SLOTS


def locks_dir(state=None):
    """The folder that holds the slot files, or None when there is no shared machine to protect.

    An explicit `state` (the tests') wins; then `<state directory>/locks`."""
    if state is not None:
        return pathlib.Path(state) / "locks" if pathlib.Path(state).is_dir() else None
    st = state_dir()
    if st is None or not pathlib.Path(st).is_dir():
        return None
    return pathlib.Path(st) / "locks"


def slot_paths(d, name, n):
    """(lock, info) per slot: slot 0 keeps the file names every earlier run and tool knows."""
    return [(d / (f"{name}.lock" if i == 0 else f"{name}.{i}.lock"), d / (f"{name}.lock.info" if i == 0 else f"{name}.{i}.lock.info")) for i in range(n)]


def state_dir():
    d = os.environ.get("PGDT_STATE_DIR")
    if d:
        return pathlib.Path(d)
    p = pathlib.Path.home() / "Workspace" / "DSDE" / "PGDT_state"
    return p if p.is_dir() else None


class Held(Exception):
    """The lock stayed taken for the whole wait."""


class Handle:
    def __init__(self, lock, info_path):
        self._fh, self._info = lock, info_path        # _fh: the held FileLock, None when nothing is held

    def close(self):
        if self._fh is not None:
            try:
                self._info.unlink()
            except OSError:
                pass
            self._fh.release()
            self._fh = None

    __enter__ = lambda self: self
    __exit__ = lambda self, *a: self.close()


def holder(info_path):
    """Who wrote the info file last: {} when there is none or it cannot be read. The file is a hint for the message; the byte lock is the truth."""
    try:
        return json.loads(pathlib.Path(info_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def acquire(name="contracts", wait_s=WAIT_S, poll_s=POLL_S, say=None, state=None, sleep=time.sleep, clock=time.monotonic, n_slots=None):
    say = say or (lambda m: print(m, flush=True))
    d = locks_dir(state)
    if d is None:
        return Handle(None, None)
    d.mkdir(exist_ok=True)
    paths = slot_paths(d, name, n_slots or slots())
    inherited = os.environ.get(INHERIT_ENV, "")
    if inherited.isdigit() and any(holder(info).get("pid") == int(inherited) for _, info in paths):
        return Handle(None, None)                 # the parent that started this process holds a slot and says so
    start = last_said = clock()
    told = False
    while True:
        for path, info in paths:
            lock = FileLock(path, timeout=0)
            try:
                lock.acquire()
            except Timeout:
                continue
            if told:
                say(f"[{name}] a slot is free after {int(clock() - start)} s; starting")
            info.write_text(json.dumps({"pid": os.getpid(), "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "cwd": os.getcwd()}), encoding="utf-8")
            return Handle(lock, info)
        now = clock()
        who = "; ".join(f"pid {holder(i).get('pid', '?')}, started {holder(i).get('started', '?')}, in {holder(i).get('cwd', '?')}" for _, i in paths)
        if now - start > wait_s:
            raise Held(f"{len(paths)} {name} run(s) held {', '.join(str(p) for p, _ in paths)} for {int(now - start)} s: {who}. "
                       "Another run holds the slots (a CI job, a local run or the nightly verify); rerun this job when one has finished (nothing is wrong with the change)")
        if not told or now - last_said >= SAY_EVERY_S:
            say(f"[{name}] waiting for a free slot ({len(paths)} runs at a time on this machine; held by {who})")
            told, last_said = True, now
        sleep(poll_s)


def main(argv=None):
    """`python governance/contracts_lock.py --status`: how many slots are free, or who holds each."""
    d = locks_dir()
    if d is None:
        print("no state directory: nothing to lock")
        return 0
    held = []
    for path, info in slot_paths(d, "contracts", slots()):
        if not path.exists():
            continue
        try:
            with FileLock(path, timeout=0):
                continue
        except Timeout:
            pass
        h = holder(info)
        held.append(f"pid {h.get('pid', '?')} since {h.get('started', '?')} in {h.get('cwd', '?')}")
    if not held:
        print("FREE")
        return 0
    print(f"HELD {len(held)} of {slots()}: " + "; ".join(held))
    return 1 if len(held) >= slots() else 0


if __name__ == "__main__":
    sys.exit(main())
