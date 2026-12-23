"""conf/gateway/invite.sh, preflight.py and release_up.sh: who may be invited, and where the gateway may listen (decisions 0033 and 0027; the Reviewer's must-fix on Zetrach-Solution/power-grid-dt-history#805).
Each refusal is run for real where it can be (the script refuses before its first docker call), and each rule is shown to bite."""
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
from bash_support import usable_bash

BASH = usable_bash()   # Git Bash, never the WSL launcher: shutil.which("bash") finds the launcher first on the Windows runners

ROOT = pathlib.Path(__file__).resolve().parents[2]
GW = ROOT / "conf" / "gateway"
_spec = importlib.util.spec_from_file_location("gateway_preflight", GW / "preflight.py")
preflight = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preflight)

INVITE = (GW / "invite.sh").read_text(encoding="utf-8")


def before_keycloak(text):
    """The script's text up to the line that starts the first call to Keycloak: everything it can refuse without touching it."""
    return text[:text.index("temp=")]


def test_the_refusals_come_before_any_call_to_keycloak():
    head = before_keycloak(INVITE)
    assert "docker" not in head and "kc " not in head
    assert 'decision="${5:-}"' in head
    assert re.search(r'\[ "\$audience" != internal \] && \[ -z "\$decision" \]', head)


def test_the_decision_is_printed_with_the_result():
    assert "decision: $decision" in INVITE.split('echo "invited')[1]


def test_a_second_invitation_for_the_same_address_is_refused_before_anything_is_created():
    assert "already has an account" in INVITE and INVITE.index("already has an account") < INVITE.index("kc create users")


def _run(*args):
    """bash gets the script by a relative name, run from its own directory: a Windows path with backslashes reaches Git Bash with the backslashes stripped (exit 127 on the self-hosted runners)."""
    return subprocess.run([BASH, "invite.sh", *args], capture_output=True, text=True, cwd=GW, timeout=60)


@pytest.mark.skipif(not BASH, reason="no bash")
def test_an_outside_account_without_a_decision_is_refused_for_real():
    for audience in ("partner", "authenticated"):
        r = _run("someone@company.example", audience, "Given", "Family")
        assert r.returncode == 3 and "REFUSED" in r.stderr and "Nothing was created" in r.stderr, (audience, r.returncode, r.stderr)


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_other_refusals_are_real_too():
    assert _run("someone@company.example", "public", "Given", "Family").returncode == 2           # there is no public account
    assert _run("not-an-address", "internal", "Given", "Family").returncode == 2
    assert _run("someone@company.example", "internal", "Given").returncode != 0                    # the invitation names who it is for


def test_the_decision_rule_bites_when_the_guard_is_removed(tmp_path):
    """The mutant: the guard line deleted. The refusal test above would then not see exit 3, which is what proves it bites."""
    guard = re.search(r'if \[ "\$audience" != internal \] && \[ -z "\$decision" \]; then.*?\nfi\n', INVITE, re.S)
    assert guard
    mutant = tmp_path / "invite_without_guard.sh"
    mutant.write_text(INVITE.replace(guard.group(0), ""), encoding="utf-8", newline="\n")
    assert "REFUSED: a " not in mutant.read_text(encoding="utf-8")
    assert "REFUSED: a $audience account" in INVITE


def test_the_decision_rule_is_in_the_readme():
    t = (GW / "README.md").read_text(encoding="utf-8")
    assert "fifth argument" in t and "outside the internal audience" in t and "already has an account" in t


# ---- the bind rule ---------------------------------------------------------------------------------------------------------------

def test_the_bind_rule_allows_the_tailnet_and_loopback_only():
    for ok in ("100.64.0.1", "100.100.1.2", "100.127.255.254", "127.0.0.1"):
        assert preflight.bind_ok(ok), ok
    for bad in ("", "0.0.0.0", "100.63.255.255", "100.128.0.1", "192.168.1.5", "10.0.0.2", "172.16.0.1", "127.0.0.2", "::", "::1", "localhost",
                "host.example.ts.net", "100.64.0.1 ", "100.64.0.1/10", "100.64.0.256"):
        assert not preflight.bind_ok(bad), bad


