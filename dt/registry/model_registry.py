"""Register a logged pyfunc as a model version in the MLflow Model Registry, resolve an alias, promote `@challenger` to `@champion`
through a passed promotion gate run, and roll `@champion` back (decision 0080 points 1, 2 and 4, #1177, #1277).

The MLflow Model Registry is the one registry. A new version enters as `@challenger`; a consumer resolves an alias, never a version
number:

    from dt.registry import model_registry as R

    info = mlflow.pyfunc.log_model(name="model", python_model="model.py", signature=signature)   # inside a run
    R.register(info.model_uri, "<engine>", engine_class="R", image_digest="sha256:<64 hex>")      # <engine>-candidates@challenger
    version, run_id, model_id = R.resolve("<engine>")                                             # <engine>@champion
    R.release_fragment("<engine>", gate_run_id="<gate run>")                                      # the release's changelog entry
    R.promote("<engine>", gate_run_id="<gate run>", release="data-platform-X.Y.Z")                # the promotion account, in a release
    R.rollback("<engine>", "<earlier promoted version>")                                          # the same account, the way back

Each engine has two registered models, because MLflow grants permissions per registered model, never per alias: `<engine>` holds
`@champion` and only the promotion service account may write it, and `<engine>-candidates` holds every other alias and the versions the
training pipeline registers. Promotion copies a candidate into `<engine>` (`MlflowClient.copy_model_version`, which keeps its tags)
and moves `@champion` there, so the server, not only this code, refuses `@champion` to the account that registers.

`register` creates the candidates model if it is missing, tagged `engine_class` (decision 0036), and a version from the model URI
(`models:/m-...` from `log_model`, or `runs:/...`), tagged `git_sha` (the source run's `mlflow.source.git.commit`, read, never passed in),
`input_snapshot_sha256` and `dbt_manifest_sha256` (the data the source run was fitted from, read from its tags the same way; a run with
no input snapshot is refused, one with no manifest hash, logged outside dbt, records none), `image_digest` and `validation_status` =
`pending` (the model inventory's field: the promotion gate sets it to `validated` or `rejected`, beside `promotion_gate_run_id`); the verbs take the digest from the build's GHCR record (`--image-record`, `published_digest`), checked to be the
registering commit's, never typed. It is idempotent: a version already registered from the same source is returned untouched, its `validation_status` kept. `register` and `set_alias` refuse
`@champion`: only `promote` and `rollback` move it, run as the promotion service account in a release the project lead approves (decision
0080 point 4); nothing in validation, the pipelines or orchestration calls them.

`promote` acts only on a passed gate run that matches the registry as it stands: the gate run (`dt/validate/promotion_gate.py`, through
`dt/validate/challenger.py` `compare`) is finished, passed and names its characterization baseline; the version at `@challenger` is
`validation_status` = `validated` by that run (`promotion_gate_run_id`); the gate's challenger run scored that version from a shadow run (`estimate_run_id`) of that version that
`dt/registry/estimate_job.py` `record` tagged `estimate_outputs=complete`, which it does only after dbt's output tests passed, over
every area of `substation_load.config.AREAS` (its param `areas`), so a challenger predicted in the evaluation run, whose output no
output test saw, never reaches `@champion`; and the gate's champion run scored the version now at
`@champion` (`champion_source` `registry`), or, while `@champion` is unset, the baseline run (`champion_source` `baseline_run`). These
checks are one function, `_accepted`, which `release_fragment` also calls: it writes the release's changelog entry only for a gate run
`promote` accepts. `promote` also takes the release, `data-platform-X.Y.Z`, and refuses unless that release's section of
`docs/changelog/data-platform.md` names the gate run. It then
copies the candidate into `<engine>` (`copy_model_version`, which keeps its tags), tags the copy `promoted_from` = `<engine>-candidates/<n>`,
points `@champion` at it and tags the copy `promotion_release` = the release. Promoting again from the same gate run in the same release
creates no version; in another release it is refused. `rollback` points `@champion` back at an earlier
promoted version, the way back within the one-release window of decision 0080 point 4. Any refusal raises ValueError and changes nothing.

`resolve --provenance` prints the champion's commit and version as one JSON line (`dt/publish/build_record.py` `champion_provenance`), for the
engine registry's champion unless a name is given: the publication build records that line (PGDT_PUB_CHAMPION, dbt's `stg_pub__build_info`).

The client reads `MLFLOW_TRACKING_URI` and `~/.mlflow/credentials`; nothing here names a server or an account. RUNBOOK, "Registering a
model version", names the account and its permission. As a task, `pgdt_pins.task(..., "dt.registry.model_registry:main", args=...)`.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mlflow import MlflowClient
    from mlflow.entities.model_registry import ModelVersion

CHAMPION = "champion"
CHALLENGER = "challenger"
GIT_TAG = "mlflow.source.git.commit"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# The data a run read (decision 0080 point 3): the sha256 over each input file's hash, and the dbt manifest's sha256.
INPUT_SNAPSHOT_TAG, MANIFEST_TAG = "input_snapshot_sha256", "dbt_manifest_sha256"
SHA256 = re.compile(r"[0-9a-f]{64}")
ENGINE_CLASS = re.compile(r"[A-Z]")
LOGGED = re.compile(r"models:/(m-[0-9a-f]+)")
COPIED = re.compile(r"models:/([^/@]+)/([0-9]+)")
PROMOTED_FROM = "promoted_from"
# The tags the promotion gate (dt/validate/promotion_gate.py) and the comparison (dt/validate/challenger.py) record, read by `promote`.
GATE_TAG, GATE_RUN_TAG, PASSED = "promotion_gate", "promotion_gate_run_id", "passed"
# A version's validation status, the model inventory's field (SR 11-7): `pending` from `register`, `validated` or `rejected` from the gate.
VALIDATION_TAG, PENDING, VALIDATED, REJECTED = (
    "validation_status",
    "pending",
    "validated",
    "rejected",
)
BASELINE_TAG, CHALLENGER_RUN_TAG, CHAMPION_RUN_TAG = (
    "baseline_run_id",
    "challenger_run_id",
    "champion_run_id",
)
CHAMPION_SOURCE_TAG, REGISTRY, BASELINE_RUN = "champion_source", "registry", "baseline_run"
MODEL_NAME_TAG, MODEL_VERSION_TAG = "model_name", "model_version"
# The shadow run the gate's challenger run scored (promotion_gate.ESTIMATE_RUN_TAG) and the tag `estimate_job.record` sets on it only
# after dbt's output tests passed; copied, because estimate_job imports this module.
ESTIMATE_RUN_TAG = "estimate_run_id"
OUTPUTS_TAG, COMPLETE = "estimate_outputs", "complete"
AREAS_PARAM = "areas"
IN_SAMPLE_TAG = "in_sample"  # promotion_gate.IN_SAMPLE_TAG, on the gate's challenger run
ROOT = Path(__file__).resolve().parents[2]
# The GHCR record's reader; conf/deploy/ is not a package, so it is loaded by path.
IMAGE_DIGESTS = ROOT / "conf" / "deploy" / "image_digests.py"
# The release that approved a promotion (decision 0080 point 4): its changelog section names the gate run; the copy is tagged with it.
RELEASE, PROMOTION_RELEASE = re.compile(r"data-platform-\d+\.\d+\.\d+"), "promotion_release"
CHANGELOG = ROOT / "docs" / "changelog" / "data-platform.md"
FRAGMENTS = ROOT / "changelog.d" / "data-platform"


def candidates(name: str) -> str:
    """The registered model that holds `name`'s registered versions and every alias but `@champion`."""
    return f"{name}-candidates"


