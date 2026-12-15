#!/usr/bin/env python3
"""Watch the databases from outside anyone's session, and tell Healthchecks what each check found.

In three days of September 2026 the databases went down twice, and both times
nobody knew until someone happened to use them (IWA-96):
  - 9/10: a Windows Update restart signed in the wrong account, and everything that
    runs inside zhong's session stayed down for about 32 hours (IWA-88);
  - 9/11: Docker Desktop's engine stopped at 20:36 JST, three seconds before a
    desktop app update reinstalled a service, and stayed down for about 13 hours.
A check that lives inside the same session dies with the thing it watches, so this
one runs from a scheduled task that runs whether or not anyone is logged on
(PGDT_DatabaseWatchdog, declared in conf/deploy/host_tasks.yaml).

Each run checks, every call with a time limit:
  - databases  the warehouse (pgdt-db) accepts connections (`pg_isready`,
               which needs no credentials); a stopped Docker engine fails here too;
  - exposure   no service port is open to any address (check_exposure).
The engine and the warehouse backup are not checked here: each has one Healthchecks
check of its own, `docker-engine` (orchestration/availability_ping.py, every 5
minutes) and `warehouse-backup-svc` (pinged by the backup unit of the ESI account pgdt-svc).

Each check has its own Healthchecks check, `watchdog-<check>` in the table of
infra/terraform/healthchecks, and every run pings both through
orchestration/liveness_ping.py: a success ping when the check finds nothing, a
`/fail` ping when it finds something, with the reason as the ping's body.
Healthchecks alerts at once on a `/fail`, again when the check recovers, and when
no ping arrives within the check's period plus grace, which is what a watchdog
that has itself stopped looks like. Where an alert goes is set on Healthchecks.

A reason is the watchdog's own words: each problem sentence up to its first ": ".
What follows that, a command's output or an error message, stays in the local log
and never leaves the host; so does every URL.

Every run appends one line to watchdog.log in its state directory, the host setting
DT_WATCHDOG_DIR (dt/paths.py); unset, a run stops before it checks anything, saying
so. The task runs it through pythonw.exe, which has no console: what it prints is
seen only when a person runs it, and no program it starts opens a window. A run exits 1 when a check failed or a ping did not go out (`no url file` until
the Lead has written the ping URL files from Terraform's output).

It never restarts anything. Recovery is governance/safe_start_docker.ps1, run by a
person, and never "Reset to factory defaults".

    python governance/watchdog.py            one run
    python governance/watchdog.py --dry-run  one run; print what would be sent,
                                             send and write nothing
"""
import argparse
import datetime as dt
import os
import pathlib
import shutil
import subprocess
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "orchestration"))
import check_exposure  # noqa: E402
import liveness_ping  # noqa: E402

from dt import paths  # noqa: E402

STATE_SETTING = "DT_WATCHDOG_DIR"            # the host setting that names the state directory
PG_ISREADY = r"C:\Program Files\PostgreSQL\16\bin\pg_isready.exe"   # where the Windows installer puts it, for a host whose PATH lacks it
DATABASES = {"pgdt-db": 5432}   # by role: pg_isready asks the port, never a container name
LOG_LIMIT = 5_000_000
PING_PREFIX = "watchdog-"                    # the check `databases` pings the Healthchecks check `watchdog-databases`, and so on
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # the task runs pythonw; a console program must open no window (0 off Windows)


def _tool(name, windows_path):
    """`name` as PATH finds it; otherwise its install path on Windows and its bare name elsewhere, where a Windows path means nothing
    (a missing program then fails as `could not run <name>`, not under a Windows path read as one long file name)."""
    return shutil.which(name) or (windows_path if os.name == "nt" else name)


def _call(cmd, run, timeout):
    """(exit code, standard output, reason, detail). A timeout or a missing program is a failed call with no exit code, not an exception.
    The reason is in the watchdog's own words; the detail is what the program or the error said, for the local log only."""
    prog = pathlib.Path(cmd[0]).name
    try:
        p = run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return None, "", f"no answer within {timeout} s", ""
    except OSError as e:
        return None, "", f"could not run {prog} ({type(e).__name__})", str(e)
    out = (p.stdout or b"").decode("utf-8", "replace")
    text = out + " " + (p.stderr or b"").decode("utf-8", "replace")
    return p.returncode, out.strip(), f"{prog} exit {p.returncode}", " ".join(text.split())[:240]   # the start says what failed; keep it


