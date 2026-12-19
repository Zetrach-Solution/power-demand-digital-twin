-- The substation load engine's input area_aggregates: per utility area, the manufacturing share of employees and households per MW of listed
-- capacity. Read from the seed national_verdict_v5 (the tracked artifacts/out/national_verdict_v5.csv itself, which the production engine reads),
-- loaded as published: casts and renames only. The file's adjustment and its two diagnostic ratios are not engine columns and are not returned.
select
    u::text                                                        as utility,
    manu_share::double precision                                   as manufacturing_share,
    hh_per_cap::double precision                                   as households_per_mw
from {{ ref('national_verdict_v5') }}
