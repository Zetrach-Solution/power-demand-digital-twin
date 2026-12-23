"""The area supply-demand records' `held` rule and year resolution (dt/ingest/ingest_area_jukyu.py, #1666): no database, no file read.

A fiscal year is held when every area 01 to 10 has its twelve monthly files, eria_jukyu_<YYYYMM>_<NN>.csv, with or without a <utility>_
prefix, in a flat listing of data/_area_jukyu/ (tests/fixtures/area_supply/listing.txt, names only). Named with areas and no file, the
loader takes each area's twelve held files of the year, and refuses a missing month by name before any database call.
"""

import pathlib

import pytest

from dt.ingest import ingest_area_jukyu as jukyu
from dt.ingest import release_check as rc

FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "area_supply" / "listing.txt"
NAMES = FIXTURE.read_text(encoding="utf-8").split()
RULE = "dt.ingest.ingest_area_jukyu:held_years"


def _listing(names):
    return lambda folder: [pathlib.Path(folder) / n for n in names]


def test_the_fixture_holds_all_120_fy2025_files_prefixed_and_verbatim():
    fy2025 = [n for n in NAMES if (m := jukyu.PUBLISHED.fullmatch(n)) and m.group(1) in jukyu.fiscal_months(2025)]
    assert len(fy2025) == 120
    assert any(n.startswith("eria_jukyu_") for n in fy2025) and any(n.startswith("kyushu_") for n in fy2025)


def test_fy2025_is_held_and_fy2024_is_not_in_a_flat_listing():
    assert jukyu.held_years(listing=_listing(NAMES)) == [2025]


def test_one_month_of_one_area_missing_holds_no_year():
    assert jukyu.held_years(listing=_listing([n for n in NAMES if n != "chugoku_eria_jukyu_202511_07.csv"])) == []
    assert jukyu.held_years(listing=_listing([n for n in NAMES if n != "eria_jukyu_202603_10.csv"])) == []


def test_one_area_with_its_twelve_months_is_held_for_itself_while_an_area_lacking_one_is_not():
    """#1764: a utility's year is its own area's twelve months, whatever the other nine hold."""
    names = [n for n in NAMES if n != "kyushu_eria_jukyu_202508_09.csv"]
    assert jukyu.held_years(listing=_listing(names), utility="HOKKAIDO") == [2025]
    assert jukyu.held_years(listing=_listing(names), utility="tepco") == [2025]                 # any case
    assert jukyu.held_years(listing=_listing(names), utility="KYUSHU") == []
    assert jukyu.held_years(listing=_listing(names)) == []                                       # with no utility, all ten as before
    only = [n for n in NAMES if n.endswith("_01.csv")]                                           # Hokkaido's files alone
    assert jukyu.held_years(listing=_listing(only), utility="HOKKAIDO") == [2025] and jukyu.held_years(listing=_listing(only)) == []
    rows = [{"inventory": "area_supply", "family": "area_supply", "utility": u, "page": "data/_area_jukyu",
             "release": {"held": RULE, "utilities": ["HOKKAIDO", "KYUSHU"]}, "held": 2024, "problem": None} for u in ("HOKKAIDO", "KYUSHU")]
    hokkaido, kyushu = rc.check(rows, get=lambda url: pytest.fail(f"a held row made a request: {url}"), listing=_listing(names))
    assert (hokkaido["status"], hokkaido["fiscal_year"], hokkaido["utility"]) == (rc.FOUND, 2025, "HOKKAIDO")
    assert (kyushu["status"], kyushu["fiscal_year"], kyushu["utility"]) == (rc.NO_MATCH, None, "KYUSHU")


def test_a_name_is_matched_whole():
    assert jukyu.PUBLISHED.fullmatch("kyushu_eria_jukyu_202504_09.csv")
    assert jukyu.PUBLISHED.fullmatch("eria_jukyu_202504_09.csv")
    for name in ("eria_jukyu_202504_09.csv.part", "eria_jukyu_2025_09.csv", "Kyushu_eria_jukyu_202504_09.csv"):
        assert not jukyu.PUBLISHED.fullmatch(name), name


def test_the_release_watcher_finds_fy2025_with_no_request():
    row = {"inventory": "area_supply", "family": "area_supply", "utility": None, "page": "not recorded",
           "release": {"held": RULE}, "held": 2024, "problem": None}

    def never(url):
        raise AssertionError(f"a held row made a request: {url}")

    [got] = rc.check([row], get=never, listing=_listing(NAMES))
    assert got["status"] == rc.FOUND and got["fiscal_year"] == 2025 and got["family"] == "area_supply"
    assert got["page"] == "data/_area_jukyu"


@pytest.fixture
def no_database(monkeypatch):
    monkeypatch.setattr(jukyu._db, "psql", lambda *a, **k: pytest.fail("the database was called"))


def test_a_year_named_with_an_area_resolves_its_twelve_files(monkeypatch):
    read, scripts = [], []

    def parse(path):
        read.append(path.name)
        return [(f"{path.name[-13:-9]}-{path.name[-9:-7]}-01 00:00:00", "1.0", "", "0.0")]

    class Out:
        stdout, stderr = b"COMMIT", b""

    monkeypatch.setattr(jukyu._db, "psql", lambda *a, **k: scripts.append(k["input"].decode()) or Out())
    assert jukyu.main(["--fiscal-year", "2025", "KYUSHU"], listing=_listing(NAMES), read=parse) == 0
    assert read == [f"kyushu_eria_jukyu_{ym}_09.csv" for ym in jukyu.fiscal_months(2025)]
    [script] = scripts
    assert "area_code=9 AND ts >= '2025-04-01' AND ts < '2026-04-01'" in script


def test_a_missing_month_is_named_and_nothing_is_read_or_run(no_database):
    names = [n for n in NAMES if n != "kyushu_eria_jukyu_202508_09.csv"]
    with pytest.raises(SystemExit) as e:
        jukyu.main(["--fiscal-year", "2025", "tohoku", "KYUSHU"], listing=_listing(names),
                   read=lambda path: pytest.fail("a file was read"))
    assert "kyushu (area 09) lacks 2025-08" in str(e.value.code) and "tohoku" not in str(e.value.code)


def test_files_a_person_names_are_still_taken_as_they_are(no_database, tmp_path):
    gone = str(tmp_path / "tepco_area-2025.csv")
    with pytest.raises(SystemExit) as e:
        jukyu.main(["--fiscal-year", "2025", "tepco", gone], listing=lambda folder: pytest.fail("the folder was listed"))
    assert "required input missing" in str(e.value.code) and gone in str(e.value.code)
