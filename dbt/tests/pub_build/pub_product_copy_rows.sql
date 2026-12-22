-- The served rows of the run being built (#1483), one row per problem: a (key, lang) held twice, and a text that is empty or blank.
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select key, lang, text from {{ ref('pub_product_copy') }} where run_id = '{{ run_id }}'
)

select 'a key held twice in a language' as problem, key, lang from served group by key, lang having count(*) > 1
union all
select 'an empty text', key, lang from served where text is null or trim(text) = ''
