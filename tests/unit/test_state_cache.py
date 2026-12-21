"""The pass record (governance/state_cache.py) that the golden reference reuses: a pass is reused only while the database and every input are unchanged, and every doubt runs the check."""
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import state_cache as sc  # noqa: E402

FP = {"lsn": "A9/20B54A18", "started": "2026-10-31 08:28:15+09", "unlogged": 0, "writes": 7}
STATE = {"C1", "C2"}


def _record(tmp_path, files=("a.txt",), fp=FP, container="db"):
    for f in files:
        (tmp_path / f).write_bytes(b"x" + bytes([10]))                  # LF on every platform: write_text would write CRLF on Windows and hide the line-ending test
    return {"v": sc.VERSION, "container": container, "fingerprint": sc.core(fp), "files": list(files), "dirs": [], "hash": sc.hash_inputs(tmp_path, list(files), []), "passed": ["C1", "C2"],
            "at": "2026-11-05T01:00:00+0900", "at_epoch": time.time()}


def test_an_unchanged_database_and_unchanged_inputs_reuse_the_pass(tmp_path):
    rec = _record(tmp_path)
    assert sc.decide(rec, FP, "db", tmp_path)[0] is True


def test_every_change_or_doubt_runs_the_contracts(tmp_path):
    rec = _record(tmp_path)
    assert not sc.decide(None, FP, "db", tmp_path)[0]
    assert not sc.decide(dict(rec, v=0), FP, "db", tmp_path)[0]
    assert not sc.decide(rec, None, "db", tmp_path)[0]                                           # the fingerprint could not be read
    assert not sc.decide(rec, dict(FP, lsn="A9/20B54A19"), "db", tmp_path)[0]                    # the database was written
    assert sc.decide(rec, dict(FP, writes=999), "db", tmp_path)[0]                               # the write count is only the guard around a run, not part of the key
    assert not sc.decide(rec, dict(FP, started="2026-11-05 01:00:00+09"), "db", tmp_path)[0]     # the server restarted
    assert not sc.decide(rec, FP, "other_db", tmp_path)[0]
    assert not sc.decide(dict(rec, files=[], hash="x"), FP, "db", tmp_path)[0]
    empty = dict(rec, files=[], dirs=[], hash=sc.hash_inputs(tmp_path, [], []))                # the hash agrees, so only the "no input files" guard can refuse
    assert sc.decide(empty, FP, "db", tmp_path)[1] == "the record lists no input files"
    unreadable = dict(rec, fingerprint=None)                                                    # a record and a lookup that are both None must not match
    assert sc.decide(unreadable, None, "db", tmp_path)[1].startswith("the database fingerprint could not be read")
    (tmp_path / "a.txt").write_text("changed" + chr(10), encoding="utf-8")
    assert not sc.decide(rec, FP, "db", tmp_path)[0]                                             # an input changed
    assert sc.decide(rec, FP, "db", tmp_path)[1] == "a file the state contracts read has changed"


def test_line_endings_alone_are_not_a_change(tmp_path):
    rec = _record(tmp_path)
    (tmp_path / "a.txt").write_bytes(b"x" + bytes([13, 10]))
    assert sc.decide(rec, FP, "db", tmp_path)[0]


def test_a_new_or_removed_file_in_a_listed_directory_is_a_change(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "one.txt").write_text("1", encoding="utf-8")
    h1 = sc.hash_inputs(tmp_path, [], ["d"])
    (tmp_path / "d" / "two.txt").write_text("2", encoding="utf-8")
    assert sc.hash_inputs(tmp_path, [], ["d"]) != h1


def test_the_fingerprint_is_none_unless_the_database_says_it_is_fully_logged():
    ok = lambda sql: [["A9/1", "2026-10-31 08:28:15+09", "0", "12"]]            # noqa: E731
    assert sc.fingerprint(ok) == {"lsn": "A9/1", "started": "2026-10-31 08:28:15+09", "unlogged": 0, "writes": 12}
    assert sc.fingerprint(lambda sql: [["A9/1", "2026-10-31 08:28:15+09", "3", "12"]]) is None      # unlogged tables write no WAL: nothing may be cached
    assert sc.fingerprint(lambda sql: [[]]) is None

    def boom(sql):
        raise RuntimeError("down")
    assert sc.fingerprint(boom) is None


