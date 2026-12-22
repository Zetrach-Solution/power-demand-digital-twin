"""dt/ingest/flow_declaration.py and the two blocks of data/flow_sources.yaml it reads: which utilities a
program may collect from, and which files a year other than FY2024 is loaded from. No network, no database."""
import csv
import inspect
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "dt" / "ingest"))
from dt.ingest import flow_declaration as fd  # noqa: E402

UTILITIES = {"HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA"}


# ---- the collection gate -------------------------------------------------------------------------
def test_every_utility_has_a_collection_entry_with_its_terms_and_a_basis():
    c = fd.load()["collection"]
    assert set(c) == UTILITIES
    for u, e in c.items():
        assert e["status"] == "allowed" and e["basis"].startswith("SO-1"), u
        assert e["terms"].startswith("https://") and e.get("clause") and e.get("clause_en"), u
        assert fd.require_collection_allowed(fd.load(), u)["status"] == "allowed"
        assert not e.get("hold"), u


def test_a_utility_hold_still_refuses_every_year_but_the_one_already_loaded(tmp_path):
    declared = fd.load()
    declared["collection"]["KANSAI"]["hold"] = "waiting on a decision"
    with pytest.raises(SystemExit, match="on hold in data/flow_sources.yaml: waiting on a decision"):
        fd.files_for("KANSAI", 2025, [], declared=declared, root=tmp_path)
    assert fd.files_for("KANSAI", 2024, ["a.csv"], declared=declared) == (["a.csv"], None, None)


def test_a_kansai_year_is_refused_by_its_own_hold_until_a_pull_request_lifts_it(tmp_path):
    declared = fd.load()
    s = fd.source(declared, "KANSAI", 2025)
    assert "66e1a2c0" in s["load_authority"]          # lifted by the Lead's GO of 2026-11-01; the files must still be on disk
    with pytest.raises(SystemExit, match="declared files are not on disk"):
        fd.files_for("KANSAI", 2025, [], declared=declared, root=tmp_path)
    s["hold"] = "not loaded: a fiscal year other than FY2024 enters public_data.flow_measured only after every consumer"
    with pytest.raises(SystemExit, match="held from load: not loaded: a fiscal year other than FY2024"):
        fd.files_for("KANSAI", 2025, [], declared=declared, root=tmp_path)


def test_a_utility_missing_from_the_block_is_not_allowed():
    with pytest.raises(SystemExit, match="not declared"):
        fd.require_collection_allowed({"collection": {}}, "TOHOKU")
    with pytest.raises(SystemExit):
        fd.require_collection_allowed({}, "TOHOKU")


def test_the_declared_fetcher_refuses_a_utility_that_is_not_allowed_before_any_request(monkeypatch):
    import fetch_flow_sources as ff
    declared = fd.load()
    declared["sources"].append({**declared["sources"][0], "utility": "TEPCO"})    # pretend a TEPCO block existed
    declared["collection"]["TEPCO"] = {**declared["collection"]["TEPCO"], "status": "forbidden"}
    monkeypatch.setattr(ff.cfs, "load_declared", lambda: declared)

    def no_network(url):
        raise AssertionError(f"a request was made: {url}")
    monkeypatch.setattr(ff, "http_get", no_network)
    monkeypatch.setattr(ff.CLIENT, "get", no_network)
    monkeypatch.setattr(sys, "argv", ["fetch_flow_sources.py", "TEPCO", "2024", "--no-record"])
    with pytest.raises(SystemExit, match="automated collection is 'forbidden'"):
        ff.main()


def test_the_fy2024_fetcher_checks_collection_first_and_never_overwrites_a_held_file():
    src = (ROOT / "dt" / "ingest" / "fetch_flow_fy2024.py").read_text(encoding="utf-8")
    main = src[re.search(r'if __name__\s*==\s*"__main__":', src).start():]
    assert main.index("require_collection_allowed") < main.index("dl(url")
    assert "os.path.exists(" in main and main.index("os.path.exists(") < main.index("dl(url")
    assert "Mozilla" not in src and "subprocess" not in src and '"curl"' not in src     # no browser user agent, no curl call


