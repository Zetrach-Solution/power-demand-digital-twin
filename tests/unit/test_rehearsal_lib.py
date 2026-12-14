"""db/rehearsal/lib.sh: the rules that make a rehearsal script safe to run, tested with a recording stand-in for docker.

The scripts create, stop and remove containers. The rules (a throwaway is named pgdt_*, carries the label
pgdt.throwaway=true, has no network and no mounts; only a labelled throwaway is stopped or removed; the live
database is only read, with pg_dump or pg_dumpall) are in lib.sh, and these tests prove each one bites by
planting the violation and checking that docker was never asked to do it.
"""
import os
import pathlib
import subprocess

import pytest
from bash_support import usable_bash

REPO = pathlib.Path(__file__).resolve().parents[2]
REHEARSAL = REPO / "db" / "rehearsal"
LIB = (REHEARSAL / "lib.sh").as_posix()
BASH = usable_bash()        # Git Bash on Windows; never the WSL launcher in System32 (tests/unit/bash_support.py)
REH_DIR = "/srv/pgdt_rehearsal"     # the host setting PGDT_REHEARSAL_DIR in these tests; the host's own value is never read (conftest.py)

pytestmark = pytest.mark.skipif(BASH is None, reason="no bash")

FAKE_DOCKER = """#!/bin/bash
echo "$@" >> "$FAKE_LOG"
case "$1" in
  inspect)
    if [ "$2" = "-f" ]; then
      case "$3" in *pgdt.datadir*) echo "${FAKE_DATADIR_LABEL:-}"; exit 0 ;; esac
      for n in $FAKE_LABELED; do [ "$n" = "$4" ] && { echo "${FAKE_LABEL_VALUE:-true}"; exit 0; }; done
      echo ""; exit 0
    fi
    for n in $FAKE_EXISTING; do [ "$n" = "$2" ] && exit 0; done
    exit 1 ;;
  logs) echo "database system is ready; init process complete" ;;
  volume)
    case "$2" in
      inspect)
        if [ "$3" = "-f" ]; then for n in $FAKE_VOL_LABELED; do [ "$n" = "$5" ] && { echo true; exit 0; }; done; echo ""; exit 0; fi
        for n in $FAKE_VOLUMES; do [ "$n" = "$3" ] && exit 0; done; exit 1 ;;
      ls) for n in $FAKE_VOLUMES; do echo "$n"; done; exit 0 ;;
    esac ;;
  ps) for n in $FAKE_CONTAINERS; do echo "$n"; done; exit 0 ;;
  exec) case "$*" in *pg_dump*) [ -n "${FAKE_FAIL_DUMP:-}" ] && exit 1 ;; esac ;;
esac
exit 0
"""


@pytest.fixture
def sh(tmp_path):
    fake = tmp_path / "fake_docker"
    fake.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    fake.chmod(0o755)        # a Linux runner does not run a 0644 file (CI did not); Windows ignores the bit
    log = tmp_path / "calls.log"
    log.write_text("", encoding="utf-8")

    def run(body, existing="", labeled="", label_value="true", env_extra=None):
        log.write_text("", encoding="utf-8")          # each call is judged on its own docker calls
        host = {k: v for k, v in os.environ.items() if k != "PGDT_DB_CONTAINER_NAME"}     # the host's own name of the live database never reaches a test (pgdt-svc sets it)
        env = {**host, "REH_DOCKER": fake.as_posix(), "FAKE_LOG": log.as_posix(),
               "FAKE_EXISTING": existing, "FAKE_LABELED": labeled, "FAKE_LABEL_VALUE": label_value,
               "DT_DB_CONTAINER": "pgdt-db", "PGDT_REHEARSAL_DIR": REH_DIR, **(env_extra or {})}
        p = subprocess.run([BASH, "-c", f". '{LIB}'; {body}"], capture_output=True, text=True, env=env)
        calls = [l for l in log.read_text(encoding="utf-8").splitlines() if not l.startswith("inspect")]
        return p.returncode, p.stderr, calls

    return run


def test_the_live_database_is_never_removed(sh):
    for name in ("pgdt-db", "other_db"):
        rc, err, calls = sh(f"reh_rm {name}", existing=name, labeled=name)     # even if someone labelled it
        assert rc == 2 and calls == [], (name, err)


def test_a_name_that_is_not_pgdt_prefixed_is_refused(sh):
    for name in ("postgres", "pgdt", "pgdt_Upper", "pgdt_a-b", "other_pgdt_x"):
        rc, _, calls = sh(f"reh_rm '{name}'", existing=name, labeled=name)
        assert rc == 2 and calls == [], name


