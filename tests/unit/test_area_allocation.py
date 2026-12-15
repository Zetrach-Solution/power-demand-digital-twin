"""dt/foundation/area_allocation.py: a mesh goes only to a station of its own utility area connected to it through the land grid (Zetrach-Solution/power-grid-dt-history#1240)."""
import pathlib
import shutil

import pandas as pd
import pytest

from dt.foundation import area_allocation as aa
from dt.foundation import build_mesh_allocation_v2 as bm

REPO = pathlib.Path(__file__).resolve().parents[2]


def grid(rows, cols, r0=0, c0=0):
    base_r, base_c = (int(v[0]) for v in aa.mesh_rowcol(["53394600"]))
    return [aa.mesh_from_rowcol(base_r + r0 + r, base_c + c0 + c) for r in range(rows) for c in range(cols)]


def station(utility, sid, code):
    lat, lon = aa.mesh_center([code])
    return {"utility": utility, "station_id": sid, "lat": float(lat[0]), "lon": float(lon[0])}


def test_the_self_test_bites_on_every_planted_fault():
    ok, lines = aa.self_test()
    assert ok, lines
    assert sum("bites" in line for line in lines) == 9                  # six in the tables, three in the PENDING state


def test_pending_ends_by_a_machine_check():
    assert aa.pending_problems(False, False, []) == []                          # before the rebuild: honest PENDING
    assert aa.pending_problems(True, True, ["estimate-0.7.0"]) == []            # after it: final, a tag is fine
    assert any("correction_log" in p for p in aa.pending_problems(False, True, []))
    assert any("estimate-0.7.0" in p for p in aa.pending_problems(False, False, ["estimate-0.7.0"]))
    assert any("could not be read" in p for p in aa.pending_problems(True, True, [], residual_readable=False))
    assert aa.RELEASE_FAMILIES == {"estimate-*": "fail", "grid-*": "name", "data-platform-*": "name"}
    assert "grid-0.9.0" in aa.pending_named(["grid-0.9.0"]) and "no release" in aa.pending_named([])


def test_c42_states_how_pending_ends_and_reads_release_tags():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    c42 = src[src.index("# C42 "):src.index("# end of contracts")]
    assert "pending_problems" in c42 and "PENDING_ENDS" in c42 and "estimate-*" in c42 and "correction_log" in c42


def test_the_label_is_the_pinned_file_with_its_status_counts():
    served, status = aa.served_label()
    assert status == {"sourced": 18, "exempt": 15, "inferred": 22}
    assert sorted(p for p, u in served.items() if len(u) > 1) == ["18", "21", "22", "24", "28", "37", "38"]
    assert served["15"] == {"TOHOKU"} and served["20"] == {"CHUBU"}          # Niigata and Nagano are whole (Addendum 6, item 5)
    assert served["37"] == {"CHUGOKU", "SHIKOKU"} and served["47"] == {"OKINAWA"}


def test_the_pin_reads_the_same_on_lf_and_crlf(tmp_path):
    raw = aa.SERVED_FILE.read_bytes().replace(b"\r\n", b"\n")
    lf, crlf = tmp_path / "lf.csv", tmp_path / "crlf.csv"
    lf.write_bytes(raw)
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert aa.served_label(lf) == aa.served_label(crlf)


def test_a_changed_row_is_refused(tmp_path):
    f = tmp_path / "served.csv"
    shutil.copy(aa.SERVED_FILE, f)
    f.write_bytes(f.read_bytes().replace(b"TOHOKU,15,Niigata", b"HOKURIKU,15,Niigata", 1))
    with pytest.raises(ValueError, match="sha256"):
        aa.served_label(f)


def test_mesh_codes_and_points_round_trip():
    for code in ["53394600", "38315177", "68415118", "36225726"]:
        lat, lon = aa.mesh_center([code])
        assert aa.mesh_of_point(float(lat[0]), float(lon[0])) == code
    assert aa.mesh_of_point(28.3155, 129.9420)[:4] == "4229"      # Kikai's register point


