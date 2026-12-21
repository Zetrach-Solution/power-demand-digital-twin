# 0087. Main merges through GitHub's merge queue

- Date: 2026-12-21
- Decided by: the Lead, under the project lead's direction of 2026-12-21 to align every part of PDDT with the 2026 enterprise mainstream.
  The enterprise audit (#1387) ranked "main goes red" as gap 7: main was red 8 times in 5 days. Applied by epic #1392. Accepted the same
  day under the project lead's standing ruling that a mainstream production practice is done without asking
- Status: accepted
- Supersedes: decision 0068, its point "There is no merge queue". The rest of 0068 stands: the pull-request path is one required check
  and the ruleset.

## Context

Decision 0068 kept the pull-request path to one required check, `unit tests (no database)`, without an up-to-date requirement and without a
merge queue. Merge queues were not offered for the repository then. The repository is now a public repository of an organization, where
GitHub's merge queue is available. Two pull requests that each pass against an older main can still break main when both land, and that
happened 8 times between 2026-12-16 and 2026-12-21.

## Decision

1. The `main` ruleset carries GitHub's `merge_queue` rule, declared in Terraform (`infra/terraform/github`), with these settings:
   - merge method MERGE;
   - grouping ALLGREEN;
   - 1 to 5 entries per group;
   - a 15-minute check timeout.
2. `gates.yml` listens to `merge_group`, so the one required check runs again on the queued merge result before it reaches main.
3. The pull-request path is unchanged: no check is added to it, so its time budget holds. The queue run costs queue time only.
4. The auto-merge command that the publish job and Dependabot already use keeps working: with the queue on, it adds the pull request to
   the queue.

## Consequences

- A change that would turn main red is refused in the queue, not discovered on main.
- The ruleset is applied after this change is on main. If it is applied first, queued pull requests wait for a check that never starts.
- Running the whole unit suite in the queue (about 7 minutes) is a later option. It would cost queue time, not pull-request time.

Industry pattern: merge queue, the "not rocket science" rule of software engineering (bors, GitHub merge queue).
