-- The substation load engine's input area_aggregates: per utility area, the manufacturing share of employees and households per MW of listed
-- capacity. Read from the seed area_aggregates (the engine columns of the tracked artifacts/out/national_verdict_v5.csv, which the production
-- engine reads, held equal to it by tests/unit/test_dbt_project.py), loaded as published: casts and renames only.
select
    u::text                                                        as utility,
    manu_share::double precision                                   as manufacturing_share,
    hh_per_cap::double precision                                   as households_per_mw
from {{ ref('area_aggregates') }}
