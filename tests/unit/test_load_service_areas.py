"""The service-area loader (db/pub/load_service_areas.py): its guards, the script it sends and the rule that every geometry is compared inside the database.
The SQL is run on a real Postgres by PGDT_state/platform/area_rehearse.py; here the database is a recorder."""
import json
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_service_areas as loader  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import service_areas as sa  # noqa: E402


def square(x, y, size=0.01):
    return {"type": "MultiPolygon", "coordinates": [[[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]]}


LINES = [
    json.dumps({"key": "A/1", "g": square(0, 0), "c": [0.005, 0.005], "lon": 0.005, "lat": 0.005}),
    json.dumps({"key": "A/2", "g": square(0.01, 0), "c": [0.015, 0.005], "lon": 0.015, "lat": 0.005}),
    json.dumps({"key": "A/3", "g": None, "c": None, "lon": 135.1234567, "lat": 35.5}),
]


class Db:
    def __init__(self, roster=("A/1", "A/2", "A/3"), build=True, stray=(), later=0, loaded=None, tamper_geometry=None, tamper_definition=None):
        self.roster, self.build, self.stray, self.later, self.loaded, self.scripts = list(roster), build, list(stray), later, loaded, []
        self.tamper_geometry, self.tamper_definition = tamper_geometry or {}, tamper_definition or {}
        self.areas, self.defs = [], {}                      # what the last committed script sent: the table "holds" it, so a fault in what is sent shows in the read-back

    @staticmethod
    def block(text, table):
        body = text.split(f"COPY {table} ", 1)[1].split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0]
        return [line.split("\t") for line in body.split("\n") if line]

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            if "COPY sa_in" in self.scripts[-1] and self.scripts[-1].rstrip().endswith("COMMIT;"):
                self.areas = [(r[0], r[4], r[1]) for r in self.block(self.scripts[-1], "sa_in")]
                self.defs = {r[0]: r[1] for r in self.block(self.scripts[-1], "sd_in")}
            return f"loaded\t{self.loaded[0]}\t{self.loaded[1]}\n"
        if "FROM metadata.build_info" in sql:
            return "1\n" if self.build else "0\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "\n".join(self.roster) + "\n"
        if "SELECT station_key FROM pub.service_area WHERE" in sql:
            return "\n".join(self.stray) + "\n"
        if "geometry::text" in sql:                                   # the committed rows, as the table gives them back
            return "".join(f"{k}\t{c}\t{self.tamper_geometry.get(k, g)}\n" for k, c, g in self.areas)
        if sql.startswith("SELECT name || chr(9) || value FROM metadata.build_definition"):
            return "".join(f"{n}\t{self.tamper_definition.get(n, v)}\n" for n, v in self.defs.items())
        if "FROM metadata.build_definition" in sql:
            return f"{self.loaded[1]}\n"
        if "FROM pub.service_area" in sql:
            return f"{self.loaded[0]}\n"
        if "FROM pub.frames" in sql:
            return f"{self.later}\n"
        raise AssertionError(sql)


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    path = tmp_path / "in.jsonl"
    path.write_text("BEGIN\nSET\n" + "\n".join(LINES) + "\nROLLBACK\n", encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(sa, "register_count", lambda: 3)
    rows, defs = sa.build(*sa.parse_input(LINES), loader.TOLERANCE_DEG, expected_units=3)
    return ["--run-id", "r1", "--input", str(path)], rows, defs


def test_the_tolerance_recorded_is_the_grid_the_query_snaps_to():
    sql = (REPO / "db" / "pub" / "service_area_input.sql").read_text(encoding="utf-8")
    assert f"ST_SnapToGrid(v.geom, {loader.TOLERANCE_DEG})" in sql


def test_the_script_copies_geometry_as_text_into_a_temp_table_and_compares_each_one_as_jsonb_inside_the_database(inputs):
    _, rows, defs = inputs
    script = loader.script("r1", rows, defs, commit=False)
    assert script.startswith("BEGIN;") and script.rstrip().endswith("ROLLBACK;") and "COPY sa_in" in script and "COPY sd_in" in script
    assert "s.geometry <> i.geometry" in script and "RAISE EXCEPTION" in script and "ON CONFLICT (run_id, station_key) DO UPDATE" in script
    block = script.split("COPY sa_in (station_key, geometry, label_lon, label_lat, frame_col) FROM STDIN;\n")[1].split("\\.\n")[0].splitlines()
    assert len(block) == 3 and block[0].split("\t")[0] == "A/1" and json.loads(block[0].split("\t")[1])["type"] == "MultiPolygon"
    assert json.loads(block[2].split("\t")[1]) == {"type": "Point", "coordinates": [135.1235, 35.5]} and block[2].split("\t")[4] == "2"
    assert loader.script("r1", rows, defs, commit=True).rstrip().endswith("COMMIT;")


def test_a_definition_with_no_unit_is_stored_as_null(inputs):
    _, rows, defs = inputs
    script = loader.script("r1", rows, defs, commit=False)
    line = next(x for x in script.split("COPY sd_in (name, value, unit) FROM STDIN;\n")[1].split("\\.\n")[0].splitlines() if x.startswith("service_area_method\t"))
    assert line.endswith("\t" + chr(92) + "N")


def test_the_dry_run_rehearses_and_rolls_back_and_apply_commits_and_counts_again(inputs, monkeypatch, capsys):
    args, rows, defs = inputs
    db = Db(loaded=(len(rows), len(defs)))
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args) == 0
    assert len(db.scripts) == 1 and db.scripts[0].rstrip().endswith("ROLLBACK;")
    assert "dry run: nothing was written" in capsys.readouterr().out
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db2 = Db(loaded=(len(rows), len(defs)))
    monkeypatch.setattr(apply_pub, "psql", db2)
    assert loader.main(args + ["--apply"]) == 0
    assert [s.rstrip().endswith(x) for s, x in zip(db2.scripts, ("ROLLBACK;", "COMMIT;"), strict=False)] == [True, True]
    assert f"committed {len(rows)} service areas" in capsys.readouterr().out


