"""Contract C16b (governance/data_files.py): the tracked data files only shrink, and no new tracked file is keyed by station.

Each fault is planted in a throwaway Git repository and must fail: a newly tracked file under data/, a station-keyed CSV anywhere, a line
added to the baseline after its first commit. A file untracked with its line deleted passes. No database; the repository tests read
tracked files only. The Japanese station name headers are built from code points, so that this file holds no CJK character.
"""
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import data_files as df  # noqa: E402

HAIHEN_NAME = "\u914d\u5909\u540d"          # the haihen list's station name header


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _write(repo, files):
    for rel, text in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


@pytest.fixture
def repo(tmp_path):
    """A repository whose baseline lists its two data files, one per-station, committed once."""
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "test@example.invalid")
    _git(r, "config", "user.name", "test")
    _git(r, "config", "core.autocrlf", "false")
    _write(r, {"data/MANIFEST.yaml": "a: 1\n", "artifacts/out/levels.csv": "utility,key,level,cap\nTEPCO,A,1.5,20\n",
               "docs/note.md": "text\n",
               "governance/data_files_baseline.txt": "# as of 2026-12-02\nartifacts/out/levels.csv  per-station\ndata/MANIFEST.yaml\n"})
    _git(r, "add", ".")
    _git(r, "commit", "-q", "-m", "start")
    return r


def _verdict(r):
    base_file = r / "governance" / "data_files_baseline.txt"
    base, probs = df.load(base_file)
    assert probs == []
    files = df.tracked(r)
    found, unread = df.per_station(r, files)
    return df.judge(files, base, df.first(base_file, r), found, unread, required=())


def test_the_committed_tree_is_clean(repo):
    assert _verdict(repo) == {}


def test_a_newly_tracked_data_file_fails_and_is_named(repo):
    _write(repo, {"output/extra/summary.json": '{"utility": "TEPCO", "mw": 12}\n'})
    _git(repo, "add", ".")
    got = _verdict(repo)
    assert got == {"new tracked data file, not on governance/data_files_baseline.txt": ["output/extra/summary.json"]}


def test_an_untracked_file_whose_line_is_deleted_passes_and_a_line_left_behind_fails(repo):
    _git(repo, "rm", "-q", "--cached", "data/MANIFEST.yaml")
    assert _verdict(repo) == {"on the baseline but not tracked, delete the line": ["data/MANIFEST.yaml"]}
    base = repo / "governance" / "data_files_baseline.txt"
    base.write_text(base.read_text(encoding="utf-8").replace("data/MANIFEST.yaml\n", ""), encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "untrack the manifest and shrink the list")
    assert _verdict(repo) == {}