def holder(name: str, alias: str) -> str:
    """The registered model that holds `alias` of `name`: `name` itself for `@champion`, its candidates model for any other."""
    return name if alias == CHAMPION else candidates(name)


def alias_uri(name: str, alias: str) -> str:
    """The `models:/` URI of `alias` of `name`, on the registered model that holds it."""
    return f"models:/{holder(name, alias)}@{alias}"


def _client(client: MlflowClient | None) -> MlflowClient:
    if client is not None:
        return client
    from mlflow import MlflowClient

    return MlflowClient()


def _refuse_champion(alias: str) -> None:
    if alias == CHAMPION:
        raise ValueError(
            f"@{CHAMPION} is moved only by the promotion service account in an approved release (decision 0080 point 4)"
        )


def _source(client: MlflowClient, model_uri: str) -> tuple[str, str | None]:
    """The run id and logged-model id (None for a `runs:/` URI) the URI names."""
    if model_uri.startswith("runs:/"):
        return model_uri.removeprefix("runs:/").split("/", 1)[0], None
    match = LOGGED.fullmatch(model_uri)
    if not match:
        raise ValueError(
            f"{model_uri!r}: a version is registered from a logged model (models:/m-...) or a run (runs:/...)"
        )
    logged = client.get_logged_model(match.group(1))
    if not logged.source_run_id:
        raise ValueError(
            f"{model_uri!r}: the logged model has no source run, so its git sha is unknown"
        )
    return logged.source_run_id, logged.model_id


