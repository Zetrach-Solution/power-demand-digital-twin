"""The official syscapa loaders (dt/ingest/ingest_official_syscapa.py, IWA-95), on small fixtures.

The fixtures copy the shape of the published files: cp932 text, a title line before
the header whose first cell contains the word for substation, eleven columns. The proof against the
live tables (all seven identical, 2026-09-12) is the module's check mode, not a test.
"""
import pathlib
import sys
import zipfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.ingest import ingest_official_syscapa as s  # noqa: E402

HEAD = "変電所No,変電所名,一次,二次,台数,設備,運用,-,予想潮流,空容量,空容量上位\n"  # cjk-ok: data


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("cp932"))


def test_hokkaido_parses_a_tr_file_and_names_the_section(tmp_path):
    write(tmp_path / "hokkaido/published/sys_capa_local07_Tr_202605_01.csv",
          "title line\n" + HEAD + "1,北七飯変電所(66/6.6kV),66,6.6,2,20,12,x,-1.5,7,8\n" + ",,,,,,,,,,\n")  # cjk-ok: data
    assert s.hokkaido(tmp_path) == [("L07", "1", "北七飯変電所", 66.0, 6.6, 2.0, 20.0, 12.0, -1.5, 7.0, 8.0)]  # cjk-ok: data


def test_hokuriku_strips_the_apostrophe_the_voltage_pair_and_has_one_available_column(tmp_path):
    write(tmp_path / "hokuriku/published/sys_capa_local01_tr_202606_05.csv",
          HEAD + "'TSS001,'境川第二 77/6kV,66,6.6,2,19,12,x,,7,99\n")  # cjk-ok: data
    assert s.hokuriku(tmp_path) == [("L01", "TSS001", "境川第二", 66.0, 6.6, 2.0, 19.0, 12.0, None, 7.0, None)]  # cjk-ok: data


def test_tohoku_strips_the_apostrophe(tmp_path):
    write(tmp_path / "tohoku/published/sys_capa_local01_tr_202607_02.csv",
          HEAD + "'101,'下北,154,66,2,190,114,x,-149,,\n")  # cjk-ok: data
    assert s.tohoku(tmp_path)[0][:3] == ("L01", "101", "下北")  # cjk-ok: data


def test_okinawa_reads_six_fixed_files_with_prefixes_and_one_without_capacity(tmp_path):
    for fn in ("con_res_map01_03", "con_res_map02_02", "con_res_map02_03", "con_res_map03_02", "con_res_map03_03"):
        write(tmp_path / f"okinawa/published/{fn}.csv", HEAD + "1 - 1,糸満変電所,66,6.6,2,28,28,x,12\n")  # cjk-ok: data
    write(tmp_path / "okinawa/published/con_res_map01_02.csv", HEAD + "1,中間変電所,132,66\n")  # cjk-ok: data
    rows = s.okinawa(tmp_path)
    assert [r[0] for r in rows] == ["M1", "M2T", "M2D", "M3", "M3T", "M1V"]
    assert rows[0] == ("M1", "1-1", "糸満変電所", 66.0, 6.6, 2.0, 28.0, 28.0, None, 12.0, None)  # cjk-ok: data
    assert rows[-1][5:8] == (None, None, None)


def test_kyushu_reads_the_zip_and_takes_the_district_from_the_member_name(tmp_path):
    z = tmp_path / "kyushu/published/kyuden_henatsuki_csv.zip"
    z.parent.mkdir(parents=True)
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("x/★1 門司_変圧器.csv", (HEAD + "1,門司変電所,220,66,2,555,356,x,-108,,\n").encode("cp932"))  # cjk-ok: data
    assert s.kyushu(tmp_path) == [("1", "1", "門司変電所", 220.0, 66.0, 2.0, 555.0, 356.0, -108.0, None, None)]  # cjk-ok: data


def test_chubu_recodes_member_names_and_skips_non_station_files(tmp_path):
    d = tmp_path / "chubu/published_official"
    d.mkdir(parents=True)
    for area in ("nagoya", "okazaki", "shizuoka", "mie", "gifu", "nagano"):
        with zipfile.ZipFile(d / f"{area}_ichiran.zip", "w") as f:
            # The parser expects a name that reads as the cp437 decoding of cp932 bytes, as
            # the utility's zips do. zipfile stores this one with its UTF-8 flag, so it reads
            # back as that same string, which is what the parser is given.
            f.writestr(zipfile.ZipInfo("変電所一覧.csv".encode("cp932").decode("cp437")),  # cjk-ok: data
                       (HEAD + "10,犬山変電所（１）,77,6.6,2,40,30,x,-5,20\n").encode("cp932"))  # cjk-ok: data
            f.writestr(zipfile.ZipInfo("送電線.csv".encode("cp932").decode("cp437")), HEAD.encode("cp932"))  # cjk-ok: data
    rows = s.chubu(tmp_path)
    assert len(rows) == 6 and rows[0] == ("NG", "10", "犬山変電所", 77.0, 6.6, 2.0, 40.0, 30.0, -5.0, 20.0, None)  # cjk-ok: data


