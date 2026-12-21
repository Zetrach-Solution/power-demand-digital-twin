# 0085. Terraform state lives on the warehouse of record's server

- Date: 2026-12-21
- Decided by: the project lead (issue #1374: the default backend, and read-only identities for drift detection, approved 2026-12-21); drafted by an agent job
- Status: accepted when this pull request merges
- Amends: 0059 point 8, the sentence on where the state is: the database `pgdt_tfstate` on the ESI development Postgres becomes the database `terraform_state` on `pgdt-db`

## Context

Both Terraform configurations (`infra/terraform/github`, `infra/terraform/healthchecks`) named the ESI development Postgres as their `pg`
backend, and neither had been initialised. Since #1355 the development database is replaced every week from the warehouse's backup, which would
delete any state kept there.

## Decision

The state of every Terraform configuration is in the database `terraform_state` on `pgdt-db`, the warehouse of record's server, so pgBackRest's
point-in-time recovery covers it; one schema per configuration (`terraform_github`, `terraform_healthchecks`). Two login roles reach it:
`terraform_rw` applies, and `terraform_ro` may only SELECT the GitHub configuration's state, for the drift plan (`plan -lock=false`). The
database and the roles are a superuser host step done once (`infra/terraform/state_database.sql`); nothing at run time needs the superuser.

## Mainstream equivalent

Terraform's own `pg` backend on a backed-up server, with locking by its advisory lock: the product, not a wrapper. The `s3` backend with
versioning and `use_lockfile` is the alternative; the project's object store holds lake data, and its backup is not yet the record's.

## Consequences

- No Terraform state is on the development database.
- The drift workflow's runner must reach `pgdt-db` on its Postgres port, for the two `terraform_*` roles and the database `terraform_state`
  alone (RUNBOOK, "GitHub settings as code (Terraform)").
- Reversible: `terraform init -migrate-state` to another backend, then drop the database and the roles.

## Evidence

- Issue #1374; #1318 (the read-only drift path); #1355 (the weekly development database refresh); decisions 0059 and 0062.
