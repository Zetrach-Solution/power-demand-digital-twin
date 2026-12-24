# 0075. The engine role reads what the estimate reads

- Date: 2026-12-11
- Decided by: the Lead, in the re-slice of #479 on 2026-12-11 after #558 was withdrawn; recorded by an agent job (issue #807, slice 2 of V9)
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session). Point 1 amended by 0089 if the project lead accepts it (the engine input models).
- Amends: 0065 points 1, 5 and 6, which gave `pgdt_engine` a row-scoped read of TEPCO's truth rows through `governance/firewall_scope.py`

## Context

Decision 0065 gave the production estimate a login role of its own, `pgdt_engine`, and wrote its rights as the database side of the validation firewall: no right on `validation` but TEPCO's truth rows, read through a row-level policy, with the list of what it reads taken from `governance/firewall_scope.py`. Decision 0069 (#727) then made the validation firewall a research rule, not a rule of the system, and deleted `firewall_scope.py`. The row-scoped policy of #555 and the engine slice built on it, #558, were withdrawn.

The reason for the role stands without the firewall. The estimate ran as `pgdt_platform`, a member of `pgdt_ingest` (migration 078), so it held every loader's writes, and every loader held the right to replace the published estimate.

## Decision

1. **`pgdt_engine` reads what the estimate reads, with no row-scoped policy.** Its SELECT grants are the schema-qualified relations in the SQL of `pipelines/persist_stage2_fy2024.py` and of every module of this repository it imports, transitively, with the engine the registry loads. The migration that grants them names, for each relation, the module that reads it. Reading `validation` is not forbidden (decision 0069); the estimate reads none of it today, so none is granted.
2. **Its writes are what the estimate writes**: DELETE and INSERT on `lab_data.estimated_demand`, INSERT and UPDATE on `lab_data.estimation_run`, INSERT on `lab_data.run_registration` and `lab_data.run_input` with USAGE on the registration's id sequence. It creates nothing.
3. **A policy for it only where row security requires one, and each policy admits all rows**: `lab_data.estimation_run` (read, insert, update) and `lab_data.substation_master` (read). Point 6 of 0065, which gave every other reader a policy for each table that got one for the engine, falls with the row-scoped policy: no table gets row security for the engine's sake.
4. **No `firewall_scope`.** The read list is the migration's, held to the estimate's code by its unit test.
5. **0065 point 4 stands**: `pgdt_engine` joins no layer role.

## Mainstream equivalent

A least-privilege service account per workload, its credentials from a mounted secret file (a libpq connection string in a file, the password in the account's pgpass file), and schema changes by the migration tool only, never by the application at run time (Flyway, decision 0064). Nothing is invented here.

## Consequences

- Migration 080 makes the role, its grants and its four policies; `pgdt_pipeline`'s estimate task runs as it, over the DSN in the file the host setting `PGDT_ENGINE_DSN_FILE` names (`dt/db/client.py`, `DSN_FILE_ROLES`).
- The estimate no longer runs migration 008 on every published run: a role that creates nothing cannot, and the schema is Flyway's.
- `docs/GLOSSARY.md` ("engine role") and `docs/architecture/model.yaml` (`pgdt_engine`) describe the role with no firewall wording.
- Revoking the estimate's writes from `pgdt_ingest` is the next slice, after two green estimate runs as `pgdt_engine`.

## Evidence

- Issue #807; issues #479, #555 and #558; decisions 0064, 0065 and 0069.
- `db/migrate_080_engine_role.sql`, `tests/unit/test_migrate_080.py`, `pipelines/persist_stage2_fy2024.py`, `orchestration/dags/pgdt_pipeline.py`.
