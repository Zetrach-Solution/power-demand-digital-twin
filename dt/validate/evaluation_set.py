"""The registered evaluation set (decision 0080 point 4, decision 0082 points 1 and 5, #1254): which substations and which hours a scoring
covers, as a versioned data asset that the characterization baseline, the challenger's evaluation and an experiment load by name.

    from dt.validate import evaluation_set as ES

    run_id = ES.register(members, name="evaluation_set", version="1", manifest_path="dbt/target/manifest.json")
    registered = ES.load("evaluation_set@1")
    registered.members, registered.digest, registered.run_id
    ES.check(truth, registered)          # ValueError unless the truth's columns and calendar are the members'

or `python -m dt evaluation-set register|show` (RUNBOOK, "Registering the evaluation set").

The membership is a rule, never a list in git (decision 0057): the versioned dbt model `evaluation_set` (`dbt/models/evaluation/`) states it,
and its rows, one per member substation, are the members: the columns COLUMNS, the period hourly in JST. A new rule is a new version of the
model, never an edit of a version.

Registering is one MLflow run in the experiment EXPERIMENT. It logs the members as the run's input dataset (`mlflow.data.from_pandas`,
`log_input`) whose digest is the full-content hash of `evaluation_mlflow._content_hash`, cut to DIGEST_CHARS (MLflow's own digest reads
10,000 rows), and as the artifact MEMBERS_FILE; it is tagged NAME_TAG, VERSION_TAG, `dbt_model` (the model version's unique id in the
manifest) and `dbt_manifest_sha256`. MLflow has no dataset registry outside GenAI, so the name and version are run tags. A registered version
is never overwritten: registering the same members again returns the existing run, other members under an existing version raise ValueError.

A scoring records the set it used with `tags`: NAME_TAG, VERSION_TAG and RUN_TAG on its run. The promotion gate refuses two runs whose
name or version differ (`promotion_gate.SET_TAGS`).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import pathlib
import re
import sys
import tempfile
from collections.abc import Mapping

import pandas as pd

from dt.validate import evaluation_mlflow as M

EXPERIMENT = "evaluation-sets"
COLUMNS = ("evaluation_set", "version", "node_id", "utility", "period_start", "period_end")
PERIOD = ("period_start", "period_end")
TIMEZONE = "Asia/Tokyo"
MEMBERS_FILE = "members.parquet"
CONTEXT = "evaluation_set"
NAME_TAG = "evaluation_set"
VERSION_TAG = "evaluation_set_version"
RUN_TAG = "evaluation_set_run_id"
_REF = re.compile(r"^([A-Za-z0-9_.-]+)@([A-Za-z0-9_.-]+)$")


@dataclasses.dataclass(frozen=True)
class EvaluationSet:
    """A registered version: its name and version, its members (COLUMNS, one row per substation, sorted by node_id), its digest and the
    registration run."""

    name: str
    version: str
    members: pd.DataFrame
    digest: str
    run_id: str

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"


def parse(ref: str) -> tuple[str, str]:
    """(name, version) of `<name>@<version>`. ValueError on any other form."""
    found = _REF.match(ref or "")
    if not found:
        raise ValueError(f"an evaluation set is named <name>@<version>, not {ref!r}")
    return found.group(1), found.group(2)


def normalize(members: pd.DataFrame) -> pd.DataFrame:
    """The members in their one canonical form: exactly COLUMNS, text but for the period, the period as JST timestamps, sorted by node_id.
    ValueError on a missing or extra column, no row, or a node_id held twice."""
    if set(members.columns) != set(COLUMNS):
        raise ValueError(f"the members' columns are {sorted(members.columns)}, not {list(COLUMNS)}")
    if members.empty:
        raise ValueError("the evaluation set has no member")
    out = members.loc[:, list(COLUMNS)].copy()
    for col in COLUMNS:
        if col in PERIOD:
            out[col] = pd.to_datetime(out[col], utc=True).dt.tz_convert(TIMEZONE)
        else:
            out[col] = out[col].astype(str)
    if out["node_id"].duplicated().any():
        raise ValueError("a substation is a member twice")
    return out.sort_values("node_id", kind="mergesort").reset_index(drop=True)


def digest(members: pd.DataFrame) -> str:
    """The full-content hash of the normalized members, every value of every column, cut to DIGEST_CHARS."""
    frame = normalize(members)
    columns = [
        frame[c].dt.strftime("%Y-%m-%dT%H:%M:%S%z") if c in PERIOD else frame[c] for c in COLUMNS
    ]
    return M._content_hash(*columns)[: M.DIGEST_CHARS]


def _dbt_model(manifest: dict, name: str, version: str) -> str:
    """The unique id of the model `name`, version `version`, in a dbt manifest. ValueError when the manifest holds no such version."""
    for unique_id, node in (manifest.get("nodes") or {}).items():
        if (
            node.get("resource_type") == "model"
            and node.get("name") == name
            and str(node.get("version")) == version
        ):
            return unique_id
    raise ValueError(f"the dbt manifest has no model {name} version {version}")


def _client(client=None):
    from mlflow import MlflowClient

    return client or MlflowClient()


def _runs(client, name: str, version: str):
    """The finished registration runs of name@version."""
    experiment = client.get_experiment_by_name(EXPERIMENT)
    if experiment is None:
        return []
    return client.search_runs(
        [experiment.experiment_id],
        filter_string=(
            f"tags.{NAME_TAG} = '{name}' and tags.{VERSION_TAG} = '{version}' "
            "and attributes.status = 'FINISHED'"
        ),
    )


def _logged_digest(client, run_id: str) -> str | None:
    inputs = client.get_run(run_id).inputs
    found = [d.dataset.digest for d in (inputs.dataset_inputs if inputs else [])]
    return found[0] if len(found) == 1 else None


def _one(client, name: str, version: str):
    runs = _runs(client, name, version)
    if not runs:
        raise ValueError(f"no evaluation set {name}@{version} is registered")
    if len(runs) > 1:
        raise ValueError(f"the evaluation set {name}@{version} is registered {len(runs)} times")
    return runs[0]


def register(members: pd.DataFrame, *, name: str, version, manifest_path, client=None) -> str:
    """Register the members as name@version (see the module's docstring) and return the registration run's id. ValueError when the
    members name another set or version, the manifest lacks the model version, or the version is registered with other members."""
    import mlflow
    from mlflow.data.pandas_dataset import (
        from_pandas,  # mlflow.data.from_pandas, by the module mypy can see
    )

    version = str(version)
    parse(f"{name}@{version}")
    frame = normalize(members)
    for col, want in (("evaluation_set", name), ("version", version)):
        held = sorted(frame[col].unique())
        if held != [want]:
            raise ValueError(f"the members' {col} is {held}, not [{want!r}]")
    raw = pathlib.Path(manifest_path).read_bytes()
    dbt_model = _dbt_model(json.loads(raw), name, version)
    found = digest(frame)
    client = _client(client)
    existing = _runs(client, name, version)
    if len(existing) > 1:
        raise ValueError(f"the evaluation set {name}@{version} is registered {len(existing)} times")
    if existing:
        run_id = existing[0].info.run_id
        if _logged_digest(client, run_id) != found:
            raise ValueError(
                f"{name}@{version} is registered with other members (run {run_id}): a change is a new version"
            )
        return run_id
    experiment = client.get_experiment_by_name(EXPERIMENT)
    experiment_id = experiment.experiment_id if experiment else client.create_experiment(EXPERIMENT)
    tags = {
        NAME_TAG: name,
        VERSION_TAG: version,
        "dbt_model": dbt_model,
        "dbt_manifest_sha256": hashlib.sha256(raw).hexdigest(),
    }
    with mlflow.start_run(
        experiment_id=experiment_id, run_name=f"{name}@{version}", tags=tags
    ) as run:
        mlflow.log_input(
            from_pandas(frame, name=f"{name}@{version}", digest=found), context=CONTEXT
        )
        with tempfile.TemporaryDirectory(prefix="evaluation_set_") as tmp:
            path = pathlib.Path(tmp) / MEMBERS_FILE
            frame.to_parquet(path, index=False)
            mlflow.log_artifact(str(path))
        return run.info.run_id


def load(ref: str, *, client=None) -> EvaluationSet:
    """The registered set `<name>@<version>`. ValueError when it is not registered, registered twice, or its artifact no longer has the
    registered digest."""
    name, version = parse(ref)
    client = _client(client)
    run_id = _one(client, name, version).info.run_id
    with tempfile.TemporaryDirectory(prefix="evaluation_set_") as tmp:
        members = normalize(pd.read_parquet(client.download_artifacts(run_id, MEMBERS_FILE, tmp)))
    found, logged = digest(members), _logged_digest(client, run_id)
    if found != logged:
        raise ValueError(f"the members of {ref} do not have the registered digest (run {run_id})")
    return EvaluationSet(name, version, members, found, run_id)


def keys(registered: EvaluationSet, key_map: Mapping[tuple[str, str], str] | None = None) -> list:
    """Each member's column key in a wide frame: its node_id, or, with `key_map`, the key that map gives its (utility, register id), the
    register id being the node_id after the colon; None where the map has none."""
    m = registered.members
    if key_map is None:
        return list(m["node_id"])
    return [
        key_map.get((u, n.partition(":")[2]))
        for u, n in zip(m["utility"], m["node_id"], strict=True)
    ]


def read_key_map(path) -> dict[tuple[str, str], str]:
    """{(utility, substation): key} from a Parquet file with the columns utility, substation and key."""
    m = pd.read_parquet(path)
    return {
        (str(u), str(s)): str(k) for u, s, k in zip(m.utility, m.substation, m.key, strict=True)
    }


def key_map_digest(key_map: Mapping[tuple[str, str], str] | None) -> str:
    """The key map's tag: the sha256 of its (utility, substation, key) triples in order, or of `null` without a map."""
    triples = None if key_map is None else sorted([*pair, key] for pair, key in key_map.items())
    return hashlib.sha256(json.dumps(triples).encode("utf-8")).hexdigest()


def calendar(registered: EvaluationSet) -> pd.DatetimeIndex:
    """The set's hours, JST. ValueError when its members do not share one period."""
    periods = registered.members[list(PERIOD)].drop_duplicates()
    if len(periods) != 1:
        raise ValueError(f"the members of {registered.ref} do not share one period")
    start, end = periods.iloc[0]
    return pd.date_range(start, end, freq="h")


def check(truth: pd.DataFrame, registered: EvaluationSet, key_map=None) -> None:
    """ValueError unless the truth's columns are the members' keys (`keys`) and its index is the set's calendar. A truth index without a
    time zone is read as JST wall-clock hours."""
    want = keys(registered, key_map)
    if any(k is None for k in want):
        raise ValueError(
            f"the key_map has no key for {sum(k is None for k in want)} members of {registered.ref}"
        )
    have = {str(c) for c in truth.columns}
    missing, extra = set(want) - have, have - set(want)
    if missing or extra:
        raise ValueError(
            f"the truth's columns are not the members of {registered.ref}: "
            f"{len(missing)} members missing, {len(extra)} columns not members"
        )
    hours = calendar(registered)
    index = truth.index
    if isinstance(index, pd.DatetimeIndex) and index.tz is None:
        hours = hours.tz_localize(None)
    elif isinstance(index, pd.DatetimeIndex):
        index = index.tz_convert(TIMEZONE)
    if not (isinstance(index, pd.DatetimeIndex) and index.equals(hours)):
        raise ValueError(f"the truth's hours are not the calendar of {registered.ref}")


def tags(registered: EvaluationSet) -> dict[str, str]:
    """The tags a scoring on the set carries."""
    return {
        NAME_TAG: registered.name,
        VERSION_TAG: registered.version,
        RUN_TAG: registered.run_id,
    }


# ---------------------------------------------------------------- the verb `python -m dt evaluation-set`


def main(argv=None):
    """`register` (prints the run id) and `show` (the set's version, digest, run and the members' count); 2 when refused."""
    ap = argparse.ArgumentParser(
        prog="python -m dt evaluation-set",
        description="The registered evaluation set (decision 0080 point 4).",
    )
    sub = ap.add_subparsers(dest="verb", required=True)
    r = sub.add_parser(
        "register", help="register the rows of the dbt model evaluation_set as one version"
    )
    r.add_argument(
        "members",
        help="a Parquet file of the model version's rows, its columns " + ", ".join(COLUMNS),
    )
    r.add_argument("--name", default="evaluation_set")
    r.add_argument("--version", required=True, help="the dbt model's version")
    r.add_argument("--manifest", required=True, help="the dbt manifest (dbt/target/manifest.json)")
    s = sub.add_parser("show", help="the registered version's digest, run and size")
    s.add_argument("ref", help="<name>@<version>")
    a = ap.parse_args(argv)
    try:
        if a.verb == "register":
            run_id = register(
                pd.read_parquet(a.members), name=a.name, version=a.version, manifest_path=a.manifest
            )
            print(f"evaluation set {a.name}@{a.version}: run {run_id}")
            return 0
        registered = load(a.ref)
    except ValueError as exc:
        print(f"evaluation set refused: {exc}", file=sys.stderr)
        return 2
    hours = calendar(registered)
    print(f"evaluation set {registered.ref}: run {registered.run_id}, digest {registered.digest}")
    print(
        f"  {len(registered.members)} substations, {hours[0]} to {hours[-1]} ({len(hours)} hours)"
    )
    return 0
