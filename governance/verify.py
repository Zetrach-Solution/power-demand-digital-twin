#!/usr/bin/env python3
"""One run that says whether this project is healthy: the first thing to run when you take it over.

  python governance/verify.py                    # environment, contracts, unit tests, SSOT, engine
  python governance/verify.py --handover         # also stage 0c, taking the project over: materials, memory, .env, raw data, branches

Design:
  Expected values come from docs/key_numbers.json (the SSOT) wherever possible; no figure is typed into the script.
  The only typed numbers are the rough bounds for "did the engine really run", and they are ranges.
  If any check fails, the run ends with FAIL and exit code 1.
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from dt.db import (
    client as _dbc,  # the role it reads as: pgdt_platform, not the superuser (decision 0023)
)

# The warehouse's name today, for the hint (to-do row B6 makes it pgdt-db).
from dt.db import retired_names as _retired

PY = ROOT / ".venv" / "Scripts" / "python.exe"
if not PY.exists():
    PY = ROOT / ".venv" / "bin" / "python"          # Linux/macOS

# The rebuild of a missing .venv, as CLAUDE.md gives it: Linux first (the development platform from 2026-12-01),
# the Windows interpreter path as a note.
VENV_REBUILD = (
    "uv venv .venv",
    "uv pip install -p .venv/bin/python -r requirements_lock.txt",
    "uv pip install -p .venv/bin/python -e . --no-deps --no-build-isolation",
)
VENV_REBUILD_WINDOWS_NOTE = "on Windows, -p takes .venv/Scripts/python.exe"


def is_na(returncode, tail_lines, host_is_nt=None):
    """Whether a host check's exit 2 means "not applicable", or a real failure that shares the code (review of Zetrach-Solution/power-grid-dt-history#111).

    Python itself exits 2 when it cannot open the script it was given, so a renamed, deleted or misspelled check_backup_fresh.py or
    check_exposure.py would otherwise read like the two scripts' own, deliberate "not applicable on this host" exit. Only a host that is not
    Windows, running a script whose own last line says N/A, is not applicable (decision 0009); every other exit 2 is a FAIL. tail_lines is the
    process's stdout and stderr together, split into lines, with trailing blank lines stripped by the caller."""
    if host_is_nt is None:
        host_is_nt = os.name == "nt"
    return (returncode == 2 and not host_is_nt
            and bool(tail_lines) and tail_lines[-1].strip().startswith("N/A"))


def run(cmd, **kw):
    env = {**os.environ, "PYTHONUTF8": "1", "MSYS_NO_PATHCONV": "1", "PYTHONUNBUFFERED": "1",
           "PGDT_CONTRACTS_FULL": "1"}      # verify.py runs the whole set: an inherited GITHUB_EVENT_NAME must not cut the state contracts (contract_scope.state_off)
    import state_cache
    env.pop(state_cache.ENV_REUSE, None)         # verify.py never reads or writes the state-contract cache (governance/state_cache.py)
    env.pop(state_cache.ENV_PATH, None)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(ROOT), **kw)

def head(t):
    print(f"\n=== {t} ===", flush=True)

# The private data root (PRIVATE in governance/data_files.py) is not tracked: a new worktree or clone, or a pull across the change that
# untracked a file, leaves it out, and the engine run below then stops on station_levels_v6.csv. This is the one command that puts it back:
# data_files.RESTORE_COMMAND, written out here because this file must load before the .venv is known (tests/unit/test_verify.py holds them equal).
RESTORE_PRIVATE = "python governance/data_manifest.py --restore-private"


def private_absent():
    """The pinned files of the private data root that this checkout does not have, sorted."""
    import data_files
    return sorted(p for p, (pin, now) in data_files.private_state().items() if pin and now is None)

def psql(container, sql):
    """One query on the container's warehouse database as dt.db's default role (pgdt_platform, decision 0023)."""
    return run(["docker", "exec", "-i", container, "psql", "-U", _dbc.user(), "-d", _dbc.DEFAULT_DB, "-tAc", sql])

def git(*args):
    return run(["git", *args])


# The warehouse: the tree names it by role, and this host gives its container's name (conf/deploy/host.env.template;
# RUNBOOK, "Host settings"). A setting that does not resolve leaves a name no container carries: a stop that finds nothing, a writer that names the
# wrong container. One check, in stage 0, which --handover runs too.
DB_NAME_SETTINGS = ("PGDT_DB_CONTAINER_NAME",)


