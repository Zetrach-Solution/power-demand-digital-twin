"""conf/deploy/restic/drill.sh, the small stores' restic restore drill (decision 0071), run with stand-ins for docker and resticprofile on PATH;
and conf/deploy/restic/profiles.yaml, resticprofile's configuration of their backups."""

import ast
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
DRILL = REPO / "conf" / "deploy" / "restic" / "drill.sh"
PROFILES = REPO / "conf" / "deploy" / "restic" / "profiles.yaml"
BASH = shutil.which("bash")
HOST_TASKS = REPO / "conf" / "deploy" / "host_tasks.yaml"


def _apply_pub_admin():
    """The name and default of the named setting db/pub/apply_pub.py ADMIN reads: `ADMIN = os.environ.get(<name>, <default>)`."""
    tree = ast.parse((REPO / "db" / "pub" / "apply_pub.py").read_text(encoding="utf-8"))
    call = next(n.value for n in tree.body if isinstance(n, ast.Assign) and [t.id for t in n.targets if isinstance(t, ast.Name)] == ["ADMIN"])
    assert isinstance(call, ast.Call) and ast.unparse(call.func) == "os.environ.get" and not call.keywords
    name, default = (ast.literal_eval(a) for a in call.args)
    return name, default


ADMIN_SETTING, ADMIN_DEFAULT = _apply_pub_admin()

# docker as the drill calls it: the drill copy's label lives in $STATE/copy, the init file copied into it in $STATE/init.sql, every call is
# logged to $STATE/calls, and pg_restore's exit code comes from the environment. pg_dump --data-only writes a COPY block a table, a line a
# row (one that starts with COPY too), from the counts ("schema.table|rows" lines) in $RESTORED and $RUNNING.
FAKE_DOCKER = r"""#!/bin/bash
echo "docker $*" >> "$STATE/calls"
copies() { printf '%b' "$1" | while IFS='|' read -r t n; do
  [ -n "$t" ] || continue; echo "COPY $t (id, note) FROM stdin;"; for ((i = 0; i < n; i++)); do printf 'COPY %s\tx\n' "$i"; done; echo '\.'
done; }
case "$*" in
  "inspect --format {{ index .Config.Labels \"pgdt.throwaway\" }} "*) [ -f "$STATE/copy" ] || exit 1; cat "$STATE/copy" ;;
  "inspect --format {{.Config.Image}} "*) echo pgdt-postgis-h3:16 ;;
  "create "*) echo true > "$STATE/copy"; echo 0123abcd ;;
  "cp "*) cp "$2" "$STATE/init.sql" ;;
  "start "*) echo "$2" ;;
  "logs "*) printf 'ready to accept connections\nready to accept connections\n' ;;
  "rm -f -v "*) rm -f "$STATE/copy" ;;
  *" pg_dumpall "*) printf 'SET default_transaction_read_only = off;\nCREATE ROLE airflow;\nCREATE ROLE postgres;\nALTER ROLE postgres WITH SUPERUSER;\nCREATE ROLE pub_api_ro;\n' ;;
  "exec "*" createdb "*) ;;
  "exec -i "*" pg_restore "*) head -c 4 > /dev/null; exit "${PG_RESTORE_CODE:-0}" ;;
  "exec -e PGOPTIONS=-c default_transaction_read_only=on "*" pg_dump "*) copies "$RUNNING" ;;
  "exec "*" pg_dump "*) copies "$RESTORED" ;;
  *) echo "unexpected docker $*" >&2; exit 99 ;;
esac
"""
# resticprofile: `snapshots` prints a table line, `dump` writes a stream and exits $DUMP_CODE (141: restic died of SIGPIPE)
FAKE_RESTICPROFILE = r"""#!/bin/bash
echo "resticprofile $*" >> "$STATE/calls"
case "$*" in
  *" snapshots "*) echo "b2b2b2b2  2026-12-15 03:45:07  pgdt-svc  airflow  /airflow.dump" ;;
  *" dump "*) printf 'PGDMP and the rest of the archive'; exit "${DUMP_CODE:-0}" ;;
esac
"""


