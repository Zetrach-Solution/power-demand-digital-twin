-- The run's member-frame build definitions (#1591, epic #1395): the (name, value, unit) rows dt/publish/station_frames.py's build returns with each of
-- the three frames, frames_sha256, frames_pv_sha256 and frames_demand_sha256 among them. stg_pub__frames builds both in one pass and leaves these in a
-- table of the in-memory catalog (its DEFINITIONS), as a Python model returns one relation; this stage serves them to pub_build_definition. A table of
-- the pub target's in-memory catalog: nothing of it reaches pgdt_pub.
-- depends_on: {{ ref('stg_pub__frames') }}
{{ config(materialized='table', database='memory') }}

select name, value, unit from memory.main.stg_pub__frames_definition_rows
