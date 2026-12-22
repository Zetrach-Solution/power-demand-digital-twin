-- Each area's champion run (#1715): the warehouse's reading of the one pointer dt/registry/runs.py writes (lab_data.champion, its current rows), through
-- the view migrate_202612231600 made for dbt. A test or model that needs an area's current run joins this model and never builds a run id from a rule.
-- When the pointer moves to MLflow's alias (#1308), the view's source changes and nothing that reads this model does.
select utility, run_id, promoted_at
from {{ source('canonical_champion', 'v_champion_run') }}
