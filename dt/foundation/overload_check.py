#!/usr/bin/env python3
"""Whether the DC/AC overload ratios typed into the PV generator match their source file
(IWA-119 row 8, option (a)).

`dt/foundation/pv_potential.py` types one DC/AC overload ratio per FIT size
band (`OVERLOAD`). Its comment names the source: `capacity_summary_wide.csv`, the capacity
summary of the PV-estimation pipeline for 1,430 TEPCO-area substations. That file sat only in
the pre-migration archive, outside this repository. It belongs at
`data/PV/capacity_summary_wide.csv`, and its sha256 is pinned below.

Each ratio is capacity-weighted: total DC over total AC for the band. The file's columns map
to the generator's bands as follows:
    lt10      <- lt10
    t10_50    <- 10_20 + 20_50
    t50_2000  <- kouatsu (high voltage)
    ge2000    <- tokkou  (extra-high voltage)

**The result on the pinned file:** 3 of the 4 bands match the typed value at its three
decimals. The 10-50 kW band computes 1.28565, but 1.285 is typed. That is reported as a
finding and not fixed. Changing the typed value would move `lab_data.pv_regional_gen`, and
with it the estimate, which the method freeze forbids. It is recorded on IWA-119 row 8 as a
challenger for after the freeze.

The check pins that state. It passes only if the source is the pinned file, the other three
bands match, and the 10-50 kW band still computes the recorded value. So any change to the
file, to the typed ratios or to the band mapping fails it. It reads no database and no
examiner statistic (the file is nameplate capacity), and it writes nothing.

Usage:
  python dt/foundation/overload_check.py [--source PATH]   exit 0 if consistent, else 1
"""

import argparse
import csv
import hashlib
import pathlib
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
ROOT = _R
from dt.foundation.pv_potential import OVERLOAD  # noqa: E402  the typed ratios

SOURCE = pathlib.Path(ROOT) / "data" / "PV" / "capacity_summary_wide.csv"
SOURCE_SHA256 = "98da09ce3f721f82f8c7e01a2fa2f6706f5cdb5bd6a7473b9656355b423a9c46"

BANDS = {
    "lt10": (["cap_AC_lt10"], ["cap_DC_lt10"]),
    "t10_50": (["cap_AC_10_20", "cap_AC_20_50"], ["cap_DC_10_20", "cap_DC_20_50"]),
    "t50_2000": (["cap_AC_kouatsu"], ["cap_DC_kouatsu"]),
    "ge2000": (["cap_AC_tokkou"], ["cap_DC_tokkou"]),
}
# The recorded finding (IWA-119 row 8): what the pinned file gives for this band, at five
# decimals, against the 1.285 the generator types. A challenger after the freeze; kept here
# so the check notices if it ever changes.
KNOWN = {"t10_50": 1.28565}


# dt/foundation/build_fit_regional.py types its own copy of the same ratios. It is read by
# parsing its source, not by importing it, so checking it runs none of its code.
SECOND_COPY = pathlib.Path(ROOT) / "dt" / "foundation" / "build_fit_regional.py"


def typed_copy(path):
    """The OVERLOAD dict assigned at the top level of a source file, without running it."""
    import ast

    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) == "OVERLOAD" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    return None


def ratios(rows):
    """{band: capacity-weighted DC/AC} over all rows."""
    total = lambda cols: sum(float(r[c] or 0) for r in rows for c in cols)  # noqa: E731
    return {b: total(dc) / total(ac) for b, (ac, dc) in BANDS.items()}


def compare(computed, typed=OVERLOAD, known=KNOWN):
    """[(band, computed, typed, status)]: status is 'match' at the typed three decimals,
    'known finding' for a recorded difference that still computes as recorded, or 'DIFFERS'."""
    out = []
    for b in BANDS:
        c, t = computed[b], typed[b]
        if f"{c:.3f}" == f"{t:.3f}":
            status = "match"
        elif b in known and f"{c:.5f}" == f"{known[b]:.5f}":
            status = "known finding"
        else:
            status = "DIFFERS"
        out.append((b, c, t, status))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--source",
        type=pathlib.Path,
        default=SOURCE,
        help="the capacity summary to check (default: data/PV/capacity_summary_wide.csv)",
    )
    args = ap.parse_args(argv)
    if not args.source.exists():
        print(
            f"[overload_check] the source is not present at {args.source}. It is kept outside git, under "
            "data/PV/, and listed with its hash in data/MANIFEST.yaml."
        )
        return 1
    raw = args.source.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    pinned = sha == SOURCE_SHA256
    print(
        f"source {args.source}: sha256 {sha[:12]}… {'is the pinned file' if pinned else 'is NOT the pinned file'}"
    )
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    result = compare(ratios(rows))
    print(f"\n{'band':9} {'computed':>9} {'typed':>6}  status")
    for b, c, t, s in result:
        print(f"{b:9} {c:9.5f} {t:6.3f}  {s}")
    exact = sum(s == "match" for *_, s in result)
    print(f"\n{exact} of {len(result)} bands match the typed ratio at three decimals.")
    for b, c, t, s in result:
        if s == "known finding":
            print(
                f"  {b}: computed {c:.5f} against {t:.3f} typed; a recorded finding, left as it is under the"
                " method freeze (IWA-119 row 8)"
            )
    second = typed_copy(SECOND_COPY)
    copies_agree = second == OVERLOAD
    print(
        f"\nthe second typed copy, {SECOND_COPY.relative_to(ROOT).as_posix()}: "
        + ("the same four ratios" if copies_agree else f"DIFFERS: {second}")
    )
    ok = pinned and copies_agree and all(s != "DIFFERS" for *_, s in result)
    print(
        f"\n[overload_check] {'consistent' if ok else 'NOT consistent'}: the typed ratios against their source; "
        "nothing written"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
