# What is left, and what needs a decision

Written 2026-08-05, after the restructuring merged into `main` (`f5bbcd2`).

This file exists because of the `PLOAD_SCALE` incident. A plan that lives only in a
conversation is lost the moment the conversation ends, and nothing notices — the
same failure mode as a calibration constant that lives only in a commit message.
Counts here are measured, not remembered; re-measure before trusting them.

## Work in progress

### 1. Finish moving the database access onto `dt/db`

No module under `dt/` or `pipelines/` builds its own docker command line any more (the last left on
2026-12-03); the pre-commit hook `db-layer-docker` keeps it so. No module hardcodes the container name any more; `tests/unit/test_no_hardcoded_db_target.py` keeps it so.

**2026-09-11, IWA-62:** `dt/ingest` (21) and `dt/publish` (2) are off both
ledgers. What was left belonged to other roles. Estimation moved `dt/calib` and
`dt/foundation` in PR [Zetrach-Solution/power-grid-dt-history#10](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/10) (2026-09-11); what remains is the validator's
`dt/validate`. Each takes its own under its own
ticket.

The ingest modules moved onto `dt.db.psql`, which runs the psql client with the
caller's arguments unchanged and only resolves the target. They feed scripts on
stdin, COPY inline data and read return codes themselves; `text`/`rows` would
have changed what they do on error. Moving them onto the higher shapes is a
separate, per-module change, and it is where their silent error handling gets
fixed (see IWA-62).

The hardcoded container name was the one that mattered: the protection against
writing to the wrong database is `DT_DB_CONTAINER`. The 44 modules that once named
the container did not read it: pointed at another database, they still opened the
development one. None is left, and a unit test fails on a new one.

Started in `e695a5d`: the DAO gained an `options=` passthrough for `PGOPTIONS`,
which was the last thing call sites needed that it could not do.

Batch order, lowest blast radius first, each batch gated by
`golden --check` (zero tolerance) + `check_contracts` + `mypy` (every import resolves):

    publish + calib  ->  validate  ->  ingest  ->  foundation

A wrong rewrite here changes what a query returns, and the damage surfaces as a
number, not as an error. The earlier batches were moved by a mechanical rewrite and
proved by a syntax-tree comparison (IWA-62); both tools are retired, and git
history keeps them.

### 2. Rewrite the remaining documents in English

Lines containing kana, of total, as measured on 2026-08-05 (the files that still carry any are the `exclude` list of
the `english-only` hook in `.pre-commit-config.yaml`):

| file | |
|---|---|
| `docs/ARCHITECTURE.md` | 84 / 138 |
| `docs/DATA_CONTRACT.md` | 42 / 70 |
| `docs/REJECTED.md` | 40 / 66 |
| `docs/PRODUCTIONIZATION_PLAN.md` | 114 / 192; rewritten in English on 2026-12-03 |
| `RUNBOOK.md` | 14 / 100 |
| `PORTABILITY.md` | 5 / 91 |

Per the audience split in `CLAUDE.md`, these are read by engineers and machines
and belong in English. Phase 7 covered `README`, `CLAUDE.md`, `PORTABILITY` and
`RUNBOOK`; the files under `docs/` were missed.

**Rewrite clause by clause; do not machine-translate.** Notes like
"the implicit-degradation ban" are case law, and a word-for-word rendering loses the precision
that made them worth writing.

### 3. A contract for migration completeness

`db/migrate_013` and `migrate_014` are in effect in the database but are not
recorded. Worse, `canonical.hosting_capacity` and `public_data.grid_capacity_norm`
have no DDL anywhere in this repository — rebuild the database from what is
checked in and those two tables simply do not appear, and nothing reports it.

The check to write: every table the pipelines read must be creatable from the
migrations in `db/`.

## Decisions that are not mine to make

These are recorded rather than acted on, because each one either moves a published
number or fixes a caliber that was chosen deliberately.

| question | why it is a decision |
|---|---|
| Regenerate the ten published v5R runs? | Their code is not in this repository (`governance/provenance_debt.txt`). Regenerating would move numbers that have been published. |
| Unify the two `norm2` implementations? | They diverge on 29 names in `substation_master` and 16 in `station_key_map`, all Hokuriku. Tests pin the divergence today. Unifying changes a caliber. |
| The map states "全10地域で誤差10%以内" ("every one of the ten areas within 10%"). <!-- cjk-ok: ja-ui --> | **This is no longer true.** After the OCCTO-derived Okinawa anchor was retired as an examiner statistic, Okinawa's capture is 126%. The sentence is hardcoded in the map and must be either corrected or removed. |
| No generator for `lab_data.pv_regional_gen` and `public_data.pv_curtailment_fy2024`. | Same shape as item 3, but the missing piece is a data source, not a DDL. |
| The run registry's `engine` column holds `stage2_engine.py` for all ten published runs — a filename that no longer exists (the engine moved to `dt/engine/estimate/v6_5/` in Phase 4). | Rewriting the registry rows of published runs is a history edit, not a cleanup. The structural fix is for future runs to record an engine *version identifier* rather than a filename; the ten existing rows should be annotated, not overwritten. Part of the data→engine→result registry work. |

## Cross-repository defect, reported not fixed

`power-grid-dt-web`'s `emitter/emit.py` aggregates
`lab_data.estimated_demand_fy2024` with no `run_id` filter. A single trial run in
that table would silently double every figure it emits. Written up in
`docs/reports/RERUN.md`. That repository is outside this workspace and is not
modified from here.