def _commit(client: MlflowClient, run_id: str) -> str:
    git_sha = client.get_run(run_id).data.tags.get(GIT_TAG)
    if not git_sha:
        raise ValueError(
            f"run {run_id} has no {GIT_TAG} tag: a version is registered only from a run that records its commit"
        )
    return str(git_sha)


def _snapshot(client: MlflowClient, run_id: str) -> dict[str, str]:
    """The source run's data tags, `input_snapshot_sha256` and, when it has one, `dbt_manifest_sha256`. ValueError without a snapshot."""
    tags = client.get_run(run_id).data.tags
    snapshot = tags.get(INPUT_SNAPSHOT_TAG) or ""
    if not SHA256.fullmatch(snapshot):
        raise ValueError(
            f"run {run_id} {INPUT_SNAPSHOT_TAG} is {snapshot!r}: a version is registered only from a run that records its data, 64 hex"
        )
    return {INPUT_SNAPSHOT_TAG: snapshot} | (
        {MANIFEST_TAG: tags[MANIFEST_TAG]} if tags.get(MANIFEST_TAG) else {}
    )


def published_digest(
    record_path: str | Path, git_sha: str, image: str = "pgdt-substation-load"
) -> str:
    """The digest of `image` in the GHCR record of `.github/workflows/build_images.yml`'s `publish` job (its artifact `image-digests`),
    read by `conf/deploy/image_digests.py` `read_published`, which checks the record and that it is `git_sha`'s. ValueError when not."""
    spec = importlib.util.spec_from_file_location("image_digests", IMAGE_DIGESTS)
    if spec is None or spec.loader is None:
        raise ValueError(f"{IMAGE_DIGESTS} cannot be loaded")
    idg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(idg)
    try:
        images = idg.read_published(record_path, git_sha)["images"]
    except idg.RecordError as e:
        raise ValueError(str(e)) from None
    if image not in images:
        raise ValueError(f"{Path(record_path).name} records no image {image}")
    return str(images[image]["digest"])


def set_alias(
    name: str, alias: str, version: str | int, *, client: MlflowClient | None = None
) -> None:
    """Point `alias` of `name`'s candidates model at `version`; `champion` is refused."""
    _refuse_champion(alias)
    _client(client).set_registered_model_alias(candidates(name), alias, str(version))


def register(
    model_uri: str,
    name: str,
    *,
    engine_class: str,
    image_digest: str,
    alias: str = CHALLENGER,
    client: MlflowClient | None = None,
) -> ModelVersion:
    """Register `model_uri` as a version of `name`'s candidates model and point `alias` (`challenger`) at it; return the version."""
    _refuse_champion(alias)
    if not DIGEST.fullmatch(image_digest or ""):
        raise ValueError(
            f"image_digest {image_digest!r}: a version is registered only with its image digest, sha256:<64 hex>"
        )
    if not ENGINE_CLASS.fullmatch(engine_class or ""):
        raise ValueError(f"engine_class {engine_class!r}: one capital letter (decision 0036)")
    from mlflow.exceptions import MlflowException

    client = _client(client)
    run_id, model_id = _source(client, model_uri)
    git_sha = _commit(client, run_id)
    data = _snapshot(client, run_id)
    held = candidates(name)
    try:
        model = client.get_registered_model(held)
    except MlflowException as e:
        if e.error_code != "RESOURCE_DOES_NOT_EXIST":
            raise
        model = client.create_registered_model(held, tags={"engine_class": engine_class})
    found = model.tags.get("engine_class")
    if found is None:
        client.set_registered_model_tag(held, "engine_class", engine_class)
    elif found != engine_class:
        raise ValueError(f"{held} is registered with engine_class {found!r}, not {engine_class!r}")
    same = [v for v in client.search_model_versions(f"name = '{held}'") if v.source == model_uri]
    if same:
        return min(
            same, key=lambda v: int(v.version)
        )  # registered before: no new version, no alias moved
    version = client.create_model_version(
        held,
        model_uri,
        run_id=run_id,
        model_id=model_id,
        tags={"git_sha": git_sha, "image_digest": image_digest, **data, VALIDATION_TAG: PENDING},
    )
    set_alias(name, alias, version.version, client=client)
    return version


