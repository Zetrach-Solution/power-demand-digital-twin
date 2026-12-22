# The FY2024 parity fixture of the potential-PV builder

Synthetic, small inputs to the potential-PV builder (`dt/foundation/pv_potential.py`) and the canonical CSV that the builder's
predecessor, `dt/foundation/compute_pv_regional_fy2024.py` at commit 0f7ba61d, produced from them. The output was recorded with
that file's own `rebuild()` and `canonical_csv()`, with its database reader replaced by one that served these files, before any
code changed (#1522, step 1). `tests/unit/test_compute_pv_regional.py` builds FY2024 from the same inputs and requires the
same bytes.

| file | what it stands for |
|---|---|
| `capacity.csv` | the FIT capacity by municipality and size band (`pv1_fit_muni_capacity`), in the query's order |
| `centroids.csv` | the municipal centroids (`canonical.admin_city_simplified`) |
| `sites.csv` | the MSM weather points (`public_data.msm_site`), in the query's order |
| `weather.csv` | MSM weather on the 1st and the 15th of each month of FY2024 (`public_data.msm_weather`) |
| `expected.csv` | the canonical CSV: utility, hour, MW to one decimal, ordered by area and hour |

The inputs exercise the prefecture fallback (a municipality with no centroid), the county strip (a name with a county), and the
coverage rule (an area whose capacity sits mostly on a weather point with no weather is skipped). The values are made up.
