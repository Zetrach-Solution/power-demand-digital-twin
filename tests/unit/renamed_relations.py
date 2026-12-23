"""The warehouse relations a later migration renamed, read from the migrations themselves: {old schema.name: new schema.name}.

An applied migration is never edited, so it keeps naming a relation as it was; a grant follows the relation, which the server holds by oid. A test
that holds an applied migration's list to today's code maps that list through `forward` first.
"""

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]
_RENAME = re.compile(r"^ALTER TABLE (\w+)\.(\w+) RENAME TO (\w+);", re.M)

RENAMED = {
    f"{schema}.{old}": f"{schema}.{new}"
    for path in sorted((REPO / "db").glob("migrate_*.sql"))
    for schema, old, new in _RENAME.findall(path.read_text(encoding="utf-8"))
}


def forward(relations):
    """Each relation under its name today."""
    return type(relations)(RENAMED.get(r, r) for r in relations)
