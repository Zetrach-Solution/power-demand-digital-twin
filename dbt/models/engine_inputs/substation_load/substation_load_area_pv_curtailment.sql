-- The substation load engine's input area_pv_curtailment: the PV output each utility curtailed, at the warehouse's grain (the half-hour of the
-- utilities' area supply-demand files), every row the warehouse holds, with the interval's start in the engine's column hour. Not aggregated: the
-- engine puts the series on its hour grid itself (substation_load.pv.area_profile), which keeps the value at the start of each hour, as the
-- production engine's join does; a half-hour mean instead would be a change of the engine's input, the estimation owner's decision
-- (docs/proposals/2026-12-15_engine_input_contracts.md, "Period and vintage"), and the model must not make it.
-- Read through the view that leaves the actual output out (decision 0006: the engine reads the curtailment column only). hour is the interval's
-- start in Japan time without a zone: the warehouse's time zone is Asia/Tokyo, so the cast gives Japan time whether the column carries a zone or not.
-- fiscal_year is derived from hour (April to March), so the export binds one year.
select
    utility::text                                                       as utility,
    ts::timestamp                                                       as hour,
    pv_curtail_mw::double precision                                     as pv_curtail_mw,
    extract(year from ts::timestamp - interval '3 months')::integer     as fiscal_year
from {{ source('canonical_engine_inputs', 'v_pv_curtailment') }}
