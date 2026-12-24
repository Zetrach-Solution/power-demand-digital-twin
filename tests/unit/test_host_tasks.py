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
UNIT_FILES = ROOT / "conf" / "deploy" / "systemd"         # the ESI accounts' timers as unit files (decision 0079); tests/unit/test_host_unit_files.py
SVC_UNITS, PRD_UNITS = UNIT_FILES / "svc", UNIT_FILES / "prd"


def svc_unit(name):
    return (SVC_UNITS / name).read_text(encoding="utf-8")


def prd_unit(name):
    return (PRD_UNITS / name).read_text(encoding="utf-8")
DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
USER_SID = re.compile(r"S-1-5-21-\d")
# A path of one host, as the gate reads it: the pattern of the pre-commit hook no-host-path (.pre-commit-config.yaml).
HOST_PATH = re.compile(next(h for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
                            for h in r["hooks"] if h["id"] == "no-host-path")["entry"])

# The placeholder values the samples use: each stands for a folder of the host, and none is a path.
VALUES = {"SystemRoot": "[SystemRoot]", "USERPROFILE": "[USERPROFILE]", "PGDT_STATE_DIR": "[PGDT_STATE_DIR]",
          "PGDT_JOBS_CHECKOUT": "[PGDT_JOBS_CHECKOUT]",
          "PGDT_OPS_CHECKOUT": "[PGDT_OPS_CHECKOUT]", "PGDT_DB_STACK_DIR": "[PGDT_DB_STACK_DIR]", "DT_BACKUP_DIR": "[DT_BACKUP_DIR]",
          "DT_KEYCLOAK_BACKUP_DIR": "[DT_KEYCLOAK_BACKUP_DIR]", "PGDT_LEGACY_TASK_PREFIX": "LegacyStack_"}


def value(name):
    return VALUES[name]


# ---- the declared file as it is


def test_the_declared_file_loads_and_every_task_is_in_scope():
    d = ht.load(DECLARED)
    assert len(d["tasks"]) >= 5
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
        used = ht.placeholders({"tasks": {name: task}})
        assert "PGDT_MAIN_CHECKOUT" not in used, f"{name} runs code from the main checkout, which moves with every merge"
        if ht.JOBS_SETTING in used:
            on_jobs.add(name)
    assert "PGDT_DatabaseWatchdog" in on_jobs
    text = DECLARED.read_text(encoding="utf-8")
    assert "${PGDT_MAIN_CHECKOUT}" not in text, "a task or a target comment still names the main checkout"


def test_the_smoke_import_covers_every_script_the_jobs_run():
    scripts = ht.job_scripts(ROOT)
    assert "governance/watchdog.py" in scripts and "orchestration/availability_ping.py" not in scripts, scripts   # retired (#1117)
    # No Windows task runs liveness_ping.py itself; the script above imports it, so its import loads it. No Windows task runs a backup.
    assert "orchestration/liveness_ping.py" not in scripts and "db/archive_warehouse.py" not in scripts
    assert "import liveness_ping" in (ROOT / "governance" / "watchdog.py").read_text(encoding="utf-8")
    for s in scripts:
        source = (ROOT / s).read_text(encoding="utf-8")
        assert 'if __name__ == "__main__":' in source, f"{s}: importing it would run it"


def test_every_healthchecks_check_is_pinged_by_a_declared_task_or_timer_or_is_pending():
    d = ht.load(DECLARED)
    checks = ht.check_names()
    assert {"warehouse-backup-svc", "pub-backup-prd", "alerting-svc"} <= checks and "warehouse-backup" not in checks
    assert not {"members-site", "members-api", "docker-engine", "pub-database"} & checks           # retired with the blackbox exporter (#1117)
    assert not {"warehouse-backup-wsl", "keycloak-backup-wsl", "t0", "seal-backups"} & checks   # retired with the Windows exit (#744)
    # the WSL checks of the transition backups are held on the account by hand, outside local.checks, until #744's retirement of the Windows site
    assert not {"pub-backup-wsl", "offsite-backup-wsl"} & checks
    pinged = ({k for t in d["tasks"].values() for k in t.get("healthchecks", [])}
              | {k for f in UNIT_FILES.glob("*/*.service") for k in re.findall(r"orchestration/liveness_ping\.py ([\w-]+)", f.read_text(encoding="utf-8"))})
    assert pinged <= checks, sorted(pinged - checks)
    assert not pinged & set(d["pending_checks"]), "a check is both pinged and pending"
    assert pinged | set(d["pending_checks"]) == checks, sorted(checks - pinged - set(d["pending_checks"]))


def test_no_airflow_dag_pings_a_check():
    """Decision 0086: a scheduled DAG is judged by the metrics store's pgdt-airflow rules from Airflow's own metrics, not by a ping."""
    for dag_file in sorted((ROOT / "orchestration" / "dags").glob("*.py")):
        assert "liveness_ping" not in dag_file.read_text(encoding="utf-8"), dag_file.name
    assert list(ht.load(DECLARED)["pending_checks"]) == ["alerting-svc"]


def test_the_database_watchdog_runs_through_pythonw_so_no_console_window_opens():
    """The watchdog runs every 10 minutes; through python.exe each run opened a console window on the desktop.
    pythonw.exe opens none, and governance/watchdog.py starts every console program with CREATE_NO_WINDOW (tests/unit/test_watchdog.py)."""
    task = ht.load(DECLARED)["tasks"]["PGDT_DatabaseWatchdog"]
    assert [a["command"] for a in task["actions"]] == ["${PGDT_JOBS_CHECKOUT}\\.venv\\Scripts\\pythonw.exe"]
    assert [a["arguments"] for a in task["actions"]] == ['"${PGDT_JOBS_CHECKOUT}\\governance\\watchdog.py"']


