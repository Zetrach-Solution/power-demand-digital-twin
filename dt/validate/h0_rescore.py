#!/usr/bin/env python3
"""H0: re-score the ten published FY2024 runs from code (IWA-67).

The published runs are the rows of `lab_data.estimation_run` with `is_published`
and a run id `stage2_pvaware_fy2024_<area>`. Every number here is computed from
those runs as persisted. Nothing is copied from an earlier file.

Reads only. Writes to `artifacts/validation/h0/` and nowhere else:

  station_scores.csv  one row per scored station, on the engine-id rung (6,270):
                      area, station key, z-layer, validation tier (decision layer,
                      5,964, reached through validation.station_key_map), measurement
                      quality, hours scored, truth hours masked, APE, r, CV-RMSE and the
                      peak metrics of the validation tab
  micro_accuracy.csv  what artifacts/out/micro_accuracy_v62.csv was, with no generator:
                      the same columns (reg, mq, ape, r, pk, spk, wpk, pkm, em) for the
                      station and partial rows, now written by code
  strata.csv          n, n with r, medians and quartiles of APE and r by measurement
                      quality x area / z-layer / tier
  monthly_blind.csv   the monthly blind metric of stage2_monthly_blend.py (monthly mean
                      of the summed net estimate / monthly high+low voltage sales,
                      ratio median / min / max and CV over the months) applied to the
                      persisted runs instead of to that script's in-memory prior
  run_manifest.json   run ids, commit, command and counts

Per-station scoring comes from `station_scores.py`, the same code as the map's
validation tab. Truth and the examiner statistic are read for scoring only.

Usage:  DT_DB_CONTAINER=pgdt-db python dt/validate/h0_rescore.py
"""

import datetime
import json
import pathlib
import subprocess
import sys

import numpy as np
import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
sys.stdout.reconfigure(encoding="utf-8")

from dt.db import frame  # noqa: E402  (values are bound by dt.db; the engine's qdf takes no params)
from dt.engine.estimate.v6_5 import IDX, REGIONS, ROOT, norm2  # noqa: E402
from dt.validate.station_scores import (  # noqa: E402
    cv_rmse,
    iter_scored,
    load_completeness,
    load_estimate,
    load_truth,
)

OUT = pathlib.Path(ROOT) / "artifacts" / "validation" / "h0"
RUN_PREFIX = "stage2_pvaware_fy2024_"
MONTHS = [f"{m:02d}" for m in (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3)]


def published_runs():
    runs = frame(
        """SELECT utility, run_id, git_commit FROM lab_data.estimation_run
                   WHERE is_published AND run_id LIKE %s ORDER BY utility""",
        ["u", "run_id", "git_commit"],
        params=[RUN_PREFIX + "%"],
    )
    if sorted(runs.u) != sorted(REGIONS):
        sys.exit(f"[h0] expected one published run per area, got {list(runs.run_id)}")
    return runs.set_index("u")


def tier_bridge():
    """(area, engine key) -> (tiers joined with '+', number of decision-layer nodes).

    The same bridge sync_canonical uses: station_key_map (kind='master') first, then
    norm2 of the node's station name for nodes the map does not carry.
    """
    nodes = frame(
        """SELECT node_id, valid_tier FROM (SELECT DISTINCT node_id, valid_tier
                   FROM canonical.demand) s ORDER BY 1, 2""",
        ["node", "tier"],
    )
    tier_of = nodes.groupby("node")["tier"].apply(lambda s: "+".join(sorted(set(s)))).to_dict()
    kmap = frame(
        """SELECT utility, src_name, key FROM validation.station_key_map
                  WHERE kind='master' ORDER BY 1, 2, 3""",
        ["u", "src", "key"],
    )
    by_key = {}
    for u, src, key in kmap.itertuples(index=False):
        node = f"{u}:{src}"
        if node in tier_of:
            by_key.setdefault((u, key), set()).add(node)
    for node in tier_of:
        u, _, name = node.partition(":")
        by_key.setdefault((u, norm2(name)), set()).add(node)
    out = {}
    for k, ns in by_key.items():
        out[k] = ("+".join(sorted({tier_of[n] for n in ns})), len(ns))
    return out


def z_layers(run_id):
    s = frame(
        """SELECT station_id, src FROM lab_data.estimated_demand
                WHERE fiscal_year = 2024 AND run_id=%s AND ts='2024-04-01 00:00:00' ORDER BY 1""",
        ["key", "src"],
        params=[run_id],
    )
    return dict(zip(s.key, s.src, strict=False))


