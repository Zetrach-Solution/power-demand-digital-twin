"""Batch jobs: score one area, run the whole estimate with its records, fit the coefficients.

`score` is the image's entry point: one area and fiscal year per call (the national estimate is
about 52 million rows, so a caller runs the areas one at a time), through the MLflow model when a
model URI is given, or in process with the manuscript's frozen model version otherwise; either way
the ground truth is read, because the calibration-area load factor is recomputed from the inputs on
every run and checked against the version's; it writes
hourly_<AREA>.parquet with the run id and model version on every row, and beside it derived_<AREA>.json,
the run's derived quantities, for the orchestrating step to record. `run` reproduces the
clean-room repository's output folder (every area, substations.csv and the other records) for the
evaluation and the parity check. `fit` estimates the calibration-area coefficients and writes them.
"""

from __future__ import annotations

import json
import pathlib
import time

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import config, features, inputs
from .config import AREAS, FISCAL_YEAR, Calibration
from .estimator import SubstationLoadEstimator, hourly_frame


def _table(frame: pd.DataFrame, lineage: bool) -> pa.Table:
    cols = {
        "substation": pa.array(frame.substation.to_numpy(object), pa.string()),
        "hour": pa.array(frame.hour.to_numpy(), pa.timestamp("s")),
        "net_load_mw": pa.array(frame.net_load_mw.to_numpy(float), pa.float64()),
        "gross_demand_mw": pa.array(frame.gross_demand_mw.to_numpy(float), pa.float64()),
        "pv_mw": pa.array(frame.pv_mw.to_numpy(float), pa.float64()),
        "class": pa.array(frame["class"].to_numpy(), pa.int8()),
    }
    if lineage:
        cols = {"utility": pa.array(frame.utility.to_numpy(object), pa.string()), **cols}
        cols["run_id"] = pa.array(frame.run_id.to_numpy(object), pa.string())
        cols["model_version"] = pa.array(frame.model_version.to_numpy(object), pa.string())
    return pa.table(cols)


def write_hourly(out: pathlib.Path, area: str, frame: pd.DataFrame, lineage: bool = False) -> None:
    """hourly_<AREA>.parquet; with `lineage`, also the utility, run id and model version."""
    pq.write_table(_table(frame, lineage), out / f"hourly_{area}.parquet", compression="zstd")


def derived(report: dict) -> dict[str, float]:
    """A run's derived quantities, from its fit report: the calibration-area load factor recomputed from the inputs, the model
    version's, and their difference, as an experiment tracker records them (metrics)."""
    r = report.get("calibration_area_load_factor") or {}
    return {
        f"calibration_area_load_factor_{k}": float(r[k])
        for k in ("recomputed", "used", "difference")
        if k in r
    }


