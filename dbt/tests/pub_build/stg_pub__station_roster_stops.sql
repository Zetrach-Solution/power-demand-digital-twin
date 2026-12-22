-- The two stops of the station roster that read the run's tables (#1524), as the retired loader ran them: one row per problem, and the build stops
-- before pub_station or pub_station_internal merges anything. The stage raises on every other stop of dt/publish/station_roster.py problems.
--   * a station in an area the run's pub.area does not hold (pub_area builds it, #1549: this test reads that model, so it runs after it);
--   * a station of the run's pub.station that the roster does not hold: the merge deletes nothing, so it would stay, served (a stray).
-- The run's stations are read from the attached table itself, not through a model, so this test runs before the roster's models are built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with staged as (
    select station_key, utility from {{ ref('stg_pub__station_roster') }}
),

run_areas as (
    select utility from {{ ref('pub_area') }} where run_id = '{{ run_id }}'
),

run_keys as (
    select station_key from {{ pub.database }}.{{ pub.schema }}.station where run_id = '{{ run_id }}'
)

select 'a station is in an area the run''s pub.area does not hold' as problem, station_key from staged
where utility not in (select utility from run_areas)
union all
select 'the run''s pub.station holds a station the roster does not', station_key from run_keys
where station_key not in (select station_key from staged)