def test_rendered_rows_tell_null_from_empty():
    rows = [("L01", "1", "名", 66.0, 6.6, None, 19.0, 12.0, -1.5, 7.0, None)]  # cjk-ok: data
    assert s.rendered(rows) == [f"L01\t1\t名\t66.0\t6.6\t{s.NULL}\t19.0\t12.0\t-1.5\t7.0\t{s.NULL}"]  # cjk-ok: data


# ── the must-fix: nothing empty or incomplete is ever called identical ─────────

GOOD = ["L01\t1\t名\t66.0\t6.6\t2.0\t19.0\t12.0\t-1.5\t7.0\t8.0"]  # cjk-ok: data


def test_verdict_identical_only_when_everything_matches():
    assert s.verdict(GOOD, GOOD, s.COLS, []) == (True, [])


def test_verdict_different_on_a_mismatch():
    same, reasons = s.verdict(GOOD, [GOOD[0].replace("19.0", "20.0")], s.COLS, [])
    assert not same and "only in the rebuild" in reasons[0]


def test_verdict_different_on_zero_against_zero():
    same, reasons = s.verdict([], [], s.COLS, [])
    assert not same and any("0 rows rebuilt" in r for r in reasons)


def test_verdict_different_on_missing_inputs_or_other_columns_or_a_moved_fingerprint():
    assert not s.verdict(GOOD, GOOD, s.COLS, ["3 of 24 published files found"])[0]
    assert not s.verdict(GOOD, GOOD, s.COLS[:-1], [])[0]
    assert s.verdict(GOOD, GOOD, s.COLS, [], {"rows": 1, "sha256": s.sha(GOOD)})[0]
    assert not s.verdict(GOOD, GOOD, s.COLS, [], {"rows": 2, "sha256": s.sha(GOOD)})[0]


def test_an_area_with_no_data_directory_reports_missing_files(tmp_path):
    for area in s.AREAS:
        probs = s.input_problems(area, tmp_path, [])
        assert any(f"0 of {s.EXPECTED_FILES[area]}" in p for p in probs) and any("no rows" in p for p in probs)


def test_rebuild_with_no_files_returns_no_rows_and_the_reason_without_raising(tmp_path):
    # The fixed-name parsers (chubu, kyushu, okinawa) would raise on the first missing file;
    # rebuild() counts first, so every area reports instead.
    for area in s.AREAS:
        rows, probs = s.rebuild(area, tmp_path)
        assert rows == [] and any(f"0 of {s.EXPECTED_FILES[area]}" in p for p in probs)


ROW = ("L01", "1", "名", 66.0, 6.6, 2.0, 19.0, 12.0, None, 7.0, None)  # cjk-ok: data


@pytest.fixture
def no_db(monkeypatch):
    """Record any attempt to reach the database; the refusals must come first."""
    calls = []
    from dt import db as _db
    monkeypatch.setattr(_db, "psql", lambda *a, **k: calls.append((a, k)))
    return calls


def test_apply_refuses_empty_or_incomplete_inputs_before_touching_the_database(monkeypatch, tmp_path, no_db):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    with pytest.raises(SystemExit) as e:
        s.apply({"tohoku": []}, data=tmp_path, ack_row_order=True)
    assert "refusing to write anything" in str(e.value) and "tohoku:" in str(e.value)
    assert no_db == []


def test_apply_refuses_without_allow_db_write(monkeypatch, no_db):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit):
        s.apply({"tohoku": [ROW]}, ack_row_order=True)
    assert no_db == []


def test_apply_is_refused_in_code_until_iwa_109_lands(monkeypatch, no_db):
    # A rule in a docstring is not a barrier. Even with ALLOW_DB_WRITE=1 and inputs
    # that pass, --apply stops unless the IWA-109 acknowledgement is given.
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(s, "apply_refusals", lambda *a, **k: [])
    with pytest.raises(SystemExit) as e:
        s.apply({"tohoku": [ROW]})
    assert "IWA-109" in str(e.value) and no_db == []
    monkeypatch.setattr(sys, "argv", ["ingest_official_syscapa", "--apply", "--area", "tohoku"])
    with pytest.raises(SystemExit):                        # the command line refuses before rebuilding
        s.main()
    assert no_db == []


