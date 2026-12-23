"""The substation load engine's input folder, exported from its contracted dbt models (decision 0080 points 2 and 3, #1205).

The engine (packages/substation-load) reads Parquet files from a folder (`substation_load.inputs.InputLocation`); the warehouse holds
those inputs as dbt models with enforced contracts, `dbt/models/engine_inputs/substation_load/`. This module turns the models into the
folder, so the engine stays a reader of files:

    python -m dt model-inputs export --out DIR --fiscal-year N

As a task, `pgdt_pins.task(..., "dt.registry.model_inputs:main", args="export --out DIR --fiscal-year N")`: the module has no `__main__`
guard (the entry-point hook of .pre-commit-config.yaml), so `main` is the callable a DAG runs and `python -m dt` the verb a person types.

One folder is one fiscal year. A model with the column `fiscal_year` is year-bearing: its query adds `fiscal_year = %s`, bound to N, and
the column is left out of the file, so each file's columns are the engine's (and its key, without the year, its row order). The line
flows must carry the year. An area with no line flows for the year is not exported ("no line flows for FY<N>"), nor is a PV potential,
a set of PV size bands or a set of commercial PV cells with no rows for the year ("no rows of <model> for FY<N>"): the engine would read
it as zero PV, the year has no 30 September snapshot of Table B, or its facility list is not geocoded yet (#1963). Only these four are
`ROWS_REQUIRED`; any other year-bearing file is written as it is, empty included (an empty Tokyo duplicate-series list means no
duplicate that year).

`--areas A,B` (default: every area) exports the line flows of those areas only; the other areas' files are listed under `not_requested`,
since the engine reads an area's flows only when it estimates that area.

The models come from `_substation_load__models.yml` and nowhere else: every model with `meta.engine_input` is exported to that file, its
columns in contract order, its rows in the order of its key (the columns of its `dbt_utils.unique_combination_of_columns` test, or of
its `unique` column test), since a view has no row order. A model added there is exported with no change here. The relation read is the
model's view in the prod target's schema, `vars.target_schemas.prod` of `dbt/dbt_project.yml`; a model whose properties name another
schema or database is refused, so nothing outside that schema (no `validation`, no truth) is ever read.

`line_flows/<AREA>.parquet` is one model for ten files: one query per area, `WHERE utility = %s`, in the order of
`substation_load.config.AREAS`. The engine names each file by the area's code, the value of `utility` (`inputs.LineFlows`), so the
code is the file name and no mapping is involved. One area is read at a time.

Each frame is checked with the engine's own schema (`substation_load.schemas`, by the mapping `inputs.INPUT_FILES` uses, and
`schemas.LINE_FLOWS` for the flows) before it is written: first the contract's empty frame, before any query, then every chunk as it
arrives. A model that does not match is not written, nothing is changed to make it match, and it is reported. The file is written as
`<file>.part` and renamed only when every row passed.

The content hash. Each file's SHA-256 is taken over a canonical text of its rows, streamed chunk by chunk as the rows arrive, so no
single value ever holds a whole table:

    a header line, the column names in contract order joined by ","; then one line per row, in key order:
    CSV (RFC 4180 quoting with '"', only where a field needs it), fields in contract column order, separated by ",", each line
    ended by "\\n"; NULL as \\N; double precision as printf "%.17g"; bigint in decimal; timestamp as "%Y-%m-%dT%H:%M:%S.%f"
    (microseconds); boolean as True or False; text as it is, UTF-8.

The text is the same whatever the chunk size, so the hash is too. `content_hash(path)` reads an exported file back and gives the same
hash, so any copy of the folder can be checked later.

`MANIFEST.json` in the folder records the fiscal year and each area's line-flow row count; for each file written, its model, key, row
count and hash, with the git commit; and every engine
input file not written, with the reason: no contracted model yet (the design note's open rows), or the model's failure. The command
exits non-zero when any built model failed. The DAG slice logs the manifest to the MLflow run (docs/proposals/2026-12-15_engine_input_contracts.md,
"Inputs from the warehouse").

The warehouse is reached through dt/db only (concern sql_access): names composed with `dt.db.sql`, every value bound. `export` takes
the query function as `read`, so a test needs no database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from pandera.errors import SchemaError, SchemaErrors

from substation_load import inputs, schemas
from substation_load.config import AREAS

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROJECT_FILE = ROOT / "dbt" / "dbt_project.yml"
MODELS_FILE = (
    ROOT / "dbt" / "models" / "engine_inputs" / "substation_load" / "_substation_load__models.yml"
)
DESIGN_NOTE = "docs/proposals/2026-12-15_engine_input_contracts.md"
MANIFEST = "MANIFEST.json"
LINE_FLOWS = "line_flows/<AREA>.parquet"
AREA_COLUMN = "utility"
YEAR_COLUMN = "fiscal_year"
# the year-bearing inputs where no rows means "not computed for the year", never "none that year"
ROWS_REQUIRED = frozenset(
    {
        LINE_FLOWS,
        "area_pv_potential.parquet",
        "pv_registry_size_bands.parquet",
        "pv_capacity_commercial_cells.parquet",
    }
)
CHUNK_ROWS = 200_000
# The one reader of the prod target's schema, the engine's login (decision 0089, the project lead's; the design note, "For the Lead", step 4): dbt grants it
# SELECT on the engine input models and USAGE on the schema, on the prod target only (dbt/dbt_project.yml, engine_inputs).
READER_ROLE = "pgdt_engine"

# The contract's data types and the Parquet types the engine's files store (an hour at millisecond resolution, schemas.Hour).
ARROW_TYPES = {
    "text": pa.string(),
    "bigint": pa.int64(),
    "double precision": pa.float64(),
    "timestamp": pa.timestamp("ms"),
    "boolean": pa.bool_(),
}
# The canonical row form of the hash (the module docstring).
CSV_FORM: dict[str, Any] = {
    "index": False,
    "header": False,
    "sep": ",",
    "na_rep": "\\N",
    "float_format": "%.17g",
    "date_format": "%Y-%m-%dT%H:%M:%S.%f",
    "lineterminator": "\n",
    "quotechar": '"',
    "encoding": "utf-8",
}
_BOOLEANS = {"t": True, "f": False, "true": True, "false": False, True: True, False: False}

# read(query, column names, params) -> the rows, as frames in order (one or more): dt/db by default, a fake in the tests.
Read = Callable[[Any, Sequence[str], Sequence[Any]], Iterable[pd.DataFrame]]


@dataclass(frozen=True)
class Model:
    """One contracted model of the engine's inputs, as its properties file declares it."""

    name: str
    engine_input: str
    key: tuple[str, ...]
    columns: tuple[tuple[str, str], ...]  # (name, data_type), contract order
    elsewhere: str | None = None  # the schema or database the properties name, when they name one

    @property
    def names(self) -> list[str]:
        return [c for c, _ in self.columns]

    @property
    def by_year(self) -> bool:
        return YEAR_COLUMN in self.names

    def in_file(self) -> Model:
        """The model as the engine's file holds it: without the year column, which the export binds."""
        return replace(
            self,
            key=tuple(k for k in self.key if k != YEAR_COLUMN),
            columns=tuple(c for c in self.columns if c[0] != YEAR_COLUMN),
        )


