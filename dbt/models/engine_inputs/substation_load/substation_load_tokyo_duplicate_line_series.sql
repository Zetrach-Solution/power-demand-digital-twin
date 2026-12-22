-- The substation load engine's input tokyo_duplicate_line_series: the TEPCO lines whose series repeats another line's, so the engine counts
-- each repeated series once, in each fiscal year (fiscal_year; the export binds one). The rule (a duplicate line series, docs/GLOSSARY.md): a
-- line of utility TEPCO whose hourly series of the fiscal year is identical, hour for hour (the same hours, the same flow_mw, a missing value
-- equal only to a missing value), to the series of another line metered at the same station in that year (metering_station of
-- substation_load_tokyo_line_endpoints, not empty). In each group of identical series every line but the first equipment_id in byte order
-- (collate "C") is listed, so the group keeps one series. A series with no value at all is in no group. Arrays compare element by element,
-- with two missing values equal, which is the rule's equality.
with series (fiscal_year, equipment_id, metering_station, hours, flows) as (
    select f.fiscal_year, f.equipment_id, e.metering_station, array_agg(f.hour order by f.hour), array_agg(f.flow_mw order by f.hour)
    from {{ ref('substation_load_line_flows') }} f
    join {{ ref('substation_load_tokyo_line_endpoints') }} e on e.equipment_id = f.equipment_id
    where f.utility = 'TEPCO'
      and e.metering_station <> ''
    group by f.fiscal_year, f.equipment_id, e.metering_station
    having count(f.flow_mw) > 0
),
ranked (fiscal_year, equipment_id, position_in_group) as (
    select fiscal_year, equipment_id,
           row_number() over (partition by fiscal_year, metering_station, hours, flows order by equipment_id collate "C")
    from series
)
select
    equipment_id::text                                             as equipment_id,
    fiscal_year::integer                                           as fiscal_year
from ranked
where position_in_group > 1
