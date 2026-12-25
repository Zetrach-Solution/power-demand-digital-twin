# 0059. Technology selection: the single source for every tool choice

- Date: 2026-12-06
- Decided by: the project lead, in the Lead session (ruling of 2026-12-06); recorded by an agent job (issue #456)
- Status: accepted when this pull request merges; amended by 0081 (point 4, the `async_jobs` row: the Airflow REST API v2, no Celery;
  point 7, the open item Polaris against Lakekeeper: Polaris); amended by 0085 (point 8, where the Terraform state is)
- Amends: nothing. It extends the concern registry of `docs/architecture/model.yaml`; decisions 0049 and 0058 stand.

## Context

The project has chosen tools one at a time, and some concerns still run on homegrown code where a maintained standard exists. The project
lead ruled on 2026-12-06 that one selection is the single source of truth for every tool choice. The place for it already exists: the
concern registry (`concerns` in `docs/architecture/model.yaml`, held by contract C44). A second list would be a second source.

## Decision

1. **The test order for each choice**
   1. The tool serves the need and is maintained under an acceptable licence.
   2. Recognisability as 2026 enterprise mainstream breaks a tie.
   3. Recognisability never adds a component the need does not call for.
2. **Homegrown code stays only where no standard exists**, and the reason is recorded in the concern's `target.why`.
3. **The registry is the list.** Every concern of `model.yaml` has a `target` block: `tool`, `ring` (`adopt`, `trial`, `assess` or `hold`, as
   in a technology radar), `replaces` (the homegrown files the tool retires, or `none`) and `row` (the backlog row, free text). The unit test
   holds every `target` to this shape and every file named in `replaces` to the tree, so a retired file leaves the list in the change that
   deletes it. A choice that is not in the registry is not made; a new tool changes its concern's `target` in a pull request that cites this
   record or a later one.
4. **The target stack.** The table is a reading of the registry, which is the source; if they differ, the registry wins.

   | concern (registry id) | tool | ring |
   |---|---|---|
   | lake table format, catalogue (`lake_table_format`) | Apache Iceberg, Apache Polaris (REST catalogue, metadata in Postgres) | trial |
   | object storage (`object_storage`) | S3-compatible on ESI (MinIO, Ceph RGW or SeaweedFS: chosen in the ADR of E33) | assess |
   | warehouse, spatial (`sql_access`) | PostgreSQL with PostGIS, H3; GeoParquet in the lake | adopt |
   | transformation, data tests (`dataset_catalogue`) | dbt Core, dbt tests and model contracts, dbt source freshness, dbt_utils, elementary | adopt |
   | privilege tests (`privilege_tests`) | pgTAP | trial |
   | code structure rules (`code_structure_rules`) | import-linter, ruff, semgrep | trial |
   | lake compute (`lake_compute`) | DuckDB, PyIceberg | trial |
   | orchestration (`scheduling`) | Apache Airflow 3 (assets, the OpenLineage provider), Astronomer Cosmos for dbt | adopt |
   | ingestion (`ingestion`) | dlt | assess |
   | migrations (`migrations`) | Flyway | trial |
   | backup, PITR (`backups`) | pgBackRest (warehouse), restic (small stores) | trial |
   | locking (`locking`) | Postgres advisory locks, Actions concurrency groups | trial |
   | MLOps (`mlops`) | MLflow (tracking, registry aliases champion and challenger) | adopt |
   | power-system modelling (`power_system_modelling`) | pandapower, PyPSA with linopy, CIM/CGMES vocabulary | assess |
   | async jobs (`async_jobs`) | Celery with Valkey | assess |
   | API, identity, gateway (`api_process`) | FastAPI, Keycloak, Caddy | adopt |
   | observability (`telemetry`, `service_probes`, `status_surfaces`) | OpenTelemetry Collector, Prometheus with blackbox and postgres exporters, Grafana, Loki | trial |
   | lineage (`lineage`) | OpenLineage, Marquez | adopt |
   | host configuration (`host_configuration`) | Ansible | assess |
   | infrastructure as code (`infrastructure_as_code`) | Terraform (HCL, OpenTofu-compatible) | trial |
   | supply chain, images (`stack_definitions`) | GitHub Actions, Dependabot, Syft, Grype, cosign, GHCR, actionlint, zizmor, OpenSSF Scorecard | trial |
   | agent platform (`governance_code`) | anthropics/claude-code-action, actions/create-github-app-token, GitHub's runner scale-set client | assess |
   | docs (`decision_records`) | MADR, MkDocs Material | trial |

   The image scanner is Grype, the one in use: `build_images.yml` scans each image's SBOM with it (`anchore/scan-action` for the GHCR
   images, the pinned release binary for the host's record), and no second scanner runs. Amended 2026-12-14 (#876).

   Where the registry has no concern for a row of the issue's table, this change adds one (`lake_compute`, `ingestion`, `migrations`,
   `locking`, `code_structure_rules`, `privilege_tests`, `domain_logic`) so that no second list is needed.
