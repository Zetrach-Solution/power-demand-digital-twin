"""The state-contract cache (governance/state_cache.py): a pass is reused only while the database and every input are unchanged, and every doubt runs the contracts."""
import json
import pathlib
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import contract_scope as cs  # noqa: E402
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
    src = chr(10).join(["# C1 first", body.get("C1", "pass"), "# C2 second", body.get("C2", "pass"), "# C3 third", body.get("C3", "pass"), "# end of contracts", ""])
    rec = sc.Recorder(STATE, tmp_path)
    sys.addaudithook(rec.hook)
    try:
        exec(compile(cs.instrument(src, "_REC.enter"), "runner.py", "exec"), {"_REC": rec, "pathlib": pathlib, "subprocess": subprocess, "os": __import__("os")})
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
    ok, _ = rec.finish(out, FP, "db", set(), fp_after=dict(FP, lsn="A9/20B54A99"), extra_files=["x.txt"])
    assert ok and json.loads(out.read_text(encoding="utf-8"))["passed"] == ["C1", "C2"]
    assert not sc.decide(sc.load(out), FP, "db", tmp_path)[0]                                      # the record holds the fingerprint AFTER the run: the run's own WAL is in it
    assert sc.decide(sc.load(out), dict(FP, lsn="A9/20B54A99"), "db", tmp_path)[0]
    ok, why = rec.finish(out, FP, "db", {"C2"}, fp_after=FP)
    assert not ok and "C2" in why and not out.exists()                  # a failure removes the stale pass
    rec.finish(out, FP, "db", set(), fp_after=FP, extra_files=["x.txt"])
    rec.seen = {"C1"}
    ok, why = rec.finish(out, FP, "db", set(), fp_after=FP)
    assert not ok and "not every state contract ran" in why and not out.exists()
    rec.seen, rec.uncacheable = set(STATE), ["C1 started a process: git"]
    assert not rec.finish(out, FP, "db", set(), fp_after=FP)[0]
    rec.uncacheable = []
    assert not rec.finish(out, None, "db", set(), fp_after=FP)[0]       # no fingerprint before the run
    assert not rec.finish(out, FP, "db", set(), fp_after=None)[0]       # none after it
    ok, why = rec.finish(out, FP, "db", set(), fp_after=dict(FP, writes=FP["writes"] + 1))
    assert not ok and "written during the run" in why and not out.exists()   # the database's own row counts moved while the contracts ran


def test_failed_state_ids_reads_the_contract_id_from_the_check_name():
    fails = [("C33 flows", "x"), ("C1a part", "y"), ("C15 other", "z"), ("C20 layer", "w")]
    assert sc.failed_state_ids(fails, frozenset({"C1", "C33", "C34"})) == {"C33", "C1"}