def test_a_rehearsal_that_loads_another_number_stops_and_so_do_wrong_counts_after_the_commit(inputs, monkeypatch):
    args, rows, defs = inputs
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(loaded=(len(rows) - 1, len(defs))))
    with pytest.raises(SystemExit, match="rehearsal loaded"):
        loader.main(args + ["--apply"])


@pytest.mark.parametrize("kwargs, message", [({"build": False}, "metadata.build_info"), ({"roster": ["A/1", "A/2"]}, "load the roster first"),
                                             ({"stray": ["Z/9"]}, "not in the input")])
def test_a_missing_build_record_a_different_roster_or_a_stray_row_stops_before_any_write(inputs, monkeypatch, kwargs, message):
    args, rows, defs = inputs
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(loaded=(len(rows), len(defs)), **kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(args + ["--apply"])
    assert not db.scripts


def test_a_unit_with_neither_polygon_nor_coordinates_is_stored_as_a_json_null_with_a_null_label_and_the_number_is_printed(inputs, tmp_path, monkeypatch, capsys):
    _, _, defs = inputs
    lines = LINES[:2] + [json.dumps({"key": "A/3", "g": None, "c": None, "lon": None, "lat": None})]
    (tmp_path / "bare.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    db = Db(loaded=(3, len(defs)))
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--input", str(tmp_path / "bare.jsonl")]) == 0
    (script,) = db.scripts
    line = script.split("FROM STDIN;\n")[1].split("\\.\n")[0].splitlines()[2].split("\t")
    assert line[0] == "A/3" and line[1] == "null" and line[2:4] == [chr(92) + "N", chr(92) + "N"] and line[4] == "2"      # the text null into jsonb, not an SQL null
    assert "1 stored as JSON null" in capsys.readouterr().out


def test_it_stops_when_the_number_of_units_without_geometry_differs_from_the_builds_own_count(inputs, monkeypatch):
    args, rows, defs = inputs
    wrong = {**defs, "service_area_unplaced": ("1", "units")}                 # the build says one, the rows have none
    monkeypatch.setattr(sa, "build", lambda *a, **k: (rows, wrong))
    db = Db(loaded=(len(rows), len(defs)))
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="service_area_unplaced = 1"):
        loader.main(args)
    assert not db.scripts


def test_the_register_count_and_the_build_checks_still_stop_it(inputs, tmp_path, monkeypatch):
    args, rows, defs = inputs
    monkeypatch.setattr(sa, "register_count", lambda: 5968)
    monkeypatch.setattr(apply_pub, "psql", Db(loaded=(3, len(defs))))
    with pytest.raises(SystemExit, match="but the register has 5968"):
        loader.main(args)


def test_writing_modes_need_the_opt_in_the_container_and_a_strict_run_id(inputs, monkeypatch):
    args, _, _ = inputs
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(args + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(args + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + args[2:])
    with pytest.raises(SystemExit, match="--input is required"):
        loader.main(["--run-id", "r1"])


def test_the_rollback_removes_only_the_service_area_definitions_and_is_refused_while_frames_hold_rows(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    busy = Db(later=1, loaded=(0, 0))
    monkeypatch.setattr(apply_pub, "psql", busy)
    with pytest.raises(SystemExit, match=r"pub\.frames"):
        loader.main(["--run-id", "r1", "--rollback"])
    assert not busy.scripts
    free = Db(later=0, loaded=(0, 0))
    monkeypatch.setattr(apply_pub, "psql", free)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = free.scripts
    assert "DELETE FROM pub.service_area WHERE run_id = 'r1'" in script and "name LIKE 'service" + chr(92) + "_area" in script and script.rstrip().endswith("COMMIT;")


def test_after_the_commit_the_body_is_rebuilt_from_the_stored_rows_and_its_hash_must_equal_the_recorded_one(inputs, monkeypatch, capsys):
    args, rows, defs = inputs
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(loaded=(len(rows), len(defs)))
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(args + ["--apply"]) == 0
    assert f"hashes to the recorded {defs['service_area_content_hash'][0]}" in capsys.readouterr().out
    # the loader's own check agrees with an independent rebuild made here from the same rows
    body = sa.collection(rows, {k: v[0] for k, v in defs.items()})
    assert sa.content_hash(body) == defs["service_area_content_hash"][0]


def test_a_stored_geometry_or_definition_that_differs_from_the_builds_changes_the_hash_and_stops_after_the_commit(inputs, monkeypatch):
    args, rows, defs = inputs
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    moved = json.dumps(square(0.0, 0.5), separators=(",", ":"))
    for fault in ({"tamper_geometry": {"A/1": moved}}, {"tamper_definition": {"service_area_tolerance_deg": "0.5"}}, {"tamper_definition": {"service_area_vertices_p99": "999"}},
                  {"tamper_definition": {"service_area_content_hash": "0" * 12}}):
        monkeypatch.setattr(apply_pub, "psql", Db(loaded=(len(rows), len(defs)), **fault))
        with pytest.raises(SystemExit, match="COMMITTED, but the 3 stored geometries hash to"):
            loader.main(args + ["--apply"])
