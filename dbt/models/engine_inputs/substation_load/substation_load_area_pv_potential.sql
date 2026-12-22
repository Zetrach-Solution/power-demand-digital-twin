-- The substation load engine's input area_pv_potential: the hourly potential PV of each utility area in every fiscal year the generator's
-- table holds, before curtailment, with the year in fiscal_year (the table's fy, 'FY' and four digits, as an integer); the export binds one.
-- Read through the view that holds the generator's table (dbt/grants.yml, views_by_migration). hour is the start of the hour in Japan
-- time without a zone, as the engine's files store it: the warehouse's time zone is Asia/Tokyo, so the cast gives Japan time whether the column
-- carries a zone or not.
select
    utility::text                       as utility,
    ts::timestamp                       as hour,
    pv_potential_mw::double precision   as pv_potential_mw,
    substring(fy from 3)::integer       as fiscal_year
from {{ source('canonical_engine_inputs', 'v_pv_regional_gen') }}
