-- Contract C32, first part (decision 0020, migrate_028): what an evaluation-only relation is built from is evaluation-only or source. The answer key
-- was once a flag on 60 million rows whose only check was "zero leaked", so a member left unflagged could not be seen; the usage of each relation is
-- now recorded in the table catalogue, read through the view v_table_classification (migrate_084, every row of it). The closure starts at every
-- relation the catalogue marks evaluation_only and follows each view's rewrite rule (pg_rewrite) to the relations it reads (pg_depend), recursively;
-- every table, view, materialised view or partitioned table it reaches outside the system schemas must be marked evaluation_only or source. The system
-- catalogue needs no grant. This test and c32_every_validation_relation_has_a_usage.sql are C32's only form (#492).
-- Returns one row per relation of the closure that the catalogue does not mark evaluation_only or source.
with recursive evaluation_only as (
    select c.oid
    from {{ source('canonical_catalog', 'v_table_classification') }} t
    join pg_catalog.pg_namespace n on n.nspname = t.schema_name
    join pg_catalog.pg_class c on c.relnamespace = n.oid and c.relname = t.table_name
    where t.usage = 'evaluation_only'
),
reads (view_oid, ref_oid) as (
    select r.ev_class, d.refobjid
    from pg_catalog.pg_rewrite r
    join pg_catalog.pg_depend d
      on d.objid = r.oid
     and d.classid = 'pg_catalog.pg_rewrite'::regclass
     and d.refclassid = 'pg_catalog.pg_class'::regclass
    where d.refobjid <> r.ev_class
),
closure (oid) as (
    select oid from evaluation_only
    union
    select reads.ref_oid from closure join reads on reads.view_oid = closure.oid
)
select distinct n.nspname as schema_name, c.relname as relation_name
from closure
join pg_catalog.pg_class c on c.oid = closure.oid
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where c.relkind in ('r', 'v', 'm', 'p')
  and n.nspname not in ('pg_catalog', 'information_schema')
  and not exists (
      select 1
      from {{ source('canonical_catalog', 'v_table_classification') }} t
      where t.schema_name = n.nspname and t.table_name = c.relname
        and t.usage in ('evaluation_only', 'source')
  )
