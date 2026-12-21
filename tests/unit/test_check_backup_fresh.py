"""The backup freshness check (governance/check_backup_fresh.py, IWA-88), on fixed archives.

The archives are shaped like those in the backup folder on 2026-09-11: plain
dumps up to 9/8, encrypted archives after, the last from 9/9 02:04. Since the Windows exit (#744) no folder of the Windows host is judged
(the transition backups have their Healthchecks checks), and without an option the check is not applicable there as on any host.
"""
import datetime as dt
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
sys.path.insert(0, str(ROOT / "db"))
import archive_warehouse  # noqa: E402
import check_backup_fresh as c  # noqa: E402

FOLDER_SETTINGS = ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR", "PGDT_PITR_CONTAINER")


@pytest.fixture(autouse=True)
def no_host_settings(monkeypatch, tmp_path):
    """No test reads this host's settings or folders: an empty host env file, and none of the folder settings in the environment."""
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_host.env"))
    for name in FOLDER_SETTINGS:
        monkeypatch.delenv(name, raising=False)

A = c.Archive
T = dt.datetime
FILES = [
    A("lab_database_20260908_122759.dump", T(2026, 9, 8, 12, 31), 2_265_409_765),
    A("lab_database_20260908_132454.7z", T(2026, 9, 8, 13, 29), 1_978_726_388),
    A("lab_database_20260909_020002.7z", T(2026, 9, 9, 2, 4), 1_978_732_004),
]


def test_the_state_of_2026_09_11_fails_on_age():
    # Two missed nights: the newest archive was about 56 hours old at 10:00 on 9/11.
    problems = c.assess_files(FILES, T(2026, 9, 11, 10, 0))
    assert len(problems) == 1 and "56 h old" in problems[0]


def test_the_morning_after_a_good_run_passes():
    assert c.assess_files(FILES, T(2026, 9, 9, 9, 0)) == []


def test_a_check_during_the_next_run_does_not_fail_early():
    # 02:03 on 9/10: the 9/10 run is still writing, and the 9/9 archive is 24 h old.
    assert c.assess_files(FILES, T(2026, 9, 10, 2, 3)) == []


def test_just_past_the_limit_fails():
    assert c.assess_files(FILES, FILES[-1].mtime + c.MAX_AGE + dt.timedelta(minutes=1))


def test_a_shrunken_archive_fails():
    short = FILES + [A("lab_database_20260910_020002.7z", T(2026, 9, 10, 2, 1), 900_000_000)]
    problems = c.assess_files(short, T(2026, 9, 10, 9, 0))
    assert len(problems) == 1 and "45% of the one before" in problems[0]


def test_an_unencrypted_newest_archive_fails():
    plain = FILES + [A("lab_database_20260910_020002.dump", T(2026, 9, 10, 2, 4), 2_265_409_765)]
    problems = c.assess_files(plain, T(2026, 9, 10, 9, 0))
    assert len(problems) == 1 and "not encrypted" in problems[0]


def test_sizes_are_compared_within_one_kind():
    # A .7z is smaller than the .dump it came from. Only like is compared with like.
    first_7z = [FILES[0], A("lab_database_20260908_132454.7z", T(2026, 9, 8, 13, 29), 1_978_726_388)]
    assert c.assess_files(first_7z, T(2026, 9, 8, 14, 0)) == []


def test_no_archive_fails():
    assert "no backup archive" in c.assess_files([], T(2026, 9, 11))[0]


def test_only_archive_names_are_counted(tmp_path):
    (tmp_path / "pgdt_db_20260909_020002.7z").write_bytes(b"x")
    (tmp_path / "backup.ps1").write_text("")
    (tmp_path / "firewall_before_20260911.wfw").write_bytes(b"x")
    assert [a.name for a in c.archives(tmp_path)] == ["pgdt_db_20260909_020002.7z"]


