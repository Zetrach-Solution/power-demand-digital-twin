"""Register a logged pyfunc as a model version in the MLflow Model Registry, and resolve an alias (decision 0080 points 1 and 2, #1177).

The MLflow Model Registry is the one registry. A new version enters as `@challenger`; a consumer resolves an alias, never a version
number:

    from dt.registry import model_registry as R

    info = mlflow.pyfunc.log_model(name="model", python_model="model.py", signature=signature)   # inside a run
    R.register(info.model_uri, "<engine>", engine_class="R", image_digest="sha256:<64 hex>")      # <engine>-candidates@challenger
    version, run_id, model_id = R.resolve("<engine>")                                             # <engine>@champion

Each engine has two registered models, because MLflow grants permissions per registered model, never per alias: `<engine>` holds
`@champion` and only the promotion service account may write it, and `<engine>-candidates` holds every other alias and the versions the
calibration pipeline registers. Promotion copies a candidate into `<engine>` (`MlflowClient.copy_model_version`, which keeps its tags)
and moves `@champion` there, so the server, not only this code, refuses `@champion` to the account that registers.

`register` creates the candidates model if it is missing, tagged `engine_class` (decision 0036), and a version from the model URI
(`models:/m-...` from `log_model`, or `runs:/...`), tagged `git_sha` (the source run's `mlflow.source.git.commit`, read, never passed in)
and `image_digest`. It is idempotent: a version already registered from the same source is returned. Nothing here sets `@champion`:
promotion is the promotion service account's, in an approved release (decision 0080 point 4).

The client reads `MLFLOW_TRACKING_URI` and `~/.mlflow/credentials`; nothing here names a server or an account. RUNBOOK, "Registering a
model version", names the account and its permission. As a task, `pgdt_pins.task(..., "dt.registry.model_registry:main", args=...)`.
"""

from __future__ import annotations

import argparse
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mlflow import MlflowClient
    from mlflow.entities.model_registry import ModelVersion

CHAMPION = "champion"
CHALLENGER = "challenger"
GIT_TAG = "mlflow.source.git.commit"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ENGINE_CLASS = re.compile(r"[A-Z]")
LOGGED = re.compile(r"models:/(m-[0-9a-f]+)")
COPIED = re.compile(r"models:/([^/@]+)/([0-9]+)")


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
    git_sha = client.get_run(run_id).data.tags.get(GIT_TAG)
    if not git_sha:
        raise ValueError(
            f"run {run_id} has no {GIT_TAG} tag: a version is registered only from a run that records its commit"
        )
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
        tags={"git_sha": git_sha, "image_digest": image_digest},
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="model_registry", description=__doc__.splitlines()[0] if __doc__ else None
    )
    sub = parser.add_subparsers(dest="command", required=True)
    reg = sub.add_parser("register", help="register a logged model as a version, at @challenger")
    reg.add_argument("model_uri")
    reg.add_argument("--name", required=True)
    reg.add_argument("--engine-class", required=True)
    reg.add_argument("--image-digest", required=True)
    res = sub.add_parser("resolve", help="the version, run and logged model an alias points at")
    res.add_argument("name")
    res.add_argument("--alias", default=CHAMPION)
    args: Any = parser.parse_args(argv)
    try:
        if args.command == "register":
            v = register(
                args.model_uri,
                args.name,
                engine_class=args.engine_class,
                image_digest=args.image_digest,
            )
            print(f"{candidates(args.name)} version {v.version} @{CHALLENGER}")
        else:
            print(*resolve(args.name, args.alias))
    except ValueError as e:
        print(f"refused: {e}")
        return 2
    return 0
