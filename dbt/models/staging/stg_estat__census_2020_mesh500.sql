-- One row per JIS half mesh (500 m) of the 2020 Population Census, with four household indicators as wide columns: total households and
-- single-person households (e-Stat T001141), and households in detached houses and in apartment buildings (T001194, which counts households by
-- the type of building they live in, not dwellings). The indicators are found by the English label the loader gives them in the lookup
-- (dt/ingest/estat_pop_census_2020.py, STAGED), so no e-Stat column code is typed here. A suppressed value stays null, with its flag beside it:
-- nothing is imputed. A view: it stores nothing, and reads the source as dlt last loaded it. No engine input reads it (#1223).
{{ config(materialized='view') }}

with indicators as (
    select indicator_code, label_en
    from {{ source('estat_pop_census_2020', 'estat_pop_census_2020_indicator') }}
    where (stats_id = 'T001141' and label_en in ('households, total', 'single-person households'))
        or (stats_id = 'T001194' and label_en in ('households in detached houses', 'households in apartment buildings'))
),

cells as (
    select c.mesh_code, c.survey_year, i.label_en, c.value, c.suppressed
    from {{ source('estat_pop_census_2020', 'estat_pop_census_2020_mesh500_households') }} as c
    inner join indicators as i on i.indicator_code = c.indicator_code
    union all
    select c.mesh_code, c.survey_year, i.label_en, c.value, c.suppressed
    from {{ source('estat_pop_census_2020', 'estat_pop_census_2020_mesh500_housing') }} as c
    inner join indicators as i on i.indicator_code = c.indicator_code
)

select
    mesh_code,
    min(survey_year) as survey_year,
    max(value) filter (where label_en = 'households, total') as total_households,
    bool_or(suppressed) filter (where label_en = 'households, total') as total_households_suppressed,
    max(value) filter (where label_en = 'single-person households') as single_person_households,
    bool_or(suppressed) filter (where label_en = 'single-person households') as single_person_households_suppressed,
    max(value) filter (where label_en = 'households in detached houses') as detached_house_households,
    bool_or(suppressed) filter (where label_en = 'households in detached houses') as detached_house_households_suppressed,
    max(value) filter (where label_en = 'households in apartment buildings') as apartment_households,
    bool_or(suppressed) filter (where label_en = 'households in apartment buildings') as apartment_households_suppressed
from cells
group by mesh_code
