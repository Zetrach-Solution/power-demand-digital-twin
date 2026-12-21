#!/usr/bin/env python3
"""Full-year validation of TEPCO Tier 1 (the 44 pure-residual stations): accuracy on the whole data
(the professor's direction of 2026-07-09).

Instead of the representative week (168 summer hours), the frozen signed assembly
(public_data.tepco_tier1_assembly) is applied to the whole of FY2024 (2024-04-01 to 2025-03-31,
8,760 h) and compared with the bank ground truth (from the same CSVs, never used by the assembly,
so nothing leaks).
Metrics: annual level APE / hourly CV-RMSE / r / APE per quarter / summer-week APE (a consistency
check against the S4 figure).
Output: output/method_policy/tepco_tier1_fullyear.tsv. Its quarter column names, its status value
(missing assembly or truth) and its flag value (caliber in doubt) are Japanese values of that file.
"""

import collections
import csv
import datetime
import glob
import re

import numpy as np

from dt import db as _db  # noqa: E402
from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
FLOW = ROOT / "data/flow_fy2024"
OUT = ROOT / "output/method_policy"
OUT.mkdir(parents=True, exist_ok=True)

TR = str.maketrans("ヶッ⾧", "ケツ長")  # cjk-ok: data


def norm(s):
    return s.translate(TR).replace("変電所", "").strip()  # cjk-ok: data


def lkey(ch):
    # cjk-ok-begin: data
    ch = ch.strip().translate(TR).replace("，", "･").replace("、", "･").replace(",", "･")
    m = re.match(r"^(.+?)線", ch)
    if m:
        return m.group(1)
    return re.sub(r"[0-9１-９･・\s]*[LＬ]?$", "", ch)
    # cjk-ok-end


_NUM = re.compile(r"[-+]?\d*\.?\d+")


def tonum(s):
    s = s.strip()
    if s in ("", "-", "—", "－"):
        return 0.0
    m = _NUM.search(s.replace(",", ""))
    return float(m.group()) if m else 0.0


_DT = re.compile(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})\D+(\d{1,2})")


def psql(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], capture_output=True)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


# ── 0) The frozen assembly table + the 44 target stations (the npz is the production definition) ──
npz = np.load(FLOW / "tier1_profiles_fy2024.npz", allow_pickle=True)
tier1 = set(str(k) for k in npz.files)
asm = collections.defaultdict(list)  # station -> [(line_key, meas_node, sign)]
for st, lk, mn, sg in (
    (r + [""] * 4)[:4]
    for r in psql(
        "SELECT station,line_key,meas_node,sign::text FROM public_data.tepco_tier1_assembly"
    )
):
    if st in tier1:
        asm[st].append((lk, mn, int(sg)))
need_lines = {(lk, mn) for rows in asm.values() for lk, mn, _ in rows if lk != "*own_all"}
own_all_nodes = {
    mn for rows in asm.values() for lk, mn, _ in rows if lk == "*own_all"
}  # Σ of every measured line of the station itself (the own_net sentinel)
opcap = {
    r[0]: float(r[1] or 0)
    for r in psql(
        "SELECT station_name, coalesce(opcap_mva,0) FROM lab_data.substation_master WHERE utility='TEPCO' AND node_type='haihen'"
    )
}
print(
    f"[0] Tier1={len(tier1)} stations / assembly rows={sum(len(v) for v in asm.values())} / needed (line, measuring point)={len(need_lines)}"
)

# ── 1) Full-year timeline; only the needed columns are read ──────────────────────
T0 = datetime.datetime(2024, 4, 1, 0)
NH = 8760


