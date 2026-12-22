# The data tests that take over contracts

Each test here holds a contract as a dbt singular test on sources, under the contract's id (`c35_*` is contract C35): a row returned is a
predicate that does not hold. The gates workflow's database job runs them beside the contracts of `governance/check_contracts.py`, on the same
database, as `dbt test --target ci --select path:tests/contracts` (RUNBOOK, "dbt's tests beside the contracts"). Every night the Airflow DAG
`pgdt_verify` runs the same selection on production, read only, beside the runner, as `dbt test --target prod` (its task `dbt_contracts`), so a
test added here is checked in both places with no list to update. A contract and the tests that take
it over give their verdicts in the same CI run; once both verdicts are seen to agree, the contract leaves the runner and the tests are its only form.

The tests read sources, never `ref()`: the ci target builds nothing, so its schema holds no model.

## C35: the area-weighted PV roll-up on the 500 m grid

The area-weighted PV roll-up on the 500 m grid (migrate_031, IWA-154, decision 0019 phase 1) conserves capacity, loses no station, and moves
nothing for a mesh that lies wholly in the station the old allocation chose. It is a comparison only: `canonical.substation_pv` is unchanged and no
estimate reads the grid relations. The tests recompute the totals from the cells and the roll-up themselves, so a report that disagrees with them
fails. The thresholds: 1e-6 of the larger side and of 1 kW at least for the three conservations, and 1e-3 kW absolute for the class that must move
nothing (a tolerance relative to the national total would hide a planted 5 kW). C35 is not in `governance/check_contracts.py`.

| what holds | test file | fails (returns a row) when |
|---|---|---|
| the four report totals C35 is judged by are there, once each | `c35_report_has_the_totals_it_is_judged_by.sql` | an item of `uncovered_cells`, `mesh_1km_total`, `no_registry_child`, `raw_area_border_loss` in `grid.pv_rollup_report` has `count(*) <> 1`, or a null `pv_res_kw` or `pv_com_kw` |
| the equal split conserves capacity | `c35_split_conserves_capacity.sql` | per side, `mesh_1km_total - no_registry_child` is null, or `abs(that - sum(grid.pv_capacity_cell)) > 1e-6 * greatest(abs(that), abs(sum), 1)` |
| the normalised roll-up conserves capacity | `c35_rollup_conserves_capacity.sql` | per side, `sum(grid.pv_capacity_cell) - uncovered_cells` is null, or `abs(that - sum(grid.substation_pv_area_weighted)) > 1e-6 * greatest(abs(that), abs(sum), 1)` |
| the movement classes are the whole | `c35_movement_classes_are_the_whole.sql` | per side, `abs(sum(grid.pv_capacity_cell) - sum(grid.pv_rollup_movement)) > 1e-6 * greatest(abs(a), abs(b), 1)` |
| no station with PV is lost | `c35_no_station_with_pv_is_lost.sql` | a row of `canonical.substation_pv` with `coalesce(pv_total_kw, 0) > 0` has no row of `grid.substation_pv_area_weighted` with the same `utility` and `station_id` and `pv_total_kw > 0` |
| the class wholly inside the allocated station is not empty | `c35_inside_allocated_station_class_is_not_empty.sql` | over the class `not straddling: every child cell lies wholly in the old station`, `coalesce(sum(meshes), 0) <= 0` |
| that class moves nothing | `c35_inside_allocated_station_moves_nothing.sql` | over that class, `coalesce(sum(abs(pv_res_moved) + abs(pv_com_moved)), 0) > 1e-3` (kW, absolute) |
| PENDING until migrate_031 | every test, through `pgdt_pending_until` in `macros/contract_gates.sql` | never while none of migrate_031's four grid relations exists (no row, and the log says PENDING); a row per missing relation when some exist and others do not |

The raw-area border loss (`raw_area_border_loss`) and the capacity moved by class (`grid.pv_rollup_movement`) are diagnostics, not predicates: the
report test requires the border loss's row, and no test bounds either.

- **PENDING** is told by the catalogue, not by `metadata.schema_migrations`, which `dbt_runner` cannot read: the tests ask whether the four
  relations migrate_031 created (`grid.pv_capacity_cell`, `grid.substation_pv_area_weighted`, `grid.pv_rollup_report`,
  `grid.pv_rollup_movement`) exist, through `adapter.get_relation`. All four there: the tests run. None: PENDING. Some: the tests fail and name
  the missing ones.
