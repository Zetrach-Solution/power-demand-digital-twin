#!/usr/bin/env python3
"""How far the frozen area load-factor adjustment can be traced to its recorded formula
(IWA-119 row 2, option (a)).

`artifacts/out/national_verdict_v5.csv` supplies `lf_adj`, the area adjustment the engine
applies to the level (dt/engine/estimate/v6_5/engine.py:85-86). The run that produced it
was interactive and was never saved. Its formula survives only in the message of archive
commit 4b32fcb (2026-07-17):

    LF = -0.130 - 0.013 * manu_share + 0.0801 * ln(hh_per_cap), scaled so TEPCO equals its own

This script checks that formula against the file's own columns. **It proves consistency,
not regeneration**:
- it rebuilds `lf_adj` from the file's `manu_share` and `hh_per_cap`, anchored on the
  file's own TEPCO value (the only anchor that survives in data);
- it reports two results: how many areas match exactly at the file's precision, and
  whether every area lies within the error that the rounding of the file's recorded
  values allows. Those values are the area's inputs, the anchor, and lf_adj itself; most
  of the bound is lf_adj's own three decimals. The bound comes from the formula and the
  recorded precision alone;
- it prints how large a change in each coefficient the file can detect at all.

What it does not do:
- `manu_share` and `hh_per_cap` have no surviving generator, so they are taken as
  recorded inputs;
- `ratio_v4` and `ratio_v5`, the file's ratios against sales statistics, are recorded
  diagnostics. They are not rebuilt, and nothing here reads an examiner statistic;
- the file is never written, and it stays frozen. Its sha256 is pinned in
  artifacts/golden/fy2024.json, and `governance/golden.py --check` verifies that pin.
  This script does not.

It reads the file as committed at HEAD, so an uncommitted edit cannot pass. It needs no
database.

Usage:
  python dt/training/lf_adj_v5.py      exit 0 if every area is within its bound, else 1
"""

import csv
import io
import math
import pathlib
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
ROOT = _R
from dt.training import regen_check as _check  # noqa: E402

NATIONAL_VERDICT_V5 = pathlib.Path(ROOT) / "artifacts" / "out" / "national_verdict_v5.csv"

# The recorded formula, not a fitted value: archive commit 4b32fcb, which also records the
# 1,116 TEPCO stations it was fitted on. Its R² of 0.355 is recorded only in the archive, in 4b32fcb's message and in
# the archive's persist_stage2_fy2024.py:90, and nowhere in this repository. This script
# checks the formula and never changes it.
RECORDED = {"intercept": -0.130, "manu": -0.013, "hh": 0.0801}
ANCHOR = "TEPCO"


def formula(c, manu, hh):
    return c["intercept"] + c["manu"] * manu + c["hh"] * math.log(hh)


def half_unit(texts):
    """Half a unit in the last recorded decimal place of a column, read from the data."""
    places = max((len(t.split(".")[1]) if "." in t else 0) for t in texts)
    return 0.5 * 10**-places


def load(raw):
    """The file's rows as strings, in file order."""
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def rebuild(rows, c=RECORDED):
    """One result per area: rebuilt lf_adj, the recorded value, the difference, the bound,
    and whether it matches exactly at the file's precision.

    The bound is a first-order propagation of every rounding in play: this area's two
    inputs, the anchor's two inputs, the anchor's recorded lf_adj, and this area's recorded
    lf_adj. Each rounding is half a unit in the column's last recorded place."""
    dm = half_unit([r["manu_share"] for r in rows])
    dh = half_unit([r["hh_per_cap"] for r in rows])
    da = half_unit([r["lf_adj"] for r in rows])
    places = round(-math.log10(2 * da))
    t = next(r for r in rows if r["u"] == ANCHOR)
    mt, ht, at = float(t["manu_share"]), float(t["hh_per_cap"]), float(t["lf_adj"])
    ft = formula(c, mt, ht)
    rel_anchor = (abs(c["manu"]) * dm + abs(c["hh"]) * dh / ht) / ft
    out = []
    for r in rows:
        m, h, a = float(r["manu_share"]), float(r["hh_per_cap"]), float(r["lf_adj"])
        fu = formula(c, m, h)
        v = fu / ft * at
        anchor_term = (fu / ft) * da  # the anchor's recorded lf_adj, rounded
        bound = (
            (at / ft) * (abs(c["manu"]) * dm + abs(c["hh"]) * dh / h)
            + v * rel_anchor
            + anchor_term
            + da
        )
        boundary = a - da if v < a else a + da  # where the rebuilt value would round to `a`
        out.append(
            {
                "u": r["u"],
                "rebuilt": v,
                "recorded": a,
                "diff": abs(v - a),
                "bound": bound,
                "anchor_term": anchor_term,
                "boundary": boundary,
                "to_boundary": abs(boundary - v),
                "exact": f"{v:.{places}f}" == f"{a:.{places}f}",
            }
        )
    return out


