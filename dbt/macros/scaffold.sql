{#- The starting files of a new model or a new declared source, so that the target path (a dbt model or a declared source) is the easy one: the
    entry-point hook stops a new script (no-new-entry-point in .pre-commit-config.yaml), and these macros are the path beside it. They print; they write no file
    and read no table. `dbt run-operation` still opens a connection (an empty transaction), so they prove the target first, as every run does.

    The mainstream equivalent is dbt-codegen's generate_model_yaml and generate_source. They read a relation's columns from the database, but
    the role dbt runs as reads a table only once grants.yml grants it, which comes after the declaration; so here the columns are arguments. And
    codegen leaves a description empty; here a model, a source or a column without one is refused, since the docs site shows every column.

    What is printed follows this project's conventions, one block per file, each headed `==> <file> <==`:
      scaffold_model   models/<name>.sql reading its source; its entry for models/schema.yml, not_null on each key column, unique on a key of
                       one column and, for a key of more than one column, dbt_utils.unique_combination_of_columns on the model (packages.yml),
                       and dbt_utils.at_least_one on the first key column, since an empty build passes every not_null test. No test file.
      scaffold_source  its table entry for models/sources_inputs.yml (an internal input) or, with catalogue=true, for models/sources.yml (a
                       catalogue entry: the catalogue-facts markers and the call to its doc block, which dbt/catalogue_facts.py --write fills);
                       a freshness block on loaded_at_field or, without one, on the first column whose data_type is a timestamp; and the line
                       grants.yml needs, since the role reads only what it grants.
    dbt/README.md, "Adding a model or a source", has the commands. -#}

{% macro scaffold_quote(text) -%}
"{{ text | string | trim | replace('\\', '\\\\') | replace('"', '\\"') | replace('\n', ' ') }}"
{%- endmacro %}

{% macro scaffold_check(kind, name, description, columns) %}
  {%- if name is not string or not modules.re.match('^[a-z][a-z0-9_]*$', name) -%}
    {{ exceptions.raise_compiler_error("scaffold: the " ~ kind ~ " name '" ~ name ~ "' is not lower snake case") }}
  {%- endif -%}
  {%- for token in name.split('_') if token in ('new', 'final', 'old', 'tmp', 'temp', 'copy', 'bak', 'backup', 'latest', 'draft', 'wip')
                                       or modules.re.match('^v[0-9]+[a-z]?$', token) -%}
    {{ exceptions.raise_compiler_error("scaffold: '" ~ name ~ "' carries a version or a state; versions live in tags and changelogs, never in names (decision 0026)") }}
  {%- endfor -%}
  {%- if description is not string or not description | trim -%}
    {{ exceptions.raise_compiler_error("scaffold: the " ~ kind ~ " " ~ name ~ " has no description") }}
  {%- endif -%}
  {%- if columns is string or not columns -%}
    {{ exceptions.raise_compiler_error("scaffold: the " ~ kind ~ " " ~ name ~ " names no columns: give a list of {name: ..., description: ...}") }}
  {%- endif -%}
  {%- for c in columns -%}
    {%- if c is not mapping or c.get('name') is not string or c.get('description') is not string or not c.get('description') | trim -%}
      {{ exceptions.raise_compiler_error("scaffold: every column of " ~ name ~ " needs a name and a description; " ~ c ~ " has not") }}
    {%- endif -%}
  {%- endfor -%}
{% endmacro %}

{% macro scaffold_model(name, description, source, columns, key) %}
  {{- pgdt_assert_safe_target() -}}
  {{- scaffold_check('model', name, description, columns) -}}
  {%- set names = columns | map(attribute='name') | list -%}
  {%- if source is string or (source | length) != 2 -%}
    {{ exceptions.raise_compiler_error("scaffold: source is [source name, table name], as sources.yml or sources_inputs.yml declares it") }}
  {%- endif -%}
  {%- if key is string or not key -%}
    {{ exceptions.raise_compiler_error("scaffold: key is the list of columns that name a row") }}
  {%- endif -%}
  {%- for k in key if k not in names -%}
    {{ exceptions.raise_compiler_error("scaffold: the key column " ~ k ~ " is not one of the columns") }}
  {%- endfor -%}
  {%- set out -%}
==> models/{{ name }}.sql <==
-- {{ description | trim | replace('\n', ' ') }}
select
{%- for c in names %}
    {{ c }}{{ ',' if not loop.last }}
{%- endfor %}
from {{ '{{' }} source('{{ source[0] }}', '{{ source[1] }}') {{ '}}' }}

==> models/schema.yml <==
  - name: {{ name }}
    description: {{ scaffold_quote(description) }}
{%- if key | length > 1 %}
    data_tests:
      - dbt_utils.unique_combination_of_columns:
          arguments:
            combination_of_columns: [{{ key | join(', ') }}]
          description: {{ scaffold_quote('(' ~ key | join(', ') ~ ') is the key; any row returned is a key held by more than one row.') }}
{%- endif %}
    columns:
{%- for c in columns %}
      - name: {{ c.name }}
        description: {{ scaffold_quote(c.description) }}
{%- if c.name == key[0] %}
        data_tests:
          - not_null
{%- if key | length == 1 %}
          - unique
{%- endif %}
          - dbt_utils.at_least_one:
              description: "Fails when the model built no rows: an empty build passes every not_null test."
{%- elif c.name in key %}
        data_tests: [not_null]
{%- endif %}
{%- endfor %}
  {%- endset -%}
  {{- print(out) -}}
{% endmacro %}

{% macro scaffold_source(schema, table, description, columns, loaded_at_field=none, catalogue=false, warn_after_days=7, error_after_days=30) %}
  {{- pgdt_assert_safe_target() -}}
  {{- scaffold_check('source table', table, description, columns) -}}
  {%- if schema is not string or not modules.re.match('^[a-z][a-z0-9_]*$', schema) -%}
    {{ exceptions.raise_compiler_error("scaffold: the schema '" ~ schema ~ "' is not lower snake case") }}
  {%- endif -%}
  {%- set stamped = [] -%}
  {%- for c in columns if (c.get('data_type') or '') | string | lower in ('timestamptz', 'timestamp')
                          or ((c.get('data_type') or '') | string | lower).startswith('timestamp ') -%}
    {%- set _ = stamped.append(c.name) -%}
  {%- endfor -%}
  {%- set loaded = loaded_at_field or (stamped | first) -%}
  {%- if loaded and loaded not in columns | map(attribute='name') | list -%}
    {{ exceptions.raise_compiler_error("scaffold: loaded_at_field " ~ loaded ~ " is not one of the columns") }}
  {%- endif -%}
  {%- set relation = schema ~ '.' ~ table -%}
  {%- set out -%}
==> models/{{ 'sources.yml' if catalogue else 'sources_inputs.yml' }} <==
      - name: {{ table }}
{%- if catalogue %}
        # catalogue-facts:begin {{ relation }}
        # catalogue-facts:end
        description: "{{ scaffold_quote(description)[1:-1] }}\n\n{{ '{{' }} doc('catalogue_inputs__{{ schema }}__{{ table }}') {{ '}}' }}"
{%- else %}
        description: {{ scaffold_quote(description) }}
{%- endif %}
{%- if loaded %}
        loaded_at_field: {{ loaded }}
        freshness:
          warn_after: {count: {{ warn_after_days }}, period: day}
          error_after: {count: {{ error_after_days }}, period: day}
{%- endif %}
        columns:
{%- for c in columns %}
          - name: {{ c.name }}
            description: {{ scaffold_quote(c.description) }}
{%- endfor %}

==> grants.yml <==
    - {{ relation }}
  {%- endset -%}
  {{- print(out) -}}
{% endmacro %}
