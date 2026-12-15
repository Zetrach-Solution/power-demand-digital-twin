"""Every schema object of dt/api/openapi.yaml carries only JSON Schema and OpenAPI keywords, and every parameter only its fields (spec linting, #993).

An unquoted comma in an inline YAML mapping ends a `description` and turns the rest of the sentence into a stray key with no value; the published
spec and the generated web types then carry the truncated text. A key that is neither a keyword nor an `x-` extension is such a stray, or a typo.
"""
import pathlib

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
SPEC = yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8"))

# JSON Schema 2020-12 (core, applicator, unevaluated, validation, meta-data, format, content) and the OpenAPI 3.1 Schema Object's own fields.
SCHEMA_KEYWORDS = frozenset({
    "$schema", "$id", "$ref", "$anchor", "$dynamicRef", "$dynamicAnchor", "$vocabulary", "$comment", "$defs",
    "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "dependentSchemas", "prefixItems", "items", "contains",
    "properties", "patternProperties", "additionalProperties", "propertyNames", "unevaluatedItems", "unevaluatedProperties",
    "type", "enum", "const", "multipleOf", "maximum", "exclusiveMaximum", "minimum", "exclusiveMinimum", "maxLength", "minLength", "pattern",
    "maxItems", "minItems", "uniqueItems", "maxContains", "minContains", "maxProperties", "minProperties", "required", "dependentRequired",
    "title", "description", "default", "deprecated", "readOnly", "writeOnly", "examples",
    "format", "contentEncoding", "contentMediaType", "contentSchema",
    "discriminator", "xml", "externalDocs", "example",
})
_ONE = ("items", "additionalProperties", "not", "if", "then", "else", "contains", "propertyNames", "unevaluatedItems", "unevaluatedProperties",
        "contentSchema")
_MANY = ("allOf", "anyOf", "oneOf", "prefixItems")
_MAP = ("properties", "patternProperties", "$defs", "dependentSchemas")


def _schema_strays(schema, where):
    if not isinstance(schema, dict):
        return []
    out = [f"{where}: {key}" for key in schema if key not in SCHEMA_KEYWORDS and not str(key).startswith("x-")]
    for key in _ONE:
        out += _schema_strays(schema.get(key), f"{where}.{key}")
    for key in _MANY:
        for i, sub in enumerate(schema.get(key) or []):
            out += _schema_strays(sub, f"{where}.{key}[{i}]")
    for key in _MAP:
        for name, sub in (schema.get(key) or {}).items():
            out += _schema_strays(sub, f"{where}.{key}.{name}")
    return out


def _strays(node, where):
    """Every schema in the document: the component schemas, and each `schema` of a parameter, a header or a media type."""
    out = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "schema":
                out += _schema_strays(value, f"{where}.schema")
            elif where == "components" and key == "schemas":
                for name, sub in value.items():
                    out += _schema_strays(sub, f"components.schemas.{name}")
            else:
                out += _strays(value, f"{where}.{key}" if where else str(key))
    elif isinstance(node, list):
        for i, sub in enumerate(node):
            out += _strays(sub, f"{where}[{i}]")
    return out


def test_every_schema_object_carries_only_keywords():
    assert len(SPEC["components"]["schemas"]) >= 20
    found = _strays(SPEC, "")
    assert not found, f"{len(found)} stray keys (an unquoted comma in an inline description?):\n" + "\n".join(found)


# The OpenAPI 3.1 Parameter Object's fields (a Reference Object is `$ref` with an optional summary and description).
PARAMETER_FIELDS = frozenset({"name", "in", "description", "required", "deprecated", "allowEmptyValue", "style", "explode", "allowReserved",
                              "schema", "example", "examples", "content", "$ref", "summary"})


def _parameters():
    for path, item in SPEC["paths"].items():
        for i, p in enumerate(item.get("parameters") or []):
            yield f"{path}.parameters[{i}]", p
        for method, op in item.items():
            if isinstance(op, dict):
                for i, p in enumerate(op.get("parameters") or []):
                    yield f"{path}.{method}.parameters[{i}]", p
    for name, p in (SPEC.get("components", {}).get("parameters") or {}).items():
        yield f"components.parameters.{name}", p


def test_every_parameter_object_carries_only_its_fields():
    params = list(_parameters())
    assert len(params) >= 20
    found = [f"{where}: {key}" for where, p in params for key in p if key not in PARAMETER_FIELDS and not str(key).startswith("x-")]
    assert not found, f"{len(found)} stray keys (an unquoted comma in an inline description?):\n" + "\n".join(found)


def test_the_check_finds_a_stray_key():
    broken = yaml.safe_load("components: {schemas: {A: {type: object, properties: {b: {type: string, description: One, two.}}}}}")
    assert _strays(broken, "") == ["components.schemas.A.properties.b: two."]
    nested = {"paths": {"/x": {"get": {"parameters": [{"name": "q", "schema": {"type": "array", "items": {"type": "string", "typo": 1}}}]}}}}
    assert _strays(nested, "") == ["paths./x.get.parameters[0].schema.items: typo"]
