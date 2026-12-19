# artifacts/out: which files are current

This folder mixes files of record with intermediate CSVs from earlier iterations.
**Only the files in the first two tables may be cited as current.** Everything else
is a historical version or the trace of an experiment; do not build products on it
(`docs/DATA_CONTRACT.md` §3). Published headline figures come from
`docs/key_numbers.json` and nowhere else.

The "written by" and "read by" columns come from the code, not from memory: each
module that names the file, split by whether that line writes it. Checked
2026-09-11 (IWA-87).

The module classifier (`governance/classify_modules`) reads this file to decide which
modules are load-bearing. It treats everything above the "Historical" heading as
current, and counts any module named with its `.py` suffix there as declared. So keep
the heading, and name a module with `.py` only in the tables, where it writes or reads
the file.

## Current: files of record and engine inputs

| file | what it is | written by | read by |
|---|---|---|---|
| `station_levels_v6.csv` | per-station level (the engine's input); in the private data root, not tracked (`docs/DATA_CONTRACT.md` §5.4) | `dt/training/p0_phantom_lf.py` | `dt/engine/estimate/v6_5/engine.py`, `dt/training/p5_station_lf.py` |
| `hourshape_factor_tepco.json` | ⑧ time-of-day correction coefficients (TEPCO z2 only) | `dt/training/p7_hourshape_tepco.py` | `dt/engine/estimate/v6_5/engine.py` |
| `tepco_edges_raw.csv` | TEPCO edge table (measured station to far-end station); input to the residual method's full-topology KCL (A matrix v1) | `dt/foundation/tepco_amatrix_build.py` | `dt/engine/estimate/v6_5/engine.py`, `dt/foundation/keitozu_far_solve.py`, `dt/foundation/keitozu_integrate.py`, `dt/foundation/tepco_amatrix_kcl.py`, `dt/foundation/tepco_far_resolve_v2.py` |
| `stage2_monthly_blind.csv` | monthly validation summary, the validator's record. Persist copied it into the run registry until IWA-79 and no longer reads it | `dt/validate/stage2_monthly_blend.py` | `dt/validate/h0_compare.py`, `governance/golden.py` |
| `stage2_blend_validation.csv` | monthly validation detail (validation side) | `dt/validate/stage2_monthly_blend.py` | — (a record) |
| `national_verdict_v6.csv` | capture by area, the latest check; the ratio to EGC lives here | `dt/training/p0_phantom_lf.py` | — (a report) |
| `examiner_harmonized_fy2024.csv` | the monthly comparison after meter-reading harmonization; `alpha` feeds the v5R reconciliation | `dt/validate/examiner_harmonize.py` | `dt/foundation/build_v5r_reconciled.py`, `dt/validate/h0_compare.py` |
| `persist_stage2_summary.csv` | the record of each persist run | `pipelines/persist_stage2_fy2024.py` | — (a record) |
| `keitozu_labels.csv` | labels read from the system diagrams (register evidence); in the private data root, not tracked (`docs/DATA_CONTRACT.md` §5.4) | `dt/foundation/keitozu_ocr.py` | `dt/foundation/keitozu_far_solve.py` |
| `keitozu_far_proposals.csv` | far-end station proposals from the system diagrams; in the private data root, not tracked (`docs/DATA_CONTRACT.md` §5.4) | `dt/foundation/keitozu_far_solve.py` | `dt/foundation/keitozu_integrate.py` |

The validator's `coverage_reconcile` (line 104) also looks for
`examiner_harmonized_fy2024.csv`, under `dt/validate/out/`. That folder does not exist,
so it reads nothing today.

## Current, with no generator in this repository

The engine or a published figure depends on these, and the code that made them is
missing. Each is listed under Provenance gaps in `docs/MODEL_CARD.md` so that the gap
stays visible (IWA-83).

| file | what it is | read by | status |
|---|---|---|---|
| `national_verdict_v5.csv` | `lf_adj` per area, used for the level transfer and the S1 fallback | `dt/engine/estimate/v6_5/engine.py`, `dt/training/p0_phantom_lf.py`, `dt/validate/stage2_monthly_blend.py` | no generator here or in the archive. It was listed as historical until 2026-09-11, while the engine read it every run |
| `monthly_factor_tepco.json` | ⑧ monthly P2 coefficients (TEPCO z2 only, calibrated on TEPCO truth) | `dt/engine/estimate/v6_5/engine.py`, `dt/training/dd_monthly_factor.py` | no generator here or in the archive |
| `micro_accuracy_v62.csv` | per-station accuracy, v6.2 (1,678 rows); in the private data root, not tracked | `dt/validate/h0_compare.py`, `dt/validate/h0_rescore.py` | kept for comparison only. The published number of validated stations now comes from the generated `artifacts/validation/h0/micro_accuracy.csv` (`dt/validate/h0_rescore.py`) |

## The migration audit of 2026-07-28

Two files of record were missing after the clean-room migration: `tepco_edges_raw.csv`
and `stage2_monthly_blind.csv`.

The missing `tepco_edges_raw.csv` did the damage. An exception swallowed its absence
and the engine fell back to `own_all` without a word: APE went from 17.8% to 26.5%, and
the correlation from 0.640 to 0.516. The engine now stops when the file is missing, and
the fallback is allowed only explicitly, with `DT_ALLOW_TEPCO_OWNALL=1`. Contract C16b
checks that both files stay tracked in git.

`stage2_monthly_blind.csv` is produced by `stage2_monthly_blend.py`. Until IWA-79 (#27),
`persist_stage2_fy2024.py` copied it into the run registry, and a bundled copy seeded the
first run to break that loop. Persist no longer reads it, so the loop is gone. The file
stays tracked because the golden reference and `h0_compare.py` read it, and contract C16b
requires it (`REQUIRED` in `governance/data_files.py`).

## Historical (not to be cited; not deleted)

- `national_verdict_v4.csv`, `lf_transfer_verdict*.csv`, `p1_*` to `p7_*`,
  `bottomup_blind_*`, `gpn_*`, `stage2_accuracy_*` (experiments up to v6.2), and others.
- Old scripts still read some of these, so the files are not moved. This manifest,
  not the folder, decides what is current.

`station_levels_v7.csv`, the candidate levels of the P5 experiment (rejected; written by
p5_station_lf, read by nothing), is in the private data root and not tracked.

### Tracked, but read by nothing

| file | what it is | written by |
|---|---|---|
| `seasonal_factor_tepco.json` | seasonal coefficients. Listed as current until 2026-09-11; nothing in the code reads it | — |
| `gpn_caliber_diag.csv` | a caliber diagnostic; nothing in the code reads it (its one reader left main with `legacy/`) | — |

**Upkeep:** when an engine or validation change replaces a file of record, update
these tables in the same commit.
