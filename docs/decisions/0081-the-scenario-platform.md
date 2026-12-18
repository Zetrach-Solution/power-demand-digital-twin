# 0081. The scenario platform: a base case plus a scenario delta, one engine, results in Iceberg, three serving tiers

- Date: 2026-12-15
- Decided by: the project lead, the decisions of 2026-12-15 recorded on epic #1123
  (https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1123#issuecomment-7734984113); drafted by an agent job on four research
  reports and an enterprise red-team review of the same day
- Status: Accepted. The project lead approved pull request #1132, which carried it, on 2026-12-15
  (https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1132#pullrequestreview-6351530166).
- Amends:
  - 0059 point 4, the row `async_jobs`: Celery with Valkey is dropped; a background job is an Airflow DAG run started through the Airflow
    REST API v2 (point 3). Point 7's open item "Polaris against Lakekeeper" is closed by point 2;
  - 0080 point 1, the projection: `lab_data.champion` is not kept as
    a projection; the MLflow alias is the only champion pointer (point 8);
  - 0080 point 2, in part: its batch inference pipeline is the one generic `estimate_run`, whose Param names the registered model; the
    calibration pipelines stay per model family. Point 6 (what-if is a simulation job tracked by MLflow) is extended, not changed;
  - 0019 §1, Storage, for scenario results: they go to the Iceberg lake of 0045 and 0060, not to a separate GeoParquet and Zarr lake.

## Context

The product is an outside-in planning digital twin: hourly baselines for every distribution substation, from public data only. Buyers
(developers of PV, grid batteries and data centres, and an industry consortium) ask the next question: what happens at a substation if a
given amount of PV, load or storage is added, or if the weather is another year's. Today one answer exists, the indicative headroom
(`dt/publish/headroom.py`, loaded by `db/pub/load_headroom.py`), computed once per build and served read-only by the API (`dt/api/`, GET
routes only). Members cannot submit a scenario.

Four research reports of 2026-12-15 (industry practice, orchestration, data, red team; the Lead's state folder,
`whatif_platform_research_2026-12-15.md`) agree on the pattern: a base case plus a scenario delta, run by one engine. The red team found
three places that hold the champion, three candidate stores for results (0045 Iceberg, 0019's lake, `load_headroom.py`), and Celery and Ray
named for background work that nothing runs. The project lead decided the points below on 2026-12-15 and ruled that the platform is judged
as an enterprise planning digital twin.

## Decision

1. **A scenario is data: a base case plus a scenario delta.**
   - A scenario spec names a versioned base case (the registered estimate model resolved through its MLflow alias to a version and run, and
     the weather year), an ordered list of typed modifications, and parameters. The first modification types are add PV, add load, add
     storage and swap the weather year.
   - One scenario engine runs every scenario. A new kind of scenario adds a modification type, never a pipeline.
   - A modification type is a pydantic model plus one function, `apply(base_case, spec) -> delta`, discovered through the Python entry-point
     group `pddt.scenarios`. Entry points are for modification types only; engines are found through the MLflow registry (point 4), so each
     concern has one discovery mechanism.
   - The spec is a pydantic model whose modifications are a discriminated union over the registered types. Its JSON Schema is the Airflow
     Param schema of `scenario_run` and the FastAPI request body; there is no second schema and no homegrown scenario language.
   - A spec is registered as an immutable scenario version: its content hash (SHA-256 of the canonical JSON, RFC 8785) is its identity, and
     it carries a pointer to its parent version. Registering the same spec twice returns the same version. The registry is append-only.
     Specs the team maintains are files in git, registered through the same path as a member's.
   - A scenario result is the delta and its KPIs against the base case, keyed by (scenario version, run, station, hour).
   - Each modification type states its own metamorphic property, checked by property-based tests that compare two runs differing
     in that one modification, the scenario's other modifications held fixed:
     - every type: an empty scenario delta reproduces the base case exactly;
     - add PV (D1): a larger addition never lowers curtailed energy or reverse-flow hours;
     - add load: a larger addition never raises curtailed energy;
     - add storage: a larger addition never raises curtailed energy, and the storage stays within its energy and power limits in every hour;
     - swap the weather year: no size property; swapping to the base case's own weather year reproduces the base case exactly.
   - The scenario engine is not an estimate engine: it does not implement `BaseEngine` of `dt/engine/interface.py`, whose `fit` takes no
     data. Engine class W (decision 0036) is the scenario engine's tag in MLflow.
2. **Scenario results go to Apache Iceberg tables with a REST catalog** (0045, 0060).
   - PyIceberg writes them, on local disk first and S3-compatible storage (0060) later; DuckDB reads them by snapshot.
   - The KPIs and curves that the API and the map serve are dbt models in the publication database, built from the Iceberg tables. The dbt
     path that reads Iceberg (dbt-duckdb attaching the catalog, with the publication database as target) is confirmed by the first slice.
   - The catalog is Apache Polaris; the comparison is below. Lakekeeper is the fallback if Polaris fails its smoke test (issue #459).
3. **Two generic Airflow 3 DAGs: `estimate_run` and `scenario_run`.**
   - Each has typed Params (for `scenario_run`, the spec's JSON Schema), maps its work over areas with dynamic task mapping, and declares
     its Iceberg tables and dbt models as asset outlets.
   - On-demand runs are triggered through the Airflow REST API v2 (`POST /api/v2/dags/{dag_id}/dagRuns`). The scenario engine runs in an
     image built from the lock with `@task.docker` (0080 point 2).
   - No dag-factory or YAML DAGs, no Celery, RQ or Ray, no FastAPI background tasks. Airflow stays the only scheduler of data jobs (0070).
4. **Each scenario run is an MLflow run** (0080).
   - It logs the parameters, the resolved spec with `mlflow.log_dict`, its inputs with `mlflow.log_input` (the base case's run and the
     Iceberg snapshots read), summary metrics, and the tag `dag_run_id`.
   - The base case's engine comes from the MLflow registry through its alias (`models:/<name>@champion`), resolved once when the run
     starts and logged, so a rerun of the same scenario version reads the same base case.
5. **Three serving tiers.**
   1. *Precomputed sensitivity curves:* for every station, the KPIs over a sweep of added sizes, built by `scenario_run` on each new base
      case. They serve the map and screening.
   2. *Single-station compute:* answered from the precomputed results, or by a sidecar running the champion's scenario image on loopback.
      **Model code never enters the API image.**
   3. *Asynchronous national runs,* by the Async Request-Reply pattern: the request returns `202 Accepted` with a `Location` header; a
      status endpoint reports the run's state, mapped from the DAG run; the results are read when it succeeds.
6. **The API write path is built now.**
   - Members submit scenario specs and start runs.
   - Tenant isolation by Keycloak organisation: every scenario version, run and result carries the member's organisation, and reads are
     filtered by it in the database (row-level security), not only in the API.
   - Per-member quotas and rate limits at the gateway (Caddy, concern `api_process`).
   - Input bounds in the spec's pydantic model; a cost cap per run (stations times modifications) and per organisation (concurrent runs,
     through an Airflow pool); a retention period for member results, after which a maintenance task deletes their rows and expires the
     Iceberg snapshots.
   - An audit log: every write request (subject, organisation, spec hash, decision, run) is a line of the API's existing disclosure audit
     record (`dt/disclosure`, `PGDT_AUDIT_PATH`), extended, not duplicated.
   - The API reaches Airflow with a service credential whose role may trigger and read `scenario_run` and nothing else.
   - The limits' values are set in the write path's pull request and recorded there, not here.
7. **The first modification type is D1, added PV** (epic #1123).
   - It adds a PV size at a station, shaped by the base case's own hourly PV profile, and reports reverse-flow hours and curtailed energy
     against 90 percent of the operating capacity, the default operating margin of UK Power Networks' curtailment assessment. At a single
     transformer the method's sensitivity factor is 1 and the added PV is last in, so it is curtailed first; the assessment becomes
     arithmetic on the hourly series.
   - The indicative headroom merges into the scenario job as tier 1: `scenario_run` computes it on the base case with
     `dt/publish/headroom.py`'s rule (the Validator's ruling stays the authority), writes it to Iceberg, and dbt builds the served headroom tables.
8. **Cleanup ordered by this record** (each is a consequence, below): one champion pointer, one result store, no Celery or Ray.
9. **Positioning.** The product is an outside-in planning digital twin for buyers who have no access to a utility's network model. It
   complements utility tools such as Siemens Gridscale X and GE Vernova GridOS and does not compete with them. A CIM (IEC 61968/61970)
   export is in the radar's Assess ring.

### The catalog: Apache Polaris against Lakekeeper

Both on one rootless host, zero licence cost, sources read 2026-12-15.

| | Apache Polaris | Lakekeeper |
|---|---|---|
| governance | Apache Software Foundation top-level project; graduated 2026-02-18, announced 2026-02-19 ([Polaris blog](https://polaris.apache.org/blog/2026/02/19/apache-polaris-graduates-to-top-level-project/); [ASF press release, 2026-03-05](https://news.apache.org/foundation/entry/the-apache-software-foundation-graduates-two-open-source-projects-from-incubator)) | one vendor (Vakamo), Apache-2.0; a commercial edition, Lakekeeper+ ([docs](https://docs.lakekeeper.io/)) |
| latest release | 1.9.1, 2026-11-29 ([downloads](https://polaris.apache.org/downloads/)) | 0.15.3, 2026-12-11, pre-1.0 ([releases](https://github.com/lakekeeper/lakekeeper/releases)) |
| runtime | a JVM service (Quarkus) | one Rust binary, no JVM ([README](https://github.com/lakekeeper/lakekeeper)) |
| metadata store | PostgreSQL through JDBC ([1.9.1 docs](https://polaris.apache.org/releases/1.9.1/)) | PostgreSQL only ([README](https://github.com/lakekeeper/lakekeeper)) |
| authorisation | built-in RBAC (principal and catalog roles); OPA optional as an external decision point | OpenFGA, a second service; Cedar only in Lakekeeper+ |
| identity | external identity providers; a Keycloak guide | any OpenID Connect provider |
| credentials | vends temporary storage credentials | vends credentials, and remote signing for S3 |
| Terraform | community provider `baptistegh/polaris` (0060) | its provider labelled not production-ready (0060, 2026-12-06) |

**Recommendation: Polaris.** It is governed by a foundation rather than one vendor, which a buyer's procurement weighs; it authorises
without a second service; its release line is past 1.0; and it is already 0060's choice and the registry's target, so nothing changes.
Its cost is a heavier JVM footprint than Lakekeeper's single binary. Revisit when Polaris's smoke test (#459) fails on ESI, or Lakekeeper
reaches 1.0 with fine-grained authorisation that needs no second service.

## Mainstream equivalent

A base case plus a scenario delta is how planning tools hold studies: PSS SINCAL variants, PowSyBl and GridSuite network modifications,
Power Grid Model update datasets, NREL DISCO, NESO's Future Energy Scenarios and the distribution operators' DFES pathway tables. Each
stores a baseline and typed changes and runs one engine. The pieces are bought: pydantic and JSON Schema for the spec, Airflow Params and the
REST API v2 for runs, MLflow runs for tracking, Iceberg with a REST catalog for results, dbt for served models, Keycloak organisations for
tenancy, Microsoft's Async Request-Reply pattern for long requests. What stays ours is each modification type's `apply` and its KPIs.

## Rejected alternatives

- FMI/FMU and HELICS co-simulation: built to couple running simulators; one engine on hourly series needs no coupling.
- Kubernetes: one host runs every service (0059 point 6).
- A feature store: no online need; dbt models are the inputs (0080).
- Streaming: the inputs follow the data's own calendar (`docs/REJECTED.md`, "Real-time processing").
- A homegrown scenario language: the pydantic spec and its JSON Schema are the language.
- TimescaleDB: dropped by 0061; long history and results go to Iceberg.
- pandapower or PowSyBl: until a network topology exists (0080 point 6; `docs/REJECTED.md`).
- Celery, RQ, Ray and FastAPI background tasks: a second job runner beside Airflow.
- dag-factory or YAML DAGs: two generic DAGs with typed Params need no generator.
- Run-partitioned PostgreSQL tables for raw results (the data report's proposal): Iceberg was decided (0045).
- Lakekeeper as the catalog: see the comparison; it stays the fallback.

## Consequences

- **One champion pointer.** The champion lives only in the MLflow alias. `conf/model/engines/*.yaml`'s aliases and the mirror
  `dt/engine/mlflow_registry.py` are deleted; `lab_data.champion` gets no new reader and is dropped when its last reader resolves the alias.
- **One result store.** Iceberg holds scenario results; 0019's GeoParquet and Zarr lake is not built for them; `db/pub/load_headroom.py`
  retires when dbt builds the same headroom rows from the scenario job's output, compared row for row by the loader's existing read-back.
- **No Celery or Ray.** The `async_jobs` concern of `docs/architecture/model.yaml` names the Airflow REST API v2 and Async Request-Reply;
  the ROADMAP's Ray mention goes.
- A new kind of what-if is a pull request that adds a modification type, property-based tests of its own stated metamorphic property
  and of the empty-delta identity, and its glossary row.
- The API gains its first write routes, which makes the gateway, Keycloak organisations, row-level security and the audit record part of
  its acceptance; the API's OpenAPI version moves with them.
- Members' scenario results are kept for the retention period only, and the retention is stated to members.
- Every scenario result is labelled as a screening delta against the base case, not a connection decision (glossary, "indicative
  headroom").
- Rules out: a pipeline per scenario kind; model code in the API image; a second schema for the spec; a scenario result read without its
  scenario version; a background job outside Airflow.

## Evidence

- The project lead's decisions of 2026-12-15 in the Lead session; epic #1123.
- The Lead's state folder: `whatif_platform_research_2026-12-15.md` (four research reports) and `enterprise_redteam_2026-12-15.md`.
- UK Power Networks DSO, *Curtailment Assessment: Methodology and Assumptions*, May 2024, §2.1 (last in, first out), §2.2 (sensitivity
  factor) and §3.3 (the default operating margin of 90 percent of the rating):
  [PDF](https://files.dso.ukpowernetworks.co.uk/app/uploads/2024/04/curtailment-report-methodology-and-assumptions.pdf), read 2026-12-15.
- Async Request-Reply pattern, Azure Architecture Center: <https://learn.microsoft.com/en-us/azure/architecture/patterns/async-request-reply>.
- Apache Airflow 3: Params, dynamic task mapping, assets, the stable REST API v2. RFC 8785, JSON Canonicalization Scheme.
- The catalog sources are linked in the comparison table, each read on 2026-12-15.
- Decisions 0019, 0034, 0036, 0045, 0049, 0059, 0060, 0061, 0070, 0080.
