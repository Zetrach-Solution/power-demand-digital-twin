"""The estimator as an MLflow model: a pyfunc registered from code, with its signature.

The serving contract is model-agnostic: the input is a selection, one row per area and fiscal
year to estimate; the output is the hourly frame of those areas (schemas.HOURLY_ESTIMATE) with the
run id and the model version on every row, so lineage can be queried from the rows themselves.
The input files are not part of the request: they are read from the input location the model is
configured with (`model_config`, given when the model is logged or loaded). That location names the
ground-truth folder of the calibration area as well, because scoring recomputes a derived quantity.

The model version's parameters are frozen, but the calibration-area load factor Lambda_T is a
quantity derived from the data: every `predict` recomputes it from the scoring inputs (the public
inputs and the calibration area's metered flows), exactly as the in-process path does
(`SubstationLoadEstimator.check_load_factor_on`), and refuses to score when the recomputed value does
not round to the one the version stores. A stored factor that was edited, or inputs that moved, fail
the request loudly instead of producing an estimate. The truth is of one fiscal year; a request for
another year skips the recompute, records why in `fit_report_` and uses the version's value.

The model is logged as "models from code" (model_code.py): no pickle. Its artefacts are the
parameter file (constants.toml) and the fitted coefficients (calibration.json, the estimator's
`calibration_`); `load_context` rebuilds the fitted estimator from them. The pip requirements are
exported from the package's uv.lock by MLflow (`uv_project_path`), and the runtime is the image
built from that lock (Dockerfile), not an environment MLflow rebuilds.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import tempfile

import mlflow
import pandas as pd
from mlflow.models import ModelSignature
from mlflow.pyfunc import PythonModel
from mlflow.types import ColSpec, ParamSchema, ParamSpec, Schema

from . import config, features, inputs
from .config import AREAS, Calibration
from .estimator import SubstationLoadEstimator

PACKAGE_DIR = pathlib.Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parents[1]  # packages/substation-load: pyproject.toml and uv.lock
MODEL_CODE = PACKAGE_DIR / "model_code.py"
# The engine class of decision 0036, a tag of the registered model (decision 0080 point 1): R, a
# reconstruction from public inputs, whose fit reads ground truth in the calibration area only.
ENGINE_CLASS = "R"

INPUT_SCHEMA = Schema([ColSpec("string", "area"), ColSpec("long", "fiscal_year")])
OUTPUT_SCHEMA = Schema(
    [
        ColSpec("string", "utility"),
        ColSpec("string", "substation"),
        ColSpec("datetime", "hour"),
        ColSpec("double", "net_load_mw"),
        ColSpec("double", "gross_demand_mw"),
        ColSpec("double", "pv_mw"),
        ColSpec("integer", "class"),
        ColSpec("string", "run_id"),
        ColSpec("string", "model_version"),
    ]
)
PARAMS_SCHEMA = ParamSchema(
    [ParamSpec("run_id", "string", ""), ParamSpec("model_version", "string", "")]
)
SIGNATURE = ModelSignature(inputs=INPUT_SCHEMA, outputs=OUTPUT_SCHEMA, params=PARAMS_SCHEMA)


def selection(model_input: pd.DataFrame) -> tuple[tuple[str, ...], int]:
    """The areas a request asks for, in its order, and its one fiscal year, after checking each row. Any year is taken here;
    the input folder refuses a year it does not hold (inputs.load_inputs)."""
    rows = model_input[["area", "fiscal_year"]].drop_duplicates()
    bad_area = sorted(set(rows.area) - set(AREAS))
    if bad_area:
        raise ValueError(f"unknown areas {bad_area}; the areas are {list(AREAS)}")
    years = sorted({int(y) for y in rows.fiscal_year})
    if len(years) != 1:
        raise ValueError(f"fiscal years {years}: a request scores one fiscal year")
    return tuple(dict.fromkeys(rows.area)), years[0]


class SubstationLoadModel(PythonModel):
    """The fitted estimator behind MLflow's pyfunc interface."""

    def load_context(self, context) -> None:
        constants = config.load(context.artifacts["constants"])
        calibration = Calibration.model_validate_json(
            pathlib.Path(context.artifacts["calibration"]).read_text(encoding="utf-8")
        )
        self.constants = constants
        self.calibration = calibration
        self.fit_report_: dict = {}  # the last predict's record: Lambda_T recomputed and used
        model_config = dict(context.model_config or {})
        self.location = (
            inputs.InputLocation(**model_config["input_location"])
            if model_config.get("input_location")
            else None
        )

    def predict(self, context, model_input: pd.DataFrame, params: dict | None = None):
        if self.location is None:
            raise ValueError(
                "no input location: load the model with model_config={'input_location'"
                ": {'inputs': <folder>}}"
            )
        if self.location.truth is None:
            raise ValueError(
                "the calibration-area load factor is recomputed from the inputs on every predict: "
                "the input location must name the ground-truth folder ('truth')"
            )
        params = {**{p.name: p.default for p in PARAMS_SCHEMA.params}, **(params or {})}
        areas, year = selection(model_input)
        raw = inputs.load_inputs(self.location, areas, year)
        X = features.build_features(raw, self.constants, areas)
        # A fresh estimator per request: the stored coefficients, Lambda_T checked on these inputs
        # when the truth is of the year scored.
        estimator = SubstationLoadEstimator.from_calibration(
            self.calibration, self.constants
        ).check_load_factor_on(X, inputs.load_truth(self.location), year)
        self.fit_report_ = estimator.fit_report_
        out = estimator.predict(X)
        return out.assign(run_id=str(params["run_id"]), model_version=str(params["model_version"]))


