"""grid-0.2.0 slice 1: the station-major writer and its stop rules. No database: the reader is exercised by the live slot only."""
import json

import numpy as np
import pytest

from dt.core.fiscal_calendar import fiscal_year_hours
from dt.db.client import ESTIMATES_SCHEMA as E  # named once: the naming registry retires it
from dt.publish import hourly_export as he

RUN = "stage2_pvaware_fy2024_kansai"
FY = 2024                                     # the fixtures' year, every recorded build's
HOURS, BLOCK = fiscal_year_hours(FY), he.block_bytes(FY)


def _vals(seed=0, hours=HOURS):
    rng = np.random.default_rng(seed)
    return np.round(rng.uniform(-5, 50, (hours, 3)), 3)


def test_one_station_is_one_file_of_52560_bytes_and_reads_back_within_float16_tolerance():
    v = _vals()
    files = he.station_files([("KANSAI", "s1", v)], FY)
    path = he.station_path("KANSAI", "s1")
    assert path == "kansai/7331.f16" and list(files) == [path] and len(files[path]) == BLOCK == 52560
    back = he.read_station(lambda p: files[p], "KANSAI", "s1", FY, he.sha256(files[path]))
    assert back.shape == (3, HOURS)
    assert np.allclose(back, v.T, rtol=1e-3, atol=0.05)           # three significant figures: display, not recomputation


def test_paths_are_sorted_and_the_input_order_does_not_change_a_byte():
    a, b, c = ("KANSAI", "s2", _vals(1)), ("KANSAI", "s1", _vals(2)), ("CHUBU", "s9", _vals(3))
    f1, f2 = he.station_files([a, b, c], FY), he.station_files([c, a, b], FY)
    assert f1 == f2 and list(f1) == [he.station_path("CHUBU", "s9"), he.station_path("KANSAI", "s1"), he.station_path("KANSAI", "s2")]
    assert np.allclose(he.read_station(f1.__getitem__, "KANSAI", "s1", FY), _vals(2).T, rtol=1e-3, atol=0.05)


def test_a_file_that_does_not_match_the_manifest_hash_or_has_the_wrong_size_is_refused():
    files = he.station_files([("KANSAI", "s1", _vals())], FY)
    with pytest.raises(he.ExportStop, match="manifest hash"):
        he.read_station(lambda p: files[p], "KANSAI", "s1", FY, "0" * 64)
    with pytest.raises(he.ExportStop, match="bytes, expected"):
        he.read_station(lambda p: files[p][:-2], "KANSAI", "s1", FY)
    with pytest.raises(he.ExportStop, match="bytes, expected"):
        he.read_station(lambda p: files[p], "KANSAI", "s1", 2027)                # an FY2024 file read as FY2027's


@pytest.mark.parametrize("name", ["福光", "長野", "CB_GF-4003", "0658", "../x", "a/b", ".hidden", "s 1", "a" + chr(92) + "b", "é"])  # cjk-ok: data
def test_any_station_id_is_a_safe_distinct_file_name_that_decodes_back(name):
    path = he.station_path("KANSAI", name)
    assert path.startswith("kansai/") and path.endswith(".f16") and path[len("kansai/"):-4].isalnum() and path.isascii()
    assert he.decode_path(path) == ("KANSAI", name)
    assert len({he.station_path("KANSAI", n) for n in ("福光", "長野", "0658", "CB_GF-4003")}) == 4  # cjk-ok: data


def test_an_empty_id_or_a_bad_area_code_stops():
    with pytest.raises(he.ExportStop, match="empty"):
        he.station_path("KANSAI", "")
    for bad in ("kansai", "../x", "KAN SAI", ""):
        with pytest.raises(he.ExportStop, match="area code"):
            he.station_path(bad, "s1")


@pytest.mark.parametrize("bad", [np.zeros((8759, 3)), np.zeros((HOURS, 2)), np.zeros((HOURS + 24, 3))])
def test_a_station_that_is_not_the_years_hours_by_three_stops(bad):
    with pytest.raises(he.ExportStop, match="shape"):
        he.station_block(bad, FY)


def test_nan_infinity_and_float16_overflow_stop():
    for value, text in ((np.nan, "NaN"), (np.inf, "NaN"), (70000.0, "overflows")):
        v = _vals()
        v[10, 1] = value
        with pytest.raises(he.ExportStop, match=text):
            he.station_block(v, FY)


