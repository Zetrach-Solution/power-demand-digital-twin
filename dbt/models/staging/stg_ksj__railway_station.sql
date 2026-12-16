-- One row per KSJ N02 station group: the line-stations of one station (a transfer station's lines share a group code) made one, with the
-- 500 m JIS mesh cell its centre falls in (grid.mesh_code_sql, which puts a point on a cell edge in the cell to its north and east, #1213).
-- The centre is the centroid of the group's platform lines together; the name is the representative line-station's, the one whose own code is
-- the group code, or else the line-station with the lowest code. A view: it stores nothing, and reads the source as dlt last loaded it.
{{ config(materialized='view') }}

with stations as (
    select station_group_code, station_code, station_name, geometry
    from {{ source('ksj_railway', 'ksj_railway_station') }}
),

groups as (
    select
        station_group_code,
        count(*) as n_line_stations,
        st_centroid(st_collect(geometry)) as centre
    from stations
    group by station_group_code
),

named as (
    select distinct on (station_group_code)
        station_group_code,
        station_name
    from stations
    order by station_group_code, (station_code = station_group_code) desc, station_code
)

select
    g.station_group_code,
    n.station_name,
    g.n_line_stations,
    st_y(g.centre) as lat,
    st_x(g.centre) as lon,
    grid.mesh_code_sql(st_y(g.centre), st_x(g.centre)) as mesh_code,
    g.centre as geometry
from groups as g
inner join named as n on n.station_group_code = g.station_group_code
