"""The checkout's three steps of the batch inference DAG `estimate_run` (decision 0081 point 3): one estimate run of a registered model
version as one MLflow run, opened before the model's image runs and completed after it (decision 0082 point 2).

    python -m dt estimate-run plan --model NAME --alias challenger --areas TEPCO,KANSAI [--kpi-run RUN] [--fiscal-year N]
    python -m dt estimate-run record --run RUN
    python -m dt estimate-run fail --run RUN
    python -m dt estimate-run card --run RUN

As tasks, `pgdt_pins.task(..., "dt.registry.estimate_job:plan_main", args=...)`, and `record_main`, `fail_main` likewise.

1. plan resolves the alias once (decision 0081 point 4) and refuses a version without its image digest or git sha; resolves the fiscal
   year once (`--fiscal-year`, else the newest in which every rows-required input covers every requested area); empties the scratch folder, exports that
   year's inputs, with the requested areas' line flows only, into its `inputs/` (`python -m dt model-inputs export --fiscal-year N
   --areas A,B`) and refuses an incomplete export, since the engine reads every input file and each scored area's flows; then opens the run through `tracking.estimate_run`, with the year among its params and in its name, the inputs
   and the truth files as inputs, the code as the version's image and commit, and the eight KPIs of the version's evaluation run; it is
   tagged `estimate_outputs=pending`. Its last line of output is a JSON object: `run_id`, `model_uri`, `model_version`, `image_digest`,
   `areas`, `fiscal_year`.
2. The image writes `out/hourly_<AREA>.parquet` and `out/derived_<AREA>.json` (not here: p2d_4).
3. record checks every area's two files and that the rows carry the run's id and version, logs the derived quantities, `ready()`, and
   only then logs the files as artifacts with `outputs.json` (each file's sha256 and row count) and the run model card
   (`model_card.md`, `model_card.json`: dt/registry/model_card.py); tagged `complete`, never without its card.
   fail (the trigger rule one_failed) tags the run `failed` and ends it FAILED, with no card. Both empty the scratch folder.
4. card prints a run's card from its MLflow run and writes nothing.

The scratch folder is `<PGDT_STATE_DIR>/estimate_run/current/`, which only this DAG writes (`max_active_runs=1`). The truth folder is the
host setting PGDT_ENGINE_TRUTH_DIR, read to recompute the derived load factor only. The output of a shadow run stays in MLflow; a reader
trusts only `estimate_outputs=complete`. Every run is opened through dt/registry/tracking.py; nothing here starts one.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import pathlib
import shutil
from typing import Any

from dt.registry import model_card, model_inputs, model_registry, tracking

TRUTH_FILES = ("tokyo_transformer_flows.parquet", "tokyo_truth_name_map.parquet")
TRUTH_SETTING = "PGDT_ENGINE_TRUTH_DIR"
OUTPUTS_TAG, PENDING, COMPLETE, FAILED = "estimate_outputs", "pending", "complete", "failed"


class Refused(RuntimeError):
    """A step cannot go on; nothing further is written."""


def current() -> pathlib.Path:
    state = os.environ.get("PGDT_STATE_DIR")
    if not state:
        raise Refused("PGDT_STATE_DIR is not set: the scratch folder is under the state folder")
    return pathlib.Path(state) / "estimate_run" / "current"


def _empty(folder: pathlib.Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)


def _sha256(path: pathlib.Path) -> str:
    with path.open("rb") as f:
        return f"sha256:{hashlib.file_digest(f, 'sha256').hexdigest()}"


def _client() -> Any:
    from mlflow import MlflowClient

    return MlflowClient()


def _version(client: Any, name: str, alias: str) -> tuple[str, str, dict[str, str]]:
    """(holder, version, its tags) of `name@alias`, resolved once; a version without its digest or git sha is refused."""
    from mlflow.exceptions import MlflowException

    try:
        version = str(model_registry.resolve(name, alias, client=client)[0])
    except MlflowException as e:
        raise Refused(
            f"{model_registry.alias_uri(name, alias)} cannot be resolved: {e.error_code}"
        ) from None
    held = model_registry.holder(name, alias)
    tags = dict(client.get_model_version(held, version).tags or {})
    if not model_registry.DIGEST.fullmatch(tags.get("image_digest", "")) or not tags.get("git_sha"):
        raise Refused(
            f"{held} version {version} has no image_digest (sha256:<64 hex>) or no git_sha tag: it cannot run in its image"
        )
    return held, version, tags


def _kpi_run(client: Any, name: str, held: str, version: str) -> str:
    """The newest FINISHED evaluation run of the version in the experiment `name`; an estimate run, which carries the same tags, is not one."""
    experiment = client.get_experiment_by_name(name)
    found = (
        []
        if experiment is None
        else client.search_runs(
            [experiment.experiment_id],
            f"tags.{model_registry.MODEL_NAME_TAG} = '{held}' and tags.{model_registry.MODEL_VERSION_TAG} = '{version}' "
            "and attributes.status = 'FINISHED'",
            order_by=["attributes.start_time DESC"],
            max_results=100,
        )
    )
    runs = [r.info.run_id for r in found if OUTPUTS_TAG not in r.data.tags]
    if not runs:
        raise Refused(
            f"no FINISHED evaluation run of {held} version {version} in the experiment {name}: its KPIs cannot be recorded"
        )
    return str(runs[0])


def newest_year(areas: list[str]) -> int:
    """The newest fiscal year in which every rows-required input (`model_inputs.ROWS_REQUIRED`, the export's own rule) covers every
    area of `areas`: a model with the area column in each requested area, one without it by any row. One bound query through dt/db,
    each model's years joined with INTERSECT."""
    from dt import db
    from dt.db import sql

    required = [m for m in model_inputs.models() if m.engine_input in model_inputs.ROWS_REQUIRED]
    unyeared = [m.name for m in required if not m.by_year]
    if unyeared:
        raise Refused(
            f"the rows-required input {', '.join(unyeared)} has no column {model_inputs.YEAR_COLUMN}"
        )
    area, year = sql.Identifier(model_inputs.AREA_COLUMN), sql.Identifier(model_inputs.YEAR_COLUMN)
    schema = model_inputs.prod_schema()
    per_area = sql.SQL(
        "SELECT {year} FROM {relation} WHERE {area} = ANY(%(areas)s) GROUP BY {year} HAVING count(DISTINCT {area}) = %(count)s"
    )
    years = [
        (
            per_area
            if model_inputs.AREA_COLUMN in m.names
            else sql.SQL("SELECT DISTINCT {year} FROM {relation}")
        ).format(year=year, area=area, relation=sql.Identifier(schema, m.name))
        for m in required
    ]
    statement = sql.SQL("SELECT max({year}) FROM ({years}) AS complete").format(
        year=year, years=sql.SQL(" INTERSECT ").join(years)
    )
    found = db.text(statement, params={"areas": sorted(set(areas)), "count": len(set(areas))})
    if not found:
        names = ", ".join(m.name for m in required)
        raise Refused(f"no fiscal year has rows of {names} in every area of {', '.join(areas)}")
    return int(found)


def _export(inputs: pathlib.Path, fiscal_year: int, areas: list[str]) -> None:
    """Export the year with the line flows of `areas` only; any file of those not exported refuses the run."""
    try:
        code = model_inputs.main(
            [
                *("export", "--out", str(inputs), "--fiscal-year", str(fiscal_year)),
                *("--areas", ",".join(areas)),
            ]
        )
    except SystemExit as e:
        raise Refused(f"the input export stopped: {e}") from None
    manifest = json.loads((inputs / model_inputs.MANIFEST).read_text(encoding="utf-8"))
    missing = [f"{e['file']} ({e['reason']})" for e in manifest.get("not_exported", [])]
    if code != 0 or missing or manifest.get("fiscal_year") != fiscal_year:
        raise Refused(
            f"the input export of FY{fiscal_year} is incomplete (exit {code}, manifest year "
            f"{manifest.get('fiscal_year')}), not exported: {', '.join(missing) or 'none listed'}"
        )


def plan(
    name: str,
    alias: str,
    areas: list[str],
    kpi_run: str | None = None,
    fiscal_year: int | None = None,
) -> dict[str, Any]:
    """Resolve, export and open the run; return what the image's task needs. The year is `fiscal_year`, else the newest in which
    every rows-required input covers every requested area, resolved once here."""
    from dt import paths
    from dt.validate import challenger
    from substation_load.inputs import InputLocation

    client = _client()
    held, version, tags = _version(client, name, alias)
    kpi_run = kpi_run or _kpi_run(client, name, held, version)
    truth = pathlib.Path(paths.setting(TRUTH_SETTING))
    absent = [f for f in TRUTH_FILES if not (truth / f).is_file()]
    if absent:
        raise Refused(f"the truth folder ({TRUTH_SETTING}) lacks {', '.join(absent)}")
    year = newest_year(areas) if fiscal_year is None else fiscal_year
    folder = current()
    _empty(folder)
    _export(folder / "inputs", year, areas)
    (folder / "out").mkdir()
    hashes = challenger.input_hashes(InputLocation(inputs=folder / "inputs", truth=truth))
    inputs = [
        *tracking.manifest_inputs(folder / "inputs"),
        *(
            tracking.Input(f"truth/{f}", hashes[f"truth/{f}"], f"{TRUTH_SETTING}/{f}")
            for f in TRUTH_FILES
        ),
    ]
    context = dataclasses.replace(
        tracking.Context.from_environment(),
        image_digest=tags["image_digest"],
        git_sha=tags["git_sha"],
    )
    params = {
        "model": name,
        "alias": alias,
        "model_version": version,
        "areas": ",".join(areas),
        "fiscal_year": year,
    }
    import mlflow

    with tracking.estimate_run(
        engine=name,
        run_name=f"{name}-{alias}-fy{year}",
        params=params,
        inputs=inputs,
        context=context,
    ) as run:
        run.log_kpis_from(kpi_run)
        mlflow.set_tags(
            {
                model_registry.MODEL_NAME_TAG: held,
                model_registry.MODEL_VERSION_TAG: version,
                "model_alias": alias,
                challenger.INPUT_SNAPSHOT_TAG: challenger.snapshot_digest(hashes),
                OUTPUTS_TAG: PENDING,
            }
        )
    return {
        "run_id": run.run_id,
        "model_uri": f"models:/{held}/{version}",
        "model_version": version,
        "image_digest": tags["image_digest"],
        "areas": areas,
        "fiscal_year": year,
    }


def _outputs(
    run_id: str, version: str, areas: list[str], out: pathlib.Path
) -> tuple[dict[str, float], dict[str, Any]]:
    """The derived quantities all areas agree on and the files' sha256 and rows; Refused when a file is missing, a row is another
    run's or another version's, or two areas' derived quantities differ."""
    import pyarrow.parquet as pq

    derived: dict[str, float] | None = None
    files: dict[str, Any] = {}
    for area in areas:
        hourly, side = out / f"hourly_{area}.parquet", out / f"derived_{area}.json"
        if not hourly.is_file() or not side.is_file():
            raise Refused(f"{area}: {hourly.name} or {side.name} is missing")
        table = pq.read_table(hourly, columns=["run_id", "model_version"])
        for column, want in (("run_id", run_id), ("model_version", version)):
            if {str(v) for v in table.column(column).unique().to_pylist()} != {want}:
                raise Refused(f"{hourly.name}: a row's {column} is not {want}")
        values = json.loads(side.read_text(encoding="utf-8"))
        if derived is not None and values != derived:
            raise Refused(
                f"{side.name}: the derived quantities differ from another area's (the calibration-area load factor is national)"
            )
        derived = values
        files[hourly.name] = {"sha256": _sha256(hourly), "rows": table.num_rows}
        files[side.name] = {"sha256": _sha256(side), "rows": None}
    return derived or {}, files


def record(run_id: str) -> None:
    import mlflow

    client = _client()
    params, tags = (lambda d: (d.params, d.tags))(client.get_run(run_id).data)
    if tags.get(OUTPUTS_TAG) != PENDING:
        raise Refused(f"run {run_id} is {OUTPUTS_TAG}={tags.get(OUTPUTS_TAG)!r}, not {PENDING}")
    folder = current()
    derived, files = _outputs(
        run_id, params["model_version"], params["areas"].split(","), folder / "out"
    )
    with tracking.resume(run_id) as run:
        run.log_derived(derived)
        run.ready()
        mlflow.log_artifacts(str(folder / "out"), "hourly")
        mlflow.log_dict(files, model_card.OUTPUTS_ARTIFACT)
        try:
            version_tags = dict(
                client.get_model_version(
                    tags[model_registry.MODEL_NAME_TAG], params["model_version"]
                ).tags
                or {}
            )
            text, facts = model_card.render(client.get_run(run_id), version_tags, files)
        except (
            Exception
        ) as e:  # any render failure: the run is never tagged complete without its card
            raise Refused(
                f"run {run_id}: its run model card cannot be rendered ({type(e).__name__}: {e})"
            ) from None
        mlflow.log_text(text, model_card.MARKDOWN_ARTIFACT)
        mlflow.log_dict(facts, model_card.JSON_ARTIFACT)
        mlflow.set_tag(OUTPUTS_TAG, COMPLETE)
    _empty(folder)


def fail(run_id: str) -> None:
    import mlflow

    folder = current()
    with tracking.resume(run_id):
        mlflow.set_tag(OUTPUTS_TAG, FAILED)
        mlflow.end_run("FAILED")
    _empty(folder)


def _run(step: Any, *args: Any) -> int:
    try:
        result = step(*args)
    except (Refused, tracking.MissingField, LookupError, ValueError) as e:
        print(f"refused: {e}")
        return 2
    if result is not None:
        print(json.dumps(result))
    return 0


def plan_main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="dt estimate-run plan")
    ap.add_argument("--model", required=True, help="the registered model, e.g. substation-load")
    ap.add_argument(
        "--alias", required=True, choices=(model_registry.CHALLENGER, model_registry.CHAMPION)
    )
    ap.add_argument("--areas", required=True, help="comma-separated, e.g. TEPCO,KANSAI")
    ap.add_argument(
        "--kpi-run",
        default=None,
        help="the evaluation run whose KPIs the run records (default: the version's newest)",
    )
    ap.add_argument(
        "--fiscal-year",
        type=int,
        default=None,
        help="the year to score (default: the newest in which every rows-required input covers every requested area)",
    )
    a = ap.parse_args(argv)
    areas = [x.strip() for x in a.areas.split(",") if x.strip()]
    return _run(plan, a.model, a.alias, areas, a.kpi_run, a.fiscal_year)


def _run_id(prog: str, argv: list[str] | None) -> str:
    ap = argparse.ArgumentParser(prog=prog)
    ap.add_argument("--run", required=True, help="the MLflow run plan opened")
    return str(ap.parse_args(argv).run)


def record_main(argv: list[str] | None = None) -> int:
    return _run(record, _run_id("dt estimate-run record", argv))


def fail_main(argv: list[str] | None = None) -> int:
    return _run(fail, _run_id("dt estimate-run fail", argv))


def card_main(argv: list[str] | None = None) -> int:
    """Print a run's run model card (Markdown) to standard output; nothing is written to MLflow."""
    run_id = _run_id("dt estimate-run card", argv)
    return _run(lambda: print(model_card.card(run_id, _client())[0]))


def main(argv: list[str] | None = None) -> int:
    steps = {"plan": plan_main, "record": record_main, "fail": fail_main, "card": card_main}
    if not argv or argv[0] not in steps:
        print(f"usage: python -m dt estimate-run {'|'.join(steps)} ...")
        return 2
    return steps[argv[0]](argv[1:])
