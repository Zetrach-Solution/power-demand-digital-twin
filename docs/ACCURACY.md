# Accuracy record

Owner: estimation scientist (`docs/charter/roles/estimation-scientist.md`).
First written 2026-09-11 for IWA-64. It replaces the accuracy notes that were kept
in agent memory, which nobody else could read.

This file is the accuracy record behind the model card's **Evaluation** and
**Limitations** sections (`docs/MODEL_CARD.md`), and the ranked improvement backlog.
Sunk ideas live in `docs/REJECTED.md`.

"The notes" below means the memory files named in IWA-64. Tracked copies live in
`docs/knowledge/`: `project_stage2_accuracy.md`, `project_dt_backlog.md`,
`project_methodology.md`, `project_macro_constraint.md` and
`project_national_unification.md`.

**Updated later on 2026-09-11,** after the baseline re-score, the validator's re-score
of the published runs (IWA-67; its files are under `artifacts/validation/h0/`), and
the registry correction (IWA-81), under decision 0004. §1.3, §1.4, §1.6, §1.7 and §6
now point to the validator's files instead of tabulating older ones.

## How to read this

Every claim carries one of three marks.

| mark | meaning |
|---|---|
| **verified** | checked on 2026-09-11 against the current code, the results files of record or the database. The evidence is cited |
| **stale** | the claim was true once and is no longer, or the thing it describes no longer exists |
| **not yet verified** | no current evidence in either direction. Treat it as a lead, not as a figure |

Rules for the figures:

- Every station count names its rung of the ladder (`docs/DATA_CONTRACT.md` §2):
  register 6,378, estimated 6,270, register coverage 5,968, decision layer 5,964.
- Every figure cites the file, query or script it came from. The queries are listed
  in the appendix.
- **Published headline figures come from `docs/key_numbers.json`.** Where one is
  quoted here, its key path is given, and the JSON wins if the two disagree. The
  JSON used here was generated 2026-08-05, and `gen_key_numbers.py --check`
  confirmed it matches the database on 2026-09-11.
- Validation truth was not read to write this file. Scores come from the files the
  validation side produced (`artifacts/out/MANIFEST.md`). Where no such file exists,
  the figure is marked not yet verified rather than recomputed here.

---

## 1. Current accuracy

### 1.1 What is being scored

**verified.** The estimate of record is ten runs, `stage2_pvaware_fy2024_<area>` in
`lab_data.estimated_demand_fy2024`. All ten are published and registered at commit
`1d94c52` (2026-07-31), and they were persisted on 2026-08-01.

**Whether the current engine reproduces those runs: shown for area totals, not yet
for each station.** (Corrected 2026-09-12, IWA-101.) This file used to cite
`governance/golden.py --check` as the evidence. That check reads the stored table
and the engine's input hashes and never runs the engine, so it cannot show this.
What has been shown:

- The engine (`dt/engine/estimate/v6_5/engine.py`, `main` at `8cc6f7e`) was run in
  memory for all ten areas, with nothing persisted.
- Its annual totals per area were compared with the stored runs, relative
  difference, largest in Hokkaido each time:
  - net: 5.9e-9 to 4.8e-7;
  - gross: 2.9e-9 to 1.2e-7;
  - PV: 3.8e-8 to 4.5e-6.
- The stored columns are `real` (single precision, about seven significant
  figures). The net and gross differences are consistent with that, but it has
  not been tested.
- **PV is not yet explained.** The engine's PV total is higher than the stored one in
  all ten areas. A one-sided difference is not what rounding to single precision
  would give. A testable candidate: persist rounds every value to 0.001 MW before
  storing (`persist_stage2_fy2024.py:98-100`), and PV has many hours near zero where
  that rounding need not balance out. Not yet tested.
- Golden's own stored sums carry only six to seven significant figures, so they
  cannot decide this either way.

The stored side of the comparison:

```sql
SELECT utility, count(DISTINCT station_id), sum(demand_net_mw::float8),
       sum(demand_gross_mw::float8), sum(pv_mw::float8)
FROM lab_data.estimated_demand
WHERE fiscal_year = 2024 AND run_id LIKE 'stage2_pvaware_fy2024_%'
GROUP BY 1 ORDER BY 1;
```

**Station-by-station reproduction is unproven** until the standing in-memory
comparison of the engine against the stored runs exists (IWA-102). The same run
found that the engine was not deterministic in Kansai at the last bit (at most
4.3e-14 MW), and IWA-101 fixes that.