def resolve(
    name: str, alias: str = CHAMPION, *, client: MlflowClient | None = None
) -> tuple[int, str | None, str | None]:
    """The version, run id and logged-model id `alias` points at (`@champion` on `name`, any other alias on its candidates model): the
    one call a consumer makes. MLflow 3.18.1's SQL registry store keeps no model id on a version, so it is read from the version's
    `models:/m-...` source when the field is empty, through the candidate a promoted copy (`models:/<name>-candidates/<n>`) names."""
    client = _client(client)
    version = client.get_model_version_by_alias(holder(name, alias), alias)
    source = version.source or ""
    if copied := COPIED.fullmatch(source):
        source = client.get_model_version(copied.group(1), copied.group(2)).source or ""
    logged = LOGGED.fullmatch(source)
    return (
        int(version.version),
        version.run_id,
        getattr(version, "model_id", None) or (logged.group(1) if logged else None),
    )


_MISSING = ("RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE")


def _by_alias(client: MlflowClient, model: str, alias: str) -> ModelVersion | None:
    """The version `alias` of the registered model `model` points at, or None when the alias or the model is not set."""
    from mlflow.exceptions import MlflowException

    try:
        return client.get_model_version_by_alias(model, alias)
    except MlflowException as e:
        if e.error_code not in _MISSING:
            raise
        return None


def _run(client: MlflowClient, run_id: str | None, role: str) -> Any:
    from mlflow.exceptions import MlflowException

    if not run_id:
        raise ValueError(f"the gate run names no {role} run")
    try:
        return client.get_run(run_id)
    except MlflowException as e:
        if e.error_code not in _MISSING:
            raise
        raise ValueError(f"{role} run {run_id} does not exist") from None


def _copies(client: MlflowClient, name: str, source: str) -> list[ModelVersion]:
    return sorted(
        (v for v in client.search_model_versions(f"name = '{name}'") if v.source == source),
        key=lambda v: int(v.version),
    )


def _check_shadow(client: MlflowClient, run_id: str | None, held: str, version: str) -> None:
    """ValueError unless `run_id` is a shadow run of `held` version `version` whose output passed the output tests in every area."""
    from substation_load.config import AREAS

    if not run_id:
        raise ValueError(
            f"the gate's challenger run names no {ESTIMATE_RUN_TAG}: its output was predicted in the evaluation run, which no "
            f"output test saw; gate a release with `compare --estimate-run`"
        )
    shadow = _run(client, run_id, "shadow")
    tags, params = shadow.data.tags, shadow.data.params
    if tags.get(OUTPUTS_TAG) != COMPLETE:
        raise ValueError(
            f"shadow run {run_id} is {OUTPUTS_TAG}={tags.get(OUTPUTS_TAG)!r}, not {COMPLETE}"
        )
    if (tags.get(MODEL_NAME_TAG), tags.get(MODEL_VERSION_TAG)) != (held, version):
        raise ValueError(
            f"shadow run {run_id} is of {tags.get(MODEL_NAME_TAG)}/{tags.get(MODEL_VERSION_TAG)}, not {held}/{version}"
        )
    missing = [a for a in AREAS if a not in (params.get(AREAS_PARAM) or "").split(",")]
    if missing:
        raise ValueError(
            f"shadow run {run_id} did not estimate {', '.join(missing)}: no output test saw those areas"
        )


@dataclass(frozen=True)
class Accepted:
    """What `_accepted` found: the version at `@challenger`, `@champion` (None when unset), the copies of the candidate already in
    `name`, the gate run's tags and its challenger run's; `promoted` when `@champion` is already this candidate's copy."""

    candidate: ModelVersion
    champion: ModelVersion | None
    done: list[ModelVersion]
    gate: dict[str, str]
    scored: dict[str, str]
    promoted: bool