def log_model(
    estimator: SubstationLoadEstimator,
    name: str = "substation-load",
    input_location: inputs.InputLocation | None = None,
    git_sha: str | None = None,
    image_digest: str | None = None,
    registered_model_name: str | None = None,
    **kwargs,
):
    """Log the fitted estimator in the active MLflow run; return MLflow's ModelInfo.

    The model carries its code (model_code.py, and the package through code_paths), the parameter
    file and the fitted coefficients as artefacts (TOML and JSON), the signature, the requirements
    pinned from uv.lock, and the tags `git_sha`, `image_digest` and `calibration_source`. With
    `registered_model_name` the new model version carries the same tags, and the registered model
    the tag `engine_class` (ENGINE_CLASS). The run gets the
    estimator's metrics: the calibration-area load factor the version holds and, where it was
    recomputed from the inputs (`fit`, `from_published`), the recomputed value and the difference.
    """
    from sklearn.utils.validation import check_is_fitted

    check_is_fitted(estimator, "calibration_")
    if shutil.which("uv") is None or not (PROJECT_DIR / "uv.lock").is_file():
        raise RuntimeError("logging pins the requirements from uv.lock: uv and the project needed")
    constants = estimator.constants if estimator.constants is not None else config.load()
    tags = {
        "git_sha": git_sha or "unknown",
        "image_digest": image_digest or "unknown",
        "calibration_source": estimator.calibration_source_,
    }
    with tempfile.TemporaryDirectory() as tmp:
        constants_path = pathlib.Path(tmp) / "constants.toml"
        if estimator.constants is None:
            shutil.copyfile(config.default_path(), constants_path)
        else:
            constants_path.write_text(_toml(constants), encoding="utf-8")
        calibration_path = pathlib.Path(tmp) / "calibration.json"
        calibration_path.write_text(estimator.calibration_.model_dump_json(indent=1), "utf-8")
        report_path = pathlib.Path(tmp) / "fit_report.json"
        report_path.write_text(json.dumps(estimator.fit_report_, indent=1), encoding="utf-8")
        info = mlflow.pyfunc.log_model(
            name=name,
            python_model=str(MODEL_CODE),
            code_paths=[str(PACKAGE_DIR)],
            artifacts={
                "constants": str(constants_path),
                "calibration": str(calibration_path),
                "fit_report": str(report_path),
            },
            signature=SIGNATURE,
            uv_project_path=str(PROJECT_DIR),
            model_config={
                "input_location": (
                    input_location.model_dump(mode="json") if input_location else None
                )
            },
            registered_model_name=registered_model_name,
            tags=tags,
            **kwargs,
        )
    mlflow.log_metrics(estimator.metrics())
    if registered_model_name and info.registered_model_version is not None:
        client = mlflow.MlflowClient()
        for k, v in tags.items():
            client.set_model_version_tag(registered_model_name, info.registered_model_version, k, v)
        client.set_registered_model_tag(registered_model_name, "engine_class", ENGINE_CLASS)
    return info


def _toml(constants: config.Constants) -> str:
    """constants as TOML (a caller's own constants; the packaged file is copied as it is)."""
    lines = []
    for section, values in constants.model_dump().items():
        lines.append(f"[{section}]")
        for k, v in values.items():
            lines.append(f"{k} = {json.dumps(list(v) if isinstance(v, tuple) else v)}")
        lines.append("")
    return "\n".join(lines)
