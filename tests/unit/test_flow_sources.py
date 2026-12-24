"""data/flow_sources.yaml, its checker and the verbatim fetch (no network, no database).

The declaration is the one record of which raw flow files each utility publishes; the disk
manifest and the database are checked against it. These tests pin that the checker bites on every
fault it exists for, that the real repository passes, and that the fetch keeps names verbatim and
refuses what is not the declared file.
"""
import copy
import csv
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
sys.path.insert(0, str(ROOT / "dt" / "ingest"))
import check_flow_sources as cfs  # noqa: E402
import fetch_flow_sources as ff  # noqa: E402


def _good():
    d = {"sources": [{
        "utility": "X", "fiscal_year": 2024, "publisher": "p", "official_page": "http://e/p", "download_base": "http://e/d/",
        "raw_dir": "x/raw", "fetch_dir": "x/raw/fy2024", "naming": r"^jisseki_(line|tr)_2024_[0-9]{2}\.csv$",
        "files": [{"tier": "t", "kind": "line", "filename": "jisseki_line_2024_05.csv", "held_as": "x/raw/line.csv"},
                  {"tier": "t", "kind": "tr", "filename": "jisseki_tr_2024_05.csv", "held_as": "x/raw/tr.csv"}],
        "excluded": [{"held_as": "x/raw/capa.csv", "reason": "capacity"}]}]}
    m = {"x/raw/line.csv": (1, "a" * 64), "x/raw/tr.csv": (1, "b" * 64), "x/raw/capa.csv": (1, "c" * 64)}
    led = [{"utility": "X", "fiscal_year": "2024", "filename": "jisseki_line_2024_05.csv", "url": "u",
            "sha256": "d" * 64, "size_bytes": "1", "retrieved_at": "2026-10-06T11:28:00+09:00",
            "last_modified": "", "etag": "", "method": "m"}]
    return d, m, led


def _years():
    blk = lambda fy: {
        "utility": "Y", "fiscal_year": fy, "publisher": "p", "official_page": "http://e/p", "download_base": "http://e/d/",
        "raw_dir": "y/raw/fy2022-fy2023", "fetch_dir": "y/raw/fy2022-fy2023", "naming": r"^arc_[ab]\.zip$",
        "hold": "not loaded", "files": [{"filename": "arc_a.zip"}, {"filename": "arc_b.zip"}]}
    d = {"sources": [blk(2022), blk(2023)]}
    m = {"y/raw/fy2022-fy2023/arc_a.zip": (1, "a" * 64), "y/raw/fy2022-fy2023/arc_b.zip": (1, "b" * 64)}
    led = [{"utility": "Y", "fiscal_year": str(fy), "filename": f"arc_{x}.zip", "url": "u", "sha256": x * 64,
            "size_bytes": "1", "retrieved_at": "2026-10-29T12:00:00+09:00", "last_modified": "", "etag": "", "method": "m"}
           for fy in (2022, 2023) for x in "ab"]
    return d, m, led


