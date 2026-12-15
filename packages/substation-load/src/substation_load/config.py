"""The estimator's configuration and the schema of its learned parameters, as pydantic models.

`Constants` is constants.toml, the one parameter file: the hyperparameters and settings of the
manuscript's parameter table (Appendix A, "Constants of the estimator"), each field's description
giving its origin as the table states it. This module declares their types, reads the file and
sets no value.

`Calibration` is the schema of what the table's values learned from data become: the parameters
`SubstationLoadEstimator.fit` estimates in the calibration area and each model version records
(calibration.json). None of them is configuration. The manuscript's own are a frozen model version
checked in beside this module, published_calibration.json, with its provenance.
"""

from __future__ import annotations

import pathlib
from importlib import resources

from pydantic import BaseModel, ConfigDict, Field

# The ten service areas, by the operator codes used in every input file. Tokyo is the calibration
# area.
AREAS = (
    "TEPCO",
    "KANSAI",
    "CHUBU",
    "TOHOKU",
    "KYUSHU",
    "CHUGOKU",
    "HOKKAIDO",
    "HOKURIKU",
    "SHIKOKU",
    "OKINAWA",
)
CALIBRATION_AREA = "TEPCO"
AREA_NAMES = {
    "HOKKAIDO": "Hokkaido",
    "TOHOKU": "Tohoku",
    "TEPCO": "Tokyo",
    "CHUBU": "Chubu",
    "HOKURIKU": "Hokuriku",
    "KANSAI": "Kansai",
    "CHUGOKU": "Chugoku",
    "SHIKOKU": "Shikoku",
    "KYUSHU": "Kyushu",
    "OKINAWA": "Okinawa",
}
# The fiscal year the estimator covers: 1 April 2024 to 31 March 2025, Japan time (inputs.HOURS).
FISCAL_YEAR = 2024

Pair = tuple[float, float]


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SubstationList(_Section):
    upstream_secondary_kv: list[str] = Field(
        description="Upstream substation: secondary voltage >= 66 kV. Origin: largest listed "
        "distribution substation in Tokyo, 85 MVA."
    )
    upstream_capacity_mw: float = Field(description="Upstream substation: capacity > 150 MW.")
    ehv_supply_secondary_kv_pattern: str = Field(
        description="Extra-high-voltage supply point: secondary voltage 22 or 33 kV only. "
        "Origin: definition."
    )
    distribution_voltage_pattern: str = Field(
        description="A distribution voltage named beside 22 or 33 kV keeps the row."
    )
    excluded_name_pattern: str = Field(
        description="Switching and intermediate stations, by name. Origin: definition."
    )
    cell_size_km: float = Field(description="Supply-area cell size. Origin: census grid.")
    residential_pv_band_kw: float = Field(
        description="Residential PV band: below 10 kW. Origin: registry size band."
    )


class Balance(_Section):
    min_mean_residual_mw: float = Field(
        description="Minimum mean residual: 0.5 MW. Origin: physical."
    )
    sign_flip_mean_residual_mw: float = Field(
        description="Sign flip: annual mean residual < -0.5 MW. Origin: reversed metering."
    )
    class1_ratio: Pair = Field(
        description="Class 1 interval on mean residual / level. Origin: calibration area."
    )
    generator_pattern: str = Field(
        description="Lines to plants, converters and direct customers, by name. Origin: definition."
    )
    tie_pattern: str = Field(description="Ties and interconnections, by name. Origin: definition.")


