"""The database watchdog (governance/watchdog.py, IWA-96), with every outside call faked.

The failures are the ones September 2026 produced: an engine that is gone, so the
databases do not answer, and nobody told. Each finding goes to its own Healthchecks
check through orchestration/liveness_ping.py.
"""
import contextlib
import datetime as dt
import os
import pathlib
import subprocess
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
sys.path.insert(0, str(ROOT / "orchestration"))
import healthchecks_tf  # noqa: E402
import liveness_ping as lp  # noqa: E402
import watchdog as w  # noqa: E402

T = dt.datetime
NO_RESPONSE = b"localhost:5432 - no response"
URL = "https://hc-ping.com/secret-uuid"


def answers(code, out=b"", err=b""):
    return lambda cmd, **kw: subprocess.CompletedProcess(cmd, code, out, err)


def raises(exc):
    def run(cmd, **kw):
        raise exc
    return run


class Pings:
    """A fake of liveness_ping.ping: records (name, signal, body) and answers `result`."""

    def __init__(self, result="ok"):
        self.sent, self.result = [], result

    def __call__(self, name, state=None, signal="", body=""):
        self.sent.append((name, signal, body))
        return self.result


# ── the checks ──────────────────────────────────────────────────────────────

def test_each_database_is_named_when_it_does_not_answer():
    def run(cmd, **kw):
        port = cmd[cmd.index("-p") + 1]
        return subprocess.CompletedProcess(cmd, 2 if port == "5432" else 0, b"localhost:5432 - no response", b"")
    problems = w.check_databases(run)
    assert len(problems) == 1 and "pgdt-db (port 5432)" in problems[0]


def test_a_database_that_hangs_fails_rather_than_waiting_and_a_missing_client_fails():
    # The backup once waited sixteen hours a night on a dead daemon. A limit, then a failure.
    assert "no answer within 30 s" in w.check_databases(raises(subprocess.TimeoutExpired("pg_isready", 30)))[0]
    assert "could not run" in w.check_databases(raises(FileNotFoundError("pg_isready")))[0]


def test_a_firewall_that_cannot_be_read_fails():
    assert "could not be read" in w.check_exposed(read_state=raises(RuntimeError("denied")))[0]
    assert "read failed" in w.check_exposed(read_state=lambda: {"rules": [], "listeners": [], "docker": []})[0]


def test_a_check_that_crashes_counts_as_failing():
    def broken():
        raise KeyError("x")
    found = w.run_checks({"databases": broken, "exposure": lambda: []})
    assert found["exposure"] == [] and "the check itself failed" in found["databases"][0]


# ── what each ping carries ─────────────────────────────────────────────────

DOWN = {"databases": w.check_databases(answers(2, NO_RESPONSE)), "exposure": []}


def test_the_reason_is_the_watchdogs_own_words_and_never_a_programs_output():
    body = w.reason(DOWN["databases"])
    assert body.startswith("pgdt-db (port 5432) is not accepting connections (") and body.endswith("exit 2)")
    assert "no response" not in body
    assert w.reason(["the firewall could not be read (RuntimeError): see https://example.com/x"]) == \
        "the firewall could not be read (RuntimeError)"
    assert w.reason([]) == ""


def test_each_check_pings_its_own_healthchecks_check_success_or_fail_with_the_reason():
    pings = Pings()
    sent = w.send(DOWN, ping=pings)
    assert sent == {"databases": "ok", "exposure": "ok"}
    assert pings.sent == [("watchdog-databases", "fail", w.reason(DOWN["databases"])), ("watchdog-exposure", "", "")]


def test_every_check_has_a_healthchecks_check_that_can_be_pinged_and_the_engine_and_backup_have_none_here():
    checks = healthchecks_tf.checks()
    for name in w.CHECKS:
        key = w.PING_PREFIX + name
        assert key in lp.NAMES and key in checks, key
    mine = {k: v[1] for k, v in checks.items() if k.startswith(w.PING_PREFIX)}
    assert mine == {"watchdog-databases": 600, "watchdog-exposure": 600}       # PGDT_DatabaseWatchdog's trigger, every PT10M
    assert {"docker-engine", "warehouse-backup-svc"} <= set(checks) and not {"watchdog-engine", "watchdog-backup"} & set(checks)


def test_a_fail_goes_to_the_fail_path_as_a_post_that_carries_the_reason(tmp_path):
    (tmp_path / "secrets").mkdir()
    for name in w.CHECKS:
        (tmp_path / "secrets" / f"healthchecks_{w.PING_PREFIX}{name}.url").write_text(URL + "\n", encoding="utf-8")
    seen = []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), req.data))
        yield types.SimpleNamespace(status=200)

    sent = w.send(DOWN, tmp_path, ping=lambda *a, **k: lp.ping(*a, opener=opener, **k))
    assert set(sent.values()) == {"ok"}
    assert seen == [(URL + "/fail", "POST", w.reason(DOWN["databases"]).encode("utf-8")), (URL, "GET", None)]


# ── one run end to end ──────────────────────────────────────────────────────

