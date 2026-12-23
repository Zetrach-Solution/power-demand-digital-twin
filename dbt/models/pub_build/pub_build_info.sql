-- pgdt_pub's metadata.build_info for one publication run (epic #1395): the one row of stg_pub__build_info, the champion's commit and version, the two
-- file digests and the export's fiscal year (#1924), with built_at the time of the build. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run
-- whose id is in the environment (var pub_target.run_id_var), as its own step before the run's build (tag pub_record, RUNBOOK's pub build): the guard
-- refuses a selection that holds this model and any other model that writes pgdt_pub. Incremental merge on run_id, never fully refreshed: the table
-- belongs to its migration (migrate_pub_001), and pub_build_w may select it and insert into it, never update or delete. The merge clauses are in
-- pub_build.yml: a run not recorded is inserted, and a recorded run is left as it is, built_at with it; pub_build_info_is_the_stage fails the build when
-- the recorded row is not the stage's (a run id names one build). The model never creates the table: without it there is nothing to merge into.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id'], alias='build_info', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_build_info merges into metadata.build_info and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.main_sha,
    s.estimate_version,
    s.tier_notes_sha256,
    s.key_numbers_sha256,
    now() as built_at,
    cast(s.fiscal_year as integer) as fiscal_year
from {{ ref('stg_pub__build_info') }} as s
where s.run_id = '{{ run_id }}'
