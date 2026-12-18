"""The variant, as an MLflow model from code: `mlflow.pyfunc.log_model(python_model=<this file>)` (run.py does it).

MLflow runs this file when it loads the model and takes the object given to `set_model`; nothing is pickled. The input is one row per
substation and hour with the substation's capacity; the output is the estimate for the same rows. The estimate is the hourly net flow
in MW that the evaluation harness scores (dt/validate/evaluation_harness.py).

The skeleton's estimate is a placeholder, half of each substation's capacity in every hour. Replace `predict` with the one change the
brief names; keep the signature, so the run scores the variant exactly as it scores every other.
"""

import mlflow
from mlflow.models import ModelSignature
from mlflow.pyfunc import PythonModel
from mlflow.types import ColSpec, Schema

INPUT_SCHEMA = Schema(
    [ColSpec("string", "substation"), ColSpec("datetime", "hour"), ColSpec("double", "capacity_mw")]
)
OUTPUT_SCHEMA = Schema(
    [ColSpec("string", "substation"), ColSpec("datetime", "hour"), ColSpec("double", "estimate_mw")]
)
SIGNATURE = ModelSignature(inputs=INPUT_SCHEMA, outputs=OUTPUT_SCHEMA)


class ExperimentModel(PythonModel):
    def predict(self, context, model_input, params=None):
        out = model_input[["substation", "hour"]].copy()
        out["estimate_mw"] = 0.5 * model_input["capacity_mw"].astype(float)
        return out


mlflow.models.set_model(ExperimentModel())
