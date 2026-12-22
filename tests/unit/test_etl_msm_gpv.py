"""dt/ingest/etl_msm_gpv.py downloads nothing: RISH's robots.txt disallows /arch, and standing order SO-1 does not
cover a disallowed path (the lead assistant, 2026-10-29). It reads held files only, and never deletes one. No
network, no database."""
import datetime as dt
import pathlib
import re
import sys
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = (ROOT / "dt" / "ingest" / "etl_msm_gpv.py").read_text(encoding="utf-8")


def test_the_script_holds_no_way_to_fetch():
    assert not re.search(r"urlretrieve|urlopen|requests\.|http\.client|urllib\.request", SRC)
    assert "SO-1" in SRC and "docs/charter/standing_orders.md" in SRC


def test_the_script_never_deletes_a_held_file():
    assert ".unlink(" not in SRC and "os.remove" not in SRC and "shutil.rmtree" not in SRC


@pytest.fixture()
def etl(tmp_path, monkeypatch):
    pytest.importorskip("pandas")
    sys.path.insert(0, str(ROOT))
    from dt.ingest import etl_msm_gpv
    monkeypatch.setattr(etl_msm_gpv, "GRIB_DIR", tmp_path)
    monkeypatch.setattr(urllib.request, "urlretrieve",
                        lambda *a, **k: pytest.fail("etl_msm_gpv tried to download"))
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("etl_msm_gpv tried to open a URL"))
    return etl_msm_gpv


def test_a_file_that_is_not_held_stops_the_run_with_the_reason(etl):
    t = dt.datetime(2024, 8, 15, 0)
    with pytest.raises(RuntimeError, match="SO-1") as e:
        etl._download(t)
    assert etl._fname(t) in str(e.value) and "/arch/" in str(e.value)


def test_a_held_file_is_read_where_it_is(etl, tmp_path):
    t = dt.datetime(2024, 8, 15, 0)
    held = tmp_path / etl._fname(t)
    held.write_bytes(b"\0" * 1_000_001)
    assert etl._download(t) == held and held.exists()


# ---- held_years: the release watcher's `held` rule for MSM (#1581) ----------------------------------------------------------------------

def _land(etl, folder, fy, size=1_000_001):
    """Every initial time of fiscal year `fy` as a sparse file of `size` bytes; the paths, in order."""
    paths = []
    for y, m in etl.fiscal_months(fy):
        for _, utc in etl._iter_inits(y, m):
            p = folder / etl._fname(utc)
            with open(p, "wb") as f:
                f.truncate(size)
            paths.append(p)
    return paths


def test_a_fiscal_year_is_held_only_with_every_initial_time_over_the_size_test(etl, tmp_path):
    paths = _land(etl, tmp_path, 2025)
    assert len(paths) == 365 * 8 and etl.held_years(tmp_path) == [2025]
    assert etl._fname(etl._iter_inits(2025, 4).__next__()[1]) == "Z__C_RJTD_20250331150000_MSM_GPV_Rjp_Lsurf_FH00-15_grib2.bin"
    paths[1000].unlink()                                                                      # one file missing: not held
    assert etl.held_years(tmp_path) == []
    _land(etl, tmp_path, 2025)
    with open(paths[-1], "wb") as f:                                                          # the last one under the size test: not held
        f.truncate(etl.HELD_BYTES)
    assert etl.held_years(tmp_path) == []
    assert etl.held_years(tmp_path / "absent") == []


def test_a_leap_fiscal_year_needs_366_days(etl, tmp_path):
    paths = _land(etl, tmp_path, 2027)                                                        # April 2027 to March 2028: 29 February
    assert len(paths) == 366 * 8 and etl.held_years(tmp_path) == [2027]
    leap = [p for p in paths if "_20280229" in p.name][0]
    leap.unlink()
    assert etl.held_years(tmp_path) == []


def test_the_listing_is_the_callers_and_a_year_loaded_again_inserts_nothing_new(etl, tmp_path):
    _land(etl, tmp_path, 2025)
    seen = []
    assert etl.held_years(pathlib.Path("/nowhere"), listing=lambda f: seen.append(f) or list(tmp_path.iterdir())) == [2025]
    assert seen == [pathlib.Path("/nowhere")]
    assert etl.insert_sql(["(1,'2025-04-01 00:00:00',280.0,0.0)"]).rstrip().endswith("ON CONFLICT DO NOTHING;")   # a re-announced year is safe