The two derived constants are recorded in `artifacts/calibration/v6_5.json`,
updated 2026-08-01:

| constant | value | how |
|---|---|---|
| `LF_REAL` | 0.40578 | Σ truth 23,030.9 MW / Σ loaded capacity 56,757 MW, over the purified TEPCO roster, engine-id basis: 1,196 loaded stations and 219 phantom stations (see `docs/GLOSSARY.md`) |
| `PLOAD_SCALE` | 1.038297 | loaded capacity 56,757 / classifier Σ(cap × p) 54,663.5. Assumes the classifier under-counts by the same fraction in every area |

Two model parameters change the reading of old notes (`conf/model/v6_5.yaml`):
the z1 gate is `[0.6, 1.4]`, and the PV concentration exponent `gamma` is `1.0`.
**At 1.0 the exponent in `engine.py:256-262` is the identity.** The only part that
still acts is the `clip(0, 50)` on the PV-to-level ratio at `engine.py:259`. That is
consistent with the γ-damping rejection recorded in the notes (§7).

### 1.2 Validation coverage by tier and area

**verified** (query A2). Rung: decision layer, 5,964.

| area | T1 measured comparison | T2 aggregate energy balance | T3 proxy (unvalidated) | total |
|---|---:|---:|---:|---:|
| TEPCO | 1,249 | 0 | 163 | 1,412 |
| Kansai | 16 | 0 | 1,082 | 1,098 |
| Chubu | 0 | 0 | 911 | 911 |
| Tohoku | 2 | 609 | 0 | 611 |
| Kyushu | 0 | 0 | 589 | 589 |
| Chugoku | 0 | 0 | 475 | 475 |
| Hokkaido | 0 | 369 | 0 | 369 |
| Shikoku | 0 | 0 | 217 | 217 |
| Hokuriku | 0 | 0 | 177 | 177 |
| Okinawa | 12 | 0 | 93 | 105 |
| **all** | **1,279** | **978** | **3,707** | **5,964** |

The totals match `valid_tiers` in `key_numbers.json`.

**The fact that shapes everything below: 1,249 of the 1,279 T1 stations are in
TEPCO, the calibration area.** Outside it, station-level validation rests on 30
clean stations (Kansai 16, Okinawa 12, Tohoku 2) and 399 partial-truth entries. So
a station-level accuracy figure is, in practice, a TEPCO figure. Any claim about
station-level accuracy in another area needs that caveat stated beside it.

`valid_tier` reveals which stations have truth. It is fine in a document, and the
map already shows it. **It must never become an input on the estimating side**,
for example as a filter when choosing stations for an experiment (the data-leakage
control, decision 0069).

### 1.3 Station-level accuracy

**verified: produced by the validator's code on the ten published runs** (the
baseline re-score, IWA-67). The protocol is decision 0004: station metrics are computed over the
full-year window, with the validator's fault mask, and the 168-hour representative
week is retired as a scoring window. No figure is copied here. Read them where they are:

| what | file |
|---|---|
| One score per station: area, key, run, z-layer, tier, measurement quality, APE, r, CV-RMSE, peak metrics, masked hours | `artifacts/validation/h0/station_scores.csv` |
| Medians and quartiles of APE and r by measurement quality, area, z-layer and tier (`ALL` marks an aggregate) | `artifacts/validation/h0/strata.csv` |
| The flat export whose row count is `key_numbers.json` `validation_entries` | `artifacts/validation/h0/micro_accuracy.csv` |
| Station by station, how the published runs differ from the superseded file | `artifacts/validation/h0/diff_station.csv` |

`artifacts/validation/h0/run_manifest.json` names the command, the code commit and
the runs scored.

**How to read them.**
- **Only rows with measurement quality `station` are accuracy.** Partial-truth rows
  measure how much of the station the meter sees as much as they measure the
  estimate (`.claude/skills/validation-under-imperfect-truth/SKILL.md`).
- **The per-station figures are TEPCO's.** Clean per-station truth outside TEPCO is
  scarce (§1.2), so check `n` by area in `strata.csv` before quoting any row as
  national. Tohoku's per-station entries are too few to be a result.

**Superseded: `artifacts/out/micro_accuracy_v62.csv`.** Until the baseline re-score, this section
tabulated that file. Do not quote it.
- It has no generator.
- Its content (blob `5511227`) has not changed since the pre-migration archive wrote
  it on 2026-07-20, while the Okinawa official-load anchor was in force (IWA-67), so
  it scored an earlier estimate.
