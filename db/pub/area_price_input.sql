-- Read-only: the JEPX area-price export, dbt's source pub_inputs.area_price (dbt/models/pub_build/pub_build.yml), for pgdt_pub's pub.area_price (#2082).
-- Run as the read layer's login pgdt_ops_ro (db/migrate_202612181620), which reads the table through pgdt_read (db/migrate_202612242300), SELECT only, and write the output where
-- dbt's target pub can read it (PGDT_state, never a served folder); PGDT_PUB_AREA_PRICE_INPUT names that file to dbt (RUNBOOK.md, the pub build); PGDT_DB_NAME is the warehouse's name on the host (RUNBOOK.md, "Host settings"):
--   docker exec -i pgdt-db psql -U pgdt_ops_ro -d "$PGDT_DB_NAME" -X -A -t < area_price_input.sql > area_price_input.jsonl
-- One JSON object per line, one per area row of every held fiscal year, in area, date and slot order: {"area", "date", "slot", "price"}.
--   area  : JEPX's price area as dt/ingest/jepx_spot.py stores it (hokkaido ... kyushu). The system row is not any area's price and is never exported.
--   price : the stored value as it is, never cast; the stage keeps the build's fiscal year and maps each area to its utility (dt/publish/price_areas.py).
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10min';
SELECT json_build_object('area', s.area, 'date', s.delivery_date, 'slot', s.slot, 'price', s.price_yen_per_kwh)::text
  FROM public_data.jepx_spot s
 WHERE s.area <> 'system'
 ORDER BY s.area COLLATE "C", s.delivery_date, s.slot;
ROLLBACK;
