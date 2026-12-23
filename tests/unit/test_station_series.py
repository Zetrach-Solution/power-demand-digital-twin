"""The series of the register stations as the publication database stores them (dt/publish/station_series.py). dbt's stg_pub__station_series applies this
rule (#1613); its parity with the retired loader and the merge are tests/unit/test_pub_station_series.py's."""
import hashlib
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_series as ss  # noqa: E402

FY = 2024                                                                       # the fixtures' year


def t(en):
    return {"en": en, "ja": en}


NOTES = {"stations": {
    "TEPCO/t1": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e1"], "station_name": "Tokyo A", "tier_code": "T1_measured"},
    "TEPCO/t2": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e3"], "station_name": "Tokyo B", "tier_code": "T3_proxy"},
    "KANSAI/k1": {"tier": t("y"), "series": "shared", "flag": t("norm2 key collision"), "engine_ids": ["e2"], "shared_with_count": 1, "shared_with": ["Beta"], "station_name": "Alpha"},
    "KANSAI/k2": {"tier": t("y"), "series": "not_available", "flag": t("norm2 key collision"), "engine_ids": ["e2"], "station_name": "Beta"},
    "KANSAI/k3": {"tier": t("y"), "series": "own", "flag": None, "engine_ids": ["a", "b"]},
}}


def block(base, year=FY):
    """A station file: net, gross, pv, each a ramp of one float16 value per hour of the year."""
    ramp = np.arange(fiscal_year_hours(year), dtype=np.float64) / 100.0
    return np.stack([ramp + base, ramp + 2 * base, ramp * 0 + base / 10]).astype("<f2").tobytes()


def manifest_of(files, year=FY):
    return {"fiscal_year": year, "files": {n: {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)} for n, b in files.items()}}


FILES = {he.station_path("TEPCO", "e1"): block(1.0), he.station_path("TEPCO", "e3"): block(2.0), he.station_path("KANSAI", "e2"): block(3.0)}
MANIFEST = manifest_of(FILES)


def fetch(path):
    return FILES[path]


def test_a_row_exists_exactly_where_the_card_draws_a_line_in_byte_order_of_the_key():
    rows = ss.plan(NOTES, MANIFEST, fetch)
    assert [r["key"] for r in rows] == ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"]              # k2 (not available) and k3 (two series, never summed) have none
    assert [r["key"] for r in ss.plan(NOTES, MANIFEST, fetch)] == [r["key"] for r in rows]


def test_the_three_runs_are_the_file_split_into_17520_bytes_each_and_the_means_are_of_the_float16_values():
    row = next(r for r in ss.plan(NOTES, MANIFEST, fetch) if r["key"] == "TEPCO/t1")
    data = FILES[he.station_path("TEPCO", "e1")]
    assert (row["net"], row["gross"], row["pv"]) == (data[:17520], data[17520:35040], data[35040:]) and len(row["net"]) == 17520
    assert row["md5"] == hashlib.md5(data).hexdigest()
    assert row["mean_net"] == float(np.float32(np.frombuffer(row["net"], dtype="<f2").astype(np.float64).mean()))
    assert abs(row["mean_pv"] - 0.1) < 1e-3


def test_an_fy2027_export_splits_into_runs_of_8784_hours_and_a_file_of_another_year_stops():
    files = {p: block(i + 1.0, 2027) for i, p in enumerate(FILES)}
    rows = ss.plan(NOTES, manifest_of(files, 2027), files.__getitem__)
    assert [r["key"] for r in rows] == ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] and all(len(r[v]) == 2 * 8784 for r in rows for v in ("net", "gross", "pv"))
    with pytest.raises(ss.SeriesStop, match="has 52560 bytes, expected 52704"):
        ss.plan(NOTES, {**MANIFEST, "fiscal_year": 2027}, fetch)                            # FY2024's files under an FY2027 manifest


@pytest.mark.parametrize("year", [None, "2024", 2024.0])
def test_a_manifest_without_a_fiscal_year_stops(year):
    manifest = {"files": MANIFEST["files"]} if year is None else {**MANIFEST, "fiscal_year": year}
    with pytest.raises(ss.SeriesStop, match="records no fiscal_year"):
        ss.plan(NOTES, manifest, fetch)


def test_a_file_the_manifest_does_not_list_or_that_does_not_match_it_or_is_not_finite_stops():
    with pytest.raises(SystemExit, match="not in the export's manifest"):
        ss.plan(NOTES, {**MANIFEST, "files": {}}, fetch)
    with pytest.raises(SystemExit, match="does not match the manifest sha256"):
        ss.plan(NOTES, {**MANIFEST, "files": {n: {**e, "sha256": "0" * 64} for n, e in MANIFEST["files"].items()}}, fetch)
    with pytest.raises(SystemExit, match="bytes, expected"):
        ss.plan(NOTES, MANIFEST, lambda p: FILES[p][:-2])
    bad = bytearray(FILES[he.station_path("TEPCO", "e1")])
    bad[0:2] = np.array([np.inf], dtype="<f2").tobytes()
    manifest = manifest_of({**FILES, he.station_path("TEPCO", "e1"): bytes(bad)})
    with pytest.raises(SystemExit, match="not finite"):
        ss.plan(NOTES, manifest, lambda p: bytes(bad) if p == he.station_path("TEPCO", "e1") else FILES[p])
