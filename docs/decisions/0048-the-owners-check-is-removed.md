# 0048. The `owners` check and the owner-OK rule are removed

- Date: 2026-11-24
- Decided by: the Lead (from the enterprise review of 2026-11-24, in the Lead session), under the project lead's ruling that no approval layer is added unless one is removed; for the project lead's merge, because it changes `docs/charter/standing_orders.md` and the charter
- Status: proposed (accepted when the pull request that carries it merges)
- Amends: 0047 (its `owners` advisory check), 0046 §1, SO-10 rule C

## Context

`owners` (governance/owners.py, two jobs in `.github/workflows/owners.yml`) judged every pull request for a role's OK on the paths another role owns, the Validator's OK on number and data paths, and authority moves. Since 0047 it was advisory. Over the 14 days to 2026-11-24 it ran 106 times and was red 68 times (64 %). Of 61 branches, 38 saw a red run and 35 of those merged red: it enforced nothing. It changed behaviour on three branches. Making it required would add an approval layer, which the project lead's ruling forbids unless one is removed.

What it was meant to protect, the published numbers and the data paths, is guarded where it bites: the contracts, golden and C15 (required), and the guard of the result (C17 diff, red by design).

## Decision

1. The `owners` check, its `owners refresh` job, `governance/owners.py`, the owner-OK comment form (`[<role>] OK for <digest>`) and the handling of it in `governance/as_app.py` are removed, with their tests.
2. SO-10 rule C stays as a practice: one feature, one pull request; the CI Reviewer's route names each changed path's owner; no role's OK is waited for. The Validator lens runs on claims-class pull requests and is recorded by its READY comment.
3. The CI Reviewer's route (`governance/review_route.py`) keeps working: the few pure functions it took from owners.py (the authoring role, the paths another role owns, the policy at main) now live in it.
4. `validator_paths` (guarded_paths.yaml), which only the removed rule read, is removed.
5. **Rule e's replacement: A-narrow** (the project lead's ruling of 2026-11-24, enterprise alignment). `.github/CODEOWNERS` names the project lead's account for the list `code_owner_review` in `governance/policies/roles.yaml` (C29 keeps CODEOWNERS equal to it), and the repository ruleset's `require_code_owner_review` makes GitHub ask for that review. The list is two things: the gate files (`gates.yml`, `guard_diff.yml`, `post_merge_verify.yml`, CODEOWNERS itself, the guard's code and policy), and **the guard job's whole input closure**, so that no agent can change how the guard judges without that review: everything the guard job runs from main or reads to decide (`governance/policy.py`, the setup action and its script `orchestration/setup_pgdt_env.ps1`), and what C17's run executes in the tree it audits (the engine registration: `dt/__init__.py`, `dt/engine/__init__.py`, `registry.py`, `interface.py`, `conf/model/engines/`). `tests/unit/test_guard_input_closure.py` derives that closure from the files and fails when the list lacks one of them. Left out on purpose: `requirements_lock.txt` (the dependency audit covers it) and `governance/policies/roles.yaml` (the guard classifies by `guarded_paths.yaml` alone, `guard_diff.guard_only_policy`; a test pins that no roles.yaml change moves a verdict). The guard is also red on a head tree that could change what it loads without touching an owned path: a tracked compiled or extension file (`*.pyc`, `*.pyo`, `*.pyd`, `*.so`, `__pycache__/`) under `dt/` or `governance/`, a module with a same-name folder beside it, or any `.gitattributes` line spelling `export-` (`git archive` honours the head's attributes); the binary patterns and `**/.gitattributes` are owned too. The guard job builds its venv from the lock only (`install-repository: "false"`), so `pyproject.toml` is not executed before the judging step and stays unowned.
   `CLAUDE.md`, `docs/charter/**` (standing_orders.md among them), `governance/policies/merge_gate.yaml`, `.github/onloop/` and the alert workflow itself get a post-merge alert instead: `.github/workflows/authority_alert.yml`, on a merged pull request that changes one of them (on a merged pull request, so `[skip ci]` cannot skip it; GitHub runs the base branch's copy at the time of the event, which after a merge contains the pull request's own edits, so the alert is a notice and the protection is the code-owner review of this very file), appends a comment, with the job's own `issues: write` token, to the open digest issue of the current ISO week (`Authority changes, week YYYY-Www`, labelled `state/waiting-human` and `kind/review`; the job creates it when none is open). The digest replaces one issue per merge (the project lead's ruling of 2026-12-08, after 28 single issues piled up between 2026-11-25 and 2026-12-06): on Monday 00:00 UTC, and on `workflow_dispatch`, the same workflow rewrites the previous week's digest body as a summary (a table of the week's merges, the authority files in three tiers by path, and the net additions and deletions per file from the compare API), and leaves it open. The project lead closing the digest is the attestation, once a week; agents stay unblocked meanwhile. A week with no authority change opens no issue. When the files API does not answer, the comment says the file list is unknown and the job ends red.
6. The guard of the result is the ruleset's third required check (the project lead, 2026-11-24 10:59 JST), so `governance/main_audit.py` audits three checks for a merge from that time on. Unchanged: the first two required checks (`unit tests (no database)` and `contracts, golden, imports (needs the database)`), the reviewer's verdict, CODEOWNERS as generated.

## Accepted limits of the guard

The guard imports the head's own code in the judging process by design (C17 reads the head's engine registry), so a deliberate saboteur can always find one more loader trick. It is a net for honest mistakes and plain circumvention: it is red on a head tree that shadows what it loads (compiled or extension files, a package folder beside a module, a new root-level module, package or `.pth`, any `.gitattributes` change or `export-` line), and that check runs first and alone, before any head code runs. The unit job runs a pull request's code on the same self-hosted runner label as the guard (`gates.yml`, `guard_diff.yml`), so a pull request's tests could leave something in the shared uv cache or interpreter that a later guard run loads. The backstop for all of this is the rest of the design, audit over approval: the authority alert and the audit after every merge (`main_audit.yml`, on every push to main). The runner topology change that would remove the shared label is parked by the project lead; nothing here adds runner work.

## Mainstream equivalent

Required status checks plus GitHub's code-owner review on a short list of authority files (the guard's own code and inputs), and an audit and an alert after the fact for the rest: the agents merge everything else on green checks.

## Consequences

- Until the ruleset setting is switched on (a repository setting for the project lead), CODEOWNERS names the paths and nothing asks for the review.
- A change to any file of the list waits for the project lead's code-owner review (or their bypass): `roles.yaml` is not on it, `policy.py`, the setup action and its script, the guard's workflow files and the engine registration are.
- One advisory check less on every pull request (64 % red noise, two jobs, a `pull_request_target` workflow that read the head as data).
- A change to a path another role owns is no longer visibly flagged by a check; the route in the Reviewer's verdict says it, and the role's practice is its own READY or comment.
- The measurement is in issue [#344](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/344).

## Amendments

- 2026-12-15, Lead (#876): point 5 now reads "CODEOWNERS is the source". `.github/CODEOWNERS` is kept by hand, with the same entries, and GitHub validates it (`GET /repos/{owner}/{repo}/codeowners/errors`); `code_owner_review`, `project_lead_account` and the generator `governance/policy.py --codeowners` are deleted, so C29 no longer compares the two. The reserved classes, their approvers and C29's check that every class names one stay in `governance/policies/roles.yaml`.
