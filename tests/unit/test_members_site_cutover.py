"""The members' site cut-over sheet (docs/runbook/members_site_cutover.md, #468) names only what the repository declares: every `pgdt-prd-`
unit is a unit of the production account (conf/deploy/host_tasks.yaml prd_host_services, or a file of conf/deploy/systemd/prd/,
decision 0079), every Healthchecks check is one orchestration/liveness_ping.py knows, every
repository file it names in code exists, and every RUNBOOK section it quotes is a heading of RUNBOOK.md. A step that names a unit or a
check that was renamed or retired fails here, not in the cut-over window.
"""

import importlib.util
import pathlib
import re

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
SHEET_PATH = REPO / "docs" / "runbook" / "members_site_cutover.md"
SHEET = SHEET_PATH.read_text(encoding="utf-8")
RUNBOOK = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")

UNIT = re.compile(r"\bpgdt-prd-[a-z0-9]+(?:-[a-z0-9]+)*(?:\.service|\.timer)?")
CHECK = re.compile(r"\bpgdt-((?:[a-z0-9]+-)+(?:prd|wsl))\b")
URL_FILE = re.compile(r"\b((?:[a-z0-9]+-)+prd)\.url\b")
RUNBOOK_QUOTE = re.compile(r'RUNBOOK,? "([^"]+)"')
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"`([^`]+)`")
REPO_FILE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.(?:py|sh|yaml|yml|md|json|tf)$")


def _prd_units():
    """The unit file names of the production account: its YAML section of services, and the folder of decision 0079."""
    declared = yaml.safe_load(
        (REPO / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")
    )
    names = {
        unit
        for entry in (declared.get("prd_host_services") or {}).values()
        for unit in entry.get("units") or {}
    }
    folder = REPO / "conf" / "deploy" / "systemd" / "prd"
    return names | {p.name for p in folder.iterdir() if p.suffix in (".service", ".timer")}


def _liveness_module():
    spec = importlib.util.spec_from_file_location(
        "pgdt_liveness_ping", REPO / "orchestration" / "liveness_ping.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _liveness_names():
    """Every check liveness_ping.py pings: NAMES, which holds the WSL checks of the transition backups (WSL_UNTIL_EXIT) while they stand. A retired
    check is in no table there (#744), so a sheet that still names one fails here."""
    return set(_liveness_module().NAMES)


def _prose(text):
    """The text outside fenced code blocks."""
    out, fence = [], None
    for line in text.splitlines():
        m = FENCE.match(line)
        if m:
            fence = None if fence and m.group(1)[0] == fence else (fence or m.group(1)[0])
            continue
        if fence is None:
            out.append(line)
    return "\n".join(out)


def unknown_units(text, units):
    """The `pgdt-prd-` names of `text` that are neither a declared unit file nor the stem of one."""
    stems = {u.rsplit(".", 1)[0] for u in units}
    return sorted({n for n in UNIT.findall(text) if n not in units and n not in stems})


def unknown_checks(text, names):
    """The Healthchecks checks `text` names (`pgdt-<key>` ending -prd or -wsl, and `<key>.url`) whose key liveness_ping.py does not know."""
    keys = set(CHECK.findall(text)) | set(URL_FILE.findall(text))
    return sorted(k for k in keys if k not in names)


def missing_files(text):
    """Repository paths named in code spans of the prose that are not files."""
    paths = {
        tok
        for span in CODE_SPAN.findall(_prose(text))
        for tok in span.split()
        if REPO_FILE.fullmatch(tok)
    }
    return sorted(p for p in paths if not (REPO / p).is_file())


def unknown_sections(text, runbook):
    """The RUNBOOK sections `text` quotes that no heading of the runbook starts with."""
    headings = [m.group(1) for m in re.finditer(r"^#{2,4} (.+)$", runbook, re.M)]
    quotes = {
        " ".join(q.split()) for q in RUNBOOK_QUOTE.findall(text)
    }  # a quote may wrap across a line
    return sorted(q for q in quotes if not any(h.startswith(q) for h in headings))


def test_every_unit_the_sheet_names_is_a_unit_of_the_production_account():
    units = _prd_units()
    assert {"pgdt-prd-web.service", "pgdt-prd-keycloak.service", "pgdt-prd-kcdb.service"} <= units
    assert UNIT.findall(SHEET), "the sheet names no unit: the check would pass on nothing"
    assert unknown_units(SHEET, units) == []


def test_every_check_the_sheet_names_is_one_liveness_ping_knows():
    assert set(CHECK.findall(SHEET)) >= {
        "pub-backup-prd",
        "keycloak-backup-prd",
        "offsite-backup-prd",
        "check-results-prd",
    }
    assert unknown_checks(SHEET, _liveness_names()) == []


def test_the_sheet_names_each_check_of_the_transition_backups_while_they_stand():
    """The WSL checks that watch the backups of the Windows site (liveness_ping.WSL_UNTIL_EXIT) stay until #744's retirement of the
    Windows site, and the sheet says when they go: each is named by its full name, so a renamed or retired one fails the check above."""
    kept = set(_liveness_module().WSL_UNTIL_EXIT)
    assert kept and kept <= _liveness_names()
    assert set(CHECK.findall(SHEET)) >= kept


def test_every_file_the_sheet_names_exists():
    assert missing_files(SHEET) == []


def test_every_runbook_section_the_sheet_quotes_is_a_heading():
    assert RUNBOOK_QUOTE.findall(SHEET)
    assert unknown_sections(SHEET, RUNBOOK) == []


def test_the_sheet_never_removes_a_volume():
    """Removing the Windows site's volumes is #744's one-way door: no command of the sheet removes one."""
    assert not re.search(r"\bdown\s+-v\b|docker volume rm|volume prune|docker rm -v", SHEET)


def test_the_sheet_walks_the_loopback_origin_through_a_tunnel():
    """Step 1 serves https://localhost:8443 (Caddy's internal CA); the browser reaches it by an SSH tunnel so its origin is the served one."""
    assert "ssh -N -L 8443:127.0.0.1:8443 pgdt-prd@<ESI server>" in SHEET
    assert "PGDT_MEMBERS_SITE_ORIGIN=https://localhost:8443" in SHEET
    assert not re.search(r"(?i)parallel run|rollback window|^## The way back", SHEET, re.M)


def test_the_checks_bite_on_planted_names():
    assert unknown_units(
        "`pgdt-prd-web.service` and `pgdt-prd-nothing.timer`", {"pgdt-prd-web.service"}
    ) == ["pgdt-prd-nothing.timer"]
    assert unknown_units("systemctl --user stop pgdt-prd-web", {"pgdt-prd-web.service"}) == []
    assert unknown_checks("`pgdt-made-up-prd` and `gone-prd.url`", {"pub-backup-prd"}) == [
        "gone-prd",
        "made-up-prd",
    ]
    assert missing_files(
        "run `conf/deploy/no_such_file.py --x` and `conf/deploy/host_tasks.yaml`"
    ) == ["conf/deploy/no_such_file.py"]
    assert missing_files("```\n`conf/deploy/no_such_file.py`\n```\n") == []
    assert unknown_sections(
        'RUNBOOK, "No such section" and RUNBOOK "Service levels"',
        "## Service levels (2026-11-24)\n",
    ) == ["No such section"]
