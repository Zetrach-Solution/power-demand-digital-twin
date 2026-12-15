-- The substation load engine's input tokyo_line_endpoints: for each line column of TEPCO Power Grid's published flow files, the station where the
-- line is metered and the far-end station its name gives, read from the seed tepco_edges_raw (a byte-equal copy of artifacts/out/tepco_edges_raw.csv).
-- equipment_id is built as the production engine builds it from the same file (dt/engine/estimate/v6_5/engine.py, residuals: "<folder>/<file>_line#<column>"),
-- the series identifier of the line's flow in substation_load_line_flows. Line columns only, as the engine reads them.
select
    (dirn || '/' || stem || '_line#' || colidx)::text              as equipment_id,
    raw::text                                                      as label,
    meas::text                                                     as metering_station,
    meas_typ::text                                                 as metering_station_kind,
    dev::text                                                      as line_name,
    far::text                                                      as far_station,
    far_hit::boolean                                               as far_station_matched
from {{ ref('tepco_edges_raw') }}
where is_line::boolean
