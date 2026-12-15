-- The substation load engine's input line_flows: the published hourly flows of lines of fiscal year 2024, the engine's year, in all ten areas.
-- The engine's files hold one area each (line_flows/<AREA>.parquet); here the area is the column utility, and the reader selects it.
-- Read from the estimating side's view of the flow records, so a device with an answer key or held out of the input never reaches it, and
-- Kyushu's rows that sit in the FY2023 partition come with their right year (docs/DATA_CONTRACT.md, 5.2 and 7). Transformer series are
-- never read. hour is the start of the hour in Japan time without a zone, as the engine's files store it; a missing value stays empty.
select
    utility::text                                                  as utility,
    equipment_id::text                                             as equipment_id,
    equipment_no::text                                             as equipment_no,
    equipment_name::text                                           as equipment_name,
    flow_positive_dir::text                                        as flow_positive_dir,
    scope::text                                                    as scope,
    date_trunc('hour', ts at time zone 'Asia/Tokyo')::timestamp    as hour,
    flow_mw::double precision                                      as flow_mw
from {{ source('public_data', 'flow_estimation_input') }}
where equipment_type = 'line'
  and fiscal_year = 2024
