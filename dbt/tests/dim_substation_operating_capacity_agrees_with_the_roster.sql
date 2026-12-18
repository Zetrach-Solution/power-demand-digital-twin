-- dim_substation (#1263): a warning, never a failure. Operating capacity's system of record is the register (the Lead's ruling of 2026-12-18,
-- so no published figure moves); the canonical roster carries a second copy, opcap_mw. This test counts the matched substations where both hold
-- a value and the two differ by more than 0.05 MW (rounding), so the disagreement is measured before one of the copies is deprecated.
-- Returns one row per disagreeing substation, its key only.
{{ config(severity='warn') }}
select d.utility, d.register_station_id
from {{ ref('dim_substation') }} as d
join {{ source('canonical_engine_inputs', 'haihen_roster') }} as r
  on r.utility = d.utility
 and r.official_code = d.roster_official_code
where d.operating_capacity_mw is not null
  and r.opcap_mw > 0
  and abs(d.operating_capacity_mw - r.opcap_mw) > 0.05