class Calibration(_Section):
    """The calibration-area constants that have a closed-form fit: the fitted coefficients."""

    beta0: float = Field(
        description="Load-factor model, Eq. (lambda), intercept. Origin: calibration area."
    )
    beta1: float = Field(description="Load-factor model, ln(h/C). Origin: calibration area.")
    beta2: float = Field(description="Load-factor model, ln(e/n). Origin: calibration area.")
    fit_substations: int = Field(description="Substations the load-factor model is fitted on.")
    r_squared: float = Field(description="R^2 of the load-factor model.")
    ln_households_per_capacity_range: Pair = Field(
        description="Clip range of ln(h/C). Origin: range of the fitting sample."
    )
    ln_employees_per_establishment_range: Pair = Field(
        description="Clip range of ln(e/n). Origin: range of the fitting sample."
    )
    calibration_area_load_factor: float = Field(
        description="Lambda_T, metered total over listed capacity, at the configured decimals. "
        "Origin: calibration area."
    )
    area_index_manufacturing_share: float = Field(
        description="Area index, Eq. (lambdaarea), manufacturing share. Origin: calibration area."
    )
    area_index_ln_households_per_capacity: float = Field(
        description="Area index, Eq. (lambdaarea), ln(h/C). Origin: calibration area."
    )
    area_index_pv_per_capacity: float = Field(
        description="Area index, Eq. (lambdaarea), registered PV per capacity. "
        "Origin: calibration area."
    )


class Level(_Section):
    residential_pv_capacity_factor: float = Field(
        description="phi. Origin: the estimator's own PV series."
    )
    calibration_area_load_factor_decimals: int = Field(
        description="Lambda_T is used at this many decimals. Origin: the parameter table."
    )
    circuit_ratio: Pair = Field(
        description="Circuit level acceptance, F/(C lambda). Origin: as the class interval."
    )
    circuit_min_model_level_mw: float = Field(
        description="Circuit level acceptance: modelled level > 0.5 MW."
    )


class Shape(_Section):
    reference_ratio: Pair = Field(
        description="Reference pool: mean residual / level. Origin: calibration area."
    )
    reference_min_mean_gross_mw: float = Field(
        description="Reference pool: mean gross > 0.5 MW. Origin: calibration area."
    )
    reference_max_midday_dip: float = Field(
        description="Reference pool: midday dip <= 15 %. Origin: calibration area."
    )
    midday_hours: list[int] = Field(description="11-14 h. Origin: definition.")
    shoulder_hours: list[int] = Field(description="9, 10, 15 and 16 h. Origin: definition.")
    max_negative_share: float = Field(
        description="Sign condition: negative in <= 1 % of covered hours. Origin: physical."
    )
    references: int = Field(description="Number of references: 5. Origin: calibration area.")
    weight_offset: float = Field(description="Weight 1 / (delta + 0.1). Origin: assumption.")


class PV(_Section):
    commercial_weight_range: Pair = Field(
        description="w_com, solved per area, clipped. Origin: PV registry by size band."
    )


class Implementation(_Section):
    """How the stated rules are evaluated; none of these is a separate rule of the method."""

    covered_hour_min_abs_residual_mw: float
    covered_hour_min_share: float
    reference_pv_feature_level_to_capacity: float
    reference_pv_feature_max: float
    min_reference_pool: int
    circuit_voltage_scope: str
    two_end_live_mw: float
    two_end_min_live_hours: int


class Constants(_Section):
    substation_list: SubstationList
    balance: Balance
    level: Level
    shape: Shape
    pv: PV
    implementation: Implementation


def default_path() -> pathlib.Path:
    """constants.toml as shipped with the package."""
    return pathlib.Path(str(resources.files(__package__).joinpath("constants.toml")))


class PublishedCalibration(_Section):
    """A checked-in model version: the learned parameters and where they come from."""

    provenance: dict[str, str]
    calibration: Calibration


def published_calibration_path() -> pathlib.Path:
    """published_calibration.json as shipped with the package: the manuscript's model version."""
    return pathlib.Path(str(resources.files(__package__).joinpath("published_calibration.json")))


def published_calibration(path: pathlib.Path | str | None = None) -> PublishedCalibration:
    """Read the manuscript's frozen model version (or another checked-in one)."""
    p = published_calibration_path() if path is None else pathlib.Path(path)
    return PublishedCalibration.model_validate_json(p.read_text(encoding="utf-8"))


def load(path: pathlib.Path | str | None = None) -> Constants:
    """Read and validate the parameter file (the packaged constants.toml by default)."""
    import tomllib

    with open(default_path() if path is None else path, "rb") as f:
        return Constants.model_validate(tomllib.load(f))
