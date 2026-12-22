-- singular: the projection rebuilt over four relations and compared at a 0.01 MW rounding, a value matching either of two keys; no generic test expresses it.
-- canonical.demand is the decision layer's projection of the estimate (pipelines/sync_canonical.py, RUNBOOK.md step 2): for each of the ten champion runs, the
-- representative week of estimated_demand_fy2024 in the estimates schema, each engine key bridged to its register station. This test is that equality, row by row (Zetrach-Solution/power-grid-dt-history#1945).
-- It returns one row per problem:
--   missing run  a champion run with no row in canonical.demand: an area the projection left out;
--   extra        a row of canonical.demand with no row of the estimate behind it: another run, a station the bridge does not give, an hour outside the week;
--   missing      an hour of the estimate's week with no row in canonical.demand: the projection was not run after the last persist, or stopped part way;
--   differs      a row in both whose value differs at 0.01 MW, the rounding of the drift metric this replaces (dt/validate/drift_metric.py, retired with the
--                static explorer). Two engine keys can bridge to one station and the projection keeps one of them, so a row differs only if it equals neither.
-- The champion runs are named by the rule the station_features model uses: stage2_pvaware_fy2024_ and the area in lower case, the areas of conf/run/fy2024.yaml.
-- The week of each run is read from canonical.demand itself, its first and last hour, and not typed here: the calendar lives in sync_canonical.py alone.
-- Engine key to register station: the master rows of the bridge, the smallest register identifier for a key, as sync_canonical.py does.
-- It reads canonical.demand through the view without the tier (migrate_065).
with champion as (
    select utility, 'stage2_pvaware_fy2024_' || lower(utility) as run_id
    from (values ('TEPCO'), ('KANSAI'), ('CHUBU'), ('TOHOKU'), ('KYUSHU'), ('CHUGOKU'), ('HOKKAIDO'), ('HOKURIKU'), ('SHIKOKU'), ('OKINAWA')) as u(utility)
),
cd as (
    select node_id, run_id, ts, demand_mw
    from {{ source('canonical_checks', 'v_demand_values') }}
),
win as (
    select run_id, min(ts) as t0, max(ts) as t1
    from cd
    group by run_id
),
km as (
    select distinct on (utility, key) utility, key, src_name
    from {{ source('canonical_inputs', 'v_station_key_master') }}
    order by utility, key, src_name
),
est as (
    select m.utility || ':' || m.station_id as node_id, e.run_id, e.ts, e.demand_net_mw as demand_mw
    from {{ source('estimates', 'estimated_demand_fy2024') }} e
    join champion c on c.utility = e.utility and c.run_id = e.run_id
    join win w on w.run_id = e.run_id and e.ts between w.t0 and w.t1
    join km k on k.utility = e.utility and k.key = e.station_id
    join {{ source('estimates', 'substation_master') }} m on m.utility = e.utility and m.station_id = k.src_name
    where e.ts between (select min(t0) from win) and (select max(t1) from win)
)
select 'missing run' as problem, c.utility as node_id, c.run_id, null::timestamptz as ts, null::double precision as canonical_mw, null::double precision as estimate_mw
from champion c
where not exists (select 1 from win w where w.run_id = c.run_id)
union all
select 'extra', cd.node_id, cd.run_id, cd.ts, cd.demand_mw, null
from cd
left join est s using (node_id, run_id, ts)
where s.node_id is null
union all
select 'missing', s.node_id, s.run_id, s.ts, null, s.demand_mw
from est s
left join cd using (node_id, run_id, ts)
where cd.node_id is null
union all
select 'differs', cd.node_id, cd.run_id, cd.ts, cd.demand_mw, min(s.demand_mw)
from cd
join est s using (node_id, run_id, ts)
group by cd.node_id, cd.run_id, cd.ts, cd.demand_mw
having not bool_or(round(cd.demand_mw::numeric, 2) is not distinct from round(s.demand_mw::numeric, 2))