def test_a_failing_check_is_pinged_logged_and_exits_one(tmp_path):
    pings = Pings()
    rc = w.run_once(tmp_path, checks={"databases": lambda: DOWN["databases"], "exposure": lambda: []}, now=T(2026, 9, 11, 20, 40), ping=pings)
    assert rc == 1 and [s[:2] for s in pings.sent] == [("watchdog-databases", "fail"), ("watchdog-exposure", "")]
    line = (tmp_path / "watchdog.log").read_text(encoding="utf-8")
    assert line.startswith("2026-09-11T20:40:00 FAIL databases: pgdt-db (port 5432) is not accepting connections")
    assert "no response" in line and line.rstrip().endswith("| pings: databases ok, exposure ok")


def test_a_quiet_healthy_run_exits_zero_and_logs_one_line(tmp_path):
    rc = w.run_once(tmp_path, checks={"databases": lambda: []}, now=T(2026, 9, 12, 8, 0), ping=Pings())
    assert rc == 0
    assert (tmp_path / "watchdog.log").read_text(encoding="utf-8").splitlines() == [
        "2026-09-12T08:00:00 ok | pings: databases ok"]


def test_a_ping_that_did_not_go_out_is_logged_and_exits_one(tmp_path):
    rc = w.run_once(tmp_path, checks={"databases": lambda: []}, now=T(2026, 9, 12, 8, 0), ping=Pings("no url file"))
    assert rc == 1
    assert "pings: databases no url file" in (tmp_path / "watchdog.log").read_text(encoding="utf-8")


# ── no console (the task runs pythonw.exe) ─────────────────────────────────

def test_every_program_the_watchdog_starts_opens_no_window(monkeypatch):
    # A console program started from pythonw opens a console window on the desktop unless it is told not to, every 10 minutes.
    calls = []

    def run(cmd, **kw):
        calls.append((pathlib.Path(cmd[0]).stem, kw.get("creationflags")))
        return subprocess.CompletedProcess(cmd, 0, b'{"exists": false}', b"")
    exposure = w.check_exposure
    monkeypatch.setattr(exposure, "os", types.SimpleNamespace(name="nt"))   # past the Windows-only guard, on any host
    w.check_databases(run)
    exposure.read_state(run=run)                                             # PowerShell, then docker ps
    assert [p for p, _ in calls] == ["pg_isready", "powershell", "docker"]
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert all(flags == no_window for _, flags in calls), calls
    assert w.NO_WINDOW == exposure.NO_WINDOW == no_window and (no_window or os.name != "nt")


def test_with_no_console_a_run_still_checks_logs_and_pings(monkeypatch, tmp_path):
    # Under pythonw sys.stdout and sys.stderr are None: main() must not stop on them, and the log line and the pings carry the result.
    pings = Pings()
    real = w.run_once
    monkeypatch.setattr(w, "run_once", lambda state_dir, dry_run=False: real(state_dir, dry_run, checks={"databases": lambda: []},
                                                                           now=T(2026, 11, 30, 9, 0), ping=pings))
    monkeypatch.setenv("DT_WATCHDOG_DIR", str(tmp_path / "wd"))
    monkeypatch.setattr(sys, "argv", ["watchdog.py"])
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert w.main() == 0 and pings.sent == [("watchdog-databases", "", "")]
    assert (tmp_path / "wd" / "watchdog.log").read_text(encoding="utf-8").splitlines() == [
        "2026-11-30T09:00:00 ok | pings: databases ok"]


def test_a_dry_run_sends_and_writes_nothing(tmp_path, capsys):
    pings = Pings()
    rc = w.run_once(tmp_path / "wd", dry_run=True, checks={"databases": lambda: DOWN["databases"]}, now=T(2026, 9, 11, 20, 40), ping=pings)
    assert rc == 1 and pings.sent == [] and not (tmp_path / "wd").exists()
    assert "would ping watchdog-databases: fail (pgdt-db (port 5432) is not accepting connections" in capsys.readouterr().out


def test_the_state_directory_is_a_host_setting_and_an_unset_one_stops_the_run(monkeypatch, capsys, tmp_path):
    # Zetrach-Solution/power-grid-dt-history#1841: no folder is written in the code (the pre-commit hook no-host-path); the state directory is a host setting (dt/paths.py).
    assert w.STATE_SETTING == "DT_WATCHDOG_DIR"
    monkeypatch.delenv("DT_WATCHDOG_DIR", raising=False)
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_host.env"))
    monkeypatch.setattr(w, "run_once", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran without a state directory")))
    monkeypatch.setattr(sys, "argv", ["watchdog.py"])
    assert w.main() == 1
    assert "DT_WATCHDOG_DIR is not set" in capsys.readouterr().err


def test_the_watchdog_has_no_alert_path_of_its_own():
    # One alert sink (the concern `alerting` of docs/architecture/model.yaml): Healthchecks routes; the watchdog only pings.
    src = (ROOT / "governance" / "watchdog.py").read_text(encoding="utf-8").lower()
    assert "webhook" not in src and "slack" not in src and "urllib" not in src
