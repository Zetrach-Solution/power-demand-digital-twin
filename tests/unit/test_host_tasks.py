"""The host's scheduled tasks as code: conf/deploy/host_tasks.yaml and governance/host_tasks.py (architecture review of 2026-11-26, D4).

The first tests hold the declared file as it is: its shape, its placeholders (host settings, never a path of this host), and that every check of
infra/terraform/healthchecks/main.tf is pinged by a declared task or timer or listed as pending. The rest feed `compare` sample XML in the
shape `schtasks /query /xml ONE` and `Export-ScheduledTask` print (copied from the exports of 2026-11-24, with every path and the account
identifier replaced by a placeholder) and plant one difference at a time. Nothing registers, changes or runs a task: XML is read and text printed.
The last parts move a jobs checkout of a small repository made in a temporary folder, with real git and a stand-in for the venv step, and an
ops checkout: a small repository whose origin names pgdt-ops, run in a stand-in jobs venv.
"""
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import types

import healthchecks_tf
import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import host_tasks as ht  # noqa: E402

DECLARED = ROOT / "conf" / "deploy" / "host_tasks.yaml"
DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
USER_SID = re.compile(r"S-1-5-21-\d")
# A path of one host, as the gate reads it: the pattern of the pre-commit hook no-host-path (.pre-commit-config.yaml).
HOST_PATH = re.compile(next(h for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
                            for h in r["hooks"] if h["id"] == "no-host-path")["entry"])

# The placeholder values the samples use: each stands for a folder of the host, and none is a path.
VALUES = {"SystemRoot": "[SystemRoot]", "ProgramFiles": "[ProgramFiles]", "USERPROFILE": "[USERPROFILE]", "PGDT_STATE_DIR": "[PGDT_STATE_DIR]",
          "PGDT_JOBS_CHECKOUT": "[PGDT_JOBS_CHECKOUT]",
          "PGDT_OPS_CHECKOUT": "[PGDT_OPS_CHECKOUT]", "PGDT_DB_STACK_DIR": "[PGDT_DB_STACK_DIR]", "DT_BACKUP_DIR": "[DT_BACKUP_DIR]",
          "DT_KEYCLOAK_BACKUP_DIR": "[DT_KEYCLOAK_BACKUP_DIR]", "PGDT_LEGACY_TASK_PREFIX": "LegacyStack_"}


def value(name):
    return VALUES[name]


# ---- the declared file as it is


def test_the_declared_file_loads_and_every_task_is_in_scope():
    d = ht.load(DECLARED)
    assert len(d["tasks"]) >= 7
    assert not any(n.endswith("Orchestration") for n in d["tasks"])            # the WSL Airflow's logon task is retired (decision 0070)
    assert all(any(n.startswith(p) for p in d["scope"]) for n in d["tasks"])
    assert set(d["accounts"]) == {"operator"}
    for name, task in d["tasks"].items():
        assert task.get("purpose"), f"{name}: no purpose"
        ht.declared_record(task, value)                                # every placeholder resolves


def test_the_declared_file_holds_no_path_of_this_host_and_no_account_identifier():
    text = DECLARED.read_text(encoding="utf-8")
    assert not DRIVE.search(text), DRIVE.search(text)
    assert not USER_SID.search(text)
    assert not HOST_PATH.search(text)
    assert "\r" not in text and text.isascii()


def test_every_placeholder_is_a_host_setting_a_windows_variable_or_the_state_folder():
    used = ht.placeholders(ht.load(DECLARED))
    allowed = ht.host_setting_names() | ht.WINDOWS_VARIABLES | ht.ACCOUNT_VARIABLES
    assert used and used <= allowed, sorted(used - allowed)
    assert {"PGDT_JOBS_CHECKOUT", "PGDT_OPS_CHECKOUT", "PGDT_DB_STACK_DIR"} <= ht.host_setting_names()


def test_every_task_that_runs_this_repositorys_code_runs_it_from_the_jobs_checkout():
    d = ht.load(DECLARED)
    on_jobs = set()
    for name, task in d["tasks"].items():
        used = ht.placeholders({"tasks": {name: task}, "wsl_timers": {}})
        assert "PGDT_MAIN_CHECKOUT" not in used, f"{name} runs code from the main checkout, which moves with every merge"
        if ht.JOBS_SETTING in used:
            on_jobs.add(name)
    assert {"PGDT_LivenessPing", "PGDT_DatabaseWatchdog"} <= on_jobs
    text = DECLARED.read_text(encoding="utf-8")
    assert "${PGDT_MAIN_CHECKOUT}" not in text, "a task or a target comment still names the main checkout"


def test_the_smoke_import_covers_every_script_the_jobs_run():
    scripts = ht.job_scripts(ROOT)
    assert {"orchestration/availability_ping.py", "governance/watchdog.py"} <= set(scripts), scripts
    # No Windows task runs liveness_ping.py itself (t0 is the WSL timer's); the scripts above import it, so their import loads it. The backups
    # are WSL timers, which run the WSL clone, not the jobs checkout.
    assert "orchestration/liveness_ping.py" not in scripts and "db/archive_warehouse.py" not in scripts
    assert all("import liveness_ping" in (ROOT / s).read_text(encoding="utf-8")
               for s in ("orchestration/availability_ping.py", "governance/watchdog.py"))
    for s in scripts:
        source = (ROOT / s).read_text(encoding="utf-8")
        assert 'if __name__ == "__main__":' in source, f"{s}: importing it would run it"


def test_every_healthchecks_check_is_pinged_by_a_declared_task_or_timer_or_is_pending():
    d = ht.load(DECLARED)
    checks = ht.check_names()
    assert {"warehouse-backup-svc", "pub-backup-prd", "t0", "members-site"} <= checks and "warehouse-backup" not in checks
    assert not {"warehouse-backup-wsl", "pub-backup-wsl", "keycloak-backup-wsl", "offsite-backup-wsl"} & checks  # out of CHECKS: the free plan's limit
    pinged = ({k for t in d["tasks"].values() for k in t.get("healthchecks", [])} | {k for t in d["wsl_timers"].values() for k in t["healthchecks"]}
              | {k for s in ht.HOST_TIMER_SECTIONS for t in d[s].values() for k in t["healthchecks"]})
    assert pinged <= checks, sorted(pinged - checks)
    assert not pinged & set(d["pending_checks"]), "a check is both pinged and pending"
    assert pinged | set(d["pending_checks"]) == checks, sorted(checks - pinged - set(d["pending_checks"]))


def test_a_check_an_airflow_dag_pings_names_its_dag_file_and_that_file_pings_it():
    d = ht.load(DECLARED)
    by_dag = {k: v for k, v in d["pending_checks"].items() if "orchestration/dags/" in v}
    assert {"verify", "check-results"} <= set(by_dag)
    for check, reason in by_dag.items():
        dag_file = re.search(r"orchestration/dags/\w+\.py", reason).group(0)
        assert "ping_alive" in reason and f"orchestration/liveness_ping.py {check}" in (ROOT / dag_file).read_text(encoding="utf-8"), check


def test_the_database_watchdog_runs_through_pythonw_so_no_console_window_opens():
    """The watchdog runs every 10 minutes; through python.exe each run opened a console window on the desktop.
    pythonw.exe opens none, and governance/watchdog.py starts every console program with CREATE_NO_WINDOW (tests/unit/test_watchdog.py)."""
    task = ht.load(DECLARED)["tasks"]["PGDT_DatabaseWatchdog"]
    assert [a["command"] for a in task["actions"]] == ["${PGDT_JOBS_CHECKOUT}\\.venv\\Scripts\\pythonw.exe"]
    assert [a["arguments"] for a in task["actions"]] == ['"${PGDT_JOBS_CHECKOUT}\\governance\\watchdog.py"']


def test_the_tasks_the_review_names_are_declared_and_the_ones_to_change_say_so():
    d = ht.load(DECLARED)
    for name in ("PGDT_SealBackups", "PGDT_Retention", "PGDT_LivenessPing", "PGDT_Svc_ApiLan"):
        assert name in d["tasks"], name
    for name in ("PGDT_PubBackup", "PGDT_AirflowDbBackup", "PGDT_KeycloakBackup", "${PGDT_LEGACY_TASK_PREFIX}Backup"):   # retired (#744)
        assert name not in d["tasks"], name
    text = DECLARED.read_text(encoding="utf-8")
    for wrapped in ("pw_retention.cmd",):
        assert f"{wrapped} retires" in text, wrapped
    assert d["wsl_timers"], "the WSL timers have a section of their own"


def test_render_prints_a_registration_for_every_declared_task_and_no_path_of_this_host():
    d = ht.load(DECLARED)
    out = ht.render(d, sorted(d["tasks"]))
    assert out.count("Register-ScheduledTask -TaskName") == len(d["tasks"])
    assert out.count("Export-ScheduledTask -TaskName") == len(d["tasks"])
    assert not DRIVE.search(out) and not USER_SID.search(out)
    assert "$hs['PGDT_JOBS_CHECKOUT'] = Get-HostSetting 'PGDT_JOBS_CHECKOUT'" in out
    assert "PGDT_MAIN_CHECKOUT" not in out                                                       # no task runs from the main checkout
    assert out.index("the jobs checkout has no venv") < out.index("Register-ScheduledTask -TaskName")
    assert out.index("the ops checkout is missing") < out.index("Register-ScheduledTask -TaskName")
    assert "Start-ScheduledTask" not in out and "Unregister-ScheduledTask" not in out


def test_retention_runs_pgdt_ops_from_the_ops_checkout_in_the_jobs_checkouts_venv():
    d = ht.load(DECLARED)
    task = d["tasks"]["PGDT_Retention"]
    assert ht.placeholders({"tasks": {"PGDT_Retention": task}, "wsl_timers": {}}) >= {ht.OPS_SETTING, ht.JOBS_SETTING}
    args = ht.declared_record(task, value)["actions"][0]["arguments"]
    assert args.endswith('pw_retention.cmd "[PGDT_OPS_CHECKOUT]" "[PGDT_JOBS_CHECKOUT]"'), args      # the wrapper's %1 and %2
    out = ht.render(d, ["PGDT_Retention"])
    assert "$hs['PGDT_OPS_CHECKOUT'] = Get-HostSetting 'PGDT_OPS_CHECKOUT'" in out
    assert "if (-not (Test-Path (Join-Path $hs['PGDT_OPS_CHECKOUT'] '.git')))" in out
    assert out.index("the ops checkout is missing") < out.index("Register-ScheduledTask -TaskName 'PGDT_Retention'")
    other = ht.render(d, ["PGDT_LivenessPing"])
    assert "the ops checkout is missing" not in other and "PGDT_OPS_CHECKOUT" not in other


def _environment_faults(declared_units, source):
    """For each Environment=NAME= of the units: a fault unless NAME is a host setting or the state folder, and a quoted literal in a script the
    unit's Exec lines run, in db/archive_warehouse.py when such a script takes its helpers from it (db/archive_keycloak.py reads the key's
    setting through it), in orchestration/liveness_ping.py when such a script imports it (the script then pings through it, as
    db/archive_warehouse.py --healthcheck does), or in dt/paths.py. `source(path)` is a repository file's text."""
    faults = []
    for unit, (_, text) in declared_units.items():
        scripts = ht.unit_scripts(text)
        if unit.endswith(".service") and not scripts:
            faults.append(f"{unit}: runs no script of this repository")
        texts = [source(s) for s in scripts + ["dt/paths.py"]]
        if any("from archive_warehouse import" in x for x in texts) and "db/archive_warehouse.py" not in scripts:
            texts.append(source("db/archive_warehouse.py"))
        if any("import liveness_ping" in x for x in texts) and "orchestration/liveness_ping.py" not in scripts:
            texts.append(source("orchestration/liveness_ping.py"))
        for name in ht.unit_environment(text):
            if name not in ht.host_setting_names() | ht.ACCOUNT_VARIABLES:
                faults.append(f"{unit}: {name} is neither a host setting (conf/deploy/host.env.template) nor the state folder")
            if not any(re.search(r"[\"']" + re.escape(name) + r"[\"']", t) for t in texts):
                faults.append(f"{unit}: Environment={name} is read by none of {scripts} or dt/paths.py")
    return faults


def _repo_source(path):
    return (ROOT / path).read_text(encoding="utf-8")


def test_every_environment_name_a_declared_unit_sets_is_one_the_code_it_runs_reads():
    """A unit's Environment=NAME= sets something only if the program reads that name: db/pub/archive_pub.py (DT_PUB_BACKUP_DIR,
    PGDT_BACKUP_ENV_FILE), db/archive_warehouse.py (DT_BACKUP_DIR, PGDT_BACKUP_ENV_FILE), db/archive_keycloak.py (DT_KEYCLOAK_BACKUP_DIR),
    orchestration/liveness_ping.py (PGDT_STATE_DIR) or dt/paths.py. A rename such as Zetrach-Solution/power-grid-dt-history#1841's, which left the
    publication backup's WSL unit setting PGDT_PUB_BACKUP_DIR that nothing read any more, fails here and not on the night."""
    d = ht.load(DECLARED)
    declared_units = ht.units(d)
    assert set(declared_units) == {"pgdt-pub-backup-wsl.service", "pgdt-pub-backup-wsl.timer",
                                   "pgdt-keycloak-backup-wsl.service", "pgdt-keycloak-backup-wsl.timer",
                                   "pgdt-warehouse-backup-wsl.service", "pgdt-warehouse-backup-wsl.timer",
                                   "pgdt-offsite-backup-wsl.service", "pgdt-offsite-backup-wsl.timer",
                                   "pgdt-liveness-ping-wsl.service", "pgdt-liveness-ping-wsl.timer"}
    assert _environment_faults(declared_units, _repo_source) == []
    named = {n for _, text in declared_units.values() for n in ht.unit_environment(text)}
    assert named == {"DT_PUB_BACKUP_DIR", "DT_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR", "PGDT_BACKUP_ENV_FILE", "PGDT_STATE_DIR"}
    scripts = {s for _, text in declared_units.values() for s in ht.unit_scripts(text)}
    assert scripts == {"db/pub/archive_pub.py", "db/archive_warehouse.py", "db/archive_keycloak.py", "orchestration/liveness_ping.py"}


def test_the_airflow_database_backup_runs_on_esi_alone():
    """The one Airflow metadata backup is pgdt-airflow-db-backup of pgdt-svc (svc_host_timers; its WSL timer retired at #744): the database,
    container, role and floor of pgdt_airflow_db, its own log, at 03:15 after the warehouse backup's 02:00 and 30-minute limit."""
    d = ht.load(DECLARED)
    entry = d[ht.SVC_HOST_SECTION]["Airflow database backup"]
    service, timer = entry["units"]["pgdt-airflow-db-backup.service"], entry["units"]["pgdt-airflow-db-backup.timer"]
    exec_line = next(ln for ln in service.splitlines() if ln.startswith("ExecStart="))
    assert "--container pgdt_airflow_db --database airflow --user airflow --min-bytes 4096" in exec_line
    assert "--log %h/pgdt/logs/archive_airflow.log" in exec_line and entry["healthchecks"] == ["airflow-db-backup-svc"]
    assert "Airflow database backup" not in d["wsl_timers"] and "PGDT_AirflowDbBackup" not in d["tasks"]
    assert "OnCalendar=*-*-* 03:15:00 Asia/Tokyo" in timer and "TimeoutStartSec=30min" in service


def test_the_keycloak_backup_backs_up_the_stack_the_freshness_check_judges_at_a_free_time():
    """The members' site Keycloak backup is the WSL timer pgdt-keycloak-backup-wsl (lane G, step 4; its Windows task retired on 2026-12-01):
    the stack the freshness check judges, its own log (its check keycloak-backup-wsl is outside CHECKS, #809, and still pinged until #468 or #744), a folder that is the WSL account's DT_KEYCLOAK_BACKUP_DIR (never
    a Windows placeholder), and a window of its own: a run signs in to the one Keycloak container's admin API and removes the cached session
    when it ends, and its time limit ends it before the warehouse backup's 02:00."""
    sys.path.insert(0, str(ROOT / "db"))
    import archive_keycloak as kb
    import check_backup_fresh as fresh
    d = ht.load(DECLARED)
    timer_entry = d["wsl_timers"]["Keycloak backup"]
    service = timer_entry["units"]["pgdt-keycloak-backup-wsl.service"]
    timer = timer_entry["units"]["pgdt-keycloak-backup-wsl.timer"]
    exec_line = next(ln for ln in service.splitlines() if ln.startswith("ExecStart="))
    assert f"db/archive_keycloak.py {fresh.KEYCLOAK_STACK} --log " in exec_line and fresh.KEYCLOAK_STACK in kb.stacks()
    assert ht.unit_scripts(service) == ["db/archive_keycloak.py"] and "PGDT_KeycloakBackup" not in d["tasks"]
    assert timer_entry["healthchecks"] == [] and "keycloak-backup-wsl" not in ht.check_names()
    assert re.findall(r"--healthcheck (\S+)", exec_line) == ["keycloak-backup-wsl"]
    assert "--log ${DT_KEYCLOAK_BACKUP_DIR}/archive_keycloak.log" in exec_line
    assert "Environment=DT_KEYCLOAK_BACKUP_DIR=${DT_KEYCLOAK_BACKUP_DIR}" in service
    assert not set(ht.PLACEHOLDER.findall(service)) & ht.WINDOWS_VARIABLES
    assert "ExecStartPre" not in service and "ExecStopPost" not in service, "the script pings itself; a ping in the unit would be a second sender"
    assert "OnCalendar=*-*-* 01:45:00 Asia/Tokyo" in timer
    assert "TimeoutStartSec=15min" in service, "01:45 and 15 minutes end the run before the warehouse backup's 02:00"
    assert "OnCalendar=*-*-* 02:00:00 Asia/Tokyo" in d["wsl_timers"]["warehouse backup"]["units"]["pgdt-warehouse-backup-wsl.timer"]
    others = [ln for u, (_, text) in ht.units(d).items() if u != "pgdt-keycloak-backup-wsl.timer" for ln in text.splitlines()
              if ln.startswith("OnCalendar=")]
    assert "OnCalendar=*-*-* 01:45:00 Asia/Tokyo" not in others


def test_the_warehouse_backup_is_its_wsl_timer_and_the_seal_copies_its_archive_the_same_night():
    """The warehouse backup is the WSL timer pgdt-warehouse-backup-wsl (lane G, step 5; since to-do E13's cut-over it backs up the frozen
    Windows copy): the deployment's container and the .env's database (no --container, --database or --user), its own log, a folder that
    is the WSL account's DT_BACKUP_DIR (never a Windows placeholder), and a window of its own. At 02:00 a run of about 7 minutes ends more than PGDT_SealBackups's 10
    minutes before 02:30, so the seal copies that night's archive; the 30-minute limit ends it before the publication backup's 02:50."""
    d = ht.load(DECLARED)
    twin = d["wsl_timers"]["warehouse backup"]
    service = twin["units"]["pgdt-warehouse-backup-wsl.service"]
    timer = twin["units"]["pgdt-warehouse-backup-wsl.timer"]
    exec_line = next(ln for ln in service.splitlines() if ln.startswith("ExecStart="))
    assert ht.unit_scripts(service) == ["db/archive_warehouse.py"]
    assert exec_line.endswith("db/archive_warehouse.py --log ${DT_BACKUP_DIR}/archive_warehouse.log --healthcheck warehouse-backup-wsl")
    # its check is retired: the frozen Windows warehouse is read-only since T0 and archived. The unit is left as it is, so its
    # --healthcheck names a check that the table no longer holds, and the declaration lists none
    assert twin["healthchecks"] == []
    assert "warehouse-backup-wsl" not in ht.check_names()
    assert "Environment=DT_BACKUP_DIR=${DT_BACKUP_DIR}" in service
    assert not set(ht.PLACEHOLDER.findall(service)) & ht.WINDOWS_VARIABLES
    assert "ExecStartPre" not in service and "ExecStopPost" not in service, "the script pings itself; a ping in the unit would be a second sender"
    assert "OnCalendar=*-*-* 02:00:00 Asia/Tokyo" in timer and d["tasks"]["PGDT_SealBackups"]["triggers"] == ["daily 02:30"]
    assert "TimeoutStartSec=30min" in service, "02:00 and 30 minutes end the run before the publication backup's 02:50"
    assert "OnCalendar=*-*-* 02:50:00 Asia/Tokyo" in d["wsl_timers"]["publication backup"]["units"]["pgdt-pub-backup-wsl.timer"]
    others = [ln for u, (_, text) in ht.units(d).items() if u != "pgdt-warehouse-backup-wsl.timer" for ln in text.splitlines()
              if ln.startswith("OnCalendar=")]
    assert "OnCalendar=*-*-* 02:00:00 Asia/Tokyo" not in others


def _committed(path):
    """The bytes of `path` as committed at HEAD, whatever the checkout converted; the working tree when this is no git checkout."""
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"HEAD:{path}"], capture_output=True)
    return r.stdout if r.returncode == 0 else (ROOT / path).read_bytes()


