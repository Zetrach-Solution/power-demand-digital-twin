"""The accepted risks of the image vulnerability gate, `.grype.yaml` (#1317; RUNBOOK, "Images are built once per merge").

Grype's ignore rules have no expiry field, so each rule carries its date in `reason`, and this test enforces it: every rule names the
vulnerability, the package and its version, and an acceptance date that has not passed and lies at most 92 days ahead.

Cost: milliseconds. Harm it prevents: an acceptance that outlives its date, or one broad enough to hide the same finding in another
package or version. It runs on a pull request only when `.grype.yaml` or this file changes (contract_scope's selection), and in the
nightly full suite on main, where an expired acceptance turns main red and `incident_main_red.yml` opens the incident.
Owner: the Lead. Retires when Grype gains a native expiry field for ignore rules.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re
import zoneinfo

import yaml

CONFIG = pathlib.Path(__file__).resolve().parents[2] / ".grype.yaml"
REASON = re.compile(r"accepted until (\d{4}-\d{2}-\d{2}) \(#\d+\): .+")
MAX_DAYS = 92


def rules() -> list:
    doc = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and set(doc) == {"only-fixed", "ignore"}, "`.grype.yaml` holds `only-fixed` and the `ignore:` rules only"
    assert doc["only-fixed"] is True                                                    # the gate is on findings with a fix (#1414)
    assert isinstance(doc["ignore"], list)
    return doc["ignore"]


def test_every_accepted_risk_names_its_package_version_and_an_expiry_that_has_not_passed():
    today = dt.datetime.now(zoneinfo.ZoneInfo("Asia/Tokyo")).date()
    for rule in rules():
        pkg = rule.get("package") or {}
        assert rule.get("vulnerability") and pkg.get("name") and pkg.get("version"), rule
        m = REASON.fullmatch(str(rule.get("reason", "")))
        assert m, f"{rule}: the reason is not `accepted until YYYY-MM-DD (#NNNN): <why>`"
        until = dt.date.fromisoformat(m.group(1))
        assert until >= today, f"{rule['vulnerability']} {pkg['name']} {pkg['version']}: the acceptance ended {until}; delete the rule or ask the project lead"
        assert until <= today + dt.timedelta(days=MAX_DAYS), f"{rule['vulnerability']}: {until} is more than {MAX_DAYS} days ahead"


def test_the_reason_pattern_holds_a_good_rule_and_refuses_one_without_a_date():
    assert REASON.fullmatch("accepted until 2027-03-21 (#1124): the bullseye base, until the move to trixie")
    assert not REASON.fullmatch("accepted: the bullseye base")