def test_the_start_script_runs_the_env_check_before_compose_and_never_removes_volumes():
    t = (GW / "release_up.sh").read_text(encoding="utf-8")
    assert t.index("env_check.py") < t.index("dc up")
    code = re.sub(r"#.*", "", t)
    assert not re.search(r"dc down\b[^;\n]*\s-v\b", code) and "--volumes" not in code


def test_the_admin_port_rule_wants_a_chosen_port_that_is_not_another_listeners():
    assert preflight.admin_problems({"KEYCLOAK_ADMIN_PORT": "18081"}) == []
    assert preflight.admin_problems({"KEYCLOAK_ADMIN_PORT": "8081", "GATEWAY_PORT": "8443"}) == []
    for bad in ({}, {"KEYCLOAK_ADMIN_PORT": ""}, {"KEYCLOAK_ADMIN_PORT": "0.0.0.0"}, {"KEYCLOAK_ADMIN_PORT": "0.0.0.0:8081"}, {"KEYCLOAK_ADMIN_PORT": "80"}, {"KEYCLOAK_ADMIN_PORT": "70000"},
                {"KEYCLOAK_ADMIN_PORT": "abc"}, {"KEYCLOAK_ADMIN_PORT": "8443", "GATEWAY_PORT": "8443"}):
        assert preflight.admin_problems(bad), bad


def test_the_env_check_covers_the_bind_and_the_admin_port_before_compose():
    t = (GW / "env_check.py").read_text(encoding="utf-8")
    assert "preflight.bind_ok" in t and "preflight.admin_problems" in t


@pytest.mark.skipif(not shutil.which("python"), reason="no python")
def test_the_admin_check_exits_2_without_a_port_for_real():
    import os
    for port, rc in (("", 2), ("0.0.0.0", 2), ("18081", 0)):
        r = subprocess.run([shutil.which("python"), str(GW / "preflight.py"), "--admin"], capture_output=True, text=True, env={**os.environ, "KEYCLOAK_ADMIN_PORT": port}, timeout=30)
        assert r.returncode == rc, (port, r.returncode, r.stderr)


@pytest.mark.skipif(not shutil.which("python"), reason="no python")
def test_the_preflight_exits_2_on_a_wildcard_for_real():
    import os
    for bad, rc in (("0.0.0.0", 2), ("", 2), ("192.168.0.9", 2), ("127.0.0.1", 0), ("100.64.1.1", 0)):
        r = subprocess.run([shutil.which("python"), str(GW / "preflight.py")], capture_output=True, text=True, env={**os.environ, "GATEWAY_BIND": bad}, timeout=30)
        assert r.returncode == rc, (bad, r.returncode, r.stderr)


# ---- the service account's secret never travels as an argument -------------------------------------------------------------------------------
# A fake `docker` runs what invite.sh asks the container to run, against a fake kcadm that records its arguments, its environment variable KC_CLI_CLIENT_SECRET and its standard input.
# The sentinel stands for the service account's secret and for nothing real; the test is that it arrives in KC_CLI_CLIENT_SECRET (read from the secret file on standard input) and appears nowhere else.

SENTINEL = "ADMIN-PW-SENTINEL-0000"

FAKE_DOCKER = r'''#!/usr/bin/env bash
# docker compose -f compose.yaml exec -T keycloak <command...>, or docker exec -i <container> <command...> (KEYCLOAK_CONTAINER)
if [ "${1-}" = --pgdt-fake-probe ]; then echo "FAKE-DOCKER kcadm=${FAKE_KCADM-unset} logs=${LOG_DIR-unset}"; exit 0; fi
if [ "$1" = exec ]; then printf '%s %s\n' "$2" "$3" >> "$LOG_DIR/containers"; shift 3; else printf 'compose %s\n' "$6" >> "$LOG_DIR/containers"; shift 6; fi
if [ "$1" = bash ] && [ "$2" = -c ]; then
  script="${3//\/opt\/keycloak\/bin\/kcadm.sh/$FAKE_KCADM}"
  case "$script" in *"rm -rf"*) exit 0;; esac
  exec bash -c "$script"
fi
shift   # the kcadm path
exec "$FAKE_KCADM" "$@"
'''

