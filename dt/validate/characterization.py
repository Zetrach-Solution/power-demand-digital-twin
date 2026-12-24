"""The characterization baseline (decision 0082 point 1, #1240): the champion's behaviour pinned as one MLflow run, which every later
candidate is compared with. It extends the golden reference (`governance/golden.py`, whose `collect` gives the per-area aggregates) and the
engine equivalence proof (`governance/engine_equivalence.py`, whose `first_difference` compares the golden samples); it is not a third
mechanism. A regression against it blocks promotion (`dt/validate/promotion_gate.py`, `baseline_run_id`).

    from dt.validate import characterization as C

    run_id = C.pin(net, gross, pv, truth, substations, evaluation_set=ES.load("evaluation_set@1"), protocol="<registered protocol>",
                   manifest_path="dbt/target/manifest.json", run_results_path="dbt/target/run_results.json", git_sha="<sha>",
                   known_failures={"pv_shapes_differ": "<issue>"})
    C.compare("<candidate run id>", run_id, byte_identical=False).regressions

or `python -m dt baseline pin ...` and `python -m dt baseline compare CANDIDATE BASELINE [--byte-identical]` (exit 0 no regression, 1 a
regression, 2 refused).

Inputs. `net`, `gross` (total demand) and `pv` are wide frames, hours x substations in MW, as the harness takes them; `truth` the measured
net flow on the same calendar; `substations` a frame indexed by substation with the columns `area`, `layer` (the measurement layer) and
`capacity_mw` (the operating capacity). The truth is held to the registered evaluation set (`dt/validate/evaluation_set.py`, decision 0080
point 4) before any run starts: its columns are the set's members (their node ids, or the keys a `key_map` gives them) and its index the
set's calendar, or `pin` refuses it.

What the baseline run records (`pin`):
- the harness's report on the net flow (`evaluation_mlflow.log_kpis`): the eight KPIs of `all`, their bootstrap intervals and the strata;
- golden output samples, `golden_sample`: a fixed sample stratified by area x measurement layer x capacity tercile (terciles within each
  area; a substation without a capacity is its own stratum, `capacity_unknown`), SAMPLE_PER_STRATUM per stratum or all of a smaller one,
  drawn with the harness's SEED. Their hourly net flow, total demand and PV are the artifacts `golden_samples/<area>.npz`, in the fields
  `engine_equivalence.first_difference` compares (`stations`, `net`, `gross`, `pv`). Never files in git (decision 0057);
- `golden.collect()`'s per-area aggregates, the artifact `golden/aggregates.json`;
- the invariants, the metrics `invariant_<name>` (1 pass, 0 fail) and `invariant_<name>_value` (the measured value), with each one's
  detail in `invariants/<name>.json`;
- the tags `characterization_baseline=true`, `known_failure_<name>=<issue>` for each invariant the champion already fails, `git_sha`,
  `dbt_manifest_sha256`, the harness's `kpi_set`, `evaluation_protocol` and `evaluation_set_digest`, and the evaluation set's
  `evaluation_set`, `evaluation_set_version` and `evaluation_set_run_id` (`evaluation_set.tags`);
- the evaluation files a later scoring reads from the run id alone (`log_evaluation_files`): the truth, the substations and the key map
  under `evaluation/`, dbt's manifest and run results under `dbt/`, the truth and the substations also as input datasets with full-content
  digests, and the tags `dbt_run_results_sha256` and `key_map_sha256`. `python -m dt baseline attach RUN --truth T --substations S
  [--key-map M] --manifest F --run-results R` logs them to a baseline pinned without them, only when they are its own (`attach`);
  `evaluation_files` downloads them and checks every digest again.

A candidate records the invariants and the golden samples in its own run with `characterize`. `compare` finds the regressions: an invariant
that passed on the baseline and fails, and, for a change claimed byte-identical, any difference from the golden samples, exactly. A known
failure that still fails is not a regression; one that now passes is reported as cleared, and clears only on promotion.

The invariants and their bounds (decision 0082 leaves the bounds to the pull request that adds them; they are constants here, a change to
one is a visible diff):
- `pv_peak_within_capacity`: at every substation with an operating capacity, the PV peak is at most PV_PEAK_PER_CAPACITY x the operating
  capacity. Measured: the largest ratio;
- `pv_shapes_differ`: within each area, the share of substation pairs whose hourly PV correlation exceeds PV_SHAPE_CORRELATION stays below
  PV_SHAPE_SHARE. Measured: the largest share over the areas. The champion fails it (the area-wide PV shape, an open finding);
- `capacity_columns_described`: every published capacity column (a model or source under `models/published/`, a numeric column whose
  name names a capacity) carries a unit and a concept of `docs/GLOSSARY.md`. A dbt data test holds it, CAPACITY_TEST in `dbt/tests/`, which
  states the units and concepts; this module reads its verdict from dbt's `run_results.json`. Measured: the rows it returned, the columns
  that do not.
"""

