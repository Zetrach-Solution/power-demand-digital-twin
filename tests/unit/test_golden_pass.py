"""The golden reference's record of its last pass (governance/golden.py --check with PGDT_GOLDEN_CACHE; governance/state_cache.py, the state contracts' mechanism):
the check is skipped, saying why, only while the database fingerprint and every input are those of a recorded pass; anything else reads the stored state in full."""
import json
import pathlib
import sys
import time

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import golden  # noqa: E402
import state_cache as sc  # noqa: E402

FP = {"lsn": "A9/20B54A18", "started": "2026-10-31 08:28:15+09", "unlogged": 0, "writes": 7}
SNAP = {"regions": {"tepco": {"rows": 1}}}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """golden.py against a stand-in database: its fingerprint and its stored state are what the test says; the record lives under tmp_path."""
    state = {"fp": dict(FP), "snap": json.loads(json.dumps(SNAP)), "collected": 0}
    ref = tmp_path / "fy2024.json"
    ref.write_text(json.dumps({"_meta": {"inputs_hash_rule": "lf"}, **SNAP}), encoding="utf-8")
    monkeypatch.setattr(golden, "GOLDEN", ref)
    monkeypatch.setattr(sc, "route", lambda env=None: ("dsn 0123456789abcdef", lambda sql: [[state["fp"]["lsn"], state["fp"]["started"], "0", str(state["fp"]["writes"])]]))

    def collect(rule="lf"):
        state["collected"] += 1
        return json.loads(json.dumps(state["snap"]))
    monkeypatch.setattr(golden, "collect", collect)
    monkeypatch.setattr(golden, "without_absent_private", lambda ref, cur: (ref, cur, []))
    monkeypatch.setattr(sys, "addaudithook", lambda hook: None)                      # the hook cannot be removed; Recorder's own tests cover it
    record = tmp_path / "golden_pass.json"
    monkeypatch.setenv(sc.GOLDEN_ENV_PATH, str(record))
    monkeypatch.setattr(sys, "argv", ["golden.py", "--check"])
    state["record"] = record
    return state


def test_a_pass_is_recorded_and_the_next_check_on_the_same_state_is_skipped_saying_why(world, capsys):
    assert golden.main() == 0 and world["collected"] == 1
    rec = json.loads(world["record"].read_text(encoding="utf-8"))
    assert rec["kind"] == sc.GOLDEN_KIND and rec["container"] == "dsn 0123456789abcdef" and rec["fingerprint"] == sc.core(FP)
    assert {"governance/golden.py", "governance/state_cache.py", "requirements_lock.txt"} <= set(rec["files"])
    assert set(golden.ENGINE_INPUTS) <= set(rec["files"])                              # the engine's input files, present or absent
    assert any(f.startswith("dt/engine/") for f in rec["files"]) and any(f.startswith("dt/db/") for f in rec["files"])
    assert "pass recorded for reuse" in capsys.readouterr().out
    assert golden.main() == 0 and world["collected"] == 1                             # not read again
    assert "SKIP: the stored state was not read again: reused the pass of" in capsys.readouterr().out


def test_the_check_prints_its_own_time_last_whichever_way_it_ends(world, capsys):
    """`golden: <n> s` closes the output of a full read, a reused pass and a drift, so the database job's log shows what golden cost beside the contracts."""
    import re
    last = lambda: capsys.readouterr().out.rstrip().splitlines()[-1]                  # noqa: E731
    assert golden.main() == 0 and re.fullmatch(r"golden: \d+ s", last())
    assert golden.main() == 0 and world["collected"] == 1 and re.fullmatch(r"golden: \d+ s", last())     # the recorded pass, reused
    world["snap"]["regions"]["tepco"]["rows"] = 2
    world["fp"]["lsn"] = "A9/20B54A99"
    assert golden.main() == 1 and re.fullmatch(r"golden: \d+ s", last())


def test_a_written_database_reads_the_state_again(world, capsys):
    golden.main()
    world["fp"]["lsn"] = "A9/20B54A99"
    assert golden.main() == 0 and world["collected"] == 2
    assert "read in full: the database has been written since the recorded pass" in capsys.readouterr().out


def test_a_drift_fails_and_removes_the_record(world, capsys):
    golden.main()
    world["fp"]["lsn"] = "A9/20B54A99"
    world["snap"]["regions"]["tepco"]["rows"] = 2
    assert golden.main() == 1 and not world["record"].exists()                          # a stale pass is never left behind
    assert "pass not recorded: the check failed: golden" in capsys.readouterr().out