- **A report total held twice** fails the report test. `grid.pv_rollup_report` is a view over the model `pv_rollup_report`, whose key is unique by
  its own test, so this cannot happen without another test failing too.

## C36: the grid feature tables

The grid feature tables (migrate_032, IWA-154, grid step 2) put the public covariates on the 500 m cell, each row labelled with where its value came from
(`native_resolution`, `derivation`). They are feature tables only: nothing reads them. The tests check that each table holds the pair its source implies, that no
weighted mean is undefined, that the census totals equal the 1 km table's (recomputed from the tables, not read from the loader's report), that the climate values
are exactly the parent's, that land use and dwellings are not doubled, and that the loader's report equals the tables. The thresholds: 1e-6 of the 1 km sum and of 1
at least for the census totals, 1e-9 for the land-use classes against `n100`, a bound of 0 rows for an undefined weighted mean, at most 25 cells of 100 m and at
most 4 cells of 250 m per 500 m cell. C36 is not in `governance/check_contracts.py`.

| what holds | test file | fails (returns a row) when |
|---|---|---|
| every table holds the provenance pair its source implies | `c36_feature_tables_carry_their_provenance.sql` | per table, it has zero rows, or any row whose `(native_resolution, derivation)` is not 250m/nested_sum (dwelling), 100m/nested_sum (landuse), 1km/equal_split (census) or 1km/replicated (climate) |
| no weighted mean is undefined | `c36_no_undefined_weighted_mean.sql` | the rows with derivation `undefined_zero_weight` over the four tables are more than the bound 0 |
| the census conserves the 1 km totals | `c36_census_conserves_the_1km_totals.sql` | per measure (population, households), `abs(500 m sum - 1 km sum) > 1e-6 * greatest(1 km sum, 1)`, the 1 km sum over the meshes with a child in `grid.cell_500m` (`left(mesh_code, 8)`) |
| the climate copies the parent | `c36_climate_copies_the_parent.sql` | a 500 m row has any of the five values `IS DISTINCT FROM` its 1 km parent's `::float8` |
| land use is not doubled | `c36_landuse_is_not_doubled.sql` | `n100 > 25`, or `n100 <> n_source_cells`, or `abs(sum of the 12 classes - n100) > 1e-9` |
| a dwelling cell has at most four source cells | `c36_dwelling_has_at_most_four_source_cells.sql` | `n_source_cells > 4` |
| the loader's report equals the tables | `c36_loader_report_equals_the_tables.sql` | per table, the report row `rows_<dwelling\|landuse\|census\|climate>` is missing, or its `trunc(value)` is unequal to the table's row count |
| PENDING until migrate_032 is applied and the loader has run | every test, through `pgdt_pending_until` in `macros/contract_gates.sql` | never while none of migrate_032's five relations exists, or while `grid.feature_report` does not hold exactly one `'loaded'` row (no row, and the log says PENDING); a row per missing relation when some exist and others do not |

- **PENDING** has two parts. The catalogue tells whether the migration is applied: the five relations migrate_032 created (`grid.feature_dwelling_500m`,
  `feature_landuse_500m`, `feature_census_500m`, `feature_climate_500m`, `feature_report`) are looked for through `adapter.get_relation`. The migration makes
  them empty, so the gate also runs a readiness query at execute time, `select 1 from grid.feature_report where item = 'loaded' having count(*) = 1`: the loader
  (`dt/grid/features.py --apply`) writes that row last.

## C2: the FY2024 fill rate

The FY2024 power flows of the estimation input are complete enough to estimate from. Per area, the fill rate is the rows over the devices times the
hours, as a percentage rounded to one decimal. It is at least 99.5 in all ten areas. The test reads `public_data.flow_estimation_input` once, into one
hash aggregate in which each row counts once under its device and once under its hour (no `count(DISTINCT)`, which sorts per area and spilled on
ESI). Its counts are the rows, the distinct non-null devices and the distinct non-null hours of fiscal year 2024, the counts the runner's C2 took from
the same kind of read. C2 is not in `governance/check_contracts.py`: this test is its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| every area is at or above the floor, and the areas are ten | `c02_fy2024_fill_rate_is_at_least_99_5_in_ten_areas.sql` | an area has `round(100.0 * rows / (devices * hours), 1) < 99.5`, or a rate that cannot be computed (no device or no hour), or the areas with FY2024 rows are not 10 |

