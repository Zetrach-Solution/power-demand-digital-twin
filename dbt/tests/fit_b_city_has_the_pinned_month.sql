-- singular: the feed-in-tariff month the city totals read (the project variable fit_data_month, dbt_project.yml) is still in the source. The model reads that month
-- and no other, so a reload of public_data.fit_b_city that lost it would build every city's solar totals empty and move the served PV and the engine's PV input.
-- Returns one row, naming the month, when the sheet has no solar row of it.
select '{{ var('fit_data_month') }}' as fit_data_month,
       'public_data.fit_b_city has no solar row for the pinned feed-in-tariff month {{ var('fit_data_month') }}' as problem
where not exists (
    select 1
    from {{ source('public_data_fit_census', 'fit_b_city') }}
    where data_month = '{{ var('fit_data_month') }}'
      and energy_type = {{ fit_label('solar') }}
)