def verdict(results):
    return sum(r["exact"] for r in results), sum(r["diff"] <= r["bound"] for r in results)


def sensitivity(rows, c=RECORDED, step=0.001, limit=2.0):
    """For each coefficient and direction, the smallest relative change that (a) drops an
    exact match and (b) puts an area outside its bound. None if not reached by `limit`."""
    exact0, _ = verdict(rebuild(rows, c))
    table = {}
    for name in c:
        for sign in (+1, -1):
            first_exact = first_bound = None
            k = 1
            while k * step <= limit and (first_exact is None or first_bound is None):
                p = dict(c)
                p[name] = c[name] * (1 + sign * k * step)
                exact, inside = verdict(rebuild(rows, p))
                if first_exact is None and exact < exact0:
                    first_exact = k * step
                if first_bound is None and inside < len(rows):
                    first_bound = k * step
                k += 1
            table[(name, sign)] = (first_exact, first_bound)
    return table


def main():
    raw = _check.head_bytes(ROOT, NATIONAL_VERDICT_V5)
    if raw is None:
        print("[lf_adj_v5] national_verdict_v5.csv is not committed at HEAD")
        return 1
    rows = load(raw)
    results = rebuild(rows, RECORDED)
    exact, inside = verdict(results)
    print(
        f"{'area':9} {'rebuilt':>8} {'recorded':>8} {'|diff|':>8} {'bound':>8} {'margin':>7}  exact"
    )
    for r in results:
        print(
            f"{r['u']:9} {r['rebuilt']:8.5f} {r['recorded']:8.3f} {r['diff']:8.5f} {r['bound']:8.5f} "
            f"{r['diff'] / r['bound']:7.2f}  {'yes' if r['exact'] else 'no'}"
        )
    print(
        f"\nexact at the file's precision: {exact} of {len(results)}"
        f"   within the bound from the rounding of the file's recorded values: {inside} of {len(results)}"
        f"   largest bound: {max(r['bound'] for r in results):.5f}"
    )
    for r in results:
        if not r["exact"]:
            outside = r["diff"] > r["bound"]
            only_anchor = r["bound"] - r["anchor_term"] < r["diff"] <= r["bound"]
            print(
                f"  not exact: {r['u']}, at {r['diff'] / r['bound']:.2f} of its bound;"
                f" {r['to_boundary']:.5f} from the {r['boundary']:.4f} rounding boundary"
                + ("; OUTSIDE its bound" if outside else "")
                + (
                    "; inside its bound only because of the anchor's own rounding"
                    if only_anchor
                    else ""
                )
            )
    if inside == len(results):
        print("\nThe smallest change in each coefficient the file can detect (relative):")
        for (name, sign), (e, b) in sensitivity(rows, RECORDED).items():
            fmt = lambda x: f"{x:.1%}" if x is not None else "not within 200%"
            print(
                f"  {name:9} {'+' if sign > 0 else '-'}  an exact match drops: {fmt(e):>15}"
                f"   an area leaves its bound: {fmt(b):>15}"
            )
    else:
        print(
            "\nSensitivity table not printed: it measures how far a consistent formula can move,"
            " and this one is already outside its bound."
        )
    print(
        "\nFor reference, not a finding of this check: the method record describes a different"
        " regression, ln(LF) = -2.294 - 0.085*manu + 0.2003*ln(hh/cap) on 1,154 TEPCO stations"
        " (docs/method_v65/haihen_demand_pipeline_v65.md:90-93). Its coefficient of determination"
        " is 0.16 and its manufacturing coefficient is not significant (:117). It is not the formula"
        " checked here."
    )
    ok = inside == len(results)
    print(
        f"\n[lf_adj_v5] {'consistent' if ok else 'NOT consistent'} with the recorded formula to within the"
        f" rounding of the file's recorded values; the file stays frozen (its sha256 pin is checked by"
        f" governance/golden.py --check, not here); nothing written"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
