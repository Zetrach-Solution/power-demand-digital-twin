# 0083. The canonical projection has its own login

- Date: 2026-12-18
- Decided by: the project lead: the approving review of this record's pull request ([recorded approval](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013)); drafted by an agent job (issue #1264, slice 2 of #479)
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: 0065 point 3, its table, by one row (below). Points 3 and 4 stand: one group role per layer, and a writer outside the layers holds its own grants.

## Context

`pgdt_pipeline` runs two tasks that write the projection the map and the API read: `sync_canonical` (`pipelines/sync_canonical.py`) and
`publish_capture` (`dt/validate/publish_capture.py`). Both ran as `dt/db`'s docker exec default, `pgdt_platform`, a member of the ingest layer
role `pgdt_ingest`. So the projection's writes sat on the ingest layer: migration 018 granted them to `pgdt_platform`, and migration 078 moved
them to `pgdt_ingest`. Every loader could therefore rewrite the projection, and the projection could write every ingested source.

## Decision

1. **The canonical projection runs as its own login role, `pgdt_projection`** (`db/migrate_202612181600_projection_role.sql`). It is LOGIN NOINHERIT with a connection
   limit of 2. It connects through docker exec inside the container, as the roles of migration 018 do, so it has no password and no DSN file.
2. **It reads through the read-only layer.** Its one membership is `pgdt_read`, WITH INHERIT TRUE. Its writes are its own grants, exactly the
   INSERT, UPDATE and DELETE targets in the code of the two modules: `canonical.demand` (INSERT, UPDATE, DELETE), `canonical.node` (INSERT,
   UPDATE), `canonical.correction_log` (INSERT), `validation.station_key_map` (INSERT) and `lab_data.estimation_run` (UPDATE of
   `t2_capture_pct` alone, under an all-rows policy). It creates nothing.
3. **The writes are not on `pgdt_transform`.** `dbt_dev_runner` is an inheriting member of that role (migration 081), so the dbt dev target could
   then write production tables.
4. **`pgdt_ingest` gives up the writes that only the projection makes**: those on `canonical.demand`, on `canonical.node`, on `t2_capture_pct`, and
   INSERT on `validation.station_key_map`, which `pipelines/sync_canonical.py` alone writes. It keeps INSERT on `canonical.correction_log`, which
   the loaders append to.

0065's table gains this row:

| Layer | Group role | Member |
|---|---|---|
| read-only, for reads only | `pgdt_read` | `pgdt_projection`, which holds its writes directly (point 4 of 0065) |

## Mainstream equivalent

A dedicated service login per writer, least privilege by explicit grants, and group roles that login roles inherit their reads from: standard
PostgreSQL practice. `governance/check_role_grants.py` probes it, the same way it probes the other roles (concern `privilege_tests`, decision 0059).

## Consequences

- `pgdt_projection` enters `names.new` in `docs/architecture/model.yaml`, `dt/db/client.py` `ROLES`, and `governance/role_probes.py`
  (`DIRECT_HOLDERS`, `DIRECT_READS`, its probes and a gate that skips them while the role is absent).
- `validation` still belongs to the superuser, so two superuser steps go with migration 202612181600. Before it, the superuser gives
  `pgdt_migrator` the right to grant INSERT on `validation.station_key_map`. After it, the superuser revokes that INSERT from `pgdt_ingest`.
- The other writers that `governance/policies/layering.yaml` names for `canonical` and the run register, `dt.foundation` and
  `dt.validate.apply_h0_registry`, keep their current route, and they lose nothing. `dt.foundation` writes other `canonical` tables (the hosting
  capacity, the roster, the mesh allocation, the Voronoi regions) and appends to `canonical.correction_log`. `apply_h0_registry` updates the
  run register's `metrics`, not `t2_capture_pct`. No module under `dt/` or `pipelines/` but the two of point 1 writes a relation that point 4
  takes away; `tests/unit/test_migrate_202612181600.py` checks this. Moving those writers off `pgdt_platform` is the next step.
- Reversible: `DROP ROLE` after `DROP OWNED BY`, and the ingest layer's grants given back (the migration's header).

## Evidence

- Issue #1264 (#479 slice 2); decisions 0064 and 0065; migrations 018, 078, 081 and 202612181600; `pipelines/sync_canonical.py`,
  `dt/validate/publish_capture.py`, `orchestration/dags/pgdt_pipeline.py`.