- The baseline re-score found its per-station scores disagree with the published runs in TEPCO, Kansai
  and Okinawa (`diff_station.csv`).

### 1.4 By z-layer

**Layer counts: verified** (query A1). Rung: estimated, 6,270, which is the engine
id basis. `src_layers` in `key_numbers.json` is on this rung too, not on 5,968.

| area | z1 measured, KCL closes | z1s measured shape, transit-corrected | z2 model estimate | total | measured share (z1 + z1s) |
|---|---:|---:|---:|---:|---:|
| TEPCO | 89 | 187 | 1,139 | 1,415 | 19.5% |
| Kansai | 434 | 175 | 662 | 1,271 | 47.9% |
| Chubu | 42 | 89 | 784 | 915 | 14.3% |
| Kyushu | 122 | 70 | 476 | 668 | 28.7% |
| Tohoku | 296 | 129 | 190 | 615 | 69.1% |
| Chugoku | 180 | 97 | 208 | 485 | 57.1% |
| Hokkaido | 107 | 57 | 210 | 374 | 43.9% |
| Shikoku | 39 | 34 | 146 | 219 | 33.3% |
| Hokuriku | 44 | 29 | 122 | 195 | 37.4% |
| Okinawa | 25 | 13 | 75 | 113 | 33.6% |
| **all** | **1,378** | **880** | **4,012** | **6,270** | **36.0%** |

The national 36.0% is `key_numbers.json` `measured_share_pct`.

**Accuracy by layer: verified as produced by the validator's code** (the baseline
re-score). It is in
the rows of `artifacts/validation/h0/strata.csv` that carry a z-layer value. Those
rows describe TEPCO, for the reason given in §1.3.

The notes' layer figures (`project_stage2_accuracy.md:109`; 2026-07-18, v5) are
**stale**. The claim that "shape fidelity is decided by whether a station is
measured" is the most important qualitative finding in the record; it is now read
against `strata.csv`, not the notes.

### 1.5 Area totals (annual)

**verified** (`key_numbers.json` `capture_fy2024`). The chain is
`dt/validate/coverage_reconcile.py` → `dt/validate/publish_capture.py` →
`lab_data.estimation_run.t2_capture_pct` → `dt/publish/gen_key_numbers.py:91-131`.
The measure is distribution capture %: estimated distribution demand over published
high- plus low-voltage sales. The physical band is [102, 108], because the
substations send out losses on top of what is billed. The weaker claim is ±10%
(`conf/model/v6_5.yaml:36-43`).

| area | capture % | inside physical band | inside ±10% |
|---|---:|:---:|:---:|
| TEPCO | 108 | yes | yes |
| Chubu | 106 | yes | yes |
| Tohoku | 105 | yes | yes |
| Kyushu | 103 | yes | yes |
| Kansai | 109 | | yes |
| Chugoku | 99 | | yes |
| Hokuriku | 97 | | yes |
| Shikoku | 97 | | yes |
| Hokkaido | 95 | | yes |
| Okinawa | 126 | | |

The values are copied from `capture_fy2024.by_region`. No contract compares this
table with the JSON, so whoever regenerates the JSON re-copies them or deletes the
table. `key_numbers.json` gives `in_band_102_108` = 4 and `within_10pct` = 9. The six
areas in band of July (v6.3) are **stale**. Okinawa's anchor was retired as an
examiner statistic on 2026-08-01, and the 5,968 register-coverage decision of
2026-07-24 accepted four areas in band as its consequence.

A second area-level reading is `artifacts/out/national_verdict_v6.csv`, written by
`dt/training/p0_phantom_lf.py:211`. Its `ratio_mid` is the ratio to EGC, the published
sales statistics by voltage (`public_data.area_demand_by_voltage`, an examiner
statistic). It counts only
stations present in `station_levels_v6.csv`, 406 fewer than the runs (see S1). It
is a calibration diagnostic, not the published figure. Do not mix the two.

### 1.6 Monthly

There are two calibers. Both are produced by code; one is not yet regenerated.

