"""Parity of the packaged substation load estimator with its clean-room repository, on the real inputs (the acceptance test).

The clean-room repository's checkout holds the inputs (data/inputs) and the estimate it wrote (out/hourly_TEPCO.parquet); neither is in
this repository. The test runs when SUBSTATION_LOAD_REFERENCE_DIR names that checkout and its data folder is there, and is skipped
otherwise (CI has no data). It estimates the calibration area with the published calibration and requires every row to match the
reference: the same substations and hours in the same order, the same class, and net load, gross demand and PV within 1e-9 MW.
A full run of the calibration area takes about 40 seconds and several GB of memory.
"""
import os
import pathlib

import numpy as np
import pandas as pd
import pytest

REFERENCE = pathlib.Path(os.environ.get("SUBSTATION_LOAD_REFERENCE_DIR", "")) if os.environ.get("SUBSTATION_LOAD_REFERENCE_DIR") else None
TOLERANCE_MW = 1e-9

pytestmark = pytest.mark.skipif(REFERENCE is None or not (REFERENCE / "data" / "inputs").is_dir(),
                                reason="SUBSTATION_LOAD_REFERENCE_DIR does not name a clean-room checkout with its data")


def test_the_calibration_area_matches_the_clean_room_estimate():
    from substation_load import (
        InputLocation,
        SubstationLoadEstimator,
        build_features,
        load,
        load_inputs,
        load_truth,
    )
    from substation_load.features import calibration_target

    cfg = load()
    location = InputLocation(inputs=REFERENCE / "data" / "inputs", truth=REFERENCE / "data" / "truth")
    X = build_features(load_inputs(location, ("TEPCO",)), cfg, ("TEPCO",))
    est = SubstationLoadEstimator.from_published(X, calibration_target(load_truth(location)), cfg)
    lam = est.fit_report_["calibration_area_load_factor"]          # recomputed from the inputs, the frozen value used
    print(f"calibration-area load factor: recomputed {lam['recomputed']!r}, used {lam['used']!r}, difference {lam['difference']!r}")
    out = est.predict(X)
    ref = pd.read_parquet(REFERENCE / "out" / "hourly_TEPCO.parquet")
    assert len(out) == len(ref)
    keys_differ = np.flatnonzero(out.substation.to_numpy() != ref.substation.to_numpy())
    assert keys_differ.size == 0, f"first differing row {keys_differ[0]}: {out.substation.iloc[keys_differ[0]]} vs {ref.substation.iloc[keys_differ[0]]}"
    assert (out.hour.to_numpy().astype("datetime64[s]") == ref.hour.to_numpy().astype("datetime64[s]")).all()
    for col in ("net_load_mw", "gross_demand_mw", "pv_mw"):
        d = np.abs(out[col].to_numpy() - ref[col].to_numpy())
        bad = np.flatnonzero(d > TOLERANCE_MW)
        first = out.iloc[bad[:5]][["substation", "hour"]].to_dict("records")
        assert bad.size == 0, f"{col}: {bad.size} rows differ by more than {TOLERANCE_MW} MW (max {d.max()}), first {first}"
    assert (out["class"].to_numpy() == ref["class"].to_numpy()).all()