def estimate(
    location: inputs.InputLocation,
    area: str,
    fiscal_year: int = FISCAL_YEAR,
    model_uri: str | None = None,
    run_id: str = "",
    model_version: str = "",
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Estimate one area, writing nothing: (the hourly frame, with the run id and model version on every row; its derived quantities)."""
    request = pd.DataFrame({"area": [area], "fiscal_year": [fiscal_year]})
    params = {"run_id": run_id, "model_version": model_version}
    _require_truth(location)
    if model_uri:
        import mlflow

        model = mlflow.pyfunc.load_model(
            model_uri, model_config={"input_location": location.model_dump(mode="json")}
        )
        frame = model.predict(request, params=params)
        report = getattr(model.unwrap_python_model(), "fit_report_", {})
    else:
        from .pyfunc import selection

        areas = selection(request)
        cfg = config.load()
        X = features.build_features(inputs.load_inputs(location, areas), cfg, areas)
        est = SubstationLoadEstimator.from_published(X, _target(location), cfg)
        frame = est.predict(X).assign(**params)
        report = est.fit_report_
    return frame, derived(report)


def score(
    location: inputs.InputLocation,
    area: str,
    out: pathlib.Path,
    fiscal_year: int = FISCAL_YEAR,
    model_uri: str | None = None,
    run_id: str = "",
    model_version: str = "",
) -> pathlib.Path:
    """Estimate one area and write it and its derived quantities; return the hourly file written."""
    frame, quantities = estimate(location, area, fiscal_year, model_uri, run_id, model_version)
    written = write_area(out, area, frame)
    write_derived(out, area, quantities)
    return written


def write_derived(out: pathlib.Path, area: str, quantities: dict[str, float]) -> pathlib.Path:
    """derived_<AREA>.json, the run's derived quantities with sorted keys, always written (`{}` when there are none); return it."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"derived_{area}.json"
    path.write_text(json.dumps(quantities, indent=1, sort_keys=True), encoding="utf-8")
    return path


def write_area(out: pathlib.Path, area: str, frame: pd.DataFrame) -> pathlib.Path:
    """hourly_<AREA>.parquet with its lineage columns; return the file written."""
    out.mkdir(parents=True, exist_ok=True)
    write_hourly(out, area, frame, lineage=True)
    return out / f"hourly_{area}.parquet"


def _require_truth(location: inputs.InputLocation) -> None:
    if location.truth is None:
        raise ValueError(
            "the calibration-area load factor is computed from the inputs on every run: "
            "give the ground-truth folder (--truth)"
        )


def _target(location: inputs.InputLocation):
    """The calibration area's metered annual means, from the ground-truth folder."""
    _require_truth(location)
    return features.calibration_target(inputs.load_truth(location))


def run(
    location: inputs.InputLocation,
    out: pathlib.Path,
    calibration: Calibration | None = None,
    areas: tuple[str, ...] = AREAS,
) -> SubstationLoadEstimator:
    """Every area, as the clean-room repository writes it: hourly files and the records.

    With no `calibration` the manuscript's frozen model version is used; either way Lambda_T is
    recomputed from the inputs, checked against the version's and written to fit_report.json.
    """
    out.mkdir(parents=True, exist_ok=True)
    cfg = config.load()
    raw = inputs.load_inputs(location, areas)
    t0 = time.time()
    base = features.base_features(raw, cfg)
    y = _target(location)
    if calibration is None:
        estimator = SubstationLoadEstimator.from_published(base, y, cfg)
    else:
        estimator = SubstationLoadEstimator.from_calibration(calibration, cfg).check_load_factor(
            base, y
        )
    (out / "fit_report.json").write_text(json.dumps(estimator.fit_report_, indent=1), "utf-8")
    tables: list[pd.DataFrame] = []
    infos: list[dict] = []
    chosen: list[tuple] = []
    circuit_table, meas = None, pd.DataFrame()
    area_lf = pd.Series(dtype=float)
    for area in areas:
        t1 = time.time()
        X = features.with_areas(base, raw, cfg, (area,))
        lev, area_lf, m = estimator.levels(X)
        if X.circuits is not None:
            circuit_table, meas = X.circuits, m
        r = estimator.estimate_area(X, lev, area)
        write_hourly(out, area, hourly_frame(area, r))
        tables.append(r["table"])
        infos.append(r["info"])
        chosen += [(area, *c) for c in r["chosen"]]
        i = r["info"]
        print(
            f"  {area:9} {i['substations']:5} substations, Class 1 {i['class1']:4}, "
            f"references {i['references']:4}, covered {100 * i['covered_share']:.1f} % "
            f"({time.time() - t1:.0f} s)",
            flush=True,
        )
    sub = pd.concat(tables, ignore_index=True)
    sub = sub.merge(
        base.substations[["utility", "substation"] + features.COVARIATES[:4]],
        on=["utility", "substation"],
        how="left",
    )
    sub.to_csv(out / "substations.csv", index=False, encoding="utf-8")
    pd.DataFrame(
        chosen, columns=["utility", "substation", "rank", "reference", "distance", "weight"]
    ).to_csv(out / "references.csv", index=False, encoding="utf-8")
    if circuit_table is not None:
        circuit_table.to_csv(out / "tokyo_circuits.csv", index=False, encoding="utf-8")
        meas.to_csv(out / "tokyo_circuit_levels.csv", index=False, encoding="utf-8")
    if base.pv_bound is not None:
        base.pv_bound.to_csv(out / "pv_bound.csv", index=False, encoding="utf-8")
    summary = dict(
        area_load_factors=area_lf.round(6).to_dict(),
        areas=infos,
        substations=int(len(sub)),
        class1=int((sub.klass == 1).sum()),
        calibration_source=estimator.calibration_source_,
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(
        f"[done] {len(sub):,} substations, Class 1 {summary['class1']:,} "
        f"({time.time() - t0:.0f} s) -> {out}"
    )
    return estimator


def fit(location: inputs.InputLocation, out: pathlib.Path | None = None) -> SubstationLoadEstimator:
    """Estimate the calibration-area coefficients; write calibration.json and fit_report.json."""
    cfg = config.load()
    raw = inputs.load_inputs(location, ())
    y = features.calibration_target(inputs.load_truth(location))
    est = SubstationLoadEstimator(constants=cfg).fit(features.base_features(raw, cfg), y)
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "calibration.json").write_text(est.calibration_.model_dump_json(indent=1), "utf-8")
        (out / "fit_report.json").write_text(json.dumps(est.fit_report_, indent=1), "utf-8")
    return est
