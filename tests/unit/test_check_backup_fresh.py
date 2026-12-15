"""The backup freshness check (governance/check_backup_fresh.py, IWA-88), on fixed archives.

The archives are shaped like those in the backup folder on 2026-09-11: plain
dumps up to 9/8, encrypted archives after, the last from 9/9 02:04. Since 2026-12-01 every nightly backup is a WSL timer, judged by its
files alone; no scheduled task is read.
"""
import datetime as dt
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
sys.path.insert(0, str(ROOT / "db"))
import archive_warehouse  # noqa: E402
import check_backup_fresh as c  # noqa: E402
import host_tasks  # noqa: E402

WSL_MOUNTS = "/mnt/"                                   # where WSL mounts a Windows drive; the drive letter is added apart, so no host path literal
FOLDER_SETTINGS = ("DT_BACKUP_DIR", "DT_SEALED_DIR", "DT_SEAL_SOURCE_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR", "PGDT_WSL_HOME", "PGDT_PITR_CONTAINER")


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


def test_no_scheduled_task_is_read():
    """The backups are WSL timers, which Windows cannot read, and the sealing task is SYSTEM's: the check reads files only."""
    assert not hasattr(c, "read_task") and not hasattr(c, "TASK")
    assert "Get-ScheduledTask" not in (ROOT / "governance" / "check_backup_fresh.py").read_text(encoding="utf-8")


def test_only_archive_names_are_counted(tmp_path):
    (tmp_path / "lab_database_20260909_020002.7z").write_bytes(b"x")
    (tmp_path / "backup.ps1").write_text("")
    (tmp_path / "firewall_before_20260911.wfw").write_bytes(b"x")
    assert [a.name for a in c.archives(tmp_path)] == ["lab_database_20260909_020002.7z"]


def test_the_folders_are_host_settings_and_an_unset_one_fails_naming_it(monkeypatch, capsys):
    # Zetrach-Solution/power-grid-dt-history#1841: no folder is written in the code (the pre-commit hook no-host-path); each is a host setting (dt/paths.py), and an unset one is a failure, never a guess.
    assert (c.BACKUP_SETTING, c.SEALED_SETTING, c.PUB_SETTING) == ("DT_BACKUP_DIR", "DT_SEALED_DIR", "DT_PUB_BACKUP_DIR")
    assert c.main(is_windows=True) == 1                     # the autouse fixture names none of them, nor the WSL account's home
    out = capsys.readouterr().out
    assert "FAIL  the sealed backup directory is not named: DT_SEALED_DIR is not set" in out
    assert "FAIL  sealed copy: its source is not named: DT_SEAL_SOURCE_DIR is not set" in out
    assert "FAIL  backups (WSL): their folders are not named: ${PGDT_WSL_HOME} has no value here" in out


def test_an_unset_sealed_folder_is_a_failure_that_names_its_setting(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 7)
    monkeypatch.delenv("DT_SEALED_DIR", raising=False)
    assert c.main(is_windows=True) == 1
    out = capsys.readouterr().out
    assert "DT_SEALED_DIR is not set" in out and "FAIL  Keycloak backup" not in out


def test_main_reports_not_applicable_off_windows_not_a_fail(monkeypatch, capsys):
    """decision 0009: a host-dependent check reports "not applicable" explicitly, not a
    silent skip and not a FAIL either — verify.py's summary must be able to tell the two
    apart, which needs a distinct exit code."""
    assert c.main(is_windows=False) == 2
    assert "N/A" in capsys.readouterr().out


# --- the sealed copy: judged by its files (the sealing task is SYSTEM's and not readable by this account) -------------------------

H1, H2 = "a" * 64, "b" * 64
SEALED_FILES = [A("lab_database_20261013_020002.7z", T(2026, 10, 13, 2, 4), 100), A("lab_database_20261014_020002.7z", T(2026, 10, 14, 2, 4), 100)]
SEALED_NOW = T(2026, 10, 14, 9, 0)
MANIFEST = {"lab_database_20261013_020002.7z": H2, "lab_database_20261014_020002.7z": H1}


