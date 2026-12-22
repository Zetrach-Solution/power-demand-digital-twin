-- Contract C37: the factorised PV store holds (migrate_033, IWA-154 step b1, decision 0013). Both share bases sum to 1 in every area, every weight row
-- and every first-hour row of the view carry the uniform-shape caveat, the view reproduces the owner's area series at the first, the last and the peak
-- hour of each area, and the all-hours gap migrate_033 stored is there and at most 1e-6 MW. The store's relations carry the owner's fitted values and dbt
-- holds no grant on them, so the checks are read through the view v_pv_weight_check (migrate_202612221500: one row per check, the runner's SQL moved as
-- it was, none of the fitted values). This test is C37's only form (#492).
-- Inline rows go through the same predicates first, as c30_*.sql does, so a predicate that stops biting fails the test: each case is the good set with
-- one check dropped or replaced, and each planted fault is exactly one violation; the good set (with an area that has no station on one basis) is none.
-- Returns one row per failed self-test case and one per failing predicate, named.
with good_rows (item, utility, observed, n) as (
    values ('share_sum_pv1', 'X', 1.0::double precision, 3::bigint),
           ('share_sum_grid', 'X', 1.0, 3),
           ('share_sum_grid', 'Y', null, 0),
           ('weight_rows_without_caveat', null, 0, null),
           ('view_first_hour_rows_without_caveat', null, 0, null),
           ('sampled_gap_mw', null, 1e-7, 30),
           ('stored_gap_mw', 'ALL', 1e-7, null)
),
expected (test_case, violations) as (
    values ('good', 0), ('share sum off', 1), ('per area', 2), ('no share sum', 1),
           ('weight rows without the caveat', 1), ('view rows without the caveat', 1),
           ('sampled gap too large', 1), ('sampled gap null', 1), ('nothing sampled', 1), ('sampled gap missing', 1),
           ('stored gap too large', 1), ('stored gap null', 1), ('stored gap missing', 1)
),
dropped (test_case, item) as (
    values ('share sum off', 'share_sum_pv1'), ('per area', 'share_sum_grid'),
           ('no share sum', 'share_sum_pv1'), ('no share sum', 'share_sum_grid'),
           ('weight rows without the caveat', 'weight_rows_without_caveat'),
           ('view rows without the caveat', 'view_first_hour_rows_without_caveat'),
           ('sampled gap too large', 'sampled_gap_mw'), ('sampled gap null', 'sampled_gap_mw'),
           ('nothing sampled', 'sampled_gap_mw'), ('sampled gap missing', 'sampled_gap_mw'),
           ('stored gap too large', 'stored_gap_mw'), ('stored gap null', 'stored_gap_mw'), ('stored gap missing', 'stored_gap_mw')
),
planted (test_case, item, utility, observed, n) as (
    values ('share sum off', 'share_sum_pv1', 'X', 0.999999::double precision, 3::bigint),
           ('per area', 'share_sum_grid', 'X', 0.5, 3),
           ('per area', 'share_sum_grid', 'Y', 1.5, 2),
           ('weight rows without the caveat', 'weight_rows_without_caveat', null, 1, null),
           ('view rows without the caveat', 'view_first_hour_rows_without_caveat', null, 2, null),
           ('sampled gap too large', 'sampled_gap_mw', null, 2e-6, 30),
           ('sampled gap null', 'sampled_gap_mw', null, null, 30),
           ('nothing sampled', 'sampled_gap_mw', null, 0, 0),
           ('stored gap too large', 'stored_gap_mw', 'ALL', 2e-6, null),
           ('stored gap null', 'stored_gap_mw', 'ALL', null, null)
),
judged_rows as (
    select e.test_case, g.item, g.utility, g.observed, g.n
    from expected e
    cross join good_rows g
    where not exists (select 1 from dropped d where d.test_case = e.test_case and d.item = g.item)
    union all
    select test_case, item, utility, observed, n
    from planted
    union all
    select null, item, utility, observed, n
    from {{ source('canonical_pv_check', 'v_pv_weight_check') }}
),
judged_cases (test_case) as (
    select test_case from expected
    union all
    select null::text
),
violations as (
    select test_case, item, utility, observed, n, 'an area''s shares do not sum to 1' as failure
    from judged_rows
    where item in ('share_sum_pv1', 'share_sum_grid') and observed is not null and observed <> 1
    union all
    select test_case, item, utility, observed, n, 'rows without the uniform-shape caveat'
    from judged_rows
    where item in ('weight_rows_without_caveat', 'view_first_hour_rows_without_caveat') and (observed is null or observed > 0)
    union all
    select test_case, item, utility, observed, n, 'the view does not reproduce the owner''s series at the sampled area-hours'
    from judged_rows
    where item = 'sampled_gap_mw' and (observed is null or observed > 1e-6 or coalesce(n, 0) = 0)
    union all
    select test_case, item, utility, observed, n, 'the stored all-hours gap is null or above 1e-6 MW'
    from judged_rows
    where item = 'stored_gap_mw' and (observed is null or observed > 1e-6)
    union all
    select c.test_case, m.prefix, null, null, null, 'a check has no row'
    from judged_cases c
    cross join (values ('share_sum_'), ('sampled_gap_mw'), ('stored_gap_mw')) m(prefix)
    where not exists (select 1 from judged_rows j where j.test_case is not distinct from c.test_case and starts_with(j.item, m.prefix))
),
self_test as (
    select e.test_case, e.violations as expected, count(v.test_case) as found
    from expected e
    left join violations v on v.test_case = e.test_case
    group by e.test_case, e.violations
)
select 'the self-test does not bite' as failure, test_case, null::text as item, null::text as utility, null::double precision as observed, found as n
from self_test
where found <> expected
union all
select failure, null, item, utility, observed, n
from violations
where test_case is null
