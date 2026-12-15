"""dt/validate/publish_capture.py: the published capture percentage is written on the validation side, with the statements pipelines/sync_canonical.py used to send.

No database is reached: the statement builder is pure, and the closure check reads source files.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "governance"))

from dt.db import bind  # noqa: E402
from dt.validate import publish_capture as pc  # noqa: E402

AREAS = {
    "TEPCO": {"capture_pct": 108},
    "KANSAI": {"capture_pct": None},       # no EGC sales: skipped, as before
    "CHUBU": {"capture_pct": 106},
}
CHAMP = {"TEPCO": "stage2_pvaware_a", "KANSAI": "k1", "CHUBU": "c1"}


def old_statement(u, a, champ):
    """The statement as pipelines/sync_canonical.py built it before the move (origin/main, step 3)."""
    return f"""UPDATE lab_data.estimation_run SET t2_capture_pct={int(a['capture_pct'])}
              WHERE utility='{u}' AND (run_id = '{champ[u]}' OR run_id LIKE 'v5r_reconciled_fy2024_%')"""


def test_the_statements_are_the_ones_sync_canonical_used_to_send():
    got = pc.update_statements(AREAS, CHAMP)
    assert [u for u, _, _ in got] == ["TEPCO", "CHUBU"]
    for u, sql, params in got:
        assert bind(sql, params) == old_statement(u, AREAS[u], CHAMP)   # the values are bound; the text sent is the same


def test_an_area_without_a_capture_is_skipped():
    assert pc.update_statements({"KANSAI": {"capture_pct": None}}, CHAMP) == []


def test_sync_canonical_no_longer_reaches_coverage_reconcile_or_writes_the_capture():
    src = (ROOT / "pipelines" / "sync_canonical.py").read_text(encoding="utf-8")
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    assert "coverage_reconcile" not in code and "import_module" not in code and "SET t2_capture_pct" not in code