def test_a_line_added_after_the_first_commit_fails_even_with_its_file(repo):
    _write(repo, {"data/new.csv": "utility,mw\nTEPCO,1\n"})
    base = repo / "governance" / "data_files_baseline.txt"
    base.write_text(base.read_text(encoding="utf-8") + "data/new.csv\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "a later change lets a file in")
    assert _verdict(repo) == {"the baseline grew against its first committed version": ["data/new.csv"]}


def test_a_planted_station_keyed_csv_fails_anywhere_in_the_repository(repo):
    _write(repo, {"dt/foundation/stations.csv": "utility,station_key,mw,ape\nTEPCO,TEPCO/A,12.5,0.3\nKANSAI,KANSAI/B,8,0.2\n"})
    _git(repo, "add", ".")
    got = _verdict(repo)
    assert list(got) == ["new per-station file (a station key column beside numeric ones)"]
    assert got[list(got)[0]][0].startswith("dt/foundation/stations.csv (station_key beside mw, ape)")


def test_a_per_station_mark_cannot_be_added_and_a_stale_one_must_go(repo):
    _write(repo, {"data/MANIFEST.yaml": "a: 1\n"})
    base = repo / "governance" / "data_files_baseline.txt"
    base.write_text(base.read_text(encoding="utf-8").replace("data/MANIFEST.yaml", "data/MANIFEST.yaml  per-station"), encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "a later change marks a file")
    got = _verdict(repo)
    assert got["marked per-station but not at its first committed version"] == ["data/MANIFEST.yaml"]
    assert got["marked per-station but the sniff finds no station key now, drop the mark"] == ["data/MANIFEST.yaml"]


def test_a_required_input_must_stay_tracked():
    got = df.judge({"data/a.csv"}, {"data/a.csv": False}, None, {}, required=("data/a.csv", "data/b.csv"))
    assert got == {"required input not tracked": ["data/b.csv"]}


# ---- the planted faults, on judge() alone: each must be named, and the clean cases must stay clean ------------------------------------
_T = {"data/a.csv", "artifacts/s.csv", "docs/x.md"}
_B = {"data/a.csv": False, "artifacts/s.csv": True}
_F = {"artifacts/s.csv": (["key"], ["level"])}
_R = ("data/a.csv",)
# (id, tracked, baseline, found, required, private, the words a problem kind must hold, or None where the verdict must be clean)
PLANTED = [
    ("a clean tree", _T, _B, _F, _R, None, None),
    ("a new data file", _T | {"output/new.json"}, _B, _F, _R, None, "new tracked data file"),
    ("an untracked file left on the list", _T - {"data/a.csv"}, _B, _F, (), None, "on the baseline but not tracked"),
    ("a list that grew", _T | {"data/b.csv"}, {**_B, "data/b.csv": False}, _F, _R, None, "the baseline grew"),
    ("a new per-station file", _T | {"dt/t.csv"}, _B, {**_F, "dt/t.csv": (["sid"], ["mw"])}, _R, None, "new per-station file"),
    ("a mark added", _T, {**_B, "data/a.csv": True}, {**_F, "data/a.csv": (["sid"], ["mw"])}, _R, None,
     f"marked {df.MARK} but not at its first"),
    ("a stale mark", _T, _B, {}, _R, None, "drop the mark"),
    ("a required input untracked", _T, _B, _F, _R + ("data/gone.csv",), None, "required input not tracked"),
    ("a clone without the private data root", _T, _B, _F, _R, {"out/p.csv": ("aa", None), "out/q.csv": (None, None)}, None),
    ("the private data root as pinned", _T, _B, _F, _R, {"out/p.csv": ("aa", "aa"), "out/q.csv": (None, "bb")}, None),
    ("a pinned private file missing", _T, _B, _F, _R, {"out/p.csv": ("aa", None), "out/q.csv": (None, "bb")}, "missing from the private"),
    ("a private file that moved from its pin", _T, _B, _F, _R, {"out/p.csv": ("aa", "ab"), "out/q.csv": (None, "bb")}, "not equal to its pin"),
]


@pytest.mark.parametrize("tracked,base,found,required,private,want", [c[1:] for c in PLANTED], ids=[c[0] for c in PLANTED])
def test_judge_names_each_planted_fault(tracked, base, found, required, private, want):
    """The first committed baseline is the start's (_B) in every case: a grown list or an added mark is judged against it."""
    got = df.judge(tracked, base, _B, found, required=required, private=private)
    assert (got == {}) if want is None else any(want in k for k in got), got


# ---- the sniff: cheap, and it finds a station key beside a number in each form ------------------------------------------------------

@pytest.mark.parametrize("text", [
    "utility,key,level_v6,p_load,cap\nTEPCO,A,1.2,0.5,20\n",
    "sid\tname\told_lon\told_lat\nT1\tx\t139.1\t35.2\n",                               # a TSV, and a short key the pipelines write
    "kind\tcode\tofficial_name\topcap66\tmaster_sid\nnew\t12\tx\t20\tT1\n",                # a key by its suffix
    "title line of a published file\n\nNo," + HAIHEN_NAME + ",MW\n1,x,20\n",              # a header under title lines
    '"utility","register_key","r"\n"TOHOKU","TOHOKU/X","0.5"\n',                         # quoted
])
def test_the_sniff_finds_a_station_key_beside_a_number_in_a_table(text):
    keys, numeric = df.sniff_table(text)
    assert keys and numeric


def test_the_sniff_reads_a_shift_jis_file(tmp_path):
    p = tmp_path / "list.csv"
    p.write_bytes(("id," + HAIHEN_NAME + ",MW\n1,x,20\n").encode("cp932"))
    assert df.sniff(p) == ([HAIHEN_NAME], ["id", "MW"])


@pytest.mark.parametrize("text", [
    "utility,key,note\nTEPCO,A,text only\n",                     # a key with no number beside it
    "utility,mw,ape\nTEPCO,1,2\n",                                # numbers with no station key
    "a,b\n",                                                      # a header and no rows
    "",
])
def test_the_sniff_passes_a_table_with_no_station_key_beside_a_number(text):
    keys, numeric = df.sniff_table(text)
    assert not (keys and numeric)


def test_the_sniff_finds_a_json_object_keyed_by_station_and_a_record_with_a_station_key():
    assert df.sniff_json('{"TEPCO|A":{"yd_e":[1.5,2.5]}}')[0]
    assert df.sniff_json('{"areas": {"TOHOKU": {"values": [{"cv_rmse": 31.2, "r": 0.5, "register_key": "TOHOKU/X"}]}}}')[0]
    assert df.sniff_json('[{"station_id": "S1", "mw": "12.5"}]')[0]


def test_the_sniff_passes_area_strata_and_json_with_no_station_key():
    assert df.sniff_json('{"CHUBU|partial": 28, "KANSAI|station": 16}') == ([], [])
    assert df.sniff_json('{"name": "web", "version": "1.0.0", "dependencies": {"a": "^1"}}') == ([], [])
    assert df.sniff_json('{"key": "C15", "label": "text"}') == ([], [])


def test_a_placeholder_station_id_names_no_station_but_a_real_key_beside_it_still_does():
    """The worked requests of docs/product/guides/what-if-examples/ hold `EXAMPLE/...` placeholders, never a register key."""
    assert df.sniff_json('{"type": "add_pv", "station_id": "EXAMPLE/STATION_1", "size_kw": 800}') == ([], [])
    assert df.sniff_json('[{"station_id": "EXAMPLE/STATION_1", "mw": 1}, {"station_id": "TEPCO/A", "mw": 2}]') == (["station_id"], ["mw"])
    assert df.sniff_json('{"station_id": "EXAMPLE/A", "key": "TEPCO/A", "mw": 2}') == (["key"], ["mw"])
    assert df.sniff_json('{"station_id": "TEPCO/EXAMPLE/A", "mw": 2}')[0]


def test_the_sniff_reads_a_parquet_schema(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    pq.write_table(pa.table({"utility": ["TEPCO"], "station_id": ["S1"], "mw": [1.5]}), tmp_path / "a.parquet")
    pq.write_table(pa.table({"utility": ["TEPCO"], "mw": [1.5]}), tmp_path / "b.parquet")
    assert df.sniff(tmp_path / "a.parquet") == (["station_id"], ["mw"])
    assert df.sniff(tmp_path / "b.parquet") == ([], ["mw"])


def test_the_sniff_reads_only_the_head_of_a_file(tmp_path, monkeypatch):
    p = tmp_path / "big.csv"
    p.write_text("utility,key,mw\n" + "TEPCO,A,1\n" * 50000, encoding="utf-8")
    sizes = []
    real = df._head
    monkeypatch.setattr(df, "_head", lambda path, size: sizes.append(size) or real(path, size))
    assert df.sniff(p) == (["key"], ["mw"])
    assert sizes == [df.TABLE_BYTES] and p.stat().st_size > 20 * df.TABLE_BYTES


def test_a_file_the_sniff_cannot_read_is_reported_not_passed(tmp_path):
    (tmp_path / "broken.parquet").write_bytes(b"not a parquet file")
    pytest.importorskip("pyarrow")
    found, unread = df.per_station(tmp_path, ["broken.parquet"])
    assert found == {} and len(unread) == 1 and unread[0].startswith("broken.parquet: ")
    assert "could not be read by the sniff" in df.judge([], {}, None, found, unread, required=())


# ---- the real repository ------------------------------------------------------------------------------------------------------------

def test_the_real_baseline_parses_names_only_data_files_and_holds_the_required_inputs():
    base, probs = df.load()
    assert probs == [] and base
    assert all(p.startswith(df.SCOPE) for p in base)
    assert set(df.REQUIRED) <= set(base)
    assert "# as of " in df.BASELINE.read_text(encoding="utf-8")


def test_the_real_tree_passes_c16b():
    files = df.tracked()
    base, _ = df.load()
    found, unread = df.per_station(df.ROOT, files)
    assert df.judge(files, base, df.first(), found, unread, private=df.private_state()) == {}


# ---- the private data root: untracked, ignored, and checked where a checkout has it ------------------------------------------------

def test_the_private_files_are_neither_tracked_nor_listed_nor_required_and_git_ignores_them():
    tracked = set(df.tracked())
    base, _ = df.load()
    assert not set(df.PRIVATE) & tracked
    assert not set(df.PRIVATE) & set(base)
    assert not set(df.PRIVATE) & set(df.REQUIRED)
    ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", *df.PRIVATE], capture_output=True, text=True).stdout
    assert sorted(ignored.split()) == sorted(df.PRIVATE)


def test_the_pins_are_digests_and_the_station_levels_pin_is_the_golden_references():
    import json
    pins = df.pins()
    assert set(pins) == set(df.PRIVATE)
    golden = json.loads(df.GOLDEN_FILE.read_text(encoding="utf-8"))
    assert pins["artifacts/out/station_levels_v6.csv"] == golden["inputs_sha256"]["artifacts/out/station_levels_v6.csv"]
    pinned = [v for v in pins.values() if v]
    assert len(pinned) == 13 and all(len(v) == 64 and int(v, 16) >= 0 for v in pinned)


def test_the_private_data_root_is_checked_where_a_checkout_has_it(tmp_path, monkeypatch):
    import hashlib
    import json
    golden = tmp_path / "golden.json"
    levels = b"utility,key,level_v6,p_load,cap\nTEPCO,A,1.5,0.8,20.0\n"
    golden.write_text(json.dumps({"_meta": {"inputs_hash_rule": "lf"},
                                  "inputs_sha256": {"out/levels.csv": hashlib.sha256(levels).hexdigest()}}), encoding="utf-8")
    scores = b"key,r\nA,0.9\n"
    monkeypatch.setattr(df, "PRIVATE", {"out/levels.csv": df.GOLDEN, "out/scores.csv": hashlib.sha256(scores).hexdigest(),
                                        "out/archive.html": None})

    def verdict():
        return df.judge(set(), {}, None, {}, required=(), private=df.private_state(tmp_path, golden))

    assert verdict() == {}                                             # a public clone: none present, nothing to check
    _write(tmp_path, {"out/archive.html": "<html></html>\n"})
    assert verdict() == {f"missing from the private data root, restore it: {df.RESTORE_COMMAND}": ["out/levels.csv", "out/scores.csv"]}
    _write(tmp_path, {"out/levels.csv": levels.replace(b"\n", b"\r\n"), "out/scores.csv": scores})
    assert verdict() == {}                                             # the lf rule: a CRLF copy is the same content
    _write(tmp_path, {"out/scores.csv": scores.replace(b"0.9", b"0.8")})
    assert verdict() == {"in the private data root but not equal to its pin": ["out/scores.csv"]}


def test_a_golden_pin_under_another_rule_is_refused(tmp_path):
    import json
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps({"_meta": {"inputs_hash_rule": "bytes"}, "inputs_sha256": {"a.csv": "00"}}), encoding="utf-8")
    with pytest.raises(ValueError):
        df.pins(golden, {"a.csv": df.GOLDEN})


# ---- the restore: the private data root put back from git history or the private store ------------------------------------------------
LEVELS = b"utility,key,level_v6\r\nTEPCO,A,1.5\r\n"          # committed with CRLF: restored byte for byte, no text conversion
SCORES = b"key,r\nA,0.9\n"
BLOB = bytes(range(256))                                       # a binary third-party file (a zip, a pdf)


@pytest.fixture
def untracked(tmp_path):
    """A repository that tracked three files, then untracked them (`git rm --cached`) and later lost them from disk, as a fast-forward does;
    returns (repo, golden file, private, third_party)."""
    import hashlib
    import json
    r = tmp_path / "repo"
    r.mkdir()
    for args in (("init", "-q"), ("config", "user.email", "test@example.invalid"), ("config", "user.name", "test"),
                 ("config", "core.autocrlf", "false")):
        _git(r, *args)
    _write(r, {"out/levels.csv": LEVELS, "out/scores.csv": b"key,r\nA,0.1\n", "data/tp/a.zip": BLOB, "keep.txt": "x\n"})
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "first")
    _write(r, {"out/scores.csv": SCORES})                  # the version of record is the last one tracked
    _git(r, "commit", "-qam", "second")
    _git(r, "rm", "-q", "--cached", "out/levels.csv", "out/scores.csv", "data/tp/a.zip")
    _git(r, "commit", "-qm", "untrack")
    _write(r, {"keep.txt": "y\n"})
    _git(r, "commit", "-qam", "later")
    for rel in ("out/levels.csv", "out/scores.csv", "data/tp/a.zip"):
        (r / rel).unlink()
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps({"_meta": {"inputs_hash_rule": "lf"}, "inputs_sha256": {
        "out/levels.csv": hashlib.sha256(LEVELS.replace(b"\r\n", b"\n")).hexdigest()}}), encoding="utf-8")
    private = {"out/levels.csv": df.GOLDEN, "out/scores.csv": hashlib.sha256(SCORES).hexdigest()}
    return r, golden, private, ("data/tp/a.zip",)