def test_a_corner_joins_under_eight_neighbours_and_not_under_four():
    a, b = grid(1, 1)[0], grid(1, 1, r0=1, c0=1)[0]
    assert aa.components([a, b])[a] == aa.components([a, b])[b]
    four = aa.components([a, b], neighbours=4)
    assert four[a] != four[b]


def test_a_sea_mesh_separates_islands_and_the_far_one_is_unallocated():
    west, east = grid(2, 2), grid(2, 2, c0=3)
    meshes = pd.DataFrame({"mesh_code": west + east, "pref": "47"})
    stations = pd.DataFrame([station("OKINAWA", "w", west[0])])
    alloc, un = aa.allocate(meshes, stations, {"47": frozenset({"OKINAWA"})})
    assert set(alloc.mesh_code) == set(west)
    assert set(un.mesh_code) == set(east) and set(un.reason) == {aa.REASON_NOT_CONNECTED}
    assert set(un.nearest_station) == {"w"}                        # recorded for the reader, never used to allocate


def test_a_nearer_station_of_another_area_never_wins():
    """Daito's shape: the only nearby station belongs to another utility, so the mesh goes to its own area's station, however far."""
    land = grid(1, 6)
    meshes = pd.DataFrame({"mesh_code": land, "pref": ["47"] * 5 + ["46"]})
    stations = pd.DataFrame([station("KYUSHU", "k", land[5]), station("OKINAWA", "o", land[0])])
    served = {"46": frozenset({"KYUSHU"}), "47": frozenset({"OKINAWA"})}
    alloc, un = aa.allocate(meshes, stations, served)
    got = dict(zip(alloc.mesh_code, alloc.station_id, strict=True))
    assert [got[c] for c in land] == ["o", "o", "o", "o", "o", "k"]
    assert aa.check(alloc, un, meshes, stations, served) == []


def test_inside_a_set_the_nearest_wins_and_ties_go_to_the_first_in_order():
    land = grid(1, 3)
    meshes = pd.DataFrame({"mesh_code": land, "pref": "22"})
    stations = pd.DataFrame([station("TEPCO", "t", land[0]), station("CHUBU", "c", land[2])])
    alloc, _ = aa.allocate(meshes, stations, {"22": frozenset({"CHUBU", "TEPCO"})})
    got = dict(zip(alloc.mesh_code, alloc.station_id, strict=True))
    assert got[land[0]] == "t" and got[land[2]] == "c"
    assert got[land[1]] == "c"                                       # equidistant: (CHUBU, c) sorts before (TEPCO, t)


def test_twin_points_go_to_the_first_station_and_two_runs_agree_whatever_the_row_order():
    """Morishita and Gunma keep exact twin points (Validator, Addendum 3): the tie must not follow row order."""
    land = grid(3, 3)
    meshes = pd.DataFrame({"mesh_code": land, "pref": "13"})
    twins = [station("TEPCO", "\u7fa4\u99ac", land[4]), station("TEPCO", "\u68ee\u4e0b", land[4]), station("TEPCO", "z", land[0])]
    served = {"13": frozenset({"TEPCO"})}
    runs = []
    for order in ([0, 1, 2], [2, 1, 0], [1, 2, 0]):
        a, _ = aa.allocate(meshes.sample(frac=1, random_state=len(runs)), pd.DataFrame([twins[i] for i in order]), served)
        runs.append(a.sort_values("mesh_code").reset_index(drop=True))
    assert all(r.equals(runs[0]) for r in runs[1:])
    assert "\u68ee\u4e0b" < "\u7fa4\u99ac"                                              # codepoint order: the twin that sorts first takes every tie
    assert set(runs[0].station_id) == {"\u68ee\u4e0b", "z"}


def test_a_mesh_without_a_municipality_is_unallocated_with_its_reason():
    land = grid(1, 2)
    meshes = pd.DataFrame({"mesh_code": land, "pref": ["13", None]})
    stations = pd.DataFrame([station("TEPCO", "t", land[0])])
    served = {"13": frozenset({"TEPCO"})}
    alloc, un = aa.allocate(meshes, stations, served)
    assert list(alloc.mesh_code) == [land[0]]
    assert list(un.reason) == [aa.REASON_NO_PREFECTURE]