def test_the_off_site_copy_runs_after_every_backup_and_the_seal():
    """The off-site copy is the WSL timer pgdt-offsite-backup-wsl (gap S4, the ruling of 2026-12-01; since to-do E13's cut-over for the kinds
    pub and keycloak, the ESI timer pgdt-offsite-backup of svc_host_timers copying warehouse and airflow): db/archive_warehouse.py offsite
    (db/archive_offsite.py) from the clone, at 04:00, after the seal (02:30) and after the last backup's start (the publication
    backup's, 02:50). Its check offsite-backup-wsl is outside CHECKS (#809) and the unit still pings
    it until #468 or #744. It reads its folders and settings through dt/paths.py, so the unit sets the state folder alone and never a backup folder
    (check_backup_fresh.TWINS lists the writers of those); and it renders in the system form, as the service account's."""
    import check_backup_fresh as fresh
    d = ht.load(DECLARED)
    entry = d["wsl_timers"]["off-site copy"]
    service = entry["units"]["pgdt-offsite-backup-wsl.service"]
    timer = entry["units"]["pgdt-offsite-backup-wsl.timer"]
    exec_line = next(ln for ln in service.splitlines() if ln.startswith("ExecStart="))
    assert ht.unit_scripts(service) == ["db/archive_warehouse.py"] and exec_line.split("db/archive_warehouse.py ", 1)[1].startswith("offsite ")
    assert entry["enabled"] is True and d[ht.SVC_HOST_SECTION]["off-site copy"]["enabled"] is True          # split by kind, one writer each
    assert entry["healthchecks"] == [] and re.findall(r"--healthcheck (\S+)", exec_line) == ["offsite-backup-wsl"]
    assert "offsite-backup-wsl" not in ht.check_names()
    assert "ExecStartPre" not in service and "ExecStopPost" not in service, "the script pings itself; a ping in the unit would be a second sender"
    assert ht.unit_environment(service) == ["PGDT_STATE_DIR"]
    assert not {s for _, s, _ in fresh.TWINS} & set(ht.unit_environment(service))
    assert not set(ht.PLACEHOLDER.findall(service)) & ht.WINDOWS_VARIABLES
    assert "OnCalendar=*-*-* 04:00:00 Asia/Tokyo" in timer and "Persistent=true" in timer
    assert d["tasks"]["PGDT_SealBackups"]["triggers"] == ["daily 02:30"]
    assert "TimeoutStartSec=3h" in service
    system = ht.system_text("pgdt-offsite-backup-wsl.service", service)
    assert "User=pgdt" in system and "WorkingDirectory=/var/lib/pgdt/repo" in system and "%h" not in system


PRD_PINGED = {"Keycloak backup": "keycloak-backup-prd", "publication backup": "pub-backup-prd", "off-site copy": "offsite-backup-prd"}


def test_each_backup_and_the_off_site_copy_of_pgdt_prd_pings_its_own_check_from_its_unit():
    """#809: every prd_host_timers entry whose command is a backup or the off-site copy names exactly one check, a key of CHECKS, and its
    .service pings that key in the `-svc` form: start before the run (ExecStartPre, `-` so a failed ping never stops it), then success or
    fail by $SERVICE_RESULT (ExecStopPost, which always exits 0). One check per job, so a success of one never clears another's failure;
    the grace of the 3-hour units is past their limit, so a killed run alarms as a failed one."""
    checks = healthchecks_tf.checks()
    d = ht.load(DECLARED)
    feeds = {name for name, e in d["prd_host_timers"].items()
             if re.search(r"db/(archive_\w+|pub/archive_pub)\.py", e["command"].split(",")[0])}
    restic = {name for name in feeds if "archive_warehouse.py restic " in d["prd_host_timers"][name]["command"]}
    assert feeds - restic == set(PRD_PINGED)                       # the restic units ping no check, as pgdt-svc's (decision 0071: the free plan's 20 are in use)
    assert restic == {"Keycloak restic backup", "publication restic backup", "restic check"} and all(not d["prd_host_timers"][n]["healthchecks"] for n in restic)
    for name, key in PRD_PINGED.items():
        entry = d["prd_host_timers"][name]
        assert entry["healthchecks"] == [key] and key in checks, name
        service = next(text for unit, text in entry["units"].items() if unit.endswith(".service"))
        py = "%h/pgdt/repo/.venv/bin/python orchestration/liveness_ping.py"
        assert f"ExecStartPre=-{py} {key} start" in service.splitlines(), name
        assert (f"ExecStopPost=/bin/sh -c 'if [ \"$SERVICE_RESULT\" = success ]; then {py} {key}; else {py} {key} fail; fi; exit 0'"
                in service.splitlines()), name
        assert "--healthcheck" not in service, "the unit pings; a --healthcheck would be a second sender"
        if "TimeoutStartSec=3h" in service:
            assert checks[key][2] > 3 * 3600, name
    assert len(set(PRD_PINGED.values())) == len(PRD_PINGED)


def test_the_seal_tasks_scripts_are_this_repositorys_copies_and_hold_no_path_and_no_account():
    """PGDT_SealBackups runs two scripts installed under Program Files, out of the agents' reach; their copies in governance/guardrails are
    the source of truth (installed_files), and compare holds the installed bytes to them. The wrapper calls seal_backups.ps1 beside itself,
    so both sit in one folder on either side. Neither holds a path of this host or an account identifier (Zetrach-Solution/power-grid-dt-history#2033): seal_backups.ps1 reads its
    folders and the agents' account from the host env file the action names (-HostEnv), by settings of conf/deploy/host.env.template, and
    resolves the account at run time; the wrapper finds its ping URL file under the state folder the action names (-StateDir). A checkout
    with core.autocrlf (a Windows runner) writes CRLF, and compare holds CRLF and LF equal, so the test reads the committed blob, which
    must be LF."""
    d = ht.load(DECLARED)
    seal = d["tasks"]["PGDT_SealBackups"]
    files = seal["installed_files"]
    assert [f["repository"] for f in files] == ["governance/guardrails/pw_seal_backups.ps1", "governance/guardrails/seal_backups.ps1"]
    assert files[0]["installed"] in seal["actions"][0]["arguments"]
    assert len({f["installed"].rsplit("\\", 1)[0] for f in files}) == 1 and len({pathlib.PurePosixPath(f["repository"]).parent for f in files}) == 1
    args = seal["actions"][0]["arguments"]
    assert args.endswith('-HostEnv "${USERPROFILE}\\.config\\pgdt\\host.env" -StateDir "${PGDT_STATE_DIR}"'), args
    wrapper, script = (_committed(f["repository"]).decode("ascii") for f in files)
    assert 'param([Parameter(Mandatory = $true)][string]$HostEnv, [Parameter(Mandatory = $true)][string]$StateDir)' in wrapper
    assert '& "$PSScriptRoot\\seal_backups.ps1" -HostEnv $HostEnv' in wrapper and "(Join-Path $StateDir 'secrets\\healthchecks_seal-backups.url')" in wrapper
    assert script.splitlines()[[i for i, ln in enumerate(script.splitlines()) if not ln.startswith("#")][0]] == \
        "param([Parameter(Mandatory = $true)][string]$HostEnv, [switch]$DryRun)"
    named = re.findall(r"Get-Setting '([A-Z_]+)'", script)
    assert named == ["DT_SEAL_SOURCE_DIR", "DT_SEALED_DIR", "PGDT_AGENTS_ACCOUNT"] and set(named) <= ht.host_setting_names()
    for line in ("$src = Get-Setting 'DT_SEAL_SOURCE_DIR'", "$dst = Get-Setting 'DT_SEALED_DIR'", "$agentName = Get-Setting 'PGDT_AGENTS_ACCOUNT'"):
        assert line in script.splitlines(), line
    assert ".Translate([Security.Principal.SecurityIdentifier])" in script and "-cmatch '^([A-Z][A-Z0-9_]*)=(.*)$'" in script
    for text in (wrapper, script):
        assert not DRIVE.search(text) and not HOST_PATH.search(text) and not USER_SID.search(text)
        assert "\r" not in text and text.endswith("\n") and not text.startswith("\ufeff")


# ---- the sealed folder's retention (the project lead, 2026-12-01: deletion is rule-driven and automatic). PowerShell is not run here, so
#      these tests read the committed script: its rule is a few table-driven lines pinned to db/archive_warehouse.py's, and the breaker's
#      numbers are checked against that module's to_drop, the rule itself.

SEAL_SCRIPT = "governance/guardrails/seal_backups.ps1"
WRITES = re.compile(r"\b(Copy-Item|Move-Item|Remove-Item|Rename-Item|New-Item|Add-Content|Set-Content|Out-File|Set-Acl|Clear-Content)\b"
                    r"|::(WriteAll\w+|Replace|Delete|Move|Copy|Create|AppendAll\w+)\(")


def _seal_script():
    return _committed(SEAL_SCRIPT).decode("ascii")


def _stem():
    """The warehouse archives' stem, read from the seal script's name pattern rather than written again here."""
    return re.search(r"^\$pattern = '\^([a-z_]+?)_\[0-9\]", _seal_script(), re.M).group(1)


def _code_lines(script):
    """(index, line) of each line that is not a comment."""
    return [(i, ln) for i, ln in enumerate(script.splitlines()) if not ln.lstrip().startswith("#")]


def _warehouse():
    spec = importlib.util.spec_from_file_location("pgdt_archive_warehouse_for_seal_units", ROOT / "db" / "archive_warehouse.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _nightly(first, nights):
    """(name, written time) of one warehouse archive a night from `first`, written 7 minutes after its stamp."""
    import datetime as dt
    stem = _stem()
    return [(f"{stem}_{(first + dt.timedelta(days=i)).strftime('%Y%m%d_%H%M%S')}.7z", first + dt.timedelta(days=i, minutes=7))
            for i in range(nights)]


def test_the_sealed_folder_keeps_the_warehouse_backups_own_retention_by_write_time():
    """The numbers are the module's (read from it, not repeated here), and the rule is to_drop's: by the time each archive was written
    (retain() feeds it st_mtime), the newest KEEP_DAILY, and the newest of each of the newest KEEP_MONTHS months (to_drop's %Y-%m)."""
    import inspect
    w = _warehouse()
    script = _seal_script()
    assert re.findall(r"^\$KeepDaily = (\d+)$", script, re.M) == [str(w.KEEP_DAILY)]
    assert re.findall(r"^\$KeepMonths = (\d+)$", script, re.M) == [str(w.KEEP_MONTHS)]
    assert "st_mtime" in inspect.getsource(w.retain) and '"%Y-%m"' in inspect.getsource(w.to_drop)
    rule = script[script.index("function Get-Dropped("):script.index("function Read-ManifestLines(")]
    for pinned in ("Sort-Object -Property @{Expression = $clock; Descending = $true}", "Select-Object -First $KeepDaily",
                   "$t.ToString('yyyy-MM', $inv)", "if (-not $monthNewest.ContainsKey($m)) { $monthNewest[$m] = $i.Name }",
                   "Sort-Object -Descending | Select-Object -First $KeepMonths", "Where-Object { -not $keep.ContainsKey($_.Name) }"):
        assert pinned in rule, pinned
    lines = script.splitlines()
    assert "$drop = @(Get-Dropped $items 'Written')" in lines
    assert "  [pscustomobject]@{ Name = $f.Name; Written = $f.LastWriteTime; Stamped = $stamped; Bytes = $f.Length }" in lines
    # the plan covers the archives already sealed and those this run seals, and nothing is deleted before the night's archives are sealed
    assert "$items = @(foreach ($f in @($present) + @($toSeal)) {" in lines
    assert script.index("# 4. seal") < script.index("# 5. prune") < script.index("Remove-Item -LiteralPath $path -Force")


def test_the_breaker_admits_the_backlog_once_and_bounds_every_steady_night():
    """A night may drop one archive per archive it seals plus one (the month past the newest KEEP_MONTHS); more is refused unless the folder
    held more than twice what the rule ever leaves before the run. By to_drop itself: today's backlog (one archive a night from 2026-09-30,
    sealed since 2026-10-15) is over that floor, and over two years of nights afterwards, a missed week included, no night needs more."""
    import datetime as dt
    w = _warehouse()
    script = _seal_script()
    lines = script.splitlines()
    assert "$BacklogFloor = 2 * ($KeepDaily + $KeepMonths)" in lines
    assert "if ($drop.Count -gt ($toSeal.Count + 1) -and $before -le $BacklogFloor) {" in lines
    assert "$before = $items.Count - $toSeal.Count" in lines
    floor, ceiling = 2 * (w.KEEP_DAILY + w.KEEP_MONTHS), w.KEEP_DAILY + w.KEEP_MONTHS
    first = dt.datetime(2026, 9, 30, 2, 0)
    backlog = _nightly(first, 64)                          # 2026-09-30 to 2026-12-02: the first night the installed script can run
    drop = w.to_drop(backlog)
    assert len(backlog) - 1 > floor and len(drop) > 1 + 1   # admitted by the floor alone
    folder = [f for f in backlog if f[0] not in set(drop)]
    assert len(folder) <= ceiling
    nights = [1] * 300 + [0] * 6 + [7] + [1] * 430         # a missed week arrives as seven at once
    day = len(backlog)
    for sealed in nights:
        before = len(folder)
        folder += _nightly(first + dt.timedelta(days=day), sealed)
        day += sealed
        gone = set(w.to_drop(folder))
        assert before <= ceiling < floor and len(gone) <= sealed + 1, (day, before, len(gone))
        folder = [f for f in folder if f[0] not in gone]


def test_a_dry_run_only_reads():
    """-DryRun prints the plan and returns before the first statement that writes: every copy, move, delete and manifest write comes after
    the dry run's return, and the plan before it holds no write at all."""
    script = _seal_script()
    code = _code_lines(script)
    start = next(i for i, ln in code if ln == "if ($DryRun) {")
    block = [ln for i, ln in code if start < i][:4]
    assert block == ["  Write-Output 'dry run: nothing is copied, deleted or rewritten'", "  if ($refusal) { throw $refusal }", "  return", "}"]
    writes = [(i, ln) for i, ln in code if WRITES.search(ln)]
    assert writes and all(i > start for i, _ in writes), [ln for i, ln in writes if i < start]
    assert "-Recurse" not in script


def test_the_manifest_loses_only_the_deleted_archives_lines_and_is_replaced_in_one_step(tmp_path):
    """The lines are read one character per byte (code page 28591), split after each line end, and the lines of the archives deleted this
    run are dropped; every other line goes back byte for byte through MANIFEST.sha256.tmp, which replaces the manifest (File.Replace).
    The line pattern is checked here against check_backup_fresh.read_manifest on the forms Add-Content writes (CRLF) and sha256sum's."""
    script = _seal_script()
    lines = script.splitlines()
    assert "$latin1 = [Text.Encoding]::GetEncoding(28591)   # one byte, one character: the manifest's lines are kept byte for byte" in lines
    assert "[regex]::Split($latin1.GetString([IO.File]::ReadAllBytes($path)), '(?<=\\n)')" in script
    assert "    $rest = @($lines | Where-Object { $deleted -cnotcontains (Get-ManifestName $_) })" in lines
    assert "    $tmp = $manifest + '.tmp'" in lines
    assert "    [IO.File]::WriteAllBytes($tmp, $latin1.GetBytes(($rest -join '')))" in lines
    assert "    [IO.File]::Replace($tmp, $manifest, [NullString]::Value)" in lines
    assert script.index("} finally {") < script.index("[IO.File]::Replace(")
    ps_pattern = re.search(r"if \(\$line -cmatch '([^']+)'\) \{ return \$Matches\[1\] \}", script).group(1)
    name_of = re.compile(ps_pattern.replace(r"\z", r"\Z"))
    h1, h2, h3 = "a" * 64, "B" * 64, "c" * 64
    one, two, three = (f"{_stem()}_2026100{d}_020000.7z" for d in (1, 2, 3))
    raw = f"{h1}  {one}\r\n{h2} *{two}\nnoise\r\n{h3}  {three}".encode("latin-1")
    (tmp_path / "MANIFEST.sha256").write_bytes(raw)
    split = [s for s in re.split(r"(?<=\n)", raw.decode("latin-1")) if s]
    names = [m.group(1) if (m := name_of.match(s)) else None for s in split]
    assert names == [one, two, None, three]
    import check_backup_fresh
    assert set(filter(None, names)) == set(check_backup_fresh.read_manifest(tmp_path))
    rest = "".join(s for s, n in zip(split, names, strict=True) if n != two).encode("latin-1")
    assert rest == raw.replace(f"{h2} *{two}\n".encode("latin-1"), b"")


def test_only_archive_files_of_the_sealed_folder_itself_can_be_deleted():
    """The name pattern (ASCII digits, matched case-sensitively), the folder's own files only (no recursion, no link), and a second check
    of each file just before it goes. The script deletes in two places only: its own partial copy, and a pruned archive. Every refusal of
    the seal (links, the folder's owner and entries, the account) is kept."""
    import check_backup_fresh
    script = _seal_script()
    lines = script.splitlines()
    stem = _stem()
    pattern = re.compile(re.search(r"^\$pattern = '([^']+)'$", script, re.M).group(1))
    assert pattern.pattern == "^" + stem + "_[0-9]{8}_[0-9]{6}\\.7z$"
    good = f"{stem}_20261201_020000.7z"
    assert pattern.match(good) and check_backup_fresh.NAME.match(good)       # the check's warehouse archives, the encrypted ones
    for bad in (good + ".part", "MANIFEST.sha256", "MANIFEST.sha256.tmp", "airflow_20261201_020000.7z", good.upper(),
                good.replace(".7z", ".dump"), "x\\" + good, f"{stem}_\u0662\u0660\u0662\u0666\u0661\u0662\u0660\u0661_020000.7z"):
        assert not pattern.match(bad), bad
    assert ("$present = @(Get-ChildItem -LiteralPath $dst -File -Force | Where-Object { $_.Name -cmatch $pattern -and -not "
            "($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })") in lines
    guard = ("    if ($f.PSIsContainer -or ($f.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $f.Name -cnotmatch $pattern -or "
             "$f.DirectoryName.TrimEnd('\\') -ne $dstFull -or $sealNames -contains $f.Name) {")
    assert guard in lines
    removes = [ln.strip() for _, ln in _code_lines(script) if "Remove-Item" in ln]
    assert removes == ['if ($a -ne $b) { Remove-Item -LiteralPath $part -Force; throw "copy of $($f.Name) differs from the source" }',
                       "Remove-Item -LiteralPath $path -Force"]
    assert lines.index(guard) < lines.index("    Remove-Item -LiteralPath $path -Force")
    for refusal in ("is a reparse point", "is owned by", "has an entry for", "lets the agent account write", "is not an account of this host"):
        assert refusal in script, refusal
    # the rails and the breaker are recorded, so a refused night still seals and then fails, deleting nothing
    assert script.index("if ($refusal) { throw $refusal }\n$lines") > script.index("# 4. seal")


def test_a_renamed_setting_on_either_side_is_a_fault():
    d = ht.load(DECLARED)
    unit = "pgdt-pub-backup-wsl.service"
    timer, text = ht.units(d)[unit]
    old = {unit: (timer, text.replace("Environment=DT_PUB_BACKUP_DIR=", "Environment=PGDT_PUB_BACKUP_DIR="))}
    assert any("PGDT_PUB_BACKUP_DIR is neither a host setting" in f for f in _environment_faults(old, _repo_source))
    assert any("Environment=PGDT_PUB_BACKUP_DIR is read by none of" in f for f in _environment_faults(old, _repo_source))

    def renamed_in_code(path):
        source = _repo_source(path)
        # liveness_ping.py, which the unit runs too, names the setting for its disk check (DISK_SETTINGS), so both are renamed
        return source.replace('"DT_PUB_BACKUP_DIR"', '"DT_PUB_ARCHIVE_DIR"') if path in ("db/pub/archive_pub.py", "orchestration/liveness_ping.py") else source
    assert _environment_faults({unit: (timer, text)}, renamed_in_code) == [
        f"{unit}: Environment=DT_PUB_BACKUP_DIR is read by none of ['orchestration/liveness_ping.py', 'db/pub/archive_pub.py'] or dt/paths.py"]


def test_the_declared_units_hold_no_url_and_name_only_settings_of_the_wsl_account():
    d = ht.load(DECLARED)
    for unit, (_, text) in ht.units(d).items():
        assert "://" not in text and "hc-ping" not in text, unit
        assert set(ht.PLACEHOLDER.findall(text)) <= ht.host_setting_names(), unit
        assert not set(ht.PLACEHOLDER.findall(text)) & (ht.WINDOWS_VARIABLES | ht.ACCOUNT_VARIABLES), unit
    # To-do E13's cut-over: the warehouse, Airflow database and off-site backups of record run on ESI (svc_host_timers). Of their WSL twins
    # the Airflow database backup is retired (#744): the warehouse backup keeps backing up the frozen Windows copy, and the off-site copy
    # keeps the kinds pub and keycloak (PGDT_OFFSITE_KINDS on each host), so each kind has one writer on the remote.
    assert {name: t["enabled"] for name, t in d["wsl_timers"].items()} == {
        "publication backup": True, "Keycloak backup": True, "warehouse backup": True,
        "off-site copy": True, "liveness ping": True}
    for name in ("warehouse backup", "Airflow database backup", "off-site copy"):
        assert d[ht.SVC_HOST_SECTION][name]["enabled"] is True, name
    assert ht.WSL_HOME_SETTING in ht.host_setting_names()


# ---- sample XML, in the shape the host prints

TASK = """\
<!-- \\{name} -->

<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{description}</Description>
    <URI>\\{name}</URI>
  </RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      {logon}
      {run_level}
    </Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    {enabled}
    <ExecutionTimeLimit>{limit}</ExecutionTimeLimit>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <StartWhenAvailable>true</StartWhenAvailable>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
  </Settings>
  <Triggers>
{triggers}
  </Triggers>
  <Actions Context="Author">
{actions}
  </Actions>
</Task>
"""

DAILY = """    <CalendarTrigger>
      <StartBoundary>2026-11-24T{at}:00+09:00</StartBoundary>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>"""
EVERY = """    <TimeTrigger>
      <StartBoundary>2026-11-24T12:27:52+09:00</StartBoundary>
      <Repetition>
        <Interval>{interval}</Interval>
        <StopAtDurationEnd>true</StopAtDurationEnd>
      </Repetition>
    </TimeTrigger>"""
LOGON = """    <LogonTrigger>
      {delay}
      <UserId>[HOST]\\[operator]</UserId>
    </LogonTrigger>"""


def _exec(command, arguments="", wd=""):
    lines = [f"      <Command>{command}</Command>"]
    if arguments:
        lines.append(f"      <Arguments>{arguments}</Arguments>")
    if wd:
        lines.append(f"      <WorkingDirectory>{wd}</WorkingDirectory>")
    return "    <Exec>\n" + "\n".join(lines) + "\n    </Exec>"


def _task(name, triggers, actions, user="[operator-sid]", logon="InteractiveToken", run_level=None, enabled=True, limit="PT5M",
          description="A sample task"):
    return TASK.format(name=name, description=description, user=user, logon=f"<LogonType>{logon}</LogonType>" if logon else "",
                       run_level=f"<RunLevel>{run_level}</RunLevel>" if run_level else "",
                       enabled="" if enabled else "<Enabled>false</Enabled>", limit=limit,
                       triggers="\n".join(triggers), actions="\n".join(actions))


PING = _task("PGDT_LivenessPing", [EVERY.format(interval="PT5M")],
             [_exec("[PGDT_JOBS_CHECKOUT]\\.venv\\Scripts\\pythonw.exe", '"[PGDT_JOBS_CHECKOUT]\\orchestration\\liveness_ping.py" t0', "[PGDT_JOBS_CHECKOUT]")],
             limit="PT2M")
# The task as RUNBOOK's "The outside dead-man switch" (step 3) registers it: availability_ping.py from the jobs checkout, its one action.
AVAILABILITY = _task("PGDT_LivenessPing", [EVERY.format(interval="PT5M")],
                     [_exec("[PGDT_JOBS_CHECKOUT]\\.venv\\Scripts\\pythonw.exe", '"[PGDT_JOBS_CHECKOUT]\\orchestration\\availability_ping.py"',
                            "[PGDT_JOBS_CHECKOUT]")],
                     limit="PT2M")
DAILY_CHECK =_task("PGDT_DailyCheck", [DAILY.format(at="07:30")],
               [_exec("[SystemRoot]\\System32\\conhost.exe",
                      '--headless "[SystemRoot]\\System32\\cmd.exe" /c [PGDT_STATE_DIR]\\operator\\pingwrap\\pw_daily_check.cmd')])
SEAL = _task("PGDT_SealBackups", [DAILY.format(at="02:30")],
             [_exec("[SystemRoot]\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
                    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "[ProgramFiles]\\PGDT\\guardrails\\pw_seal_backups.ps1"')],
             user="S-1-5-18", logon=None, run_level="HighestAvailable", limit="PT72H")
STACK = _task("PGDT_StartLabStack", [LOGON.format(delay="<Delay>PT1M</Delay>")],
              [_exec("[SystemRoot]\\System32\\conhost.exe",
                     '--headless "powershell.exe" -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "[PGDT_DB_STACK_DIR]\\start_lab_stack.ps1"')],
              limit="PT20M")
OTHER = _task("Microsoft\\Windows\\Defrag\\ScheduledDefrag", [DAILY.format(at="01:00")], [_exec("defrag.exe", "-c")], user="S-1-5-18", logon=None)
NOT_OURS = _task("LegacyStack_AutoStart", [LOGON.format(delay="")], [_exec("powershell.exe", "-File [lab]\\start_services.ps1")],
                 user="[lab-db-sid]", logon="Password", enabled=False)

SAMPLE_DECLARED = """\
accounts:
  operator: the logged-on account
scope: [PGDT_, '${PGDT_LEGACY_TASK_PREFIX}']
not_pgdt:
  ${PGDT_LEGACY_TASK_PREFIX}AutoStart: lab_database's own
tasks:
  PGDT_LivenessPing:
    purpose: pings t0
    enabled: true
    triggers: [every PT5M]
    account: operator
    logon_type: InteractiveToken
    run_level: LeastPrivilege
    time_limit: PT2M
    actions:
      - command: '${PGDT_JOBS_CHECKOUT}\\.venv\\Scripts\\pythonw.exe'
        arguments: '"${PGDT_JOBS_CHECKOUT}\\orchestration\\liveness_ping.py" t0'
        working_directory: '${PGDT_JOBS_CHECKOUT}'
    healthchecks: [t0]
  PGDT_DailyCheck:
    purpose: a sample check, "daily" at $07:30
    enabled: true
    triggers: [daily 07:30]
    account: operator
    logon_type: InteractiveToken
    run_level: LeastPrivilege
    time_limit: PT5M
    actions:
      - command: '${SystemRoot}\\System32\\conhost.exe'
        arguments: '--headless "${SystemRoot}\\System32\\cmd.exe" /c ${PGDT_STATE_DIR}\\operator\\pingwrap\\pw_daily_check.cmd'
  PGDT_SealBackups:
    purpose: seals the archives
    enabled: true
    triggers: [daily 02:30]
    account: SYSTEM
    logon_type: ServiceAccount
    run_level: HighestAvailable
    time_limit: PT72H
    actions:
      - command: '${SystemRoot}\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
        arguments: '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "${ProgramFiles}\\PGDT\\guardrails\\pw_seal_backups.ps1"'
  PGDT_StartLabStack:
    purpose: brings the stack up
    enabled: true
    triggers: ['at logon, delay PT1M']
    account: operator
    logon_type: InteractiveToken
    run_level: LeastPrivilege
    time_limit: PT20M
    actions:
      - command: '${SystemRoot}\\System32\\conhost.exe'
        arguments: '--headless "powershell.exe" -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "${PGDT_DB_STACK_DIR}\\start_lab_stack.ps1"'
"""


def _tasks_doc(*tasks):
    """The shape of `schtasks /query /xml ONE`: a Tasks root, each task after a comment with its name, no XML declaration."""
    return "\r\n<Tasks>\r\n\r\n\r\n" + "\r\n\r\n".join(tasks) + "\r\n\r\n</Tasks>\r\n"


@pytest.fixture
def declared(tmp_path):
    p = tmp_path / "host_tasks.yaml"
    p.write_text(SAMPLE_DECLARED, encoding="utf-8")
    return p


def _compare(declared_path, text):
    return ht.compare(ht.load(declared_path), ht.live_tasks(text), value)


def test_the_live_tasks_as_declared_compare_the_same_and_other_tasks_are_left_alone(declared):
    lines, same = _compare(declared, _tasks_doc(OTHER, PING, DAILY_CHECK, SEAL, STACK, NOT_OURS))
    assert same, lines
    assert lines == ["not declared   LegacyStack_AutoStart: not PGDT's (lab_database's own)",
                     "same           PGDT_DailyCheck", "same           PGDT_LivenessPing",
                     "same           PGDT_SealBackups", "same           PGDT_StartLabStack"]


def test_the_declared_windows_task_runs_the_availability_probe_only_and_t0_is_the_wsl_timers():
    """t0 has one sender, the WSL timer pgdt-liveness-ping-wsl: a live PGDT_LivenessPing that still pings t0 is a difference."""
    lines, _ = ht.compare(ht.load(DECLARED), ht.live_tasks(_tasks_doc(AVAILABILITY)), lambda n: VALUES.get(n, f"[{n}]"))
    assert "same           PGDT_LivenessPing" in lines, [line for line in lines if "PGDT_LivenessPing" in line]
    lines, _ = ht.compare(ht.load(DECLARED), ht.live_tasks(_tasks_doc(PING)), lambda n: VALUES.get(n, f"[{n}]"))
    assert any(line.startswith("differs        PGDT_LivenessPing: actions") for line in lines), lines
    d = ht.load(DECLARED)
    senders = [n for n, t in {**d["tasks"], **d["wsl_timers"]}.items() if "t0" in t.get("healthchecks", [])]
    assert senders == ["liveness ping"], senders
    assert "liveness_ping.py" not in " ".join(a.get("arguments", "") for t in d["tasks"].values() for a in t["actions"])


def test_case_in_a_path_is_not_a_difference(declared):
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK.replace("[SystemRoot]\\System32", "[SYSTEMROOT]\\system32"), SEAL, STACK))
    assert same, lines


@pytest.mark.parametrize("planted, expected", [
    (DAILY_CHECK.replace("T07:30:00", "T08:00:00"), "differs        PGDT_DailyCheck: triggers declared ['daily 07:30'], live ['daily 08:00']"),
    (DAILY_CHECK.replace("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
                    "<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><Enabled>false</Enabled>"),
     "differs        PGDT_DailyCheck: enabled declared True, live False"),
    (DAILY_CHECK.replace("pw_daily_check.cmd", "pw_other.cmd"), "differs        PGDT_DailyCheck: actions declared"),
    (DAILY_CHECK.replace("<ExecutionTimeLimit>PT5M", "<ExecutionTimeLimit>PT1H"), "differs        PGDT_DailyCheck: time_limit declared PT5M, live PT1H"),
    (DAILY_CHECK.replace("InteractiveToken", "S4U"), "differs        PGDT_DailyCheck: logon_type declared InteractiveToken, live S4U"),
    (DAILY_CHECK.replace("</LogonType>", "</LogonType><RunLevel>HighestAvailable</RunLevel>"),
     "differs        PGDT_DailyCheck: run_level declared LeastPrivilege, live HighestAvailable"),
])
def test_each_planted_difference_is_reported(declared, planted, expected):
    lines, same = _compare(declared, _tasks_doc(PING, planted, SEAL, STACK))
    assert not same
    assert any(x.startswith(expected) for x in lines), lines


def test_a_task_on_one_side_only_is_a_difference(declared):
    extra = _task("PGDT_Planted", [DAILY.format(at="04:00")], [_exec("planted.exe")])
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK, STACK, extra))
    assert not same
    assert "declared only  PGDT_SealBackups (not registered)" in lines
    assert "live only      PGDT_Planted (not in conf/deploy/host_tasks.yaml)" in lines


