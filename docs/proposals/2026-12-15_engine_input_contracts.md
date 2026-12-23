# The substation load engine's inputs as dbt models with enforced contracts (design note)

Data platform, 2026-12-15. The project lead approved an MLflow-centred model platform on 2026-12-15; its first model is the substation load engine,
the reference method as its clean-room repository, SubstationLoadEngine, implements it. That engine reads its inputs from Parquet files written once from the
frozen snapshot (its `tools/extract_inputs.py`, `INPUTS.md`, `data/MANIFEST.json`). On the platform an input comes from the warehouse as a dbt
model with a data contract, never from a side folder. This note maps each of the engine's inputs to the warehouse, says what the first slice
builds, and lists what the rest need. The note moves to `docs/proposals/archive/` when every input below is a contracted model or is decided
otherwise.

Product: dbt-core model contracts (`contract: {enforced: true}` with a `data_type` on every column) and dbt data tests (dbt_utils).
Industry pattern: input and feature tables are owned by the transformation layer with enforced contracts; a model job reads only contracted
relations.

**Names.** A path in the engine's repository is written `engine:<path>`. `<estimates>` is the warehouse schema that holds the register and the
estimates; its current name is one the naming registry retires (`docs/architecture/model.yaml`, `names`), so this note does not spell it.
dbt reads it as the source `estimates` (`dbt/models/sources_inputs.yml:324`).

## The classification

The engine reads 28 files: 26 inputs and 2 files of calibration-area truth (`engine:data/MANIFEST.json`; `engine:INPUTS.md:252`). Each
is classed against the warehouse:

- **(a)** present with the engine's grain: the model is a projection, with at most a row filter, renames and casts;
- **(b)** present, but the engine's file needs a transformation beyond that (named in the row);
- **(c)** absent from the warehouse: the loader it needs and its public source.