def _run_sections(tmp_path, body):
    """Run a tiny runner whose sections C1 (state), C2 (state) and C3 (not state) execute `body` for each, under the recorder; returns the recorder."""
    src = chr(10).join(['_REC.enter("C1")', body.get("C1", "pass"), '_REC.enter("C2")', body.get("C2", "pass"), '_REC.enter("C3")', body.get("C3", "pass"), '_REC.enter("end")', ""])
    rec = sc.Recorder(STATE, tmp_path)
    sys.addaudithook(rec.hook)
    try:
        exec(compile(src, "runner.py", "exec"), {"_REC": rec, "pathlib": pathlib, "subprocess": subprocess, "os": __import__("os")})
    finally:
        rec.cur = None                                                # the hook stays installed for the process; a recorder with no current section watches nothing
    return rec


def test_the_recorder_attributes_reads_to_the_state_section_that_made_them(tmp_path):
    (tmp_path / "state_in.txt").write_text("s", encoding="utf-8")
    (tmp_path / "other_in.txt").write_text("o", encoding="utf-8")
    rec = _run_sections(tmp_path, {"C1": f"open(r'{tmp_path / 'state_in.txt'}').read()", "C3": f"open(r'{tmp_path / 'other_in.txt'}').read()"})
    assert rec.files == {"state_in.txt"}                                # the file only the non-state section read is not an input
    assert rec.seen == {"C1", "C2"} and not rec.uncacheable


def test_a_write_a_foreign_process_or_a_listing_by_a_state_section_is_handled_safely(tmp_path):
    w = _run_sections(tmp_path, {"C2": f"open(r'{tmp_path / 'out.txt'}', 'w').write('x')"})
    assert w.uncacheable and "for writing" in w.uncacheable[0]
    p = _run_sections(tmp_path, {"C1": "subprocess.run([r'" + sys.executable + "', '-c', 'pass'])"})
    assert p.uncacheable and "started a process" in p.uncacheable[0]
    d = _run_sections(tmp_path, {"C1": f"__import__('os').listdir(r'{tmp_path}')"})
    assert not d.uncacheable and d.dirs == {"."}
    n = _run_sections(tmp_path, {"C3": f"open(r'{tmp_path / 'out2.txt'}', 'w').write('x')"})
    assert not n.uncacheable                                            # a non-state section may write


def test_a_docker_exec_psql_call_is_the_one_process_allowed(tmp_path):
    rec = sc.Recorder(STATE, tmp_path)
    rec.enter("C1")
    rec.hook("subprocess.Popen", ("docker", ["docker", "exec", "-i", "db", "psql", "-c", "select 1"], None, None))
    assert not rec.uncacheable
    rec.hook("subprocess.Popen", ("git", ["git", "status"], None, None))
    assert rec.uncacheable


def test_finish_writes_a_record_only_for_a_clean_pass_and_removes_the_old_one_otherwise(tmp_path):
    out = tmp_path / "cache.json"
    (tmp_path / "x.txt").write_text("x", encoding="utf-8")
    rec = sc.Recorder(STATE, tmp_path)
    rec.seen, rec.files = set(STATE), {"x.txt"}
    ok, _ = rec.finish(out, FP, "db", set(), fp_after=dict(FP, lsn="A9/20B54A99"), extra_files=["x.txt"], inputs=())
    assert ok and json.loads(out.read_text(encoding="utf-8"))["passed"] == ["C1", "C2"]
    assert not sc.decide(sc.load(out), FP, "db", tmp_path)[0]                                      # the record holds the fingerprint AFTER the run: the run's own WAL is in it
    assert sc.decide(sc.load(out), dict(FP, lsn="A9/20B54A99"), "db", tmp_path)[0]
    ok, why = rec.finish(out, FP, "db", {"C2"}, fp_after=FP, inputs=())
    assert not ok and "C2" in why and not out.exists()                  # a failure removes the stale pass
    rec.finish(out, FP, "db", set(), fp_after=FP, extra_files=["x.txt"], inputs=())
    rec.seen = {"C1"}
    ok, why = rec.finish(out, FP, "db", set(), fp_after=FP, inputs=())
    assert not ok and "not every state contract ran" in why and not out.exists()
    rec.seen, rec.uncacheable = set(STATE), ["C1 started a process: git"]
    assert not rec.finish(out, FP, "db", set(), fp_after=FP, inputs=())[0]
    rec.uncacheable = []
    assert not rec.finish(out, None, "db", set(), fp_after=FP, inputs=())[0]       # no fingerprint before the run
    assert not rec.finish(out, FP, "db", set(), fp_after=None, inputs=())[0]       # none after it
    ok, why = rec.finish(out, FP, "db", set(), fp_after=dict(FP, writes=FP["writes"] + 1), inputs=())
    assert not ok and "written during the run" in why and not out.exists()   # the database's own row counts moved while the contracts ran


