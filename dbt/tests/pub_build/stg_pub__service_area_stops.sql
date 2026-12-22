-- The stops of the service areas that read the run's tables (#1580), as the retired loader ran them: one row per problem, and the build stops before
-- pub_service_area merges anything. The stage raises on every other stop of dt/publish/service_areas.py.
--   * the stage's stations are not the run's pub.station (pub_station builds it: this test reads that model, so it runs after it), either way;
--   * frame_col is not 0 to n-1, each once: stg_pub__frames reads the units by it;
--   * a station of the run's pub.service_area that the stage does not hold: the merge deletes nothing (pub_build_w holds no DELETE on
--     pub.service_area), so it would stay, served (a stray). The remedy is the run's rollback by the Operator (load_build_record.py --rollback deletes
--     the run's service areas with its areas and its record, after the later tables' rollbacks), then the run built again.
-- The run's service areas are read from the attached table itself, not through the model, so this test runs before the model is built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with staged as (
    select station_key, frame_col from {{ ref('stg_pub__service_area') }}
),

run_keys as (
    select station_key from {{ ref('pub_station') }} where run_id = '{{ run_id }}'
)

select 'the run''s pub.station holds a station the stage does not' as problem, station_key from run_keys
where station_key not in (select station_key from staged)
union all
select 'the stage holds a station the run''s pub.station does not', station_key from staged
where station_key not in (select station_key from run_keys)
union all
select 'frame_col is not 0 to n-1, each once', null
where (select count(distinct frame_col) <> count(*) or count(frame_col) <> count(*) or min(frame_col) <> 0 or max(frame_col) <> count(*) - 1 from staged)
union all
select 'the run''s pub.service_area holds a station the stage does not', station_key
from {{ pub.database }}.{{ pub.schema }}.service_area
where run_id = '{{ run_id }}' and station_key not in (select station_key from staged)
