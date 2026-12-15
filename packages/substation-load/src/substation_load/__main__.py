"""Command line.

    python -m substation_load run        [--inputs data/inputs] [--out out] [--config ...]
    python -m substation_load calibrate  [--inputs data/inputs] [--truth data/truth]
    python -m substation_load evaluate   [--estimate out] [--truth data/truth]
"""
from __future__ import annotations

import argparse
import os
import pathlib

# Deterministic runs: one BLAS thread, fixed hash seed for anything that iterates a set.
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")


def main() -> None:
    ap = argparse.ArgumentParser(prog="substation_load")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "calibrate", "evaluate"):
        p = sub.add_parser(name)
        p.add_argument("--config", default=None)
        p.add_argument("--inputs", default="data/inputs")
        p.add_argument("--truth", default="data/truth")
        p.add_argument("--out", default="out")
        p.add_argument("--estimate", default="out")
    a = ap.parse_args()

    from . import config
    cfg = config.load(a.config) if a.config else config.load()
    if a.cmd == "run":
        from . import estimate
        estimate.run(pathlib.Path(a.inputs), pathlib.Path(a.out), cfg)
    elif a.cmd == "calibrate":
        from . import calibrate
        calibrate.main(a.inputs, a.truth, cfg, pathlib.Path(a.out) / "calibration.json")
    else:
        from . import evaluate
        evaluate.main(pathlib.Path(a.estimate), pathlib.Path(a.truth))


if __name__ == "__main__":
    main()
