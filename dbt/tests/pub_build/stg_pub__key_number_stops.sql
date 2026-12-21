-- The stops of the key-number build (#1439), as the retired loader had them: one row per problem, and the build stops before pub_key_number is built.
--   * a flattened key in neither list of var key_number_disclosure: rule on it first (dt/core/disclosure_rules.py);
--   * a published leaf that is null, text or empty: only numbers and booleans are published as key numbers (hold a text key back);
--   * a published key or value with a tab or a line break, which a read-back line cannot carry;
--   * no published row at all: the file holds no key number.
with stage as (
    select * from {{ ref('stg_pub__key_number') }}
)

select 'in neither list' as problem, key from stage where disclosure is null
union all
select 'not a number or a boolean', key from stage
where disclosure = 'published' and (value is null or value = '' or leaf_type not in ('BIGINT', 'UBIGINT', 'DOUBLE', 'BOOLEAN'))
union all
select 'a tab or a line break', key from stage
where disclosure = 'published' and regexp_matches(key || coalesce(value, ''), '[\t\n\r]')
union all
select 'no key number', null from (select 1) as one
where not exists (select 1 from stage where disclosure = 'published')