def _tests(node: dict[str, Any]) -> list[Any]:
    return list(node.get("data_tests") or []) + list(node.get("tests") or [])


def _key(model: dict[str, Any]) -> tuple[str, ...]:
    """The columns of the model's uniqueness test: dbt_utils.unique_combination_of_columns, else a column's `unique`."""
    for test in _tests(model):
        if isinstance(test, dict) and "dbt_utils.unique_combination_of_columns" in test:
            spec = test["dbt_utils.unique_combination_of_columns"] or {}
            columns = (spec.get("arguments") or {}).get("combination_of_columns") or spec.get(
                "combination_of_columns"
            )
            return tuple(columns or ())
    for column in model.get("columns") or []:
        if any(t == "unique" or (isinstance(t, dict) and "unique" in t) for t in _tests(column)):
            return (column["name"],)
    return ()


def models(path: pathlib.Path = MODELS_FILE) -> list[Model]:
    """Every model of the properties file with `meta.engine_input`, in the file's order."""
    found = []
    for m in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("models") or []:
        config = m.get("config") or {}
        meta = {**(m.get("meta") or {}), **(config.get("meta") or {})}
        if not meta.get("engine_input"):
            continue
        named = [f"{k} {v}" for k in ("database", "schema") for v in (config.get(k), m.get(k)) if v]
        found.append(
            Model(
                name=m["name"],
                engine_input=meta["engine_input"],
                key=_key(m),
                columns=tuple((c["name"], c.get("data_type", "")) for c in m.get("columns") or []),
                elsewhere=", ".join(named) or None,
            )
        )
    return found