def fresh_check():
    """check_backup_fresh loaded anew by its file, so NAME is built from the host settings of the test (it is built at import)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_backup_fresh_fresh", ROOT / "governance" / "check_backup_fresh.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("db_name, accepted", [(None, {"pgdt_db"}), ("lab_database", {"pgdt_db", "lab_database"})])
def test_the_warehouse_archives_take_every_name_the_database_answers_to_and_no_other(monkeypatch, db_name, accepted):
    """#1373: both prefixes, pgdt_db and the name PGDT_DB_NAME gives on this host, until the rename; anything else is not a warehouse archive."""
    if db_name:
        monkeypatch.setenv("PGDT_DB_NAME", db_name)
    else:
        monkeypatch.delenv("PGDT_DB_NAME", raising=False)
    name = fresh_check().NAME
    for prefix in ("pgdt_db", "lab_database", "pgdt_pub", "pgdt_dbx", "lab_data", "airflow", "pgdt_airflow_db"):
        assert bool(name.match(f"{prefix}_20260909_020002.7z")) is (prefix in accepted), prefix
    assert name.match("pgdt_db_20260909_020002.dump") and not name.match("pgdt_db_20260909_020002.7z.partial")


def test_main_reports_not_applicable_without_an_option_not_a_fail(capsys):
    """decision 0009: a host-dependent check reports "not applicable" explicitly, not a
    silent skip and not a FAIL either — verify.py's summary must be able to tell the two
    apart, which needs a distinct exit code. The Windows host, whose folders are not judged since #744, gets this too."""
    assert c.main() == 2
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("N/A")


# ---- the publication database's backup (db/pub/archive_pub.py) and the members' site Keycloak (db/archive_keycloak.py, decision 0053) -------
def test_only_encrypted_archives_of_the_pub_pattern_count(tmp_path):
    for name in ("pgdt_pub_20260909_024500.7z", "pgdt_pub_20260909_024500.7z.partial", "pgdt_pub_20260909_024500.dump", "lab_database_20260909_020002.7z"):
        (tmp_path / name).write_bytes(b"x")
    assert [a.name for a in c.archives(tmp_path, c.PUB_NAME)] == ["pgdt_pub_20260909_024500.7z"]


def test_only_encrypted_archives_of_the_keycloak_pattern_count(tmp_path):
    for name in ("lan-20260909T163000Z.7z", "lan-20260909T163000Z.7z.partial", "staging-20260909T163000Z.7z", "archive_keycloak.log"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "lan-20260908T163000Z").mkdir()                                  # a plain folder of the version before decision 0053
    (tmp_path / ".staging_lan-20260910T163000Z").mkdir()
    assert [a.name for a in c.archives(tmp_path, c.KEYCLOAK_NAME)] == ["lan-20260909T163000Z.7z"]


def test_the_airflow_archives_share_the_warehouse_folder_and_are_told_apart_by_name():
    assert ("Airflow database backup", "DT_BACKUP_DIR", c.AIRFLOW_NAME) in c.TWINS and ("warehouse backup", "DT_BACKUP_DIR", c.NAME) in c.TWINS
    stamp = T(2026, 9, 9, 3, 15).strftime(archive_warehouse.STAMP)
    assert c.AIRFLOW_NAME.fullmatch(f"airflow_{stamp}.7z") and not c.AIRFLOW_NAME.fullmatch(f"lab_database_{stamp}.7z")


# ---- the warehouse of record's pgBackRest repository (decision 0062)

import copy  # noqa: E402
import json  # noqa: E402

NOW = 1_800_000_000.0
HOUR = 3600.0


def _backup(kind, age_h, label=None, size=70_000_000_000, repo=20_000_000_000):
    stop = NOW - age_h * HOUR
    return {"label": label or f"{kind}-{int(age_h)}", "type": kind, "timestamp": {"start": stop - 600, "stop": stop},
            "info": {"size": size, "delta": size, "repository": {"size": repo, "delta": repo}}}


