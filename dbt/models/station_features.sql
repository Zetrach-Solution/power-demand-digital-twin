-- Per-station summary of the hourly estimate, one row per station and product (blind and reconciled), FY2024: mean, peak and minimum net flow,
-- seasonal peaks, the hour and month of the peak, PV, hours of net flow below zero. It is the common ground the headroom engine and the map read.
-- The one writer of these rows: canonical.station_features, the name every reader reads, is a view over dbt_prod.station_features, this model as the prod
-- target builds it (migrate_063). Lands in its target's schema only (dbt_dev, or dbt_prod in the Airflow DAG pgdt_dbt).
--
-- A materialized view that a build refreshes in place (models/schema.yml), so the view over it survives every build. A change of this SQL is therefore
-- not applied by a build: it ships with dbt run --full-refresh -s station_features+, which rebuilds this and the view dbt builds over it (dbt/README.md).
--
-- Two choices fixed by a rule, so two builds of the same rows agree:
--   * peak_ts is the earliest hour among the hours that share the maximum (net flow descending, then the hour): ties are common, the reconciled product
--     rounds to three decimals;
--   * of two engine keys that bridge to the same station, the smaller key is kept.
--
-- What it reads: the estimate (estimated_demand_fy2024 of the estimates schema, and its _v5r view), the register (the estimates schema's substation_master) and the register-key
-- bridge's master rows (canonical.v_station_key_master), and nothing of the answer key or the held data.
with products as (
    select 'v5_blind' as product, 'stage2_pvaware_fy2024_' as run_prefix
    union all
    select 'v5r_reconciled', 'v5r_reconciled_fy2024_'
),
est as (
    select p.product, e.utility, e.station_id, e.ts, e.demand_net_mw, e.demand_gross_mw, e.pv_mw, e.src
    from {{ source('estimates', 'estimated_demand_fy2024') }} e
    join products p on p.product = 'v5_blind' and e.run_id = p.run_prefix || lower(e.utility)
    union all
    select p.product, e.utility, e.station_id, e.ts, e.demand_net_mw, e.demand_gross_mw, e.pv_mw, e.src
    from {{ source('estimates', 'estimated_demand_fy2024_v5r') }} e
    join products p on p.product = 'v5r_reconciled' and e.run_id = p.run_prefix || lower(e.utility)
),
km as (
    select distinct on (utility, key) utility, key, src_name
    from {{ source('canonical_inputs', 'v_station_key_master') }}
    order by utility, key, src_name
),
agg as (
    select product, utility, station_id,
           avg(demand_net_mw) as mean_mw,
           max(demand_net_mw) as peak_mw,
           min(demand_net_mw) as min_mw,
           max(demand_net_mw) filter (where extract(month from ts) in (7, 8, 9)) as summer_peak_mw,
           max(demand_net_mw) filter (where extract(month from ts) in (12, 1, 2)) as winter_peak_mw,
           min(demand_net_mw) filter (where extract(hour from ts) between 9 and 15) as min_day_load_mw,
           max(demand_gross_mw) as gross_peak_mw,
           avg(pv_mw) as pv_mean_mw,
           max(pv_mw) as pv_peak_mw,
           (count(*) filter (where demand_net_mw < 0))::int as reverse_hours,
           greatest(-min(demand_net_mw), 0) as reverse_max_mw,
           max(src) as src,
           count(*)::int as n_hours
    from est
    group by product, utility, station_id
),
pk as (
    select distinct on (product, utility, station_id) product, utility, station_id, ts as peak_ts, extract(month from ts)::int as peak_month
    from est
    order by product, utility, station_id, demand_net_mw desc, ts
),
joined as (
    select m.utility || ':' || m.station_id as node_id,
           a.utility,
           a.station_id as station_key,
           2024 as fiscal_year,
           a.product,
           case a.product when 'v5_blind' then 'stage2_pvaware_fy2024_' else 'v5r_reconciled_fy2024_' end || lower(a.utility) as run_id,
           a.mean_mw, a.peak_mw, pk.peak_ts, a.min_mw,
           case when a.peak_mw > 0 then a.mean_mw / a.peak_mw end as load_factor,
           a.summer_peak_mw, a.winter_peak_mw, pk.peak_month, a.min_day_load_mw,
           a.gross_peak_mw, a.pv_mean_mw, a.pv_peak_mw, a.reverse_hours, a.reverse_max_mw,
           a.src,
           case a.src when 'z1' then 'high' when 'z1s' then 'med' else 'low' end as confidence,
           a.n_hours,
           row_number() over (partition by m.utility || ':' || m.station_id, a.product order by a.station_id) as rn
    from agg a
    join pk on pk.utility = a.utility and pk.station_id = a.station_id and pk.product = a.product
    join km k on k.utility = a.utility and k.key = a.station_id
    join {{ source('estimates', 'substation_master') }} m on m.utility = a.utility and m.station_id = k.src_name
)
-- Every column is cast to the type migrate_006 gave canonical.station_features, in its order, so the view over this relation has the readers' columns
-- exactly (migrate_063 asserts it): max(pv_mw) of the real column is real, for one. computed_at is now() inside the definition: the time of the
-- last build (dbt creates or refreshes the materialized view), as it was the time of the insert in the table it replaces.
select node_id::text as node_id, utility::text as utility, station_key::text as station_key, fiscal_year::integer as fiscal_year,
       product::text as product, run_id::text as run_id,
       mean_mw::double precision as mean_mw, peak_mw::double precision as peak_mw, peak_ts::timestamptz as peak_ts,
       min_mw::double precision as min_mw, load_factor::double precision as load_factor,
       summer_peak_mw::double precision as summer_peak_mw, winter_peak_mw::double precision as winter_peak_mw,
       peak_month::integer as peak_month, min_day_load_mw::double precision as min_day_load_mw,
       gross_peak_mw::double precision as gross_peak_mw, pv_mean_mw::double precision as pv_mean_mw,
       pv_peak_mw::double precision as pv_peak_mw, reverse_hours::integer as reverse_hours,
       reverse_max_mw::double precision as reverse_max_mw,
       src::text as src, confidence::text as confidence, n_hours::integer as n_hours,
       now() as computed_at
from joined
where rn = 1
