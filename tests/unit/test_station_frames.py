"""The member frame file (dt/publish/station_frames.py) and its loader (db/pub/load_frames.py), against the five checks of the Validator's note
(PGDT_state/validator/frames_member_rule_2026-10-22.md, section 5). The SQL is run on a real Postgres by PGDT_state/platform/frames_rehearse.py; here the database is a recorder."""
import hashlib
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import load_frames as loader  # noqa: E402
from test_station_series import FILES, MANIFEST, NOTES, export  # noqa: E402,F401  (the fake export fixture)

from dt.db import bind  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import service_areas  # noqa: E402
from dt.publish import station_frames as sf  # noqa: E402
from dt.publish import station_series as ss  # noqa: E402

HOURS = he.HOURS
RNG = np.random.default_rng(11)


def run_of(values):
    return np.asarray(values, dtype="<f2").tobytes()


A, B, C, D, E = (run_of(RNG.uniform(-40, 40, HOURS)) for _ in range(5))
KEYS = ["U/1", "U/2", "U/3", "U/4", "U/5", "U/6", "U/7"]
NET = {"U/1": A, "U/2": B, "U/3": C, "U/4": D, "U/5": E, "U/6": A}               # U/7 has no series
POLY = {"U/1": True, "U/2": True, "U/3": True, "U/4": True, "U/5": False, "U/6": True, "U/7": True}      # U/5: no geometry at all (a JSON null); U/7 has no series


N_KEYS = len(KEYS)


def column(frame, c, n=N_KEYS):
    return np.frombuffer(frame, dtype="<f2").reshape(HOURS, n)[:, c]


@pytest.fixture(scope="module")
def built():
    return sf.build(KEYS, NET, POLY)


def test_a_unit_with_a_series_and_a_geometry_equals_its_stored_net_series_byte_for_byte_whatever_its_size(built):
    frame, stats, _ = built
    for c, run in ((0, A), (1, B), (2, C), (3, D), (5, A)):          # every unit that has a series and a geometry, large or small, with a filed capacity or without one
        assert column(frame, c).tobytes() == run


def test_a_unit_with_no_series_or_no_geometry_is_nan_at_every_hour(built):
    frame, stats, _ = built
    for c in (4, 6):                                                 # no geometry, no series
        assert column(frame, c).tobytes() == NAN_COLUMN
    assert stats == {"hourly": 5, "blank": 2}


NAN_COLUMN = np.full(HOURS, np.nan, dtype="<f2").tobytes()


def test_nan_is_the_float16_pattern_7e00():
    assert NAN_COLUMN[:2] == bytes([0x00, 0x7E])


def test_the_file_is_hours_times_units_times_two_bytes_and_hour_h_column_c_sits_at_h_n_plus_c_times_two(built):
    frame, _, _ = built
    n = len(KEYS)
    assert len(frame) == HOURS * n * 2
    for h, c in ((0, 0), (8759, 1), (4321, 0), (100, 5)):
        want = np.frombuffer(A, dtype="<f2")[h] if c == 0 else (np.frombuffer(B, dtype="<f2")[h] if c == 1 else None)
        if want is not None:
            assert frame[(h * n + c) * 2:(h * n + c) * 2 + 2] == want.tobytes()


def test_the_counts_are_recorded_as_definitions_with_the_files_hash_and_no_floor_or_grain_is_recorded(built):
    frame, _, defs = built
    assert defs["frames_hourly_units"] == ("5", "units") and defs["frames_blank_units"] == ("2", "units")
    assert not [n for n in defs if "floor" in n or "grain" in n or "daily" in n]
    assert defs["frames_sha256"] == (hashlib.sha256(frame).hexdigest(), "sha256") and defs["frames_bytes"] == (str(len(frame)), "bytes")
    assert defs["frames_units"] == ("7", "units") and set(defs) == set(sf.DEFINITION_NAMES)


def test_an_empty_or_repeating_unit_list_stops():
    with pytest.raises(SystemExit):
        sf.build([], {}, {})
    with pytest.raises(SystemExit):
        sf.build(["U/1", "U/1"], NET, POLY)


