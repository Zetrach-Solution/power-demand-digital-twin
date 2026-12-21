# 0065. The engine has its own role, and each layer has a group role

- Date: 2026-12-06
- Decided by: the project lead, in the Lead session (the decision of 2026-12-06); recorded by an agent job (issue #554, slice 1 of V9, part of #479)
- Status: accepted, amended by 0075 (points 1, 5 and 6: the engine reads what the estimate reads, with no row-scoped policy and no `firewall_scope`) and by 0083 (point 3's table: `pgdt_projection` reads through `pgdt_read` and holds its writes directly). [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).

## Context

The production estimate runs as the superuser: the `estimate` task of `pgdt_pipeline` runs `pipelines/persist_stage2_fy2024.py` with `DT_DSN` empty (`orchestration/pgdt_pins.py`, `ENV`), so `dt/db` goes through `docker exec ... psql -U postgres`. The validation firewall (decisions 0003 and 0036, discipline 1 of `CLAUDE.md`, contract C17) is therefore enforced in code only. Migration 018 says so: a grant cannot tell analysis from use.

The login roles on pgdt-db each carry their own grants: `pgdt_platform` and `pgdt_estimation` (migration 018), `dbt_runner` (migration 030, `dbt/grants.yml`) and `pgdt_ci_ro` (migration 072). `pgdt_service_ro` (migration 016) is a NOLOGIN group role with no member.

## Decision

1. **The production engine runs as its own login role, `pgdt_engine`.** It has no rights on `validation`, on the examiner-statistics tables or on `proprietary`, except the TEPCO truth rows it calibrates on, which it reads through a row-level policy.
2. **`pgdt_estimation` keeps reading truth, for analysis only.** It is the research lane's role (decision 0050), not a layer.
3. **One NOLOGIN group role per layer, which today's login roles join:**

   | Layer | Group role | Member |
   |---|---|---|
   | ingest | `pgdt_ingest` | `pgdt_platform` |
   | transform | `pgdt_transform` | `dbt_runner` |
   | serve | `pgdt_service_ro` (existing) | none today |
   | read-only | `pgdt_read` | `pgdt_ci_ro` |

   The serve layer has one role per concern: there is no second serve role. The rename of `pgdt_service_ro` to `pgdt_serve` is a stage 3 entry in `names.retired`.
4. **`pgdt_engine` joins no layer role, and neither does `pgdt_estimation`.** The engine's grants stay in one place, so the database side of the firewall is read in one migration.
5. **The engine's rights are:**
   - SELECT on what the registered engine's closure reads (`governance/firewall_scope.py`, `scope()`);
   - the writes `persist_stage2_fy2024.py` makes: DELETE and COPY on `lab_data.estimated_demand`, INSERT and UPDATE on `lab_data.estimation_run`, and INSERT on the run-registry logs;
   - SELECT, under a row-level policy that admits TEPCO's rows only, on the tables the calibration modules read (`ALLOW` in `firewall_scope.py`): `validation.tepco_bank_fy2024_full`, `validation.tepco_bank_fy2024`, `public_data.area_demand_by_voltage`, and the bridge `validation.station_key_map`.
6. **Row-level security on a table means every other reader needs a policy too, or it sees no row** (IWA-86; the policies of migration 072). Each table that gets a policy for the engine also gets one for each existing reader, written so that reader keeps what it sees today.
7. **A grant now narrows what the engine can read; C17 stays the rule for code.** The two are checked against each other (slice 2).
8. **This record amends nothing in 0003 or 0036.** The rule that truth may be read to analyse and never fed to a class R engine is unchanged; this record adds a database-side limit on the production engine.

## Mainstream equivalent

Least privilege by a dedicated service role, group roles that hold privileges and login roles that inherit them, and row-level security for row-scoped access are the standard PostgreSQL practice. Nothing is invented here; concern `privilege_tests` names pgTAP as its target tool (decision 0059).

## Consequences

- Nothing moves with this record: no migration, grant or code changes. The roles, the grants, the policies and the check against C17 are slices 2 to 4 of V9.
- In `docs/architecture/model.yaml`, `pgdt_engine`, `pgdt_ingest`, `pgdt_transform` and `pgdt_read` enter `names.new` before code uses them; `pgdt_service_ro` enters `names.retired` with target `pgdt_serve`, stage 3; concern `privilege_tests` takes row `V9`.
- `student_ro`, `researcher_rw` and `pi_admin` are not touched; they keep their own open entry in `names.retired`.
- After slice 4 the estimate no longer needs the superuser; that route stays break-glass only (decision 0064).

## Evidence

- The project lead, Lead session, 2026-12-06.
- Issue #554; decisions 0003, 0036, 0050 and 0064; migrations 016, 018, 030 and 072; `governance/firewall_scope.py`, `pipelines/persist_stage2_fy2024.py`, `orchestration/pgdt_pins.py`.