def test_the_tasks_the_review_names_are_declared_and_the_ones_to_change_say_so():
    d = ht.load(DECLARED)
    for name in ("PGDT_Retention", "PGDT_Svc_ApiLan"):
        assert name in d["tasks"], name
    api_lan = d["tasks"]["PGDT_Svc_ApiLan"]                    # the retired Windows site's rollback upstream, disabled since 2026-12-19 (#744)
    assert api_lan["enabled"] is False and "2026-12-19" in api_lan["purpose"] and "#744" in api_lan["purpose"]
    for name in ("PGDT_LivenessPing",                                                                  # retired with the blackbox exporter (#1117)
                 "PGDT_PubBackup", "PGDT_AirflowDbBackup", "PGDT_KeycloakBackup", "${PGDT_LEGACY_TASK_PREFIX}Backup", "PGDT_SealBackups"):   # retired (#744)
        assert name not in d["tasks"], name
    text = DECLARED.read_text(encoding="utf-8")
    for wrapped in ("pw_retention.cmd",):
        assert f"{wrapped} retires" in text, wrapped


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
    assert ht.placeholders({"tasks": {"PGDT_Retention": task}}) >= {ht.OPS_SETTING, ht.JOBS_SETTING}
    args = ht.declared_record(task, value)["actions"][0]["arguments"]
    assert args.endswith('pw_retention.cmd "[PGDT_OPS_CHECKOUT]" "[PGDT_JOBS_CHECKOUT]"'), args      # the wrapper's %1 and %2
    out = ht.render(d, ["PGDT_Retention"])
    assert "$hs['PGDT_OPS_CHECKOUT'] = Get-HostSetting 'PGDT_OPS_CHECKOUT'" in out
    assert "if (-not (Test-Path (Join-Path $hs['PGDT_OPS_CHECKOUT'] '.git')))" in out
    assert out.index("the ops checkout is missing") < out.index("Register-ScheduledTask -TaskName 'PGDT_Retention'")
    other = ht.render(d, ["PGDT_DatabaseWatchdog"])
    assert "the ops checkout is missing" not in other and "PGDT_OPS_CHECKOUT" not in other


def test_the_airflow_database_backup_runs_on_esi_alone():
    """The one Airflow metadata backup is pgdt-airflow-db-backup of pgdt-svc (its unit files; its WSL timer retired at #744): the database,
    container, role and floor of pgdt_airflow_db, its own log, at 03:15 after the warehouse backup's 02:00 and 30-minute limit."""
    d = ht.load(DECLARED)
    service, timer = svc_unit("pgdt-airflow-db-backup.service"), svc_unit("pgdt-airflow-db-backup.timer")
    exec_line = next(ln for ln in service.splitlines() if ln.startswith("ExecStart="))
    assert "--container pgdt_airflow_db --database airflow --user airflow --min-bytes 4096" in exec_line
    assert "--log %h/pgdt/logs/archive_airflow.log" in exec_line and "liveness_ping.py airflow-db-backup-svc start" in service
    assert "PGDT_AirflowDbBackup" not in d["tasks"]
    assert "OnCalendar=*-*-* 03:15:00 Asia/Tokyo" in timer and "TimeoutStartSec=30min" in service


PRD_PINGED = {"pgdt-prd-keycloak-backup": "keycloak-backup-prd", "pgdt-prd-pub-backup": "pub-backup-prd", "pgdt-prd-offsite-backup": "offsite-backup-prd"}


def test_each_backup_and_the_off_site_copy_of_pgdt_prd_pings_its_own_check_from_its_unit():
    """#809: every service of pgdt-prd's unit files that runs a backup or the off-site copy pings exactly one check, a key of CHECKS:
    start before the run (ExecStartPre, `-` so a failed ping never stops it), then success or fail by $SERVICE_RESULT (ExecStopPost, which
    always exits 0). One check per job, so a success of one never clears another's failure; the grace of the 3-hour units is past their
    limit, so a killed run alarms as a failed one."""
    checks = healthchecks_tf.checks()
    texts = {f.stem: f.read_text(encoding="utf-8") for f in PRD_UNITS.glob("*.service")}
    feeds = {stem for stem, text in texts.items() if re.search(r"^ExecStart=\S+ db/(archive_\w+|pub/archive_pub)\.py", text, re.M)}
    restic = {stem for stem, text in texts.items() if re.search(r"^ExecStart=\S*/resticprofile ", text, re.M)}
    assert feeds == set(PRD_PINGED)                                # the restic units ping no check, as pgdt-svc's (decision 0071: the free plan's 20 are in use)
    assert restic == {"pgdt-prd-keycloak-restic", "pgdt-prd-pub-restic", "pgdt-prd-restic-check"} and not [s for s in restic if "liveness_ping" in texts[s]]
    for name, key in PRD_PINGED.items():
        service = texts[name]
        assert set(re.findall(r"liveness_ping\.py ([\w-]+)", service)) == {key} and key in checks, name
        py = "%h/pgdt/repo/.venv/bin/python orchestration/liveness_ping.py"
        assert f"ExecStartPre=-{py} {key} start" in service.splitlines(), name
        assert (f"ExecStopPost=/bin/sh -c 'if [ \"$SERVICE_RESULT\" = success ]; then {py} {key}; else {py} {key} fail; fi; exit 0'"
                in service.splitlines()), name
        assert "--healthcheck" not in service, "the unit pings; a --healthcheck would be a second sender"
        if "TimeoutStartSec=3h" in service:
            assert checks[key][2] > 3 * 3600, name
    assert len(set(PRD_PINGED.values())) == len(PRD_PINGED)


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
SYSTEM_TASK = _task("PGDT_SystemSample", [DAILY.format(at="02:30")],
                    [_exec("[SystemRoot]\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "-NoProfile -NonInteractive -Command Get-Date")],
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
  PGDT_SystemSample:
    purpose: a sample task of SYSTEM
    enabled: true
    triggers: [daily 02:30]
    account: SYSTEM
    logon_type: ServiceAccount
    run_level: HighestAvailable
    time_limit: PT72H
    actions:
      - command: '${SystemRoot}\\System32\\WindowsPowerShell\\v1.0\\powershell.exe'
        arguments: '-NoProfile -NonInteractive -Command Get-Date'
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
    lines, same = _compare(declared, _tasks_doc(OTHER, PING, DAILY_CHECK, SYSTEM_TASK, STACK, NOT_OURS))
    assert same, lines
    assert lines == ["not declared   LegacyStack_AutoStart: not PGDT's (lab_database's own)",
                     "same           PGDT_DailyCheck", "same           PGDT_LivenessPing",
                     "same           PGDT_StartLabStack", "same           PGDT_SystemSample"]


def test_the_retired_availability_task_is_a_difference_while_it_is_still_registered():
    """#1117: the blackbox exporter replaced availability_ping.py, so a PGDT_LivenessPing still registered on the host is live only, for the
    Lead to unregister; no declared task runs liveness_ping.py itself."""
    lines, same = ht.compare(ht.load(DECLARED), ht.live_tasks(_tasks_doc(AVAILABILITY)), lambda n: VALUES.get(n, f"[{n}]"))
    assert not same and any(line.startswith("live only      PGDT_LivenessPing") for line in lines), lines
    d = ht.load(DECLARED)
    assert "liveness_ping.py" not in " ".join(a.get("arguments", "") for t in d["tasks"].values() for a in t["actions"])


def test_case_in_a_path_is_not_a_difference(declared):
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK.replace("[SystemRoot]\\System32", "[SYSTEMROOT]\\system32"), SYSTEM_TASK, STACK))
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
    lines, same = _compare(declared, _tasks_doc(PING, planted, SYSTEM_TASK, STACK))
    assert not same
    assert any(x.startswith(expected) for x in lines), lines


def test_a_task_on_one_side_only_is_a_difference(declared):
    extra = _task("PGDT_Planted", [DAILY.format(at="04:00")], [_exec("planted.exe")])
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK, STACK, extra))
    assert not same
    assert "declared only  PGDT_SystemSample (not registered)" in lines
    assert "live only      PGDT_Planted (not in conf/deploy/host_tasks.yaml)" in lines


