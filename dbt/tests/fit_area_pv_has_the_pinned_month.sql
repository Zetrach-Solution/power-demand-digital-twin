-- singular: the feed-in-tariff month the city totals read (the project variable fit_data_month, dbt_project.yml) is still in the source. The model reads that
-- month's snapshot of Table B and no other, so a reload of public_data.fit_area_pv that lost it, or lost one of the four series the model sums, would build every
-- city's solar totals empty (or a column of them zero) and move the served PV and the engine's PV input.
-- Returns one row per series of the four (capacity and count, below and from 10 kW) that has no municipal certified_new row at the pinned snapshot.
with wanted as (
    select q.quantity, b.size_band
    from (values ('capacity_kw'), ('count')) as q(quantity)
    cross join (values ('lt10kw'), ('ge10kw')) as b(size_band)
)
select '{{ var('fit_data_month') }}' as fit_data_month,
       w.quantity,
       w.size_band,
       'public_data.fit_area_pv has no Table B certified_new row of this series for the pinned feed-in-tariff month {{ var('fit_data_month') }}' as problem
from wanted w
where not exists (
    select 1
    from {{ source('public_data', 'fit_area_pv') }} f
    where f.table_code = 'B'
      and not f.is_total
      and f.measure = 'certified_new'
      and f.quantity = w.quantity
      and f.size_band = w.size_band
      and f.snapshot_end = (to_date('{{ var('fit_data_month') }}', 'YYYYMM') + interval '1 month' - interval '1 day')::date
)