def hidx(y, m, d, h):
    dt = datetime.datetime(y, m, d, h)
    k = int((dt - T0).total_seconds() // 3600)
    return k if 0 <= k < NH else None


line_at = {}  # (lkey, nodekey) -> series8760 (inflow positive)
bank = collections.defaultdict(lambda: [])  # nodekey (substation marker) -> [(ch,series)]
files = sorted(
    glob.glob(str(FLOW / "66kV/*.csv"))
    + glob.glob(str(FLOW / "154kV/*.csv"))
    + glob.glob(str(FLOW / "kikan/*.csv"))
)
print(f"[1] reading {len(files)} flow CSVs for the full year...")
nkeep = 0
for f in files:
    with open(f, encoding="cp932", errors="replace", newline="") as fh:
        rd = csv.reader(fh)
        hdr = next(rd)
        rows = list(rd)
    tidx = []
    for r in rows:
        m = _DT.search(r[0]) if r else None
        tidx.append(hidx(int(m[1]), int(m[2]), int(m[3]), int(m[4])) if m else None)
    for ci, c in enumerate(hdr[1:]):
        m = re.match(r"^(.+?)\s*[-–]\s*(.+)$", c.strip())
        if not m:
            continue
        nodepart = m.group(1).strip()
        ch = m.group(2).strip()
        # cjk-ok-begin: data
        mk = re.match(r"^(.+?)\((変|局|開|発)\)$", nodepart)
        base = norm(mk.group(1)) if mk else norm(nodepart)
        marker = mk.group(2) if mk else None
        nodekey = base if marker in (None, "変") else f"{base}({marker})"
        isbank = bool(re.match(r"^[\d･・\s]+B$", ch))
        lk = lkey(ch) if ("線" in ch or re.search(r"[LＬ]$", ch)) else None
        # cjk-ok-end
        is_own_all = bool(lk) and nodekey in own_all_nodes
        want = (
            (isbank and marker in (None, "変") and nodekey in tier1)  # cjk-ok: data
            or (lk and (lk, nodekey) in need_lines)
            or is_own_all
        )
        if not want:
            continue
        v = np.zeros(NH)
        got = np.zeros(NH, bool)
        for ri, r in enumerate(rows):
            k = tidx[ri]
            if k is None:
                continue
            v[k] += tonum(r[ci + 1]) if ci + 1 < len(r) else 0.0
            got[k] = True
        nkeep += 1
        if isbank:
            bank[nodekey].append((ch, v))
        else:
            if (lk, nodekey) in need_lines:
                key = (lk, nodekey)
                line_at[key] = line_at[key] + v if key in line_at else v
            if is_own_all:
                key = ("*own_all", nodekey)
                line_at[key] = line_at[key] + v if key in line_at else v
print(f"[1] columns kept={nkeep} (bank stations={len(bank)} / line series={len(line_at)})")


def banksum(st):
    T = None
    used = []
    for ch, v in bank.get(st, []):
        nums = frozenset(re.findall(r"\d+", ch))
        if any(nums <= u or u <= nums for u in used):
            continue
        used.append(nums)
        T = v.copy() if T is None else T + v
    return T


# ── 2) Full-year estimate = Σ sign × line series / truth = banksum → metrics ──────
W0 = hidx(2024, 8, 1, 0)
W1 = hidx(2024, 8, 8, 0)
# cjk-ok-begin: data
Q = {
    "Q1春(4-6月)": (hidx(2024, 4, 1, 0), hidx(2024, 7, 1, 0)),
    "Q2夏(7-9月)": (hidx(2024, 7, 1, 0), hidx(2024, 10, 1, 0)),
    "Q3秋(10-12月)": (hidx(2024, 10, 1, 0), hidx(2025, 1, 1, 0)),
    "Q4冬(1-3月)": (hidx(2025, 1, 1, 0), NH),
}
# cjk-ok-end
res = []
for st, rows in sorted(asm.items()):
    est = np.zeros(NH)
    ok = True
    for lk, mn, sg in rows:
        s = line_at.get((lk, mn))
        if s is None:
            ok = False
            break
        est += sg * s
    tru = banksum(st)
    if not ok or tru is None:
        res.append([st, "組立/真値欠"] + [""] * 9)  # cjk-ok: data
        continue
    ape = lambda a, b: abs(a - b) / b * 100 if b > 1e-6 else float("nan")
    yr_ape = ape(est.mean(), tru.mean())
    cvr = (
        float(np.sqrt(np.mean((est - tru) ** 2)) / tru.mean() * 100)
        if tru.mean() > 1e-6
        else float("nan")
    )
    r = float(np.corrcoef(est, tru)[0, 1])
    wk_ape = ape(est[W0:W1].mean(), tru[W0:W1].mean())
    qapes = [ape(est[a:b].mean(), tru[a:b].mean()) for a, b in Q.values()]
    # cjk-ok-begin: data
    calib = (
        "口径疑義"
        if (
            opcap.get(st + "変電所", opcap.get(st, 0)) > 0
            and tru.mean() > 1.2 * opcap.get(st + "変電所", opcap.get(st, 0))
        )
        else ""
    )
    # cjk-ok-end
    res.append(
        [st, "", f"{yr_ape:.1f}", f"{cvr:.1f}", f"{r:.3f}", f"{wk_ape:.1f}"]
        + [f"{q:.1f}" for q in qapes]
        + [calib]
    )
with open(OUT / "tepco_tier1_fullyear.tsv", "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh, delimiter="\t")
    w.writerow(
        ["station", "status", "year_ape", "cvrmse", "r", "summer_wk_ape"]
        + list(Q.keys())
        + ["flag"]
    )
    for row in res:
        w.writerow(row)
val = [row for row in res if row[1] == ""]
import statistics as S

col = lambda i: [float(row[i]) for row in val if row[i] not in ("", "nan")]
print(
    f"\n[2] full-year validation {len(val)}/{len(res)} stations (assembly or truth missing={len(res) - len(val)})"
)
print(
    f"  annual level APE  median {S.median(col(2)):.1f}%  ≤30%: {sum(1 for x in col(2) if x <= 30)}/{len(col(2))}"
)
print(f"  hourly CV-RMSE    median {S.median(col(3)):.1f}%")
print(f"  correlation r     median {S.median(col(4)):.3f}")
print(
    f"  summer-week APE (consistency) median {S.median(col(5)):.1f}%  (compare with the S4 report, around 9.5%)"
)
for qi, qn in enumerate(Q.keys()):
    c = col(6 + qi)
    print(f"  {qn:14} APE median {S.median(c):.1f}%")
print(f"artifact -> {OUT / 'tepco_tier1_fullyear.tsv'}")
