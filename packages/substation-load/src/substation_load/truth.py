"""Ground truth of the calibration area: the published transformer flows of the Tokyo area.

This module is imported only by `calibrate` and `evaluate`. No module of the estimator imports it,
and the estimator's input directory does not contain these files (they live in data/truth).
"""
from __future__ import annotations

import pathlib

import numpy as np
import pandas as pd

from .inputs import HOURS
from .names import substation_key

_HPOS = {t: i for i, t in enumerate(HOURS)}


class Truth:
    def __init__(self, root: pathlib.Path | str):
        self.root = pathlib.Path(root)
        self.flows = pd.read_parquet(self.root / "tokyo_transformer_flows.parquet")

    def name_map(self) -> pd.DataFrame:
        return pd.read_parquet(self.root / "tokyo_truth_name_map.parquet")

    def hourly(self, keys: list[str]) -> np.ndarray:
        """Hours x keys, the metered flow summed over the transformer banks of each substation.

        Series are matched to substations by the normalized name. NaN where a substation has no
        published row in an hour.
        """
        f = self.flows
        kidx = {k: i for i, k in enumerate(keys)}
        names = f.station_name.unique()
        pos = dict(zip(names, (kidx.get(substation_key(n), -1) for n in names)))
        kp = f.station_name.map(pos).to_numpy()
        tp = f.hour.map(_HPOS).fillna(-1).astype(int).to_numpy()
        ok = (kp >= 0) & (tp >= 0)
        flat = tp[ok] * len(keys) + kp[ok]
        v = f.flow_mw.to_numpy(float)[ok]
        fin = np.isfinite(v)
        n = len(HOURS) * len(keys)
        count = np.bincount(flat, minlength=n).reshape(len(HOURS), len(keys))
        W = np.bincount(flat[fin], weights=v[fin], minlength=n).reshape(len(HOURS), len(keys))
        W[count == 0] = np.nan
        return W

    def annual_mean_by_map(self) -> pd.Series:
        """Annual mean metered flow per substation, matched through the name map (calibration)."""
        km = self.name_map()
        t = self.flows.merge(km, on="station_name", how="inner")
        return (t.groupby(["substation", "hour"], observed=True)["flow_mw"].sum()
                .groupby(level=0).mean())
