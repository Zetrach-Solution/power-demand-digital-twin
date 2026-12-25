"""The scenario spec (decision 0081 point 1): a base case, an ordered list of typed modifications, and parameters.

`ScenarioSpec` is a pydantic v2 model. Its modifications are a discriminated union, on the field `type`, over the modification types
installed in the entry-point group `pddt.scenarios` (`pddt_scenarios.contract`), built once when this module is imported.
`spec_json_schema()` is its JSON Schema: the one schema of a scenario, which the Airflow Param schema of `scenario_run` and the API's
request body both use. `spec_hash()` is its identity: the SHA-256 of its RFC 8785 canonical JSON.

The input bounds and the per-run cost cap (decision 0081 point 6) are declared in `pddt_scenarios.limits` and re-exported here; the models
apply them, so validating through `ScenarioSpec` is the one check. `run_cost()` is a spec's cost: its distinct stations times its
modifications.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import TYPE_CHECKING, Annotated, Any, Self, Union

import rfc8785
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from pddt_scenarios.contract import DISCRIMINATOR, modification_types
from pddt_scenarios.d3_added_storage import PriceValue
from pddt_scenarios.limits import (
    ALIAS_MAX,
    CUSTOM_PROFILES_MAX,
    MODEL_NAME_MAX,
    MODEL_NAME_PATTERN,
    MODIFICATIONS_MAX,
    PARAMETER_NAME_MAX,
    PARAMETER_NAME_PATTERN,
    PARAMETER_TEXT_MAX,
    PARAMETERS_MAX,
    PRICE_YEN_PER_KWH_MAX,
    PUBLISHED_WEATHER_YEAR,
    RUN_COST_MAX,
    SHAPE_HOURS_MAX,
    SIZE_KW_MAX,
    SPEC_JSON_BYTES_MAX,
    STATION_ID_MAX,
    STATION_ID_PATTERN,
    STATIONS_ROUNDED_UP,
    TRANSFORMER_KVA_LARGEST,
)

__all__ = [
    "ALIAS_MAX",
    "CUSTOM_PROFILES_MAX",
    "I_JSON_INT",
    "MODEL_NAME_MAX",
    "MODEL_NAME_PATTERN",
    "MODIFICATIONS_MAX",
    "PARAMETERS_MAX",
    "PARAMETER_NAME_MAX",
    "PARAMETER_NAME_PATTERN",
    "PARAMETER_TEXT_MAX",
    "PRICE_YEN_PER_KWH_MAX",
    "RUN_COST_MAX",
    "SHAPE_HOURS_MAX",
    "SIZE_KW_MAX",
    "SPEC_JSON_BYTES_MAX",
    "PUBLISHED_WEATHER_YEAR",
    "STATIONS_ROUNDED_UP",
    "STATION_ID_MAX",
    "STATION_ID_PATTERN",
    "TRANSFORMER_KVA_LARGEST",
    "BaseCaseRef",
    "Modification",
    "ScenarioSpec",
    "build_version",
    "canonical_json",
    "model_name_of",
    "run_cost",
    "spec_hash",
    "spec_json_schema",
]

_FROZEN = ConfigDict(extra="forbid", frozen=True)

I_JSON_INT = 2**53 - 1
"""The largest integer RFC 8785 writes exactly (the I-JSON range, RFC 7493); a larger one has no canonical form."""


class BaseCaseRef(BaseModel):
    """The versioned base case a scenario changes: a registered model, resolved through its MLflow alias, and a weather year."""

    model_config = _FROZEN

    model_name: str = Field(
        min_length=1,
        max_length=MODEL_NAME_MAX,
        pattern=MODEL_NAME_PATTERN,
        description="The registered estimate model's name in the MLflow registry.",
    )
    alias: str = Field(
        default="champion",
        max_length=ALIAS_MAX,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="The MLflow alias resolved to a version and run when the run starts: models:/<model_name>@<alias>.",
    )
    weather_year: int = Field(
        ge=1940, le=2100, description="The year of weather the base case is driven by."
    )

    @property
    def model_uri(self) -> str:
        """The MLflow model URI of the base case: `models:/<model_name>@<alias>`."""
        return f"models:/{self.model_name}@{self.alias}"


# The published base case's names, here rather than in `pddt_scenarios.pub_source` (which uses them) so that the API, which may import this module
# and no model code (decision 0081 point 5.2), serves the one composition and the one weather year (PUBLISHED_WEATHER_YEAR, declared in `limits`).


def _fiscal_year_hours(fy: int) -> int:
    """The hours of fiscal year `fy`, 1 April to 31 March, from the calendar. `dt.core.fiscal_calendar.fiscal_year_hours` (#1905)
    restated, as `base_case.HOURS` is, because this package may not import `dt`; a test holds the two equal."""
    return 24 * (date(fy + 1, 4, 1) - date(fy, 4, 1)).days


def build_version(model_name: str, version: str) -> str:
    """A model version's `metadata.build_info.estimate_version`, `<model_name>.<version>`, as `dt/publish/build_record.py` writes it."""
    return f"{model_name}.{version}"


def model_name_of(estimate_version: str) -> str | None:
    """The model name in a build's `estimate_version`, the inverse of `build_version`: all before the last dot, where what follows is an MLflow
    registry version (digits) and what precedes is a name `BaseCaseRef` takes (a name may hold dots). None for any other form."""
    name, sep, version = estimate_version.rpartition(".")
    if not (sep and version.isascii() and version.isdigit()):
        return None
    if len(name) > MODEL_NAME_MAX or not re.fullmatch(MODEL_NAME_PATTERN, name):
        return None
    return name


def _modification_union() -> Any:
    """The type of one modification: the discriminated union over the installed modification types' models."""
    models = tuple(mt.model for mt in modification_types().values())
    if not models:
        raise RuntimeError(
            "no modification type is installed in the entry-point group pddt.scenarios: "
            "install the repository (uv pip install -e . --no-deps --no-build-isolation)"
        )
    # pydantic takes a discriminator only over two or more variants; the one model's Literal `type` still holds.
    if len(models) == 1:
        return models[0]
    return Annotated[Union[models], Field(discriminator=DISCRIMINATOR)]  # noqa: UP007 (a runtime tuple of types)


if TYPE_CHECKING:
    Modification = BaseModel
else:
    Modification = _modification_union()


ParameterName = Annotated[
    str, StringConstraints(max_length=PARAMETER_NAME_MAX, pattern=PARAMETER_NAME_PATTERN)
]
ParameterValue = (
    Annotated[str, Field(max_length=PARAMETER_TEXT_MAX)]
    | int
    | Annotated[float, Field(allow_inf_nan=False)]
    | bool
)


class ScenarioSpec(BaseModel):
    """A scenario: the base case it changes, its modifications in the order they apply, its parameters, and the run's one price curve
    (`price_yen_per_kwh`), which `engine.run` gives every arbitrage store that carries none of its own. With neither, a store trades the
    JEPX area price of its station's area for the weather year's fiscal year (`BaseCase.area_price`)."""

    model_config = _FROZEN

    base_case: BaseCaseRef
    modifications: list[Modification] = Field(
        default_factory=list,
        max_length=MODIFICATIONS_MAX,
        description="The modifications, applied in this order. An empty list is the empty scenario delta: the base case itself.",
    )
    parameters: dict[ParameterName, ParameterValue] = Field(
        default_factory=dict,
        max_length=PARAMETERS_MAX,
        description="The run's parameters, by name.",
        # pydantic writes a key's pattern as patternProperties, which a JSON Schema validator does not apply to the names themselves:
        # propertyNames carries the pattern too, so a client refuses the names the model refuses.
        json_schema_extra={
            "propertyNames": {"maxLength": PARAMETER_NAME_MAX, "pattern": PARAMETER_NAME_PATTERN}
        },
    )
    price_yen_per_kwh: list[PriceValue] | None = Field(
        default=None,
        max_length=SHAPE_HOURS_MAX,
        exclude_if=lambda price: price is None,
        description=(
            "The run's one price curve, shared by every arbitrage store that carries none of its own: the developer's own price in yen "
            "per kWh in each hour of the weather year's fiscal year from its first hour; a negative price is allowed. Only with an "
            "arbitrage store, and left out of the canonical JSON when absent. Absent, and absent on a store, the store trades the "
            "JEPX day-ahead area price of its station's area for that fiscal year."
        ),
    )

    @field_validator("parameters")
    @classmethod
    def _integers_have_a_canonical_form(
        cls, value: dict[str, str | int | float | bool]
    ) -> dict[str, str | int | float | bool]:
        for name, v in value.items():
            if isinstance(v, int) and not isinstance(v, bool) and abs(v) > I_JSON_INT:
                raise ValueError(
                    f"parameter {name!r}: an integer of magnitude beyond 2**53 - 1 has no canonical JSON (RFC 8785)"
                )
        return value

    @model_validator(mode="after")
    def _within_the_cost_cap(self) -> Self:
        cost = run_cost(self)
        if cost > RUN_COST_MAX:
            raise ValueError(
                f"the run's cost, {_stations(self)} stations times {len(self.modifications)} modifications = {cost}, "
                f"is over the cap of {RUN_COST_MAX} per run (pddt_scenarios.limits.RUN_COST_MAX)"
            )
        return self

    @model_validator(mode="after")
    def _custom_profiles_span_the_weather_year(self) -> Self:
        # A custom load profile (D2's shape_kw), a storage operating schedule and a price curve (D3's schedule_kw and price_yen_per_kwh)
        # are each one value per hour of the year, and so is the run's one price curve.
        hours = _fiscal_year_hours(self.base_case.weather_year)
        what = {
            "shape_kw": "custom profile",
            "schedule_kw": "storage operating schedule",
            "price_yen_per_kwh": "price curve",
        }
        custom: list[tuple[int | None, str, list[float]]] = [
            (i, name, s)
            for i, m in enumerate(self.modifications)
            for name in what
            if (s := getattr(m, name, None)) is not None
        ]
        # The run's one curve counts once, however many stores take it.
        if self.price_yen_per_kwh is not None:
            custom.append((None, "price_yen_per_kwh", self.price_yen_per_kwh))
        if len(custom) > CUSTOM_PROFILES_MAX:
            raise ValueError(
                f"{len(custom)} custom load profiles, storage operating schedules and price curves, over the {CUSTOM_PROFILES_MAX} one spec carries "
                "(pddt_scenarios.limits.CUSTOM_PROFILES_MAX)"
            )
        for position, name, shape in custom:
            if len(shape) != hours:
                where = "the run's" if position is None else f"modification {position}: the"
                raise ValueError(
                    f"{where} {what[name]} has {len(shape)} hourly values, and fiscal year "
                    f"{self.base_case.weather_year} has {hours} hours"
                )
        return self

    @model_validator(mode="after")
    def _one_price_curve_for_each_arbitrage_store(self) -> Self:
        # An arbitrage store trades its own price curve or the run's, never both; the run's curve is only for arbitrage stores. A store with
        # neither trades its station's area price (`BaseCase.area_price`, the JEPX day-ahead price the job attaches), or is not dispatched.
        arbitrage = [
            (i, m)
            for i, m in enumerate(self.modifications)
            if getattr(m, "dispatch", None) == "arbitrage"
        ]
        shared = self.price_yen_per_kwh is not None
        if shared and not arbitrage:
            raise ValueError(
                "price_yen_per_kwh is the arbitrage dispatch's: the spec holds no arbitrage store to take it"
            )
        for position, m in arbitrage:
            own = getattr(m, "price_yen_per_kwh", None) is not None
            if own and shared:
                raise ValueError(
                    f"modification {position}: the arbitrage store carries its own price_yen_per_kwh and the spec carries one: give one"
                )
        return self

    @model_validator(mode="after")
    def _no_pv_after_a_peak_shaving_or_capture_store(self) -> Self:
        # A peak-shaving store recharges from the grid in any hour under the margin, so a PV listed after it could find less export to
        # take and be curtailed more by a larger store; listed before it, the PV's curtailment is set first (`engine`'s composition rule).
        # A capture store charges only from the curtailment of the PVs listed before it: it needs one, and one store takes it all.
        # A schedule store follows its own plan and reads no flow of the frame, so it adds no order rule.
        # An arbitrage store reads the flow to clip its plan at the margin and discharges in a day's dearest hours, PV hours included,
        # so a PV listed after it would find more reverse flow and be curtailed more by a larger store: it takes the peak-shaving rule.
        stores = {"peak_shave": "peak-shaving", "capture": "capture", "arbitrage": "arbitrage"}
        first: tuple[int, str] | None = None
        captured: int | None = None
        pv = False
        for position, m in enumerate(self.modifications):
            mode = getattr(m, "dispatch", None)
            if mode == "capture":
                if captured is not None:
                    raise ValueError(
                        f"modification {position} is a second capture store, after the one at {captured}: list one"
                    )
                if not pv:
                    raise ValueError(
                        f"modification {position} is a capture store with no add_pv before it: list the add_pv first"
                    )
                captured = position
            if mode in stores and first is None:
                first = (position, stores[mode])
            elif first is not None and getattr(m, "type", None) == "add_pv":
                raise ValueError(
                    f"modification {position} adds PV after the {first[1]} store at {first[0]}: list every add_pv before it"
                )
            pv = pv or getattr(m, "type", None) == "add_pv"
        return self


def _stations(spec: ScenarioSpec) -> int:
    return len({getattr(m, "station_id", None) for m in spec.modifications})


def run_cost(spec: ScenarioSpec) -> int:
    """The spec's cost (decision 0081 point 6): its distinct stations times its modifications, the two numbers the run row stores. The
    empty spec costs 0. `ScenarioSpec` refuses a spec whose cost is over `RUN_COST_MAX`."""
    return _stations(spec) * len(spec.modifications)


def spec_json_schema() -> dict[str, Any]:
    """The JSON Schema of `ScenarioSpec`, for validation (pydantic's default mode)."""
    return ScenarioSpec.model_json_schema()


def canonical_json(spec: ScenarioSpec) -> bytes:
    """The spec's RFC 8785 canonical JSON (JSON Canonicalization Scheme), defaults included, so that a value left out and the same value
    written out are one spec."""
    return rfc8785.dumps(spec.model_dump(mode="json"))


def spec_hash(spec: ScenarioSpec) -> str:
    """The spec's identity: the SHA-256 of its canonical JSON, as 64 lowercase hex digits."""
    return hashlib.sha256(canonical_json(spec)).hexdigest()
