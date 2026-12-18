-- The feed-in-tariff solar totals of each city, for the pinned data month: certified capacity (kW) and number of certifications, split at 10 kW (residential below,
-- commercial from 10 kW). A row of the sheet with a non-empty sub_class ("of which ...") is a breakdown of its parent row and is left out, so nothing is counted twice.
-- The crosswalk from the sheet's municipality name to the city (v_fit_city_xwalk) is a pinned input that has no generator (tests/fit_city_xwalk_is_the_pinned_crosswalk.sql).
-- The sums are exact (the sheet's values are numeric). The one writer of these rows: staging.fit_pv_city_solar is a view over this model as the prod target builds it
-- (migrate_066). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt). A materialized view (models/schema.yml): a build refreshes it
-- with its stored definition, so a change of this SQL ships with dbt run --full-refresh -s fit_pv_city_solar+ (dbt/README.md).
-- The data month is the project variable fit_data_month (dbt_project.yml), not the latest month loaded, so a reload of the sheet moves nothing
-- (tests/fit_b_city_has_the_pinned_month.sql fails if the source loses that month).
-- The Japanese strings of the sheet's categories are written as the characters the table holds, through chr(), so that this file stays in English.
with base as (
    select x.pref_name || x.city_name as city_key, f.capacity_class, f.sheet_type, sum(f.value) as v
    from {{ source('public_data_fit_census', 'fit_b_city') }} f
    join {{ source('canonical_fit_views', 'v_fit_city_xwalk') }} x on x.fit_name = f.city_name
    where f.energy_type = {{ fit_label('solar') }}
      and f.data_month = '{{ var('fit_data_month') }}'
      and f.sheet_type in ({{ fit_label('certified_capacity') }}, {{ fit_label('certified_count') }})
      and coalesce(f.sub_class, '') = ''
    group by 1, 2, 3
)
select city_key,
       coalesce(sum(v) filter (where capacity_class = {{ fit_label('below_10kw') }} and sheet_type = {{ fit_label('certified_capacity') }}), 0) as res_kw,
       coalesce(sum(v) filter (where capacity_class = {{ fit_label('from_10kw') }}  and sheet_type = {{ fit_label('certified_capacity') }}), 0) as com_kw,
       coalesce(sum(v) filter (where capacity_class = {{ fit_label('below_10kw') }} and sheet_type = {{ fit_label('certified_count') }}), 0) as res_cnt,
       coalesce(sum(v) filter (where capacity_class = {{ fit_label('from_10kw') }}  and sheet_type = {{ fit_label('certified_count') }}), 0) as com_cnt
from base
group by 1
