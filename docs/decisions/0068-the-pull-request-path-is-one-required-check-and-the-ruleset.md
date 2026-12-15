# 0068. The pull request path is one required check and the ruleset

- Date: 2026-12-09
- Decided by: the project lead (approval of 2026-12-09 on pull request #700; decisions recorded on issue #701); recorded by the Lead
- Status: accepted
- Supersedes: 0067; in part 0015 §4 and 0046 (the audit of `main`)

## Context

On 2026-12-09 the ruleset of `main` dropped to one required check (#678) and the merge queue was removed. The homegrown audit of
`main` (`main_audit.yml`, `governance/main_audit.py`), which asserted that every commit on `main` came through the ruleset, failed on
every push because its checkout asked for a ref GitHub no longer serves (#578). GitHub already enforces and records what it asserted.

## Decision

1. **One required check and one approval.** The ruleset on `main` requires the check `unit tests (no database)` (GitHub Actions) and
   one approving review, which the reviewer App gives; a code owner's review is required where `.github/CODEOWNERS` names a changed
   path. There is no merge queue. The database job runs on request only (`workflow_dispatch`), and so do the end-to-end specs.
2. **The only bypass is an admin's pull request.** The ruleset's only bypass actor is the repository admin role, in pull-request mode
   (`infra/terraform/github/main.tf`, `bypass_actors`). Nothing reaches `main` without a pull request, and a bypass is an admin's own
   merge of a pull request. GitHub records it in the ruleset's Rule insights and the organisation audit log.
3. **The homegrown audit is retired** (decision 0015 §4, 0046), because point 2 covers what it asserted. Decision 0067's merge-queue
   tier is retired too.

## Mainstream equivalent

GitHub repository rulesets with a narrow bypass list, and Rule insights and the audit log as the record of bypasses. No local code
re-checks what the platform enforces.

## Consequences

- No alarm of the project's own watches `main`; a bypass is visible in Rule insights and the audit log, not in CI.
- After the merge, `full_suite.yml`, `build_images.yml` and the scans run on the push to `main`.
- A change to the required check or the bypass list is a change to `infra/terraform/github/main.tf`, held by
  `tests/unit/test_terraform_files.py` against the live snapshot.

## Evidence

The project lead's approval of pull request #700 (2026-12-09T09:30:36Z) and their decisions recorded on
[issue #701](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/701#issuecomment-7546647670); issues #578 and #678;
`infra/terraform/github/main.tf`.
