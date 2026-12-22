# 0088. Terraform state is in HCP Terraform, and GitHub settings are applied by the pipeline after merge

- Date: 2026-12-22
- Decided by: the project lead (2026-12-21: the pipeline apply; 2026-12-22: the state moves to HCP Terraform, on its free plan), in the
  Lead session; drafted by the Lead; the project lead creates the HCP Terraform organization and places the credentials
- Approval: the project lead, 2026-12-21, the pipeline apply (GitOps apply), recorded on #1415
  ([issuecomment-7904686310](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1415#issuecomment-7904686310)); the
  project lead, 2026-12-22, HCP Terraform, recorded on #1415
  ([issuecomment-7931005505](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1415#issuecomment-7931005505))
- Status: accepted
- Amends: 0085. It supersedes 0085's backend: the state of every Terraform configuration is in HCP Terraform, not in a PostgreSQL
  database on `pgdt-db`. It also replaces 0085's sentence "CI never applies" for `infra/terraform/github` alone.

## Context

Decision 0085 kept both Terraform states in a PostgreSQL database on the warehouse of record's server. That needed a database and two
roles made by a superuser host step, `pg_hba.conf` lines for those roles, and a network path from the CI runners to the warehouse's
Postgres port, which the runner pool on ESI does not have. None of it had been used: on 2026-12-21 neither configuration had been
initialised, and `infra/terraform/github` had never been applied (the environment `terraform-drift` it declares was not live, and the
drift workflow the RUNBOOK described was not on main). A configuration that only a person applies drifts from git, and that person holds
a write token for the repository's settings.

## Decision

1. The state of every Terraform configuration is in HCP Terraform, HashiCorp's managed state service, on its Free plan, in the CLI-driven
   workflow: one workspace per configuration (`pgdt-github-settings` for `infra/terraform/github`, `pgdt-healthchecks` for
   `infra/terraform/healthchecks`), named in each configuration's `cloud` block. HCP Terraform keeps the state's versions and its lock.
   The organization's name is not in the code: Terraform reads it from `TF_CLOUD_ORGANIZATION`, a repository variable.
2. Execution is local. The organization's default execution mode is Local, so HCP Terraform stores the state and nothing else; every plan
   and apply runs where Terraform is started, which holds the providers' credentials. HCP Terraform never receives a GitHub or
   Healthchecks credential.
3. `infra/terraform/github` is applied by the workflow `terraform.yml` after merge, on a GitHub-hosted runner: on a push to main that
   changes it, or on a dispatch (the first apply, a re-apply after a drift ruling, a destroy). This is GitOps apply, also called pipeline
   apply. The job runs in the environment `terraform-apply`, which only `main` may deploy to and which has no required reviewer: the
   merged pull request is the approval, and `.github/CODEOWNERS` lists every file the apply runs or reads (`infra/terraform/`,
   `terraform.yml`, `.github/scripts/terraform_github.sh` and the `github_rest.sh` it sources), so a code owner's review is part of it
   (decision 0048's pattern). The job plans with `-out`, refuses any delete or replace that the dispatch input
   `allow_destroy` does not name by its exact address, and applies that saved plan. Two applies never overlap: a concurrency group, and
   the workspace's lock.
4. The same workflow runs a drift plan daily in the environment `terraform-drift`, with `-lock=false` and `-detailed-exitcode`. Drift
   opens or updates one issue labelled `infra/drift`; which side is right stays a decision.
5. Until the repository variable `TERRAFORM_APPLY_ENABLED` is `true`, a push or the schedule starts no job; a dispatch always runs. No
   pull request starts either job.
6. Credentials. Each job's GitHub token is minted from the agents App for the run, with the listed permissions only (all read for
   drift). The HCP Terraform token is a team API token of the `owners` team, the only team the Free plan has, held as the secret
   `TF_API_TOKEN` of both environments and given to Terraform as `TF_TOKEN_app_terraform_io`. No value is in code or in a log.
7. `infra/terraform/healthchecks` keeps its hand apply: its outputs write the ping-URL files into the host's state folder, which an
   ephemeral runner cannot reach. The Lead's shell uses the same organization and token, and the Healthchecks key from the secret store.

## Mainstream equivalent

HCP Terraform's CLI-driven workflow with local execution, run from GitHub Actions with `hashicorp/setup-terraform`: HashiCorp's own
managed state, its versions and its lock, with no server of ours. HCP Terraform's VCS-driven runs and Atlantis are the alternatives for
the apply; both run Terraform somewhere other than the runner that holds the credentials.

## Consequences

- No PostgreSQL database, role, `pg_hba.conf` line or runner-pool path exists for Terraform; the host step and its tests are deleted.
- No person holds a write token for the repository's settings, and a merged change to them is live within one run.
- The state, including the checks' ping URLs, is held by HashiCorp. The Free plan's limit is 500 managed resources; the two
  configurations manage about 30.
- The `owners` team token has the organization owner's rights, so the drift job's HCP Terraform token can write; what keeps the drift
  job from changing anything is that its script never applies and its GitHub token reads only.
- Reversible: pull each workspace's state (`terraform state pull`), remove the `cloud` block and push the state into the new backend
  (RUNBOOK, "GitHub settings as code (Terraform)", Rollback).

## Evidence

- Issues #1415 and #1374; decisions 0059, 0085; the HCP Terraform plan limits:
  https://developer.hashicorp.com/terraform/cloud-docs/overview.