# The planted faults: each case is a declaration, a disk manifest, a retrieval log (or a fake database) and the words the
# checker must name, or None where the case must pass. A check that passes by examining nothing is the failure CLAUDE.md
# warns of; the clean cases pin that it passes what is right.
d, m, led = _good()
d2 = copy.deepcopy(d); d2["sources"][0]["files"][0]["filename"] = "line_2024.csv"
m2 = {k: v for k, v in m.items() if k != "x/raw/tr.csv"}
m3 = dict(m); m3["x/raw/stray.csv"] = (1, "e" * 64)
m4 = dict(m); m4["x/raw/fy2024/jisseki_line_2024_05.csv"] = (1, "f" * 64)
led2 = [dict(led[0], filename="jisseki_other_2024_05.csv")]
led3 = [dict(led[0], sha256="abc123")]
row = lambda f, lo="2024-04-01 00:00", hi="2025-03-31 23:00", n="8760": [f, lo, hi, n]   # source_file, first, last, rows
dbq = lambda sql: ([["http://e/p"]] if "source_catalog" in sql else [row("jisseki_line_2024_05.csv"), row("jisseki_tr_2024_05.csv")])
dbq2 = lambda sql: ([["http://elsewhere"]] if "source_catalog" in sql else [row("jisseki_line_2024_05.csv")])
# two years held only as fetched, sharing one directory (a publisher archive that spans years), held from load
y, ym, yl = _years()
ym2 = {k: v for k, v in ym.items() if not k.endswith("arc_b.zip")}
yl2 = [r for r in yl if not (r["filename"] == "arc_b.zip" and r["fiscal_year"] == "2023")]
ym3 = dict(ym); ym3["y/raw/fy2022-fy2023/stray.zip"] = (1, "e" * 64)
y2 = copy.deepcopy(y); y2["sources"][0]["hold"] = " "
dbq3 = lambda sql: [["http://e/p"]] if "source_catalog" in sql else []
dbq4 = lambda sql: [["http://e/p"]] if "source_catalog" in sql else [["arc_a.zip", "2022-05-01 00:00", "2022-05-01 03:00", "4"]]


# a held leaf that already holds another year's rows, declared exactly (as a FY2024 file's last hour in FY2025)
def leaf(rows):
    return lambda sql: ([["http://e/p"]] if "source_catalog" in sql
                        else [list(r) for r in rows] if "GROUP BY source_file" in sql and "fiscal_year = 2022" in sql else [])


entry = {"from_fiscal_year": 2021, "files": ["old_a.csv", "old_b.csv"], "ts_from": "2022-04-01 00:00",
         "ts_to": "2022-04-01 00:00", "rows": 5, "evidence": "the 3/31 24:00 stamp, kept as 4/1 00:00",
         "validator_ruling": "accepted, 2026-10-30, the spill is kept"}
yr = copy.deepcopy(y)
yr["sources"][0]["rows_from_other_years"] = [entry]
a, b = ("old_a.csv", "2022-04-01 00:00", "2022-04-01 00:00", "3"), ("old_b.csv", "2022-04-01 00:00", "2022-04-01 00:00", "2")


def changed(**kw):
    d2 = copy.deepcopy(yr)
    for k, v in kw.items():
        if v is None:
            d2["sources"][0]["rows_from_other_years"][0].pop(k, None)
        else:
            d2["sources"][0]["rows_from_other_years"][0][k] = v
    return d2


unheld = copy.deepcopy(yr)
del unheld["sources"][0]["hold"]
unheld_years = copy.deepcopy(y)                                  # the two years, neither held nor named by a load authority
for s in unheld_years["sources"]:
    del s["hold"]
# a lifted year (load_authority, no hold), loaded: its own files, the previous year's last hour (an hour-ending file's
# 1 April 00:00, written here by spill_plan), and the rows of another year's files it declares exactly
lifted_decl = copy.deepcopy(yr)
del lifted_decl["sources"][0]["hold"]
lifted_decl["sources"][0]["load_authority"] = "a GO by hash"
lifted = copy.deepcopy(lifted_decl)                              # for the database side, a previous year's block:
lifted["sources"][1]["fiscal_year"] = 2021                       # its files may spill their last hour into FY2022
lifted["sources"][1]["files"] = [{"filename": "prev.xlsx"}]
own = [("arc_a.zip", "2022-04-01 01:00", "2023-03-31 23:00", "8759"), ("arc_b.zip", "2022-04-01 00:00", "2023-03-31 23:00", "8760")]
spilled = ("prev.xlsx", "2022-04-01 00:00", "2022-04-01 00:00", "162")
# FY2024 takes no spill: a FY2023 file's 2024-04-01 00:00 row in the FY2024 leaf is named (the Reviewer on Zetrach-Solution/power-grid-dt-history#985)
fy24 = copy.deepcopy(lifted)
fy24["sources"][0]["fiscal_year"], fy24["sources"][1]["fiscal_year"] = 2024, 2023
del fy24["sources"][0]["rows_from_other_years"]
own24 = [("arc_a.zip", "2024-04-01 01:00", "2025-03-31 23:00", "8759"), ("arc_b.zip", "2024-04-01 00:00", "2025-03-31 23:00", "8760")]
leaf24 = lambda rows: (lambda sql: [["http://e/p"]] if "source_catalog" in sql
                       else [list(r) for r in rows] if "GROUP BY source_file" in sql and "fiscal_year = 2024" in sql else [])