## C4: T1 stations against the station features

C4 holds that the T1 stations of the decision layer are no more than the rows of `canonical.station_features` with `product = 'v5_blind'`. The T1
stations are the distinct `node_id` of `canonical.demand` with `valid_tier = 'T1_measured'`, read through the view `canonical.v_demand_tier`
(migrate_083, `node_id` and `valid_tier` of every row). dbt's role reads the tier since #727 made the validation firewall a research rule. C4 is not in
`governance/check_contracts.py`: this test is its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| T1 stations ≤ station features | `c04_t1_stations_are_no_more_than_the_station_features.sql` | the distinct `node_id` of `source('canonical_tier', 'v_demand_tier')` with `valid_tier = 'T1_measured'` are more than the rows of `source('canonical_inputs', 'station_features')` with `product = 'v5_blind'` |

## C8: no retired table has come back

Four retired relations stay gone: `utility_flow` in the schema of `source('public_data', 'flow_estimation_input')`, and `estimated_demand_caplf`,
`estimated_demand_fy2024_wls` and `estimated_demand_fy2024_old` in the schema of `source('estimates', 'estimated_demand_fy2024')`. Each is named with
its schema: the first version named none and raised a false alarm on a table of the same name in another schema (2026-07-20). migrate_008 took
`estimated_demand` off the list, since the year-agnostic estimate table reuses that name (C10, below). The test reads the system catalogue, which needs
no grant. C8 is not in `governance/check_contracts.py`: this test is its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| no retired table is back | `c08_no_retired_table_has_come_back.sql` | a relation of any `relkind` exists in `pg_class` under one of the four retired names in its schema |

## C10: the estimate table does not depend on the fiscal year

The estimate table, `estimated_demand`, is the year-agnostic table behind the declared view `estimated_demand_fy2024` (migrate_008). It is partitioned
by utility, and its hour is a `timestamptz`, so no year is baked into a table's name again. The tests read the system catalogue, which needs no grant on
the table. dbt's role is granted the declared view, not the table, so the table is not a declared source. The tests take its schema from the view, as
the source `estimates` declares it, and write the table's name. C10 is not in `governance/check_contracts.py`: these two tests are its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| the table is partitioned by utility | `c10_estimate_table_is_partitioned_by_utility.sql` | the table is missing, its `relkind` is not `'p'`, or `pg_get_partkeydef` does not name `utility` |
| its hour is a timestamp with time zone | `c10_estimate_ts_is_timestamptz.sql` | the table or its column `ts` is missing, or the column's type is not `timestamptz` |

## C14: the station-count ladder

The station-count ladder of `docs/DATA_CONTRACT.md` §2 keeps its order. The register's distribution substations are at least the stations the
estimate holds, and those are at least the stations of the decision layer, which are the T1, T2 and T3 stations together.

| what holds | test file | fails (returns a row) when |
|---|---|---|
| register ≥ estimate ≥ decision layer = T1 + T2 + T3 | `c14_register_holds_the_estimate_holds_the_decision_layer.sql` | not `register >= estimate >= decision_layer = tiered`, with `register` the rows of `source('estimates', 'substation_master')` with `node_type = 'haihen'`, `estimate` the distinct `utility \|\| ':' \|\| station_id` of `source('estimates', 'estimated_demand_fy2024')`, `decision_layer` the distinct `node_id` of `canonical.v_demand_values`, and `tiered` the distinct `node_id` of `canonical.v_demand_tier` with `valid_tier` in `T1_measured`, `T2_aggregate`, `T3_proxy` |

One part of C14 has no test here, so the runner's C14 holds it alone:

- **No station is dropped for an empty name key.** The runner normalises the names in Python (`governance/empty_keys.py`). It compares the empty keys
  with the ratchet ledger `governance/empty_key_ledger.txt`; the faults the check must catch are planted in `tests/unit/test_empty_keys.py`.
  Neither the normalisation nor the ledger is a source.

## C21: where the provenance lives

