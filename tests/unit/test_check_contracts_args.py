"""governance/check_contracts.py refuses what it does not know before it waits for a slot or reads the database (an unknown flag, --help included, used to run every contract)."""
import pathlib
import subprocess
import sys

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "governance" / "check_contracts.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_help_prints_usage_and_exits_zero_without_running_anything():
    for flag in ("--help", "-h"):
        p = run(flag)
        assert p.returncode == 0 and "usage:" in p.stdout, (p.stdout, p.stderr)
        assert "C01" not in p.stdout and "contract" not in p.stderr.lower()


def test_an_unknown_flag_exits_two_with_one_usage_line():
    p = run("--no-such-flag")
    assert p.returncode == 2 and "--no-such-flag" in p.stderr and "usage:" in p.stderr, (p.stdout, p.stderr)
    assert p.stdout == ""


def test_changed_from_without_a_value_is_refused():
    p = run("--changed-from")
    assert p.returncode == 2 and "needs a value" in p.stderr, (p.stdout, p.stderr)