def test_accounts_are_compared_by_role_and_no_identifier_is_printed(declared):
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK.replace("[operator-sid]", "[another-sid]"), SYSTEM_TASK, STACK))
    assert not same and "differs        account operator: its tasks run as 2 different live accounts" in lines
    lines, same = _compare(declared, _tasks_doc(PING, DAILY_CHECK, SYSTEM_TASK.replace("S-1-5-18", "S-1-5-21-1-2-3-1001"), STACK))
    assert not same
    assert "differs        PGDT_SystemSample: account declared SYSTEM, live a user account" in lines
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
    rc, out = _run(monkeypatch, capsys, base, _tasks_doc(PING, DAILY_CHECK, SYSTEM_TASK, STACK).encode("utf-8"))
    assert rc == 0 and out.endswith("the live tasks are the declared ones\n"), out
    rc, out = _run(monkeypatch, capsys, base, _tasks_doc(PING, DAILY_CHECK, STACK).encode("utf-8"))
    assert rc == 1 and "declared only  PGDT_SystemSample" in out
    rc, out = _run(monkeypatch, capsys, base, b"")
    assert rc == 2 and "no task list on the input" in out
    rc, out = _run(monkeypatch, capsys, base, b"ERROR: Access is denied.\r\n")
    assert rc == 2 and "not task XML" in out


def test_compare_reads_a_file_and_refuses_a_placeholder_with_no_value(declared, tmp_path, monkeypatch, capsys):
    f = tmp_path / "tasks.xml"
    f.write_bytes(b"\xff\xfe" + _tasks_doc(PING, DAILY_CHECK, SYSTEM_TASK, STACK).encode("utf-16-le"))
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared), "--file", str(f)] + _sets())
    assert rc == 0, out
    sets = [x for n, v in VALUES.items() if n != "PGDT_DB_STACK_DIR" for x in ("--set", f"{n}={v}")]
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared), "--file", str(f)] + sets)
    assert rc == 2 and "${PGDT_DB_STACK_DIR} has no value here" in out


def test_a_host_setting_comes_from_the_host_env_file(declared, tmp_path, monkeypatch, capsys):
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_JOBS_CHECKOUT=[PGDT_JOBS_CHECKOUT]\nPGDT_LAB_DATABASE_DIR=[PGDT_DB_STACK_DIR]\nPGDT_LEGACY_TASK_PREFIX=LegacyStack_\n", encoding="utf-8")   # the retired name, read until the cut-over
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    for n in ("SystemRoot", "PGDT_STATE_DIR"):
        monkeypatch.setenv(n, VALUES[n])
    rc, out = _run(monkeypatch, capsys, ["compare", "--declared", str(declared)], _tasks_doc(PING, DAILY_CHECK, SYSTEM_TASK, STACK).encode("utf-8"))
    assert rc == 0, out


def test_render_escapes_quotes_and_dollars_and_resolves_nothing_itself(declared, monkeypatch, capsys):
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_DailyCheck", "--declared", str(declared)])
    assert rc == 0
    assert ('-Argument "--headless `"$($env:SystemRoot)\\System32\\cmd.exe`" /c $($env:PGDT_STATE_DIR)\\operator\\pingwrap\\pw_daily_check.cmd"'
            in out), out
    assert '-Description "a sample check, `"daily`" at `$07:30"' in out
    assert "New-ScheduledTaskTrigger -Daily -At '07:30'" in out
    assert "-UserId $operator -LogonType Interactive -RunLevel Limited" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_SystemSample", "--declared", str(declared)])
    assert "-UserId 'NT AUTHORITY\\SYSTEM' -LogonType ServiceAccount -RunLevel Highest" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_StartLabStack", "--declared", str(declared)])
    assert "$hs['PGDT_DB_STACK_DIR'] = Get-HostSetting 'PGDT_DB_STACK_DIR'" in out and "$t.Delay = 'PT1M'" in out
    rc, out = _run(monkeypatch, capsys, ["render", "PGDT_Absent", "--declared", str(declared)])
    assert rc == 2 and "is not a task or a user-space host unit of" in out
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


def _no_settings(monkeypatch, tmp_path):
    """No host setting from this machine: an empty host env file, and none of the names in the environment."""
    empty = tmp_path / "empty_host.env"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(empty))
    monkeypatch.delenv("PGDT_DAG_STATE_DIR", raising=False)


def test_render_prints_a_user_host_unit_as_declared(monkeypatch, capsys):
    """The user-space host's units (RUNBOOK, "A user-space host (no sudo)"): orchestration/host/install_user_env.sh reads each through
    `render <unit>`, with no host setting at hand."""
    d = ht.load(DECLARED)
    host_units = ht.user_host_units(d)
    assert host_units and not set(host_units) & {u for timer in d[ht.WSL_SECTION].values() for u in timer["units"]}
    for unit, (_, text) in host_units.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
        assert not ht.PLACEHOLDER.search(text)


