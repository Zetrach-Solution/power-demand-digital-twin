-- dim_substation (#1756): every located substation names the register source document its coordinate came from, or is a coordinate_not_traced
-- case of dim_substation_match_exception; never both, never neither. The id itself is tested against register_source_document by the column's
-- relationships test, so a coordinate copied from a document the seed does not list fails the build. Returns each located substation that breaks the rule.
with located as (
    select utility, register_station_id, coordinate_source_id
    from {{ ref('dim_substation') }}
    where longitude is not null and latitude is not null
),
untraced as (
    select utility, register_station_id
    from {{ ref('dim_substation_match_exception') }}
    where reason = 'coordinate_not_traced'
)
select s.utility, s.register_station_id, s.coordinate_source_id,
       case when s.coordinate_source_id is null then 'neither' else 'both' end as problem
from located as s
left join untraced as u on u.utility = s.utility and u.register_station_id = s.register_station_id
where (s.coordinate_source_id is null) = (u.register_station_id is null)
