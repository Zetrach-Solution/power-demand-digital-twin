"""Ground truth of the calibration area: the published transformer flows of the Tokyo area.

The estimator's `fit` takes these files as its target (dt/validate/evaluation_harness.py, the
scorer, reads its own copy) through features.calibration_target. The files are read by inputs.load_truth, the one loader, from
their own folder, apart from the estimate's inputs. The truth keeps its own year: its hour grid is
that of the one fiscal year its hours fall in (a set that spans several is refused).
"""

from __future__ import annotations

import pathlib

import numpy as np
import pandas as pd

from .inputs import fiscal_year_of, hours, load_truth
from .names import substation_key


class Truth:
    def __init__(self, root: pathlib.Path | str):
        self.root = pathlib.Path(root)
        self._raw = load_truth(self.root)
        self.flows = self._raw.tokyo_transformer_flows
        self.fiscal_year = fiscal_year_of(self.flows.hour)
        self.hours = hours(self.fiscal_year)
        self._hpos = {t: i for i, t in enumerate(self.hours)}

    def name_map(self) -> pd.DataFrame:
        return self._raw.tokyo_truth_name_map

    def hourly(self, keys: list[str]) -> np.ndarray:
        """Hours x keys, the metered flow summed over the transformer banks of each substation.

        Series are matched to substations by the normalized name. NaN where a substation has no
        published row in an hour.
        """
        f = self.flows
        kidx = {k: i for i, k in enumerate(keys)}
        names = f.station_name.unique()
        pos = dict(zip(names, (kidx.get(substation_key(n), -1) for n in names), strict=True))
        kp = f.station_name.map(pos).to_numpy()
        tp = f.hour.map(self._hpos).fillna(-1).astype(int).to_numpy()
        ok = (kp >= 0) & (tp >= 0)
        flat = tp[ok] * len(keys) + kp[ok]
        v = f.flow_mw.to_numpy(float)[ok]
        fin = np.isfinite(v)
        H = len(self.hours)
        count = np.bincount(flat, minlength=H * len(keys)).reshape(H, len(keys))
        W = np.bincount(flat[fin], weights=v[fin], minlength=H * len(keys)).reshape(H, len(keys))
        W[count == 0] = np.nan
        return W
