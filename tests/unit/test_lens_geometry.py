"""The boundaries of the lens units (dt/publish/lens_geometry.py) and the extractor's pure parts (dt/publish/lens_inputs.py). No database."""
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.publish import lens_geometry as lg  # noqa: E402
from dt.publish import lens_inputs as li  # noqa: E402


def square(x, y, size=0.1):
    return {"type": "Polygon", "coordinates": [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]}


GEO = {"A": square(139.0, 35.0), "B": square(139.1, 35.0), "C": square(139.2, 35.0)}


def test_a_unit_without_a_polygon_has_a_null_geometry_and_is_reported_not_skipped_quietly():
    out, report = lg.build(GEO, ["A", "B", "C", "D"])
    assert out["D"] == {"geometry": None, "centre": None} and report["without_polygon"] == ["D"] and report["with_polygon"] == 3 and report["units"] == 4
    assert out["A"]["geometry"]["type"] == "MultiPolygon" and 139.0 < out["A"]["centre"][0] < 139.1 and 35.0 < out["A"]["centre"][1] < 35.1


def test_a_polygon_that_belongs_to_no_unit_stops_and_a_geometry_that_is_not_a_polygon_stops():
    with pytest.raises(SystemExit, match="belong to no unit"):
        lg.build(GEO, ["A", "B"])
    with pytest.raises(SystemExit, match="no polygon geometry"):
        lg.build({"A": {"type": "Point", "coordinates": [139, 35]}}, ["A"])


def test_the_budget_stops_a_build_that_grows_and_the_report_counts_the_vertices(monkeypatch):
    _, report = lg.build(GEO, ["A", "B", "C"])
    assert report["vertices_total"] >= 15 and report["tolerance_m"] == lg.TOLERANCE_M
    monkeypatch.setattr(lg, "BUDGET_TOTAL", 5)
    with pytest.raises(SystemExit, match="over the budget"):
        lg.build(GEO, ["A", "B", "C"])


def test_the_collection_leaves_a_unit_with_no_polygon_out_and_the_hash_is_the_bodys():
    out, _ = lg.build(GEO, ["A", "B", "C", "D"])
    rows = [{"unit_index": i, "geometry": out[u]["geometry"]} for i, u in enumerate(["A", "B", "C", "D"])]
    body = lg.collection(rows, {"tolerance_m": "275"})
    assert [f["properties"]["i"] for f in body["features"]] == [0, 1, 2] and body["simplification"]["tolerance_m"] == 275.0
    assert lg.content_hash(body) == lg.content_hash(json.loads(json.dumps(body))) and len(lg.content_hash(body)) == 12
    assert lg.content_hash(body) != lg.content_hash(lg.collection(rows[:2], {}))


def test_the_extractor_finds_each_units_prefecture_by_the_longest_name_and_stops_on_a_key_that_starts_with_none():
    units = [{"key": "aabcity", "pref_code": "02"}, {"key": "aacity", "pref_code": "01"}]
    names, by_code = li.names(units, [["aa"], ["aab"]])
    assert names == {"aabcity": "city", "aacity": "city"} and by_code == {"02": "aab", "01": "aa"}, "the longer name wins where two match"
    with pytest.raises(SystemExit, match="starts with no prefecture name"):
        li.names([{"key": "zzz", "pref_code": "01"}], [["aaa"]])
    with pytest.raises(SystemExit, match="is named"):
        li.names([{"key": "aaa1", "pref_code": "01"}, {"key": "bbb1", "pref_code": "01"}], [["aaa"], ["bbb"]])


def test_the_extractor_keeps_only_polygons_of_units_and_stops_on_a_row_that_is_not_one():
    muni, pref = li.polygons([["m", "A", json.dumps(GEO["A"])], ["m", "ZZ", json.dumps(GEO["B"])]], [["P", json.dumps(GEO["C"])]], {"A"})
    assert list(muni) == ["A"] and list(pref) == ["P"]
    with pytest.raises(SystemExit, match="is not"):
        li.polygons([["x", "A", "{}"]], [], {"A"})


def test_the_extractor_parse_stops_on_a_double_counted_mesh_a_lost_mesh_and_a_bad_weight():
    units = [["u", "01", "1", "2"]]
    good = li.parse([["s", "u", "2", "1.0", "2.0"]], units, ["2", "2", "2", "2"])
    assert good["meshes"] == 2 and good["pairs"] == [["s", "u", 2, 1.0, 2.0]]
    with pytest.raises(SystemExit, match="appears twice in the allocation"):
        li.parse([["s", "u", "2", "1", "1"]], units, ["3", "2", "2", "2"])
    with pytest.raises(SystemExit, match="no municipality or was counted twice"):
        li.parse([["s", "u", "1", "1", "1"]], units, ["2", "2", "2", "2"])
    with pytest.raises(SystemExit, match="negative weight"):
        li.parse([["s", "u", "2", "-1", "1"]], units, ["2", "2", "2", "2"])
    with pytest.raises(SystemExit, match="not in the unit list"):
        li.parse([["s", "v", "2", "1", "1"]], units, ["2", "2", "2", "2"])


def test_the_documented_command_runs_from_the_repository_root_without_pythonpath_and_help_has_no_side_effect():
    """`python dt/publish/lens_inputs.py ...` as its docstring gives it: --help must work with the repository root as the working directory and no
    PYTHONPATH. Running a script to print its help is only safe if argparse exits before anything else happens (gen_key_numbers.py once ran its body on --help), so this also asserts it:
    the container is one that does not exist and no DSN is set, so a database call would fail the run; nothing but the usage text is printed; and no file appears in the repository root."""
    import os
    import pathlib
    import subprocess
    import sys
    root = pathlib.Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "DT_DSN", "DT_DB_ROLE", "DT_DB_SUPERUSER", "ALLOW_DB_WRITE")}
    env["DT_DB_CONTAINER"] = env["DT_PUB_CONTAINER"] = "pgdt_pub_no_such_container_for_the_help_test"
    before = sorted(p.name for p in root.iterdir())
    for script, flag in (("dt/publish/lens_inputs.py", "--geometry-out"),):
        out = subprocess.run([sys.executable, script, "--help"], cwd=root, env=env, capture_output=True, text=True, timeout=120)
        assert out.returncode == 0 and flag in out.stdout, (script, out.stderr[-400:])
        assert out.stdout.lstrip().startswith("usage:") and "wrote" not in out.stdout and not out.stderr.strip(), (script, out.stdout[:200], out.stderr[-200:])
    assert sorted(p.name for p in root.iterdir()) == before, "a --help run left a file in the repository root"
