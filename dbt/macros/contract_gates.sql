{#- PENDING for the data tests that take over a contract (tests/contracts/, E29). Such a test passes as PENDING while the migration that builds
    what it reads is not applied, and bites from then on; otherwise it fails on every database the migration has not reached yet (a fresh copy, a rehearsal).

    The record of applied migrations is Flyway's schema history; a dbt test cannot read it, because dbt_runner (the dev and prod targets) has no grant on
    metadata, and a read outside source() is a read the source check and the lineage do not see. So the gate asks the catalogue instead, through dbt's own
    adapter.get_relation, which needs no grant on the table: are the relations the migration created there?
      * every one is there: the test runs (the body of the call block);
      * none is there: the migration is not applied, so the test returns no row and passes, and the log says PENDING;
      * some are there and others are not: a broken half state, not a pending one. The test returns one row per missing relation, so it fails and
        names each, as the contract fails when its migration is recorded and a relation it reads is gone.
    When dbt parses (execute is false) the body is rendered as it is, so every source() it names is in the test's depends_on, and the source check
    and `--select source:...` see it.

    A contract can also wait for a load, not only for a migration (C36: migrate_032 makes the tables empty, and the loader fills them in a window). The optional third
    argument is a readiness query, a SQL string run with run_query at execute time once every relation is there: when it returns no row the test returns no row too, and the
    log says PENDING. A readiness query reads sources only, so a parse still names them. Without the argument the gate is the catalogue's alone.

    Use:  {% call pgdt_pending_until('031', pgdt_migrate_031_relations()) %} select ... {% endcall %}
          {% call pgdt_pending_until('032', pgdt_migrate_032_relations(), pgdt_migrate_032_ready()) %} select ... {% endcall %} -#}
{% macro pgdt_pending_until(migration, relations, ready=none) -%}
  {%- if not execute -%}
    {{ caller() }}
  {%- else -%}
    {%- set missing = [] -%}
    {%- for r in relations -%}
      {%- if adapter.get_relation(database=r.database, schema=r.schema, identifier=r.identifier) is none -%}
        {%- do missing.append(r.schema ~ '.' ~ r.identifier) -%}
      {%- endif -%}
    {%- endfor -%}
    {%- if missing | length == relations | length -%}
      {{ log("PENDING: migrate_" ~ migration ~ " is not applied (none of " ~ (missing | join(', ')) ~ " exists); " ~ model.name ~ " bites from the window", info=True) }}
select 'migrate_{{ migration }} is not applied: PENDING' as pending where false
    {%- elif missing -%}
      {%- for m in missing %}
select 'migrate_{{ migration }} built this relation and it is gone: {{ m }}' as missing_relation{{ " union all" if not loop.last }}
      {%- endfor -%}
    {%- elif ready is not none and (run_query(ready).rows | length) == 0 -%}
      {{ log("PENDING: migrate_" ~ migration ~ " is applied but what it built is not loaded yet (the readiness query returned no row); " ~ model.name ~ " bites from the load", info=True) }}
select 'migrate_{{ migration }} is applied but not loaded: PENDING' as pending where false
    {%- else -%}
    {{ caller() }}
    {%- endif -%}
  {%- endif -%}
{%- endmacro %}

{#- The four relations migrate_031 created on the 500 m grid (IWA-154, decision 0019 phase 1), views over the prod target's models since migrate_067.
    Contract C35's tests (tests/contracts/c35_*.sql) read them, and canonical.substation_pv, which is older than migrate_031 and is not part of the gate. -#}
{% macro pgdt_migrate_031_relations() -%}
  {{ return([source('grid', 'pv_capacity_cell'), source('grid', 'substation_pv_area_weighted'),
             source('grid', 'pv_rollup_report'), source('grid', 'pv_rollup_movement')]) }}
{%- endmacro %}

{#- The five relations migrate_032 created on the 500 m grid (IWA-154, grid step 2): four feature tables and the loader's report. Contract C36's tests
    (tests/contracts/c36_*.sql) read them. They are empty until the loader runs, so the gate has a readiness query besides (pgdt_migrate_032_ready). -#}
{% macro pgdt_migrate_032_relations() -%}
  {{ return([source('grid_features', 'feature_dwelling_500m'), source('grid_features', 'feature_landuse_500m'),
             source('grid_features', 'feature_census_500m'), source('grid_features', 'feature_climate_500m'),
             source('grid_features', 'feature_report')]) }}
{%- endmacro %}

{#- C36's readiness: the loader has run, which its report says by exactly one row 'loaded'. A row is returned when it has; none when it has not. -#}
{% macro pgdt_migrate_032_ready() -%}
  {{ return("select 1 from " ~ source('grid_features', 'feature_report') ~ " where item = 'loaded' having count(*) = 1") }}
{%- endmacro %}
