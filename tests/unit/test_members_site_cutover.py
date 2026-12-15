"""The members' site cut-over sheet (docs/runbook/members_site_cutover.md, #468) names only what the repository declares: every `pgdt-prd-`
unit is a unit of the production account (conf/deploy/host_tasks.yaml prd_host_services and prd_host_timers, or a file of
conf/deploy/systemd/prd/ once decision 0079 moves them there), every Healthchecks check is one orchestration/liveness_ping.py knows, every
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
    """The unit file names of the production account: the YAML sections, and the folder of decision 0079 when it exists."""
    declared = yaml.safe_load(
        (REPO / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")
    )
    names = {
        unit
        for section in ("prd_host_services", "prd_host_timers")
        for entry in (declared.get(section) or {}).values()
        for unit in entry.get("units") or {}
    }
    folder = REPO / "conf" / "deploy" / "systemd" / "prd"
    if folder.is_dir():
        names |= {p.name for p in folder.iterdir() if p.suffix in (".service", ".timer")}
    return names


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


def _accounts_sql():
    """`ACCOUNTS_SQL` of conf/gateway/release_up.sh, the query `users-verify` pipes into keycloak_users.py."""
    text = (REPO / "conf" / "gateway" / "release_up.sh").read_text(encoding="utf-8")
    m = re.search(r'^ACCOUNTS_SQL="([^"]+)"$', text, re.M)
    assert m, "release_up.sh no longer defines ACCOUNTS_SQL"
    return m.group(1)


def _way_back(text):
    """The section "The way back" of the sheet, up to the next level-2 heading."""
    m = re.search(r"^## The way back\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def way_back_faults(text, accounts_sql):
    """What the way back of `text` misses: the web unit disabled, not only stopped, so a reboot cannot serve ESI again; and step 2's
    command, a `docker exec pgdt-prd-kcdb psql` piped into keycloak_users.py whose SQL is `accounts_sql` character for character."""
    section = _way_back(text)
    faults = []
    if not section:
        return ["no section The way back"]
    if "systemctl --user disable --now pgdt-prd-web.service" not in section:
        faults.append("step 1 does not disable pgdt-prd-web")
    if re.search(r"systemctl --user stop pgdt-prd-web\b", section):
        faults.append("step 1 only stops pgdt-prd-web")
    commands = re.findall(
        r'docker exec pgdt-prd-kcdb psql [^"\n]*-c "([^"]*)"[^\n]*\|[^\n]*keycloak_users\.py',
        section,
    )
    if not commands:
        faults.append(
            "step 2 names no docker exec pgdt-prd-kcdb psql command into keycloak_users.py"
        )
    faults += [
        f"step 2's SQL differs from ACCOUNTS_SQL: {sql}" for sql in commands if sql != accounts_sql
    ]
    return faults


def test_the_way_back_disables_the_site_and_names_step_2s_command():
    assert way_back_faults(SHEET, _accounts_sql()) == []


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
    """The WSL checks that watch the backups of the Windows site (liveness_ping.WSL_UNTIL_EXIT) stay through the rollback window, and the
    sheet says when they go: each is named by its full name, so a renamed or retired one fails the check above."""
    kept = set(_liveness_module().WSL_UNTIL_EXIT)
    assert kept and kept <= _liveness_names()
    assert set(CHECK.findall(SHEET)) >= kept


def test_every_file_the_sheet_names_exists():
    assert missing_files(SHEET) == []


def test_every_runbook_section_the_sheet_quotes_is_a_heading():
    assert RUNBOOK_QUOTE.findall(SHEET)
    assert unknown_sections(SHEET, RUNBOOK) == []


def test_the_switch_and_the_way_back_never_remove_a_volume():
    """The Windows site's volumes are the way back, and removing them is #744's one-way door: no command of the sheet removes one."""
    assert not re.search(r"\bdown\s+-v\b|docker volume rm|volume prune|docker rm -v", SHEET)
    assert (
        "docker stop pgdt_gateway_lan-caddy-1 pgdt_gateway_lan-api-1 pgdt_gateway_lan-keycloak-1"
        in SHEET
    )
    assert (
        "docker start pgdt_gateway_lan-keycloak-1 pgdt_gateway_lan-api-1 pgdt_gateway_lan-caddy-1"
        in SHEET
    )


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
    good = (
        "## The way back\n```bash\nsystemctl --user disable --now pgdt-prd-web.service\n"
        "docker exec pgdt-prd-kcdb psql -U keycloak -d keycloak -At -F'|' -c \"select 1\""
        " | python3 conf/gateway/keycloak_users.py <export>\n```\n## Phase 3\n"
    )
    assert way_back_faults(good, "select 1") == []
    only_stopped = good.replace("disable --now", "stop")
    assert way_back_faults(only_stopped, "select 1") == [
        "step 1 does not disable pgdt-prd-web",
        "step 1 only stops pgdt-prd-web",
    ]
    assert way_back_faults(good, "select 2") == ["step 2's SQL differs from ACCOUNTS_SQL: select 1"]
    no_command = good.replace("docker exec pgdt-prd-kcdb psql", "psql")
    assert way_back_faults(no_command, "select 1") == [
        "step 2 names no docker exec pgdt-prd-kcdb psql command into keycloak_users.py"
    ]
    assert way_back_faults("## Phase 3\n", "select 1") == ["no section The way back"]
