# 0066. Evaluate anthropics/claude-code-action as the replacement for the agent dispatch, revision loop and review runner (buy first)

- Date: 2026-12-09
- Decided by: the project lead, in the Lead session (issue #632, 2026-12-09); recorded by an agent job.
- Status: accepted, amended by 0074 (the fast checks run as pre-commit's manual stage) and by 0078 (the row of the dependency gate and the sentence "Nothing revises an agent pull request on its own": agent jobs are dispatched and revised by GitHub events). Accepted by the project lead on 2026-12-09 (Lead session; recorded on issue #701: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/701#issuecomment-7546647670); the merge of this PR carries the project lead's approval. `claude.yml`, `claude_db.yml` and `claude_publish.yml` replace the homegrown job, trigger and worker (RUNBOOK, "Agent jobs"). Trial T0, one small issue, runs after the merge; the old pipeline can be restored by reverting this PR.
- Supersedes: none accepted. It replaces the first draft (pull request #634, closed); that draft's ranking and its facts are not used here.

## Context

On 2026-12-08 the label state machine of the homegrown agent pipeline (`agent:work`, `agent:revise`, `revision/1..3`, `state/waiting-human`, and the `cause/*` labels) made the project lead a manual router: they added `agent:revise` by hand to seven pull requests. The pipeline is about 4,300 lines of workflow, Python and tests that only this project maintains (counts below).

The project lead's direction of 2026-12-09 binds this record:

1. Cut what we write and maintain to the minimum. We write only what is unique to this business; the rest is bought, and its community maintains it.
2. Do not hold the security bar as strictly. Try boldly. Move guardrails from inside our pipeline to the merge gate GitHub already gives: rulesets, required checks, CODEOWNERS and the merge queue. The agent pushes to its own branch and `main` is protected at the merge (the model of Copilot coding agent and claude-code-action).
3. Keep today's spend model: the subscription OAuth token (`CLAUDE_CODE_OAUTH_TOKEN`), no API key, no extra spend.

The official path for Claude in GitHub is `anthropics/claude-code-action`. The repository already uses it once: `reviewer.yml` runs it (pinned to v1.0.296) on the `esi` pool as the review model.

## Decision

**Asked of the project lead now: approve the trial of steps 0 to 2 of the migration order.** It adds two workflows beside today's pipeline and removes nothing. Everything after step 2 waits for the trial's result and a follow-on record.

**Proposed target**, if the trial passes: the action does the dispatch, the work, the push and the revision. The pipeline's checks move to the merge. We keep only what is unique to the business (group K below) and the thin glue that carries it into the action.

### Sorting of every part

K = business-unique, we keep and maintain. B = bought: a product or GitHub-native feature does it. D = dropped: not needed once the merge gate is the guard. "Size" is lines on main today.

| Part | Size | Group | Product or reason |
|---|---|---|---|
| `agent_job_trigger.yml`: dispatch on `agent:work` | 192 (whole file) | B | claude-code-action `label_trigger` (action.yml); the new label is `claude` |
| `agent_job_trigger.yml`: `release` (start dependents when a blocker closes) | in the 192 | D, with a tripwire | GitHub's native "blocked by" stays as the information; the person who adds the label `claude` adds it when the blocker is closed. Tripwire: if a held issue is labelled early more than once in the first ten runs, add a short step to `claude.yml` that reads `dependencies/blocked_by` and ends green |
| `agent_job_trigger.yml`: red-check relay, review relay, label relay | in the 192 | B | One relay instead of four: the AI review (B, below) runs after `gates` and posts a review that mentions `@claude`, naming any red required check. The action reads the failed run's logs with `additional_permissions: actions: read` (action.yml; docs/configuration.md) |
| `agent_job_trigger.yml`: conflict relay (push to main) | in the 192 | D, with a tripwire | A conflicting pull request starts no `pull_request` workflow, so no review fires. Until it costs the project lead more than an occasional comment, a person writes `@claude merge main` on it. Tripwire: more than two such comments in the first ten pull requests |
| `agent_job.yml` job `wait` (queue, cap, dependency hold) | in the 334 | B and D | The cap: GitHub `concurrency` per issue, and the size of the runner pool for the global limit (see "The cap"). The dependency hold: dropped as above |
| `agent_job.yml` job `work` | in the 334 | B | The action itself (checkout, model, tool rules, `--max-turns`) |
| `agent_job.yml` job `publish` | in the 334 | D | The action pushes to the branch with our App's token (docs/usage.md); the checks of `publish` move to the merge (rows below). No bundle, no artifact hand-over |
| `worker.py`: admission, trusted accounts, relay login, incident issue | about 400 | B | The action's own rule: only users with write access trigger it; bots only when in `allowed_bots` (docs/security.md) |
| `worker.py`: revision admission, review feedback, CI log excerpts, `failure_class` hooks | about 300 | B | `@claude` on a pull request, `allowed_bots` for the reviewer App, `actions: read` |
| `worker.py`: protected-path rules, Edit denials, `publish_refusals`, `lead_patch`, `pack`, `publish`, the API client, round limit, cause labels, auto-merge call | about 600 | D | The merge gate (rows below). Auto-merge is GitHub's own setting |
| `worker.py`: Stop hook and its counter (`stop_decision`, `step_stop_hook`) | about 70 | K, moved | Carries over as the action's `settings.hooks.Stop` (docs/configuration.md lists hooks among the supported settings). It runs `governance/fast_checks.py`, the one list of the T1 checks, which is ours |
| `worker.py`: `db-env` and the read-only proof | about 80 | K, moved | The NDA rule's guard: a session that can write or can read `proprietary` stops the job. It stays a step before the action wherever a database is reachable |
| `reviewer.yml` (the review model step) | in the 301 | B | claude-code-action with the code-review plugin, posting a real pull request review. The `plugins` and `plugin_marketplaces` inputs exist (action.yml); the plugin's name and behaviour are not verified here (step 4 reads them first) |
| `reviewer.yml` (the head as files, wait for checks, findings file, `decide` job, App approval) | in the 301 | D | Replaced by the review being a real review and by the ruleset's required review |
| `review_decision.py` | 334 | B if Claude Approvals fits, else K | Conditions (a) required checks and (b) CODEOWNERS are the ruleset's own. (c) "no blocking finding" and (d) the label are the open part: Anthropic's Claude Approvals (`.claude/approvals.yml`) is the candidate. **It is not evaluated here**: nothing about it was read from a primary source, so this record neither relies on it nor ranks it. Step 6 evaluates it. If it does not fit, `review_decision.py` stays, reduced to (c), and the deletion of its 334 lines does not happen |
| `failure_class.py` | 89 | D, with a tripwire | The model reads the log. Observed need: the capacity-failure change in the history of `main` (commit b03deca) shows infrastructure reds exist. Tripwire: if more than a third of the first ten revision runs answer an infrastructure red, add a hosted job that reruns failed jobs once (`gh run rerun --failed`) |
| the six machine labels (`agent:work`, `agent:revise`, `revision/1`, `revision/2`, `revision/3`, `state/waiting-human`) | 6 labels | D, and one new | `claude` replaces `agent:work`; the rest are state the action does not need. A pull request that needs a person is found by GitHub's own "review requested" and the required review |
| `cause/*` labels (`infra`, `drift`, `code`, `policy`) | 4 labels | D | Follows `failure_class.py` |
| the dependency gate | in `agent_job.yml` and the relay | D, with a tripwire | As `release` above; GitHub's "blocked by" remains the record |
| the cap of three (revision rounds) | in `worker.py` and `review_decision.py` | K, shrunk to one condition | The cap exists to stop review, push, review loops. The reviewer workflow's `if` posts `@claude` only while the reviewer App has posted fewer than three reviews on the pull request (about three lines). The loop is the one new risk of the buy; the trial measures it (T2) |
| the revision round counter (`revision/N`) | in the above | D | Replaced by counting the reviewer's reviews, as in the row above |
| `publish`: protected paths | in `worker.py` | B | CODEOWNERS plus the ruleset's code-owner review. CODEOWNERS today names three workflows and one action file, not all of `.github/workflows/` and `.github/actions/` or every `firewall_widening` path: step 3 widens it |
| `publish`: secret scan | in `worker.py` | B | `gitleaks`, already run by `supply_chain.yml` on every pull request (free, our image pin); make it a required check. GitHub secret scanning with push protection is the second line: the repository is public (`infra/terraform/github/main.tf`, decisions 0056 and 0057), where GitHub offers it without charge. **Confirm in Settings, Code security, before relying on it; this record could not read the setting** |
| `publish`: author check | in `worker.py` | D | What it protected (a person's commit taken for the bot's) is caught by code-owner review at the merge. A ruleset commit-metadata rule on `claude/**` is optional; whether the plan offers it is to be confirmed |
| `publish`: fast-forward only | in `worker.py` | B | A ruleset rule "block force pushes" on `claude/**` |
| `lead.patch` (workflow edits go to the Lead as a patch) | in `worker.py` | D, after the Lead's step | The project lead grants the App the `workflows` permission in the App settings; CODEOWNERS then guards `.github/workflows/` at the merge. Until granted, GitHub refuses the App's push of a workflow edit and the model reports it |

### What stays ours (group K)

- **The validation firewall**: class R never reads truth outside the calibration area (C17, discipline 1 of `CLAUDE.md`), with `governance/guard_diff.py`, `governance/firewall_scope.py` and the required check "guard of the result". This is the merge gate's most important check, and it already runs there.
- **The NDA data rule** and its guard: the read-only database proof (`db-env`), the `proprietary` grants, and the secret scan's rules.
- **The contracts** (`governance/check_contracts.py`) and the three required checks.
- **The domain prompt** (`.github/onloop/agent_job.prompt.md`), cut to the domain: its rules 1, 2, 4, 5, 6, 7, 8 and 13. Its statements about the container, the missing credential, the bundle and `lead.patch` go with the pipeline.
- **CODEOWNERS for the project lead's one-way doors** (`roles.yaml`, `code_owner_review`), widened as in step 3.
- **The Stop hook's checks**, `governance/fast_checks.py`, which are the PR gate's fast checks.

## Facts about the action

Read on 2026-12-09 by the project lead from `action.yml` on main and from `docs/security.md`, `docs/usage.md` and `docs/configuration.md` in github.com/anthropics/claude-code-action; issue #632 gives them as verified and does not map each line to one page, so a row cites the page group. Nothing below is from memory.

| Fact | Source |
|---|---|
| Triggers: `trigger_phrase` (default `@claude`), `label_trigger` (default `claude`), `assignee_trigger`. With `prompt` it runs on any event (automation mode) | action.yml; docs/usage.md |
| Only users with write access can trigger it. A bot cannot unless listed in `allowed_bots`, and listed bots "are not checked for repository permissions" | docs/security.md |
| "Claude commits code changes to a new branch, or to the pull request's branch." A run on a pull request commits to that branch | docs/usage.md |
| An issue run does not open the pull request itself: it posts a link to the creation page. In automation mode the model can run `gh pr create` with its token. That pattern is **untested here** (trial T1 tests it) | docs/usage.md |
| `github_token` is for "a custom GitHub app of your own"; `bot_id` and `bot_name` set the git identity (default `claude[bot]`) | action.yml |
| The token is in Claude's environment. Accepted under the direction above; the guard is at the merge | docs/security.md |
| `settings` takes JSON or a path; hooks are among the supported settings. On pull requests `.claude/` is restored from the base branch. The action checks only the JSON in the `settings` input, not settings files | docs/configuration.md; docs/usage.md |
| `additional_permissions` (for example `actions: read`) lets Claude read workflow runs, the documented way to fix a red check | action.yml; docs/configuration.md |
| The `workflows` permission can be requested; nothing in the action forbids editing `.github/workflows` | docs/configuration.md |
| Outputs: `conclusion`, `execution_file`, `branch_name`, `github_token`, `structured_output` (with `--json-schema`), `session_id` | action.yml |
| Other inputs: `use_sticky_comment`, `track_progress`, `plugins`, `plugin_marketplaces`, `allow_fork_prs` (default false), `restrict_untrusted_prs` (default true) | action.yml |
| Self-hosted runners: no support statement. Subprocess isolation is best effort there. Git must be 2.38 or newer (`safe.bareRepository`) | docs/security.md; docs/usage.md (no statement found) |

**Not known until the trial**: whether `label_trigger` and `prompt` together start the run as the label's mode or as automation mode (the proposed job gates on the label in its own `if`, so either way only the label `claude` starts it); whether `persist-credentials` can be false when the action pushes; whether the model's `gh pr create` works with the App token; the plugin and Claude Approvals behaviour.

## Facts about this repository that shape the trial

Read from this checkout while writing the record. They are why the proof of concept differs from the issue's wording in two places.

1. **`reviewer.yml` already runs the action on the `esi` pool** (v1.0.296). It needed two workarounds that its comments record: the image's own `claude` through `path_to_claude_code_executable`, because the action's installer reaches a host the egress allowlist does not hold; and a Bun binary through `path_to_bun_executable`, because the image has no `unzip`. The proposed smoke job reuses both. The git version of the pool image is not recorded anywhere; the smoke job prints it.
2. **A workflow on the `issues` event may not have a self-hosted job.** `governance/runner_labels.py` (`fork_findings`, `PUBLIC_EVENTS`) refuses it, because anyone can open an issue on a public repository. `label_trigger` needs the `issues` event, so the labelled run must be on a GitHub-hosted runner. This is why the PoC is two workflows: the label run on a hosted runner, and a separate `workflow_dispatch` smoke on the pool (a workflow with both events would be refused for the `issues` one).
3. **The `esi-db` runners serve two jobs only** (`database_job` in `orchestration/runners/scaler.py`: the gates' database job and the agent job's `work`). A job labelled `esi-db` in another workflow gets no runner, and the scaler logs it as refused. The issue asked for `esi-db`; the smoke runs on `esi` instead. Running the action on `esi-db` is a scaler change (and `DATABASE_JOBS` in `tests/unit/test_runner_labels.py`), worth doing only if a trial needs the read-only database, which none of T0 to T3 does.
4. **CODEOWNERS is generated from `roles.yaml`** (C29) and names `gates.yml`, `guard_diff.yml`, `authority_alert.yml`, `setup-pgdt/action.yml` and a few engine files: not the other workflows, not `.github/actions/` as a whole, not every `firewall_widening` path (for example `docs/HOLDOUT_CONTRACT.md`, `dbt/firewall_check.py`). "Guard it at the merge" is true only after step 3.
5. **`RUNBOOK.md` says the ruleset's code-owner review is off until the project lead switches it on; `infra/terraform/github/main.tf` declares it on** (`require_code_owner_review = true`, one approving review). The live setting was not readable here. Step 3 begins by reading it.
6. **GitHub `concurrency` is not a queue**: it keeps one running and one pending run per group and cancels older pending ones. It bounds one issue, not the whole repository.
7. **A pull request's own workflow files run before any review**, with the repository's secrets, on a same-repository branch. This was the reason `publish` refused workflow edits. Moving the guard to the merge does not close that window. It is the cost the project lead accepts by granting `workflows`; the record states it so the grant is made knowingly, and the first trial does not need it.
8. `RUNBOOK.md` describes an `incident_main_red.yml` workflow; none is in `.github/workflows/` on this checkout. It is not counted below.

## Count of what goes (an estimate, in lines of the files on main today)

| | Goes | Comes |
|---|---|---|
| Workflows | `agent_job_trigger.yml` 192, `agent_job.yml` 334, `reviewer.yml` 301, `agent_smoke.yml` 66: 4 files, 893 lines. `reviewer_audit.yml` (51) follows the review decision | `claude.yml` and `claude_esi.yml`, replaced later by one workflow of about 150 lines that holds the label trigger, the review and the trial's settings |
| Python | `worker.py` 1,451 less about 150 that move (Stop hook, `db-env`): about 1,300; `failure_class.py` 89; `__init__.py` and `__main__.py` 11; `review_decision.py` 334 (only if Claude Approvals fits); `review_audit.py` 96 (follows it): about 1,730 certain, 1,830 with the audit | about 150 relocated, and about 3 lines of reviewer condition |
| Tests | `test_agent_job.py` 1,514 less about 150 kept for the two moved pieces; `test_failure_class.py` 50; `test_review_decision.py` 244; `test_review_audit.py` 98 | about 150 kept |
| Documents | the RUNBOOK section "Agent jobs on ESI" (about 100 lines) shrinks to about 25 | |
| Labels | 10 (the six machine labels and the four `cause/*`) | 1 (`claude`) |
| Settings | the repository variable `AGENT_JOB_MAX_RUNNING`; the scaler's agent-job special case | |
| Files | about 9 deleted, 3 shrunk | 2 added (then 1) |

In all: about 4,300 lines go with about 450 coming back as kept or new code, a net of about 3,850. Neither figure is a published figure, and both are estimates that step 7 replaces with the real diff. If Claude Approvals does not fit, about 430 lines (`review_decision.py`, `review_audit.py` and their tests) stay.

## The cap

The cap is a protection of the shared subscription, not of the repository. `concurrency: group: claude-issue-<n>` gives one run per issue. A global limit has two honest forms: runs on the `esi` pool are limited by the pool's size; runs on hosted runners have no limit but how many labels the project lead adds. The trial adds the label one issue at a time (T1 to T3), so it needs no cap. Before step 5 (the old label retires), the project lead decides whether the hosted job moves to the pool, and then the pool size is the cap.

## The proof of concept

Two workflows, proposed (the Lead applies them: `.github/workflows/` is protected):

- `$OUT/proposed/.github/workflows/claude.yml`: `issues: labeled`, job gated on the label `claude`, on a **hosted runner** (point 2 above), in the environment `agent-job` (the App's key stays an environment secret, usable from `main` only). It takes an App token with `actions/create-github-app-token` (the `pgdt-agents` App; id from the repository variable `PGDT_APP_ID`, default the App's id in `governance/as_app.py`), checks out with it, builds the locked environment, and runs the action with `bot_name: pgdt-agents[bot]` and its git email, `CLAUDE_CODE_OAUTH_TOKEN`, `additional_permissions: actions: read`, `--max-turns`, tool rules carried over from `worker.py` (`ALLOWED_TOOLS`, minus the denials that would stop the action's own push and `gh pr create`), and `settings` with the Stop hook and the deny rules. Its branch name is `claude/issue-<n>`, so the old relay (which reacts to `agent/issue-*` only) does not touch a trial pull request; the old reviewer, which reviews every pull request of the App, will review it, which is useful.
- `$OUT/proposed/.github/workflows/claude_esi.yml`: `workflow_dispatch`, one job on the `esi` pool with the image's `claude` and Bun as `reviewer.yml` does, and a read-only token. It changes nothing: it answers whether the action starts, authenticates with the subscription token and finishes on this pool, and prints the git version.

Both pin the action and the App-token action to the commits `reviewer.yml` pins.

## The trial

Prerequisites (the project lead, step 0): the label `claude` exists; the App `pgdt-agents` has contents, pull requests and issues write and actions read on this repository (not `workflows`); `PGDT_APP_ID` is set if the App's id differs from the default.

| Trial | What | Passes when |
|---|---|---|
| **T0** smoke | Run `claude_esi.yml` by hand | A runner takes the job; the action ends with `conclusion` success and the reply holds READY; the printed git version is 2.38 or newer; no `ANTHROPIC_API_KEY` is set; the run is on the subscription. If the git version is older, the record's answer for self-hosted is "not without an image change", which is a result, not a failure of the trial |
| **T1** one issue | The first trial issue, labelled `claude`: a documentation-only change with no CODEOWNERS path and one deterministic check (for example the stale mention of `incident_main_red.yml` in the RUNBOOK, if it is still stale when the issue is filed), opened by the project lead | The run starts within a few minutes of the label and only for that label; the model opens a pull request into `main` as `pgdt-agents[bot]` (if it only posts the creation link, that is a partial pass and the prompt is amended); the three required checks start on the push (an App's push, unlike the job token's, starts workflows); the Stop hook ran (its state file shows a pass or a block); the diff touches only what the issue names; the run used `--max-turns` or fewer |
| **T2** revision by review | On T1's pull request, first the project lead writes `@claude` with a requested change; then the reviewer App posts a review that mentions `@claude` (needs `allowed_bots: pgdt-reviewer[bot]` in a second proposed change, which the Lead makes if T1 passed) | A new commit by the bot lands on the same branch as a fast-forward; no second pull request; the review's `@claude` from the App starts the run; no run starts from the bot's own comments (no loop) |
| **T3** red check | On a pull request with a red required check, `@claude fix the red check` | The model reads the failed job's log through `actions: read` and pushes a fix that turns the check green within one run |

**Measures**, those of the RUNBOOK's trial (lead time from label to the last required check green; rework rate: the share of pull requests that took a commit by anyone but the bot, or were closed unmerged), taken on the first five pull requests of the action beside the first ten of the homegrown pipeline. **The trial is a pass** when T0 to T3 pass and the action's lead time is not longer and its rework rate not above a half, the retire condition the RUNBOOK already holds for the homegrown pipeline. A fail in T1 or T3 on a point that a setting fixes is fixed and the trial is repeated once; a fail on the self-hosted question (T0) only moves the label run to hosted runners for good, which the record accepts.

## Migration order

One pull request per step, each reversible by reverting it. A step that edits a workflow is a proposed file for the Lead.

0. **The project lead's steps** (no pull request): create the label `claude`; set the App's permissions as above; read the ruleset's live code-owner-review setting and the repository's secret scanning and push protection settings.
1. **This pull request**: the record and the two proposed workflows. The Lead applies both. Nothing of today's pipeline changes.
2. **The trial T0 to T3.** The project lead reads the result and decides; a follow-on record accepts, amends or withdraws this one.
3. **Move the guards to the merge** (`[platform]`; Terraform and `roles.yaml`): extend `code_owner_review` to all of `.github/workflows/`, `.github/actions/` and every `firewall_widening` path; make `gitleaks` a required check; add the ruleset rule against force pushes on `claude/**`; confirm the code-owner review is on. The Operator applies the Terraform. This comes before any deletion, because it replaces the checks of `publish`. Reversible: revert and apply.
4. **Revision by review** (proposed workflow changes): `reviewer.yml` posts a real review through the action and the plugin, mentioning `@claude` when a required check is red or a finding blocks, with the three-review condition; `claude.yml` takes `allowed_bots` for the reviewer App; the revision jobs of `agent_job_trigger.yml` are removed in the same change so a pull request is never revised twice. Reversible: revert the three files.
5. **Dispatch by label**: new issues take `claude`; `agent:work` is no longer added; the relay's remaining jobs and the `agent_job.yml` `wait` job stop being reachable. Reversible: add the old label again.
6. **The approval**: evaluate Claude Approvals against `review_decision.py` on three or more pull requests, reading its documentation first (this record could not). Adopt it, or keep `review_decision.py` reduced to the blocking-finding condition. The grant of `workflows` to the App is the project lead's decision here, taken with item 7 of the facts above in view; granting it retires `lead.patch`.
7. **Delete the homegrown parts**: the four workflows (and `reviewer_audit.yml` if the approval moved), `orchestration/agent_job/` but for the moved Stop hook and `db-env`, `failure_class.py`, the tests, the RUNBOOK section reduced to a pointer to this record, the scaler's special case, and the glossary row; the project lead deletes the ten labels, the variable `AGENT_JOB_MAX_RUNNING` and the environment's old use. Reversible by `git revert` and by recreating the labels.

## Mainstream equivalent

This record's subject is the mainstream choice: the vendor's own GitHub action for the agent (the model of Copilot coding agent), the merge gate for the guard (rulesets, required checks, CODEOWNERS, merge queue), and an off-the-shelf secret scanner. What is kept (the firewall, the NDA rule, the contracts, the domain prompt) has no mainstream equivalent: it is the business.

## Consequences

- The trial adds two workflows and one label and removes nothing. It spends the subscription already in use and no API key.
- If it passes, about 4,300 lines of pipeline code and tests are retired over steps 4 to 7, and the project lead stops being a router for revisions: a review, a mention and the action replace the four relays.
- The security posture changes as the project lead directed. The token is in the model's environment; a model can push a workflow edit once `workflows` is granted, and that workflow runs on a same-repository branch before the merge gate sees it. The merge gate is then the only guard of what reaches `main`, which is why step 3 comes first and why the firewall's required check stays.
- The loop between the reviewer and the action is the new failure mode, bounded by one condition and measured in T2.
- Claude Approvals is open. If it does not fit, `review_decision.py` stays and the saving is smaller.
- 2026-12-10: publish runs as a workflow_run workflow (#729)

## Evidence

- Issue #632, which carries the project lead's direction of 2026-12-09 and the verified facts about the action (action.yml, docs/security.md, docs/usage.md, docs/configuration.md of github.com/anthropics/claude-code-action).
- Files of this repository read for the record: `.github/workflows/agent_job_trigger.yml`, `agent_job.yml`, `reviewer.yml`, `agent_smoke.yml`, `supply_chain.yml`; `orchestration/agent_job/worker.py` and `failure_class.py`; `governance/review_decision.py`, `runner_labels.py`; `orchestration/runners/scaler.py`; `.github/CODEOWNERS`; `governance/policies/roles.yaml`, `merge_gate.yaml`; `infra/terraform/github/main.tf`; `RUNBOOK.md`, "The GitHub rulesets" and "Agent jobs on ESI".
- Not run: neither proposed workflow was run; no step of the action was exercised. The line counts are estimates from `worker.py`'s section boundaries.
