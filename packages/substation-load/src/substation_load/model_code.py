"""The model's code for MLflow's "models from code": `mlflow.pyfunc.log_model(python_model=<this file>)`.

MLflow runs this file when it loads the model and takes the object given to `set_model`; nothing is
pickled. pyfunc.py holds the model class and `log_model`.
"""

import mlflow

from substation_load.pyfunc import SubstationLoadModel

mlflow.models.set_model(SubstationLoadModel())