def test_a_write_during_the_check_is_not_recorded(world, monkeypatch):
    seq = iter([dict(FP), dict(FP, writes=8)])                                          # before and after the run: the database's row counts moved
    monkeypatch.setattr(sc, "route", lambda env=None: ("dsn x", lambda sql: [[(f := next(seq))["lsn"], f["started"], "0", str(f["writes"])]]))
    assert golden.main() == 0 and not world["record"].exists()


def test_a_changed_input_reads_the_state_again(world, monkeypatch, tmp_path, capsys):
    golden.main()
    rec = json.loads(world["record"].read_text(encoding="utf-8"))
    rec["hash"] = "0" * 64                                                               # as if a watched file had changed since
    world["record"].write_text(json.dumps(rec), encoding="utf-8")
    assert golden.main() == 0 and world["collected"] == 2
    assert "a file the state contracts read has changed" in capsys.readouterr().out


def test_without_the_variable_the_check_is_the_ordinary_one(world, monkeypatch):
    monkeypatch.delenv(sc.GOLDEN_ENV_PATH)
    assert golden.main() == 0 and golden.main() == 0 and world["collected"] == 2 and not world["record"].exists()


def test_a_record_of_one_kind_is_never_reused_for_the_other(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"x\n")
    rec = {"v": sc.VERSION, "container": "db", "fingerprint": sc.core(FP), "files": ["a.txt"], "dirs": [], "hash": sc.hash_inputs(tmp_path, ["a.txt"], []),
           "at_epoch": time.time()}
    assert sc.decide(rec, FP, "db", tmp_path)[0] and not sc.decide(rec, FP, "db", tmp_path, kind=sc.GOLDEN_KIND)[0]
    golden_rec = dict(rec, kind=sc.GOLDEN_KIND)
    assert sc.decide(golden_rec, FP, "db", tmp_path, kind=sc.GOLDEN_KIND)[0]
    assert sc.decide(golden_rec, FP, "db", tmp_path)[1] == "the record is of another kind"


def test_the_dsn_routes_own_psql_client_is_allowed_and_another_process_is_not(tmp_path):
    rec = sc.Recorder({sc.GOLDEN_KIND}, tmp_path)
    rec.enter(sc.GOLDEN_KIND)
    rec.hook("subprocess.Popen", ("/usr/bin/psql", ["/usr/bin/psql", "-d", "host=x user=pgdt_ci_ro", "-tA", "-c", "select 1"], None, None))
    assert not rec.uncacheable
    rec.hook("subprocess.Popen", ("/usr/bin/git", ["/usr/bin/git", "status"], None, None))
    assert rec.uncacheable and "git" in rec.uncacheable[0]


def test_the_database_job_keeps_the_record_in_githubs_cache_around_the_check():
    """Restored before the check from this branch's saves or main's, saved only after a check that wrote a new record; neither cache step can fail the job or hold it."""
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))["jobs"]["gates"]["steps"]
    names = [s.get("name", "") for s in steps]
    restore = steps[names.index("the golden reference's last recorded pass")]
    check = next(s for s in steps if s.get("id") == "golden")
    save = steps[names.index("the golden reference's pass, kept for the next run")]
    assert steps.index(restore) < steps.index(check) < steps.index(save) and check["name"] == "contracts and the golden reference"
    assert restore["uses"].startswith("actions/cache/restore@") and save["uses"].startswith("actions/cache/save@")
    assert restore["uses"].split("@")[1] == save["uses"].split("@")[1]
    for s in (restore, save):
        assert s["continue-on-error"] is True and s["timeout-minutes"] <= 2
        assert s["with"]["path"] == "${{ runner.temp }}/golden-pass"
    assert restore["with"]["restore-keys"] == "pgdt-golden-pass-" and save["with"]["key"].startswith("pgdt-golden-pass-${{ github.run_id }}")
    assert check["env"][sc.GOLDEN_ENV_PATH] == "${{ runner.temp }}/golden-pass/golden_pass.json" and check["if"] == "${{ steps.scope.outputs.needed != 'false' }}"
    assert "governance/golden.py --check" in check["run"] and 'echo "recorded=true" >> "$GITHUB_OUTPUT"' in check["run"]
    assert save["if"] == "${{ !cancelled() && steps.golden.outputs.recorded == 'true' }}" and check["id"] == "golden"


