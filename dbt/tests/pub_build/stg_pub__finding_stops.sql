-- The stops of the findings that read the run's tables (#1605): one row per problem. The stage raises on every other stop of dt/publish/findings.py.
--   * the stage, the run's pub.finding and the run's pub_internal.finding each hold other keys than exactly opening_finding, peak_finder and
--     share_below_zero. The merge deletes nothing (pub_build_w holds no DELETE on either), so a stray key would stay, served; the remedy is the run's
--     rollback by the Operator (load_build_record.py --rollback removes the run's findings with its record), then the build run again;
--   * a member body, staged or served, holds at any depth a key `reason`, or one containing strict or tier: a key only the strict side may carry.
{{ config(tags=['pub_after_series']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with want as (
    select s.side, k.key
    from (values ('stg_pub__finding member'), ('stg_pub__finding internal'), ('pub.finding'), ('pub_internal.finding')) as s (side)
    cross join (values ('opening_finding'), ('peak_finder'), ('share_below_zero')) as k (key)
),

findings as (
    select 'stg_pub__finding ' || audience as side, key, cast(body as json) as body from {{ ref('stg_pub__finding') }}
    union all
    select 'pub.finding', key, cast(body as json) from {{ ref('pub_finding') }} where run_id = '{{ run_id }}'
    union all
    select 'pub_internal.finding', key, cast(body as json) from {{ ref('pub_finding_internal') }} where run_id = '{{ run_id }}'
)

select coalesce(w.side, f.side) || ': the keys are not exactly opening_finding, peak_finder and share_below_zero' as problem, coalesce(w.key, f.key) as key
from want as w
full join findings as f on f.side = w.side and f.key = w.key
where w.key is null or f.key is null
union all
select distinct f.side || ': a member body holds a key only the strict side may carry', f.key
from findings as f, json_tree(f.body) as j
where f.side in ('stg_pub__finding member', 'pub.finding')
  and (j.key = 'reason' or contains(lower(j.key), 'strict') or contains(lower(j.key), 'tier'))
