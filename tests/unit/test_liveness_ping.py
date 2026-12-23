"""orchestration/liveness_ping.py: the outside dead-man switch. A ping that cannot be sent never fails the job, and the URL is never printed."""
import contextlib
import pathlib
import sys
import types

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "orchestration"))
import liveness_ping as lp  # noqa: E402
from healthchecks_tf import checks  # noqa: E402

DECLARED = set(checks())  # the checks of infra/terraform/healthchecks

SOURCE = (ROOT / "orchestration" / "liveness_ping.py").read_text(encoding="utf-8")
URL = "https://hc-ping.com/secret-uuid"


def opener_with(status=200, boom=None):
    seen, reqs = [], []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, timeout))
        reqs.append(req)
        if boom:
            raise boom
        yield types.SimpleNamespace(status=status)
    opener.seen, opener.reqs = seen, reqs
    return opener


def state_with(tmp_path, name, text):
    d = tmp_path / "secrets"
    d.mkdir(exist_ok=True)
    (d / f"healthchecks_{name}.url").write_text(text, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("name", ["retention", "pub-backup-prd", "check-results-prd"])
def test_each_check_pings_its_own_url_file(tmp_path, name):
    o = opener_with()
    assert lp.ping(name, state_with(tmp_path, name, URL + "\n"), opener=o) == "ok" and o.seen == [(URL, 10)]


def test_a_missing_file_a_non_https_url_and_an_unknown_name_send_nothing(tmp_path):
    o = opener_with()
    assert lp.ping("pub-backup-prd", tmp_path, opener=o) == "no url file"
    assert lp.ping("pub-backup-prd", state_with(tmp_path, "pub-backup-prd", "http://hc-ping.com/x"), opener=o) == "no url file"
    assert lp.ping("other", state_with(tmp_path, "other", URL), opener=o) == "failed" and o.seen == []


def test_a_service_error_or_a_network_failure_is_reported_and_never_raised(tmp_path):
    st = state_with(tmp_path, "pub-backup-prd", URL)
    assert lp.ping("pub-backup-prd", st, opener=opener_with(status=500)) == "failed"
    assert lp.ping("pub-backup-prd", st, opener=opener_with(boom=OSError("dns"))) == "failed"


def test_the_exit_code_says_whether_the_ping_went_out_and_the_url_is_never_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "pub-backup-prd", URL)))
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(boom=OSError("down")), "", "", None))    # ping() bound urlopen as its default at definition, so patching urllib.request.urlopen reached nothing: this test sent a real request
    assert lp.main(["pub-backup-prd"]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "ping pub-backup-prd: failed" and "secret-uuid" not in out
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(), "", "", None))
    assert lp.main(["pub-backup-prd"]) == 0 and capsys.readouterr().out.strip() == "ping pub-backup-prd: ok"
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "empty"))
    assert lp.main(["pub-backup-prd"]) == 1 and capsys.readouterr().out.strip() == "ping pub-backup-prd: no url file"


# ---- an account with no state folder (the ESI account pgdt-svc, issue #740): the URL files in the folder PGDT_HEALTHCHECKS_DIR names

def test_with_no_state_folder_the_url_is_read_from_the_accounts_folder_named_by_the_host_setting(tmp_path, monkeypatch):
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    folder = tmp_path / ".config" / "pgdt" / "healthchecks"
    folder.mkdir(parents=True)
    (folder / "warehouse-pitr-check-svc.url").write_text(URL + "\n", encoding="utf-8")
    asked = []
    monkeypatch.setattr(lp, "_host_setting", lambda name: asked.append(name) or str(folder))
    assert lp.url_file("warehouse-pitr-check-svc") == folder / "warehouse-pitr-check-svc.url" and asked == ["PGDT_HEALTHCHECKS_DIR"]
    o = opener_with()
    assert lp.ping("warehouse-pitr-check-svc", opener=o, signal="start") == "ok" and o.seen == [(URL + "/start", 10)]
    # a state folder, where there is one, comes first: the Windows account keeps reading its own
    assert lp.url_file("pub-backup-prd", state=tmp_path) == tmp_path / "secrets" / "healthchecks_pub-backup-prd.url"
    monkeypatch.setattr(lp, "_host_setting", lambda name: None)
    assert lp.url_file("warehouse-pitr-check-svc") is None
    monkeypatch.setattr(lp, "_host_setting", lambda name: (_ for _ in ()).throw(OSError("host env unreadable")))
    assert lp.account_dir() is None                                     # an unreadable host env file never stops the job


