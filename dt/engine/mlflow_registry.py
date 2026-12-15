"""Register the engine registry's entries in an MLflow model registry (decision 0034, #235).

The YAML under conf/model/engines/ stays the source of truth: it is in git. MLflow is the index the experiment tracking reads: one registered
model per engine, the alias `champion` or `challenger` on its newest version, and the tags `engine_class` and `entry_sha256` (the sha256 of the YAML entry). Registering is an
explicit call, never an import effect, and it is idempotent: an entry whose YAML has not changed since its newest version adds no version.

Tests use a temporary SQLite store. The real registration goes to the platform's MLflow server on ESI (a PostgreSQL backend store; RUNBOOK, "MLflow on ESI"),
at the tracking URI the caller passes (the host setting MLFLOW_TRACKING_URI), signed in as the service account promotion, the one account that may
set the engines' aliases there; nothing here chooses a server or an account.
"""

import hashlib

from dt.engine import registry

PREFIX = "engine."


def model_name(entry):
    return PREFIX + entry["id"]


def entry_sha256(entry):
    """The sha256 of the entry as committed: line endings are normalised to LF first, so a Windows checkout (CRLF) and a Linux one give the same hash and
    registering from either does not create a spurious model version."""
    return hashlib.sha256(entry["path"].read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _latest(client, name):
    versions = client.search_model_versions(f"name = '{name}'")
    return max(versions, key=lambda v: int(v.version)) if versions else None


def register(tracking_uri, entries=None, artifact_root=None):
    """Register every entry; return {engine id: (version, created)}. Raises on a store that does not answer. `artifact_root` is where a new experiment keeps its artifacts
    (tests give a temporary folder; the server decides otherwise)."""
    import mlflow
    from mlflow import MlflowClient
    from mlflow.exceptions import MlflowException

    entries = registry.load() if entries is None else entries
    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient(tracking_uri=tracking_uri, registry_uri=tracking_uri)
    out = {}
    for entry in entries:
        name, sha = model_name(entry), entry_sha256(entry)
        try:
            client.create_registered_model(name, description=entry.get("description"))
        except MlflowException:
            pass  # already registered
        latest = _latest(client, name)
        created = latest is None or latest.tags.get("entry_sha256") != sha
        if created:
            run = client.create_run(_experiment(client, name, artifact_root))
            client.log_artifact(run.info.run_id, str(entry["path"]), artifact_path="engine")
            client.set_terminated(run.info.run_id)
            latest = client.create_model_version(
                name,
                f"runs:/{run.info.run_id}/engine",
                run_id=run.info.run_id,
                tags={"entry_sha256": sha, "engine_class": entry["engine_class"]},
            )
        client.set_registered_model_tag(name, "engine_class", entry["engine_class"])
        for alias in registry.ALIASES:
            try:
                client.delete_registered_model_alias(name, alias)
            except MlflowException:
                pass
        for alias in entry["aliases"]:
            client.set_registered_model_alias(name, alias, latest.version)
        out[entry["id"]] = (int(latest.version), created)
    return out


def _experiment(client, name, artifact_root):
    found = client.get_experiment_by_name(name)
    if found:
        return found.experiment_id
    return client.create_experiment(
        name, artifact_location=f"{artifact_root}/{name}" if artifact_root else None
    )
