"""orchestration/liveness_ping.py: the outside dead-man switch. A ping that cannot be sent never fails the job, and the URL is never printed."""
import contextlib
import pathlib
import sys
import types

import pytest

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


@pytest.mark.parametrize("name", ["t0", "verify", "check-results"])
def test_each_check_pings_its_own_url_file(tmp_path, name):
    o = opener_with()
    assert lp.ping(name, state_with(tmp_path, name, URL + "\n"), opener=o) == "ok" and o.seen == [(URL, 10)]


def test_a_missing_file_a_non_https_url_and_an_unknown_name_send_nothing(tmp_path):
    o = opener_with()
    assert lp.ping("verify", tmp_path, opener=o) == "no url file"
    assert lp.ping("verify", state_with(tmp_path, "verify", "http://hc-ping.com/x"), opener=o) == "no url file"
    assert lp.ping("other", state_with(tmp_path, "other", URL), opener=o) == "failed" and o.seen == []


def test_a_service_error_or_a_network_failure_is_reported_and_never_raised(tmp_path):
    st = state_with(tmp_path, "verify", URL)
    assert lp.ping("verify", st, opener=opener_with(status=500)) == "failed"
    assert lp.ping("verify", st, opener=opener_with(boom=OSError("dns"))) == "failed"


def test_the_exit_code_says_whether_the_ping_went_out_and_the_url_is_never_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "verify", URL)))
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(boom=OSError("down")), "", "", None))    # ping() bound urlopen as its default at definition, so patching urllib.request.urlopen reached nothing: this test sent a real request
    assert lp.main(["verify"]) == 1
    out = capsys.readouterr().out
    assert out.strip() == "ping verify: failed" and "secret-uuid" not in out
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(), "", "", None))
    assert lp.main(["verify"]) == 0 and capsys.readouterr().out.strip() == "ping verify: ok"
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "empty"))
    assert lp.main(["verify"]) == 1 and capsys.readouterr().out.strip() == "ping verify: no url file"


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
    # a state folder, where there is one, comes first: the WSL and Windows accounts keep reading theirs
    assert lp.url_file("verify", state=tmp_path) == tmp_path / "secrets" / "healthchecks_verify.url"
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
    assert lp.main(["verify"]) == 1 and capsys.readouterr().out.strip() == "ping verify: no url file"


def test_an_error_whose_text_holds_the_url_prints_no_part_of_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "verify", URL)))
    for argv, said in ((["verify"], URL), (["verify", "fail"], f"{URL}/fail")):
        monkeypatch.setattr(lp.ping, "__defaults__", (None, opener_with(boom=OSError(said)), "", "", None))
        assert lp.main(argv) == 1
        printed = capsys.readouterr()
        text = printed.out + printed.err
        assert text.strip() == "ping verify: failed"
        assert not any(part in text for part in ("https", "hc-ping", "secret-uuid"))


def test_start_and_fail_signals_go_to_their_own_path_and_nothing_else_does(tmp_path):
    st = state_with(tmp_path, "retention", URL)
    for sig in ("start", "fail"):
        o = opener_with()
        assert lp.ping("retention", st, opener=o, signal=sig) == "ok" and o.seen == [(f"{URL}/{sig}", 10)]
    o = opener_with()
    assert lp.ping("retention", st, opener=o, signal="log") == "failed" and o.seen == []


def test_a_body_makes_the_ping_a_post_that_carries_it_cut_to_its_limit(tmp_path):
    st = state_with(tmp_path, "docker-engine", URL)
    seen = []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), req.data))
        yield types.SimpleNamespace(status=200)
    assert lp.ping("docker-engine", st, opener=opener, signal="fail", body="docker info exit 1") == "ok"
    assert lp.ping("docker-engine", st, opener=opener, body="x" * 500) == "ok"
    assert seen[0] == (f"{URL}/fail", "POST", b"docker info exit 1") and seen[1][1:] == ("POST", b"x" * lp.BODY_MAX)


