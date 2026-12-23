# 0089. The engine's login reads the engine input models, and the shadow run's export runs as it

- Date: 2026-12-23
- Decided by: the project lead, to rule; drafted by an agent job for issue #1725 at the automatic review's request, because no record
  named the ruling the design note's step 4 left open
- Approval: none yet. The record is accepted only by the project lead's approving review of the pull request that carries it, or by a
  comment of the project lead's that this line then links; until then nothing of #1725 may merge. The project lead's rulings of
  2026-12-21 (https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1330#issuecomment-7897333490) make the TEPCO-area
  circuit tables and measured flows inputs of the production estimate, read by the engine's role; they predate this record and do not
  rule on point 3, the plan task holding the engine's writes
- Status: proposed
- Amends: 0075 point 1, which limits `pgdt_engine`'s reads to the relations in the SQL of the production estimate's code

## Context

The design note on engine input contracts (`docs/proposals/2026-12-15_engine_input_contracts.md`, "For the Lead", step 4) left the reader of
the prod target's schema `dbt_prod` to the project lead: no database role existed for a model platform job, and `pgdt_engine`, the production
estimate's login, reads only what that code reads (decision 0075 point 1, migration 080). Decision 0080 point 2 puts batch inference in
Airflow, and 0081 makes it the one generic DAG `estimate_run`, but neither names the role its tasks run as. The three Tokyo circuit models of
#1434 were granted to `pgdt_engine` on the prod target in anticipation of that ruling; the grant needs `USAGE` on `dbt_prod` to take effect.

## Decision

1. **The reader of the engine input models is `pgdt_engine`.** On the prod target only, it has `SELECT` on every model of
   `dbt/models/engine_inputs/substation_load/` and `USAGE` on `dbt_prod`, and nothing else in that schema. This is an addition to 0075 point
   1's list: the relations the batch inference engine of 0080 reads, beside those the production estimate's code reads.
2. **The route is dbt's own config on the folder**, declared in `dbt/dbt_project.yml`: `+grants` for `SELECT`, and a post-hook
   (`dbt/macros/engine_inputs.sql`) for `USAGE`, since `dbt_runner` owns `dbt_prod`. No migration and no reader view per model.
3. **`estimate_run`'s `plan` task runs as `pgdt_engine`**, over the DSN file of the host setting `PGDT_ENGINE_DSN_FILE`, the login
   `pgdt_pipeline`'s estimate task already uses. The task therefore holds the engine's writes of 0075 point 2 as well as its reads; it uses
   none of them. Every other task of `estimate_run` keeps the pinned empty role.

## Mainstream equivalent

A least-privilege workload identity for batch inference: the scoring job's service principal reads a governed data product through grants
its producer declares in the transformation tool (dbt's `grants` config, dbt-postgres), never through a shared administrative login. The
alternative, a login of its own for the model platform's reader, would separate the reads from the estimate's writes; it is not taken now
because the shadow run and the production estimate are the same engine's two runs, and a second login is a second credential on the host.

## Consequences

- A model added to the folder is readable by `pgdt_engine` on prod with no further grant; a model that must not be is placed outside it.
- The engine's login is no longer read-limited to the production estimate's code; `docs/GLOSSARY.md` ("engine role") and 0075 point 1 are
  read with this record.
- Splitting the reader from the writer (a read-only login for `plan`) stays open as a follow-up if the project lead wants the writes out of
  the shadow run's reach.

## Evidence

- Issue #1725; issues #1205 and #1434; decisions 0075, 0080 and 0081.
- `dbt/dbt_project.yml`, `dbt/macros/engine_inputs.sql`, `orchestration/dags/estimate_run.py`, `orchestration/pgdt_pins.py`,
  `dt/registry/model_inputs.py`; `tests/unit/test_dbt_project.py`, `tests/unit/test_estimate_run_dag.py`.