def test_the_identities_use_the_census_not_the_allocation():
    land = grid(1, 3, c0=0) + grid(1, 1, c0=5)
    meshes = pd.DataFrame({"mesh_code": land, "pref": "13"})
    stations = pd.DataFrame([station("TEPCO", "t", land[0])])
    served = {"13": frozenset({"TEPCO"})}
    census = pd.DataFrame({"mesh_code": land, "households": [5, 7, 11, 13], "employees": [1, 2, 3, 4]})
    alloc, un = aa.allocate(meshes, stations, served)
    un = un.merge(census, on="mesh_code")
    assert aa.check(alloc, un, meshes, stations, served, census=census) == []
    short = census.assign(households=census.households + [0, 0, 0, 1])     # the census moves under a stale residual
    assert any("differ from the census" in p for p in aa.check(alloc, un, meshes, stations, served, census=short))


def test_c42_is_a_section_of_the_runner_and_has_a_pending_path():
    src = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert src.index("# C42 ") < src.index("# end of contracts")
    assert "PENDING" in src[src.index("# C42 "):src.index("# end of contracts")]


# build_mesh_allocation_v2.py: HOKURIKU's repair step is carried into the builder and bound to the reach rule.
def hgrid(rows, cols, c0=0):
    base_r, base_c = (int(v[0]) for v in aa.mesh_rowcol(["55365700"]))
    return [aa.mesh_from_rowcol(base_r + r, base_c + c0 + c) for r in range(rows) for c in range(cols)]


def at(code):
    lat, lon = aa.mesh_center([code])
    return float(lat[0]), float(lon[0])


def test_same_name_duplicates_are_dropped_and_the_first_id_is_kept():
    land = hgrid(1, 4)
    comp = aa.components(land)
    stations = pd.DataFrame([
        {"utility": "HOKURIKU", "station_id": "B2", "station_name": "\u6771\u91d1\u6ca2\u5909\u96fb\u6240", "lat": at(land[0])[0], "lon": at(land[0])[1]},
        {"utility": "HOKURIKU", "station_id": "A1", "station_name": "\u6771\u91d1\u6ca2", "lat": at(land[3])[0], "lon": at(land[3])[1]},
    ])
    alloc = pd.DataFrame({"mesh_code": land, "utility": "HOKURIKU", "station_id": ["B2", "B2", "A1", "A1"]})
    out = bm.hokuriku_repair(alloc, stations, comp)
    assert set(out.station_id) == {"A1"}                       # norm2 makes the two names one key; A1 sorts first
    assert set(out.method) == {bm.METHOD_HOKURIKU}


def test_the_repair_never_reaches_across_the_sea():
    west, east = hgrid(1, 2), hgrid(1, 2, c0=3)
    comp = aa.components(west + east)
    stations = pd.DataFrame([
        {"utility": "HOKURIKU", "station_id": "W", "station_name": "\u897f", "lat": at(west[0])[0], "lon": at(west[0])[1]},
        {"utility": "HOKURIKU", "station_id": "E", "station_name": "\u6771", "lat": at(east[1])[0], "lon": at(east[1])[1]},
    ])
    alloc = pd.DataFrame({"mesh_code": west + east, "utility": "HOKURIKU", "station_id": ["W", "W", "E", "E"]})
    out = bm.hokuriku_repair(alloc, stations, comp)
    assert dict(zip(out.mesh_code, out.station_id, strict=True)) == {west[0]: "W", west[1]: "W", east[0]: "E", east[1]: "E"}


