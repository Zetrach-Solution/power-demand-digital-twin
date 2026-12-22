-- The audit of the flow family's staged years (#1460, Write-Audit-Publish): at least half of the devices of each staged (utility, declared year)
-- appear in that utility's latest published year, the newest year of the estimation input (input_coverage). Fewer is a renumbering of the
-- devices or a drift of the file format that moved the column positions the identifiers are made of; the publish waits until a person has looked.
-- A utility with no published year is not judged. The audit table holds only unpublished batches, so this reads all of it.
-- Returns one row per staged (utility, year) below the bound.
with staged as (
    select utility, declared_fiscal_year, equipment_id
    from {{ source('public_data_audit', 'flow_measured_audit') }}
    where fiscal_year = declared_fiscal_year
    group by 1, 2, 3
),
latest as (
    select utility, max(fiscal_year) as fiscal_year
    from {{ ref('input_coverage') }}
    where utility in (select utility from staged)
    group by 1
),
published as (
    select distinct i.utility, i.equipment_id
    from {{ source('public_data', 'flow_estimation_input') }} i
    join latest l on l.utility = i.utility and l.fiscal_year = i.fiscal_year
)
select s.utility, s.declared_fiscal_year, l.fiscal_year as published_year,
       count(*) as n_staged, count(p.equipment_id) as n_in_published_year
from staged s
join latest l on l.utility = s.utility
left join published p on p.utility = s.utility and p.equipment_id = s.equipment_id
group by 1, 2, 3
having count(p.equipment_id) < 0.5 * count(*)