# ---- the provenance-unknown list ------------------------------------------------------------------
def test_every_unprovenanced_file_is_in_the_disk_manifest_with_the_same_hash_and_is_declared_nowhere():
    declared = fd.load()
    u = declared["unprovenanced"]
    assert u["found"] == "2026-10-24" and "not loaded" in u["note"]
    sys.path.insert(0, str(ROOT / "governance"))
    import check_flow_sources as cfs
    manifest = cfs.load_manifest_files()
    held = {f.get("held_as") for s in declared["sources"] for f in s.get("files", [])}
    for f in u["files"]:
        assert f["path"] in manifest and manifest[f["path"]][1] == f["sha256"], f["path"]
        assert f["path"] not in held
        if "same_bytes_as" in f:
            assert manifest[f["same_bytes_as"]][1] == f["sha256"], f["path"]


# ---- the fiscal-year argument and the declared files ---------------------------------------------
def test_the_fiscal_year_argument_and_its_removal():
    assert fd.fiscal_year_arg(["TOHOKU", "--fiscal-year=2025"]) == 2025
    assert fd.fiscal_year_arg(["--fiscal-year", "2023", "TOHOKU"]) == 2023
    # #1418: no loader defaults a year; a run loads only the year an event or a person names
    assert list(inspect.signature(fd.fiscal_year_arg).parameters) == ["argv"]
    with pytest.raises(SystemExit, match="is required"):
        fd.fiscal_year_arg(["TOHOKU"])
    for bad in (["--fiscal-year"], ["--fiscal-year=next"]):
        with pytest.raises(SystemExit):
            fd.fiscal_year_arg(bad)
    assert fd.strip_fiscal_year_arg(["--fiscal-year", "2025", "TOHOKU", "--fiscal-year=2023", "KANSAI"]) == ["TOHOKU", "KANSAI"]


def test_fy2024_keeps_the_loaders_own_files():
    assert fd.files_for("TOHOKU", 2024, ["a.csv", "b.csv"], declared={"sources": []}) == (["a.csv", "b.csv"], None, None)


def _declared(tmp_path, names):
    return {"sources": [{"utility": "TOHOKU", "fiscal_year": 2025, "fetch_dir": "tohoku/raw/fy2025",
                         "official_page": "https://p", "download_base": "https://d",
                         "files": [{"filename": n} for n in names]}]}


def _ledger(tmp_path, rows):
    p = tmp_path / "ret.csv"
    with open(p, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["utility", "fiscal_year", "filename", "retrieved_at"])
        w.writeheader()
        w.writerows(rows)
    return p


def test_another_year_loads_exactly_its_declared_files_with_their_retrieval_date(tmp_path):
    d = tmp_path / "data" / "tohoku" / "raw" / "fy2025"
    d.mkdir(parents=True)
    for n in ("x_2025_02.csv", "y_2025_02.csv", "stray_2025_02.csv"):
        (d / n).write_text("1")
    declared = _declared(tmp_path, ["x_2025_02.csv", "y_2025_02.csv"])
    ledger = _ledger(tmp_path, [{"utility": "TOHOKU", "fiscal_year": "2025", "filename": n, "retrieved_at": t}
                                for n, t in (("x_2025_02.csv", "2026-10-25T10:00:00+09:00"),
                                             ("y_2025_02.csv", "2026-10-26T10:00:00+09:00"))])
    paths, block, date = fd.files_for("TOHOKU", 2025, ["ignored.csv"], declared=declared, root=tmp_path, ledger=ledger)
    assert [pathlib.Path(p).name for p in paths] == ["x_2025_02.csv", "y_2025_02.csv"]      # the stray is not read
    assert block["fetch_dir"] == "tohoku/raw/fy2025" and date == "2026-10-26"