def test_a_duplicate_station_stops():
    with pytest.raises(he.ExportStop, match="twice"):
        he.station_files([("KANSAI", "s1", _vals()), ("KANSAI", "s1", _vals(1))], FY)


def test_the_run_id_check_names_what_is_wrong():
    he.check_runs({"KANSAI": {RUN}}, {RUN})                                                       # the good case passes
    with pytest.raises(he.ExportStop, match="not in the allow-list"):
        he.check_runs({"KANSAI": {"trial_0913_okinawa"}}, {RUN})                                  # a trial run
    with pytest.raises(he.ExportStop, match="exactly one"):
        he.check_runs({"KANSAI": {RUN, RUN + "_b"}}, {RUN, RUN + "_b"})                           # two runs, even both allowed
    with pytest.raises(he.ExportStop, match="empty"):
        he.check_runs({"KANSAI": {RUN}}, set())                                                   # no list means no export, not "allow all"


def test_the_year_is_the_allowed_runs_own_and_runs_of_two_years_or_none_are_refused():
    assert he.check_year([2027]) == 2027 and he.check_year(iter([2024, 2024])) == 2024
    with pytest.raises(he.ExportStop, match=r"2 fiscal years \(\[2024, 2025\]\)"):
        he.check_year([2025, 2024])
    with pytest.raises(he.ExportStop, match="0 fiscal years"):
        he.check_year([])


def test_the_year_is_read_from_the_allowed_runs_rows(monkeypatch):
    from dt import db
    seen = []
    monkeypatch.setattr(db, "rows", lambda sql, params=None: seen.append((sql, params)) or [(2027,)])
    assert he.run_year({"r2", "r1"}) == 2027
    assert seen == [(f"SELECT DISTINCT fiscal_year FROM {E}.estimated_demand WHERE run_id = ANY(%s)", [["r1", "r2"]])]
    monkeypatch.setattr(db, "rows", lambda sql, params=None: [(2024,), (2027,)])
    with pytest.raises(he.ExportStop, match="2 fiscal years"):
        he.run_year({"r1", "r2"})


def test_the_manifest_has_hashes_no_timestamp_and_the_disclosure_marker():
    path = he.station_path("KANSAI", "福光")  # cjk-ok: data
    files = he.station_files([("KANSAI", "福光", _vals())], FY)  # cjk-ok: data
    m = he.manifest(files, {RUN}, "abc", "src", "f" * 64, FY)
    assert m["tier_notes_sha256"] == "f" * 64
    with pytest.raises(he.ExportStop, match="sha256 of the tier notes"):
        he.manifest(files, {RUN}, "abc", "src", "", FY)
    assert m["files"][path] == {"sha256": he.sha256(files[path]), "bytes": BLOCK}
    assert m["stations"][path] == {"utility": "KANSAI", "station_id": "福光"}                      # the plain id is kept beside the path; cjk-ok: data
    assert m["disclosure"] == {"grain": "station_hourly", "audience": "internal"} and m["run_ids"] == [RUN]
    assert m == he.manifest(files, {RUN}, "abc", "src", "f" * 64, FY)                              # deterministic
    assert not any("time" in k or "date" in k for k in m)
    assert m["estimate"] == "estimate: unreleased, after estimate-0.6.5"
    assert "estimate-0.6.5" not in m["estimate"].replace("after estimate-0.6.5", "")                  # never claimed as the version
    assert "release" not in m                                                                         # a release name is the Lead's to give, not the export's
    assert he.manifest_year(m) == FY


def test_an_fy2024_export_is_byte_identical_to_the_one_the_constants_wrote():
    """The year's fields as FISCAL_YEAR = 2024 wrote them, and the whole manifest and file of a fixed station pinned by their sha256 (the
    digests main's constants gave for the same input, compared once when the constants were removed, #1924)."""
    files = he.station_files([("KANSAI", "s1", _vals())], FY)
    m = he.manifest(files, {RUN}, "abc", "src", "f" * 64, FY)
    assert (m["fiscal_year"], m["hours"], m["block_bytes"]) == (2024, 8760, 52560)
    assert m["layout"] == ("one file per station-year at <utility lower>/<hex of the UTF-8 station id>.f16; three runs (net, gross, pv) of 8760 "
                           "little-endian float16, MW")
    text = json.dumps(m, indent=1, sort_keys=True) + "\n"
    assert he.sha256(files["kansai/7331.f16"]) == "4b4fb0b0610abd0388ae2fd66dd8c87b6acbc0dd2de972defc166c14a41a89d0"
    assert he.sha256(text.encode("utf-8")) == "ca1d28145018b401e740398a329798eb6c2201622f11ae8e8d41289b8a968364"