def test_accounts_are_compared_by_role_and_no_identifier_is_printed(declared):
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK.replace("[operator-sid]", "[another-sid]"), SEAL, STACK))
    assert not same and "differs        account operator: its tasks run as 2 different live accounts" in lines
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK, SEAL.replace("S-1-5-18", "S-1-5-21-1-2-3-1001"), STACK))
    assert not same
    assert "differs        PGDT_SealBackups: account declared SYSTEM, live a user account" in lines
    assert not any(USER_SID.search(x) for x in lines)


def test_an_export_of_one_task_in_utf16_with_a_declaration_is_read():
    one = '<?xml version="1.0" encoding="UTF-16"?>\r\n' + PING.split("-->", 1)[1].strip()
    live = ht.live_tasks(ht.decode(b"\xff\xfe" + one.encode("utf-16-le")))
    assert list(live) == ["PGDT_LivenessPing"] and live["PGDT_LivenessPing"]["triggers"] == ["every PT5M"]


def test_a_task_without_a_uri_takes_its_name_from_the_comment_before_it():
    text = _tasks_doc(re.sub(r"<URI>.*?</URI>", "", PING))
    assert list(ht.live_tasks(text)) == ["PGDT_LivenessPing"]


def test_a_description_in_another_code_page_does_not_stop_the_reading():
    katakana = "".join(chr(c) for c in (0x30D0, 0x30C3, 0x30AF, 0x30A2, 0x30C3, 0x30D7))     # built from code points: no CJK in this file
    raw = _tasks_doc(PING.replace("A sample task", katakana)).encode("cp932")
    assert list(ht.live_tasks(ht.decode(raw))) == ["PGDT_LivenessPing"]


@pytest.mark.parametrize("xml, phrase", [
    (DAILY.format(at="02:00"), "daily 02:00"),
    (EVERY.format(interval="PT10M"), "every PT10M"),
    (LOGON.format(delay="<Delay>PT45S</Delay>"), "at logon, delay PT45S"),
    ("<LogonTrigger><Enabled>true</Enabled></LogonTrigger>", "at logon of any user"),
    ("<BootTrigger><Delay>PT1M</Delay></BootTrigger>", "at startup, delay PT1M"),
    ("<CalendarTrigger><StartBoundary>2026-11-12T00:00:00</StartBoundary><Repetition><Interval>PT5M</Interval><Duration>P1D</Duration></Repetition>"
     "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>", "daily 00:00, every PT5M for P1D"),
    ("<TimeTrigger><StartBoundary>2026-11-12T00:00:00</StartBoundary><Enabled>false</Enabled><Repetition><Interval>PT5M</Interval></Repetition></TimeTrigger>",
     "every PT5M (disabled)"),
])
def test_trigger_phrases(xml, phrase):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(f'<Triggers xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">{xml}</Triggers>')
    assert ht.trigger_phrase(ht._strip(root)[0]) == phrase


# ---- the command line


def _run(monkeypatch, capsys, argv, stdin=b""):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin)))
    rc = ht.main(argv)
    return rc, capsys.readouterr().out


def _sets():
    return [x for n, v in VALUES.items() for x in ("--set", f"{n}={v}")]


def test_compare_exits_0_when_the_same_1_on_a_difference_and_2_on_no_input(declared, monkeypatch, capsys):
    base = ["compare", "--declared", str(declared)] + _sets()
    rc, out = _run(monkeypatch, capsys, base, _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-8"))
    assert rc == 0 and out.endswith("the live tasks are the declared ones\n"), out
    rc, out = _run(monkeypatch, capsys, base, _tasks_doc(PING, DAILY_CHECK, STACK).encode("utf-8"))
    assert rc == 1 and "declared only  PGDT_SealBackups" in out
    rc, out = _run(monkeypatch, capsys, base, b"")
    assert rc == 2 and "no task list on the input" in out
    rc, out = _run(monkeypatch, capsys, base, b"ERROR: Access is denied.\r\n")
    assert rc == 2 and "not task XML" in out


def test_compare_reads_a_file_and_refuses_a_placeholder_with_no_value(declared, tmp_path, monkeypatch, capsys):
    f = tmp_path / "tasks.xml"
    f.write_bytes(b"\xff\xfe" + _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-16-le"))
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared), "--file", str(f)] + _sets())
    assert rc == 0, out
    sets = [x for n, v in VALUES.items() if n != "PGDT_DB_STACK_DIR" for x in ("--set", f"{n}={v}")]
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared), "--file", str(f)] + sets)
    assert rc == 2 and "${PGDT_DB_STACK_DIR} has no value here" in out


def test_a_host_setting_comes_from_the_host_env_file(declared, tmp_path, monkeypatch, capsys):
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_JOBS_CHECKOUT=[PGDT_JOBS_CHECKOUT]\nPGDT_LAB_DATABASE_DIR=[PGDT_DB_STACK_DIR]\nPGDT_LEGACY_TASK_PREFIX=LegacyStack_\n", encoding="utf-8")   # the retired name, read until the cut-over
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    for n in ("SystemRoot", "ProgramFiles", "PGDT_STATE_DIR"):
        monkeypatch.setenv(n, VALUES[n])
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared)], _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-8"))
    assert rc == 0, out


def test_render_escapes_quotes_and_dollars_and_resolves_nothing_itself(declared, monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_DailyCheck", "--declared", str(declared)])
    assert rc == 0
    assert ('-Argument "--headless `"$($env:SystemRoot)\\System32\\cmd.exe`" /c $($env:PGDT_STATE_DIR)\\operator\\pingwrap\\pw_daily_check.cmd"'
            in out), out
    assert '-Description "a sample check, `"daily`" at `$07:30"' in out
    assert "New-ScheduledTaskTrigger -Daily -At '07:30'" in out
    assert "-UserId $operator -LogonType Interactive -RunLevel Limited" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_SealBackups", "--declared", str(declared)])
    assert "-UserId 'NT AUTHORITY\\SYSTEM' -LogonType ServiceAccount -RunLevel Highest" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_StartLabStack", "--declared", str(declared)])
    assert "$hs['PGDT_DB_STACK_DIR'] = Get-HostSetting 'PGDT_DB_STACK_DIR'" in out and "$t.Delay = 'PT1M'" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_Absent", "--declared", str(declared)])
    assert rc == 2 and "is not a task, a WSL unit or a user-space host unit of" in out
    rc, out = _run(monkeypatch, capsys, ["render", "--declared", str(declared)])
    assert rc == 2


def test_a_disabled_task_renders_disabled(tmp_path):
    doc = yaml.safe_load(SAMPLE_DECLARED)
    assert not ht.render(ht.load(_written(tmp_path, doc)), ["PGDT_LivenessPing"]).splitlines()[-3].endswith(" -Disable")
    doc["tasks"]["PGDT_LivenessPing"]["enabled"] = False
    out = ht.render(ht.load(_written(tmp_path, doc)), ["PGDT_LivenessPing"])
    assert out.splitlines()[-3].endswith(" -Disable")


def _written(tmp_path, doc):
    p = tmp_path / "host_tasks.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return p


@pytest.mark.parametrize("change, message", [
    (lambda t: t.update(colour="red"), "unknown fields"),
    (lambda t: t.update(triggers=["daily at two"]), "triggers must be"),
    (lambda t: t.update(account="someone"), "neither a service account nor a role"),
    (lambda t: t.update(logon_type="Password"), "logon_type must be"),
    (lambda t: t.update(time_limit="3 hours"), "time_limit must be"),
    (lambda t: t.update(enabled="yes"), "`enabled` must be"),
])
def test_a_malformed_task_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(SAMPLE_DECLARED)
    change(doc["tasks"]["PGDT_LivenessPing"])
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


def test_a_task_outside_the_scope_is_refused(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text(SAMPLE_DECLARED.replace("  PGDT_StartLabStack:", "  Other_StartLabStack:"), encoding="utf-8")
    with pytest.raises(ValueError, match="none of the scope prefixes"):
        ht.load(p)


# ---- the WSL units: a sample timer, installed into a temporary home

SAMPLE_UNITS = """\
wsl_timers:
  sample twin:
    schedule: every 5 minutes
    command: orchestration/liveness_ping.py t0
    healthchecks: [t0]
    enabled: true
    units:
      pgdt-sample.service: |
        [Unit]
        Description=sample ping, state under ${PGDT_DAG_STATE_DIR}

        [Service]
        Type=oneshot
        WorkingDirectory=%h/pgdt/repo
        Environment=PGDT_STATE_DIR=${PGDT_DAG_STATE_DIR}
        ExecStart=%h/pgdt/repo/.venv/bin/python orchestration/liveness_ping.py t0
        ExecStopPost=/bin/sh -c 'echo "$SERVICE_RESULT"'
      pgdt-sample.timer: |
        [Timer]
        OnUnitActiveSec=5min

        [Install]
        WantedBy=timers.target
"""
STATE = "[wsl-state]"


@pytest.fixture
def with_units(tmp_path):
    p = tmp_path / "host_tasks.yaml"
    p.write_text(SAMPLE_DECLARED + SAMPLE_UNITS, encoding="utf-8")
    return p


def _install(home, declared_path, skip=(), link_timer=True):
    """The sample's units as render resolves them, written under `home`; the timer linked in timers.target.wants (a plain file here)."""
    folder = home.joinpath(*ht.UNIT_DIR)
    (folder / ht.UNIT_WANTS).mkdir(parents=True, exist_ok=True)
    for unit, (_, text) in ht.units(ht.load(declared_path)).items():
        if unit not in skip:
            (folder / unit).write_bytes(text.replace("${PGDT_DAG_STATE_DIR}", STATE).encode("ascii"))
    if link_timer:
        (folder / ht.UNIT_WANTS / "pgdt-sample.timer").write_text("", encoding="ascii")
    return folder


def _unit_sets(home):
    return _sets() + ["--set", f"{ht.WSL_HOME_SETTING}={home}", "--set", f"PGDT_DAG_STATE_DIR={STATE}"]


def test_installed_units_as_declared_compare_the_same(with_units, tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    folder = _install(home, with_units)
    (folder / "pgdt-sample.service.before_ping").write_text("an old copy", encoding="ascii")      # a saved copy is not a unit
    (folder / "other.service").write_text("not ours", encoding="ascii")
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_units)] + _unit_sets(home), _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-8"))
    assert rc == 0, out
    assert "same           unit pgdt-sample.service\nsame           unit pgdt-sample.timer\n" in out
    assert out.endswith("the live tasks and WSL units are the declared ones\n")


@pytest.mark.parametrize("plant, expected", [
    (lambda f: (f / "pgdt-sample.service").write_bytes((f / "pgdt-sample.service").read_bytes().replace(b"Type=oneshot", b"Type=simple")),
     "differs        unit pgdt-sample.service: text: line 5 declared 'Type=oneshot', live 'Type=simple'"),
    (lambda f: (f / "pgdt-sample.service").write_bytes((f / "pgdt-sample.service").read_bytes().replace(b"\n", b"\r\n")),
     "differs        unit pgdt-sample.service: text: the line ends differ"),
    (lambda f: (f / "pgdt-sample.service").unlink(), "declared only  unit pgdt-sample.service (not installed)"),
    (lambda f: (f / ht.UNIT_WANTS / "pgdt-sample.timer").unlink(), "differs        unit pgdt-sample.timer: enabled declared true, live false"),
    (lambda f: (f / "pgdt-extra.timer").write_text("[Timer]\n"), "live only      unit pgdt-extra.timer (not in conf/deploy/host_tasks.yaml)"),
])
def test_each_planted_unit_difference_is_reported(with_units, tmp_path, monkeypatch, capsys, plant, expected):
    home = tmp_path / "home"
    plant(_install(home, with_units))
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_units)] + _unit_sets(home), _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-8"))
    assert rc == 1 and expected in out.splitlines(), out
    assert out.endswith("the live tasks and WSL units differ from the declared ones\n")


