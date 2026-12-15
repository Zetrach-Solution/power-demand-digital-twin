"""RUNBOOK's SLO 3, data freshness, names a measurement that runs (#1048).

The row once said `governance/check_backup_fresh.py` measured it from the watchdog, which never ran that script. So the "Measured by" cell is held to
the repository: every file it names exists, every Healthchecks check it names is in infra/terraform/healthchecks, and every script it names is run by an
enabled declaration of conf/deploy/host_tasks.yaml that pings one of those checks. Narrow on purpose: this row only, no docs linter.
"""

import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
RUNBOOK = REPO / "RUNBOOK.md"
HEALTHCHECKS = REPO / "infra" / "terraform" / "healthchecks" / "main.tf"
HOST_TASKS = REPO / "conf" / "deploy" / "host_tasks.yaml"
PATH = re.compile(r"^[\w.-]+(?:/[\w.-]+)+\.\w+$")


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


def pinging(declarations: dict, script: str) -> set[str]:
    """The Healthchecks checks pinged by the enabled declarations whose text runs `script`."""
    out: set[str] = set()
    for section in declarations.values():
        if not isinstance(section, dict):
            continue
        for entry in section.values():
            if isinstance(entry, dict) and entry.get("enabled") and script in yaml.safe_dump(entry):
                out |= set(entry.get("healthchecks") or [])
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
