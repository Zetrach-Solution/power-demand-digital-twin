"""Tell the outside dead-man switch (Healthchecks.io, free tier) that a job is alive.

    python orchestration/liveness_ping.py t0        # the host is alive (the WSL systemd timer pgdt-liveness-ping-wsl)
    python orchestration/liveness_ping.py verify    # the nightly verify finished
    python orchestration/liveness_ping.py check-results   # the freshness producer ran and its rows are in the landing folder (the DAG pgdt_check_results)
    python orchestration/liveness_ping.py seal-backups start   # a job began; `fail` says it ended badly (Healthchecks' /start and /fail)

Each check has its own ping URL, kept in a local secret file `$PGDT_STATE_DIR/secrets/healthchecks_<name>.url` (one line). The URL is a credential: anyone who has it can
mark the check alive. It is never in the repository, never printed, never put in a log line; this program prints only `ping <name>: ok`, `failed` or `no url file`
(and, for `t0`, the disks' line below).
An account with no state folder (the ESI account pgdt-svc: PGDT_STATE_DIR unset) keeps its URLs in the folder the host setting PGDT_HEALTHCHECKS_DIR
names (~/.config/pgdt/healthchecks there), one `<name>.url` per check, mode 0600: the Lead copies them in from the state folder, where
they are written from Terraform's output (RUNBOOK, "The record upgrade, as `pgdt-svc`").
The exit code is 0 when the ping went out and 1 when it did not (`failed` or `no url file`), so a task's result means what it says; the one exception
is a URL file missing from that account folder, which prints `no url file` with a warning and exits 0, since the copy is a hand step that must never
fail a backup. A job that must not be broken by a missing ping runs this as its last, separate step. The ESI account's backup, pgBackRest check
and drill units ping their checks themselves: `start` before the run (ExecStartPre), then success or `fail` by
$SERVICE_RESULT (ExecStopPost), each its own check: `warehouse-pitr-check-svc` for the hourly pgBackRest check, whose freshness judge also
catches a failed or missing full, diff or incr backup (they ping nothing themselves), and `restore-drill-svc` for the restore drill. The production
account pgdt-prd's units ping `keycloak-backup-prd`, `pub-backup-prd`, `offsite-backup-prd` and `check-results-prd` the same way, from its own
PGDT_HEALTHCHECKS_DIR.
The silence is the alarm: Healthchecks raises it when no ping arrives within the check's period plus its grace time (see RUNBOOK, "The outside dead-man switch").
A caller may send a short body with the ping (`ping(..., body=...)`, a POST): Healthchecks keeps it with the event, so a `fail` can say why. The body is the caller's
own words (a status code, an exit code); it never carries a URL or a command's output.
The checks `members-site`, `members-api`, `docker-engine` and `pub-database` are pinged by `orchestration/availability_ping.py`, which probes the service
first, and the two `watchdog-*` checks by `governance/watchdog.py`, which runs its checks first. `db/archive_warehouse.py --healthcheck <name>` calls
`ping` itself: start, then success or fail by its exit code, and so do `db/archive_keycloak.py --healthcheck <name>` and
`db/archive_warehouse.py offsite --healthcheck <name>`. The live WSL timers of the publication backup, the Keycloak backup and the off-site
copy keep pinging their checks while they back up the serving site (WSL_UNTIL_EXIT, until #468 or #744): those checks stay on the account by hand, outside
infra/terraform/healthchecks local.checks, so a failed backup still alarms. The frozen copy's WSL warehouse backup still passes `--healthcheck` with a
check of RETIRED (warehouse-backup-wsl): it is not in NAMES, so `ping` answers `failed` without a call, the job logs that line and its exit
code is its own.

The host check `t0` also judges the disks (`disk_report`): the filesystem under each folder the runtime writes on the host that sends it, each
filesystem once (by its device), named by its mount point. The folders are this checkout, the state folder ($PGDT_STATE_DIR) and each host
setting of DISK_SETTINGS that is set (dt/paths.py, conf/deploy/host.env.template); no path is written here. The sender is the WSL timer, so today
that is the Linux root (the WSL clone and its .venv), the C drive (the state folder) and the D drive (the WSL backups), each as WSL mounts it; on
the Linux host the same settings name its own disks. A filesystem at DISK_FAIL_PERCENT or more of its room in use makes the ping a `/fail` whose
body names it (`<mount point> 93% used (fail at 90%)`), so Healthchecks alerts at once and again on the recovery. One at DISK_WARN_PERCENT or
more, or one whose size cannot be read, rides on the success ping's body (`<mount point> 84% used (warn at 80%)`): Healthchecks keeps the body in
the check's event log and alerts no one, because it has no warning state, and a warning must not turn the host check down for days (while t0 is
down, the host going silent raises no fresh alarm on it; the availability and watchdog checks still raise theirs). A setting that is unset is
skipped; a folder that is not there is skipped and named in the printed line only. `t0` prints a second line, `disks: ok|warn|fail ...`, and
exits 1 on a disk failure even when the ping went out. A signal given on the command line (`t0 start`) skips the disk check.
"""
import importlib.util
import os
import pathlib
import shutil
import sys
import urllib.request

