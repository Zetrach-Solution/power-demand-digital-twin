-- The table catalogue's rows, generated from dbt's graph (#1172, decision 0049): one row for each relation this project declares, as a source or as a
-- model, whose config meta names a sensitivity; a relation with null catalogue facts has no row, as metadata.table_catalog has none for it. The
-- columns, their order and their types are metadata.table_catalog's (db/init/04_metadata_catalog.sql and the usage column of migrate_028): the
-- enforced contract in _catalogue__models.yml holds them, and tests/unit/test_dbt_project.py holds that list equal to the DDL.
--
-- A relation is its schema and its name in the target: a source's schema and identifier, a model's schema (generate_schema_name) and alias. A relation
-- declared more than once (the register, under two source names; a reader view's name, declared as a source for C43 and built as a model)
-- is one row: a source's declaration before a model's, and among sources the first by unique_id, so the row is the same on every target. Its
-- declarations must name the same facts, or the build stops.
--
-- notes is the fact notes of config meta, which only a declaration whose catalogue row has notes carries (#1345); updated_at is the start of the
-- run that built the row.
{%- set facts_named = ['sensitivity', 'usage', 'owner', 'update_freq', 'source', 'notes'] %}
{%- set text_columns = ['schema_name', 'table_name', 'description', 'source', 'sensitivity', 'update_freq', 'owner', 'notes', 'usage'] %}
{%- set rows = {} %}
{%- set order = [] %}
{%- if execute %}
    {%- set declared = (graph.sources.values() | sort(attribute='unique_id') | list)
        + (graph.nodes.values() | selectattr('resource_type', 'equalto', 'model') | sort(attribute='unique_id') | list) %}
    {%- for node in declared if node.package_name == project_name %}
        {#- the facts are config meta's (slice 1 of #1172); a node's own meta is read only for a fact config meta does not carry #}
        {%- set in_config = (node.get('config') or {}).get('meta') or {} %}
        {%- set in_meta = node.get('meta') or {} %}
        {%- set row = {'schema_name': node.schema, 'description': node.description or none} %}
        {%- for fact in facts_named %}
            {%- do row.setdefault(fact, in_config[fact] if fact in in_config else in_meta.get(fact)) %}
        {%- endfor %}
        {%- if row['sensitivity'] is not none %}
            {%- set relation = node.identifier if node.resource_type == 'source' else node.alias %}
            {%- set key = node.schema ~ '.' ~ relation %}
            {%- do row.setdefault('table_name', relation) %}
            {%- if key in rows %}
                {%- for fact in facts_named if rows[key][fact] != row[fact] %}
                    {{ exceptions.raise_compiler_error("table_catalog: " ~ key ~ " is declared more than once with different catalogue facts (" ~ fact ~ ": "
                        ~ rows[key][fact] ~ " and " ~ row[fact] ~ ", the second in " ~ node.unique_id ~ ")") }}
                {%- endfor %}
            {%- else %}
                {%- do rows.setdefault(key, row) %}
                {%- do order.append(key) %}
            {%- endif %}
        {%- endif %}
    {%- endfor %}
{%- endif %}

select
    schema_name::text as schema_name,
    table_name::text as table_name,
    description::text as description,
    source::text as source,
    sensitivity::text as sensitivity,
    update_freq::text as update_freq,
    owner::text as owner,
    notes::text as notes,
    '{{ run_started_at.isoformat() }}'::timestamptz as updated_at,
    usage::text as usage
{%- if order %}
from (values
    {%- for key in order %}
    ({% for c in text_columns %}{% if rows[key][c] is none %}null{% else %}'{{ rows[key][c] | string | replace("'", "''") }}'{% endif %}{{ ", " if not loop.last }}{% endfor %}){{ "," if not loop.last }}
    {%- endfor %}
) as declared ({{ text_columns | join(', ') }})
{%- else %}
from (select {% for c in text_columns %}null::text as {{ c }}{{ ", " if not loop.last }}{% endfor %}) as declared
where false
{%- endif %}
