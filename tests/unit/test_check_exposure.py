"""The firewall exposure check (governance/check_exposure.py, IWA-90), on fixed rule data.

The rules below are shaped like the host's on 2026-09-11 (IWA-89): Docker Desktop's
catch-all, RDP and SSH open to any address, next to rules that must not count, such
as an app's rule for any port, a service-scoped rule, a Store package and a
loopback-only listener.
"""
import pathlib
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import check_exposure as c  # noqa: E402

LISTENERS = [
    {"port": 5432, "address": "::1", "process": "wslrelay", "services": []},
    {"port": 5432, "address": "::", "process": "com.docker.backend", "services": []},
    {"port": 22, "address": "0.0.0.0", "process": "sshd", "services": ["sshd"]},
    {"port": 3389, "address": "0.0.0.0", "process": "svchost", "services": ["TermService", "Appinfo"]},
]


def rule(display, ports="Any", program="Any", service="Any", package="", protocol="TCP", profile="Any",
         owner=""):
    return {"name": display.replace(" ", "-"), "display": display, "profile": profile, "protocol": protocol,
            "ports": ports, "program": program, "package": package, "service": service, "owner": owner}


DOCKER = rule("Docker Desktop Backend", program=r"C:\program files\docker\docker\resources\com.docker.backend.exe",
              profile="Private, Public")
RDP = rule("Remote Desktop - User Mode (TCP-In)", ports="3389", program=r"%SystemRoot%\system32\svchost.exe",
           service="termservice")
SSH = rule("OpenSSH SSH Server (sshd)", ports="22", program=r"%SystemRoot%\system32\OpenSSH\sshd.exe")
HARMLESS = [
    rule("Microsoft Teams", program="C:" + r"\Users\x\AppData\Local\Microsoft\Teams\current\Teams.exe"),     # assembled: a profile of no host (the hook no-host-path)
    rule("Wi-Fi Direct Spooler Use (In)", service="Spooler", profile="Public"),
    rule("Microsoft Store", package="S-1-15-2-1234", profile="Domain, Private, Public"),
    # Shaped like the host's: program and package Any, limited by Owner alone.
    rule("Game Bar", owner="S-1-5-21-297532626-4188390474-4167747660-1004", profile="Domain, Private, Public"),
    rule("Delivery Optimization (TCP-In)", ports="7680", program=r"%SystemRoot%\system32\svchost.exe",
         service="dosvc"),
]


def state(rules, docker=()):
    return {"rules": rules, "listeners": LISTENERS, "docker": list(docker)}


def test_the_state_of_2026_09_11_fails_on_docker_rdp_and_ssh():
    problems = c.exposed(state([DOCKER, RDP, SSH] + HARMLESS, docker=["TCP Query User{B5BB}"]))
    text = "\n".join(problems)
    assert "'Docker Desktop Backend' is enabled" in text
    assert "3389 (RDP)" in text and "22 (SSH)" in text
    assert len(problems) == 3                      # the enabled Docker rule, RDP and SSH


def test_the_docker_rule_is_reported_once_not_once_more_per_port():
    problems = c.exposed(state([DOCKER], docker=["TCP Query User{B5BB}"]))
    assert len(problems) == 1 and "is enabled" in problems[0]


def test_after_the_narrowing_it_passes():
    assert c.exposed(state(HARMLESS)) == []


def test_a_re_enabled_docker_rule_fails_on_its_own():
    # Negative control: Docker Desktop re-creates its rule after an update.
    problems = c.exposed(state(HARMLESS, docker=["TCP Query User{NEW}"]))
    assert len(problems) == 1 and "re-creates" in problems[0]


def test_an_app_rule_for_any_port_does_not_reach_a_service_port():
    assert c.exposed(state([HARMLESS[0]])) == []


def test_a_service_scoped_rule_reaches_only_a_process_hosting_that_service():
    assert c.exposed(state([HARMLESS[1]])) == []
    assert c.exposed(state([rule("x", service="TermService")]))[0].endswith("3389 (RDP)")