def test_other_areas_are_left_as_the_rule_gave_them():
    land = hgrid(1, 2)
    comp = aa.components(land)
    stations = pd.DataFrame([{"utility": "KANSAI", "station_id": "K", "station_name": "K", "lat": at(land[0])[0], "lon": at(land[0])[1]}])
    alloc = pd.DataFrame({"mesh_code": land, "utility": "KANSAI", "station_id": "K"})
    out = bm.hokuriku_repair(alloc, stations, comp)
    assert list(out.station_id) == ["K", "K"] and set(out.method) == {bm.METHOD}


def test_write_sql_has_one_newline_style_whatever_the_host():
    """COPY ... FORMAT csv fails on mixed line endings. pandas' default is os.linesep (\r\n on Windows); a scratch build failed on it (2026-11-10)."""
    land = grid(1, 2)
    alloc = pd.DataFrame({"mesh_code": [land[0]], "utility": ["TEPCO"], "station_id": ["t"], "method": [bm.METHOD]})
    un = pd.DataFrame({"mesh_code": [land[1]], "pref": ["13"], "utilities": ["TEPCO"], "households": [3.0], "employees": [1.0],
                       "nearest_utility": ["TEPCO"], "nearest_station": ["t"], "reason": [aa.REASON_NOT_CONNECTED]})
    for schema, prefix in (("canonical", ""), ("exp_estimation", "h1240_b_")):
        assert chr(13) not in bm.write_sql(schema, alloc, un, prefix=prefix)


def test_every_frame_written_for_copy_names_its_line_terminator():
    import re
    for rel in ("dt/foundation/build_mesh_allocation_v2.py", "dt/foundation/build_substation_voronoi.py"):
        src = (REPO / rel).read_text(encoding="utf-8")
        calls = re.findall(r"\.to_csv\([^)]*\)", src)
        assert calls and all('lineterminator="\\n"' in c for c in calls), (rel, calls)


def _frames():
    land = grid(1, 3)
    alloc = pd.DataFrame({"mesh_code": [land[0]], "utility": ["TEPCO"], "station_id": ["t"], "method": [bm.METHOD]})
    # The shape of the 424 rows that stopped the h1240 scratch build (2026-11-10): no municipality, so no prefecture and no utilities.
    un = pd.DataFrame({"mesh_code": [land[1], land[2]], "pref": ["13", None], "utilities": ["TEPCO", None], "households": [3.0, 0.0],
                       "employees": [1.0, 0.0], "nearest_utility": ["TEPCO", None], "nearest_station": ["t", None],
                       "reason": [aa.REASON_NOT_CONNECTED, aa.REASON_NO_PREFECTURE]})
    return alloc, un


def test_a_mesh_without_a_municipality_fits_the_residual_table():
    alloc, un = _frames()
    sql = bm.write_sql("canonical", alloc, un)
    assert bm.copy_problems(sql) == []
    assert "utilities text NOT NULL" not in sql and "utilities text," in sql
    assert 'COMMENT ON COLUMN "canonical"."mesh_allocation_unallocated".utilities' in sql  # the table an identifier (psycopg.sql), #345


def test_the_copy_check_reads_the_ddl_and_bites():
    alloc, un = _frames()
    sql = bm.write_sql("exp_estimation", alloc, un, prefix="h1240_b_")
    planted = {
        "a null in a NOT NULL column": sql.replace("utilities text,", "utilities text NOT NULL,"),
        "a duplicate key": sql.replace(alloc.mesh_code[0] + ",TEPCO,t,", alloc.mesh_code[0] + ",TEPCO,t," + bm.METHOD + "\n" + alloc.mesh_code[0] + ",TEPCO,t,", 1),
        "a short row": sql.replace(alloc.mesh_code[0] + ",TEPCO,t,", alloc.mesh_code[0] + ",TEPCO,", 1),
        "a carriage return": sql.replace("BEGIN;\n", "BEGIN;" + chr(13) + "\n", 1),
    }
    for name, bad in planted.items():
        assert bad != sql, name
        assert bm.copy_problems(bad), name
    with pytest.raises(SystemExit, match="NOT NULL"):
        bm.write_sql("exp_estimation", alloc.assign(station_id=[None]), un, prefix="h1240_b_")
