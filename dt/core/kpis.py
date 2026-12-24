"""The eight accuracy KPIs' names (the project lead's ruling of #1100), shared by the scorer and the run record.

The evaluation harness (`dt/validate/evaluation_harness.py`) computes them; the run record (`dt/registry/tracking.py`) logs the harness's
results under these names. The table lives here, in `dt.core`, so the run record, which the engine imports, reads no module of `dt.validate`
(import-linter's `engine-no-validator` contract, `pyproject.toml`).
"""

# (name, label, greater is better), in the reference evaluator's order
KPIS = (
    ("hourly_error_rate_pct", "Hourly error rate (%)", False),
    ("monthly_error_rate_pct", "Monthly error rate (%)", False),
    ("annual_error_rate_pct", "Annual error rate (%)", False),
    ("peak_error_rate_pct", "Peak error rate (%)", False),
    ("hourly_absolute_error_mw", "Hourly absolute error (MW)", False),
    ("annual_absolute_error_mw", "Annual absolute error (MW)", False),
    ("peak_absolute_error_mw", "Peak absolute error (MW)", False),
    ("correlation", "Correlation", True),
)
NAMES = tuple(name for name, _, _ in KPIS)