def test_without_a_body_the_ping_is_a_get_that_carries_no_data(tmp_path):
    st = state_with(tmp_path, "verify", URL)
    for sig in ("", "start", "fail"):
        o = opener_with()
        assert lp.ping("verify", st, opener=o, signal=sig) == "ok"
        assert [(r.get_method(), r.data) for r in o.reqs] == [("GET", None)]


def test_every_declared_check_can_be_pinged_and_every_name_pinged_has_a_check():
    """The other way round is the night's dead-man ping: `verify` was once a name here with no check declared, so no URL file was ever
    written and every run of pgdt_verify's last task said `no url file`."""
    assert DECLARED | set(lp.WSL_UNTIL_EXIT) == set(lp.NAMES), sorted((DECLARED | set(lp.WSL_UNTIL_EXIT)) ^ set(lp.NAMES))


def test_the_live_wsl_backups_keep_pinging_their_checks_until_the_windows_exit(tmp_path):
    """#809: the WSL timers of the publication backup, the Keycloak backup and the off-site copy back up the serving site until #468 or
    #744, so their checks are still pinged (a failed backup must still alarm), outside the declared checks, whose 20 slots the -prd checks
    wait to take."""
    assert set(lp.WSL_UNTIL_EXIT) == {"pub-backup-wsl", "keycloak-backup-wsl", "offsite-backup-wsl"}
    assert not set(lp.WSL_UNTIL_EXIT) & (DECLARED | set(lp.RETIRED))
    for name in lp.WSL_UNTIL_EXIT:
        o = opener_with()
        assert lp.ping(name, state_with(tmp_path, name, URL), opener=o, signal="start") == "ok" and len(o.reqs) == 1


def test_a_retired_check_is_answered_failed_without_a_call(tmp_path):
    """A frozen WSL unit still passes a retired key (#740): it is in no table, and its ping never reaches the network, even with a
    URL file."""
    assert set(lp.RETIRED) == {"warehouse-backup-wsl"}
    assert not set(lp.RETIRED) & (set(lp.NAMES) | DECLARED)
    for name in lp.RETIRED:
        o = opener_with()
        assert lp.ping(name, state_with(tmp_path, name, URL), opener=o, signal="start") == "failed" and o.reqs == []


def mutant(old, new):
    assert SOURCE.count(old) == 1, old
    mod = types.ModuleType("lp_mutant")
    mod.__file__ = str(ROOT / "orchestration" / "liveness_ping.py")      # REPO is read from it
    exec(compile(SOURCE.replace(old, new), "lp_mutant.py", "exec"), mod.__dict__)
    return mod


@pytest.mark.parametrize("old,new", [
    ('NAMES = ("t0", "verify", "pub-backup-prd", "seal-backups",\n'
     '         "keycloak-backup-prd", "retention",\n'
     '         "members-site", "docker-engine", "members-api", "pub-database", "watchdog-databases", "watchdog-exposure",\n'
     '         "check-results", "offsite-backup-prd",\n'
     '         "warehouse-backup-svc", "airflow-db-backup-svc", "offsite-backup-svc",\n'
     '         "warehouse-pitr-check-svc", "restore-drill-svc", "check-results-prd")',
     'NAMES = ("t0",)'),
    ('if not url.startswith("https://"):', 'if not url:'),
    ('return "ok" if 200 <= r.status < 300 else "failed"', 'return "ok"'),
])
def test_each_mutant_fails_a_test(tmp_path, old, new):
    m = mutant(old, new)
    st = state_with(tmp_path, "verify", "http://x")
    bad = (m.ping("verify", st, opener=opener_with()) != "no url file"
           or m.ping("verify", state_with(tmp_path, "verify", URL), opener=opener_with(status=500)) != "failed"
           or m.ping("verify", state_with(tmp_path, "verify", URL), opener=opener_with()) != "ok")
    assert bad


# ---- the disks, judged by the host check t0

