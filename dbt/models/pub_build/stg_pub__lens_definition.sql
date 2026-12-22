-- The run's lens build definitions (#1609, epic #1395): the (name, value, unit) rows of dt/publish/lens.py's prepare (lens_*, the frames' sha256 and
-- bytes, the coverage level, the residual line and the polygon counts among them) and lens_inputs_sha256, the sha256 of the inputs file's bytes.
-- stg_pub__lens builds them with the units in one pass and leaves them in a table of the in-memory catalog (its DEFINITIONS), as a Python model returns
-- one relation; this stage serves them to pub_build_definition. A table of the pub target's in-memory catalog: nothing of it reaches pgdt_pub.
-- depends_on: {{ ref('stg_pub__lens') }}
{{ config(materialized='table', database='memory') }}

select name, value, unit from memory.main.stg_pub__lens_definition_rows
