-- pgdt_pub's pub.area_price for one publication run (#2082): JEPX's area prices of the run's fiscal year, per utility and 30-minute slot
-- (stg_pub__area_price). Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment
-- (var pub_target.run_id_var). Incremental, delete+insert on run_id: a build replaces that run's rows and no other's; never fully refreshed, since the
-- table belongs to its migration (migrate_pub_202612242301) and pub_build_w may only select, insert and delete in it. The model never creates the
-- table. The run id is checked against seal.RUN_ID's form before it enters the text.
{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='run_id', alias='area_price', full_refresh=false,
          on_schema_change='fail') }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_area_price replaces the run's rows of pub.area_price and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.utility,
    s.price_area,
    s.delivery_date,
    s.slot,
    s.price_yen_per_kwh
from {{ ref('stg_pub__area_price') }} as s