import argparse
import dataclasses
import hashlib
import importlib
import json
import pathlib
import sys
import tempfile

import numpy as np
import pandas as pd

from dt.validate import evaluation_harness as H
from dt.validate import evaluation_mlflow as M
from dt.validate import evaluation_set as ES

GOVERNANCE = pathlib.Path(__file__).resolve().parents[2] / "governance"

SAMPLE_PER_STRATUM = 3
UNKNOWN_TERCILE = "capacity_unknown"

# PV can push reverse flow to at most the operating capacity, and the daytime load it meets is at most the capacity: a PV peak beyond twice
# the capacity is not physical at a substation, and catches a scale or unit error (kW read as MW is a factor of 1,000).
PV_PEAK_PER_CAPACITY = 2.0
# Two substations on different MSM weather points do not share an hourly PV series to 0.999 over a year; one curve allocated by capacity
# gives exactly 1. Neighbours may share a weather point, so up to half the pairs of an area may; more means the area has one PV shape.
PV_SHAPE_CORRELATION = 0.999
PV_SHAPE_SHARE = 0.5
# The dbt data test that holds invariant c; its units and concepts are its own.
CAPACITY_TEST = "published_capacity_columns_name_a_unit_and_a_concept"

INVARIANTS = ("pv_peak_within_capacity", "pv_shapes_differ", "capacity_columns_described")
BASELINE_TAG = "characterization_baseline"
KNOWN_FAILURE = "known_failure_"
SAMPLES = "golden_samples"
AGGREGATES_FILE = "golden/aggregates.json"
FIELDS = ("net", "gross", "pv")
# the evaluation files (`log_evaluation_files`): artifact folder -> {argument: file}; EVALUATION is also the input datasets' context
EVALUATION, DBT = "evaluation", "dbt"
FILES = {
    EVALUATION: {
        "truth": "truth.parquet",
        "substations": "substations.parquet",
        "key_map": "key_map.parquet",
    },
    DBT: {"manifest": "manifest.json", "run_results": "run_results.json"},
}
MANIFEST_TAG, RUN_RESULTS_TAG, KEY_MAP_TAG = (
    "dbt_manifest_sha256",
    "dbt_run_results_sha256",
    "key_map_sha256",
)


def _governance(name):
    """A module of governance/ (not a package), imported by name as its own tests import it."""
    if str(GOVERNANCE) not in sys.path:
        sys.path.insert(0, str(GOVERNANCE))
    return importlib.import_module(name)


# ---------------------------------------------------------------- the golden output samples


def strata(substations):
    """`substations` with a column `tercile`: the capacity tercile within its area (`capacity_t1` smallest), or UNKNOWN_TERCILE."""
    out = substations[["area", "layer", "capacity_mw"]].copy()
    out["tercile"] = UNKNOWN_TERCILE
    for _, rows in out.groupby("area", sort=True):
        frame = pd.DataFrame(
            {"substation": rows.index, "capacity_mw": rows["capacity_mw"].to_numpy()}
        )
        t = H.capacity_terciles(frame)
        out.loc[t.index, "tercile"] = t
    return out


