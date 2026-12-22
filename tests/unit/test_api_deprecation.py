"""Versioned deprecation of the API's `capacity` and `capacitySource` (#1452): expand and contract on a served surface.

The conformed names `operatingCapacityMw` and `operatingCapacitySource` are served beside the old ones with the same values; the contract marks the old
ones `deprecated: true` with their Sunset date; and a 200 whose schema still carries a deprecated property has the Deprecation (RFC 9745) and Sunset
(RFC 8594) headers, set once in the middleware, on the bundle and headroom routes and on no other.
"""

import datetime
import email.utils
import json
import pathlib
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402
from test_api_store import make_store  # noqa: E402

from dt.api import app as api  # noqa: E402

SPEC = yaml.safe_load((REPO / "dt" / "api" / "openapi.yaml").read_text(encoding="utf-8"))
PAIRS = (("operatingCapacityMw", "capacity"), ("operatingCapacitySource", "capacitySource"))
SUNSET = datetime.datetime(2026, 12, 29, tzinfo=datetime.UTC)


def get(path, audience="partner", query=""):
    _, store = make_store()
    reply = call(api.create_app(store, resolve=resolve), path, audience=audience, query=query)
    return reply


def test_the_contract_carries_both_pairs_and_marks_only_the_old_names_deprecated_with_the_sunset_date():
    schemas = SPEC["components"]["schemas"]
    for name in ("Unit", "Headroom"):
        props = schemas[name]["properties"]
        for new, old in PAIRS:
            assert props[new]["type"] == props[old]["type"] and "deprecated" not in props[new], (name, new)
            assert props[old]["deprecated"] is True and props[old]["description"] == f"Deprecated: use {new}. Removed after {SUNSET.date().isoformat()}.", (name, old)
        assert "operatingCapacityMw" in schemas[name]["required"]
    assert {"operatingCapacityMw", "operatingCapacitySource"} <= set(schemas["Headroom"]["required"])
    deprecated = sorted(f"{s}.{p}" for s, body in schemas.items() for p, v in (body.get("properties") or {}).items() if isinstance(v, dict) and v.get("deprecated"))
    assert deprecated == ["Headroom.capacity", "Headroom.capacitySource", "Unit.capacity", "Unit.capacitySource"]


def test_the_routes_whose_schema_carries_a_deprecated_property_are_the_bundle_and_the_headroom_record():
    assert api.deprecated_paths(SPEC) == {"/v1/bundle", "/v1/stations/{key}/headroom"}
    assert api.contract_deprecated_paths() == api.deprecated_paths(SPEC)
    for path in api.deprecated_paths(SPEC):
        headers = SPEC["paths"][path]["get"]["responses"]["200"]["headers"]
        assert set(headers) == {"Deprecation", "Sunset"}
    gone = json.loads(json.dumps(SPEC))
    for name in ("Unit", "Headroom"):
        for _, old in PAIRS:
            gone["components"]["schemas"][name]["properties"][old].pop("deprecated")
    assert api.deprecated_paths(gone) == frozenset()                                      # the headers leave with the last deprecated property


def test_the_headers_are_an_rfc_9745_date_and_an_rfc_8594_http_date_the_sunset_a_week_after_the_deprecation():
    assert api.DEPRECATION[0] == b"deprecation" and api.SUNSET[0] == b"sunset"
    deprecated_at = datetime.datetime.fromtimestamp(int(api.DEPRECATION[1].decode().removeprefix("@")), tz=datetime.UTC)
    sunset = email.utils.parsedate_to_datetime(api.SUNSET[1].decode())
    assert sunset == SUNSET and sunset - deprecated_at == datetime.timedelta(days=7)


def test_the_bundle_serves_the_new_and_old_fields_equal_with_both_headers():
    for audience in ("partner", "internal"):
        reply = get("/v1/bundle", audience)
        assert reply["status"] == 200
        assert reply["headers"][b"deprecation"] == api.DEPRECATION[1] and reply["headers"][b"sunset"] == api.SUNSET[1]
        units = json.loads(reply["body"])["units"]
        assert units and any(u["operatingCapacityMw"] is not None for u in units)
        for u in units:
            for new, old in PAIRS:
                assert u[new] == u[old], (u["key"], new)


def test_the_headroom_record_serves_the_new_and_old_fields_equal_with_both_headers():
    for kind in ("reverse", "load"):
        reply = get("/v1/stations/A/1/headroom", query=f"kind={kind}")
        assert reply["status"] == 200, kind
        assert reply["headers"][b"deprecation"] == api.DEPRECATION[1] and reply["headers"][b"sunset"] == api.SUNSET[1]
        record = json.loads(reply["body"])
        assert record["operatingCapacityMw"] == record["capacity"] == 40.0 and record["operatingCapacitySource"] == record["capacitySource"] == "opcap_mva"


def test_a_route_without_a_deprecated_property_and_a_refusal_carry_neither_header():
    for path, query, status in (("/v1/headroom/map", "kind=reverse", 200), ("/v1/stations/A/9/headroom", "kind=reverse", 404),
                                ("/v1/stations/A/1/headroom", "kind=sideways", 404)):
        reply = get(path, query=query)
        assert reply["status"] == status and b"deprecation" not in reply["headers"] and b"sunset" not in reply["headers"], path