def test_a_url_file_missing_from_the_accounts_folder_warns_in_one_line_and_exits_0(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    monkeypatch.setattr(lp, "_host_setting", lambda name: str(tmp_path))
    o = opener_with()
    monkeypatch.setattr(lp.ping, "__defaults__", (None, o, "", "", None))
    for argv in (["warehouse-backup-svc", "start"], ["warehouse-backup-svc"], ["warehouse-backup-svc", "fail"]):
        assert lp.main(argv) == 0
        out = capsys.readouterr().out
        assert out.count("\n") == 1 and out.startswith("ping warehouse-backup-svc: no url file (warning:") and "exit 0" in out, out
    assert o.seen == []
    # with the file in place the ping goes out, and a failed ping still says so by its exit code
    (tmp_path / "warehouse-backup-svc.url").write_text(URL, encoding="utf-8")
    assert lp.main(["warehouse-backup-svc"]) == 0 and capsys.readouterr().out.strip() == "ping warehouse-backup-svc: ok"
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(status=500), "", "", None))
    assert lp.main(["warehouse-backup-svc"]) == 1 and capsys.readouterr().out.strip() == "ping warehouse-backup-svc: failed"


def test_a_url_file_missing_from_a_state_folder_still_exits_1(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(lp, "_host_setting", lambda name: str(tmp_path))   # set or not, a state folder wins and keeps its exit code
    assert lp.main(["pub-backup-prd"]) == 1 and capsys.readouterr().out.strip() == "ping pub-backup-prd: no url file"


def test_an_error_whose_text_holds_the_url_prints_no_part_of_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "pub-backup-prd", URL)))
    for argv, said in ((["pub-backup-prd"], URL), (["pub-backup-prd", "fail"], f"{URL}/fail")):
        monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(boom=OSError(said)), "", "", None))
        assert lp.main(argv) == 1
        printed = capsys.readouterr()
        text = printed.out + printed.err
        assert text.strip() == "ping pub-backup-prd: failed"
        assert not any(part in text for part in ("https", "hc-ping", "secret-uuid"))


def test_start_and_fail_signals_go_to_their_own_path_and_nothing_else_does(tmp_path):
    st = state_with(tmp_path, "retention", URL)
    for sig in ("start", "fail"):
        o = opener_with()
        assert lp.ping("retention", st, opener=o, signal=sig) == "ok" and o.seen == [(f"{URL}/{sig}", 10)]
    o = opener_with()
    assert lp.ping("retention", st, opener=o, signal="log") == "failed" and o.seen == []


def test_a_body_makes_the_ping_a_post_that_carries_it_cut_to_its_limit(tmp_path):
    st = state_with(tmp_path, "watchdog-databases", URL)
    seen = []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), req.data))
        yield types.SimpleNamespace(status=200)
    assert lp.ping("watchdog-databases", st, opener=opener, signal="fail", body="docker info exit 1") == "ok"
    assert lp.ping("watchdog-databases", st, opener=opener, body="x" * 500) == "ok"
    assert seen[0] == (f"{URL}/fail", "POST", b"docker info exit 1") and seen[1][1:] == ("POST", b"x" * lp.BODY_MAX)


def test_without_a_body_the_ping_is_a_get_that_carries_no_data(tmp_path):
    st = state_with(tmp_path, "pub-backup-prd", URL)
    for sig in ("", "start", "fail"):
        o = opener_with()
        assert lp.ping("pub-backup-prd", st, opener=o, signal=sig) == "ok"
        assert [(r.get_method(), r.data) for r in o.reqs] == [("GET", None)]