def test_a_two_station_fy2027_export_holds_8784_hours_and_reads_back():
    files = he.station_files([("KANSAI", "s1", _vals(1, 8784)), ("TEPCO", "s2", _vals(2, 8784))], 2027)
    m = he.manifest(files, {RUN}, "abc", "src", "f" * 64, 2027)
    assert (m["fiscal_year"], m["hours"], m["block_bytes"]) == (2027, 8784, 8784 * 3 * 2) and "of 8784 little-endian" in m["layout"]
    assert all(e["bytes"] == 8784 * 3 * 2 for e in m["files"].values())
    assert he.read_station(files.__getitem__, "TEPCO", "s2", he.manifest_year(m)).shape == (3, 8784)
    assert len(he.typical_block(np.ones(8784), 2027)) == he.TYPICAL_BYTES
    with pytest.raises(he.ExportStop, match="shape"):
        he.station_block(_vals(), 2027)                                                   # FY2024's hours are not FY2027's


@pytest.mark.parametrize("m", [{}, {"fiscal_year": None}, {"fiscal_year": "2024"}, {"fiscal_year": True}, None])
def test_a_manifest_without_a_fiscal_year_stops(m):
    with pytest.raises(he.ExportStop, match="records no fiscal_year"):
        he.manifest_year(m)


CHANGELOG = """# Changelog: estimate

## [Unreleased]

### Run ids
Consumers read these run ids and stop on any other:

| area | run id |
|---|---|
""" + "".join(f"| {a} | `stage2_pvaware_fy2024_{a.lower()}` |\n" for a in
              ("HOKKAIDO", "TOHOKU", "TEPCO", "CHUBU", "HOKURIKU", "KANSAI", "CHUGOKU", "SHIKOKU", "KYUSHU", "OKINAWA")) + """
### Baseline
`estimate-0.6.5`, held in the frozen database.

## [estimate-0.6.5] - never released
"""


def test_the_allow_list_is_read_from_the_changelog_table_and_stops_unless_it_has_ten_areas():
    ids = he.run_ids_from_changelog(CHANGELOG)
    assert len(ids) == 10 and ids["KANSAI"] == "stage2_pvaware_fy2024_kansai" and "estimate-0.6.5" not in ids.values()
    with pytest.raises(he.ExportStop, match="no '### Run ids'"):
        he.run_ids_from_changelog("## [Unreleased]\nnothing")
    with pytest.raises(he.ExportStop, match="expected ten"):
        he.run_ids_from_changelog(CHANGELOG.replace("| OKINAWA | `stage2_pvaware_fy2024_okinawa` |\n", ""))
    with pytest.raises(he.ExportStop, match="twice"):
        he.run_ids_from_changelog(CHANGELOG.replace("### Baseline", "| KANSAI | `x` |\n\n### Baseline"))


def test_read_allow_list_takes_the_changelog_or_a_plain_file(tmp_path):
    md = tmp_path / "estimate.md"
    md.write_text(CHANGELOG, encoding="utf-8")
    txt = tmp_path / "runs.txt"
    txt.write_text("# note\nrun_a\n\nrun_b\n", encoding="utf-8")
    assert len(he.read_allow_list(md)) == 10 and he.read_allow_list(txt) == {"run_a", "run_b"}


def test_typical_days_are_the_means_of_each_month_day_type_and_hour():
    import datetime
    start = datetime.datetime(2024, 4, 1)
    ts = [start + datetime.timedelta(hours=h) for h in range(HOURS)]
    x = np.array([t.hour + (100.0 if t.weekday() >= 5 else 0.0) + t.month for t in ts])        # known structure
    d = he.typical_days(x, FY)
    assert d.shape == (12, 2, 24) and d.dtype == np.float32
    for m in range(12):
        month = (m + 3) % 12 + 1                                                                  # April first
        for h in range(24):
            assert d[m, 0, h] == pytest.approx(h + month) and d[m, 1, h] == pytest.approx(h + month + 100)
    assert datetime.datetime(2024, 4, 1).weekday() == 0 and ts[-1] == datetime.datetime(2025, 3, 31, 23)