def docker_container_names(runner=subprocess.run, which=None):
    """(the set of container names docker lists on this host, every state, or None, and a note). None when docker is not on this host or does
    not answer: then the containers' existence is not checked, and the note says so."""
    import shutil
    exe = (which or shutil.which)("docker")
    if not exe:
        return None, "docker is not on this host, so the containers were not looked for"
    try:
        r = runner([exe, "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                   timeout=30, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"docker did not answer ({type(e).__name__}), so the containers were not looked for"
    if r.returncode != 0:
        return None, f"docker ps exited {r.returncode}, so the containers were not looked for: {(r.stderr or '').strip()[:120]}"
    return {line.strip() for line in r.stdout.splitlines() if line.strip()}, "docker lists it"


def container_name_problems(resolve, existing):
    """[(setting, why)] for each of DB_NAME_SETTINGS that does not resolve (resolve(setting) gives its value or None: dt/paths.py, the
    environment and then the host env file) or, when `existing` is a set (docker answered), names a container docker does not list."""
    problems = []
    for setting in DB_NAME_SETTINGS:
        value = (resolve(setting) or "").strip()
        if not value:
            problems.append((setting, "does not resolve: set it in the host env file (RUNBOOK, Host settings)"))
        elif existing is not None and value not in existing:
            problems.append((setting, f"names {value}, which docker ps -a does not list on this host"))
    return problems


def check_container_names(report, resolve=None, listing=None):
    """Stage 0's check of DB_NAME_SETTINGS, through `report`; True when it passes."""
    existing, note = (listing or docker_container_names)()
    problems = container_name_problems(resolve or _retired.host_setting, existing)
    detail = "; ".join(f"{s} {why}" for s, why in problems) if problems else note
    return report("the host names the warehouse container (" + ", ".join(DB_NAME_SETTINGS) + ")", not problems, detail)


# Stage 0c (--handover): what a person taking the project over needs beyond a healthy pipeline. The repository's own materials travel with any
# copy of it; the memory, .env, raw data and database live outside it and do not follow a moved folder or a new worktree. A FAIL there means the
# project cannot be taken over yet; a WARN is something to know first and does not fail the run.
HANDOVER_DOCS = ["CLAUDE.md", "README.md", "docs/ARCHITECTURE.md", "docs/DATA_CONTRACT.md", "docs/PRODUCTIONIZATION_PLAN.md", "db/BOOTSTRAP.md",
                 "RUNBOOK.md", "PORTABILITY.md", "docs/BACKLOG.md", "docs/REJECTED.md", "docs/knowledge/README.md"]


def main_checkout():
    """The main checkout when this is a worktree under .claude/worktrees, else None. .env and data/ are gitignored, so a worktree has neither
    of its own (git's design, not a loss); the main checkout's copy stands in, and the check names where it found it."""
    if not (".claude" in ROOT.parts and "worktrees" in ROOT.parts):
        return None
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    return pathlib.Path(common).parent if common.endswith(".git") else None


def handover(report, warn, container):
    head("0c. Handover: materials, memory, data, branches")
    roots = [(ROOT, "this checkout"), (main_checkout(), "the main checkout")]
    missing = [d for d in HANDOVER_DOCS if not (ROOT / d).exists()]
    report("the handover documents are present", not missing,
           f"{len(HANDOVER_DOCS) - len(missing)}/{len(HANDOVER_DOCS)}" + (f", missing {missing}" if missing else ""))
    skills = ROOT / ".claude" / "skills"
    n = len(list(skills.glob("*"))) if skills.exists() else 0
    warn("the skills are in the repository", n >= 5, f"{n} found" + ("" if n >= 5 else "; copy them from the previous checkout's .claude/skills"))
    warn(".gitattributes pins the line endings", (ROOT / ".gitattributes").exists())
    key = re.sub(r"[:\\/_]", "-", str(ROOT))
    memory = pathlib.Path.home() / ".claude" / "projects" / key / "memory"
    n = len(list(memory.glob("*.md"))) if memory.exists() else 0
    warn("this path has its memory", n >= 10, f"{n} files under {key}" + ("" if n >= 10 else
         "; a worktree has a memory key of its own and starts empty, so what a successor needs belongs in the repository's documents"))
    env = next((where for root, where in roots if root and (root / ".env").exists()), None)
    report(".env is present", bool(env), f"in {env}" if env else "copy .env.example and fill it in (never the development password in production)")
    gb, files, where = 0.0, 0, "neither checkout"
    for root, name in roots:
        if root and (root / "data").exists():
            found = [f for f in (root / "data").rglob("*") if f.is_file()]
            size = sum(f.stat().st_size for f in found) / 1024**3
            if size > gb:
                gb, files, where = size, len(found), name
    report("the raw data is present", gb > 4, f"{files:,} files, {gb:.1f} GB in {where} (about 3,700 files and 6.1 GB expected)"
           + ("" if gb > 4 else "; git carries about 1% of it, so bring the rest as db/BOOTSTRAP.md says"))
    r = psql(container, "SELECT pg_size_pretty(pg_database_size(current_database()))") if container else None
    held = bool(r) and r.returncode == 0 and "GB" in r.stdout
    report("the database holds data", held, (r.stdout.strip() if r and r.returncode == 0 else "it did not answer")
           + ("" if held else "; restore the roles, then the dump with pg_restore (db/BOOTSTRAP.md, section 4)"))
    status = git("status", "--porcelain").stdout.strip()
    warn("the working tree is clean", not status, f"{len(status.splitlines())} uncommitted changes; commit them, or know why they stay" if status else "")
    current = git("branch", "--show-current").stdout.strip()
    ahead = []
    for b in git("branch", "--format=%(refname:short)").stdout.split():
        n = git("rev-list", "--count", f"{current}..{b}").stdout.strip()
        if b != current and n.isdigit() and int(n):
            ahead.append(f"{b} (+{n})")
    warn("no branch holds unmerged work", not ahead, f"on {current}" + (f"; unmerged: {', '.join(ahead)}" if ahead else ""))
    trees = git("worktree", "list").stdout.strip().splitlines()
    warn("the worktrees are few enough to keep track of", len(trees) <= 3,
         f"{len(trees)}: " + " / ".join(pathlib.Path(t.split()[0]).name for t in trees if t.split()))


# Stage 1c: the whole unit suite, run by pytest itself (no contract wraps it). It runs with and without --no-contracts, so pgdt_verify's verify task runs it once.
UNIT_TESTS = ("-m", "pytest", "tests", "-q", "-n", "auto", "-p", "no:cacheprovider")


def unit_tests(report, runner=None):
    """Stage 1c's one line: the unit suite passes. run() drops the state-cache variables, so no test reads or writes the gate's record."""
    r = (runner or run)([str(PY), *UNIT_TESTS])
    tail = (r.stdout + r.stderr).strip().splitlines()
    return report("unit tests", r.returncode == 0, tail[-1][:200] if tail else f"pytest exited {r.returncode} with no output")


# Stage 3's engine run, as a child's program text: it starts at the left margin, since python -c reads it as a module.
SMOKE = r"""
import sys, collections
sys.path.insert(0, ".")
from dt.engine.estimate.v6_5 import compute_region
compute_region("TEPCO")                       # the calibration area: the other areas build on it
o = compute_region("OKINAWA")                 # checked on the smallest area
c = collections.Counter(o["src"])
print(f'{len(o["stations"])}|{o["net"].mean(axis=1).sum():.0f}|{c["z1"]}|{c["z1s"]}|{c["z2"]}')
"""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    # ★No silent substitute (raised at the handover of 2026-07-31): this used to fall back to
    #   sys.executable without a word. In a worktree (.venv is the first line of .gitignore, so
    #   it is not copied) one root cause then showed as three separate failures, "environment",
    #   "contracts" and "engine", and the diagnosis took three times as long. Name the cause here and stop.
    if not PY.exists():
        print("★this project has no .venv.", file=sys.stderr)
        print(f"   looked in: {ROOT / '.venv'}", file=sys.stderr)
        print("   .venv is not under version control (the first line of .gitignore), so a git worktree normally lacks one.", file=sys.stderr)
        print("   rebuild:", file=sys.stderr)
        for line in VENV_REBUILD:
            print(f"     {line}", file=sys.stderr)
        print(f"   ({VENV_REBUILD_WINDOWS_NOTE})", file=sys.stderr)
        print("   (with the system Python instead, a missing dependency shows as separate failures in each stage and misleads the diagnosis)", file=sys.stderr)
        sys.exit(2)

    # A verify run that includes the contracts removes the state-contract cache before it does anything else, so a run that dies early (a failed sync, 2026-11-04) still invalidates
    # every cached pass. It never writes the record: only the merge gate's own full pass does, so a nightly run that did not happen cannot stand in for one that did.
    if "--no-contracts" not in sys.argv:
        import state_cache
        state_cache.invalidate(state_cache.cache_path())
    results = []
    def report(stage, ok, detail=""):
        results.append((stage, ok, detail))
        print(f"  {'PASS' if ok else '★FAIL'}  {stage}" + (f"  — {detail}" if detail else ""), flush=True)
        return ok
    warns = []
    def warn(stage, ok, detail=""):
        """A check whose failure does not fail the run (stage 0c): something to know before taking the project over."""
        if not ok:
            warns.append(stage)
        print(f"  {'PASS' if ok else 'WARN'}  {stage}" + (f"  — {detail}" if detail else ""), flush=True)

    # ── 0. Environment ──
    head("0. Environment")
    container = _dbc.container() if os.environ.get("DT_DB_CONTAINER") else None   # by the name it carries today (dt/db/retired_names.py)
    report("DT_DB_CONTAINER is set", bool(container),
           container or f"not set; e.g. DT_DB_CONTAINER={_retired.live('pgdt-db')}")
    check_container_names(report)
    r = run([str(PY), "-c", "import sys,numpy,pandas,scipy;print(sys.version.split()[0])"])
    report("the Python environment (.venv) works", r.returncode == 0, r.stdout.strip() or r.stderr.strip()[:80])
    absent = private_absent()
    report("the private data root is in this checkout", not absent,
           f"{len(absent)} pinned file(s) absent, {absent[0]} among them; restore it: {RESTORE_PRIVATE}" if absent
           else "every pinned file present (contract C16b compares their hashes)")
    if container:
        r = psql(container, "SELECT count(*) FROM information_schema.tables WHERE table_schema='lab_data'")
        report("the database answers", r.returncode == 0, f"lab_data {r.stdout.strip()} tables" if r.returncode == 0 else r.stderr.strip()[:80])

    # ── 0b. The host: backups and exposure ──
    # Two host facts that failed silently in September 2026. The nightly backup missed
    # two nights after a Windows Update restart, and nothing said so (IWA-88). Docker
    # Desktop's firewall rule had opened both databases to any address, and it re-creates
    # itself after an update (IWA-89, IWA-90). Both checks are read-only.
    head("0b. The host: backups and exposure")
    na = []
    for script, what in (("governance/check_backup_fresh.py", "the newest backup is fresh, whole and encrypted"),
                         ("governance/check_exposure.py", "no service port is open to any address")):
        r = run([str(PY), script])
        tail = (r.stdout + r.stderr).strip().splitlines()
        # ★Exit 2 alone is not enough (review of Zetrach-Solution/power-grid-dt-history#111): Python itself exits 2 when it cannot
        #   open the script it was given (renamed, deleted, a wrong path). Counted silently as
        #   N/A, the backup or exposure check would vanish on Windows unnoticed and the run
        #   would end healthy (exit 0): the very accident both checks exist to prevent
        #   (IWA-88, IWA-89). The judgement is is_na(), which is unit-tested on its own.
        if is_na(r.returncode, tail):
            # Not applicable, explicitly (decision 0009): a different, non-failing outcome from a
            # real FAIL, so it must not appear as one in the summary below, or count in either
            # side of its tally.
            na.append(what)
            print(f"  N/A   {what}" + (f"  — {tail[-1][:200]}" if tail else ""), flush=True)
        else:
            report(what, r.returncode == 0, tail[-1][:200] if tail else "no output")
            for line in r.stdout.splitlines():
                if line.strip().startswith("FAIL"): print(f"        {line.strip()[:220]}")

    if "--handover" in sys.argv:
        handover(report, warn, container)

    # ── 1. Contracts ──
    head("1. Contracts (the invariants)")
    # --no-contracts: the merge gate runs the contracts itself just before this and then calls verify.py on the same tree, so the contracts ran twice for
    # every merge; the flag says they were already run. By hand verify.py still runs them.
    if "--no-contracts" in sys.argv:
        report("contracts: not run here (--no-contracts)", True, "the caller ran them on this same tree")
    else:
        r = run([str(PY), "governance/check_contracts.py"])
        m = re.search(r"passed\s*(\d+)\s*/\s*failed\s*(\d+)", r.stdout)
        if m:
            ok_n, ng_n = int(m.group(1)), int(m.group(2))
            report("every contract passes", ng_n == 0, f"passed {ok_n} / failed {ng_n}")
            if ng_n:
                for line in r.stdout.splitlines():
                    if "FAIL" in line: print(f"        {line.strip()}")
        else:
            # Never an empty tail: say how the child ended. A negative code, or one far above 255, is a process that was ended from outside; 0 with no result line
            # is a child that stopped looking (see _pyrun in check_contracts.py).
            _tail = (r.stdout + r.stderr).strip()[-200:]
            report("the contracts run to the end", False, f"the contracts child ended with exit code {r.returncode} and no result line; "
                                               + (f"its last output: {_tail}" if _tail else "it printed nothing at all (killed before it wrote?)"))

    # ── 1c. Unit tests ──
    head("1c. Unit tests (pytest)")
    unit_tests(report)

    # ── 1b. Agent role permissions ──
    # check_role_grants.py was run only by hand. On 2026-09-11 migrate_019 widened
    # estimation's writes and the checker went red with nobody noticing (IWA-75). It
    # runs here and in CI now. It needs the superuser, to SET ROLE; a session logged in
    # as an agent role (DT_DSN) cannot be that, so there its agent side (--agent) runs the
    # same shared list (governance/role_probes.py) instead. Neither writes anything.
    head("1b. Agent role permissions (governance/role_probes.py)")
    if os.environ.get("DT_DSN"):
        r = run([str(PY), "governance/check_role_grants.py", "--agent"])
        what = "this session's role does what the role list says"
    elif container:
        r = run([str(PY), "governance/check_role_grants.py", "--container", container])
        what = "both agent roles do what the role list says"
    else:
        r = None
    if r is None:
        report("agent role permissions checked", False, "neither DT_DB_CONTAINER nor DT_DSN is set")
    else:
        tail = (r.stdout + r.stderr).strip().splitlines()
        report(what, r.returncode == 0, tail[-1][:200] if tail else "no output")
        for line in r.stdout.splitlines():
            if line.strip().startswith("FAIL"): print(f"        {line.strip()}")

    # ── 2. One source for the published figures ──
    head("2. The published figures (key_numbers.json) equal the database")
    r = run([str(PY), "dt/publish/gen_key_numbers.py", "--check"])
    report("key_numbers.json = DB", r.returncode == 0 and "PASS" in r.stdout,
           r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr.strip()[:120])
    K = json.loads((ROOT / "docs" / "key_numbers.json").read_text(encoding="utf-8"))
    print(f"        headline {K['stations']['headline']} stations / {K['regions']} areas / {K['hours_fy2024']} hours")
    r = run([str(PY), "dt/publish/claims_check.py", "--check"])                  # no database: the account is a view of key_numbers.json
    report("validation account = its template rendered from key_numbers.json", r.returncode == 0,
           (r.stdout.strip().splitlines() or r.stderr.strip().splitlines() or ["no output"])[-1][:200])

    # ── 3. The estimation engine ──
    head("3. The estimation engine really runs")
    t0 = time.time()
    r = run([str(PY), "-c", SMOKE])
    if r.returncode == 0 and "|" in r.stdout:
        n, mw, z1, z1s, z2 = r.stdout.strip().splitlines()[-1].split("|")
        n, mw = int(n), float(mw)
        ok = (100 <= n <= 130) and (600 <= mw <= 1100)
        report("Okinawa can be estimated", ok, f"{n} stations / {mw:.0f} MW / z1 {z1}, z1s {z1s}, z2 {z2}  ({time.time()-t0:.0f} s)")
        print("        expected: about 113 stations and 840 MW. The split by tier can move by a few stations between runs (known, accepted)")
    else:
        report("Okinawa can be estimated", False, (r.stdout + r.stderr).strip()[-300:]
               + (f"; the private data root is not here: {RESTORE_PRIVATE}" if private_absent() else ""))

    # ── Summary ──
    ng = [s for s, ok, _ in results if not ok]
    print("\n" + "=" * 60)
    print(f"passed {len(results)-len(ng)} / {len(results)}"
         + (f" (not applicable on this host, neither counted: {', '.join(na)})" if na else ""))
    if warns:
        print(f"To know before taking over (WARN, not counted): {'; '.join(warns)}")
    if ng:
        print("★failed:")
        for s in ng: print(f"  - {s}")
        print("\nWhere to start fixing: README.md and docs/ARCHITECTURE.md.")
        sys.exit(1)
    print("★this project is healthy: development may continue.")


if __name__ == "__main__":
    main()
