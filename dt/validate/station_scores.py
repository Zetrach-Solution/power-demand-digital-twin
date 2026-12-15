#!/usr/bin/env python3
"""Per-station scoring against measured truth: the single definition.

Two consumers must give the same number for the same station, so the rules live
here once:

- `gen_val_daily_fy2024.py` writes the map's validation tab
  (`output/validation/val_daily_fy2024.json`);
- `h0_rescore.py` re-scores the published runs into `artifacts/validation/h0/`.

The rules, moved verbatim from `gen_val_daily_fy2024.py` (IWA-67):

- **Truth masking.** A truth hour becomes NaN when |value| > 150 MW and
  |value| > 15 x the station's median positive value: sensor faults and sentinel
  values. The raw `validation.*` tables are untouched.
- **Inclusion.** At least 3,000 hours where truth and estimate are both finite,
  and a truth mean of at least 0.5 MW over those hours.
- **Measurement quality** (`mq`, `canonical.metric_catalog` key `mq.*`). TEPCO is
  `station`. Kyushu is `partial`: its truth is a 22 kV slice, because
  distribution-substation flows are not published. Elsewhere `station` when
  `validation.truth_completeness` marks the key complete, otherwise `partial`.
- **APE**: |mean(estimate) - mean(truth)| / mean(truth) x 100, and **r**, the
  Pearson correlation, both over the jointly finite hours of FY2024.

Truth is read for scoring only. Nothing here feeds the estimate.
"""

import collections
import pathlib
import sys

import numpy as np
import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
sys.path.insert(0, str(_R))

from dt import db  # noqa: E402  (values are bound by dt.db; the engine's qdf takes no params)
from dt.engine.estimate.v6_5 import IDX, norm2  # noqa: E402
from dt.validate.evaluation_harness import MIN_HOURS  # noqa: E402  (the inclusion thresholds have one definition: the evaluation harness's)
from dt.validate.evaluation_harness import MIN_MEAN_MW as MIN_TRUTH_MEAN_MW  # noqa: E402

# The estimate's rows for a set of keys; {run} is `run_id = %s` (one run) or `run_id LIKE %s` (a run-id prefix, bound as a whole pattern).
ESTIMATE_SQL = """SELECT station_id, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw
                  FROM lab_data.estimated_demand
                  WHERE fiscal_year = 2024 AND utility=%s AND {run} AND station_id = ANY(%s)"""


def mask_outliers(t, counter=None):
    """Set physically impossible truth hours to NaN. `counter` tallies rows and stations."""
    tf = t[np.isfinite(t)]
    if tf.size < 100:
        return t
    pos = tf[tf > 0]
    med = float(np.median(pos)) if pos.size else 0.0
    if med <= 0:
        return t
    bad = np.isfinite(t) & (np.abs(t) > 150.0) & (np.abs(t) > 15.0 * med)
    nb = int(bad.sum())
    if nb and counter is not None:
        counter["rows"] += nb
        counter["stations"] += 1
    return np.where(bad, np.nan, t)


def load_truth(U):
    """Truth for one utility area, wide: FY2024 hours x norm2 key. None when there is none."""
    if U == "TEPCO":
        tru = db.frame(
            """SELECT station_norm, to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                     FROM validation.tepco_bank_fy2024_full""",
            ["nm", "ts", "mw"],
            ["mw"],
        )
    else:
        tru = db.frame(
            """SELECT equipment_name, to_char(ts,'YYYY-MM-DD HH24:00'), sum(flow_mw)
                      FROM validation.flow_lt_truth WHERE utility=%s AND fiscal_year=2024
                      GROUP BY 1,2""",
            ["nm", "ts", "mw"],
            ["mw"],
            params=[U],
        )
    if tru.empty:
        return None
    tru["key"] = tru.nm.map(norm2)
    tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
    tw.index = pd.to_datetime(tw.index)
    return tw.reindex(IDX)


def load_estimate(U, keys, *, run_id=None, run_prefix=None):
    """Estimated net flow for the given keys, wide: of one run (`run_id`), or of every run whose id starts with `run_prefix`."""
    if (run_id is None) == (run_prefix is None):
        raise ValueError("load_estimate takes one of run_id and run_prefix")
    run, value = (
        ("run_id = %s", run_id) if run_id is not None else ("run_id LIKE %s", run_prefix + "%")
    )
    est = db.frame(
        db.sql.SQL(ESTIMATE_SQL).format(run=db.sql.SQL(run)),
        ["key", "ts", "mw"],
        ["mw"],
        params=[U, value, list(keys)],
    )
    ew = est.pivot_table(index="ts", columns="key", values="mw", aggfunc="first")
    ew.index = pd.to_datetime(ew.index)
    return ew.reindex(IDX)


