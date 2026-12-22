-- The substation load engine's input tokyo_circuit_grades: the kind of each Tokyo 66 kV circuit and the grade of its reading, from the frozen
-- snapshot of the circuit tables (source reference, migrate_202612221700). The latest snapshot only: the greatest snapshot_version in byte order.
-- The columns are the engine's file's, in its order (substation_load.schemas.TOKYO_CIRCUIT_GRADES); the snapshot's own two columns stay in the
-- source. No order: the reader sorts by the key.
select
    busbar::text                   as busbar,
    circuit::text                  as circuit,
    kind::text                     as kind,
    grade::text                    as grade
from {{ source('reference', 'tokyo_circuit_grades') }}
where snapshot_version = (select max(snapshot_version collate "C") from {{ source('reference', 'tokyo_circuit_grades') }})
