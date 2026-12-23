"""The full source_sha256 every flow loader records, and the manifest check behind it.

Before: six of ten utilities recorded no hash, the rest a 12-hex prefix copied from a ledger, and the
FY2024 loader read that ledger from a path that no longer exists in this repository. Now each loader
hashes the bytes it parses and refuses a file data/MANIFEST.yaml does not vouch for.
"""
import hashlib
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.ingest import flow_source_hash as fsh  # noqa: E402

LOADERS = ["ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py"]


def _src(name):
    return (REPO / "dt" / "ingest" / name).read_text(encoding="utf-8")


def _setup(tmp_path, body=b"a,b\n1,2\n", recorded=None):
    (tmp_path / "data" / "u").mkdir(parents=True)
    f = tmp_path / "data" / "u" / "x.csv"
    f.write_bytes(body)
    sha = hashlib.sha256(body).hexdigest()
    return f, {"u/x.csv": (len(body), recorded or sha)}, sha


def test_the_hash_is_the_full_64_hex_digest_of_the_bytes(tmp_path):
    f, _, sha = _setup(tmp_path)
    assert fsh.file_sha256(f) == sha and len(sha) == 64


def test_a_file_the_manifest_vouches_for_returns_its_hash(tmp_path):
    f, man, sha = _setup(tmp_path)
    assert fsh.verified_sha256(f, tmp_path, man) == sha


def test_a_file_that_differs_from_the_manifest_is_refused(tmp_path):
    f, man, _ = _setup(tmp_path, recorded="0" * 64)
    with pytest.raises(ValueError, match="differs"):
        fsh.verified_sha256(f, tmp_path, man)


def test_a_file_the_manifest_does_not_list_is_refused(tmp_path):
    f, _, _ = _setup(tmp_path)
    with pytest.raises(ValueError, match="not in data/MANIFEST.yaml"):
        fsh.verified_sha256(f, tmp_path, {})


def test_a_manifest_entry_vouches_first_and_must_match(tmp_path):
    f, man, sha = _setup(tmp_path)
    f.with_suffix(".json").write_text(json.dumps({"method": fsh.FETCHERS[0], "sha256": "0" * 64}), encoding="utf-8")
    assert fsh.vouched_sha256(f, tmp_path, man) == (sha, "manifest")       # the manifest wins over the record
    man = {"u/x.csv": (man["u/x.csv"][0], "0" * 64)}
    f.with_suffix(".json").write_text(json.dumps({"method": fsh.FETCHERS[0], "sha256": sha}), encoding="utf-8")
    with pytest.raises(ValueError, match="MANIFEST"):
        fsh.vouched_sha256(f, tmp_path, man)                               # a matching record cannot outvote the manifest


def test_a_file_the_manifest_lacks_is_vouched_for_only_by_its_fetchers_record(tmp_path):
    f, _, sha = _setup(tmp_path)
    rec = f.with_suffix(".json")
    with pytest.raises(ValueError, match="no fetcher's retrieval record"):
        fsh.vouched_sha256(f, tmp_path, {})                                 # no record at all
    rec.write_text(json.dumps({"method": "by hand", "sha256": sha}), encoding="utf-8")
    with pytest.raises(ValueError, match="no fetcher's retrieval record"):
        fsh.vouched_sha256(f, tmp_path, {})                                 # a record no fetcher wrote
    rec.write_text(json.dumps({"method": fsh.FETCHERS[0], "sha256": "f" * 64}), encoding="utf-8")
    with pytest.raises(ValueError, match="u/x.csv: sha256 on disk .* differs from its retrieval record"):
        fsh.vouched_sha256(f, tmp_path, {})                                 # bytes that are not the ones fetched
    rec.write_text(json.dumps({"method": fsh.FETCHERS[0], "sha256": sha}), encoding="utf-8")
    assert fsh.vouched_sha256(f, tmp_path, {}) == (sha, "retrieval record")


def test_a_file_outside_data_is_refused(tmp_path):
    (tmp_path / "data").mkdir()
    other = tmp_path / "elsewhere.csv"
    other.write_bytes(b"x")
    with pytest.raises(ValueError, match="not under"):
        fsh.verified_sha256(other, tmp_path, {})


def test_load_manifest_reads_the_committed_manifest():
    man = fsh.load_manifest(REPO)
    assert len(man) > 1000
    assert all(len(v[1]) == 64 for v in list(man.values())[:50])


@pytest.mark.parametrize("name", LOADERS)
def test_every_loader_records_the_verified_hash_and_none_keeps_a_placeholder(name):
    src = _src(name)
    assert "_fsh.verified_sha256(" in src and "file_sha[fp]" in src
    assert "sha256_12" not in src and "flow_fy2024_manifest" not in src and "analysis/unified" not in src
    assert "hashlib" not in src


def test_the_tepco_rows_no_longer_carry_an_empty_hash():
    assert 'tag, "", bid' not in _src("ingest_flow_measured_tepco.py")


def test_the_real_hokuriku_files_match_the_committed_manifest_when_the_data_is_present():
    files = sorted((REPO / "data" / "hokuriku" / "raw").glob("*.csv"))
    if not files:
        pytest.skip("raw data is not on this host (it is outside version control)")
    man = fsh.load_manifest(REPO)
    for f in files:
        assert len(fsh.verified_sha256(f, REPO, man)) == 64