def test_another_year_is_refused_undeclared_absent_or_unretrieved(tmp_path):
    with pytest.raises(SystemExit, match="not declared"):
        fd.files_for("TOHOKU", 2025, [], declared={"sources": []}, root=tmp_path)
    declared = _declared(tmp_path, ["x_2025_02.csv"])
    with pytest.raises(SystemExit, match="not on disk"):
        fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=_ledger(tmp_path, []))
    d = tmp_path / "data" / "tohoku" / "raw" / "fy2025"
    d.mkdir(parents=True)
    (d / "x_2025_02.csv").write_text("1")
    with pytest.raises(SystemExit, match="no retrieval"):
        fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=_ledger(tmp_path, []))
    with pytest.raises(SystemExit, match="lists no files"):
        fd.files_for("TOHOKU", 2025, [], declared=_declared(tmp_path, []), root=tmp_path)


def test_a_year_held_from_load_is_refused_even_with_its_files_on_disk_and_logged(tmp_path):
    d = tmp_path / "data" / "tohoku" / "raw" / "fy2025"
    d.mkdir(parents=True)
    (d / "x_2025_02.csv").write_text("1")
    declared = _declared(tmp_path, ["x_2025_02.csv"])
    ledger = _ledger(tmp_path, [{"utility": "TOHOKU", "fiscal_year": "2025", "filename": "x_2025_02.csv",
                                 "retrieved_at": "2026-10-29T12:26:26+09:00"}])
    assert fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=ledger)[0]
    declared["sources"][0]["hold"] = "not loaded until every consumer filters on the year"
    with pytest.raises(SystemExit, match="held from load: not loaded until") as e:
        fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=ledger)
    assert e.value.code == fd.SKIPPED == 99                         # a recorded ruling skips the task (#1418), it is not a fault
    # Write-Audit-Publish (#1460): a held year is staged for the audit; its hold refuses the publish (hold_text), never the stage
    assert fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=ledger, stage=True)[0]
    assert "held from load: not loaded until" in fd.hold_text(declared, "TOHOKU", 2025)
    assert fd.hold_text(declared, "TOHOKU", 2025, stage=True) is None
    declared["collection"] = {"TOHOKU": {"hold": "a utility-level hold"}}                     # a utility's hold stops the stage too
    with pytest.raises(SystemExit, match="on hold in data/flow_sources.yaml: a utility-level hold"):
        fd.files_for("TOHOKU", 2025, [], declared=declared, root=tmp_path, ledger=ledger, stage=True)


def test_the_stage_flag_is_read_and_is_not_a_utility_name():
    assert fd.stage_arg(["--stage", "--fiscal-year", "2025", "CHUBU"]) and not fd.stage_arg(["--fiscal-year", "2025", "CHUBU"])
    assert fd.strip_fiscal_year_arg(["--stage", "--fiscal-year", "2025", "CHUBU"]) == ["CHUBU"]
    assert fd.fiscal_year_arg(["--stage", "--fiscal-year", "2025"]) == 2025


def test_chubu_fy2025_is_held_in_the_declaration_so_it_stages_but_does_not_publish():
    declared = fd.load()
    assert fd.hold_text(declared, "CHUBU", 2025).startswith("CHUBU FY2025: declared for collection and held from load: ")
    assert fd.hold_text(declared, "CHUBU", 2025, stage=True) is None


@pytest.mark.parametrize("name", ["ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py"])
def test_every_flow_loader_reads_the_stage_flag_and_passes_it_to_the_reload(name):
    src = (ROOT / "dt" / "ingest" / name).read_text(encoding="utf-8")
    assert "STAGE = _decl.stage_arg(sys.argv[1:])" in src and "stage=STAGE," in src
    assert 'after_sql="" if STAGE else flow_reload.finish_sql(sid, bid, util)' in src      # the publish finishes the batch
    if name != "ingest_flow_measured_tepco.py":                                              # TEPCO loads FY2024 alone, from its own files
        assert "_decl.files_for(util, FY, files, stage=STAGE)" in src


