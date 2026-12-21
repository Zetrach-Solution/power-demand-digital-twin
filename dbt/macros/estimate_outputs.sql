{#- The PV shape test of one estimate run's output (#1389), one instance per area, so a failure names its area in the test's name and in its row.

    The 2026-12-16 defect as a test: every station of an area was given the area's PV shape, scaled. In an area with at least `min_stations` stations
    carrying PV, each station's hourly PV is normalised by its own annual total (expressed per mean hour, so the rounding to 4 decimals is of a
    quantity of order one), and the test returns the area when
      * the count of distinct normalised profiles is 1, or
      * the median pairwise Pearson correlation of the stations' PV profiles is 1 to 6 decimals.
    The correlation is taken over the first `sample` stations with PV by key (a fixed set, so a rerun judges the same pairs): the pairs of a large
    area grow with the square of its stations, and a sample of them is enough to see a shape that every station shares. DuckDB SQL (the estimate
    target). tests/unit/test_estimate_outputs.py runs it on fixtures of identical and of distinct shapes. -#}
{% test pv_shape_is_station_specific(model, area, min_stations=10, sample=50) %}

with pv as (
    select substation, hour, pv_mw
    from {{ model }}
    where utility = '{{ area }}'
),

station as (
    select substation, sum(pv_mw) as annual_mwh, count(*) as hours
    from pv
    group by substation
    having sum(pv_mw) > 0
),

shape as (
    select p.substation, p.hour, round(p.pv_mw * s.hours / s.annual_mwh, 4) as share
    from pv as p
    inner join station as s on s.substation = p.substation
),

fingerprint as (
    select substation, md5(string_agg(cast(share as varchar), ',' order by hour)) as profile
    from shape
    group by substation
),

sampled as (
    select substation
    from station
    order by substation
    limit {{ sample }}
),

pairs as (
    select a.substation as station_a, b.substation as station_b, corr(a.pv_mw, b.pv_mw) as r
    from pv as a
    inner join pv as b on b.hour = a.hour and b.substation > a.substation
    where a.substation in (select substation from sampled)
      and b.substation in (select substation from sampled)
    group by a.substation, b.substation
),

judged as (
    select
        '{{ area }}' as utility,
        (select count(*) from station) as stations_with_pv,
        (select count(distinct profile) from fingerprint) as distinct_profiles,
        (select median(r) from pairs) as median_pairwise_correlation
)

select *
from judged
where stations_with_pv >= {{ min_stations }}
  and (distinct_profiles = 1 or round(median_pairwise_correlation, 6) = 1)

{% endtest %}
