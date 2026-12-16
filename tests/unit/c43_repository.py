"""C43's repository half (decision 0049, rule 3): what the declared-table contract judges from files, with no database. dbt cannot read either input,
so it is a unit test (tests/unit/test_c43.py plants its faults and runs it on the real files):
  the publish schema  `pub` of the publication database pgdt_pub, as db/pub/grants.yml lists it (`pub_tables`; no role of the warehouse has a route to
                      pgdt_pub), held against the sources of dbt/models/published/ that are named pgdt_pub or say `served_from: pgdt_pub`;
  the list            the baseline, var c43_undeclared_baseline of dbt/dbt_project.yml, as {database.schema.table: owner} with the databases `warehouse` and
                      pgdt_pub. It never grows: a line its first committed version (governance/undeclared_tables_baseline.txt, read from git by
                      governance/data_files.py first_version) did not hold fails, and every owner is a role of governance/policies/roles.yaml.
The warehouse half is dbt's own test, dbt/tests/contracts/c43_every_relation_is_declared_or_on_the_baseline.sql."""

import pathlib
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
from data_files import first_version  # noqa: E402,F401  (the list's first committed text)

WAREHOUSE, PUB, PUBLISH_SCHEMA = "warehouse", "pgdt_pub", "pub"
DBT_PROJECT = REPO / "dbt" / "dbt_project.yml"
FIRST_BASELINE = (
    REPO / "governance" / "undeclared_tables_baseline.txt"
)  # where the list was first committed; read from git, never from the tree
PUBLISHED_SOURCES = REPO / "dbt" / "models" / "published"
PUB_GRANTS = REPO / "db" / "pub" / "grants.yml"
ROLES = REPO / "governance" / "policies" / "roles.yaml"


def baseline(path=DBT_PROJECT):
    """{database.schema.table: owner} of the list as it is, the schema `estimates` standing for the warehouse's estimates schema."""
    from dt.db.client import ESTIMATES_SCHEMA

    var = (
        yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))["vars"][
            "c43_undeclared_baseline"
        ]
        or {}
    )
    return {
        f"{db}.{ESTIMATES_SCHEMA if (db, schema) == (WAREHOUSE, 'estimates') else schema}.{table}": owner
        for db, schemas in var.items()
        for schema, tables in (schemas or {}).items()
        for table, owner in (tables or {}).items()
    }


def read_first(text):
    """{relation: owner} of the list's first committed text, one 'database.schema.table owner' a line. The warehouse's database, which the text
    names by its name of the time, is `warehouse` here, as in the list as it is."""
    lines = [line.split("#", 1)[0].split() for line in text.splitlines()]
    return {
        (rel if rel.startswith(PUB + ".") else f"{WAREHOUSE}.{rel.split('.', 1)[1]}"): owner
        for rel, owner in (p for p in lines if len(p) == 2)
    }


def publish_catalogue(grants):
    """The publish schema's relations as database.schema.table, from db/pub/grants.yml (parsed)."""
    return {f"{PUB}.{PUBLISH_SCHEMA}.{t}" for t in (grants or {}).get("pub_tables") or []}


def publish_declared(docs):
    """The publish schema's relations dbt declares, from the parsed files of dbt/models/published/: each table of a source named pgdt_pub or whose
    meta says served_from: pgdt_pub, in the source's schema (by default its name), under its identifier (by default its name)."""
    return {
        f"{PUB}.{s.get('schema') or s['name']}.{t.get('identifier') or t['name']}"
        for doc in docs
        for s in (doc or {}).get("sources") or []
        if s.get("name") == PUB or (s.get("meta") or {}).get("served_from") == PUB
        for t in s.get("tables") or []
    }


def published_docs(folder=PUBLISHED_SOURCES):
    return [
        yaml.safe_load(p.read_text(encoding="utf-8"))
        for p in sorted(pathlib.Path(folder).glob("*.yml"))
    ]


def roles(path=ROLES):
    return tuple(yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8")).get("owners") or ())


def judge(publish, declared, listed, first, owners=()):
    """The verdict. `publish`: the publish schema's relations; `declared`: those dbt declares; `listed`: {relation: owner} of the list as it is;
    `first`: the same of its first committed version (None: not committed yet, so the list as it is counts as the first); `owners`: the roles an
    owner may be. Returns {problem kind: sorted relations}; an empty dict is a clean verdict."""
    pub_listed = {r for r in listed if r.startswith(PUB + ".")}
    out = {
        "undeclared": sorted(publish - declared - set(listed)),
        "declared now, delete the line": sorted(pub_listed & declared),
        "gone from the publish schema, delete the line": sorted(pub_listed - publish - declared),
        "the list grew": sorted(set(listed) - set(listed if first is None else first)),
        "owner is not a role": sorted(r for r, o in listed.items() if owners and o not in owners),
        "not a relation of the two databases": sorted(
            r for r in listed if r.count(".") != 2 or r.split(".")[0] not in (WAREHOUSE, PUB)
        ),
    }
    return {k: v for k, v in out.items() if v}