def _run_step(tmp_path, golden, contracts, env_extra=None, dbt="exit 0", dsn='echo "pgdt-dev-db 5432 standin_db"', uv="exit 0"):
    """The database job's contracts-and-golden step, run by bash -e as GitHub runs it, in tmp_path, against stand-ins for .venv/bin/python, dbt/.venv/bin/dbt and uv.
    `golden`, `contracts`, `dbt`, `dsn` (the python -c that reads the read-only role's DSN) and `uv` are the stand-ins' shell
    bodies. Every first argument the step hands the python stand-in is listed in runner_temp/calls; dbt's arguments and the connection settings it was given go to
    runner_temp/dbt_calls. None when no usable bash is there."""
    import os
    import subprocess

    from bash_support import usable_bash
    bash = usable_bash()
    if bash is None:
        return None
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))["jobs"]["gates"]["steps"]
    run = next(s for s in steps if s.get("id") == "golden")["run"]

    def stand_in(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    stand_in(tmp_path / ".venv" / "bin" / "python",
             f'echo "$1" >> "$RUNNER_TEMP/calls"\n'
             f'case "$1" in\n  governance/golden.py) {golden} ;;\n  governance/check_contracts.py) {contracts} ;;\n'
             f'  -c) {dsn}; exit $? ;;\nesac\nexit 9\n')
    stand_in(tmp_path / "dbt" / ".venv" / "bin" / "dbt",
             'echo "cwd=${PWD##*/} host=$DBT_HOST port=$DBT_PORT db=$DBT_DBNAME profiles=${DBT_PROFILES_DIR##*/} secret=${DBT_ENV_SECRET_PASSWORD-unset} $*" '
             '>> "$RUNNER_TEMP/dbt_calls"\n'
             'while [ $# -gt 0 ]; do if [ "$1" = --target-path ]; then mkdir -p "$2"; echo "{}" > "$2/run_results.json"; fi; shift; done\n'
             f'{dbt}\n')
    shim = tmp_path / "shim"
    stand_in(shim / "uv", f"{uv}\n")
    temp = tmp_path / "runner_temp"
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("DBT_")}
    env.update({"GITHUB_OUTPUT": (tmp_path / "github_output").as_posix(), "RUNNER_TEMP": temp.as_posix(), "GITHUB_EVENT_NAME": "pull_request",
                "PATH": str(shim) + os.pathsep + os.environ.get("PATH", ""), **(env_extra or {})})
    (tmp_path / "github_output").write_text("", encoding="utf-8")
    return subprocess.run([bash, "--noprofile", "--norc", "-eo", "pipefail", "-c", run], cwd=str(tmp_path), env=env, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120)          # the step prints an em dash: the locale's codec (cp932) would lose the output


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


GOLDEN_CACHE = "pass/golden_pass.json"


@pytest.mark.parametrize("existing, writes, rc, recorded, contracts, dbt", [(None, "new", 0, True, 0, 0), ("old", "old", 0, False, 0, 0), ("old", "new", 0, True, 0, 0),
                                                                             (None, None, 0, False, 0, 0), ("old", None, 1, False, 0, 0), (None, "new", 0, True, 1, 0),
                                                                             (None, "new", 0, True, 0, 1), ("old", None, 1, False, 1, 1)])
def test_the_check_step_says_recorded_only_when_the_check_wrote_a_new_record(tmp_path, existing, writes, rc, recorded, contracts, dbt):
    """A skipped check (the record unchanged) saves nothing again, and the step fails when the contracts, dbt's tests or golden failed, naming each that did. Golden
    runs beside the other two: its pass is recorded whatever they say."""
    record = tmp_path / GOLDEN_CACHE
    record.parent.mkdir()
    if existing:
        record.write_text(existing, encoding="utf-8")
    golden = ((f'printf %s {writes} > "$PGDT_GOLDEN_CACHE"; ' if writes else "") + f"exit {rc}")
    r = _run_step(tmp_path, "sleep 1; " + golden, f"exit {contracts}", {"PGDT_GOLDEN_CACHE": record.as_posix()}, dbt=f"exit {dbt}")
    if r is None:
        pytest.skip("no usable bash")
    assert (r.returncode == 0) == (rc == 0 and contracts == 0 and dbt == 0), r.stderr
    assert ("recorded=true" in (tmp_path / "github_output").read_text(encoding="utf-8")) == recorded
    out = r.stdout
    assert out.index("==== contracts") < out.index(f"==== dbt's tests of the contracts (exit {dbt})") < out.index("==== golden reference")
    assert ("::error::golden reference" in out) == (rc != 0) and ("::error::contracts" in out) == (contracts != 0)
    assert ("::error::dbt's tests of the contracts" in out) == (dbt != 0)