def golden_sample(substations, per_stratum=SAMPLE_PER_STRATUM, seed=H.SEED):
    """The fixed stratified sample: per stratum of area x layer x tercile, `per_stratum` substations drawn without replacement, or all
    of a smaller stratum; strata in sorted order from one generator seeded with `seed`. A frame indexed by substation, sorted."""
    s = strata(substations)
    rng = np.random.default_rng(seed)
    chosen: list[str] = []
    for _, rows in s.groupby(["area", "layer", "tercile"], sort=True):
        keys = sorted(rows.index)
        chosen.extend(
            keys if len(keys) <= per_stratum else rng.choice(keys, per_stratum, replace=False)
        )
    return s.loc[sorted(chosen), ["area", "layer", "tercile"]]


def samples(net, gross, pv, sample):
    """{area: {stations, hours, net, gross, pv}}: the sampled substations' hourly series, station rows x hours, as
    `engine_equivalence.first_difference` compares them."""
    out = {}
    for area, rows in sample.groupby("area", sort=True):
        keys = sorted(rows.index)
        out[str(area)] = {
            "stations": np.array([str(k) for k in keys]),
            "hours": np.array([str(h) for h in net.index]),
            **{
                f: frame.reindex(columns=keys).to_numpy(float).T
                for f, frame in zip(FIELDS, (net, gross, pv), strict=True)
            },
        }
    return out


# ---------------------------------------------------------------- the invariants


@dataclasses.dataclass
class Invariant:
    """One invariant's outcome: its name, pass or fail, the measured value, the bound and a detail that names no series value."""

    name: str
    passed: bool
    value: float
    bound: float
    detail: dict = dataclasses.field(default_factory=dict)


def pv_peak_within_capacity(pv, capacity, k=PV_PEAK_PER_CAPACITY):
    """Invariant a: max over hours of PV <= k x operating capacity, at every substation with a positive capacity."""
    cap = capacity.astype(float)
    cap = cap[np.isfinite(cap) & (cap > 0)]
    peak = pv.reindex(columns=cap.index).max(axis=0, skipna=True)
    ratio = (peak / cap).dropna()
    worst = float(ratio.max()) if len(ratio) else 0.0
    over = int((ratio > k).sum())
    return Invariant(
        "pv_peak_within_capacity",
        over == 0,
        worst,
        k,
        {"substations": int(len(ratio)), "over": over},
    )


def _share_alike(frame, r):
    """The share of pairs of columns whose correlation exceeds r, over the hours where every column has a value; columns with no
    variance are left out. None when fewer than two are left."""
    x = frame.dropna(axis=0, how="any").to_numpy(float)
    x = x[:, x.std(axis=0) > 0] if len(x) else x
    n = x.shape[1] if x.ndim == 2 and len(x) > 1 else 0
    if n < 2:
        return None
    c = np.corrcoef(x, rowvar=False)
    upper = c[np.triu_indices(n, 1)]
    return float((upper > r).sum()) / len(upper)


def pv_shapes_differ(pv, area, r=PV_SHAPE_CORRELATION, s=PV_SHAPE_SHARE):
    """Invariant b: in each area, the share of substation pairs whose hourly PV correlation exceeds r stays below s."""
    shares = {}
    for name, keys in area.groupby(area, sort=True).groups.items():
        share = _share_alike(pv.reindex(columns=sorted(keys)), r)
        if share is not None:
            shares[str(name)] = share
    worst = max(shares.values(), default=0.0)
    return Invariant(
        "pv_shapes_differ", worst < s, worst, s, {"share_by_area": shares, "correlation_above": r}
    )