def prod_schema(path: pathlib.Path = PROJECT_FILE) -> str:
    """The prod target's schema: `vars.target_schemas.prod` of dbt_project.yml."""
    project = yaml.safe_load(path.read_text(encoding="utf-8"))
    return str(project["vars"]["target_schemas"]["prod"])


def engine_files() -> dict[str, Any]:
    """Every input file the engine reads, with the schema it checks the file with: INPUT_FILES, then a line-flow file per area."""
    files: dict[str, Any] = {file: schema for _, file, schema in inputs.INPUT_FILES}
    for area in AREAS:
        files[LINE_FLOWS.replace("<AREA>", area)] = schemas.LINE_FLOWS
    return files


def query(model: Model, schema: str, area: str | None = None) -> Any:
    """SELECT <the file's columns> FROM <schema>.<model> [WHERE utility = %s [AND fiscal_year = %s]] ORDER BY <the file's key>, composed
    with dt.db.sql: the area when one is given, the year when the model is year-bearing."""
    from dt.db import sql

    bound = [AREA_COLUMN] * (area is not None) + [YEAR_COLUMN] * model.by_year
    where = sql.SQL("").join(
        sql.SQL(" WHERE " if i == 0 else " AND ") + sql.SQL("{} = %s").format(sql.Identifier(c))
        for i, c in enumerate(bound)
    )
    file = model.in_file()
    return sql.SQL("SELECT {columns} FROM {relation}{where} ORDER BY {key}").format(
        columns=sql.SQL(", ").join(map(sql.Identifier, file.names)),
        relation=sql.Identifier(schema, model.name),
        where=where,
        key=sql.SQL(", ").join(map(sql.Identifier, file.key)),
    )


def read_warehouse(
    statement: Any, names: Sequence[str], params: Sequence[Any]
) -> Iterator[pd.DataFrame]:
    """The default `read`: dt.db.frame, every value as the server's text (the types are the contract's, applied in `_table`)."""
    from dt import db

    yield db.frame(statement, list(names), params=list(params) or None)


def _arrow_schema(model: Model) -> pa.Schema:
    unknown = sorted({t for _, t in model.columns if t not in ARROW_TYPES})
    if unknown:
        raise ValueError(f"contract data types with no Parquet type here: {', '.join(unknown)}")
    return pa.schema([(c, ARROW_TYPES[t]) for c, t in model.columns])


def _typed(values: pd.Series, data_type: str) -> Any:
    """A column of a frame `read` gave (the server's text, or typed values), as the contract's type; nothing is rounded or renamed."""
    if data_type == "text":
        return values
    if data_type == "bigint":
        return pd.to_numeric(values).astype("Int64")
    if data_type == "double precision":
        return pd.to_numeric(values).astype("float64")
    if data_type == "timestamp":
        return pd.to_datetime(values, format="ISO8601")
    return pd.array([None if pd.isna(v) else _BOOLEANS[v] for v in values], dtype="boolean")


def _table(frame: pd.DataFrame, model: Model, schema: pa.Schema) -> pa.Table:
    missing = [c for c in model.names if c not in frame.columns]
    if missing:
        raise ValueError(f"the query returned no column {', '.join(missing)}")
    arrays = [
        pa.array(_typed(frame[c], t), type=schema.field(c).type, from_pandas=True)
        for c, t in model.columns
    ]
    return pa.Table.from_arrays(arrays, schema=schema)


def _start(names: Sequence[str]) -> Any:
    digest = hashlib.sha256()
    digest.update((",".join(names) + "\n").encode("utf-8"))
    return digest


def _rows(frame: pd.DataFrame) -> bytes:
    return frame.to_csv(**CSV_FORM).encode("utf-8")


def _frame(table: pa.Table) -> pd.DataFrame:
    """A table as pandas reads its file (pd.read_parquet); an integer column with a NULL keeps exact values (it fails the engine's check anyway)."""
    return table.to_pandas(integer_object_nulls=True)


def content_hash(path: pathlib.Path | str, chunk_rows: int = CHUNK_ROWS) -> str:
    """The SHA-256 of an exported file's rows in their stored order, in the canonical row form: the hash its manifest records."""
    file = pq.ParquetFile(path)
    digest = _start(file.schema_arrow.names)
    for batch in file.iter_batches(batch_size=chunk_rows):
        digest.update(_rows(_frame(pa.Table.from_batches([batch]))))
    return str(digest.hexdigest())