def _no_settings(monkeypatch, tmp_path):
    """No host setting from this machine: an empty host env file, and none of the names in the environment."""
    empty = tmp_path / "empty_host.env"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(empty))
    for name in (ht.WSL_HOME_SETTING, "PGDT_DAG_STATE_DIR"):
        monkeypatch.delenv(name, raising=False)


def test_units_that_cannot_be_read_or_resolved_stop_the_comparison(with_units, tmp_path, monkeypatch, capsys):
    _no_settings(monkeypatch, tmp_path)
    xml = _tasks_doc(PING, DAILY_CHECK, SEAL, STACK).encode("utf-8")
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_units)] + _unit_sets(tmp_path / "nowhere"), xml)
    assert rc == 2 and "same           PGDT_LivenessPing" in out and "cannot compare the WSL units: the WSL units cannot be read" in out
    home = tmp_path / "home"
    _install(home, with_units)
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_units)] + _sets() + ["--set", f"{ht.WSL_HOME_SETTING}={home}"], xml)
    # on Windows the WSL account's host env file under the home is missing; inside WSL the account's own settings are empty
    assert rc == 2 and ("WSL account's host env file" in out or "${PGDT_DAG_STATE_DIR} has no value for the WSL account" in out), out


def test_on_windows_a_unit_placeholder_comes_from_the_wsl_accounts_host_env_file_only(tmp_path):
    empty = tmp_path / "windows_host.env"
    empty.write_text("", encoding="utf-8")
    environ = {"PGDT_HOST_ENV": str(empty), "PGDT_DAG_STATE_DIR": "[the Windows account's value]"}
    with pytest.raises(ht.Unresolved, match=re.escape("${PGDT_WSL_HOME} has no value here")):
        ht.wsl_home(environ=environ, nt=True)
    assert ht.wsl_home(environ=environ, nt=False) == pathlib.Path.home()
    home = tmp_path / "home"
    home.joinpath(*ht.UNIT_HOST_ENV).parent.mkdir(parents=True)
    home.joinpath(*ht.UNIT_HOST_ENV).write_text("﻿PGDT_DAG_STATE_DIR=[wsl-state]/   # the state folder\n", encoding="utf-8")
    value = ht.wsl_resolver({ht.WSL_HOME_SETTING: str(home)}, environ=environ, nt=True)
    assert value("PGDT_DAG_STATE_DIR") == "[wsl-state]"
    with pytest.raises(ht.Unresolved, match="has no value for the WSL account"):
        value("DT_PUB_BACKUP_DIR")


def test_render_prints_a_units_text_and_the_installer_of_them_all(with_units, tmp_path, monkeypatch, capsys):
    _no_settings(monkeypatch, tmp_path)
    sets = ["--set", f"PGDT_DAG_STATE_DIR={STATE}"]
    rc, out = _run(monkeypatch, capsys, ["render", "pgdt-sample.service", "--declared", str(with_units)] + sets)
    want = ht.units(ht.load(with_units))["pgdt-sample.service"][1].replace("${PGDT_DAG_STATE_DIR}", STATE)
    assert rc == 0 and out == want and "$SERVICE_RESULT" in out
    rc, out = _run(monkeypatch, capsys, ["render", "--units", "--declared", str(with_units)] + sets)
    assert rc == 0 and out.startswith("# Printed by governance/host_tasks.py render --units")
    bodies = re.findall(r"<<'PGDT_UNIT_END'\n(.*?)\nPGDT_UNIT_END\n", out, re.S)
    assert [b + "\n" for b in bodies] == [want, ht.units(ht.load(with_units))["pgdt-sample.timer"][1]]
    assert out.index('cp -p "$dir/pgdt-sample.service" "$dir/pgdt-sample.service.before_$stamp"') < out.index('cat > "$dir/pgdt-sample.service"')
    assert out.rstrip().splitlines()[-2] == "systemctl --user daemon-reload"
    assert not re.search(r"systemctl --user (enable|disable|start|stop|restart)", out)
    rc, out = _run(monkeypatch, capsys, ["render", "pgdt-sample.service", "--declared", str(with_units)])
    assert rc == 2 and out == "", out                         # the reason goes to stderr: no WSL home on Windows, no value inside WSL
    rc, out = _run(monkeypatch, capsys, ["render", "--units", "--all", "--declared", str(with_units)])
    assert rc == 2


@pytest.mark.parametrize("change, message", [
    (lambda t: t.update(colour="red"), "unknown fields"),
    (lambda t: t.pop("enabled"), "`enabled` must be true or false"),
    (lambda t: t["units"].pop("pgdt-sample.timer"), "a .timer among them"),
    (lambda t: t["units"].update({"sample.service": "[Unit]\n"}), "is not named pgdt-"),
    (lambda t: t["units"].update({"pgdt-sample.service": "[Unit]\r\nDescription=x\r\n"}), "LF line ends"),
    (lambda t: t["units"].update({"pgdt-sample.service": "WorkingDirectory=${USERPROFILE}\n"}), "which are not host settings"),
])
def test_a_malformed_wsl_timer_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(SAMPLE_DECLARED + SAMPLE_UNITS)
    change(doc["wsl_timers"]["sample twin"])
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


def test_render_prints_a_user_host_unit_as_declared_and_compare_and_the_wsl_forms_leave_it_out(monkeypatch, capsys):
    """The user-space host's units (RUNBOOK, "A user-space host (no sudo)"): orchestration/host/install_user_env.sh reads each through
    `render <unit>`, with no host setting at hand; none of them is a WSL unit, so neither render --units, --system-units nor compare names it."""
    d = ht.load(DECLARED)
    host_units = ht.user_host_units(d)
    assert host_units and not set(host_units) & set(ht.units(d))
    for unit, (_, text) in host_units.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
        assert not ht.PLACEHOLDER.search(text)


@pytest.mark.parametrize("change, message", [
    (lambda t: t["units"].update({"pgdt-sample-host.service": "[Service]\nWorkingDirectory=${PGDT_DAG_STATE_DIR}\n"}), "names a placeholder"),
    (lambda t: t.pop("schedule"), "needs a schedule, a command and a list of healthchecks"),
    (lambda t: t["units"].pop("pgdt-sample-host.timer"), "a .timer among them"),
])
def test_a_malformed_user_host_timer_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(SAMPLE_DECLARED)
    timer = {"schedule": "daily", "command": "a sample", "healthchecks": [], "enabled": True,
             "units": {"pgdt-sample-host.service": "[Service]\nType=oneshot\n", "pgdt-sample-host.timer": "[Timer]\nOnCalendar=daily\n"}}
    doc[ht.USER_HOST_SECTION] = {"sample host timer": timer}
    p = tmp_path / "good.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert list(ht.user_host_units(ht.load(p))) == ["pgdt-sample-host.service", "pgdt-sample-host.timer"]
    change(timer)
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


def test_render_prints_the_docker_hygiene_units_dockers_own_prune_with_no_volume(monkeypatch, capsys):
    """Docker hygiene is Docker Engine's native prune, run by a systemd user timer on every role (#879): the units render as declared, no
    command reaches a volume or a container, and the image prune is never --all, so only dangling images are in reach and no tagged image,
    a recorded one among them (RUNBOOK, "Images are built once per merge"), is ever removed."""
    d = ht.load(DECLARED)
    units = d[ht.USER_HOST_SECTION]["Docker hygiene"]["units"]
    assert list(units) == ["pgdt-docker-hygiene.service", "pgdt-docker-hygiene.timer"]
    for unit, text in units.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
        assert "--volumes" not in out and "volume" not in out.lower(), unit
    service = units["pgdt-docker-hygiene.service"]
    runs = [line.split("=", 1)[1] for line in service.splitlines() if line.startswith("ExecStart=")]
    assert runs == ["%h/bin/docker image prune --force --filter until=24h --filter label!=org.opencontainers.image.revision",
                    "%h/bin/docker buildx prune --force --max-used-space 20gb"]
    for run in runs:                                                             # dangling only: neither spelling of --all, on any command
        assert not {"--all", "-a"} & set(run.split()), run
    assert "orchestration" not in service and "system prune" not in service
    assert not [r for r in runs if re.search(r"\bcontainers?\b", r)]             # no container command (the OCI label is not one)
    row = next(line for line in (ROOT / "RUNBOOK.md").read_text(encoding="utf-8").splitlines() if line.startswith("| `pgdt-docker-hygiene.timer` |"))
    for run in runs:                                                             # RUNBOOK's timer table names the very commands the unit runs
        assert run.replace("%h/bin/docker ", "docker ") in row, run
    for role in ht.HOST_ROLES:
        assert "pgdt-docker-hygiene.timer" in ht.enabled_host_timers(d, role), role


def test_render_prints_a_service_account_unit_as_declared_and_the_role_svc_enables_the_housekeeping_timers_and_the_backups(monkeypatch, capsys):
    """The data platform account pgdt-svc's units (to-do E13), read by install_user_env.sh --role svc as the user account's are. Its role has the
    housekeeping timers of user_host_timers, then svc_host_timers, the three backups enabled and the restore drill written disabled, then
    svc_host_services. Airflow and MLflow run there alone: the WSL host declares no unit of theirs (decision 0070)."""
    d = ht.load(DECLARED)
    svc = ht.user_host_units(d, "svc")
    assert list(svc)[:4] == list(ht.user_host_units(d, "user"))[:4]
    assert {"pgdt-db.service", "pgdt-airflow-db.service", "pgdt-airflow.service", "pgdt-mlflow.service"} <= set(svc)
    for unit, (_, text) in svc.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
    assert not set(svc) & set(ht.units(d))                                      # no WSL unit of Airflow or MLflow
    assert ht.enabled_host_timers(d, "user") == ["pgdt-docker-hygiene.timer", "pgdt-disk-budget.timer"]
    assert ht.enabled_host_timers(d, "svc") == ht.enabled_host_timers(d, "user") + ["pgdt-warehouse-backup.timer", "pgdt-airflow-db-backup.timer",
                                                                                   "pgdt-offsite-backup.timer"]
    assert {name: t["enabled"] for name, t in d[ht.SVC_HOST_SECTION].items()} == {
        "warehouse backup": True, "Airflow database backup": True, "off-site copy": True, "warehouse PITR full": False,
        "warehouse PITR differential": False, "warehouse PITR incremental": False, "warehouse PITR check": False, "restore drill": False,
        "Airflow database restic backup": False, "restic check": False, "restic restore drill": False, "off-site copy check": False}
    assert set(ht.user_host_units(d, None)) == set(ht.user_host_units(d, "user")) | set(svc) | set(ht.user_host_units(d, "prd"))


def test_the_role_prd_has_the_housekeeping_timers_then_its_backups_and_its_five_services(monkeypatch, capsys):
    """The production account pgdt-prd (to-do E21b), read by install_user_env.sh --role prd as the other accounts' are: user_host_timers, then
    prd_host_timers (the Keycloak, publication and off-site backups enabled, the availability ping and the restore drill written disabled), then
    prd_host_services.
    Every one of its own units is named pgdt-prd-*, so no unit of another account's role is installed or replaced by it."""
    d = ht.load(DECLARED)
    prd = ht.user_host_units(d, "prd")
    housekeeping = list(d[ht.USER_HOST_SECTION]["Docker hygiene"]["units"]) + list(d[ht.USER_HOST_SECTION]["disk budget"]["units"])
    assert list(prd)[:4] == housekeeping
    own = list(prd)[4:]
    assert own and all(u.startswith("pgdt-prd-") for u in own)
    assert not set(own) & (set(ht.user_host_units(d, "user")) | set(ht.user_host_units(d, "svc")))
    assert {"pgdt-prd-pubdb.service", "pgdt-prd-api.service", "pgdt-prd-web.service", "pgdt-prd-kcdb.service", "pgdt-prd-keycloak.service"} <= set(prd)
    for unit, (_, text) in prd.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
        assert "127.0.0.1" not in text and "--publish 127." not in text, unit                  # nothing of production listens on the loopback
    assert ht.enabled_host_timers(d, "prd") == ht.enabled_host_timers(d, "user") + ["pgdt-prd-keycloak-backup.timer", "pgdt-prd-pub-backup.timer",
                                                                                   "pgdt-prd-offsite-backup.timer", "pgdt-prd-check-results.timer"]
    assert {name: t["enabled"] for name, t in d[ht.PRD_HOST_SECTION].items()} == {
        "Keycloak backup": True, "publication backup": True, "off-site copy": True, "check results": True, "availability ping": False,
        "restore drill": False, "off-site restore drill": False, "quarantine expiry": False, "Keycloak restic backup": False,
        "publication restic backup": False, "restic check": False}
    for name, twin in (("Keycloak backup", "Keycloak backup"), ("publication backup", "publication backup"), ("off-site copy", "off-site copy")):
        when = [ln for u, x in d[ht.PRD_HOST_SECTION][name]["units"].items() if u.endswith(".timer") for ln in x.splitlines() if ln.startswith("OnCalendar=")]
        twin_when = [ln for u, x in d["wsl_timers"][twin]["units"].items() if u.endswith(".timer") for ln in x.splitlines() if ln.startswith("OnCalendar=")]
        assert when == twin_when, name                                                          # each at its WSL twin's time