# (id, declaration, manifest, ledger, needle)
PROBLEM_CASES = [
    ("clean declaration, disk and log pass", d, m, led, None),
    ("a filename outside the publisher's scheme is named", d2, m, led, "naming scheme"),
    ("a declared held copy missing from the disk manifest is named", d, m2, led, "not in data/MANIFEST.yaml"),
    ("an undeclared file in raw_dir is named", d, m3, led, "neither declared nor excluded"),
    ("newest retrieval disagreeing with the bytes on disk is named", d, m4, led, "on disk"),
    ("a retrieval of an undeclared file is named", d, m, led2, "not a declared file"),
    ("a 12-hex digest in the log is refused", d, m, led3, "64-hex"),
    ("an empty declaration is refused, not passed", {"sources": []}, m, led, "examines nothing"),
    ("two years sharing a fetched archive pass", y, ym, yl, None),
    ("a file held only as fetched, absent from the disk manifest, is named", y, ym2, yl, "verbatim copy"),
    ("a file held only as fetched, with no retrieval, is named", y, ym, yl2, "no retrieval"),
    ("an undeclared file in a shared directory is named", y, ym3, yl, "neither declared nor excluded"),
    ("a hold with no reason is named", y2, ym, yl, "hold gives no reason"),
    ("a declared entry of another year's rows passes the declaration check", yr, ym, yl, None),
    ("an entry without an accepted ruling is named", changed(validator_ruling="pending"), ym, yl,
     "not accepted by the Validator"),
    ("an entry on a year that is not held passes the declaration check (#1511)", unheld, ym, yl, None),
    ("an hour range outside the leaf's fiscal year is named", changed(ts_to="2023-04-01 00:00"), ym, yl,
     "lies outside FY2022"),
    ("an entry naming the leaf's own year is named", changed(from_fiscal_year=2022), ym, yl, "another fiscal year"),
    ("an entry with no exact row count is named", changed(rows=0), ym, yl, "exact positive row count"),
    ("an entry with no evidence is named", changed(evidence=" "), ym, yl, "gives no evidence"),
    ("an entry of another year's rows on a lifted year passes the declaration check", lifted_decl, ym, yl, None),
]