def _accepted(client: MlflowClient, name: str, gate_run_id: str) -> Accepted:
    """The one check of a gate run, shared by `promote` and `release_fragment`: ValueError unless `gate_run_id` passed and matches the
    registry as it stands (see the module's docstring). It changes nothing."""
    held = candidates(name)
    candidate = _by_alias(client, held, CHALLENGER)
    if candidate is None:
        raise ValueError(f"{alias_uri(name, CHALLENGER)} is not set: there is nothing to promote")
    source = f"models:/{held}/{candidate.version}"
    champion = _by_alias(client, name, CHAMPION)
    done = _copies(client, name, source)
    gate = _run(client, gate_run_id, "gate")
    tags = gate.data.tags
    if gate.info.status != "FINISHED":
        raise ValueError(f"gate run {gate_run_id} is {gate.info.status}, not FINISHED")
    if tags.get(GATE_TAG) != PASSED:
        raise ValueError(
            f"gate run {gate_run_id} is {GATE_TAG}={tags.get(GATE_TAG)!r}, not {PASSED}"
        )
    if not tags.get(BASELINE_TAG):
        raise ValueError(
            f"gate run {gate_run_id} names no {BASELINE_TAG}: a promotion is gated on the characterization baseline too"
        )
    version_tags = candidate.tags or {}
    status = version_tags.get(VALIDATION_TAG)
    if status != VALIDATED or version_tags.get(GATE_RUN_TAG) != gate_run_id:
        raise ValueError(
            f"{held} version {candidate.version} (@{CHALLENGER}) is {VALIDATION_TAG}={status!r} by gate run "
            f"{version_tags.get(GATE_RUN_TAG)!r}, not {VALIDATED} by {gate_run_id}; a version gated before {VALIDATION_TAG} "
            f"existed is gated again"
        )
    scored = _run(client, tags.get(CHALLENGER_RUN_TAG), "challenger").data.tags
    if (scored.get(MODEL_NAME_TAG), scored.get(MODEL_VERSION_TAG)) != (
        held,
        str(candidate.version),
    ):
        raise ValueError(
            f"gate run {gate_run_id}'s challenger run scored {scored.get(MODEL_NAME_TAG)}/{scored.get(MODEL_VERSION_TAG)}, "
            f"not {held}/{candidate.version}"
        )
    _check_shadow(client, scored.get(ESTIMATE_RUN_TAG), held, str(candidate.version))
    if champion is not None and any(v.version == champion.version for v in done):
        return Accepted(candidate, champion, done, dict(tags), dict(scored), True)
    expected = BASELINE_RUN if champion is None else REGISTRY
    if tags.get(CHAMPION_SOURCE_TAG) != expected:
        now = "not set" if champion is None else f"version {champion.version}"
        raise ValueError(
            f"{alias_uri(name, CHAMPION)} is {now}, but gate run {gate_run_id} is {CHAMPION_SOURCE_TAG}="
            f"{tags.get(CHAMPION_SOURCE_TAG)!r}, not {expected}"
        )
    if champion is not None:
        held_by = _run(client, tags.get(CHAMPION_RUN_TAG), "champion").data.tags
        if (held_by.get(MODEL_NAME_TAG), held_by.get(MODEL_VERSION_TAG)) != (
            name,
            str(champion.version),
        ):
            raise ValueError(
                f"gate run {gate_run_id}'s champion run scored {held_by.get(MODEL_NAME_TAG)}/{held_by.get(MODEL_VERSION_TAG)}, "
                f"not the champion now in place, {name}/{champion.version}"
            )
    return Accepted(candidate, champion, done, dict(tags), dict(scored), False)


def _released(release: str, gate_run_id: str, changelog: str | Path | None) -> None:
    """ValueError unless `release` is `data-platform-X.Y.Z` and its section of the changelog names `gate_run_id`."""
    if not RELEASE.fullmatch(release or ""):
        raise ValueError(
            f"release {release!r}: @{CHAMPION} moves only in a release, data-platform-X.Y.Z (decision 0080 point 4)"
        )
    path = Path(changelog) if changelog else CHANGELOG
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    section = re.search(
        rf"^## \[{re.escape(release)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.M | re.S
    )
    if section is None or gate_run_id not in section.group(1):
        raise ValueError(
            f"the section [{release}] of {path.name} does not name gate run {gate_run_id}: the release's entry names its gate run"
        )