def _drill(tmp_path, kind="airflow", restored="public.dag|12\npublic.task_instance|900\n", running="public.dag|12\npublic.task_instance|950\n",
           pg_restore=0, dump=0, copy=None, admin=None):
    bin_dir, state, home = tmp_path / "bin", tmp_path / "state", tmp_path / "home"
    local_bin = home / ".local" / "bin"                    # resticprofile is called by its path there, never found on PATH (a unit's PATH lacks it)
    for d in (bin_dir, state, local_bin):
        d.mkdir(parents=True, exist_ok=True)
    for path, text in ((bin_dir / "docker", FAKE_DOCKER), (local_bin / "resticprofile", FAKE_RESTICPROFILE)):
        path.write_text(text, encoding="utf-8", newline="\n")
        path.chmod(0o755)
    if copy is not None:
        (state / "copy").write_text(copy + "\n", encoding="utf-8")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(home), "STATE": str(state), "RESTORED": restored,
           "RUNNING": running, "PG_RESTORE_CODE": str(pg_restore), "DUMP_CODE": str(dump)}
    env.pop(ADMIN_SETTING, None)
    if admin is not None:
        env[ADMIN_SETTING] = admin
    r = subprocess.run([BASH, str(DRILL), kind], capture_output=True, text=True, env=env, timeout=60)
    calls = (state / "calls").read_text(encoding="utf-8").splitlines() if (state / "calls").exists() else []
    return r, calls, (state / "copy").exists()


def _init_sql(tmp_path):
    """The lines of the init file the drill copied into its copy's /docker-entrypoint-initdb.d, as the fake docker kept it."""
    return (tmp_path / "state" / "init.sql").read_text(encoding="utf-8").splitlines()


needs_bash = pytest.mark.skipif(BASH is None or os.name == "nt", reason="the drill is a bash script of the ESI accounts")