def _restore(untracked, store=None):
    r, golden, private, third_party = untracked
    return df.restore(r, store=store, golden_file=golden, private=private, third_party=third_party)


def test_a_restore_from_history_writes_the_last_tracked_bytes_and_a_second_run_changes_nothing(untracked):
    r = untracked[0]
    counts, problems = _restore(untracked)
    assert problems == []
    assert (counts["paths"], counts["restored"], counts["pinned"], counts["pinned hash-equal"]) == (3, 3, 2, 2)
    assert (r / "out/levels.csv").read_bytes() == LEVELS and (r / "out/scores.csv").read_bytes() == SCORES
    assert (r / "data/tp/a.zip").read_bytes() == BLOB
    assert _git(r, "status", "--porcelain") == "?? data/\n?? out/\n"          # untracked files written; nothing tracked touched
    stamps = {p: (r / p).stat().st_mtime_ns for p in ("out/levels.csv", "out/scores.csv", "data/tp/a.zip")}
    counts, problems = _restore(untracked)
    assert problems == [] and (counts["restored"], counts["in place"]) == (0, 3)
    assert stamps == {p: (r / p).stat().st_mtime_ns for p in stamps}


def test_a_present_file_that_differs_is_refused_with_both_hashes_and_left_as_it_is(untracked):
    r = untracked[0]
    _write(r, {"out/scores.csv": b"key,r\nA,0.5\n", "data/tp/a.zip": b"another archive"})
    counts, problems = _restore(untracked)
    assert counts["refused"] == 2 and counts["restored"] == 1
    assert (r / "out/scores.csv").read_bytes() == b"key,r\nA,0.5\n" and (r / "data/tp/a.zip").read_bytes() == b"another archive"
    refused = {p.split(":")[0]: p for p in problems}
    assert set(refused) == {"out/scores.csv", "data/tp/a.zip"}
    assert untracked[2]["out/scores.csv"] in refused["out/scores.csv"] and refused["out/scores.csv"].count("sha256") == 1
    assert len([w for w in refused["out/scores.csv"].split() if len(w.strip(",;")) == 64]) == 2     # both hashes, no content
    assert "0.5" not in " ".join(problems)


