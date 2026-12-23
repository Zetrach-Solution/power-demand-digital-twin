#!/usr/bin/env python3
"""Resolve the far ends of the A matrix from labels read off the system diagrams by OCR (where most of the 714 unresolved
trunk-line and place-name ends are).

Pipeline:
  1) Vocabulary correction: each OCR string is matched to the known vocabulary (roster, master, measured stations and the
     line-name stems of the CSV) by difflib similarity >= 0.75, which absorbs OCR misreadings (name normalisation).
  2) For each line-name label (a name ending in the line suffix), collect the nearby station-name labels (radius 800 px,
     top 4).
  3) For each unresolved far name F: among the stations near the label instances whose line-name stem is F, excluding the
     CSV's measured stations M, the most frequent one becomes the far-end candidate (a majority vote across instances; a
     tie abstains). Geographic gate 40 km.
  4) Integration gates (the lesson of far_v2, commit 26a992e):
     (a) dedup where both ends are measured; (b) completeness gate: a far end is booked only for a station all of whose
     supply lines in yosochoryu_line (the official from -> to) are already credited; (c) the ruling against ground truth
     (the calibration area) is a separate script.
Output: out/keitozu_far_proposals.csv (candidates with their evidence; integrated only after the ruling)
"""

import pathlib
import re
import sys
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt.engine.estimate.v6_5 import ROOT, norm2, qdf

# The labels read off the system diagrams are in the private data root, not in Git (docs/DATA_CONTRACT.md §5.4): stop before any query.
LABELS = pathlib.Path(ROOT) / "artifacts" / "out" / "keitozu_labels.csv"
if not LABELS.exists():
    sys.exit(
        f"[input] required input missing: {LABELS}\n  Not in Git (the private data root): "
        "restore it with python governance/data_manifest.py --restore-private"
    )
labels = pd.read_csv(LABELS)
labels = labels[labels.score >= 0.6].copy()
print(f"labels {len(labels)} ({labels.pdf.nunique()} documents)")

# ── vocabulary ──
ros = qdf("SELECT name FROM canonical.haihen_roster WHERE utility='TEPCO'", ["nm"])
ms = qdf(
    "SELECT coalesce(station_name,station_id), lat, lon FROM lab_data.substation_master WHERE utility='TEPCO'",
    ["nm", "lat", "lon"],
    ["lat", "lon"],
)
ed = pd.read_csv(f"{ROOT}/artifacts/out/tepco_edges_raw.csv")
ln_e = ed[ed.is_line.astype(str) == "True"].copy()
meas_keys = {norm2(str(x)) for x in ln_e.meas if pd.notna(x)} - {""}
stat_vocab = ({norm2(x) for x in pd.concat([ros.nm, ms.nm]) if x} | meas_keys) - {""}


def line_base(dev):
    s = re.sub(r"[０-９0-9･・,、]+L$", "", str(dev).strip())  # cjk-ok: data
    s = re.sub(r"(第?[０-９0-9]+号?)?線.*$", "", s)  # cjk-ok: data
    return norm2(re.sub(r"分岐.*$", "", s))  # cjk-ok: data


line_vocab = {line_base(x) for x in ln_e.dev} - {""}
coord = {}
for _, r in ms.iterrows():
    k = norm2(r.nm)
    if k and np.isfinite(r.lat):
        coord.setdefault(k, (float(r.lat), float(r.lon)))


def dist_km(a, b):
    if a not in coord or b not in coord:
        return None
    (a1, o1), (a2, o2) = coord[a], coord[b]
    return float(np.hypot((a1 - a2) * 111.0, (o1 - o2) * 91.0))


# ── 1) vocabulary correction ──
# cjk-ok-begin: data
NOISE = re.compile(r"需要家|区間|電圧|電压|階級|66kV|154kV|MWh|実績|転載|系統|発電所|凡例")
# cjk-ok-end


def best_match(t, vocab, thr=0.75):
    if t in vocab:
        return t, 1.0
    bs, bv = None, thr
    for v in vocab:
        if abs(len(v) - len(t)) > 2:
            continue
        r = SequenceMatcher(None, t, v).ratio()
        if r > bv:
            bs, bv = v, r
    return bs, bv


recs = []
for _, r in labels.iterrows():
    raw = str(r.text)
    if NOISE.search(raw):
        continue
    t = norm2(re.sub(r"[（(].*?[)）]", "", raw))  # cjk-ok: data
    if len(t) < 2:
        continue
    if t.endswith("線") or "線" in t:  # cjk-ok: data
        base = line_base(t if t.endswith("線") else t.split("線")[0] + "線")  # cjk-ok: data
        m, sc = best_match(base, line_vocab)
        if m:
            recs.append(
                dict(pdf=r.pdf, page=r.page, kind="line", key=m, sim=round(sc, 2), cx=r.cx, cy=r.cy)
            )
    else:
        m, sc = best_match(t, stat_vocab)
        if m:
            recs.append(
                dict(
                    pdf=r.pdf,
                    page=r.page,
                    kind="station",
                    key=m,
                    sim=round(sc, 2),
                    cx=r.cx,
                    cy=r.cy,
                )
            )
