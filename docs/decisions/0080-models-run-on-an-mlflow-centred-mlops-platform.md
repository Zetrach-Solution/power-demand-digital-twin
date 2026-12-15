# 0080. Models run on an MLflow-centred MLOps platform; the manuscript's engine is the first

- Date: 2026-12-15
- Decided by: the project lead, in the Lead session (the approval of 2026-12-15); drafted by an agent job for the Lead
- Status: accepted when the pull request that carries it merges
- Amends:
  - 0034 point 1, the registry: the engine registry (`conf/model/engines/`, `dt/engine/registry.py`) becomes the MLflow Model Registry,
    and the aliases champion and challenger live there. The rest of point 1 stands: one national champion by default, every consumer reads
    the champion, and a challenger's output stays out of the shared tables;
  - 0037 points 1, 2, 4 and 6: the engine interface becomes the MLflow pyfunc (points 1 and 2), the engine's package is the clean-room
    repository restructured (point 2), every run is an MLflow run (point 4), and the challenger is scored by the evaluation harness and
    promoted by an alias in a data-platform release (point 6). Its principle stands: an engine is rebuilt behind the interface, never copied
    in;
  - 0050 point 5, for this intake only: the manuscript's engine is promoted on the FY2024 evaluation set, not frozen and scored forward on
    data loaded later. Point 5 binds every other research result as before;
  - 0026 points 1, 3 and 4, for models: a model's version is its MLflow registry version, and what production runs is named by a
    `data-platform-X.Y.Z` release; no new `estimate-X.Y.Z` tag is set. `estimate-0.6.5` stays the name of the existing baseline;
  - `docs/REJECTED.md`, "Decided not to build", the AC power-flow entry: reopened for what-if scenarios (point 6).

## Context

The production estimate's model is estimate-0.6.5 (`dt/engine/estimate/v6_5`), research-grade code wired into scripts. Decision 0034's
seam put an interface and a homegrown registry around it (`conf/model/engines/national_estimate.yaml`, `dt/engine/registry.py`,
`dt/engine/interface.py`); its run records are `dt/registry/`'s own; `dt/engine/mlflow_registry.py` mirrors the registry's YAML into an
MLflow registry, and nothing but its tests calls it. The MLflow server it was written for, `pgdt-mlflow.service` of `pgdt-svc` on a SQLite
store, is written and never enabled. The research lane's scorer, `orchestration/scoring_service.py`, scores CV-RMSE and logs to MLflow by
hand.

On 2026-12-15, in the Lead session, the project lead said, paraphrased:
- the platform must also host what-if simulation engines, forecasting engines and blackbox models, not only the estimate;
- it is built as a large company would build it in 2026, from bought, mainstream products before anything homegrown;
- it is fixed once, as a platform, rather than patched one model at a time.

**The evidence for the first model.** The manuscript's evaluator computes eight load-weighted median metrics over the metered Tokyo
substations, reverse-flow episodes removed. On the same 1,214 metered TEPCO substations, FY2024, it scores the clean-room implementation of
the manuscript's engine and production estimate-0.6.5 as follows. Tokyo is the calibration area of both engines and the manuscript's own
evaluation set. These figures are evidence for this record, not published figures: `docs/key_numbers.json` changes only in phase 3.

| metric | manuscript engine | estimate-0.6.5 |
|---|---:|---:|
| hourly error rate, % | 15.94 | 19.98 |
| monthly error rate, % | 12.52 | 18.12 |
| annual error rate, % | 12.35 | 16.53 |
| peak error rate, % | 12.52 | 15.76 |
| hourly absolute error, MW | 2.70 | 3.63 |
| annual absolute error, MW | 2.12 | 2.94 |
| peak absolute error, MW | 3.78 | 5.11 |
| correlation | 0.827 | 0.785 |