The code that made each published run is somewhere the project holds: this repository, the archived history from before the re-root of 2026-12-04
(decision 0056), or the debt ledger of runs whose code exists nowhere. The check has two halves. This test is the warehouse half: it reads the view
`canonical.v_published_run_commit` (migrate_089: `run_id` and `git_commit` of the rows of the run register whose `is_published` is true) and holds it
equal to the committed list `c21_published_run_commits` in `dbt/dbt_project.yml`. The repository half, that each commit of that list resolves in git, is on
`governance/provenance_archive.txt` under this repository's root, or belongs to a run on `governance/provenance_debt.txt`, is
`tests/unit/test_provenance_archive.py`, which reads the same list. A commit is a lowercase hexadecimal object name of 7 to 40 characters: the register
keeps the abbreviated name git printed when the run was made. Inline VALUES rows go through the same predicate first, so a predicate that stops biting
fails the test. C21 is not in `governance/check_contracts.py`: this test and that unit test are its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| the self-test bites | `c21_published_runs_are_the_committed_list_at_a_commit.sql` | on the inline rows, a NULL commit, a name with a letter beyond `f`, one of 6 characters, one in upper case or one of 41 is not one violation, or an abbreviated or a full name is not none |
| every published run names a commit | the same file | a row of `source('canonical_provenance', 'v_published_run_commit')` has a `git_commit` that is NULL or does not match `^[0-9a-f]{7,40}$` |
| the published runs are the committed list | the same file | a published run is not on `var('c21_published_run_commits')` with the same commit, or a run of that list is not published with that commit |
| the test looks at something | the same file | no run is published |

## C28: the publication surface is classified

Whatever dump builds the publication copy decides what leaves the machine, so every base table of canonical and release has a row in the table
catalogue, `metadata.table_catalog`, before it can ship. The test enumerates the tables through `pg_class`, which needs no grant (the information
schema hides a table the role holds no grant on), and reads the catalogue through the view `canonical.v_table_classification` (migrate_084:
`schema_name`, `table_name`, `sensitivity` and `usage` of every row). C28 is not in `governance/check_contracts.py`: this test is its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| every base table of canonical and release is classified | `c28_publication_tables_are_classified.sql` | a relation of `relkind` `'r'` or `'p'` in the schema of `source('canonical_catalog', 'v_table_classification')` or in `release` has no row of that source with its schema and name |

## C30: a measured device with a secondary voltage is a transformer

Only a transformer has two sides, so a secondary voltage on a measured row typed anything else means the type is wrong (decision 0020, the guard for
the Kansai retype). One direction only: a transformer with no secondary voltage is allowed. A device is `(utility, fiscal_year, equipment_id)`. The
test reads the view `canonical.v_flow_secondary_voltage` (migrate_085: `utility`, `fiscal_year`, `equipment_id` and `equipment_type` of the rows of
`public_data.flow_measured` whose `voltage_kv_sec` is not null), so a row with no secondary voltage never reaches it; the migration and
`tests/unit/test_migrate_085.py` pin that filter. Inline VALUES rows go through the same grouping first, as in `strangler_tolerance_selftest.sql`, so a
predicate that stops biting fails the test. C30 is not in `governance/check_contracts.py`: this test is its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| the self-test bites | `c30_a_device_with_a_secondary_voltage_is_a_transformer.sql` | on the inline rows, a device typed `line` or a NULL type is not one violation, a `transformer` is not none, or three rows that differ by year or utility are not three |
| every device with a secondary voltage is a transformer | the same file | a device of `source('canonical_flow', 'v_flow_secondary_voltage')` has a row with `equipment_type IS DISTINCT FROM 'transformer'` (one row per device) |
| the test looks at something | the same file | fewer than 100 devices of that source carry a secondary voltage |

## C32: the usage of each relation

Decision 0020 records what each relation may be used for in the catalogue's `usage` (migrate_028). Two things hold: what an evaluation-only relation
is built from is evaluation-only or source, and every relation of the validation schema has a usage. Both tests read the system catalogue and
`source('canonical_catalog', 'v_table_classification')`. The runner's C32 passed as PENDING until migrate_028 was applied; the view implies that
migration, so these tests have no PENDING branch. C32 is not in `governance/check_contracts.py`: these two tests are its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| an evaluation-only relation is built from evaluation-only or source relations | `c32_evaluation_only_is_built_from_evaluation_only_or_source.sql` | a relation of `relkind` `'r'`, `'v'`, `'m'` or `'p'` outside `pg_catalog` and `information_schema`, reached from a relation with `usage = 'evaluation_only'` by following view rules (`pg_rewrite`, `pg_depend`) recursively, has no catalogue row with `usage` `evaluation_only` or `source` |
| every validation relation has a usage | `c32_every_validation_relation_has_a_usage.sql` | a relation of `relkind` `'r'`, `'v'`, `'m'` or `'p'` in `validation` has no catalogue row with a non-null `usage` |

