-- The stops of JEPX's area prices (#2082), run on the stage before pub_area_price writes anything (severity error, dbt_project.yml): a row of the run
-- whose key (run_id, utility, delivery_date, slot) is null or repeated; a utility of the nine (pub.area's ten, Okinawa having no JEPX area) whose rows
-- are not two per hour of the run's fiscal year (macros/fiscal_calendar.sql), a missing slot or a missing utility among them; and an Okinawa row or a
-- system row, which no JEPX area is. The stage raises on every stop of a line.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

with staged as (
    select cast('{{ run_id }}' as varchar) as run_id, utility, price_area, delivery_date, slot from {{ ref('stg_pub__area_price') }}
),

utilities as (
    select utility from {{ ref('stg_pub__area') }} where utility <> 'OKINAWA'
),

counted as (
    select u.utility, count(s.slot) as n from utilities as u left join staged as s on s.utility = u.utility group by u.utility
)

select 'a key column is null' as problem, utility, delivery_date, slot from staged
where run_id is null or utility is null or delivery_date is null or slot is null
union all
select 'a key is repeated', utility, delivery_date, slot from staged group by run_id, utility, delivery_date, slot having count(*) > 1
union all
select 'a utility has not two rows per hour of the fiscal year', utility, null, null from counted
where n <> 2 * {{ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) }}
union all
select 'an Okinawa row or a system row', utility, delivery_date, slot from staged
where utility = 'OKINAWA' or price_area = 'system' or utility not in (select utility from utilities)
