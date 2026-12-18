# 0080. Models run on an MLflow-centred MLOps platform; the manuscript's engine is the first

- Date: 2026-12-15
- Decided by: the project lead: the approving review of this record's pull request, 2026-12-15 (https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1102#pullrequestreview-6350815628); drafted by an agent job for the Lead, revised the same
  day on five primary-source research reports and a red-team review
- Status: accepted when the pull request that carries it merges; amended by 0081 (point 1: the MLflow alias is the only champion
  pointer, no `lab_data.champion` projection; point 2 in part: batch inference is the one generic `estimate_run`); amended by 0082 (point 1 in part:
  each experimentation workspace has an MLflow experiment of its own; point 3: every estimate run, experiments included, also logs its image
  digest, data snapshot ids and the eight KPIs, and published outputs carry the run id internally; point 4: the characterization baseline
  joins the gate; point 8: model change records and open findings; "What retires": the `dt/registry/` row names each replacement and gains
  the hand-written provenance fields of `metadata.build_info`); amended by 0084 (point 8: model governance is framed by NIST AI RMF,
  ISO/IEC 42001 and the METI AI Guidelines, not by bank supervision)
- Amends:
  - 0034 point 1, the registry: the engine registry (`conf/model/engines/`, `dt/engine/registry.py`) becomes the MLflow Model Registry,
    whose aliases are the one source of truth for the champion. The rest of point 1 stands: one national champion by default, every
    consumer reads the champion, and a challenger's output stays out of the shared tables;
  - 0037 points 2, 4 and 6: the engine keeps the scikit-learn estimator API and is logged as an MLflow pyfunc (point 2); its package is
    the clean-room repository restructured (point 2); every run is an MLflow run (point 4); the challenger passes point 4 of this record's
    gate and is promoted by an alias (point 6). Its principle stands: an engine is rebuilt behind the interface, never copied in;
  - 0050 point 5, for this intake only: the manuscript's engine is promoted on FY2024 data, not frozen and then scored forward on data
    loaded later. Point 5 binds every other research result as before;
  - 0026 points 1, 3 and 4, for models: a model's version is its MLflow registry version, and what production runs is named by a
    `data-platform-X.Y.Z` release; no new `estimate-X.Y.Z` tag is set. `estimate-0.6.5` stays the name of the existing baseline;
  - 0069 point 1, in part: the scoring half of the hold-out contract of decision 0036 (development folds, a sealed hold-out scored once
    per frozen candidate, the ledger) returns as the promotion gate's protocol. Its access fence (training views, row-level security, the
    C17 checks) stays out of the system;
  - 0049, its Decision table's row "Which run is current, and what MLflow is for", with that row's echoes in "Mainstream equivalent"
    ("Which run is current") and in "Consequences" ("a champion alias in MLflow" among what it rules out): the MLflow alias `@champion`
    is the single source of which model version is current, and MLflow is read to decide it; `lab_data.champion` becomes its projection,
    written only by the promotion job. 0049's reason, that two champions would drift, is met by one source and a projection (point 1);
  - `docs/REJECTED.md`, "Decided not to build", the AC power-flow entry: reopened for what-if scenarios where network data exist
    (point 6).

## Context

The production estimate's model is estimate-0.6.5 (`dt/engine/estimate/v6_5`), research-grade code wired into scripts. Decision 0034's
seam put an interface and a homegrown registry around it (`conf/model/engines/national_estimate.yaml`, `dt/engine/registry.py`,
`dt/engine/interface.py`); the champion is also a row of its own table (`lab_data.champion`); its run records are `dt/registry/`'s own;
`dt/engine/mlflow_registry.py` mirrors the registry's YAML into an MLflow registry, and nothing but its tests calls it. The MLflow server it
was written for, `pgdt-mlflow.service` of `pgdt-svc` on a SQLite store, is written and never enabled. The research lane's scorer,
`orchestration/scoring_service.py`, scores CV-RMSE and logs to MLflow by hand.