@pytest.mark.parametrize("change, message", [
    (lambda t: t.pop("schedule"), "needs a schedule, a command and a list of healthchecks"),
    (lambda t: t["units"].pop("pgdt-sample-wsl.timer"), "a .timer among them"),
    (lambda t: t.update(colour="red"), "unknown fields"),
    (lambda t: t.pop("enabled"), "`enabled` must be true or false"),
    (lambda t: t["units"].update({"sample.service": "[Unit]\n"}), "is not named pgdt-"),
    (lambda t: t["units"].update({"pgdt-sample-wsl.service": "[Unit]\r\nDescription=x\r\n"}), "LF line ends"),
])
def test_a_malformed_wsl_timer_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(SAMPLE_DECLARED)
    timer = {"schedule": "daily", "command": "a sample", "healthchecks": [], "enabled": True,
             "units": {"pgdt-sample-wsl.service": "[Service]\nType=oneshot\n", "pgdt-sample-wsl.timer": "[Timer]\nOnCalendar=daily\n"}}
    doc[ht.WSL_SECTION] = {"sample": timer}
    p = tmp_path / "good.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert list(ht.load(p)[ht.WSL_SECTION]) == ["sample"]
    change(timer)
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


def test_the_transition_backups_are_exactly_the_backups_of_the_serving_stores_and_their_off_site_copy():
    """The review of #1031: until #744's retirement of the Windows site, the WSL timers that back up the Windows host's pgdt_pub and
    copy it off-site stay declared and enabled, and nothing else of the WSL runtime does (its warehouse backup and
    liveness ping retired with #744, the `lan` Keycloak's backup on 2026-12-21). The retire condition is written where the section and the checks are."""
    d = ht.load(DECLARED)
    kept = d[ht.WSL_SECTION]
    assert list(kept) == ["publication backup", "off-site copy"]
    assert all(timer["enabled"] and timer["healthchecks"] == [] for timer in kept.values())
    assert sorted(u for timer in kept.values() for u in timer["units"]) == sorted(
        f"pgdt-{n}-wsl.{kind}" for n in ("pub-backup", "offsite-backup") for kind in ("service", "timer"))
    text = DECLARED.read_text(encoding="utf-8")
    assert "Retire condition: #744's retirement of the Windows site" in text


def test_a_wsl_unit_may_name_only_host_settings(tmp_path):
    doc = yaml.safe_load(SAMPLE_DECLARED)
    doc[ht.WSL_SECTION] = {"sample": {"schedule": "daily", "command": "a sample", "healthchecks": [], "enabled": True, "units": {
        "pgdt-sample-wsl.service": "[Service]\nEnvironment=DT_PUB_BACKUP_DIR=${DT_PUB_BACKUP_DIR}\n",
        "pgdt-sample-wsl.timer": "[Timer]\nOnCalendar=daily\n"}}}
    p = tmp_path / "good.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert list(ht.load(p)[ht.WSL_SECTION]) == ["sample"]
    doc[ht.WSL_SECTION]["sample"]["units"]["pgdt-sample-wsl.service"] = "[Service]\nWorkingDirectory=${NOT_A_SETTING}\n"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match="which are not host settings"):
        ht.load(p)


def test_render_prints_a_service_account_unit_as_declared_and_the_role_svcs_timer_files_enable_the_backups(monkeypatch, capsys):
    """The data platform account pgdt-svc's units (to-do E13), read by install_user_env.sh --role svc as the user account's are: svc_host_services;
    its timers are unit files (decision 0079), the three backups enabled by their [Install] and the others written disabled. Airflow and MLflow
    run there alone: the WSL host declares no unit of theirs (decision 0070)."""
    d = ht.load(DECLARED)
    svc = ht.user_host_units(d, "svc")
    assert {"pgdt-db.service", "pgdt-airflow-db.service", "pgdt-airflow.service", "pgdt-mlflow.service"} <= set(svc)
    for unit, (_, text) in svc.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
    assert not set(svc) & {u for timer in d[ht.WSL_SECTION].values() for u in timer["units"]}   # no WSL unit of Airflow or MLflow
    assert {f.name for f in SVC_UNITS.glob("*.timer") if "[Install]" in f.read_text(encoding="utf-8")} == {
        "pgdt-warehouse-backup.timer", "pgdt-airflow-db-backup.timer", "pgdt-offsite-backup.timer"}
    assert set(ht.user_host_units(d, None)) == (set(ht.user_host_units(d, "user")) | set(ht.user_host_units(d, "stg")) | set(svc)
                                                | set(ht.user_host_units(d, "prd")))


STG_SERVICES = ("pgdt-stg-pubdb.service", "pgdt-stg-api.service", "pgdt-stg-web.service", "pgdt-stg-otelcol.service")


def test_the_role_stg_has_the_four_staging_services_and_the_role_user_none_of_them(monkeypatch, capsys):
    """The staging account pgdt-stg (#497, decision 0073 point 6): stg_host_services holds staging's four units alone, each named pgdt-stg-*,
    rendered as declared; the role user, the agent sandbox's account, installs none of them."""
    d = ht.load(DECLARED)
    stg = ht.user_host_units(d, "stg")
    assert tuple(stg) == STG_SERVICES
    for unit, (_, text) in stg.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
    assert not set(stg) & set(ht.user_host_units(d, "user"))
    assert not any(u.startswith("pgdt-stg-") for u in ht.user_host_units(d, "user"))


