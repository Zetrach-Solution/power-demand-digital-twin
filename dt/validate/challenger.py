"""The substation load engine as `@challenger`, scored against the characterization baseline in one gate run (decision 0080 phase 2;
decision 0082 points 1 and 4; #1246).

    from dt.validate import challenger as CH

    result = CH.onboard(estimator, truth, substations, evaluation_set=ES.load("evaluation_set@1"), input_location=location, protocol="<protocol>",
                        manifest_path="dbt/target/manifest.json", run_results_path="dbt/target/run_results.json",
                        git_sha="<sha>", image_digest="sha256:<64 hex>", baseline_run_id="<baseline run>")
    result.version, result.evaluation_run_id, result.gate.run_id

or `python -m dt challenger ...` (RUNBOOK, "The substation load engine as @challenger"), an operator's step on ESI, never CI.

It composes the platform's pieces and adds no scoring of its own:
1. `substation_load.pyfunc.log_model` logs the fitted estimator in the experiment EXPERIMENT, in a run tagged with its commit and the
   data it was fitted from (`input_snapshot_sha256` over `input_hashes`, logged as `input_snapshot.json`, and `dbt_manifest_sha256`), and
   `model_registry.register` registers it as a version of `substation-load-candidates`, tagged `git_sha`, `image_digest` and both data
   tags, with the registered model tagged `engine_class` (`pyfunc.ENGINE_CLASS`), and points `@challenger` at it. Nothing here sets
   `@champion`.
2. In one evaluation run, the version is loaded through `models:/substation-load-candidates@challenger` and predicts area by area; its
   rows become the harness's wide frames (hours x substations, MW), `evaluation_mlflow.evaluate` scores the net flow, and
   `characterization.characterize` logs the invariants and the golden samples. The run is tagged `in_sample`: `true` when the truth
   scored holds a substation of the calibration area, whose metered flows the model version was fitted on (decision 0082 point 2).
3. `promotion_gate.gate` holds the evaluation run to the champion's run (by default the baseline run, which carries the KPIs and their
   intervals) and to the baseline: the gate run is the comparison report. Its verdict is recorded and never acted on: promotion is a
   release the project lead approves (decision 0080 phase 3).

The truth, the substations frame (indexed by substation, with `area`, `layer` and `capacity_mw`, the operating capacity) and the protocol
are arguments, as `characterization.pin` takes them, with the registered evaluation set (`dt/validate/evaluation_set.py`): before anything is
registered, the truth's columns must be the set's members (`evaluation_set.keys`, with `key_map`) and its index the set's calendar, or
`onboard` refuses it. The evaluation run carries the set's tags (`evaluation_set.tags`). They must be the ones the baseline was pinned with,
or the gate refuses the comparison (`evaluation_set_digest`, `evaluation_set_version`). A column of the wide frames is the row's `substation`
key, or, with `key_map`, the key that map gives each (utility, substation) pair; rows it does not map are left out.

Champion and challenger on one evaluation set (decision 0080 point 4, decision 0082 point 1, #1101):

    compared = CH.compare(truth, substations, evaluation_set=ES.load("evaluation_set@1"), input_location=location, protocol="<protocol>",
                          manifest_path=..., run_results_path=..., baseline_run_id="<baseline run>")
    compared.gate.passed, compared.gate.run_id, compared.champion_source

or `python -m dt challenger compare ...` (exit 0 passed, 1 failed, 2 refused). `score(alias, ...)` is step 2 for any alias: the version the
alias points at predicts through `models:/<holder>@<alias>` (`model_registry.alias_uri`), and its evaluation run is tagged `model_name`
and `model_version`, and with the data snapshot it read: `input_snapshot_sha256`, the sha256 over each input file's full-content hash
(every file of the input and ground-truth folders, `input_hashes`, logged as `input_snapshot.json`), `dbt_manifest_sha256`,
`dbt_run_results_sha256` (the dbt test results the invariants are logged from), `key_map_sha256` (which columns are scored) and `areas`
(the areas predicted, comma-joined in name order). A FINISHED run of the same version on the same set name, version and digest, `kpi_set`,
protocol, input snapshot, dbt manifest and run results, key map and areas is found by `search_runs` and reused (`rescore=True` scores
again): a registered version is immutable and carries its git sha and image digest, and the version loads the caller's input folder, so
the same version on other inputs is scored again.
`compare` scores `@challenger` and `@champion` and gates the one against the other and the baseline; the gate run carries the comparison
report (`promotion_gate/comparison.json`, `promotion_gate/report.md`) and the tag `champion_source`, `registry`, or `baseline_run` while
`@champion` is unset and the champion's run is the baseline run. With `estimate_run_id` (`--estimate-run`), `@challenger` does not
predict: its evaluation run scores the rows a shadow run of `estimate_run` recorded (`shadow_rows`; the run must be complete, of the
version `@challenger` holds, of the evaluation set's fiscal year and on the input snapshot given) and is tagged `estimate_run_id`, which the gate's report names. The verdict is
the promotion recommendation the release names; nothing here writes `@champion`.

`python -m dt challenger shadow ... --estimate-run <run>` (`shadow_main`, the task callable `dt.validate.challenger:shadow_main`) is that
comparison as the `score` task of `estimate_run` (orchestration/dags/estimate_run.py): it records the verdict on the shadow run
(`shadow_scored`, `gate_verdict`, `promotion_gate_run_id`) and exits 0 on either verdict, 2 when refused and 99 (skipped) for
`--alias champion`. `--estimate-run` is enough: the baseline is the newest pinned run (`tracking.baseline_run_id`), the other files are
the baseline run's (`characterization.evaluation_files`), the shadow run's tag is the input snapshot, and while
`@champion` is unset the baseline run is the champion's run.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import pathlib
import sys
import tempfile
from collections.abc import Mapping
from typing import TYPE_CHECKING, cast

import pandas as pd

from dt.registry import model_registry as R
from dt.validate import characterization as C
from dt.validate import evaluation_mlflow as M
from dt.validate import evaluation_set as ES
from dt.validate import promotion_gate as G

if TYPE_CHECKING:
    from substation_load.estimator import SubstationLoadEstimator
    from substation_load.inputs import InputLocation

NAME = "substation-load"
EXPERIMENT = "substation-load"
MODEL_URI = R.alias_uri(NAME, R.CHALLENGER)
IN_SAMPLE_TAG, ESTIMATE_RUN_TAG = G.IN_SAMPLE_TAG, G.ESTIMATE_RUN_TAG
MODEL_NAME_TAG, MODEL_VERSION_TAG = G.MODEL_NAME_TAG, G.MODEL_VERSION_TAG
CHAMPION_SOURCE_TAG = "champion_source"
INPUT_SNAPSHOT_TAG, MANIFEST_TAG = R.INPUT_SNAPSHOT_TAG, R.MANIFEST_TAG
RUN_RESULTS_TAG, KEY_MAP_TAG = C.RUN_RESULTS_TAG, C.KEY_MAP_TAG
AREAS_TAG = "areas"
DATA_TAGS = (INPUT_SNAPSHOT_TAG, MANIFEST_TAG, RUN_RESULTS_TAG, KEY_MAP_TAG, AREAS_TAG)
INPUT_SNAPSHOT_FILE = "input_snapshot.json"
REGISTRY, BASELINE_RUN = "registry", "baseline_run"
# on a shadow run, by `shadow_main`
SHADOW_SCORED_TAG, GATE_VERDICT_TAG = "shadow_scored", "gate_verdict"
FIELDS = {"net": "net_load_mw", "gross": "gross_demand_mw", "pv": "pv_mw"}


@dataclasses.dataclass
class Onboarded:
    """What `onboard` did: the candidates model's version at `@challenger`, the evaluation run, whether it is in-sample, and the gate."""

    version: str
    evaluation_run_id: str
    in_sample: bool
    gate: G.GateResult


