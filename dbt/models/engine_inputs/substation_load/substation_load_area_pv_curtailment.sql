-- The substation load engine's input area_pv_curtailment: the PV output each utility curtailed, at the warehouse's grain (the half-hour of the
-- utilities' area supply-demand files), every row the warehouse holds. Not aggregated: whether the engine takes the hour-start value or the
-- half-hour mean is undecided (docs/proposals/2026-12-15_engine_input_contracts.md, "Period and vintage"), and the model must not decide it.
-- Read through the view that leaves the actual output out (decision 0006: the engine reads the curtailment column only). ts is the interval's
-- start in Japan time without a zone: the warehouse's time zone is Asia/Tokyo, so the cast gives Japan time whether the column carries a zone or not.
select
    utility::text                       as utility,
    ts::timestamp                       as ts,
    pv_curtail_mw::double precision     as pv_curtail_mw
from {{ source('canonical_engine_inputs', 'v_pv_curtailment') }}
