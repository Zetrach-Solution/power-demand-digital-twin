# The FY2024 parity fixture of the potential-PV builder

Synthetic, small inputs to the potential-PV builder (`dt/foundation/pv_potential.py`) and the canonical CSV that the builder,
with FY2024 typed in it, produced from them at commit 0f7ba61d. The output was recorded with
that file's own `rebuild()` and `canonical_csv()`, with its database reader replaced by one that served these files, before any
code changed (#1522, step 1). `tests/unit/test_compute_pv_regional.py` builds FY2024 from the same inputs and requires the
same bytes.

The weather the output was recorded from (MSM weather, `public_data.msm_weather`, on the 1st and the 15th of each month of
FY2024) is not a file here: it follows a short formula, and `_fy2024_weather()` in that test generates the same rows, so every
input stays in the reviewed diff. No file of this fixture is hidden from review:
`tests/unit/test_review_decision.py::test_only_web_package_lock_and_the_c4_drawio_files_are_marked_generated` fails if any
tracked file other than those is marked `linguist-generated`. The `.gitattributes` line that marked the earlier `weather.csv`
matches no tracked file; agent jobs cannot change `.gitattributes`, so the Lead deletes it.

| file | what it stands for |
|---|---|
| `capacity.csv` | the FIT capacity by municipality and size band (`pv1_fit_muni_capacity`), in the query's order |
| `centroids.csv` | the municipal centroids (`canonical.admin_city_simplified`) |
| `sites.csv` | the MSM weather points (`public_data.msm_site`), in the query's order |
| `expected.csv` | the canonical CSV: utility, hour, MW to one decimal, ordered by area and hour |

The inputs exercise the prefecture fallback (a municipality with no centroid), the county strip (a name with a county), and the
coverage rule (an area whose capacity sits mostly on a weather point with no weather is skipped). The values are made up.