# (id, declaration, fake database, needle); a tuple of needles must all be named
DB_CASES = [
    ("database in step with the declaration passes", d, dbq, None),
    ("a stale catalog URL and a half-loaded year are both named", d, dbq2, ("official_url", "not loaded")),
    ("a year held from load with nothing loaded passes", y, dbq3, None),
    ("a year held from load with rows loaded is named", y, dbq4, "held from load"),
    ("a held leaf holding exactly its declared rows from another year passes", yr, leaf([a, b]), None),
    ("one row more than declared is named", yr, leaf([a, b[:3] + ("3",)]), "declared 5 rows, the leaf holds 6"),
    ("one row fewer than declared is named", yr, leaf([a, b[:3] + ("1",)]), "declared 5 rows, the leaf holds 4"),
    ("a declared file's row at another hour is named", yr, leaf([a, (b[0], b[1], "2022-04-01 01:00", b[3])]),
     "rows outside the declared"),
    ("an undeclared file beside the declared rows is named", yr,
     leaf([a, b, ("arc_a.zip", "2022-05-01 00:00", "2022-05-01 00:00", "1")]), "held from load"),
    ("a declared file with no rows in the leaf is named", yr, leaf([a[:3] + ("5",)]), "declared files hold no rows"),
    ("an entry without an accepted ruling is named against the database too", changed(validator_ruling="pending"),
     leaf([a, b]), "not accepted by the Validator"),
    ("a lifted year loaded with its files, the previous year's last hour and its declared rows passes", lifted,
     leaf(own + [spilled, a, b]), None),
    ("a previous year's file with a row at another hour is named", lifted,
     leaf(own + [(spilled[0], spilled[1], "2022-04-01 01:00", "163"), a, b]), "loaded but not declared"),
    ("a file of no neighbouring block at the first hour is named", lifted,
     leaf(own + [("other.csv", "2022-04-01 00:00", "2022-04-01 00:00", "1"), a, b]), "loaded but not declared"),
    ("one declared other-year row too many on a lifted year is named", lifted, leaf(own + [spilled, a, b[:3] + ("3",)]),
     "declared 5 rows, the leaf holds 6"),
    ("a lifted year missing one of its own files is named", lifted, leaf(own[:1] + [spilled, a, b]),
     "declared but not loaded"),
    ("a previous year's file whose first row is before 1 April 00:00 is named", lifted,
     leaf(own + [(spilled[0], "2022-03-31 23:00", spilled[2], "163"), a, b]), "loaded but not declared"),
    ("the FY2024 leaf with its own files only passes", fy24, leaf24(own24), None),
    ("an empty FY2024 leaf is named", fy24, dbq3, "nothing is loaded"),
    # #1511: a year other than FY2024 loads when it is released and published, so an unheld year may hold nothing yet
    ("an unheld year with nothing loaded yet passes", unheld_years, dbq3, None),
    ("an unheld year holding only its declared rows from another year passes", unheld, leaf([a, b]), None),
    ("an unheld year holding one of its own files but not the other is named", unheld_years, leaf(own[:1]),
     "declared but not loaded"),
    ("a previous year's last hour in the FY2024 leaf is named", fy24,
     leaf24(own24 + [("prev.xlsx", "2024-04-01 00:00", "2024-04-01 00:00", "186")]), "loaded but not declared"),
]


def _judge(got, needle):
    if needle is None:
        assert got == []
    else:
        for n in (needle,) if isinstance(needle, str) else needle:
            assert any(n in p for p in got), f"{n!r} not named; got {got}"


@pytest.mark.parametrize("decl,manifest,ledger,needle", [c[1:] for c in PROBLEM_CASES], ids=[c[0] for c in PROBLEM_CASES])
def test_the_checker_names_each_planted_fault(decl, manifest, ledger, needle):
    _judge(cfs.problems(decl, manifest, ledger), needle)


@pytest.mark.parametrize("decl,dbq,needle", [c[1:] for c in DB_CASES], ids=[c[0] for c in DB_CASES])
def test_the_database_check_names_each_planted_fault(decl, dbq, needle):
    _judge(cfs.db_problems(decl, dbq), needle)


def test_one_name_with_two_hashes_is_reported_as_a_revision():
    assert len(cfs.revisions([dict(led[0]), dict(led[0], sha256="9" * 64)])) == 1


def test_the_real_declaration_disk_manifest_and_log_agree():
    declared = cfs.load_declared()
    assert cfs.problems(declared, cfs.load_manifest_files(), cfs.load_ledger()) == []


def test_every_declared_hokuriku_fy2024_file_has_a_distinct_held_copy_and_a_verbatim_name():
    declared = cfs.load_declared()
    files = [f for s in declared["sources"] if (s["utility"], s["fiscal_year"]) == ("HOKURIKU", 2024) for f in s["files"]]
    assert len(files) == 10
    assert len({f["filename"] for f in files}) == 10 and len({f["held_as"] for f in files}) == 10
    assert all(f["filename"].startswith("jisseki_") and f["filename"].endswith("_2024_05.csv") for f in files)


def test_a_declaration_with_no_sources_fails_rather_than_passes():
    assert cfs.problems({"sources": []}, {}, [])


