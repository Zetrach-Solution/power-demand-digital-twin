"""The scenario spec (decision 0081 point 1): a base case, an ordered list of typed modifications, and parameters.

`ScenarioSpec` is a pydantic v2 model. Its modifications are a discriminated union, on the field `type`, over the modification types
installed in the entry-point group `pddt.scenarios` (`pddt_scenarios.contract`), built once when this module is imported.
`spec_json_schema()` is its JSON Schema: the one schema of a scenario, which the Airflow Param schema of `scenario_run` and the API's
request body both use. `spec_hash()` is its identity: the SHA-256 of its RFC 8785 canonical JSON.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Annotated, Any, Union

import rfc8785
from pydantic import BaseModel, ConfigDict, Field, field_validator

from pddt_scenarios.contract import DISCRIMINATOR, modification_types

_FROZEN = ConfigDict(extra="forbid", frozen=True)

I_JSON_INT = 2**53 - 1
"""The largest integer RFC 8785 writes exactly (the I-JSON range, RFC 7493); a larger one has no canonical form."""


class BaseCaseRef(BaseModel):
    """The versioned base case a scenario changes: a registered model, resolved through its MLflow alias, and a weather year."""

    model_config = _FROZEN

    model_name: str = Field(
        min_length=1, description="The registered estimate model's name in the MLflow registry."
    )
    alias: str = Field(
        default="champion",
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


def _modification_union() -> Any:
    """The type of one modification: the discriminated union over the installed modification types' models."""
    models = tuple(mt.model for mt in modification_types().values())
    if not models:
        raise RuntimeError(
            "no modification type is installed in the entry-point group pddt.scenarios: "
            "install the package (uv pip install -e packages/scenario-engine --no-deps)"
        )
    # pydantic takes a discriminator only over two or more variants; the one model's Literal `type` still holds.
    if len(models) == 1:
        return models[0]
    return Annotated[Union[models], Field(discriminator=DISCRIMINATOR)]  # noqa: UP007 (a runtime tuple of types)


if TYPE_CHECKING:
    Modification = BaseModel
else:
    Modification = _modification_union()


class ScenarioSpec(BaseModel):
    """A scenario: the base case it changes, its modifications in the order they apply, and its parameters."""

    model_config = _FROZEN

    base_case: BaseCaseRef
    modifications: list[Modification] = Field(
        default_factory=list,
        description="The modifications, applied in this order. An empty list is the empty scenario delta: the base case itself.",
    )
    parameters: dict[str, str | int | float | bool] = Field(
        default_factory=dict, description="The run's parameters, by name."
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