def _chunks(batches: Iterable[pd.DataFrame], chunk_rows: int) -> Iterator[pd.DataFrame]:
    for batch in batches:
        for start in range(0, len(batch), chunk_rows):
            yield batch.iloc[start : start + chunk_rows]


class Mismatch(Exception):
    """A frame the engine's schema refuses."""


def _check(frame: pd.DataFrame, engine_schema: Any) -> None:
    try:
        engine_schema.validate(frame)
    except (SchemaError, SchemaErrors) as e:
        raise Mismatch(str(e).strip().splitlines()[0]) from None


def _write(
    path: pathlib.Path,
    model: Model,
    engine_schema: Any,
    batches: Iterable[pd.DataFrame],
    chunk_rows: int,
) -> tuple[int, str]:
    """Write `batches` to `path`, each chunk checked and hashed before it is written; (rows, hash). Nothing is left on a failure."""
    schema = _arrow_schema(model)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    digest = _start(model.names)
    rows = 0
    try:
        with pq.ParquetWriter(part, schema) as writer:
            for chunk in _chunks(batches, chunk_rows):
                table = _table(chunk, model, schema)
                frame = _frame(table)
                _check(frame, engine_schema)
                digest.update(_rows(frame))
                writer.write_table(table)
                rows += table.num_rows
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return rows, str(digest.hexdigest())


def _files(model: Model, areas: Sequence[str] = AREAS) -> list[tuple[str, str | None]]:
    """(file, area) for each file the model stands for: one per requested area for the line flows, else its own file."""
    if model.engine_input == LINE_FLOWS:
        return [(LINE_FLOWS.replace("<AREA>", a), a) for a in AREAS if a in areas]
    return [(model.engine_input, None)]


def _refusal(model: Model, expected: dict[str, Any]) -> str | None:
    """Why a model is not read at all, or None."""
    if model.elsewhere:
        return (
            f"refused: its properties name {model.elsewhere}; only the prod target's schema is read"
        )
    if model.engine_input != LINE_FLOWS and model.engine_input not in expected:
        return (
            f"refused: {model.engine_input} is not a file the engine reads (substation_load.inputs)"
        )
    if not model.key:
        return "refused: no uniqueness test names its key, so it has no row order"
    if model.engine_input == LINE_FLOWS and AREA_COLUMN not in model.names:
        return f"refused: the line flows have no column {AREA_COLUMN} to split by area"
    if model.engine_input == LINE_FLOWS and not model.by_year:
        return f"refused: the line flows have no column {YEAR_COLUMN} to bind the year"
    try:
        _arrow_schema(model.in_file())
    except ValueError as e:
        return f"refused: {e}"
    return None


def code_state() -> dict[str, Any]:
    """The commit checked out, whether it is in this repository, whether the tree is dirty, and the sha256 of the diff when it is."""

    def git(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True)

    head = git("rev-parse", "HEAD").stdout.decode().strip() or None
    dirty = bool(git("status", "--porcelain", "--untracked-files=no").stdout.strip())
    diff = hashlib.sha256(git("diff", "HEAD").stdout).hexdigest() if dirty else None
    in_repo = head is not None and git("cat-file", "-t", head).returncode == 0
    return {"commit": head, "in_repo": in_repo, "dirty": dirty, "diff_sha256": diff}


