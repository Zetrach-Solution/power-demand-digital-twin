-- The run's service-area build definitions (#1580, epic #1395): the (name, value, unit) rows dt/publish/service_areas.py's build returns with the rows,
-- service_area_content_hash among them. stg_pub__service_area builds both in one pass and leaves these in a table of the in-memory catalog (its
-- DEFINITIONS), as a Python model returns one relation; this stage serves them to pub_build_definition. A table of the pub target's in-memory catalog:
-- nothing of it reaches pgdt_pub.
-- depends_on: {{ ref('stg_pub__service_area') }}
{{ config(materialized='table', database='memory') }}

select name, value, unit from memory.main.stg_pub__service_area_definition_rows