def test_the_prd_backups_run_this_repositorys_scripts_against_the_production_containers():
    d = ht.load(DECLARED)
    units = ht.user_host_units(d, "prd")
    kc = units["pgdt-prd-keycloak-backup.service"][1]
    pub = units["pgdt-prd-pub-backup.service"][1]
    off = units["pgdt-prd-offsite-backup.service"][1]
    ping = units["pgdt-prd-availability-ping.service"][1]
    assert "db/archive_keycloak.py prd --log %h/pgdt/logs/archive_keycloak.log" in kc and "--healthcheck" not in kc
    assert "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in pub and "--name pgdt_pub_prd " in units["pgdt-prd-pubdb.service"][1]
    assert "db/archive_warehouse.py offsite --log %h/pgdt/logs/archive_offsite.log" in off
    assert "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in ping and "orchestration/availability_ping.py" in ping
    for text in (kc, pub, off, ping):
        for script in ht.unit_scripts(text):
            assert (ROOT / script).is_file(), script
        assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in text
    readers = {"DT_PUB_CONTAINER": ROOT / "db" / "pub" / "apply_pub.py", "PGDT_MEMBERS_ORIGIN": ROOT / "orchestration" / "availability_ping.py"}
    for name, reader in readers.items():                                                     # each name a unit sets is one the code reads
        assert f'"{name}"' in reader.read_text(encoding="utf-8"), name
    for text in (pub, ping):
        assert set(ht.unit_environment(text)) <= {"DOCKER_HOST", *readers}
    # #468: the site listens only on its bind address, so the probe connects there with the origin's name (as staging_deploy's probe does)
    assert 'PGDT_MEMBERS_CONNECT="$$(pgdt_setting PGDT_MEMBERS_SITE_ADDRESS)" exec ' in ping
    assert '"PGDT_MEMBERS_CONNECT"' in readers["PGDT_MEMBERS_ORIGIN"].read_text(encoding="utf-8")
    assert "PGDT_MEMBERS_SITE_ADDRESS" in (ROOT / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")


def test_the_prd_restore_drill_runs_both_drills_against_the_production_containers_monthly_and_is_written_disabled():
    """To-do E24: the drill of the Keycloak archive, then of the publication database's, against the containers the backups read; declared disabled
    until the Lead has run it once by hand, as svc's restore drill was declared before its script."""
    d = ht.load(DECLARED)
    entry = d[ht.PRD_HOST_SECTION]["restore drill"]
    assert entry["enabled"] is False and "pgdt-prd-restore-drill.timer" not in ht.enabled_host_timers(d, "prd")
    units = ht.user_host_units(d, "prd")
    service, timer = units["pgdt-prd-restore-drill.service"][1], units["pgdt-prd-restore-drill.timer"][1]
    assert [ln for ln in service.splitlines() if ln.startswith("ExecStart=")] == [
        "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --keycloak prd", "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py",
        "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --restic keycloak",
        "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --restic pub"]
    assert ht.unit_scripts(service) == ["db/pub/restore_drill.py"] and (ROOT / "db" / "pub" / "restore_drill.py").is_file()
    assert ht.unit_environment(service) == ["DOCKER_HOST", "DT_PUB_CONTAINER"] and "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in service
    assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in service and "Type=oneshot\n" in service and "Nice=" not in service
    assert "OnCalendar=Sun *-*-01..07 06:00:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer


def test_the_prd_off_site_restore_drill_downloads_the_recent_copies_with_rclone_and_restores_them_with_the_drill():
    """#486: a copy that came back from the remote is restored. rclone sync reads the remote and writes only the unit's cache folder (so it
    holds in the append-only mode), one folder per kind the production account copies; the archive drills then read those folders as their
    backup folders. Written disabled until the Lead has run it once by hand; the second Sunday keeps it off the local drill's."""
    d = ht.load(DECLARED)
    entry = d[ht.PRD_HOST_SECTION]["off-site restore drill"]
    assert entry["enabled"] is False and entry["healthchecks"] == []
    assert "pgdt-prd-offsite-drill.timer" not in ht.enabled_host_timers(d, "prd")
    units = ht.user_host_units(d, "prd")
    service, timer = units["pgdt-prd-offsite-drill.service"][1], units["pgdt-prd-offsite-drill.timer"][1]
    runs = [ln.split("=", 1)[1] for ln in service.splitlines() if ln.startswith("ExecStart=")]
    assert len(runs) == 4
    for kind, run in zip(("keycloak", "pub"), runs[:2], strict=True):
        assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and " exec rclone --config " in run, kind
        for setting in ("PGDT_RCLONE_CONFIG_FILE", "PGDT_OFFSITE_REMOTE", "PGDT_OFFSITE_FOLDER"):
            assert f"pgdt_setting {setting})" in run and f":?{setting} is not set}}" in run, (kind, setting)   # an unset setting stops the run
        assert run.count("rclone ") == 1 and 'is not set}" sync "$${r:?' in run, kind            # one rclone command, sync from the remote
        assert run.endswith(f'/{kind}" %C/pgdt-prd-offsite-drill/{kind} --max-age 3d --delete-excluded\''), kind
    assert runs[2:] == ["%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --keycloak prd", "%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py"]
    assert ht.unit_scripts(service) == ["db/pub/restore_drill.py"]
    assert ht.unit_environment(service) == ["DOCKER_HOST", "DT_PUB_CONTAINER", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR"]
    assert "Environment=DT_PUB_BACKUP_DIR=%C/pgdt-prd-offsite-drill/pub\n" in service
    assert "Environment=DT_KEYCLOAK_BACKUP_DIR=%C/pgdt-prd-offsite-drill/keycloak\n" in service
    assert "CacheDirectory=pgdt-prd-offsite-drill\n" in service and "Type=oneshot\n" in service and "Wants=network-online.target\n" in service
    restore_drill = (ROOT / "db" / "pub" / "restore_drill.py").read_text(encoding="utf-8")
    assert "paths.setting(akc.DIR_SETTING)" in restore_drill and "paths.setting(ap.DIR_SETTING)" in restore_drill   # the folders the drills read
    assert "OnCalendar=Sun *-*-08..14 06:00:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer


def _svc_offsite_check():
    units = ht.user_host_units(ht.load(DECLARED), "svc")
    return units["pgdt-offsite-check.service"][1], units["pgdt-offsite-check.timer"][1]


def test_the_svc_off_site_copy_check_downloads_the_recent_warehouse_and_airflow_copies_and_opens_each_newest_with_the_key():
    """#486: the kinds pgdt-svc copies off site come back from the remote and open with the key. rclone sync reads the remote and writes
    only the unit's cache folder (so it holds in the append-only mode); 7zz t then opens the newest copy of each kind. Written disabled
    until the Lead has run it once by hand; the second Saturday keeps it off the restic drill (first Saturday) and the Sunday units."""
    d = ht.load(DECLARED)
    entry = d[ht.SVC_HOST_SECTION]["off-site copy check"]
    assert entry["enabled"] is False and entry["healthchecks"] == []
    assert "pgdt-offsite-check.timer" not in ht.enabled_host_timers(d, "svc")
    service, timer = _svc_offsite_check()
    runs = [ln.split("=", 1)[1] for ln in service.splitlines() if ln.startswith("ExecStart=")]
    assert len(runs) == 4
    for kind, run in zip(("warehouse", "airflow"), runs[:2], strict=True):
        assert run.startswith("/bin/bash -c '. conf/deploy/host_env.sh; ") and " exec rclone --config " in run, kind
        for setting in ("PGDT_RCLONE_CONFIG_FILE", "PGDT_OFFSITE_REMOTE", "PGDT_OFFSITE_FOLDER"):
            assert f"pgdt_setting {setting})" in run and f":?{setting} is not set}}" in run, (kind, setting)   # an unset setting stops the run
        assert run.count("rclone ") == 1 and 'is not set}" sync "$${r:?' in run, kind            # one rclone command, sync from the remote
        assert run.endswith(f'/{kind}" %C/pgdt-offsite-check/{kind} --max-age 3d --delete-excluded\''), kind
    for kind, run in zip(("warehouse", "airflow"), runs[2:], strict=True):
        assert f"%C/pgdt-offsite-check/{kind}/*.7z" in run and run.count("7zz ") == 1 and "7zz t " in run, kind
        assert " -p" not in run and "db/archive_warehouse.py --print-key | 7zz t " in run, kind     # the key on 7-Zip's standard input only
        assert "sed " not in run and "BACKUP_ENCRYPT_PASSWORD" not in run, kind                    # read by the backups' own parser (#486)
        assert run.count(" %h/pgdt/repo/.venv/bin/python ") == 1, kind                             # the interpreter of the other units
    assert ht.unit_scripts(service) == ["db/archive_warehouse.py"] and ht.unit_environment(service) == ["DOCKER_HOST"]
    assert "WorkingDirectory=%h/pgdt/repo\n" in service                                             # where db/archive_warehouse.py resolves
    assert "CacheDirectory=pgdt-offsite-check\n" in service and "Type=oneshot\n" in service and "Wants=network-online.target\n" in service
    assert "OnCalendar=Sat *-*-08..14 06:00:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer
    assert "pgdt-offsite-check.service pgdt-offsite-check.timer" in (ROOT / "orchestration" / "host" / "install_user_env.sh").read_text(encoding="utf-8")


def _run_svc_open_test(tmp_path, env_bytes, archives=True, key_file=True):
    """The warehouse open test's shell as systemd hands it to bash ($$ is $, %C the cache folder, the unit's interpreter this test's), run
    against a stand-in 7zz that records its arguments and standard input and accepts only the key `s3cret key`. Returns the completed
    process and the folder the stand-in recorded into."""
    run = [ln.split("=", 1)[1] for ln in _svc_offsite_check()[0].splitlines() if ln.startswith("ExecStart=")][2]
    assert run.startswith("/bin/bash -c '") and run.endswith("'")
    cache, fake, seen = tmp_path / "cache", tmp_path / "bin", tmp_path / "seen"
    script = (run[len("/bin/bash -c '"):-1].replace("$$", "$").replace("%C", str(cache))
              .replace("%h/pgdt/repo/.venv/bin/python", sys.executable))
    (cache / "pgdt-offsite-check" / "warehouse").mkdir(parents=True)
    fake.mkdir()
    seen.mkdir()
    (fake / "7zz").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{seen}/args"\ncat > "{seen}/stdin"\n[ "$(cat "{seen}/stdin")" = "s3cret key" ]\n',
                              encoding="utf-8")
    (fake / "7zz").chmod(0o755)
    env_file = tmp_path / "lab.env"
    env_file.write_bytes(env_bytes)
    if archives:
        for stamp in ("20261212_020000", "20261213_020000"):
            (cache / "pgdt-offsite-check" / "warehouse" / f"lab_database_{stamp}.7z").write_bytes(b"7z")
    env = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path), "PGDT_HOST_ENV": str(tmp_path / "absent.env")}
    if key_file:
        env["PGDT_BACKUP_ENV_FILE"] = str(env_file)
    return subprocess.run(["bash", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60), seen


@pytest.mark.skipif(sys.platform == "win32", reason="the unit's shell runs on the Linux host")
@pytest.mark.parametrize("case", ["newest", "none", "bad key", "no key file"])
def test_the_svc_off_site_copy_check_opens_the_newest_copy_with_the_key_on_standard_input_and_fails_by_name(tmp_path, case):
    """The newest archive by its stamp, the key trimmed as the backups' .env reader trims it, and a failure for an empty folder (7zz never
    called), a key 7-Zip refuses, or no key file (the reader fails, so 7zz gets no key and the pipeline fails)."""
    r, seen = _run_svc_open_test(tmp_path, b"POSTGRES_DB=lab_database\r\n" + (b"BACKUP_ENCRYPT_PASSWORD=  wrong  \r\n" if case == "bad key" else
                                                                             b"BACKUP_ENCRYPT_PASSWORD=  s3cret key \r\n"),
                                 archives=case != "none", key_file=case != "no key file")
    if case == "newest":
        assert r.returncode == 0, r.stderr
        assert (seen / "args").read_text().splitlines() == ["t", str(seen.parent / "cache" / "pgdt-offsite-check" / "warehouse" / "lab_database_20261213_020000.7z")]
        assert (seen / "stdin").read_text() == "s3cret key\n"
        return
    assert r.returncode != 0
    if case == "bad key":
        assert (seen / "stdin").read_text() == "wrong\n"
    elif case == "none":
        assert not (seen / "args").exists()
        assert "warehouse: no copy of the last 3 days came back from the remote" in r.stdout
    else:
        assert (seen / "stdin").read_text() == "" and "PGDT_BACKUP_ENV_FILE is not set" in r.stderr


# The three .env forms where the sed pipeline the unit used before #486 and read_env disagreed: spaces around `=` (sed gave nothing), a
# UTF-8 byte order mark before the key on the first line (sed's ^ did not match), and two key lines (sed gave both; 7-Zip read the first).
DISAGREED = {"spaces around =": b"POSTGRES_DB=lab_database\nBACKUP_ENCRYPT_PASSWORD = s3cret key\n",
             "byte order mark": b"\xef\xbb\xbfBACKUP_ENCRYPT_PASSWORD=s3cret key\nPOSTGRES_DB=lab_database\n",
             "two key lines": b"BACKUP_ENCRYPT_PASSWORD=an old key\nPOSTGRES_DB=lab_database\nBACKUP_ENCRYPT_PASSWORD=s3cret key\n"}


@pytest.mark.skipif(sys.platform == "win32", reason="the unit's shell runs on the Linux host")
@pytest.mark.parametrize("case", sorted(DISAGREED))
def test_the_svc_off_site_copy_check_hands_7zip_the_key_read_env_reads(tmp_path, monkeypatch, case):
    """#486: the open test takes the key through the backups' own parser, so 7-Zip gets the key the archive was encrypted with."""
    monkeypatch.syspath_prepend(str(ROOT / "db"))
    import archive_warehouse

    r, seen = _run_svc_open_test(tmp_path, DISAGREED[case])
    assert r.returncode == 0, r.stderr
    assert (seen / "stdin").read_text() == archive_warehouse.read_env(tmp_path / "lab.env")[archive_warehouse.KEY_NAME] + "\n" == "s3cret key\n"


def test_the_prd_check_results_restore_check_its_own_database_then_load_its_rows_and_the_landing_folder_in_order():
    """#494: the account that owns the publication database is its only writer. Daily at 04:30, after the 02:50 backup and pgdt_check_results
    (04:00, ends by 04:24): the restore check against the source's own key numbers, its rows loaded even when it failed, then every file of the
    landing folder, then the restore check's exit code judged; the start and end pings of its own check, nothing published."""
    d = ht.load(DECLARED)
    entry = d[ht.PRD_HOST_SECTION]["check results"]
    assert entry["enabled"] is True and entry["healthchecks"] == ["check-results-prd"]
    assert "db/pub/restore_check.py " in entry["command"] and "--results-jsonl" in entry["command"]    # what check_result.schedule_of() matches
    units = ht.user_host_units(d, "prd")
    service, timer = units["pgdt-prd-check-results.service"][1], units["pgdt-prd-check-results.timer"][1]
    assert "OnCalendar=*-*-* 04:30:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer
    assert ht.unit_environment(service) == ["DOCKER_HOST", "DT_PUB_CONTAINER"] and "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in service
    assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in service and "Type=oneshot\n" in service
    assert "RuntimeDirectory=pgdt-prd-check-results\n" in service
    assert ht.unit_scripts(service) == ["orchestration/liveness_ping.py", "db/pub/restore_check.py", "db/pub/load_check_results.py"]
    assert all((ROOT / s).is_file() for s in ht.unit_scripts(service))
    pre = [ln for ln in service.splitlines() if ln.startswith("ExecStartPre=")]
    assert pre == ["ExecStartPre=-%h/pgdt/repo/.venv/bin/python orchestration/liveness_ping.py check-results-prd start"]
    check, load, intake, judge = [ln for ln in service.splitlines() if ln.startswith("ExecStart=")]
    assert "restore_check.py --key-numbers source --results-jsonl %t/pgdt-prd-check-results/restore.jsonl; echo $$? > " in check   # never stops the unit
    assert "if [ -s %t/pgdt-prd-check-results/restore.jsonl ]; then ALLOW_DB_WRITE=1 " in load and "--apply" in load
    assert "pgdt_setting PGDT_CHECK_LANDING_DIR" in intake and '"$$d"/*.jsonl' in intake and "PGDT_CHECK_LANDING_DIR" in intake.split("exit 1")[0]
    assert "load_check_results.py \"$$@\" --apply" in intake
    assert "restore.rc" in judge and "exit 1" in judge
    assert "check-results-prd fail" in service and '"$SERVICE_RESULT" = success' in service
    assert "PGDT_CHECK_LANDING_DIR" in (ROOT / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")


def test_the_prd_quarantine_expiry_timer_renders_and_is_declared_disabled(monkeypatch, capsys):
    """Decision 0055: the retention rule of the quarantine volumes, daily 05:30 Tokyo time, written disabled with no Healthchecks check and in no role's list."""
    d = ht.load(DECLARED)
    entry = d[ht.PRD_HOST_SECTION]["quarantine expiry"]
    assert entry["enabled"] is False and entry["healthchecks"] == []
    assert "pgdt-prd-quarantine-expiry.timer" not in ht.enabled_host_timers(d, "prd")
    assert set(entry["units"]) == {"pgdt-prd-quarantine-expiry.service", "pgdt-prd-quarantine-expiry.timer"}
    for unit, text in entry["units"].items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
    service, timer = entry["units"]["pgdt-prd-quarantine-expiry.service"], entry["units"]["pgdt-prd-quarantine-expiry.timer"]
    assert "conf/deploy/staging_deploy.py expire --environment production --apply" in service and "WorkingDirectory=%h/pgdt/repo\n" in service
    assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in service and "Type=oneshot\n" in service
    assert "OnCalendar=*-*-* 05:30:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer
    assert (ROOT / "conf" / "deploy" / "staging_deploy.py").is_file()


def test_the_svc_pitr_timers_and_the_monthly_drill_are_rendered_and_declared_disabled(monkeypatch, capsys):
    """Decision 0062: the four pgBackRest timers and the restore drill of pgdt-svc are written disabled; the Lead enables them. The check unit
    and the drill ping their own Healthchecks check; the full, diff and incr backups ping none, their outcome judged by the check unit's
    freshness judge. Each unit renders as declared."""
    d = ht.load(DECLARED)
    section = d[ht.SVC_HOST_SECTION]
    names = {"warehouse PITR full": [], "warehouse PITR differential": [], "warehouse PITR incremental": [],
             "warehouse PITR check": ["warehouse-pitr-check-svc"], "restore drill": ["restore-drill-svc"]}
    units = ht.user_host_units(d, "svc")
    for name, checks in names.items():
        assert section[name]["enabled"] is False and section[name]["healthchecks"] == checks, name
        for unit in section[name]["units"]:
            assert unit in units
            rc, out = _run(monkeypatch, capsys, ["render", unit])
            assert rc == 0 and out == section[name]["units"][unit], unit
    assert not [t for t in ht.enabled_host_timers(d, "svc") if "pitr" in t or "restore-drill" in t]
    drill = section["restore drill"]["units"]
    assert "OnCalendar=Sun *-*-01..07 06:00:00 Asia/Tokyo\n" in drill["pgdt-restore-drill.timer"] and "Nice=" not in drill["pgdt-restore-drill.service"]
    assert "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db\n" in drill["pgdt-restore-drill.service"]
    assert "TimeoutStartSec=8h\n" in drill["pgdt-restore-drill.service"]


def test_the_metrics_store_its_gateway_collector_and_grafana_are_the_role_svcs_last_services_and_render_as_declared(monkeypatch, capsys):
    """Decision 0058 (E28 slices 1 and 2): the units pgdt-prometheus, pgdt-otelcol and pgdt-grafana, of pgdt-svc alone, written and never enabled by the installer
    (a service of a services section has no `enabled`: RUNBOOK, "Observability on ESI (decision 0058)", enables them by hand). Their
    configuration is conf/observability/, read from the clone; tests/unit/test_observability_config.py holds its content."""
    d = ht.load(DECLARED)
    svc = ht.user_host_units(d, "svc")
    store = ["pgdt-prometheus.service", "pgdt-otelcol.service", "pgdt-grafana.service"]
    assert list(svc)[-6:] == store + ["pgdt-alert-github.service", "pgdt-alertmanager.service",     # then the alert containers (decision 0076)
                                      "pgdt-svc-runner.service"]                                     # and the deploy runner (0073)
    for role in ("user", "prd"):
        assert not set(store) & set(ht.user_host_units(d, role)), role
    for name, unit in zip(("metrics store", "gateway collector", "diagnosis surface"), store, strict=True):
        assert set(d[ht.SVC_HOST_SERVICES][name]) == ht.SERVICE_FIELDS, name
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == d[ht.SVC_HOST_SERVICES][name]["units"][unit], unit
        for path in re.findall(r"%h/pgdt/repo/(conf/observability/[\w./-]+)", out):
            assert (ROOT / path).exists(), path
    assert "--config=%h/pgdt/repo/conf/observability/otelcol-gateway.yaml" in svc["pgdt-otelcol.service"][1]


@pytest.mark.parametrize("change, message", [
    (lambda d: d[ht.SVC_HOST_SECTION]["warehouse backup"]["units"].update(
        {"pgdt-warehouse-backup.service": "[Service]\nExecStart=${DT_BACKUP_DIR}/x\n"}), "names a placeholder"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["Airflow"]["units"].update({"pgdt-airflow.service": "[Service]\nWorkingDirectory=${PGDT_DAG_STATE_DIR}\n"}),
     "names a placeholder"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"]["units"].update({"pgdt-dev-db.service": "[Service]\nType=simple\n"}), "is declared twice"),
    (lambda d: d[ht.SVC_HOST_SECTION]["restore drill"].update(enabled="no"), "`enabled` must be true or false"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"].update(enabled=False), "needs exactly"),
])
def test_a_malformed_service_account_unit_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(DECLARED.read_text(encoding="utf-8"))
    change(doc)
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


# ---- the installed files: a sample task whose scripts are installed outside every checkout, held to the repository's copies

SAMPLE_FILES = """\
    installed_files:
      - installed: '${ProgramFiles}\\PGDT\\guardrails\\pw_seal_backups.ps1'
        repository: governance/guardrails/pw_seal_backups.ps1
      - installed: '${ProgramFiles}\\PGDT\\guardrails\\seal_backups.ps1'
        repository: governance/guardrails/seal_backups.ps1
"""


@pytest.fixture
def with_files(tmp_path):
    p = tmp_path / "host_tasks.yaml"
    seal = "        arguments: '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"${ProgramFiles}\\PGDT\\guardrails\\pw_seal_backups.ps1\"'\n"
    assert SAMPLE_DECLARED.count(seal) == 1
    p.write_text(SAMPLE_DECLARED.replace(seal, seal + SAMPLE_FILES), encoding="utf-8")
    return p


def _install_files(declared_path, program_files, skip=()):
    """Each declared installed file written where its path resolves with ProgramFiles at `program_files`, as the repository's bytes."""
    out = {}
    for _, installed, rel in ht.installed_files(ht.load(declared_path)):
        where = pathlib.Path(ht.expand(installed, lambda n: str(program_files)))
        if rel not in skip:
            where.parent.mkdir(parents=True, exist_ok=True)
            where.write_bytes((ROOT / rel).read_bytes())
        out[rel] = where
    return out


def _file_sets(program_files):
    return [x for n, v in VALUES.items() if n != "ProgramFiles" for x in ("--set", f"{n}={v}")] + ["--set", f"ProgramFiles={program_files}"]


def _live_at(program_files):
    """The sample task list with the seal task's wrapper under `program_files`, as its declared path resolves there."""
    return _tasks_doc(PING, DAILY_CHECK, SEAL.replace("[ProgramFiles]", str(program_files)), STACK).encode("utf-8")


def test_installed_files_as_in_the_repository_compare_the_same(with_files, tmp_path, monkeypatch, capsys):
    pf = tmp_path / "pf"
    _install_files(with_files, pf)
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_files)] + _file_sets(pf), _live_at(pf))
    assert rc == 0, out
    assert ("same           file governance/guardrails/pw_seal_backups.ps1 of PGDT_SealBackups\n"
            "same           file governance/guardrails/seal_backups.ps1 of PGDT_SealBackups\n") in out
    assert out.endswith("the live tasks and installed files are the declared ones\n")


@pytest.mark.parametrize("plant, expected", [
    (lambda f: f.write_bytes(f.read_bytes().replace(b"Get-Setting 'DT_SEAL_SOURCE_DIR'", b"'[a folder]'")),
     "declared \"$src = Get-Setting 'DT_SEAL_SOURCE_DIR'\", live \"$src = '[a folder]'\""),
    (lambda f: f.unlink(), "declared only  file governance/guardrails/seal_backups.ps1 of PGDT_SealBackups (not installed at "),
])
def test_each_planted_difference_of_an_installed_file_is_reported(with_files, tmp_path, monkeypatch, capsys, plant, expected):
    pf = tmp_path / "pf"
    plant(_install_files(with_files, pf)["governance/guardrails/seal_backups.ps1"])
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_files)] + _file_sets(pf), _live_at(pf))
    assert rc == 1, out
    line = next(x for x in out.splitlines() if "governance/guardrails/seal_backups.ps1" in x)
    assert expected in line and line.startswith(("differs        file", "declared only  file")), line
    assert "same           file governance/guardrails/pw_seal_backups.ps1 of PGDT_SealBackups" in out
    assert out.endswith("the live tasks and installed files differ from the declared ones\n")


def test_crlf_line_ends_alone_compare_the_same(with_files, tmp_path, monkeypatch, capsys):
    """A Windows checkout may write the scripts with CRLF; an installed copy that differs only so is the same script."""
    pf = tmp_path / "pf"
    f = _install_files(with_files, pf)["governance/guardrails/seal_backups.ps1"]
    f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    lines, same = ht.compare_files(ht.load(with_files), lambda n: str(pf))
    assert same and "same           file governance/guardrails/seal_backups.ps1 of PGDT_SealBackups" in lines, lines


def test_a_byte_order_mark_is_a_difference_and_an_unreadable_installed_file_stops_the_comparison(with_files, tmp_path, monkeypatch, capsys):
    pf = tmp_path / "pf"
    wrapper = _install_files(with_files, pf)["governance/guardrails/pw_seal_backups.ps1"]
    assert not wrapper.read_bytes().startswith(b"\xef\xbb\xbf")
    wrapper.write_bytes(b"\xef\xbb\xbf" + wrapper.read_bytes())
    lines, same = ht.compare_files(ht.load(with_files), lambda n: str(pf))
    assert not same and lines[0].startswith("differs        file governance/guardrails/pw_seal_backups.ps1 of PGDT_SealBackups: installed at ")
    wrapper.unlink()
    wrapper.mkdir()                                                  # there, but not a file that can be read
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_files)] + _file_sets(pf), _live_at(pf))
    assert rc == 2 and "same           PGDT_SealBackups" in out and "cannot compare the installed files: the installed file " in out, out
    sets = [x for n, v in VALUES.items() if n != "ProgramFiles" for x in ("--set", f"{n}={v}")]
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("PROGRAMFILES", raising=False)
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(with_files)] + sets, _live_at(pf))
    assert rc == 2 and "${ProgramFiles} has no value here" in out, out


def test_installed_files_with_the_units_name_all_three_in_the_last_line(with_files, tmp_path, monkeypatch, capsys):
    p = tmp_path / "both.yaml"
    p.write_text(with_files.read_text(encoding="utf-8") + SAMPLE_UNITS, encoding="utf-8")
    pf, home = tmp_path / "pf", tmp_path / "home"
    _install_files(p, pf)
    _install(home, p)
    sets = _file_sets(pf) + ["--set", f"{ht.WSL_HOME_SETTING}={home}", "--set", f"PGDT_DAG_STATE_DIR={STATE}"]
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(p)] + sets, _live_at(pf))
    assert rc == 0 and out.endswith("the live tasks, installed files and WSL units are the declared ones\n"), out


@pytest.mark.parametrize("change, message", [
    (lambda fs: fs[0].update(colour="red"), "each with `installed` and `repository` and nothing else"),
    (lambda fs: fs[0].pop("repository"), "each with `installed` and `repository` and nothing else"),
    (lambda fs: fs[0].update(installed="[a drive]\\PGDT\\x.ps1"), "must begin with a placeholder"),
    (lambda fs: fs[0].update(repository="governance/guardrails/absent.ps1"), "is not a file of this repository"),
    (lambda fs: fs[0].update(repository="governance\\guardrails\\seal_backups.ps1"), "is not a file of this repository"),
])
def test_a_malformed_installed_file_is_refused(with_files, tmp_path, change, message):
    doc = yaml.safe_load(with_files.read_text(encoding="utf-8"))
    change(doc["tasks"]["PGDT_SealBackups"]["installed_files"])
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(_written(tmp_path, doc))


def test_an_environment_line_with_more_than_one_plain_assignment_is_refused():
    assert ht.unit_environment("Environment=A=1\nEnvironment=B_2=\n") == ["A", "B_2"]
    with pytest.raises(ValueError, match="one NAME=value per line"):
        ht.unit_environment('Environment="A=1" B=2\n')


def test_a_host_timers_calendar_lines_are_read_from_its_timer_units_only():
    entry = {"units": {"pgdt-a.service": "[Service]\nOnCalendar=not a timer\n",
                       "pgdt-a.timer": "[Timer]\nOnCalendar=*-*-* 08:30:00 Asia/Tokyo \nOnCalendar=Sat *-*-* 20:00\nPersistent=true\n"}}
    assert ht.timer_calendars(entry) == ["*-*-* 08:30:00 Asia/Tokyo", "Sat *-*-* 20:00"]
    assert ht.timer_calendars({"units": {"pgdt-b.service": "[Service]\n"}}) == [] and ht.timer_calendars({}) == []


