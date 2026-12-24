-- The feed-in-tariff solar totals of each city, for the pinned data month: certified capacity (kW) and number of certifications, split at 10 kW (residential below,
-- commercial from 10 kW). Read from ANRE's Table B as pgdt_load_fit_area loads it (public_data.fit_area_pv, #1734): the municipal rows, measure certified_new, bands
-- lt10kw and ge10kw. A row with of_which is part of another row's value and is left out, so nothing is counted twice.
-- The crosswalk from the sheet's municipality name to the city (v_fit_city_xwalk) is a pinned input that has no generator (tests/fit_city_xwalk_is_the_pinned_crosswalk.sql).
-- The one writer of these rows, and their one name: readers read dbt_prod.fit_pv_city_solar, as the prod
-- target builds it. Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml): a build refreshes it
-- with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s fit_pv_city_solar+ (dbt/README.md).
-- The data month is the project variable fit_data_month (dbt_project.yml), read as the snapshot of that month's last day, not the latest quarter loaded, so a reload
-- moves nothing (tests/fit_area_pv_has_the_pinned_month.sql fails if the source loses that snapshot).
with base as (
    -- value is double precision; the workbook holds at most 3 decimals, so each value is rounded to 3 before the sum to drop floating-point noise (#2093)
    select x.pref_name || x.city_name as city_key, f.quantity, f.size_band, sum(round(f.value::numeric, 3)) as v
    from {{ source('public_data', 'fit_area_pv') }} f
    join {{ source('canonical_fit_views', 'v_fit_city_xwalk') }} x on x.fit_name = f.area_label_ja
    where f.table_code = 'B'
      and not f.is_total
      and not f.of_which
      and f.measure = 'certified_new'
      and f.quantity in ('capacity_kw', 'count')
      and f.size_band in ('lt10kw', 'ge10kw')
      and f.snapshot_end = (to_date('{{ var('fit_data_month') }}', 'YYYYMM') + interval '1 month' - interval '1 day')::date
    group by 1, 2, 3
)
select city_key,
       coalesce(sum(v) filter (where size_band = 'lt10kw' and quantity = 'capacity_kw'), 0) as res_kw,
       coalesce(sum(v) filter (where size_band = 'ge10kw' and quantity = 'capacity_kw'), 0) as com_kw,
       coalesce(sum(v) filter (where size_band = 'lt10kw' and quantity = 'count'), 0)       as res_cnt,
       coalesce(sum(v) filter (where size_band = 'ge10kw' and quantity = 'count'), 0)       as com_cnt
from base
group by 1
