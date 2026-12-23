-- What metadata.build_info records for the run being built is the stage's (epic #1395): a row when the run is not recorded, and a row when it is
-- recorded with another commit, version, digest or fiscal year. The merge never overwrites, so a record left by an earlier build of other content is caught here: a run
-- id names one build, so the remedy is a new run id, or the run discarded first (db/pub/seal_run.py --discard, an unsealed run alone).
{{ config(tags=['pub_record']) }}
{%- set run_id = env_var(var('pub_target').run_id_var, '') %}

with served as (
    select run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256, fiscal_year
    from {{ ref('pub_build_info') }}
    where run_id = '{{ run_id }}'
),

staged as (
    select run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256, fiscal_year from {{ ref('stg_pub__build_info') }}
)

select 'build_info: the run is not recorded' as problem, s.run_id
from staged as s
where s.run_id not in (select run_id from served)
union all
select 'build_info: the run is recorded with other content (a run id names one build)', s.run_id
from staged as s
join served as d on d.run_id = s.run_id
where d.main_sha is distinct from s.main_sha
   or d.estimate_version is distinct from s.estimate_version
   or d.tier_notes_sha256 is distinct from s.tier_notes_sha256
   or d.key_numbers_sha256 is distinct from s.key_numbers_sha256
   or d.fiscal_year is distinct from s.fiscal_year
