"""The ESI accounts' systemd unit files (decision 0079): conf/deploy/systemd/<role>/, each installed as it is by
orchestration/host/install_user_env.sh step 5. Slice 1 moved pgdt-svc's timers out of conf/deploy/host_tasks.yaml (svc_host_timers), slice 2
pgdt-prd's (prd_host_timers), slice 3 every role's housekeeping two (user_host_timers, into common/). Their proof is here: each file is the unit governance/host_tasks.py rendered from that section at the base
commit and the installer wrote, byte for byte, but for the [Install] section of a timer that section declared disabled (decision 0079 point 2),
and but for the units changed since the move (CHANGED), which their own tests hold. user/ holds the development account's units, written as files
from the start (#1355)."""
import importlib.util
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
UNITS = ROOT / "conf" / "deploy" / "systemd"
BASE = "f91f63bd314848042999df23cb589b5cad3ab5eb"     # origin/main when slice 2 moved prd_host_timers out; svc_host_timers is unchanged from slice 1's base to it, user_host_timers from it to slice 3
INSTALL = "\n[Install]\nWantedBy=timers.target\n"     # what a timer declared enabled has and one declared disabled loses
# each folder's section at the base, and the timers it declared enabled
MOVED = {"common": ("user_host_timers", {"pgdt-docker-hygiene.timer", "pgdt-disk-budget.timer"}),
         "svc": ("svc_host_timers", {"pgdt-warehouse-backup.timer", "pgdt-airflow-db-backup.timer", "pgdt-offsite-backup.timer"}),
         "prd": ("prd_host_timers", {"pgdt-prd-keycloak-backup.timer", "pgdt-prd-pub-backup.timer", "pgdt-prd-offsite-backup.timer",
                                     "pgdt-prd-check-results.timer"})}
# the units changed after the move: the restore drill weekly, with the development database's dump (#1355; tests/unit/test_host_tasks.py),
# and the restic timers enabled by the deploy (#1992; tests/unit/test_install_user_env.py)
CHANGED = {"pgdt-restore-drill.service", "pgdt-restore-drill.timer", "pgdt-airflow-db-restic.timer", "pgdt-restic-check.timer",
           "pgdt-prd-keycloak-restic.timer", "pgdt-prd-pub-restic.timer", "pgdt-prd-restic-check.timer"}
# the units added to a moved folder after the move, which their own tests hold: Marquez's restic backup (#1368), each account's restic judge (#1992)
ADDED = {"svc": {"pgdt-lineage-restic.service", "pgdt-lineage-restic.timer", "pgdt-restic-fresh.service", "pgdt-restic-fresh.timer"},
         "prd": {"pgdt-prd-restic-fresh.service", "pgdt-prd-restic-fresh.timer"}}
NEW = {"user"}                                         # the folders no section of host_tasks.yaml declared: the development account's (#1355)
sys.path.insert(0, str(ROOT / "governance"))
import host_tasks as ht  # noqa: E402


def _files(role):
    return {p.name: p.read_bytes() for p in sorted((UNITS / role).iterdir())}


def _at_base(path):
    r = subprocess.run(["git", "-C", str(ROOT), "show", f"{BASE}:{path}"], capture_output=True)
    if r.returncode != 0:
        pytest.skip(f"the base commit {BASE[:9]} is not in this clone (a shallow checkout)")
    return r.stdout.decode("utf-8")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """(the base's governance/host_tasks.py, the base's declared file): the module run from its own source, its ROOT this checkout (it reads
    dt/paths.py there), and the file written where --declared reads it."""
    declared = tmp_path_factory.mktemp("base") / "host_tasks.yaml"
    declared.write_text(_at_base("conf/deploy/host_tasks.yaml"), encoding="utf-8", newline="\n")
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("base_host_tasks", loader=None))
    mod.__file__ = str(ROOT / "governance" / "host_tasks.py")
    exec(compile(_at_base("governance/host_tasks.py"), "base_host_tasks.py", "exec"), mod.__dict__)  # noqa: S102 (the repository's own code at a pinned commit)
    return mod, declared


@pytest.mark.parametrize("role", sorted(MOVED))
def test_each_timer_and_its_service_is_the_unit_the_base_rendered_and_installed_but_a_disabled_timers_install(base, capsys, role):
    mod, declared = base
    section = mod.load(declared)[MOVED[role][0]]
    files = {u: data for u, data in _files(role).items() if u not in ADDED.get(role, set())}
    assert {u for u in files if u.endswith(".timer")} == {u for e in section.values() for u in e["units"] if u.endswith(".timer")}
    moved = 0
    for name, entry in section.items():
        for unit in entry["units"]:
            assert mod.main(["render", unit, "--declared", str(declared)]) == 0, unit
            installed = capsys.readouterr().out.replace("\r", "").rstrip("\n") + "\n"     # step 5 at the base: render | tr -d '\r', then put_file's '%s\n'
            if unit.endswith(".timer") and not entry["enabled"]:
                assert installed.endswith(INSTALL), unit
                installed = installed[:-len(INSTALL)]
            assert unit in CHANGED or files[unit] == installed.encode("ascii"), (name, unit)
            moved += 1
    assert moved == len(files) == {"common": 4, "svc": 24, "prd": 20}[role]


@pytest.mark.parametrize("role", sorted(MOVED))
def test_the_timers_a_folder_enables_are_the_ones_the_base_enabled(base, role):
    mod, declared = base
    section = mod.load(declared)[MOVED[role][0]]
    enabled = {u for u, data in _files(role).items() if u.endswith(".timer") and INSTALL.encode() in data} - ADDED.get(role, set()) - CHANGED
    assert enabled == {u for e in section.values() if e["enabled"] for u in e["units"] if u.endswith(".timer")} == MOVED[role][1]


def test_every_unit_file_is_a_plain_unit_the_installer_writes_as_it_is():
    """The rules host_tasks.py load() held the YAML's unit text to, now on the files: the name, ASCII with LF line ends and one final line
    end (the installer's put_file adds one to `$(< file)`), no placeholder; a timer has its service and a calendar, and is enabled by
    `[Install] WantedBy=timers.target` alone; the service a timer starts has no [Install]. A name is one text on the host: no file names a
    unit host_tasks.yaml still declares, and no two folders name the same unit."""
    declared = set(ht.user_host_units(ht.load(ht.DECLARED), None))
    roles = sorted(p.name for p in UNITS.iterdir())
    assert roles == sorted({*MOVED, *NEW})
    seen = set()
    for role in roles:
        files = _files(role)
        assert not seen & set(files), role
        seen |= set(files)
        for unit, data in files.items():
            text = data.decode("ascii")
            assert ht.UNIT_NAME.match(unit) and unit not in declared, unit
            assert "\r" not in text and text.endswith("\n") and not text.endswith("\n\n") and not ht.PLACEHOLDER.search(text), unit
            if unit.endswith(".timer"):
                service = unit[:-len(".timer")] + ".service"
                assert service in files and "[Install]" not in files[service].decode("ascii"), unit
                assert re.search(r"^OnCalendar=\S", text, re.M) and "\n[Timer]\n" in text, unit
                assert "[Install]" not in text or text.endswith(INSTALL), unit
