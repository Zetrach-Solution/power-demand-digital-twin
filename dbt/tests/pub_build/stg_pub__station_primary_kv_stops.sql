-- The stops of the primary-voltage build (#1504), dt/publish/station_search.py primary_kv_problems as the retired loader ran them: one row per problem,
-- and the build stops before pub_station merges anything.
--   * a station of the roster that the export does not hold, or a station of the export the roster does not hold: the export is not the run's
--     register (both are read on the same register basis);
--   * a primary voltage that is not a positive integer.
-- The roster is the stage stg_pub__station_roster (#1524), so this test runs before pub_station is built.

with staged as (
    select station_key, primary_kv from {{ ref('stg_pub__station_primary_kv') }}
),

roster_keys as (
    select station_key from {{ ref('stg_pub__station_roster') }}
)

select 'a published station has no primary_kv entry' as problem, station_key from roster_keys
where station_key not in (select station_key from staged)
union all
select 'a primary_kv entry is for a station that is not published', station_key from staged
where station_key not in (select station_key from roster_keys)
union all
select 'a primary_kv that is not a positive integer', station_key from staged
where primary_kv is not null and primary_kv <= 0