# each lifted year, and the package hash its load_authority must name
LOAD_LIFTED = {**{(u, 2025): "673962ee" for u in ("HOKURIKU", "SHIKOKU", "OKINAWA")},       # class A, the Lead's GO of 2026-10-30
               **{("KANSAI", y): "66e1a2c0" for y in (2018, 2019, 2020, 2021, 2022, 2023, 2025)},   # the Lead's GO of 2026-11-01
               **{("KYUSHU", y): "66e1a2c0" for y in (2021, 2022, 2023)}}


def test_every_declared_year_but_fy2024_is_held_from_load_unless_its_load_authority_is_named_and_no_held_utility_declares_one():
    """Charter section 3: a new fiscal year enters a shared table only after every consumer filters on it. Until a
    pull request lifts a year's hold, the declaration carries the year for collection and provenance only; a lifted
    year names its authority in `load_authority`, and the set of lifted years is pinned here, so a lift is never silent."""
    declared = fd.load()
    lifted = set()
    for s in declared["sources"]:
        tag = f"{s['utility']} FY{s['fiscal_year']}"
        if s["fiscal_year"] == fd.LEGACY_YEAR:
            assert not s.get("hold") and not s.get("load_authority"), tag
            continue
        assert not fd.collection(declared, s["utility"]).get("hold"), tag
        assert fd.collection(declared, s["utility"])["status"] == "allowed", tag
        if s.get("load_authority"):
            assert not s.get("hold"), tag
            key = (s["utility"], s["fiscal_year"])
            assert LOAD_LIFTED.get(key, "-") in s["load_authority"] and "held" in s["load_authority"], tag
            lifted.add(key)
        else:
            assert "charter section 3" in s.get("hold", ""), tag
    assert lifted == set(LOAD_LIFTED)


def test_a_year_with_a_load_authority_loads_its_declared_files(tmp_path):
    declared = fd.load()
    s = next(x for x in declared["sources"] if (x["utility"], x["fiscal_year"]) == ("SHIKOKU", 2025))
    d = tmp_path / "data" / s["fetch_dir"]
    d.mkdir(parents=True)
    for f in s["files"]:
        (d / f["filename"]).write_text("1")
    ledger = _ledger(tmp_path, [{"utility": "SHIKOKU", "fiscal_year": "2025", "filename": f["filename"],
                                 "retrieved_at": "2026-10-29T12:40:00+09:00"} for f in s["files"]])
    paths, block, date = fd.files_for("SHIKOKU", 2025, [], declared=declared, root=tmp_path, ledger=ledger)
    assert len(paths) == 10 and block is s and date == "2026-10-29"


def test_an_older_copy_named_as_the_same_bytes_has_them_and_is_declared_nowhere():
    """`same_bytes_as` gives an older copy on disk its provenance; it never becomes a declared or loaded file."""
    sys.path.insert(0, str(ROOT / "governance"))
    import check_flow_sources as cfs
    declared, manifest = fd.load(), cfs.load_manifest_files()
    accounted = set().union(*cfs.declared_paths(declared["sources"]).values())
    for s in declared["sources"]:
        for f in s.get("files", []):
            if "same_bytes_as" in f:
                own = manifest[f"{s['fetch_dir']}/{f['filename']}"]
                assert manifest[f["same_bytes_as"]] == own, f["same_bytes_as"]
                assert f["same_bytes_as"] not in accounted, f["same_bytes_as"]


def test_the_loaders_read_the_year_and_the_utility_names_through_the_declaration_module():
    for name in ("ingest_flow_measured_fy2024.py", "ingest_flow_measured_rest.py"):
        src = (ROOT / "dt" / "ingest" / name).read_text(encoding="utf-8")
        assert "_decl.fiscal_year_arg(sys.argv[1:])" in src and "_decl.strip_fiscal_year_arg(sys.argv[1:])" in src
        assert "_decl.files_for(util, FY," in src, name
        assert re.search(r'sid\s*=\s*f"tso_flow_\{ul\}_fy\{FY\}"', src), name
    tepco = (ROOT / "dt" / "ingest" / "ingest_flow_measured_tepco.py").read_text(encoding="utf-8")
    assert "FY != _decl.LEGACY_YEAR" in tepco


