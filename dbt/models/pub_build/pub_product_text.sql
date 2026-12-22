-- pgdt_pub's pub.product_copy for one publication run (#1483, epic #1395): the rows of stg_pub__product_text, the copy files' published rows and the
-- four reserved rows of the copy order. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in
-- the environment (var pub_target.run_id_var). Incremental, delete+insert on run_id, never fully refreshed, as pub_key_number: the table belongs to its
-- migration (migrate_pub_002) and pub_build_w may only select, insert and delete in it.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='run_id', alias='product_copy', full_refresh=false,
          on_schema_change='fail') }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.key,
    s.lang,
    s.text
from {{ ref('stg_pub__product_text') }} as s
