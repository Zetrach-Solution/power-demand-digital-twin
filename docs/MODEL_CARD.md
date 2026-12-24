# Model card: distribution substation demand estimate

This is the one-page view. The method record is `docs/method_v65/`, and this card
replaces none of it. The accuracy record is `docs/ACCURACY.md`.

**No published figure is typed here.** Each figure points to a key in
`docs/key_numbers.json`, a config key or a line of code. Follow the pointer for the
value.

The sections follow the standard model card: model details, intended use, out-of-scope
use, data, evaluation, limitations, ethical and governance considerations, governance
against the AI governance frameworks, and owner.

## Model details

### What it estimates

For each distribution substation in each utility area:
- net flow, the flow a meter at the substation sees;
- total demand, which is net flow plus the PV behind it;
- PV output.

It gives one value per hour of FY2024. The hours are `key_numbers.json`
`hours_fy2024`, the areas `regions`, and the published station count
`stations.headline` (register coverage). Internally the engine works on its own
station ids, `stations.estimated`. `docs/DATA_CONTRACT.md` §2 explains how the
rungs of the station-count ladder relate.

It estimates what happened in one year. It is not a forecast and not a scenario
tool.

### Version and reproducibility

The release is the git tag `estimate-X.Y.Z` with its entry in
`docs/changelog/estimate.md` (decision 0026); no file name carries a version. The paths
below are where each part of a release lives.

| | where |
|---|---|
| Code | `dt/engine/estimate/v6_5/`. Each run's commit is `lab_data.estimation_run.git_commit` |
| Model parameters | `conf/model/v6_5.yaml`. Each estimate run logs the file as an MLflow input with its digest (`dt/registry/tracking.py`). The digest covers the whole file, including keys the engine does not read. Rules written directly in `engine.py` are covered only by the git commit |
| Derived constants | `artifacts/calibration/v6_5.json`, recomputed on every calibration run |
| Published runs | `docs/key_numbers.json` `_provenance.ssot_run_ids` |
| Reproduction check | `governance/golden.py --check`, bit-exact against the golden reference |
| The run each area's published figures come from | `lab_data.champion`, the run registry (`db/migrate_019`). **No champion has been promoted yet;** promotion is the project lead's decision (`python -m dt promote`). Until then, `docs/key_numbers.json` `_provenance.ssot_run_ids` is the record. Each estimate run's code, model and data are on its MLflow run (`lab_data.estimation_run.mlflow_run_id`). Each complete estimate run carries its run model card, rendered from that MLflow run by `record` and logged beside its outputs as the artifacts `model_card.md` and `model_card.json` (`dt/registry/model_card.py`; `python -m dt estimate-run card --run RUN` prints an older run's) |

### Method

The code is `dt/engine/estimate/v6_5/engine.py`, `compute_region()`. TEPCO runs
first, because every other area falls back on its fitted profiles
(`conf/run/fy2024.yaml` `regions`).

1. **Purify the register.** Remove upstream substations, stations with only
   special-high-voltage windings, and switching or intermediate stations. The rules
   are in `roster_levels()`. `conf/model/v6_5.yaml` `purification` documents
   them, but the engine does not read that key.
2. **Residuals.** For each station with published lines, net flow = inflow −
   outflow (KCL). TEPCO uses the full edge table; other areas use each line's
   published flow direction. Meters facing the wrong way are flipped
   (`residuals()`).
3. **Level**, the annual mean net flow:
   `capacity × area load factor × P(load)`. `P(load)` is the probability that a
   registered station carries load. It is used as an expected value, never as a
   per-station call. The area load factor is `LF_REAL`, transferred by each area's
   adjustment, times `PLOAD_SCALE` (`dt/training/p0_phantom_lf.py`, section 3, where
   `lf_u` and `PLOAD_SCALE` are set). Stations
   missing from the calibration output take `capacity × area adjustment` instead
   (`roster_levels()`); see limit 1.
4. **Separate PV.** A station's effective PV capacity is its residential capacity
   plus its commercial capacity times `w_com`. `w_com` is set so that the area's
   effective capacity equals its visible share of all FIT capacity. Its PV is
   effective capacity × the area's hourly rate: the PV profile (potential less
   curtailment, floored at zero, times the visible share) divided by the area's total
   effective capacity (`compute_region()`, `pv_profile()`). A concentration step
   follows `w_com` in the code; it is inactive at `conf/model/v6_5.yaml` `pv.gamma`
   (`docs/ACCURACY.md` §1). The engine then works in the total-demand space.
5. **Shape.** An hourly non-negative regression on households, manufacturing and
   tertiary employment, fitted on measured stations (`fit_f()`, called from
   `compute_region()`). An area
   with too few measured stations uses TEPCO's fit. Each z2 station then takes the
   distance-weighted measured shape of its nearest measured neighbours in covariate
   space (`compute_region()`).
6. **Assemble.** Total demand = shape × (level + mean PV). Net flow = total demand −
   PV (`compute_region()`).
7. **Replace with measurement where it closes.** The layers are named in
   `canonical.metric_catalog` (`ladder.1` to `ladder.3`).
   - **z1:** the station's residual matches its modelled level within
     `conf/model/v6_5.yaml` `level.z1_gate`. Level and shape are both measured.
   - **z1s:** the residual is above the gate, up to the upper limit in
     `compute_region()`. The shape is measured and the level is modelled.
   - **z2:** everything else. Level and shape come from the model
     (`compute_region()`).
