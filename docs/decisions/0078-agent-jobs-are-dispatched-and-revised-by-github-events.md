# 0078. Agent jobs are dispatched and revised by GitHub events, not by the Lead session

- Date: 2026-12-14
- Proposed by: the Lead, 2026-12-14, after the project lead rejected dispatch by the Lead session (their reply to the question; their rule of 2026-12-09 that no pipeline step waits on the Lead). Decided by: the project lead, by merging the pull request that carries this record
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: decision 0066, the row of the dependency gate ("D, with a tripwire": a person relabels when the blocker closes) and the sentence "Nothing revises an agent pull request on its own". The rest of 0066 stands.
- Amended: 2026-12-21 by the project lead: in point 2 the reviewer App no longer asks for changes. On blocking findings it posts an advisory comment review whose body lists them (`blocking:`), and that review starts the revision; the AI reviewer advises and never blocks, and the merge is gated by the required checks and the code owners. The rest of point 2 stands.

## Context

From 2026-12-11 to 2026-12-14 the Lead session's heartbeat logged 165 ticks. In 135 of them all three agent slots were idle, although the heartbeat flagged free slots 159 times: only the Lead session added `agent:work`, released issues whose blockers had closed, and posted `@claude` when a review asked for changes or the required check went red. An independent audit of the same day named this the largest manual hop in the delivery pipeline.

## Decision

1. **Dispatch.** `.github/workflows/agent_dispatch.yml` starts agent jobs. An issue is queued with `agent:ready`, by the project lead or the agents App only. On each `issues` (labeled, closed) or `workflow_run` (an agent job ended) event, while fewer than `AGENT_JOB_MAX_RUNNING` agent jobs run (3 today; the project lead tunes it), it moves the oldest queued issue whose blockers are all closed (native "blocked by" links and the form's `Blocked by #N` lines) to `agent:work`. Adding `agent:work` by hand still starts a job at once.
2. **Revision.** When the reviewer App asks for changes on an agent pull request (branch `claude/...`, author the agents App), or the required check fails on one, the reviewer App posts a comment beginning `@claude` with the review body or the failing jobs' log tails. At most three such rounds per pull request; on the fourth trigger it adds `needs-human` and stops. A person stops the loop by adding `needs-human`. `claude_admit.yml` admits the reviewer App on agent pull requests only, never on an issue.
3. **Spend.** Both run under the existing cap and the existing `CLAUDE_CODE_OAUTH_TOKEN`; the cap and the three rounds bound the spend. The project lead tunes `AGENT_JOB_MAX_RUNNING` for spend, as before.
4. **The Lead session** keeps direction, ordering of the queue, refinement of issues into agent-ready specs, incidents and one-way doors. It no longer dispatches, releases held issues or relays reviews.

## Mainstream equivalent

A pull-based work queue with a WIP limit and event-driven dependency release (GitHub Actions events and concurrency, GitHub issue dependencies), and an event-driven agent revision loop with a bounded retry budget (claude-code-action triggered by review and check events). Rejected: GitHub Projects built-in workflows (they cannot count running jobs or read dependencies), a scheduled dispatcher (decision 0070 §2 forbids `schedule:`), and an external queue product (no infrastructure beyond GitHub is warranted at three workers).

## Consequences

- Agent jobs start without a person; the cap and the round limit are the only brakes. `needs-human` and removing `agent:ready` stop work at once.
- The agents App uses issues write and actions read in the dispatcher.
- A pull request that conflicts with main is not revised automatically; a person resolves it.

## Evidence

- `PGDT_state/lead/tools/tick_log.jsonl` (2026-12-11 to 2026-12-14); `PGDT_state/lead/audits/enterprise_alignment_2026-12-14.md`.
- Pull requests #889 (revision loop) and #890 (dispatcher).