NAMES = ("t0", "verify", "pub-backup-prd", "seal-backups",
         "keycloak-backup-prd", "retention",
         "members-site", "docker-engine", "members-api", "pub-database", "watchdog-databases", "watchdog-exposure",
         "check-results", "offsite-backup-prd",
         "warehouse-backup-svc", "airflow-db-backup-svc", "offsite-backup-svc",
         "warehouse-pitr-check-svc", "restore-drill-svc", "check-results-prd")
# Checks of live WSL timers that back up the serving site (wsl_timers), outside infra/terraform/healthchecks local.checks: the free plan's
# 20 slots are CHECKS', so these stay on the account by hand and are still pinged, and the -prd checks waiting for their slots are answered
# 403 by the sync. When #468 makes pgdt-prd the serving site, or at #744 (decision 0070), whichever comes first, the Lead deletes these and
# their names move to RETIRED (RUNBOOK, "The outside dead-man switch (Healthchecks.io)", The free plan's limit, step 2).
WSL_UNTIL_EXIT = ("pub-backup-wsl", "keycloak-backup-wsl", "offsite-backup-wsl")
NAMES += WSL_UNTIL_EXIT
# Checks retired from infra/terraform/healthchecks local.checks whose keys a frozen WSL unit still passes: never in NAMES, so
# `ping` answers `failed` without a call and the job keeps its own exit code.
RETIRED = ("warehouse-backup-wsl",)
SIGNALS = ("start", "fail")
ACCOUNT_SETTING = "PGDT_HEALTHCHECKS_DIR"     # the host setting naming the URL folder of an account with no state folder
BODY_MAX = 200
HOST = "t0"                                  # the check whose ping also judges the disks

# Capacity thresholds, in percent of a filesystem's room in use. Room is used plus available, as df's Use% counts it, so the blocks ext4 keeps
# for root do not hide the last 5 %. 80 and 90 are the common pair of capacity alerts (Zabbix's Linux and Windows templates default
# {$VFS.FS.PUSED.MAX.WARN} to 80 and {$VFS.FS.PUSED.MAX.CRIT} to 90): 80 leaves days to clean up through retention; past 90 one night's
# build cache or dump can fill the rest. C: reached 97 % on 2026-11-30 and nothing said so.
DISK_WARN_PERCENT = 80
DISK_FAIL_PERCENT = 90
# The host settings that name folders the runtime writes (conf/deploy/host.env.template); beside them, this checkout and $PGDT_STATE_DIR.
DISK_SETTINGS = ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR", "DT_WATCHDOG_DIR", "PGDT_RELEASE_DIR", "PGDT_REHEARSAL_DIR",
                 "PGDT_DAG_STATE_DIR")
REPO = pathlib.Path(__file__).resolve().parents[1]


def state_dir():
    d = os.environ.get("PGDT_STATE_DIR")
    return pathlib.Path(d) if d else None


def account_dir(setting=None):
    """The folder of an account with no state folder (ACCOUNT_SETTING, the ESI account pgdt-svc), or None when it is unset or the host
    settings cannot be read."""
    try:
        value = (setting or _host_setting)(ACCOUNT_SETTING)
    except Exception:  # noqa: BLE001  (an unreadable host env file must not stop the backup; the ping reports no url file)
        return None
    return pathlib.Path(value) if value else None


def url_file(name, state=None, account=None):
    """The ping URL file of check `name`: healthchecks_<name>.url in the state folder's secrets (`state`, else $PGDT_STATE_DIR), or, with
    no state folder, <name>.url in the account's folder (`account`, else the host setting ACCOUNT_SETTING); None when neither is set."""
    st = state if state is not None else state_dir()
    if st is not None:
        return pathlib.Path(st) / "secrets" / f"healthchecks_{name}.url"
    acc = account if account is not None else account_dir()
    return None if acc is None else pathlib.Path(acc) / f"{name}.url"


