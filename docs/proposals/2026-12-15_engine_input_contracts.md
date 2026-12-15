# The substation load engine's inputs as dbt models with enforced contracts (design note)

Data platform, 2026-12-15. The project lead approved an MLflow-centred model platform on 2026-12-15; its first model is the manuscript's engine
as its clean-room repository, SubstationLoadEngine, implements it. That engine reads its inputs from Parquet files written once from the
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

"Built" says whether this slice adds the model. A model is built only where dbt's role already reads its source (`dbt/grants.yml`): a model
whose source is not granted would fail every full build of the prod target until its migration is applied, so those are listed for the Lead
(below) instead.

| # | engine file | class | warehouse relation | transformation, or loader and public source | built | evidence |
|---|---|---|---|---|---|---|
| 1 | `capacity_tables.parquet` | a | `canonical.haihen_roster` | columns `utility, official_code, name, pri_kv, sec_kv, equip_mw, opcap_mw`, numerics cast to float8 | no: no dbt grant | `engine:tools/extract_inputs.py:103`; `dt/foundation/build_canonical_roster.py:239`; `db/migrate_080_engine_role.sql:125`; `governance/undeclared_tables_baseline.txt:22` |
| 2 | `substation_locations.parquet` | a | `<estimates>.substation_master` where `node_type = 'haihen'` | projection and casts | **yes**: `substation_load_substation_locations` | `engine:tools/extract_inputs.py:113`; `dbt/models/sources_inputs.yml:324`; `dbt/models/substation_mesh.sql:23`; `dbt/grants.yml:57` |
| 3 | `grid_cells.parquet` | a | `canonical.mesh_substation_allocation` | `mesh_code` text to bigint; `utility` | **yes**: `substation_load_grid_cells` | `engine:tools/extract_inputs.py:124`; `dbt/models/sources.yml:8`, key at `:11`; `dbt/grants.yml:27` |
| 4 | `population_census_cells.parquet` | a | `public_data.census_mesh_1km` | `mesh_1km` to `mesh_code` bigint, `households` to float8 | **yes**: `substation_load_population_census_cells` | `engine:tools/extract_inputs.py:130`; `dbt/models/sources_inputs.yml:127`; `dt/ingest/ingest_census_mesh_national.py:2`; `dbt/grants.yml:70` |
| 5 | `economic_census_cells.parquet` | a | `public_data.econ_census_mesh_1km` | `mesh_1km, emp_total, emp_manu, estab_total` to `mesh_code, employees, manufacturing_employees, establishments` | no: no dbt grant | `engine:tools/extract_inputs.py:135`; `dt/ingest/ingest_econ_mesh_national.py:76`; `db/migrate_080_engine_role.sql:121`; `governance/undeclared_tables_baseline.txt:65` |
| 6 | `pv_capacity_residential_cells.parquet` | a | dbt model `pv_mesh_1km` (`public_data.pv_mesh_1km` is a view over it) | `mesh_1km, pv_res_kw` to `mesh_code, pv_kw` | **yes**: `substation_load_pv_capacity_residential_cells` | `engine:tools/extract_inputs.py:146`; `dbt/models/pv_mesh_1km.sql`; `dbt/models/sources.yml:152` |
| 7 | `pv_capacity_commercial_cells.parquet` | a | `public_data.pv_com_mesh_1km` | `mesh_1km, pv_com_kw` to `mesh_code, pv_kw` | **yes**: `substation_load_pv_capacity_commercial_cells` | `engine:tools/extract_inputs.py:152`; `dbt/models/sources.yml:171`; `dbt/grants.yml:30` |
| 8 | `pv_registry_size_bands.parquet` | b | `public_data.fit_area_pv` (Table B, quarter ending 2024-09-30) | installed new plus transferred capacity, AC, by municipality and band, summed to the four bands and to the utility area by a municipality-to-area map that is not a warehouse table (it is code in `dt/foundation/build_fit_regional.py`). Today the engine's file is the tracked CSV `artifacts/fit/fit_regional_capacity_202409.csv`, which has no generator | no | `engine:tools/extract_inputs.py:160`; `dt/foundation/build_fit_regional.py:1`; `db/migrate_043_fit_area_pv.sql:35`; `docs/MODEL_CARD.md:71`; `governance/undeclared_tables_baseline.txt:66` |
| 9 | `area_pv_potential.parquet` | b | `<estimates>.pv_regional_gen` | FY2024 rows; `ts` to the naive Japan-time hour | no: no dbt grant | `engine:tools/extract_inputs.py:169`; `dt/foundation/compute_pv_regional_fy2024.py:2`; `db/migrate_080_engine_role.sql:117`; `governance/undeclared_tables_baseline.txt:50` |
| 10 | `area_pv_curtailment.parquet` | b | `public_data.pv_curtailment_fy2024`, column `pv_curtail_mw` only (decision 0006) | `ts` to the naive hour, and a grain decision (below, "Period and vintage") | no: no dbt grant | `engine:tools/extract_inputs.py:175`; `docs/MODEL_CARD.md:73`; `dt/foundation/pv1_national.py:143`; `db/migrate_080_engine_role.sql:119`; `governance/undeclared_tables_baseline.txt:88` |
| 11 to 20 | `line_flows/<AREA>.parquet`, ten files | b | `public_data.flow_estimation_input` | `equipment_type = 'line'`, `fiscal_year = 2024`; `ts` to the naive Japan-time hour; `flow_mw` numeric to float8. One model for the ten files: the area is the column `utility` | **yes**: `substation_load_line_flows` | `engine:tools/extract_inputs.py:183`; `db/migrate_041_flow_truth_year.sql:185`; `db/migrate_002_flow_measured.sql:10`; `dbt/models/sources.yml:85`; `dbt/grants.yml:53` |
| 21 | `tokyo_line_endpoints.parquet` | c | none | a loader of the tracked `artifacts/out/tepco_edges_raw.csv` (the decoded column labels of TEPCO Power Grid's system-record workbooks, https://www.tepco.co.jp/pg/consignment/system/): a dbt seed, as `dbt/seeds/source_catalog.csv` is, with `equipment_id` built as the extractor builds it | no | `engine:tools/extract_inputs.py:203`; `docs/MODEL_CARD.md:68`; `governance/data_files.py:64` |
| 22 | `tokyo_circuit_members.parquet` | c | none | a loader of the reading of TEPCO Power Grid's system diagrams (same page, 13 regional sheets); the reading is outside this repository | no | `engine:tools/extract_inputs.py:215`; `engine:INPUTS.md:134` |
| 23 | `tokyo_circuit_grades.parquet` | c | none | as row 22 | no | `engine:tools/extract_inputs.py:222` |
| 24 | `tokyo_circuit_connections.parquet` | c | none | as row 22 | no | `engine:tools/extract_inputs.py:225` |
| 25 | `tokyo_duplicate_line_series.parquet` | c | none | derived from the published hourly series (repeats of another series at the same station); a dbt model over row 11's model could compute it once its rule is written down, otherwise a seed of the list | no | `engine:tools/extract_inputs.py:231`; `engine:INPUTS.md:151` |
| 26 | `area_aggregates.parquet` | b | `public_data.census_mesh_1km`, `public_data.econ_census_mesh_1km`, `canonical.haihen_roster` | per area: manufacturing employees over employees, households over listed capacity. Not reproducible to the engine's file: its values were formed with another capacity list and differ by up to 6 % in households per MW (`engine:INPUTS.md:244`); today the source is the tracked `artifacts/out/national_verdict_v5.csv` | no | `engine:tools/extract_inputs.py:236`; `governance/data_files.py:68` |
| 27 | `tokyo_transformer_flows.parquet` (truth) | b | `validation.flow_lt_truth` (TEPCO, FY2024, transformers) | station names normalized as the snapshot's `station_norm`, whose rule has to be named first (`dt/core/naming.py` holds `norm2`); calibration-area truth, read only by calibrate and evaluate | no: `validation` is closed to dbt | `engine:tools/extract_inputs.py:244`; `docs/DATA_CONTRACT.md:82`; `dbt/grants.yml:175` |
| 28 | `tokyo_truth_name_map.parquet` (truth) | b | `validation.station_key_map` where `kind = 'truth'` and `utility = 'TEPCO'` | `src_name, key` to `station_name, substation`, distinct | no: `validation` is closed to dbt | `engine:tools/extract_inputs.py:250`; `dbt/grants.yml:99` (the master rows' view, the pattern to copy) |

**Counts: 7 (a), 16 (b), 5 (c).** This slice builds 6 models, which stand for 15 of the 28 files (rows 2, 3, 4, 6, 7 and 11 to 20).

The warehouse holds TEPCO topology tables (`public_data.tepco_topo_edge`, `tepco_tier1_assembly`, `tepco_pdf_edge_candidate`;
`governance/undeclared_tables_baseline.txt:90`); none of them is declared, and none is shown to hold rows 21 to 25, so those stay (c).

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

How the engine reads them is the model platform's next slice: one query per model, `ORDER BY` the key the extractor sorted by
(`engine:tools/extract_inputs.py`), since a view has no row order (`docs/DATA_CONTRACT.md` §7); `line_flows` filtered by `utility`.

## Period and vintage against `engine:INPUTS.md`

| input | engine's file | warehouse | verdict |
|---|---|---|---|
| line flows | FY2024, extracted from the snapshot of 2026-09-15 | FY2024 of the estimating side's view, every area; the view keeps FY2024 by rule (`db/migrate_041_flow_truth_year.sql:185`) and maps Kyushu's spill rows (§7 of `docs/DATA_CONTRACT.md`) | **Chubu differs.** The Chubu reload of 2026-10-13 (load batch 46) brought 109 backbone line devices into the flow records, and migrate_068 (2026-11-28) holds 10 of them out of the input (`db/migrate_068_hold_chubu_backbone_lines.sql:4`). The warehouse's Chubu lines are therefore not the engine's file. Any other reload after 2026-09-15 differs the same way; the row count per area against `engine:data/MANIFEST.json` settles it on the first build |
| residential and commercial PV cells | "status at the end of September 2024" (`engine:INPUTS.md:209`) | the catalogue records the FIT municipal data month as September 2025 (`dbt/models/sources.yml:157`) and the facility file as saved 9 June 2026 (`dbt/models/sources.yml:176`); only data month 202509 of the municipal sheet is loaded (`dbt/models/sources_inputs.yml:111`) | **Mismatch on paper.** Either the engine's note or the catalogue is wrong about the snapshot's cell layers. `select distinct data_month from public_data.fit_b_city` decides the warehouse side; if it is 202509, the cells are a year newer than the area size bands (row 8, September 2024), which the visible share mixes with them |
| PV size bands by area | September 2024 | `public_data.fit_area_pv` holds quarter-ends from 2017-06 to 2026-03 (`db/migrate_043_fit_area_pv.sql:3`) | the same quarter exists; the model must pin `snapshot_end = 2024-09-30` |
| population census | 2020, T001140 | 2020, T001140 (`dt/ingest/ingest_census_mesh_national.py:2`) | matches |
| economic census | 2021 Economic Census for Business Activity | e-Stat T000918; the loader records no survey year (`dt/ingest/ingest_econ_mesh_national.py:2`) | year to confirm on e-Stat's table page before the model is built |
| capacity tables | editions of 30 April to 3 July 2026 | the catalogue records list editions in the same range (`dbt/models/sources.yml:13`) | matches; Tokyo's `sec_kv` provenance caution (`engine:INPUTS.md:53`) holds for both |
| area PV potential | FY2024 | `pv_regional_gen` FY2024, reproduced byte for byte by its generator (`dt/foundation/compute_pv_regional_fy2024.py:21`) | matches |
| area PV curtailment | two fiscal years (`engine:INPUTS.md:167`) | `pv1_national.py` reads half-hourly values from the same table and averages them to the hour (`dt/foundation/pv1_national.py:143`), and the production engine joins on the hour start only (`dt/engine/estimate/v6_5/engine.py:259`) | **Grain undecided.** The engine's file may hold two rows per hour, of which the engine keeps the first (`engine:substation_load/inputs.py:78`). The contract needs one rule: the hour-start value (as the production engine) or the half-hour mean (as pv1). A view of `utility, ts, pv_curtail_mw` would also enforce decision 0006 by the database: the engine could no longer read `pv_actual_mw` (`docs/MODEL_CARD.md:73`) |
| areas | ten | ten in every input above; FY2024 flows are published by all ten (`dbt/models/sources.yml:109`) | matches |

## For the Lead

Host and decision steps, in order:

1. **First build on the development target**, and its timing: `dbt build --select path:models/engine_inputs` with the dev login (dbt/README.md).
   The five tests of `substation_load_line_flows` each scan every row of the flow records, since a read of the estimation input cannot prune
   partitions (`docs/DATA_CONTRACT.md` §5.2), and the DAG `pgdt_dbt` will run them after every flow load
   (`source:public_data.flow_estimation_input+`). If the five scans are too slow under the 15-minute statement timeout, the model becomes an
   incremental table by fiscal year; that is a follow-up, not this slice.
2. **Row counts against the engine's manifest**, per model and per area for `line_flows`, to settle the vintage rows above.
3. **The reader's route.** The engine's job reads `dbt_prod`, which is closed to every other role. The existing pattern is a view per model
   owned by Platform with the readers' grants (migrate_062 onward); dbt's own `grants` config with one migration for `USAGE` on `dbt_prod` is
   the alternative. Either is a migration this slice does not write.
4. **Grants for the next models** (each a `select_by_migration` line in `dbt/grants.yml`, its declaration in `dbt/models/sources_inputs.yml`,
   its line deleted from `governance/undeclared_tables_baseline.txt`, and a migration): `canonical.haihen_roster` (row 1, and row 26),
   `public_data.econ_census_mesh_1km` (rows 5 and 26), `<estimates>.pv_regional_gen` (row 9), `public_data.fit_area_pv` (row 8);
   a column view of `public_data.pv_curtailment_fy2024` without `pv_actual_mw` (row 10, `views_by_migration`); two views of `validation` for
   the calibration truth, TEPCO only (rows 27 and 28, the pattern of `canonical.v_station_key_master`, `dbt/grants.yml:101`).
5. **Decisions that are not the platform's:** the municipality-to-area map of row 8 as a seed or a table; the station-name rule of row 27;
   the curtailment grain of row 10; and whether `area_aggregates` is recomputed from the warehouse (a change of the engine's input, for the
   estimation owner) or loaded as published.

Missing inputs, not loaded in this slice: rows 21 to 25, the five Tokyo system-record tables. The circuit tables come from a reading of
TEPCO Power Grid's system diagrams, whose publisher forbids reproduction (`governance/data_files.py:107`), so a loader needs the licence
question answered before the tables enter a served warehouse.
