"""The substation load engine's stages, each on a small synthetic frame (packages/substation-load).

Japanese characters are built with chr(): a test file holds none (the language rule).
"""
import importlib.util

import numpy as np
import pandas as pd
import pytest
from sklearn.base import clone
from sklearn.exceptions import NotFittedError

from substation_load import (
    cli,
    config,
    inputs,
    level,
    line_flows,
    names,
    pv,
    registry,
    shape,
    supply_areas,
)
from substation_load.estimator import SubstationLoadEstimator

HOURS = inputs.hours(2024)

SUBSTATION = chr(0x5909) + chr(0x96FB) + chr(0x6240)          # the word "substation"
SMALL_KE, KE = chr(0x30F6), chr(0x30B1)
ARROW = chr(0x2192)


@pytest.fixture(scope="module")
def cfg():
    return config.load()


@pytest.fixture(scope="module")
def published():
    return config.published_calibration().calibration


def _level(cfg, published):
    """The level stage's parameters: the configured ones and a model version's learned ones."""
    return {**cfg.level.model_dump(), **published.model_dump()}


# ---- configuration ------------------------------------------------------------------------------

def test_the_packaged_parameter_file_validates_and_holds_no_learned_value(cfg):
    assert cfg.level.calibration_area_load_factor_decimals == 4
    assert cfg.shape.references == 5
    assert not set(config.Calibration.model_fields) & set(type(cfg.level).model_fields)   # learned values are a model version's
    assert cfg.balance.class1_ratio == (0.6, 1.4)
    assert config.default_path().read_bytes().isascii()       # Japanese patterns are \u escapes in TOML strings
    assert chr(0x4F4E) + chr(0x5727) in cfg.substation_list.distribution_voltage_pattern   # "low voltage"


def test_an_unknown_or_missing_constant_is_refused(cfg):
    data = cfg.model_dump()
    data["shape"]["extra_knob"] = 1
    with pytest.raises(ValueError):
        config.Constants.model_validate(data)
    del data["shape"]["extra_knob"], data["shape"]["references"]
    with pytest.raises(ValueError):
        config.Constants.model_validate(data)


def test_the_manuscripts_model_version_is_a_checked_in_artefact_with_provenance():
    pub = config.published_calibration()
    assert "84b97bf" in pub.provenance["source"] and "manuscript" in pub.provenance["source"]
    assert pub.calibration.calibration_area_load_factor == 0.3501 and pub.calibration.fit_substations == 1126
    assert config.published_calibration_path().read_bytes().isascii()


# ---- names ----------------------------------------------------------------------------------------

def test_substation_keys_fold_the_spellings_of_one_name():
    assert names.substation_key("12 Abc" + SUBSTATION) == "Abc"
    assert names.substation_key("Abc 77/6kV") == "Abc"
    assert names.substation_key("A" + SMALL_KE + "B") == "A" + KE + "B"
    assert names.substation_key(float("nan")) == "" and names.substation_key(None) == ""
    dot = chr(0x30FB)
    line = "Abc" + chr(0x7DDA)
    assert names.circuit_key(line + "1" + dot + "2L") == names.circuit_key(line + "1L,2L") == names.substation_key(line)


# ---- substation list ------------------------------------------------------------------------------

def test_the_list_keeps_distribution_substations_only(cfg):
    tables = pd.DataFrame({
        "utility": ["KANSAI"] * 5,
        "official_code": list("abcde"),
        "name": ["A", "B", "C", "D", "E"],
        "pri_kv": ["66kV"] * 5,
        "sec_kv": ["6.6kV", "66kV", "22kV", "22kV/6.6kV", "6.6kV"],
        "equip_mw": [20.0, 20.0, 20.0, 20.0, 200.0],
        "opcap_mw": [np.nan] * 5,
    })
    out = registry.distribution_substations(tables, cfg.substation_list.model_dump())
    # B is upstream (66 kV secondary), C an extra-high-voltage supply point, E above 150 MW
    assert out.substation.tolist() == ["A", "D"]


# ---- supply areas ---------------------------------------------------------------------------------

def test_cell_centres_follow_the_national_grid_code():
    lat, lon = supply_areas.cell_centres(np.array([53394611]))
    assert lat[0] == pytest.approx(35 + 40 / 60 + 30 / 3600 + 15 / 3600)   # Tokyo's first-level cell 5339
    assert lon[0] == pytest.approx(139 + 6 * 7.5 / 60 + 45 / 3600 + 22.5 / 3600)


def test_the_pv_hosting_bound_moves_the_excess_and_keeps_the_area_total():
    owners = pd.DataFrame({
        "utility": ["A"] * 3, "station_id": ["s1", "s2", "s3"],
        "lat": [35.0, 35.01, 35.5], "lon": [135.0, 135.01, 135.5],
        "capacity_mw": [1.0, 5.0, 5.0], "pv_res_kw": [3000.0, 0.0, 0.0], "pv_com_kw": [1000.0, 0.0, 0.0],
    })
    bounded, summary = supply_areas.bound_pv(owners)
    tot = (bounded.pv_res_kw + bounded.pv_com_kw).to_numpy()
    assert tot[0] == pytest.approx(1000.0) and tot[1] == pytest.approx(3000.0) and tot[2] == 0.0   # the nearest first
    assert tot.sum() == pytest.approx(4000.0)
    assert bounded.pv_res_kw.iloc[1] == pytest.approx(2250.0)                    # the giver's residential share travels
    assert summary.excess_mw.iloc[0] == pytest.approx(3.0) and summary.stranded_mw.iloc[0] == 0.0