On 2026-12-15, in the Lead session, the project lead said, paraphrased:
- the platform must also host what-if simulation engines, forecasting engines and blackbox models, not only the estimate;
- it is built as a large company would build it in 2026, from bought, mainstream products before anything homegrown;
- it is fixed once, as a platform, rather than patched one model at a time.

The strongest argument against, raised by two of the research reports, is that a platform is more than one yearly whitebox model needs.
The planned forecasting, machine-learning and what-if engines answer it; the footprint is kept to what they need (point 1).

**The evidence for the first model.** The manuscript's evaluator, now the evaluation harness (`dt/validate/evaluation_harness.py`,
issue #1100), computes eight load-weighted median metrics over the calibration area's metered substations, reverse-flow episodes removed.
On the same substations and FY2024, the clean-room implementation of the manuscript's estimator scores better than production
estimate-0.6.5 on every one of the eight KPIs. TEPCO is the calibration area of both engines, where truth may be read to score (decision 0069:
the validation firewall is a research rule), so both scores are in-sample. estimate-0.6.5 also has no PV hosting bound: a share of TEPCO substations carry more
certified PV than their transformer capacity. The manuscript's estimator bounds PV by transformer capacity and passes the excess to the
nearest substations with room.

The figures are not typed here (discipline 2), and the measured flows behind them stay private. They are in the Lead's evaluation record
(private), and phase 2's onboarding logs them as an MLflow evaluation run. `docs/key_numbers.json` changes only in phase 3.

