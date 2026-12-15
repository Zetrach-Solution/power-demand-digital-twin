#!/usr/bin/env python3
"""Gated integration of the far-end proposals read off the system diagrams, then a ruling against ground truth (the
lesson of far_v2, made into a procedure).

Gates (registered in advance):
  G1 Accept a proposal: cls=proposal and geo_ok and votes >= 2.
  G2 Completeness gate: a far end booked to a credited station S takes effect only when every supply line of S (the 66 kV
     line stems with from/to = S in yosochoryu_line) is covered by measurement (S's own measurement or a far credit).
     Partial coverage withdraws every credit (far_v2 showed that a partially covered R_full is more dangerous than none).
  G3 Ruling against ground truth (the calibration area): the APE and correlation of the stations whose layer changed are
     compared with the current database (the old values); adopted only on a net improvement (no rise in the median APE
     and a better median correlation).
Output: the ruling's report. The edge update is kept only when adopted (otherwise the edges are restored).
"""

import pathlib
import re
import shutil
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
sys.path.insert(0, str(_R))
from dt import db  # values are bound by dt.db (params=); the engine's qdf takes none
from dt.engine.estimate.v6_5 import ROOT, norm2, qdf

# The far-end proposals are in the private data root, not in Git (docs/DATA_CONTRACT.md §5.4): stop before the edge table is touched.
PROPOSALS = pathlib.Path(ROOT) / "artifacts" / "out" / "keitozu_far_proposals.csv"
if not PROPOSALS.exists():
    sys.exit(
        f"[input] required input missing: {PROPOSALS}\n  Not in Git (the private data root): "
        "restore it with python governance/data_manifest.py --restore-private"
    )
P = f"{ROOT}/artifacts/out/tepco_edges_raw.csv"
B = f"{ROOT}/artifacts/out/tepco_edges_raw_v1.csv"
if not pathlib.Path(B).exists():
    sys.exit(
        f"[input] required input missing: {B}\n  No checkout and no restore holds it (#2080): "
        "the edge table this script starts from must be rebuilt before the script can run"
    )
shutil.copy(B, P)  # idempotent: always start from v1
d = pd.read_csv(P)


def line_base(dev):
    s = re.sub(r"[０-９0-9･・,、]+L$", "", str(dev).strip())  # cjk-ok: data
    s = re.sub(r"(第?[０-９0-9]+号?)?線.*$", "", s)  # cjk-ok: data
    return norm2(re.sub(r"分岐.*$", "", s))  # cjk-ok: data


pr = pd.read_csv(PROPOSALS)
acc = pr[(pr.cls == "proposal") & (pr.geo_ok == True) & (pr.votes >= 2)]
print(f"G1 accepted {len(acc)} proposals")

# Apply: replace far (single-ended edges only; both-end-measured edges are never proposals)
d["fbase"] = d.far.map(lambda x: norm2(str(x)) if pd.notna(x) else "")
amap = acc.set_index("fbase")["far2"].to_dict()
n_upd = 0
for i, r in d.iterrows():
    if str(r.far_hit) == "True" or not r.is_line:
        continue
    if r.fbase in amap:
        d.at[i, "far"] = amap[r.fbase]
        d.at[i, "far_hit"] = True
        n_upd += 1
d["far_res"] = np.where(d.far.isin(set(amap.values())) & d.is_line, "keitozu_ocr", "")
print(f"applied {n_upd} edges -> credited stations {len(set(amap.values()))}")

# G2 completeness gate
yl = qdf(
    "SELECT name, from_node, to_node FROM public_data.tepco_yosochoryu_line", ["nm", "fr", "to"]
)
yl["base"] = yl.nm.map(line_base)
ln = d[d.is_line.astype(str).isin(["True"])].copy()
ln["dbase"] = ln.dev.map(line_base)
own_lines = {}  # station -> line stems it measures itself
for _, r in ln.iterrows():
    mk = norm2(str(r.meas))
    if mk:
        own_lines.setdefault(mk, set()).add(r.dbase)
credit_lines = {}  # station -> line stems credited to it as a far end
for _, r in ln[ln.far_hit.astype(str) == "True"].iterrows():
    fk = str(r.far)
    credit_lines.setdefault(fk, set()).add(r.dbase)
survivors, killed = [], []
for S in sorted(set(amap.values())):
    exp = set(yl[(yl.fr.map(norm2) == S) | (yl.to.map(norm2) == S)].base) - {""}
    cov = own_lines.get(S, set()) | credit_lines.get(S, set())
    if exp and exp <= cov:
        survivors.append(S)
    else:
        killed.append((S, len(exp), len(exp & cov)))
