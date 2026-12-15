"""conf/deploy/restic/drill.sh, the small stores' restic restore drill (decision 0071), run with stand-ins for docker and resticprofile on PATH;
and conf/deploy/restic/profiles.yaml, resticprofile's configuration of their backups."""

import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
DRILL = REPO / "conf" / "deploy" / "restic" / "drill.sh"
PROFILES = REPO / "conf" / "deploy" / "restic" / "profiles.yaml"
BASH = shutil.which("bash")

# docker as the drill calls it: the drill copy's label lives in $STATE/copy, every call is logged to $STATE/calls, and the counts and
# pg_restore's exit code come from the environment.
FAKE_DOCKER = r"""#!/bin/bash
echo "docker $*" >> "$STATE/calls"
case "$*" in
  "inspect --format {{ index .Config.Labels \"pgdt.throwaway\" }} "*) [ -f "$STATE/copy" ] || exit 1; cat "$STATE/copy" ;;
  "inspect --format {{.Config.Image}} "*) echo pgdt-postgis-h3:16 ;;
  "run "*) echo true > "$STATE/copy"; echo 0123abcd ;;
  "logs "*) printf 'ready to accept connections\nready to accept connections\n' ;;
  "rm -f -v "*) rm -f "$STATE/copy" ;;
  *" pg_dumpall "*) echo "CREATE ROLE pub_api_ro;" ;;
  "exec -i "*" psql "*) cat > /dev/null ;;
  "exec -i "*" pg_restore "*) head -c 4 > /dev/null; exit "${PG_RESTORE_CODE:-0}" ;;
  "exec -e PGOPTIONS=-c default_transaction_read_only=on "*" psql "*) printf '%b' "$RUNNING" ;;
  "exec "*" psql "*) printf '%b' "$RESTORED" ;;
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
           pg_restore=0, dump=0, copy=None):
    bin_dir, state = tmp_path / "bin", tmp_path / "state"
    bin_dir.mkdir(exist_ok=True)
    state.mkdir(exist_ok=True)
    for name, text in (("docker", FAKE_DOCKER), ("resticprofile", FAKE_RESTICPROFILE)):
        (bin_dir / name).write_text(text, encoding="utf-8", newline="\n")
        (bin_dir / name).chmod(0o755)
    if copy is not None:
        (state / "copy").write_text(copy + "\n", encoding="utf-8")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "STATE": str(state), "RESTORED": restored, "RUNNING": running,
           "PG_RESTORE_CODE": str(pg_restore), "DUMP_CODE": str(dump)}
    r = subprocess.run([BASH, str(DRILL), kind], capture_output=True, text=True, env=env, timeout=60)
    calls = (state / "calls").read_text(encoding="utf-8").splitlines() if (state / "calls").exists() else []
    return r, calls, (state / "copy").exists()


needs_bash = pytest.mark.skipif(BASH is None or os.name == "nt", reason="the drill is a bash script of the ESI accounts")


@needs_bash
def test_a_clean_drill_restores_the_newest_snapshot_into_its_labelled_copy_counts_both_sides_and_removes_the_copy(tmp_path):
    r, calls, left = _drill(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "note: public.task_instance: 50 more rows in the running database than in the snapshot" in r.stdout
    assert r.stdout.rstrip().endswith("restic restore drill of airflow clean: 912 rows in 2 tables") and not left
    run = next(c for c in calls if c.startswith("docker run "))
    assert "--name pgdt_airflow_drill --label pgdt.throwaway=true --network none -e POSTGRES_PASSWORD " in run and run.endswith(" pgdt-postgis-h3:16")
    assert "-p " not in run and "--publish" not in run
    profile = f"--config {DRILL.parent}/profiles.yaml --name airflow"
    assert f"resticprofile --quiet {profile} snapshots --tag airflow --latest 1" in calls
    assert f"resticprofile --quiet {profile} dump latest airflow.dump --tag airflow" in calls
    assert "docker exec -i pgdt_airflow_drill pg_restore -U airflow -d airflow --exit-on-error" in calls
    assert any(c.startswith("docker exec -e PGOPTIONS=-c default_transaction_read_only=on pgdt_airflow_db psql ") for c in calls)   # the running side reads only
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
    assert not [c for c in calls if c.startswith(("docker rm", "docker run", "resticprofile"))]


@needs_bash
def test_pub_restores_into_the_publication_drill_copy_with_the_running_roles_and_counts_its_four_schemas_only(tmp_path):
    r, calls, _ = _drill(tmp_path, kind="pub", restored="pub.station|3\n", running="pub.station|3\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "docker exec pgdt_pub_prd pg_dumpall -U postgres -l pgdt_pub --roles-only --no-role-passwords" in calls
    assert "docker exec -i pgdt_pub_drill pg_restore -U postgres -d pgdt_pub --exit-on-error" in calls
    sql = DRILL.read_text(encoding="utf-8")
    assert "schemas=\"'pub','pub_internal','metadata','tenancy'\"" in sql and "${schemas:+AND n.nspname IN ($schemas)}" in sql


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
    assert backup["stdin-command"].endswith("-d pgdt_pub -n pub -n pub_internal -n metadata -n tenancy")