FAKE_KCADM = r'''#!/usr/bin/env bash
n=$(( $(cat "$LOG_DIR/count" 2>/dev/null || echo 0) + 1 )); echo $n > "$LOG_DIR/count"
printf '%s\n' "$*" >> "$LOG_DIR/argv"
printf '%s\n' "${KC_CLI_CLIENT_SECRET-}" > "$LOG_DIR/envpw.$n"
printf '%s\n' "${KC_CLI_PASSWORD-}" > "$LOG_DIR/envbootstrap.$n"
if [ ! -t 0 ]; then cat > "$LOG_DIR/stdin.$n"; fi
case "$*" in
  "get users"*"exact=true"*) ;;                       # no such account yet
  "get users"*) echo uid-1;;
  "get groups"*) echo gid-1;;
esac
'''


def _prove_only_the_fakes_are_reachable(env, want=None):
    """Fail closed: invite.sh creates accounts, so before it runs, the very bash and environment it will get must resolve `docker` to the fake and see the fakes' variables.
    A bash that does not carry the PATH across (the WSL launcher) or a PATH with the fake not first would send the script to a real docker and a real Keycloak."""
    probe = subprocess.run([BASH, "-c", "docker --pgdt-fake-probe"], capture_output=True, text=True, env=env, timeout=30)
    want = want or env      # what the fakes must see; a test passes it separately to show a variable that does not arrive
    expected = f"FAKE-DOCKER kcadm={want['FAKE_KCADM']} logs={want['LOG_DIR']}"
    assert probe.stdout.strip() == expected, f"refusing to run invite.sh: `docker` does not resolve to the fake here (got {probe.stdout.strip()!r}, stderr {probe.stderr.strip()[:200]!r})"


def _fake_env(tmp_path, fake_first=True):
    import os
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("fake_kcadm", FAKE_KCADM)):
        (bindir / name).write_text(body, encoding="utf-8", newline="\n")
        (bindir / name).chmod(0o755)        # on Linux a PATH lookup skips a file without the execute bit and lands on the real docker
    logs = tmp_path / "logs"
    logs.mkdir()
    secret = tmp_path / "ops.secret"
    secret.write_text(SENTINEL + "\n", encoding="utf-8", newline="\n")
    path = (str(bindir) + os.pathsep + os.environ["PATH"]) if fake_first else (os.environ["PATH"] + os.pathsep + str(bindir))
    return {**os.environ, "PATH": path, "FAKE_KCADM": (bindir / "fake_kcadm").as_posix(), "LOG_DIR": logs.as_posix(), "KEYCLOAK_OPS_SECRET_FILE": secret.as_posix(), "KC_BOOTSTRAP_ADMIN_PASSWORD": "BOOTSTRAP-MUST-NOT-BE-USED"}, logs


def _run_with_fakes(tmp_path, *args, gw=None):
    env, logs = _fake_env(tmp_path)
    _prove_only_the_fakes_are_reachable(env)
    r = subprocess.run([BASH, "invite.sh", *args], capture_output=True, text=True, cwd=gw or GW, env=env, timeout=60)
    return r, logs


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_service_account_secret_arrives_in_the_environment_and_nowhere_else(tmp_path):
    r, logs = _run_with_fakes(tmp_path, "someone@example.org", "internal", "Given", "Family")
    assert r.returncode == 0, r.stderr
    argv = (logs / "argv").read_text(encoding="utf-8")
    envpw = "".join(p.read_text(encoding="utf-8") for p in logs.glob("envpw.*"))
    assert "config credentials" in argv and "--client pgdt-ops" in argv and "--user" not in argv    # the service account signs in, not the bootstrap admin
    assert "--password" not in argv and "--secret" not in argv and SENTINEL not in argv             # kcadm was never given a secret or a password as an argument
    assert SENTINEL in envpw                                                                        # it did receive the secret, in KC_CLI_CLIENT_SECRET
    assert SENTINEL not in r.stdout and SENTINEL not in r.stderr                                    # and invite.sh never echoes it
    assert "BOOTSTRAP-MUST-NOT-BE-USED" not in argv + envpw + "".join(p.read_text(encoding="utf-8") for p in logs.glob("envbootstrap.*"))   # the bootstrap admin password is not used at all