def _names_another_year():
    src = (ROOT / "dt" / "ingest" / "ingest_flow_measured_rest.py").read_text(encoding="utf-8")
    seg = src[src.index("def names_another_year"):src.index("from dt.ingest import flow_declaration")]
    import re
    ns = {"re": re}
    exec(compile(seg, "names_another_year", "exec"), ns)
    return ns["names_another_year"]


def test_a_file_named_for_another_year_is_not_loaded_from_a_year_agnostic_directory():
    f = _names_another_year()
    for keep in ("jisseki_kikan_line_2024_06.csv", "01_chouryu_Tr_2024_154more.csv", "kikan01_line.csv", "tyoryu_2024_1.csv"):
        assert not f(keep, 2024), keep
    for drop in ("jisseki_kikan_line_2025_06.csv", "01_chouryu_Tr_2025.csv", "jisseki_local01_line_2023_05.csv"):
        assert f(drop, 2024), drop


# ---- the terms a loader writes to the catalogue ---------------------------------------------------
TERMS_READ = r"2026-10-29T\d{2}:\d{2}:\d{2}\+09:00"


def test_every_utility_records_its_terms_as_read_and_the_licence_cites_them():
    declared = fd.load()
    for u in UTILITIES:
        e = fd.collection(declared, u)
        assert re.fullmatch(TERMS_READ, e["terms_read"]) and re.fullmatch(r"[0-9a-f]{64}", e["terms_sha256"]), u
        lic = fd.licence(declared, u)
        assert lic.startswith(f"{e['terms']} (read {e['terms_read']}, sha256 {e['terms_sha256']}): "), u
        assert all(f'"{c}"' in lic for c in e["clause"]) and lic.endswith(f"In English: {e['clause_en']}"), u
    assert len(fd.collection(declared, "KYUSHU")["clause"]) == 2          # copyright, and the clause on collection


def test_a_utility_without_recorded_terms_writes_no_licence():
    entry = fd.collection(fd.load(), "TOHOKU")
    for k in fd.LICENCE_FIELDS:
        broken = {"collection": {"TOHOKU": {kk: v for kk, v in entry.items() if kk != k}}}
        with pytest.raises(SystemExit, match="no terms to cite"):
            fd.licence(broken, "TOHOKU")
    with pytest.raises(SystemExit, match="no terms to cite"):
        fd.licence({"collection": {"TOHOKU": {**entry, "clause": "one string"}}}, "TOHOKU")


LOADERS = ("ingest_flow_measured_fy2024.py","ingest_flow_measured_rest.py", "ingest_flow_measured_tepco.py")
# Labels the loaders once wrote as a licence, until 2026-10-29: "government standard terms" and
# "each company's grid information disclosure". Written as escapes.
OLD_LABELS = ("\u653f\u5e9c\u6a19\u6e96", "\u7cfb\u7d71\u60c5\u5831\u516c\u958b")


@pytest.mark.parametrize("name", LOADERS)
def test_a_loader_writes_the_declared_licence_and_no_licence_of_its_own(name):
    """Fails if a loader writes a licence that is not the declaration's (the Lead, 2026-10-29)."""
    src = (ROOT / "dt" / "ingest" / name).read_text(encoding="utf-8")
    inserts = re.findall(r"INSERT INTO metadata\.source_catalog.*?ON CONFLICT[^;]*", src, re.S)
    assert len(inserts) == 1, name
    ins = inserts[0]
    cols = [c.strip() for c in ins[ins.index("(") + 1:ins.index(")")].split(",")]
    # the licence is bound (#345): the column takes %(licence)s, and the loader passes the declaration's text to it
    assert "license" in cols and "%(licence)s" in ins and "license=EXCLUDED.license" in ins, name
    assert re.search(r"\blicence=lic\b", src), name
    assigned = re.findall(r"^\s*lic\s*=(.*)$", src, re.M)
    assert assigned and all(a.strip().startswith("_decl.licence(_decl.load(),") for a in assigned), name
    assert not any(label in ins for label in OLD_LABELS), name


