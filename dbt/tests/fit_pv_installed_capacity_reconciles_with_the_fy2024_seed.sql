-- The parallel run before the cutover (#1548, epic #1397): fit_pv_installed_capacity's FY2024 rows, summed per utility area and size band and
-- rounded to 0.1 MW as dt/foundation/build_fit_regional.py rounded them, equal the hand-built seed fit_regional_capacity_202409 the engine reads
-- today. Any row returned is a utility area and band where the two differ, with both values; an area only one side has is returned too, with the
-- other side empty. Until it is green on the warehouse no consumer moves to the model.
{{ config(severity='error') }}
with model as (
    select utility, band, round((sum(kw) / 1000)::numeric, 1) as mw
    from {{ ref('fit_pv_installed_capacity') }}
    cross join lateral (values ('lt10', lt10_kw), ('10_50', from_10_to_50_kw), ('50_2000', from_50_to_2000_kw), ('ge2000', from_2000_kw)) as b(band, kw)
    where fiscal_year = 2024
    group by utility, band
),
seed as (
    select utility, band, mw::numeric as mw
    from {{ ref('fit_regional_capacity_202409') }}
    cross join lateral (values ('lt10', ac_lt10_mw), ('10_50', ac_10_50_mw), ('50_2000', ac_50_2000_mw), ('ge2000', ac_ge2000_mw)) as b(band, mw)
)
select coalesce(m.utility, s.utility) as utility, coalesce(m.band, s.band) as band, m.mw as model_mw, s.mw as seed_mw
from model as m
full join seed as s on s.utility = m.utility and s.band = m.band
where m.mw is distinct from s.mw