def test_a_rule_for_any_program_and_any_port_reaches_every_service_port():
    problems = c.exposed(state([rule("wide open")]))
    assert len(problems) == 1
    for port in c.SERVICE_PORTS:
        assert f"{port} (" in problems[0]


def test_a_loopback_listener_is_not_reachable_from_outside():
    only_loopback = {"rules": [rule("relay", ports="5432", program=r"C:\Program Files\WSL\wslrelay.exe")],
                     "listeners": LISTENERS[:1], "docker": []}
    assert c.exposed(only_loopback) == []


@pytest.mark.parametrize("ports,hits", [("5000-6000", True), ("5433", False), (["22", "5432"], True)])
def test_port_lists_and_ranges(ports, hits):
    assert bool(c.exposed(state([rule("r", ports=ports)]))) is hits


def test_powershell_single_values_are_read_as_lists():
    assert c._list(None) == [] and c._list("22") == ["22"] and c._list({"a": 1}) == [{"a": 1}]


def test_a_failed_read_is_a_failure_not_a_pass():
    def boom(*a, **k):
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"Access is denied.")
    if c.os.name != "nt":
        pytest.skip("read_state refuses before running PowerShell off Windows")
    with pytest.raises(RuntimeError, match="Access is denied"):
        c.read_state(run=boom)


def test_main_reports_not_applicable_off_windows_not_a_fail(monkeypatch, capsys):
    """decision 0009: a host-dependent check reports "not applicable" explicitly, not a
    silent skip and not a FAIL either — verify.py's summary must be able to tell the two
    apart, which needs a distinct exit code."""
    monkeypatch.setattr(c.os, "name", "posix")
    assert c.main() == 2
    assert "N/A" in capsys.readouterr().out


# ---- the running containers (2026-11-22): a second guard beside the firewall --------------------------------------------------------

PS = "pgdt-db" + chr(9) + "0.0.0.0:5432->5432/tcp, [::]:5432->5432/tcp" + chr(10) + \
     "pgdt_pub" + chr(9) + "127.0.0.1:55433->5432/tcp" + chr(10) + \
     "pgdt_lineage-db-1" + chr(9) + "5432/tcp" + chr(10) + \
     "pgdt-grafana" + chr(9) + "0.0.0.0:4000->3000/tcp" + chr(10)


def test_a_published_port_on_every_address_is_found_and_a_named_or_unpublished_one_is_not():
    assert c.published_on_all_addresses(PS) == {"pgdt-db", "pgdt-grafana"}
    assert c.published_on_all_addresses("") == set()


def test_a_new_container_on_every_address_fails_and_a_ledgered_one_does_not():
    assert c.container_problems(PS, {"pgdt-db", "pgdt-grafana"}) == []
    out = c.container_problems(PS, {"pgdt-db"})
    assert len(out) == 1 and "pgdt-grafana" in out[0] and "every address" in out[0]


def test_a_ledger_line_whose_container_is_fixed_must_be_deleted_but_an_absent_container_is_not_stale():
    out = c.container_problems(PS, {"pgdt-db", "pgdt-grafana", "pgdt_pub"})
    assert len(out) == 1 and "pgdt_pub" in out[0] and "delete its line" in out[0]
    assert c.container_problems(PS, {"pgdt-db", "pgdt-grafana", "pgdt-gone"}) == []     # stopped for now: not an error


def test_exposed_reads_the_containers_when_the_state_carries_them_and_says_when_it_could_not(monkeypatch):
    monkeypatch.setattr(c, "read_ledger", lambda path=None: {"pgdt-db"})
    s = state([RDP])
    assert not any("container" in p for p in c.exposed(s))
    s["containers"] = {"text": PS}
    assert any("publishes a port on every address" in p for p in c.exposed(s))
    s["containers"] = {"error": "docker ps failed: no engine"}
    assert any("could not be read" in p and "no engine" in p for p in c.exposed(s))


def test_the_ledger_names_only_real_container_lines():
    names = c.read_ledger()
    assert all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", n) for n in names)