def capacity_columns_described(run_results):
    """Invariant c, held by the dbt data test CAPACITY_TEST (`dbt/tests/<CAPACITY_TEST>.sql`): its verdict in dbt's run_results.json (a
    dict). Measured: the rows it returned, the published capacity columns without a unit and a concept. ValueError when the results hold
    the test other than once, or no verdict for it (an error or a skip)."""
    found = [
        r
        for r in run_results.get("results", [])
        if str(r.get("unique_id", "")).split(".")[-1] == CAPACITY_TEST
    ]
    if len(found) != 1:
        raise ValueError(
            f"dbt's run results hold the test {CAPACITY_TEST} {len(found)} times, not once"
        )
    status = found[0].get("status")
    if status not in ("pass", "fail"):
        raise ValueError(f"the dbt test {CAPACITY_TEST} gave no verdict: {status}")
    return Invariant(
        "capacity_columns_described",
        status == "pass",
        float(found[0].get("failures") or 0),
        0.0,
        {"test": found[0]["unique_id"], "status": status},
    )


def invariants(pv, substations, run_results):
    """The three invariants over a run's PV, its substations frame and dbt's run results (a dict), in INVARIANTS order."""
    return [
        pv_peak_within_capacity(pv, substations["capacity_mw"]),
        pv_shapes_differ(pv, substations["area"]),
        capacity_columns_described(run_results),
    ]


# ---------------------------------------------------------------- recording in MLflow


def _dbt(manifest_path, run_results_path):
    """dbt's run results (a dict) and the manifest's sha256."""
    digest = hashlib.sha256(pathlib.Path(manifest_path).read_bytes()).hexdigest()
    return json.loads(pathlib.Path(run_results_path).read_bytes()), digest


def characterize(net, gross, pv, substations, manifest_path, run_results_path):
    """Log a run's invariants and golden samples to the active MLflow run; returns the invariants. A candidate's run calls this;
    `pin` calls it for the baseline."""
    run_results, digest = _dbt(manifest_path, run_results_path)
    found = invariants(pv, substations, run_results)
    _log(net, gross, pv, substations, found, digest)
    return found


def _log(net, gross, pv, substations, found, manifest_digest):
    import mlflow

    for inv in found:
        mlflow.log_metrics(
            {f"invariant_{inv.name}": float(inv.passed), f"invariant_{inv.name}_value": inv.value}
        )
        mlflow.log_dict(dataclasses.asdict(inv), f"invariants/{inv.name}.json")
    mlflow.set_tag(MANIFEST_TAG, manifest_digest)
    with tempfile.TemporaryDirectory(prefix="golden_samples_") as tmp:
        for area, fields in samples(net, gross, pv, golden_sample(substations)).items():
            np.savez(pathlib.Path(tmp) / f"{area}.npz", **fields)
        mlflow.log_artifacts(tmp, SAMPLES)


def pin(
    net,
    gross,
    pv,
    truth,
    substations,
    *,
    evaluation_set,
    protocol,
    manifest_path,
    run_results_path,
    git_sha,
    known_failures=None,
    key_map=None,
    dataset_name="characterization-baseline",
):
    """Pin the baseline run (see the module's docstring) and return its run id. `evaluation_set` is the registered set (`ES.load`), and
    `known_failures` maps each invariant the champion fails to its open finding's issue. ValueError, before any run starts, when the truth
    is not the set's (`ES.check`, with `key_map`), a failing invariant has no issue or a named one passes."""
    import mlflow

    ES.check(truth, evaluation_set, key_map)

    known = dict(known_failures or {})
    unknown = sorted(set(known) - set(INVARIANTS))
    if unknown:
        raise ValueError(f"no such invariant: {unknown}")
    run_results, digest = _dbt(manifest_path, run_results_path)
    found = invariants(pv, substations, run_results)
    unrecorded = [i.name for i in found if not i.passed and i.name not in known]
    if unrecorded:
        raise ValueError(
            f"the champion fails {unrecorded}: name each one's open finding (known_failures)"
        )
    passing = [i.name for i in found if i.passed and i.name in known]
    if passing:
        raise ValueError(f"{passing} pass: they are not known failures")
    capacity = substations["capacity_mw"].astype(float)
    aggregates = _governance("golden").collect()
    with mlflow.start_run(run_name=dataset_name) as run:
        mlflow.set_tags(
            {
                BASELINE_TAG: "true",
                "git_sha": git_sha,
                "kpi_set": M.kpi_set(),
                "evaluation_protocol": protocol,
                "evaluation_set_digest": M.evaluation_set_digest(truth, capacity),
                **ES.tags(evaluation_set),
                **{f"{KNOWN_FAILURE}{name}": str(issue) for name, issue in known.items()},
            }
        )
        M.log_kpis(
            H.score(net, truth, capacity),
            report=H.report(net, truth, capacity, substations["layer"]),
        )
        mlflow.log_dict(aggregates, AGGREGATES_FILE)
        _log(net, gross, pv, substations, found, digest)
        log_evaluation_files(
            run.info.run_id,
            truth,
            substations,
            key_map=key_map,
            manifest_path=manifest_path,
            run_results_path=run_results_path,
        )
        return run.info.run_id