8. **TEPCO z2 only:** a monthly factor times a time-of-day factor by season, with
   the annual mean preserved (`compute_region()`). Transferring these to other
   areas made those areas worse, so it is not done (`docs/REJECTED.md`).

**The macro constraint is not a step.** Distribution capture % is the estimated net
flow summed over the substations, divided by published high- plus low-voltage
sales (`metric.dist_capture` in `canonical.metric_catalog`). It is an acceptance
test on the output, never an input.
- **Target:** a band set just above full capture, to allow for distribution losses,
  `conf/model/v6_5.yaml` `validation.physical_band_pct`. That key is documentation;
  no code reads it.
- **Areas inside the band:** `key_numbers.json` `capture_fy2024.in_band_102_108`.
- **The public claim** is the weaker tolerance band, met by
  `capture_fy2024.within_10pct` areas.

Runs are persisted by `pipelines/persist_stage2_fy2024.py` into
`lab_data.estimated_demand`. Consumers read the view
`lab_data.estimated_demand_fy2024`.

## Intended use

- **Hourly baselines.** Net flow, total demand and PV for each distribution
  substation, for every hour of FY2024, as a planning baseline for teams that have
  no access to a utility's network model, such as those siting distributed
  generation or new load.
- **Screening.** Indicative headroom: how much added load or added generation a
  substation itself could carry against that baseline, as a screening bound on its
  thermal capacity (`docs/GLOSSARY.md`, indicative headroom).
- **Comparison and prioritisation** of substations and areas, each figure stated
  with its denominator on the station-count ladder (`docs/DATA_CONTRACT.md` §2).

## Out-of-scope use

- **Forecasting or scenario projection.** The estimate reconstructs one year. Forecast
  and scenario engines are planned as engines of their own, with their own model card
  and evaluation set.
- **A connection decision.** Indicative headroom leaves out line thermal limits,
  voltage, protection and N-1, and it is not at feeder level. It does not replace a
  utility's connection study, its published available capacity, or a recommendation
  of where to connect.
- **A per-station reading of the load probability.** P(load) is an expected value,
  never a per-station call (step 3).
- **Daily or hourly accuracy claims.** None is made (decision 0004, point 3; see
  **Evaluation**).
- **Quoting a station-level score as national.** Station-level validation is almost
  entirely TEPCO (see **Evaluation** and **Limitations**).

## Data

### What the model learns from

**What "public data only" means here.** Outside the calibration area (TEPCO), no
validation truth and no examiner statistic enters the estimate. Examiner statistics
are sales statistics, municipal statistics and area supply-demand.