def test_the_role_prd_has_its_five_services_and_its_timers_are_unit_files(monkeypatch, capsys):
    """The production account pgdt-prd (to-do E21b), read by install_user_env.sh --role prd as the other accounts' are: prd_host_services; its
    timers are unit files (decision 0079), the Keycloak, publication and off-site backups and the check results enabled
    by their [Install], the others written disabled.
    Every one of its own units is named pgdt-prd-*, so no unit of another account's role is installed or replaced by it."""
    d = ht.load(DECLARED)
    prd = ht.user_host_units(d, "prd")
    own = list(prd) + [f.name for f in PRD_UNITS.iterdir()]
    assert own and all(u.startswith("pgdt-prd-") for u in own)
    assert not set(own) & (set(ht.user_host_units(d, "user")) | set(ht.user_host_units(d, "stg")) | set(ht.user_host_units(d, "svc")))
    assert {"pgdt-prd-pubdb.service", "pgdt-prd-api.service", "pgdt-prd-web.service", "pgdt-prd-kcdb.service", "pgdt-prd-keycloak.service"} <= set(prd)
    for unit, (_, text) in prd.items():
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == text, unit
        assert "127.0.0.1" not in text and "--publish 127." not in text, unit                  # the bind is the served file's, never a unit's literal
    assert {f.stem: "[Install]" in f.read_text(encoding="utf-8") for f in PRD_UNITS.glob("*.timer")} == {
        "pgdt-prd-keycloak-backup": True, "pgdt-prd-pub-backup": True, "pgdt-prd-offsite-backup": True, "pgdt-prd-check-results": True,
        "pgdt-prd-restore-drill": False, "pgdt-prd-offsite-drill": False, "pgdt-prd-quarantine-expiry": False,
        "pgdt-prd-keycloak-restic": False, "pgdt-prd-pub-restic": False, "pgdt-prd-restic-check": False}
    for stem, at in (("pgdt-prd-keycloak-backup", "01:45"), ("pgdt-prd-pub-backup", "02:50"), ("pgdt-prd-offsite-backup", "04:00")):
        when = [ln for ln in prd_unit(stem + ".timer").splitlines() if ln.startswith("OnCalendar=")]
        assert when == [f"OnCalendar=*-*-* {at}:00 Asia/Tokyo"], stem                         # the retired WSL timers' times (#744)


def test_the_production_web_unit_takes_its_tls_from_the_served_file_and_publishes_only_on_the_served_bind():
    """#468: a certificate path in the served file gives the site's certificate, mounted read-only; an empty one (the loopback mode, until the
    UPKI certificate) gives Caddy's internal CA and no mount. Either way the proxy publishes 8443 on PGDT_PRD_BIND only."""
    _, text = ht.user_host_units(ht.load(DECLARED), "prd")["pgdt-prd-web.service"]
    start = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    script = start.split("/bin/sh -c ", 1)[1]
    public, loopback = script.split('if [ -n "$$PGDT_PRD_TLS_CERT" ]; then ', 1)[1].split("; else ", 1)
    loopback, run = loopback.split("; fi; ", 1)
    assert '--env "GATEWAY_TLS=/certs/site.crt /certs/site.key"' in public
    assert 'type=bind,source="$$PGDT_PRD_TLS_CERT",target=/certs/site.crt,readonly' in public
    assert 'type=bind,source="$$PGDT_PRD_TLS_KEY",target=/certs/site.key,readonly' in public
    assert loopback == "set -- --env GATEWAY_TLS=internal" and "--mount" not in run and "GATEWAY_TLS" not in run
    assert ' "$$@" ' in run and run.startswith("exec %h/bin/docker run ")
    assert re.findall(r"--publish (\S+)", text) == ['"$$PGDT_PRD_BIND":8443:8443']
    assert "certificate" in text and "internal CA" in text                                           # the Description names both modes


def test_the_prd_backups_run_this_repositorys_scripts_against_the_production_containers():
    units = ht.user_host_units(ht.load(DECLARED), "prd")
    kc, pub = prd_unit("pgdt-prd-keycloak-backup.service"), prd_unit("pgdt-prd-pub-backup.service")
    off = prd_unit("pgdt-prd-offsite-backup.service")
    assert "db/archive_keycloak.py prd --log %h/pgdt/logs/archive_keycloak.log" in kc and "--healthcheck" not in kc
    assert "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in pub and "--name pgdt_pub_prd " in units["pgdt-prd-pubdb.service"][1]
    assert "db/archive_warehouse.py offsite --log %h/pgdt/logs/archive_offsite.log" in off
    for text in (kc, pub, off):
        for script in ht.unit_scripts(text):
            assert (ROOT / script).is_file(), script
        assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in text
    readers = {"DT_PUB_CONTAINER": ROOT / "db" / "pub" / "apply_pub.py"}
    for name, reader in readers.items():                                                     # each name a unit sets is one the code reads
        assert f'"{name}"' in reader.read_text(encoding="utf-8"), name
    assert set(ht.unit_environment(pub)) <= {"DOCKER_HOST", *readers}
    assert "pgdt-prd-availability-ping.service" not in units                                 # retired with the blackbox exporter (#1117)


def test_the_prd_restore_drill_runs_both_drills_against_the_production_containers_monthly_and_is_written_disabled():
    """To-do E24: the drill of the Keycloak archive, then of the publication database's, against the containers the backups read; declared disabled
    until the Lead has run it once by hand (no [Install], decision 0079), as svc's restore drill was declared before its script."""
    service, timer = prd_unit("pgdt-prd-restore-drill.service"), prd_unit("pgdt-prd-restore-drill.timer")
    assert "[Install]" not in timer
    assert [ln for ln in service.splitlines() if ln.startswith("ExecStart=")] == [
        "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --keycloak prd", "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py",
        "ExecStart=/bin/bash conf/deploy/restic/drill.sh keycloak", "ExecStart=/bin/bash conf/deploy/restic/drill.sh pub"]
    assert ht.unit_scripts(service) == ["db/pub/restore_drill.py"] and (ROOT / "db" / "pub" / "restore_drill.py").is_file()
    assert ht.unit_environment(service) == ["DOCKER_HOST", "DT_PUB_CONTAINER"] and "Environment=DT_PUB_CONTAINER=pgdt_pub_prd\n" in service
    assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in service and "Type=oneshot\n" in service and "Nice=" not in service
    assert "OnCalendar=Sun *-*-01..07 06:00:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer


def test_the_prd_off_site_restore_drill_downloads_the_recent_copies_with_rclone_and_restores_them_with_the_drill():
    """#486: a copy that came back from the remote is restored. rclone sync reads the remote and writes only the unit's cache folder (so it
    holds in the append-only mode), one folder per kind the production account copies; the archive drills then read those folders as their
    backup folders. Written disabled until the Lead has run it once by hand; the second Sunday keeps it off the local drill's."""
    service, timer = prd_unit("pgdt-prd-offsite-drill.service"), prd_unit("pgdt-prd-offsite-drill.timer")
    assert "[Install]" not in timer and "liveness_ping" not in service                          # written disabled, no Healthchecks check (decision 0079)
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
    return svc_unit("pgdt-offsite-check.service"), svc_unit("pgdt-offsite-check.timer")