def test_every_declared_check_can_be_pinged_and_every_name_pinged_has_a_check():
    """The other way round is a ping that can never arrive: a name here with no check declared has no URL file written, so every run of its
    caller says `no url file`. No Airflow DAG pings a check (decision 0086): `verify` and `check-results` are neither checks nor names."""
    assert not {"verify", "check-results"} & (DECLARED | set(lp.NAMES))
    assert DECLARED | set(lp.WSL_UNTIL_EXIT) == set(lp.NAMES), sorted((DECLARED | set(lp.WSL_UNTIL_EXIT)) ^ set(lp.NAMES))


def test_the_transition_backups_keep_pinging_their_checks_until_468s_rollback_window_ends(tmp_path):
    """The review of #1031: the WSL timers of the publication backup and the off-site copy back up the store the
    Windows members' site served until #744's retirement of the Windows site, so their checks are still pinged (a failed backup of the
    serving stores must alarm), outside the declared checks, and each is pinged by exactly one declared WSL unit."""
    assert set(lp.WSL_UNTIL_EXIT) == {"pub-backup-wsl", "offsite-backup-wsl"}
    assert not set(lp.WSL_UNTIL_EXIT) & DECLARED
    declared = yaml.safe_load((ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8"))
    texts = [text for timer in declared["wsl_timers"].values() for unit, text in timer["units"].items() if unit.endswith(".service")]
    for name in lp.WSL_UNTIL_EXIT:
        assert sum(f" {name}" in text for text in texts) == 1, name
        o = opener_with()
        assert lp.ping(name, state_with(tmp_path, name, URL), opener=o, signal="start") == "ok" and len(o.reqs) == 1


def test_a_name_no_check_has_is_answered_failed_without_a_call(tmp_path):
    """The retired WSL checks (the warehouse backup's and the host check t0, #744; the Keycloak backup's, 2026-12-21): a unit that still passed one would never reach the
    network, even with a URL file."""
    for name in ("warehouse-backup-wsl", "keycloak-backup-wsl", "t0", "seal-backups"):
        assert name not in lp.NAMES
        o = opener_with()
        assert lp.ping(name, state_with(tmp_path, name, URL), opener=o, signal="start") == "failed" and o.reqs == []


def mutant(old, new):
    assert SOURCE.count(old) == 1, old
    mod = types.ModuleType("lp_mutant")
    mod.__file__ = str(ROOT / "orchestration" / "liveness_ping.py")      # REPO is read from it
    exec(compile(SOURCE.replace(old, new), "lp_mutant.py", "exec"), mod.__dict__)
    return mod


@pytest.mark.parametrize("old,new", [
    ('NAMES = ("pub-backup-prd",\n'
     '         "keycloak-backup-prd", "retention",\n'
     '         "alerting-svc", "watchdog-databases", "watchdog-exposure",\n'
     '         "offsite-backup-prd",\n'
     '         "warehouse-backup-svc", "airflow-db-backup-svc", "offsite-backup-svc",\n'
     '         "warehouse-pitr-check-svc", "restore-drill-svc", "check-results-prd")',
     'NAMES = ("retention",)'),
    ('if not url.startswith("https://"):', 'if not url:'),
    ('return "ok" if 200 <= r.status < 300 else "failed"', 'return "ok"'),
])
def test_each_mutant_fails_a_test(tmp_path, old, new):
    m = mutant(old, new)
    st = state_with(tmp_path, "pub-backup-prd", "http://x")
    bad = (m.ping("pub-backup-prd", st, opener=opener_with()) != "no url file"
           or m.ping("pub-backup-prd", state_with(tmp_path, "pub-backup-prd", URL), opener=opener_with(status=500)) != "failed"
           or m.ping("pub-backup-prd", state_with(tmp_path, "pub-backup-prd", URL), opener=opener_with()) != "ok")
    assert bad