def test_every_declared_svc_timer_has_a_calendar_line():
    d = ht.load(DECLARED)
    assert d[ht.SVC_HOST_SECTION] and all(ht.timer_calendars(entry) for entry in d[ht.SVC_HOST_SECTION].values())


# ---- the system form (render --system-units): the same units as system units of the service account pgdt

# The system form of the sample, byte for byte: %h/pgdt is the service account's home, each .service runs as pgdt after Docker's engine
# with files only its group reads, and the timer is the user form's text.
SYSTEM_SAMPLE = {
    "pgdt-sample.service": """\
[Unit]
Description=sample ping, state under [wsl-state]
After=docker.service

[Service]
Type=oneshot
WorkingDirectory=/var/lib/pgdt/repo
Environment=PGDT_STATE_DIR=[wsl-state]
ExecStart=/var/lib/pgdt/repo/.venv/bin/python orchestration/liveness_ping.py t0
ExecStopPost=/bin/sh -c 'echo "$SERVICE_RESULT"'
User=pgdt
Group=pgdt
UMask=0027
""",
    "pgdt-sample.timer": """\
[Timer]
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
""",
}


def test_render_system_units_prints_the_system_form_byte_for_byte_and_installs_nothing_itself(with_units, tmp_path, monkeypatch, capsys):
    _no_settings(monkeypatch, tmp_path)
    rc, out = _run(monkeypatch, capsys, ["render", "--system-units", "--declared", str(with_units), "--set", f"PGDT_DAG_STATE_DIR={STATE}"])
    assert rc == 0 and out.startswith("# Printed by governance/host_tasks.py render --system-units"), out
    blocks = re.findall(r"# ---- (\S+) \(([^)]*)\)\n(.*?)\ncat > \"\$dir/(\S+)\" <<'PGDT_UNIT_END'\n(.*?)\nPGDT_UNIT_END\n", out, re.S)
    assert [(u, entry, target) for u, entry, _, target, _ in blocks] == [
        ("pgdt-sample.service", "sample twin", "pgdt-sample.service"), ("pgdt-sample.timer", "sample twin", "pgdt-sample.timer")]
    assert {u: body + "\n" for u, _, _, _, body in blocks} == SYSTEM_SAMPLE
    for u, _, save, _, _ in blocks:                                          # each installed unit is saved before it is written
        assert save == f'if [ -e "$dir/{u}" ]; then cp -p "$dir/{u}" "$dir/{u}.before_$stamp"; fi'
    code = [ln for ln in out.splitlines() if not ln.startswith("#")]
    assert "dir=/etc/systemd/system" in code and 'stamp="$(date +%Y%m%d_%H%M%S)"' in code
    assert code.index('[ "$(id -u)" = 0 ] || { echo "run it with sudo: it writes /etc/systemd/system" >&2; exit 1; }') < code.index("dir=/etc/systemd/system")
    assert [ln for ln in code if ln.startswith("systemctl ")] == ["systemctl daemon-reload", "systemctl list-timers 'pgdt-*' --all --no-pager"]
    assert "for u in pgdt-sample.service pgdt-sample.timer; do" in code     # the printed rollback names every unit
    assert '  if [ -e "$dir/$u.before_$stamp" ]; then echo "  mv $dir/$u.before_$stamp $dir/$u"; else echo "  systemctl disable --now $u; rm $dir/$u"; fi' in code


def test_the_system_form_takes_its_placeholders_from_the_service_accounts_host_env_file_only(with_units, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "[the running account's value]")
    home = tmp_path / "pgdt"
    home.joinpath(*ht.UNIT_HOST_ENV).parent.mkdir(parents=True)
    home.joinpath(*ht.UNIT_HOST_ENV).write_text("PGDT_DAG_STATE_DIR=[wsl-state]/   # the state folder\n", encoding="utf-8")
    value = ht.service_resolver(home=str(home))
    assert value("PGDT_DAG_STATE_DIR") == "[wsl-state]"
    with pytest.raises(ht.Unresolved, match="has no value for the service account pgdt"):
        value("DT_BACKUP_DIR")
    with pytest.raises(ht.Unresolved, match="the service account's host env file .* cannot be read"):
        ht.service_resolver(home=str(tmp_path / "nowhere"))("PGDT_DAG_STATE_DIR")
    assert ht.service_resolver({"DT_BACKUP_DIR": "[set]"}, home=str(tmp_path / "nowhere"))("DT_BACKUP_DIR") == "[set]"
    monkeypatch.setattr(ht, "SERVICE_HOME", str(tmp_path / "nowhere"))
    rc, out = _run(monkeypatch, capsys, ["render", "--system-units", "--declared", str(with_units)])
    assert rc == 2 and out == ""                                              # the running account's value is never taken


@pytest.mark.parametrize("unit, text, message", [
    ("pgdt-x.service", "[Service]\nExecStart=%h/other/run\n", "%h names a folder other than the runtime's"),
    ("pgdt-x.service", "[Service]\nWorkingDirectory=%h/pgdt-mlflow\n", "%h names a folder other than the runtime's"),
    ("pgdt-x.service", "[Service]\nUser=someone\n", "names an account"),
])
def test_the_system_form_refuses_what_it_cannot_place(unit, text, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.system_text(unit, text)


def test_the_declared_system_form_runs_every_service_as_pgdt_from_its_clone():
    """The declared file's system form: every unit of wsl_timers, and no Airflow or MLflow (they run on ESI alone, decision 0070); each
    .service as pgdt, after Docker's engine, from ~pgdt/repo and nothing of a personal home; each timer the user form's text."""
    d = ht.load(DECLARED)
    system = ht.units(d)
    assert system and not {"pgdt-airflow.service", "pgdt-mlflow.service"} & set(system)
    for unit, (_, text) in system.items():
        body = ht.system_text(unit, text)
        assert "%h" not in body and "/home/" not in body, unit
        if unit.endswith(".timer"):
            assert body == text, unit
            continue
        lines = body.splitlines()
        for line in ("User=pgdt", "Group=pgdt", "UMask=0027", "After=docker.service"):
            assert lines.count(line) == 1, (unit, line)
        assert lines.index("After=docker.service") < lines.index("[Service]") < lines.index("User=pgdt")
        assert "/var/lib/pgdt/repo" in body, unit


def test_a_backup_service_of_the_system_form_requires_the_mount_of_its_folder_and_the_user_form_does_not():
    """In the system form each backup folder is a mount (install_dev_prereqs_root.sh --service-account), so each .service that sets one
    gains RequiresMountsFor= it in [Unit]: systemd mounts the folder before each run, in its own mount namespace, after a restart of the
    distribution too. The user form, and every unit that sets no backup folder, has no such line."""
    text = "[Unit]\nDescription=x\n\n[Service]\nType=oneshot\nEnvironment=DT_PUB_BACKUP_DIR=${DT_PUB_BACKUP_DIR}\nExecStart=/bin/true\n"
    assert ht.system_text("pgdt-x.service", text) == ("[Unit]\nDescription=x\nAfter=docker.service\nRequiresMountsFor=${DT_PUB_BACKUP_DIR}\n\n"
                                                      "[Service]\nType=oneshot\nEnvironment=DT_PUB_BACKUP_DIR=${DT_PUB_BACKUP_DIR}\nExecStart=/bin/true\n"
                                                      "User=pgdt\nGroup=pgdt\nUMask=0027\n")
    with pytest.raises(ValueError, match=re.escape("has no [Unit] for its RequiresMountsFor=")):
        ht.system_text("pgdt-x.service", text.split("\n\n", 1)[1])
    d = ht.load(DECLARED)
    mounted = {}
    for unit, (_, user_text) in ht.units(d).items():
        assert "RequiresMountsFor" not in user_text, unit                              # the declared (user) form never needs a system mount
        body = ht.system_text(unit, user_text)
        lines = body.splitlines()
        needs = [ln for ln in lines if ln.startswith("RequiresMountsFor=")]
        sets = [n for n in ht.unit_environment(user_text) if n in ht.SYSTEM_MOUNTS]
        assert needs == [f"RequiresMountsFor=${{{n}}}" for n in sets], unit
        if needs:
            assert lines.index("[Unit]") < lines.index(needs[0]) < lines.index("[Service]"), unit
            mounted[unit] = sets
    assert mounted == {"pgdt-pub-backup-wsl.service": ["DT_PUB_BACKUP_DIR"],
                       "pgdt-keycloak-backup-wsl.service": ["DT_KEYCLOAK_BACKUP_DIR"], "pgdt-warehouse-backup-wsl.service": ["DT_BACKUP_DIR"]}
    root = (ROOT / "orchestration" / "wsl" / "install_dev_prereqs_root.sh").read_text(encoding="utf-8")
    assert f'BACKUP_SETTINGS="{" ".join(ht.SYSTEM_MOUNTS)}"' in root                    # the folders the root script mounts, the same three


def test_the_samples_hold_no_path_of_this_host():
    text = pathlib.Path(__file__).read_text(encoding="utf-8")
    assert not DRIVE.search(text) and not HOST_PATH.search(text)
    assert not re.search(r"S-1-5-21-\d{6,}", text), "a real account identifier"


# ---- the jobs checkout: a small repository in a temporary folder, real git, a stand-in for the venv step


def _g(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo, text, message):
    (repo / "job.txt").write_text(text, encoding="utf-8")
    _g(repo, "add", ".")
    _g(repo, "commit", "-q", "-m", message)
    return _g(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    """A repository with two commits on origin/main (c1, c2) and one that is not (c3), and a .gitignore that keeps .venv out, as the real one does."""
    src = tmp_path / "main"
    src.mkdir()
    _g(src, "init", "-q", "-b", "main")
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test"), ("core.autocrlf", "false")):
        _g(src, "config", k, v)
    (src / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    c1 = _commit(src, "one\n", "c1")
    c2 = _commit(src, "two\n", "c2")
    _g(src, "update-ref", "refs/remotes/origin/main", c2)
    c3 = _commit(src, "three\n", "c3, not merged")
    return {"src": src, "jobs": tmp_path / "jobs", "record": tmp_path / "state" / "operator" / "jobs_checkout.jsonl", "c1": c1, "c2": c2, "c3": c3}


def _venv_standin(fail_on=()):
    """A prepare step that makes .venv/ (ignored, as the real one is) and fails while the checkout's job.txt holds one of `fail_on`."""
    seen = []

    def prepare(checkout):
        text = (checkout / "job.txt").read_text(encoding="utf-8").strip()
        seen.append(text)
        (checkout / ".venv").mkdir(exist_ok=True)
        if text in fail_on:
            raise ht.MoveFailed(f"smoke import failed (exit 1): at {text}")
        return [f"prepared at {text}"]
    prepare.seen = seen
    return prepare


def _head(path):
    return _g(path, "rev-parse", "HEAD")


def test_a_move_makes_a_locked_detached_worktree_then_moves_it_and_records_each_move(repo):
    entry, said = ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    assert _head(repo["jobs"]) == repo["c1"] and said == ["prepared at one"]
    assert entry["from"] is None and entry["to"] == repo["c1"] and entry["outcome"] == "moved" and entry["time"].endswith("Z")
    listing = _g(repo["src"], "worktree", "list", "--porcelain")
    block = [b for b in listing.split("\n\n") if repo["c1"] in b][0]
    assert "detached" in block and "locked" in block
    ht.move(repo["src"], repo["jobs"], "origin/main~1", repo["record"], prepare=_venv_standin())      # a name works too; the same commit
    ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=_venv_standin())
    assert _head(repo["jobs"]) == repo["c2"]
    records = ht.read_records(repo["record"])
    assert [(r["from"], r["to"], r["outcome"]) for r in records] == [
        (None, repo["c1"], "moved"), (repo["c1"], repo["c1"], "moved"), (repo["c1"], repo["c2"], "moved")]
    assert b"\r" not in repo["record"].read_bytes()


def test_back_moves_to_the_commit_the_newest_move_came_from(repo):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    with pytest.raises(ht.Refused, match="no earlier commit"):
        ht.back_target(ht.read_records(repo["record"]))
    ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=_venv_standin())
    ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=_venv_standin())          # a run that stays is not a move
    assert ht.back_target(ht.read_records(repo["record"])) == repo["c1"]
    ht.move(repo["src"], repo["jobs"], ht.back_target(ht.read_records(repo["record"])), repo["record"], prepare=_venv_standin())
    assert _head(repo["jobs"]) == repo["c1"]
    with pytest.raises(ht.Refused, match="nothing to go back from"):
        ht.back_target([])


@pytest.mark.parametrize("ref, message", [("0" * 40, "not a commit this repository knows"), ("no-such-branch", "not a commit this repository knows"),
                                          ("c3", "is not on origin/main")])
def test_an_unknown_commit_or_one_off_main_is_refused_and_nothing_moves(repo, ref, message):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    before = repo["record"].read_text(encoding="utf-8")
    with pytest.raises(ht.Refused, match=message):
        ht.move(repo["src"], repo["jobs"], repo.get(ref, ref), repo["record"], prepare=_venv_standin())
    assert _head(repo["jobs"]) == repo["c1"] and repo["record"].read_text(encoding="utf-8") == before


def test_without_origin_main_the_move_is_refused(repo):
    _g(repo["src"], "update-ref", "-d", "refs/remotes/origin/main")
    with pytest.raises(ht.Refused, match="fetch first"):
        ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    assert not repo["jobs"].exists()


@pytest.mark.parametrize("plant", [lambda p: (p / "job.txt").write_text("edited\n", encoding="utf-8"),
                                   lambda p: (p / "left_behind.log").write_text("a job wrote here\n", encoding="utf-8")])
def test_a_jobs_checkout_with_a_change_or_an_untracked_file_is_refused(repo, plant):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    plant(repo["jobs"])
    with pytest.raises(ht.Refused, match="changes or untracked files"):
        ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=_venv_standin())
    assert _head(repo["jobs"]) == repo["c1"]


def test_another_repository_a_plain_folder_and_the_source_itself_are_refused(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    _g(other, "init", "-q")
    (other / "x").write_text("x\n", encoding="utf-8")
    with pytest.raises(ht.Refused, match="another repository"):
        ht.move(repo["src"], other, repo["c1"], repo["record"], prepare=_venv_standin())
    plain = tmp_path / "plain" / "inner"
    plain.mkdir(parents=True)
    (plain / "x").write_text("x\n", encoding="utf-8")
    with pytest.raises(ht.Refused, match="not a checkout of its own"):
        ht.move(repo["src"], plain, repo["c1"], repo["record"], prepare=_venv_standin())
    for target in (repo["src"], repo["src"] / "jobs"):
        with pytest.raises(ht.Refused, match="the repository this runs from"):
            ht.move(repo["src"], target, repo["c1"], repo["record"], prepare=_venv_standin())
    assert not repo["record"].exists()


def test_a_failed_venv_or_smoke_import_puts_the_previous_commit_back(repo):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    prepare = _venv_standin(fail_on={"two"})
    with pytest.raises(ht.MoveFailed, match="back at"):
        ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=prepare)
    assert prepare.seen == ["two", "one"] and _head(repo["jobs"]) == repo["c1"]
    records = ht.read_records(repo["record"])
    assert (records[-1]["from"], records[-1]["to"], records[-1]["outcome"]) == (repo["c1"], repo["c2"], "failed, restored")
    assert "at two" in records[-1]["detail"]
    with pytest.raises(ht.Refused, match="no earlier commit"):
        ht.back_target(records)                                                      # a failed move is not the one --back undoes


def test_a_failure_while_restoring_is_recorded_as_not_restored(repo):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    with pytest.raises(ht.MoveFailed, match="failed too"):
        ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=_venv_standin(fail_on={"one", "two"}))
    assert ht.read_records(repo["record"])[-1]["outcome"] == "failed, not restored"


def test_an_unexpected_error_in_the_venv_step_is_a_failure_that_restores(repo):
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    calls = []

    def prepare(checkout):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("the venv's python.exe is in use")
        return ["ok"]
    with pytest.raises(ht.MoveFailed, match="OSError"):
        ht.move(repo["src"], repo["jobs"], repo["c2"], repo["record"], prepare=prepare)
    assert _head(repo["jobs"]) == repo["c1"] and ht.read_records(repo["record"])[-1]["outcome"] == "failed, restored"


def test_the_venv_step_runs_the_locked_install_then_the_smoke_import_and_names_a_failing_step(tmp_path):
    checkout = tmp_path / "jobs"
    (checkout / "conf" / "deploy").mkdir(parents=True)
    (checkout / "conf" / "deploy" / "host_tasks.yaml").write_text(SAMPLE_DECLARED, encoding="utf-8")
    calls = []

    def run(argv, cwd=None):
        calls.append([str(a) for a in argv])
        return 0, "Audited 1 package"
    ht.prepare_env(checkout, run=run)
    py = str(ht.venv_python(checkout))
    assert calls[0] == ["uv", "venv", ".venv"]
    assert calls[1] == ["uv", "pip", "install", "-p", py, "-r", "requirements_lock.txt"]
    assert calls[2] == ["uv", "pip", "install", "-p", py, "-e", ".", "--no-deps", "--no-build-isolation"]
    assert calls[3][:3] == [py, "-I", "-c"] and calls[3][4:] == ["orchestration/liveness_ping.py"]      # the enabled task that runs a jobs script
    ht.venv_python(checkout).parent.mkdir(parents=True)
    ht.venv_python(checkout).write_text("", encoding="utf-8")
    calls.clear()
    ht.prepare_env(checkout, run=run)
    assert calls[0][:3] == ["uv", "pip", "install"], "an existing venv is reused, not made again"
    with pytest.raises(ht.MoveFailed, match=r"install the lock failed \(exit 2\)"):
        ht.prepare_env(checkout, run=lambda argv, cwd=None: (2, "no solution"))


def test_the_smoke_import_loads_the_scripts_and_refuses_a_dt_of_another_checkout(tmp_path):
    rc, installed = ht._run([sys.executable, "-I", "-c", "import dt, pathlib; print(pathlib.Path(dt.__file__).resolve().parents[1])"])
    if rc != 0:
        pytest.skip("dt is not installed in this interpreter (the venv's editable install)")
    root = pathlib.Path(installed.splitlines()[-1])
    rc, out = ht._run([sys.executable, "-I", "-c", ht.SMOKE, "dt/paths.py"], cwd=root)
    assert rc == 0 and out.endswith("smoke import: dt and 1 scripts"), out
    (tmp_path / "job.py").write_text("import json\n", encoding="utf-8")
    rc, out = ht._run([sys.executable, "-I", "-c", ht.SMOKE, "job.py"], cwd=tmp_path)
    assert rc != 0 and "not from this checkout" in out
    rc, out = ht._run([sys.executable, "-I", "-c", ht.SMOKE, "dt/no_such_module.py"], cwd=root)
    assert rc != 0, out


