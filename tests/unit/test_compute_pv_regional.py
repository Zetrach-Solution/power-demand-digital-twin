"""The potential-PV builder (dt/foundation/pv_potential.py, IWA-83, #1522), on fixed data.

The live proof is the check mode against the estimates schema's pv_regional_gen (FY2024: 87,600 values, byte for
byte). These tests pin the steps that proof depends on, so a change to one of them fails here before it moves a
number; build FY2024 on the parity fixture that the builder's predecessor produced (tests/fixtures/pv_potential_fy2024);
and drive any other year, the refusal of a month with no weather and the guard on a stored year. No database: the
builder reads through an injected `read`, and dt.db's writers are replaced.
"""
import hashlib
import importlib
import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import dt.foundation.pv_potential as g  # noqa: E402
from dt import db  # noqa: E402

FIXTURE = REPO / "tests" / "fixtures" / "pv_potential_fy2024"
EXPECTED_SHA = "ae3967e0c5c74422a6993d38bdf5f700fa95ba7de3a51d192f2464ec4226c2eb"  # expected.csv, as recorded

# The JIS unit curve on 18 fixed hours. Each row: air temperature (deg C), GHI (W/m2), latitude, longitude, day of year,
# hour (JST). The first ten cover every branch: night, twilight (i0h < 10), the 85-degree cosz floor, the three Erbs kt
# bands and high GHI. The last eight are earlier fixed hours.
JIS_HOURS = [
    (10.0, 0.0, 35.68, 139.77, 172.0, 1.0),  # night
    (2.0, 3.0, 43.06, 141.35, 355.0, 22.0),  # night, stray GHI
    (-3.0, 4.0, 43.06, 141.35, 355.0, 8.0),  # twilight, cosz below the 85-degree floor
    (8.0, 30.0, 35.68, 139.77, 80.0, 7.0),  # low sun
    (25.0, 45.0, 26.21, 127.68, 172.0, 20.0),  # sun just set
    (15.0, 60.0, 35.68, 139.77, 172.0, 12.0),  # overcast, kt <= 0.22
    (20.0, 450.0, 35.68, 139.77, 172.0, 12.0),  # mid kt
    (30.0, 1050.0, 35.68, 139.77, 172.0, 12.0),  # clear, kt > 0.80
    (28.0, 980.0, 26.21, 127.68, 172.0, 13.0),  # high GHI, low latitude
    (1.0, 520.0, 43.06, 141.35, 355.0, 12.0),  # winter noon, kt > 0.80
    (5.2, 0.0, 36.89, 129.02, 259.0, 18.0),  # a
    (-7.9, 595.8, 42.65, 133.68, 282.0, 6.0),  # b
    (20.2, 490.1, 35.46, 130.43, 167.0, 12.0),  # c
    (4.8, 564.7, 44.14, 139.22, 51.0, 14.0),  # d
    (6.5, 694.6, 40.29, 135.36, 258.0, 14.0),  # e
    (1.9, 399.1, 27.29, 128.5, 310.0, 6.0),  # f
    (32.6, 530.1, 33.0, 134.98, 324.0, 8.0),  # g
    (9.5, 425.4, 24.63, 140.55, 16.0, 8.0),  # h
]
JIS_WS10 = [0.0, 1.5, 3.0, 6.0, 12.0, 2.0] * 3  # wind at 10 m (m/s) for the annex-3 wind method
# What the pre-migration legacy/pv_etl_pvunit.py's jis_unit returned for them: key (beta, c, azimuth, mount for the wind
# method or '-'). Derived from that file as it stood at 411f1ba3 (its last version on main; git show
# 411f1ba3:legacy/pv_etl_pvunit.py), calling jis_unit on these hours for each key; the generator's copy matched it bit for
# bit on all 108 values when it left main. Pinned so a change to the copy fails here.
JIS_PINNED = {
    (21.8, 21.5, 'dispersed', '-'): [
        0.0, 0.002431171612152664, 0.00333131341923974,
        0.02382611615281044, 0.032915836657439926, 0.04581117433792126,
        0.324348921155099, 0.6835908520035741, 0.6316487330261866,
        0.5551319221991348, 0.0, 0.4779452230513439,
        0.351637893395114, 0.530877796425115, 0.5665071098880725,
        0.3126452368217782, 0.5706355283586947, 0.4552925524724569,
    ],
    (21.8, 21.5, 'south', '-'): [
        0.0, 0.002431171612152664, 0.0033404515630552616,
        0.023738114285825222, 0.032915836657439926, 0.04581772047022731,
        0.3253513609022001, 0.7007479327572149, 0.6352427907066631,
        0.6665358912817924, 0.0, 0.4779452230513439,
        0.35316391665143976, 0.6091457498047617, 0.6090112616970437,
        0.3126452368217782, 0.6597270923703922, 0.5298779980497063,
    ],
    (20.0, 18.4, 'dispersed', '-'): [
        0.0, 0.0024424783355276474, 0.0033442603805537755,
        0.02392129032223533, 0.033087429631718276, 0.046057960263610614,
        0.32787563722001273, 0.6986610917263808, 0.6459550441966385,
        0.5511304977956152, 0.0, 0.4836033729446799,
        0.35570123510942026, 0.5306863065393469, 0.5718331573982994,
        0.3156371969081067, 0.5584108280921198, 0.4471994636002651,
    ],
    (20.0, 18.4, 'south', '-'): [
        0.0, 0.0024424783355276474, 0.0033528715120265686,
        0.023850914733818684, 0.033087429631718276, 0.046063998306636635,
        0.32881056542289705, 0.7150384903066844, 0.649366833479984,
        0.6564017160195127, 0.0, 0.4836033729446799,
        0.3571262618347849, 0.6044807902708077, 0.6119002725918429,
        0.3156371969081067, 0.6490880733989601, 0.5207939664220217,
    ],
    (21.8, 21.5, 'dispersed', 'rack'): [
        0.0, 0.002450610802352061, 0.003357534708982046,
        0.024021043132078302, 0.033242002950776166, 0.046076016746092484,
        0.3100588284378016, 0.6413806194270124, 0.6144897593005518,
        0.5571607469965058, 0.0, 0.46888489032079084,
        0.33439059286683737, 0.5137502638389484, 0.5567057308956215,
        0.3144466653288502, 0.5874040093431844, 0.44560990692731633,
    ],
    (21.8, 21.5, 'dispersed', 'roof'): [
        0.0, 0.0024505886008637065, 0.0033575385704798237,
        0.024022898008323267, 0.03324736720781185, 0.046071425872139526,
        0.30745229043052247, 0.6386085574050027, 0.6147086945572723,
        0.5582345640830527, 0.0, 0.468432251108915,
        0.33129752235275495, 0.5125229779900023, 0.5568439925030219,
        0.31477038721549583, 0.589453693012683, 0.4451317915779313,
    ],
}


