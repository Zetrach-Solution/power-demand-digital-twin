-- The stops of the primary-voltage build (#1504), dt/publish/station_search.py primary_kv_problems as the retired loader ran them: one row per problem,
-- and the build stops before pub_station_primary_kv merges anything.
--   * a station of the run in pub.station that the export does not hold, or a station of the export the run does not hold: the export is not the
--     run's register (the roster is loaded first, from the same register basis);
--   * a primary voltage that is not a positive integer.
-- The run's keys are read from the attached table itself, not through the model, so this test runs before the model is built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with staged as (
    select station_key, primary_kv from {{ ref('stg_pub__station_primary_kv') }}
),

run_keys as (
    select station_key from {{ pub.database }}.{{ pub.schema }}.station where run_id = '{{ run_id }}'
)

select 'a published station has no primary_kv entry' as problem, station_key from run_keys
where station_key not in (select station_key from staged)
union all
select 'a primary_kv entry is for a station that is not published', station_key from staged
where station_key not in (select station_key from run_keys)
union all
select 'a primary_kv that is not a positive integer', station_key from staged
where primary_kv is not null and primary_kv <= 0
