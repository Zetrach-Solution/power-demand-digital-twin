-- Contract C33: the ledger of answer-key devices (validation.flow_truth_membership, decision 0020, migrate_028) agrees with the flag on the measured rows
-- in both directions, with TEPCO FY2023's derivation rule in both directions, and with the rules and the years it is declared under (migrate_041). This
-- test is to replace the runner's C33 (governance/check_contracts.py, #1230), which stays until a CI step and a nightly path run this one. That no member reaches the estimation input, the runner's last part of C33, is
-- the first predicate of C1's test (c01_*.sql): the input's devices are measured devices, so the two counted the same rows.
-- It reads labelled data, so it runs as the read layer pgdt_read alone (the target ci_read, tag label_tests), never as pgdt_transform.
-- The measured devices are read once, through canonical.v_flow_measured_device (migrate_202612162300: one row per utility, year as the views give it,
-- device and scope, with the flag of any of its rows), which pgdt_read alone may read.
-- A device is (utility, fiscal_year, equipment_id). The years: a loaded year is one the measured rows hold; each must be declared, a year with members
-- must be declared, a year declared empty has no member, a year declared derived or explicit_list that is loaded has members, every kind is one of the
-- four, and each declaration's kind is its rule's (the names are governance/flow_year.py's, which the runner's C33 uses).
-- Returns one row per disagreement, and one when the view shows no measured device (the test would be looking at nothing).
with measured as materialized (
    select utility, fiscal_year, equipment_id, scope, is_lt_truth
    from canonical.v_flow_measured_device
),
flagged as (
    select utility, fiscal_year, equipment_id
    from measured
    group by 1, 2, 3
    having bool_or(is_lt_truth)
),
loaded as (
    select distinct utility, fiscal_year
    from measured
),
tepco_2023_rule as (
    select distinct equipment_id
    from measured
    where utility = 'TEPCO' and fiscal_year = 2023 and scope in ('KT', 'LL6')
),
member as (
    select utility, fiscal_year, equipment_id, rule, rule_version
    from validation.flow_truth_membership
),
member_year as (
    select utility, fiscal_year, count(*) as n
    from member
    group by 1, 2
),
declared as (
    select utility, fiscal_year, rule, kind
    from validation.flow_truth_year
)
select 'flagged but not a member' as failure, f.utility, f.fiscal_year::integer as fiscal_year, f.equipment_id
from flagged f
where not exists (
    select 1 from member m where m.utility = f.utility and m.fiscal_year = f.fiscal_year and m.equipment_id = f.equipment_id
)
union all
select 'a member that is not flagged', m.utility, m.fiscal_year::integer, m.equipment_id
from member m
where not exists (
    select 1 from flagged f where f.utility = m.utility and f.fiscal_year = m.fiscal_year and f.equipment_id = m.equipment_id
)
union all
select 'TEPCO FY2023: a KT or LL6 device that is not a member', 'TEPCO', 2023, d.equipment_id
from tepco_2023_rule d
where not exists (
    select 1 from member m where m.utility = 'TEPCO' and m.fiscal_year = 2023 and m.equipment_id = d.equipment_id
)
union all
select 'TEPCO FY2023: a member that is not a KT or LL6 device', 'TEPCO', 2023, m.equipment_id
from member m
where m.utility = 'TEPCO' and m.fiscal_year = 2023
  and not exists (select 1 from tepco_2023_rule d where d.equipment_id = m.equipment_id)
union all
select 'a member without its rule', m.utility, m.fiscal_year::integer, m.equipment_id
from member m
where not exists (
    select 1 from validation.flow_truth_rule r
    where r.utility = m.utility and r.rule = m.rule and r.rule_version = m.rule_version
)
union all
select 'a loaded year is not declared (loaded_undeclared)', l.utility, l.fiscal_year::integer, null
from loaded l
where not exists (select 1 from declared d where d.utility = l.utility and d.fiscal_year = l.fiscal_year)
union all
select 'a year with members is not declared (members_undeclared)', y.utility, y.fiscal_year::integer, null
from member_year y
where not exists (select 1 from declared d where d.utility = y.utility and d.fiscal_year = y.fiscal_year)
union all
select 'a year declared empty has members (empty_with_members)', d.utility, d.fiscal_year::integer, null
from declared d
join member_year y on y.utility = d.utility and y.fiscal_year = d.fiscal_year
where d.kind = 'empty'
union all
select 'a loaded year declared derived or explicit_list has no member (nonempty_without_members)', d.utility, d.fiscal_year::integer, null
from declared d
join loaded l on l.utility = d.utility and l.fiscal_year = d.fiscal_year
where d.kind in ('derived', 'explicit_list')
  and not exists (select 1 from member_year y where y.utility = d.utility and y.fiscal_year = d.fiscal_year)
union all
select 'a year is declared with an unknown kind (unknown_kind)', d.utility, d.fiscal_year::integer, null
from declared d
where d.kind is null or d.kind not in ('derived', 'explicit_list', 'empty', 'held')
union all
select 'a declared kind is not its rule''s (kind_disagrees_with_rule)', d.utility, d.fiscal_year::integer, null
from declared d
where not exists (
    select 1 from validation.flow_truth_rule r
    where r.utility = d.utility and r.rule = d.rule and r.kind = d.kind
)
union all
select 'the view shows no measured device', null, null, null
from measured
having count(*) = 0