def test_the_typical_block_is_1152_bytes_and_a_wrong_length_or_overflow_stops():
    assert len(he.typical_block(np.ones(HOURS), FY)) == he.TYPICAL_BYTES == 1152
    with pytest.raises(he.ExportStop, match="shape"):
        he.typical_days(np.ones(8759), FY)
    with pytest.raises(he.ExportStop, match="overflows"):
        he.typical_block(np.full(HOURS, 70000.0), FY)


def test_the_typical_table_follows_the_cards_order_and_stops_on_a_missing_series():
    from dt.publish import station_card as sc
    notes = {"stations": {"TEPCO/t1": {"series": "own", "engine_ids": ["e1"]}, "KANSAI/k1": {"series": "shared", "engine_ids": ["e2"]},
                          "KANSAI/k2": {"series": "not_available", "engine_ids": ["e2"]}}}
    a, b = np.full(HOURS, 3.0), np.full(HOURS, 5.0)
    table = he.typical_table(notes, {("TEPCO", "e1"): a, ("KANSAI", "e2"): b}, FY)
    assert sc.typical_keys(notes) == ["KANSAI/k1", "TEPCO/t1"] and len(table) == 2 * he.TYPICAL_BYTES
    assert table[:he.TYPICAL_BYTES] == he.typical_block(b, FY) and table[he.TYPICAL_BYTES:] == he.typical_block(a, FY)
    with pytest.raises(he.ExportStop, match="no net series for TEPCO/e1"):
        he.typical_table(notes, {("KANSAI", "e2"): b}, FY)


def test_the_validators_notes_can_never_be_written_to_the_served_folder():
    he.check_served_names([he.station_path("KANSAI", "福光"), "manifest.json"])  # cjk-ok: data
    for bad in ("tier_notes.json", "kansai/Tier_Notes.json", "x/answer_key.csv", "tier_code.txt"):
        with pytest.raises(he.ExportStop, match="never be in the served folder"):
            he.check_served_names([bad])


def test_every_engine_id_the_notes_name_must_have_a_file():
    files = he.station_files([("KANSAI", "福光", _vals()), ("KANSAI", "長野", _vals(1))], FY)  # cjk-ok: data
    notes = {"stations": {"KANSAI/a": {"engine_ids": ["福光"]}, "KANSAI/b": {"engine_ids": ["長野"]}}}  # cjk-ok: data
    he.check_notes_cover(notes, files)
    notes["stations"]["KANSAI/c"] = {"engine_ids": ["missing1", "missing2"]}
    with pytest.raises(he.ExportStop, match="2 engine ids named in tier_notes.json have no series file"):
        he.check_notes_cover(notes, files)
    he.check_notes_cover({"stations": {"KANSAI/d": {}}}, files)            # a station with no engine ids needs no file here


def test_main_refuses_without_a_database_name_on_a_nonempty_folder_and_without_the_notes_file(tmp_path, monkeypatch):
    runs = tmp_path / "runs.txt"
    runs.write_text("# the record\n" + RUN + "\n", encoding="utf-8")
    notes = tmp_path / "tier_notes.json"
    monkeypatch.delenv("DT_DB_CONTAINER", raising=False)
    with pytest.raises(he.ExportStop, match="DT_DB_CONTAINER"):
        he.main(["--run-ids", str(runs), "--tier-notes", str(notes), "--out", str(tmp_path / "o")])
    full = tmp_path / "full"
    full.mkdir()
    (full / "x").write_text("x")
    with pytest.raises(he.ExportStop, match="not empty"):
        he.main(["--run-ids", str(runs), "--tier-notes", str(notes), "--out", str(full)])
    monkeypatch.setenv("DT_DB_CONTAINER", "no_such_db_this_must_stop_before_it_is_used")
    with pytest.raises(he.ExportStop, match="does not exist; there is no fallback"):
        he.main(["--run-ids", str(runs), "--tier-notes", str(notes), "--out", str(tmp_path / "o2")])
    assert not (tmp_path / "o2").exists()                                    # nothing was written


def test_a_station_line_from_the_database_parses_to_hours_by_three_and_a_short_series_stops():
    n = ",".join(["1.5"] * HOURS)
    sid, a = he.parse_station_line(f"A|B|{n}|{n}|{n}", FY)          # an id may hold the separator
    assert sid == "A|B" and a.shape == (HOURS, 3) and a.dtype == np.float32
    with pytest.raises(he.ExportStop, match="NULL"):
        he.parse_station_line(f"x|1,2|{n}|{n}", FY)
    with pytest.raises(he.ExportStop, match="expected 8784"):
        he.parse_station_line(f"x|{n}|{n}|{n}", 2027)