# ---- files fetched again from the publisher -------------------------------------------------------
def test_every_reprovenanced_file_is_held_with_the_bytes_the_publisher_sent_again():
    declared = fd.load()
    r = declared["reprovenanced"]
    assert r["fetched_again"] == "2026-10-29" and "not loaded" in r["note"]
    sys.path.insert(0, str(ROOT / "governance"))
    import check_flow_sources as cfs
    manifest = cfs.load_manifest_files()
    still = {f["path"] for f in declared["unprovenanced"]["files"]}
    assert len(r["files"]) == 6
    for f in r["files"]:
        assert f["path"] in manifest and manifest[f["path"]][1] == f["sha256"], f["path"]
        assert f["path"] not in still and f["url"].startswith("https://"), f["path"]
        assert f["url"].rsplit("/", 1)[-1] in f["path"] and re.fullmatch(TERMS_READ, f["retrieved_at"]), f["path"]


def test_a_block_held_in_a_directory_named_for_a_span_of_years_is_an_archive_and_no_other_is():
    declared = fd.load()
    spans = {(s["utility"], s["fiscal_year"]) for s in declared["sources"] if fd.spans_years(s)}
    assert {u for u, _ in spans} == {"CHUGOKU", "HOKKAIDO"}
    assert ("CHUGOKU", 2018) in spans and ("CHUGOKU", 2025) not in spans         # FY2025 is its own year's files
    assert all(re.fullmatch(r".*/fy\d{4}-fy\d{4}", s["fetch_dir"]) for s in declared["sources"] if fd.spans_years(s))
    assert not fd.spans_years(None)                                              # FY2024: the loader's own files, no block
    assert not fd.spans_years({"fetch_dir": "chugoku/raw/fy2025"})
    assert fd.spans_years({"fetch_dir": "hokkaido/raw/fy2021-fy2025"})



# ---- declared date corrections (the Lead's ruling, 2026-10-30) ----------------------------------------------------------
def _ts(*a):
    import datetime
    return datetime.datetime(*a)


def _block(**entry):
    e = dict(file="a.csv", **{"from": "2022/1/1 0:00"}, to="2022/3/31 23:00", shift_years=1, rows=2, evidence="e",
             validator_ruling="accepted, 2026-10-30")
    e.update(entry)
    return {"utility": "SHIKOKU", "fiscal_year": 2022, "files": [{"filename": "a.csv"}, {"filename": "b.csv"}],
            "date_corrections": [e]}


def test_shikokus_fy2022_declares_its_five_misdated_files_and_994824_rows_with_the_validators_ruling():
    s = fd.source(fd.load(), "SHIKOKU", 2022)
    c = fd.date_corrections(s)
    assert sorted(c) == ["line_chouryu_ehime_2022.csv", "line_chouryu_kochi_2022.csv", "line_chouryu_tokushima_202212-03.csv",
                         "tr_chouryu_ehime_2022.csv", "tr_chouryu_kochi_2022.csv"]
    assert {f: e["rows"] for f, e in c.items()} == {
        "line_chouryu_ehime_2022.csv": 453600, "line_chouryu_kochi_2022.csv": 265680,
        "line_chouryu_tokushima_202212-03.csv": 265680, "tr_chouryu_ehime_2022.csv": 8640, "tr_chouryu_kochi_2022.csv": 1224}
    assert sum(e["rows"] for e in c.values()) == 994824
    assert all(e["shift_years"] == 1 and e["to"] == "2022/3/31 23:00" for e in c.values())
    assert all("1.06 MW" in e["evidence"] and "2.08 MW" in e["evidence"] and "1.35 MW" in e["evidence"]
               and "line_chouryu_kagawa_2022.csv" in e["evidence"] for e in c.values())
    accepted, on_structure = ("accepted, 2026-10-30, values and file names agree",
                              "accepted on structure, 2026-10-30; value continuity not testable")
    assert {f: e["validator_ruling"] for f, e in c.items()} == {
        "line_chouryu_ehime_2022.csv": accepted, "line_chouryu_kochi_2022.csv": accepted,
        "line_chouryu_tokushima_202212-03.csv": accepted, "tr_chouryu_ehime_2022.csv": on_structure,
        "tr_chouryu_kochi_2022.csv": on_structure}
    fd.require_corrections_ruled(s)                                      # ruled; the year's own hold still stands
    assert s.get("hold")
    # no other block declares a correction but Kyushu FY2023's (below)
    assert [(x["utility"], x["fiscal_year"]) for x in fd.load()["sources"] if x.get("date_corrections")] == [
        ("SHIKOKU", 2022), ("KYUSHU", 2023)]


