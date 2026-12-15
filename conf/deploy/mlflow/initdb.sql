-- The second database of MLflow's backend store (pgdt-mlflow-db.service): the users and permissions of MLflow's basic-auth app
-- (conf/deploy/mlflow/basic_auth.ini), apart from the tracking and registry database `mlflow` that POSTGRES_DB makes. The image runs
-- this once, as the role mlflow, when it makes a new cluster on an empty volume; MLflow makes its tables in it on its first start.
CREATE DATABASE mlflow_auth OWNER mlflow;