@pytest.mark.parametrize("key", sorted(JIS_PINNED))
def test_jis_unit_returns_the_pinned_values(key):
    beta, cc, az, mount = key
    cols = [np.array(c) for c in zip(*JIS_HOURS, strict=True)]
    kw = {"az": az} if mount == "-" else {"ws10": np.array(JIS_WS10), "mount": mount}
    got = g.jis_unit(*cols, beta, cc, **kw)
    np.testing.assert_allclose(got, JIS_PINNED[key], rtol=1e-12, atol=0)


def test_county_names_are_stripped_for_the_centroid_match():
    assert g.norm_nogun("福島県西白河郡西郷村") == "福島県西郷村"  # cjk-ok: data
    assert g.norm_nogun("東京都 千代田区") == "東京都千代田区"  # cjk-ok: data


def _cap(rows):
    return pd.DataFrame(rows, columns=["muni", "utility"] + list(g.COLK.values()))


def test_an_unmatched_municipality_takes_its_prefecture_mean_and_the_nearest_point():
    # The prefecture pattern needs two or three characters before the prefecture suffix, as real names have.
    cap = _cap([["AB県甲市", "X", 1, 0, 0, 0], ["AB県乙市", "X", 2, 0, 0, 0], ["AB県丙町", "X", 4, 0, 0, 0]])  # cjk-ok: data
    cen = pd.DataFrame({"muni": ["AB県甲市", "AB県乙市"], "lat": [35.0, 36.0], "lon": [139.0, 139.0]})  # cjk-ok: data
    pts = pd.DataFrame({"cite": [7, 8, 9], "lat": [35.0, 35.5, 36.0], "lon": [139.0, 139.0, 139.0]})
    gp, n_miss = g.assign(cap, cen, pts)
    assert n_miss == 1
    got = dict(zip(gp["cite"], gp["ac_lt10_kw"], strict=True))
    assert got == {7: 1, 8: 4, 9: 2}         # the third town falls back to (35.5, 139.0), nearest to point 8