@pytest.mark.skipif(not BASH, reason="no bash")
def test_without_the_secret_file_nothing_is_called(tmp_path):
    env, logs = _fake_env(tmp_path)
    _prove_only_the_fakes_are_reachable(env)
    no_var = {k: v for k, v in env.items() if k != "KEYCLOAK_OPS_SECRET_FILE"}
    r = subprocess.run([BASH, "invite.sh", "someone@example.org", "internal", "Given", "Family"], capture_output=True, text=True, cwd=GW, env=no_var, timeout=60)
    assert r.returncode != 0 and "KEYCLOAK_OPS_SECRET_FILE" in r.stderr and not (logs / "argv").exists()
    empty = tmp_path / "empty.secret"
    empty.write_text("", encoding="utf-8")
    r = subprocess.run([BASH, "invite.sh", "someone@example.org", "internal", "Given", "Family"], capture_output=True, text=True, cwd=GW, env={**env, "KEYCLOAK_OPS_SECRET_FILE": empty.as_posix()}, timeout=60)
    assert r.returncode == 6 and "missing or empty" in r.stderr and not (logs / "argv").exists()


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_one_time_password_is_not_an_argument_either(tmp_path):
    r, logs = _run_with_fakes(tmp_path, "someone@example.org", "internal", "Given", "Family")
    assert r.returncode == 0, r.stderr
    shown = re.search(r"one-time password \(shown once\): (\S+)", r.stdout).group(1)
    assert shown not in (logs / "argv").read_text(encoding="utf-8")                                # not in any kcadm argument
    assert shown in "".join(p.read_text(encoding="utf-8") for p in logs.glob("stdin.*"))           # sent as the request body
    assert "--new-password" not in (logs / "argv").read_text(encoding="utf-8")


def test_the_script_text_has_no_password_argument():
    code = re.sub(r"(?m)^\s*#.*$", "", INVITE)
    assert "--password" not in code and "--new-password" not in code and "--secret" not in code


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_argument_tests_bite_on_the_old_form(tmp_path):
    """The mutant: the secret handed to kcadm as an argument. The argument test must then see it."""
    old = INVITE.replace("--realm master --client pgdt-ops'", "--realm master --client pgdt-ops --secret \"$KC_CLI_CLIENT_SECRET\"'")
    assert old != INVITE
    m = tmp_path / "gw"
    m.mkdir()
    (m / "invite.sh").write_text(old, encoding="utf-8", newline="\n")
    (m / "compose.yaml").write_text("", encoding="utf-8")
    r, logs = _run_with_fakes(tmp_path, "someone@example.org", "internal", "Given", "Family", gw=m)
    assert SENTINEL in (logs / "argv").read_text(encoding="utf-8")


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_guard_bites_when_the_fake_docker_is_not_first_on_the_path(tmp_path):
    """The mutant: the fake directory last on PATH, behind another docker (what a bash that drops the PATH, or a real docker ahead of it,
    looks like). The guard must refuse before invite.sh runs. The other docker is planted, not the host's: on a host with no docker CLI
    (the Linux sandbox) the fake would be the only docker and rightly pass, and the mutant would test nothing."""
    import os
    env, _ = _fake_env(tmp_path, fake_first=False)
    other = tmp_path / "other_bin"
    other.mkdir()
    (other / "docker").write_text("#!/usr/bin/env bash\necho OTHER-DOCKER\n", encoding="utf-8", newline="\n")
    (other / "docker").chmod(0o755)
    env["PATH"] = str(other) + os.pathsep + env["PATH"]
    with pytest.raises(AssertionError, match="does not resolve to the fake"):
        _prove_only_the_fakes_are_reachable(env)


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_guard_bites_when_the_fakes_variables_do_not_arrive(tmp_path):
    """The mutant: the fakes are first on PATH but LOG_DIR does not cross into the shell (the WSL launcher passes only what WSLENV lists)."""
    env, _ = _fake_env(tmp_path)
    arrives = {k: v for k, v in env.items() if k != "LOG_DIR"}
    with pytest.raises(AssertionError, match="does not resolve to the fake"):
        _prove_only_the_fakes_are_reachable(arrives, want=env)