def export(
    out_dir: pathlib.Path | str,
    *,
    fiscal_year: int,
    areas: Sequence[str] = AREAS,
    read: Read = read_warehouse,
    models_file: pathlib.Path = MODELS_FILE,
    project_file: pathlib.Path = PROJECT_FILE,
    chunk_rows: int = CHUNK_ROWS,
    commit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export every contracted model, for `fiscal_year` and the line flows of `areas`, to `out_dir/<engine_input>`, write
    `out_dir/MANIFEST.json` and return the manifest."""
    unknown = [a for a in areas if a not in AREAS]
    if unknown or not areas:
        raise ValueError(f"unknown or no areas {unknown}; the areas are {list(AREAS)}")
    not_requested = [LINE_FLOWS.replace("<AREA>", a) for a in AREAS if a not in areas]
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    schema = prod_schema(project_file)
    expected = engine_files()
    exported: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    absent: list[dict[str, Any]] = []
    line_flow_rows: dict[str, int] = {}
    for model in models(models_file):
        files = _files(model, areas)
        reason = _refusal(model, expected)
        file_model = model.in_file()
        if reason is None:
            try:
                _check(_frame(_arrow_schema(file_model).empty_table()), expected[files[0][0]])
            except Mismatch as e:
                reason = f"schema mismatch with the engine's schema: {e}"
        if reason is not None:
            failed += [{"file": f, "model": model.name, "reason": reason} for f, _ in files]
            continue
        for file, area in files:
            statement = query(model, schema, area)
            params: list[Any] = [area] if area is not None else []
            params += [fiscal_year] if model.by_year else []
            batches = read(statement, file_model.names, params)
            try:
                rows, digest = _write(out / file, file_model, expected[file], batches, chunk_rows)
            except (Mismatch, ValueError, TypeError, KeyError) as e:
                failed.append(
                    {
                        "file": file,
                        "model": model.name,
                        "reason": f"schema mismatch with the engine's schema: {type(e).__name__}: {e}",
                    }
                )
                continue
            if area is not None:
                line_flow_rows[area] = rows
            if model.by_year and rows == 0 and model.engine_input in ROWS_REQUIRED:
                (out / file).unlink()
                what = "line flows" if area is not None else f"rows of {model.name}"
                reason = f"no {what} for FY{fiscal_year}"
                absent.append({"file": file, "model": model.name, "reason": reason})
                continue
            exported.append(
                {
                    "file": file,
                    "model": model.name,
                    "relation": f"{schema}.{model.name}",
                    "key": list(file_model.key),
                    **({"area": area} if area is not None else {}),
                    "rows": rows,
                    "sha256": digest,
                }
            )
    covered = {e["file"] for e in exported + failed + absent} | set(not_requested)
    not_built = [
        {
            "file": f,
            "model": None,
            "reason": f"not built yet: no contracted model in {MODELS_FILE.name} ({DESIGN_NOTE})",
        }
        for f in expected
        if f not in covered
    ]
    if commit is None:
        commit = code_state()
    manifest = {
        "engine": "substation_load",
        "fiscal_year": fiscal_year,
        "areas": [a for a in AREAS if a in areas],
        "schema": schema,
        "commit": commit,
        "hash": {
            "algorithm": "sha256",
            "rows": "a header line of the column names, then CSV rows in key order (dt/registry/model_inputs.py)",
        },
        "line_flow_rows": line_flow_rows,
        "exported": exported,
        "not_exported": failed + absent + not_built,
        "not_requested": not_requested,
        "failed": len(failed),
    }
    (out / MANIFEST).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def can_read(schema: str) -> bool:
    """True when this connection may use the schema (USAGE): what reading a view of it needs first."""
    from dt import db

    answer = db.text(
        "SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = %s AND has_schema_privilege(oid, 'USAGE'))",
        params=[schema],
    )
    return answer == "t"


def main(
    argv: Sequence[str] | None = None,
    *,
    read: Read = read_warehouse,
    reader: Callable[[str], bool] = can_read,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m dt model-inputs", description=__doc__.splitlines()[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser(
        "export", help="export the engine's input folder from the contracted models"
    )
    run.add_argument("--out", required=True, type=pathlib.Path, help="the folder to write")
    run.add_argument(
        "--fiscal-year", required=True, type=int, help="the one fiscal year the folder holds"
    )
    run.add_argument(
        "--areas",
        default=",".join(AREAS),
        help="comma-separated areas whose line flows to export (default: every area)",
    )
    args = parser.parse_args(argv)
    areas = [a for a in args.areas.split(",") if a]
    if not areas or any(a not in AREAS for a in areas):
        parser.error(f"--areas {args.areas!r}: the areas are {','.join(AREAS)}")
    schema = prod_schema()
    if not reader(schema):
        sys.exit(
            f"[model_inputs] this connection cannot read {schema}: run as DT_DB_ROLE={READER_ROLE}, the one role it is granted to; "
            f"the grants arrive with the prod target's build (pgdt_dbt). Not falling back to another role."
        )
    manifest = export(args.out, fiscal_year=args.fiscal_year, areas=areas, read=read)
    for e in manifest["exported"]:
        print(f"exported {e['file']}: {e['rows']} rows, sha256 {e['sha256']}")
    for e in manifest["not_exported"]:
        print(f"not exported {e['file']}: {e['reason']}")
    return 1 if manifest["failed"] else 0
