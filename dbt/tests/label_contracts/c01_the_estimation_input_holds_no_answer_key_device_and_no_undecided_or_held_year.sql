-- Contract C1: the estimation input holds no device of the answer key and no year that is undecided or held. This test is to replace the runner's C1
-- (governance/check_contracts.py, #1230), which stays until a CI step runs this one too; pgdt_verify's dbt_label_contracts runs it nightly (#1482). The estimation input is the production model's own input definition (decision 0069): the view
-- public_data.flow_estimation_input, which leaves out every device of validation.flow_truth_membership (decision 0020, migrate_028), every device of
-- public_data.flow_input_hold (migrate_029) and every year that validation.flow_truth_year does not declare, or declares held (migrate_041). This
-- holds the view to that definition, against the ledger and not a flag. A year with no row in flow_truth_year is closed, not open.
-- It reads labelled data, so it runs as the read layer pgdt_read alone (the targets ci_read and verify_read, tag label_tests), never as pgdt_transform.
-- The view is read once, into one hash aggregate of its devices; its fiscal_year is a CASE (Kyushu's spill rows), so no filter on it prunes a partition.
-- Returns one row per answer-key device in the input, one per input year that no row declares, and one per held year that reaches the input.
with input_device as materialized (
    select utility, fiscal_year, equipment_id
    from {{ source('public_data', 'flow_estimation_input') }}
    group by 1, 2, 3
),
input_year as (
    select distinct utility, fiscal_year
    from input_device
)
select 'an answer-key device is in the estimation input' as failure, i.utility, i.fiscal_year::integer as fiscal_year, i.equipment_id
from input_device i
join validation.flow_truth_membership m
  on m.utility = i.utility and m.fiscal_year = i.fiscal_year and m.equipment_id = i.equipment_id
union all
select 'a year of the estimation input is not declared (input_undeclared)', y.utility, y.fiscal_year::integer, null
from input_year y
where not exists (
    select 1 from validation.flow_truth_year d where d.utility = y.utility and d.fiscal_year = y.fiscal_year
)
union all
select 'a held year reaches the estimation input (held_in_input)', y.utility, y.fiscal_year::integer, null
from input_year y
join validation.flow_truth_year d on d.utility = y.utility and d.fiscal_year = y.fiscal_year
where d.kind = 'held'
