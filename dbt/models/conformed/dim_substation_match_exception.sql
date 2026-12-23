-- The cases dim_substation's match rule cannot settle (decision 0082 point 7, #1263): the reviewed exception list, never resolved by a name join.
-- The rule: a register distribution substation (node_type 'haihen') takes the canonical roster's columns when exactly one roster row of the same
-- utility names it as its legacy_sid. Four reasons, one row per case:
--   no_roster_row         a register station no roster row names: one row, no roster code;
--   several_roster_rows   a register station that more than one roster row names: one row per such roster row;
--   roster_row_unmatched  a roster row whose legacy_sid is empty or names no register distribution substation of its utility: one row, no register id;
--   coordinate_not_traced a register station with a point (lon and lat) but no coordinate source (#1756): no single roster row, a single roster
--                         row whose point differs from the register's by more than 1e-6 degrees on an axis, or one with an empty src_coord. One
--                         row, with the single roster row's code where there is one.
-- A rule, never a list: no station id is written here (decision 0057).
with register as (
    select utility, station_id, lon, lat
    from {{ source('estimates', 'substation_master') }}
    where node_type = 'haihen'
),
roster as (
    select utility, official_code, legacy_sid, lon, lat, src_coord,
           count(*) over (partition by utility, legacy_sid) as rows_per_station
    from {{ source('canonical_engine_inputs', 'haihen_roster') }}
),
cases as (
    select g.utility, g.station_id as register_station_id, null::text as roster_official_code, null::text as roster_legacy_sid,
           'no_roster_row'::text as reason
    from register as g
    where not exists (select 1 from roster as r where r.utility = g.utility and r.legacy_sid = g.station_id)
    union all
    select g.utility, g.station_id, r.official_code, r.legacy_sid, 'several_roster_rows'
    from register as g
    join roster as r on r.utility = g.utility and r.legacy_sid = g.station_id
    where r.rows_per_station > 1
    union all
    select r.utility, null::text, r.official_code, r.legacy_sid, 'roster_row_unmatched'
    from roster as r
    where not exists (select 1 from register as g where g.utility = r.utility and g.station_id = r.legacy_sid)
    union all
    select g.utility, g.station_id, m.official_code, m.legacy_sid, 'coordinate_not_traced'
    from register as g
    left join roster as m on m.utility = g.utility and m.legacy_sid = g.station_id and m.rows_per_station = 1
    where g.lon is not null and g.lat is not null
      and not coalesce(abs(m.lon - g.lon) <= 1e-6 and abs(m.lat - g.lat) <= 1e-6 and nullif(m.src_coord, '') is not null, false)
)
select
    {{ dbt_utils.generate_surrogate_key(['reason', 'utility', 'register_station_id', 'roster_official_code']) }}::text as exception_id,
    utility::text                  as utility,
    register_station_id::text      as register_station_id,
    roster_official_code::text     as roster_official_code,
    roster_legacy_sid::text        as roster_legacy_sid,
    reason::text                   as reason
from cases
