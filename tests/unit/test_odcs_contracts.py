"""The ODCS data contracts of the published datasets (contracts/odcs/): every published dataset has one, and none drifts from the dataset's dbt
definition, which is what the API serves (dt/api/datasets.py reads it from dbt's manifest). Each contract is also validated against the official
ODCS JSON Schema of the apiVersion it declares, vendored in contracts/odcs/standard/ and pinned by its SHA-256."""

import copy
import dataclasses
import hashlib
import json
import pathlib
import re
import sys

import jsonschema
import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_datasets import real_sources  # noqa: E402

from dt.api import datasets  # noqa: E402

CONTRACTS = REPO / "contracts" / "odcs"
STANDARD = CONTRACTS / "standard"
SUFFIX = ".odcs.yaml"
# dbt's data_type (dt/api/datasets.py TYPES) as an ODCS logicalType
LOGICAL = {
    "text": "string",
    "real": "number",
    "integer": "integer",
    "boolean": "boolean",
    "date": "date",
    "timestamp with time zone": "date",
}


def contract_paths():
    return sorted(CONTRACTS.glob(f"*{SUFFIX}"))


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def served():
    """{dataset id: Dataset} of every published dataset, as the API reads its definition."""
    return {d.id: d for d in datasets.published({"sources": real_sources()})}


def custom(entries, name):
    return next((e["value"] for e in entries or [] if e["property"] == name), None)


def drift(contract, dataset):
    """What the contract says that the dataset's definition does not, as a list of sentences; empty when they agree."""
    found = []
    if contract.get("id") != dataset.id or contract.get("name") != dataset.id:
        found.append(f"id and name are not {dataset.id!r}")
    if (
        custom(contract.get("customProperties"), "dbtSource")
        != f"source('pgdt_pub', '{dataset.id}')"
    ):
        found.append("dbtSource does not name the dataset's dbt source")
    objects = contract.get("schema") or []
    if [o.get("name") for o in objects] != [dataset.id]:
        return [*found, f"the schema is not one object named {dataset.id!r}"]
    obj = objects[0]
    if obj.get("description") != dataset.description:
        found.append("the object's description differs from dbt's")
    props = obj.get("properties") or []
    have, want = [p["name"] for p in props], list(dataset.column_names)
    found += [
        f"column {c!r} is in the definition and missing from the contract"
        for c in want
        if c not in have
    ]
    found += [
        f"column {c!r} is in the contract and not in the definition" for c in have if c not in want
    ]
    if not found and have != want:
        found.append(f"the columns are in another order: {have} for {want}")
    columns = {c.name: c for c in dataset.columns}
    for p in props:
        c = columns.get(p["name"])
        if c is None:
            continue
        if p.get("physicalType") != c.data_type or p.get("logicalType") != LOGICAL[c.data_type]:
            found.append(f"column {c.name!r}: the type is not dbt's {c.data_type!r}")
        if p.get("description") != c.description:
            found.append(f"column {c.name!r}: the description differs from dbt's")
        if custom(p.get("customProperties"), "unit") != c.unit:
            found.append(f"column {c.name!r}: the unit is not dbt's {c.unit!r}")
        if p.get("primaryKey") and not p.get("required"):
            found.append(f"column {c.name!r}: a key column is required")
    return found


# ---- every served dataset has one, and it does not drift ---------------------------------------------------------------------------------------------
def test_every_published_dataset_has_a_contract_and_every_contract_a_dataset():
    assert sorted(p.name.removesuffix(SUFFIX) for p in contract_paths()) == sorted(served())


@pytest.mark.parametrize("path", contract_paths(), ids=lambda p: p.name)
def test_a_contract_says_what_the_dbt_definition_says(path):
    dataset = served()[path.name.removesuffix(SUFFIX)]
    assert drift(load(path), dataset) == []