class _Resp:
    def __init__(self, body, status=200, headers=None):
        self._b, self.status, self.headers = body, status, headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _patch(monkeypatch, resp):
    monkeypatch.setattr(ff.urllib.request, "urlopen", lambda req, timeout=None: resp)
    # a fresh client with no gap: the per-site wait is tested in test_polite_http.py, not here
    monkeypatch.setattr(ff, "CLIENT", ff.polite_http.PoliteClient(gap=0))


def test_a_refused_reply_is_a_failure_not_a_file(monkeypatch):
    for body in (b"", b"<!DOCTYPE html><html>404</html>", b"  <html><body>moved</body></html>"):
        _patch(monkeypatch, _Resp(body))
        with pytest.raises(RuntimeError):
            ff.http_get("http://example/x.csv")
    _patch(monkeypatch, _Resp(b"a,b\n1,2\n", status=503))
    with pytest.raises(RuntimeError):
        ff.http_get("http://example/x.csv")


def test_retrieve_keeps_the_publishers_name_and_records_the_bytes(tmp_path):
    declared = cfs.load_declared()
    s = declared["sources"][0]
    entry = s["files"][0]
    body = b"No,1\n1,2\n"
    rec = ff.retrieve(s, entry, tmp_path, get=lambda url: (body, {"last-modified": "Mon", "etag": "e1"}))
    assert (tmp_path / entry["filename"]).read_bytes() == body
    assert rec["filename"] == entry["filename"] and rec["url"].endswith("/" + entry["filename"])
    import hashlib
    assert rec["sha256"] == hashlib.sha256(body).hexdigest() and rec["size_bytes"] == len(body)
    assert rec["last_modified"] == "Mon" and rec["etag"] == "e1" and set(rec) == set(cfs.LEDGER_COLUMNS)


def test_a_file_served_from_another_directory_is_fetched_from_its_own_base(tmp_path):
    s = {"utility": "X", "fiscal_year": 2025, "download_base": "https://e/main/"}
    seen = []
    get = lambda url: (seen.append(url) or b"a,b", {})
    ff.retrieve(s, {"filename": "m.csv"}, tmp_path, get=get)
    ff.retrieve(s, {"filename": "l.csv", "download_base": "https://e/local"}, tmp_path, get=get)
    assert seen == ["https://e/main/m.csv", "https://e/local/l.csv"]


def test_the_tracked_declaration_and_log_equal_their_disk_manifest_pins():
    """data/MANIFEST.yaml pins both by hash. A pull request that edits either and leaves the manifest alone leaves a
    stale pin on main that only a full disk check would show (Zetrach-Solution/power-grid-dt-history#935 did)."""
    import hashlib
    manifest = cfs.load_manifest_files()
    for name in ("flow_sources.yaml", "flow_retrievals.csv"):
        b = (ROOT / "data" / name).read_bytes()
        assert manifest[name] == (len(b), hashlib.sha256(b).hexdigest()), name


def test_the_ledger_is_appended_with_one_header_and_a_second_hash_shows_as_a_revision(tmp_path):
    declared = cfs.load_declared()
    s = declared["sources"][0]
    entry = s["files"][0]
    ledger = tmp_path / "ret.csv"
    for body in (b"first\n", b"second\n"):
        rec = ff.retrieve(s, entry, tmp_path, get=lambda url, b=body: (b, {}))
        ff.append_ledger([rec], ledger)
    rows = list(csv.DictReader(open(ledger, encoding="utf-8", newline="")))
    assert len(rows) == 2 and open(ledger, encoding="utf-8").read().count("utility,fiscal_year") == 1
    assert len(cfs.revisions(rows)) == 1


# ---- --land (#2025): the declared files the data root lacks, against a fake getter and a temporary root --------------------------------------