# ---- the loader ---------------------------------------------------------------------------------------------------------------------------------
KEY5 = ["KANSAI/k1", "KANSAI/k2", "KANSAI/k3", "TEPCO/t1", "TEPCO/t2"]


class Db:
    def __init__(self, units=None, roster=None, series=None, loaded_ok=True, md5_of=None, other_frames=0, net_sha=None):
        self.md5_of = md5_of or {}
        self.other_frames, self.net_sha = other_frames, net_sha
        self.units = units if units is not None else [(k, i, "MultiPolygon") for i, k in enumerate(KEY5)]
        self.roster = list(KEY5) if roster is None else list(roster)
        self.series = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] if series is None else list(series)
        self.scripts, self.loaded_ok = [], loaded_ok

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            return "loaded\t" + str(self.n_bytes) + "\t" + str(len(self.units)) + "\n" if self.loaded_ok else "nothing\n"
        if "FROM metadata.build_info" in sql:
            return "1\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "\n".join(self.roster) + "\n"
        if "frame_col" in sql and "FROM pub.service_area" in sql:
            return "\n".join(f"{k}\t{c}\t{t}" for k, c, t in self.units) + "\n"
        if "variable <> 'net'" in sql:
            return f"{self.other_frames}\n"
        if "name = 'frames_sha256'" in sql:
            return f"{self.net_sha}\n"
        if "FROM pub.station_series" in sql:
            col = sql.split("md5(")[1].split(")")[0]
            by_key = {r["key"]: r for r in ss.plan(NOTES, MANIFEST, lambda p: FILES[p])}
            return "".join(f"{k}\t{self.md5_of.get(k, hashlib.md5(by_key[k][col]).hexdigest())}\n" for k in self.series)
        if "length(frame)" in sql:
            return f"{self.n_bytes}\n"
        raise AssertionError(sql)

    n_bytes = HOURS * len(KEY5) * 2


@pytest.fixture
def ready(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service_areas, "register_count", lambda: 5)
    return export


def test_the_dry_run_builds_the_frame_rehearses_it_and_rolls_back(ready, monkeypatch, capsys):
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(ready) == 0
    (script,) = db.scripts
    assert script.rstrip().endswith("ROLLBACK;") and "md5(p.frame)" in script and "p.column_order = i.column_order" in script and "COPY fr_in" in script
    out = capsys.readouterr().out
    assert "5 columns x 8,760 hours = 87,600 bytes" in out and "3 hourly units, 2 blank (NaN) units" in out and "dry run" in out


def test_the_apply_commits_and_reads_the_stored_length_back(ready, monkeypatch, capsys):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(ready + ["--apply"]) == 0
    assert [s.rstrip().endswith(x) for s, x in zip(db.scripts, ("ROLLBACK;", "COMMIT;"), strict=False)] == [True, True]
    assert "committed the net frame (87600 bytes)" in capsys.readouterr().out
    monkeypatch.setattr(apply_pub, "psql", Db(loaded_ok=False))
    with pytest.raises(SystemExit, match="did not report the frame"):
        loader.main(ready + ["--apply"])


def test_the_frame_goes_in_as_hex_in_one_copy_row_with_the_column_order_as_a_quoted_array(ready):
    keys = ["A/1", "B/\u4e00\"q\\x,{y}"]
    text = loader.array_literal(keys)
    assert text == '{"A/1","B/\u4e00' + chr(92) + '"q' + chr(92) * 2 + 'x,{y}"}'
    frame = bytes(range(8))
    script = loader.script("r1", frame, ["A/1", "B/2", "C/3", "D/4"], {"frames_units": ("4", "units")}, commit=False)
    row = script.split("FROM STDIN;\n")[1].split("\n\\.")[0]
    assert row.split("\t")[0] == chr(92) * 2 + "x0001020304050607" and row.split("\t")[1] == '{"A/1","B/2","C/3","D/4"}'


@pytest.mark.parametrize("kwargs, message", [({"roster": KEY5[:3]}, "load the roster first"), ({"series": ["TEPCO/t1"]}, "load the series first"),
                                             ({"units": [(k, i + 1, "MultiPolygon") for i, k in enumerate(KEY5)]}, "load the service areas first"),
                                             ({"units": [(k, i, "MultiPolygon") for i, k in enumerate(KEY5[:4])]}, "load the service areas first")])