def test_a_restore_from_the_private_store_and_a_store_that_lacks_a_file(untracked, tmp_path):
    r = untracked[0]
    store = tmp_path / "store"
    _write(store, {"out/levels.csv": LEVELS.replace(b"\r\n", b"\n"), "out/scores.csv": SCORES})
    counts, problems = _restore(untracked, store=store)
    assert (r / "out/levels.csv").read_bytes() == LEVELS.replace(b"\r\n", b"\n")      # the store's bytes; equal to the pin under the lf rule
    assert counts["restored"] == 2 and counts["no source"] == 1 and counts["pinned hash-equal"] == 2
    assert problems == ["data/tp/a.zip: absent, and the private store does not hold it"]


def test_a_source_that_differs_from_its_pin_is_not_written(untracked):
    r, golden, private, third_party = untracked
    private = {**private, "out/scores.csv": "0" * 64}
    counts, problems = df.restore(r, golden_file=golden, private=private, third_party=third_party)
    assert not (r / "out/scores.csv").exists() and counts["refused"] == 1
    assert any(p.startswith("out/scores.csv: the source has sha256") for p in problems)


def test_a_path_no_commit_deleted_has_no_source_and_a_tracked_path_is_left_to_git(untracked):
    r, golden, private, _ = untracked
    counts, problems = df.restore(r, golden_file=golden, private=private, third_party=("data/tp/never.csv", "keep.txt"))
    assert counts["tracked here"] == 1 and counts["no source"] == 1
    assert "data/tp/never.csv: absent, and no commit of this history deleted it" in problems