The project lead also ruled that the estimate's KPIs are the manuscript's eight metrics and that CV-RMSE is retired as a KPI (issue #1100).
That ruling is #1100's; this record uses the eight metrics in the promotion gate.

## Decision

1. **MLflow Tracking and the MLflow Model Registry are the one record of runs and models.**
   - MLflow open source, pinned at 3.18.x in `requirements_lock.txt`. The footprint is tracking and the registry only: no AI gateway, no
     model serving, no tracing.
   - One experiment per engine; one registered model per engine, its versions numbered by the registry.
   - Aliases only: `@champion`, the version production runs, and `@challenger`, the version scored beside it. Registry stages are
     deprecated and not used. A consumer resolves `models:/<name>@champion`, never a version number or a run id (0034 point 1's
     literal-run-id rule, extended). The engine class (decision 0036, kept by 0069 as metadata) is a tag of the registered model.
   - The aliases are the one source of truth. `lab_data.champion` becomes a projection that the promotion job writes from the alias, and
     nothing else writes it; it retires when no reader is left.
   - The server runs on ESI under the data platform account `pgdt-svc`, bound to loopback. Its back-end store is a database and role of its
     own (`mlflow`) on ESI's PostgreSQL, not a schema of the warehouse; MLflow's file store has been refused since 3.13. Its artifacts are
     a host directory served through the server (`--serve-artifacts`), so no client writes the directory directly.
   - Every upgrade, minor ones included: back up the database and the artifact directory, stop the writers, run `mlflow db upgrade`.
   - Permissions are MLflow's built-in basic authentication with its role-based access control (3.13 and later): per-experiment and
     per-model permissions, service accounts for the DAGs, and only the promotion service account may set `@champion`. People sign in
     through the existing Keycloak, by mlflow-oidc-auth or by oauth2-proxy in front; oauth2-proxy authenticates only and grants no
     permission. Phase 1 tests the Keycloak path and picks one. A machine reaches the server with a client-credentials token.
   - Lineage: the Airflow OpenLineage provider sends each run's reads and writes to the existing Marquez.
2. **Every whitebox or blackbox model is a pyfunc in an image built from the lock.**
   - A model is logged as a models-from-code pyfunc (`mlflow.pyfunc.log_model` with `python_model` given as a file path), with a model
     signature declaring its input schema, output schema and the parameters `predict` accepts.
   - The runtime is a container image built from `requirements_lock.txt`, pushed to GHCR and promoted by digest (decision 0051). Each
     registry version is tagged with its image digest and its git sha. The image carries an SBOM (Syft), a vulnerability scan (Trivy) and
     a GitHub artifact attestation.
   - Airflow 3.4.x (an upgrade from the installed 3.3.1) with the LocalExecutor runs every model; it stays the only scheduler of data jobs
     (decision 0070 point 1). A task runs the model's image with `@task.docker`, or a pure-Python engine in a prebuilt interpreter from the
     same lock with `@task.external_python`; `@task.virtualenv`, which builds an environment at run time, is never used. The MLflow client
     is called directly; the deprecated Astronomer MLflow provider is not used.
   - Each model family has two DAGs. The **calibration pipeline**: the dbt features, data checks, `fit`, scoring, the gate of point 4 on
     the recorded metrics, an optional human approval (`ApprovalOperator`), registration. The **batch inference pipeline**: scheduled on
     the dbt features' Assets and the registry's Asset, it loads `@champion`, runs `predict` area by area, loads the results with `COPY` and checks them.
   - Outputs are immutable: every output row carries the run id and the model version. Consumers read through a view that names the
     champion's run; the publication layer is derived from the warehouse, never written separately.
3. **A model's inputs are dbt models with enforced contracts and reproducible by content.**
   - A model reads only dbt models whose contract (`contract: {enforced: true}`) fixes their columns and types; dbt data tests are the
     input gate.
   - Inputs are append-only and keyed by run. A reference table that changes in place is a dbt snapshot.
   - Each run logs a full-content SQL hash of each input, the git sha and the dbt manifest's hash. `mlflow.data` digests hash only the
     first 10,000 rows, so they are not the reproducibility record. A release run also logs a Parquet export of its inputs.
4. **Promotion is gated by the evaluation harness on a registered protocol and approved by the project lead.**
   - The protocol is the scoring half of the retired hold-out contract (decision 0036; its §5.5 and §6). Selection (structure,
     parameters, thresholds, stopping) uses grouped, time-blocked development folds only. The sealed hold-out is scored once per frozen
     candidate, and every scoring is recorded in its ledger (split, engine, version, time, metrics); a candidate changed after a hold-out
     score has made that set a development set for its lineage. The Validator registers the split before any candidate is scored with it.
   - TEPCO is the calibration area, where truth may be read to score (decision 0069); a TEPCO score of an engine calibrated
     there is in-sample and is reported as such.
   - The scoring is the evaluation harness, `dt/validate/evaluation_harness.py` (#1100), the same code for every engine; its figures are
     logged with `mlflow.log_metrics`. The gate is `mlflow.validate_evaluation_results` with a `MetricThreshold` per metric.
   - One primary metric, the hourly error rate. The other seven KPIs are guardrail metrics, each with a tolerance against the champion.
     Each figure carries a bootstrap confidence interval over stations. The KPIs are reported per area and per stratum (measurement
     layer, capacity tercile, season), never as one pooled figure alone. The tolerances and the bootstrap are fixed in phase 2's pull
     request, before any challenger is scored with them (decision 0026 point 4).
   - A challenger that passes is promoted in a `data-platform-X.Y.Z` release that the project lead approves for production
     (`promote.yml`, its `production` environment's reviewer). The promotion service account moves `@champion`, writes the
     `lab_data.champion` projection and repoints the consumers' view. The release's changelog entry names the model, its version, its
     baseline (the previous champion's version) and the harness's figures (decision 0026 point 5).
   - Rollback moves `@champion` back and repoints the view to the previous version's run, whose outputs are still in place. The previous
     champion stays runnable for one release: its image digest stays in GHCR and its version is not archived before the next release.
5. **Monitoring stays on the existing stack.** dbt tests gate the inputs; output checks and the KPI tables live in PostgreSQL; Grafana
   reads them through its PostgreSQL data source (decision 0058). Evidently is not adopted now (see "Mainstream equivalent"); drift
   monitoring is revisited with the first machine-learning model.
6. **What-if is a simulation job tracked by MLflow, not a pyfunc.**
   - A simulation job reads a versioned scenario table, writes results keyed by run, and persists the scenario's resolved configuration;
     MLflow tracks the run (its parameters, and the resolved configuration as an artifact). Its output is a scenario result, never an
     estimate or a forecast.
   - The first tier is substation-level load headroom and reverse-flow headroom: the 8,760-hour estimate of a scenario against the
     substation's operating capacity, the basis TEPCO's own available-capacity maps use. It needs no network model.
   - A network tier runs pandapower 3.x, with Power Grid Model as an optional backend, in the Python stack; OpenDSS (with NREL DISCO) if
     unbalanced feeders are modelled. This reopens the AC power-flow entry of `docs/REJECTED.md` for what-if, on the project lead's ruling
     that the platform hosts what-if simulation. Its other reason stands: Japan publishes no feeder topology and no distribution
     impedances, so the network tier waits for network data, and its pull request states which data and line types it runs on.
7. **The first model onboarded is the manuscript's engine, from its clean-room implementation.**
   - The clean-room implementation (`SubstationLoadEngine`, a repository the Lead holds) is written to the manuscript's specification: its
     Method, Data and Evaluation sections and its parameter table. It reproduces the manuscript's published estimate; the agreement and
     every known difference are in the Lead's evaluation record (private).
   - That repository is the rebuild decision 0037 asks for. It is restructured as an estimator with the scikit-learn estimator API: `fit`
     is the calibration (the constants, in the calibration area) and `predict` is batch inference (the national hourly estimate, from
     public inputs only). Feature preparation is a module separate from the estimator. Evaluation and validation are steps of the pipelines
     of point 2, not methods of the estimator. Nothing is copied from the Paper A workspace.
   - The package lives in this repository as `packages/substation-load/` (point 9). It is named for the method, never for a version
     (decisions 0026, 0037 point 2), and the name is in `docs/GLOSSARY.md`.
   - Its pull request declares its engine class (decision 0036).
8. **Model risk management.** Each production model is governed by the three elements of model risk management in the Federal Reserve's
   SR 26-2 and the OCC's Bulletin 2026-13, which superseded SR 11-7 in April 2026: conceptual soundness, ongoing monitoring (point 5) and
   outcomes analysis (point 4), with the NIST AI Risk Management Framework as the vocabulary for an AI model. The record is the model's
   card (`docs/MODEL_CARD.md` for the estimate, decision 0069 point 2). Uncertainty is quantified now by a parameter bootstrap
   (OpenTURNS where it helps); conformal intervals (MAPIE) wait for a machine-learning model, and a calibration of them on truth outside the
   calibration area is declared on its card.
9. **Each model package is owned by the estimation role.** A model's package lives under `packages/<model>/`, and its owner is the
   estimation role. Once this decision merges, `governance/policies/roles.yaml` gains the line
   `packages/substation-load/: {owner: estimation, tier: full}` for the first package, so the project lead approves that grant through this
   record (the approving review linked under Decided by); the pull request that adds the line cites this point.

### Phases

Each phase is a set of pull requests.

| phase | what lands | approval beyond review |
|---|---|---|
| 0 | this record | the project lead's, given 2026-12-15 |
| 1 | the MLflow server on ESI: its unit on `pgdt-svc` (a unit file, decision 0079), its database and role, its artifact directory, basic authentication with its service accounts, the Keycloak sign-in, the OpenLineage route to Marquez, and restic backups of the database and the directory (decision 0071) | none; the Lead's host steps |
| 2 | the manuscript's engine as an estimator package, a pyfunc with its signature, an image, dbt input contracts, the calibration and batch inference DAGs; the harness's runs of both engines, the registered split and ledger, the tolerances and the bootstrap; a shadow run beside estimate-0.6.5 as `@challenger` | none |
| 3 | the alias switch (`@champion` to the manuscript's engine) and the KPI swap in `docs/key_numbers.json`, in one data-platform release | the project lead's, for each |
| 4 | estimate-0.6.5 retired, with the homegrown pieces listed below | none |
| 5 | what-if, first tier; the first machine-learning model, and drift monitoring revisited with it | none |

### What retires

Each piece is deleted in the pull request that lands its replacement, at the latest in phase 4.

| piece | what it does today | retires when |
|---|---|---|
| `pgdt-mlflow.service` of `pgdt-svc` (`conf/deploy/host_tasks.yaml`, `svc_host_services`; written and never enabled) and the scripts only it runs, `orchestration/wsl/start_mlflow.sh`, `stop_mlflow.sh`, `status_mlflow.sh`, `check_mlflow_listener.sh`, `mlflow_env.sh` | a tracking server on a SQLite store; the WSL system unit of the same name already left with 0070 point 4 | phase 1's server unit lands |
| `dt/engine/mlflow_registry.py` and `tests/unit/test_engine_mlflow.py` | mirrors the registry's YAML into MLflow; no caller but its tests | the first model version is registered from a logged pyfunc (phase 2) |
| `orchestration/scoring_service.py` and `tests/unit/test_scoring_service.py` | the research lane's scorer: CV-RMSE on TEPCO, logged to MLflow by hand | the evaluation harness scores estimate-0.6.5 and the manuscript's engine on the eight KPIs in the shadow run (phase 2) |
| the run fingerprint and reproduce records of `dt/registry/` (`fingerprint.py`, `reproduce.py`, `run_record.py`, `runs.py`, `derived.py`), where MLflow supersedes them | a run's code, parameters, input state (row counts and latest rows) and derived quantities, in its own records | every engine run is an MLflow run carrying the git sha, the parameters, the inputs' full-content hashes, the dbt manifest hash and the derived quantities (discipline 5), and the published figures' provenance (`dt/publish/build_record.py`, `gen_key_numbers.py`) reads the champion's MLflow run. The records of earlier runs stay as history; their tables are append-only |
| the engine registry and interface of 0034: `conf/model/engines/`, `dt/engine/registry.py`, `dt/engine/interface.py`; `lab_data.champion` as a source | resolve the champion for persist and `governance/engine_equivalence.py` | no caller resolves an engine through them (phase 4); the table stays a projection while anything reads it |
| estimate-0.6.5: `dt/engine/estimate/v6_5`, `conf/model/v6_5.yaml`, its calibration artifact | the production estimate | the manuscript's engine is `@champion` in a production release and the one-release window of point 4 has passed. The tag `estimate-0.6.5` stays |

## Mainstream equivalent

This is the ordinary open-source MLOps stack of 2026 for batch models on one host: an experiment tracker and model registry with aliases
(MLflow), one packaged model format with a declared schema (models-from-code pyfuncs with signatures), one image per model built from the
lock and promoted by digest, separate training and batch inference pipelines on the workflow scheduler, enforced transformation-layer
contracts and data tests at the model's input (dbt; the Thoughtworks Technology Radar, volume 35, places data contracts in Adopt), a
registered evaluation protocol with a sealed hold-out, and human approval as the production gate. Every part is bought; what stays ours is
each model's code and the eight KPI functions of the evaluation harness.

Held for now:

| Mainstream | What we use instead | Why not now | Revisit when |
|---|---|---|---|
| A managed ML platform (Databricks, SageMaker, Vertex AI) | MLflow open source on ESI | no spend, and the data stay on ESI until they are released | the platform leaves the single host |
| Online model serving (KServe, Seldon, BentoML) | batch inference by Airflow | no Kubernetes (decision 0059 point 6), and no consumer asks a model online; BentoML has changed ownership | a consumer needs a model's answer within a request |
| An object store for MLflow artifacts | a host directory behind the tracking server | the lakehouse's object store (decision 0060, SeaweedFS) is not running yet; MinIO is not used, being in maintenance mode | the lakehouse's store runs; the artifact root moves there |
| Drift monitoring (Evidently) | dbt tests, output checks and KPI tables in PostgreSQL, Grafana | Evidently Cloud is withdrawn and its Grafana integration is unsupported; a yearly batch gives drift little signal | the first machine-learning model |
| A forecasting framework (OpenSTEF 4, MLflow-backed, with its backtesting pattern) | none yet | no forecasting engine yet | the forecasting lane starts, after its stability is checked |

Ruled out:

| Product | Why |
|---|---|
| Weights & Biases, self-managed | needs Kubernetes and MySQL, and a commercial licence |
| Kubeflow (Model Registry, Pipelines) | needs Kubernetes |
| ClearML | its server is under SSPL |
| ZenML, Kedro | a second pipeline framework beside Airflow and dbt (decision 0070 point 1) |
| Metaflow | a second orchestrator, and its ownership has changed; not needed for batch |
| Neptune, MLEM, Aim | discontinued or unmaintained |
| Feast | a feature store with no online need; its PostgreSQL offline store is a contributed plugin. dbt models are the features |
| whylogs and WhyLabs, Deepchecks, NannyML, Great Expectations Cloud, Soda Core 4, Arize Phoenix | stale, a source-available licence (Soda Core 4, Elastic License 2.0), or built for LLMs (Phoenix); dbt tests cover the input checks |
| the Astronomer MLflow provider for Airflow | deprecated; the MLflow client is called directly |

## Consequences

- One record of runs and models. An experiment's run id (decision 0026 point 3) is its MLflow run id, and a second registry or run record
  beside MLflow is a second mechanism for the concern `mlops` of `docs/architecture/model.yaml` (contract C44). That concern names the
  MLflow server canonical in phase 1 and drops `dt/registry/` in phase 4.
- Every new model arrives as a pyfunc in an image built from the lock, reads only contracted dbt models, runs under Airflow, writes
  immutable run-keyed outputs and is promoted by an alias in an approved release; a simulation job differs only in being tracked rather
  than registered. Nothing in the platform is specific to the estimate.
- The promotion gate is a registered protocol: development folds for selection, a sealed hold-out scored once per frozen candidate and
  ledgered, one primary metric and guardrails with intervals, per area and stratum, fixed before the challenger is scored.
- Rollback is a repoint of an alias and a view, not a rewrite of outputs.
- The MLflow database and artifact directory are small stores under restic (decision 0071).
- No `proprietary` data enters a production model's image, inputs or MLflow artifacts (CLAUDE.md).
- Rules out: a model run outside Airflow; a model reading a table that is not a contracted dbt model; a consumer reading a version number
  or a run id instead of the alias or the view; any person or job but the promotion service account moving `@champion`; an image built
  separately for staging and production; `@task.virtualenv`; any file copied from the Paper A workspace.
- Decisions 0026, 0034, 0037, 0049, 0050 and 0069, and the entry of `docs/REJECTED.md`, carry a forward pointer to this record.

## Evidence

- The project lead's approving review of 2026-12-15 (https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1102#pullrequestreview-6350815628); issue #1100 (the KPIs).
- Five research reports and a red-team review of 2026-12-15 (registry and tracking, orchestration, grid digital twins, evaluation and
  monitoring, red team), summarised with their primary sources in the Lead's state folder (`model_platform_research_2026-12-15.md`).
- The evaluation figures and the PV hosting bound's counts: the Lead's evaluation record (private), and the MLflow evaluation run that
  phase 2's onboarding logs. The harness is held to the manuscript's evaluator by `tests/unit/test_evaluation_harness.py`.
- The hold-out contract's last text: `docs/HOLDOUT_CONTRACT.md` at the parent of `9f5fc2f3d` (removed by issue #727, decision 0069).
- MLflow documentation (Model Registry aliases, models from code, model signatures, `mlflow.validate_evaluation_results`, basic
  authentication, `mlflow db upgrade`); Apache Airflow 3 (`@task.docker`, `@task.external_python`, Assets, the OpenLineage provider);
  dbt model contracts and snapshots; pandapower, Power Grid Model, OpenDSS; Federal Reserve SR 26-2 and OCC Bulletin 2026-13; the NIST AI
  Risk Management Framework.
- Decisions 0026, 0034, 0036, 0037, 0049, 0050, 0051, 0058, 0059, 0060, 0069, 0070, 0071, 0079.