def _piv(values):
    idx = pd.Index(["2024-08-01 11:00:00", "2024-08-01 12:00:00", "2024-08-01 13:00:00"])
    return {"roof": pd.DataFrame({7: values}, index=idx), "rack": pd.DataFrame({7: [v / 2 for v in values]}, index=idx)}


def test_an_area_series_applies_the_overload_ratio_and_clips_at_ac():
    gp = pd.DataFrame({"utility": ["X"], "cite": [7], "ac_lt10_kw": [1000.0], "ac_10_50_kw": [0.0],
                       "ac_50_2000_kw": [2000.0], "ac_ge2000_kw": [0.0]})
    rows, skipped = g.area_series(gp, _piv([0.0, 0.5, 2.0]))
    assert skipped == []
    # lt10: min(1000*1.080*roof, 1000); 50-2000: min(2000*1.196*rack, 2000); kW -> MW, one decimal
    exp = [round((min(1080 * r, 1000) + min(2392 * r / 2, 2000)) / 1000, 1) for r in (0.0, 0.5, 2.0)]
    assert [v for _, _, v in rows] == exp


def test_an_area_below_99_percent_weather_coverage_is_skipped_not_underestimated():
    gp = pd.DataFrame({"utility": ["X", "X"], "cite": [7, 99], "ac_lt10_kw": [100.0, 2.0],
                       "ac_10_50_kw": [0.0, 0.0], "ac_50_2000_kw": [0.0, 0.0], "ac_ge2000_kw": [0.0, 0.0]})
    rows, skipped = g.area_series(gp, _piv([1.0, 1.0, 1.0]))   # point 99 has no weather: 98% covered
    assert rows == [] and skipped == ["X"]


def test_the_canonical_form_is_sorted_with_one_decimal():
    rows = [("TEPCO", "2024-04-01 01:00:00", 2.0), ("CHUBU", "2024-04-01 00:00:00", 10.25)]
    assert g.canonical_csv(rows) == b"CHUBU,2024-04-01 00:00:00,10.2\nTEPCO,2024-04-01 01:00:00,2.0\n"


def test_importing_the_builder_touches_nothing(monkeypatch):
    monkeypatch.setattr(db, "psql", lambda *a, **k: pytest.fail("database at import"))
    monkeypatch.setattr(db, "text", lambda *a, **k: pytest.fail("database at import"))
    monkeypatch.setattr(db, "frame", lambda *a, **k: pytest.fail("database at import"))
    sys.modules.pop("dt.foundation.pv_potential", None)
    assert callable(importlib.import_module("dt.foundation.pv_potential").main)


# ── The builder on fixture inputs, through an injected read ──
def _text(name):
    return pd.read_csv(FIXTURE / name, dtype=str)


# The fixture's FY2024 weather, generated here so that every input stays in the reviewed diff (#1522). Each weather point has a
# temperature offset (K) and an hourly GHI step (W/m2); each month has a temperature offset (K). Every point has weather on the
# 1st and the 15th of each month: the temperature rises 0.35 K an hour from 274.55 K plus both offsets, and the GHI is a triangle
# peaking at noon, 0.5 above step x hours from sunrise, zero at night. These are the rows the recorded expected.csv was built from.
WX_POINTS = {"101": (0.0, 100.7), "102": (0.4, 97.3), "103": (0.8, 99.0), "1101": (0.0, 97.3), "1102": (0.4, 99.0), "1103": (0.8, 100.7)}
WX_MONTHS = {4: 0, 5: 2, 6: 4, 7: 6, 8: 8, 9: 6, 10: 4, 11: 2, 12: 0, 1: -6, 2: -4, 3: -2}


