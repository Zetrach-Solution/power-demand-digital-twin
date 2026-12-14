-- Contract C8: no retired table has come back. Each retired relation is named with its schema: the first version named none and raised a false
-- alarm on a table of the same name in another schema (2026-07-20), so a contract is checked against evidence too. migrate_008 (2026-07-20) took
-- estimated_demand, in the estimate's schema, off the list: the name is reused by the year-agnostic estimate table (the old table of that name is retired;
-- c10_*.sql hold its structure). Read from the system catalogue, which needs no grant; each schema is taken from a declared source, never written.
-- Returns one row per retired relation that exists, of any relkind.
with retired(schema_name, relation_name) as (
    values ('{{ source('public_data', 'flow_estimation_input').schema }}', 'utility_flow'),
           ('{{ source('estimates', 'estimated_demand_fy2024').schema }}', 'estimated_demand_caplf'),
           ('{{ source('estimates', 'estimated_demand_fy2024').schema }}', 'estimated_demand_fy2024_wls'),
           ('{{ source('estimates', 'estimated_demand_fy2024').schema }}', 'estimated_demand_fy2024_old')
)
select r.schema_name, r.relation_name, c.relkind
from retired r
join pg_catalog.pg_namespace n on n.nspname = r.schema_name
join pg_catalog.pg_class c on c.relnamespace = n.oid and c.relname = r.relation_name
