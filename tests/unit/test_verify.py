"""governance/verify.py's exit-2 classification (review of Zetrach-Solution/power-grid-dt-history#111): exit 2 means "not
applicable" only when the script's own last line says N/A.
Every other exit 2 — including Python's own exit 2 for a script it cannot open — is
a real FAIL, on every host.
"""
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import verify as v  # noqa: E402

NA_OUTPUT = ["=== something ===", "  N/A   this check reads the Windows firewall; not applicable on this host"]


def test_the_venv_rebuild_message_gives_claude_md_commands_linux_first():
    claude = (pathlib.Path(__file__).resolve().parents[2] / "CLAUDE.md").read_text(encoding="utf-8")
    assert all(line in claude.splitlines() for line in v.VENV_REBUILD)
    assert all("Scripts" not in line for line in v.VENV_REBUILD) and ".venv/bin/python" in v.VENV_REBUILD[1]
    assert ".venv/Scripts/python.exe" in v.VENV_REBUILD_WINDOWS_NOTE and "`-p` takes `.venv/Scripts/python.exe`" in claude


def test_the_restore_verify_names_is_the_one_claude_md_and_the_clone_move_run():
    root = pathlib.Path(__file__).resolve().parents[2]
    import data_files
    assert v.RESTORE_PRIVATE == data_files.RESTORE_COMMAND
    command = v.RESTORE_PRIVATE.removeprefix("python ")
    assert command == "governance/data_manifest.py --restore-private"
    assert command in (root / "CLAUDE.md").read_text(encoding="utf-8")
    assert '"governance/data_manifest.py", "--restore-private"' in (root / "governance" / "host_tasks.py").read_text(encoding="utf-8")


def test_verify_names_a_missing_pinned_private_file(monkeypatch):
    import data_files
    monkeypatch.setattr(data_files, "private_state", lambda: {"a/p.csv": ("aa", None), "a/q.csv": (None, None), "a/r.csv": ("bb", "bb")})
    assert v.private_absent() == ["a/p.csv"]


def test_a_real_na_is_na_on_every_host():
    # No folder of the Windows host is judged since the Windows exit (#744): check_backup_fresh.py says N/A there as on any host without one.
    assert v.is_na(2, NA_OUTPUT)


def test_pythons_own_exit_2_for_a_missing_script_is_not_na():
    # `python governance/does_not_exist.py` exits 2 with no "N/A" line at all — the
    # exact case the reviewer demonstrated.
    assert not v.is_na(2, ["python: can't open file 'governance/does_not_exist.py'"])


def test_exit_2_with_no_output_is_not_na():
    assert not v.is_na(2, [])


def test_exit_2_whose_last_line_is_not_na_is_not_na():
    assert not v.is_na(2, ["  N/A   an earlier line", "usage: check_exposure.py [-h]"])


def test_a_non_2_exit_is_never_na():
    assert not v.is_na(0, NA_OUTPUT)
    assert not v.is_na(1, NA_OUTPUT)


def test_importing_verify_runs_no_stage_and_its_engine_program_compiles():
    # The stages run in main(), so this import ran none of them; the engine run's program text must still be a module python -c can read.
    assert callable(v.main)
    compile(v.SMOKE, "<verify smoke>", "exec")


def test_the_unit_tests_step_runs_the_whole_suite_with_pytest_and_reports_one_line():
    seen, lines = [], []

    def report(stage, ok, detail=""):
        lines.append((stage, ok, detail))
        return ok
    runner = lambda cmd: (seen.append(cmd), _Done(0, "....\n12 passed in 3.0s\n"))[1]          # noqa: E731
    assert v.unit_tests(report, runner=runner)
    assert seen == [[str(v.PY), "-m", "pytest", "tests", "-q", "-n", "auto", "-p", "no:cacheprovider"]]
    assert lines == [("unit tests", True, "12 passed in 3.0s")]
    assert not v.unit_tests(report, runner=lambda cmd: _Done(1, "FAILED tests/unit/test_x.py::t\n1 failed in 1.0s\n"))
    assert lines[-1] == ("unit tests", False, "1 failed in 1.0s")
    assert not v.unit_tests(report, runner=lambda cmd: _Done(4)) and "exited 4" in lines[-1][2]       # no output is a failure that says how it ended


def test_the_unit_tests_step_runs_with_and_without_no_contracts():
    src = pathlib.Path(v.__file__).read_text(encoding="utf-8")
    stage = src[src.index('head("1c. Unit tests'):src.index('head("1b. Agent role')]
    assert "unit_tests(report)" in stage and "--no-contracts" not in stage                              # outside the contracts' branch: pgdt_verify runs the suite once
    assert "check_contracts" not in stage


