# 0064. Migrations are applied by the pipeline as a migration role; the superuser is break-glass only

- Date: 2026-12-06
- Decided by: the project lead, in the Lead session (the decision of 2026-12-06); recorded by an agent job (issue #548, slice 1 of #478)
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: the rule in the docstring of `db/apply_migrations.py` (modernisation review P2-6) that this script is the only way a migration is applied

## Context

Two hand-written runners apply migrations: `db/apply_migrations.py` with `db/migration_txn.py` (the warehouse; ledger `metadata.schema_migrations`, seals in `db/SEALED.txt`, repairs in `db/checksum_repairs.txt`) and `db/pub/apply_pub.py` (`pgdt_pub`). Both connect as the superuser (`docker exec ... psql -U postgres`, or `DT_PUB_ADMIN_USER`), and a person runs them by hand after a merge. Decision 0051 records the same state: migrations are versioned with a ledger but applied by hand.

Concern `migrations` in `docs/architecture/model.yaml` names Flyway (ring trial) as the target, decision 0059, with `row: "none yet"`; the environment `migration_step` is `planned`.

## Decision

1. **Merged migrations are applied to pgdt-db (the warehouse of record) by a GitHub Actions job, as a migration role that is not a superuser.** `pgdt_migrator` owns the application schemas. The superuser is kept for break-glass only.
2. **Flyway is baselined at 072 for the warehouse and at pub_011 for `pgdt_pub`.** Older files stay in the tree as history; Flyway applies nothing up to its baseline and records nothing for it. The warehouse's baseline is its newest applied version, 072, read from `metadata.schema_migrations` on the warehouse of record on 2026-12-10; 073 to 075 were not applied there, so Flyway's first `migrate` applies them.
3. **`metadata.schema_migrations` becomes a view over Flyway's history table**, so its readers do not change.
4. **A new environment is made by restore (pgBackRest, decision 0062), never by replaying the migrations from 000.**

## Mainstream equivalent

Flyway, run from the CI pipeline as an application-owner role, is the standard practice for versioned SQL migrations; a superuser applying changes by hand is what it replaces. Flyway is the target tool of concern `migrations` (decision 0059), so nothing is invented here.

## Consequences

- The job runs from main only, through a GitHub environment with no required reviewer. The audit is the run's log: the merged pull request is the review.
- The break-glass route is the `DT_DB_SUPERUSER` opt-in of `dt/db`, logged to `logs/db_superuser.jsonl` (`SUPERUSER_LOG` in `dt/db/client.py`). No job and no routine procedure uses it.
- A migration above the baseline runs as `pgdt_migrator`, so it names no statement that needs a superuser: no `ALTER DEFAULT PRIVILEGES FOR ROLE postgres`, no `ALTER SYSTEM`, no role attribute such as SUPERUSER or BYPASSRLS.
- `pgdt_migrator` holds CREATEROLE, which PostgreSQL 16 limits to the roles that role creates. The roles of V9 need it.
- The seal ledger (`db/SEALED.txt`) and the checksum repair ledger (`db/checksum_repairs.txt`) retire with the hand-written runners, because Flyway never applies a version below its baseline, and 013 and 014, the sealed ones, are below it.
- The rule that `apply_migrations.py` is the only way a migration is applied exists only in that script's docstring; no decision record or runbook rule states it, so no record needs a forward pointer. This record replaces the docstring's rule once the runners retire.
- In `docs/architecture/model.yaml` the concern `migrations` takes row `S2`, its target cites this record, and the role `pgdt_migrator` is entered in `names` before code uses it.
- Nothing moves with this record: no code, configuration or migration changes. The job, the role, the baseline and the view are slices 2 to 4 of #478; the glossary rows "migration", "checksum repair (migration); repair pending" and "rehearsal (pub migration)" stay true until the runners retire.

## Evidence

- The project lead, Lead session, 2026-12-06.
- Issue #548; decisions 0051, 0059 and 0062; `db/apply_migrations.py`, `db/pub/apply_pub.py`, `dt/db/client.py`.

## Amendments

- 2026-12-11, Lead: a statement edit to an unapplied version above the baseline is admitted in db/checksum_repairs.txt when the old statement raised (#552's rehearsal, PR #818). Lead approval 2026-12-11, recorded on #552: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/552#issuecomment-7610185038
