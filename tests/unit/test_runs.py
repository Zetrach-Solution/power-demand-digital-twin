"""Tests for the run registry's decisions (dt/registry/runs.py, IWA-75).

The database side (append-only triggers, one champion per area, a refused
re-registration) is rehearsed against a throwaway database; see IWA-75. What is
tested here is every decision the registry makes before it writes.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.registry import runs  # noqa: E402

A = [{"kind": "table", "name": "public_data.census_mesh_1km", "digest": "md5:aa", "rows": 10},
     {"kind": "file", "name": "artifacts/out/station_levels_v6.csv", "digest": "sha256:bb"}]


def _reg(inputs, reg_id=1, run_id="r"):
    return {"reg_id": reg_id, "run_id": run_id, "data_digest": runs.data_digest(inputs), "inputs": inputs}


def test_the_parameter_hash_ignores_key_order():
    a = runs.sha256_text(runs.canonical_json({"k": 1, "lf": {"x": 2, "y": 3}}))
    b = runs.sha256_text(runs.canonical_json({"lf": {"y": 3, "x": 2}, "k": 1}))
    assert a == b


def test_the_data_digest_ignores_input_order_but_not_content():
    assert runs.data_digest(A) == runs.data_digest(list(reversed(A)))
    moved = [dict(A[0], digest="md5:ac"), A[1]]
    assert runs.data_digest(moved) != runs.data_digest(A)


def test_a_reloaded_table_is_named():
    reloaded = [dict(A[0], digest="md5:cc", rows=11), A[1]]
    d = runs.diff_inputs(A, reloaded)
    assert len(d) == 1 and "census_mesh_1km" in d[0] and "10 rows" in d[0] and "11 rows" in d[0]


def test_added_and_removed_inputs_are_named():
    d = runs.diff_inputs(A[:1], A[1:])
    assert any("added" in x for x in d) and any("removed" in x for x in d)


def test_unchanged_inputs_register():
    ok, changes = runs.decide(A, _reg(A), None, None)
    assert ok and changes == {}


def test_changed_inputs_are_refused_without_a_reason():
    reloaded = [dict(A[0], digest="md5:cc"), A[1]]
    ok, changes = runs.decide(reloaded, _reg(A), None, None)
    assert not ok and any("census_mesh_1km" in n for names in changes.values() for n in names)


def test_changed_inputs_register_when_the_reason_is_given():
    reloaded = [dict(A[0], digest="md5:cc"), A[1]]
    ok, changes = runs.decide(reloaded, _reg(A), None, "census reloaded after the 2026-09 revision")
    assert ok and changes


def test_a_difference_from_the_parent_counts_too():
    reloaded = [dict(A[0], digest="md5:cc"), A[1]]
    ok, changes = runs.decide(reloaded, None, _reg(A, 7, "champion_run"), None)
    assert not ok and "parent (reg 7, champion_run)" in next(iter(changes))


# IWA-136: a registration before the committed-form rule recorded a file's bytes
# ("sha256:"); one after records its committed form ("sha256-lf:"). `disk` stands in for
# the file as it is now: (bytes digest, committed-form digest).
OLD = [A[0], dict(A[1], digest="sha256:bb")]
NEW = [A[0], dict(A[1], digest="sha256-lf:cc")]


def test_a_file_under_the_old_rule_is_unchanged_when_its_bytes_are_the_ones_recorded():
    ok, changes = runs.decide(NEW, _reg(OLD), None, None, disk=lambda rel: ("bb", "cc"))
    assert ok and changes == {}


def test_a_file_under_the_old_rule_is_a_change_when_its_bytes_moved():
    ok, changes = runs.decide(NEW, _reg(OLD), None, None, disk=lambda rel: ("zz", "cc"))
    assert not ok and any("station_levels_v6.csv" in n for names in changes.values() for n in names)


def test_the_bridge_needs_both_digests_to_describe_the_file_now():
    # the bytes match but the new digest is not this file's committed form: still a change
    ok, _ = runs.decide(NEW, _reg(OLD), None, None, disk=lambda rel: ("bb", "other"))
    assert not ok


def test_a_dirty_tree_is_refused_unless_allowed():
    dirty = {"commit": "abc", "in_repo": True, "dirty": True, "diff_sha256": "d" * 64}
    assert runs.check_code(dirty, allow_dirty=False)
    assert runs.check_code(dirty, allow_dirty=True) is None
    assert runs.check_code(dict(dirty, dirty=False, diff_sha256=None), allow_dirty=False) is None
