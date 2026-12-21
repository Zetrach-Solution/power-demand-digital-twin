# 0074. The fast checks of a change run as pre-commit's manual stage

- Date: 2026-12-11
- Decided by: the project lead (the KPI of homegrown platform lines deleted; issue #784); recorded by an agent job
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: decision 0066, the `worker.py` table row "Stop hook and its counter" and the bullet "The Stop hook's checks" of "What stays ours (group K)". The checks stay ours; their runner and their one list change. The rest of 0066 stands.

## Context

Decision 0066 kept the Stop hook's checks as ours and named `governance/fast_checks.py` as their one list. That file (189 lines, and 71 of tests) re-implemented beside `.pre-commit-config.yaml` the change's file list, the ruff and mypy invocations the configuration already declares as local hooks pinned to the lock, a second selection of the tests a change reaches (a text search) beside CI's own (`pytest --changed-from`, the import graph), and the web checks. Its only caller was rule 7 of `.github/onloop/agent_job.prompt.md`. `pre-commit` is in `requirements_lock.txt`, and its `--from-ref/--to-ref` scopes a run to a change and exports the two refs to the hooks as `PRE_COMMIT_FROM_REF` and `PRE_COMMIT_TO_REF`.

## Decision

1. **The fast checks of a change are declared once, in `.pre-commit-config.yaml`, and run as its manual stage**: `python -m pre_commit run --hook-stage manual --from-ref origin/main --to-ref HEAD`. It runs ruff, mypy, the tests the change reaches (`pytest --changed-from`, CI's selection), the contracts that read no database and, when `web/` changed, the web checks.
2. **pytest and the contracts run without the database variables** (`DT_DB*`, `DT_DSN*`, `PG*`, except `PGDT_CPUS`), as the gate `unit tests (no database)` runs them; the hook's own entry removes them, so the caller's shell keeps them.
3. **Rule 7 of the agent prompt calls that command** on committed work. `governance/fast_checks.py` and its test are deleted.

## Mainstream equivalent

A Git hook framework holds a repository's fast checks once, and every caller (a developer's commit, an AI agent's end-of-run step, CI) runs that one definition scoped to the change (pre-commit, `--from-ref/--to-ref`). It is used. Rejected: `prek`, lefthook and hk (each a tool the lock does not hold, decision 0059); pytest-testmon (a second test selection).

## Consequences

- One definition of the fast checks serves people and agent jobs; CI may call it later, a Lead-side workflow change outside this record.
- The hooks run the `python` on PATH, so a caller puts the venv's bin directory first on PATH.
- No new package; no Git hook is installed on anyone's machine; CI's required checks do not change.

## Evidence

- Issue #784; `pre_commit/commands/run.py` of the locked pre-commit (the two exported refs); `tests/conftest.py` (`--changed-from`).