def _sealed(files=SEALED_FILES, manifest=MANIFEST, now=SEALED_NOW, actual=H1):
    return c.assess_sealed(files, manifest, now, lambda name: actual)


def test_a_fresh_listed_and_intact_seal_passes():
    assert _sealed() == []


def test_the_bound_is_52_hours_and_lives_in_one_named_place():
    assert c.SEALED_MAX_AGE == dt.timedelta(hours=52)            # control plane's 0029 probe imports this name
    assert _sealed(now=T(2026, 10, 16, 6, 0)) == []              # 51.9 h
    assert any("53 h old" in m for m in _sealed(now=T(2026, 10, 16, 7, 30)))   # 53.4 h, past the limit


def test_a_stale_seal_fails():
    out = _sealed(now=T(2026, 10, 17, 2, 4))
    assert len(out) == 1 and "72 h old" in out[0] and "limit 52 h" in out[0]


def test_a_missing_seal_fails():
    assert _sealed(files=[]) == ["no sealed encrypted archive"]
    # a plain dump in the sealed folder is not a seal
    assert _sealed(files=[A("lab_database_20261014_020002.dump", T(2026, 10, 14, 2, 4), 100)]) == ["no sealed encrypted archive"]


def test_an_archive_missing_from_the_manifest_fails():
    out = _sealed(manifest={"lab_database_20261013_020002.7z": H2})
    assert out == ["the newest sealed archive, lab_database_20261014_020002.7z, is not listed in MANIFEST.sha256"]


def test_a_hash_mismatch_fails():
    out = _sealed(actual="c" * 64)
    assert out == ["the newest sealed archive, lab_database_20261014_020002.7z, does not match its hash in MANIFEST.sha256"]


def test_an_unreadable_manifest_fails():
    assert _sealed(manifest=None) == ["MANIFEST.sha256 cannot be read"]


def test_only_the_newest_archive_is_hashed():
    asked = []
    c.assess_sealed(SEALED_FILES, MANIFEST, SEALED_NOW, lambda n: asked.append(n) or H1)
    assert asked == ["lab_database_20261014_020002.7z"]


def test_the_manifest_is_read_in_sha256sum_format(tmp_path):
    (tmp_path / "MANIFEST.sha256").write_text(f"{H1.upper()}  lab_database_20261014_020002.7z\n{H2} *lab_database_20261013_020002.7z\nnoise\n", encoding="utf-8")
    assert c.read_manifest(tmp_path) == {"lab_database_20261014_020002.7z": H1, "lab_database_20261013_020002.7z": H2}


def test_a_sealed_folder_pruned_by_the_warehouse_retention_still_checks_out(tmp_path):
    """The seal job applies archive_warehouse.to_drop to the sealed folder and drops the deleted archives' lines from the manifest
    (governance/guardrails/seal_backups.ps1); the check judges only the newest archive, which the rule always keeps, so a pruned folder
    passes as the full one did. A night from 2026-09-30 to 2026-12-02, each archive written 7 minutes after its stamp."""
    first = T(2026, 9, 30, 2, 0)
    lines = []
    for i in range(64):
        written = first + dt.timedelta(days=i, minutes=7)
        name = archive_warehouse.archive_name(SEALED_FILES[0].name.rsplit("_", 2)[0], first + dt.timedelta(days=i)) + ".7z"
        (tmp_path / name).write_bytes(name.encode("ascii"))
        os.utime(tmp_path / name, (written.timestamp(), written.timestamp()))
        lines.append(f"{c.sha256_of(tmp_path / name)}  {name}\r\n")
    (tmp_path / c.SEALED_MANIFEST).write_bytes("".join(lines).encode("ascii"))
    now = first + dt.timedelta(days=63, hours=1)
    full = c.archives(tmp_path)
    drop = set(archive_warehouse.to_drop([(a.name, a.mtime) for a in full]))
    assert len(drop) == 55 and full[-1].name not in drop
    for name in drop:
        (tmp_path / name).unlink()
    (tmp_path / c.SEALED_MANIFEST).write_bytes("".join(ln for ln in lines if ln.split()[1] not in drop).encode("ascii"))
    pruned = c.archives(tmp_path)
    assert len(pruned) == 9 and set(c.read_manifest(tmp_path)) == {a.name for a in pruned}
    assert c.assess_sealed(pruned, c.read_manifest(tmp_path), now, lambda n: c.sha256_of(tmp_path / n)) == []


