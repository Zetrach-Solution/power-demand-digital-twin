"""The ESI accounts' systemd unit files (decision 0079): conf/deploy/systemd/<role>/, each installed as it is by
orchestration/host/install_user_env.sh step 5. Slice 1 moved pgdt-svc's timers out of conf/deploy/host_tasks.yaml (svc_host_timers). Its
proof is here: each file is the unit governance/host_tasks.py rendered from that section at the base commit and the installer wrote,
byte for byte, but for the [Install] section of a timer that section declared disabled (decision 0079 point 2)."""
import importlib.util
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
UNITS = ROOT / "conf" / "deploy" / "systemd"
BASE = "8128e747f61bd6c57344c3678e43cec1a861321c"     # origin/main when slice 1 moved svc_host_timers out of host_tasks.yaml
INSTALL = "\n[Install]\nWantedBy=timers.target\n"     # what a timer declared enabled has and one declared disabled loses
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


def test_each_svc_timer_and_its_service_is_the_unit_the_base_rendered_and_installed_but_a_disabled_timers_install(base, capsys):
    mod, declared = base
    section = mod.load(declared)["svc_host_timers"]
    files = _files("svc")
    assert {u for u in files if u.endswith(".timer")} == {u for e in section.values() for u in e["units"] if u.endswith(".timer")}
    moved = 0
    for name, entry in section.items():
        for unit in entry["units"]:
            assert mod.main(["render", unit, "--declared", str(declared)]) == 0, unit
            installed = capsys.readouterr().out.replace("\r", "").rstrip("\n") + "\n"     # step 5 at the base: render | tr -d '\r', then put_file's '%s\n'
            if unit.endswith(".timer") and not entry["enabled"]:
                assert installed.endswith(INSTALL), unit
                installed = installed[:-len(INSTALL)]
            assert files[unit] == installed.encode("ascii"), (name, unit)
            moved += 1
    assert moved == 24


def test_the_timers_the_svc_folder_enables_are_the_ones_the_base_enabled(base):
    mod, declared = base
    d = mod.load(declared)
    enabled = {u for u, data in _files("svc").items() if u.endswith(".timer") and INSTALL.encode() in data}
    assert enabled == set(mod.enabled_host_timers(d, "svc")) - set(mod.enabled_host_timers(d, "user")) == {
        "pgdt-warehouse-backup.timer", "pgdt-airflow-db-backup.timer", "pgdt-offsite-backup.timer"}


def test_every_unit_file_is_a_plain_unit_the_installer_writes_as_it_is():
    """The rules host_tasks.py load() held the YAML's unit text to, now on the files: the name, ASCII with LF line ends and one final line
    end (the installer's put_file adds one to `$(< file)`), no placeholder; a timer has its service and a calendar, and is enabled by
    `[Install] WantedBy=timers.target` alone; the service a timer starts has no [Install]. A name is one text on the host: no file names a
    unit host_tasks.yaml still declares."""
    declared = set(ht.user_host_units(ht.load(ht.DECLARED), None))
    roles = sorted(p.name for p in UNITS.iterdir())
    assert roles == ["svc"]
    for role in roles:
        files = _files(role)
        for unit, data in files.items():
            text = data.decode("ascii")
            assert ht.UNIT_NAME.match(unit) and unit not in declared, unit
            assert "\r" not in text and text.endswith("\n") and not text.endswith("\n\n") and not ht.PLACEHOLDER.search(text), unit
            if unit.endswith(".timer"):
                service = unit[:-len(".timer")] + ".service"
                assert service in files and "[Install]" not in files[service].decode("ascii"), unit
                assert re.search(r"^OnCalendar=\S", text, re.M) and "\n[Timer]\n" in text, unit
                assert "[Install]" not in text or text.endswith(INSTALL), unit
