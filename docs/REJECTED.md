# Rejected ideas: what was tried and did not work

**Read this before proposing anything.** Every entry below was implemented and judged against criteria fixed in
advance, then turned down. The less intuitive the result, the more likely it is to be here.

Do not reopen an entry without new evidence. **To reopen one, say first what has changed since last time.**

## Injecting validation data

| What was tried | Verdict | Why |
|---|---|---|
| **k_eff** (inject EGC's single annual figure to absorb the caliber gap) | **Dropped** | Inject the annual figure and the monthly one comes next, with no place to stop (the slope to fitting the answer key). Without any injection, a caliber-by-caliber forensic reading took the ±10% band from 1/9 to **7/9**. **Refusing the injection made both the result and the claim stronger** |
| **Accuracy evaluated with LOO or any leakage** | **A research rule** (decision 0069) | Accuracy is the production estimate against ground truth, nothing else. Kyushu and Kansai have already moved to it. The ban binds research work as its method, not the platform: no contract or gate enforces it, and each model's card and registered evaluation set carry its leakage control |
| `meti_knn` (calibrating the level on METI data held for validation only) | **Gone** | A near-circular step of the old pipeline. The clean-room port removed it together with its target. **Do not go back to fix a target that no longer exists** |
| **Using OCCTO's area load factor for Okinawa's published-loading anchor** (`apply_okinawa_official_load.py`) | **Retired** (2026-08-01) | It computed `level = (op_cap − spare) × LF` with LF taken from avg/max of `public_data.occto_supply_demand` (the area supply-demand record, an examiner statistic). The published capacity itself is a legitimate public source, but **the factor that converts a peak into a mean is an examiner statistic from outside the calibration area**, so an examiner statistic entered the published estimate outside the calibration area. **Okinawa takes the unanchored estimate as it is** (its capture ratio falls outside the band, and that is how far public data alone reaches). To revive the anchor, first show that the load factor can come from a public source that is not an examiner statistic |

## Joint estimation and uncertainty

| What was tried | Verdict | Why |
|---|---|---|
| **Joint WLS (two forms: two-sided and one-sided)** | **Both rejected at the gate** | The level error did not improve (22.2%, unchanged), the nominal 80% interval covered 55%, and it did not transfer. **The limit is the topology, not the refinement of the estimator** (half of the far ends are unpublished). In the one-sided form only 84 of the 511 measurements carried information |
| Transferring the empirical uncertainty band to other areas | **Not possible** | A band whose nominal coverage is 80% in the calibration area collapsed to 14% in a second area. The layer label (z1, z1s, z2) is given out instead of a band |

## Explaining the per-station scatter with public data

| What was tried | Verdict | Why |
|---|---|---|
| Regressing the load factor on demographics | **null** | R² ≤ 0.05 |
| Re-weighting the spatial allocation by land use | **null** | Same as above |
| An urban-density gradient (trained on the measured layer of all ten areas) | **null** | slope ≈ 0 and R² ≤ 0.04 in every area |

**Three nulls.** The public covariates are saturated: they cannot explain the scatter of z2's level. **The pursuit of
z2's correlation stops here** (it has the lowest marginal value). The one path left is data: a larger measured layer.

## Transfer (taking a result out of the calibration area)

| What was tried | Verdict | Why |
|---|---|---|
| **Transferring correction ⑧, the season and hour-band factors** | **Not adopted** | Hokuriku, Okinawa and Tohoku got worse (a different weather year). **Adopted for TEPCO's z2 only.** For the areas it would transfer to, no factors is the canonical state |
| **Transferring the degree-day (HDD/CDD) model** | **Failed** | Applied to every area at once, it improved one area of six. Adopting it for Hokuriku alone (−5.5 pt) was **withdrawn under the one-method principle** |
| A single-area exception as such | **Banned** | Only an improvement that applies in most areas counts as general. **Adopt everywhere or nowhere.** The one exception is TEPCO, the calibration area |

## Extending the topology

| What was tried | Verdict | Why |
|---|---|---|
| **A matrix, far ends v2** (resolving more far ends from the system diagrams) | **Rejected; v1 restored** | A net loss (Kawasaki improved, corr 0.17→0.81; Tsurumi got worse, APE 1.8→15.4, and Tsunohazu, corr 0.87→0.33). **A partially covered R_full is more dangerous than none** |
| **The system-diagram OCR campaign** | **Completed, not adopted** | OCR of 15 documents gave 24,296 labels, but the ruling against ground truth turned it down. It **measured the same wall as v2 above, from another direction** |

## Parts of the model

| What was tried | Verdict | Why |
|---|---|---|
| Equipment capacity as a fourth column of the sector regression | **Removed** | Under the non-negativity constraint capacity took the households' explanatory power, and the household coefficient sat at zero in 81% of hours (0.009 kW per household, 1/30 of reality). **Removing it changes the output by 0.00% in every area** |
| Adding geographic coordinates to the KNN | **Rejected** | corr fell from 0.728 to 0.717 |
| Using the phantom classifier to flag individual stations as idle | **Not possible** | AUC 0.620. **Multiplying capacity by the probability, as an expected value, is fine** (it is well calibrated). It is not used to say which distribution substation is idle |

## Decided not to build

- **An AC power-flow engine for distribution**: the networks are radial and their impedances are not published. A
  demand twin does not need one. Reopened for what-if scenarios by decision 0080 (point 6): a network tier (pandapower)
  waits for network data, since no feeder topology or impedance is published; the first tier is substation-level headroom
- **Merging v5 and v5R**: two products is the right structure. Merging them would damage academic credibility and
  operational usability at the same time
- **Real-time processing**: updates follow the data's own calendar (fiscal year, month). Nobody needs real time
- **Mainstream platform products held back on purpose** (Kubernetes, HA PostgreSQL, a cloud warehouse, a full catalogue, Kafka,
  Flink, Spark, Trino): the reason and the condition that reopens each are in decision 0059, "Deliberate deviations" (point 6)

## Station positions and service areas (2026-11-10, [#289](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/289), [Zetrach-Solution/power-grid-dt-history#1240](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1240))

| What was tried | Verdict | Why |
|---|---|---|
| **Place a station at the nearest GSI "power stations etc." map symbol** | **Rejected** (Validator, 2026-11-10) | The symbol carries no name, so it cannot tell which station it is: it is a geocode by another route, and a name geocode is the suspected origin of the misplaced points. It also marks only some stations: on the GSI standard map at z17 a symbol sits about 40 m from the Naze substation point, and there is nothing at the Kikai distribution tower. The rule would place large stations and leave small ones unplaced, so it is not one rule for every station. A point that fails a validity test is nulled, never replaced. Evidence: `PGDT_state/data_engineer/kikai_2026-11-10/kikai_trace_2026-11-10.md` (addendum) and the two tiles in `national_points/` |
| **Reach = the same part of the land polygon** (`canonical.japan_land`) | **Refused on structure** before any score was looked at | Canals and reclaimed land split cities into separate "islands": one 0.9 km² part of Tokyo harbour land held 2 meshes and 4,892 households with no station on it. Polygon connectivity is not network connectivity. 119,890 households would have gone unallocated. Measured read only: `PGDT_state/estimation_scientist/proposal_area_allocation_2026-11-10.md` |
| **Reach = within the area's largest on-land allocation distance** (derived every run, no typed number) | **Refused on structure** | A maximum is set by one empty mountain mesh, and the outcome flips on metres: in four areas an inhabited island lies within 40 m of it (Rishiri 40.186 vs 40.188 km, Oki-Dogo 19.989 vs 20.021, Yakushima 27.809 vs 27.818, Shodoshima 19.469 vs 19.507). Adopted instead: connectivity through the 1 km land grid (`dt/foundation/area_allocation.py`) |
| **A typed prefecture-to-utility map as the area label** | **Refused** | A map typed from memory is a number somebody once typed. It was wrong in three places found the same day: Niigata (wholly Tohoku's), Nagano (wholly Chubu's), and Kagawa and Ehime, which the utilities' terms split. The label is `dt/foundation/served_prefectures.csv`: 33 of its 55 rows come from the utilities' own wheeling terms and 22 were assigned by elimination |

## How to read this register

What is listed here are **experiments that lost**. Losses are recorded so that nobody walks the same road twice, and
also **because they carry the weight of the claims that won**. We can say that all four independent validation
surfaces were left untouched only because the record of refusing the injection exists.

The detail and the evidence for each entry are in the matching files under `docs/knowledge/` (in particular
`project_stage2_accuracy.md` and `project_dt_product_roadmap.md`). The notes on the validation firewall and on the
one-method principle (`feedback_validation_firewall.md`, `feedback_method_uniformity.md`) moved to the private
operations repository with the agents' operating space (commit 8a3a1d09).