def test_a_different_roster_series_or_unit_order_stops_before_any_write(ready, monkeypatch, kwargs, message):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(ready + ["--apply"])
    assert not db.scripts


def test_a_point_unit_follows_the_polygon_rule_and_only_a_json_null_geometry_is_nan(ready, monkeypatch, capsys):
    units = [(k, i, "Point" if k == "TEPCO/t1" else ("" if k == "KANSAI/k1" else "MultiPolygon")) for i, k in enumerate(KEY5)]       # k1 is a JSON null, t1 a Point
    db = Db(units=units)
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(ready) == 0
    out = capsys.readouterr().out
    assert "2 hourly units, 3 blank (NaN) units" in out and len(db.scripts) == 1       # t1 (a Point) is hourly like a polygon and so is t2; k1 (null) is blank, and so are k2 and k3 (no series)


def test_guards_and_the_rollback(ready, tmp_path, monkeypatch):
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    with pytest.raises(SystemExit, match="sha256 differs"):
        loader.main(ready[:4] + ["--tier-notes", str(other)])
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(ready + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(ready + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --"):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + ready[2:])
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert "DELETE FROM pub.frames WHERE run_id = 'r1' AND variable = 'net'" in script and ",frames_hourly_units," in script and ",frames_sha256}" in script and "capacity_floor_mw" not in script and script.rstrip().endswith("COMMIT;")


def test_a_stored_series_that_differs_from_the_exports_stops_before_any_write(ready, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(md5_of={"TEPCO/t1": "0" * 32})
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="different net series than this export for 1 stations, first 'TEPCO/t1'"):
        loader.main(ready + ["--apply"])
    assert not db.scripts


def test_the_check_inside_the_database_is_given_the_md5_and_length_of_the_frame_that_is_sent_and_the_order_it_is_sent_in():
    frame, order = bytes(range(40)), ["A/1", "B/2", "C/3", "D/4", "E/5"]
    script = loader.script("r1", frame, order, {"frames_units": ("4", "units")}, commit=True)
    sent = script.split("COPY fr_in (frame, column_order) FROM STDIN;\n")[1].split("\n")[0].split("\t")
    assert bytes.fromhex(sent[0][3:]) == frame and sent[1] == loader.roster_loader.copy_field(loader.array_literal(order))
    assert f"'{hashlib.md5(frame).hexdigest()}'" in script and f"IS DISTINCT FROM {len(frame)}" in script
    other = loader.script("r1", frame[:-1] + b"x", order, {"frames_units": ("4", "units")}, commit=True)
    assert hashlib.md5(frame).hexdigest() not in other


# ---- one frame per variable (migrate_pub_008) --------------------------------------------------------------------------------------------------

def net_sha_of_the_export():
    by_key = {r["key"]: r for r in ss.plan(NOTES, MANIFEST, lambda p: FILES[p])}
    placed = {k: True for k in KEY5}
    frame, _, defs = sf.build(KEY5, {k: r["net"] for k, r in by_key.items()}, placed)
    return defs["frames_sha256"][0]


def test_the_three_frames_are_one_rule_over_three_series_with_the_same_hourly_and_blank_units():
    placed = {k: True for k in KEYS}
    series = {v: {k: (A, B, C, D, E, A)[i] for i, k in enumerate(KEYS[:6])} for v in sf.VARIABLES}
    series["pv"] = {k: run_of(np.abs(np.frombuffer(r, dtype="<f2").astype(np.float64))) for k, r in series["net"].items()}
    series["demand"] = {k: run_of(np.abs(np.frombuffer(r, dtype="<f2").astype(np.float64)) + 3) for k, r in series["net"].items()}
    got = {v: sf.build(KEYS, series[v], placed, variable=v) for v in sf.VARIABLES}
    assert got["net"][1] == got["pv"][1] == got["demand"][1], "the same hourly and blank units"
    blanks = {v: sf.blank_columns(got[v][0], len(KEYS)) for v in sf.VARIABLES}
    assert blanks["net"] == blanks["pv"] == blanks["demand"] and blanks["net"]
    for v in ("pv", "demand"):
        assert len(got[v][0]) == len(got["net"][0])
        assert tuple(sorted(got[v][2])) == tuple(sorted(sf.definition_names(v)))
        assert all(n.startswith(f"frames_{v}_") for n in got[v][2]) and not [n for n in got[v][2] if "floor" in n or "grain" in n]
    assert tuple(sf.definition_names("net")) == sf.DEFINITION_NAMES
    # a unit of each variable holds its stored series byte for byte
    for v in ("pv", "demand"):
        assert column(got[v][0], 0).tobytes() == series[v]["U/1"] and column(got[v][0], 5).tobytes() == series[v]["U/6"]


def test_the_variable_map_is_the_stores_and_each_variable_reads_its_own_series_field():
    from dt.api import store as pubstore
    assert sf.SERIES_FIELD == pubstore.SERIES_COLUMN and set(sf.SERIES_FIELD) == set(sf.VARIABLES) == set(pubstore.PubStore.FRAME_VARIABLES)
    row = ss.plan(NOTES, MANIFEST, lambda p: FILES[p])[0]
    assert all(sf.SERIES_FIELD[v] in row for v in sf.VARIABLES)


@pytest.mark.parametrize("variable, field", [("pv", "pv"), ("demand", "gross")])
def test_a_pv_or_demand_load_checks_the_stored_series_of_its_own_column_and_proves_the_twin_inside_the_transaction(ready, monkeypatch, capsys, variable, field):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(net_sha=net_sha_of_the_export())
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(ready + ["--variable", variable, "--apply"]) == 0
    assert "committed the " + variable + " frame" in capsys.readouterr().out
    assert [s.rstrip().endswith(x) for s, x in zip(db.scripts, ("ROLLBACK;", "COMMIT;"), strict=False)] == [True, True]
    script = db.scripts[1]
    assert f"INSERT INTO pub.frames (run_id, variable, frame, column_order) SELECT 'r1', '{variable}'" in script and "ON CONFLICT (run_id, variable)" in script
    assert f"p.variable = '{variable}'" in script and "DO $parity$" in script, "it is read back by variable and compared with the net frame in the same transaction"
    assert "v.name = ANY('{" + ",".join(f"frames_{variable}_{c}" for c in loader.COUNTS) + "}')" in script          # the parity step's names, as one bound array
    block = script.split("COPY fd_in")[1].split("\\.")[0]
    assert "capacity_floor_mw" not in script and "frames_hourly_units" not in block and f"frames_{variable}_hourly_units" in block, "only this variable's definitions are written"
    # the net load has no parity step and writes the shared definitions, as before
    db2 = Db()
    monkeypatch.setattr(apply_pub, "psql", db2)
    assert loader.main(ready + ["--apply"]) == 0
    assert "$parity$" not in db2.scripts[1] and "frames_hourly_units" in db2.scripts[1] and "variable = 'net'" in db2.scripts[1]


def test_a_pv_load_stops_when_the_stored_series_differs_or_the_loaded_net_frame_is_not_from_these_inputs(ready, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(net_sha=net_sha_of_the_export(), md5_of={"TEPCO/t1": "0" * 32})
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="different pv series than this export for 1 stations"):
        loader.main(ready + ["--variable", "pv", "--apply"])
    assert not db.scripts
    db = Db(net_sha="0" * 64)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="net frame loaded for this run is not the one these inputs build"):
        loader.main(ready + ["--variable", "demand", "--apply"])
    assert not db.scripts


def test_the_rollback_names_the_variable_and_the_net_rollback_refuses_while_another_is_loaded(ready, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--variable", "pv", "--rollback"]) == 0
    (script,) = db.scripts
    assert "DELETE FROM pub.frames WHERE run_id = 'r1' AND variable = 'pv'" in script and ",frames_pv_sha256}" in script and "frames_sha256" not in script
    db = Db(other_frames=1)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="roll those back first"):
        loader.main(["--run-id", "r1", "--rollback"])
    assert not db.scripts