def ping(name, state=None, opener=urllib.request.urlopen, signal="", body="", account=None):
    """'ok', 'failed' or 'no url file'. Never raises. A body (at most BODY_MAX characters) makes the ping a POST that carries it."""
    if name not in NAMES or signal not in ("", *SIGNALS):
        return "failed"
    p = url_file(name, state, account)
    try:
        url = p.read_text(encoding="utf-8").strip() if p is not None and p.is_file() else ""
    except OSError:
        url = ""
    if not url.startswith("https://"):
        return "no url file"
    if signal:
        url = url.rstrip("/") + "/" + signal
    try:
        data = body[:BODY_MAX].encode("utf-8") if body else None
        req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers={"User-Agent": "pgdt-liveness"})
        with opener(req, timeout=10) as r:
            return "ok" if 200 <= r.status < 300 else "failed"
    except Exception:  # noqa: BLE001  (the network, the DNS, the service: none of it may break the job)
        return "failed"


def _host_setting(name):
    """The value of host setting `name`, or None when it is unset: dt/paths.py of this checkout, loaded by its file (this module imports no package)."""
    spec = importlib.util.spec_from_file_location("pgdt_host_paths", REPO / "dt" / "paths.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.setting(name, required=False)


def written_folders(setting=_host_setting, environ=None):
    """[(where, folder)]: this checkout, the state folder and each of DISK_SETTINGS that is set, in that order."""
    environ = os.environ if environ is None else environ
    out = [("checkout", str(REPO))]
    if environ.get("PGDT_STATE_DIR"):
        out.append(("PGDT_STATE_DIR", environ["PGDT_STATE_DIR"]))
    return out + [(name, value) for name in DISK_SETTINGS if (value := setting(name))]


def mount_point(folder):
    """The mount point of the filesystem `folder` is on: the folder itself or the nearest parent that is one."""
    p = pathlib.Path(os.path.abspath(folder))
    while not os.path.ismount(p) and p.parent != p:
        p = p.parent
    return str(p)


def disk_report(folders=None, usage=shutil.disk_usage, stat=os.stat, mount=mount_point):
    """(level, findings, absent). level is 'ok', 'warn' or 'fail', the worst over the filesystems; findings name each filesystem (by its mount
    point) at or past a threshold, or whose size cannot be read, the failing ones first; absent lists the folders that are not there, by where
    they come from. Each filesystem is judged once, however many folders are on it. Never raises."""
    fails, warns, absent, seen = [], [], [], set()
    try:
        folders = written_folders() if folders is None else folders
    except Exception as e:  # noqa: BLE001  (an unreadable host env file must not stop the ping)
        return "warn", [f"host settings unreadable ({type(e).__name__}; warn)"], []
    for where, folder in folders:
        try:
            dev = stat(folder).st_dev
        except FileNotFoundError:
            absent.append(where)
            continue
        except OSError as e:
            warns.append(f"{where} unreadable ({type(e).__name__}; warn)")
            continue
        if dev in seen:
            continue
        seen.add(dev)
        label = mount(folder)
        try:
            u = usage(folder)
            room = u.used + u.free
        except OSError as e:
            warns.append(f"{label} unreadable ({type(e).__name__}; warn)")
            continue
        if room <= 0:
            warns.append(f"{label} reports no size (warn)")
            continue
        pct = 100 * u.used // room                       # rounded down, so the figure shown and the threshold agree
        if 100 * u.used >= DISK_FAIL_PERCENT * room:
            fails.append(f"{label} {pct}% used (fail at {DISK_FAIL_PERCENT}%)")
        elif 100 * u.used >= DISK_WARN_PERCENT * room:
            warns.append(f"{label} {pct}% used (warn at {DISK_WARN_PERCENT}%)")
    return ("fail" if fails else "warn" if warns else "ok"), fails + warns, absent


def main(argv=None, report=disk_report, account=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    name = argv[0] if argv else ""
    signal = argv[1] if len(argv) > 1 else ""
    disks = report() if name == HOST and not signal else None
    level, findings, absent = disks or ("ok", [], [])
    acc = None if state_dir() is not None else (account if account is not None else account_dir())
    result = ping(name, signal="fail" if level == "fail" else signal, body="; ".join(findings), account=acc)
    # The account's URL files are a hand copy (RUNBOOK, "The record upgrade, as `pgdt-svc`"): one that is not there yet never fails the job.
    tolerated = result == "no url file" and acc is not None
    print(f"ping {name or '?'}: {result}"
          + (f" (warning: no {name}.url in the folder {ACCOUNT_SETTING} names; nothing sent, exit 0)" if tolerated else ""))
    if disks:
        print(f"disks: {level}" + "".join(f"; {f}" for f in findings) + (f"; not there: {', '.join(absent)}" if absent else ""))
    return 0 if (result == "ok" or tolerated) and level != "fail" else 1


if __name__ == "__main__":
    sys.exit(main())