def test_the_command_line_needs_the_setting_and_the_state_folder_and_show_changes_nothing(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_host.env"))
    monkeypatch.delenv(ht.JOBS_SETTING, raising=False)
    rc, out = _run(monkeypatch, capsys, ["checkout", "--show"])
    assert rc == 2 and "PGDT_JOBS_CHECKOUT is not set" in out
    monkeypatch.setenv(ht.JOBS_SETTING, str(repo["jobs"]))
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    rc, out = _run(monkeypatch, capsys, ["checkout", "--show"])
    assert rc == 2 and "PGDT_STATE_DIR is not set" in out
    monkeypatch.setenv("PGDT_STATE_DIR", str(repo["record"].parents[1]))
    rc, out = _run(monkeypatch, capsys, ["checkout", "--show"])
    assert rc == 0 and "no jobs checkout at" in out and "0 recorded moves" in out
    ht.move(repo["src"], repo["jobs"], repo["c1"], repo["record"], prepare=_venv_standin())
    rc, out = _run(monkeypatch, capsys, ["checkout", "--show"])
    assert rc == 0 and f"jobs checkout at {repo['c1']}, clean" in out and f"(new) -> {repo['c1'][:10]}  moved" in out
    assert len(ht.read_records(repo["record"])) == 1
    with pytest.raises(SystemExit):
        ht.main(["checkout"])                                                        # one of --to, --back, --show


# ---- the ops checkout: a clone whose origin names pgdt-ops, real git, a stand-in jobs venv and smoke import


@pytest.fixture
def ops(tmp_path):
    """A clone of "pgdt-ops" at main (c2) with c1 and c2 on origin/main and c3 on a branch that is not, the repository this runs from
    (src), a jobs checkout with a stand-in venv python (runner), and the ops record file."""
    clone = tmp_path / "ops"
    clone.mkdir()
    _g(clone, "init", "-q", "-b", "main")
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test"), ("core.autocrlf", "false")):
        _g(clone, "config", k, v)
    c1 = _commit(clone, "one\n", "c1")
    c2 = _commit(clone, "two\n", "c2")
    _g(clone, "remote", "add", "origin", "https://github.com/Zetrach-Solution/pgdt-ops.git")
    _g(clone, "update-ref", "refs/remotes/origin/main", c2)
    _g(clone, "checkout", "-q", "-b", "side")
    c3 = _commit(clone, "three\n", "c3, not merged")
    _g(clone, "checkout", "-q", "main")
    src = tmp_path / "main"
    src.mkdir()
    runner = tmp_path / "jobs"
    ht.venv_python(runner).parent.mkdir(parents=True)
    ht.venv_python(runner).write_text("", encoding="utf-8")
    return {"clone": clone, "src": src, "runner": runner, "record": tmp_path / "state" / "operator" / "ops_checkout.jsonl",
            "c1": c1, "c2": c2, "c3": c3}


def _smoke_standin(fail_on=()):
    """A prepare step that fails while the clone's job.txt holds one of `fail_on`, as a failing smoke import would."""
    seen = []

    def prepare(checkout):
        text = (checkout / "job.txt").read_text(encoding="utf-8").strip()
        seen.append(text)
        if text in fail_on:
            raise ht.MoveFailed(f"smoke import failed (exit 1): at {text}")
        return [f"smoke import at {text}"]
    prepare.seen = seen
    return prepare


def _move_ops(o, ref, prepare=None):
    return ht.move_ops(o["src"], o["clone"], o["runner"], o.get(ref, ref), o["record"], prepare=prepare or _smoke_standin())


def test_an_ops_move_detaches_the_clone_at_a_merged_commit_and_records_it_in_its_own_file(ops):
    entry, said = _move_ops(ops, "c1")
    assert _head(ops["clone"]) == ops["c1"] and said == ["smoke import at one"]
    assert _g(ops["clone"], "rev-parse", "--abbrev-ref", "HEAD") == "HEAD", "detached"
    assert (entry["from"], entry["to"], entry["outcome"]) == (ops["c2"], ops["c1"], "moved")      # a clone starts at its main
    _move_ops(ops, "origin/main")
    assert _head(ops["clone"]) == ops["c2"]
    records = ht.read_records(ops["record"])
    assert [(r["from"], r["to"], r["outcome"]) for r in records] == [(ops["c2"], ops["c1"], "moved"), (ops["c1"], ops["c2"], "moved")]
    assert ht.back_target(records) == ops["c1"]
    assert ops["record"].name == "ops_checkout.jsonl" and ht.OPS_RECORD_PARTS[-1] != ht.RECORD_PARTS[-1]
    assert b"\r" not in ops["record"].read_bytes()


@pytest.mark.parametrize("ref, message", [("0" * 40, "not a commit this repository knows"), ("c3", "is not on origin/main")])
def test_an_ops_commit_off_its_origin_main_or_unknown_is_refused_and_names_the_fetch_through_as_app(ops, ref, message):
    with pytest.raises(ht.Refused, match=message) as e:
        _move_ops(ops, ref)
    if ref != "c3":
        assert "as_app.py with PGDT_APP_REPO=pgdt-ops" in str(e.value)
    assert _head(ops["clone"]) == ops["c2"] and not ops["record"].exists()


def test_an_ops_clone_with_a_change_is_refused_but_a_bytecode_cache_is_not_a_change(ops):
    cache = ops["clone"] / "orchestration" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "retention.cpython-312.pyc").write_bytes(b"\0")
    _move_ops(ops, "c1")
    assert _head(ops["clone"]) == ops["c1"]
    (ops["clone"] / "left_behind.log").write_text("a job wrote here\n", encoding="utf-8")
    with pytest.raises(ht.Refused, match="the ops checkout has changes or untracked files"):
        _move_ops(ops, "c2")
    assert _head(ops["clone"]) == ops["c1"] and len(ht.read_records(ops["record"])) == 1


def test_a_missing_ops_checkout_a_plain_folder_another_repository_and_no_jobs_venv_are_refused(ops, tmp_path):
    def refused(message, **change):
        o = {**ops, **change}
        with pytest.raises(ht.Refused, match=message):
            _move_ops(o, "c1")
    refused("there is no ops checkout", clone=tmp_path / "absent")
    plain = tmp_path / "plain" / "inner"
    plain.mkdir(parents=True)
    (plain / "x").write_text("x\n", encoding="utf-8")
    refused("not a checkout of its own", clone=plain)
    _g(ops["clone"], "remote", "set-url", "origin", "https://github.com/Zetrach-Solution/power-grid-digital-twin.git")
    refused("not a clone of pgdt-ops")
    _g(ops["clone"], "remote", "set-url", "origin", "https://github.com/Zhihua-Zhong/pgdt-ops.git")   # the account the repository left
    refused("its origin is not github.com/Zetrach-Solution/pgdt-ops")
    _g(ops["clone"], "remote", "set-url", "origin", "git@github.com:Zetrach-Solution/pgdt-ops.git")
    _move_ops(ops, "c1")                                                             # an SSH origin names the same repository
    refused("has no venv", runner=tmp_path / "no_jobs")
    refused("the repository this runs from", src=ops["clone"])
    assert _head(ops["clone"]) == ops["c1"] and len(ht.read_records(ops["record"])) == 1


def test_a_failed_ops_smoke_import_puts_the_previous_commit_back(ops):
    _move_ops(ops, "c1")
    prepare = _smoke_standin(fail_on={"two"})
    with pytest.raises(ht.MoveFailed, match="The ops checkout is back at"):
        _move_ops(ops, "c2", prepare=prepare)
    assert prepare.seen == ["two", "one"] and _head(ops["clone"]) == ops["c1"]
    assert ht.read_records(ops["record"])[-1]["outcome"] == "failed, restored"


def test_the_ops_smoke_import_runs_the_wrapped_scripts_in_the_jobs_venv_from_the_clone(tmp_path):
    calls = []

    def run(argv, cwd=None):
        calls.append(([str(a) for a in argv], cwd))
        return 0, "smoke import: 2 scripts of pgdt-ops"
    said = ht.prepare_ops(tmp_path / "ops", tmp_path / "jobs", run=run)
    argv, cwd = calls[0]
    assert argv[:5] == [str(ht.venv_python(tmp_path / "jobs")), "-I", "-B", "-c", ht.OPS_SMOKE] and argv[5:] == sorted(ht.OPS_WRAPPED_SCRIPTS)
    assert cwd == tmp_path / "ops" and said == ["smoke import: 2 scripts of pgdt-ops"]
    assert "orchestration/retention.py" in ht.OPS_WRAPPED_SCRIPTS and "import dt" not in ht.OPS_SMOKE
    with pytest.raises(ht.MoveFailed, match=r"smoke import failed \(exit 1\)"):
        ht.prepare_ops(tmp_path / "ops", tmp_path / "jobs", run=lambda argv, cwd=None: (1, "ModuleNotFoundError: No module named 'yaml'"))
    (tmp_path / "job.py").write_text('import json\nif __name__ == "__main__":\n    raise SystemExit(3)\n', encoding="utf-8")
    rc, out = ht._run([sys.executable, "-I", "-B", "-c", ht.OPS_SMOKE, "job.py"], cwd=tmp_path)
    assert rc == 0 and out.endswith("smoke import: 1 scripts of pgdt-ops"), out
    assert not (tmp_path / "__pycache__").exists()
    rc, out = ht._run([sys.executable, "-I", "-B", "-c", ht.OPS_SMOKE, "orchestration/retention.py"], cwd=tmp_path)
    assert rc != 0, "a script the commit lacks fails the smoke import"
    (tmp_path / "orchestration").mkdir()
    (tmp_path / "orchestration" / "living_space.py").write_text("import retention as R\n", encoding="utf-8")     # loaded first, by name
    (tmp_path / "orchestration" / "retention.py").write_text("import yaml\n", encoding="utf-8")
    rc, out = ht._run([sys.executable, "-I", "-B", "-c", ht.OPS_SMOKE, *ht.ops_scripts()], cwd=tmp_path)
    assert rc == 0 and out.endswith("smoke import: 2 scripts of pgdt-ops"), out


def test_the_command_line_moves_and_shows_the_ops_checkout_apart_from_the_jobs_checkout(ops, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_host.env"))
    monkeypatch.delenv(ht.OPS_SETTING, raising=False)
    monkeypatch.delenv(ht.JOBS_SETTING, raising=False)
    monkeypatch.setenv("PGDT_STATE_DIR", str(ops["record"].parents[1]))
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--show"])
    assert rc == 2 and "PGDT_OPS_CHECKOUT is not set" in out
    monkeypatch.setenv(ht.OPS_SETTING, str(ops["clone"]))
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--show"])            # --show needs no jobs checkout
    assert rc == 0 and f"ops checkout at {ops['c2']}, clean" in out and "0 recorded moves" in out and "no venv" not in out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--to", ops["c1"]])
    assert rc == 2 and "PGDT_JOBS_CHECKOUT is not set" in out
    monkeypatch.setenv(ht.JOBS_SETTING, str(ops["runner"]))
    monkeypatch.setattr(ht, "prepare_ops", lambda checkout, runner, run=None: [f"smoke import in {pathlib.Path(runner).name}"])
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--to", ops["c1"]])
    assert rc == 0 and "smoke import in jobs" in out and f"moved the ops checkout from {ops['c2']} to {ops['c1']}" in out, out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--back"])
    assert rc == 0 and _head(ops["clone"]) == ops["c2"], out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--show"])
    assert rc == 0 and "2 recorded moves" in out and f"{ops['c2'][:10]} -> {ops['c1'][:10]}  moved" in out
    assert not (ops["record"].parent / ht.RECORD_PARTS[-1]).exists(), "the jobs checkout's record is untouched"
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "ops", "--to", ops["c3"]])
    assert rc == 2 and out.startswith("refused:") and "is not on origin/main" in out


# ---- the clone of an ESI account: a clone whose origin names GitHub's repository, real git, a stand-in for the environment step

GITHUB_SSH = f"git@github.com:{ht.CLONE_ORIGIN_NAME}.git"


@pytest.fixture
def clone(tmp_path):
    """A clone at main (c2) of the product repository's name: c1 and c2 on origin/main, c3 on a branch that is not; the tags
    data-platform-0.1.0 (c1), data-platform-0.2.0 (c2), data-platform-0.3.0 (c3, off main) and nightly-1 (c1, not a release name)."""
    path = tmp_path / "home" / "pgdt" / "repo"
    path.mkdir(parents=True)
    _g(path, "init", "-q", "-b", "main")
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test"), ("core.autocrlf", "false")):
        _g(path, "config", k, v)
    (path / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    c1 = _commit(path, "one\n", "c1")
    _g(path, "tag", "data-platform-0.1.0")
    _g(path, "tag", "nightly-1")
    c2 = _commit(path, "two\n", "c2")
    _g(path, "tag", "data-platform-0.2.0")
    _g(path, "remote", "add", "origin", GITHUB_SSH)
    _g(path, "update-ref", "refs/remotes/origin/main", c2)
    _g(path, "checkout", "-q", "-b", "side")
    c3 = _commit(path, "three\n", "c3, not merged")
    _g(path, "tag", "data-platform-0.3.0")
    _g(path, "checkout", "-q", "main")
    return {"path": path, "record": tmp_path / "home" / "pgdt" / "logs" / "clone_checkout.jsonl", "c1": c1, "c2": c2, "c3": c3}


def _move(c, ref, role="svc", prepare=None):
    return ht.move_clone(c["path"], role, ref, c["record"], prepare=prepare or _smoke_standin())


@pytest.mark.parametrize("url", [GITHUB_SSH, f"git@github.com:{ht.CLONE_ORIGIN_NAME}", f"https://github.com/{ht.CLONE_ORIGIN_NAME}.git",
                                 f"https://github.com/{ht.CLONE_ORIGIN_NAME}", f"ssh://git@github.com/{ht.CLONE_ORIGIN_NAME}.git"])
def test_the_clone_accepts_githubs_repository_by_https_or_ssh(clone, url):
    _g(clone["path"], "remote", "set-url", "origin", url)
    entry, _ = _move(clone, "data-platform-0.1.0")
    assert entry["to"] == clone["c1"] and entry["tag"] == "data-platform-0.1.0" and _head(clone["path"]) == clone["c1"]


@pytest.mark.parametrize("url", ["/srv/clones/power-grid-digital-twin", "https://github.com/someone-else/power-grid-digital-twin.git",
                                 f"https://github.com/Zetrach-Solution/pgdt-ops.git", f"https://example.test/github.com/{ht.CLONE_ORIGIN_NAME}.git",
                                 f"git@github.com:{ht.CLONE_ORIGIN_NAME}-fork.git"])
def test_an_origin_that_is_not_githubs_repository_is_refused_with_the_command_that_fixes_it(clone, url):
    _g(clone["path"], "remote", "set-url", "origin", url)
    with pytest.raises(ht.Refused, match=r"remote set-url origin git@github\.com:Zetrach-Solution/power-grid-digital-twin\.git"):
        _move(clone, "data-platform-0.1.0")
    assert _head(clone["path"]) == clone["c2"] and not clone["record"].exists()


def test_a_clone_with_no_origin_is_refused(clone):
    _g(clone["path"], "remote", "remove", "origin")
    with pytest.raises(ht.Refused, match="origin"):
        _move(clone, "data-platform-0.1.0")


@pytest.mark.parametrize("name, message", [("nightly-1", "not a release tag name"), ("c1", "not a release tag name"), ("grid-1.0", "not a release tag name"),
                                           ("estimate-0.6.5", "not a release tag name"), ("origin/main", "not a release tag name"),
                                           ("data-platform-9.9.9", "not a commit this repository knows"),
                                           ("data-platform-0.3.0", "is not on origin/main")])
def test_a_name_that_is_not_a_release_tag_an_unknown_tag_or_one_off_main_is_refused_and_nothing_moves(clone, name, message):
    with pytest.raises(ht.Refused, match=message):
        _move(clone, clone.get(name, name))
    assert _head(clone["path"]) == clone["c2"] and not clone["record"].exists()


def test_a_sha_is_not_a_tag_name_and_a_branch_is_not_either(clone):
    for ref in (clone["c1"], "main", "side"):
        with pytest.raises(ht.Refused, match="not a release tag name"):
            _move(clone, ref)


@pytest.mark.parametrize("plant", [lambda p: (p / "job.txt").write_text("edited\n", encoding="utf-8"),
                                   lambda p: (p / "left_behind.log").write_text("a job wrote here\n", encoding="utf-8")])
def test_a_clone_with_a_change_or_an_untracked_file_is_refused_but_bytecode_caches_are_not_a_change(clone, plant):
    plant(clone["path"])
    with pytest.raises(ht.Refused, match="changes or untracked files"):
        _move(clone, "data-platform-0.1.0")
    assert _head(clone["path"]) == clone["c2"]


def test_a_bytecode_cache_is_not_a_change(clone):
    (clone["path"] / "pkg" / "__pycache__").mkdir(parents=True)
    (clone["path"] / "pkg" / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"\0")
    _move(clone, "data-platform-0.1.0")
    assert _head(clone["path"]) == clone["c1"]


def test_a_missing_folder_and_a_folder_that_is_no_clone_of_its_own_are_refused(clone, tmp_path):
    with pytest.raises(ht.Refused, match="no clone"):
        ht.move_clone(tmp_path / "none", "svc", "data-platform-0.1.0", clone["record"], prepare=_smoke_standin())
    plain = tmp_path / "plain" / "inner"
    plain.mkdir(parents=True)
    with pytest.raises(ht.Refused, match="not a git clone of its own"):
        ht.move_clone(plain, "svc", "data-platform-0.1.0", clone["record"], prepare=_smoke_standin())
    with pytest.raises(SystemExit):                                                    # a role is one of HOST_ROLES, by the command line
        ht.main(["checkout", "--target", "clone", "--role", "root", "--to", "data-platform-0.1.0"])


def test_the_clone_is_refused_on_windows_and_nothing_changes(clone, monkeypatch, capsys):
    monkeypatch.setattr(ht, "os", types.SimpleNamespace(name="nt"))
    with pytest.raises(ht.Refused, match="Windows"):
        _move(clone, "data-platform-0.1.0")
    assert ht.clone_main(types.SimpleNamespace(show=False, back=False, role="svc", to="data-platform-0.1.0")) == 2
    assert "Windows" in capsys.readouterr().out and _head(clone["path"]) == clone["c2"]


def test_a_move_detaches_at_the_tags_commit_and_records_one_json_line_per_run(clone):
    entry, said = _move(clone, "data-platform-0.1.0", role="svc")
    assert _g(clone["path"], "rev-parse", "--abbrev-ref", "HEAD") == "HEAD" and said == ["smoke import at one"]
    _move(clone, "data-platform-0.2.0", role="svc")
    lines = clone["record"].read_text(encoding="utf-8").splitlines()
    records = [json.loads(ln) for ln in lines]
    assert len(lines) == 2 and b"\r" not in clone["record"].read_bytes()
    assert [(r["role"], r["from"], r["to"], r["tag"], r["outcome"]) for r in records] == [
        ("svc", clone["c2"], clone["c1"], "data-platform-0.1.0", "moved"), ("svc", clone["c1"], clone["c2"], "data-platform-0.2.0", "moved")]
    assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}.[0-9]{2}.[0-9]{2}Z", records[0]["time"]) and entry["time"] == records[0]["time"]


def test_a_failed_environment_or_import_puts_the_previous_commit_back_and_records_it(clone):
    _move(clone, "data-platform-0.1.0")
    prepare = _smoke_standin(fail_on={"two"})
    with pytest.raises(ht.MoveFailed, match="back at"):
        _move(clone, "data-platform-0.2.0", prepare=prepare)
    assert prepare.seen == ["two", "one"] and _head(clone["path"]) == clone["c1"]       # the environment is prepared again at the commit put back
    last = ht.read_records(clone["record"])[-1]
    assert (last["role"], last["from"], last["to"], last["tag"], last["outcome"]) == ("svc", clone["c1"], clone["c2"], "data-platform-0.2.0", "failed, restored")
    assert "at two" in last["detail"]
    with pytest.raises(ht.MoveFailed, match="failed too"):
        _move(clone, "data-platform-0.2.0", prepare=_smoke_standin(fail_on={"one", "two"}))
    assert ht.read_records(clone["record"])[-1]["outcome"] == "failed, not restored"