# ---------------------------------------------------------------- the baseline's evaluation files


def frame_digest(frame):
    """A frame's full-content hash (its index, its column names and every value, `evaluation_mlflow._content_hash`), cut to
    DIGEST_CHARS as `evaluation_set.digest` is: the digest of its input dataset."""
    columns = (frame[c] for c in frame.columns)
    return M._content_hash(frame.index.astype(str), frame.columns.astype(str), *columns)[
        : M.DIGEST_CHARS
    ]


def _sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def _logged_frames(run):
    """{name: digest} of the run's input datasets of the context EVALUATION."""
    from mlflow.utils.mlflow_tags import MLFLOW_DATASET_CONTEXT

    inputs = run.inputs.dataset_inputs if run.inputs else []
    return {
        d.dataset.name: d.dataset.digest
        for d in inputs
        if any(t.key == MLFLOW_DATASET_CONTEXT and t.value == EVALUATION for t in d.tags)
    }


def log_evaluation_files(
    run_id, truth, substations, *, key_map, manifest_path, run_results_path, client=None
):
    """Log what a scoring needs to the run `run_id`, which may be finished: the artifacts `evaluation/truth.parquet`,
    `evaluation/substations.parquet` and, with a key map, `evaluation/key_map.parquet` (its columns utility, substation, key), and
    `dbt/manifest.json` and `dbt/run_results.json`; the truth and the substations as input datasets of the context EVALUATION with their
    full-content digests (`frame_digest`); the tags `dbt_manifest_sha256`, `dbt_run_results_sha256` and `key_map_sha256`."""
    from mlflow import MlflowClient
    from mlflow.data.pandas_dataset import from_pandas
    from mlflow.entities import DatasetInput, InputTag
    from mlflow.utils.mlflow_tags import MLFLOW_DATASET_CONTEXT

    client = client or MlflowClient()
    frames = {"truth": truth, "substations": substations}
    with tempfile.TemporaryDirectory(prefix="evaluation_files_") as tmp:
        root = pathlib.Path(tmp)
        for folder in FILES:
            (root / folder).mkdir()
        for name, frame in frames.items():
            frame.to_parquet(root / EVALUATION / FILES[EVALUATION][name])
        if key_map is not None:
            pd.DataFrame(
                [(u, s, k) for (u, s), k in sorted(key_map.items())],
                columns=["utility", "substation", "key"],
            ).to_parquet(root / EVALUATION / FILES[EVALUATION]["key_map"], index=False)
        for name, path in (("manifest", manifest_path), ("run_results", run_results_path)):
            (root / DBT / FILES[DBT][name]).write_bytes(pathlib.Path(path).read_bytes())
        client.log_artifacts(run_id, tmp)
    context = [InputTag(key=MLFLOW_DATASET_CONTEXT, value=EVALUATION)]
    datasets = [
        DatasetInput(from_pandas(f, name=n, digest=frame_digest(f))._to_mlflow_entity(), context)
        for n, f in frames.items()
    ]
    client.log_inputs(run_id, datasets=datasets)
    client.set_tag(run_id, MANIFEST_TAG, _sha256(manifest_path))
    client.set_tag(run_id, RUN_RESULTS_TAG, _sha256(run_results_path))
    client.set_tag(run_id, KEY_MAP_TAG, ES.key_map_digest(key_map))