GiB = 2 ** 30
# Two fake filesystems: folder -> (device, mount point). The names are made up; no path of a host is written here.
FS = {"/srv/backup": (1, "/srv"), "/srv/backup/pub": (1, "/srv"), "/data/state": (2, "/data")}


def usage_of(sizes, boom=None):
    """A shutil.disk_usage stand-in: mount point -> (used, free) in GiB; total is used + free + 5 % kept for root, as ext4 keeps it."""
    def usage(folder):
        where = FS[folder][1]
        if boom and where in boom:
            raise boom[where]
        used, free = sizes[where]
        return types.SimpleNamespace(total=int((used + free) * 1.05 * GiB), used=int(used * GiB), free=int(free * GiB))
    return usage


def stat_of(boom=None):
    def stat(folder):
        if boom and folder in boom:
            raise boom[folder]
        if folder not in FS:
            raise FileNotFoundError(folder)
        return types.SimpleNamespace(st_dev=FS[folder][0])
    return stat


def report(sizes, boom=None, stat_boom=None, folders=(("DT_BACKUP_DIR", "/srv/backup"), ("PGDT_STATE_DIR", "/data/state"))):
    return lp.disk_report(list(folders), usage=usage_of(sizes, boom), stat=stat_of(stat_boom), mount=lambda f: FS[f][1])


def test_the_thresholds_are_80_and_90():
    assert (lp.DISK_WARN_PERCENT, lp.DISK_FAIL_PERCENT) == (80, 90)


def test_the_folders_are_the_checkout_the_state_folder_and_each_set_host_setting():
    said = {"DT_BACKUP_DIR": "/srv/backup", "PGDT_DAG_STATE_DIR": "/data/state"}
    out = lp.written_folders(setting=said.get, environ={"PGDT_STATE_DIR": "/data/state"})
    assert out == [("checkout", str(lp.REPO)), ("PGDT_STATE_DIR", "/data/state"), ("DT_BACKUP_DIR", "/srv/backup"),
                   ("PGDT_DAG_STATE_DIR", "/data/state")]
    assert lp.written_folders(setting=lambda name: None, environ={}) == [("checkout", str(lp.REPO))]


def test_every_disk_setting_is_a_host_setting_of_the_template():
    names = (ROOT / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    assert all(f"\n{n}=" in names for n in lp.DISK_SETTINGS)


def test_disks_under_the_warning_line_are_ok():
    assert report({"/srv": (79.9, 20.1), "/data": (10, 90)}) == ("ok", [], [])


@pytest.mark.parametrize("used,free,said", [(80, 20, "80%"), (89.99, 10.01, "89%")])
def test_from_80_up_to_just_under_90_a_disk_warns_with_its_figure_rounded_down(used, free, said):
    assert report({"/srv": (used, free), "/data": (1, 99)}) == ("warn", [f"/srv {said} used (warn at 80%)"], [])


def test_at_90_a_disk_fails_and_the_failing_one_is_named_before_the_warning_one():
    assert report({"/srv": (10, 90), "/data": (84, 16)}) == ("warn", ["/data 84% used (warn at 80%)"], [])
    assert report({"/srv": (97, 3), "/data": (84, 16)}) == ("fail", ["/srv 97% used (fail at 90%)", "/data 84% used (warn at 80%)"], [])


def test_the_room_is_used_plus_available_so_the_space_kept_for_root_does_not_hide_a_full_disk():
    """90 used and 10 available is 90 % in df's Use% though the total, with root's 5 %, would say 85.7 %."""
    assert report({"/srv": (90, 10), "/data": (1, 99)})[:2] == ("fail", ["/srv 90% used (fail at 90%)"])


def test_two_folders_on_one_filesystem_are_judged_once():
    folders = (("DT_BACKUP_DIR", "/srv/backup"), ("DT_PUB_BACKUP_DIR", "/srv/backup/pub"))
    assert report({"/srv": (95, 5)}, folders=folders) == ("fail", ["/srv 95% used (fail at 90%)"], [])


def test_a_folder_that_is_not_there_is_skipped_and_listed_by_its_setting():
    assert report({"/data": (1, 99)}, folders=(("DT_KEYCLOAK_BACKUP_DIR", "/gone"), ("PGDT_STATE_DIR", "/data/state"))) == (
        "ok", [], ["DT_KEYCLOAK_BACKUP_DIR"])


def test_a_disk_whose_size_cannot_be_read_warns_and_never_raises():
    assert report({"/data": (1, 99)}, boom={"/srv": PermissionError("denied")}) == ("warn", ["/srv unreadable (PermissionError; warn)"], [])
    assert report({"/srv": (0, 0), "/data": (1, 99)}) == ("warn", ["/srv reports no size (warn)"], [])
    assert report({"/data": (1, 99)}, stat_boom={"/srv/backup": PermissionError("denied")}) == (
        "warn", ["DT_BACKUP_DIR unreadable (PermissionError; warn)"], [])


def test_unreadable_host_settings_warn_and_never_raise(monkeypatch):
    def broken(setting=None, environ=None):
        raise PermissionError("host.env")
    monkeypatch.setattr(lp, "written_folders", broken)
    assert lp.disk_report() == ("warn", ["host settings unreadable (PermissionError; warn)"], [])


def test_the_mount_point_is_the_folder_or_its_nearest_parent_that_is_one(tmp_path):
    root = lp.mount_point(tmp_path)
    assert pathlib.Path(tmp_path).resolve().is_relative_to(pathlib.Path(root).resolve()) and lp.mount_point(root) == root


def run_t0(monkeypatch, tmp_path, judged, argv=("t0",)):
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "t0", URL)))
    seen = []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), req.data))
        yield types.SimpleNamespace(status=200)
    monkeypatch.setattr(lp.ping, "__defaults__", (None, opener, "", "", None))
    calls = []
    code = lp.main(list(argv), report=lambda: calls.append(1) or judged)
    return code, seen, calls


