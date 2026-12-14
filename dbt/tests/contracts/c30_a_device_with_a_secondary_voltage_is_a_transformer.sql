-- Contract C30: a measured device with a secondary voltage is a transformer (decision 0020, consequences; the guard for the Kansai retype). Only a
-- transformer has two sides, so a secondary voltage on a row typed anything else means the type is wrong. Kansai's transformers were typed 'line'
-- until the 2026-10-14 reload; the loader's rule is now in the data, and this keeps it there. It guards the stored data and moves no estimate. One
-- direction only: a transformer with no secondary voltage is allowed. A device is (utility, fiscal_year, equipment_id). The rows are read through the
-- view v_flow_secondary_voltage (migrate_085: the rows of public_data.flow_measured whose voltage_kv_sec is not null, without the voltage), so a row
-- with no secondary voltage never reaches this test; that filter is pinned by the migration and tests/unit/test_migrate_085.py. This test is C30's
-- only form (#492).
-- The same grouping judges inline VALUES rows first, as strangler_tolerance_selftest.sql does, so a predicate that stops biting fails the test: a line
-- and a NULL type are each one violation (`<> 'transformer'` is NULL on a NULL type, so a naive test misses it), a transformer none, and three rows
-- that differ by year or utility three.
-- Returns one row per failed self-test case, one per device with a secondary voltage whose type is not 'transformer', and one when fewer than 100
-- devices carry a secondary voltage (the test would be looking at almost nothing).
with self_test_rows (test_case, utility, fiscal_year, equipment_id, equipment_type) as (
    values ('line', 'X', 2024, 'a', 'line'),
           ('null type', 'X', 2024, 'a', null::text),
           ('transformer', 'X', 2024, 'a', 'transformer'),
           ('per device', 'X', 2024, 'a', 'line'),
           ('per device', 'X', 2025, 'a', 'line'),
           ('per device', 'Y', 2024, 'a', 'line')
),
expected (test_case, violations) as (
    values ('line', 1), ('null type', 1), ('transformer', 0), ('per device', 3)
),
judged_rows as (
    select test_case, utility, fiscal_year, equipment_id, equipment_type
    from self_test_rows
    union all
    select null, utility, fiscal_year, equipment_id, equipment_type
    from {{ source('canonical_flow', 'v_flow_secondary_voltage') }}
),
devices as (
    select test_case, utility, fiscal_year, equipment_id,
           bool_or(equipment_type is distinct from 'transformer') as not_a_transformer
    from judged_rows
    group by test_case, utility, fiscal_year, equipment_id
),
self_test as (
    select e.test_case, e.violations as expected, count(*) filter (where d.not_a_transformer) as found
    from expected e
    left join devices d on d.test_case = e.test_case
    group by e.test_case, e.violations
)
select 'the self-test does not bite' as failure, test_case, null as utility, null::integer as fiscal_year, null as equipment_id, found as n
from self_test
where found <> expected
union all
select 'a device with a secondary voltage is not a transformer', null, utility, fiscal_year::integer, equipment_id, 1
from devices
where test_case is null and not_a_transformer
union all
select 'fewer than 100 devices carry a secondary voltage', null, null, null, null, count(*)
from devices
where test_case is null
having count(*) < 100