estimate-0.6.5 also has no PV hosting bound: 105 of 1,354 TEPCO substations have more certified PV than transformer capacity, the largest
6.1 times. The manuscript's engine bounds PV by transformer capacity and passes the excess to the nearest substations with room.

The project lead also ruled that the estimate's KPIs are the manuscript's eight metrics and that CV-RMSE is retired as a KPI (issue #1100).
That ruling is #1100's; this record uses the eight metrics as the promotion gate's metrics.

## Decision

1. **MLflow Tracking and the MLflow Model Registry are the one record of runs and models.**
   - One experiment per engine; one registered model per engine, its versions numbered by the registry.
   - Two aliases: `@champion`, the version production runs, and `@challenger`, the version scored beside it. MLflow's older stages are not
     used. A consumer reads `models:/<name>@champion`, never a version number or a run id (0034 point 1's literal-run-id rule, extended).
   - The engine class (decision 0036, kept by 0069 as metadata) is a tag of the registered model.
   - The tracking server runs on ESI under the data platform account `pgdt-svc`, bound to loopback. Its back-end store is a PostgreSQL
     database of its own on ESI, not a schema of the warehouse. Its artifacts are on the host's disk, served through the server (`mlflow
     server --serve-artifacts`), so no client writes the folder directly; an object store replaces the disk later.
   - Access is through oauth2-proxy in front of the server, signing in against the existing Keycloak. MLflow's own user store is not used.
2. **Every model is an MLflow pyfunc with a model signature.** A whitebox engine, a blackbox learned model and a simulation engine alike
   are saved as `mlflow.pyfunc` models whose signature declares the input schema, the output schema and the parameters `predict` accepts.
   - Each model is built as its own container image, pushed to GHCR and promoted by digest (decision 0051).
   - Airflow runs it: a DAG task with the Docker provider's `DockerOperator` against the account's rootless Docker on the single host. Airflow
     stays the only scheduler of data jobs (decision 0070 point 1).
   - Models run as scheduled batch jobs. An online serving endpoint is not part of this record.
3. **A model's inputs are dbt models with enforced contracts.** A model reads only dbt models whose contract (`contract: {enforced:
   true}`) fixes their columns and types. Each run logs its inputs with `mlflow.data` (`mlflow.log_input`), so the run carries each input's
   source and digest.
4. **Promotion is gated by the evaluation harness and approved by the project lead.**
   - The harness is `mlflow.evaluate` with the eight KPIs as custom metrics (`mlflow.metrics.make_metric`), on the model's registered
     evaluation set (decision 0069 point 2). For the estimate that set is the metered TEPCO substations, FY2024.
   - The rule by which a challenger passes (which KPIs may not get worse, and by how much) is fixed in phase 2's pull request, before any
     challenger is scored with it (decision 0026 point 4).
   - A challenger that passes is promoted by moving `@champion` to its version in a `data-platform-X.Y.Z` release that the project lead
     approves for production (`promote.yml`). The release's changelog entry names the model, its version, its baseline (the previous
     champion's version) and the harness's figures (decision 0026 point 5).
   - Rollback moves `@champion` back to the previous version. The previous champion stays runnable for one release: its version keeps its
     image digest in GHCR and is not archived before the next release.
5. **Monitoring is Evidently, shown in the existing Grafana.** Each scheduled run of a champion gets an Evidently report on its inputs and
   outputs (data drift, prediction drift), logged to its MLflow run; its metrics are shown on the existing Grafana (decision 0058).
6. **What-if is pandapower behind the same pyfunc contract.**
   - pandapower is the power-flow simulation engine. It is a pyfunc model like any other, with its own signature and image.
   - A scenario is a versioned parameter set, logged as an MLflow run (its parameters, and the parameter file as an artifact). Its output is
     a scenario result, never an estimate or a forecast.
   - This reopens the AC power-flow entry of `docs/REJECTED.md` on new evidence: that entry's reason was that "a demand twin does not need
     one", and the project lead has now ruled that the platform hosts what-if simulation. Its other reason stands: distribution impedances
     are not published. Phase 5's pull request states which network data and line types a scenario runs on.
7. **The first model onboarded is the manuscript's engine, from its clean-room implementation.**
   - The clean-room repository (`SubstationLoadEngine`, on the Lead's host at `D:\SubstationLoadEngine`) is written to the manuscript's
     specification: its Method, Data and Evaluation sections and its parameter table. On the 5,948 substations both cover, it agrees with
     the manuscript's published estimate at a median per-station correlation of the hourly series of 0.999999 (its `docs/REPORT.md`, which
     lists every known difference).
   - That repository is the rebuild decision 0037 asks for. It is restructured into three stages behind pyfunc: `calibrate` (the constants,
     in the calibration area), `predict` (the national hourly estimate, from public inputs only) and `evaluate` (the harness's eight
     metrics). Nothing is copied from the Paper A workspace.
   - Whether the package lives in this repository or a repository of its own is phase 2's choice, made by its owner. It is named for the
     method, never for a version, and the name enters `docs/GLOSSARY.md` before it enters code (decisions 0026, 0037 point 2).
   - Its pull request declares its engine class (decision 0036) and its model card (`docs/MODEL_CARD.md`, decision 0069 point 2).

### Phases

Each phase is a set of pull requests.

| phase | what lands | approval beyond review |
|---|---|---|
| 0 | this record | the project lead's, given 2026-12-15 |
| 1 | the MLflow server on ESI: its unit on `pgdt-svc` (a unit file, decision 0079), its PostgreSQL database, its artifact folder, oauth2-proxy with a Keycloak client, and restic backups of the database and the folder (decision 0071) | none; the Lead's host steps |
| 2 | the manuscript's engine as a package, a pyfunc with its signature, a container image, dbt input contracts and an Airflow DAG; the harness and its pass rule; a shadow run beside estimate-0.6.5 as `@challenger` | none |
| 3 | the alias switch (`@champion` to the manuscript's engine) and the KPI swap in `docs/key_numbers.json`, in one data-platform release | the project lead's, for each |
| 4 | estimate-0.6.5 retired, with the homegrown pieces listed below | none |
| 5 | what-if with pandapower, the first blackbox model, Evidently | none |

### What retires

Each piece is deleted in the pull request that lands its replacement, at the latest in phase 4.

| piece | what it does today | retires when |
|---|---|---|
| `pgdt-mlflow.service` of `pgdt-svc` (`conf/deploy/host_tasks.yaml`, `svc_host_services`; written and never enabled) and the scripts only it runs, `orchestration/wsl/start_mlflow.sh`, `stop_mlflow.sh`, `status_mlflow.sh`, `check_mlflow_listener.sh`, `mlflow_env.sh` | a tracking server on a SQLite store; the WSL system unit of the same name already left with 0070 point 4 | phase 1's server unit lands |
| `dt/engine/mlflow_registry.py` and `tests/unit/test_engine_mlflow.py` | mirrors the registry's YAML into MLflow; no caller but its tests | the first model version is registered from a logged pyfunc (phase 2) |
| `orchestration/scoring_service.py` and `tests/unit/test_scoring_service.py` | the research lane's scorer: CV-RMSE on TEPCO, logged to MLflow by hand | the harness scores estimate-0.6.5 and the manuscript's engine in the shadow run (phase 2) |
| the run fingerprint and reproduce records of `dt/registry/` (`fingerprint.py`, `reproduce.py`, `run_record.py`, `runs.py`, `derived.py`), where MLflow supersedes them | a run's code, parameters, input digests and derived quantities, in its own records | every engine run is an MLflow run carrying the commit, the parameters, the input digests (`mlflow.data`) and the derived quantities (discipline 5), and the published figures' provenance (`dt/publish/build_record.py`, `gen_key_numbers.py`) reads the champion's MLflow run. The records of earlier runs stay as history; their tables are append-only |
| the engine registry and interface of 0034: `conf/model/engines/`, `dt/engine/registry.py`, `dt/engine/interface.py` | resolve the champion for persist and `governance/engine_equivalence.py` | no caller resolves an engine through them (phase 4) |
| estimate-0.6.5: `dt/engine/estimate/v6_5`, `conf/model/v6_5.yaml`, its calibration artifact | the production estimate | the manuscript's engine is `@champion` in a production release and the one-release window of point 4 has passed. The tag `estimate-0.6.5` stays |

## Mainstream equivalent

This is the ordinary open-source MLOps stack of 2026: an experiment tracker and model registry with aliases (MLflow), one packaged model
format with a declared schema (the pyfunc flavour and its signature), one container image per model promoted by digest, batch scoring run
by the workflow scheduler, transformation-layer data contracts as the model's input (dbt), an offline evaluation gate before promotion, and
a drift monitor beside the metrics dashboards. Every part is bought; what stays ours is each model's code and the eight KPI functions.

| Mainstream | What we use instead | Why not now | Revisit when |
|---|---|---|---|
| A managed ML platform (Databricks, SageMaker, Vertex AI) | MLflow open source on ESI | no spend, and the data stay on ESI until they are released | the platform leaves the single host |
| Model serving on Kubernetes (KServe, Seldon) | batch runs by Airflow `DockerOperator` | no Kubernetes (decision 0059 point 6), and no consumer asks a model online | a consumer needs a model's answer within a request |
| An object store for MLflow artifacts | the host's disk behind the tracking server | the lakehouse's object store (decision 0060) is not running yet | it runs; the artifact root moves there |
| MLflow's built-in authentication | oauth2-proxy against Keycloak | one identity provider for every web surface | never, while Keycloak is the identity provider |

## Consequences

- One record of runs and models. An experiment's run id (decision 0026 point 3) is its MLflow run id, and a second registry or run record
  beside MLflow is a second mechanism for the concern `mlops` of `docs/architecture/model.yaml` (contract C44). That concern names the
  MLflow server canonical in phase 1 and drops `dt/registry/` in phase 4.
- Every new model, whatever its kind, arrives as a pyfunc in an image, reads only contracted dbt models, runs under Airflow and is promoted
  by an alias in an approved release. Nothing in the platform is specific to the estimate.
- The promotion gate is the harness's figures on a registered evaluation set, fixed before the challenger is scored.
- The MLflow database and artifact folder are small stores under restic (decision 0071).
- No `proprietary` data enters a production model's image, inputs or MLflow artifacts (CLAUDE.md).
- Rules out: a model run outside Airflow; a model reading a table that is not a contracted dbt model; a consumer reading a version number or
  a run id instead of an alias; an image built separately for staging and production; any file copied from the Paper A workspace.
- Decisions 0026, 0034, 0037 and 0050, and the entry of `docs/REJECTED.md`, carry a forward pointer to this record.

## Evidence

- The project lead's approval of 2026-12-15 in the Lead session; issue #1100 (the KPIs).
- The scores above: the clean-room repository's `evaluate` (the manuscript's eight metrics), run on each engine's FY2024 output. Run on
  the manuscript's published estimate, it reproduces the eight published values to 4e-16 (its `docs/REPORT.md`).
- The PV hosting bound: the clean-room repository's `supply_areas.py` and its per-area `pv_bound.csv`.
- MLflow documentation: Model Registry (aliases), the `python_function` flavour, model signatures, `mlflow.data`, `mlflow.evaluate`;
  the Apache Airflow Docker provider (`DockerOperator`); dbt model contracts; Evidently; pandapower; oauth2-proxy (the Keycloak OIDC
  provider).
- Decisions 0026, 0034, 0036, 0037, 0050, 0051, 0058, 0059, 0060, 0069, 0070, 0071, 0079.
