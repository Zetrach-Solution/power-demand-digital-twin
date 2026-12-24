# Decision records

Rulings that bind the project are recorded here, one file each, numbered: the
professor's rulings on methodology, and the project lead's decisions that change
direction. A ruling that lives only in a meeting or a conversation is lost the same
way a calibration constant that lived only in a commit message was lost.

## Rules

- The lead assistant drafts the record. Whoever made the decision confirms the
  wording. The project lead merges it.
- An accepted record is never edited to change what was decided. A later decision
  supersedes it with a new record, and the old one gets a line pointing forward.
  A later decision that changes only part of a record amends it the same way: a new
  record that names the part it changes, and a forward pointer on the old record's
  status line.
- A record states the decision, not the discussion. The discussion belongs in the
  context section, briefly.

## Format

```
# NNNN. Title in a few words

- Date:
- Decided by:
- Status: accepted | accepted, amended by NNNN (what it changes) | superseded by NNNN
- Amends: (only on an amending record) NNNN §n, and what it changes

## Context
What made a decision necessary.

## Decision
What was decided, in terms someone could check.

## Mainstream equivalent
The standard tool or practice for this, and why it is or is not used (from 0023 on).

## Consequences
What this commits the project to, and what it rules out.

## Evidence
Pull requests, tickets, measurements.
```

## Index

A number marked *(pgdt-ops)* is a record that lives with the agents' operating space in the
private repository `pgdt-ops`, at `$PGDT_OPS/docs/decisions/` under the same file name. Its
number stays taken here.