def release_fragment(name: str, *, gate_run_id: str, client: MlflowClient | None = None) -> str:
    """The release's changelog fragment for promoting `name` through the gate run `gate_run_id`, in Markdown, only for a gate run that
    `promote` accepts now (ValueError otherwise). Every value is read from MLflow; no KPI figure, which are the gate run's comparison."""
    client = _client(client)
    found = _accepted(client, name, gate_run_id)
    if found.promoted:
        raise ValueError(
            f"{name} @{CHAMPION} is already the copy promoted through gate run {gate_run_id}"
        )
    held, n, vtags, gate = (
        candidates(name),
        found.candidate.version,
        found.candidate.tags or {},
        found.gate,
    )
    replaces = (
        f"`{name}` version {found.champion.version}"
        if found.champion is not None
        else f"no registered champion; the characterization baseline run `{gate.get(CHAMPION_RUN_TAG)}`"
    )
    the_set = f"{gate.get('evaluation_set', 'not recorded')}@{gate.get('evaluation_set_version', 'not recorded')}"
    in_sample = gate.get(IN_SAMPLE_TAG) or found.scored.get(IN_SAMPLE_TAG) or "not recorded"
    return (
        f"**`{name}` @{CHAMPION} moves to the candidate `{held}/{n}`** (decision 0080 point 4). "
        f"The candidate is commit `{vtags.get('git_sha')}`, image `{vtags.get('image_digest')}`. It replaces {replaces}. "
        f"Gate run `{gate_run_id}`, verdict `{gate.get(GATE_TAG)}`, scored the shadow run `{found.scored.get(ESTIMATE_RUN_TAG)}` "
        f"on the evaluation set `{the_set}`, digest `{gate.get('evaluation_set_digest', 'not recorded')}`; in-sample: `{in_sample}`. "
        f"The figures are the gate run's `promotion_gate/comparison.json`; this entry carries none.\n"
    )


def promote(
    name: str,
    *,
    gate_run_id: str,
    release: str,
    changelog: str | Path | None = None,
    client: MlflowClient | None = None,
) -> ModelVersion:
    """Copy the version at `<name>-candidates@challenger` into `name`, tag the copy `promoted_from` and `promotion_release` and point
    `@champion` at it, only when the gate run `gate_run_id` passed and matches the registry as it stands (see the module's docstring)
    and the section `release` of the data platform's changelog names it; return the copy. ValueError, with nothing changed, when refused."""
    _released(release, gate_run_id, changelog)
    client = _client(client)
    found = _accepted(client, name, gate_run_id)
    champion, held, version = found.champion, candidates(name), found.candidate.version
    if found.promoted and champion is not None:
        if (champion.tags or {}).get(PROMOTION_RELEASE) != release:
            raise ValueError(
                f"{name} version {champion.version} was promoted through gate run {gate_run_id} in "
                f"{(champion.tags or {}).get(PROMOTION_RELEASE)!r}, not {release}"
            )
        return champion  # promoted from this gate run before: no new version, no alias moved
    copy = (
        found.done[0]
        if found.done
        else client.copy_model_version(f"models:/{held}/{version}", name)
    )
    client.set_model_version_tag(name, copy.version, PROMOTED_FROM, f"{held}/{version}")
    client.set_registered_model_alias(name, CHAMPION, str(copy.version))
    client.set_model_version_tag(name, copy.version, PROMOTION_RELEASE, release)
    return client.get_model_version(name, str(copy.version))