def test_the_windows_shape_of_the_process_event_is_read_too(tmp_path):
    rec = sc.Recorder(STATE, tmp_path)
    rec.enter("C1")
    rec.hook("subprocess.Popen", (None, "docker exec -e PGOPTIONS=-c -i db psql -U u -d lab_database -c select", None, None))      # the joined command line
    assert not rec.uncacheable
    rec.hook("subprocess.Popen", (None, "git status", None, None))
    assert rec.uncacheable and "git status" in rec.uncacheable[0]


def test_a_real_docker_exec_psql_call_is_recognised_as_it_is_made(tmp_path):
    """subprocess raises its audit event before the system looks for the program, so the event is the real one on a host without a
    docker CLI too: the call is judged as it is made, and the FileNotFoundError that follows there is not what is under test. The
    second, real call shows the hook saw both: a process that is not docker exec psql is refused."""
    rec = sc.Recorder({"C1"}, tmp_path)
    rec.enter("C1")
    sys.addaudithook(rec.hook)
    try:
        try:
            subprocess.run(["docker", "exec", "-i", "no_such_container_for_the_test", "psql", "--version"], capture_output=True)
        except FileNotFoundError:
            pass
        assert not rec.uncacheable
        subprocess.run([sys.executable, "-c", ""], capture_output=True)
    finally:
        rec.cur = None
    assert len(rec.uncacheable) == 1 and "started a process" in rec.uncacheable[0]


def test_a_pass_older_than_a_day_is_not_reused(tmp_path):
    rec = _record(tmp_path)
    assert sc.decide(rec, FP, "db", tmp_path, now=rec["at_epoch"] + sc.MAX_AGE_S - 5)[0]
    assert not sc.decide(rec, FP, "db", tmp_path, now=rec["at_epoch"] + sc.MAX_AGE_S + 5)[0]
    assert not sc.decide(rec, FP, "db", tmp_path, now=rec["at_epoch"] - 60)[0]                       # dated in the future
    assert not sc.decide({k: v for k, v in rec.items() if k != "at_epoch"}, FP, "db", tmp_path)[0]    # no date at all


def test_a_socket_connect_or_bind_in_a_state_section_makes_the_run_uncacheable():
    for event in ("socket.connect", "socket.bind"):
        rec = sc.Recorder(STATE, ROOT)
        rec.cur = "C1"
        rec.hook(event, ())
        assert rec.uncacheable == [f"C1 used {event}"]
    quiet = sc.Recorder(STATE, ROOT)
    quiet.cur = "C3"                                                    # not a state section: nothing is recorded
    quiet.hook("socket.connect", ())
    assert not quiet.uncacheable


def test_a_module_imported_before_the_hook_is_not_recorded_so_state_sections_import_their_helpers_inside_them(monkeypatch, tmp_path):
    # The recorder sees files opened during a watched section. A helper imported before the run is not opened again, so a change to it
    # is invisible to the record unless it is in the `inputs` given to finish(). This pins that limit.
    (tmp_path / "preloaded_helper.py").write_text("def f():" + chr(10) + "    return 1" + chr(10), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "preloaded_helper", raising=False)
    __import__("preloaded_helper")                                      # imported before any recorder exists
    rec = _run_sections(tmp_path, {"C1": "import preloaded_helper; preloaded_helper.f()"})
    monkeypatch.delitem(sys.modules, "preloaded_helper", raising=False)
    assert "preloaded_helper.py" not in rec.files and not rec.uncacheable


def test_no_contract_runner_or_verify_code_names_the_state_contract_cache():
    """The state-contract cache served the merge gate, which is gone (decision 0068): no runner or verify.py code may bring it back (#492)."""
    for name in ("check_contracts.py", "verify.py", "contract_scope.py"):
        src = (ROOT / "governance" / name).read_text(encoding="utf-8")
        for gone in ("PGDT_CONTRACTS_STATE_CACHE", "PGDT_CONTRACTS_STATE_REUSE", "_SC_REC", "state_cache.invalidate", "def instrument"):
            assert gone not in src, (name, gone)