db = pd.DataFrame(recs)
print(
    f"corrected {len(db)} (line {int((db.kind == 'line').sum())} / station {int((db.kind == 'station').sum())})"
)

# ── 2)+3) majority vote of the nearby stations for each unresolved far name ──
un = ln_e[ln_e.far_hit.astype(str) == "False"].copy()
un["fbase"] = un.far.map(lambda x: norm2(str(x)))
# To detect an off-roster station by itself: the raw OCR labels are also matched against the far-name stems
far_vocab = set(un.fbase) - {""}
self_recs = []
for _, r in labels.iterrows():
    t = norm2(re.sub(r"[（(].*?[)）]", "", str(r.text)))  # cjk-ok: data
    if len(t) < 2 or "線" in t:  # cjk-ok: data
        continue
    m, sc = best_match(t, far_vocab, thr=0.85)
    if m:
        self_recs.append(dict(pdf=r.pdf, page=r.page, key=m, cx=r.cx, cy=r.cy))
selfdb = pd.DataFrame(self_recs)
props = []
for f, g in un.groupby("fbase"):
    if not f or f not in set(db[db.kind == "line"].key):
        continue
    if f.endswith("幹"):  # cjk-ok: data
        continue  # a trunk line ends at a distant hub: not credited
    meas_set = {norm2(str(m)) for m in g.meas if pd.notna(m)}
    if len(meas_set) >= 2:  # measured at both (or more) ends: a dedup case, no credit needed
        props.append(
            dict(
                fbase=f,
                far2=None,
                cls="bothend_measured",
                votes=None,
                n_inst=0,
                n_edges=len(g),
                meas="|".join(sorted(meas_set)),
                dist_km=None,
                geo_ok=None,
            )
        )
        continue
    inst = db[(db.kind == "line") & (db.key == f)]
    # Self-station check: a station label named F near the line label on the same page means F is an off-roster station
    # (crediting it to another station would be a misattribution)
    is_self = False
    if len(selfdb):
        for _, il in inst.iterrows():
            s2 = selfdb[(selfdb.pdf == il.pdf) & (selfdb.page == il.page) & (selfdb.key == f)]
            if len(s2) and np.hypot(s2.cx - il.cx, s2.cy - il.cy).min() <= 900:
                is_self = True
                break
    if is_self:
        props.append(
            dict(
                fbase=f,
                far2=None,
                cls="offroster_station",
                votes=None,
                n_inst=len(inst),
                n_edges=len(g),
                meas="|".join(sorted(meas_set)),
                dist_km=None,
                geo_ok=None,
            )
        )
        continue
    votes = {}
    for _, il in inst.iterrows():
        st = db[(db.kind == "station") & (db.pdf == il.pdf) & (db.page == il.page)].copy()
        if st.empty:
            continue
        st["d"] = np.hypot(st.cx - il.cx, st.cy - il.cy)
        near = st[st.d <= 800].sort_values("d").drop_duplicates("key").head(4)
        for k in near.key:
            if k in meas_set:
                continue
            votes[k] = votes.get(k, 0) + 1
    if not votes:
        continue
    top = sorted(votes.items(), key=lambda x: -x[1])
    if len(top) > 1 and top[0][1] == top[1][1]:
        continue  # a tie abstains
    far2, v = top[0]
    dks = [dist_km(m, far2) for m in meas_set]
    dks = [d for d in dks if d is not None]
    geo_ok = bool(dks) and min(dks) <= 40
    props.append(
        dict(
            fbase=f,
            far2=far2,
            cls="proposal",
            votes=v,
            n_inst=len(inst),
            n_edges=len(g),
            meas="|".join(sorted(meas_set)),
            dist_km=round(min(dks), 1) if dks else None,
            geo_ok=geo_ok,
        )
    )
pr = pd.DataFrame(props)
if len(pr):
    print("\nclasses:", pr.cls.value_counts().to_dict())
    pp = pr[pr.cls == "proposal"]
    print(f"far-end candidates {len(pp)} (geo_ok {int(pp.geo_ok.astype(bool).sum())})")
    print(pp.sort_values("votes", ascending=False).head(25).to_string(index=False))
    pr.to_csv(f"{ROOT}/artifacts/out/keitozu_far_proposals.csv", index=False, encoding="utf-8-sig")
    print("[output] keitozu_far_proposals.csv")
else:
    print("no candidates")
