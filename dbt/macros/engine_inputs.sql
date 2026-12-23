{#- USAGE on the engine inputs' schema for the engine's login, pgdt_engine (#1725), on the prod target only: the post-hook of
    models/engine_inputs/substation_load/ (dbt_project.yml), whose SELECT grants dbt's grants config declares. dbt_runner owns dbt_prod, so the
    grant needs no migration. Empty on every other target. tests/unit/test_dbt_project.py renders it. -#}
{% macro pgdt_engine_input_usage() -%}
{%- if target.name == 'prod' -%}
grant usage on schema {{ this.schema }} to pgdt_engine
{%- endif -%}
{%- endmacro %}
