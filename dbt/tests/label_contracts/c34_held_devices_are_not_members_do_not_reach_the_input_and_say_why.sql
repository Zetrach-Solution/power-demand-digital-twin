-- Contract C34: the devices held out of the estimation input until someone classifies them (public_data.flow_input_hold, migrate_029) are not answer-key
-- members and do not reach the input; every hold names a measured device, carries a reason, a decider and an explicit year, and its year is declared
-- (migrate_041); every held year's rule exists and says why. This test is to replace the runner's C34 and governance/hold_rows.py (governance/check_contracts.py,
-- #1230; the Validator's ruling of 2026-10-24 on migrate_029), which stay until a CI step runs this one too; pgdt_verify's dbt_label_contracts runs
-- it nightly (#1482).
-- It reads labelled data, so it runs as the read layer pgdt_read alone (the targets ci_read and verify_read, tag label_tests), never as pgdt_transform.
-- Blank means nothing but whitespace (spaces, tabs, newlines, the full-width space U+3000): a reason of spaces is no reason. A hold that matches no
-- measured row would pass every other predicate silently, so it fails here: the hold's year is compared with the partition year, as the runner did.
-- Returns one row per held device or held year that breaks a predicate.
with hold as (
    select utility, fiscal_year, equipment_id, reason, decided_by
    from public_data.flow_input_hold
)
select 'a held device is an answer-key member' as failure, h.utility, h.fiscal_year::integer as fiscal_year, h.equipment_id
from hold h
join validation.flow_truth_membership m
  on m.utility = h.utility and m.fiscal_year = h.fiscal_year and m.equipment_id = h.equipment_id
union all
select 'a held device reaches the estimation input', h.utility, h.fiscal_year::integer, h.equipment_id
from hold h
where exists (
    select 1 from {{ source('public_data', 'flow_estimation_input') }} i
    where i.utility = h.utility and i.fiscal_year = h.fiscal_year and i.equipment_id = h.equipment_id
)
union all
select 'a hold matches no measured row', h.utility, h.fiscal_year::integer, h.equipment_id
from hold h
where not exists (
    select 1 from public_data.flow_measured f
    where f.utility = h.utility and f.fiscal_year = h.fiscal_year and f.equipment_id = h.equipment_id
)
union all
select 'a hold without a reason or a decider', h.utility, h.fiscal_year::integer, h.equipment_id
from hold h
where coalesce(h.reason, '') ~ '^[\s\x3000]*$' or coalesce(h.decided_by, '') ~ '^[\s\x3000]*$'
union all
select 'a hold without an explicit year', h.utility, h.fiscal_year::integer, h.equipment_id
from hold h
where h.fiscal_year is null or h.fiscal_year not between 2000 and 2100
union all
select 'a hold in a year nobody declared', h.utility, h.fiscal_year::integer, h.equipment_id
from hold h
where not exists (
    select 1 from validation.flow_truth_year y where y.utility = h.utility and y.fiscal_year = h.fiscal_year
)
union all
select 'a held year whose rule says nothing', y.utility, y.fiscal_year::integer, null
from validation.flow_truth_year y
join validation.flow_truth_rule r on r.utility = y.utility and r.rule = y.rule and r.kind = y.kind
where y.kind = 'held' and coalesce(r.description, '') ~ '^[\s\x3000]*$'
union all
select 'a held year without a rule', y.utility, y.fiscal_year::integer, null
from validation.flow_truth_year y
where y.kind = 'held'
  and not exists (
      select 1 from validation.flow_truth_rule r where r.utility = y.utility and r.rule = y.rule and r.kind = y.kind
  )