**One exception, by ruling.** The PV curtailment column of the utilities' area
supply-demand files enters the estimate in every area (decision 0006, the project
lead's ruling of 2026-09-11). Curtailment is an observed supply-side control action:
it turns PV potential into the PV actually delivered, holds no demand quantity, and
nothing is fitted to it. No other column of those files may enter: no demand,
generation or interchange, and no factor fitted on any of them. Two consequences are
recorded with the ruling:
- curtailment happens when supply exceeds demand, so its timing carries a little
  information about low-demand hours;
- a score of the engine's PV against the utilities' PV actual would share the
  curtailment term on both sides.

What does come from truth is coefficients, fitted in TEPCO and transferred to the
other areas:
- `LF_REAL`;
- `PLOAD_SCALE`, which assumes the under-count is the same fraction in every area;
- the load-probability classifier, trained on which TEPCO stations carry load;
- the area load-factor adjustment (`artifacts/out/national_verdict_v5.csv`). It is a
  structural load-factor regression on manufacturing share and households per
  capacity, fitted on TEPCO stations; the file's own columns reproduce it in every
  area. Its generator was never saved, and today's tables no longer reproduce its
  inputs, so it is frozen as a recorded input (IWA-83). A regenerated version would
  change the estimate, so it can only enter as a challenger under the experiment
  protocol;
- the TEPCO-only factors in step 8.

This card is where the model's data-leakage control lives (decision 0069): it names
what the model learns from, `docs/ACCURACY.md` names the evaluation set it is scored on,
and lineage (OpenLineage) shows what a run read. Where a producer is not in this
repository, it is recorded as absent (see **Provenance gaps**).

### Inputs

| public source | where the engine reads it | used for |
|---|---|---|
| Measured power flow on transmission lines, published by each utility | `public_data.flow_estimation_input` (`residuals()` in `engine.py`). It is a view defined to exclude transformer truth, and contract C1 checks that it does | the residual method (KCL) that gives measured stations; the measured shapes z2 stations borrow |
| TEPCO's published line headers, which name the far end of each line | `artifacts/out/tepco_edges_raw.csv` | TEPCO residuals over the full line topology |
| The distribution substation register: nameplate and operating capacity, secondary voltage | `canonical.haihen_roster` | purification, and the capacity term of the level |
| Population census and economic census, 1 km mesh | `public_data.census_mesh_1km`, `public_data.econ_census_mesh_1km`, allocated to substations by `canonical.mesh_substation_allocation` and joined through `lab_data.substation_master` | households, manufacturing and tertiary employment per substation: the shape covariates |
| FIT-certified PV capacity | `canonical.substation_pv` (residential and commercial); `artifacts/fit/fit_regional_capacity_202409.csv` (by size class) | PV per substation, and the share of PV visible from the distribution side |
| PV generation from weather, no fitted factor | `lab_data.pv_regional_gen` (`pv_profile()`) | the hourly PV potential per area |
| PV curtailment, from the utilities' area supply-demand files. **The one exception to the examiner-statistic rule** (decision 0006) | `public_data.pv_curtailment`, column `pv_curtail_mw` only (`pv_profile()`). The table's other column, `pv_actual_mw`, must never be read by the engine. The exception is recorded (decision 0006) but not yet machine-checked: no contract stops the engine reading `pv_actual_mw` | potential less curtailment gives the PV delivered |

**The PV series is the zero-fit one.** It is built from FIT capacity, MSM weather
and fixed JIS parameters. Its generator,
`dt/foundation/pv_potential.py`, was brought into the repository from
the pre-migration archive (PR [Zetrach-Solution/power-grid-dt-history#37](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/37), IWA-83) and builds one fiscal year per run
(#1522), as the msm family's Airflow task after the weather. Its check mode reproduces the table byte
for byte, and it reads no truth or examiner statistic; the archive's version also printed an
accuracy report against area supply-demand, which is left out. Do not confuse it
with the pv1 series, `lab_data.pv1_totalgen_regional`, whose monthly factor is
fitted on area supply-demand. pv1 is the PV researcher's method, which this platform
reproduces unchanged (decision 0013). The estimate does not read it; the map does.

### Calibration inputs, TEPCO only

| module | reads | gives the engine |
|---|---|---|
| `dt/training/p0_phantom_lf.py` | TEPCO transformer truth; sales statistics, for a diagnostic ratio only | `artifacts/out/station_levels_v6.csv`: the level per station. `LF_REAL` and `PLOAD_SCALE`, recorded in `artifacts/calibration/v6_5.json` |
| `dt/training/p7_hourshape_tepco.py` | TEPCO truth | `artifacts/out/hourshape_factor_tepco.json`: the time-of-day factor by season, TEPCO z2 only |
| `dt/training/dd_monthly_factor.py` | TEPCO truth, and other areas' truth used only to test whether transfer is allowed. It was not | nothing. The transferred factor is intentionally absent |
| `dt/validate/stage2_monthly_blend.py` | validation sources | nothing to the estimate. Since IWA-79 (PR [Zetrach-Solution/power-grid-dt-history#27](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/27)), persist no longer copies its summary into the run registry |

`artifacts/out/monthly_factor_tepco.json`, the monthly factor for TEPCO z2, was
also calibrated on TEPCO truth; `compute_region()` reads it. The script that computed it was
never saved. The file itself first appears at archive commit `89f7a17` (2026-07-18),
identical to the committed one, and that commit's message describes the method: an
aggregate-weighted monthly factor, 12 points, adopted after a split-half test. It is
frozen with that origin note, and its sha256 is pinned in the golden record (IWA-83;
IWA-119 row 3). A regenerated factor would change the estimate, so it can only enter
as a challenger under the experiment protocol.

## Evaluation

The accuracy of the published runs is the baseline re-score, the validator's re-score
of those runs (IWA-67). It is in `artifacts/validation/h0/`, produced by
`dt/validate/h0_rescore.py`; `run_manifest.json` there names the command, the code
commit and the runs scored. The protocol is decision 0004
(`docs/decisions/0004-scoring-protocol.md`):
- station metrics are computed over the full-year window, with sensor faults in the
  truth masked;
- monthly CV uses the sample standard deviation.

No figure is copied into this card. Read them where they are:

| what | where |
|---|---|
| Score per station: area, run, z-layer, tier, measurement quality, APE, r, CV-RMSE, peak metrics | `artifacts/validation/h0/station_scores.csv` |
| Medians and quartiles of APE and r by measurement quality, area, z-layer and tier (`ALL` marks an aggregate). The per-layer table is here | `artifacts/validation/h0/strata.csv` |
| Monthly ratio of estimate to sales, and its CV, per area | `artifacts/validation/h0/monthly_blind.csv` |
| The flat export whose row count is the published `validation_entries` | `artifacts/validation/h0/micro_accuracy.csv` |
| Published area totals | `docs/key_numbers.json` `capture_fy2024` |

**How to read them.**
- **Station-level scores are almost entirely TEPCO.** Clean per-station truth
  outside TEPCO is scarce (`docs/ACCURACY.md` §1.2), so the per-layer rows describe
  TEPCO. Check `n` by area in `strata.csv` before quoting any row as national.
- **Only rows with measurement quality `station` are accuracy.** Partial-truth rows
  measure how much of the station the meter sees as much as they measure the
  estimate.
- **The run registry's monthly metrics are the baseline re-score's values until the
  next persist** (IWA-81; decision 0004, point 4). The values they replaced scored an intermediate
  model and are kept in `artifacts/validation/h0/registry_superseded_2026-09-11.csv`.
  Since IWA-79 (PR [Zetrach-Solution/power-grid-dt-history#27](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/27)), persist no longer copies the old summary file, so a
  re-persist cannot put those values back. It moves the existing metrics under
  `superseded` and writes none; the scores come only from the validator's scorer.
- **Do not quote the harmonized monthly caliber** (`cv_harm11`) until the validator
  regenerates it under the sample standard deviation.
- **No daily or hourly accuracy is claimed.** Decision 0004 (point 3) withdraws
  those claims until the validator proposes a metric for each and the project lead
  approves it.
- **The methodology authority hears the new monthly figures** before they are quoted
  anywhere (decision 0004).
- `docs/ACCURACY.md` §1.3 and §1.6 point to the same files.

A challenger is held to the champion by the promotion gate, `dt/validate/promotion_gate.py` (RUNBOOK, "The promotion gate"): the hourly error rate strictly better, the seven other KPIs within half the champion's bootstrap interval, recorded in an MLflow gate run.
It is also held to the characterization baseline (decision 0082 point 1; `dt/validate/characterization.py`; RUNBOOK, "The characterization
baseline"): an invariant that passed on the baseline and fails blocks promotion.
A version reaches `@champion` only through a gate whose challenger output is a shadow run over every area that passed dbt's output tests (`estimate_outputs=complete`); `promote` refuses any other (RUNBOOK, "Registering a model version").

### Known failures

The invariants the champion already fails. Each is recorded on the baseline run as `known_failure_<invariant>` with its open finding's
issue, is not a regression while it still fails, and clears only when a promoted model passes it.

| invariant | what fails | open finding |
|---|---|---|
| `pv_shapes_differ` | Estimated PV has one hourly shape across every substation of a utility area: one area-summed curve (`dt/foundation/pv_potential.py`) allocated by capacity (`dt/engine/estimate/v6_5/engine.py`), so every pair of substations in an area correlates at 1 | the area-wide PV shape (decision 0082, Context 1); its issue is the one the baseline run's tag `known_failure_pv_shapes_differ` names |

`pv_peak_within_capacity` and `capacity_columns_described` are expected to pass; the pin step refuses a baseline with a failure that names
no issue, so any other failure is added here with its issue when the baseline is pinned.

## Limitations

### Known limits

From `docs/ACCURACY.md` §2, where each has its evidence, `docs/REJECTED.md` and the
method record.

1. **Some stations take an older level path.** They are missing from the
   calibration output, so they get no load probability (S1; improvement candidate 1
   in `docs/ACCURACY.md` §3).
2. **TEPCO is not blind.** Its level is calibrated on TEPCO truth. Agreement with
   sales statistics there is independent support, not validation.
3. **Station-level validation is almost entirely TEPCO.** Other areas are validated
   on area totals, or on a few stations with clean truth (§1.2).
4. **z2 stations have no measurement of their own.** Their shape is borrowed and
   their level is modelled. Public covariates do not explain the scatter in their
   level (S2; `docs/REJECTED.md`, the section on explaining station scatter with
   public data). Only more measured stations will.
5. **Measured shape is scarcest in TEPCO and Chubu** (S6). TEPCO is the area whose
   coefficients every other area inherits.
6. **The estimates carry a time-of-day bias pattern** (S3, S4). No hourly score is
   published until the validator's scorer produces one (decision 0004, point 3).
7. **Okinawa is outside the tolerance band.** This is an accepted consequence of
   retiring its anchor, which used an examiner statistic. It is not a design
   choice (S5; `key_numbers.json` `capture_fy2024.outside_10pct`).
8. **Numeric uncertainty bands exist only for TEPCO.** They did not transfer
   (`docs/REJECTED.md`).
9. **The `PLOAD_SCALE` transfer is an assumption:** that the classifier under-counts
   by the same fraction in every area (`artifacts/calibration/v6_5.json`).
10. **Name-normalisation collisions.** Some Kansai stations share a key with another
    station, and so share its level (`CLAUDE.md`, *Traps in the data*; the note on
    which station represents a norm2 key in `dt/training/p0_phantom_lf.py`, IWA-110). Where covariate rows share a key, the rule set
    for the method freeze keeps the first name in codepoint order, then the lowest
    `station_id` (`one_row_per_key()`, IWA-103). Unique station keys replace the name
    keys after the freeze.
11. **The 10–20 kW PV band is missing from spatial allocation.** Area totals are
    unaffected; its location is assumed to follow the other bands
    (`docs/method_v65/haihen_demand_pipeline_v65.md`, §③, the note on the 10–20 kW band).

### The challenger: the substation load engine

The substation load engine (`packages/substation-load`) is registered at `substation-load-candidates@challenger` and scored against the
characterization baseline by `dt/validate/challenger.py` (RUNBOOK, "The substation load engine as @challenger"). It is not the champion;
its limitations, beside those of the gate run that reports it:

1. **Area-wide PV shape.** One area curve (`pv.area_profile`) is scaled by each substation's effective capacity (`pv.allocate`), so every
   pair of substations in an area correlates at 1 and the engine fails `pv_shapes_differ` as the champion does. It is the same open
   finding as the champion's row of "Known failures" above, the issue the baseline run's tag `known_failure_pv_shapes_differ` names. A
   later challenger addresses it (decision 0082 point 9).
2. **The capacity is chosen in code.** `registry.distribution_substations` takes the listed equipment capacity, else the operating
   capacity, a choice no input model names: decision 0082's second open finding (point 4).
3. **TEPCO scores are in-sample.** The engine is fitted on TEPCO's metered flows; its evaluation run is tagged `in_sample=true` whenever
   the truth scored holds a TEPCO substation, and a TEPCO figure there measures fit, not generalisation.
4. **One fiscal year per run, FY2024 calibrated.** A run scores the fiscal year its input folder holds (`inputs.hours`, the export's
   `--fiscal-year`). The calibration-area load factor is recomputed only from the truth's own year (FY2024); for another year the
   version's value is used unchecked and the fit report says so.

### Provenance gaps

Each of these affects the estimate and has no generator in this repository (IWA-83):
- `artifacts/out/national_verdict_v5.csv`, the area load-factor adjustment, and
  `artifacts/out/monthly_factor_tepco.json`, the TEPCO monthly factor. Both are
  **frozen** as recorded inputs. Neither can be regenerated from today's tables
  without changing the estimate, so a regenerated version is a challenger under the
  experiment protocol, not a provenance fix.
- The DC/AC overload ratio per PV size band, typed in the PV generator and again in
  `dt/foundation/build_fit_regional.py`. It is the capacity-weighted DC over AC of
  TEPCO-area nameplate capacity in the PV-estimation pipeline's
  `capacity_summary_wide.csv`, applied to every area as a stated assumption. That file
  belongs at `data/PV/`, and its sha256 is pinned in
  `dt/foundation/overload_check.py`. The check finds 3 of the 4 bands match the typed
  values. The 10–50 kW band computes 1.28565, while 1.285 is typed. That difference is
  a recorded finding, and the typed value stays as it is under the method freeze. It
  is a challenger for after the freeze (IWA-119 row 8). The check also requires the
  two typed copies to agree.
- The FY2024 rows of `public_data.pv_curtailment`, the curtailment input of decision
  0006. Their producer, `analysis/pv_zerofit/extract_curtail.py`, is only in the
  pre-migration archive. A later year is loaded by `dt/ingest/ingest_area_jukyu.py`,
  which has not been checked against the stored FY2024 rows. Until such a check is
  recorded and the overwrite approved, the loader writes no curtailment row of FY2024
  (`RECORD_CURTAILMENT_YEARS`).

`lab_data.pv_regional_gen`, the engine's PV series, has left this list. Its generator
is in `dt/foundation` (PR [Zetrach-Solution/power-grid-dt-history#37](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/37)) and reproduces the table byte for byte.

The bundled FIT aggregate (`artifacts/fit/fit_regional_capacity_202409.csv`) is raw
data with no generator.

**Where the PV profile is still called pv1.** The code reads the zero-fit series.
- The engine's own docstring says so (IWA-119 row 10, [Zetrach-Solution/power-grid-dt-history#76](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/76)).
- The method record was corrected in [Zetrach-Solution/power-grid-dt-history#89](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/89): it names `lab_data.pv_regional_gen` as the
  engine's PV input, and describes pv1 in an appendix.
- The ten published runs' registered parameters (`lab_data.estimation_run.params`,
  key `pv`) still say pv1. They were persisted on 2026-08-01, before persist's
  parameters named `lab_data.pv_regional_gen` ([Zetrach-Solution/power-grid-dt-history#27](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/27)), and they change only on a
  re-persist, which IWA-125 holds.

## Monitoring

Every run of the batch inference DAG `estimate_run` tests its own output before the run is
recorded. The task `check_outputs` runs dbt's tests in `dbt/models/estimate_outputs/`, in three
groups. The physical invariants (`not_null`, `dbt_utils.accepted_range`,
`dbt_utils.expression_is_true` and `estimate_run_hourly_has_every_hour_of_every_station`) cover
every hour. `pv_shape_is_station_specific_<area>` checks that each area's stations do not all
carry one PV shape, the defect of 2026-12-16. `estimate_run_area_totals_within_past_runs`
(`elementary.all_columns_anomalies` on `estimate_run_area_totals`) compares each area's annual
totals and reverse-flow hours with past runs. It warns, and a warning opens a ticket: the alert
`PgdtDbtTestWarned`, while the run is still recorded. A failing test of severity error fails the
run, and the DAG-failure alert opens an incident issue.

## Ethical and governance considerations

- **The answer key stays out of the estimate.** Outside the calibration area no
  validation truth and no examiner statistic enters it, with the one recorded
  exception of the curtailment column (decision 0006; **Data**).
- **Sources whose provenance or terms are incomplete** are stated as they stand.
  Substation locations, which feed the estimate, come for most TEPCO substations from
  internal source files whose provenance is being established, and for many others
  from a third party's web map whose terms were not found
  (`docs/product/claims/validation-account.md`).
- **Published figures** come only from `docs/key_numbers.json`, and every station
  count names its rung of the ladder, so that a figure cannot be read against the
  wrong denominator.

**Decision 0003** (`docs/decisions/0003-truth-for-analysis.md`) lets the estimation
scientist read truth to analyse errors. It changes none of the inputs above. It
does change how the boundary is held:
- The boundary is no longer also a database permission.
- Anything else computed from truth, such as a list of stations chosen by their
  error, is kept out by review.

Every method chosen against the same truth stations also risks selecting noise. A
sealed set of truth stations waits on the methodology authority's ruling, a question of the research lane
(decision 0050).

## Governance

This section maps what the project already does for this model to three AI governance
frameworks: the NIST AI Risk Management Framework (AI RMF), ISO/IEC 42001 and the METI
AI Guidelines for Business (`docs/GLOSSARY.md` has a row for each). It is a map, not a
certification or a conformity claim. The model is treated as an AI system in the
frameworks' broad sense: it learns coefficients and a classifier from data (**Data**).
The frameworks frame the model's governance (decision 0084).

Each row says how far its mechanism has got:
- **running**: the mechanism exists in this repository and runs today, and its row cites
  where its runs are recorded: a required check of the pull request gate, or a workflow's
  runs on GitHub Actions;
- **in force**: a record or a rule, kept in a document or a repository setting, that no
  mechanism of the project runs; review holds it, and its row says where it is kept;
- **built, not yet run**: the mechanism's code is on main, and no run of it that main can
  show is cited;
- **decided**: a decision record fixes it, and it is not built yet; the row names the
  phase of decision 0080 that builds it;
- **gap**: no mechanism does it. A gap is stated, never claimed as met.

### Sources

| framework | edition cited | URL | checked |
|---|---|---|---|
| NIST AI RMF | AI RMF 1.0, NIST AI 100-1, January 2023 | https://doi.org/10.6028/NIST.AI.100-1 | not yet: this section was written without web access; the owner records the date on reading |
| ISO/IEC 42001 | ISO/IEC 42001:2023, AI management system | https://www.iso.org/standard/81230.html | not yet, as above |
| METI AI Guidelines for Business | version 1.1, 2025-03-28, the latest edition this section's author could confirm; a later edition may exist, and the owner confirms the current one on reading | https://www.meti.go.jp/shingikai/mono_info_service/ai_shakai_jisso/20240419_report.html | not yet, as above |

### Governance crosswalk

One row per existing control the tables below name (running, in force, or built, not yet
run), and one per gap they evidence; a decided control gets its row when it is built. A row
of the tables below takes the status and the cited run of its control's row here. Model risk management's
three elements fall under the functions: conceptual soundness under Map and Measure,
ongoing monitoring under Manage and Measure, outcomes analysis under Measure.

| control | path | NIST AI RMF | ISO/IEC 42001 Annex A | METI principle | status |
|---|---|---|---|---|---|
| champion/challenger promotion gate | `dt/validate/promotion_gate.py` (MLflow `validate_evaluation_results`, #1178); `dt/validate/challenger.py` (#1246); aliases `@champion` and `@challenger` in `dt/registry/model_registry.py`, whose `promote` requires a complete all-area shadow run of the challenger (#1636) | Manage, Measure | A.6 life cycle | Accountability, Safety | built, not yet run |
| each version's validation status | the version tag `validation_status` in `dt/registry/model_registry.py`: `pending` from `register`, `validated` or `rejected` from `dt/validate/promotion_gate.py`, required `validated` by `promote` (#1874) | Govern, Manage | A.6 life cycle | Accountability | built, not yet run |
| registered evaluation set and the eight KPIs | `dt/validate/evaluation_set.py` (#1254); `dt/validate/evaluation_harness.py` | Measure | A.6 life cycle | Transparency | built, not yet run |
| MLflow run lineage | `dt/registry/tracking.py` (decision 0082 point 2), used by `pipelines/persist_stage2_fy2024.py` | Measure, Govern | A.6 life cycle, A.7 data | Accountability, Transparency | built, not yet run |
| this model card | `docs/MODEL_CARD.md` | Govern, Map | A.8 information for interested parties | Transparency | in force |
| the run model card | `dt/registry/model_card.py`: `model_card.md` and `model_card.json` on each complete estimate run, logged by `record` (`dt/registry/estimate_job.py`) | Govern, Map | A.8 information for interested parties | Transparency, Accountability | built, not yet run |
| intended and out-of-scope use | **Intended use**, **Out-of-scope use**; the station-count ladder, `docs/DATA_CONTRACT.md` §2 | Map | A.9 use of AI systems | Human-centric, Safety | in force |
| the record of data, inputs and provenance gaps | **Data**, **Inputs**, **Provenance gaps** | Map | A.7 data | Transparency | in force |
| the accuracy account and the method record | `docs/ACCURACY.md`; `docs/method_v65/` | Measure | A.8 information for interested parties | Transparency | in force |
| version and reproducibility | **Version and reproducibility**: code, parameters and derived constants by path, each run's git commit | Govern, Measure | A.4 resources | Accountability | in force |
| public data only | `CLAUDE.md`; census inputs aggregated to the 1 km mesh (**Inputs**) | Map | A.7 data | Privacy protection | in force |
| the contracts (C1 keeps transformer truth out of the engine's input view) | `governance/check_contracts.py`, in the database job `gates` of `.github/workflows/gates.yml`, run on request by the project lead (workflow_dispatch), whose runs are on GitHub Actions; C1, C33 and C34 also as the dbt tests of `dbt/tests/label_contracts/`, run nightly by `pgdt_verify`'s `dbt_label_contracts` | Map, Measure | A.7 data | Safety, Fairness | running |
| the golden reference | `governance/golden.py --check`, beside the contracts in the same job | Measure | A.6 life cycle | Safety, Transparency | running |
| versions in tags and changelogs (decision 0026) | the pre-commit hook against a version or state word in a file name, `.pre-commit-config.yaml`, run by the required check `unit tests (no database)` of `.github/workflows/gates.yml` | Govern, Manage | A.6 life cycle | Accountability | running |
| roles and owners | the project charter; `governance/policies/roles.yaml`, read by `governance/policy.py`; `tests/unit/test_policy.py`, which checks that every tracked path has one owner, run by the required check when a change reaches it and in full by `.github/workflows/full_suite.yml` on every push to main | Govern | A.3 internal organisation | Accountability | running |
| decision records approved by the project lead | `docs/decisions/` and its index `docs/decisions/README.md` | Govern | A.2 AI policy | Accountability | in force |
| the project lead's approval of a release | `.github/workflows/promote.yml`, its `production` environment's required reviewer, a repository setting | Govern | A.6 life cycle | Human-centric, Accountability | in force for releases |
| the locked environment | `requirements_lock.txt`, from which the required check `unit tests (no database)` installs its environment | Govern, Manage | A.4 resources | Safety | running |
| published figures only from the generated record | `docs/key_numbers.json`, written by `dt/publish/gen_key_numbers.py`; its `--check`, in the database job `gates`, run on request | Govern | A.8 information for interested parties | Transparency | running |
| the image | `packages/substation-load/Dockerfile` (decision 0080 point 2) | Manage | A.4 resources | Safety | built, not yet run |
| known limits and incidents | **Limitations**; `docs/incidents.md` | Manage | A.8 information for interested parties | Transparency, Safety | in force |
| the source register | `docs/product/copy/register-sources.md`; **Ethical and governance considerations** | Govern | A.10 third parties | Accountability | in force |
| how to read the model's figures | the "How to read" notes in **Evaluation**; `docs/GLOSSARY.md` | Govern | A.8 information for interested parties | Education and literacy | in force |
| an impact assessment | none | Map | A.5 impact assessment | Human-centric | gap |
| validation outside TEPCO | none: station-level validation is almost entirely TEPCO (limit 3) | Measure | A.6 life cycle | Fairness | gap |
| a written AI policy | none | Govern | A.2 AI policy | Accountability | gap |
| uncertainty outside TEPCO | none (limit 8) | Measure | A.6 life cycle | Safety | gap |
| training for buyers | none | Govern | A.8 information for interested parties | Education and literacy | gap |
| data lineage | the Marquez units of `pgdt-svc` (`conf/deploy/host_tasks.yaml`; RUNBOOK, "Lineage on ESI (Marquez)"), started by the deploy, and fed by Airflow's OpenLineage provider (its unit sets `PGDT_LINEAGE=on`) from every production DAG, each script task's warehouse tables as assets and each task run's commit; and by dbt-ol, through which `pgdt_dbt` runs its build, one job per dbt model under the task run | Map, Govern | A.7 data | Transparency | built, running from the next deploy; the acceptance read is `pgdt_verify`'s task `dag_states` each morning (`dt/publish/dag_states.py`: a DAG whose newest finished run left no Marquez run opens `PgdtLineageNotReceived`) |
| the open third-party terms | `docs/product/copy/register-sources.md` | Govern | A.10 third parties | Accountability | gap |

### NIST AI RMF 1.0: the four functions

| function | what this model has | mechanism | status |
|---|---|---|---|
| Govern: policies, accountability, third parties | Who owns the model, who scores it, who promotes it | **Owner** below; `governance/policies/roles.yaml` (this card's owner); the project charter and decision records | in force; running for the one-owner check of `roles.yaml` |
| Govern | Promotion is the project lead's approval of a release | `promote.yml`, its `production` environment's required reviewer; the release's changelog entry names the gate run, and each `@champion` version is tagged `promotion_release` | in force for releases; built, not yet run for models (`dt/registry/model_registry.py` `promote`) |
| Govern | Third-party data whose terms are incomplete | **Ethical and governance considerations**; `docs/product/copy/register-sources.md` | in force as a record; the open terms are a gap |
| Map: context, intended use, impacts | Intended and out-of-scope use, the station-count ladder | **Intended use**, **Out-of-scope use**; `docs/DATA_CONTRACT.md` §2 | in force |
| Map | What the model learns from and what it may not read | **Data**; the contracts, `governance/check_contracts.py` (C1 keeps transformer truth out of the engine's input view) | in force for **Data**; running for the contracts |
| Map | An assessment of the impacts on people and organisations who rely on the estimate | none | gap |
| Measure: metrics, trustworthiness, tracking over time | One scoring code for every engine, the eight KPIs | the evaluation harness, `dt/validate/evaluation_harness.py` | built, not yet run |
| Measure | A registered protocol: development folds, a sealed hold-out scored once per frozen candidate, its ledger | decision 0080 point 4; the registered evaluation set, `dt/validate/evaluation_set.py` | built, not yet run for the evaluation set; decided for the hold-out and its ledger (phase 2) |
| Measure | Reproduction of a run | `governance/golden.py --check`, bit-exact against the golden reference | running |
| Measure | Uncertainty outside TEPCO | none; numeric bands exist only for TEPCO (limit 8). Decision 0080 point 8 plans a parameter bootstrap | gap |
| Manage: response, monitoring, rollback | The gate a challenger passes before it replaces the champion | decision 0080 point 4: the harness's figures against `MetricThreshold`s, then the project lead's approval; `dt/validate/promotion_gate.py`, `dt/validate/challenger.py` | built, not yet run |
| Manage | Which version production runs, and how it is rolled back | the MLflow alias `@champion`, moved only by the promotion service account; rollback moves it back (decision 0080 points 1 and 4). Until the first promotion, `docs/key_numbers.json` `_provenance.ssot_run_ids` is the record; `promote` and `rollback` in `dt/registry/model_registry.py` | built, not yet run |
| Manage | Monitoring of inputs and outputs | decision 0080 point 5: dbt tests on the inputs, output checks and KPI tables in PostgreSQL, read by Grafana | decided (with the pipelines of phase 2) |
| Manage | Known limits and incidents | **Limitations**; `docs/incidents.md` | in force |

### ISO/IEC 42001:2023: the Annex A control areas this model touches

| control area | mechanism | status |
|---|---|---|
| A.2 Policies related to AI | decision 0080 (the model platform) and decision 0069 (the validation firewall as a research rule); no single AI policy document | decided; a written AI policy is a gap |
| A.3 Internal organisation | roles and owners: the project charter, `governance/policies/roles.yaml`, **Owner** below | in force; running for the one-owner check of `roles.yaml` |
| A.4 Resources for AI systems | code, parameters and derived constants by path (**Version and reproducibility**); the locked environment `requirements_lock.txt`; the image with its SBOM and attestation (decision 0080 point 2), `packages/substation-load/Dockerfile` | in force for the record by path; running for the lock; built, not yet run for the image; decided for its SBOM and attestation (phase 2) |
| A.5 Assessing impacts of AI systems | none beyond **Out-of-scope use** | gap |
| A.6 AI system life cycle | versions in tags and changelogs (decision 0026); the promotion gate and alias (decision 0080 points 1 and 4); the evaluation harness; the golden reference | running for versions and the golden reference; built, not yet run for the harness, the gate and the alias |
| A.7 Data for AI systems | **Data**, **Inputs**, **Provenance gaps**; contracted dbt inputs hashed in full (decision 0080 point 3); run lineage, `dt/registry/tracking.py`; data lineage by OpenLineage | in force for the record of inputs and the provenance gaps; decided for contracted inputs (phase 2); built, not yet run for run lineage and for data lineage (the Marquez units of `pgdt-svc`, which the deploy starts) |
| A.8 Information for interested parties | this card; `docs/ACCURACY.md`; published figures only from `docs/key_numbers.json` | in force for this card and `docs/ACCURACY.md`; running for the published figures |
| A.9 Use of AI systems | **Intended use** and **Out-of-scope use** | in force |
| A.10 Third-party and customer relationships | the source register, `docs/product/copy/register-sources.md`; terms not found for some sources (**Ethical and governance considerations**) | in force as a record; the open terms are a gap |

ISMS certification and a security statement are decisions outside this card, and no
claim is made for them here.

### METI AI Guidelines for Business: the common guiding principles

The project is the guidelines' AI developer and AI provider for this model; a buyer
using its output is the AI business user.

| principle | mechanism | status |
|---|---|---|
| Human-centric | a connection decision stays with the utility (**Out-of-scope use**); a person approves every promotion (`promote.yml`; decision 0080 point 4) | in force for the connection decision and for releases; built, not yet run for models (`dt/registry/model_registry.py` `promote`) |
| Safety | **Out-of-scope use**: indicative headroom is a screening bound, not a connection study | in force |
| Fairness | areas are validated unevenly: station-level validation is almost entirely TEPCO (limit 3); the KPIs are reported per area (decision 0080 point 4) | gap for the uneven validation; decided for per-area reporting (phase 2) |
| Privacy protection | public data only (`CLAUDE.md`); census inputs are aggregated to the 1 km mesh (**Inputs**) | in force |
| Ensuring security | decision 0041: OWASP ASVS 5.0 level 2 is the security target for the platform's own components, which serve this model's output; ISMS certification is outside this card | decided as a target; no assessment result or certification is claimed |
| Transparency | this card, the method record `docs/method_v65/`, `docs/ACCURACY.md` | in force |
| Accountability | **Owner**; decision records with the project lead's approving reviews; each run's git commit (**Version and reproducibility**) | in force |
| Education and literacy | the "How to read" notes in **Evaluation**; `docs/GLOSSARY.md`; no training for buyers | in force for the notes and the glossary; gap for buyer training |
| Fair competition | none relevant to this model | no claim |
| Innovation | none relevant to this model | no claim |

## Owner

The estimation scientist (`docs/charter/roles/estimation-scientist.md`) owns this card
and updates it on every adoption (IWA-76). The validator owns the scores it points to.
Promoting a run to champion is the project lead's decision, and methodology rulings are
the methodology authority's (project charter §3).
