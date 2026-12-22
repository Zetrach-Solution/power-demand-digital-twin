-- The stop of the areas that reads the run's table (#1549), as the retired build-record write ran it: an area of the run's pub.area that the stage does
-- not hold. The merge deletes nothing, so it would stay, served (a stray); remove it with the run's rollback. The stage raises on every other stop.
-- The run's rows are read from the attached table itself, not through a model, so this test runs before the model is built.
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}

select 'the run''s pub.area holds an area the stage does not' as problem, utility
from {{ pub.database }}.{{ pub.schema }}.area
where run_id = '{{ run_id }}' and utility not in (select utility from {{ ref('stg_pub__area') }})