# The shape `pgbackrest --output=json info` prints (one stanza), recorded as a fixture: fresh, then each fault applied to a copy.
INFO = [{"name": "pgdt-warehouse", "status": {"code": 0, "message": "ok"}, "cipher": "aes-256-cbc",
         "backup": [_backup("full", 60), _backup("diff", 20), _backup("incr", 3)],
         "archive": [{"id": "16-1", "min": "000000010000000A00000010", "max": "000000010000000B00000002",
                      "database": {"id": 1, "repo-key": 1}}], "db": [{"id": 1, "system-id": 1, "version": "16"}]}]
ARCHIVER = {"archive_mode": "on", "last_archived_time": NOW - 120, "last_failed_time": None,
            "last_archived_wal": "000000010000000B00000002", "now": NOW}


def _judge(info=None, archiver=None):
    return c.assess_pgbackrest(INFO if info is None else info, ARCHIVER if archiver is None else archiver, NOW)


def _altered(change):
    info = copy.deepcopy(INFO)
    change(info[0])
    return info


def test_a_fresh_repository_passes_and_prints_each_kind_the_wal_range_and_the_lag():
    problems, lines = _judge()
    assert problems == []
    text = "\n".join(lines)
    assert "newest full: full-60, 2.5 d old, database 70,000,000,000 bytes, repository 20,000,000,000 bytes" in text
    assert "newest diff: diff-20" in text and "newest incr: incr-3" in text
    assert "WAL range: 000000010000000A00000010 to 000000010000000B00000002" in text and "archive lag: 0.0 h since" in text


def test_a_stale_full_fails_at_eight_days_and_not_before():
    info = _altered(lambda s: s.update(backup=[_backup("full", 8 * 24 + 1), _backup("incr", 1)]))
    problems, _ = _judge(info)
    assert len(problems) == 1 and "the newest full, full-193, is 8.0 d old (limit 8 d)" in problems[0]
    assert _judge(_altered(lambda s: s.update(backup=[_backup("full", 8 * 24 - 1), _backup("incr", 1)])))[0] == []


def test_a_newest_backup_of_any_type_older_than_max_age_fails():
    limit = c.MAX_AGE.total_seconds() / HOUR
    problems, _ = _judge(_altered(lambda s: s.update(backup=[_backup("full", 30), _backup("diff", 28)])))
    assert len(problems) == 1 and "the newest backup, diff-28 (diff), is 28.0 h old (limit 26 h)" in problems[0]
    assert _judge(_altered(lambda s: s.update(backup=[_backup("full", limit - 1)])))[0] == []


def test_one_bound_serves_every_kind_an_incremental_counts_as_the_newest():
    info = _altered(lambda s: s.update(backup=[_backup("full", 100), _backup("diff", 90), _backup("incr", 2)]))
    assert _judge(info)[0] == []


def test_a_repository_without_a_cipher_fails():
    problems, _ = _judge(_altered(lambda s: s.update(cipher="none")))
    assert problems == ["the repository is not encrypted (cipher none)"]


def test_a_failed_archive_after_the_last_success_fails_and_an_older_failure_does_not():
    later = dict(ARCHIVER, last_failed_time=NOW - 60)
    assert any("last_failed_time is later than last_archived_time" in p for p in _judge(archiver=later)[0])
    older = dict(ARCHIVER, last_failed_time=NOW - 7200)
    assert _judge(archiver=older)[0] == []


def test_archive_mode_not_on_and_nothing_archived_fail():
    assert any("archive_mode is 'off'" in p for p in _judge(archiver=dict(ARCHIVER, archive_mode="off"))[0])
    problems, _ = _judge(archiver=dict(ARCHIVER, last_archived_time=None))
    assert any("no WAL has been archived yet" in p for p in problems)


def test_a_missing_stanza_a_bad_status_and_no_backup_fail():
    assert "is missing from `pgbackrest info`" in _judge([])[0][0]
    problems, _ = _judge(_altered(lambda s: s.update(status={"code": 2, "message": "missing stanza path"})))
    assert problems == ["the stanza pgdt-warehouse has status code 2: missing stanza path"]
    problems, _ = _judge(_altered(lambda s: s.update(backup=[])))
    assert problems == ["the stanza pgdt-warehouse has no backup"]