def _fy2024_weather():
    rows = []
    for month, dt_month in WX_MONTHS.items():
        for cite, (dt_point, step) in WX_POINTS.items():
            for day in (1, 15):
                for hour in range(24):
                    sun = max(0, 6 - abs(hour - 12))
                    rows.append((cite, f"{2024 + (month < 4)}-{month:02d}-{day:02d} {hour:02d}:00:00",
                                 f"{274.55 + dt_point + dt_month + 0.35 * hour:.2f}", f"{step * sun + 0.5 if sun else 0.0:.1f}"))
    return pd.DataFrame(rows, columns=["cite", "dt", "tmp_k", "dswrf"])


def _weather(fiscal_year, full=False):
    """Weather for every point the fixture has weather for, in `fiscal_year`: the fixture's hours moved to that year (its 1st and
    15th of each month), or every hour of the year (`full`)."""
    wx = _fy2024_weather()
    if not full:
        shift = fiscal_year - 2024
        wx["dt"] = [f"{int(s[:4]) + shift}{s[4:]}" for s in wx["dt"]]
        return wx
    hours = pd.date_range(f"{fiscal_year}-04-01", f"{fiscal_year + 1}-04-01", freq="h", inclusive="left")
    frames = []
    for cite in sorted(wx["cite"].unique(), key=int):
        sun = np.maximum(0, 6 - np.abs(hours.hour - 12))
        frames.append(pd.DataFrame({
            "cite": cite, "dt": hours.strftime("%Y-%m-%d %H:%M:%S"),
            "tmp_k": [f"{280 + h * 0.3:.2f}" for h in hours.hour], "dswrf": [f"{97.3 * s:.1f}" for s in sun],
        }))
    return pd.concat(frames, ignore_index=True)


def _reader(weather, stored=None, seen=None):
    """A `read` serving the fixture's capacity, centroids and points, `weather`, and `stored` as the table's rows."""
    def read(sql, names, params=None):
        text = db.bind(sql, params)
        if seen is not None:
            seen.append(text)
        if "pv1_fit_muni_capacity" in text:
            df = _text("capacity.csv")
        elif "msm_site" in text:
            df = _text("sites.csv")
        elif "admin_city_simplified" in text:
            df = _text("centroids.csv")
        elif "msm_weather" in text:
            lo, hi, need = params
            w = weather
            df = w[(w["dt"] >= lo) & (w["dt"] < hi) & w["cite"].astype(int).isin(need)]
            df = df.assign(_c=df["cite"].astype(int)).sort_values(["_c", "dt"], kind="stable").drop(columns="_c")
        elif "pv_regional_gen" in text:
            df = stored if stored is not None else pd.DataFrame(columns=names, dtype=str)
        else:
            raise AssertionError(text)
        df = df.reset_index(drop=True)
        df.columns = list(names)
        return df
    return read


def test_fy2024_on_the_fixture_gives_the_recorded_bytes():
    expected = (FIXTURE / "expected.csv").read_bytes()
    assert hashlib.sha256(expected).hexdigest() == EXPECTED_SHA     # the fixture itself has not moved
    rows, (n_cap, h_cap) = g.build(2024, read=_reader(_fy2024_weather()), log=lambda s: None)
    assert g.canonical_csv(rows) == expected
    assert n_cap == 8 and len(h_cap) == 64


def test_the_capacity_and_the_estimates_schema_are_named_once():
    seen = []
    g.build(2024, read=_reader(_fy2024_weather(), seen=seen), log=lambda s: None)
    assert f'"{g.ESTIMATES_SCHEMA}"."pv1_fit_muni_capacity"' in seen[0]
    assert sum("msm_weather" in s for s in seen) == 12
    assert "datetime>='2024-04-01'" in seen[3] and "datetime<'2025-04-01'" in seen[-1]


def test_another_year_builds_from_its_own_months():
    rows, _ = g.build(2025, read=_reader(_weather(2025)), log=lambda s: None)
    ts = sorted({t for _u, t, _v in rows})
    assert ts[0].startswith("2025-04-01") and ts[-1].startswith("2026-03-15")
    assert {u for u, _t, _v in rows} == {"TEPCO", "TOHOKU"}       # KANSAI's capacity sits on a point with no weather
    assert len(rows) == 2 * 12 * 2 * 24


