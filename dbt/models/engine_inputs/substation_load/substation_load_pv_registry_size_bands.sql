-- The substation load engine's input pv_registry_size_bands: PV capacity in operation by utility area and FIT size band, AC, in MW, from ANRE's
-- Table B for the quarter ending 2024-09-30. Read from the seed fit_regional_capacity_202409 (the tracked
-- artifacts/fit/fit_regional_capacity_202409.csv itself, which the production engine reads), loaded as published: casts and renames only.
-- The file's total column is not an engine column and is not returned.
select
    utility::text                                                  as utility,
    ac_lt10_mw::double precision                                   as below_10kw_mw,
    ac_10_50_mw::double precision                                  as from_10_to_50kw_mw,
    ac_50_2000_mw::double precision                                as from_50kw_to_2mw_mw,
    ac_ge2000_mw::double precision                                 as from_2mw_mw
from {{ ref('fit_regional_capacity_202409') }}