# ---- nodal residuals ------------------------------------------------------------------------------

def _lines(rows):
    out = []
    for eq, direction, mw in rows:
        out.append(pd.DataFrame({"utility": "X", "equipment_id": eq, "equipment_no": eq, "equipment_name": "n",
                                 "flow_positive_dir": direction, "scope": "66kV/x", "hour": HOURS, "flow_mw": mw}))
    return pd.concat(out, ignore_index=True)


def test_a_residual_is_inflow_minus_measured_outflow_and_small_balances_drop(cfg):
    c = {**cfg.balance.model_dump(), **cfg.implementation.model_dump()}
    lines = _lines([("e1", "Src" + ARROW + "A", 10.0), ("e2", "A" + ARROW + "B", 4.0), ("e3", "Src" + ARROW + "C", 0.2)])
    R = line_flows.residuals_from_direction_labels(lines, c, HOURS)
    assert R["A"].mean() == pytest.approx(6.0) and R["B"].mean() == pytest.approx(4.0)
    assert R["Src"].mean() == pytest.approx(10.2)                  # an outflow-only node: its sign flipped
    assert "C" not in R.columns                                    # not above 0.5 MW
    covered = line_flows.covered_hours(R, ["A", "B"], c)
    assert covered.all() and len(covered) == 8760


# ---- the hour grid --------------------------------------------------------------------------------

def test_the_hour_grid_follows_the_fiscal_year():
    """#1510: FY2024's grid is the one the engine always had; FY2025 starts on 1 April 2025; FY2027 holds 29 February 2028."""
    assert inputs.hours(2024).equals(pd.date_range("2024-04-01", periods=8760, freq="h"))
    assert str(inputs.hours(2024).dtype) == "datetime64[us]"
    g = inputs.hours(2025)
    assert len(g) == 8760 and g[0] == pd.Timestamp("2025-04-01 00:00") and g[-1] == pd.Timestamp("2026-03-31 23:00")
    g = inputs.hours(2027)
    assert len(g) == 8784 and pd.Timestamp("2028-02-29 12:00") in g and g[-1] == pd.Timestamp("2028-03-31 23:00")
    assert inputs.fiscal_year_of(g) == 2027 and inputs.fiscal_year_of(HOURS[:24]) == 2024
    with pytest.raises(ValueError, match="fiscal years \\[2024, 2025\\]"):
        inputs.fiscal_year_of(pd.DatetimeIndex(["2025-03-31 23:00", "2025-04-01 00:00"]))


