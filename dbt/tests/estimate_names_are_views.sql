-- singular: it reads the system catalogue for the kind of two named relations; no generic test checks whether a relation is a view.
-- The two names of the estimate that its readers use are views, never stored tables (formerly contracts C7 and C11). estimated_demand_fy2024 is the
-- backward-compatible view over the year-agnostic estimated_demand of the estimates schema (migrate_008), so its readers need no change; its reconciled companion, _v5r, is a
-- view so that it cannot go stale behind the estimate. Read from the system catalogue. Returns each that is missing or is not a view (relkind 'v').
-- It names the two declared sources, the same source nodes the station_features model reads, so a build runs it before that model and a failure holds it back.
with expected(schema_name, relation_name) as (
    values ('{{ source('estimates', 'estimated_demand_fy2024').schema }}', '{{ source('estimates', 'estimated_demand_fy2024').identifier }}'),
           ('{{ source('estimates', 'estimated_demand_fy2024_v5r').schema }}', '{{ source('estimates', 'estimated_demand_fy2024_v5r').identifier }}')
)
select e.schema_name, e.relation_name, c.relkind
from expected e
left join pg_catalog.pg_namespace n on n.nspname = e.schema_name
left join pg_catalog.pg_class c on c.relnamespace = n.oid and c.relname = e.relation_name
where c.relkind is distinct from 'v'