@dataclasses.dataclass
class Compared:
    """What `compare` did: both evaluation runs, the versions they scored (no champion version when its run is the baseline run), where
    the champion's run came from (REGISTRY or BASELINE_RUN), and the gate."""

    challenger_version: str
    challenger_run_id: str
    champion_version: str | None
    champion_run_id: str
    champion_source: str
    gate: G.GateResult


def register(
    estimator: SubstationLoadEstimator,
    *,
    input_location: InputLocation,
    manifest_path,
    git_sha: str,
    image_digest: str,
    client=None,
):
    """Log the estimator as a pyfunc in EXPERIMENT, in a run that records the data it was fitted from (`input_snapshot.json` and the
    tags `input_snapshot_sha256` and `dbt_manifest_sha256`), and register it at `@challenger` of the candidates model; return the
    ModelVersion."""
    import mlflow

    from substation_load import pyfunc

    hashes = input_hashes(input_location)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{NAME}-model"):
        # register reads the commit and the data snapshot from the source run
        mlflow.set_tags(
            {
                R.GIT_TAG: git_sha,
                INPUT_SNAPSHOT_TAG: snapshot_digest(hashes),
                MANIFEST_TAG: manifest_digest(manifest_path),
            }
        )
        mlflow.log_dict(hashes, INPUT_SNAPSHOT_FILE)
        info = pyfunc.log_model(
            estimator, input_location=input_location, git_sha=git_sha, image_digest=image_digest
        )
    return R.register(
        info.model_uri,
        NAME,
        engine_class=pyfunc.ENGINE_CLASS,
        image_digest=image_digest,
        client=client,
    )


