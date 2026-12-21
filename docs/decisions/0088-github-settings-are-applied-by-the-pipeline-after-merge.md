# 0088. GitHub settings are applied by the pipeline after merge

- Date: 2026-12-21
- Decided by: the Lead, on the project lead's standing ruling of 2026-12-21; the project lead places the credentials
- Status: accepted
- Amends: 0085, its sentence "CI never applies", for `infra/terraform/github` alone. The rest of 0085 stands: the state stays in
  `terraform_state` on `pgdt-db`, one schema per configuration, with a write role and a SELECT-only role.

## Context

Decision 0085 left the apply of both Terraform configurations to the project lead's shell on `pgdt-db`'s host, with a personal admin
token, and said that an apply path in CI needs a decision of its own. On 2026-12-21 the configuration `infra/terraform/github` had never
been applied: the environment `terraform-drift` that it declares was not live, and the drift workflow the RUNBOOK described was not on
main. A configuration that only a person applies drifts from git, and the person holds a write token for the repository's settings.

## Decision

1. `infra/terraform/github` is applied by the workflow `terraform.yml` after merge: on a push to main that changes it, or on a dispatch
   (the first apply, a re-apply after a drift ruling, a destroy). The industry pattern is GitOps apply, also called pipeline apply: the
   shape of HashiCorp's "Automate Terraform with GitHub Actions", of HCP Terraform's VCS-driven runs and of Atlantis. HCP Terraform is not
   chosen because it keeps the state off the host (against 0085) and costs money; Atlantis is not chosen because it adds an always-on
   service with inbound webhooks for one configuration.
2. The apply runs in the environment `terraform-apply`, which only `main` may deploy to and which has no required reviewer: the merged pull
   request is the approval. `.github/CODEOWNERS` lists `infra/terraform/` and `terraform.yml`, so a code owner's review is part of that
   approval (decision 0048's pattern). The job plans with `-out`, refuses any delete or replace that the dispatch input `allow_destroy` does
   not name by its exact address, and applies that saved plan. Two applies never overlap: a concurrency group, and the `pg` backend's lock.
3. The same workflow runs the read-only drift plan daily in the environment `terraform-drift`. Drift opens or updates one issue labelled
   `infra/drift`; which side is right stays a decision.
4. Both jobs run on the runner pool on ESI (label `esi-db`), never for a pull request: the pull-request path gains no job. Their GitHub
   token is minted from the agents App per run with the listed permissions only (all read for drift). The state roles `terraform_rw` and
   `terraform_ro` and the App's key are environment secrets, which the project lead places; no value is in code or in a log.
5. `infra/terraform/healthchecks` keeps its hand apply: its outputs write the ping-URL files into the host's state folder, which an
   ephemeral runner cannot reach.

## Consequences

- No person holds a write token for the repository's settings, and a merged change to them is live within one run.
- A CI identity now holds `terraform_rw` and an administration write token, scoped to one main-only environment.
- The pool needs the Terraform CLI and the pinned provider in its image, and a network path to `pgdt-db`'s Postgres port.