"Built" says which slice adds the model. Slice 1 built a model only where dbt's role already read its source (`dbt/grants.yml`). Slice 2
(#1106) adds the four (a) and (b) models whose source needed a grant, with the migration that gives it
(`db/migrate_202612151030_dbt_engine_inputs.sql`): until the Lead applies it, those four models fail a build of the prod target.

| # | engine file | class | warehouse relation | transformation, or loader and public source | built | evidence |
|---|---|---|---|---|---|---|
| 1 | `capacity_tables.parquet` | a | `canonical.haihen_roster` | columns `utility, official_code, name, pri_kv, sec_kv, equip_mw, opcap_mw`, numerics cast to float8 | **slice 2**: `substation_load_capacity_tables` (SELECT on the table) | `engine:tools/extract_inputs.py:103`; `dt/foundation/build_canonical_roster.py:239`; `db/migrate_080_engine_role.sql:125`; `governance/undeclared_tables_baseline.txt:22` |
| 2 | `substation_locations.parquet` | a | `<estimates>.substation_master` where `node_type = 'haihen'` | projection and casts | **yes**: `substation_load_substation_locations` | `engine:tools/extract_inputs.py:113`; `dbt/models/sources_inputs.yml:324`; `dbt/models/substation_mesh.sql:23`; `dbt/grants.yml:57` |
| 3 | `grid_cells.parquet` | a | `canonical.mesh_substation_allocation` | `mesh_code` text to bigint; `utility` | **yes**: `substation_load_grid_cells` | `engine:tools/extract_inputs.py:124`; `dbt/models/sources.yml:8`, key at `:11`; `dbt/grants.yml:27` |
| 4 | `population_census_cells.parquet` | a | `public_data.census_mesh_1km` | `mesh_1km` to `mesh_code` bigint, `households` to float8 | **yes**: `substation_load_population_census_cells` | `engine:tools/extract_inputs.py:130`; `dbt/models/sources_inputs.yml:127`; `dt/ingest/ingest_census_mesh_national.py:2`; `dbt/grants.yml:70` |
| 5 | `economic_census_cells.parquet` | a | `public_data.econ_census_mesh_1km` | `mesh_1km, emp_total, emp_manu, estab_total` to `mesh_code, employees, manufacturing_employees, establishments` | **slice 2**: `substation_load_economic_census_cells` (SELECT on the table) | `engine:tools/extract_inputs.py:135`; `dt/ingest/ingest_econ_mesh_national.py:76`; `db/migrate_080_engine_role.sql:121`; `governance/undeclared_tables_baseline.txt:65` |
| 6 | `pv_capacity_residential_cells.parquet` | a | dbt model `pv_mesh_1km` (`public_data.pv_mesh_1km` is a view over it) | `mesh_1km, pv_res_kw` to `mesh_code, pv_kw` | **yes**: `substation_load_pv_capacity_residential_cells` | `engine:tools/extract_inputs.py:146`; `dbt/models/pv_mesh_1km.sql`; `dbt/models/sources.yml:152` |
| 7 | `pv_capacity_commercial_cells.parquet` | a | `public_data.pv_com_mesh_1km` | `mesh_1km, pv_com_kw` to `mesh_code, pv_kw` | **yes**: `substation_load_pv_capacity_commercial_cells` | `engine:tools/extract_inputs.py:152`; `dbt/models/sources.yml:171`; `dbt/grants.yml:30` |
| 8 | `pv_registry_size_bands.parquet` | b | `public_data.fit_area_pv` (Table B, quarter ending 2024-09-30) | installed new plus transferred capacity, AC, by municipality and band, summed to the four bands and to the utility area by a municipality-to-area map that is not a warehouse table (it is code in `dt/foundation/build_fit_regional.py`). Today the engine's file is the tracked CSV `artifacts/fit/fit_regional_capacity_202409.csv`, which has no generator | **slice 2c**: `substation_load_pv_registry_size_bands`, over the seed `fit_regional_capacity_202409` (the tracked file, loaded as published) | `engine:tools/extract_inputs.py:160`; `dt/foundation/build_fit_regional.py:1`; `db/migrate_043_fit_area_pv.sql:35`; `docs/MODEL_CARD.md:71`; `governance/undeclared_tables_baseline.txt:66` |
| 9 | `area_pv_potential.parquet` | b | `<estimates>.pv_regional_gen` | FY2024 rows; `ts` to the naive Japan-time hour | **slice 2**: `substation_load_area_pv_potential`, through the view `canonical.v_pv_regional_gen` (`<estimates>` stays closed to dbt) | `engine:tools/extract_inputs.py:169`; `dt/foundation/pv_potential.py:1` (then FY2024 only; any fiscal year since #1522); `db/migrate_080_engine_role.sql:117`; `governance/undeclared_tables_baseline.txt:50` |
| 10 | `area_pv_curtailment.parquet` | b | `public_data.pv_curtailment` (its name since migrate_202612231800), column `pv_curtail_mw` only (decision 0006) | `ts` to the naive time as the engine's `hour`, at the warehouse's half-hourly grain; the engine keeps the hour-start rows (below, "Period and vintage") | **slice 2**: `substation_load_area_pv_curtailment`, through the view `canonical.v_pv_curtailment`, which has no `pv_actual_mw` | `engine:tools/extract_inputs.py:175`; `docs/MODEL_CARD.md:73`; `dt/foundation/pv1_national.py:143`; `db/migrate_080_engine_role.sql:119`; `governance/undeclared_tables_baseline.txt:88` |
| 11 to 20 | `line_flows/<AREA>.parquet`, ten files | b | `public_data.flow_estimation_input` | `equipment_type = 'line'`, `fiscal_year = 2024`; `ts` to the naive Japan-time hour; `flow_mw` numeric to float8. One model for the ten files: the area is the column `utility` | **yes**: `substation_load_line_flows` | `engine:tools/extract_inputs.py:183`; `db/migrate_041_flow_truth_year.sql:185`; `db/migrate_002_flow_measured.sql:10`; `dbt/models/sources.yml:85`; `dbt/grants.yml:53` |
| 21 | `tokyo_line_endpoints.parquet` | c | none | a loader of the tracked `artifacts/out/tepco_edges_raw.csv` (the decoded column labels of TEPCO Power Grid's system-record workbooks, https://www.tepco.co.jp/pg/consignment/system/): a dbt seed, as `dbt/seeds/source_catalog.csv` is, with `equipment_id` built as the extractor builds it, and the engine file's columns (`header, metering_station, is_line, far_end, far_end_resolved`) | **slice 3**: `substation_load_tokyo_line_endpoints`, over the seed `tepco_edges_raw` | `engine:tools/extract_inputs.py:203`; `dt/engine/estimate/v6_5/engine.py:321`; `docs/MODEL_CARD.md:68`; `governance/data_files.py:64` |
| 22 | `tokyo_circuit_members.parquet` | c | `public_data.tokyo_circuit_members` (migrate_202612221700; empty until the Lead's load) | the frozen snapshot of the reading of TEPCO Power Grid's system diagrams (same page, 13 regional sheets), loaded as reference data; the latest `snapshot_version` | **#1434**: `substation_load_tokyo_circuit_members`, over the source `reference` | `engine:tools/extract_inputs.py:215`; `engine:INPUTS.md:134` |
| 23 | `tokyo_circuit_grades.parquet` | c | `public_data.tokyo_circuit_grades` (as row 22) | as row 22 | **#1434**: `substation_load_tokyo_circuit_grades` | `engine:tools/extract_inputs.py:222` |
| 24 | `tokyo_circuit_connections.parquet` | c | `public_data.tokyo_circuit_connections` (as row 22) | as row 22 | **#1434**: `substation_load_tokyo_circuit_connections` | `engine:tools/extract_inputs.py:225` |
| 25 | `tokyo_duplicate_line_series.parquet` | c | none | derived from the published hourly series (repeats of another series at the same station); a dbt model over row 11's model could compute it once its rule is written down, otherwise a seed of the list | **slice 2c**: `substation_load_tokyo_duplicate_line_series`, over `substation_load_line_flows` and `substation_load_tokyo_line_endpoints` (the rule below) | `engine:tools/extract_inputs.py:231`; `engine:INPUTS.md:151` |
| 26 | `area_aggregates.parquet` | b | `public_data.census_mesh_1km`, `public_data.econ_census_mesh_1km`, `canonical.haihen_roster` | per area: manufacturing employees over employees, households over listed capacity. Not reproducible to the engine's file: its values were formed with another capacity list and differ by up to 6 % in households per MW (`engine:INPUTS.md:244`); today the source is the tracked `artifacts/out/national_verdict_v5.csv` | **slice 2c**: `substation_load_area_aggregates`, over the seed `area_aggregates` (the tracked file's engine columns, loaded as published) | `engine:tools/extract_inputs.py:236`; `governance/data_files.py:68` |
| 27 | `tokyo_transformer_flows.parquet` (truth) | b | `validation.flow_lt_truth` (TEPCO, FY2024, transformers) | station names normalized as the snapshot's `station_norm`, whose rule has to be named first (`dt/core/naming.py` holds `norm2`); calibration-area truth, read only by calibrate and evaluate | no: `validation` is closed to dbt | `engine:tools/extract_inputs.py:244`; `docs/DATA_CONTRACT.md:82`; `dbt/grants.yml:175` |
| 28 | `tokyo_truth_name_map.parquet` (truth) | b | `validation.station_key_map` where `kind = 'truth'` and `utility = 'TEPCO'` | `src_name, key` to `station_name, substation`, distinct | no: `validation` is closed to dbt | `engine:tools/extract_inputs.py:250`; `dbt/grants.yml:99` (the master rows' view, the pattern to copy) |

**Counts: 7 (a), 16 (b), 5 (c).** Slice 1 built 6 models, which stand for 15 of the 28 files (rows 2, 3, 4, 6, 7 and 11 to 20); slice 2
builds 4 more (rows 1, 5, 9 and 10); slice 3 builds 1 (row 21); slice 2c builds 3 (rows 8, 25 and 26); #1434 builds 3 (rows 22 to 24), so
17 models stand for the 26 input files. Left: the two truth files (rows 27 and 28); rows 8 and 26 are loaded as published, and whether they
are recomputed from the warehouse waits on a decision (below, step 6).

The warehouse holds TEPCO topology tables (`public_data.tepco_topo_edge`, `tepco_tier1_assembly`, `tepco_pdf_edge_candidate`;
`governance/undeclared_tables_baseline.txt:90`); none of them is declared, and none is shown to hold rows 21 to 25, so those stay (c).
For rows 22 to 24 the catalogue settles it (#1434, read as `pgdt_ci_ro`): no relation in the warehouse has a column `busbar`, `circuit`,
`direct_customers`, `generators` or `grade`, the keys and values of the engine's three schemas (`substation_load.schemas`), and the five
TEPCO topology relations (the three above, `public_data.tepco_yosochoryu_line` and `public_data.tepco_yosochoryu_ss`) are edges, line
assemblies and planned-flow rows, not busbar circuits. The three tables come into the warehouse as a frozen snapshot (below, "What #1434
adds").

## What this slice adds

- `dbt/models/engine_inputs/substation_load/`: the six models and their properties file `_substation_load__models.yml`. Each model returns
  the columns of its engine file, in its order, with its types (text, bigint, double precision, timestamp), and names the file in
  `meta.engine_input`. Keys: `dbt_utils.unique_combination_of_columns` on `(utility, station_id)` and `(utility, equipment_id, hour)`,
  dbt's `unique` on `mesh_code`; `not_null` on every key column and on `grid_cells.utility`; `dbt_utils.at_least_one` on the first key column.
- `dbt/dbt_project.yml`: the folder `engine_inputs` is `materialized: view` with `contract: {enforced: true}`. A view stores nothing and has
  no dependent that production reads, so a build may replace it freely; the contract makes the build fail when a query stops returning the
  declared columns and types.
- `tests/unit/test_dbt_project.py`: the checks that read `models/*.sql` and `models/schema.yml` read every folder under `models/` too (no
  model names a schema or writes, each reads a declared relation, the key and not-empty tests, no typed count in a description), and a new
  test holds the folder's rule: views, an enforced contract, a type and a description on every column, the query's column order, one model
  per engine file. `tests/unit/test_dbt_sources_no_counts.py` reads every folder too.
- No grant and no migration: every source the six models read is already granted (`dbt/grants.yml:27`, `:30`, `:53`, `:57`, `:70`).

## What slice 2 adds (#1106)

- Four models in the same folder, by the same rules: `substation_load_capacity_tables` (key `(utility, official_code)`),
  `substation_load_economic_census_cells` (key `mesh_code`), `substation_load_area_pv_potential` (key `(utility, hour)`, fiscal year 2024 only)
  and `substation_load_area_pv_curtailment` (key `(utility, hour)`, every row at the warehouse's half-hourly grain, not aggregated; its
  description states how the engine takes the hour, below "The engine's input schema").
- `db/migrate_202612151030_dbt_engine_inputs.sql` (a timestamp version, RUNBOOK "Migrations through Flyway"), written from the
  `"202612151030"` blocks of `dbt/grants.yml`: SELECT for the layer role `pgdt_transform` on `canonical.haihen_roster` and
  `public_data.econ_census_mesh_1km`, and two security-barrier views it alone reads. `canonical.v_pv_regional_gen` is every row of the
  potential PV table, since `<estimates>` stays closed to dbt but for the relations migration 047 opened. `canonical.v_pv_curtailment` holds
  `utility, ts, pv_curtail_mw` and not `pv_actual_mw`, so decision 0006 is enforced by the database: no dbt role can read the actual output.
  The four are declared in `dbt/models/sources_inputs.yml`, and the two tables now declared leave `governance/undeclared_tables_baseline.txt`.
- Unit tests: `tests/unit/test_migrate_202612151030.py` ties the migration to `grants.yml`, and a test in `tests/unit/test_dbt_project.py`
  holds the curtailment model's contract, query, view and grants free of `pv_actual_mw`.
- No reader grant. dbt's `grants` config was the intended route for the engine job's reader, but no role exists for a model platform job,
  and `pgdt_engine` (migrate_080) is the production estimate's login, whose reads are pinned to what that code reads. `dbt_prod` stays closed to
  every other role (migrate_061; the tests of 062 to 064). The reader's role is an open item (below, step 3).

## What slice 3 adds (#1147)

- The seed `tepco_edges_raw`: the tracked `artifacts/out/tepco_edges_raw.csv` itself, loaded by dbt from where it is (a second entry of
  `seed-paths`, `../artifacts/out`, with `dbt/.dbtignore` keeping every other file of that folder out), and its properties file
  `dbt/seeds/tepco_edges_raw.yml`: every column loaded as text, with the source and terms of TEPCO Power Grid's flow records in `meta.inputs`.
  The engine and dbt read the same file, so there is no copy to keep in step.
- `substation_load_tokyo_line_endpoints`, by the folder's rules: line rows only, `equipment_id` built as the production engine builds it
  (`dt/engine/estimate/v6_5/engine.py:321`, folder, file and column position), key `equipment_id`. Its columns are the ones the production
  engine reads from the file (the label, the metering station, the far end and whether it matched), under the engine file's names since
  #1330 (below, "The engine's input schema").
- No grant and no migration: a seed is a relation dbt writes in its own target's schema.

## What slice 2c adds (#1304)

- Two seeds, with one properties file `dbt/seeds/engine_input_files.yml`. Every column is loaded as text; readers use the models.
  - `fit_regional_capacity_202409`, by slice 3's pattern: the tracked `artifacts/fit/fit_regional_capacity_202409.csv` itself, loaded in place
    (a third entry of `seed-paths`, `../artifacts/fit`). `dbt/.dbtignore` lets in exactly this file and `tepco_edges_raw.csv`.
  - `area_aggregates`, the file `dbt/seeds/area_aggregates.csv`: the engine columns (`u`, `manu_share`, `hh_per_cap`) of the tracked
    `artifacts/out/national_verdict_v5.csv`, value for value. dbt names a seed after its file, and decision 0026 keeps a version out of every
    new name, table or column. The engine's file cannot be renamed either, since contract C16b admits no new tracked data file. A unit test
    holds every value equal to the engine's file, whose sha256 the golden reference pins.
- `substation_load_pv_registry_size_bands` (row 8, key `utility`) and `substation_load_area_aggregates` (row 26, key `utility`): casts and
  renames of the seeds, loaded as published, so no engine input value changes. Recomputing either from the warehouse is a change of the
  engine's input and stays open (step 6).
- `substation_load_tokyo_duplicate_line_series` (row 25, key `equipment_id`), with its rule written down: a line of utility TEPCO whose
  fiscal-year-2024 hourly series is identical, hour for hour (the same hours, the same `flow_mw`, a missing value equal only to a missing
  value), to the series of another line metered at the same station (`metering_station` of the endpoints model, not empty); in each group of
  identical series every line but the first `equipment_id` in byte order (`collate "C"`) is listed. A series with no value at all is in no
  group. The first build's row count against `engine:data/MANIFEST.json` (step 2) confirms or corrects the rule.
- No elementary test on the three: the project holds at most six (`tests/unit/test_dbt_project.py`), and three more do not fit.
- No grant and no migration.

## What #1434 adds

The three Tokyo circuit tables (rows 22 to 24) are a reading of TEPCO Power Grid's system diagrams, derived from the TEPCO 66 kV topology
package frozen on 2026-10-09 and handed over from the engine's input folder (engine commit `84b97bf`). The reading cannot be rerun, so they
are reference data: a versioned, immutable snapshot. The project lead ruled on 2026-12-21 that they may feed production model runs.

Product: dbt-core model contracts and dbt's `grants` config, over Flyway-managed tables. Pattern: reference data as a versioned, immutable
snapshot in the warehouse (a static dimension keyed by snapshot version), with contracted models on top; not a seed, not a recomputable stage.

- `db/migrate_202612221700_tokyo_circuit_snapshot.sql`, which Flyway applies: three empty tables, `public_data.tokyo_circuit_members`,
  `tokyo_circuit_grades` and `tokyo_circuit_connections`, each with its engine file's columns as `substation_load.schemas` declares them, then
  `snapshot_version` (beginning with the ISO date of the freeze, so the greatest in byte order is the latest) and `manifest_sha256` (the
  handover manifest's). SELECT for `pgdt_transform` alone; catalogue rows that are not public. They are in `public_data`, not in a schema of their own,
  because `pgdt_migrator` cannot create a schema (#1453); dbt declares them as the source `reference`, whose description records the
  snapshot's known limits.
- Three models by the folder's rules, each the latest snapshot's rows with its engine file's columns. Keys: `(busbar, circuit, substation)`,
  `(busbar, circuit)` and every column of the connections (a circuit may have more than one connections row, which the engine requires to
  agree). Each is granted to `pgdt_engine` alone, on the prod target only (`grants: {select: [...]}` in the properties file); the grant
  takes effect once the reader's route of step 4 gives that login `USAGE` on `dbt_prod`.
- No row is in the repository: the diagrams' publisher forbids reproduction. The tests use three invented rows per table in DuckDB.
- Until the Lead loads the snapshot, the three views build on the empty tables and pass their contracts, and their not-empty tests fail: the
  engine must not run without the circuits.

## Inputs from the warehouse (#1205)

`dt/registry/model_inputs.py` turns the models into the folder the engine reads: `python -m dt model-inputs export --out DIR` by hand,
the callable `dt.registry.model_inputs:main` as a DAG's task (no new `__main__` guard, the entry-point hook).
It reads the model list, each model's file, key and contract columns from `_substation_load__models.yml`, and the schema from
`vars.target_schemas.prod`; it runs one query per model, `ORDER BY` its key, since a view has no row order (`docs/DATA_CONTRACT.md` §7), and
one per area for `line_flows`, `WHERE utility = %s` in the engine's area order. Each frame is checked with the engine's own schema
(`substation_load.schemas`) before it is written; a model that fails is reported and not written, never changed to fit. Each file gets a
SHA-256 of its rows in a canonical CSV form (the module's docstring), streamed as the rows arrive, and `content_hash` reads any copy back to
the same hash. `MANIFEST.json` in the folder lists each file's model, key, row count and hash, the git commit, and every engine input not
exported with its reason. The engine's package does not change.

Every built model passes the engine's schema (`tests/unit/test_model_inputs.py` holds it), and since #1434 every one of the 26 input files
has its model, so none is listed as not built.

## The engine's input schema (#1330)

Rows 10 and 21 failed the engine's schema (`substation_load.schemas`) by their column names only; no value was wrong, and the models were
fixed, not the schema.

| row | the model returned | the engine's schema checks | fix |
|---|---|---|---|
| 10 | `utility, ts, pv_curtail_mw` | `utility, hour, pv_curtail_mw` | `ts` is returned as `hour`; the key is `(utility, hour)`. Every half-hour stays |
| 21 | `equipment_id, label, metering_station, metering_station_kind, line_name, far_station, far_station_matched` | `equipment_id, header, metering_station, is_line, far_end, far_end_resolved` | `label` as `header`, `far_station` as `far_end`, `far_station_matched` as `far_end_resolved`, the seed's `is_line` added (true on every row); the two columns the engine never reads are dropped |

The curtailment's grain needed no new rule: the engine puts the series on its FY2024 hour grid (`substation_load.pv.area_profile` through
`inputs.hourly`), which keeps the row at the start of each hour and leaves out the half past, as the production engine's join on the hour
start does (`dt/engine/estimate/v6_5/engine.py:259`). Taking the half-hour mean instead would change the engine's input and stays the
estimation owner's decision (step 6).

The DAG slice (phase 2d) calls the export in the calibration and batch-inference DAGs and logs `MANIFEST.json` to the MLflow run, so each
run records the hash of each of its inputs; a release run logs the folder itself.

## Period and vintage against `engine:INPUTS.md`

| input | engine's file | warehouse | verdict |
|---|---|---|---|
| line flows | FY2024, extracted from the snapshot of 2026-09-15 | FY2024 of the estimating side's view, every area; the view keeps FY2024 by rule (`db/migrate_041_flow_truth_year.sql:185`) and maps Kyushu's spill rows (§7 of `docs/DATA_CONTRACT.md`) | **Chubu differs.** The Chubu reload of 2026-10-13 (load batch 46) brought 109 backbone line devices into the flow records, and migrate_068 (2026-11-28) holds 10 of them out of the input (`db/migrate_068_hold_chubu_backbone_lines.sql:4`). The warehouse's Chubu lines are therefore not the engine's file. Any other reload after 2026-09-15 differs the same way; the row count per area against `engine:data/MANIFEST.json` settles it on the first build |
| residential and commercial PV cells | "status at the end of September 2024" (`engine:INPUTS.md:209`) | the catalogue records the FIT municipal data month as September 2025 (`dbt/models/sources.yml:157`) and the facility file as saved 9 June 2026 (`dbt/models/sources.yml:176`); only data month 202509 of the municipal sheet is loaded (`dbt/models/sources_inputs.yml:111`) | **Mismatch on paper.** Either the engine's note or the catalogue is wrong about the snapshot's cell layers. `select distinct data_month from public_data.fit_b_city` decides the warehouse side; if it is 202509, the cells are a year newer than the area size bands (row 8, September 2024), which the visible share mixes with them |
| PV size bands by area | September 2024 | `public_data.fit_area_pv` holds quarter-ends from 2017-06 to 2026-03 (`db/migrate_043_fit_area_pv.sql:3`) | the same quarter exists; the model must pin `snapshot_end = 2024-09-30` |
| population census | 2020, T001140 | 2020, T001140 (`dt/ingest/ingest_census_mesh_national.py:2`) | matches |
| economic census | 2021 Economic Census for Business Activity | e-Stat T000918; the loader records no survey year (`dt/ingest/ingest_econ_mesh_national.py:2`) | year to confirm on e-Stat's table page before the model is built |
| capacity tables | editions of 30 April to 3 July 2026 | the catalogue records list editions in the same range (`dbt/models/sources.yml:13`) | matches; Tokyo's `sec_kv` provenance caution (`engine:INPUTS.md:53`) holds for both |
| area PV potential | FY2024 | `pv_regional_gen` FY2024, reproduced byte for byte by its generator (`dt/foundation/pv_potential.py`, its docstring) | matches |
| area PV curtailment | two fiscal years (`engine:INPUTS.md:167`) | `pv1_national.py` reads half-hourly values from the same table and averages them to the hour (`dt/foundation/pv1_national.py:143`), and the production engine joins on the hour start only (`dt/engine/estimate/v6_5/engine.py:259`) | **The hour-start value, by the engine.** The model holds every half-hour; the engine's hour grid keeps the hour-start row (`packages/substation-load/src/substation_load/pv.py:32`), as the production engine does. The half-hour mean (as pv1) would be a change of the engine's input (step 6). A view of `utility, ts, pv_curtail_mw` would also enforce decision 0006 by the database: the engine could no longer read `pv_actual_mw` (`docs/MODEL_CARD.md:73`) |
| areas | ten | ten in every input above; FY2024 flows are published by all ten (`dbt/models/sources.yml:109`) | matches |

## For the Lead

Host and decision steps, in order:

1. **First build on the development target**, and its timing: `dbt build --select path:models/engine_inputs` with the dev login (dbt/README.md),
   once slice 2's migration is applied (step 3), so the four slice-2 models build too.
   The five tests of `substation_load_line_flows` each scan every row of the flow records, since a read of the estimation input cannot prune
   partitions (`docs/DATA_CONTRACT.md` §5.2), and the DAG `pgdt_dbt` will run them after every flow load
   (`source:public_data.flow_estimation_input+`). If the five scans are too slow under the 15-minute statement timeout, the model becomes an
   incremental table by fiscal year; that is a follow-up, not this slice.
2. **Row counts against the engine's manifest**, per model and per area for `line_flows`, to settle the vintage rows above.
3. **Apply slice 2's migration** before the next build of the prod target: `db/migrate_202612151030_dbt_engine_inputs.sql`, through Flyway.
   Until then the four slice-2 models fail every build of the prod target.
4. **The reader's role, and its route.** The engine's job reads `dbt_prod`, which is closed to every other role. No database role exists for
   a model platform job; `pgdt_engine` is the production estimate's login and reads only what that code reads (migrate_080). Once the role
   exists, the route is a choice between the existing pattern (a view per model owned by Platform with the readers' grants, migrate_062
   onward) and dbt's own `grants` config on the folder (`+grants: {select: [<role>]}` in `dbt/dbt_project.yml`, for the prod target only),
   which needs one migration for `USAGE` on `dbt_prod`.
5. **Grants for the next models**, as slice 2 did (a `select_by_migration` line in `dbt/grants.yml`, its declaration in
   `dbt/models/sources_inputs.yml`, its line deleted from `governance/undeclared_tables_baseline.txt`, and a migration):
   `public_data.fit_area_pv` (row 8); two views of `validation` for the calibration truth, TEPCO only (rows 27 and 28, the pattern of
   `canonical.v_station_key_master` in `dbt/grants.yml`).
6. **Decisions that are not the platform's:** whether row 8 is recomputed from `public_data.fit_area_pv`, and with it the
   municipality-to-area map as a seed or a table; the station-name rule of row 27; whether row 10 moves from the hour-start value the engine
   keeps today to the half-hour mean; and whether `area_aggregates` (row 26) is recomputed from the census tables and
   `canonical.haihen_roster` (a change of the engine's input, for the estimation owner). Slice 2c loads rows 8 and 26 as published until then.

7. **Slices 3 and 2c on a host**: `dbt seed --select tepco_edges_raw`, then `dbt build --select tepco_edges_raw+`; and
   `dbt seed --select fit_regional_capacity_202409 area_aggregates`, then `dbt build --select path:models/engine_inputs`, with the dev
   login first (step 1). On the prod target the same steps are a manual run of the Airflow DAG `pgdt_dbt`, the prod target's only caller,
   whose `dbt build` loads every seed before the models that read it.

8. **The circuit snapshot (#1434)**: once Flyway has applied `db/migrate_202612221700_tokyo_circuit_snapshot.sql`, load the three tables
   from the handover's Parquet files, each row with its `snapshot_version` and `manifest_sha256`, then `dbt build --select
   substation_load_tokyo_circuit_members substation_load_tokyo_circuit_grades substation_load_tokyo_circuit_connections` and the export
   (`python -m dt model-inputs export`), which should report 26 of 26 files exported. The diagrams' publisher forbids reproduction
   (`governance/data_files.py:107`): the rows go into the warehouse and nowhere else.
