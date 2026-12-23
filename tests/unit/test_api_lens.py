"""GET /v1/lens/{lens}, /geometry and /frame: the units with their coverage and the residual line, the boundaries, and the frame file read by range. The fake database answers
the statements the way the database would, including substring() of a bytea (one-based). The lens has no disclosure rule (the project lead, 2026-11-13): every unit is served hourly."""
import hashlib
import json
import pathlib
import sys

import numpy as np

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import lens_geometry  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

UNITS = [
    {"unit_index": 0, "unit_key": "Aken1", "name_ja": "n1", "parent": "01", "grain": "hourly", "coverage_demand": 1.0, "coverage_pv": 0.75, "centre_lon": 139.05, "centre_lat": 35.05, "has_polygon": True},
    {"unit_index": 1, "unit_key": "Bken1", "name_ja": "n2", "parent": "02", "grain": None, "coverage_demand": None, "coverage_pv": None, "centre_lon": None, "centre_lat": None, "has_polygon": False},
]
SQUARE = {"type": "Polygon", "coordinates": [[[139.0, 35.0], [139.1, 35.0], [139.1, 35.1], [139.0, 35.1], [139.0, 35.0]]]}
FRAMES = {v: (np.arange(HOURS * len(UNITS)) % (251 + i)).astype("<u2").tobytes() for i, v in enumerate(("net", "pv", "demand"))}
DEFS = {"lens_coverage_min_share": "0.5", "lens_residual_stations": "87", "lens_unserved_stations": "242", "lens_inputs_sha256": "cd" * 32}
DEFS |= {f"lens_residual_energy_mwh_{v}": x for v, x in (("net", "100.5"), ("pv", "10.0"), ("demand", "110.5"))}
DEFS |= {f"lens_unserved_weight_share_{v}": x for v, x in (("pv", "0.0155"), ("demand", "0.018"))}
DEFS |= {f"lens_municipality_{v}_sha256": hashlib.sha256(f).hexdigest() for v, f in FRAMES.items()}


class LensDB:
    def __init__(self, has_lens=True):
        self.has_lens, self.calls = has_lens, []

    def __call__(self, view, sql, params=()):
        self.calls.append((view, sql, params))
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": "r1"}]
        if sql == pubstore.KNOWN_RUN:
            return [{"run_id": params[0]}] if params[0] == "r1" else []
        if "FROM pub.lens_unit" in sql and "count(*)" in sql:
            return [{"n": len(UNITS) if self.has_lens and params[1] == "municipality" else 0}]
        if "FROM pub.lens_unit" in sql and "has_polygon" in sql:
            return [dict(u) for u in UNITS] if self.has_lens and params[1] == "municipality" else []
        if "FROM pub.lens_unit" in sql:
            return [{"unit_index": 0, "geometry": SQUARE}, {"unit_index": 1, "geometry": None}] if self.has_lens and params[1] == "municipality" else []
        if "length(frame) AS size" in sql:
            return [{"size": len(FRAMES[params[2]])}] if self.has_lens and params[1] == "municipality" else []
        if "substring(frame FROM %s FOR %s)" in sql:
            start, length, _, _, variable = params
            return [{"part": FRAMES[variable][start - 1:start - 1 + length]}]
        if "FROM metadata.build_definition" in sql:
            return [{"name": n, "value": v} for n, v in DEFS.items() if n in sql or n in params or any(isinstance(p, list) and n in p for p in params)]
        raise AssertionError(sql)


def make(**kwargs):
    db = LensDB(**kwargs)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


def get(app, path, audience="authenticated", headers=None, query=""):
    return call(app, path, audience=audience, headers=headers, query=query)


