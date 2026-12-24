-- Retirement check for validation.lt_truth_ts (#1249), the legacy hourly series of TEPCO's distribution-substation truth (channel LT_measured, moved out of
-- the old public_data.utility_flow in 2026-06; no code on main reads it). The project lead confirmed on 2026-12-18 that its content is held, more
-- completely, in the measured net-flow table public_data.flow_measured, which also holds TEPCO's FY2023 flows rescued by migrate_005. The table is dropped
-- only by a later migration the project lead approves once this test passes on the warehouse of record; it is not a contract and replaces none.
-- It reads validation, so it runs as the read layer pgdt_read alone (the targets ci_read and verify_read, tag label_tests, which this folder inherits), never as pgdt_transform.
-- The legacy columns read are the old utility_flow's: equipment_id (the station's device), ts (the hour) and flow_mw (MW). A (device, hour) is covered when
-- flow_measured has a TEPCO row with the same equipment_id and ts and a flow equal within 0.001 MW: both columns are MW, so a value carried from the same
-- published source differs at most by rounding. A null flow is covered only by a null flow.
-- Returns one row per device and kind of exception, with the hours it spans, and one row when the legacy series shows no row (the test would be looking
-- at nothing: an empty read is no proof of coverage).
with legacy as materialized (
    select equipment_id, ts, flow_mw
    from validation.lt_truth_ts
),
successor as (
    select equipment_id, ts, flow_mw
    from public_data.flow_measured
    where utility = 'TEPCO'
),
compared as (
    select l.equipment_id, l.ts, l.flow_mw as legacy_mw, s.flow_mw as successor_mw, s.equipment_id is not null as present
    from legacy l
    left join successor s on s.equipment_id = l.equipment_id and s.ts = l.ts
)
select case when not present then 'an hour of the legacy series is missing from public_data.flow_measured'
            else 'an hour whose flow differs by more than 0.001 MW' end as failure,
       equipment_id,
       count(*) as hours,
       min(ts) as first_ts,
       max(ts) as last_ts
from compared
where not present
   or (legacy_mw is null) <> (successor_mw is null)
   or abs(legacy_mw - successor_mw) > 0.001
group by 1, 2
union all
select 'the legacy series shows no row', null, 0, null, null
from legacy
having count(*) = 0
