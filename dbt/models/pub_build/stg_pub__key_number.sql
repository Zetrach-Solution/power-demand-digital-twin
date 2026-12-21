-- docs/key_numbers.json as rows (#1439): every leaf of the file under its dotted key, with its disclosure, its text and the file's sha256. A view in the
-- in-memory DuckDB catalog of the pub target (database memory), so nothing of it reaches pgdt_pub; pub_key_number serves its published rows.
--   * flattened as db/pub/restore_check.py's flatten does: dotted keys; a key that starts with an underscore (provenance) is left out with all under it,
--     and so is a list with all in it;
--   * `disclosure` is published or held_back by var key_number_disclosure (dt/core/disclosure_rules.py's two lists), null for a key in neither;
--   * `value` is the leaf's text as Python prints the parsed value: an integer as its digits, a float as repr (DuckDB's shortest text that reads back
--     is the same), a boolean as True or False (dt/api/store.py parses those back); text as it is and a JSON null as null, which the tests refuse;
--   * `file_sha256` is the file's, with CRLF read as LF (dt/publish/build_record.py content_bytes, rule lf): the committed blob's digest on any checkout.
-- The loader's stops are the error-severity tests of stg_pub__key_number.yml and tests/pub_build/: dbt build runs them before the model is built.
{{ config(materialized='view', database='memory') }}
{%- set lists = var('key_number_disclosure') %}

with recursive file as (
    select replace(content, chr(13) || chr(10), chr(10)) as text
    from read_text('{{ var('pub_target').key_number_file }}')
),

node as (
    select t.id, t.parent, t.key, t.type, t.atom
    from file, json_tree(file.text) as t
),

leaf as (
    select n.id, n.key as key, n.type, n.atom
    from node as n
    join node as root on n.parent = root.id and root.parent is null
    where not starts_with(n.key, '_')
    union all
    select n.id, l.key || '.' || n.key, n.type, n.atom
    from leaf as l
    join node as n on n.parent = l.id
    where l.type = 'OBJECT' and not starts_with(n.key, '_')
),

listed as (
    select
        l.key,
        l.type as leaf_type,
        case
            when l.type in ('BIGINT', 'UBIGINT') then cast(l.atom as varchar)
            when l.type = 'DOUBLE' then cast(cast(l.atom as double) as varchar)
            when l.type = 'BOOLEAN' then case when cast(l.atom as boolean) then 'True' else 'False' end
            when l.type = 'VARCHAR' then json_extract_string(l.atom, '$')
        end as value,
        case
            {%- for name in ['published', 'held_back'] %}
            when {% for e in lists[name] %}{{ ' or ' if not loop.first }}l.key = '{{ e }}' or starts_with(l.key, '{{ e }}.'){% endfor %} then '{{ name }}'
            {%- endfor %}
        end as disclosure
    from leaf as l
    where l.type not in ('OBJECT', 'ARRAY')
)

select
    listed.key,
    listed.value,
    cast(null as varchar) as unit,
    sha256(file.text) as file_sha256,
    listed.leaf_type,
    listed.disclosure
from listed, file