def _landing():
    """Two years of one utility: a held verbatim copy, a `held_as`, a `same_bytes_as`, two files to land, and one shared by both blocks."""
    return {"collection": {"X": {"status": "allowed"}}, "sources": [
        {"utility": "X", "fiscal_year": 2024, "download_base": "https://e/24/", "fetch_dir": "x/raw/fy2024", "files": [
            {"filename": "held.csv"}, {"filename": "renamed.csv", "held_as": "x/raw/old.csv"}, {"filename": "new24.csv"}]},
        {"utility": "X", "fiscal_year": 2025, "download_base": "https://e/25/", "fetch_dir": "x/raw/fy2024", "files": [
            {"filename": "new24.csv"}, {"filename": "copy.csv", "same_bytes_as": "x/raw/copy_old.csv"},
            {"filename": "new25.xlsx", "download_base": "https://e/other"}]},
    ]}


def _root(tmp_path):
    data = tmp_path / "data"
    for p in ("x/raw/fy2024/held.csv", "x/raw/old.csv", "x/raw/copy_old.csv"):
        (data / p).parent.mkdir(parents=True, exist_ok=True)
        (data / p).write_bytes(b"held\n")
    return tmp_path


def _files(root):
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def test_land_fetches_only_the_unheld_files_once_and_a_second_run_requests_nothing(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(ff, "append_ledger", lambda *a, **k: pytest.fail("--land never writes the tracked retrieval log"))
    root, seen = _root(tmp_path), []
    before = _files(root)
    get = lambda url: (seen.append(url) or b"a,b\n1,2\n", {"etag": "e"})
    landed, refused = ff.land(_landing(), root=root, get=get)
    assert refused == [] and seen == ["https://e/24/new24.csv", "https://e/other/new25.xlsx"]   # held, held_as, same_bytes_as and the shared file: once
    fy = "data/x/raw/fy2024/"
    assert _files(root) - before == {fy + n for n in ("new24.csv", "new24.csv.json", "new25.xlsx", "new25.xlsx.json")}   # nothing tracked
    rec = json.loads((root / fy / "new25.xlsx.json").read_text(encoding="utf-8"))
    assert set(rec) == set(cfs.LEDGER_COLUMNS) and rec["method"] == "fetch_flow_sources --land" and rec["fiscal_year"] == 2025
    assert [p.name for p in landed] == ["new24.csv", "new25.xlsx"]
    assert ff.land(_landing(), root=root, get=get) == ([], []) and len(seen) == 2                 # a second run makes no request


def test_land_refuses_a_404_or_an_html_page_by_name_writes_nothing_of_it_and_exits_1(tmp_path, monkeypatch):
    root = _root(tmp_path)
    before = _files(root)

    def get(url):
        if url.endswith("new24.csv"):
            raise RuntimeError(f"{url}: HTTP 404")
        raise RuntimeError(f"{url}: an HTML page, not the declared file")

    landed, refused = ff.land(_landing(), root=root, get=get)
    assert landed == [] and _files(root) == before
    assert len(refused) == 2 and "new24.csv" in refused[0] and "404" in refused[0] and "new25.xlsx" in refused[1]
    monkeypatch.setattr(ff.cfs, "load_declared", _landing)
    monkeypatch.setattr(ff, "land", lambda declared: ([], refused))
    assert ff.main(["--land"]) == 1
    with pytest.raises(SystemExit):
        ff.main(["--land", "X", "2025"])                                                           # --land takes no positional argument


def test_land_asks_every_blocks_collection_before_any_request(tmp_path):
    declared = _landing()
    declared["collection"]["X"]["status"] = "refused"
    with pytest.raises(SystemExit, match="nothing is fetched"):
        ff.land(declared, root=_root(tmp_path), get=lambda url: pytest.fail("no request before the terms are allowed"))


def test_rest_loader_takes_hokuriku_page_from_the_declaration():
    src = (ROOT / "dt" / "ingest" / "ingest_flow_measured_rest.py").read_text(encoding="utf-8")
    seg = src[src.index("def declared_page"):src.index("def scope_of")]
    ns = {"ROOT": str(ROOT), "sys": sys}
    exec(compile(seg, "seg", "exec"), ns)
    page = [s["official_page"] for s in cfs.load_declared()["sources"] if s["utility"] == "HOKURIKU"][0]
    assert ns["REGIONS"]["HOKURIKU"][3] == page
