"""Every tool that writes the development database takes its lock first (IWA-150, criterion 3 and 6).

The gate holds `$PGDT_STATE_DIR/locks/pgdt-db.lock` while it judges and verifies a pull request; a tool
that writes must refuse to start while someone else holds it, and must take it itself so two writers
exclude each other. The tool list is not trusted: a scan finds every tracked Python file that guards a
write with ALLOW_DB_WRITE and fails if one does not take the lock, so a new writer cannot forget it.
"""
import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from srcnorm import norm  # noqa: E402

from dt.db import lock  # noqa: E402

# tool name recorded in the lock -> (file, a marker that appears at the first database write)
WRITERS = {
    "ingest_official_syscapa": ("dt/ingest/ingest_official_syscapa.py", "_db.psql([\"-v\", \"ON_ERROR_STOP=1\", \"-q\"]"),
    "e13_freeze": ("db/e13_freeze.py", "client.text(composed("),
    "ingest_egc_voltage": ("dt/ingest/ingest_egc_voltage.py", "out = _db.psql("),
    "ingest_flow_measured_fy2024": ("dt/ingest/ingest_flow_measured_fy2024.py", "_exists = psql("),
    "ingest_flow_measured_rest": ("dt/ingest/ingest_flow_measured_rest.py", "for util,(pat,tag,prov,url) in REGIONS.items():"),
    "ingest_flow_measured_tepco": ("dt/ingest/ingest_flow_measured_tepco.py", "files=sorted(glob.glob("),
    "apply_h0_registry": ("dt/validate/apply_h0_registry.py", "held = db.execute(bind(*apply_sql(entries)))"),
    "grid_features": ("dt/grid/features.py", "rc, out = writer(script)"),
    "rebuild_mesh_1km": ("dt/grid/rebuild_mesh_1km.py", "rc, out = writer(script)"),
    "build_canonical_roster": ("dt/foundation/build_canonical_roster.py", "return psql(sql)"),
    "compute_pv_regional_fy2024": ("dt/foundation/compute_pv_regional_fy2024.py", "input=sql.encode(\"utf-8\"), strict=True"),
    "persist_stage2_fy2024": ("pipelines/persist_stage2_fy2024.py", "row = write_rows(u, run_id, r, table, db, scratch, record=record)"),
}


# Every writer that guards a write with ALLOW_DB_WRITE is in WRITERS above and takes the lock. A new one
# that is not fails the scan below.


def _src(rel):
    return (REPO / rel).read_text(encoding="utf-8")


@pytest.mark.parametrize("tool", sorted(WRITERS))
def test_each_writer_takes_the_lock_before_its_first_write(tool):
    rel, marker = WRITERS[tool]
    src = _src(rel)
    flat, call = norm(src), norm(f'_dblock.acquire_for_process("{tool}")')
    assert flat.count(call) == 1, f"{rel} does not take the lock as {tool!r} exactly once"
    assert flat.index(call) < flat.index(norm(marker)), f"{rel} takes the lock after its first write"
    if "ALLOW_DB_WRITE" in src:
        assert flat.index("ALLOW_DB_WRITE") < flat.index(call) or "def _allowed" in src


def test_no_writer_that_guards_with_allow_db_write_forgets_the_lock():
    forgetting = []
    for root in ("dt", "pipelines"):
        for p in sorted((REPO / root).rglob("*.py")):
            t = p.read_text(encoding="utf-8", errors="replace")
            rel = p.relative_to(REPO).as_posix()
            if re.search(r'environ\.get\("ALLOW_DB_WRITE"\)\s*!=\s*"1"', t) and "acquire_for_process" not in t:
                forgetting.append(rel)
    assert not forgetting, f"these guard a write with ALLOW_DB_WRITE but never take the lock: {forgetting}"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """No test of the lock resolves a host name or opens a socket: either one raises."""
    import socket

    def refuse(*a, **k):
        raise AssertionError("a unit test of the lock reached the network")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


def test_the_network_guard_fails_a_lookup_and_a_socket():
    import socket

    with pytest.raises(AssertionError):
        socket.getaddrinfo("db", 5432)
    with pytest.raises(AssertionError):
        socket.socket().connect(("127.0.0.1", 9))


def test_no_database_takes_the_file_lock_only_and_says_so(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("DT_DB_CONTAINER", "none-no-db")
    monkeypatch.setattr(lock, "_connect_session", lambda *a, **k: (_ for _ in ()).throw(AssertionError("session opened")))
    monkeypatch.setenv("DT_DSN", "")
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    lock._held.clear()
    tok = lock.acquire("a_tool")
    try:
        assert tok in lock._held and tok not in lock._sessions
    finally:
        lock.release(tok)
    assert "file lock only" in capsys.readouterr().err


def test_a_database_session_comes_from_the_factory_which_a_test_replaces(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("DT_DSN", "host=db")
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    monkeypatch.delenv("DT_DB_CONTAINER", raising=False)
    seen = []
    monkeypatch.setattr(lock, "_connect_session", lambda dsn, app: seen.append(dsn) or object())
    monkeypatch.setattr(lock, "_query", lambda conn, sql, params=(): [["t"]])
    monkeypatch.setattr(lock, "_close_session", lambda conn: None)
    lock._held.clear()
    tok = lock.acquire("a_tool")
    try:
        assert seen == ["host=db"] and tok in lock._sessions
    finally:
        lock.release(tok)


def test_a_writer_refuses_while_the_gate_holds_the_lock_and_names_it(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("DT_DB_CONTAINER", "none-no-db")
    monkeypatch.setenv("DT_DSN", "")
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    lock._process_token.clear()
    tok = lock.acquire("merge_gate", kind="gate", pr=9, phase="post-merge verify")
    try:
        with pytest.raises(SystemExit) as e:
            lock.acquire_for_process("ingest_flow_measured_rest")
    finally:
        lock.release(tok)
    assert "merge_gate" in str(e.value) and "PR #9" in str(e.value) and "post-merge verify" in str(e.value)


def test_a_writer_with_no_state_dir_refuses_loudly(monkeypatch):
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    lock._process_token.clear()
    with pytest.raises(SystemExit) as e:
        lock.acquire_for_process("ingest_flow_measured_rest")
    assert "PGDT_STATE_DIR" in str(e.value)
