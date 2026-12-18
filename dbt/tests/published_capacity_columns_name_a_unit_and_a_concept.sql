-- The characterization baseline's third invariant (decision 0082 point 1, #1240): every published capacity column names a unit and a concept.
-- A published capacity column: a column of a model or source declared under models/published/ whose name names a capacity (capacity, opcap,
-- op_cap) and whose declared type is not text, boolean or a date. Its unit: its meta.unit, or a word of its description, one of the units below.
-- Its concept: one of the capacity concepts of docs/GLOSSARY.md, named in its description. The bound is zero columns without both.
-- dbt's own graph, at execute time, as C43 reads it; the test reads no relation. `dt/validate/characterization.py` records its verdict and its
-- row count from dbt's run_results.json as the metric invariant_capacity_columns_described.
-- Returns one row per published capacity column that lacks a unit or a concept.
{%- set units = ['MW', 'MVA', 'kW', 'kVA'] -%}
{%- set concepts = ['operating capacity', 'equipment capacity', 'available capacity', 'hosting capacity', 'indicative headroom',
                    'installed PV capacity', 'certified capacity'] -%}
{%- set not_numeric = ('text', 'bool', 'date', 'timestamp', 'char', 'varchar') -%}
{%- set missing = [] -%}
{%- if execute -%}
  {%- for res in (graph.nodes.values() | list) + (graph.sources.values() | list) -%}
    {%- if (res.original_file_path or '').startswith('models/published/') -%}
      {%- for name, col in (res.columns or {}).items() -%}
        {%- set data_type = (col.data_type or '') | lower -%}
        {%- if modules.re.search('capacity|opcap|op_cap', name | lower) and not data_type.startswith(not_numeric) -%}
          {%- set text = col.description or '' -%}
          {%- set meta = col.meta or (col.config or {}).get('meta') or {} -%}
          {%- set found = namespace(unit=meta.get('unit') in units, concept=false) -%}
          {%- for u in units -%}
            {%- if modules.re.search('\\b' ~ u ~ '\\b', text) -%}{%- set found.unit = true -%}{%- endif -%}
          {%- endfor -%}
          {%- for c in concepts -%}
            {%- if (c | lower) in (text | lower) -%}{%- set found.concept = true -%}{%- endif -%}
          {%- endfor -%}
          {%- if not (found.unit and found.concept) -%}
            {%- do missing.append(res.unique_id ~ '.' ~ name) -%}
          {%- endif -%}
        {%- endif -%}
      {%- endfor -%}
    {%- endif -%}
  {%- endfor -%}
{%- endif %}
select column_name
from (values {% for m in missing | sort %}('{{ m | replace("'", "''") }}'){{ ", " }}{% endfor %}(null)) as t (column_name)
where column_name is not null