def monthly_blind(U, run_id):
    """The monthly blind metric of stage2_monthly_blend.py:225-239, on the persisted run."""
    tot = frame(
        """SELECT to_char(ts,'YYYY-MM-DD HH24:00'), sum(demand_net_mw), count(*)
                  FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND run_id=%s
                  GROUP BY 1 ORDER BY 1""",
        ["ts", "mw", "n"],
        ["mw", "n"],
        params=[run_id],
    )
    n_st = int(
        frame(
            """SELECT count(DISTINCT station_id) FROM lab_data.estimated_demand
                       WHERE fiscal_year = 2024 AND run_id=%s""",
            ["n"],
            ["n"],
            params=[run_id],
        ).n.iloc[0]
    )
    s = pd.Series(tot.mw.values, index=pd.to_datetime(tot.ts)).reindex(IDX)
    egc = frame(
        """SELECT year_month::text, sum(demand_gwh) FROM public_data.area_demand_by_voltage
                  WHERE utility=%s AND voltage_class IN ('high','low')
                    AND year_month>='2024-04-01' AND year_month<'2025-04-01'
                  GROUP BY 1 ORDER BY 1""",
        ["ym", "gwh"],
        ["gwh"],
        params=[U],
    )
    ratios = {}
    for _, r0 in egc.iterrows():
        m0 = pd.Timestamp(r0.ym)
        m1 = m0 + pd.offsets.MonthBegin(1)
        a = s[(s.index >= m0) & (s.index < m1)]
        if len(a) < 24 * 20:
            continue
        ratios[m0.strftime("%m")] = float(a.mean() / (r0.gwh * 1000 / len(a)))
    rs = pd.Series(ratios)
    return dict(
        utility=U,
        run_id=run_id,
        n_stations=n_st,
        n_hours=int(s.notna().sum()),
        min_stations_per_hour=int(tot.n.min()),
        ratio_med=round(rs.median(), 3),
        ratio_min=round(rs.min(), 3),
        ratio_max=round(rs.max(), 3),
        month_cv=round(rs.std() / rs.mean(), 3),
        n_months=len(rs),
        **{f"m{k}": round(ratios[k], 3) for k in MONTHS if k in ratios},
    )


def strata(df):
    dims = [(), ("area",), ("z_layer",), ("tier",), ("area", "z_layer")]
    rows = []
    for d in dims:
        for keys, g in df.groupby(["mq", *d], sort=True):
            keys = keys if isinstance(keys, tuple) else (keys,)
            row = {"mq": keys[0], "area": "ALL", "z_layer": "ALL", "tier": "ALL"}
            row.update(dict(zip(d, keys[1:], strict=False)))
            row.update(
                n=len(g),
                n_with_r=int(g.r.notna().sum()),
                ape_median=round(g.ape.median(), 1),
                r_median=round(g.r.median(), 3),
                ape_p25=round(g.ape.quantile(0.25), 1),
                ape_p75=round(g.ape.quantile(0.75), 1),
            )
            rows.append(row)
    return pd.DataFrame(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    runs = published_runs()
    compmap = load_completeness()
    bridge = tier_bridge()
    masked = {"rows": 0, "stations": 0}
    rows, monthly = [], []
    for U in REGIONS:
        rid = runs.at[U, "run_id"]
        monthly.append(monthly_blind(U, rid))
        tw = load_truth(U)
        if tw is None:
            print(f"  {U:9} no station-level truth", flush=True)
            continue
        ew = load_estimate(U, tw.columns, run_id=rid)
        layer = z_layers(rid)
        n0 = len(rows)
        for k, e, t0, t, m, s in iter_scored(U, tw, ew, compmap, masked):
            tier, n_nodes = bridge.get((U, k), ("", 0))
            rows.append(
                dict(
                    area=U,
                    station_key=k,
                    run_id=rid,
                    z_layer=layer.get(k, ""),
                    tier=tier,
                    n_nodes=n_nodes,
                    mq=s["mq"],
                    n_hours=int(m.sum()),
                    masked_hours=int((np.isfinite(t0) & ~np.isfinite(t)).sum()),
                    ape=s["ape"],
                    r=s["r"],
                    # the accuracy panel reads this column until decision 0080 phase 3
                    cv_rmse=cv_rmse(e, t, m),
                    pk=s["pk"],
                    spk=s["spk"],
                    wpk=s["wpk"],
                    pkm=s["pkm"],
                    em=s["em"],
                    lfe=s["lfe"],
                    lft=s["lft"],
                )
            )
        print(f"  {U:9} {len(rows) - n0:>5} stations scored", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv(OUT / "station_scores.csv", index=False, encoding="utf-8-sig")
    micro = df[df.mq.isin(["station", "partial"])][
        ["area", "mq", "ape", "r", "pk", "spk", "wpk", "pkm", "em"]
    ].rename(columns={"area": "reg"})
    micro.to_csv(OUT / "micro_accuracy.csv", index=False, encoding="utf-8-sig")
    st = strata(df)
    st.to_csv(OUT / "strata.csv", index=False, encoding="utf-8-sig")
    mb = pd.DataFrame(monthly)
    mb.to_csv(OUT / "monthly_blind.csv", index=False, encoding="utf-8-sig")

    git = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "dt", "pipelines"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).stdout.strip()
    manifest = {
        "ticket": "IWA-67",
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "command": "DT_DB_CONTAINER=pgdt-db python dt/validate/h0_rescore.py",
        "code_commit": git,
        "code_dirty": bool(dirty),
        "runs": {
            u: {"run_id": runs.at[u, "run_id"], "git_commit": runs.at[u, "git_commit"]}
            for u in REGIONS
        },
        "rungs": {
            "station_scores": "engine id (6,270); tier read from the decision layer (5,964)",
            "monthly_blind": "sum over every station in the run (engine id, 6,270)",
        },
        "stations_scored": {
            f"{a}|{q}": int(n) for (a, q), n in df.groupby(["area", "mq"]).size().items()
        },
        "micro_accuracy_rows": int(len(micro)),
        "truth_masked": masked,
    }
    (OUT / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"\n[h0] {len(df)} stations scored, micro_accuracy {len(micro)} rows, "
        f"truth masked {masked['rows']} hours at {masked['stations']} stations"
    )
    print(
        f"[h0] wrote {OUT.relative_to(ROOT).as_posix()}/: station_scores, micro_accuracy, "
        "strata, monthly_blind, run_manifest"
    )


if __name__ == "__main__":
    main()
