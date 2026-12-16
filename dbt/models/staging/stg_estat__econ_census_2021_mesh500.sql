-- One row per JIS half mesh (500 m) of the 2021 Economic Census for Business Activity (e-Stat T001162), with the three indicators the substation
-- load estimate reads today from the older tables as wide columns: establishments and employees in all industries, and employees in
-- manufacturing (industry E). The indicators are found by the English label the loader gives them in the lookup
-- (dt/ingest/estat_econ_census_2021.py, STAGED), so no e-Stat column code is typed here. A suppressed value stays null, with its flag beside it:
-- nothing is imputed. A view: it stores nothing, and reads the source as dlt last loaded it. No engine input reads it yet; repointing one is a
-- separate, reviewed step (#1219).
{{ config(materialized='view') }}

with indicators as (
    select indicator_code, label_en
    from {{ source('estat_econ_census_2021', 'estat_econ_census_2021_indicator') }}
    where stats_id = 'T001162'
        and label_en in (
            'establishments, all industries',
            'employees, all industries',
            'employees, industry E (manufacturing)'
        )
),

cells as (
    select c.mesh_code, c.survey_year, i.label_en, c.value, c.suppressed
    from {{ source('estat_econ_census_2021', 'estat_econ_census_2021_mesh500_industry') }} as c
    inner join indicators as i on i.indicator_code = c.indicator_code
)

select
    mesh_code,
    min(survey_year) as survey_year,
    max(value) filter (where label_en = 'establishments, all industries') as establishments,
    bool_or(suppressed) filter (where label_en = 'establishments, all industries') as establishments_suppressed,
    max(value) filter (where label_en = 'employees, all industries') as employees,
    bool_or(suppressed) filter (where label_en = 'employees, all industries') as employees_suppressed,
    max(value) filter (where label_en = 'employees, industry E (manufacturing)') as employees_manufacturing,
    bool_or(suppressed) filter (where label_en = 'employees, industry E (manufacturing)') as employees_manufacturing_suppressed
from cells
group by mesh_code