@pytest.mark.skipif(not BASH, reason="no bash")
def test_run_with_fakes_runs_the_guard_before_it_starts_the_script(tmp_path, monkeypatch):
    """Pins the call itself: with the guard made to refuse, _run_with_fakes must raise and must not have started invite.sh."""
    started = []

    def refuse(env, want=None):
        raise AssertionError("guard refused")

    monkeypatch.setattr(sys.modules[__name__], "_prove_only_the_fakes_are_reachable", refuse)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: started.append(a) or pytest.fail("invite.sh was started after the guard refused"))
    with pytest.raises(AssertionError, match="guard refused"):
        _run_with_fakes(tmp_path, "someone@example.org", "internal", "Given", "Family")
    assert started == []


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_one_time_password_is_only_in_the_request_body_and_the_final_line(tmp_path):
    r, logs = _run_with_fakes(tmp_path, "someone@example.org", "internal", "Given", "Family")
    assert r.returncode == 0, r.stderr
    shown = re.search(r"one-time password \(shown once\): (\S+)", r.stdout).group(1)
    assert shown not in r.stderr
    elsewhere = [p.name for p in logs.iterdir() if not p.name.startswith("stdin.") and shown in p.read_text(encoding="utf-8")]
    assert elsewhere == []                                                                          # not in argv, not in any recorded environment
    assert r.stdout.count(shown) == 1


@pytest.mark.skipif(not BASH, reason="no bash")
def test_the_one_time_password_is_24_url_safe_characters_and_differs_between_runs(tmp_path):
    shown = []
    for name in ("first", "second"):
        d = tmp_path / name
        d.mkdir()
        r, _ = _run_with_fakes(d, "someone@example.org", "internal", "Given", "Family")
        assert r.returncode == 0, r.stderr
        shown.append(re.search(r"one-time password \(shown once\): (\S+)", r.stdout).group(1))
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{24}", s) for s in shown), shown
    assert shown[0] != shown[1]


@pytest.mark.skipif(not BASH, reason="no bash")
def test_a_named_container_is_reached_by_docker_exec_and_the_default_stays_the_compose_service(tmp_path):
    """Production on ESI runs Keycloak as a unit, not a compose service: KEYCLOAK_CONTAINER names its container, and every call to Keycloak
    (the sign-in, kcadm, the clean-up) is `docker exec -i` of it. Unset, it is the stack's compose service, as before."""
    env, logs = _fake_env(tmp_path)
    _prove_only_the_fakes_are_reachable(env)
    r = subprocess.run([BASH, "invite.sh", "someone@members.example", "internal", "Given", "Family"], capture_output=True, text=True, cwd=GW,
                       env={**env, "KEYCLOAK_CONTAINER": "pgdt-prd-keycloak"}, timeout=60)
    assert r.returncode == 0, r.stderr
    seen = set((logs / "containers").read_text(encoding="utf-8").splitlines())
    assert seen == {"-i pgdt-prd-keycloak"}
    envpw = "".join(p.read_text(encoding="utf-8") for p in logs.glob("envpw.*"))
    assert SENTINEL in envpw and SENTINEL not in (logs / "argv").read_text(encoding="utf-8")       # the secret still on standard input only
    (logs / "containers").unlink()
    r = subprocess.run([BASH, "invite.sh", "other@members.example", "internal", "Given", "Family"], capture_output=True, text=True, cwd=GW, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    assert set((logs / "containers").read_text(encoding="utf-8").splitlines()) == {"compose keycloak"}