def _runner(info=INFO, calls=None):
    def run(argv):
        if calls is not None:
            calls.append(argv)
        return json.dumps(info)
    return run


def _query(row=None, calls=None):
    text = row or f"on|{NOW - 120}||000000010000000B00000002|{NOW}"

    def query(container, sql):
        if calls is not None:
            calls.append((container, sql))
        return text + "\n"
    return query


def test_the_repository_is_read_in_the_named_container_and_writes_nothing():
    calls, reads = [], []
    info, archiver = c.read_pgbackrest("pgdt-db", _runner(calls=calls), _query(calls=reads))
    assert info == INFO and archiver["archive_mode"] == "on" and archiver["last_failed_time"] is None and archiver["now"] == NOW
    assert calls == [["docker", "exec", "-u", "postgres", "pgdt-db", "pgbackrest", "--stanza=pgdt-warehouse", "--output=json", "info"]]
    assert reads == [("pgdt-db", c.ARCHIVER_QUERY)] and "pg_stat_archiver" in c.ARCHIVER_QUERY and c.ARCHIVER_QUERY.lower().startswith("select ")
    assert not any(w in " ".join(a).lower() for a in calls for w in ("insert", "update", "backup ", "expire", "stanza-create"))


def test_the_archiver_is_read_through_dt_db_pointed_at_the_container_and_a_dsn_is_refused(monkeypatch):
    from dt import db
    seen = []
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.delenv("DT_DB_ROLE", raising=False)                  # the read-only role is a DSN session too
    monkeypatch.setenv("DT_DB_CONTAINER", "before")
    monkeypatch.setattr(db, "text", lambda sql: seen.append((os.environ["DT_DB_CONTAINER"], sql)) or "row")
    assert c._archiver_row("pgdt-db", "select 1") == "row" and seen == [("pgdt-db", "select 1")] and os.environ["DT_DB_CONTAINER"] == "before"
    monkeypatch.setenv("DT_DSN", "host=elsewhere")
    with pytest.raises(ValueError, match="DT_DSN is set"):
        c._archiver_row("pgdt-db", "select 1")


def test_main_pgbackrest_passes_fails_and_survives_an_unreadable_container(capsys):
    assert c.main_pgbackrest("pgdt-db", now=NOW, run=_runner(), query=_query()) == 0
    assert "PASS" in capsys.readouterr().out
    assert c.main_pgbackrest("pgdt-db", now=NOW, run=_runner(_altered(lambda s: s.update(cipher="none"))), query=_query()) == 1
    assert "FAIL  the repository is not encrypted" in capsys.readouterr().out

    def broken(argv):
        raise ValueError("docker exec ... exited 1: No such container")
    assert c.main_pgbackrest("pgdt-db", now=NOW, run=broken, query=_query()) == 1
    assert "FAIL  pgBackRest in pgdt-db could not be read: docker exec ... exited 1" in capsys.readouterr().out