def predict(
    input_location: InputLocation,
    areas,
    *,
    fiscal_year: int,
    alias=R.CHALLENGER,
    run_id="",
    model_version="",
):
    """The hourly rows for `areas` and `fiscal_year` of the version `alias` points at (`@challenger` by default), one request per
    area, loaded through the alias's URI (`model_registry.alias_uri`)."""
    import mlflow

    model = mlflow.pyfunc.load_model(
        R.alias_uri(NAME, alias),
        model_config={"input_location": input_location.model_dump(mode="json")},
    )
    params = {"run_id": run_id, "model_version": str(model_version)}
    frames = [
        model.predict(pd.DataFrame({"area": [area], "fiscal_year": [fiscal_year]}), params=params)
        for area in areas
    ]
    return pd.concat(frames, ignore_index=True)


def keys(rows: pd.DataFrame, key_map: Mapping[tuple[str, str], str] | None = None) -> pd.Series:
    """Each row's column key: its `substation`, or the `key_map` value of its (utility, substation), NaN where unmapped."""
    if key_map is None:
        return rows["substation"].astype(str)
    pairs = zip(rows["utility"].astype(str), rows["substation"].astype(str), strict=True)
    return pd.Series([key_map.get(p) for p in pairs], index=rows.index, dtype=object)


def wide(rows: pd.DataFrame, key_map: Mapping[tuple[str, str], str] | None = None):
    """{net, gross, pv}: the rows as the harness's wide frames, hours x substation keys in MW. ValueError when two substations of the
    rows take one key (a key shared across utilities needs `key_map`)."""
    frame = rows.assign(key=keys(rows, key_map)).dropna(subset=["key"])
    owners = frame.groupby("key")[["utility", "substation"]].nunique()
    shared = sorted(owners.index[(owners > 1).any(axis=1)])
    if shared:
        raise ValueError(f"{len(shared)} keys name more than one substation: give a key_map")
    return {
        name: frame.pivot(index="hour", columns="key", values=column).rename_axis(
            index=None, columns=None
        )
        for name, column in FIELDS.items()
    }


def in_sample(rows: pd.DataFrame, truth: pd.DataFrame, key_map=None) -> bool:
    """True when the truth holds a value for a substation of the calibration area, the area whose metered flows the model was fitted on."""
    from substation_load.config import CALIBRATION_AREA

    calibration = keys(rows[rows["utility"] == CALIBRATION_AREA], key_map).dropna().unique()
    present = truth.reindex(columns=[k for k in calibration if k in truth.columns])
    return bool(present.notna().any().any())


def _client(client=None):
    if client is not None:
        return client
    from mlflow import MlflowClient

    return MlflowClient()


def resolved(alias: str, *, client=None) -> tuple[int, str | None] | None:
    """(version, logged-model id) `alias` of NAME points at, or None when the alias (or its registered model) is not set."""
    from mlflow.exceptions import MlflowException

    try:
        version, _, model_id = R.resolve(NAME, alias, client=client)
    except MlflowException:
        return None
    return version, model_id


def input_hashes(location: InputLocation) -> dict[str, str]:
    """`inputs/<path>` and `truth/<path>` -> `sha256:<hex>` of the file's bytes, for every file under the location's input and
    ground-truth folders: what a version reads when it predicts (the public inputs, `line_flows/<AREA>.parquet`, the export's
    MANIFEST.json, and the ground truth the load factor is recomputed from). ValueError when the input folder holds no file."""
    out: dict[str, str] = {}
    for label, folder in (("inputs", location.inputs), ("truth", location.truth)):
        if folder is None:
            continue
        root = pathlib.Path(folder)
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            out[f"{label}/{path.relative_to(root).as_posix()}"] = f"sha256:{digest}"
    if not any(k.startswith("inputs/") for k in out):
        raise ValueError(f"no input file under {location.inputs}")
    return out


def snapshot_digest(hashes: Mapping[str, str]) -> str:
    """The input snapshot's tag: the sha256 of the files' names and hashes, in name order."""
    return hashlib.sha256(json.dumps(dict(sorted(hashes.items()))).encode("utf-8")).hexdigest()


def manifest_digest(manifest_path) -> str:
    """The dbt manifest's tag: the sha256 of its bytes."""
    return hashlib.sha256(pathlib.Path(manifest_path).read_bytes()).hexdigest()


def reusable(client, filters: Mapping[str, str | None]) -> str | None:
    """The latest FINISHED evaluation run in EXPERIMENT whose tags are `filters`, by `search_runs`, or None. A tag whose filter is None
    must be absent from the run (`IS NULL`)."""
    experiment = client.get_experiment_by_name(EXPERIMENT)
    if experiment is None:
        return None
    if any("'" in str(v) for v in filters.values()):
        raise ValueError(f"a quote in {sorted(filters)}: the run search cannot match it")
    clauses = [
        f"tags.{k} IS NULL" if v is None else f"tags.{k} = '{v}'" for k, v in filters.items()
    ]
    found = client.search_runs(
        [experiment.experiment_id],
        " and ".join([*clauses, "attributes.status = 'FINISHED'"]),
        order_by=["attributes.start_time DESC"],
        max_results=1,
    )
    return found[0].info.run_id if found else None


