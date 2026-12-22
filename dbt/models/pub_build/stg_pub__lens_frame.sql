-- The run's six lens frames (#1609, epic #1395): (lens, variable, frame) for the municipality and prefecture lenses and net, pv and demand, as
-- dt/publish/lens.py's prepare builds them with the units of stg_pub__lens. stg_pub__lens builds both in one pass and leaves these in a table of the
-- in-memory catalog (its FRAMES), as a Python model returns one relation; this stage serves them to pub_lens_frame. A table of the pub target's
-- in-memory catalog: nothing of it reaches pgdt_pub.
-- depends_on: {{ ref('stg_pub__lens') }}
{{ config(materialized='table', database='memory') }}

select lens, variable, frame from memory.main.stg_pub__lens_frame_rows