def test_stage_2_runs_the_generators_own_check_in_full_with_and_without_no_contracts():
    """The generator's own --check runs as a step in stage 2, where pgdt_verify's verify task runs it (#492), and nowhere in the contracts runner: through run(),
    which sets PGDT_CONTRACTS_FULL=1 (the full recomputation), failing on a non-zero exit or a missing PASS."""
    src = pathlib.Path(v.__file__).read_text(encoding="utf-8")
    stage = src[src.index('head("2. The published figures'):src.index('head("3. The estimation engine')]
    assert '\n    r = run([str(PY), "dt/publish/gen_key_numbers.py", "--check"])\n' in stage     # at the body's own indent: in no branch, so --no-contracts cannot skip it
    assert 'r.returncode == 0 and "PASS" in r.stdout' in stage and "--no-contracts" not in stage
    run = src[src.index("def run(cmd"):src.index("def head(")]
    assert '"PGDT_CONTRACTS_FULL": "1"' in run


def test_the_handover_stage_runs_without_a_database_and_fails_closed_on_it():
    seen = {}
    record = lambda stage, ok, detail="": seen.setdefault(stage, ok)          # noqa: E731
    v.handover(record, record, None)
    assert len(seen) == 10
    assert seen["the handover documents are present"] is True             # every document it names is tracked
    assert seen["the database holds data"] is False                       # no container named: a FAIL, never a skip


# ---- stage 0: the host names the warehouse container (fakes only: no docker, no database) -------------------------
class _Done:
    def __init__(self, code, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def _settings(**values):
    return lambda name: values.get(name)


BOTH = {"PGDT_DB_CONTAINER_NAME": "warehouse_on_host"}


def test_the_setting_resolves_and_the_container_exists_passes():
    assert v.container_name_problems(_settings(**BOTH), {"warehouse_on_host", "other"}) == []


def test_an_unresolved_setting_fails_with_its_name():
    problems = v.container_name_problems(_settings(), {"warehouse_on_host"})
    assert [s for s, _ in problems] == ["PGDT_DB_CONTAINER_NAME"] and "does not resolve" in problems[0][1]
    assert [s for s, _ in v.container_name_problems(_settings(), None)] == list(v.DB_NAME_SETTINGS)       # without docker too
    assert [s for s, _ in v.container_name_problems(_settings(PGDT_DB_CONTAINER_NAME="  "), None)][0] == "PGDT_DB_CONTAINER_NAME"


def test_a_setting_that_names_no_container_fails_with_its_name_and_the_name():
    problems = v.container_name_problems(_settings(**BOTH), {"other", "pgdt-db"})
    assert problems == [("PGDT_DB_CONTAINER_NAME", "names warehouse_on_host, which docker ps -a does not list on this host")]


def test_without_docker_the_names_are_not_looked_for_and_the_note_says_so():
    names, note = v.docker_container_names(runner=None, which=lambda exe: None)
    assert names is None and "not on this host" in note
    assert v.container_name_problems(_settings(**BOTH), names) == []


def test_docker_s_listing_is_every_container_by_name_and_a_failure_is_not_a_listing():
    seen = []

    def runner(cmd, **kw):
        seen.append((cmd, kw))
        return _Done(0, "warehouse_on_host\nother\n\n")
    names, _ = v.docker_container_names(runner=runner, which=lambda exe: "/usr/bin/docker")
    assert names == {"warehouse_on_host", "other"}
    cmd, kw = seen[0]
    assert cmd == ["/usr/bin/docker", "ps", "-a", "--format", "{{.Names}}"] and kw["timeout"] > 0     # stopped containers count: -a
    names, note = v.docker_container_names(runner=lambda cmd, **kw: _Done(1, err="engine down"), which=lambda exe: "docker")
    assert names is None and "exited 1" in note

    def hangs(cmd, **kw):
        raise v.subprocess.TimeoutExpired(cmd, 30)
    assert v.docker_container_names(runner=hangs, which=lambda exe: "docker")[0] is None


def test_the_check_reports_through_stage_0_and_names_the_setting():
    lines = []

    def report(stage, ok, detail=""):
        lines.append((stage, ok, detail))
        return ok
    assert v.check_container_names(report, resolve=_settings(**BOTH), listing=lambda: ({"warehouse_on_host"}, "docker lists it"))
    assert not v.check_container_names(report, resolve=_settings(), listing=lambda: ({"warehouse_on_host"}, "docker lists it"))
    assert lines[0][1] and lines[0][2] == "docker lists it"
    assert not lines[1][1] and lines[1][2].startswith("PGDT_DB_CONTAINER_NAME does not resolve")
    assert all("PGDT_DB_CONTAINER_NAME" in stage for stage, _, _ in lines)


def test_the_check_is_in_stage_0_and_reads_the_host_settings_through_dt_paths():
    src = (pathlib.Path(v.__file__)).read_text(encoding="utf-8")
    start = src.index("container = _dbc.container() if")                                         # stage 0, the environment
    stage0 = src[start:src.index('head("0b. The host')]
    assert "check_container_names(report)" in stage0
    assert "resolve or _retired.host_setting" in src                                                  # dt/paths.py, through retired_names
    assert start < src.index('if "--handover" in sys.argv')                                           # --handover runs stage 0 too


def test_verify_never_reports_an_empty_tail_for_a_contracts_child_without_a_result():
    src = (REPO / "governance" / "verify.py").read_text(encoding="utf-8")
    assert "the contracts child ended with exit code {r.returncode} and no result line" in src and "printed nothing at all" in src
    assert '"PYTHONUNBUFFERED": "1"' in src