def _problem(sentence, detail):
    """A problem sentence in the watchdog's own words, then ': ' and the detail when there is one (reason() cuts it off)."""
    return f"{sentence}: {detail}" if detail else sentence


def check_databases(run=subprocess.run):
    problems = []
    for name, port in DATABASES.items():
        code, _, why, detail = _call([_tool("pg_isready", PG_ISREADY), "-h", "localhost", "-p", str(port), "-t", "10"], run, 30)
        if code != 0:
            problems.append(_problem(f"{name} (port {port}) is not accepting connections ({why})", detail))
    return problems


def check_exposed(read_state=None):
    try:
        state = (read_state or check_exposure.read_state)()
    except Exception as e:                      # noqa: BLE001 - a failed read is a failure
        return [_problem(f"the firewall could not be read ({type(e).__name__})", str(e))]
    if not state.get("rules"):
        # A Windows host always has some such rules; reading none means the read failed.
        return ["read no firewall rules at all, so the read failed"]
    return check_exposure.exposed(state)


CHECKS = {"databases": check_databases, "exposure": check_exposed}


def run_checks(checks=CHECKS):
    """{check: [problems]} for every check; an empty list for one that found nothing."""
    found = {}
    for name, fn in checks.items():
        try:
            found[name] = list(fn())
        except Exception as e:                  # noqa: BLE001 - a check that crashed has not passed
            found[name] = [_problem(f"the check itself failed ({type(e).__name__})", str(e))]
    return found


def reason(problems):
    """The ping body of a failing check: each problem up to its first ': ', joined. Empty for a check that found nothing."""
    return "; ".join(p.split(": ", 1)[0] for p in problems)


def send(found, state=None, ping=liveness_ping.ping):
    """{check: ping result}: a success ping for a check that found nothing, a /fail ping that carries the reason otherwise."""
    return {name: ping(PING_PREFIX + name, state, signal="fail" if problems else "", body=reason(problems))
            for name, problems in found.items()}


def run_once(state_dir, dry_run=False, checks=CHECKS, now=None, ping=liveness_ping.ping, ping_state=None):
    """One watch: check, ping, log. Exit status 1 when a check failed or a ping did not go out.
    `ping_state` is the folder liveness_ping reads the ping URLs under; None is its own default, $PGDT_STATE_DIR."""
    now = now or dt.datetime.now()
    found = run_checks(checks)
    failing = {k: v for k, v in found.items() if v}
    summary = ("FAIL " + "; ".join(f"{k}: {' / '.join(v)}" for k, v in sorted(failing.items()))
               if failing else "ok")
    if dry_run:
        for name, problems in found.items():
            print(f"would ping {PING_PREFIX}{name}: " + (f"fail ({reason(problems)})" if problems else "success"))
        print(summary)
        return 1 if failing else 0

    sent = send(found, ping_state, ping)
    note = "pings: " + ", ".join(f"{k} {v}" for k, v in sent.items())
    print(f"{summary} | {note}")
    d = pathlib.Path(state_dir)
    d.mkdir(parents=True, exist_ok=True)
    log = d / "watchdog.log"
    if log.exists() and log.stat().st_size > LOG_LIMIT:
        log.replace(d / "watchdog.log.1")
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{now:%Y-%m-%dT%H:%M:%S} {summary} | {note}\n")
    return 1 if failing or any(v != "ok" for v in sent.values()) else 0


def main():
    for stream in (sys.stdout, sys.stderr):     # None under pythonw: then the log line and the pings carry the result
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="One watch of the databases and the firewall, sent to Healthchecks.")
    ap.add_argument("--dry-run", action="store_true", help="print what would be sent; send and write nothing")
    args = ap.parse_args()
    try:
        state_dir = paths.setting(STATE_SETTING)
    except paths.Unset as e:
        print(f"watchdog: {e}", file=sys.stderr)
        return 1
    return run_once(state_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