def shadow_rows(
    estimate_run_id: str, areas, *, holder: str, version, snapshot: str, fiscal_year: int, client
) -> pd.DataFrame:
    """The hourly rows a shadow run of `estimate_run` recorded for `areas` (its artifacts `hourly/hourly_<AREA>.parquet`). ValueError
    unless the run is `estimate_outputs=complete`, of `holder` version `version`, on the input snapshot `snapshot`, of the param
    `fiscal_year` the evaluation set's year `fiscal_year`, holds every area's file, and every row carries the run's id and that version."""
    from mlflow.artifacts import download_artifacts

    from dt.registry import estimate_job as J

    data = client.get_run(estimate_run_id).data
    tags = data.tags
    if data.params.get("fiscal_year") != str(fiscal_year):
        raise ValueError(
            f"shadow run {estimate_run_id} scored FY{data.params.get('fiscal_year')}, "
            f"the evaluation set is FY{fiscal_year}"
        )
    want = {
        J.OUTPUTS_TAG: J.COMPLETE,
        MODEL_NAME_TAG: holder,
        MODEL_VERSION_TAG: str(version),
        INPUT_SNAPSHOT_TAG: snapshot,
    }
    for tag, value in want.items():
        if tags.get(tag) != value:
            raise ValueError(
                f"shadow run {estimate_run_id}: {tag} is {tags.get(tag)!r}, not {value!r}"
            )
    held = {
        pathlib.PurePosixPath(f.path).name for f in client.list_artifacts(estimate_run_id, "hourly")
    }
    missing = [a for a in areas if f"hourly_{a}.parquet" not in held]
    if missing:
        raise ValueError(
            f"shadow run {estimate_run_id} holds no hourly file of {', '.join(missing)}"
        )
    frames = [
        pd.read_parquet(
            download_artifacts(run_id=estimate_run_id, artifact_path=f"hourly/hourly_{a}.parquet")
        )
        for a in areas
    ]
    rows = pd.concat(frames, ignore_index=True)
    for column, value in (("run_id", estimate_run_id), ("model_version", str(version))):
        if set(rows[column].astype(str)) != {value}:
            raise ValueError(f"shadow run {estimate_run_id}: a row's {column} is not {value}")
    return rows