def test_the_mode_is_chosen_by_the_flag_or_the_host_setting(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(c, "main_pgbackrest", lambda container: seen.append(container) or 0)
    assert c.main(argv=["--pgbackrest", "pgdt-db"]) == 0 and seen == ["pgdt-db"]
    assert c.main(argv=["--pgbackrest=other"]) == 0 and seen[-1] == "other"
    monkeypatch.setenv("PGDT_PITR_CONTAINER", "from-setting")
    assert c.main() == 0 and seen[-1] == "from-setting"
    monkeypatch.delenv("PGDT_PITR_CONTAINER")
    assert c.main() == 2 and len(seen) == 3, "neither: not applicable, as before (verify.py's is_na)"
    capsys.readouterr()


# ---- a small store's restic repository (--restic KIND, decision 0071), judged on recorded `restic snapshots --json`

RESTIC_SNAPSHOTS = [
    {"time": "2026-12-10T03:45:07.123456789+09:00", "id": "a1" * 32, "short_id": "a1a1a1a1", "tags": ["airflow"],
     "summary": {"total_bytes_processed": 5_242_880}},
    {"time": "2026-12-11T03:45:09.5+09:00", "id": "b2" * 32, "short_id": "b2b2b2b2", "tags": ["airflow"],
     "summary": {"total_bytes_processed": 5_300_000}},
]
TOKYO = dt.timezone(dt.timedelta(hours=9))


class RecordedProfile:
    """subprocess.run of `resticprofile ... snapshots --json`: the recorded output and exit code, and the argv it was given."""

    def __init__(self, stdout="", code=0, stderr=""):
        self.stdout, self.code, self.stderr, self.asked = stdout, code, stderr, []

    def __call__(self, argv, **kw):
        self.asked.append(argv)
        return subprocess.CompletedProcess(argv, self.code, self.stdout, self.stderr)


@pytest.mark.parametrize("now, passes", [(dt.datetime(2026, 12, 11, 12, 0, tzinfo=TOKYO), True),
                                         (dt.datetime(2026, 12, 12, 5, 45, tzinfo=TOKYO), True),       # just under 26 h
                                         (dt.datetime(2026, 12, 12, 6, 0, tzinfo=TOKYO), False)])
def test_restic_freshness_is_the_newest_snapshots_age_against_max_age(now, passes, capsys):
    run = RecordedProfile(json.dumps(list(reversed(RESTIC_SNAPSHOTS))) + "\n")                       # newest by its time, whatever the order
    assert c.main_restic("airflow", now=now, run=run) == (0 if passes else 1)
    argv = run.asked[0]
    assert argv[0] == str(pathlib.Path.home() / ".local" / "bin" / "resticprofile")                # by path: a systemd user unit's PATH holds no ~/.local/bin
    assert argv[argv.index("--config") + 1].endswith("profiles.yaml") and pathlib.Path(argv[argv.index("--config") + 1]).is_file()
    assert argv[argv.index("--name"):] == ["--name", "airflow", "snapshots", "--tag", "airflow", "--json"]
    out = capsys.readouterr().out
    assert "2 snapshot(s) of airflow; newest b2b2b2b2" in out
    assert ("PASS" in out) is passes and ("the newest snapshot of airflow, b2b2b2b2" in out) is not passes


def test_restic_freshness_fails_on_no_snapshot_or_a_repository_it_cannot_read(capsys):
    now = dt.datetime(2026, 12, 11, 12, 0, tzinfo=TOKYO)
    assert c.main_restic("airflow", now=now, run=RecordedProfile("[]\n")) == 1
    assert "FAIL  the restic repository holds no snapshot of airflow" in capsys.readouterr().out
    refused = RecordedProfile(code=1, stderr="Fatal: unable to open repository")
    assert c.main_restic("airflow", now=now, run=refused) == 1
    assert "FAIL  the restic repository cannot be read: RuntimeError: resticprofile exit 1: Fatal: unable to open repository" in capsys.readouterr().out
    assert c.main_restic("airflow", now=now, run=RecordedProfile("not json")) == 1

    def missing(argv, **kw):
        raise FileNotFoundError("resticprofile")
    assert c.main_restic("airflow", now=now, run=missing) == 1


def test_the_restic_option_takes_over_and_without_it_nothing_changes(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(c, "main_restic", lambda kind: seen.append(kind) or 0)
    assert c.main(argv=["--restic", "airflow"]) == 0 and seen == ["airflow"]
    assert c.main(argv=["--restic=airflow"]) == 0 and seen == ["airflow", "airflow"]
    assert c.main(argv=["--restic"]) == 1 and len(seen) == 2
    assert c.main(argv=[]) == 2 and len(seen) == 2                                               # as before: not applicable
    capsys.readouterr()

def test_the_sealed_bound_stays_for_the_0029_probe():
    assert c.SEALED_MAX_AGE == dt.timedelta(hours=52)  # Control Plane's 0029 probe imports this name
