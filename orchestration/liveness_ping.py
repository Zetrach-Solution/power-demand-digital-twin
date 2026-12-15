"""Tell the outside dead-man switch (Healthchecks.io, free tier) that a job is alive.

    python orchestration/liveness_ping.py verify    # the nightly verify finished
    python orchestration/liveness_ping.py check-results   # the freshness producer ran and its rows are in the landing folder (the DAG pgdt_check_results)
    python orchestration/liveness_ping.py retention start      # a job began; `fail` says it ended badly (Healthchecks' /start and /fail)

Each check has its own ping URL, kept in a local secret file `$PGDT_STATE_DIR/secrets/healthchecks_<name>.url` (one line). The URL is a credential: anyone who has it can
mark the check alive. It is never in the repository, never printed, never put in a log line; this program prints only `ping <name>: ok`, `failed` or `no url file`.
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
`db/archive_warehouse.py offsite --healthcheck <name>`. The WSL timers of the transition backups (conf/deploy/host_tasks.yaml wsl_timers) back up
the stores the members' site serves today and ping the checks of WSL_UNTIL_EXIT, which the account holds by hand outside
infra/terraform/healthchecks local.checks. A name not in NAMES is answered `failed` without a call.
"""
import importlib.util
import os
import pathlib
import sys
import urllib.request

NAMES = ("verify", "pub-backup-prd",
         "keycloak-backup-prd", "retention",
         "members-site", "docker-engine", "members-api", "pub-database", "watchdog-databases", "watchdog-exposure",
         "check-results", "offsite-backup-prd",
         "warehouse-backup-svc", "airflow-db-backup-svc", "offsite-backup-svc",
         "warehouse-pitr-check-svc", "restore-drill-svc", "check-results-prd")
# The checks of the WSL timers of the transition backups (conf/deploy/host_tasks.yaml wsl_timers), which back up the Windows host's pgdt_pub and `lan`
# Keycloak, the stores the members' site serves today, and copy them off-site: a failed or missed run of theirs must alarm. Retire
# condition: after the #468 cut-over plus its rollback window; the same pull request deletes this tuple and wsl_timers, and the Lead
# deletes the three checks (RUNBOOK, "The outside dead-man switch (Healthchecks.io)", The free plan's limit).
WSL_UNTIL_EXIT = ("pub-backup-wsl", "keycloak-backup-wsl", "offsite-backup-wsl")
NAMES += WSL_UNTIL_EXIT
SIGNALS = ("start", "fail")
ACCOUNT_SETTING = "PGDT_HEALTHCHECKS_DIR"     # the host setting naming the URL folder of an account with no state folder
BODY_MAX = 200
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


def main(argv=None, account=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    name = argv[0] if argv else ""
    signal = argv[1] if len(argv) > 1 else ""
    acc = None if state_dir() is not None else (account if account is not None else account_dir())
    result = ping(name, signal=signal, account=acc)
    # The account's URL files are a hand copy (RUNBOOK, "The record upgrade, as `pgdt-svc`"): one that is not there yet never fails the job.
    tolerated = result == "no url file" and acc is not None
    print(f"ping {name or '?'}: {result}"
          + (f" (warning: no {name}.url in the folder {ACCOUNT_SETTING} names; nothing sent, exit 0)" if tolerated else ""))
    return 0 if result == "ok" or tolerated else 1


if __name__ == "__main__":
    sys.exit(main())