def test_kyushus_fy2023_declares_its_misdated_january_and_february_with_the_validators_ruling():
    """td_cY5dWLDa.csv dates 2024-01-01 0:00 to 2024-02-28 21:00 as 2023: 1,414 hours x 390 lines (the Lead's ruling (b),
    2026-10-30), accepted by the Validator the same day. The year's hold was lifted by the Lead's GO of 2026-11-01, so the
    correction now applies to a load."""
    s = fd.source(fd.load(), "KYUSHU", 2023)
    c = fd.date_corrections(s)
    assert list(c) == ["td_cY5dWLDa.csv"]
    e = c["td_cY5dWLDa.csv"]
    assert (e["from"], e["to"], e["shift_years"], e["rows"]) == ("2023/1/1 0:00", "2023/2/28 21:00", 1, 1414 * 390)
    assert all(x in e["evidence"] for x in ("1.04 MW", "2.36 MW", "2.85 MW", "3.7%", "336 hours", "td_Ey9tYLVG.csv"))
    assert e["validator_ruling"] == ("accepted, 2026-10-30, values and the same year's substation file agree; "
                                     "not a copy of FY2022 (chance-level equality at every offset)")
    fd.require_corrections_ruled(s)                                      # accepted, so files_for lets the load run
    assert not s.get("hold") and "66e1a2c0" in s["load_authority"]


def test_a_correction_moves_only_its_files_rows_in_range_and_the_publishers_label_is_the_stored_time_less_the_shift():
    parsed = [("line", 1, "1", "n", None, None, "", [(_ts(2022, 12, 31, 23), 1.0), (_ts(2022, 1, 1, 0), 2.0),
                                                     (_ts(2022, 1, 1, 1), 3.0)])]
    out, moved = fd.correct_dates(_block(), "a.csv", parsed)
    assert moved == 2
    assert out[0][:7] == parsed[0][:7]
    assert out[0][7] == [(_ts(2022, 12, 31, 23), 1.0), (_ts(2023, 1, 1, 0), 2.0), (_ts(2023, 1, 1, 1), 3.0)]
    lo, hi = _ts(2023, 1, 1), _ts(2023, 3, 31, 23)                       # the shifted range
    back = [(t.replace(year=t.year - 1) if lo <= t <= hi else t, v) for t, v in out[0][7]]
    assert back == parsed[0][7]                                          # lossless: the raw labels come back exactly
    assert fd.correct_dates(_block(), "b.csv", parsed) == (parsed, 0)    # a file without an entry is untouched


