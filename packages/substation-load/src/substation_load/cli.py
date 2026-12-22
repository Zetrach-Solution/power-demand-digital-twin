"""The command line (batch.py does the work): `python -m substation_load` or `substation-load`.

python -m substation_load score     --inputs DIR --area AREA --out DIR --fiscal-year YEAR
                                     --truth DIR [--model-uri URI] [--run-id ID]
                                     [--model-version V]
    writes hourly_<AREA>.parquet and derived_<AREA>.json to --out; prints the hourly file's path last
python -m substation_load run       --inputs DIR --truth DIR --out DIR
                                     [--calibration calibration.json]
python -m substation_load fit       --inputs DIR --truth DIR [--out DIR]
python -m substation_load evaluate  --estimate DIR --truth DIR
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib

# Deterministic runs: one BLAS thread.
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="substation_load")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("score", help="estimate one area and fiscal year")
    p.add_argument("--inputs", required=True)
    p.add_argument("--area", required=True)
    p.add_argument(
        "--fiscal-year", type=int, required=True, help="refused unless the input folder holds it"
    )
    p.add_argument("--out", required=True)
    p.add_argument("--model-uri", default=None)
    p.add_argument("--truth", required=True, help="Lambda_T is recomputed on every run")
    p.add_argument("--run-id", default="")
    p.add_argument("--model-version", default="")
    p = sub.add_parser("run", help="every area, with the per-substation records")
    p.add_argument("--inputs", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--truth", required=True)
    p.add_argument("--calibration", default=None, help="calibration.json; default: published")
    p = sub.add_parser("fit", help="estimate the calibration-area coefficients")
    p.add_argument("--inputs", required=True)
    p.add_argument("--truth", required=True)
    p.add_argument("--out", default=None)
    p = sub.add_parser("evaluate", help="the eight metrics in the calibration area")
    p.add_argument("--estimate", required=True)
    p.add_argument("--truth", required=True)
    a = ap.parse_args(argv)

    from . import batch, inputs

    if a.cmd == "score":
        written = batch.score(
            inputs.InputLocation(inputs=a.inputs, truth=a.truth),
            a.area,
            pathlib.Path(a.out),
            a.fiscal_year,
            a.model_uri,
            a.run_id,
            a.model_version,
        )
        print(written)
    elif a.cmd == "run":
        from .config import Calibration

        calibration = None
        if a.calibration:
            text = pathlib.Path(a.calibration).read_text(encoding="utf-8")
            calibration = Calibration.model_validate_json(text)
        batch.run(
            inputs.InputLocation(inputs=a.inputs, truth=a.truth), pathlib.Path(a.out), calibration
        )
    elif a.cmd == "fit":
        est = batch.fit(
            inputs.InputLocation(inputs=a.inputs, truth=a.truth),
            pathlib.Path(a.out) if a.out else None,
        )
        print(json.dumps(est.fit_report_["against_published"], indent=1))
    else:
        from . import evaluate

        evaluate.main(pathlib.Path(a.estimate), pathlib.Path(a.truth))
