-- FIT PV capacity in operation by fiscal year, municipality and size band, AC, in kW, from ANRE's Table B as pgdt_load_fit_area loads it (#1548,
-- epic #1397). The rule is dt/foundation/build_fit_regional.py's, for every fiscal year alike (decision 0058):
--   Table B, capacity in kW, installed new plus installed transferred; the total row left out. lt10kw is the first band, ge10kw_lt50kw the second,
--   the three bands from 50 kW to 2 MW summed the third, ge2000kw the fourth. lt10kw_with_onsite_generation and ge10kw are never summed: each is
--   part of, or the sum of, other bands.
--   Fiscal year N is the snapshot of N-09-30. A year without that snapshot has no row; nothing is interpolated.
--   The utility area is the exception of the seed utility_area_of_place whose municipality is the label without its prefecture, after NFKC and
--   without spaces, or failing that the label also without a leading district (gun), as muni2u matches; else the prefecture's default row.
-- A label is not a stable place across quarters: the grain is the label of that year's snapshot. Names in the SQL are Unicode escapes (the language
-- rule): U&'\90E1' is the district suffix.
with table_b as (
    select snapshot_end, area_label_ja, prefecture_ja, size_band, value
    from {{ source('public_data', 'fit_area_pv') }}
    where table_code = 'B'
      and not is_total
      and quantity = 'capacity_kw'
      and measure in ('installed_new', 'installed_transferred')
      and size_band in ('lt10kw', 'ge10kw_lt50kw', 'ge50kw_lt500kw', 'ge500kw_lt1000kw', 'ge1000kw_lt2000kw', 'ge2000kw')
      and extract(month from snapshot_end) = 9
      and extract(day from snapshot_end) = 30
),
by_place as (
    select
        extract(year from snapshot_end)::integer                                                                     as fiscal_year,
        area_label_ja,
        prefecture_ja,
        coalesce(sum(value) filter (where size_band = 'lt10kw'), 0)                                                  as lt10_kw,
        coalesce(sum(value) filter (where size_band = 'ge10kw_lt50kw'), 0)                                           as from_10_to_50_kw,
        coalesce(sum(value) filter (where size_band in ('ge50kw_lt500kw', 'ge500kw_lt1000kw', 'ge1000kw_lt2000kw')), 0) as from_50_to_2000_kw,
        coalesce(sum(value) filter (where size_band = 'ge2000kw'), 0)                                                as from_2000_kw
    from table_b
    group by 1, 2, 3
),
named as (
    select
        p.*,
        replace(normalize(p.prefecture_ja, NFKC), ' ', '')                                                           as pref,
        replace(normalize(p.area_label_ja, NFKC), ' ', '')                                                           as label
    from by_place as p
),
places as (
    select
        n.*,
        case when left(n.label, char_length(n.pref)) = n.pref then substr(n.label, char_length(n.pref) + 1) end        as rest
    from named as n
),
mapped as (
    select
        p.*,
        coalesce(exact.utility, no_district.utility, prefecture.utility)                                             as utility
    from places as p
    left join {{ ref('utility_area_of_place') }} as exact
           on exact.prefecture_ja = p.pref and exact.municipality_ja = p.rest
    left join {{ ref('utility_area_of_place') }} as no_district
           on no_district.prefecture_ja = p.pref and no_district.municipality_ja = regexp_replace(p.rest, U&'^.{1,6}?\90E1', '')
    left join {{ ref('utility_area_of_place') }} as prefecture
           on prefecture.prefecture_ja = p.pref and prefecture.municipality_ja is null
)
select
    fiscal_year::integer                 as fiscal_year,
    area_label_ja::text                  as area_label_ja,
    prefecture_ja::text                  as prefecture_ja,
    utility::text                        as utility,
    lt10_kw::double precision            as lt10_kw,
    from_10_to_50_kw::double precision   as from_10_to_50_kw,
    from_50_to_2000_kw::double precision as from_50_to_2000_kw,
    from_2000_kw::double precision       as from_2000_kw
from mapped