def test_a_correction_whose_row_count_differs_or_that_would_hide_a_label_is_refused():
    parsed = [("line", 1, "1", "n", None, None, "", [(_ts(2022, 1, 1, 0), 2.0)])]
    with pytest.raises(SystemExit, match="declared 2"):
        fd.correct_dates(_block(), "a.csv", parsed)
    clash = [("line", 1, "1", "n", None, None, "", [(_ts(2022, 1, 1, 0), 2.0), (_ts(2023, 1, 1, 0), 9.0)])]
    with pytest.raises(SystemExit, match="would hide a label"):
        fd.correct_dates(_block(rows=1), "a.csv", clash)
    # the Validator's condition: after the shift, each corrected column is hourly, with no gap and no repeat
    gap = [("line", 1, "1", "n", None, None, "", [(_ts(2022, 12, 31, 22), 1.0), (_ts(2022, 1, 1, 0), 2.0)])]
    with pytest.raises(SystemExit, match="not hourly"):
        fd.correct_dates(_block(rows=1), "a.csv", gap)


def test_a_correction_entry_that_is_incomplete_misplaced_or_backwards_is_refused():
    for bad, msg in ((dict(evidence=""), "fields missing"), (dict(file="c.csv"), "not a declared file"),
                     (dict(shift_years=0), "non-zero"), (dict(to="2021/12/31 23:00"), "is after"),
                     (dict(**{"from": "2022-01-01 00:00"}), "as the publisher writes it")):
        with pytest.raises(SystemExit, match=msg):
            fd.date_corrections(_block(**bad))
    with pytest.raises(SystemExit, match="fields missing .'validator_ruling'."):
        fd.require_corrections_ruled(_block(validator_ruling=""))      # no ruling at all
    for ruling in ("pending", "rejected, 2026-10-31", "ruled 2026-10-30", "not accepted"):
        with pytest.raises(SystemExit, match="not accepted by the Validator"):
            fd.require_corrections_ruled(_block(validator_ruling=ruling))
    fd.require_corrections_ruled(_block())                               # an accepted entry passes
    fd.require_corrections_ruled(_block(validator_ruling="Accepted on structure, 2026-10-30"))


def _corrected_year(tmp_path, ruling):
    d = tmp_path / "data" / "shikoku" / "raw" / "fy2022"
    d.mkdir(parents=True, exist_ok=True)
    for n in ("a.csv", "b.csv"):
        (d / n).write_text("1")
    block = dict(_block(validator_ruling=ruling), fetch_dir="shikoku/raw/fy2022", official_page="https://p")
    ledger = _ledger(tmp_path, [{"utility": "SHIKOKU", "fiscal_year": "2022", "filename": n,
                                 "retrieved_at": "2026-10-29T12:26:26+09:00"} for n in ("a.csv", "b.csv")])
    return {"sources": [block]}, ledger


def test_a_year_whose_date_correction_is_pending_or_rejected_is_refused_by_files_for(tmp_path):
    """The ruling is recorded word for word; files_for loads the year only when every correction's ruling begins
    "accepted", so a rejection written down as it was given never lets correct_dates re-date the rows."""
    for ruling in ("pending", "rejected, 2026-10-31, the values do not continue"):
        declared, ledger = _corrected_year(tmp_path, ruling)
        with pytest.raises(SystemExit, match="not accepted by the Validator"):
            fd.files_for("SHIKOKU", 2022, [], declared=declared, root=tmp_path, ledger=ledger)
    declared, ledger = _corrected_year(tmp_path, "accepted, 2026-10-30")
    paths, block, _ = fd.files_for("SHIKOKU", 2022, [], declared=declared, root=tmp_path, ledger=ledger)
    assert [pathlib.Path(p).name for p in paths] == ["a.csv", "b.csv"] and block is declared["sources"][0]


def test_correct_dates_itself_refuses_a_correction_the_validator_has_not_accepted():
    parsed = [("line", 1, "1", "n", 66, None, "", [(_ts(2022, 1, 1, 0), 1.0), (_ts(2022, 1, 1, 1), 2.0)])]
    with pytest.raises(SystemExit, match="not accepted by the Validator: 'rejected, 2026-10-31'"):
        fd.correct_dates(_block(validator_ruling="rejected, 2026-10-31"), "a.csv", parsed)
