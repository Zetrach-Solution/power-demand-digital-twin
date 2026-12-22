-- pgdt_pub's pub.finding for one publication run (#1605, epic #1395): the member set's three findings of stg_pub__finding. Built by the pub target alone
-- (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var pub_target.run_id_var), after the run's series
-- are loaded (tag pub_after_series, RUNBOOK's pub build). Incremental merge on (run_id, key), never fully refreshed: the table belongs to its migration
-- (migrate_pub_002), and pub_build_w may select it, insert into it and set body, never delete. The merge clauses are in pub_build.yml: a matched key
-- takes the stage's body, a new one is inserted; another run's rows are not read. The body goes over as JSON into jsonb. The model never creates the
-- table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'key'], alias='finding', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_finding merges into pub.finding and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    f.key,
    cast(f.body as json) as body
from {{ ref('stg_pub__finding') }} as f
where f.audience = 'member'
