-- Reversal of migrate_202612242000: staging.fit_pv_city_solar again, the view over dbt_prod.fit_pv_city_solar that the dbt model
-- reader_fit_pv_city_solar built.
--
-- What it does: creates the view with the definition #1965 recorded, byte for byte as pg_get_viewdef(oid, true) printed it (md5
-- 5ab0af7e3e3b33b29f3f5bdea0ccde58); gives it to dbt_runner, its owner since migrate_202612181610; grants SELECT to pgdt_ingest alone, the model's
-- grants; writes the comments the model's persist_docs wrote; and deletes Flyway's history row for 202612242000.
--
-- Order. Revert the pull request of #1965 first: it brings back the dbt model reader_fit_pv_city_solar too, which dbt then owns again and rebuilds at
-- the next run of the Airflow DAG pgdt_dbt, with this definition, owner, grant and these comments.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

CREATE VIEW staging.fit_pv_city_solar AS
 SELECT city_key,
    res_kw,
    com_kw,
    res_cnt,
    com_cnt
   FROM dbt_prod.fit_pv_city_solar;
ALTER VIEW staging.fit_pv_city_solar OWNER TO dbt_runner;
REVOKE ALL ON staging.fit_pv_city_solar FROM PUBLIC;
GRANT SELECT ON staging.fit_pv_city_solar TO pgdt_ingest;
COMMENT ON VIEW staging.fit_pv_city_solar IS
  'The feed-in-tariff solar totals of each city for the pinned data month (the project variable fit_data_month), under the name its readers use: the rows of the model fit_pv_city_solar (dbt_prod.fit_pv_city_solar), certified capacity and number of certifications below 10 kW and from 10 kW. Built by dbt (models/reader_views). Public feed-in-tariff figures only.';
COMMENT ON COLUMN staging.fit_pv_city_solar.city_key IS 'The prefecture name followed by the city name. The key.';
COMMENT ON COLUMN staging.fit_pv_city_solar.res_kw IS 'Certified capacity below 10 kW, in kW.';
COMMENT ON COLUMN staging.fit_pv_city_solar.com_kw IS 'Certified capacity from 10 kW, in kW.';
COMMENT ON COLUMN staging.fit_pv_city_solar.res_cnt IS 'Number of certifications below 10 kW.';
COMMENT ON COLUMN staging.fit_pv_city_solar.com_cnt IS 'Number of certifications from 10 kW.';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242000';