def score(
    alias: str,
    truth: pd.DataFrame,
    substations: pd.DataFrame,
    *,
    evaluation_set: ES.EvaluationSet,
    input_location: InputLocation | None,
    protocol: str,
    manifest_path,
    run_results_path,
    areas=None,
    key_map: Mapping[tuple[str, str], str] | None = None,
    dataset_name: str = "characterization-baseline",
    rescore: bool = False,
    estimate_run_id: str | None = None,
    client=None,
) -> str:
    """The id of the evaluation run of the version `alias` points at, on the registered evaluation set: the version predicts through the
    alias (or, with `estimate_run_id`, `@challenger` only, the rows are that shadow run's, `shadow_rows`, and the run is tagged
    `estimate_run_id`, which joins the reuse key), `evaluation_mlflow.evaluate` scores the net flow and `characterization.characterize` logs the invariants and golden samples; the
    run is tagged `in_sample`, the set's tags, `model_name`, `model_version`, `input_snapshot_sha256`, `dbt_manifest_sha256`,
    `dbt_run_results_sha256`, `key_map_sha256` and `areas`, and logs each input's hash (`input_snapshot.json`). A FINISHED run of the same
    version on the same set name, version and digest, `kpi_set`, protocol, input snapshot, dbt manifest and run results, key map and
    areas, and the same shadow run or (predicting) none, is returned instead of a new one, unless `rescore`. A shadow run is scored with
    no `input_location` too: its tag `input_snapshot_sha256` is the snapshot, and `input_snapshot.json` names the run. ValueError for truth
    that is not the set's, an alias that is not set, an empty input folder, or no folder to predict from."""
    import mlflow

    from substation_load.config import AREAS
    from substation_load.inputs import fiscal_year_of

    if estimate_run_id and alias != R.CHALLENGER:
        raise ValueError(f"a shadow run is scored as @{R.CHALLENGER} only, not @{alias}")
    ES.check(truth, evaluation_set, key_map)
    client = _client(client)
    found = resolved(alias, client=client)
    if found is None:
        raise ValueError(f"{R.alias_uri(NAME, alias)} is not set")
    version, model_id = found
    capacity = substations["capacity_mw"].astype(float)
    if input_location is not None:
        hashes = input_hashes(input_location)
        snapshot = snapshot_digest(hashes)
    elif estimate_run_id:
        # the folders are gone (`record` empties them): the shadow run's own tag names its inputs
        snapshot = client.get_run(estimate_run_id).data.tags.get(INPUT_SNAPSHOT_TAG, "")
        if not snapshot:
            raise ValueError(f"shadow run {estimate_run_id} carries no {INPUT_SNAPSHOT_TAG}")
        hashes = {ESTIMATE_RUN_TAG: estimate_run_id, INPUT_SNAPSHOT_TAG: snapshot}
    else:
        raise ValueError(f"@{alias} predicts: give its input folders")
    scored_areas = tuple(areas or AREAS)
    key = {
        MODEL_NAME_TAG: R.holder(NAME, alias),
        MODEL_VERSION_TAG: str(version),
        **{k: v for k, v in ES.tags(evaluation_set).items() if k != ES.RUN_TAG},
        "evaluation_set_digest": M.evaluation_set_digest(truth, capacity),
        "kpi_set": M.kpi_set(),
        "evaluation_protocol": protocol,
        INPUT_SNAPSHOT_TAG: snapshot,
        MANIFEST_TAG: manifest_digest(manifest_path),
        RUN_RESULTS_TAG: hashlib.sha256(pathlib.Path(run_results_path).read_bytes()).hexdigest(),
        KEY_MAP_TAG: ES.key_map_digest(key_map),
        AREAS_TAG: ",".join(sorted(scored_areas)),
    }
    if estimate_run_id:
        key[ESTIMATE_RUN_TAG] = estimate_run_id
    # A predicted scoring reuses only a predicted one: a shadow run's has the same key and `estimate_run_id`.
    wanted: Mapping[str, str | None] = key if estimate_run_id else {**key, ESTIMATE_RUN_TAG: None}
    if not rescore and (run_id := reusable(client, wanted)):
        return run_id
    shadow = (
        shadow_rows(
            estimate_run_id,
            scored_areas,
            holder=key[MODEL_NAME_TAG],
            version=version,
            snapshot=key[INPUT_SNAPSHOT_TAG],
            fiscal_year=fiscal_year_of(truth.index),
            client=client,
        )
        if estimate_run_id
        else None
    )
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{NAME}-{alias}-evaluation") as run:
        rows = (
            shadow
            if shadow is not None
            else predict(
                cast("InputLocation", input_location),  # given: refused above without a shadow run
                scored_areas,
                fiscal_year=fiscal_year_of(truth.index),  # the evaluation set's year
                alias=alias,
                run_id=run.info.run_id,
                model_version=str(version),
            )
        )
        frames = wide(rows, key_map)
        scored_in_sample = in_sample(rows, truth, key_map)
        mlflow.set_tags(
            {
                IN_SAMPLE_TAG: str(scored_in_sample).lower(),
                MODEL_NAME_TAG: key[MODEL_NAME_TAG],
                MODEL_VERSION_TAG: key[MODEL_VERSION_TAG],
                **{k: key[k] for k in (*DATA_TAGS, ESTIMATE_RUN_TAG) if k in key},
                **ES.tags(evaluation_set),
            }
        )
        mlflow.log_dict(hashes, INPUT_SNAPSHOT_FILE)
        M.evaluate(
            frames["net"],
            truth,
            capacity,
            model_uri=R.alias_uri(NAME, alias),
            protocol=protocol,
            dataset_name=dataset_name,
            model_id=model_id,
            strata=substations["layer"],
        )
        C.characterize(
            frames["net"],
            frames["gross"],
            frames["pv"],
            substations,
            manifest_path,
            run_results_path,
        )
        return run.info.run_id


def onboard(
    estimator: SubstationLoadEstimator,
    truth: pd.DataFrame,
    substations: pd.DataFrame,
    *,
    evaluation_set: ES.EvaluationSet,
    input_location: InputLocation,
    protocol: str,
    manifest_path,
    run_results_path,
    git_sha: str,
    image_digest: str,
    baseline_run_id: str,
    champion_run_id: str | None = None,
    areas=None,
    key_map: Mapping[tuple[str, str], str] | None = None,
    dataset_name: str = "characterization-baseline",
    client=None,
) -> Onboarded:
    """Register the estimator at `@challenger`, score it in one evaluation run (`score`) and hold that run to the champion's and the
    baseline in a gate run (see the module's docstring). The champion's run defaults to the baseline run. A failed gate does not raise;
    truth that is not the evaluation set's raises ValueError before anything is registered."""
    ES.check(truth, evaluation_set, key_map)
    client = _client(client)
    version = register(
        estimator,
        input_location=input_location,
        manifest_path=manifest_path,
        git_sha=git_sha,
        image_digest=image_digest,
        client=client,
    )
    evaluation_run_id = score(
        R.CHALLENGER,
        truth,
        substations,
        evaluation_set=evaluation_set,
        input_location=input_location,
        protocol=protocol,
        manifest_path=manifest_path,
        run_results_path=run_results_path,
        areas=areas,
        key_map=key_map,
        dataset_name=dataset_name,
        client=client,
    )
    scored_in_sample = client.get_run(evaluation_run_id).data.tags[IN_SAMPLE_TAG] == "true"
    gate = G.gate(
        evaluation_run_id,
        champion_run_id or baseline_run_id,
        baseline_run_id=baseline_run_id,
        client=client,
    )
    return Onboarded(str(version.version), evaluation_run_id, scored_in_sample, gate)


