"""The substation load engine on one area, as one MLflow run (decision 0082 point 2, #1241): the engine's batch caller.

    MLFLOW_TRACKING_URI=<the server> python -m dt score --inputs DIR --truth DIR --area TEPCO --out DIR --kpi-run-id RUN [--model-uri URI]

The package (packages/substation-load) imports nothing from dt. This caller opens the run through dt/registry/tracking.py and records, before
the package writes anything: the parameters; the input folder's content hashes, from its MANIFEST.json (`python -m dt model-inputs export`);
the calibration-area load factor the package recomputes from the inputs on every run, its derived quantity; and the eight KPIs of the model
version's evaluation run (`--kpi-run-id`, the evaluation run `dt challenger` or `dt baseline pin` wrote, its `in_sample` tag kept). Only
when the run holds every field does `substation_load.batch.write_area` write hourly_<AREA>.parquet, the MLflow run id on every row.
"""

from __future__ import annotations

import argparse
import pathlib

from dt.registry import tracking

ENGINE = "substation-load"  # dt/validate/challenger.py NAME: its registered model and its MLflow experiment


def score(
    inputs_dir: str | pathlib.Path,
    truth_dir: str | pathlib.Path,
    area: str,
    out: str | pathlib.Path,
    *,
    kpi_run_id: str,
    model_uri: str | None = None,
    model_version: str = "",
    fiscal_year: int | None = None,
    context: tracking.Context | None = None,
) -> tuple[pathlib.Path, str]:
    """Estimate one area as a tracked run and write it: (the file written, the MLflow run id). MissingField before anything is written
    when the run cannot record a field."""
    from substation_load import batch
    from substation_load.inputs import InputLocation, manifest_year

    year = manifest_year(inputs_dir) if fiscal_year is None else fiscal_year
    if year is None:
        raise tracking.MissingField(
            f"no fiscal year: give --fiscal-year, or an input folder whose {inputs_dir}/MANIFEST.json names one"
        )
    location = InputLocation(inputs=pathlib.Path(inputs_dir), truth=pathlib.Path(truth_dir))
    params = {
        "area": area,
        "fiscal_year": year,
        "model_uri": model_uri or "published",
        "model_version": model_version,
    }
    inputs = tracking.manifest_inputs(inputs_dir)
    context = context or tracking.Context.from_environment()
    with tracking.estimate_run(
        engine=ENGINE,
        run_name=f"{ENGINE}-{area.lower()}-fy{year}",
        params=params,
        inputs=inputs,
        context=context,
    ) as run:
        run.log_kpis_from(kpi_run_id)
        frame, derived = batch.estimate(location, area, year, model_uri, run.run_id, model_version)
        run.log_derived(derived)
        run.ready()
        return batch.write_area(pathlib.Path(out), area, frame), run.run_id


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dt score", description=(__doc__ or "").splitlines()[0])
    ap.add_argument(
        "--inputs",
        required=True,
        help="the input folder (python -m dt model-inputs export), with its MANIFEST.json",
    )
    ap.add_argument(
        "--truth",
        required=True,
        help="the ground-truth folder: the load factor is recomputed on every run",
    )
    ap.add_argument("--area", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument(
        "--kpi-run-id",
        required=True,
        help="the model version's evaluation run, whose eight KPIs the run records",
    )
    ap.add_argument("--model-uri", default=None)
    ap.add_argument("--model-version", default="")
    ap.add_argument(
        "--fiscal-year", type=int, default=None, help="default: the one MANIFEST.json names"
    )
    a = ap.parse_args(argv)
    try:
        written, run_id = score(
            a.inputs,
            a.truth,
            a.area,
            a.out,
            kpi_run_id=a.kpi_run_id,
            model_uri=a.model_uri,
            model_version=a.model_version,
            fiscal_year=a.fiscal_year,
        )
    except tracking.MissingField as e:
        print(f"refused: {e}")
        return 2
    print(f"{written} (MLflow run {run_id})")
    return 0