def attach(
    run_id, truth, substations, *, key_map=None, manifest_path, run_results_path, client=None
):
    """Log the evaluation files to a baseline pinned without them (`log_evaluation_files`), only when they are the run's: the
    evaluation set's digest recomputed from the truth and `capacity_mw`, the dbt manifest's sha256 and the capacity test's verdict in the
    run results must be the run's, and the truth must be its registered set's (`evaluation_set.check`, with the key map). True when
    written; False, writing nothing, when the same files are attached already. ValueError when refused, before anything is written."""
    from mlflow import MlflowClient

    client = client or MlflowClient()
    run = client.get_run(run_id)
    tags, metrics = run.data.tags, run.data.metrics
    if tags.get(BASELINE_TAG) != "true":
        raise ValueError(f"run {run_id} is not a characterization baseline (tag {BASELINE_TAG})")
    capacity = substations["capacity_mw"].astype(float)
    if M.evaluation_set_digest(truth, capacity) != tags.get("evaluation_set_digest"):
        raise ValueError("the truth and capacities are not the ones the baseline was scored on")
    if _sha256(manifest_path) != tags.get(MANIFEST_TAG):
        raise ValueError("the dbt manifest is not the one the baseline was pinned with")
    verdict = capacity_columns_described(json.loads(pathlib.Path(run_results_path).read_bytes()))
    if float(verdict.passed) != metrics.get(f"invariant_{verdict.name}"):
        raise ValueError(f"the run results' verdict of {CAPACITY_TEST} is not the baseline's")
    the_set = ES.load(f"{tags.get(ES.NAME_TAG)}@{tags.get(ES.VERSION_TAG)}", client=client)
    ES.check(truth, the_set, key_map)
    want = {
        RUN_RESULTS_TAG: _sha256(run_results_path),
        KEY_MAP_TAG: ES.key_map_digest(key_map),
        **{
            f"dataset {n}": frame_digest(f)
            for n, f in (("truth", truth), ("substations", substations))
        },
    }
    held = {**tags, **{f"dataset {n}": d for n, d in _logged_frames(run).items()}}
    if all(held.get(k) == v for k, v in want.items()):
        return False
    if RUN_RESULTS_TAG in tags or _logged_frames(run):
        raise ValueError(
            f"baseline run {run_id} carries other evaluation files: they are never replaced"
        )
    log_evaluation_files(
        run_id,
        truth,
        substations,
        key_map=key_map,
        manifest_path=manifest_path,
        run_results_path=run_results_path,
        client=client,
    )
    return True


@dataclasses.dataclass
class EvaluationFiles:
    """A baseline's evaluation files, downloaded and checked (`evaluation_files`): local paths (`key_map` None when it has none), the
    registered set as `<name>@<version>` and the evaluation protocol. The fields are `challenger shadow`'s argument names."""

    truth: str
    substations: str
    key_map: str | None
    manifest: str
    run_results: str
    evaluation_set: str
    protocol: str


