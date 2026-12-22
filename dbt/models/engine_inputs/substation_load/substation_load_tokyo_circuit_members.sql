-- The substation load engine's input tokyo_circuit_members: the substations each Tokyo 66 kV circuit supplies, from the frozen snapshot of the
-- circuit tables (source reference, migrate_202612221700). The latest snapshot only: the greatest snapshot_version in byte order. The columns are
-- the engine's file's, in its order (substation_load.schemas.TOKYO_CIRCUIT_MEMBERS); the snapshot's own two columns stay in the source. No order:
-- the reader sorts by the key.
select
    busbar::text                   as busbar,
    circuit::text                  as circuit,
    substation::text               as substation
from {{ source('reference', 'tokyo_circuit_members') }}
where snapshot_version = (select max(snapshot_version collate "C") from {{ source('reference', 'tokyo_circuit_members') }})
