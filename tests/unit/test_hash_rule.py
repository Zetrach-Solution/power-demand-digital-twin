"""One file hash rule for golden, the build record and every run's inputs (IWA-136; dt/publish/build_record.py since #1241).

The fault: golden.py and the run fingerprint hashed files as they sat on disk.
With core.autocrlf=true a Windows checkout writes the tracked CSVs with CRLF and a Linux
one with LF, so the same content had two digests and golden failed on a Linux clone.
The rule now hashes the committed form. Records written before keep the old rule until
they are re-frozen, so nothing old changes meaning.
"""
import importlib.util
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.publish import build_record as fingerprint  # noqa: E402
from dt.registry import tracking  # noqa: E402

LF = b"utility,station,level\nTEPCO,1,2.5\nTEPCO,2,3.5\n"
CRLF = LF.replace(b"\n", b"\r\n")


def _golden():
    spec = importlib.util.spec_from_file_location("golden_under_test", REPO / "governance" / "golden.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_a_crlf_and_an_lf_checkout_give_one_digest(tmp_path):
    (tmp_path / "w.csv").write_bytes(CRLF)
    (tmp_path / "l.csv").write_bytes(LF)
    assert fingerprint.file_sha256(tmp_path / "w.csv", "lf") == fingerprint.file_sha256(tmp_path / "l.csv", "lf")


def test_the_old_rule_is_the_file_as_it_sits(tmp_path):
    (tmp_path / "w.csv").write_bytes(CRLF)
    (tmp_path / "l.csv").write_bytes(LF)
    assert fingerprint.file_sha256(tmp_path / "w.csv", "bytes") != fingerprint.file_sha256(tmp_path / "l.csv", "bytes")


def test_the_rule_changes_line_endings_only():
    assert fingerprint.content_bytes(b"a\rb\r\n") == b"a\rb\n"             # a lone CR is content
    assert fingerprint.content_bytes(b"\0\r\n") == b"\0\r\n"               # binary: as it is
    assert fingerprint.content_bytes(b"a,1\nb,2\n") != fingerprint.content_bytes(b"a,1\nb,3\n")


def test_an_unknown_rule_is_refused():
    with pytest.raises(ValueError):
        fingerprint.content_bytes(b"x", "crlf")


def test_a_missing_file_has_no_digest(tmp_path):
    assert fingerprint.file_sha256(tmp_path / "absent.csv") is None


def test_old_records_are_checked_with_their_own_rule():
    g = _golden()
    assert g.rule_of({"_meta": {"git_commit": "x"}}) == "bytes"
    assert g.rule_of({"_meta": {"inputs_hash_rule": "lf"}}) == "lf"


def _ref():
    return {"_meta": {"git_commit": "abc"}, "regions": {"TEPCO": {"net": 1.5}},
            "inputs_sha256": {"a.csv": "b1", "b.json": "b2"}}


def test_golden_rehash_changes_the_input_hashes_and_nothing_else():
    g = _golden()
    new = g.rehashed(_ref(), {"a.csv": "b1", "b.json": "b2"}, {"a.csv": "l1", "b.json": "l2"}, "2026-09-13")
    assert new["inputs_sha256"] == {"a.csv": "l1", "b.json": "l2"}
    assert new["_meta"]["inputs_hash_rule"] == "lf" and new["_meta"]["git_commit"] == "abc"
    assert new["regions"] == _ref()["regions"]
    assert set(new) == set(_ref())


def test_golden_rehash_refuses_other_bytes_and_a_second_run():
    g = _golden()
    with pytest.raises(ValueError, match="a.csv"):
        g.rehashed(_ref(), {"a.csv": "moved", "b.json": "b2"}, {"a.csv": "l1", "b.json": "l2"}, "d")
    once = g.rehashed(_ref(), {"a.csv": "b1", "b.json": "b2"}, {"a.csv": "l1", "b.json": "l2"}, "d")
    with pytest.raises(ValueError, match="already"):
        g.rehashed(once, {}, {}, "d")


def _put(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def test_golden_check_end_to_end_a_line_ending_flip_passes_and_an_edit_fails(tmp_path, monkeypatch):
    """golden's own check path (rule_of, input_hashes, diff) on real files: the reference is
    frozen from an LF checkout, then checked from a CRLF one, then after a real edit."""
    g = _golden()
    monkeypatch.setattr(g, "ROOT", tmp_path)
    monkeypatch.setattr(g, "ENGINE_INPUTS", ["artifacts/out/levels.csv", "artifacts/out/factor.json"])
    _put(tmp_path, "artifacts/out/levels.csv", LF)
    _put(tmp_path, "artifacts/out/factor.json", b'{"k": 1}\n')
    ref = {"_meta": {"inputs_hash_rule": "lf"}, "inputs_sha256": g.input_hashes("lf")}
    old = {"_meta": {}, "inputs_sha256": g.input_hashes("bytes")}       # a pre-IWA-136 reference

    def check(reference):
        r = json.loads(json.dumps(reference))
        rule = g.rule_of(r)
        r.pop("_meta")
        return g.diff(r, {"inputs_sha256": g.input_hashes(rule)})

    assert check(ref) == [] and check(old) == []
    _put(tmp_path, "artifacts/out/levels.csv", CRLF)                   # the other host's checkout
    _put(tmp_path, "artifacts/out/factor.json", b'{"k": 1}\r\n')
    assert check(ref) == []                                            # the lf rule: same verdict
    assert len(check(old)) == 2                                        # the old rule: why IWA-136
    _put(tmp_path, "artifacts/out/levels.csv", CRLF.replace(b"3.5", b"3.6"))   # a real edit
    d = check(ref)
    assert len(d) == 1 and "levels.csv" in d[0]


def test_a_run_input_end_to_end_a_line_ending_flip_keeps_its_digest(tmp_path):
    _put(tmp_path, "artifacts/out/levels.csv", LF)
    before = tracking.file_input(tmp_path / "artifacts/out/levels.csv").digest
    _put(tmp_path, "artifacts/out/levels.csv", CRLF)
    assert tracking.file_input(tmp_path / "artifacts/out/levels.csv").digest == before
    _put(tmp_path, "artifacts/out/levels.csv", CRLF.replace(b"2.5", b"2.6"))
    assert tracking.file_input(tmp_path / "artifacts/out/levels.csv").digest != before


def test_a_rehash_without_an_approval_on_record_is_refused(monkeypatch, tmp_path):
    g = _golden()
    monkeypatch.setattr(g, "GOLDEN", tmp_path / "never_read.json")
    monkeypatch.setattr(sys, "argv", ["golden.py", "--rehash"])
    with pytest.raises(SystemExit) as e:
        g.main()
    assert e.value.code == 2


def test_golden_sums_the_real_columns_as_numeric_inside_the_sum():
    # sum(real) adds in 4-byte arithmetic: plan-dependent and inexact (finding of 2026-10-28).
    import re
    src = (REPO / "governance" / "golden.py").read_text(encoding="utf-8")
    sums = re.findall(r"sum\((\w+_mw)([^)]*)\)", src)
    assert {c for c, _ in sums} >= {"demand_net_mw", "demand_gross_mw", "pv_mw"}
    assert all(rest == "::numeric" for _, rest in sums), sums


def test_golden_check_skips_only_a_private_input_this_checkout_does_not_have(tmp_path, monkeypatch):
    """station_levels_v6.csv lives in the private data root: a clone without it skips that one hash and says so; any other
    input that is absent, or a private one that is present and moved, is still a drift."""
    g = _golden()
    private, public = "artifacts/out/station_levels_v6.csv", "artifacts/out/factor.json"
    assert private in g.data_files.PRIVATE and public not in g.data_files.PRIVATE
    monkeypatch.setattr(g, "ROOT", tmp_path)
    monkeypatch.setattr(g, "ENGINE_INPUTS", [private, public])
    _put(tmp_path, private, LF)
    _put(tmp_path, public, b'{"k": 1}\n')
    ref = {"inputs_sha256": g.input_hashes("lf")}

    def check():
        r, c, absent = g.without_absent_private(json.loads(json.dumps(ref)), {"inputs_sha256": g.input_hashes("lf")})
        return g.diff(r, c), absent

    assert check() == ([], [])
    (tmp_path / private).unlink()                                      # a clone without the private data root
    assert check() == ([], [private])
    _put(tmp_path, private, LF.replace(b"2.5", b"2.6"))                # present and moved
    assert len(check()[0]) == 1
    _put(tmp_path, private, LF)
    (tmp_path / public).unlink()                                       # a tracked input gone is never skipped
    d, absent = check()
    assert absent == [] and len(d) == 1 and "factor.json" in d[0]