| caliber | where | status |
|---|---|---|
| **Raw:** summed estimate over monthly high- plus low-voltage sales, per area | `artifacts/validation/h0/monthly_blind.csv`, column `month_cv`, sample standard deviation (decision 0004, point 2). **The ten published registry rows now hold the same values** (IWA-81) | **verified.** The registry's `monthly_blind_*` equal the baseline re-score's file in all ten areas, with a delta of zero (query A5, as `pgdt_estimation`) |
| **Harmonized:** the half-month meter-reading lag of monthly sales removed | `examiner_harmonized_fy2024.csv`, column `cv_harm11` | **stale until regenerated.** `dt/validate/examiner_harmonize.py` now uses the sample standard deviation (PR [Zetrach-Solution/power-grid-dt-history#28](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/28)), but both tracked copies, in `artifacts/out/` and `artifacts/validation/h0/`, still hold the population-SD values. Do not quote `cv_harm11` until the validator regenerates them |

**Where the old registry values came from.** They scored an intermediate model
inside `stage2_monthly_blend.py`, not the stored runs; persist had copied them from
`stage2_monthly_blind.csv` (found by the baseline re-score). They are kept, with the date and the decision, in
`artifacts/validation/h0/registry_superseded_2026-09-11.csv`.

**Since IWA-79 (PR [Zetrach-Solution/power-grid-dt-history#27](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/27)), persist no longer copies that file into the registry.**
Before it, persist copied the file on every run (`persist_stage2_fy2024.py:126,142-145`
as it stood), so a re-persist of the published runs would have put the
intermediate-model values back and undone IWA-81. The scores now come only from the
validator's scorer.

The harmonized caliber estimates the meter-reading lag from the sales and the area
supply-demand record only (`project_macro_constraint.md`, *month-level anatomy*).

- **Not yet verified:** the notes' claim (`project_stage2_accuracy.md:141`) that
  TEPCO's monthly blind CV fell after the monthly factor. The notes attribute it to
  the engine's monthly-factor block, and no current file reproduces it. The current
  raw caliber is `monthly_blind.csv`.
- **Not yet verified:** the notes' reading that most of the raw monthly CV is
  examiner-side caliber (meter-reading lag, loss seasonality, reverse PV flow)
  rather than estimation error. Compare the two calibers once the harmonized file
  is regenerated.

Under decision 0004, the methodology authority hears the new monthly figures before
they are quoted anywhere.

### 1.7 Daily and hourly

**Withdrawn** (decision 0004, point 3). No document, slide or map text states a
daily or hourly accuracy figure until two things happen: the validator proposes a
metric for each, and the project lead approves it. The `occto_*` files that
`docs/DATA_CONTRACT.md` §3 cites as the results of record for hourly figures do
not exist in the repository.

### 1.8 Uncertainty bands

**Table exists: verified** (`lab_data.uncertainty_band`, view
`estimated_demand_fy2024_ub`). **Calibration: not yet verified.** The notes give 80%
nominal intervals with 73.5–82.2% test coverage on TEPCO
(`project_stage2_accuracy.md:123`). Transferring the bands failed:
- the notes give 13.7% coverage on Kansai's 16 truth stations
  (`project_stage2_accuracy.md:125`);
- `docs/REJECTED.md` records the same failure as a collapse to 14% in "a second
  area".

Numeric bands are TEPCO-only.

---

## 2. Known systematic errors

**S1. 406 stations take their level from an older path. verified** (query A4,
in-memory, nothing written). `roster_levels()` (`engine.py:135-139`) reads
`station_levels_v6.csv` and falls back to `cap × lf_adj`, taken from
`national_verdict_v5.csv`, for stations missing there. In all areas that is 406
stations (engine-id basis) and 2,193 MW of annual-mean level.

| TEPCO | Kansai | Kyushu | Hokuriku | Chugoku | Chubu | Okinawa | Tohoku | Hokkaido | Shikoku |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 56 | 195 | 83 | 21 | 14 | 11 | 11 | 8 | 5 | 2 |

These stations get no load probability and no `PLOAD_SCALE`. The main path builds
`level = cap × lf_u × P`, with `lf_u = LF_REAL × lf_adj_area / lf_adj_TEPCO ×
PLOAD_SCALE` (`dt/training/p0_phantom_lf.py:162,194`). The fallback is
`cap × lf_adj_area`. Divide the second by the first and `lf_adj_area` cancels. For
any station in any area, on the recorded constants, the fallback runs at
`lf_adj_TEPCO / (LF_REAL × PLOAD_SCALE × P)` = 0.343 / (0.4213 × P) = 0.814 / P of
the main path.
With P between 0.65 and 0.85, fallback stations run about −4% to +25% relative to
the main path.

The count equals the 406 no-coordinate stations the v6.2 coverage fix brought in.
The fix added covariates for them (`engine.py:287-297`) but, it appears, not a
level. **That the two sets are identical is not yet verified.**

`lf_adj` itself has no generator in the repository
(`docs/MODEL_CARD.md`, Provenance gaps). Improvement candidate 1 (§3) addresses it.

**S2. z2 level scatter is not explained by public covariates. verified as a
decision** (`docs/REJECTED.md`, triple null). The size of the scatter (a station
APE around 29% in July) is not yet verified on current runs. The only route left is
more measured stations.

**S3. A time-of-day bias pattern in TEPCO z2. not yet scored.** The notes recorded a
residual pattern by time of day and season on 2026-07-18, after the time-of-day
factor (`project_stage2_accuracy.md`, the P7 gate). Under decision 0004 those
hourly figures are not restated here: no hourly score is published until the
validator's scorer produces one. The time-of-day factor is in the code, TEPCO z2
only (`engine.py:378-388`).

**S4. PV subtraction error where PV is dense. mechanism recorded; not yet
scored.** On 2026-07-17 the notes found a time-of-day bias that grew with PV
density (`project_stage2_accuracy.md`, *decisive experiments*). Under decision 0004
the hourly figures are not restated here. The adopted correction,
residential/commercial weighting `w_com`, is in the code (`engine.py:247-255`).
Nothing after it has been scored. Improvement candidate 2 (§3) addresses it.

**S5. Okinawa capture is 126%. verified** (`key_numbers.json`). The cause is known
and deliberate: the anchor was retired because its load factor came from OCCTO, an
examiner statistic (`docs/REJECTED.md`). This is what the method reaches without an
anchor. Improvement candidate 3 (§3) is the attempt to move it with public observation.

**S6. Measured shape is scarcest where it matters most. verified** (§1.4). TEPCO is
at 19.5% and Chubu at 14.3%, against 36.0% nationally. TEPCO is the calibration
area, so its z2 share weighs on every coefficient transferred from it. The project
charter (§4) names this the first candidate for a topology and spatial role.

**S7. Kansai's clean truth sample is small. verified count; composition not yet
verified.** There are 16 per-station entries; their scores are the Kansai rows with
measurement quality `station` in `artifacts/validation/h0/strata.csv`. The notes say
the stations are about half the area's median size. A small-station sample
inflates APE, because the same MW error is a larger fraction. No area-level
conclusion for Kansai should rest on these 16.

**S8. Truth-side sensor faults inflate scores unless masked. verified in code.**
`mask_outliers` sets a value to NaN when it exceeds 150 MW and is more than 15 times
the station's median. In the baseline re-score the mask removed 349 truth hours across 180 stations
(`artifacts/validation/h0/run_manifest.json`, `truth_masked`), which confirms the
notes' count. The raw table `validation.tepco_bank_fy2024_full` still holds
the faults. **Any new consumer of truth must mask.** The baseline re-score's scores apply the mask
(decision 0004); whether the superseded v62 file was masked is unknown.

---

## 3. Improvement backlog

Improvement candidates, ranked by expected gain × probability of arriving ÷ cost, each
scored 1–3. Each is tested as an experiment, opened, run, scored and closed as
`docs/EXPERIMENTATION.md` says. **The scores are judgement as of
2026-09-11.** At most three are active at once (role charter §6).

**The baseline re-score is done** (IWA-67, decision 0004). The published runs are now
scored per station, by layer and by area (§1.3, §1.4, §1.6). The scores in the table
below are still the judgement of 2026-09-11, made before it. The next step, before
candidate 1 opens, is to re-score them against `strata.csv` and `station_scores.csv`.

| candidate | claim | error component | gain | prob. | cost | score | data | status |
|---:|---|---|:-:|:-:|:-:|---:|---|---|
| 1 | Put the 406 fallback stations on the main level path, cap × LF_REAL × (lf_adj_area / lf_adj_TEPCO) × PLOAD_SCALE × P(load), as `p0_phantom_lf.py:162,194` builds it for everyone else | level, S1 | 2 | 2 | 1 | 4.0 | public capacity and the TEPCO-calibrated classifier only. No new truth. Candidates are chosen by the fallback condition, **never by `valid_tier`** | ready to write up: the baseline re-score has landed. TEPCO has 56 of the 406, so it can be scored. **Open design question:** these stations have no coordinates, so the ticket must name which public features the classifier can use without a location. P(load) stays an expected value, never a per-station call (`docs/REJECTED.md`, phantom classifier) |
| 2 | Use the utility-published available capacity (`public_data.grid_capacity_norm`, all ten areas) as a per-station observation of where large PV connects, in place of mesh-level PV density, to cut the midday over-subtraction. This is not the project's own hosting capacity (`hc.def`), which is derived from our demand profile | PV split, S4 | 2 | 1 | 2 | 1.0 | utility filings are public observation, not examiner statistics. **Confirm before running** | the notes reject a single-parameter γ damping (corr 0.702 → 0.660, `project_stage2_accuracy.md:82`). What is new is a per-station observation rather than a tuned exponent |
| 3 | Anchor the loaded level on utility-published available capacity (Kyushu's 31 zip files, Chugoku's PDFs). This is the second option in the order of level anchors: after calibration on truth, which exists only in TEPCO, and before capacity × structural load factor, which is used everywhere else today | level, S2 and S5 | 2 | 1 | 2 | 1.0 | **the Okinawa anchor died on its load factor, not its capacity.** The peak-to-mean conversion must come from a non-examiner source, or this is dead on arrival | two areas are not a majority. If it helps only those, adoption is the methodology authority's call (role charter §8) |
| 4 | Raise the measured share in TEPCO and Chubu from sources not yet ingested (Kyushu snapshot, other utilities' line tables), to cut the z2 shape error and winter-night bias | shape, S3 and S6 | 3 | 1 | 3 | 1.0 | public observation | only a change in the category of data counts: extending the A-matrix far end and the OCR campaign are both in `docs/REJECTED.md`. Route: data scout → `data-request` |

Suggested active set, once the scores are updated against the baseline re-score:
candidate 1, then candidates 2 and 3 in parallel.

**Standing caveat on all of them: overfitting to the validation set (the forking-paths
risk).** Each is judged against the same TEPCO truth stations that chose every earlier
method. Whether PDDT keeps a sealed set is an open ruling for the methodology authority, a
question of the research lane (decision 0050). Until then, the majority-of-areas rule carries part of that weight.

---

## 4. Next steps recorded in the notes, and where they stand

| step (source note) | status | evidence |
|---|---|---|
| Move estimation to the full 8,760-hour year (backlog #1) | **done, verified** | `key_numbers.json` `hours_fy2024`. Persisted rows = stations × 8,760 in every area (`persist_stage2_summary.csv`; for TEPCO, 1,415 × 8,760 = 12,395,400) |
| Unified gross × PV × net estimate (backlog #5) | **done, verified** | the engine returns net, gross and PV (`engine.py:353-356`); persist writes all three (`persist_stage2_fy2024.py:98-100`) |
| Apply a blind residual gate nationally (methodology, S4 gate) | **stale, superseded** | the engine applies the z1 gate `[0.6, 1.4]` to every area (`conf/model/v6_5.yaml:22`, `engine.py:396`) |
| Three classes by the `feeder_of` rule (backlog #8) | **stale, superseded** | v6.5 uses the z1 / z1s / z2 ladder. The C1–C3 classes no longer exist in the engine |
| Validate C2 bundles with Chubu's 77 transformers (methodology) | **stale** | no C2 class in v6.5 |
| Partial pooling of LF and shape (κ) (methodology) | **not yet verified** | never run; nothing in the code |
| Transferability index τ (methodology) | **not yet verified** | never run |
| Separate check of midday PV over-subtraction (accuracy notes) | **open**, now improvement candidate 2 | S4 |
| Station-level LF for the top PV quartile at night (+33%) | **closed** | P5 station LF rejected (`docs/REJECTED.md`, population-statistics LF) |
| De-duplicate lines metered at both ends before crediting a far end (A-matrix v2) | **verified still absent** | `engine.py:184-189` credits the far end with no de-duplication. Believed harmless today, because the notes record zero both-end edges in v1 (`project_stage2_accuracy.md:104`, not re-verified). **A precondition for any future far-end expansion** |
| Coverage-completeness gate before far-end credit (OCR campaign) | **not yet verified** | a design requirement; nothing to run until improvement candidate 4 brings new data |
| TEPCO's 19 terminal 22 kV stations: downstream check and EGC voltage caliber (backlog #6) | **not yet verified** | |
| Prefecture-level reconciliation split by voltage (backlog #7) | **not yet verified** | |
| Meaning and unit of `meti_demand_stats.pv_reverse_mwh` (macro constraint) | **not yet verified** | it matters to validation, not to the estimate. Validator or platform |
| Transit correction extended beyond Chugoku (national unification) | **stale** | written for `unified_residual_v1`, which the v6.5 engine replaced |
| Capacity × LF level for areas without operating capacity (national unification) | **stale, superseded** | v6.5 levels are capacity × structural LF × P(load) in every area |
| Unify the two `norm2` implementations (29 Hokuriku names differ) | **waiting on the methodology authority** | `docs/BACKLOG.md`. It changes a caliber |
| Kyushu January–March year label | **documented, not re-verified here** | `CLAUDE.md` (*Traps in the data*): fixed in the view by `migrate_004` |

---

## 5. Records that disagree with the data

Found while writing this file. Reported to the project lead (charter §8, hard stop
4); nothing here was changed to make them agree.

| record | says | the data says |
|---|---|---|
| IWA-57, "accuracy reached (2026-07-21)" | annual total within 10% | 9 of 10. Okinawa is at 126% (§1.5). **Confirmed by the project lead on 2026-09-11, relayed by the lead assistant:** 9 of 10 is current, and "all ten within 10%" comes from an older version |
| IWA-57 | monthly CV within 8% | a claim on the harmonized caliber only, and that caliber is being regenerated under the sample standard deviation (§1.6). The raw caliber is `monthly_blind.csv`, now also in the registry. The methodology authority hears the new monthly figures first (decision 0004) |
| IWA-57 | daily within 12%, hourly within 30% | no source file in the repository. **Withdrawn by decision 0004** (§1.7) |
| accuracy notes | TEPCO monthly blind CV 0.121 → 0.100 | **not yet verified.** The notes attribute it to the engine's monthly-factor block; no current file reproduces it. The current raw caliber is `monthly_blind.csv` (§1.6) |
| accuracy notes (v6.3) | 6 of 10 areas in the physical band | 4 of 10 (§1.5) |
| `engine.py:316` comment vs `persist_stage2_fy2024.py:135` | the KNN shape transfer lifts z2 corr 0.538 → 0.745 (39% ≥ 0.8) | the persist parameters and the notes say 0.538 → 0.702 (37%). Two figures for one experiment in current code. The baseline re-score scores the published runs, not that experiment, so neither figure has been re-checked |
| `artifacts/out/MANIFEST.md` | `station_levels_v7.csv` is a P5 experiment in progress | P5 station LF was rejected on 2026-07-18 (`docs/REJECTED.md`) |
| the map (`docs/BACKLOG.md`, decisions) | 「全10地域で誤差10%以内」 ("every one of the ten areas within 10%") | already flagged there. Same fact as the first row <!-- cjk-ok: ja-ui --> |

## 6. Provenance gaps under the accuracy figures

| artefact | gap | whose |
|---|---|---|
| `artifacts/out/micro_accuracy_v62.csv` | **superseded, and closed.** Its replacement, `artifacts/validation/h0/micro_accuracy.csv`, has a generator (`dt/validate/h0_rescore.py`), and since `f830eb4` `gen_key_numbers.py` counts it for `validation_entries` | none |
| `artifacts/out/stage2_monthly_blind.csv` | **closed by IWA-79 (PR [Zetrach-Solution/power-grid-dt-history#27](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/27)).** Persist no longer reads the file, so a re-persist cannot put back the values IWA-81 replaced. The file remains the validator's record, read by `dt/validate/h0_compare.py` and `governance/golden.py` | none |
| `artifacts/out/national_verdict_v5.csv` | no generator. Supplies `lf_adj` for the transfer and for the S1 fallback. It is the structural load-factor regression, which its own columns reproduce, but today's tables no longer reproduce its inputs. **Frozen** as a recorded input (IWA-83); a regenerated version would change the estimate, so it is a challenger under the experiment protocol, not a provenance fix. The provenance entry is platform's | estimation (decision); platform (entry) |
| `artifacts/out/monthly_factor_tepco.json` | no generator. The file first appears at archive commit `89f7a17` (2026-07-18), identical to the committed one, and never changed afterwards. The commit message describes the method: an aggregate-weighted monthly factor for TEPCO z2, 12 points, adopted after a split-half test. The script that computed it was not saved; that commit's `p2_seasonal_alloc.py` writes other files. **Frozen** with that origin note, and its sha256 is pinned in the golden record (IWA-119 row 3). A regenerated factor is a challenger, as above | estimation (decision); platform (entry) |
| `examiner_harmonized_fy2024.csv`, both copies | not regenerated since the move to the sample standard deviation (PR [Zetrach-Solution/power-grid-dt-history#28](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/28)) | validator |
| `occto_*` results of record | cited in `docs/DATA_CONTRACT.md` §3, absent. The daily and hourly claims they backed are withdrawn (decision 0004) | platform |

## 7. Already sunk

See `docs/REJECTED.md`. Before proposing anything, read it.

The notes record four more rejections that are not in it. Their evidence comes
from the notes only and has not been re-verified here. They are candidates for
`docs/REJECTED.md` once confirmed:

- γ concentration damping of PV: fixes the top quartile at midday, but pushes the
  conserved total onto other stations; overall z2 corr 0.702 → 0.660.
- A 50/50 blend of KNN shape and sector curve: dilutes, corr 0.566.
- Decoding abbreviated line-pair names: technically works (26 pairs), archived
  unintegrated for the risk of misassigning about 10 edge stations
  (`tepco_abbr_solved.csv`, not tracked in this repository).
- A single-bank capacity reading, and an N-1 structural reading of capacity.

---

## Appendix: how each figure was produced (2026-09-11)

All read-only. Environment `DT_DB_CONTAINER=pgdt-db`. The worktree `.venv` was
built from `requirements_lock.txt`. `governance/verify.py`: 6/6 PASS, 32/32
contracts. `governance/golden.py --check` (does not run the engine): PASS.

**A1: layer counts, rung 6,270**

```sql
SELECT utility, count(*) FILTER (WHERE src='z1') z1, count(*) FILTER (WHERE src='z1s') z1s,
       count(*) FILTER (WHERE src='z2') z2, count(*) n
FROM lab_data.estimated_demand_fy2024
WHERE ts='2024-04-01 00:00:00' AND run_id LIKE 'stage2_pvaware_fy2024_%'
GROUP BY ROLLUP(utility);
```

**A2: tiers by area, rung 5,964**

```sql
WITH d AS (SELECT DISTINCT node_id, valid_tier FROM canonical.demand),
     f AS (SELECT node_id, min(utility) utility FROM canonical.station_features GROUP BY node_id),
     j AS (SELECT coalesce(f.utility,'UNMATCHED') u, d.valid_tier FROM d LEFT JOIN f USING (node_id))
SELECT CASE WHEN grouping(u)=1 THEN 'ALL' ELSE u END area,
       count(*) FILTER (WHERE valid_tier LIKE 'T1%') t1, count(*) FILTER (WHERE valid_tier LIKE 'T2%') t2,
       count(*) FILTER (WHERE valid_tier LIKE 'T3%') t3, count(*) n
FROM j GROUP BY ROLLUP(u);
```

No node was unmatched.

**A3: station-level summary of the superseded v62 file** (historical; pandas on the file; no truth read)

```python
m = pd.read_csv("artifacts/out/micro_accuracy_v62.csv")
m.groupby(["reg", "mq"]).agg(n=("ape", "size"), ape_med=("ape", "median"), r_med=("r", "median"))
```

**A4: level fallbacks** (in memory; the engine module is imported, nothing is persisted)

```python
from dt.engine.estimate.v6_5 import engine as E
for U in E.REGIONS:
    lev = E.roster_levels(U)
    lv = E._LV[E._LV.utility == U].drop_duplicates("key").set_index("key")
    fb = [k for k in lev.index if k not in lv.index]   # count and sum(lev[fb])
```

**A5: the run registry against the baseline re-score** (as `pgdt_estimation`, after IWA-81)

```python
reg = db.frame("SELECT utility, metrics::text FROM lab_data.estimation_run "
               "WHERE is_published AND run_id LIKE 'stage2_pvaware_fy2024_%'", ["u", "m"])
h0 = pd.read_csv("artifacts/validation/h0/monthly_blind.csv").set_index("utility")
# monthly_blind_cv - month_cv and monthly_blind_ratio_med - ratio_med per area: zero in all ten
```

**Files of record read:** `micro_accuracy_v62.csv`, `national_verdict_v5.csv`,
`national_verdict_v6.csv`, `stage2_monthly_blind.csv`,
`stage2_blend_validation.csv`, `persist_stage2_summary.csv` and
`examiner_harmonized_fy2024.csv`, all under `artifacts/out/`, last changed in git
at `7c6701e` (2026-08-01); and `artifacts/calibration/v6_5.json`.