| # | Decision | Date | By |
|---|---|---|---|
| 0001 (pgdt-ops) | Adopt the project charter | 2026-09-11 | Project lead |
| 0002 (pgdt-ops) | Delegate low-risk merges to the lead assistant | 2026-09-11 | Project lead |
| [0003](0003-truth-for-analysis.md) | The estimation scientist may read truth for analysis | 2026-09-11 | Project lead |
| [0004](0004-scoring-protocol.md) | Scoring protocol: a full-year window, one CV definition, no unbacked daily or hourly claims | 2026-09-11 | Project lead |
| 0005 (pgdt-ops) | The lead assistant may merge pull requests that only strengthen a check | 2026-09-11 | Project lead |
| [0006](0006-pv-curtailment-exception.md) | PV curtailment from the area supply-demand files is a documented exception | 2026-09-11 | Project lead |
| [0007](0007-technology-adoption.md) | Technology adoption: need-driven in PGDT, a public showcase for the rest, and a person who can run each tool | 2026-09-12 | Project lead |
| 0008 (pgdt-ops) | The lead assistant merges by default, and the project lead keeps a reserved list | 2026-09-12 | Project lead |
| [0009](0009-airflow-on-this-host.md) | Airflow runs on this host now, Linux-native in WSL2, in parallel with Windows (superseded by 0063) | 2026-09-13 | Project lead |
| 0010 (pgdt-ops) | The lead assistant merges every pull request except two reserved classes | 2026-09-13 | Project lead |
| [0011](0011-published-figures-from-key-numbers.md) | Published figures are corrected from key_numbers.json, or removed | 2026-09-13 | Project lead |
| [0012](0012-c17-publication-reads-and-bare-roots.md) | C17 accepts one publication read, and skips a bare root only when it is joined further (superseded by 0069) | 2026-09-13 | Project lead |
| [0013](0013-integrated-methods-reproduced-faithfully.md) | A method another researcher owns is reproduced faithfully, and its validity is theirs to claim | 2026-09-13 | Project lead |
| [0014](0014-two-new-key-numbers.md) | Two new key numbers: TEPCO H0 full-year accuracy and the monthly CV under sample SD | 2026-09-13 | Project lead |
| 0015 (pgdt-ops) | Agents act under their own identity, merges go through a program, and every framework change is measured (§4 superseded by 0068) | 2026-09-15 | Project lead |
| [0016](0016-scores-on-the-validation-side-and-a-standing-validator.md) | Scores live on the validation side, three open questions are settled, and the validator becomes a standing role | 2026-09-15 | Project lead |
| [0017](0017-platform-first.md) | The platform comes first, and the estimation workflow is re-orchestrated on it later | 2026-09-15 | Project lead |
| 0018 (pgdt-ops) | The merge gate goes live, and three residual risks are ruled on | 2026-09-15 | Project lead |
| [0019](0019-spatio-temporal-grid-platform.md) | PGDT becomes a spatio-temporal grid data platform, with a research lane and a reviewer identity (§1 amended by 0061 and, for scenario results, by 0081) | 2026-09-15 | Project lead |
| [0020](0020-sensitivity-and-role-are-separate.md) | A table's sensitivity and its usage are separate properties, and truth-set membership is derived by rule | 2026-10-06 | Project lead |
| 0021 (pgdt-ops) | The team's state lives in files, and each session is started, sized and checked against a registry | 2026-10-06 | Project lead |
| 0022 (pgdt-ops) | The control plane: the gate batches and fast-tracks, holds stop blocking the team, and the lead assistant works from events inside a written envelope | 2026-10-06 | Project lead |
| 0023 (pgdt-ops) | Mainstream by default: build from standard tools, enforce with technical controls, and invent only where the project makes its contribution | 2026-10-06 | Project lead |
| 0024 (pgdt-ops) | Approval by risk class: the project lead approves what moves claims or authority, and the reviewer approves the rest | 2026-10-08 | Project lead |
| 0025 (pgdt-ops) | A product manager role, three doors by function, and a weekly delivery cadence built around the human meeting | 2026-10-08 | Project lead |
| [0026](0026-versions-baselines-and-changelogs.md) | One way to version: semantic versions on releases, run ids for experiments, one baseline for every comparison | 2026-10-09 | Project lead |
| 0027 (pgdt-ops) | Decisions by size: the project lead decides what is destructive, irreversible or outward-facing, and the lead assistant decides the rest | 2026-10-10 | Project lead |
| 0028 (pgdt-ops) | Every ask of the project lead goes through the Lead session, and execution keeps no clock | 2026-10-14 | Project lead |
| 0029 (pgdt-ops) | Authority moves to the agent team by earned levels, and the guardrails stay outside the agents' reach | 2026-10-15 | Project lead |
| [0030](0030-release-pages-open-to-the-iis-network.md) | The grid product's release pages are open, read-only, to the IIS internal network | 2026-10-20 | Project lead |
| 0032 (pgdt-ops) | The housekeeping sweep may quarantine leftovers it did not make | 2026-10-20 | Project lead |
| [0033](0033-phase-1-starts-now.md) | Phase 1 starts now: a publication database, a read-only API and identity | 2026-10-22 | Project lead |
| [0034](0034-the-model-is-a-component-and-work-runs-in-lanes.md) | The estimation model is a pluggable component, and the work runs in lanes that route around a blocked one | 2026-10-22 | Project lead |
| 0035 (pgdt-ops) | New roles and decision records are approved by the reviewer, not the project lead | 2026-10-22 | Project lead |
| [0036](0036-the-answer-key-is-a-registered-hold-out-and-engines-have-classes.md) | The answer key is a registered hold-out, and engines have classes (superseded by 0069) | 2026-10-23 | Project lead |
| [0037](0037-an-engine-is-rebuilt-behind-the-interface-not-copied-in.md) | A new engine is rebuilt behind the engine interface, not copied in | 2026-10-24 | Project lead |
| [0038](0038-members-see-all-content.md) | Members see all content, per-substation values included | 2026-10-27 | Project lead |
| [0039](0039-members-see-measured-flows.md) | Members see measured flows; the data is the product | 2026-11-02 | Project lead |
| 0040 (pgdt-ops) | The queue starts the gate when a pull request is ready; light changes need the Reviewer only | 2026-11-04 | Project lead |
| [0041](0041-owasp-asvs-5-level-2-is-the-security-target.md) | OWASP ASVS 5.0 level 2 is the security target for the platform | 2026-11-06 | Project lead |
| 0042 (pgdt-ops) | The project lead approves envelopes, not pull requests | 2026-11-09 | Project lead |
| 0043 (pgdt-ops) | An envelope can cover class 6 for the member exports it names | 2026-11-12 | Project lead |
| [0044](0044-the-member-product-may-order-stations-by-value.md) | The member product may order stations by value | 2026-11-18 | Project lead |
| [0045](0045-apache-iceberg-for-versioned-analytical-data.md) | Apache Iceberg for versioned analytical data | 2026-11-18 | Project lead |
| 0046 (pgdt-ops) | Merging is GitHub-native; the merge gate retires (its audit of `main` superseded by 0068) | 2026-11-22 | Project lead |
| [0047](0047-the-agents-approve-claims-and-the-firewall.md) | The agents approve claims and the firewall documents; `owners` is advisory | 2026-11-22 | Project lead |
| [0048](0048-the-owners-check-is-removed.md) | The `owners` check and the owner-OK rule are removed | 2026-11-24 | Lead (project lead merges) |
| [0049](0049-one-source-for-each-kind-of-fact.md) | One source for each kind of fact: the target architecture of the data platform (the rows "Dataset definition" and "Lineage" enforced by 0082) | 2026-11-24 | Project lead (one orchestrator, Airflow, and the declared-table contract; the dataset version members see) and Lead (the rest of the table) |
| [0050](0050-the-research-lane-reads-every-dataset.md) | The research lane reads every dataset, and a result is promoted by forward scoring | 2026-11-25 | Project lead (open access, no sealed hold-out, NDA rows through the AI provider) and Lead (the production defaults) |
| [0051](0051-build-once-and-promote-the-same-digest.md) | Build once per merge and promote the same digest: dev, staging and prod | 2026-11-25 | Lead (project lead's GO by hash for slices 4, 6, 7 and 8) |
| [0052](0052-keycloak-joins-the-canonical-archive-programs.md) | Keycloak joins the canonical archive programs of the backups concern | 2026-11-26 | Lead |
| [0053](0053-the-members-site-keycloak-store-is-saved-nightly-encrypted.md) | The members' site Keycloak backup is nightly and encrypted (amends 0052 point 6) | 2026-11-27 | Lead |
| [0054](0054-encrypted-archives-go-off-site-to-the-project-leads-drive.md) | Encrypted backup archives go off-site to the project lead's OneDrive (amends the proprietary rule of CLAUDE.md, encrypted archives only) | 2026-12-01 | Project lead |
| [0055](0055-deletion-under-a-committed-retention-rule-is-the-agents.md) | Deletion under a committed retention rule is the agents' work (amends hard stop 2 of the charter) | 2026-12-01 | Project lead |
| [0056](0056-the-code-is-public-under-apache-2-0-the-data-stay-private.md) | The code is public under Apache-2.0 in one repository; the data stay private; the public repository starts from a fresh root (its licence replaced by 0057) | 2026-12-02 | Project lead |
| [0057](0057-the-code-is-source-available-under-polyform-shield.md) | The code is source-available under PolyForm Shield 1.0.0; other uses by agreement with the licensor; Apache-2.0 after ten years without maintenance | 2026-12-02 | Project lead |
| [0058](0058-a-metrics-store-for-diagnosis.md) | A metrics store for diagnosis: Prometheus 3 on the ESI server, Grafana as a diagnosis surface only, telemetry as OTLP over a Unix socket (amends 0049) | 2026-12-04 | Project lead |
| [0059](0059-technology-selection.md) | Technology selection: one test order for every tool choice, a target per concern in the architecture model, what stays excluded, the open items of E33 (point 4's `async_jobs` row and point 7's catalog item amended by 0081) | 2026-12-06 | Project lead |
| [0060](0060-lakehouse.md) | The lakehouse: Iceberg, Polaris and SeaweedFS; PyIceberg writes, DuckDB reads (Proposed until the smoke test of #459; extends 0045) | 2026-12-06 | Project lead |
| [0061](0061-partitioning-native-and-pg-partman.md) | Partitioning: PostgreSQL native declarative partitioning with pg_partman, no TimescaleDB (amends 0007 §1 and 0019 §1) | 2026-12-06 | Project lead |
| [0063](0063-one-scheduler-on-esi.md) | One scheduler on ESI: Airflow for data jobs, systemd user units for host upkeep (Accepted; supersedes 0009; points 3 and 4 amended by 0070, point 2 by 0079) | 2026-12-06 | Project lead |
| [0064](0064-migrations-by-the-pipeline-as-a-migration-role.md) | Migrations are applied by the pipeline as a migration role (Flyway, baselined at 072 and pub_011); the superuser is break-glass only (Accepted) | 2026-12-06 | Project lead |
| [0065](0065-the-engine-has-its-own-role-and-each-layer-a-group-role.md) | The engine has its own login role, and each layer a group role (Accepted; points 1, 5 and 6 amended by 0075, point 3's table by 0083) | 2026-12-06 | Project lead |
| [0066](0066-claude-code-action-for-the-agent-pipeline.md) | Evaluate anthropics/claude-code-action as the replacement for the agent dispatch, revision loop and review runner; guards move to the merge (the fast checks amended by 0074; the dependency gate row and "nothing revises on its own" by 0078) | 2026-12-09 | Project lead |
| [0067](0067-tiered-gates-heavy-checks-run-in-the-merge-queue.md) | Tiered gates: a pull request keeps the fast checks, the database job and the full suite run in the merge queue, the end-to-end specs on request only (superseded by 0068) | 2026-12-08 | Project lead |
| [0068](0068-the-pull-request-path-is-one-required-check-and-the-ruleset.md) | The pull request path is one required check and the ruleset; the admin role is the only bypass, in pull-request mode, and Rule insights record it; the homegrown main audit and the merge queue retire (supersedes 0067, and 0015 §4 and 0046 in part) | 2026-12-09 | Project lead |
| [0069](0069-the-validation-firewall-is-a-research-rule.md) | The validation firewall is a research rule, not a rule of the system; data-leakage control lives with each model: its model card, its registered evaluation set and lineage | 2026-12-10 | Project lead |
| [0070](0070-two-schedulers.md) | Two schedulers: Airflow on ESI for data jobs, systemd timers on ESI for host upkeep; code checks run on GitHub events, and the Windows tasks and WSL timers retire with the Windows exit (amends 0063, points 3 and 4) | 2026-12-11 | Project lead |
| [0071](0071-restic-for-the-small-stores.md) | restic for the small stores, piloted on the Airflow metadata database: one local repository per account, dumps streamed in, the tool's own retention, a weekly check and a restore drill; the 7-Zip writers retire after two clean drills | 2026-12-11 | Lead (issue #530) |
| [0072](0072-changelog-fragments.md) | A change is recorded as a changelog fragment, and the release assembles the entry with towncrier (amends 0026 §5) | 2026-12-11 | Project lead |
| [0073](0073-pull-based-deployment-by-the-owning-account.md) | Pull-based deployment by the owning account: a runner per ESI account takes the promote gate's own deploy job, whose steps call the existing commands; the runner's long poll and GitHub's 24-hour queue are the fallback (Accepted; amends 0051, slice 4, its registry-credential rule and S6) | 2026-12-11 | Project lead |
| [0074](0074-the-fast-checks-run-as-pre-commit-manual-stage.md) | The fast checks of a change run as pre-commit's manual stage, one definition for people, agent jobs and later CI; the homegrown runner is deleted (amends 0066, its Stop hook row and "What stays ours"; Accepted) | 2026-12-11 | Project lead |
| [0075](0075-the-engine-role-reads-what-the-estimate-reads.md) | The engine role reads what the estimate reads: SELECT on the relations its code reads, its four writes, all-rows policies only where row security needs one, no row-scoped policy and no `firewall_scope` (Accepted; amends 0065, points 1, 5 and 6) | 2026-12-11 | Lead (issue #807) |
| [0076](0076-alertmanager-routes-incidents-to-github-issues.md) | Alertmanager routes a red production check into an incident issue: m-lab's GitHub receiver opens one issue per alert and closes it on resolve; the store reads each check's state from Healthchecks' metrics endpoint, so Healthchecks stays the one pinger (Accepted; amends 0058, points 1 and 3; points 3 and 4 amended by 0077; point 3 amended by 0086 for Airflow DAGs) | 2026-12-11 | Project lead (issue #860) |
| [0077](0077-every-alert-is-routed-by-severity.md) | Every alert is routed by its severity to an issue: `severity`, `team` and `service` on every alert, page and ticket routes to the incident issue receiver with no dropping default (Accepted; amends 0076, points 3 and 4, and 0058, point 3) | 2026-12-14 | Lead (audit of 2026-12-14) |
| [0078](0078-agent-jobs-are-dispatched-and-revised-by-github-events.md) | Agent jobs are dispatched (a queue under AGENT_JOB_MAX_RUNNING, blockers released on events) and revised (reviewer or red check asks, three rounds at most) by GitHub events, not by the Lead session (Accepted; amends 0066, the dependency gate row and "nothing revises on its own"; point 2 amended 2026-12-21: the reviewer comments, never requests changes) | 2026-12-14 | Project lead |
| [0079](0079-host-units-are-plain-systemd-unit-files.md) | The ESI host units are plain systemd unit files under `conf/deploy/systemd/<role>/`, installed as they are by the account's own installer; a timer is enabled when its file has `[Install]`; Ansible stays 0059's target for host configuration, Podman Quadlet is held while the containers run rootless Docker; five slices retire the ESI half of `host_tasks.yaml` and `host_tasks.py` (Accepted; amends 0063, point 2) | 2026-12-15 | Project lead (issue #876's Ansible or Quadlet row stays open) |
| [0080](0080-models-run-on-an-mlflow-centred-mlops-platform.md) | Models run on an MLflow-centred MLOps platform: MLflow 3.18 Tracking and Model Registry, aliases `@champion` and `@challenger` the one source of truth, set only by the promotion service account; every model a models-from-code pyfunc in an image built from the lock, run by Airflow in a calibration and a batch inference pipeline, writing immutable run-keyed outputs read through a view; inputs are contracted dbt models hashed in full; promotion gated by the evaluation harness and `mlflow.validate_evaluation_results` on a registered protocol (development folds, a sealed hold-out and its ledger, one primary metric and guardrails) and approved by the project lead; what-if a tracked simulation job, first tier substation headroom; the manuscript's engine, from its clean-room implementation, is the first, as `packages/substation-load/`, and each model package is the estimation role's (amends 0034 point 1, 0037 points 2, 4 and 6, 0050 point 5 for this intake, 0026 points 1, 3 and 4 for models, 0069 point 1 in part, and 0049's row on which run is current; points 1 in part, 3, 4 and 8 amended by 0082, point 8 by 0084) | 2026-12-15 | Project lead |
| [0081](0081-the-scenario-platform.md) | The scenario platform: a scenario is a base case plus a scenario delta, run by one engine whose modification types are plug-ins; results in Iceberg behind Apache Polaris (recommended over Lakekeeper), served by dbt; two generic Airflow DAGs; each scenario run an MLflow run; three serving tiers; the API write path with tenant isolation; D1 (added PV) first (Accepted; amends 0059 point 4's `async_jobs` row, 0080 points 1 and 2 in part, 0019 §1 for scenario results) | 2026-12-15 | Project lead (epic #1123) |
| [0082](0082-every-published-number-is-traceable.md) | Every published number is traceable to its decision, its model run and its source data: a characterization baseline pinned first (the eight KPIs, golden output samples, invariant tests, a data snapshot per release); every estimate run an MLflow run, published outputs keyed by its run id; OpenLineage from dbt and every production job; a model change record and an evaluation run for every change to a model's semantics, legacy assumptions as open findings; experiments in a dev workspace with a sandbox schema, promoted only through the registry; a template and guide for agents; a substation golden record, one authoritative column per attribute, compulsory column descriptions and versioned deprecation; data trust measures (amends 0049, rows "Dataset definition" and "Lineage", and 0080 points 1 in part, 3, 4 and 8; its "Mainstream equivalent" amended by 0084) | 2026-12-16 | Project lead |
| [0083](0083-the-canonical-projection-has-its-own-login.md) | The canonical projection has its own login, `pgdt_projection`: it reads through `pgdt_read`, holds exactly the writes of `sync_canonical` and `publish_capture`, and the ingest layer loses them (Accepted; amends 0065, point 3's table by one row) | 2026-12-18 | Project lead (issue #1264) |
| [0084](0084-model-governance-is-framed-by-ai-frameworks.md) | Model governance is framed by NIST AI RMF, ISO/IEC 42001 and the METI AI Guidelines, not by bank supervision; 0080's three work items named as functions; the model card holds the governance crosswalk (Accepted; amends 0080 point 8 and 0082's "Mainstream equivalent", first bullet) | 2026-12-18 | Lead (epic #1122) |
| [0085](0085-terraform-state-lives-on-the-warehouse-of-records-server.md) | Terraform state lives in the database `terraform_state` on the warehouse of record's server, under pgBackRest, one schema per configuration, with a write role and a SELECT-only role (amends 0059 point 8, where the state is; superseded in part by 0088: the state is in HCP Terraform) | 2026-12-21 | Project lead (issue #1374) |
| [0086](0086-a-scheduled-data-job-is-judged-by-airflows-own-metrics.md) | A scheduled data job is judged by Airflow's own metrics in the store: Airflow's StatsD through `statsd_exporter`, the rule group `pgdt-airflow` opens a ticket for a failed or stale daily DAG or a silent scheduler, and no DAG pings a Healthchecks check (Accepted; amends 0076, point 3, for Airflow DAGs only) | 2026-12-21 | Lead and project lead (issue #1349) |
| [0087](0087-main-merges-through-the-merge-queue.md) | Main merges through GitHub's merge queue: the required check runs again on the queued merge result; supersedes 0068's "no merge queue" | 2026-12-21 | the Lead, on the project lead's standing ruling (epic #1392) |
| [0088](0088-terraform-state-is-in-hcp-terraform-and-the-pipeline-applies-github-settings.md) | Terraform state is in HCP Terraform (free plan, one workspace per configuration, local execution); GitHub settings (`infra/terraform/github`) are applied by `terraform.yml` after merge on GitHub-hosted runners, in the main-only environment `terraform-apply`, with a destroy guard and a daily drift plan (GitOps apply); supersedes 0085's backend, and its "CI never applies" for that configuration | 2026-12-22 | Project lead (the apply, 2026-12-21; the state, 2026-12-22; both recorded on issue #1415) |
| [0089](0089-the-engine-login-reads-the-engine-input-models.md) | The engine's login reads the engine input models: on the prod target, `pgdt_engine` has `SELECT` on every model of `engine_inputs/substation_load` and `USAGE` on `dbt_prod` by dbt's folder config, and `estimate_run`'s plan exports as it (amends 0075 point 1) | 2026-12-23 | Project lead (the approving review of #1729, 2026-12-24; issue #1725) |

Earlier rulings, such as the choice of register coverage as the published headline
(2026-07-24) and applying the seasonal and time-of-day corrections to TEPCO only,
are recorded in `CLAUDE.md` and in older notes but not here. Backfilling them is a
ticket for the lead assistant.
