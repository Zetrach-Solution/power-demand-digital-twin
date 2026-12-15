"""lineage_datasets: the datasets the DAGs tell the lineage view about (OpenLineage inlets and outlets), from a fixed list.

The Airflow tasks here are Bash commands, so the OpenLineage provider can extract nothing from them: a task's inputs and outputs are
declared, by name, from this list. A name not on the list raises, so a DAG cannot publish a table, a file or a schema nobody approved
for the lineage view, and the forbidden words (the answer key) are refused even if someone adds them to the list.
What reaches Marquez is a name: no row, no value, no column, no path outside the repository.

This module is not a DAG file (orchestration/, not dags/), like pgdt_pins.py, and imports no Airflow. The OpenLineage client is imported
if it is installed and otherwise every function returns an empty list, so a DAG file still parses on a machine without the emitter.
"""
import re

DB_NAMESPACE = "postgres://pgdt-db"           # the development database by its pgdt name (a name, not an address)
GIT_NAMESPACE = "git://github.com"
REPOSITORY_DATASET = "Zetrach-Solution/power-demand-digital-twin@main"   # the product repository's main branch (owner/name as in governance/as_app.py)
FILE_NAMESPACE = "file://pgdt_clone"          # the Linux clone's tree, by repository-relative path

ALLOWED = {
    DB_NAMESPACE: frozenset({
        "canonical.demand", "canonical.flow", "canonical.node", "canonical.edge",
        "canonical.station_features", "canonical.substation_pv", "canonical.release", "canonical.source_catalog",
    }),
    GIT_NAMESPACE: frozenset({REPOSITORY_DATASET}),
    FILE_NAMESPACE: frozenset({"."}),         # the clone as a whole
}

# Never a lineage name, whatever the list says: the validation answer key.
FORBIDDEN = re.compile(r"truth|tepco_bank|lt_truth|run_scores|station_key_map", re.I)


def check(namespace, name):
    """The (namespace, name) pair, or ValueError: not on the list, or a forbidden word."""
    if FORBIDDEN.search(namespace) or FORBIDDEN.search(name):
        raise ValueError(f"lineage dataset {namespace} {name} names forbidden data")
    if name not in ALLOWED.get(namespace, frozenset()):
        raise ValueError(f"lineage dataset {namespace} {name} is not on the approved list (orchestration/lineage_datasets.py)")
    return namespace, name


def enable(dag):
    """Turn lineage on for this DAG. The provider is set to selective_enable (airflow_env.sh), so a DAG that does not call this emits nothing:
    each DAG joins the lineage view when its inlets, outlets and documentation text have been looked at. Returns the DAG; a no-op where the
    provider is not installed."""
    try:
        from airflow.providers.openlineage.utils.selective_enable import enable_lineage
    except Exception:
        return dag
    enable_lineage(dag)
    return dag


def _dataset_class():
    try:
        from openlineage.client.event_v2 import Dataset
    except Exception:                          # not installed here: the DAG still parses, and declares nothing
        return None
    return Dataset


def tables(*names):
    """OpenLineage datasets for database tables of the warehouse (pgdt-db), e.g. tables("canonical.demand")."""
    return _make(DB_NAMESPACE, names)


def repository():
    """The repository's main branch on GitHub, as a dataset."""
    return _make(GIT_NAMESPACE, (REPOSITORY_DATASET,))


def clone():
    """The Linux clone the tasks run from, as a dataset."""
    return _make(FILE_NAMESPACE, (".",))


def _make(namespace, names):
    pairs = [check(namespace, n) for n in names]          # validated even where the client is absent, so a bad name fails in tests
    cls = _dataset_class()
    return [cls(namespace=ns, name=n) for ns, n in pairs] if cls else []