def test_one_bad_area_stops_every_area_before_anything_is_written(monkeypatch, no_db):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(s, "input_problems", lambda area, data, rows: [] if area == "tohoku" else ["missing"])
    with pytest.raises(SystemExit) as e:
        s.apply({"tohoku": [ROW], "hokkaido": [ROW]}, ack_row_order=True, new_fingerprint=True)
    assert "hokkaido: missing" in str(e.value) and no_db == []


def test_a_rebuild_that_is_not_the_recorded_fingerprint_needs_a_deliberate_flag(monkeypatch, no_db):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(s, "input_problems", lambda area, data, rows: [])
    with pytest.raises(SystemExit) as e:
        s.apply({"tohoku": [ROW]}, ack_row_order=True)
    assert "not the recorded fingerprint" in str(e.value) and no_db == []
    s.apply({"tohoku": [ROW]}, ack_row_order=True, new_fingerprint=True)
    assert len(no_db) == 1                                  # one call, one transaction


def test_the_write_is_one_explicit_transaction_for_every_area():
    lines = s.write_script({"tohoku": [ROW], "hokkaido": [ROW]}).splitlines()
    assert lines[0] == "BEGIN;" and lines[-1] == "COMMIT;" and lines.count("BEGIN;") == 1
    assert "DELETE FROM public_data.tohoku_syscapa;" in lines and "DELETE FROM public_data.hokkaido_syscapa;" in lines
    assert lines.count("\\.") == 2 and not any("CREATE TABLE" in l for l in lines)


def test_an_extra_file_is_a_problem_and_nothing_is_parsed(tmp_path):
    for i in range(s.EXPECTED_FILES["tohoku"] + 1):
        write(tmp_path / f"tohoku/published/sys_capa_local{i:02d}_tr_202607_02.csv", HEAD + "'101,'下北,154,66,2,190,114,x,-149,,\n")  # cjk-ok: data
    rows, probs = s.rebuild("tohoku", tmp_path)
    assert rows == [] and any("8 published files found, 7 expected" in p for p in probs)


def test_an_input_that_is_not_in_the_manifest_or_differs_from_it_is_a_problem(tmp_path):
    write(tmp_path / "tohoku/published/sys_capa_local99_tr_209901_01.csv", HEAD)      # not in the manifest
    write(tmp_path / "tohoku/published/sys_capa_local01_tr_202607_02.csv", HEAD)      # in it, other bytes
    probs = s.file_problems("tohoku", tmp_path)
    assert any("sys_capa_local99_tr_209901_01.csv is not in data/MANIFEST.yaml" in p for p in probs)
    assert any("sys_capa_local01_tr_202607_02.csv differs from its sha256" in p for p in probs)


def test_the_manifest_lists_exactly_the_expected_files_for_each_area():
    import fnmatch
    man = s.manifest_files()
    globbed = {"hokkaido": "hokkaido/published/sys_capa_local*_Tr_*.csv",
               "hokuriku": "hokuriku/published/sys_capa_local*_tr_*.csv",
               "shikoku": "shikoku/published/sys_capa_local*_tr_*.csv",
               "tohoku": "tohoku/published/sys_capa_local*_tr_*.csv"}
    for area, pat in globbed.items():
        assert len(fnmatch.filter(man, pat)) == s.EXPECTED_FILES[area], area
    fixed = ([f"chubu/published_official/{a}_ichiran.zip" for a in s._CHUBU]
             + ["kyushu/published/kyuden_henatsuki_csv.zip"]
             + [f"okinawa/published/{fn}.csv" for fn, _, _ in s._OKINAWA])
    assert all(p in man for p in fixed)


def test_every_area_writes_its_own_table_literally():
    for area, (delete, copy) in s.WRITES.items():
        assert delete == f"DELETE FROM public_data.{area}_syscapa"
        assert copy.startswith(f"COPY public_data.{area}_syscapa FROM STDIN")
    assert set(s.WRITES) == set(s.PARSERS) == set(s.EXPECTED_FILES)


def test_the_data_directory_can_be_pointed_elsewhere(monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DATA_DIR", str(tmp_path))
    assert s.data_dir() == tmp_path


def test_every_table_the_loader_writes_is_declared_in_dbt_with_its_columns_in_order():
    """#1938: the loader's areas, with Chugoku's twin, are the declared <area>_syscapa sources, and each of the seven declares COLS in order,
    so a new area or column in the loader fails here until dbt/models/sources.yml declares it."""
    import yaml

    sources = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / "dbt" / "models" / "sources.yml").read_text(encoding="utf-8"))
    public = {t["name"]: t for src in sources["sources"] if src["name"] == "public_data" for t in src["tables"]}
    declared = {name.removesuffix("_syscapa") for name in public if name.endswith("_syscapa")}
    assert declared == {*s.AREAS, "chugoku"}
    for area in s.AREAS:
        assert [c["name"] for c in public[f"{area}_syscapa"]["columns"]] == s.COLS, area