def test_the_sealed_folder_is_its_own_setting_and_the_task_is_named():
    assert c.SEALED_SETTING == "DT_SEALED_DIR" != c.BACKUP_SETTING and c.SEAL_TASK == "PGDT_SealBackups"


def test_main_fails_when_the_sealed_copy_is_missing(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 7)
    monkeypatch.setenv("DT_SEALED_DIR", str(tmp_path / "nowhere"))
    assert c.main(is_windows=True) == 1
    assert "sealed backup directory" in capsys.readouterr().out


TWIN_ARCHIVES = {"kc_wsl": "lan-20260908T164500Z.7z", "lab_database_wsl": "lab_database_20260909_022000.7z", "pub_wsl": "pgdt_pub_20260909_025000.7z"}


def _twins(tmp_path, finished, airflow=True):
    """A WSL home under tmp_path whose host env file names the three backup folders, each with an archive finished at `finished`."""
    home = tmp_path / "wsl_home"
    (home / ".config" / "pgdt").mkdir(parents=True)
    names = dict(TWIN_ARCHIVES)
    for folder, name in list(names.items()) + ([("lab_database_wsl", "airflow_20260909_031500.7z")] if airflow else []):
        (tmp_path / folder).mkdir(exist_ok=True)
        f = tmp_path / folder / name
        f.write_bytes(b"x" * 10)
        os.utime(f, (finished.timestamp(), finished.timestamp()))
    (home / ".config" / "pgdt" / "host.env").write_text(
        f"DT_KEYCLOAK_BACKUP_DIR={tmp_path / 'kc_wsl'}\nDT_BACKUP_DIR={tmp_path / 'lab_database_wsl'}\nDT_PUB_BACKUP_DIR={tmp_path / 'pub_wsl'}\n",
        encoding="utf-8")
    return home


def _main_with(monkeypatch, tmp_path, sealed_age_h, manifest_hash="real", twins_age_h=7):
    """main() on a sealed folder whose newest archive is `sealed_age_h` hours old at the faked 'now', with the WSL timers' folders and
    archives `twins_age_h` hours old (None: no WSL home is named). The Windows account's DT_BACKUP_DIR names a folder whose only archive
    is a month old: the retired Windows task's, which is not judged."""
    import hashlib
    now = T(2026, 9, 9, 9, 0)
    if twins_age_h is None:
        monkeypatch.delenv("PGDT_WSL_HOME", raising=False)
    else:
        monkeypatch.setenv("PGDT_WSL_HOME", str(_twins(tmp_path, now - dt.timedelta(hours=twins_age_h))))
    windows, sealed = tmp_path / "windows_lab_database", tmp_path / "sealed"
    windows.mkdir()
    sealed.mkdir()
    for folder, age, name in ((windows, 24 * 30, "lab_database_20260810_020002.7z"), (sealed, sealed_age_h, "lab_database_20260909_022000.7z")):
        f = folder / name
        f.write_bytes(b"x" * 10)
        t = (now - dt.timedelta(hours=age)).timestamp()
        os.utime(f, (t, t))
    real = hashlib.sha256(b"x" * 10).hexdigest()
    (sealed / "MANIFEST.sha256").write_text(f"{real if manifest_hash == 'real' else manifest_hash}  lab_database_20260909_022000.7z\n", encoding="utf-8")
    monkeypatch.setattr(c.dt, "datetime", type("D", (dt.datetime,), {"now": classmethod(lambda cls: now)}))
    monkeypatch.setenv("DT_BACKUP_DIR", str(windows))
    monkeypatch.setenv("DT_SEALED_DIR", str(sealed))
    monkeypatch.setenv("DT_SEAL_SOURCE_DIR", str(tmp_path / "lab_database_wsl"))          # the WSL warehouse folder _twins names