# ── Completeness labels (IWA-139) ────────────────────────────────────────────
#
# A TEMPORARY FREEZE OF TODAY'S OUTCOME, NOT A RULE.
#
# `validation.truth_completeness` has no unique key. Nine Kansai keys each match several
# roster rows (norm2 collisions) and carry rows that disagree on `complete`. Until
# 2026-09-15 both scorers read the table without ORDER BY into a last-wins dict, so
# each of the nine labels followed the physical row order. No order over the table's
# columns reproduces those labels: Sanda and Saito (keys below) hold identical rows and came out
# opposite. So today's outcome is pinned here, with the rows it came from, and nothing
# moves. If the table stops holding exactly these rows for these keys, the scorer stops:
# a label must not outlive the data it came from (CLAUDE.md, discipline 5).
#
# The rule that replaces this freeze is the one IWA-118's decision record sets. That
# rule moves scores, so choosing it is the project lead's call.
#
# (utility, key) -> (label today, rows as (n_bank, units, complete), sorted)
# cjk-ok-begin: data
FROZEN_COMPLETENESS = {
    ("KANSAI", "三田"): (True, ((1, 1, True), (1, 2, False))),
    ("KANSAI", "多田"): (True, ((1, 1, True), (1, 2, False))),
    ("KANSAI", "富田"): (True, ((1, 1, True), (1, 3, False))),
    ("KANSAI", "小倉"): (True, ((1, 1, True), (1, 3, False))),
    ("KANSAI", "尾崎"): (True, ((1, 1, True), (1, 3, False))),
    ("KANSAI", "山田"): (True, ((1, 1, True), (1, 3, False))),
    ("KANSAI", "彩都"): (False, ((1, 1, True), (1, 2, False))),
    ("KANSAI", "花園"): (True, ((1, 1, True), (1, 3, False))),
    ("KANSAI", "長野"): (True, ((1, 1, True), (1, 1, True), (1, 2, False))),
}
# cjk-ok-end
# Areas whose label never reads the completeness table (see measurement_quality), so a
# disagreement there has no effect: 13 TEPCO keys and 0 Kyushu keys, today.
AREAS_WITHOUT_COMPLETENESS = ("TEPCO", "KYUSHU")


def _row_sort(row):
    return tuple((v is None, v) for v in row)


def completeness_map(rows):
    """{(utility, key): complete} from rows (utility, key, n_bank, units, complete).

    `complete` is True, False or None. A key is complete only when its rows say True.
    The result does not depend on the order of `rows`. Where a key's rows disagree, it
    must be pinned in FROZEN_COMPLETENESS with exactly those rows, or this stops; so
    must a pinned key whose rows have changed.

    The key is normalised with `norm2`, the same function `load_truth` applies to the truth
    side's equipment names, because the normalised key is what `measurement_quality` is asked
    about. The table stores Hokuriku's 16 keys with their voltage annotation (`<name>66/22kV`),
    so an unnormalised lookup missed every one of them and left that area `partial` whatever
    the table said. It is the norm2 / norm2_blend split of IWA-104, on the completeness side.

    Measured on 2026-10-06, read-only: 16 of the 1,851 live keys change under `norm2`, all of
    them Hokuriku, and no label moves. Applied to the 1,678 scored rows of
    artifacts/validation/h0/station_scores.csv it changes none, because every Hokuriku row
    carries `complete` NULL; and with the roster matched they would read false in any case
    (n_bank 1 against a register of 2-5 units), which is the correct label for a published
    slice of a station. The fix is not cosmetic: once a publication covers every bank of a
    station, the key has to match for the label to be right.
    """
    by_key = collections.defaultdict(list)
    for u, k, n_bank, units, complete in rows:
        by_key[(u, norm2(k))].append((n_bank, units, complete))
    out, problems = {}, []
    for key in sorted(by_key, key=lambda t: (str(t[0]), str(t[1]))):
        rs = tuple(sorted(by_key[key], key=_row_sort))
        labels = {c is True for _, _, c in rs}
        if key in FROZEN_COMPLETENESS:
            label, pinned = FROZEN_COMPLETENESS[key]
            if rs != pinned:
                problems.append(f"{key}: pinned rows {pinned}, table now holds {rs}")
            out[key] = label
        elif len(labels) == 1:
            out[key] = labels.pop()
        elif key[0] in AREAS_WITHOUT_COMPLETENESS:
            out[key] = None  # never read: measurement_quality decides these areas alone
        else:
            problems.append(f"{key}: rows disagree on complete and are not pinned: {rs}")
    problems += [
        f"{key}: pinned but no longer in the table"
        for key in FROZEN_COMPLETENESS
        if key not in by_key
    ]
    if problems:
        raise RuntimeError(
            "validation.truth_completeness no longer matches the IWA-139 freeze. The labels "
            "would follow row order again or rest on rows that are gone. Stop and settle "
            "the rule (IWA-118) instead of editing the pin to fit:\n  " + "\n  ".join(problems)
        )
    return out


