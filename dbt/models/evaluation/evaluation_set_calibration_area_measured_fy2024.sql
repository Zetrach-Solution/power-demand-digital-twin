-- The evaluation set, version 1 (decision 0080 point 4, #1254): the calibration area's measured substations (tier T1_measured of the decision
-- layer, read through the view canonical.v_demand_tier) over fiscal year 2024, every hour from 1 April 2024 00:00 to 31 March 2025 23:00 JST.
-- A rule, never a list: no substation id is written here (decision 0057). The calibration area is substation_load.config.CALIBRATION_AREA; a
-- unit test holds the two equal. Changing the rule is a new version of the model, in a file of its own named by its rule (`defined_in` in
-- _evaluation__models.yml; decision 0026 keeps the version number out of file names), never an edit of this file: a registered version is
-- never overwritten (dt/validate/evaluation_set.py). The node id is the utility and the register identifier joined by a colon; the utility
-- is read from it, upper-cased.
with measured as (
    select distinct node_id
    from {{ source('canonical_tier', 'v_demand_tier') }}
    where valid_tier = 'T1_measured'
      and upper(split_part(node_id, ':', 1)) = 'TEPCO'
)
select
    'evaluation_set'::text                               as evaluation_set,
    1::integer                                           as version,
    node_id::text                                        as node_id,
    upper(split_part(node_id, ':', 1))::text             as utility,
    timestamptz '2024-04-01 00:00:00+09'                 as period_start,
    timestamptz '2025-03-31 23:00:00+09'                 as period_end
from measured