def test_a_leap_year_has_8784_hours_per_area():
    rows, _ = g.build(2027, read=_reader(_weather(2027, full=True)), log=lambda s: None)
    per_area = pd.Series([u for u, _t, _v in rows]).value_counts().to_dict()
    assert per_area == {"TEPCO": 8784, "TOHOKU": 8784}


def test_a_month_with_no_weather_is_refused_and_named():
    wx = _weather(2025)
    wx = wx[~wx["dt"].str.startswith(("2025-07", "2026-02"))]
    with pytest.raises(SystemExit) as e:
        g.build(2025, read=_reader(wx), log=lambda s: None)
    assert "FY2025" in str(e.value.code) and "2025-07, 2026-02" in str(e.value.code)


def test_the_months_of_a_fiscal_year():
    assert g.months(2027) == [(2027, m) for m in range(4, 13)] + [(2028, m) for m in range(1, 4)]


# ── main: check mode, --apply and the guard on a stored year ──
def _stored(csv_bytes):
    lines = [line.split(",") for line in csv_bytes.decode().splitlines()]
    return pd.DataFrame(lines, columns=["utility", "ts", "mw"], dtype=str)


@pytest.fixture
def wired(monkeypatch):
    """main on the fixture: dt.db.frame serves it, and every write is recorded instead of sent."""
    state = {"stored": None, "writes": []}

    def frame(sql, names, num=(), options=None, *, params=None):
        return _reader(_fy2024_weather(), stored=state["stored"])(sql, names, params=params)

    def copy_from_csv(target, path):
        body = pathlib.Path(path).read_text(encoding="utf-8")
        state["writes"].append(("copy", db.bind(target), body))
        state["stored"] = _stored("".join(line.rsplit(",", 1)[0] + "\n" for line in body.splitlines()).encode())
        return "COPY"

    monkeypatch.setattr(db, "frame", frame)
    monkeypatch.setattr(db, "copy_from_csv", copy_from_csv)
    monkeypatch.setattr(db, "execute", lambda sql, params=None: state["writes"].append(("execute", db.bind(sql, params))) or "INSERT 0 1")
    from dt.db import lock
    monkeypatch.setattr(lock, "acquire_for_process", lambda tool: state["writes"].append(("lock", tool)))
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    return state


def test_the_year_is_required(wired):
    with pytest.raises(SystemExit):
        g.main([])
    assert wired["writes"] == []


def test_apply_refuses_without_allow_db_write(wired, monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE")
    with pytest.raises(SystemExit) as e:
        g.main(["--fiscal-year", "2024", "--apply"])
    assert "ALLOW_DB_WRITE" in str(e.value.code) and wired["writes"] == []


def test_check_mode_writes_nothing_and_fails_on_an_empty_year(wired):
    assert g.main(["--fiscal-year", "2024"]) == 1
    assert wired["writes"] == []


def test_apply_writes_an_empty_year_with_its_log_row(wired):
    assert g.main(["--fiscal-year", "2024", "--apply"]) == 0
    (lock_call, copy, log) = wired["writes"]
    assert lock_call == ("lock", "pv_potential")
    assert copy[1] == f'"{g.ESTIMATES_SCHEMA}"."pv_regional_gen" ("utility", "ts", "pv_potential_mw", "fy")'
    expected = (FIXTURE / "expected.csv").read_text(encoding="utf-8")
    assert copy[2] == "".join(f"{line},FY2024\n" for line in expected.splitlines())
    assert "canonical.correction_log" in log[1] and "(FY2024)" in log[1] and "capacity table 8 rows, sha256 " in log[1]


def test_an_equal_stored_year_writes_nothing(wired):
    wired["stored"] = _stored((FIXTURE / "expected.csv").read_bytes())
    assert g.main(["--fiscal-year", "2024", "--apply"]) == 0
    assert wired["writes"] == []


def test_a_differing_stored_year_fails_with_its_areas_and_writes_nothing(wired):
    stored = _stored((FIXTURE / "expected.csv").read_bytes())
    stored.loc[stored.index[stored["utility"] == "TOHOKU"][12], "mw"] = "999.9"
    wired["stored"] = stored
    with pytest.raises(SystemExit) as e:
        g.main(["--fiscal-year", "2024", "--apply"])
    assert "differs from the rebuild in TOHOKU;" in str(e.value.code)
    assert wired["writes"] == []