@pytest.mark.parametrize("event", ["pull_request", "push", "workflow_dispatch"])
def test_golden_reads_beside_the_contracts_on_every_run(tmp_path, event):
    """Golden starts in the background before dbt's environment and the contracts, whatever the run: after the contracts it saved nothing (#422: C1 took 868 s with
    golden after them, 829 s beside them, and golden then added its own 128 s). The step asks no other script which order to take."""
    golden = 'if [ -e "$RUNNER_TEMP/contracts.done" ]; then echo after > "$RUNNER_TEMP/order"; else echo beside > "$RUNNER_TEMP/order"; fi; exit 0'
    contracts = 'sleep 2; touch "$RUNNER_TEMP/contracts.done"; exit 0'
    r = _run_step(tmp_path, golden, contracts, {"GITHUB_EVENT_NAME": event, "PGDT_GOLDEN_CACHE": (tmp_path / GOLDEN_CACHE).as_posix()})
    if r is None:
        pytest.skip("no usable bash")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "runner_temp" / "order").read_text(encoding="utf-8").strip() == "beside"
    calls = (tmp_path / "runner_temp" / "calls").read_text(encoding="utf-8").split()
    assert sorted(calls) == ["-c", "governance/check_contracts.py", "governance/golden.py"]


def test_dbts_tests_run_beside_the_contracts_with_the_ci_target_and_the_read_only_roles_connection(tmp_path):
    """dbt's tests start in the background once dbt's environment is built, so the contracts do not wait for them: on the database the contracts read, through the
    ci target, with the host, port and database of the read-only role's DSN file and no password of their own (libpq reads PGPASSFILE)."""
    dbt = 'if [ -e "$RUNNER_TEMP/contracts.done" ]; then echo after > "$RUNNER_TEMP/dbt_order"; else echo beside > "$RUNNER_TEMP/dbt_order"; fi; exit 0'
    contracts = 'sleep 2; touch "$RUNNER_TEMP/contracts.done"; exit 0'
    r = _run_step(tmp_path, "exit 0", contracts, {"PGDT_GOLDEN_CACHE": (tmp_path / GOLDEN_CACHE).as_posix()}, dbt=dbt)
    if r is None:
        pytest.skip("no usable bash")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "runner_temp" / "dbt_order").read_text(encoding="utf-8").strip() == "beside"
    temp = (tmp_path / "runner_temp").as_posix()
    assert _lines(tmp_path / "runner_temp" / "dbt_calls") == [
        "cwd=dbt host=pgdt-dev-db port=5432 db=standin_db profiles=dbt secret=unset deps --quiet",
        "cwd=dbt host=pgdt-dev-db port=5432 db=standin_db profiles=dbt secret=unset "
        f"test --target ci --select path:tests/contracts --no-partial-parse --target-path {temp}/dbt-tests --log-path {temp}/dbt-tests",
        "cwd=dbt host=pgdt-dev-db port=5432 db=standin_db profiles=dbt secret=unset "
        f"test --target ci_read --select tag:label_tests --no-partial-parse --target-path {temp}/dbt-label-tests --log-path {temp}/dbt-label-tests"]
    assert (tmp_path / "runner_temp" / "dbt-tests" / "run_results.json").is_file()       # where the artifact step picks it up


@pytest.mark.parametrize("fails, named, unnamed", [("ci", "dbt's tests of the contracts", "the tests that read labelled data"),
                                                   ("ci_read", "the tests that read labelled data", "dbt's tests of the contracts")])
