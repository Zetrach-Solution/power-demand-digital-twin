# 0085. Terraform state lives on the warehouse of record's server

- Date: 2026-12-21
- Decided by: the project lead (issue #1374: the default backend, and read-only identities for drift detection, approved 2026-12-21); drafted by an agent job
- Status: accepted; superseded in part by 0088 (the backend: the state is in HCP Terraform; and "CI never applies", for `infra/terraform/github`)
- Amends: 0059 point 8, the sentence on where the state is: the database `pgdt_tfstate` on the ESI development Postgres (`pgdt-dev-db`) becomes the database `terraform_state` on `pgdt-db` of `pgdt-svc`, the warehouse of record

## Context

Both Terraform configurations (`infra/terraform/github`, `infra/terraform/healthchecks`) named the ESI development Postgres as their `pg`
backend, and neither had been initialised. That server is the container `pgdt-dev-db`. Since #1355 it is replaced every week by a
`pg_restore` of a dump of the restore drill's copy, which would delete any state kept there.

Two servers are easy to confuse here. `pgdt-db` is the name the tree gives the warehouse container (CLAUDE.md, `DT_DB_CONTAINER`;
RUNBOOK, "Names the repository does not write"). On ESI the container of that name, under the service account `pgdt-svc`, is the warehouse
of record: the server the pipeline writes to, whose `system_identifier` dbt pins (RUNBOOK, "The cut-over"). Nothing refreshes it. The
weekly refresh replaces `pgdt-dev-db`, a different container on a different account's Docker, whose cluster has an identifier of its own.

## Decision

The state of every Terraform configuration is in the database `terraform_state` on `pgdt-db` of `pgdt-svc`, the warehouse of record's
server, so pgBackRest's point-in-time recovery covers it. It is never on `pgdt-dev-db`. There is one schema per configuration
(`terraform_github`, `terraform_healthchecks`). Two login roles reach it:
`terraform_rw` applies, and `terraform_ro` may only SELECT the GitHub configuration's state, for the drift plan (`plan -lock=false`). The
database and the roles are a superuser host step done once (`infra/terraform/state_database.sql`); nothing at run time needs the superuser.

This decision does not change who applies. The apply of both configurations stays the project lead's shell step, on `pgdt-db`'s own host
through its loopback port; CI never applies. `terraform_rw`'s connection string, the write token and the Healthchecks read-write key stay
in the Lead's secret store, and no CI identity holds them. Only the read-only drift identities run in CI. An apply path in CI needs the
project lead's own approval, recorded in a decision of its own.

The host step refuses any other server, and the `system_identifier` check alone is not enough for that. A physical copy of the record keeps
the identifier: the restore drill's `pgdt_wh_drill` is a pgBackRest restore, for example. So the step also requires
`archive_mode = on` and the record's `archive_command` into the stanza `pgdt-warehouse` (`db/dev_database.py`, `PITR_SETTINGS`). The drill
runs with `archive_mode` off, or with a throwaway stanza. For the same reason, the step waits until the record's point-in-time recovery is
applied.

## Mainstream equivalent

Terraform's own `pg` backend on a backed-up server, with locking by its advisory lock: the product, not a wrapper. The `s3` backend with
versioning and `use_lockfile` is the alternative; the project's object store holds lake data, and its backup is not yet the record's.

## Consequences

- No Terraform state is on the development database `pgdt-dev-db`. The weekly dump that feeds it is of the warehouse database alone, so
  `terraform_state` never travels there.
- The drift workflow's runner must reach `pgdt-db` on its Postgres port, for `terraform_ro` and the database `terraform_state` alone;
  `terraform_rw` is admitted only from the host's own published loopback port (RUNBOOK, "GitHub settings as code (Terraform)").
- Reversible: `terraform init -migrate-state` to another backend, then drop the database and the roles.

## Evidence

- Issue #1374; #1318 (the read-only drift path); #1355 (the weekly development database refresh); decisions 0059 and 0062.
