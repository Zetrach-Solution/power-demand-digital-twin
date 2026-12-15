"""A fixed database for dt/validate/station_scores.py: a fake `dt.db.frame` that records every statement and serves fixed rows.

Used by tests/unit/test_validate_binds.py. The rows are made up and small, but they reach every rule of the scorer: a sensor spike that
is masked, a station with too few hours, one with too small a mean, a truth key without an estimate, a name that norm2 changes (an
apostrophe, a space), and the completeness pin of IWA-139. No database."""

import hashlib

import numpy as np
import pandas as pd

from dt.db import bind
from dt.engine.estimate.v6_5 import IDX
from dt.validate import station_scores as S

TS = IDX.strftime("%Y-%m-%d %H:00")
HOURS = np.arange(len(IDX))
BASE = 10 + 3 * np.sin(HOURS * 2 * np.pi / 24) + 2 * np.sin(HOURS * 2 * np.pi / len(IDX))


def _truth_series():
    alpha = BASE.copy()
    alpha[100] = 2000.0  # a sentinel: > 150 MW and > 15 x the median, masked
    return {
        "Alpha": alpha,
        "Bravo": 0.5 * BASE + 1,
        "O'Hara": np.where(HOURS < 2500, np.nan, 0.8 * BASE),  # fewer than 3,000 hours: excluded
        "Tiny": np.full(len(IDX), 0.2),  # a mean under 0.5 MW: excluded
        "Echo": BASE + 4,  # truth without an estimate: skipped
        "Delta 1": 1.5 * BASE - 2,
    }


def _estimate_series():
    return {
        "Alpha": 1.1 * BASE + 0.3 * np.cos(HOURS * 7.0),
        "Bravo": 0.45 * BASE + 1.4,
        "OHara": 0.8 * BASE,
        "Tiny": np.full(len(IDX), 0.25),
        "Delta1": 1.4 * BASE - 1 + 0.2 * np.sin(HOURS * 3.0),
    }


def _rows(series):
    out = []
    for name, v in series.items():
        for ts, x in zip(TS, v, strict=True):
            if np.isfinite(x):
                out.append((name, ts, repr(float(x))))
    return out


def completeness_rows():
    """The table as load_completeness reads it: every column text, NULL as ''."""
    rows = [
        (u, k, str(n), "" if un is None else str(un), {True: "t", False: "f", None: ""}[c])
        for (u, k), (_, pinned) in S.FROZEN_COMPLETENESS.items()
        for n, un, c in pinned
    ]
    return rows + [
        ("KANSAI", "Alpha", "2", "2", "t"),
        ("KANSAI", "Bravo", "1", "3", "f"),
        ("KANSAI", "Delta1", "1", "", ""),
    ]


class FakeFrame:
    """Stands in for dt.db.frame: records the statement as sent (bound) and serves the fixture's rows as text, as dt.db does."""

    def __init__(self):
        self.sent = []

    def __call__(self, sql, names, num=(), options=None, *, params=None):
        text = bind(sql, params)
        self.sent.append(text)
        if "truth_completeness" in text:
            rows = completeness_rows()
        elif "tepco_bank_fy2024_full" in text:
            rows = _rows({k: _truth_series()[k] for k in ("Alpha", "Delta 1")})
        elif "flow_lt_truth" in text and "utility='KANSAI'" in text:
            rows = _rows(_truth_series())
        elif "estimated_demand" in text:
            rows = _rows(_estimate_series())
        else:
            rows = []
        df = pd.DataFrame(rows, columns=list(names), dtype=str)
        for c in num:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        return df


def digest(df):
    """sha256 of the frame as CSV: equal digests are equal frames, value for value and label for label."""
    return hashlib.sha256(df.to_csv(lineterminator="\n").encode("utf-8")).hexdigest()


def score(U, tw, ew, compmap):
    """The scorer's output on the fixture: per station the metrics, the CV-RMSE and the hours scored; and the masking tally."""
    masked = {"rows": 0, "stations": 0}
    out = {}
    for k, e, t0, t, m, s in S.iter_scored(U, tw, ew, compmap, masked):
        out[k] = dict(
            s,
            cv_rmse=S.cv_rmse(e, t, m),
            n_hours=int(m.sum()),
            masked_hours=int((np.isfinite(t0) & ~np.isfinite(t)).sum()),
        )
    return out, masked