def evaluation_files(baseline_run_id, dest, client=None):
    """The baseline run's evaluation files, downloaded into `dest`, every digest checked again against the run's tags and input datasets.
    ValueError when the run carries none (`python -m dt baseline attach` logs them) or a file does not have its digest."""
    from mlflow import MlflowClient

    client = client or MlflowClient()
    run = client.get_run(baseline_run_id)
    tags = run.data.tags
    if tags.get(BASELINE_TAG) != "true":
        raise ValueError(f"run {baseline_run_id} is not a characterization baseline")
    logged = _logged_frames(run)
    if RUN_RESULTS_TAG not in tags or set(logged) != {"truth", "substations"}:
        raise ValueError(
            f"baseline run {baseline_run_id} carries no evaluation files: run `python -m dt baseline attach` on it"
        )
    paths = {}
    for folder, files in FILES.items():
        local = pathlib.Path(client.download_artifacts(baseline_run_id, folder, str(dest)))
        paths.update({name: local / file for name, file in files.items()})
    frames = {n: pd.read_parquet(paths[n]) for n in ("truth", "substations")}
    key_map = ES.read_key_map(paths["key_map"]) if paths["key_map"].is_file() else None
    found = {
        MANIFEST_TAG: _sha256(paths["manifest"]),
        RUN_RESULTS_TAG: _sha256(paths["run_results"]),
        KEY_MAP_TAG: ES.key_map_digest(key_map),
        "evaluation_set_digest": M.evaluation_set_digest(
            frames["truth"], frames["substations"]["capacity_mw"].astype(float)
        ),
    }
    wrong = [k for k, v in found.items() if tags.get(k) != v]
    wrong += [f"the dataset {n}" for n, f in frames.items() if frame_digest(f) != logged[n]]
    if wrong:
        raise ValueError(f"baseline run {baseline_run_id}'s evaluation files do not match: {wrong}")
    return EvaluationFiles(
        **{n: str(paths[n]) for n in ("truth", "substations", "manifest", "run_results")},
        key_map=str(paths["key_map"]) if key_map is not None else None,
        evaluation_set=f"{tags[ES.NAME_TAG]}@{tags[ES.VERSION_TAG]}",
        protocol=tags["evaluation_protocol"],
    )


# ---------------------------------------------------------------- comparing a candidate with the baseline


@dataclasses.dataclass
class Comparison:
    """`regressions`: sentences, empty when none; `known_failures` and `cleared`: {invariant: issue}, the baseline's known failures
    that still fail and that now pass."""

    regressions: list[str]
    known_failures: dict[str, str]
    cleared: dict[str, str]


def _golden(client, run_id, tmp):
    folder = pathlib.Path(client.download_artifacts(run_id, SAMPLES, tmp))
    out = {}
    for path in sorted(folder.glob("*.npz")):
        with np.load(path, allow_pickle=False) as z:
            out[path.stem] = {f: np.array(z[f]) for f in z.files}
    return out


def compare(candidate, baseline, byte_identical=False, *, client=None):
    """The candidate run against the baseline run (run ids). ValueError when the baseline is not one, or a run lacks an invariant."""
    from mlflow import MlflowClient

    client = client or MlflowClient()
    cand, base = client.get_run(candidate), client.get_run(baseline)
    if base.data.tags.get(BASELINE_TAG) != "true":
        raise ValueError(f"run {baseline} is not a characterization baseline (tag {BASELINE_TAG})")
    for role, run in (("candidate", cand), ("baseline", base)):
        missing = [n for n in INVARIANTS if f"invariant_{n}" not in run.data.metrics]
        if missing:
            raise ValueError(f"the {role}'s run lacks the invariants {missing}")
    regressions: list[str] = []
    known: dict[str, str] = {}
    cleared: dict[str, str] = {}
    for name in INVARIANTS:
        was, now = base.data.metrics[f"invariant_{name}"], cand.data.metrics[f"invariant_{name}"]
        issue = base.data.tags.get(f"{KNOWN_FAILURE}{name}", "")
        if was and not now:
            regressions.append(
                f"invariant {name} passed on the baseline and fails: measured "
                f"{cand.data.metrics.get(f'invariant_{name}_value')!r}"
            )
        elif not was:
            (cleared if now else known)[name] = issue
    if byte_identical:
        first_difference = _governance("engine_equivalence").first_difference
        with tempfile.TemporaryDirectory(prefix="golden_compare_") as tmp:
            diff = first_difference(
                _golden(client, baseline, f"{tmp}/base"), _golden(client, candidate, f"{tmp}/cand")
            )
        if diff:
            regressions.append(f"the golden samples differ: {diff}")
    return Comparison(regressions, known, cleared)