def test_main_passes_on_fresh_files_and_never_judges_the_windows_warehouse_folder(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 7)
    assert c.main(is_windows=True) == 0
    out = capsys.readouterr().out
    assert "windows_lab_database" not in out and "lab_database_20260810_020002.7z" not in out
    assert "this account cannot read the task PGDT_SealBackups" in out and "elevated apply of 2026-10-15" in out and "52 h" in out
    judged = c.judged_twins()
    assert judged and len(judged) < len(c.TWINS)
    for twin in c.TWINS:
        assert (f"=== 1 archive(s) of the {twin[0]} (WSL) in " in out) is (twin in judged), twin[0]


def test_only_the_twins_whose_wsl_timer_is_enabled_are_judged():
    """Airflow's metadata database is backed up only on ESI (its WSL timer retired at #744), so it is not judged here; the warehouse (the
    frozen Windows copy), publication and Keycloak backups are, while their WSL timers are enabled."""
    assert [e for e, _, _ in c.judged_twins()] == ["Keycloak backup", "warehouse backup", "publication backup"]
    declared = host_tasks.load()
    declared["wsl_timers"]["Keycloak backup"]["enabled"] = False
    assert [e for e, _, _ in c.judged_twins(declared)] == ["warehouse backup", "publication backup"]


def test_the_seal_source_must_be_the_wsl_warehouse_folder(monkeypatch, tmp_path, capsys):
    """PGDT_SealBackups reads its source as DT_SEAL_SOURCE_DIR of this account; the WSL warehouse backup writes the WSL account's
    DT_BACKUP_DIR. Two names of one folder: the check fails when they part, naming both."""
    value = _value(WSL_FORMS)
    assert c.assess_seal_source("E:\\backup\\lab_database_wsl\\", value) == []
    assert c.assess_seal_source(None, value) == ["its source is not named: DT_SEAL_SOURCE_DIR is not set (conf/deploy/host.env.template)"]
    assert c.assess_seal_source("E:\\backup\\lab_database", value) == [
        "its source E:\\backup\\lab_database (DT_SEAL_SOURCE_DIR) is not the warehouse backup's folder E:/backup/lab_database_wsl "
        "(DT_BACKUP_DIR of the WSL account)"]
    assert c.assess_seal_source("E:\\backup\\lab_database", _value({})) == []          # the WSL folders' own failure names the setting
    _main_with(monkeypatch, tmp_path, 7)
    monkeypatch.setenv("DT_SEAL_SOURCE_DIR", str(tmp_path / "windows_lab_database"))
    assert c.main(is_windows=True) == 1
    assert "FAIL  sealed copy: its source " in capsys.readouterr().out


def test_main_fails_on_a_stale_sealed_folder_whose_original_is_fresh(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 60)
    assert c.main(is_windows=True) == 1
    out = capsys.readouterr().out
    assert "FAIL  sealed copy:" in out and "60 h old" in out


def test_main_fails_on_a_hash_mismatch_with_a_fresh_seal(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 7, manifest_hash="d" * 64)
    assert c.main(is_windows=True) == 1
    assert "FAIL  sealed copy: the newest sealed archive" in capsys.readouterr().out


def test_main_fails_cleanly_on_a_manifest_that_is_not_text(monkeypatch, tmp_path, capsys):
    """A manifest with bytes that are not UTF-8 raises UnicodeDecodeError (a ValueError); main reports the sealed copy as failing, it does not crash."""
    _main_with(monkeypatch, tmp_path, 7)
    (tmp_path / "sealed" / "MANIFEST.sha256").write_bytes(b"\xff\xfe\x00 not text \x80\x81")
    assert c.main(is_windows=True) == 1
    assert "FAIL  sealed copy:" in capsys.readouterr().out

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