def test_the_restore_covers_every_path_that_left_git_for_the_private_data_root():
    """PRIVATE and THIRD_PARTY together hold the paths that Zetrach-Solution/power-grid-dt-history#2061 (the per-station files of record), Zetrach-Solution/power-grid-dt-history#2062 (B5, the third-party files) and
    the plan's pull request 3 (group B, the register and topology files) untracked; .gitignore keeps every one of them out of Git, and none
    is tracked."""
    paths = set(df.PRIVATE) | set(df.THIRD_PARTY)
    assert len(paths) == len(df.PRIVATE) + len(df.THIRD_PARTY) == 12 + 24 + 58
    assert not set(df.THIRD_PARTY) & set(df.PRIVATE)
    ignored = subprocess.run(["git", "-C", str(REPO), "check-ignore", "--no-index", "--stdin"], input="\n".join(sorted(paths)).encode(),
                             capture_output=True).stdout.decode().split()
    assert sorted(ignored) == sorted(paths)
    assert _git(REPO, "ls-files", "--", *sorted(paths)) == ""


def test_the_restore_report_prints_counts_and_hashes_only():
    counts = dict.fromkeys(("paths", "restored", "in place", "tracked here", "refused", "no source", "pinned", "pinned hash-equal"), 1)
    lines = df.restore_report(counts, ["a.csv: present with sha256 " + "1" * 64 + ", expected " + "2" * 64], "history")
    assert lines[-1] == "[private] FAIL" and "1 of 1 hash-equal" in lines[2]
    assert df.restore_report(counts, [], "history")[-1] == "[private] PASS"