def test_the_runner_wires_the_cache_in_and_the_inputs_include_the_runner_itself():
    src = (ROOT / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert "PGDT_CONTRACTS_STATE_CACHE" in src and "_SC_REC.finish" in src
    assert "governance/check_contracts.py" in sc.EXTRA_INPUTS and "governance/state_cache.py" in sc.EXTRA_INPUTS and "requirements_lock.txt" in sc.EXTRA_INPUTS
    out = cs.instrument(chr(10).join(["x = 1", "# C1 first", "y = 2", "# end of contracts", "z = 3", ""]), "_REC.enter")
    assert out.split(chr(10))[1].startswith('_REC.enter("C1")  # C1 first') and out.count(chr(10)) == 5
    assert out.split(chr(10))[3] == '_REC.enter("end")  # end of contracts'           # the closing code is in no section: a state section's recorder stops watching there


def test_a_full_run_that_does_not_use_the_cache_removes_it_before_anything_else():
    src = (ROOT / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    i = src.index("_sc0.invalidate(_sc0.cache_path())")
    assert i < src.index("# Contracts lock, two slots") and i < src.index("if _ev.get(" + chr(34) + "PGDT_CONTRACTS_STATE_CACHE" + chr(34) + ") and _ev.get")
    cond = src[src.rindex("if not _ev.get(", 0, i):i]
    assert "not _STATE_OFF" in cond and "--changed-from" in cond and "_FAST_TIER" in cond      # not a pull-request cut, not the fast tier, not the inner exec


def test_verify_never_reads_the_cache():
    verify = (ROOT / "governance" / "verify.py").read_text(encoding="utf-8")
    assert "env.pop(state_cache.ENV_REUSE" in verify and "env.pop(state_cache.ENV_PATH" in verify and "ENV_PATH] =" not in verify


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


def test_a_verify_run_invalidates_the_cache_first_and_never_writes_it(tmp_path):
    out = tmp_path / "cache.json"
    out.write_text("{}", encoding="utf-8")
    assert sc.invalidate(out) and not out.exists() and not sc.invalidate(out) and not sc.invalidate(None)
    verify = (ROOT / "governance" / "verify.py").read_text(encoding="utf-8")
    first_stage = verify.index("results = []")
    assert verify.index("state_cache.invalidate(") < first_stage                                      # before any stage can fail
    assert '"--no-contracts" not in sys.argv' in verify[verify.index("state_cache.invalidate(") - 200:verify.index("state_cache.invalidate(")]     # the gate's own call keeps it


# ---- the mutants the Validator found alive at 37af3d25: the launcher's decision, the runner's own inputs in the record, and who may use the cache ----
def test_the_record_a_run_writes_lists_the_runner_and_what_it_imports_and_a_change_to_any_of_them_is_refused(tmp_path):
    for f in ("governance/check_contracts.py", "governance/contract_scope.py", "governance/state_cache.py", "requirements_lock.txt", "dt/db/client.py", "a.txt"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x" + chr(10), encoding="utf-8")
    out = tmp_path / "cache.json"
    rec = sc.Recorder(STATE, tmp_path)
    rec.seen, rec.files = set(STATE), {"a.txt"}                      # the state sections opened only a.txt
    assert rec.finish(out, FP, "db", set(), fp_after=FP)[0]
    files = json.loads(out.read_text(encoding="utf-8"))["files"]
    for must in ("governance/check_contracts.py", "governance/contract_scope.py", "governance/state_cache.py", "requirements_lock.txt", "dt/db/client.py", "a.txt"):
        assert must in files, must
    assert sc.decide(sc.load(out), FP, "db", tmp_path)[0]
    for f in ("governance/check_contracts.py", "governance/contract_scope.py", "requirements_lock.txt", "dt/db/client.py"):
        (tmp_path / f).write_text("changed" + chr(10), encoding="utf-8")
        ok, why = sc.decide(sc.load(out), FP, "db", tmp_path)
        assert not ok and "has changed" in why, f
        (tmp_path / f).write_text("x" + chr(10), encoding="utf-8")


REUSED_C1 = 'check("C14 (database state, reused'         # what a cut section of the runner says; the launcher's own text also holds the words, so look for the check line
# The runner has no state contract since #1230 (C1, C33 and C34 are dbt tests), so the launcher is run with C14 planted as one.


def _launcher(monkeypatch, tmp_path, record, reuse=True, fp_writes=5):
    """Run the cache launcher block of check_contracts.py with fakes for the database, `compile` and `exec`: returns (the source it chose to run, the globals it ran it with)."""
    monkeypatch.setattr(cs, "STATE_CONTRACTS", frozenset({"C14"}))
    src = (ROOT / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    start = src.index('if _ev.get("PGDT_CONTRACTS_STATE_CACHE") and _ev.get("PGDT_CONTRACTS_FULL") == "1"')
    block = src[start:src.index("# Contracts lock, two slots")]
    cache = tmp_path / "cache.json"
    if record is not None:
        cache.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(sc, "docker_query", lambda container, user: (lambda sql: [[FP["lsn"], FP["started"], "0", str(fp_writes)]]))
    ran = []
    env = {"PGDT_CONTRACTS_STATE_CACHE": str(cache), "PGDT_CONTRACTS_FULL": "1", "DT_DB_CONTAINER": "db"}
    if reuse:
        env[sc.ENV_REUSE] = "1"
    ns = {"_ev": env, "_pl": pathlib, "sys": sys, "_cs0": cs, "_STATE_OFF": False, "__file__": str(ROOT / "governance" / "check_contracts.py"), "__name__": "__main__",
          "_dbc": type("D", (), {"user": staticmethod(lambda: "u")}), "compile": lambda source, fname, mode: source,
          "exec": lambda code, g: ran.append((code, g))}
    with pytest.raises(SystemExit):
        exec(block, ns)
    assert len(ran) == 1
    return ran[0]


def _good_record():
    files = ["governance/state_cache.py"]
    return {"v": sc.VERSION, "container": "db", "fingerprint": sc.core(FP), "files": files, "dirs": [], "hash": sc.hash_inputs(ROOT, files, []), "passed": sorted(STATE),
            "at": "2026-11-05T01:00:00+0900", "at_epoch": time.time()}


def test_the_launcher_cuts_the_state_contracts_on_a_good_record_and_runs_them_in_full_on_any_stale_one(monkeypatch, tmp_path):
    code, g = _launcher(monkeypatch, tmp_path, _good_record())
    assert REUSED_C1 in code and g["_FAST_TIER"] == sorted(cs.STATE_CONTRACTS) and "_SC_REC" not in g
    stale_hash = dict(_good_record(), hash="0" * 64)
    code, g = _launcher(monkeypatch, tmp_path, stale_hash)
    assert REUSED_C1 not in code and "_SC_REC" in g and g["_FAST_TIER"] == []
    stale_fp = dict(_good_record(), fingerprint=dict(sc.core(FP), lsn="A9/FFFFFFFF"))
    code, g = _launcher(monkeypatch, tmp_path, stale_fp)
    assert "_SC_REC" in g and REUSED_C1 not in code
    code, g = _launcher(monkeypatch, tmp_path, None)
    assert "_SC_REC" in g


def test_a_run_without_the_reuse_variable_never_reuses_even_with_a_good_record(monkeypatch, tmp_path):
    """verify.py and the lock-free trial set the cache path or nothing, and never PGDT_CONTRACTS_STATE_REUSE; the launcher must read that variable, not the record alone."""
    code, g = _launcher(monkeypatch, tmp_path, _good_record())
    assert g["_FAST_TIER"] == sorted(cs.STATE_CONTRACTS)          # control: with the variable the same record is a hit
    code, g = _launcher(monkeypatch, tmp_path, _good_record(), reuse=False)
    assert "_SC_REC" in g and REUSED_C1 not in code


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
    # The recorder sees files opened during a state section. A helper imported at the top of the runner is not opened again, so a change to it
    # is invisible to the cache unless it is in EXTRA_INPUTS. This pins that limit; it is why the state sections import inside themselves.
    (tmp_path / "preloaded_helper.py").write_text("def f():" + chr(10) + "    return 1" + chr(10), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "preloaded_helper", raising=False)
    __import__("preloaded_helper")                                      # imported before any recorder exists
    rec = _run_sections(tmp_path, {"C1": "import preloaded_helper; preloaded_helper.f()"})
    monkeypatch.delitem(sys.modules, "preloaded_helper", raising=False)
    assert "preloaded_helper.py" not in rec.files and not rec.uncacheable