# ---- the WSL timers (conf/deploy/host_tasks.yaml, wsl_timers): their own folders, named in the WSL account's host env file --------------
def test_the_twins_are_the_wsl_timers_that_write_a_backup_folder_and_their_names_follow_the_scripts():
    full = yaml.safe_load((ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8"))
    declared = full["wsl_timers"]
    writes = {(entry, setting) for entry, timer in declared.items() for text in timer["units"].values()
              for setting in ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR") if f"Environment={setting}=" in text}
    # Airflow's metadata database is backed up only on ESI (svc_host_timers, whose units read their folder from the host env file)
    assert "Airflow database backup" in full["svc_host_timers"] and "Airflow database backup" not in declared
    assert writes | {("Airflow database backup", "DT_BACKUP_DIR")} == {(entry, setting) for entry, setting, _ in c.TWINS}
    stamp = T(2026, 9, 9, 3, 15).strftime(archive_warehouse.STAMP)
    assert c.AIRFLOW_NAME.fullmatch(f"airflow_{stamp}.7z") and not c.AIRFLOW_NAME.fullmatch(f"lab_database_{stamp}.7z")


def _value(settings):
    def value(name):
        if name not in settings:
            raise host_tasks.Unresolved(f"${{{name}}} has no value for the WSL account")
        return settings[name]
    return value


WSL_FORMS = {"DT_KEYCLOAK_BACKUP_DIR": WSL_MOUNTS + "e/backup/keycloak_wsl", "DT_BACKUP_DIR": WSL_MOUNTS + "e/backup/lab_database_wsl",
             "DT_PUB_BACKUP_DIR": WSL_MOUNTS + "e/backup/pgdt_pub_wsl"}
WINDOWS_FORMS = {"DT_KEYCLOAK_BACKUP_DIR": "E:\\backup\\keycloak", "DT_BACKUP_DIR": "E:\\backup\\lab_database", "DT_PUB_BACKUP_DIR": "E:\\backup\\pgdt_pub"}


def test_a_twin_folder_in_its_wsl_form_is_read_as_the_windows_drive():
    out = c.twin_folders(_value(WSL_FORMS), WINDOWS_FORMS.get, windows=True)
    assert [(e, f, p) for e, _, _, f, p in out] == [
        ("Keycloak backup", "E:/backup/keycloak_wsl", None), ("warehouse backup", "E:/backup/lab_database_wsl", None),
        ("publication backup", "E:/backup/pgdt_pub_wsl", None), ("Airflow database backup", "E:/backup/lab_database_wsl", None)]
    assert c.twin_folders(_value(WSL_FORMS), WINDOWS_FORMS.get, windows=False)[0][3] == WSL_MOUNTS + "e/backup/keycloak_wsl"


def test_a_twin_folder_that_is_the_windows_accounts_own_fails_whatever_its_form():
    same = {**WSL_FORMS, "DT_BACKUP_DIR": WSL_MOUNTS + "E/Backup/lab_database/"}
    problems = {e: p for e, _, _, _, p in c.twin_folders(_value(same), WINDOWS_FORMS.get, windows=True)}
    assert problems["Keycloak backup"] is None and problems["publication backup"] is None
    for entry in ("warehouse backup", "Airflow database backup"):
        assert "is the Windows account's own folder" in problems[entry]
    assert c.same_folder("E:/backup/x", "e:\\Backup\\x\\") and not c.same_folder("E:/backup/x", "E:/backup/x_wsl")


def test_an_unnamed_twin_folder_fails_naming_its_setting_and_an_unreadable_wsl_home_fails_once():
    out = c.twin_folders(_value({k: v for k, v in WSL_FORMS.items() if k != "DT_PUB_BACKUP_DIR"}), WINDOWS_FORMS.get)
    assert [(e, p) for e, _, _, _, p in out if p] == [
        ("publication backup", "its folder is not named: ${DT_PUB_BACKUP_DIR} has no value for the WSL account")]

    def no_home(name):
        raise host_tasks.Unresolved("${PGDT_WSL_HOME} has no value here")
    assert [p for *_, p in c.twin_folders(no_home, WINDOWS_FORMS.get)] == ["their folders are not named: ${PGDT_WSL_HOME} has no value here"]


def test_a_twin_is_judged_by_its_files_alone_and_a_missing_folder_is_a_failure_that_names_it(tmp_path):
    now = T(2026, 9, 9, 9, 0)
    home = _twins(tmp_path, now - dt.timedelta(hours=7))
    value = host_tasks.wsl_resolver({"PGDT_WSL_HOME": str(home)}, nt=True)
    problems, lines = c.assess_twins(now, value, lambda n: None)
    assert problems == [] and len([x for x in lines if x.startswith("===")]) == 4
    problems, _ = c.assess_twins(now + dt.timedelta(hours=20), value, lambda n: None)
    assert len(problems) == 4 and all("(WSL): the newest archive" in m and "27 h old" in m for m in problems)
    for f in (tmp_path / "pub_wsl").iterdir():
        f.unlink()
    (tmp_path / "pub_wsl").rmdir()
    problems, _ = c.assess_twins(now, value, lambda n: None)
    assert len(problems) == 1 and problems[0].startswith(
        f"publication backup (WSL): its folder {tmp_path / 'pub_wsl'} (DT_PUB_BACKUP_DIR of the WSL account) does not exist or cannot be read: ")


def test_main_fails_on_a_stale_twin_and_on_a_wsl_home_that_is_not_named(monkeypatch, tmp_path, capsys):
    _main_with(monkeypatch, tmp_path, 7, twins_age_h=30)
    assert c.main(is_windows=True) == 1
    assert "FAIL  Keycloak backup (WSL): the newest archive, lan-20260908T164500Z.7z, is 30 h old" in capsys.readouterr().out
    (tmp_path / "later").mkdir()
    _main_with(monkeypatch, tmp_path / "later", 7, twins_age_h=None)
    assert c.main(is_windows=True) == 1
    assert "FAIL  backups (WSL): their folders are not named: ${PGDT_WSL_HOME} has no value here" in capsys.readouterr().out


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


def test_the_mode_is_chosen_by_the_flag_or_the_host_setting_on_linux_and_windows_is_unchanged(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(c, "main_pgbackrest", lambda container: seen.append(container) or 0)
    assert c.main(is_windows=False, argv=["--pgbackrest", "pgdt-db"]) == 0 and seen == ["pgdt-db"]
    assert c.main(is_windows=False, argv=["--pgbackrest=other"]) == 0 and seen[-1] == "other"
    monkeypatch.setenv("PGDT_PITR_CONTAINER", "from-setting")
    assert c.main(is_windows=False) == 0 and seen[-1] == "from-setting"
    monkeypatch.delenv("PGDT_PITR_CONTAINER")
    assert c.main(is_windows=False) == 2 and len(seen) == 3, "neither: not applicable, as before (verify.py's is_na)"
    capsys.readouterr()
    monkeypatch.setenv("PGDT_PITR_CONTAINER", "from-setting")
    assert c.main(is_windows=True) == 1 and len(seen) == 3, "Windows judges the WSL folders and the sealed copy, never the repository"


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
    assert c.main(is_windows=False, argv=["--restic", "airflow"]) == 0 and seen == ["airflow"]
    assert c.main(is_windows=True, argv=["--restic=airflow"]) == 0 and seen == ["airflow", "airflow"]
    assert c.main(is_windows=False, argv=["--restic"]) == 1 and len(seen) == 2
    assert c.main(is_windows=False, argv=[]) == 2 and len(seen) == 2                              # as before: not applicable on Linux
    capsys.readouterr()