def test_an_unlabelled_container_of_a_throwaway_name_is_left_alone(sh):
    rc, err, calls = sh("reh_rm pgdt_x", existing="pgdt_x")
    assert rc == 2 and calls == [] and "without the label" in err
    rc, _, calls = sh("reh_stop pgdt_x 5", existing="pgdt_x")
    assert rc == 2 and calls == []


def test_a_labelled_throwaway_is_removed_and_an_absent_one_is_fine(sh):
    rc, _, calls = sh("reh_rm pgdt_x", existing="pgdt_x", labeled="pgdt_x")
    assert rc == 0 and calls == ["rm -fv pgdt_x"]
    rc, _, calls = sh("reh_rm pgdt_x")
    assert rc == 0 and calls == []


def test_a_data_dir_under_the_rehearsal_folder_is_a_bind_mount_of_that_one_folder_created_by_reh_start(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    root.mkdir()
    rc, _, calls = sh("reh_start pgdt_big some/image:1", env_extra={"REH_DATA_DIR": "/srv/pgdt_rehearsal/pgdt_big", "REH_DATA_HOST_ROOT": root.as_posix()})
    assert rc == 0 and len(calls) == 1
    run = calls[0].split()
    assert run.count("--mount") == 1
    assert run[run.index("--mount") + 1] == "type=bind,source=/srv/pgdt_rehearsal/pgdt_big,target=/var/lib/postgresql/data"
    assert "PGDATA=/var/lib/postgresql/data/pgdata" in run
    assert run[run.index("--network") + 1] == "none" and run[run.index("--label") + 1] == "pgdt.throwaway=true"
    assert "pgdt.datadir=/srv/pgdt_rehearsal/pgdt_big" in run                      # the container records the folder it was given
    for banned in ("-v", "--volume", "-p", "--publish", "--volumes-from", "--privileged"):
        assert banned not in run, banned
    assert (root / "pgdt_big").is_dir()                                          # created by reh_start


def test_any_other_data_dir_is_refused_with_no_docker_call_and_no_folder(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    root.mkdir()
    for bad in ("C:/pgdt_rehearsal/x", "/home/someone/x", "/srv/other/x", "/srv/pgdt_rehearsal/", "/srv/pgdt_rehearsal/a/b", "/srv/pgdt_rehearsal/..", "/srv/pgdt_rehearsal/X",
                "/d/pgdt_rehearsal/x", "/srv/pgdt_rehearsal/x y", "/srv/pgdt_rehearsal/x;rm"):
        rc, err, calls = sh("reh_start pgdt_big some/image:1", env_extra={"REH_DATA_DIR": bad, "REH_DATA_HOST_ROOT": root.as_posix()})
        assert rc == 2 and "REH_DATA_DIR" in err and calls == [], bad
    assert list(root.iterdir()) == []


def test_an_existing_non_empty_data_dir_is_refused_and_an_empty_one_is_accepted(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "full").mkdir(parents=True)
    (root / "full" / "PG_VERSION").write_text("16", encoding="utf-8")
    (root / "empty").mkdir()
    env = {"REH_DATA_HOST_ROOT": root.as_posix()}
    rc, err, calls = sh("reh_start pgdt_big some/image:1", env_extra={**env, "REH_DATA_DIR": "/srv/pgdt_rehearsal/full"})
    assert rc == 2 and "not empty" in err and calls == [] and (root / "full" / "PG_VERSION").exists()
    rc, _, calls = sh("reh_start pgdt_big some/image:1", env_extra={**env, "REH_DATA_DIR": "/srv/pgdt_rehearsal/empty"})
    assert rc == 0 and len(calls) == 1


def test_reh_dispose_removes_the_labelled_container_by_name_then_that_exact_folder_only(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "pgdt_big" / "pgdata").mkdir(parents=True)
    (root / "keep").mkdir()
    rc, _, calls = sh("reh_dispose pgdt_big /srv/pgdt_rehearsal/pgdt_big", existing="pgdt_big", labeled="pgdt_big",
                      env_extra={"REH_DATA_HOST_ROOT": root.as_posix(), "FAKE_DATADIR_LABEL": "/srv/pgdt_rehearsal/pgdt_big"})
    # the stand-in docker still reports the container as existing afterwards, so the folder must NOT be removed
    assert rc == 2 and (root / "pgdt_big").exists() and [c for c in calls if c.startswith("rm")] == ["rm -fv pgdt_big"]
    rc, _, calls = sh("reh_dispose pgdt_gone /srv/pgdt_rehearsal/pgdt_gone", existing="", labeled="", env_extra={"REH_DATA_HOST_ROOT": root.as_posix()})
    assert rc == 0 and not (root / "pgdt_gone").exists() and (root / "keep").exists()


def test_reh_dispose_refuses_a_container_that_is_not_a_labelled_throwaway_and_a_bad_folder(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "x").mkdir(parents=True)
    env = {"REH_DATA_HOST_ROOT": root.as_posix()}
    rc, err, _ = sh("reh_dispose pgdt_big /srv/pgdt_rehearsal/x", existing="pgdt_big", labeled="", env_extra=env)
    assert rc == 2 and (root / "x").exists()
    rc, err, _ = sh("reh_dispose pgdt_big /etc", existing="", labeled="", env_extra=env)
    assert rc == 2 and "REH_DATA_DIR" in err


def test_a_started_throwaway_is_labelled_networkless_and_mounts_only_its_own_labelled_data_volume(sh):
    rc, _, calls = sh("reh_start pgdt_new some/image:1")
    assert rc == 0 and len(calls) == 1
    run = calls[0].split()
    assert run[:2] == ["run", "-d"] and "--label" in run and run[run.index("--label") + 1] == "pgdt.throwaway=true"
    assert run[run.index("--network") + 1] == "none"
    for banned in ("-v", "--volume", "-p", "--publish", "--volumes-from", "--privileged"):
        assert banned not in run, banned
    # the one mount is the data directory as a labelled volume, never a host path: it is what lets `rm -v` and the label find it
    assert run.count("--mount") == 1
    assert run[run.index("--mount") + 1] == "type=volume,target=/var/lib/postgresql/data,volume-label=pgdt.throwaway=true"
    assert not any("bind" in a or "source=" in a or "src=" in a for a in run)


def test_starting_over_an_unlabelled_container_stops_instead_of_removing_it(sh):
    rc, _, calls = sh("reh_start pgdt_new some/image:1", existing="pgdt_new")
    assert rc == 2 and calls == []


def test_starting_over_a_labelled_throwaway_replaces_it(sh):
    rc, _, calls = sh("reh_start pgdt_new some/image:1", existing="pgdt_new", labeled="pgdt_new")
    assert rc == 0 and calls[0] == "rm -fv pgdt_new" and calls[1].startswith("run -d")


def test_a_live_name_is_not_a_throwaway_to_start(sh):
    for name in ("pgdt-db", "other_db", "random"):
        rc, _, calls = sh(f"reh_start {name} some/image:1")
        assert rc == 2 and calls == [], name


def test_volumes_are_taken_only_from_a_labelled_throwaway(sh):
    rc, _, calls = sh("reh_start pgdt_b img pgdt_a", existing="pgdt_a")
    assert rc == 2 and calls == []
    rc, _, calls = sh("reh_start pgdt_b img pgdt-db", existing="pgdt-db", labeled="pgdt-db")
    assert rc == 2 and calls == []
    rc, _, calls = sh("reh_start pgdt_b img pgdt_a", existing="pgdt_a", labeled="pgdt_a")
    assert rc == 0 and "--volumes-from pgdt_a" in calls[-1]
    assert "--mount" not in calls[-1]          # it already has the first one's data volume; a second mount at the same path would be refused


def test_the_live_database_is_only_read_with_the_dump_programs(sh):
    rc, _, calls = sh("reh_from_live psql -c 'delete from x'")
    assert rc == 2 and calls == []
    rc, _, calls = sh("reh_from_live pg_dump -d lab_database -s")
    assert rc == 0 and calls == ["exec pgdt-db pg_dump -U pgdt_platform -N dbt_dev -N dbt_prod -T lab_data.run_registration* -d lab_database -s"]
    rc, _, calls = sh("reh_from_live pg_dumpall --roles-only")
    assert rc == 0 and calls == ["exec pgdt-db pg_dumpall -U pgdt_platform --no-role-passwords --roles-only"]


def test_reh_psql_and_cp_refuse_a_live_target(sh):
    rc, _, calls = sh("reh_psql pgdt-db -c 'select 1'")
    assert rc == 2 and calls == []
    rc, _, calls = sh("reh_cp /tmp/f pgdt-db:/tmp/f")
    assert rc == 2 and calls == []


def test_the_scripts_reach_docker_only_through_the_library():
    # A script that spells docker run, rm, stop or kill itself would bypass every rule above.
    scripts = sorted(p for p in REHEARSAL.glob("*.sh") if p.name != "lib.sh")
    assert len(scripts) >= 4
    for p in scripts:
        text = p.read_text(encoding="utf-8")
        for line in text.splitlines():
            code = line.split("#", 1)[0]
            for verb in ("run", "rm", "stop", "kill", "restart", "volume", "compose", "exec", "cp"):
                assert f"docker {verb}" not in code and f'$REH_DOCKER" {verb}' not in code, (p.name, line)
        assert ". \"$HERE/lib.sh\"" in text, p.name


def test_every_script_parses():
    for p in sorted(REHEARSAL.glob("*.sh")):
        assert subprocess.run([BASH, "-n", p.as_posix()], capture_output=True).returncode == 0, p.name


def test_a_removal_takes_the_anonymous_data_volume_with_it(sh):
    # Without -v every rehearsal orphans the postgis image's data volume (about 55 GB after a restore), and
    # once the database guard is installed nothing may prune it.
    _, _, calls = sh("reh_rm pgdt_x", existing="pgdt_x", labeled="pgdt_x")
    assert calls == ["rm -fv pgdt_x"]
    _, _, calls = sh("reh_start pgdt_x img", existing="pgdt_x", labeled="pgdt_x")
    assert calls[0] == "rm -fv pgdt_x"


def test_only_the_exact_label_value_true_counts(sh):
    # "any non-empty value" would let a container labelled pgdt.throwaway=false (or yes, or 0) be removed.
    for value in ("false", "yes", "0", "True", "true "):
        rc, _, calls = sh("reh_rm pgdt_x", existing="pgdt_x", labeled="pgdt_x", label_value=value)
        assert rc == 2 and calls == [], value
        rc, _, calls = sh("reh_stop pgdt_x 5", existing="pgdt_x", labeled="pgdt_x", label_value=value)
        assert rc == 2 and calls == [], value


def test_the_live_source_is_the_host_env_file_s_name_whatever_the_environment_says(sh):
    # DT_DB_CONTAINER, REH_LIVE or a variable PGDT_DB_CONTAINER_NAME could name another container by name, by container ID or by an ID
    # prefix (a first version refused only the name). The source is the name the host env file gives, pgdt-db without one, and nothing
    # in the environment overrides it.
    for var in ("DT_DB_CONTAINER", "REH_LIVE", "PGDT_DB_CONTAINER_NAME"):
        for value in ("other_db", "other_db_copy", "9e9e1a2b3c4d", "9e9e", "x_OTHER", ""):
            rc, _, calls = sh("reh_from_live pg_dump -s", env_extra={var: value})
            assert rc == 0 and calls == ["exec pgdt-db pg_dump -U pgdt_platform -N dbt_dev -N dbt_prod -T lab_data.run_registration* -s"], (var, value, calls)


def test_the_live_source_takes_the_host_s_name_and_refuses_one_that_could_be_an_id(sh, tmp_path):
    host_env = tmp_path / "host.env"

    def host(text):
        host_env.write_text(text, encoding="utf-8")
        return {"PGDT_HOST_ENV": host_env.as_posix()}

    rc, _, calls = sh("reh_from_live pg_dump -s", env_extra=host("PGDT_DB_CONTAINER_NAME=wh_host_db   # this host's\n"))
    assert rc == 0 and calls == ["exec wh_host_db pg_dump -U pgdt_platform -N dbt_dev -N dbt_prod -T lab_data.run_registration* -s"], calls
    rc, _, calls = sh("reh_from_live pg_dump -s", env_extra={**host("PGDT_DB_CONTAINER_NAME=wh_host_db\n"), "PGDT_DB_CONTAINER_NAME": "other_db"})
    assert rc == 0 and calls == ["exec wh_host_db pg_dump -U pgdt_platform -N dbt_dev -N dbt_prod -T lab_data.run_registration* -s"], calls      # the environment does not move it
    for bad in ("9e9e1a2b3c4d", "9e9e", "-x"):
        rc, err, calls = sh("reh_from_live pg_dump -s", env_extra=host(f"PGDT_DB_CONTAINER_NAME={bad}\n"))
        assert rc == 2 and calls == [] and "PGDT_DB_CONTAINER_NAME" in err, (bad, err)
    env = host("PGDT_DB_CONTAINER_NAME=pgdt_live_db\n")                              # a host's name is never a throwaway, grammar or not
    rc, _, calls = sh("reh_rm pgdt_live_db", existing="pgdt_live_db", labeled="pgdt_live_db", env_extra=env)
    assert rc == 2 and calls == []


def test_reh_rm_refuses_the_live_name_of_the_environment_and_of_the_host_file_when_they_disagree(sh, tmp_path):
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_DB_CONTAINER_NAME=pgdt_file_db\n", encoding="utf-8")
    env = {"PGDT_HOST_ENV": host_env.as_posix(), "PGDT_DB_CONTAINER_NAME": "pgdt_env_db"}
    for name in ("pgdt_file_db", "pgdt_env_db", "pgdt-db"):
        rc, err, calls = sh(f"reh_rm {name}", existing=name, labeled=name, env_extra=env)
        assert rc == 2 and calls == [], (name, err)
    rc, _, calls = sh("reh_rm pgdt_x", existing="pgdt_x", labeled="pgdt_x", env_extra=env)
    assert rc == 0 and calls == ["rm -fv pgdt_x"], calls


def test_reh_exec_refuses_a_live_target_and_runs_in_a_throwaway(sh):
    rc, _, calls = sh("reh_exec pgdt-db pg_restore x")
    assert rc == 2 and calls == []
    rc, _, calls = sh("reh_exec pgdt_x pg_restore x")
    assert rc == 0 and calls == ["exec pgdt_x pg_restore x"]


def test_the_restore_script_removes_its_dump_unless_asked_to_keep_it(sh, tmp_path):
    script = (REHEARSAL / "restore_rehearsal.sh").as_posix()
    for keep, expect_kept in (("0", False), ("1", True)):
        logs = tmp_path / f"logs{keep}"
        logs.mkdir()
        rc, err, calls = sh(f"bash '{script}' pgdt_rest", env_extra={"REH_LOG_DIR": logs.as_posix(), "REH_KEEP_DUMP": keep})
        assert rc == 0, err
        assert any(c.startswith("run -d --label pgdt.throwaway=true --name pgdt_rest") for c in calls)
        assert (logs / "restore_rehearsal.dump").exists() is expect_kept


def test_the_live_database_is_never_read_as_the_superuser(sh):
    for prog in ("pg_dump -s", "pg_dumpall --roles-only"):
        rc, _, calls = sh("reh_from_live " + prog)
        assert rc == 0 and calls and all("-U postgres" not in c and "-U pgdt_platform" in c for c in calls), calls


def test_a_refused_live_dump_stops_the_script_instead_of_loading_nothing(sh):
    body = 'reh_from_live pg_dump -s | reh_psql pgdt_x -q >/dev/null 2>&1; reh_dump_ok "the schema dump" "${PIPESTATUS[0]}"; echo CARRIED_ON'
    rc, err, _ = sh(body, env_extra={"FAKE_FAIL_DUMP": "1"})
    assert rc == 2 and "the schema dump failed with exit 1" in err and "NOT loaded" in err
    rc, err, calls = sh(body)                            # a dump that works carries on
    assert rc == 0 and calls


def test_every_script_that_feeds_a_throwaway_from_the_live_database_checks_each_dump():
    for script in ("grid_rehearsal.sh", "window_copy.sh", "restore_rehearsal.sh"):
        text = (REHEARSAL / script).read_text(encoding="utf-8")
        assert text.count("reh_from_live") == text.count("reh_dump_ok"), script


def test_the_dbt_schemas_are_left_out_of_every_pg_dump(sh):
    rc, _, calls = sh("reh_from_live pg_dump -d lab_database -a -t canonical.substation_pv")
    assert rc == 0 and " -N dbt_dev -N dbt_prod " in calls[-1]
    rc, _, calls = sh("reh_from_live pg_dumpall --roles-only")
    assert rc == 0 and "-N" not in calls[-1]


# ---- compose projects and volumes of a throwaway (Zetrach-Solution/power-grid-dt-history#208) ------------------------------------------------------------------------
def test_reh_compose_runs_only_in_a_throwaway_project_with_an_explicit_plain_file(sh, tmp_path):
    (tmp_path / "a.yml").write_text(GOOD_FILE, encoding="utf-8", newline="\n")      # the file is read first, so it must exist and be a valid one
    cd = f"cd '{tmp_path.as_posix()}' && "
    rc, _, calls = sh(cd + "reh_compose pgdt_p a.yml up -d")
    assert rc == 0 and calls == ["compose --project-name pgdt_p --project-directory . -f a.yml up -d"]
    for bad in ("pgdt-db", "lab_database", "x", "pgdt_Upper", "other_db"):
        rc, err, calls = sh(cd + f"reh_compose {bad} a.yml up -d")
        assert rc == 2 and calls == [] and "refused" in err, bad
    for bad in ("../a.yml", "a b.yml", "/etc/a.yml", "a.txt", "-f"):
        rc, err, calls = sh(cd + f"reh_compose pgdt_p '{bad}' up -d")
        assert rc == 2 and calls == [], bad


def test_reh_volume_create_labels_it_and_refuses_a_live_name_or_an_existing_volume(sh):
    rc, _, calls = sh("reh_volume_create pgdt_v")
    assert rc == 0 and calls == ["volume inspect pgdt_v", "volume create --label pgdt.throwaway=true pgdt_v"]
    rc, _, calls = sh("reh_volume_create pgdt-db-data")
    assert rc == 2 and calls == []
    rc, err, calls = sh("reh_volume_create pgdt_v", env_extra={"FAKE_VOLUMES": "pgdt_v"})
    assert rc == 2 and "already exists" in err and all("create" not in c for c in calls)


def test_reh_volume_rm_removes_only_a_labelled_throwaway_volume(sh):
    rc, _, calls = sh("reh_volume_rm pgdt_v")                                  # absent: fine, nothing removed
    assert rc == 0 and all("volume rm" not in c for c in calls)
    rc, err, calls = sh("reh_volume_rm pgdt_v", env_extra={"FAKE_VOLUMES": "pgdt_v"})        # present, no label
    assert rc == 2 and "without the label" in err and all("volume rm" not in c for c in calls)
    rc, _, calls = sh("reh_volume_rm pgdt_v", env_extra={"FAKE_VOLUMES": "pgdt_v", "FAKE_VOL_LABELED": "pgdt_v"})
    assert rc == 0 and calls[-1] == "volume rm pgdt_v"
    for live in ("pgdt-db-data", "pgdt-db"):
        rc, _, calls = sh(f"reh_volume_rm {live}", env_extra={"FAKE_VOLUMES": live, "FAKE_VOL_LABELED": live})
        assert rc == 2 and calls == [], live


def test_reh_leftovers_counts_volumes_and_containers_with_the_prefix_and_refuses_a_live_prefix(sh):
    env = {"FAKE_VOLUMES": "pgdt_x_a pgdt_x_b pgdt-db-data other", "FAKE_CONTAINERS": "pgdt_x_c pgdt-db"}
    rc, _, _ = sh('[ "$(reh_leftovers pgdt_x)" = 3 ] || exit 9', env_extra=env)             # two volumes and one container
    assert rc == 0
    rc, _, _ = sh('[ "$(reh_leftovers pgdt_nothing)" = 0 ] || exit 9', env_extra=env)
    assert rc == 0
    for bad in ("pgdt-db", "pgdt-db-data", "x", "PGDT_x"):
        rc, err, _ = sh(f"reh_leftovers {bad}", env_extra=env)
        assert rc == 2 and "not a throwaway prefix" in err, bad


def test_reh_volume_read_names_the_volume_guard_and_runs_without_a_network(sh):
    rc, _, calls = sh("reh_volume_read pgdt_v img marker")
    assert rc == 0 and calls == ["run --rm --network none --entrypoint cat -v pgdt_v:/proof img /proof/marker"]
    rc, _, calls = sh("reh_volume_read pgdt-db-data img marker")
    assert rc == 2 and calls == []


# ---- reh_compose reads the compose file before docker sees it (the Reviewer's must-fix on Zetrach-Solution/power-grid-dt-history#208) ---------------------------------
GOOD_FILE = """name: pgdt_p
services:
  t:
    image: python:3.12-slim
    entrypoint: ["sleep", "600"]
    network_mode: none
    labels: ["pgdt.throwaway=true"]
    volumes: ["pgdt_p_ext:/proof"]
volumes:
  pgdt_p_ext:
    external: true
    name: pgdt_p_ext
"""
CONTROL_FILE = """name: pgdt_p
services:
  t:
    image: python:3.12-slim
    volumes: ["pgdt_p_data:/proof"]
volumes:
  pgdt_p_data:
    name: pgdt_p_data
    labels: ["pgdt.throwaway=true"]
"""
BAD_FILES = {
    "the live volume declared": GOOD_FILE.replace("pgdt_p_ext:\n    external", "pgdt-db-data:\n    external").replace("name: pgdt_p_ext", "name: pgdt-db-data"),
    "the live volume named in an otherwise valid file": GOOD_FILE.replace("name: pgdt_p_ext", "name: pgdt-db-data"),
    "an unlabelled non-throwaway name": GOOD_FILE.replace("name: pgdt_p_ext", "name: some_volume"),
    "an external volume outside pgdt_": GOOD_FILE.replace("pgdt_p_ext", "database_vol"),
    "a throwaway-looking volume that is not this project's": GOOD_FILE.replace("pgdt_p_ext", "pgdt_other_ext"),
    "a second service naming a live container": GOOD_FILE.replace("volumes:\n  pgdt_p_ext:", "  u:\n    container_name: pgdt-db\n    image: python:3.12-slim\nvolumes:\n  pgdt_p_ext:"),
    "an include of another compose file": "include:\n  - /c/srv/lab_database/docker-compose.yml\n" + GOOD_FILE,
    "a bind mount": GOOD_FILE.replace('"pgdt_p_ext:/proof"', '"/c/srv:/proof"'),
    "another project's name": GOOD_FILE.replace("name: pgdt_p\n", "name: pgdt_someone_else\n", 1),
    "a host network": GOOD_FILE.replace("network_mode: none", "network_mode: host"),
    "an env_file": GOOD_FILE.replace("    network_mode: none", "    env_file: /c/secrets/.env\n    network_mode: none"),
    # YAML forms a line reader does not expect: each must fail on its own
    "a second services: key": GOOD_FILE + "services:\n  u:\n    image: x\n",
    "a second top-level volumes: key": GOOD_FILE + "volumes:\n  pgdt_p_more:\n    external: true\n",
    "the project named twice": GOOD_FILE + "name: pgdt_p\n",
    "a YAML anchor": GOOD_FILE.replace("    image: python:3.12-slim", "    image: &img python:3.12-slim"),
    "a YAML alias": GOOD_FILE.replace("    network_mode: none", "    network_mode: *img"),
    "a multi-document file": GOOD_FILE + "---\nname: pgdt-db\nservices: {}\n",
    "a document start marker": "---\n" + GOOD_FILE,
    "a flow-style mapping": GOOD_FILE.replace("volumes:\n  pgdt_p_ext:\n    external: true\n    name: pgdt_p_ext\n", "volumes: {pgdt_p_ext: {external: true, name: pgdt_p_ext}}\n"),
    "a flow-style sequence of volumes": GOOD_FILE.replace('["pgdt_p_ext:/proof"]', '["pgdt_p_ext:/proof", "pgdt-db-data:/x"]'),
    "a line with trailing whitespace": GOOD_FILE.replace("network_mode: none", "network_mode: none "),
    "a tab-indented line": GOOD_FILE.replace("    network_mode: none", "\tnetwork_mode: none"),
    "a block scalar": GOOD_FILE.replace("    image: python:3.12-slim", "    image: |\n      pgdt-db"),
    "a key given twice in a service": GOOD_FILE.replace("    network_mode: none", "    network_mode: none\n    network_mode: host"),
}


def test_a_valid_throwaway_compose_file_passes_and_reaches_docker(sh, tmp_path):
    for name, text in (("a.yml", GOOD_FILE), ("c.yml", CONTROL_FILE)):
        (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
        rc, err, calls = sh(f"cd '{tmp_path.as_posix()}' && reh_compose pgdt_p {name} up -d")
        assert rc == 0 and calls == [f"compose --project-name pgdt_p --project-directory . -f {name} up -d"], (name, err)


def test_a_compose_file_that_names_anything_outside_the_throwaway_is_refused_with_no_docker_call(sh, tmp_path):
    for what, text in BAD_FILES.items():
        assert text != GOOD_FILE, what                                     # every bad file really differs from the good one
        (tmp_path / "bad.yml").write_text(text, encoding="utf-8", newline="\n")
        rc, err, calls = sh(f"cd '{tmp_path.as_posix()}' && reh_compose pgdt_p bad.yml down -v")
        assert rc == 2 and calls == [] and "refused" in err, (what, rc, calls, err)


def test_a_missing_compose_file_is_refused_with_no_docker_call(sh, tmp_path):
    rc, err, calls = sh(f"cd '{tmp_path.as_posix()}' && reh_compose pgdt_p nothere.yml up -d")
    assert rc == 2 and calls == [] and "not found" in err


def test_the_host_root_seam_is_honoured_only_for_a_folder_named_pgdt_rehearsal(sh, tmp_path):
    victim = tmp_path / "elsewhere" / "pgdt_x"
    victim.mkdir(parents=True)
    (victim / "keep.txt").write_text("x", encoding="utf-8")
    for root in (tmp_path / "elsewhere", tmp_path, tmp_path / "pgdt_rehearsal_x", tmp_path / "x" / "pgdt_rehearsal_"):
        env = {"REH_DATA_HOST_ROOT": root.as_posix(), "REH_DATA_DIR": "/srv/pgdt_rehearsal/pgdt_x"}
        for body in ("reh_datadir_host /srv/pgdt_rehearsal/pgdt_x", "reh_datadir_rm /srv/pgdt_rehearsal/pgdt_x", "reh_start pgdt_x some/image:1",
                     "reh_dispose pgdt_x /srv/pgdt_rehearsal/pgdt_x"):
            rc, err, calls = sh(body, env_extra=env)
            assert rc == 2 and "REH_DATA_HOST_ROOT" in err and not [c for c in calls if c.startswith("run")], (root, body)
    assert (victim / "keep.txt").exists()


def test_reh_dispose_requires_the_container_name_to_equal_the_folder_name(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "pgdt_other").mkdir(parents=True)
    rc, err, calls = sh("reh_dispose pgdt_big /srv/pgdt_rehearsal/pgdt_other", existing="pgdt_big", labeled="pgdt_big", env_extra={"REH_DATA_HOST_ROOT": root.as_posix()})
    assert rc == 2 and "does not match" in err and calls == [] and (root / "pgdt_other").exists()


def test_a_symlink_at_the_folder_is_refused_for_start_and_for_removal(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    root.mkdir()
    target = tmp_path / "real"
    target.mkdir()
    try:
        (root / "pgdt_link").symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    env = {"REH_DATA_HOST_ROOT": root.as_posix(), "REH_DATA_DIR": "/srv/pgdt_rehearsal/pgdt_link"}
    rc, err, calls = sh("reh_start pgdt_link some/image:1", env_extra=env)
    assert rc == 2 and "symlink" in err and calls == []
    rc, err, _ = sh("reh_datadir_rm /srv/pgdt_rehearsal/pgdt_link", env_extra=env)
    assert rc == 2 and "symlink" in err and target.exists()


def test_dispose_removes_only_the_folder_the_container_recorded_in_its_label(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "pgdt_big").mkdir(parents=True)
    env = {"REH_DATA_HOST_ROOT": root.as_posix()}
    for recorded in ("", "/srv/pgdt_rehearsal/pgdt_other", "C:/somewhere/pgdt_big"):
        rc, err, calls = sh("reh_dispose pgdt_big /srv/pgdt_rehearsal/pgdt_big", existing="pgdt_big", labeled="pgdt_big",
                            env_extra={**env, "FAKE_DATADIR_LABEL": recorded})
        assert rc == 2 and "recorded" in err and not [c for c in calls if c.startswith("rm")] and (root / "pgdt_big").exists(), recorded


def test_the_host_root_seam_is_refused_with_the_real_docker(tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    (root / "pgdt_big").mkdir(parents=True)
    env = {**os.environ, "REH_DOCKER": "docker", "REH_DATA_HOST_ROOT": root.as_posix(), "PGDT_REHEARSAL_DIR": REH_DIR}
    p = subprocess.run([BASH, "-c", f". '{LIB}'; reh_datadir_rm /srv/pgdt_rehearsal/pgdt_big"], capture_output=True, text=True, env=env)
    assert p.returncode == 2 and "test seam" in p.stderr and (root / "pgdt_big").exists()


def test_a_data_dir_needs_the_rehearsal_folder_setting_and_a_folder_named_pgdt_rehearsal(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    root.mkdir()
    for setting in ("", "relative/pgdt_rehearsal", "/srv/pgdt_rehearsal/", "/srv/other", "/srv/pgdt_rehearsal_x", "/srv/../pgdt_rehearsal",
                    "/srv/a b/pgdt_rehearsal", "/srv/.hidden/pgdt_rehearsal", "/"):
        rc, err, calls = sh("reh_start pgdt_big some/image:1", env_extra={"PGDT_REHEARSAL_DIR": setting, "REH_DATA_DIR": f"{setting}/pgdt_big",
                                                                          "REH_DATA_HOST_ROOT": root.as_posix()})
        assert rc == 2 and "PGDT_REHEARSAL_DIR" in err and calls == [], setting
    assert list(root.iterdir()) == []


def test_the_rehearsal_folder_may_carry_a_drive_letter_and_comes_from_the_host_env_file_when_the_environment_has_none(sh, tmp_path):
    root = tmp_path / "pgdt_rehearsal"
    root.mkdir()
    drive = "E" + ":/data/pgdt_rehearsal"
    rc, _, calls = sh("reh_start pgdt_big some/image:1", env_extra={"PGDT_REHEARSAL_DIR": drive, "REH_DATA_DIR": f"{drive}/pgdt_big", "REH_DATA_HOST_ROOT": root.as_posix()})
    assert rc == 0 and f"type=bind,source={drive}/pgdt_big,target=/var/lib/postgresql/data" in calls[0]
    host_env = tmp_path / "host.env"
    host_env.write_text("\ufeffPGDT_REHEARSAL_DIR=/opt/pgdt_rehearsal   # the rehearsal folder\r\n", encoding="utf-8", newline="")
    rc, _, calls = sh("reh_start pgdt_two some/image:1", env_extra={"PGDT_REHEARSAL_DIR": "", "PGDT_HOST_ENV": host_env.as_posix(),
                                                                    "REH_DATA_DIR": "/opt/pgdt_rehearsal/pgdt_two", "REH_DATA_HOST_ROOT": root.as_posix()})
    assert rc == 0 and "type=bind,source=/opt/pgdt_rehearsal/pgdt_two,target=/var/lib/postgresql/data" in calls[0]