def test_a_fy2025_line_series_lands_on_the_fy2025_grid(cfg):
    c = {**cfg.balance.model_dump(), **cfg.implementation.model_dump()}
    grid = inputs.hours(2025)
    lines = _lines([("e1", "Src" + ARROW + "A", 10.0)]).assign(hour=lambda d: np.tile(grid, len(d) // len(grid)))
    R = line_flows.residuals_from_direction_labels(lines, c, grid)
    assert R.index.equals(grid) and R["A"].mean() == pytest.approx(10.0)
    assert "A" not in line_flows.residuals_from_direction_labels(lines, c, HOURS).columns   # no FY2025 hour is on FY2024's grid


# ---- level ----------------------------------------------------------------------------------------

def _frame(n=6, area="A"):
    rng = np.random.default_rng(1)
    return pd.DataFrame({
        "utility": area, "substation": [f"{area}{i}" for i in range(n)], "capacity_mw": rng.uniform(10, 40, n),
        "households": rng.uniform(1e3, 1e4, n), "manufacturing_employees": rng.uniform(1e2, 1e3, n),
        "tertiary_employees": rng.uniform(1e3, 5e3, n), "establishments": rng.uniform(50, 500, n),
        "pv_res_mw": rng.uniform(0, 2, n), "pv_mw": rng.uniform(0, 3, n),
    })


def test_area_load_factors_transfer_the_calibration_area_value(cfg, published):
    frame = pd.concat([_frame(area="TEPCO"), _frame(area="KANSAI")], ignore_index=True)
    agg = pd.DataFrame({"manufacturing_share": [0.2, 0.3], "households_per_mw": [300.0, 250.0]}, index=["TEPCO", "KANSAI"])
    lf = level.area_load_factors(frame, agg, _level(cfg, published), "TEPCO")
    assert lf["TEPCO"] == published.calibration_area_load_factor
    assert 0.2 < lf["KANSAI"] < 0.5


def test_modelled_levels_keep_the_area_total(cfg, published):
    frame = _frame()
    lev = level.modelled_levels(frame, pd.Series({"A": 0.33}), _level(cfg, published))
    assert (lev.capacity_mw * lev.load_factor).sum() == pytest.approx(0.33 * frame.capacity_mw.sum(), rel=1e-12)
    assert lev.has_covariates.all()


def test_the_load_factor_fit_recovers_known_coefficients():
    rng = np.random.default_rng(7)
    n, phi = 200, 0.148
    s = pd.DataFrame({"substation": [f"s{i}" for i in range(n)], "capacity_mw": rng.uniform(10, 50, n),
                      "households": rng.uniform(1e3, 3e4, n), "manufacturing_employees": rng.uniform(1e2, 5e3, n),
                      "tertiary_employees": rng.uniform(1e3, 2e4, n), "establishments": rng.uniform(1e2, 2e3, n),
                      "pv_res_mw": rng.uniform(0, 1, n), "pv_mw": rng.uniform(0, 2, n)})
    emp = s.manufacturing_employees + s.tertiary_employees
    ln_lam = -3.0 + 0.25 * np.log(s.households / s.capacity_mw) + 0.2 * np.log(emp / s.establishments)
    s["metered_mw"] = np.exp(ln_lam) * s.capacity_mw - phi * s.pv_res_mw
    m = level.fit_load_factor_model(s, phi)
    assert (m["beta0"], m["beta1"], m["beta2"]) == pytest.approx((-3.0, 0.25, 0.2), abs=1e-9)
    assert m["r_squared"] == pytest.approx(1.0) and m["fit_substations"] == n


# ---- shape and PV ---------------------------------------------------------------------------------

def test_transferred_shapes_have_unit_mean_and_five_references(cfg):
    n = 8
    keys = [f"k{i}" for i in range(n)]
    cov = pd.DataFrame({"households": np.arange(1, n + 1) * 100.0, "manufacturing_employees": 50.0,
                        "tertiary_employees": np.arange(1, n + 1) * 30.0, "pv_mw": 0.5}, index=keys)
    L = pd.Series(5.0, index=keys)
    t = np.arange(len(HOURS))
    ref_shapes = np.vstack([1 + 0.1 * (i + 1) * np.sin(2 * np.pi * t / 24) for i in range(n)])
    out, chosen = shape.transferred_shapes(keys, keys, ref_shapes, cov, L, cfg.shape.model_dump(), cfg.implementation.model_dump())
    assert out.shape == (n, len(HOURS))
    assert np.allclose(out.mean(1), 1.0)
    assert len(chosen) == n * cfg.shape.references
    assert all(c[2] == c[0] for c in chosen if c[1] == 1)        # a reference's nearest reference is itself


def test_pv_is_allocated_in_proportion_to_effective_capacity(cfg):
    sizes = pd.DataFrame({"below_10kw_mw": [10.0], "from_10_to_50kw_mw": [10.0], "from_50kw_to_2mw_mw": [20.0], "from_2mw_mw": [10.0]}, index=["A"])
    assert pv.visible_share(sizes)["A"] == pytest.approx(0.8)
    w = pv.commercial_weight(10.0, 30.0, 0.8, cfg.pv.model_dump())
    assert 10.0 + w * 30.0 == pytest.approx(0.8 * 40.0)
    v = pv.allocate(np.array([1.0, 3.0]), np.array([4.0, 8.0]))
    assert v.sum(0).tolist() == [4.0, 8.0] and v[1, 0] == 3.0


# ---- the estimator API ----------------------------------------------------------------------------

def test_the_calibration_area_load_factor_is_metered_total_over_listed_capacity():
    listed = pd.DataFrame({"utility": ["TEPCO"] * 3 + ["KANSAI"], "substation": ["a", "b", "c", "a"], "capacity_mw": [10.0, 20.0, 30.0, 99.0]})
    r = level.calibration_area_load_factor(listed, pd.Series({"a": 4.0, "b": 0.4, "x": 50.0}), "TEPCO")
    # b is not metered (0.5 MW or less), c has no series, x is not listed: 4 MW over the 60 MW listed
    assert r["recomputed"] == pytest.approx(4.0 / 60.0) and r["metered_substations"] == 1 and r["listed_capacity_mw"] == 60.0


def test_the_estimator_follows_scikit_learn_conventions(cfg, published):
    est = SubstationLoadEstimator(constants=cfg)
    assert est.get_params() == {"constants": cfg, "calibration_area": "TEPCO"}
    assert not hasattr(est, "calibration_")                       # the constructor does nothing else
    with pytest.raises(NotFittedError):
        est.levels(None)
    fitted = SubstationLoadEstimator.from_calibration(published, cfg)
    assert fitted.calibration_ == published and fitted.calibration_source_ == "artefact"
    assert not hasattr(clone(fitted), "calibration_")              # clone drops what fit learnt


# ---- the command line -----------------------------------------------------------------------------

def test_the_package_scores_nothing_the_evaluation_harness_does():
    """#2171: dt/validate/evaluation_harness.py is the one scorer; the image has no evaluate command or module."""
    with pytest.raises(SystemExit) as exit_:
        cli.main(["evaluate", "--estimate", "x", "--truth", "y"])
    assert exit_.value.code == 2 and importlib.util.find_spec("substation_load.evaluate") is None