def test_the_units_body_names_every_unit_with_its_coverage_the_residual_line_and_that_a_value_is_an_allocation():
    _, app = make()
    got = get(app, "/v1/lens/municipality")
    assert got["status"] == 200
    body = json.loads(got["body"])
    assert body["kind"] == "allocation" and body["lens"] == "municipality" and body["hours"] == HOURS and body["coverageMinShare"] == 0.5
    assert body["residual"] == {"stations": 87, "energyMwh": {"net": 100.5, "pv": 10.0, "demand": 110.5}, "unservedStations": 242, "unservedWeightShare": {"pv": 0.0155, "demand": 0.018}}
    assert [u["key"] for u in body["units"]] == ["Aken1", "Bken1"] and [u["i"] for u in body["units"]] == [0, 1]
    assert body["units"][0] == {"i": 0, "key": "Aken1", "nameJa": "n1", "parent": "01", "grain": "hourly", "coverage": {"demand": 1.0, "pv": 0.75}, "centre": [139.05, 35.05], "hasPolygon": True}
    blank = body["units"][1]
    assert blank["grain"] is None and blank["coverage"] == {"demand": None, "pv": None} and blank["centre"] is None and blank["hasPolygon"] is False, "a blank unit is null, never zero"
    assert not any("daily" == u["grain"] for u in body["units"]), "the lens has no daily grain"


def test_a_member_gets_no_run_id_in_the_etag_and_an_internal_reader_does_and_a_matching_etag_is_304():
    _, app = make()
    member = get(app, "/v1/lens/municipality")["headers"][b"etag"].decode()
    internal = get(app, "/v1/lens/municipality", "internal")["headers"][b"etag"].decode()
    assert "r1" not in member and internal == f'"r1-{member.strip(chr(34))}"'
    assert get(app, "/v1/lens/municipality", headers={"if-none-match": member})["status"] == 304


def test_a_run_with_no_such_lens_and_an_unknown_lens_are_404():
    assert get(make(has_lens=False)[1], "/v1/lens/municipality")["status"] == 404
    _, app = make()
    for path in ("/v1/lens/prefecture", "/v1/lens/mesh", "/v1/lens/prefecture/geometry", "/v1/lens/prefecture/frame"):
        assert get(app, path)["status"] == 404, path


def test_the_geometry_is_a_feature_collection_without_the_unit_that_has_no_polygon_and_its_etag_is_its_content_hash():
    _, app = make()
    got = get(app, "/v1/lens/municipality/geometry")
    body = json.loads(got["body"])
    assert got["status"] == 200 and body["type"] == "FeatureCollection" and [f["properties"]["i"] for f in body["features"]] == [0]
    assert got["headers"][b"etag"].decode() == '"' + lens_geometry.content_hash(body) + '"'
    assert get(app, "/v1/lens/municipality/geometry", headers={"if-none-match": got["headers"][b"etag"].decode()})["status"] == 304


def test_the_frame_is_served_whole_or_by_range_for_each_variable_and_a_bad_variable_is_400():
    _, app = make()
    for variable, frame in FRAMES.items():
        got = get(app, "/v1/lens/municipality/frame", query=f"variable={variable}")
        assert got["status"] == 200 and got["body"] == frame and got["headers"][b"accept-ranges"] == b"bytes", variable
        assert get(app, "/v1/lens/municipality/frame", headers={"range": "bytes=4-9"}, query=f"variable={variable}")["body"] == frame[4:10]
    assert get(app, "/v1/lens/municipality/frame")["body"] == FRAMES["net"], "net is the default"
    hour = 77
    part = get(app, "/v1/lens/municipality/frame", headers={"range": f"bytes={hour * 4}-{hour * 4 + 3}"}, query="variable=pv")
    assert part["status"] == 206 and np.frombuffer(part["body"], dtype="<u2").tolist() == [(hour * 2 + i) % 252 for i in range(2)]
    size = len(FRAMES["net"])
    assert get(app, "/v1/lens/municipality/frame", headers={"range": f"bytes={size}-"})["status"] == 416
    for query in ("variable=gross", "variable=net&variable=pv"):
        assert get(app, "/v1/lens/municipality/frame", query=query)["status"] == 400, query


def test_every_statement_names_the_run_and_the_lens_and_reads_only_pub_tables():
    db, app = make()
    for path in ("/v1/lens/municipality", "/v1/lens/municipality/geometry", "/v1/lens/municipality/frame"):
        get(app, path, "internal")
    lens_sql = [c for c in db.calls if "lens_" in c[1]]
    assert lens_sql and all("run_id = %s" in c[1] and "lens = %s" in c[1] for c in lens_sql if "metadata.build_definition" not in c[1])
    assert not [c for c in db.calls if "validation" in c[1] or "pub_internal" in c[1]]
