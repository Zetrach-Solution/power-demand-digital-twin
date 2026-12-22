-- The audit of the flow family's staged years (#1460, Write-Audit-Publish): every staged device covers at least 90 % of the hours of its declared
-- fiscal year (8,760, or 8,784 in a leap year), counting its rows of the staged load. A device short of that is a truncated file, a column the
-- parser lost part of, or a format change; the publish waits until a person has looked. The audit table holds only unpublished batches, so this
-- reads all of it. Returns one row per device short of the bound.
with staged as (
    select utility, declared_fiscal_year, equipment_id, count(distinct ts) as n_hours
    from {{ source('public_data_audit', 'flow_measured_audit') }}
    group by 1, 2, 3
)
select utility, declared_fiscal_year, equipment_id, n_hours,
       24 * (make_date(declared_fiscal_year + 1, 4, 1) - make_date(declared_fiscal_year, 4, 1)) as year_hours
from staged
where n_hours < 0.9 * 24 * (make_date(declared_fiscal_year + 1, 4, 1) - make_date(declared_fiscal_year, 4, 1))