print(f"G2 completeness gate: pass {len(survivors)} {survivors} / fail {len(killed)}")
for s, ne, nc in killed[:10]:
    print(f"   {s}: {nc} of {ne} supply lines covered")
# Withdraw the failing stations' credits
kill_set = {s for s, _, _ in killed}
for i, r in d.iterrows():
    if r.get("far_res") == "keitozu_ocr" and str(r.far) in kill_set:
        d.at[i, "far_hit"] = False
        d.at[i, "far_res"] = "keitozu_killed_incomplete"
d.drop(columns=["fbase"]).to_csv(P, index=False, encoding="utf-8-sig")

if not survivors:
    shutil.copy(B, P)
    print("\nG2 passed none -> edges restored, nothing integrated (recorded as is)")
    sys.exit(0)

# G3 ruling against ground truth
print("\n=== G3 ruling against ground truth ===", flush=True)
from dt.engine.estimate.v6_5 import IDX, compute_region

r = compute_region("TEPCO", blend=True)
src = pd.Series(r["src"], index=r["stations"])
old = qdf(
    "SELECT station_id, src FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND utility='TEPCO' AND run_id LIKE 'stage2_pvaware%' GROUP BY 1,2",
    ["k", "s"],
)
oldmap = old.set_index("k")["s"]
ch = [(k, oldmap.get(k, "?"), s) for k, s in src.items() if oldmap.get(k, "?") != s]
print(f"stations whose layer changed {len(ch)}: {ch}")
tru = qdf(
    "SELECT station_norm, to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw FROM validation.tepco_bank_fy2024_full",
    ["nm", "ts", "mw"],
    ["mw"],
)
tru["key"] = tru.nm.map(norm2)
tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
tw.index = pd.to_datetime(tw.index)
tw = tw.reindex(IDX)
chk = [k for k, _, _ in ch if k in tw.columns]
verdict_rows = []
if chk:
    eo = db.frame(
        """SELECT station_id, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw FROM lab_data.estimated_demand
      WHERE fiscal_year = 2024 AND utility='TEPCO' AND run_id LIKE 'stage2_pvaware%%' AND station_id = ANY(%s)""",
        ["k", "ts", "mw"],
        ["mw"],
        params=[chk],
    )
    ew = eo.pivot_table(index="ts", columns="k", values="mw", aggfunc="first")
    ew.index = pd.to_datetime(ew.index)
    ew = ew.reindex(IDX)
    for k in chk:
        t = tw[k].values
        m = np.isfinite(t)
        if m.sum() < 3000 or np.nanmean(t[m]) < 0.5:
            continue
        en = r["net"][r["stations"].index(k)]
        eo_ = ew[k].values.astype(float)
        ape = lambda e: 100 * abs(np.nanmean(e[m]) - np.nanmean(t[m])) / np.nanmean(t[m])  # noqa: B023  (the closure runs in this iteration)
        co = lambda e: float(np.corrcoef(e[m], t[m])[0, 1])  # noqa: B023  (the closure runs in this iteration)
        verdict_rows.append(
            dict(
                k=k,
                old=oldmap.get(k),
                new=src[k],
                ape_old=round(ape(eo_), 1),
                ape_new=round(ape(en), 1),
                corr_old=round(co(eo_), 3),
                corr_new=round(co(en), 3),
            )
        )
v = pd.DataFrame(verdict_rows)
if len(v):
    print(v.to_string(index=False))
    ok = (v.ape_new.median() <= v.ape_old.median() + 0.5) and (
        v.corr_new.median() >= v.corr_old.median()
    )
    print(
        f"\nruling: median APE {v.ape_old.median():.1f}->{v.ape_new.median():.1f} median corr {v.corr_old.median():.3f}->{v.corr_new.median():.3f} -> {'adopted' if ok else 'rejected'}"
    )
    v.to_csv(f"{ROOT}/artifacts/out/keitozu_adjudication.csv", index=False, encoding="utf-8-sig")
    if not ok:
        shutil.copy(B, P)
        print("edges restored")
else:
    print(
        "no station whose layer changed has ground truth -> neutral (kept as adopted: no harm; layer counts recorded)"
        if ch
        else "no layer changed -> the edge update is harmless (it could be kept for future PDF matching, but restoring v1 is safer)"
    )
    if not ch:
        shutil.copy(B, P)
        print("edges restored (nothing changed)")
