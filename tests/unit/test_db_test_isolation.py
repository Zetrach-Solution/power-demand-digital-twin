"""Tests and checkers that touch the development database must not share fixed names (IWA-150, criterion 1).

Two copies running at once must both pass: a fixed `_probe` table in exp_estimation, or a fixed selftest table
in staging, makes the second wait on the first at best and fail on a lock timeout at worst.
"""
import pathlib
import re
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import migration_engine_reads as mer  # noqa: E402
import role_probes as rp  # noqa: E402


def test_the_probe_table_name_is_unique_per_process_and_the_only_one_used():
    assert re.fullmatch(r"_probe_[0-9a-f]{8}", rp.PROBE)
    names = set()
    for role in (rp.EST, rp.PLAT):
        for _, _, sql in rp.PROBES[role]:
            names |= set(re.findall(r"\._probe\w*", sql))
    assert names == {"." + rp.PROBE}, names


def test_no_probe_spells_the_bare_shared_name():
    for role in (rp.EST, rp.PLAT):
        for _, _, sql in rp.PROBES[role]:
            assert not re.search(r"\._probe(?![_0-9a-z])", sql), sql


def test_the_migration_rehearsals_self_test_uses_no_fixed_table_and_no_fixed_row():
    assert re.search(r'"staging"\."pgdt_iwa138_selftest_[0-9a-f]{8}"', mer.UNRELATED)      # composed as an identifier (#345)
    assert "staging.pgdt_iwa138_selftest " not in mer.UNRELATED and "selftest (" not in mer.UNRELATED
    assert "SKIP LOCKED" in mer.PLANTED and "min(" not in mer.PLANTED


def test_every_name_a_test_creates_in_a_shared_schema_carries_a_token():
    """Scan the tests: a CREATE TABLE/SCHEMA of a literal name in a shared schema is the defect."""
    bad = []
    for p in sorted((REPO / "tests").rglob("*.py")):
        if p.name == "test_db_test_isolation.py":
            continue
        for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"CREATE\s+(?:TABLE|SCHEMA)\s+(?:IF\s+NOT\s+EXISTS\s+)?(staging|exp_estimation|public_data|"
                          r"canonical|lab_data|validation|release)\.([a-z_0-9]+)", line, re.I)
            reading = re.search(r"\.(index|find|startswith|count)\(", line) or "re.search" in line   # a script's text being read, not run
            if m and "{" not in line and "pg_temp" not in line and not reading:
                bad.append(f"{p.name}:{ln}: {m.group(0)}")
    assert not bad, bad


def test_no_tool_or_test_writes_to_a_fixed_path_under_the_temp_directory():
    """Two copies running at once share a fixed scratch path (the persist collision found in the Zetrach-Solution/power-grid-dt-history#145 review):
    a path under gettempdir() must carry the process id or come from mkdtemp. The four writers owned by the
    estimation scientist and the validator are outside this PR's reach (see test_db_lock_writers.PENDING_OWNER)
    and are reported to the lead instead."""
    bad = []
    for root in ("dt", "db", "governance", "pipelines", "tests"):
        for p in sorted((REPO / root).rglob("*.py")):
            rel = p.relative_to(REPO).as_posix()
            if p.name == "test_db_test_isolation.py":
                continue
            for ln, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                # A lock file is shared across processes by design (test_dbt_project._lock_path, #855), so it is not a scratch path.
                if "gettempdir" in line and not re.search(r"getpid|uuid|token|mkdtemp|resolve\(\)\)|\.lock\"", line):
                    bad.append(f"{rel}:{ln}: {line.strip()}")
    assert not bad, bad