## C37: the factorised PV store

The factorised PV store (migrate_033, IWA-154 step b1, decision 0013) splits the owner's area-hour PV series among the stations by their shares. Its
relations carry the owner's fitted values, are catalogued `evaluation_only` and are declared `catalogue_only`, so dbt holds no grant on them. The test
reads the view `canonical.v_pv_weight_check` (migrate_202612221500: `item`, `utility`, `observed` and `n`, one row per check, the runner's SQL moved as
it was, none of the fitted values). Inline VALUES rows go through the same predicates first, so a predicate that stops biting fails the test. The
comparison of the two bases (the stations on one side only, the total variation distance, the correlation) was reported by the runner and never bounded;
it stays queryable in `grid.pv_weight_report`, and no test bounds it.

| what holds | test file | fails (returns a row) when |
|---|---|---|
| the self-test bites | `c37_the_factorised_pv_store_holds.sql` | on the inline rows, a share sum off 1, a caveat count above 0, a sampled gap too large, null or over no area-hour, a stored gap too large, null or missing, or no share sum, is not one violation; two areas off are not two; the good rows, with an area that has no station on one basis, are not none |
| both share bases sum to 1 in every area | the same file | a row of `source('canonical_pv_check', 'v_pv_weight_check')` with `item` `share_sum_pv1` or `share_sum_grid` has an `observed` that is not null and not 1 (the sum rounded to nine places) |
| the caveat is in every weight row and every first-hour row of the view | the same file | `weight_rows_without_caveat` or `view_first_hour_rows_without_caveat` has an `observed` above 0 |
| the view reproduces the owner's series where it is sampled | the same file | `sampled_gap_mw` is missing or null, is above 1e-6 MW, or has `n = 0` |
| the stored all-hours gap holds | the same file | `stored_gap_mw` is missing or null, or above 1e-6 MW |
| the test looks at something | the same file | no `share_sum_*` row exists |

C37 is not in `governance/check_contracts.py`: this test is its only form (#492).

## C43: every relation is declared in dbt

dbt is the single source of what a dataset is (decision 0049, rule 3), so every relation of the warehouse is declared in dbt, as a source or as a model,
seed or snapshot, or is on the baseline list of the relations undeclared when the contract landed, `c43_undeclared_baseline` in `dbt/dbt_project.yml`,
which only shrinks. The test reads the catalogue through `pg_class`, which needs no grant, and the declarations from dbt's own `graph` at execute time:
a source declares its schema and identifier, unless it is a source of the publication database (named `pgdt_pub`, or with `served_from: pgdt_pub`); a
model, seed or snapshot that is not ephemeral declares its alias in the schema the run names and in every target's schema (`target_schemas`). Out of
scope: `validation`, `information_schema` and `pg_*`, an extension's own objects, the migration ledger by exact name, partitions, and a relation the
catalogue marks `evaluation_only` or `source` (read through `source('canonical_catalog', 'v_table_classification')`). On the development copy alone (its
mark, `ci_target`'s `copy_setting` and `copy_value`, is set), a listed line of a schema the copy withholds (`c43_withheld_on_copy`) and lacks is not
judged gone. The repository half, the publish schema of `db/pub/grants.yml` against the `pgdt_pub` sources, the list's growth against its first
committed version and every owner a role, is `tests/unit/test_c43.py`, which also runs this test's rendered predicate in DuckDB on planted
catalogues. C43 is not in `governance/check_contracts.py`: this test and that unit test are its only form (#492).

| what holds | test file | fails (returns a row) when |
|---|---|---|
| every relation is declared or listed | `c43_every_relation_is_declared_or_on_the_baseline.sql` | a relation of the catalogue is neither declared nor a warehouse line of the list |
| a declared relation leaves the list | the same file | a warehouse line of the list is declared |
| a relation that is gone leaves the list | the same file | a warehouse line of the list is neither in the catalogue nor declared, and is not set aside on the copy |
| the test looks at something | the same file | the catalogue or the declarations are empty |