def compare(
    truth: pd.DataFrame,
    substations: pd.DataFrame,
    *,
    evaluation_set: ES.EvaluationSet,
    input_location: InputLocation | None,
    protocol: str,
    manifest_path,
    run_results_path,
    baseline_run_id: str,
    champion_run_id: str | None = None,
    areas=None,
    key_map: Mapping[tuple[str, str], str] | None = None,
    dataset_name: str = "characterization-baseline",
    rescore: bool = False,
    estimate_run_id: str | None = None,
    client=None,
) -> Compared:
    """Score `@challenger` and `@champion` on one registered evaluation set (`score`, which reuses a run of an unchanged version) and
    hold the one to the other and to the baseline in one gate run, tagged `champion_source`; its report is the comparison report. While
    `@champion` is unset, the champion's run is `champion_run_id`, the baseline run; while it is set, `champion_run_id` is refused, so the
    report cannot hold the challenger to anything but the registry's champion. With no `input_location`, only a shadow run's output is
    scored: a set `@champion` would predict, so it is refused. Nothing here moves an alias. ValueError when refused."""
    client = _client(client)
    champion = resolved(R.CHAMPION, client=client)
    if champion is None and not champion_run_id:
        raise ValueError(
            f"{R.alias_uri(NAME, R.CHAMPION)} is not set: name the champion's run (the baseline run)"
        )
    if champion is not None and champion_run_id:
        raise ValueError(
            f"{R.alias_uri(NAME, R.CHAMPION)} is version {champion[0]}: it is scored, not a champion_run_id"
        )
    if champion is not None and input_location is None:
        raise ValueError(
            f"{R.alias_uri(NAME, R.CHAMPION)} is version {champion[0]}: it predicts, give the input folders"
        )
    common = dict(
        evaluation_set=evaluation_set,
        input_location=input_location,
        protocol=protocol,
        manifest_path=manifest_path,
        run_results_path=run_results_path,
        areas=areas,
        key_map=key_map,
        dataset_name=dataset_name,
        rescore=rescore,
        client=client,
    )
    challenger_run_id = score(
        R.CHALLENGER, truth, substations, estimate_run_id=estimate_run_id, **common
    )
    if champion is None:
        champion_run, source = str(champion_run_id), BASELINE_RUN
    else:
        champion_run, source = score(R.CHAMPION, truth, substations, **common), REGISTRY
    gate = G.gate(challenger_run_id, champion_run, baseline_run_id=baseline_run_id, client=client)
    client.set_tag(gate.run_id, CHAMPION_SOURCE_TAG, source)
    return Compared(
        challenger_version=client.get_run(challenger_run_id).data.tags[MODEL_VERSION_TAG],
        challenger_run_id=challenger_run_id,
        champion_version=None if champion is None else str(champion[0]),
        champion_run_id=champion_run,
        champion_source=source,
        gate=gate,
    )


def published(location: InputLocation) -> SubstationLoadEstimator:
    """The manuscript's frozen model version over every area, its calibration-area load factor checked on the location's inputs."""
    from substation_load import config, features, inputs
    from substation_load.estimator import SubstationLoadEstimator

    cfg = config.load()
    X = features.build_features(inputs.load_inputs(location, config.AREAS), cfg, config.AREAS)
    y = features.calibration_target(inputs.load_truth(location))
    return SubstationLoadEstimator.from_published(X, y, cfg)


# ---------------------------------------------------------------- the verb `python -m dt challenger`


FROM_BASELINE = ("truth", "substations", "evaluation_set", "protocol", "manifest", "run_results")


def _arguments(ap: argparse.ArgumentParser, required: bool = True) -> None:
    """The arguments the onboarding and `compare` share: the engine's folders, the evaluation set and its truth, the protocol, dbt's
    artifacts and the baseline run. With `required=False`, every one may be left out."""
    ap.add_argument(
        "--inputs", required=required, help="the engine's input folder (dt model-inputs export)"
    )
    ap.add_argument("--truth-folder", required=required, help="the engine's ground-truth folder")
    ap.add_argument(
        "--truth",
        required=required,
        help="a Parquet file: hours x substations, in MW, as the baseline was pinned with",
    )
    ap.add_argument(
        "--substations",
        required=required,
        help="a Parquet file indexed by substation: area, layer, capacity_mw, as the baseline was pinned with",
    )
    ap.add_argument("--key-map", help="a Parquet file with the columns utility, substation, key")
    ap.add_argument(
        "--evaluation-set",
        required=required,
        help="the registered evaluation set, <name>@<version>, as the baseline was pinned with",
    )
    ap.add_argument("--protocol", required=required)
    ap.add_argument(
        "--manifest", required=required, help="the dbt manifest (dbt/target/manifest.json)"
    )
    ap.add_argument(
        "--run-results", required=required, help="dbt's run results (dbt/target/run_results.json)"
    )
    ap.add_argument(
        "--baseline",
        required=required,
        help="the characterization baseline's run id"
        + ("" if required else " (default: the newest pinned)"),
    )


