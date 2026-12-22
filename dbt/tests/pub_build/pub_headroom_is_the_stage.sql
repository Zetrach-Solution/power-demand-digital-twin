-- What pub.station_headroom, pub.headroom_load and pub.headroom_flags serve for the run being built is the stage's, no more and no less (#1671): the
-- symmetric difference over the table, the station and the md5 of the row's text (every column as text, a null as \N, the duration curve by its md5),
-- one row per differing row, as the retired loader read each row back. The reals compare as the real the columns hold.
{{ config(tags=['pub_after_headroom']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}
{%- set values = ['operating_capacity_mw', 'operating_capacity_source', 'reached90', 'exceeds_capacity', 'long_feeder_likely', 'median', 'hours_above',
                  'lowest_hour', 'lowest_value', 'duration_curve'] %}
{%- set tables = [('station_headroom', ref('pub_station_headroom'), ['kind'] + values + ['member_reason', 'as_of', 'claim_id']),
                  ('headroom_load', ref('pub_headroom_load'), values + ['as_of', 'claim_id']),
                  ('headroom_flags', ref('pub_headroom_flags'), ['kind', 'basis', 'reason'])] %}

with served as (
{%- for name, served, columns in tables %}
    select '{{ name }}' as tbl, station_key,
           md5(station_key{% for c in columns %} || chr(9) || coalesce({{ 'md5(duration_curve)' if c == 'duration_curve' else 'cast(' ~ c ~ ' as varchar)' }}, '\N'){% endfor %}) as row_md5
    from {{ served }} where run_id = '{{ run_id }}'
    {%- if not loop.last %}
    union all
    {%- endif %}
{%- endfor %}
),

staged as (
{%- for name, served, columns in tables %}
    select '{{ name }}' as tbl, station_key,
           md5(station_key{% for c in columns %} || chr(9) || coalesce({{ 'md5(duration_curve)' if c == 'duration_curve' else 'cast(' ~ c ~ ' as varchar)' }}, '\N'){% endfor %}) as row_md5
    from {{ ref('stg_pub__headroom') }} where tbl = '{{ name }}'
    {%- if not loop.last %}
    union all
    {%- endif %}
{%- endfor %}
)

select 'headroom: served, not staged' as problem, tbl, station_key from (select * from served except select * from staged)
union all
select 'headroom: staged, not served', tbl, station_key from (select * from staged except select * from served)
