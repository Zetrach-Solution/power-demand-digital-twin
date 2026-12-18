"""RUNBOOK's SLO 3, data freshness, names a measurement that runs (#1048).

The row once said `governance/check_backup_fresh.py` measured it from the watchdog, which never ran that script. So the "Measured by" cell is held to
the repository: every file it names exists, every Healthchecks check it names is in infra/terraform/healthchecks, and every script it names is run by an
enabled declaration that pings one of those checks: an entry of conf/deploy/host_tasks.yaml, or a timer file of conf/deploy/systemd (decision 0079).
Narrow on purpose: this row only, no docs linter.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
RUNBOOK = REPO / "RUNBOOK.md"
HEALTHCHECKS = REPO / "infra" / "terraform" / "healthchecks" / "main.tf"
HOST_TASKS = REPO / "conf" / "deploy" / "host_tasks.yaml"
UNITS = REPO / "conf" / "deploy" / "systemd"
PATH = re.compile(r"^[\w.-]+(?:/[\w.-]+)+\.\w+$")
PING = re.compile(r"orchestration/liveness_ping\.py\s+([a-z0-9-]+)")  # how a unit's service pings a Healthchecks check


def slo_row(text: str, number: int) -> list[str]:
    """The cells of the Service levels table row `number`."""
    for line in text.splitlines():
        if line.startswith(f"| {number} | **"):
            return [c.strip() for c in line.strip().strip("|").split("|")]
    raise AssertionError(f"RUNBOOK has no Service levels row {number}")


def named(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def check_keys(tf: str) -> set[str]:
    return set(re.findall(r'^\s+"([a-z0-9-]+)" = \{', tf, re.M))


def pinging(declarations: dict, script: str, units: pathlib.Path = UNITS) -> set[str]:
    """The Healthchecks checks pinged by the enabled declarations whose text runs `script`: the entries of the declared file (`enabled`,
    `healthchecks`), and the <folder>/*.timer files of `units` (decision 0079) whose .service runs it. A timer file is enabled when it has an
    [Install] line, the rule install_user_env.sh step 5 enables it by; its checks are the ones its service pings with liveness_ping.py."""
    out: set[str] = set()
    for section in declarations.values():
        if not isinstance(section, dict):
            continue
        for entry in section.values():
            if isinstance(entry, dict) and entry.get("enabled") and script in yaml.safe_dump(entry):
                out |= set(entry.get("healthchecks") or [])
    runs = re.compile(r"(?<![\w./-])" + re.escape(script) + r"(?![\w.])")
    for timer in sorted(units.glob("*/*.timer")):
        service = timer.with_suffix(".service").read_text(encoding="utf-8")
        if re.search(r"^\[Install\]$", timer.read_text(encoding="utf-8"), re.M) and runs.search(service):
            out |= set(PING.findall(service))
    return out


def measured_by() -> str:
    return slo_row(RUNBOOK.read_text(encoding="utf-8"), 3)[2]


def test_every_file_slo_3_names_exists():
    paths = [n for n in named(measured_by()) if PATH.match(n)]
    assert paths, "SLO 3 names no file: it must cite the check or script that measures it"
    missing = [p for p in paths if not (REPO / p).is_file()]
    assert not missing, f"SLO 3 names files that do not exist: {missing}"


def test_slo_3_names_healthchecks_checks_that_exist():
    checks = set(named(measured_by())) & check_keys(HEALTHCHECKS.read_text(encoding="utf-8"))
    assert checks, "SLO 3 names no Healthchecks check of infra/terraform/healthchecks"


def test_every_script_slo_3_names_runs_enabled_and_pings_a_check_slo_3_names():
    cell = measured_by()
    checks = set(named(cell)) & check_keys(HEALTHCHECKS.read_text(encoding="utf-8"))
    declarations = yaml.safe_load(HOST_TASKS.read_text(encoding="utf-8"))
    scripts = [
        n for n in named(cell) if PATH.match(n) and n.endswith(".py") and not n.startswith("tests/")
    ]
    assert scripts
    for script in scripts:
        assert pinging(declarations, script) & checks, (
            f"{script}: no enabled declaration runs it and pings a check SLO 3 names"
        )


def test_the_checks_bite_on_the_old_claim():
    old = "`governance/check_backup_fresh.py`, run by `verify.py` and, by design, by the watchdog (`PGDT_DatabaseWatchdog`)."
    keys = check_keys(HEALTHCHECKS.read_text(encoding="utf-8"))
    assert not set(named(old)) & keys
    declarations = yaml.safe_load(HOST_TASKS.read_text(encoding="utf-8"))
    assert not pinging(declarations, "governance/check_backup_fresh.py") & {
        "watchdog-databases",
        "watchdog-exposure",
    }


def test_every_series_slo_2_names_is_recorded_by_the_rules():
    """SLO 2, latency, is measured by the metrics store (#482): every `pgdt:` series its "Measured by" cell names is a record of
    conf/observability/rules.yaml, so the row cannot name a series the store does not make."""
    series = [n for n in named(slo_row(RUNBOOK.read_text(encoding="utf-8"), 2)[2]) if n.startswith("pgdt:")]
    assert series, "SLO 2 names no recorded series of the metrics store"
    rules = yaml.safe_load((REPO / "conf" / "observability" / "rules.yaml").read_text(encoding="utf-8"))
    recorded = {r["record"] for g in rules["groups"] for r in g["rules"] if "record" in r}
    assert not set(series) - recorded, f"SLO 2 names series rules.yaml does not record: {set(series) - recorded}"


def test_a_timer_file_counts_only_when_enabled_and_only_for_the_script_its_service_runs(tmp_path):
    """The unit-file half of pinging() bites: a timer file without [Install] is not enabled, and its service's pings count only for the
    script that service runs."""
    svc = tmp_path / "svc"
    svc.mkdir()
    (svc / "pgdt-a.service").write_text(
        "[Service]\nExecStart=python db/archive_warehouse.py\n"
        "ExecStopPost=python orchestration/liveness_ping.py warehouse-backup-svc fail\n",
        encoding="utf-8",
    )
    (svc / "pgdt-a.timer").write_text("[Timer]\nOnCalendar=daily\n", encoding="utf-8")
    assert pinging({}, "db/archive_warehouse.py", tmp_path) == set()
    (svc / "pgdt-a.timer").write_text(
        "[Timer]\nOnCalendar=daily\n\n[Install]\nWantedBy=timers.target\n", encoding="utf-8"
    )
    assert pinging({}, "db/archive_warehouse.py", tmp_path) == {"warehouse-backup-svc"}
    assert pinging({}, "db/pub/archive_pub.py", tmp_path) == set()
    assert pinging({}, "archive_warehouse.py", tmp_path) == set()
