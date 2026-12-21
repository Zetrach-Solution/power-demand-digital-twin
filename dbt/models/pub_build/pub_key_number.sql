-- pgdt_pub's pub.key_number for one publication run (#1439): the published rows of docs/key_numbers.json (stg_pub__key_number). Built by the pub
-- target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var pub_target.run_id_var).
-- Incremental, delete+insert on run_id: a build replaces that run's rows and no other's; never fully refreshed, since the table belongs to its
-- migration (migrate_pub_002) and pub_build_w may only select, insert and delete in it. The run id is checked against seal.RUN_ID's form before it
-- enters the text. Its schema, pub, is the pub target's own (var pub_target.schema; macros/guards.sql generate_schema_name), so the model names none.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='run_id', alias='key_number', full_refresh=false,
          on_schema_change='fail') }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.key,
    s.value,
    s.unit,
    s.file_sha256
from {{ ref('stg_pub__key_number') }} as s
where s.disclosure = 'published'