def _is_null(v):
    """NULL as the frame reader hands it back: None, NaN or an empty string."""
    return v is None or v == "" or (isinstance(v, float) and np.isnan(v))


def _parse_completeness_row(u, k, n_bank, units, complete):
    return (
        u,
        k,
        int(n_bank),
        None if _is_null(units) else int(units),
        None if _is_null(complete) else {"t": True, "f": False}[complete],
    )


def load_completeness():
    """The completeness labels, read in a fixed order and resolved by completeness_map."""
    comp = db.frame(
        """SELECT utility, key, n_bank::text, coalesce(units::text, ''),
                         CASE complete WHEN true THEN 't' WHEN false THEN 'f' ELSE '' END
                  FROM validation.truth_completeness
                  ORDER BY utility COLLATE "C", key COLLATE "C", n_bank, units, complete""",
        ["u", "key", "n_bank", "units", "c"],
    )
    return completeness_map(
        _parse_completeness_row(*r) for r in comp.itertuples(index=False, name=None)
    )


def measurement_quality(U, k, compmap):
    if U == "TEPCO":
        return "station"
    if U == "KYUSHU":
        return "partial"
    return "station" if compmap.get((U, k)) else "partial"


def _ape(a, b):
    return round(abs(a - b) / b * 100, 1) if (a is not None and b and b > 0.5) else None


def iter_scored(U, tw, ew, compmap, counter=None):
    """Yield (key, estimate, raw truth, masked truth, scored-hour mask, metrics) per included station.

    Metrics are those of the validation tab: r, ape, mq, em (estimated mean, MW),
    pk / spk / wpk (APE of the annual, July-August and December-February peak hour),
    pkm (1 when the peak falls in the same month), lfe / lft (load factor,
    estimate / truth).
    """
    mo = IDX.month.values
    for k in tw.columns:
        if k not in ew.columns:
            continue
        t0 = tw[k].values.astype(float)
        e = ew[k].values.astype(float)
        t = mask_outliers(t0, counter)
        m = np.isfinite(t) & np.isfinite(e)
        if m.sum() < MIN_HOURS or np.nanmean(t[m]) < MIN_TRUTH_MEAN_MW:
            continue
        mt, me = float(t[m].mean()), float(e[m].mean())
        r = (
            float(np.corrcoef(e[m], t[m])[0, 1])
            if np.std(e[m]) > 1e-9 and np.std(t[m]) > 1e-9
            else None
        )

        def _pk(sel):
            s2 = m & sel  # noqa: B023  (the closure runs in this iteration)
            if s2.sum() < 100:
                return None, None
            return float(np.nanmax(e[s2])), float(np.nanmax(t[s2]))  # noqa: B023  (the closure runs in this iteration)

        pe_a, pt_a = _pk(np.ones(len(IDX), bool))
        pe_s, pt_s = _pk(np.isin(mo, [7, 8]))
        pe_w, pt_w = _pk(np.isin(mo, [12, 1, 2]))
        pk_mon_e = int(mo[m][np.nanargmax(e[m])]) if m.sum() else None
        pk_mon_t = int(mo[m][np.nanargmax(t[m])]) if m.sum() else None
        yield (
            k,
            e,
            t0,
            t,
            m,
            dict(
                r=round(r, 3) if r is not None else None,
                ape=round(abs(me - mt) / mt * 100, 1),
                mq=measurement_quality(U, k, compmap),
                em=round(me, 1),
                pk=_ape(pe_a, pt_a),
                pkm=(1 if pk_mon_e == pk_mon_t else 0),
                spk=_ape(pe_s, pt_s),
                wpk=_ape(pe_w, pt_w),
                lfe=round(me / max(pe_a, 1e-6), 3) if pe_a else None,
                lft=round(mt / max(pt_a, 1e-6), 3) if pt_a else None,
            ),
        )


def cv_rmse(e, t, m):
    """CV-RMSE, %: RMSE over the scored hours divided by the truth mean over the same hours."""
    mt = float(t[m].mean())
    return round(float(np.sqrt(np.mean((e[m] - t[m]) ** 2))) / mt * 100, 1)