def test_the_svc_off_site_copy_check_downloads_the_recent_warehouse_and_airflow_copies_and_opens_each_newest_with_the_key():
    """#486: the kinds pgdt-svc copies off site come back from the remote and open with the key. rclone sync reads the remote and writes
    only the unit's cache folder (so it holds in the append-only mode); 7zz t then opens the newest copy of each kind. Written disabled
    until the Lead has run it once by hand; the second Saturday keeps it off the restic drill (first Saturday) and the Sunday units."""
    service, timer = _svc_offsite_check()
    assert "[Install]" not in timer and "liveness_ping" not in service                          # written disabled, no Healthchecks check (decision 0079)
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
    env_file = tmp_path / "host.env"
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
    assert (seen / "stdin").read_text() == archive_warehouse.read_env(tmp_path / "host.env")[archive_warehouse.KEY_NAME] + "\n" == "s3cret key\n"


def test_the_prd_check_results_restore_check_its_own_database_then_load_its_rows_and_the_landing_folder_in_order():
    """#494: the account that owns the publication database is its only writer. Daily at 04:30, after the 02:50 backup and pgdt_check_results
    (04:00, ends by 04:24): the restore check against the source's own key numbers, its rows loaded even when it failed, then every file of the
    landing folder, then the restore check's exit code judged; the start and end pings of its own check, nothing published."""
    service, timer = prd_unit("pgdt-prd-check-results.service"), prd_unit("pgdt-prd-check-results.timer")
    assert "[Install]" in timer and set(re.findall(r"liveness_ping\.py ([\w-]+)", service)) == {"check-results-prd"}
    assert "db/pub/restore_check.py " in service and "--results-jsonl" in service    # what check_result.schedule_of() matches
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


def test_the_prd_quarantine_expiry_timer_is_written_disabled():
    """Decision 0055: the retention rule of the quarantine volumes, daily 05:30 Tokyo time, written disabled (no [Install]) with no Healthchecks check."""
    service, timer = prd_unit("pgdt-prd-quarantine-expiry.service"), prd_unit("pgdt-prd-quarantine-expiry.timer")
    assert "[Install]" not in timer and "liveness_ping" not in service
    assert "conf/deploy/staging_deploy.py expire --environment production --apply" in service and "WorkingDirectory=%h/pgdt/repo\n" in service
    assert "Environment=DOCKER_HOST=unix://%t/docker.sock\n" in service and "Type=oneshot\n" in service
    assert "OnCalendar=*-*-* 05:30:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer
    assert (ROOT / "conf" / "deploy" / "staging_deploy.py").is_file()


def test_the_svc_pitr_timers_and_the_weekly_drill_are_written_disabled():
    """Decision 0062: the four pgBackRest timers and the restore drill of pgdt-svc are written disabled (no [Install], decision 0079); the Lead
    enables them by a pull request, the drill's after a clean run by hand. The drill is weekly and the development database's source (#1355).
    The check unit and the drill ping their own Healthchecks check; the full, diff and incr backups ping none, their outcome judged by the check
    unit's freshness judge."""
    pings = {"pgdt-warehouse-pitr-full": [], "pgdt-warehouse-pitr-diff": [], "pgdt-warehouse-pitr-incr": [],
             "pgdt-warehouse-pitr-check": ["warehouse-pitr-check-svc"], "pgdt-restore-drill": ["restore-drill-svc"]}
    for stem, checks in pings.items():
        assert "[Install]" not in svc_unit(stem + ".timer"), stem
        assert sorted(set(re.findall(r"liveness_ping\.py ([\w-]+)", svc_unit(stem + ".service")))) == checks, stem
    drill, timer = svc_unit("pgdt-restore-drill.service"), svc_unit("pgdt-restore-drill.timer")
    assert "OnCalendar=Sun *-*-* 06:00:00 Asia/Tokyo\n" in timer and "Persistent=true\n" in timer
    assert "ExecStart=%h/pgdt/repo/.venv/bin/python db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --devdb-dump\n" in drill
    assert "TimeoutStartSec=12h\n" in drill and "Nice=" not in drill and "weekly" in drill


def test_the_metrics_store_its_gateway_collector_and_grafana_are_the_role_svcs_last_services_and_render_as_declared(monkeypatch, capsys):
    """Decision 0058 (E28 slices 1 and 2): the units pgdt-prometheus, pgdt-otelcol and pgdt-grafana, of pgdt-svc alone, written and never enabled by the installer
    (their entries have no `enabled: true`: RUNBOOK, "Observability on ESI (decision 0058)", enables them by hand). Their
    configuration is conf/observability/, read from the clone; tests/unit/test_observability_config.py holds its content."""
    d = ht.load(DECLARED)
    svc = ht.user_host_units(d, "svc")
    store = ["pgdt-prometheus.service", "pgdt-otelcol.service", "pgdt-grafana.service"]
    assert list(svc)[-8:] == store + ["pgdt-alert-github.service", "pgdt-alertmanager.service",     # then the alert containers (decision 0076)
                                      "pgdt-blackbox.service",                                       # the probe exporter (#1117)
                                      "pgdt-statsd-exporter.service",                                # Airflow's metrics exporter (#1349)
                                      "pgdt-svc-runner.service"]                                     # and the deploy runner (0073)
    for role in ("user", "stg", "prd"):
        assert not set(store) & set(ht.user_host_units(d, role)), role
    for name, unit in zip(("metrics store", "gateway collector", "diagnosis surface"), store, strict=True):
        assert set(d[ht.SVC_HOST_SERVICES][name]) == ht.SERVICE_FIELDS, name
        rc, out = _run(monkeypatch, capsys, ["render", unit])
        assert rc == 0 and out == d[ht.SVC_HOST_SERVICES][name]["units"][unit], unit
        for path in re.findall(r"%h/pgdt/repo/(conf/observability/[\w./-]+)", out):
            assert (ROOT / path).exists(), path
    assert "--config=%h/pgdt/repo/conf/observability/otelcol-gateway.yaml" in svc["pgdt-otelcol.service"][1]


@pytest.mark.parametrize("change, message", [
    (lambda d: d[ht.SVC_HOST_SERVICES]["Airflow"]["units"].update({"pgdt-airflow.service": "[Service]\nWorkingDirectory=${PGDT_DAG_STATE_DIR}\n"}),
     "names a placeholder"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"]["units"].update({"pgdt-dev-db.service": "[Service]\nType=simple\n"}), "is declared twice"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"].update(enabled=False), "needs exactly"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"].update(enabled="yes"), "`enabled: true` or no `enabled`"),
    (lambda d: d[ht.SVC_HOST_SERVICES]["MLflow"].update(start=True), "needs exactly"),
])
def test_a_malformed_service_account_unit_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(DECLARED.read_text(encoding="utf-8"))
    change(doc)
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


