-- The substation load engine's input tokyo_line_endpoints: for each line column of TEPCO Power Grid's published flow files, the station where the
-- line is metered and the far-end station its name gives, read from the seed tepco_edges_raw (the tracked artifacts/out/tepco_edges_raw.csv itself).
-- equipment_id is built as the production engine builds it from the same file (dt/engine/estimate/v6_5/engine.py, residuals: "<folder>/<file>_line#<column>"),
-- the series identifier of the line's flow in substation_load_line_flows. Line columns only, as the engine reads them. The columns are the engine's
-- file's, in its order (substation_load.schemas.TOKYO_LINE_ENDPOINTS, read by substation_load.line_flows.residuals_from_endpoint_table).
select
    (dirn || '/' || stem || '_line#' || colidx)::text              as equipment_id,
    raw::text                                                      as header,
    meas::text                                                     as metering_station,
    is_line::boolean                                               as is_line,
    far::text                                                      as far_end,
    far_hit::boolean                                               as far_end_resolved
from {{ ref('tepco_edges_raw') }}
where is_line::boolean
