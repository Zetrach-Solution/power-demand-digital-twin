-- The substation load engine's input tokyo_circuit_connections: the customers supplied directly and the generators connected on each Tokyo 66 kV
-- circuit, from the frozen snapshot of the circuit tables (source reference, migrate_202612221700). The latest snapshot only: the greatest
-- snapshot_version in byte order. The columns are the engine's file's, in its order (substation_load.schemas.TOKYO_CIRCUIT_CONNECTIONS); the
-- snapshot's own two columns stay in the source. No order: the reader sorts by the key.
select
    busbar::text                       as busbar,
    circuit::text                      as circuit,
    direct_customers::double precision as direct_customers,
    generators::double precision       as generators
from {{ source('reference', 'tokyo_circuit_connections') }}
where snapshot_version = (select max(snapshot_version collate "C") from {{ source('reference', 'tokyo_circuit_connections') }})