def test_the_lineage_units_alone_are_declared_enabled_and_render_enabled_lists_them_for_the_installer(monkeypatch, capsys):
    """#1543 (epic #1390, live state converges from git): an entry's `enabled: true` is what install_user_env.sh enables and starts
    (--now), read through `render --enabled <role>`; Marquez's three units are the one such entry, and every other service stays
    enabled by hand. The units print in the file's order: the database, the API, then the UI."""
    d = ht.load(DECLARED)
    declared = {(section, name) for section in ht.HOST_SERVICE_SECTIONS for name, e in d[section].items() if "enabled" in e}
    assert declared == {(ht.SVC_HOST_SERVICES, "lineage")} and d[ht.SVC_HOST_SERVICES]["lineage"]["enabled"] is True
    rc, out = _run(monkeypatch, capsys, ["render", "--enabled", "svc"])
    assert rc == 0 and out == "pgdt-marquez-db.service\npgdt-marquez.service\npgdt-marquez-web.service\n"
    for role in ("user", "stg", "prd"):
        rc, out = _run(monkeypatch, capsys, ["render", "--enabled", role])
        assert rc == 0 and out == "", role


def test_an_environment_line_with_more_than_one_plain_assignment_is_refused():
    assert ht.unit_environment("Environment=A=1\nEnvironment=B_2=\n") == ["A", "B_2"]
    with pytest.raises(ValueError, match="one NAME=value per line"):
        ht.unit_environment('Environment="A=1" B=2\n')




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
    _g(ops["clone"], "remote", "set-url", "origin", "https://github.com/Zetrach-Solution/power-demand-digital-twin.git")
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


@pytest.mark.parametrize("url", ["/srv/clones/power-demand-digital-twin", "https://github.com/someone-else/power-demand-digital-twin.git",
                                 f"https://github.com/Zetrach-Solution/pgdt-ops.git", f"https://example.test/github.com/{ht.CLONE_ORIGIN_NAME}.git",
                                 f"git@github.com:{ht.CLONE_ORIGIN_NAME}-fork.git"])
def test_an_origin_that_is_not_githubs_repository_is_refused_with_the_command_that_fixes_it(clone, url):
    _g(clone["path"], "remote", "set-url", "origin", url)
    with pytest.raises(ht.Refused, match=r"remote set-url origin git@github\.com:Zetrach-Solution/power-demand-digital-twin\.git"):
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
    common = "[Service]\nExecStart=/bin/bash %h/pgdt/repo/orchestration/host/install_user_env.sh --disk-budget\n"
    doc = {"user_host_timers": {"a": {"enabled": True, "units": {"a.service": other}}},
           "svc_host_timers": {"c": {"enabled": True, "units": {"c.service": other}}}}          # sections no role reads any more
    (checkout / "conf" / "deploy" / "host_tasks.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    for folder, text in (("common", common), ("svc", unit), ("prd", other)):                # the unit files (decision 0079)
        (checkout / "conf" / "deploy" / "systemd" / folder).mkdir(parents=True)
        (checkout / "conf" / "deploy" / "systemd" / folder / "pgdt-b.service").write_text(text, encoding="utf-8")
    assert ht.clone_scripts(checkout, "svc") == ["db/archive_warehouse.py"]            # a script's own path; `bash x.sh` is not a Python script
    assert ht.clone_scripts(checkout, "prd") == ["orchestration/other_role.py"]
    (checkout / "conf" / "deploy" / "systemd" / "common" / "pgdt-b.service").write_text(other, encoding="utf-8")
    assert ht.clone_scripts(checkout, "svc") == ["orchestration/other_role.py", "db/archive_warehouse.py"]   # common/ is every role's
    (checkout / "conf" / "deploy" / "systemd" / "common" / "pgdt-b.service").write_text(common, encoding="utf-8")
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
    ({"GITHUB_REPOSITORY": "someone/power-demand-digital-twin"}, "the repository"),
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
    text = "".join(f.read_text(encoding="utf-8") for f in [ROOT / "conf" / "deploy" / "host_tasks.yaml", *UNIT_FILES.glob("*/*.timer")])
    ranges = re.findall(r"OnCalendar=\S*?\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\.\.(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b", text)
    assert ranges, "the yaml and the unit files have weekday ranges in their OnCalendar lines"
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
    from dt.db import logins
    monkeypatch.setattr(logins, "apply", lambda dsns, say=print: ran.append(("logins", tuple(dsns))) or 0)   # its own tests below

    def run(argv, env):
        target = argv[argv.index("--target") + 1]
        ran.append((target, argv[-1]))
        assert env[ht.MIGRATE_TARGETS[target]] == {"warehouse": "/k/wh", "pub": "/k/pub"}[target]
        return 1 if (target, argv[-1]) == fail else 0

    return ht.migrate_main(None, lock=lock, run=run), ran, lock


def test_migrate_runs_every_declared_target_in_order_each_under_its_own_lock(monkeypatch, tmp_path, capsys):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path)
    steps = list(ht.MIGRATE_STEPS)
    assert rc == 0 and ran == [("warehouse", s) for s in steps] + [("pub", s) for s in steps] + [("logins", ("warehouse", "pub"))]
    acquired = [c[1] for c in lock.calls if c[0] == "acquire"]
    assert acquired == ["host=127.0.0.1 port=5432 dbname=warehouse user=pgdt_migrator", "host=127.0.0.1 port=5432 dbname=pub user=pgdt_migrator"]
    assert [c[0] for c in lock.calls] == ["acquire", "release", "acquire", "release"]
    out = capsys.readouterr().out
    assert "release migration targets, in order: warehouse, pub" in out and "migrated warehouse:" in out and "migrated pub:" in out


@pytest.mark.parametrize("fail", [("warehouse", "validate"), ("warehouse", "info"), ("pub", "migrate")])
def test_a_failure_on_one_target_stops_the_step_and_names_the_target(monkeypatch, tmp_path, capsys, fail):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path, fail=fail)
    assert rc == 1 and ran[-1] == fail                                           # the logins' step runs only after every Flyway step passed
    out = capsys.readouterr().out
    assert f"failed: flyway {fail[1]} on {fail[0]} exited 1" in out and f"the release's migration stopped at {fail[0]}" in out
    if fail[0] == "warehouse":
        assert not [t for t, _ in ran if t == "pub"] and "not run: pub" in out
    assert lock.calls[-1] == ("release", "token")