@needs_bash
def test_a_clean_drill_restores_the_newest_snapshot_into_its_labelled_copy_counts_both_sides_and_removes_the_copy(tmp_path):
    r, calls, left = _drill(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "note: public.task_instance: 50 more rows in the running database than in the snapshot" in r.stdout
    assert r.stdout.rstrip().endswith("restic restore drill of airflow clean: 912 rows in 2 tables") and not left
    run = next(c for c in calls if c.startswith("docker create "))
    assert run.startswith("docker create --rm --name pgdt_airflow_drill --label pgdt.throwaway=true --network none -e POSTGRES_PASSWORD ")
    assert run.endswith(" pgdt-postgis-h3:16") and "-p " not in run and "--publish" not in run and " -v " not in run
    # the running database's roles, run by the image's entrypoint at the copy's first start, less the copy's own bootstrap role
    cp = next(c for c in calls if c.startswith("docker cp "))
    assert cp.endswith(" pgdt_airflow_drill:/docker-entrypoint-initdb.d/20_roles.sql")
    assert calls.index(cp) < calls.index("docker start pgdt_airflow_drill")
    assert "CREATE ROLE airflow;" not in _init_sql(tmp_path) and {"CREATE ROLE postgres;", "CREATE ROLE pub_api_ro;"} <= set(_init_sql(tmp_path))
    # the first real drill's finding (#1096): the image's init puts PostGIS's schema tiger in POSTGRES_DB, so the snapshot is restored into a
    # database made from template0, and the copy is counted there
    restore = "docker exec -i pgdt_airflow_drill pg_restore -U airflow -d airflow_drill --exit-on-error"
    assert calls.index("docker exec pgdt_airflow_drill createdb -U airflow -T template0 airflow_drill") < calls.index(restore)
    profile = f"--config {DRILL.parent}/profiles.yaml --name airflow"
    assert f"resticprofile --quiet {profile} snapshots --tag airflow --latest 1" in calls
    assert f"resticprofile --quiet {profile} dump latest airflow.dump --tag airflow" in calls
    assert "docker exec pgdt_airflow_drill pg_dump -U airflow -d airflow_drill --data-only" in calls
    assert "docker exec -e PGOPTIONS=-c default_transaction_read_only=on pgdt_airflow_db pg_dump -U airflow -d airflow --data-only" in calls  # reads only
    assert not [c for c in calls if " psql " in c]                       # no psql shell-out (the psql-shell-out hook of .pre-commit-config.yaml)
    assert [c for c in calls if c.startswith("docker rm ")] == ["docker rm -f -v pgdt_airflow_drill"]


@needs_bash
def test_restic_dying_of_sigpipe_after_a_clean_pg_restore_is_not_a_failure(tmp_path):
    """#1094: pg_restore stops reading after the archive's last entry, so restic may die of SIGPIPE on a clean restore; under pipefail that
    pipeline would fail, so pg_restore's exit status and the row counts judge the copy."""
    r, _, left = _drill(tmp_path, dump=141)
    assert r.returncode == 0 and "restic restore drill of airflow clean" in r.stdout and not left, r.stdout + r.stderr


@pytest.mark.parametrize("kw, message", [
    ({"pg_restore": 1}, "FAIL: pg_restore of the newest airflow snapshot failed"),
    ({"pg_restore": 1, "dump": 1}, "FAIL: pg_restore of the newest airflow snapshot failed"),
    ({"restored": "public.dag|13\n", "running": "public.dag|12\n"}, "FAIL: public.dag: 13 rows restored but only 12 in the running database"),
    ({"restored": "public.dag|1\n", "running": "public.dag|1\npublic.log|5\n"}, "FAIL: public.log: not in the restored copy"),
    ({"restored": "", "running": ""}, "FAIL: the restored copy holds no table"),
])
@needs_bash
def test_a_failed_drill_says_why_and_still_removes_its_copy(tmp_path, kw, message):
    r, calls, left = _drill(tmp_path, **kw)
    assert r.returncode != 0 and message in r.stdout and not left, r.stdout + r.stderr
    assert calls[-1] == "docker rm -f -v pgdt_airflow_drill"


@needs_bash
def test_a_container_of_the_drills_name_without_the_label_is_left_alone_and_nothing_runs(tmp_path):
    r, calls, left = _drill(tmp_path, copy="")
    assert r.returncode == 1 and "pgdt_airflow_drill does not carry the label pgdt.throwaway=true" in r.stdout and left
    assert not [c for c in calls if c.startswith(("docker rm", "docker create", "docker start", "resticprofile"))]


@needs_bash
def test_pub_restores_into_the_publication_drill_copy_with_the_running_roles_and_counts_its_backed_up_schemas_only(tmp_path):
    r, calls, _ = _drill(tmp_path, kind="pub", restored="pub.station|3\n", running="pub.station|3\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "docker exec pgdt_pub_prd pg_dumpall -U postgres -l pgdt_pub --roles-only --no-role-passwords" in calls
    assert "docker exec -i pgdt_pub_drill pg_restore -U postgres -d pub_drill --exit-on-error" in calls
    only = "--data-only -n pub -n pub_internal -n metadata -n tenancy -n scenario"
    assert f"docker exec pgdt_pub_drill pg_dump -U postgres -d pub_drill {only}" in calls
    assert f"docker exec -e PGOPTIONS=-c default_transaction_read_only=on pgdt_pub_prd pg_dump -U postgres -d pgdt_pub {only}" in calls
    assert "CREATE ROLE postgres;" not in _init_sql(tmp_path) and "CREATE ROLE airflow;" in _init_sql(tmp_path)


def test_pubs_role_in_the_profile_and_the_drill_is_the_named_setting_apply_pub_admin_reads():
    """The pub dump and its drill take the administrative role from the same setting as db/pub/apply_pub.py ADMIN (decision 0023): the same
    variable, the same default, so whatever role the 7-Zip publication backup and drill run as, the restic ones run as."""
    profile = yaml.safe_load(PROFILES.read_text(encoding="utf-8"))["pub"]["backup"]["stdin-command"]
    assert f' -U {{{{ or .Env.{ADMIN_SETTING} "{ADMIN_DEFAULT}" }}}} ' in profile
    assert f'user="${{{ADMIN_SETTING}:-{ADMIN_DEFAULT}}}"' in DRILL.read_text(encoding="utf-8")


@needs_bash
def test_the_pub_drill_runs_as_the_role_the_setting_names_when_it_is_set(tmp_path):
    r, calls, _ = _drill(tmp_path, kind="pub", restored="pub.station|3\n", running="pub.station|3\n", admin="pgdt_pub_admin")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "docker exec pgdt_pub_prd pg_dumpall -U pgdt_pub_admin -l pgdt_pub --roles-only --no-role-passwords" in calls
    assert "docker exec -i pgdt_pub_drill pg_restore -U pgdt_pub_admin -d pub_drill --exit-on-error" in calls
    assert all(" -U postgres " not in c for c in calls)
    run = next(c for c in calls if c.startswith("docker create "))
    assert " -e POSTGRES_USER=pgdt_pub_admin " in run


def test_the_restic_pub_units_see_the_admin_setting_as_the_7zip_pub_units_do():
    """Neither the restic pub backup nor the drill unit sets the role on its own: each reads it from the account's environment, as the 7-Zip
    publication backup (archive_pub.py, apply_pub.ADMIN) does, and the restic drill runs in the same unit as the 7-Zip one."""
    units = {name: text for task in yaml.safe_load(HOST_TASKS.read_text(encoding="utf-8"))["prd_host_timers"].values()
             if isinstance(task, dict) for name, text in (task.get("units") or {}).items()}
    pub = ("pgdt-prd-pub-backup.service", "pgdt-prd-pub-restic.service", "pgdt-prd-restore-drill.service")
    settings = {n: [line.strip() for line in units[n].splitlines() if ADMIN_SETTING in line] for n in pub}
    assert len({tuple(s) for s in settings.values()}) == 1, settings
    drill = units["pgdt-prd-restore-drill.service"]
    assert "db/pub/restore_drill.py\n" in drill and "conf/deploy/restic/drill.sh pub" in drill


@needs_bash
def test_an_unknown_kind_is_refused_before_docker_is_asked(tmp_path):
    r, calls, _ = _drill(tmp_path, kind="warehouse")
    assert r.returncode == 1 and "FAIL: unknown kind warehouse" in r.stdout and calls == []


def test_the_profiles_back_up_each_kind_from_its_container_into_one_repository_with_the_backups_key_by_reference():
    text = PROFILES.read_text(encoding="utf-8")
    p = yaml.safe_load(text)
    assert p["version"] == "1" and p["global"]["restic-binary"] == "{{ .Env.HOME }}/.local/bin/restic"
    base = p["repository"]
    assert base["repository"] == "local:{{ .Env.HOME }}/pgdt/backups/restic" and base["initialize"] is True
    assert base["password-command"].endswith("db/archive_warehouse.py --print-key")             # the backups' own .env reader, never the key
    assert "password:" not in text and "RESTIC_PASSWORD" not in text and "BACKUP_ENCRYPT_PASSWORD=" not in text
    assert base["check"] == {"read-data-subset": "10%"}
    assert {k: base["retention"][k] for k in ("after-backup", "keep-daily", "keep-monthly", "prune", "tag")} == {
        "after-backup": True, "keep-daily": 7, "keep-monthly": 12, "prune": True, "tag": True}
    live = {"airflow": "pgdt_airflow_db", "keycloak": "pgdt-prd-kcdb", "pub": "pgdt_pub_prd"}
    for kind, container in live.items():
        backup = p[kind]["backup"]
        assert p[kind]["inherit"] == "repository" and backup["stdin-filename"] == f"{kind}.dump" and backup["tag"] == [kind], kind
        assert backup["stdin-command"].startswith(f"docker exec {container} pg_dump -Fc -Z 0 -U "), kind   # uncompressed: restic deduplicates it
    assert backup["stdin-command"].endswith("-d pgdt_pub -n pub -n pub_internal -n metadata -n tenancy -n scenario")


def test_the_password_command_prints_the_backups_key_on_its_standard_output_only(tmp_path):
    """restic runs the profiles' password-command with its standard output on a pipe: `archive_warehouse.py --print-key` prints the key
    there, on one line, and nothing on standard error, and it writes no file. It runs in a folder of its own, also its temp folder:
    tmp_path holds the folder tests/unit/conftest.py's autouse fixture makes for tempfile (tempdir) too."""
    argv = yaml.safe_load(PROFILES.read_text(encoding="utf-8"))["repository"]["password-command"].split()
    assert argv[-2].endswith("/pgdt/repo/db/archive_warehouse.py") and argv[-1] == "--print-key"
    work = tmp_path / "work"
    work.mkdir()
    env_file = work / "backup.env"
    env_file.write_text("BACKUP_ENCRYPT_PASSWORD=correct-horse-battery\n", encoding="utf-8")
    env = {**os.environ, "PGDT_BACKUP_ENV_FILE": str(env_file), "TMPDIR": str(work), "TEMP": str(work), "TMP": str(work)}
    r = subprocess.run([sys.executable, str(REPO / "db" / "archive_warehouse.py"), argv[-1]], capture_output=True, text=True, env=env,
                       cwd=work, timeout=60)
    assert r.returncode == 0 and r.stdout == "correct-horse-battery\n" and r.stderr == "", r.stderr
    assert [p.name for p in work.iterdir()] == ["backup.env"]