def _from_baseline(a, dest, client) -> None:
    """Fill each of FROM_BASELINE's arguments left out, and then `--key-map` too, from the baseline run's evaluation files
    (`characterization.evaluation_files`, downloaded into `dest`). Nothing is read when every one is given."""
    if all(getattr(a, name) is not None for name in FROM_BASELINE):
        return
    files = C.evaluation_files(a.baseline, dest, client=client)
    for name in (*FROM_BASELINE, "key_map"):
        if getattr(a, name) is None:
            setattr(a, name, getattr(files, name))


def _common(a):
    """The keyword arguments `onboard` and `compare` share, from the parsed arguments; no input location without `--inputs`."""
    from substation_load.inputs import InputLocation

    truth = pathlib.Path(a.truth_folder) if a.truth_folder else None
    return dict(
        evaluation_set=ES.load(a.evaluation_set),
        input_location=InputLocation(inputs=pathlib.Path(a.inputs), truth=truth)
        if a.inputs
        else None,
        protocol=a.protocol,
        manifest_path=a.manifest,
        run_results_path=a.run_results,
        baseline_run_id=a.baseline,
        key_map=ES.read_key_map(a.key_map) if a.key_map else None,
    )


def compare_main(argv=None):
    """`python -m dt challenger compare`: @challenger against @champion (or the baseline run while it is unset) on one evaluation set;
    0 when the gate passes, 1 when it fails, 2 when refused."""
    ap = argparse.ArgumentParser(
        prog="python -m dt challenger compare",
        description="@challenger and @champion scored on one registered evaluation set and compared in one gate run (decision 0080 point 4).",
    )
    _arguments(ap)
    ap.add_argument(
        "--champion",
        help="while @champion is unset: the champion's evaluation run id, the baseline run",
    )
    ap.add_argument(
        "--rescore", action="store_true", help="score both versions again, not reusing a run"
    )
    ap.add_argument(
        "--estimate-run",
        help="a complete shadow run of @challenger (estimate_run) whose output is scored instead of predicting again",
    )
    a = ap.parse_args(argv)
    try:
        kwargs = _common(a)
        result = compare(
            pd.read_parquet(a.truth),
            pd.read_parquet(a.substations),
            champion_run_id=a.champion,
            rescore=a.rescore,
            estimate_run_id=a.estimate_run,
            **kwargs,
        )
    except ValueError as exc:
        print(f"challenger compare refused: {exc}", file=sys.stderr)
        return 2
    _report(result, kwargs["evaluation_set"])
    return 0 if result.gate.passed else 1


def _report(result: Compared, the_set: ES.EvaluationSet) -> None:
    """What `compare_main` and `shadow_main` print of a comparison."""
    champion = (
        f"{NAME} version {result.champion_version} @{R.CHAMPION}"
        if result.champion_version
        else f"the baseline run (@{R.CHAMPION} unset)"
    )
    print(f"model {NAME}")
    print(
        f"challenger: {R.candidates(NAME)} version {result.challenger_version}, run {result.challenger_run_id}"
    )
    print(f"champion: {champion}, run {result.champion_run_id}")
    print(f"evaluation set {the_set.ref}")
    print(f"gate run {result.gate.run_id}: {G.PASSED if result.gate.passed else G.FAILED}")