def rollback(
    name: str, version: str | int, *, client: MlflowClient | None = None
) -> ModelVersion | None:
    """Point `@champion` of `name` back at `version`, an earlier promoted version; return the version it replaced (None when
    `@champion` was unset). ValueError, with nothing changed, for a version that does not exist, was not promoted, or already holds
    `@champion`."""
    from mlflow.exceptions import MlflowException

    client = _client(client)
    try:
        target = client.get_model_version(name, str(version))
    except MlflowException as e:
        if e.error_code not in _MISSING:
            raise
        raise ValueError(f"{name} has no version {version}") from None
    if not (target.tags or {}).get(PROMOTED_FROM):
        raise ValueError(
            f"{name} version {version} has no {PROMOTED_FROM} tag: it was never promoted"
        )
    replaced = _by_alias(client, name, CHAMPION)
    if replaced is not None and str(replaced.version) == str(target.version):
        raise ValueError(f"{name} version {version} already holds @{CHAMPION}")
    client.set_registered_model_alias(name, CHAMPION, str(target.version))
    return replaced


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="model_registry", description=__doc__.splitlines()[0] if __doc__ else None
    )
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="register a logged model as a version, at @challenger")
    reg.add_argument("model_uri")
    reg.add_argument("--name", required=True)
    reg.add_argument("--engine-class", required=True)
    image = reg.add_mutually_exclusive_group(required=True)
    image.add_argument(
        "--image-record",
        help="the publish run's image-digests.json (gh run download -n image-digests)",
    )
    image.add_argument("--image-digest", help="sha256:<64 hex>, for a test store only")
    res = sub.add_parser("resolve", help="the version, run and logged model an alias points at")
    res.add_argument(
        "name",
        nargs="?",
        help="required but with --provenance, whose default is the engine registry's champion",
    )
    res.add_argument("--alias", default=CHAMPION)
    res.add_argument(
        "--provenance",
        action="store_true",
        help="one JSON line, {engine, main_sha, estimate_version}, of @champion (dt/publish/build_record.py champion_provenance): "
        "the file PGDT_PUB_CHAMPION names, which dbt's stage stg_pub__build_info records",
    )
    pro = sub.add_parser(
        "promote", help="@challenger to @champion, through a passed promotion gate run"
    )
    pro.add_argument("name")
    pro.add_argument("--gate-run", required=True)
    pro.add_argument(
        "--release",
        required=True,
        help="data-platform-X.Y.Z, whose changelog section names the gate run",
    )
    frag = sub.add_parser(
        "fragment", help="the release's changelog fragment for a gate run promote accepts"
    )
    frag.add_argument("name")
    frag.add_argument("--gate-run", required=True)
    frag.add_argument("--issue", required=True, type=int)
    back = sub.add_parser("rollback", help="point @champion back at an earlier promoted version")
    back.add_argument("name")
    back.add_argument("--version", required=True)
    args: Any = parser.parse_args(argv)
    from mlflow.exceptions import MlflowException

    try:
        if args.command == "promote":
            v = promote(args.name, gate_run_id=args.gate_run, release=args.release)
            print(
                f"{args.name} version {v.version} @{CHAMPION} ({PROMOTED_FROM} {v.tags[PROMOTED_FROM]}, {args.release})"
            )
        elif args.command == "fragment":
            path = FRAGMENTS / f"{args.issue}.changed.md"
            if path.exists():
                raise ValueError(f"{path.name} exists")
            path.write_text(
                release_fragment(args.name, gate_run_id=args.gate_run), encoding="utf-8"
            )
            print(path)
        elif args.command == "rollback":
            old = rollback(args.name, args.version)
            print(
                f"{args.name} @{CHAMPION}: version {old.version if old else None} -> {args.version}"
            )
        elif args.command == "register":
            digest = args.image_digest
            if args.image_record:
                client = _client(None)
                digest = published_digest(
                    args.image_record, _commit(client, _source(client, args.model_uri)[0])
                )
            v = register(
                args.model_uri,
                args.name,
                engine_class=args.engine_class,
                image_digest=digest,
            )
            print(f"{candidates(args.name)} version {v.version} @{CHALLENGER}")
        elif args.provenance:
            if args.alias != CHAMPION:
                parser.error(f"--provenance reads @{CHAMPION} alone")
            from dt.engine import registry as engines
            from dt.publish import build_record

            engine = args.name or engines.champion()["id"]
            main_sha, version = build_record.champion_provenance(engine)
            print(json.dumps({"engine": engine, "main_sha": main_sha, "estimate_version": version}))
        elif args.name is None:
            parser.error("resolve needs NAME (or --provenance)")
        else:
            print(*resolve(args.name, args.alias))
    except ValueError as e:
        print(f"refused: {e}")
        return 2
    except MlflowException as e:
        if (
            e.error_code != "PERMISSION_DENIED"
        ):  # an account other than the one the registered model grants
            raise
        print(f"refused: {' '.join(str(e.message).split())}")
        return 2
    return 0