# ---------------------------------------------------------------- the verb `python -m dt baseline`


def main(argv=None):
    """`pin` (prints the run id), `attach` (0 attached or already attached, 2 refused) and `compare` (0 no regression, 1 a regression,
    2 refused)."""
    ap = argparse.ArgumentParser(
        prog="python -m dt baseline",
        description="The characterization baseline (decision 0082 point 1).",
    )
    sub = ap.add_subparsers(dest="verb", required=True)
    p = sub.add_parser("pin", help="pin the champion's characterization baseline run")
    for name in ("net", "gross", "pv", "truth"):
        p.add_argument(
            f"--{name}", required=True, help="a Parquet file: hours x substations, in MW"
        )
    p.add_argument(
        "--substations",
        required=True,
        help="a Parquet file indexed by substation: area, layer, capacity_mw",
    )
    p.add_argument(
        "--evaluation-set", required=True, help="the registered evaluation set, <name>@<version>"
    )
    p.add_argument(
        "--key-map",
        help="a Parquet file with the columns utility, substation, key: each member's column in the truth",
    )
    p.add_argument("--protocol", required=True)
    p.add_argument("--manifest", required=True, help="the dbt manifest (dbt/target/manifest.json)")
    p.add_argument(
        "--run-results",
        required=True,
        help=f"dbt's run results holding the test {CAPACITY_TEST} (dbt/target/run_results.json)",
    )
    p.add_argument("--git-sha", required=True)
    p.add_argument("--known-failure", action="append", default=[], metavar="INVARIANT=ISSUE")
    t = sub.add_parser("attach", help="log the evaluation files to a baseline pinned without them")
    t.add_argument("run", help="the baseline run id")
    for flag in ("--truth", "--substations", "--manifest", "--run-results"):
        t.add_argument(flag, required=True, help="the file the baseline was pinned with")
    t.add_argument("--key-map", help="the key map the baseline was pinned with, if any")
    c = sub.add_parser("compare", help="compare a candidate run with the baseline run")
    c.add_argument("candidate")
    c.add_argument("baseline")
    c.add_argument("--byte-identical", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.verb == "attach":
            written = attach(
                a.run,
                pd.read_parquet(a.truth),
                pd.read_parquet(a.substations),
                key_map=ES.read_key_map(a.key_map) if a.key_map else None,
                manifest_path=a.manifest,
                run_results_path=a.run_results,
            )
            done = "attached to" if written else "already attached, nothing written:"
            print(f"evaluation files {done} baseline run {a.run}")
            return 0
        if a.verb == "pin":
            known = dict(item.split("=", 1) for item in a.known_failure)
            registered = ES.load(a.evaluation_set)
            frames = {
                n: pd.read_parquet(getattr(a, n))
                for n in ("net", "gross", "pv", "truth", "substations")
            }
            run_id = pin(
                frames["net"],
                frames["gross"],
                frames["pv"],
                frames["truth"],
                frames["substations"],
                protocol=a.protocol,
                manifest_path=a.manifest,
                run_results_path=a.run_results,
                git_sha=a.git_sha,
                evaluation_set=registered,
                known_failures=known,
                key_map=ES.read_key_map(a.key_map) if a.key_map else None,
            )
            print(f"characterization baseline pinned: run {run_id}")
            return 0
        result = compare(a.candidate, a.baseline, a.byte_identical)
    except ValueError as exc:
        print(f"baseline refused: {exc}", file=sys.stderr)
        return 2
    for name, issue in result.known_failures.items():
        print(f"  known failure {name} ({issue}) still fails")
    for name, issue in result.cleared.items():
        print(f"  known failure {name} ({issue}) passes: cleared pending promotion")
    for line in result.regressions:
        print(f"  REGRESSION: {line}")
    return 1 if result.regressions else 0