# ---- group B: the register and topology files, and the readers that stop without them ------------------------------------------------
GROUP_B = ("output/tepco_goldstd/", "artifacts/out/keitozu_labels.csv", "artifacts/out/keitozu_far_proposals.csv")


def test_group_b_left_git_whole_for_the_private_data_root():
    """Every file the plan's group B named is in PRIVATE and none is tracked; the five with a reader are pinned."""
    group_b = {p: pin for p, pin in df.PRIVATE.items() if p.startswith(GROUP_B)}
    assert len(group_b) == 3 + 24                                          # Zetrach-Solution/power-grid-dt-history#2061's three archived files and pull request 3's 24
    assert not [f for f in df.tracked() if f.startswith(GROUP_B)]
    assert sorted(p for p, pin in group_b.items() if pin) == [
        "artifacts/out/keitozu_far_proposals.csv", "artifacts/out/keitozu_labels.csv",
        "output/tepco_goldstd/voltage_class_officialonly.tsv", "output/tepco_goldstd/voltage_class_with_matsuo.tsv",
        "output/tepco_goldstd/vpri_from_flow_fy2024.tsv"]


def _refuse_db(monkeypatch):
    import dt.db
    import dt.db.client

    def refuse(*args, **kwargs):
        raise AssertionError("the database was called")

    monkeypatch.setattr(dt.db.client, "psql", refuse)
    monkeypatch.setattr(dt.db, "psql", refuse)


def test_the_roster_build_stops_before_any_query_without_a_voltage_table_and_names_the_restore(monkeypatch, tmp_path):
    from dt.foundation import build_canonical_roster as m
    _refuse_db(monkeypatch)
    for name in ("PIPELINE_LIST", "TEPCO_KML", "VPRI_FROM_FLOW"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
        monkeypatch.setattr(m, name, tmp_path / name)
    gone = tmp_path / "voltage_class_with_matsuo.tsv"
    monkeypatch.setattr(m, "VOLTAGE_CLASS", (tmp_path / "PIPELINE_LIST", gone))
    with pytest.raises(SystemExit) as e:
        m.main()
    said = str(e.value.code)
    assert "required input missing: " + str(gone) + "\n" in said and df.RESTORE_COMMAND in said
    assert m.RESTORE_PRIVATE == df.RESTORE_COMMAND


@pytest.mark.parametrize("script, gone", [("keitozu_far_solve.py", "keitozu_labels.csv"),
                                          ("keitozu_integrate.py", "keitozu_far_proposals.csv")])
def test_the_diagram_scripts_stop_before_any_query_or_write_without_their_table(monkeypatch, tmp_path, script, gone):
    """Both scripts run at import; with the repository root moved to an empty folder they stop on the absent table, before keitozu_integrate
    copies anything over the edge table and before either queries the database."""
    import runpy

    import dt.engine.estimate.v6_5 as engine
    _refuse_db(monkeypatch)
    monkeypatch.setattr(engine, "qdf", lambda *a, **k: (_ for _ in ()).throw(AssertionError("the database was called")))
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(engine, "ROOT", str(root))
    with pytest.raises(SystemExit) as e:
        runpy.run_path(str(REPO / "dt" / "foundation" / script), run_name="__main__")
    said = str(e.value.code)
    assert "required input missing" in said and gone in said and df.RESTORE_COMMAND in said
    assert list(root.iterdir()) == []