def test_drift_is_found_both_ways():
    dataset = served()["station_register"]
    good = load(CONTRACTS / "station_register.odcs.yaml")
    missing = copy.deepcopy(good)
    missing["schema"][0]["properties"].pop()
    assert drift(missing, dataset) == [
        "column 'primary_voltage_kv' is in the definition and missing from the contract"
    ]
    extra = copy.deepcopy(good)
    extra["schema"][0]["properties"].append(
        {
            "name": "voltage_class",
            "logicalType": "string",
            "physicalType": "text",
            "description": "x",
        }
    )
    assert drift(extra, dataset) == [
        "column 'voltage_class' is in the contract and not in the definition"
    ]
    retyped = copy.deepcopy(good)
    retyped["schema"][0]["properties"][5]["physicalType"] = "integer"
    assert drift(retyped, dataset) == [
        "column 'operating_capacity_mw': the type is not dbt's 'real'"
    ]
    changed = dataclasses.replace(
        dataset,
        columns=(
            dataset.columns[0],
            dataclasses.replace(dataset.columns[1], name="name"),
            *dataset.columns[2:],
        ),
    )
    assert "column 'name' is in the definition and missing from the contract" in drift(
        good, changed
    )  # a column renamed in dbt


# ---- each conforms to the official ODCS JSON Schema of its version ------------------------------------------------------------------------------------
# The vendored schema's version and hash are recorded in its README, not in its name (decision 0026)
VENDORED = STANDARD / "odcs-json-schema.json"


def recorded(field):
    found = re.search(rf"^{field}: (\S+)$", (STANDARD / "README.md").read_text(encoding="utf-8"), re.M)
    assert found, f"contracts/odcs/standard/README.md records no {field}"
    return found.group(1)


@pytest.mark.parametrize("path", contract_paths(), ids=lambda p: p.name)
def test_a_contract_conforms_to_the_official_odcs_schema_of_its_version(path):
    contract = load(path)
    assert contract["apiVersion"] == recorded("apiVersion"), "no vendored ODCS schema for this apiVersion"
    schema = json.loads(VENDORED.read_text(encoding="utf-8"))
    validator = jsonschema.validators.validator_for(schema)
    assert validator is jsonschema.Draft201909Validator
    validator.check_schema(schema)
    errors = [f"{e.json_path}: {e.message}" for e in validator(schema).iter_errors(contract)]
    assert errors == []


def test_the_vendored_schema_is_the_one_its_readme_records():
    # Git stores the file with LF endings; a Windows checkout may write CRLF, so the bytes are hashed with LF endings
    digest = hashlib.sha256(VENDORED.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert digest == recorded("sha256")


# ---- what a contract points at exists ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", contract_paths(), ids=lambda p: p.name)
def test_each_quality_rule_names_a_test_that_exists(path):
    for rule in load(path)["schema"][0]["quality"]:
        file, _, name = rule["implementation"].partition("::")
        assert rule["engine"] == "pytest" and re.search(
            rf"^def {re.escape(name)}\(", (REPO / file).read_text(encoding="utf-8"), re.M
        ), rule


@pytest.mark.parametrize("path", contract_paths(), ids=lambda p: p.name)
def test_the_owner_is_the_role_that_owns_the_api(path):
    roles = load(REPO / "governance" / "policies" / "roles.yaml")
    owners = [m["username"] for m in load(path)["team"] if m["role"] == "owner"]
    assert owners == [roles["paths"]["dt/api/"]["owner"]]


@pytest.mark.parametrize("path", contract_paths(), ids=lambda p: p.name)
def test_each_service_level_is_the_runbook_s(path):
    """No figure is typed: the availability target is objective 1 of RUNBOOK.md's Service levels, read from its row."""
    runbook = (REPO / "RUNBOOK.md").read_text(encoding="utf-8")
    row = re.search(r"^\| 1 \| \*\*Availability\.\*\*.*$", runbook, re.M)
    assert row, "RUNBOOK.md, Service levels, has no availability objective"
    sla = {s["property"]: s for s in load(path)["slaProperties"]}
    assert set(sla) == {"availability"}
    availability = sla["availability"]
    assert availability["unit"] == "percent"
    assert f"| {availability['value']}% of" in row.group(0)


def test_each_contract_version_is_announced_in_the_contract_changelog():
    """contracts/COMPATIBILITY.md: a contract version is announced in contracts/CHANGELOG.md; the ODCS contracts have their own headings there."""
    changelog = (REPO / "contracts" / "CHANGELOG.md").read_text(encoding="utf-8")
    for path in contract_paths():
        assert re.search(rf"^## ODCS {re.escape(load(path)['version'])} ", changelog, re.M), (
            path.name
        )
