-- The substation load engine's input pv_registry_size_bands: PV capacity in operation by utility area and FIT size band, AC, in MW, from ANRE's
-- Table B at each fiscal year's 30 September, for every fiscal year fit_pv_installed_capacity holds (#1641, epic #1397). Each band is the sum
-- of the year's municipalities in the area, rounded to 0.1 MW as dt/foundation/build_fit_regional.py rounded them, the reconciliation test
-- fit_pv_installed_capacity_reconciles_with_the_fy2024_seed's rounding, so FY2024 gives the engine's file value for value. The export binds one year.
select
    utility::text                                                  as utility,
    round((sum(lt10_kw) / 1000)::numeric, 1)::double precision     as below_10kw_mw,
    round((sum(from_10_to_50_kw) / 1000)::numeric, 1)::double precision as from_10_to_50kw_mw,
    round((sum(from_50_to_2000_kw) / 1000)::numeric, 1)::double precision as from_50kw_to_2mw_mw,
    round((sum(from_2000_kw) / 1000)::numeric, 1)::double precision as from_2mw_mw,
    fiscal_year::integer                                           as fiscal_year
from {{ ref('fit_pv_installed_capacity') }}
group by fiscal_year, utility