def test_the_plan_runs_the_env_installer_then_imports_the_roles_scripts_in_the_clones_venv(tmp_path):
    checkout = tmp_path / "repo"
    (checkout / "conf" / "deploy").mkdir(parents=True)
    unit = ("[Service]\nExecStart=%h/pgdt/repo/.venv/bin/python db/archive_warehouse.py record\n"
            "ExecStart=/usr/bin/python3 -m orchestration.runners\n")
    other = "[Service]\nExecStart=%h/pgdt/repo/.venv/bin/python orchestration/other_role.py\n"
    doc = {"user_host_timers": {"a": {"enabled": True, "units": {"a.service": "[Service]\nExecStart=/bin/bash %h/pgdt/repo/orchestration/host/install_user_env.sh --disk-budget\n"}}},
           "svc_host_timers": {"b": {"enabled": True, "units": {"b.service": unit}}},
           "prd_host_timers": {"c": {"enabled": True, "units": {"c.service": other}}}}
    (checkout / "conf" / "deploy" / "host_tasks.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert ht.clone_scripts(checkout, "svc") == ["db/archive_warehouse.py"]            # a script's own path; `bash x.sh` is not a Python script
    assert ht.clone_scripts(checkout, "prd") == ["orchestration/other_role.py"]
    calls = []

    def run(argv, cwd=None):
        calls.append(([str(a) for a in argv], cwd))
        return 0, "smoke import: dt and 1 scripts"
    said = ht.prepare_clone(checkout, "svc", run=run)
    py = str(ht.venv_python(checkout))
    assert calls[0] == (["bash", "orchestration/wsl/install_linux_env.sh", "--env"], checkout)
    assert calls[1] == ([py, "-I", "governance/data_manifest.py", "--restore-private"], checkout)    # the private data root (incident 2026-12-14)
    assert calls[2][0][:5] == [py, "-I", "-B", "-c", ht.SMOKE] and calls[2][0][5:] == ["db/archive_warehouse.py"] and calls[2][1] == checkout
    assert said == ["smoke import: dt and 1 scripts"] * 3
    with pytest.raises(ht.MoveFailed, match=r"rebuild the environments failed \(exit 3\)"):
        ht.prepare_clone(checkout, "svc", run=lambda argv, cwd=None: (3, "uv failed"))
    seen = []

    def restore_fails(argv, cwd=None):
        seen.append(argv)
        return (1, "[private] FAIL") if "--restore-private" in argv else (0, "built")
    with pytest.raises(ht.MoveFailed, match=r"restore the private data root failed \(exit 1\)"):
        ht.prepare_clone(checkout, "svc", run=restore_fails)
    assert not any(ht.SMOKE in a for a in seen)                                       # nothing after a failed restore
    seen = []

    def import_fails(argv, cwd=None):
        seen.append(argv[0])
        return (1, "ModuleNotFoundError") if len(seen) == 3 else (0, "built")
    with pytest.raises(ht.MoveFailed, match=r"import the scripts failed \(exit 1\)"):
        ht.prepare_clone(checkout, "svc", run=import_fails)


def test_every_script_each_roles_units_run_in_this_repository_is_found_for_the_import():
    for role in ht.HOST_ROLES:
        scripts = ht.clone_scripts(ht.ROOT, role)
        assert scripts == sorted(set(scripts), key=scripts.index)
        assert all((ht.ROOT / s).is_file() for s in scripts), role


def test_the_command_line_moves_and_shows_the_clone_with_its_own_record_and_has_no_back(clone, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(ht, "prepare_clone", lambda checkout, role, run=None: [f"prepared for {role}"])
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--show"])
    assert rc == 0 and f"clone at {clone['c2']}, clean" in out and "0 recorded moves" in out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--to", "data-platform-0.1.0"])
    assert rc == 2 and "--role" in out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--role", "svc", "--to", "data-platform-0.1.0"])
    assert rc == 0 and "prepared for svc" in out and f"from {clone['c2']} to {clone['c1']} (tag data-platform-0.1.0)" in out, out
    assert clone["record"].is_file() and _head(clone["path"]) == clone["c1"]
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--role", "svc", "--back"])   # a rollback is a redeploy (decision 0073)
    assert rc == 2 and "promote.yml rollback's deploy job" in out and _head(clone["path"]) == clone["c1"], out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--role", "svc", "--to", "data-platform-0.2.0"])
    assert rc == 0 and _head(clone["path"]) == clone["c2"], out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--show"])
    assert rc == 0 and "2 recorded moves" in out and f"{clone['c1'][:10]} -> {clone['c2'][:10]}  moved" in out
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--role", "svc", "--to", "data-platform-0.3.0"])
    assert rc == 2 and out.startswith("refused:") and "is not on origin/main" in out
    monkeypatch.setattr(ht, "prepare_clone", lambda checkout, role, run=None: (_ for _ in ()).throw(ht.MoveFailed("import failed")))
    rc, out = _run(monkeypatch, capsys, ["checkout", "--target", "clone", "--role", "svc", "--to", "data-platform-0.1.0"])
    assert rc == 1 and out.startswith("failed:") and _head(clone["path"]) == clone["c2"]


# ---- the job-started hook of an ESI account's deploy runner (decision 0073)


HOOK = ROOT / "orchestration" / "host" / "deploy_runner_hook.sh"
PROMOTE_ON_MAIN = {"GITHUB_REPOSITORY": ht.CLONE_ORIGIN_NAME, "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_WORKFLOW_REF": f"{ht.CLONE_ORIGIN_NAME}/.github/workflows/promote.yml@refs/heads/main"}


@pytest.mark.skipif(sys.platform == "win32", reason="the hook runs on the ESI account's Linux")
@pytest.mark.parametrize("change, said", [
    ({}, None),
    ({"GITHUB_EVENT_NAME": "workflow_run"}, None),
    ({"GITHUB_EVENT_NAME": "pull_request"}, "the event is 'pull_request'"),
    ({"GITHUB_EVENT_NAME": "push"}, "the event"),
    ({"GITHUB_REPOSITORY": "someone/power-grid-digital-twin"}, "the repository"),
    ({"GITHUB_REF": "refs/heads/feature"}, "the ref"),
    ({"GITHUB_WORKFLOW_REF": f"{ht.CLONE_ORIGIN_NAME}/.github/workflows/gates.yml@refs/heads/main"}, "the workflow"),
    ({"GITHUB_WORKFLOW_REF": f"{ht.CLONE_ORIGIN_NAME}/.github/workflows/promote.yml@refs/heads/feature"}, "the workflow"),
    ({"GITHUB_WORKFLOW_REF": None}, "the workflow"),
])
def test_the_runners_hook_accepts_promote_on_main_alone(change, said, tmp_path):
    env = {k: v for k, v in {**PROMOTE_ON_MAIN, **change, "PATH": "/usr/bin:/bin"}.items() if v is not None}
    r = subprocess.run(["bash", str(_hook_in_a_clone(tmp_path))], env=env, capture_output=True, text=True, timeout=30)
    if said is None:
        assert r.returncode == 0 and "accepted" in r.stdout, r.stderr
    else:
        assert r.returncode != 0 and said in r.stderr and "refused" in r.stderr, (r.returncode, r.stderr)


def _hook_in_a_clone(root):
    """A copy of the hook in a stand-in clone at `root`: the hook archives the stale git locks of its own clone, never the real checkout's."""
    hook = root / "orchestration" / "host" / HOOK.name
    hook.parent.mkdir(parents=True)
    hook.write_bytes(HOOK.read_bytes())
    return hook


@pytest.mark.skipif(sys.platform == "win32", reason="the hook runs on the ESI account's Linux")
def test_the_runners_hook_archives_a_stale_git_lock_and_keeps_a_fresh_one_or_one_a_git_process_holds(tmp_path):
    """#355: a .git/config.lock or .git/index.lock that a cancelled job left, in the job's workspace or the hook's clone, is moved to
    .git/archive/ with a UTC stamp, one line each, when it is older than 10 minutes and no git process names that checkout. pgrep is a stand-in
    on PATH; the 'git process' is a real one whose working directory is the clone, so the hook's /proc check is the real one."""
    clone, work, stubs = tmp_path / "clone", tmp_path / "work", tmp_path / "bin"
    hook = _hook_in_a_clone(clone)
    stubs.mkdir()
    old = time.time() - 20 * 60
    locks = {}
    for name, repo, mtime in (("stale", work, old), ("fresh", work, None), ("held", clone, old)):
        lock = repo / ".git" / ("config.lock" if name == "stale" else "index.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        if mtime:
            os.utime(lock, (mtime, mtime))
        locks[name] = lock

    def run(pgrep):
        (stubs / "pgrep").write_text(f"#!/bin/sh\n{pgrep}\n", encoding="utf-8")
        (stubs / "pgrep").chmod(0o755)
        env = {**PROMOTE_ON_MAIN, "GITHUB_WORKSPACE": str(work), "PATH": f"{stubs}:/usr/bin:/bin"}
        r = subprocess.run(["bash", str(hook)], env=env, capture_output=True, text=True, timeout=30)
        assert r.returncode == 0 and r.stdout.rstrip().endswith("accepted promote.yml on main (workflow_dispatch)"), (r.stdout, r.stderr)
        return r

    git = subprocess.Popen(["sleep", "60"], cwd=clone)                 # a git process working in the clone
    try:
        r = run(f"echo {git.pid}")
    finally:
        git.kill()
        git.wait()
    assert not locks["stale"].exists() and locks["fresh"].exists() and locks["held"].exists()
    assert [line for line in r.stdout.splitlines() if "moved" in line] == [
        f"deploy_runner_hook: moved {locks['stale']} (older than 10 minutes, no git process) to {work}/.git/archive/"]
    assert [re.fullmatch(r"config\.lock\.\d{8}T\d{6}Z", p.name) is not None for p in (work / ".git" / "archive").iterdir()] == [True]
    r = run("exit 2")                                                   # no process list: kept
    assert locks["held"].exists() and f"kept {locks['held']}: pgrep failed" in r.stderr
    r = run("exit 1")                                                   # no git process at all: moved
    assert not locks["held"].exists() and len(list((clone / ".git" / "archive").glob("index.lock.*"))) == 1
    assert locks["fresh"].exists()


def test_the_hooks_repository_is_the_clones_origin():
    assert re.search(r"^REPOSITORY=" + re.escape(ht.CLONE_ORIGIN_NAME) + "$", HOOK.read_text(encoding="utf-8"), re.M)


def test_every_oncalendar_weekday_range_runs_forwards():
    """systemd orders weekdays Mon..Sun and refuses a reversed range: `Sun..Fri` left pgdt-warehouse-pitr-diff.timer unstartable on ESI
    (systemd 249, 2026-12-10) and silently dropped one line of pgdt-warehouse-pitr-incr.timer. Sunday plus a range is `Sun,Mon..Fri`."""
    import re

    order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    text = (ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")
    ranges = re.findall(r"OnCalendar=\S*?\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\.\.(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", text)
    assert ranges, "the yaml has weekday ranges in its OnCalendar lines"
    reversed_ = [f"{a}..{b}" for a, b in ranges if order.index(a) > order.index(b)]
    assert not reversed_, f"reversed weekday ranges systemd refuses: {reversed_}"


# ---- migrate: the release's Flyway step (decision 0064; issue #551)


def test_migrate_runs_each_flyway_step_through_migrate_py_and_its_launcher_reaches_main(tmp_path):
    for step in ("validate", "migrate", "info"):
        argv = ht.migrate_argv(step, python="py", root=pathlib.Path("/r"))
        assert argv[:3] == ["py", "-I", "-c"] and argv[4] == str(pathlib.Path("/r", "db", "flyway"))
        assert argv[5:] == ["--target", "warehouse", "--release", step]        # migrate.py's release_flags: validate admits pending (#552)
    assert ht.MIGRATE_STEPS == ("validate", "migrate", "info")
    for other in ("repair", "clean", "baseline"):
        with pytest.raises(ValueError):
            ht.migrate_argv(other)
    # the launcher, run as a step runs it, reaches main() of the folder's migrate module with the step's arguments
    stub = tmp_path / "db" / "flyway"
    stub.mkdir(parents=True)
    (stub / "migrate.py").write_text("def main(argv):\n    print(' '.join(argv))\n    return 3\n", encoding="utf-8")
    argv = ht.migrate_argv("info", python=sys.executable, root=tmp_path)
    r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert argv[4] == str(stub) and r.returncode == 3 and r.stdout.strip() == "--target warehouse --release info", r.stderr
    assert "def main(" in (ROOT / "db" / "flyway" / "migrate.py").read_text(encoding="utf-8")


def test_the_releases_steps_reach_flyway_with_migrate_pys_release_flags(monkeypatch):
    # #552's production run of 2026-12-11 stopped at the release's validate on the pending 073 to 080; the release admits pending, nothing else.
    spec = importlib.util.spec_from_file_location("flyway_migrate_for_release", ROOT / "db" / "flyway" / "migrate.py")
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)
    ran = []
    monkeypatch.setattr(migrate, "connection", lambda target: ("jdbc:postgresql://127.0.0.1:5432/w", "pgdt_migrator"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run", lambda a, **k: ran.append(a) or types.SimpleNamespace(returncode=0))
    for step in ht.MIGRATE_STEPS:
        assert migrate.main(ht.migrate_argv(step)[5:]) == 0
    flags = {argv[-1]: [a for a in argv if a.startswith("-ignoreMigrationPatterns")] for argv in ran}
    assert flags == {"validate": list(migrate.release_flags("validate")), "migrate": [], "info": []}
    assert flags["validate"] == ["-ignoreMigrationPatterns=*:pending"]


def test_migrate_env_names_the_dsn_file_drops_every_other_route_and_finds_the_accounts_flyway(tmp_path):
    env = ht.migrate_env("/k/dsn", environ={"PATH": "/usr/bin", "DT_DSN": "x", "DT_DB_ROLE": "pgdt_ci_ro", "DT_DB_CONTAINER": "c", "KEEP": "1"},
                         home=tmp_path)
    assert env["PGDT_MIGRATOR_DSN_FILE"] == "/k/dsn" and env["KEEP"] == "1" and env["REDGATE_DISABLE_TELEMETRY"] == "true"
    assert not {"DT_DSN", "DT_DB_ROLE", "DT_DB_CONTAINER"} & set(env)
    assert env["PATH"].split(ht.os.pathsep) == [str(tmp_path / ".local" / "bin"), "/usr/bin"]
    assert ht.migrate_env("/k/dsn", environ=env, home=tmp_path)["PATH"] == env["PATH"]          # added once


class _Lock:
    """A stand-in for dt/db/lock.py: records each call and what the process's database route was at acquire."""

    class LockError(Exception):
        pass

    def __init__(self, refuse=False):
        self.refuse, self.calls = refuse, []

    def acquire(self, tool, **kw):
        self.calls.append(("acquire", ht.os.environ.get("DT_DSN"), ht.os.environ.get("DT_DB_ROLE")))
        if self.refuse:
            raise self.LockError("held by the gate")
        return "token"

    def release(self, token):
        self.calls.append(("release", token))


@pytest.mark.parametrize("fail_at", [None, "validate", "migrate", "info"])
def test_migrate_runs_validate_migrate_info_under_the_lock_and_stops_at_the_first_failure(monkeypatch, fail_at):
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_ci_ro")
    monkeypatch.delenv("DT_DSN", raising=False)
    dsn = "host=127.0.0.1 port=5432 dbname=w user=pgdt_migrator"
    lock, ran, said = _Lock(), [], []

    def run(argv, env):
        ran.append(argv[-1])
        assert env["PGDT_MIGRATOR_DSN_FILE"] == "/k/dsn" and "DT_DSN" not in env
        assert [c[0] for c in lock.calls] == ["acquire"]                               # every step inside the lock
        return 1 if argv[-1] == fail_at else 0

    rc = ht.run_migration(dsn, "/k/dsn", lock, run=run, say=said.append)
    steps = ["validate", "migrate", "info"]
    assert ran == (steps if fail_at is None else steps[:steps.index(fail_at) + 1])
    assert rc == (0 if fail_at is None else 1)
    assert lock.calls[0] == ("acquire", dsn, None) and lock.calls[-1] == ("release", "token")   # the advisory lock on that database
    assert ht.os.environ["DT_DB_ROLE"] == "pgdt_ci_ro" and "DT_DSN" not in ht.os.environ        # the process's own route is back
    if fail_at:
        assert said[-1].startswith(f"failed: flyway {fail_at} on warehouse exited 1") and "nothing retries" in said[-1]


def test_migrate_runs_nothing_when_the_lock_is_held():
    lock, ran, said = _Lock(refuse=True), [], []
    rc = ht.run_migration("host=127.0.0.1 user=pgdt_migrator", "/k/dsn", lock, run=lambda argv, env: ran.append(argv) or 0, say=said.append)
    assert rc == 1 and ran == [] and said == ["failed: the database write lock: held by the gate"]


def test_migrate_refuses_without_the_dsn_setting_or_a_state_folder(monkeypatch, capsys, tmp_path):
    _no_settings(monkeypatch, tmp_path)
    for name in ("PGDT_MIGRATOR_DSN_FILE", "PGDT_STATE_DIR"):
        monkeypatch.delenv(name, raising=False)
    called = []
    monkeypatch.setattr(ht, "run_migration", lambda *a, **k: called.append(a) or 0)
    rc, out = _run(monkeypatch, capsys, ["migrate"])
    assert rc == 2 and out.startswith("refused: the host setting PGDT_MIGRATOR_DSN_FILE is not set") and not called
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", str(tmp_path / "dsn"))
    rc, out = _run(monkeypatch, capsys, ["migrate"])
    assert rc == 2 and out.startswith("refused:") and "PGDT_DAG_STATE_DIR" in out and not called


@pytest.mark.parametrize("host, ok", [("127.0.0.1", True), ("10.1.2.3", False), ("localhost", False), ("/run/postgresql", False)])
def test_migrate_refuses_a_dsn_that_is_not_this_hosts_loopback(monkeypatch, tmp_path, host, ok):
    pytest.importorskip("psycopg")
    monkeypatch.delenv("PGDT_MIGRATOR_DSN_FILE", raising=False)
    f = tmp_path / "dsn"
    f.write_text(f"host={host} port=5432 dbname=w user=pgdt_migrator\n", encoding="utf-8")
    if ok:
        assert ht.migrator_dsn(f).startswith("host=127.0.0.1")
    else:
        with pytest.raises(ht.Refused, match="127.0.0.1"):
            ht.migrator_dsn(f)
    assert "PGDT_MIGRATOR_DSN_FILE" not in ht.os.environ                               # the setting is not left in this process
    f.write_text("host=127.0.0.1 port=5432 dbname=w user=postgres\n", encoding="utf-8")
    with pytest.raises(SystemExit):                                                    # dt/db's reader: not the migration role
        ht.migrator_dsn(f)


# ---- migrate: every target the host declares, pgdt_pub after the warehouse (#832)


def _flyway_migrate():
    spec = importlib.util.spec_from_file_location("flyway_migrate_for_targets", ROOT / "db" / "flyway" / "migrate.py")
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)
    return migrate


def test_the_release_targets_are_migrate_pys_targets_with_their_settings_warehouse_first():
    migrate = _flyway_migrate()
    assert list(ht.MIGRATE_TARGETS) == ["warehouse", "pub"] and ht.REQUIRED_TARGET == "warehouse"
    assert ht.MIGRATE_TARGETS == {t: migrate.TARGETS[t]["setting"] for t in ht.MIGRATE_TARGETS}
    assert ht.MIGRATOR_SETTING == "PGDT_MIGRATOR_DSN_FILE"
    with pytest.raises(ValueError):
        ht.migrate_argv("info", target="dbt")


def test_the_target_list_follows_the_host_setting():
    settings = {"PGDT_MIGRATOR_DSN_FILE": "/k/wh", "PGDT_PUB_MIGRATOR_DSN_FILE": "/k/pub"}
    assert ht.migrate_targets(settings.get) == [("warehouse", "/k/wh"), ("pub", "/k/pub")]
    assert ht.migrate_targets({"PGDT_MIGRATOR_DSN_FILE": "/k/wh", "PGDT_PUB_MIGRATOR_DSN_FILE": ""}.get) == [("warehouse", "/k/wh")]
    assert ht.migrate_targets({"PGDT_MIGRATOR_DSN_FILE": "/k/wh"}.get) == [("warehouse", "/k/wh")]
    with pytest.raises(ht.Refused, match="PGDT_MIGRATOR_DSN_FILE is not set"):                  # the warehouse is never optional
        ht.migrate_targets({"PGDT_PUB_MIGRATOR_DSN_FILE": "/k/pub"}.get)


def test_the_pub_run_uses_pub_toml_and_the_same_release_flags(monkeypatch, tmp_path):
    migrate = _flyway_migrate()
    for step in ht.MIGRATE_STEPS:
        assert ht.migrate_argv(step, target="pub")[5:] == ["--target", "pub", "--release", step]
    env = ht.migrate_env("/k/pub", environ={"PATH": "/usr/bin"}, home=tmp_path, target="pub")
    assert env["PGDT_PUB_MIGRATOR_DSN_FILE"] == "/k/pub" and "PGDT_MIGRATOR_DSN_FILE" not in env
    ran, targets = [], []
    monkeypatch.setattr(migrate, "connection", lambda target: targets.append(target) or ("jdbc:postgresql://127.0.0.1:5432/pgdt_pub", "pgdt_migrator"))
    monkeypatch.setattr(migrate.shutil, "which", lambda name: "/usr/bin/flyway")
    monkeypatch.setattr(migrate.subprocess, "run", lambda a, **k: ran.append(a) or types.SimpleNamespace(returncode=0))
    for target in ht.MIGRATE_TARGETS:
        for step in ht.MIGRATE_STEPS:
            assert migrate.main(ht.migrate_argv(step, target=target)[5:]) == 0
    assert targets == ["warehouse"] * 3 + ["pub"] * 3
    configs = [next(a for a in argv if a.startswith("-configFiles=")) for argv in ran]
    assert configs == [f"-configFiles={migrate.TARGETS['warehouse']['config']}"] * 3 + [f"-configFiles={migrate.TARGETS['pub']['config']}"] * 3
    assert migrate.TARGETS["pub"]["config"].name == "pub.toml"
    flags = [(argv[-1], [a for a in argv if a.startswith("-ignoreMigrationPatterns")]) for argv in ran]
    assert flags[:3] == flags[3:] == [(s, list(migrate.release_flags(s))) for s in ht.MIGRATE_STEPS]


def _migrate_both(monkeypatch, tmp_path, fail=None, refuse=None):
    """migrate_main with both targets declared; `fail` is (target, step) whose Flyway run exits 1, `refuse` a target whose DSN is refused."""
    _no_settings(monkeypatch, tmp_path)
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", "/k/wh")
    monkeypatch.setenv("PGDT_PUB_MIGRATOR_DSN_FILE", "/k/pub")
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path))

    def dsn(dsn_file, target="warehouse"):
        if target == refuse:
            raise ht.Refused(f"the DSN of {target} is not this host's")
        return f"host=127.0.0.1 port=5432 dbname={target} user=pgdt_migrator"

    monkeypatch.setattr(ht, "migrator_dsn", dsn)
    lock, ran = _Lock(), []

    def run(argv, env):
        target = argv[argv.index("--target") + 1]
        ran.append((target, argv[-1]))
        assert env[ht.MIGRATE_TARGETS[target]] == {"warehouse": "/k/wh", "pub": "/k/pub"}[target]
        return 1 if (target, argv[-1]) == fail else 0

    return ht.migrate_main(None, lock=lock, run=run), ran, lock


def test_migrate_runs_every_declared_target_in_order_each_under_its_own_lock(monkeypatch, tmp_path, capsys):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path)
    steps = list(ht.MIGRATE_STEPS)
    assert rc == 0 and ran == [("warehouse", s) for s in steps] + [("pub", s) for s in steps]
    acquired = [c[1] for c in lock.calls if c[0] == "acquire"]
    assert acquired == ["host=127.0.0.1 port=5432 dbname=warehouse user=pgdt_migrator", "host=127.0.0.1 port=5432 dbname=pub user=pgdt_migrator"]
    assert [c[0] for c in lock.calls] == ["acquire", "release", "acquire", "release"]
    out = capsys.readouterr().out
    assert "release migration targets, in order: warehouse, pub" in out and "migrated warehouse:" in out and "migrated pub:" in out


@pytest.mark.parametrize("fail", [("warehouse", "validate"), ("warehouse", "info"), ("pub", "migrate")])
def test_a_failure_on_one_target_stops_the_step_and_names_the_target(monkeypatch, tmp_path, capsys, fail):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path, fail=fail)
    assert rc == 1 and ran[-1] == fail
    out = capsys.readouterr().out
    assert f"failed: flyway {fail[1]} on {fail[0]} exited 1" in out and f"the release's migration stopped at {fail[0]}" in out
    if fail[0] == "warehouse":
        assert not [t for t, _ in ran if t == "pub"] and "not run: pub" in out
    assert lock.calls[-1] == ("release", "token")


def test_a_refused_pub_dsn_stops_the_step_before_any_target_is_migrated(monkeypatch, tmp_path, capsys):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path, refuse="pub")
    assert rc == 2 and ran == [] and lock.calls == []
    assert "refused: the DSN of pub is not this host's" in capsys.readouterr().out
