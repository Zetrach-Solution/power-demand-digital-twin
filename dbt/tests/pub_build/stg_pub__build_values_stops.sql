-- The stop the build record's loader made before it wrote (#1791): one row per definition the run being built records that no writer of the table
-- gives. A name is a writer's when a stage of pub_build_definition holds it (the build values, the legend scale, the service areas, the member frames,
-- the lenses or the headroom map), when it is the seal's (var pub_target.seal_name), or when it starts with station_primary_kv_, the prefix the
-- retired primary-voltage loader wrote into sealed runs. The merge deletes nothing (pub_build_w holds no DELETE on the table), so a definition left from
-- an earlier build would stay, served; the remedy is the run's rollback by the Operator (load_build_record.py --rollback), then the build run again.
{{ config(tags=['pub_after_headroom']) }}
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with staged as (
    select name from {{ ref('stg_pub__build_values') }}
    union all
    select name from {{ ref('stg_pub__legend_scale') }}
    union all
    select name from {{ ref('stg_pub__service_area_definition') }}
    union all
    select name from {{ ref('stg_pub__frames_definition') }}
    union all
    select name from {{ ref('stg_pub__lens_definition') }}
    union all
    select name from {{ ref('stg_pub__headroom_definition') }}
)

select 'build_definition: the run records a definition no stage gives' as problem, d.name
from {{ ref('pub_build_definition') }} as d
where d.run_id = '{{ run_id }}'
  and d.name not in (select name from staged)
  and d.name <> '{{ pub.seal_name }}'
  and not starts_with(d.name, 'station_primary_kv_')