def shadow_main(argv=None):
    """`python -m dt challenger shadow`, the task callable `dt.validate.challenger:shadow_main` (#1431): score a complete shadow run of
    @challenger on the evaluation set and record the verdict on the shadow run (MLflow tags), never acting on it.

    Arguments: `--estimate-run` (the shadow run), required; `--baseline` (the characterization baseline's run), by default the newest
    pinned one (`tracking.baseline_run_id`, refused when none is); `--alias` (the
    alias the shadow run served, `challenger` by default); and, each optional, `compare`'s others. The truth, the substations, the key
    map, the set, the protocol and dbt's artifacts left out are the baseline run's evaluation files (`characterization.evaluation_files`,
    which `pin` or `baseline attach` logged); one given is used as it is. Without `--inputs` and `--truth-folder` the shadow run's own
    input snapshot tag is scored, which only an unset `@champion` allows. While `@champion` is unset, the champion's run is the baseline
    run (`champion_source=baseline_run`).

    Exit codes: 0 when the gate run is written, whatever its verdict; the shadow run is tagged `shadow_scored` (the challenger's
    evaluation run), `gate_verdict` (`passed` or `failed`, the gate's words) and `promotion_gate_run_id`. A shadow run that already
    carries `shadow_scored` and `gate_verdict` is printed and 0 is returned with no new gate run (an idempotent retry). 2 when refused
    (`compare`'s refusals: a shadow run not complete, of another version or lacking an area), with no tag written. 99, skipped, for
    `--alias champion`: the champion's runs serve, they are not shadow runs, and nothing is read."""
    ap = argparse.ArgumentParser(
        prog="python -m dt challenger shadow",
        description="A shadow run of @challenger scored on the evaluation set; the gate's verdict is recorded on the shadow run.",
    )
    _arguments(ap, required=False)
    ap.add_argument("--estimate-run", required=True, help="the shadow run (estimate_run) to score")
    ap.add_argument("--alias", default=R.CHALLENGER, choices=(R.CHALLENGER, R.CHAMPION))
    a = ap.parse_args(argv)
    from mlflow.exceptions import MlflowException

    from dt.registry import tracking

    if a.alias == R.CHAMPION:
        print(f"challenger shadow skipped: @{R.CHAMPION} serves, it has no shadow run to score")
        return 99
    client = _client()
    try:
        tags = client.get_run(a.estimate_run).data.tags
        if SHADOW_SCORED_TAG in tags and GATE_VERDICT_TAG in tags:
            print(
                f"shadow run {a.estimate_run} already scored: evaluation run {tags[SHADOW_SCORED_TAG]}, "
                f"gate run {tags.get(R.GATE_RUN_TAG)}: {tags[GATE_VERDICT_TAG]}"
            )
            return 0
        # the newest pinned baseline, the one a production run copies its KPIs from
        a.baseline = a.baseline or tracking.baseline_run_id()
        with tempfile.TemporaryDirectory(prefix="shadow_evaluation_") as tmp:
            _from_baseline(a, tmp, client)
            kwargs = _common(a)
            unset = resolved(R.CHAMPION, client=client) is None
            result = compare(
                pd.read_parquet(a.truth),
                pd.read_parquet(a.substations),
                estimate_run_id=a.estimate_run,
                champion_run_id=a.baseline if unset else None,
                client=client,
                **kwargs,
            )
    except (ValueError, MlflowException, tracking.MissingField) as exc:
        print(f"challenger shadow refused: {exc}", file=sys.stderr)
        return 2
    client.set_tag(a.estimate_run, SHADOW_SCORED_TAG, result.challenger_run_id)
    client.set_tag(a.estimate_run, R.GATE_RUN_TAG, result.gate.run_id)
    client.set_tag(  # last: the retry check reads this tag
        a.estimate_run, GATE_VERDICT_TAG, G.PASSED if result.gate.passed else G.FAILED
    )
    _report(result, kwargs["evaluation_set"])
    return 0


def main(argv=None):
    """Register, score and gate the substation load engine; 0 when the gate run is written, whatever its verdict, 2 when refused.
    `compare ...` runs `compare_main`, `shadow ...` runs `shadow_main`."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["compare"]:
        return compare_main(argv[1:])
    if argv[:1] == ["shadow"]:
        return shadow_main(argv[1:])
    ap = argparse.ArgumentParser(
        prog="python -m dt challenger",
        description="The substation load engine at @challenger, scored against the characterization baseline (decision 0080 phase 2); "
        "`compare ...` compares @challenger with @champion.",
    )
    _arguments(ap)
    ap.add_argument("--git-sha", required=True)
    image = ap.add_mutually_exclusive_group(required=True)
    image.add_argument(
        "--image-record",
        help="the publish run's image-digests.json (gh run download -n image-digests), of --git-sha",
    )
    image.add_argument(
        "--image-digest", help="the substation load image, sha256:<64 hex>, for a test store only"
    )
    ap.add_argument(
        "--champion", help="the champion's evaluation run id (default: the baseline run)"
    )
    a = ap.parse_args(argv)
    try:
        if a.image_record:
            a.image_digest = R.published_digest(a.image_record, a.git_sha)
        kwargs = _common(a)
        result = onboard(
            published(kwargs["input_location"]),
            pd.read_parquet(a.truth),
            pd.read_parquet(a.substations),
            git_sha=a.git_sha,
            image_digest=a.image_digest,
            champion_run_id=a.champion,
            **kwargs,
        )
    except ValueError as exc:
        print(f"challenger refused: {exc}", file=sys.stderr)
        return 2
    print(f"{R.candidates(NAME)} version {result.version} @{R.CHALLENGER}")
    print(
        f"evaluation run {result.evaluation_run_id} ({IN_SAMPLE_TAG}={str(result.in_sample).lower()})"
    )
    print(
        f"gate run {result.gate.run_id}: {G.PASSED if result.gate.passed else G.FAILED} (reported, not acted on)"
    )
    for line in result.gate.regressions:
        print(f"  regression against the baseline: {line}")
    return 0