5. **Kept as domain logic, ring `adopt`, `replaces: none`**, because none has an off-the-shelf equivalent (concern `domain_logic`):
   - the validation firewall (C17, `governance/guard_diff.py`); superseded by 0069 (C17) and the 2026-12-09 removal of
     `guard_diff` (#678);
   - golden and engine equivalence;
   - the seal;
   - `docs/key_numbers.json` and its generator.
6. **Deliberate deviations.** Each row is a mainstream choice we know and do not adopt now: a *hold* in the radar's terms, not a gap.
   The project runs on one host (ESI) with Docker Compose, spends nothing beyond it (decision 0051), and keeps its data private
   (decision 0056). A row is reopened when its "Revisit when" condition is measured true; the change that reopens it brings the
   measurement and a record of its own (test 3 of point 1), and edits the row in the same pull request.

   | Mainstream | What we use instead | Why not now | Revisit when |
   |---|---|---|---|
   | Kubernetes | Docker Compose on one host; Ansible for the host, Terraform for API-driven settings (point 8) | One host runs every service; an orchestrator for one node adds a control plane to run and defend and no capacity. Decision 0007 already requires a recorded need | the services need more than one host, or a member contract requires a zero-downtime deploy that Compose cannot give |
   | HA PostgreSQL (Patroni, streaming replicas) | one PostgreSQL with pgBackRest PITR (decision 0062), the encrypted off-site copy (decision 0054, #486) and a monthly restore drill that measures the RTO and RPO | A replica needs a second host; no member contract states an availability target or an RTO, and the drill measures the RTO we have | a member contract requires an RTO under 1 h, or availability above what one host gives, or the drill's measured RTO exceeds an agreed target |
   | Cloud warehouse (Snowflake, BigQuery, Databricks) | PostgreSQL with PostGIS and H3; Iceberg in the lake for long history (decisions 0045, 0060; ring `trial`) | Every one is paid, and the private data would leave the host; the warehouse fits one host's disk | a funded budget line exists and the data owners clear a cloud copy, or a query workload measured on the warehouse misses its target on the largest host available |
   | Full data catalogue (DataHub, OpenMetadata) | dbt's generated docs, model contracts and source freshness; OpenLineage into Marquez for lineage (decision 0049) | One team and one warehouse; dbt and Marquez already answer "what is this table" and "where did it come from", and a catalogue is another service with its own store to run | a second team or organisation consumes the data, or the declared datasets span more stores than dbt and Marquez cover |
   | Kafka, Flink, Spark | Airflow 3 batches; dbt in PostgreSQL; DuckDB for lake compute | Updates follow the data's own calendar, so nothing streams (`docs/REJECTED.md`, "Real-time processing"); every batch runs on the one host today | a source delivers more often than hourly and a member needs it within the hour, or a batch no longer fits the largest host available |
   | Trino | PostgreSQL for the warehouse; DuckDB and PyIceberg over the lake | Two engines on one host already reach every table; a federated query engine adds a cluster to run | a recurring query must join stores that neither engine reads, or concurrent analysts exceed what one DuckDB process serves |
   | A GitOps controller (Argo CD or Flux on Kubernetes; Komodo, Doco-CD or Portainer on Compose) | a GitHub Actions runner per ESI account taking the gate's own deploy job (decision 0073) | ESI runs systemd units, not Compose stacks; the controllers' realtime path is an inbound webhook; a controller adds a control plane that commands other accounts | the services move to Kubernetes or to Compose stacks on more than one host, or a promoted target stays unapplied for more than 24 hours because the runner was down |
   | Separate graph database | PostgreSQL tables | Nothing queries the network as a graph at a scale relational tables cannot serve | a measured topology query misses its target in PostgreSQL |
7. **Open items to verify in E33** (listed here, not decided here):
   - DuckDB's Iceberg write support for append, partition overwrite and branches;
   - dbt's path to Iceberg tables;
   - the object store for one host: licence, maturity, versioning;
   - Polaris against Lakekeeper;
   - DuckLake as a fallback.

8. **Infrastructure as code** (concern `infrastructure_as_code`, ring `trial`, row E38; added on the project lead's ask of 2026-12-06, issue
   #458). One tool owns each layer:

   | layer | tool | owns |
   |---|---|---|
   | provisioning through an API | Terraform | GitHub repository settings, the ruleset of main, labels, environments; the Keycloak realm, clients and roles; buckets and their policies on the object store (with E33) |
   | host configuration | Ansible | user-level packages, systemd user units, files on the ESI host |
   | running containers | Docker Compose | the services on ESI |
   | database schema and grants | Flyway | schemas, tables, roles and grants inside Postgres (S2, V9) |

   Terraform does not run containers (no docker provider) and does not manage database roles. The state is in the `pg` backend, in its own
   database `pgdt_tfstate` on the ESI development Postgres; the connection string comes from the environment (`PG_CONN_STR`), never from a
   file. Provider versions are pinned exactly.

   **Licence.** Terraform is under the BSL 1.1; internal use is allowed. The code stays OpenTofu-compatible (no feature only Terraform has),
   so that changing the tool is a change of CLI.

   **Later, separate issues:** Keycloak through the `keycloak/keycloak` provider (this replaces the plan of V7, keycloak-config-cli);
   buckets with E33. Grafana is not provisioned through its API: its data source and dashboards are files in this repository
   (`conf/observability/grafana/`, read-only in the browser, decision 0058 point 2), and alert rules live in Prometheus (decisions 0076,
   0077). Amended 2026-12-14 (#482).

## Mainstream equivalent

Every tool above is the common open-source choice for its concern; where two are close (the object stores, the REST catalogues), the
choice waits for E33 rather than for recognisability alone.

## Consequences

- A `target` block is not a promise to build. The ring says how far each choice has come; `assess` and `trial` tools are not in the tree
  until their backlog row lands, and `canonical` stays empty (`check: manual`) until then.
- `replaces` is the retirement list. A file named there is retired by the change that brings its tool; that change deletes the file and
  removes it from the list.
- Contract C44 now accepts a manual concern with an empty `canonical`, since the new concerns have no mechanism yet.
- No view draws the registry, so no diagram changes.
