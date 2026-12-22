"""The modification-type contract (decision 0081 point 1): a pydantic model plus one function, `apply(base_case, spec) -> delta`.

A modification type is a `ModificationType` registered in the Python entry-point group `pddt.scenarios` (its package's `pyproject.toml`,
`[project.entry-points."pddt.scenarios"]`). The entry point's name is the value of the model's `type` field, the discriminator of the
scenario spec's modifications. Discovery is `importlib.metadata.entry_points`; there is no other registry.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any

from pydantic import BaseModel

from pddt_scenarios.base_case import BaseCase, Delta

ENTRY_POINT_GROUP = "pddt.scenarios"
DISCRIMINATOR = "type"


@dataclass(frozen=True)
class ModificationType[M: BaseModel]:
    """One kind of change a scenario may list: its pydantic model, and the function that turns a base case and one modification into a delta.

    `size_field` names the model's field that is the project's size in kW, the one `engine.sweep` scales for the sensitivity curve; None
    for a type with no such size, which gives no curve."""

    model: type[M]
    apply: Callable[[BaseCase, M], Delta]
    size_field: str | None = None

    @property
    def name(self) -> str:
        """The value of the model's `type` field: the discriminator, and the entry point's name."""
        default = self.model.model_fields[DISCRIMINATOR].default
        if not isinstance(default, str):
            raise TypeError(
                f"{self.model.__name__}: the field {DISCRIMINATOR!r} needs a string default"
            )
        return default


@functools.cache
def modification_types() -> dict[str, ModificationType[Any]]:
    """Every installed modification type, by name, sorted by name. Loaded once per process.

    Raises TypeError when an entry point of the group is not a `ModificationType`, or when its name is not its model's `type`.
    """
    found: dict[str, ModificationType[Any]] = {}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        mt = ep.load()
        if not isinstance(mt, ModificationType):
            raise TypeError(f"entry point {ep.name!r} ({ep.value}) is not a ModificationType")
        if mt.name != ep.name:
            raise TypeError(
                f"entry point {ep.name!r} ({ep.value}) registers a model whose type is {mt.name!r}"
            )
        found[ep.name] = mt
    return dict(sorted(found.items()))


def apply_modification(base_case: BaseCase, modification: BaseModel) -> Delta:
    """The delta of one modification of any registered type on the base case."""
    name = getattr(modification, DISCRIMINATOR)
    return modification_types()[name].apply(base_case, modification)