def test_a_refused_pub_dsn_stops_the_step_before_any_target_is_migrated(monkeypatch, tmp_path, capsys):
    rc, ran, lock = _migrate_both(monkeypatch, tmp_path, refuse="pub")
    assert rc == 2 and ran == [] and lock.calls == []
    assert "refused: the DSN of pub is not this host's" in capsys.readouterr().out


# ---- migrate's last step: the machine logins' passwords (dt/db/logins.py, #1973), over a fake connection

WH_DSN = "host=127.0.0.1 port=15432 dbname=w user=pgdt_migrator"


class _Session:
    """A psycopg connection as logins.py uses it: pgconn.encrypt_password, execute, and the context manager."""

    def __init__(self, server, kw):
        self.server, self.kw = server, kw
        self.pgconn = types.SimpleNamespace(encrypt_password=self._encrypt)

    @staticmethod
    def _encrypt(password, user, algorithm):
        import hashlib
        assert algorithm == b"scram-sha-256"
        return b"SCRAM-SHA-256$4096:c2FsdA==$" + hashlib.sha256(user + password).hexdigest().encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, statement):
        self.server.statements.append((self.kw.get("user", "pgdt_migrator"), statement))
        if statement.startswith("ALTER ROLE") and self.server.deny:
            import psycopg
            raise psycopg.errors.InsufficientPrivilege("permission denied to alter role")
        return types.SimpleNamespace(fetchone=lambda: (self.kw["user"], "on"))


class _Server:
    def __init__(self, deny=False, hba=False):
        self.deny, self.hba, self.statements, self.sessions = deny, hba, [], []

    def connect(self, dsn, **kw):
        assert dsn == WH_DSN
        self.sessions.append({k: v for k, v in kw.items() if k != "password"})
        if "password" in kw and self.hba:
            import psycopg
            raise psycopg.OperationalError('no pg_hba.conf entry for host "127.0.0.1", user "pgdt_verify_ro"')
        return _Session(self, kw)


def _apply(tmp_path, server, file=None):
    from dt.db import logins
    said = []
    target = file or tmp_path / "cfg" / "verify_ro" / "password"
    rc = logins.apply({"warehouse": WH_DSN}, connect=server.connect, say=said.append, setting=lambda name: str(target))
    return rc, said, target


def test_the_password_file_is_made_owner_only_then_reused_and_the_server_gets_only_a_verifier(tmp_path, capsys):
    pytest.importorskip("psycopg")
    server = _Server()
    rc, said, f = _apply(tmp_path, server)
    password = f.read_text(encoding="utf-8").strip()
    assert rc == 0 and len(password) >= 43
    assert f.stat().st_mode & 0o777 == 0o600 and f.parent.stat().st_mode & 0o777 == 0o700
    assert said == ["pgdt_verify_ro: password file made; password set as pgdt_migrator; probe passed (current_user, read-only)"]
    alter = [s for who, s in server.statements if s.startswith("ALTER ROLE")]
    assert alter and alter[0].startswith("ALTER ROLE pgdt_verify_ro PASSWORD 'SCRAM-SHA-256$") and password not in alter[0]
    assert server.sessions[0] == {"autocommit": True} and server.sessions[1] == {"user": "pgdt_verify_ro"}   # as pgdt_migrator, then the probe
    rc, said, _ = _apply(tmp_path, server)                                          # a second release reuses the file and sets it again
    assert rc == 0 and f.read_text(encoding="utf-8").strip() == password and "password file reused" in said[0]
    assert len([s for _, s in server.statements if s.startswith("ALTER ROLE")]) == 2
    out = capsys.readouterr()
    assert password not in out.out + out.err + "".join(said)
    f.write_text("", encoding="utf-8")                                              # an empty file is made again
    assert _apply(tmp_path, server)[0] == 0 and f.read_text(encoding="utf-8").strip() not in ("", password)


def test_a_symlinked_or_group_readable_password_file_is_refused_and_left_untouched(tmp_path):
    pytest.importorskip("psycopg")
    real = tmp_path / "real"
    real.write_text("kept\n", encoding="utf-8")
    real.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(real)
    server = _Server()
    rc, said, _ = _apply(tmp_path, server, file=link)
    assert rc == 2 and said[0].startswith("refused: pgdt_verify_ro:") and "symlink" in said[0]
    real.chmod(0o640)
    rc, said, _ = _apply(tmp_path, server, file=real)
    assert rc == 2 and "group or other access" in said[0]
    assert real.read_text(encoding="utf-8") == "kept\n" and server.statements == [] and server.sessions == []


def test_permission_denied_on_alter_role_exits_1_naming_the_superusers_one_time_grant(tmp_path):
    pytest.importorskip("psycopg")
    rc, said, _ = _apply(tmp_path, _Server(deny=True))
    assert rc == 1 and said[0].startswith("failed: pgdt_verify_ro: pgdt_migrator may not set pgdt_verify_ro's password")
    assert "GRANT pgdt_verify_ro TO pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE" in said[0]


def test_a_pg_hba_refusal_of_the_probe_is_a_warning_naming_admit_tcp_roles(tmp_path):
    pytest.importorskip("psycopg")
    rc, said, _ = _apply(tmp_path, _Server(hba=True))
    assert rc == 0 and "warning: pg_hba.conf refuses pgdt_verify_ro over TCP" in said[0] and "record admit-tcp-roles" in said[0]


def test_the_login_is_skipped_when_its_target_was_not_migrated_and_its_setting_is_a_host_setting(tmp_path):
    from dt.db import logins
    assert logins.apply({"pub": WH_DSN}, connect=None, say=None, setting=lambda name: None) == 0
    assert logins.password_file("pgdt_verify_ro", lambda name: None) == pathlib.Path("~/.config/pgdt/verify_ro/password").expanduser()
    assert logins.password_file("pgdt_verify_ro", lambda name: str(tmp_path / "p")) == tmp_path / "p"
    assert {e["setting"] for e in logins.MACHINE_LOGINS.values()} <= ht.host_setting_names()
