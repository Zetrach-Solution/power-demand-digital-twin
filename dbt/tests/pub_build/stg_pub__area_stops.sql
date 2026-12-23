-- The stop of the areas that reads the run's table (#1549), as the retired build-record write ran it: an area of the run's pub.area that the stage does
-- not hold. The merge deletes nothing (pub_build_w holds no DELETE on pub.area), so it would stay, served (a stray). The remedy is the run's rollback, by the
-- Operator in an Operator slot (ALLOW_DB_WRITE=1), for an unsealed run alone: the other tables' rollbacks in the reverse of the load order, then
-- db/pub/seal_run.py --run-id <run> --discard, which deletes the run's pub.area rows with its build record; then the record is built again (tag:pub_record) and the run built (RUNBOOK.md, "Building pub.key_number ... with dbt").
-- The stage raises on every other stop.
-- The run's rows are read from the attached table itself, not through a model, so this test runs before the model is built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

select 'the run''s pub.area holds an area the stage does not' as problem, utility
from {{ pub.database }}.{{ pub.schema }}.area
where run_id = '{{ run_id }}' and utility not in (select utility from {{ ref('stg_pub__area') }})