def test_t0_with_room_on_every_disk_sends_a_plain_success_ping(monkeypatch, tmp_path, capsys):
    code, seen, _ = run_t0(monkeypatch, tmp_path, ("ok", [], ["PGDT_RELEASE_DIR"]))
    assert code == 0 and seen == [(URL, "GET", None)]
    assert capsys.readouterr().out.splitlines() == ["ping t0: ok", "disks: ok; not there: PGDT_RELEASE_DIR"]


def test_t0_with_a_disk_past_80_sends_a_success_ping_whose_body_names_it(monkeypatch, tmp_path, capsys):
    code, seen, _ = run_t0(monkeypatch, tmp_path, ("warn", ["/data 84% used (warn at 80%)"], []))
    assert code == 0 and seen == [(URL, "POST", b"/data 84% used (warn at 80%)")]
    assert capsys.readouterr().out.splitlines()[1] == "disks: warn; /data 84% used (warn at 80%)"


def test_t0_with_a_disk_past_90_sends_a_fail_ping_naming_drive_and_percent_and_exits_1(monkeypatch, tmp_path, capsys):
    code, seen, _ = run_t0(monkeypatch, tmp_path, ("fail", ["/srv 93% used (fail at 90%)", "/data 81% used (warn at 80%)"], []))
    assert code == 1 and seen == [(f"{URL}/fail", "POST", b"/srv 93% used (fail at 90%); /data 81% used (warn at 80%)")]
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "ping t0: ok" and "secret-uuid" not in out


def test_only_a_plain_t0_judges_the_disks(monkeypatch, tmp_path, capsys):
    code, seen, calls = run_t0(monkeypatch, tmp_path, ("fail", ["/srv 99% used (fail at 90%)"], []), argv=("t0", "start"))
    assert (code, calls, seen) == (0, [], [(f"{URL}/start", "GET", None)])
    monkeypatch.setenv("PGDT_STATE_DIR", str(state_with(tmp_path, "verify", URL)))
    assert lp.main(["verify"], report=lambda: pytest.fail("verify must not judge the disks")) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "ping verify: ok"