def test_the_label_tests_run_after_dbts_tests_of_the_contracts_and_each_failure_is_named_alone(tmp_path, fails, named, unnamed):
    """The tests that read labelled data (tag label_tests, the ci_read target; #492) run in dbt's background shell after its tests of the contracts, whatever those
    said, and keep their own exit: one failing fails the step and is named, and never hides or borrows the other's verdict."""
    dbt = f'case "$(tail -n 1 "$RUNNER_TEMP/dbt_calls")" in *"--target {fails} "*) exit 4 ;; esac; exit 0'
    r = _run_step(tmp_path, "exit 0", "exit 0", {"PGDT_GOLDEN_CACHE": (tmp_path / GOLDEN_CACHE).as_posix()}, dbt=dbt)
    if r is None:
        pytest.skip("no usable bash")
    assert r.returncode != 0
    assert f"::error::{named}" in r.stdout and f"::error::{unnamed}" not in r.stdout and "::error::contracts" not in r.stdout
    assert [ln.split()[8] for ln in _lines(tmp_path / "runner_temp" / "dbt_calls")[1:]] == ["ci", "ci_read"]


def test_a_failure_of_the_dsn_reader_fails_the_step_names_dbts_tests_and_runs_no_dbt(tmp_path):
    r = _run_step(tmp_path, "exit 0", "exit 0", {"PGDT_GOLDEN_CACHE": (tmp_path / GOLDEN_CACHE).as_posix()},
                  dsn="echo '[FATAL] the DSN carries a password' >&2; exit 1")
    if r is None:
        pytest.skip("no usable bash")
    assert r.returncode != 0
    assert "::error::dbt's tests of the contracts (or dbt's environment): exit 1" in r.stdout and "::error::contracts" not in r.stdout
    assert not _lines(tmp_path / "runner_temp" / "dbt_calls")
    assert "the DSN carries a password" in r.stdout                                      # dbt's log is printed whole after the contracts


def test_dbts_environment_failing_fails_the_step_and_names_both_that_need_it(tmp_path):
    r = _run_step(tmp_path, "exit 0", "exit 0", {"PGDT_GOLDEN_CACHE": (tmp_path / GOLDEN_CACHE).as_posix()}, uv="exit 3")
    if r is None:
        pytest.skip("no usable bash")
    assert r.returncode != 0
    assert "::error::contracts (or dbt's environment): exit 3" in r.stdout and "::error::dbt's tests of the contracts (or dbt's environment): exit 3" in r.stdout
    assert _lines(tmp_path / "runner_temp" / "calls") == ["governance/golden.py"] and not _lines(tmp_path / "runner_temp" / "dbt_calls")


def test_the_database_job_keeps_dbts_run_results_as_a_short_lived_artifact():
    """run_results.json is dbt's own record of each test, its status and its failing rows: kept seven days, also when the step failed, and never failing the job."""
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))["jobs"]["gates"]["steps"]
    check = next(s for s in steps if s.get("id") == "golden")
    keep = next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@"))
    assert steps.index(check) < steps.index(keep)
    assert keep["if"] == "${{ !cancelled() && steps.scope.outputs.needed != 'false' }}" and keep["continue-on-error"] is True
    assert keep["with"]["path"] == "${{ runner.temp }}/dbt-tests/run_results.json" and keep["with"]["retention-days"] == 7
    assert keep["with"]["if-no-files-found"] == "warn" and "${{ github.run_attempt }}" in keep["with"]["name"]
    assert '--target-path "$RUNNER_TEMP/dbt-tests"' in check["run"]


def test_the_step_runs_dbt_with_the_ci_target_for_the_test_command_alone():
    """The ci target is the read-only role's (dbt/profiles.yml) and dbt/macros/guards.sql refuses any command but `dbt test` there: the step asks for nothing else."""
    run = next(s for s in yaml.safe_load((ROOT / ".github" / "workflows" / "gates.yml").read_text(encoding="utf-8"))["jobs"]["gates"]["steps"]
               if s.get("id") == "golden")["run"]
    dbt_lines = [ln.strip() for ln in run.splitlines() if ".venv/bin/dbt" in ln]
    # `dbt deps` installs dbt_utils (dbt/packages.yml) first: it reads no database and runs no hook, so guards.sql has nothing to refuse
    assert len(dbt_lines) == 3 and dbt_lines[0].startswith(".venv/bin/dbt deps --quiet")
    assert dbt_lines[1].startswith(".venv/bin/dbt test --target ci --select path:tests/contracts --no-partial-parse ")
    assert dbt_lines[2].startswith(".venv/bin/dbt test --target ci_read --select tag:label_tests --no-partial-parse ")   # the same login, pgdt_read as the role
    assert "--store-failures" not in run and "DBT_ENV_SECRET_PASSWORD" not in run and "PGPASSFILE" not in run
    assert "client.read_only_dsn()" in run                                                  # dt/db's one reader of the DSN file, which refuses a password in it
