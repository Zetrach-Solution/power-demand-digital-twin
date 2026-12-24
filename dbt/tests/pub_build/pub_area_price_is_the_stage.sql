-- What pub.area_price serves for the run being built is the stage's rows, no more and no less (#2082): the symmetric difference over every column,
-- one row per differing row.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select utility, price_area, delivery_date, slot, price_yen_per_kwh from {{ ref('pub_area_price') }} where run_id = '{{ run_id }}'
),

staged as (
    select utility, price_area, delivery_date, slot, price_yen_per_kwh from {{ ref('stg_pub__area_price') }}
),

served_only as (select * from served except select * from staged),

staged_only as (select * from staged except select * from served)

select 'served, not in the export' as problem, * from served_only
union all
select 'in the export, not served', * from staged_only
