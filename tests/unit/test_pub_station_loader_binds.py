"""The eight station loaders of db/pub bind their run ids and station keys (#345, slice 4 of docs/proposals/2026-12-15_db_client_psycopg.md, second part): level 1 of
the plan's proof, as tests/unit/test_pub_loader_binds.py is for the first part.

For every statement the second part converted, the text sent (dt.db.bind, as apply_pub.psql binds) is compared with the text the old code built by interpolation, for
recorded-looking run ids and station keys. The old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names
the change: a hand-joined or hand-quoted `IN ('a', 'b')` list is now `= ANY('{a,b}')` (the findings' keys and definitions, the frames' and the headroom map's definition
names, the station keys of the headroom, rank, series and typical-day read-backs and of the headroom chunk's DELETE). Those statements are the ones the pull request lists
for the Lead's level-2 and level-3 proof. No database."""
import hashlib
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db" / "pub"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))
import apply_pub  # noqa: E402
import load_findings as lf  # noqa: E402
import load_frames as lfr  # noqa: E402
import load_headroom as lh  # noqa: E402
import load_service_areas as lsa  # noqa: E402
import load_station_rank as lrk  # noqa: E402
import load_station_roster as lro  # noqa: E402
import load_station_series as lse  # noqa: E402
import load_station_typical as lty  # noqa: E402
from test_pub_loader_binds import PUB_RUNS, Pub, any_of, in_list  # noqa: E402

from dt.db import bind  # noqa: E402

KEYS = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"]


class Recorder(Pub):
    """Pub, with an answer for each script sent on stdin too."""

    def __init__(self, answers=(), scripts=()):
        super().__init__(*answers)
        self.scripts = list(scripts)

    def __call__(self, name, sql=None, data=None, single_transaction=False, read_only=None, params=None):
        if data is not None:
            self.data.append(data.decode("utf-8"))
            return self.scripts.pop(0) if self.scripts else ""
        return super().__call__(name, sql, params=params)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "refuse_if_sealed", lambda run, name=None: None)

    def use(answers=(), scripts=()):
        r = Recorder(answers, scripts)
        monkeypatch.setattr(apply_pub, "psql", r)
        return r
    return use


@pytest.fixture
def export(tmp_path):
    """An export folder whose manifest names the tier file next to it: the loaders' first guard, before any statement."""
    notes = tmp_path / "tier.json"
    notes.write_bytes(b"{}")
    (tmp_path / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(b"{}").hexdigest(), "files": {}}), encoding="utf-8")
    return ["--export", str(tmp_path), "--tier-notes", str(notes)]


def build_info(run):
    return f"SELECT count(*) FROM metadata.build_info WHERE run_id = '{run}'"


def roster_join(run):
    return ("SELECT s.station_key || chr(9) || s.utility || chr(9) || s.rank_eligible_member::int || chr(9) || i.rank_eligible_strict::int\n"
            f" FROM pub.station s JOIN pub_internal.station_internal i ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = '{run}'")


def ending(commit):
    return "COMMIT;\n" if commit else "ROLLBACK;\n"


# ---- db/pub/load_findings.py ---------------------------------------------------------------------------------------------------------------------
def old_findings_script(run_id, table, block, commit):
    names = ", ".join("'" + k + "'" for k in lf.KEYS)
    stored = f"SELECT 'stored' || chr(9) || key || chr(9) || body::text FROM {table} WHERE run_id = '{run_id}' AND key IN ({names}) ORDER BY key COLLATE \"C\";\n"
    return ("BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
            "CREATE TEMP TABLE fd_in (key text PRIMARY KEY, body jsonb) ON COMMIT DROP;\n"
            "COPY fd_in (key, body) FROM STDIN;\n" + block + "\\.\n"
            f"INSERT INTO {table} (run_id, key, body) SELECT '{run_id}', key, body FROM fd_in ON CONFLICT (run_id, key) DO UPDATE SET body = EXCLUDED.body;\n"
            "DO $check$ DECLARE bad text; BEGIN\n"
            f"  SELECT string_agg(i.key, ', ') INTO bad FROM fd_in i LEFT JOIN {table} t ON t.run_id = '{run_id}' AND t.key = i.key WHERE t.key IS NULL OR t.body <> i.body;\n"
            "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %', bad; END IF;\n"
            "END $check$;\n"
            "SELECT 'loaded' || chr(9) || count(*) FROM fd_in;\n" + stored + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_findings_statements_are_the_old_text_with_the_keys_and_definitions_as_arrays(run, db, export, monkeypatch):
    bodies = {k: {"key": k, "note": "it's 5%"} for k in lf.KEYS}
    block = lro.copy_block([{"key": k, "body": lf.as_json(bodies[k])} for k in lf.KEYS], ("key", "body"))
    for _, table in lf.TABLES:
        for commit in (False, True):
            assert lf.table_script(run, table, bodies, commit) == old_findings_script(run, table, block, commit).replace(in_list(lf.KEYS), any_of(lf.KEYS))
    p = db()
    lf.main(["--run-id", run, "--rollback"])
    old = (f"BEGIN;\nDELETE FROM pub.finding WHERE run_id = '{run}' AND key {in_list(lf.KEYS)};\n"
           f"DELETE FROM pub_internal.finding WHERE run_id = '{run}' AND key {in_list(lf.KEYS)};\nCOMMIT;\n")
    assert p.data == [old.replace(in_list(lf.KEYS), any_of(lf.KEYS))]
    monkeypatch.setattr(lf.sc, "load_notes", lambda path: {"stations": {"K/1": {}}})
    monkeypatch.setattr(lf.station_series, "plan", lambda notes, files, read: [{"key": "K/1", "net": b""}])
    p = db(["1", "K/1\tTEPCO\t1\t1", "".join(f"{n}\t1\n" for n in lf.DEFINITIONS), "TEPCO", "X"])
    with pytest.raises(SystemExit, match="load the series first"):
        lf.main(["--run-id", run] + export)
    assert p.sql == [build_info(run), roster_join(run),
                     f"SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = '{run}' AND name {any_of(lf.DEFINITIONS)}",
                     f"SELECT utility FROM pub.area WHERE run_id = '{run}' ORDER BY north_south, utility COLLATE \"C\"",
                     f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'"]


# ---- db/pub/load_frames.py -----------------------------------------------------------------------------------------------------------------------
def old_parity(run_id, variable):
    if variable == "net":
        return ""
    names = ", ".join("'frames_" + variable + "_" + c + "'" for c in lfr.COUNTS)
    return (
        "DO $parity$ DECLARE n integer; BEGIN\n"
        f"  IF NOT EXISTS (SELECT 1 FROM pub.frames a JOIN pub.frames b ON b.run_id = a.run_id AND b.variable = 'net' WHERE a.run_id = '{run_id}' AND a.variable = '{variable}'\n"
        "                  AND a.column_order = b.column_order AND length(a.frame) = length(b.frame)) THEN\n"
        f"    RAISE EXCEPTION 'the {variable} frame is not the twin of the net frame in column order and length, or the net frame is not loaded'; END IF;\n"
        f"  SELECT count(*) INTO n FROM metadata.build_definition v JOIN metadata.build_definition b ON b.run_id = v.run_id AND b.name = replace(v.name, 'frames_{variable}_', 'frames_') AND b.value = v.value\n"
        f"   WHERE v.run_id = '{run_id}' AND v.name IN ({names});\n"
        f"  IF n <> {len(lfr.COUNTS)} THEN RAISE EXCEPTION 'the {variable} frame has other counts of units, hourly or blank units than the net frame'; END IF;\n"
        "END $parity$;\n")


def old_frames_script(run_id, frame, order, definitions, commit, variable):
    md5 = hashlib.md5(frame).hexdigest()
    row = {"frame": chr(92) * 2 + "x" + frame.hex(), "column_order": lfr.array_literal(order)}
    defs = [{"name": n, "value": v, "unit": u or None} for n, (v, u) in sorted(definitions.items())]
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '15min';\n"
        "CREATE TEMP TABLE fr_in (frame bytea NOT NULL, column_order text[] NOT NULL) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE fd_in (name text PRIMARY KEY, value text NOT NULL, unit text) ON COMMIT DROP;\n"
        "COPY fr_in (frame, column_order) FROM STDIN;\n" + row["frame"] + "\t" + lro.copy_field(row["column_order"]) + "\n\\.\n"
        "COPY fd_in (name, value, unit) FROM STDIN;\n" + lro.copy_block(defs, ("name", "value", "unit")) + "\\.\n"
        f"INSERT INTO pub.frames (run_id, variable, frame, column_order) SELECT '{run_id}', '{variable}', frame, column_order FROM fr_in\n"
        " ON CONFLICT (run_id, variable) DO UPDATE SET frame = EXCLUDED.frame, column_order = EXCLUDED.column_order;\n"
        f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run_id}', name, value, unit FROM fd_in\n"
        " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
        "DO $check$ DECLARE f record; n integer; BEGIN\n"
        f"  SELECT length(p.frame) AS len, md5(p.frame) AS md5, p.column_order = i.column_order AS same_order INTO f FROM pub.frames p, fr_in i WHERE p.run_id = '{run_id}' AND p.variable = '{variable}';\n"
        f"  IF f.len IS DISTINCT FROM {len(frame)} OR f.md5 IS DISTINCT FROM '{md5}' OR f.same_order IS NOT TRUE THEN RAISE EXCEPTION 'the frame read back differs from the build'; END IF;\n"
        f"  SELECT count(*) INTO n FROM fd_in i JOIN metadata.build_definition d ON d.run_id = '{run_id}' AND d.name = i.name AND d.value = i.value AND d.unit IS NOT DISTINCT FROM i.unit;\n"
        "  IF n <> (SELECT count(*) FROM fd_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
        "END $check$;\n"
        + old_parity(run_id, variable) +
        f"SELECT 'loaded' || chr(9) || {len(frame)} || chr(9) || cardinality(column_order) FROM pub.frames WHERE run_id = '{run_id}' AND variable = '{variable}';\n" + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
@pytest.mark.parametrize("variable", lfr.station_frames.VARIABLES)
def test_the_frames_statements_are_the_old_text_with_the_definition_names_as_arrays(run, variable, db):
    frame, order, definitions = bytes(range(40)), ["K/1", 'K "2"', "K\\3"], {"frames_units": ("3", "units"), "note": ("it's", None)}
    counted = [f"frames_{variable}_{c}" for c in lfr.COUNTS]
    for commit in (False, True):
        assert lfr.script(run, frame, order, definitions, commit, variable) == old_frames_script(run, frame, order, definitions, commit, variable).replace(in_list(counted), any_of(counted))
    names = list(lfr.station_frames.definition_names(variable))
    p = db(["0"])
    lfr.main(["--run-id", run, "--rollback", "--variable", variable])
    old = (f"BEGIN;\nDELETE FROM pub.frames WHERE run_id = '{run}' AND variable = '{variable}';\n"
           f"DELETE FROM metadata.build_definition WHERE run_id = '{run}' AND name {in_list(names)};\nCOMMIT;\n")
    assert p.data == [old.replace(in_list(names), any_of(names))]
    assert p.sql == ([f"SELECT count(*) FROM pub.frames WHERE run_id = '{run}' AND variable <> 'net'"] if variable == "net" else [])


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_frames_reads_are_the_old_text(run, db, export, monkeypatch):
    monkeypatch.setattr(lfr.sc, "load_notes", lambda path: {"stations": {"K/1": {}}})
    monkeypatch.setattr(lfr.service_areas, "register_count", lambda: 1)
    monkeypatch.setattr(lfr.station_series, "plan", lambda notes, files, read: [{"key": "K/1", "net": b"n", "pv": b"p", "gross": b"g"}])
    monkeypatch.setattr(lfr.station_frames, "build", lambda order, series, placed, variable="net": (b"x", {"hourly": 1, "blank": 0}, {"frames_sha256": ("s", "sha256"), "frames_pv_sha256": ("s", "sha256")}))
    monkeypatch.setattr(lfr.station_frames, "blank_columns", lambda frame, n: [])
    p = db(["1", "K/1", "K/1\t0\tPolygon", "K/1\t" + hashlib.md5(b"p").hexdigest(), "s", "1"], scripts=["loaded\t1\t1", "loaded\t1\t1"])
    assert lfr.main(["--run-id", run, "--variable", "pv", "--apply"] + export) == 0
    assert p.sql == [build_info(run), f"SELECT station_key FROM pub.station WHERE run_id = '{run}'",
                     f"SELECT station_key || chr(9) || frame_col || chr(9) || coalesce(geometry->>'type', '') FROM pub.service_area WHERE run_id = '{run}' ORDER BY frame_col",
                     f"SELECT station_key || chr(9) || md5(pv) FROM pub.station_series WHERE run_id = '{run}'",
                     f"SELECT value FROM metadata.build_definition WHERE run_id = '{run}' AND name = 'frames_sha256'",
                     f"SELECT length(frame) FROM pub.frames WHERE run_id = '{run}' AND variable = 'pv'"]


# ---- db/pub/load_headroom.py ---------------------------------------------------------------------------------------------------------------------
def old_headroom_stored(run_id, quoted):
    def text(c):
        return f"coalesce(md5({c}), '')" if c == "duration_curve" else f"coalesce({c}::text, '')"
    pub = " || chr(9) || ".join(text(c) for c in lh.PUB_COLUMNS)
    load = " || chr(9) || ".join(text(c) for c in lh.LOAD_COLUMNS)
    flags = " || chr(9) || ".join(text(c) for c in lh.FLAG_COLUMNS)
    return (f"SELECT 'P' || chr(9) || {pub} FROM pub.station_headroom WHERE run_id = '{run_id}' AND station_key IN ({quoted}) ORDER BY station_key COLLATE \"C\";\n"
            f"SELECT 'L' || chr(9) || {load} FROM pub.headroom_load WHERE run_id = '{run_id}' AND station_key IN ({quoted}) ORDER BY station_key COLLATE \"C\";\n"
            f"SELECT 'F' || chr(9) || {flags} FROM pub.headroom_flags WHERE run_id = '{run_id}' AND station_key IN ({quoted}) ORDER BY station_key COLLATE \"C\", kind;\n")


def old_headroom_chunk(run_id, rows, commit):
    stamp = lambda row: {**row, "run_id": run_id}  # noqa: E731
    pub = [stamp(e["pub"]) for e in rows]
    load = [stamp(e["load"]) for e in rows if e["load"] is not None]
    flags = [stamp(f) for e in rows for f in e["flags"]]
    quoted = ", ".join("'" + e["pub"]["station_key"].replace("'", "''") + "'" for e in rows)
    cols = lambda cs: ", ".join(("run_id",) + cs)  # noqa: E731
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE hp_in (LIKE pub.station_headroom) ON COMMIT DROP;\nCREATE TEMP TABLE hl_in (LIKE pub.headroom_load) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE hf_in (LIKE pub.headroom_flags) ON COMMIT DROP;\n"
        f"COPY hp_in ({cols(lh.PUB_COLUMNS)}) FROM STDIN;\n" + lh.copy_rows(pub, ("run_id",) + lh.PUB_COLUMNS) + "\\.\n"
        f"COPY hl_in ({cols(lh.LOAD_COLUMNS)}) FROM STDIN;\n" + lh.copy_rows(load, ("run_id",) + lh.LOAD_COLUMNS) + "\\.\n"
        f"COPY hf_in ({cols(lh.FLAG_COLUMNS)}) FROM STDIN;\n" + lh.copy_rows(flags, ("run_id",) + lh.FLAG_COLUMNS) + "\\.\n"
        f"DELETE FROM pub.station_headroom WHERE run_id = '{run_id}' AND station_key IN ({quoted});\n"
        f"DELETE FROM pub.headroom_load WHERE run_id = '{run_id}' AND station_key IN ({quoted});\n"
        f"DELETE FROM pub.headroom_flags WHERE run_id = '{run_id}' AND station_key IN ({quoted});\n"
        "INSERT INTO pub.station_headroom SELECT * FROM hp_in;\nINSERT INTO pub.headroom_load SELECT * FROM hl_in;\nINSERT INTO pub.headroom_flags SELECT * FROM hf_in;\n"
        "DO $check$ DECLARE bad text; BEGIN\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM hp_in i LEFT JOIN pub.station_headroom t ON t.run_id = i.run_id AND t.station_key = i.station_key AND t.kind = i.kind\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.station_headroom differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM hl_in i LEFT JOIN pub.headroom_load t ON t.run_id = i.run_id AND t.station_key = i.station_key\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.headroom_load differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "  SELECT string_agg(i.station_key || '/' || i.kind, ', ') INTO bad FROM hf_in i LEFT JOIN pub.headroom_flags t ON t.run_id = i.run_id AND t.station_key = i.station_key AND t.kind = i.kind\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.headroom_flags differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || (SELECT count(*) FROM hp_in) || chr(9) || (SELECT count(*) FROM hl_in) || chr(9) || (SELECT count(*) FROM hf_in);\n"
        + old_headroom_stored(run_id, quoted) + ending(commit))


def headroom_entry(key, with_load):
    base = {"station_key": key, "operating_capacity_mw": 12.5, "operating_capacity_source": "opcap_mva", "long_feeder_likely": False, "as_of": "2026-10-23", "claim_id": "it's indicative"}
    values = lh.value_columns(None)
    return {"pub": {**base, "kind": "reverse", "member_reason": "noOwnSeries", **values}, "load": {**base, **values} if with_load else None,
            "flags": [{"station_key": key, "kind": kind, "basis": "z1", "reason": None} for kind in ("reverse", "load")]}


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_headroom_statements_are_the_old_text_with_the_station_keys_and_map_names_as_arrays(run, db):
    rows = [headroom_entry(k, i == 1) for i, k in enumerate(KEYS)]
    for commit in (False, True):
        assert lh.chunk_script(run, rows, commit) == old_headroom_chunk(run, rows, commit).replace(in_list(KEYS), any_of(KEYS))
    names = [lh.headroom.MAP_SCALE_NAME, lh.headroom.GRIDLINES_NAME]
    old_delete = f"DELETE FROM metadata.build_definition WHERE run_id = '{run}' AND name {in_list(names)};\n"
    assert lh.delete_map_definitions(run) == old_delete.replace(in_list(names), any_of(names))
    map_rows = [(names[0], "40", "MW"), (names[1], "10,20,30,40", "MW")]
    assert lh.map_definitions_script(run, map_rows) == ("BEGIN;\nINSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES "
                                                        + ", ".join(f"('{run}', '{n}', '{v}', '{u}')" for n, v, u in map_rows) + ";\nCOMMIT;\n")
    p = db()
    lh.stored_map_definitions("pgdt_pub", run)
    lh.read_roster("pgdt_pub", run)
    lh.main(["--run-id", run, "--rollback"])
    assert p.sql == [(f"SELECT name || chr(9) || value || chr(9) || coalesce(unit, '') FROM metadata.build_definition WHERE run_id = '{run}' AND name {in_list(names)} "
                      'ORDER BY name COLLATE "C"').replace(in_list(names), any_of(names)),
                     "SELECT s.station_key || chr(9) || s.utility || chr(9) || coalesce(s.operating_capacity_mw::text, '') || chr(9) || coalesce(s.operating_capacity_source, '') || chr(9) || s.rank_eligible_member::int\n"
                     " || chr(9) || s.reverse_eligible::int || chr(9) || i.load_eligible::int || chr(9) || coalesce(i.layer, '') || chr(9) || coalesce(i.series_basis, '') || chr(9) || coalesce(i.ineligible_reason, '')"
                     " || chr(9) || coalesce(i.radius_km::text, '')\n"
                     f" FROM pub.station s JOIN pub_internal.station_internal i ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = '{run}'"]
    old = (f"BEGIN;\nDELETE FROM pub.station_headroom WHERE run_id = '{run}';\nDELETE FROM pub.headroom_load WHERE run_id = '{run}';\n"
           f"DELETE FROM pub.headroom_flags WHERE run_id = '{run}';\n{old_delete}COMMIT;\n")
    assert p.data == [old.replace(in_list(names), any_of(names))]


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_headroom_reads_are_the_old_text_with_the_definitions_as_an_array(run, db, export, monkeypatch, tmp_path):
    monkeypatch.setattr(lh.sc, "load_notes", lambda path: {"stations": {}})
    monkeypatch.setattr(lh, "long_feeder_flags", lambda roster, threshold, flagged: {})
    monkeypatch.setattr(lh.station_series, "plan", lambda notes, files, read: [])
    monkeypatch.setattr(lh.headroom, "map_definitions", lambda reverse, load: (_ for _ in ()).throw(ValueError("no value to scale")))
    defs = "long_feeder_radius_km\t4\nlong_feeder_flagged\t0\nheadroom_claim_id\tx\nheadroom_claim\ty\n"
    p = db(["2026-10-23", defs, "", "", "", "", ""])
    with pytest.raises(SystemExit, match="no value to scale"):
        lh.main(["--run-id", run] + export)
    assert p.sql[:2] == [f"SELECT to_char(built_at AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD') FROM metadata.build_info WHERE run_id = '{run}'",
                         f"SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = '{run}' AND name {any_of(lh.DEFINITIONS)}"]
    assert p.sql[3:] == [f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'"] + [f"SELECT station_key FROM {t} WHERE run_id = '{run}'" for t in lh.TABLES]
    assert lh.TABLES == ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags")      # the tables the old code named inline, in its order


# ---- db/pub/load_service_areas.py ----------------------------------------------------------------------------------------------------------------
def old_service_area_script(run_id, rows, definitions, commit):
    areas = [{**r, "geometry": json.dumps(r["geometry"], separators=(",", ":"))} for r in rows]
    defs = [{"name": n, "value": v, "unit": u or None} for n, (v, u) in sorted(definitions.items())]
    columns = ", ".join(lsa.AREA_COLUMNS)
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE sa_in (station_key text PRIMARY KEY, geometry jsonb NOT NULL, label_lon double precision, label_lat double precision,"
        " frame_col integer NOT NULL) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE sd_in (name text PRIMARY KEY, value text NOT NULL, unit text) ON COMMIT DROP;\n"
        f"COPY sa_in ({columns}) FROM STDIN;\n" + lro.copy_block(areas, lsa.AREA_COLUMNS) + "\\.\n"
        "COPY sd_in (name, value, unit) FROM STDIN;\n" + lro.copy_block(defs, ("name", "value", "unit")) + "\\.\n"
        f"INSERT INTO pub.service_area (run_id, {columns}) SELECT '{run_id}', {columns} FROM sa_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET geometry = EXCLUDED.geometry, label_lon = EXCLUDED.label_lon,"
        " label_lat = EXCLUDED.label_lat, frame_col = EXCLUDED.frame_col;\n"
        f"INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT '{run_id}', name, value, unit FROM sd_in\n"
        " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
        "DO $check$ DECLARE bad text; n integer; BEGIN\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM sa_in i\n"
        f"   LEFT JOIN pub.service_area s ON s.run_id = '{run_id}' AND s.station_key = i.station_key\n"
        "   WHERE s.station_key IS NULL OR s.geometry <> i.geometry OR s.frame_col IS DISTINCT FROM i.frame_col\n"
        "      OR s.label_lon IS DISTINCT FROM i.label_lon OR s.label_lat IS DISTINCT FROM i.label_lat;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'read-back differs from the build for: %', left(bad, 400); END IF;\n"
        f"  SELECT count(*) INTO n FROM sd_in i JOIN metadata.build_definition d ON d.run_id = '{run_id}' AND d.name = i.name AND d.value = i.value"
        " AND d.unit IS NOT DISTINCT FROM i.unit;\n"
        "  IF n <> (SELECT count(*) FROM sd_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || (SELECT count(*) FROM sa_in) || chr(9) || (SELECT count(*) FROM sd_in);\n" + ending(commit))


SERVICE_DEFS = {"service_area_unplaced": ("1", "units"), "service_area_polygons": ("0", "polygons"), "service_area_points": ("0", "points"), "service_area_content_hash": ("h", "sha256")}


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_service_area_statements_are_the_old_text(run, db, monkeypatch, tmp_path):
    rows = [{"station_key": "K/1", "geometry": {"type": "Point", "coordinates": [135.5, 34.7]}, "label_lon": 135.5, "label_lat": 34.7, "frame_col": 0},
            {"station_key": "K/2", "geometry": None, "label_lon": None, "label_lat": None, "frame_col": 1}]
    for commit in (False, True):
        assert lsa.script(run, rows, SERVICE_DEFS, commit) == old_service_area_script(run, rows, SERVICE_DEFS, commit)
    like = f"name LIKE 'service{chr(92)}_area{chr(92)}_%'"
    p = db(["0"])
    lsa.main(["--run-id", run, "--rollback"])
    assert p.sql == [f"SELECT count(*) FROM pub.frames WHERE run_id = '{run}'"]
    assert p.data == [f"BEGIN;\nDELETE FROM pub.service_area WHERE run_id = '{run}';\nDELETE FROM metadata.build_definition WHERE run_id = '{run}' AND {like};\nCOMMIT;\n"]
    monkeypatch.setattr(lsa.service_areas, "parse_input", lambda lines: (None, [{"key": "K/1"}]))
    monkeypatch.setattr(lsa.service_areas, "build", lambda geo, units, tolerance: ([{**rows[1], "station_key": "K/1", "frame_col": 0}], SERVICE_DEFS))
    monkeypatch.setattr(lsa.service_areas, "collection", lambda rows, defs: {})
    monkeypatch.setattr(lsa.service_areas, "content_hash", lambda body: "h")
    (tmp_path / "in.jsonl").write_text("", encoding="utf-8")
    p = db(["1", "K/1", "", "1", "4", "K/1\t0\tnull", "service_area_content_hash\th"], scripts=["loaded\t1\t4", "loaded\t1\t4"])
    assert lsa.main(["--run-id", run, "--input", str(tmp_path / "in.jsonl"), "--apply"]) == 0
    assert p.sql == [build_info(run), f"SELECT station_key FROM pub.station WHERE run_id = '{run}'", f"SELECT station_key FROM pub.service_area WHERE run_id = '{run}'",
                     f"SELECT count(*) FROM pub.service_area WHERE run_id = '{run}'", f"SELECT count(*) FROM metadata.build_definition WHERE run_id = '{run}' AND {like}",
                     f"SELECT station_key || chr(9) || frame_col || chr(9) || geometry::text FROM pub.service_area WHERE run_id = '{run}' ORDER BY frame_col",
                     f"SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = '{run}' AND {like}"]


# ---- db/pub/load_station_rank.py -----------------------------------------------------------------------------------------------------------------
def old_rank_script(run_id, table, rows, commit):
    block = "".join(key + "\t" + lrk.hex_field(rank) + "\t" + hashlib.md5(rank).hexdigest() + "\n" for key, rank in rows)
    quoted = ", ".join("'" + k.replace("'", "''") + "'" for k, _ in rows)
    stored = ("SELECT 'stored' || chr(9) || station_key || chr(9) || md5(rank) || chr(9) || length(rank)\n"
              f" FROM {table} WHERE run_id = '{run_id}' AND station_key IN ({quoted}) ORDER BY station_key COLLATE \"C\";\n")
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE rk_in (station_key text PRIMARY KEY, rank bytea, md5 text) ON COMMIT DROP;\n"
        "COPY rk_in (station_key, rank, md5) FROM STDIN;\n" + block + "\\.\n"
        f"INSERT INTO {table} (run_id, station_key, rank) SELECT '{run_id}', station_key, rank FROM rk_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET rank = EXCLUDED.rank;\n"
        "DO $check$ DECLARE bad text; BEGIN\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM rk_in i\n"
        f"   LEFT JOIN {table} t ON t.run_id = '{run_id}' AND t.station_key = i.station_key\n"
        "   WHERE t.station_key IS NULL OR md5(t.rank) <> i.md5;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM rk_in;\n" + stored + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_rank_statements_are_the_old_text_with_the_station_keys_as_an_array(run, db, export, monkeypatch):
    rows = [(k, bytes([i, 1, 2, 3])) for i, k in enumerate(KEYS)]
    for _, table in lrk.TABLES:
        for commit in (False, True):
            assert lrk.chunk_script(run, table, rows, commit) == old_rank_script(run, table, rows, commit).replace(in_list(KEYS), any_of(KEYS))
    p = db()
    lrk.main(["--run-id", run, "--rollback"])
    assert p.data == [f"BEGIN;\nDELETE FROM pub.station_rank WHERE run_id = '{run}';\nDELETE FROM pub_internal.station_rank_strict WHERE run_id = '{run}';\nCOMMIT;\n"]
    monkeypatch.setattr(lrk.sc, "load_notes", lambda path: {"stations": {"K/1": {}}})
    monkeypatch.setattr(lrk.station_series, "plan", lambda notes, files, read: [{"key": "K/1", "net": b""}])
    monkeypatch.setattr(lrk.station_rank, "plan", lambda stations: ({}, {}, {"areas": {}}))
    p = db(["1", "K/1\tTEPCO\t0\t0", "K/1", "", "", "0", "0"])
    assert lrk.main(["--run-id", run, "--apply"] + export) == 0
    tables = [t for _, t in lrk.TABLES]
    assert p.sql == ([build_info(run), roster_join(run), f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'"]
                     + [f"SELECT station_key FROM {t} WHERE run_id = '{run}'" for t in tables] + [f"SELECT count(*) FROM {t} WHERE run_id = '{run}'" for t in tables])


# ---- db/pub/load_station_roster.py ---------------------------------------------------------------------------------------------------------------
def old_roster_readback(run_id):
    tab = "chr(9)"
    station = (f"SELECT 'station' || {tab} || concat_ws({tab}, station_key, utility, name, coalesce(municipality, '\\N'), coalesce(municipality_code, '\\N'), coalesce(operating_capacity_mw::text, '\\N'),"
               f" coalesce(operating_capacity_source, '\\N'), rank_eligible_member::text, reverse_eligible::text) FROM pub.station WHERE run_id = '{run_id}' ORDER BY station_key COLLATE \"C\";\n")
    internal = (f"SELECT 'internal' || {tab} || concat_ws({tab}, station_key, coalesce(validation_tier, '\\N'), coalesce(layer, '\\N'), coalesce(series_basis, '\\N'),"
                f" coalesce(ineligible_reason, '\\N'), rank_eligible_strict::text, load_eligible::text, coalesce(radius_km::text, '\\N')) FROM pub_internal.station_internal WHERE run_id = '{run_id}'"
                " ORDER BY station_key COLLATE \"C\";\n")
    return station + internal


def old_roster_script(run_id, stations, internals, commit):
    sc_, ic_ = lro.STATION_COLUMNS, lro.INTERNAL_COLUMNS
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE st_in (station_key text PRIMARY KEY, utility text, name text, municipality text, municipality_code text, operating_capacity_mw real, operating_capacity_source text,"
        " rank_eligible_member boolean, reverse_eligible boolean) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE si_in (station_key text PRIMARY KEY, validation_tier text, layer text, series_basis text, ineligible_reason text,"
        " rank_eligible_strict boolean, load_eligible boolean, radius_km double precision) ON COMMIT DROP;\n"
        f"COPY st_in ({', '.join(sc_)}) FROM STDIN;\n" + lro.copy_block(stations, sc_) + "\\.\n"
        f"COPY si_in ({', '.join(ic_)}) FROM STDIN;\n" + lro.copy_block(internals, ic_) + "\\.\n"
        f"INSERT INTO pub.station (run_id, {', '.join(sc_)}) SELECT '{run_id}', {', '.join(sc_)} FROM st_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET utility = EXCLUDED.utility, name = EXCLUDED.name, municipality = EXCLUDED.municipality, municipality_code = EXCLUDED.municipality_code,"
        " operating_capacity_mw = EXCLUDED.operating_capacity_mw, operating_capacity_source = EXCLUDED.operating_capacity_source, rank_eligible_member = EXCLUDED.rank_eligible_member,"
        " reverse_eligible = EXCLUDED.reverse_eligible;\n"
        f"INSERT INTO pub_internal.station_internal (run_id, {', '.join(ic_)}) SELECT '{run_id}', {', '.join(ic_)} FROM si_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET validation_tier = EXCLUDED.validation_tier, layer = EXCLUDED.layer, series_basis = EXCLUDED.series_basis,"
        " ineligible_reason = EXCLUDED.ineligible_reason, rank_eligible_strict = EXCLUDED.rank_eligible_strict, load_eligible = EXCLUDED.load_eligible, radius_km = EXCLUDED.radius_km;\n"
        + old_roster_readback(run_id) + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_roster_statements_are_the_old_text(run, db):
    stations = [dict.fromkeys(lro.STATION_COLUMNS) | {"station_key": k, "utility": k.split("/")[0], "name": "it's a station", "operating_capacity_mw": 12.5, "rank_eligible_member": True,
                                                      "reverse_eligible": False} for k in KEYS]
    internals = [dict.fromkeys(lro.INTERNAL_COLUMNS) | {"station_key": k, "layer": "z1", "rank_eligible_strict": False, "load_eligible": True} for k in KEYS]
    assert lro.readback_sql(run) == old_roster_readback(run)
    for commit in (False, True):
        assert lro.sql_text(run, stations, internals, commit) == old_roster_script(run, stations, internals, commit)
    p = db(["1", "TEPCO", "K/1", ""])
    lro.run_state("pgdt_pub", run)
    lro.committed_lines("pgdt_pub", run)
    assert p.sql == [build_info(run), f"SELECT utility FROM pub.area WHERE run_id = '{run}' ORDER BY utility COLLATE \"C\"",
                     f"SELECT station_key FROM pub.station WHERE run_id = '{run}' ORDER BY station_key COLLATE \"C\"", old_roster_readback(run)]
    p = db(["0"] * len(lro.DEPENDENTS))
    lro.main(["--run-id", run, "--rollback"])
    assert p.sql == [f"SELECT count(*) FROM {s}.{t} WHERE run_id = '{run}'" for s, t in lro.DEPENDENTS]
    assert p.data == [f"BEGIN;\nDELETE FROM pub_internal.station_internal WHERE run_id = '{run}';\nDELETE FROM pub.station WHERE run_id = '{run}';\nCOMMIT;\n"]


# ---- db/pub/load_station_series.py ---------------------------------------------------------------------------------------------------------------
def old_series_script(run_id, rows, commit):
    block = "".join("\t".join((r["key"], lse.hex_field(r["net"]), lse.hex_field(r["gross"]), lse.hex_field(r["pv"]), r["md5"],
                               lro.format_real(r["mean_net"]), lro.format_real(r["mean_pv"]))) + "\n" for r in rows)
    quoted = ", ".join("'" + r["key"].replace("'", "''") + "'" for r in rows)
    stored = ("SELECT 'stored' || chr(9) || s.station_key || chr(9) || md5(s.net || s.gross || s.pv) || chr(9) || m.mean_net_mw || chr(9) || m.mean_pv_mw FROM pub.station_series s\n"
              f" JOIN pub.station_mean m ON m.run_id = s.run_id AND m.station_key = s.station_key WHERE s.run_id = '{run_id}' AND s.station_key IN ({quoted}) ORDER BY s.station_key COLLATE \"C\";\n")
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE ss_in (station_key text PRIMARY KEY, net bytea, gross bytea, pv bytea, md5 text, mean_net real, mean_pv real) ON COMMIT DROP;\n"
        "COPY ss_in (station_key, net, gross, pv, md5, mean_net, mean_pv) FROM STDIN;\n" + block + "\\.\n"
        f"INSERT INTO pub.station_series (run_id, station_key, net, gross, pv) SELECT '{run_id}', station_key, net, gross, pv FROM ss_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET net = EXCLUDED.net, gross = EXCLUDED.gross, pv = EXCLUDED.pv;\n"
        f"INSERT INTO pub.station_mean (run_id, station_key, mean_net_mw, mean_pv_mw) SELECT '{run_id}', station_key, mean_net, mean_pv FROM ss_in\n"
        " ON CONFLICT (run_id, station_key) DO UPDATE SET mean_net_mw = EXCLUDED.mean_net_mw, mean_pv_mw = EXCLUDED.mean_pv_mw;\n"
        "DO $check$ DECLARE bad text; BEGIN\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM ss_in i\n"
        f"   LEFT JOIN pub.station_series s ON s.run_id = '{run_id}' AND s.station_key = i.station_key\n"
        f"   LEFT JOIN pub.station_mean m ON m.run_id = '{run_id}' AND m.station_key = i.station_key\n"
        "   WHERE s.station_key IS NULL OR m.station_key IS NULL OR md5(s.net || s.gross || s.pv) <> i.md5;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'read-back differs from the files for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM ss_in;\n" + stored + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_series_statements_are_the_old_text_with_the_station_keys_as_an_array(run, db, export, monkeypatch):
    rows = [{"key": k, "net": b"\x01\x02", "gross": b"\x03", "pv": b"\x04", "md5": "ab" * 16, "mean_net": 1.5, "mean_pv": 0.25} for k in KEYS]
    for commit in (False, True):
        assert lse.chunk_script(run, rows, commit) == old_series_script(run, rows, commit).replace(in_list(KEYS), any_of(KEYS))
    p = db(["0"] * len(lse.LATER))
    lse.main(["--run-id", run, "--rollback"])
    assert p.sql == [f"SELECT count(*) FROM {s}.{t} WHERE run_id = '{run}'" for s, t in lse.LATER]
    assert p.data == [f"BEGIN;\nDELETE FROM pub.station_mean WHERE run_id = '{run}';\nDELETE FROM pub.station_series WHERE run_id = '{run}';\nCOMMIT;\n"]
    monkeypatch.setattr(lse.sc, "load_notes", lambda path: {"stations": {}})
    monkeypatch.setattr(lse.station_series, "plan", lambda notes, files, read: [])
    p = db(["1", "", "", "0", "0"])
    assert lse.main(["--run-id", run, "--apply"] + export) == 0
    assert p.sql == [build_info(run), f"SELECT station_key FROM pub.station WHERE run_id = '{run}'", f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'",
                     f"SELECT count(*) FROM pub.station_series WHERE run_id = '{run}'", f"SELECT count(*) FROM pub.station_mean WHERE run_id = '{run}'"]


# ---- db/pub/load_station_typical.py --------------------------------------------------------------------------------------------------------------
def old_typical_script(run_id, rows, commit):
    flat = [{"station_key": r["key"], "month": r["month"], "daytype": r["daytype"], "net": lty.array_text(r["net"]), "gross": lty.array_text(r["gross"]), "pv": lty.array_text(r["pv"])}
            for r in rows]
    columns = ("station_key", "month", "daytype", "net", "gross", "pv")
    quoted = ", ".join("'" + k.replace("'", "''") + "'" for k in sorted({r["key"] for r in rows}))
    stored = ("SELECT 'stored' || chr(9) || station_key || chr(9) || month || chr(9) || daytype || chr(9) || net::text || chr(9) || gross::text || chr(9) || pv::text\n"
              f" FROM pub.station_typical WHERE run_id = '{run_id}' AND station_key IN ({quoted}) ORDER BY station_key COLLATE \"C\", month, daytype;\n")
    return (
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE ty_in (station_key text, month smallint, daytype text, net real[], gross real[], pv real[], PRIMARY KEY (station_key, month, daytype)) ON COMMIT DROP;\n"
        f"COPY ty_in ({', '.join(columns)}) FROM STDIN;\n" + lro.copy_block(flat, columns) + "\\.\n"
        f"INSERT INTO pub.station_typical (run_id, {', '.join(columns)}) SELECT '{run_id}', {', '.join(columns)} FROM ty_in\n"
        " ON CONFLICT (run_id, station_key, month, daytype) DO UPDATE SET net = EXCLUDED.net, gross = EXCLUDED.gross, pv = EXCLUDED.pv;\n"
        "DO $check$ DECLARE bad text; BEGIN\n"
        "  SELECT string_agg(i.station_key || '/' || i.month || '/' || i.daytype, ', ') INTO bad FROM ty_in i\n"
        f"   LEFT JOIN pub.station_typical t ON t.run_id = '{run_id}' AND t.station_key = i.station_key AND t.month = i.month AND t.daytype = i.daytype\n"
        "   WHERE t.station_key IS NULL OR t.net <> i.net OR t.gross <> i.gross OR t.pv <> i.pv;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM ty_in;\n" + stored + ending(commit))


@pytest.mark.parametrize("run", PUB_RUNS)
def test_the_typical_day_statements_are_the_old_text_with_the_station_keys_as_an_array(run, db, export, monkeypatch):
    rows = [{"key": k, "month": m, "daytype": d, "net": [0.5] * 24, "gross": [1.0] * 24, "pv": [0.0] * 24} for k in KEYS for m in (4, 5) for d in ("weekday", "weekend")]
    for commit in (False, True):
        assert lty.chunk_script(run, [], commit, rows=rows) == old_typical_script(run, rows, commit).replace(in_list(KEYS), any_of(KEYS))
    p = db()
    lty.main(["--run-id", run, "--rollback"])
    assert p.data == [f"BEGIN;\nDELETE FROM pub.station_typical WHERE run_id = '{run}';\nCOMMIT;\n"]
    monkeypatch.setattr(lty.sc, "load_notes", lambda path: {"stations": {"K/1": {}}})
    monkeypatch.setattr(lty.sc, "typical_keys", lambda notes: ["K/1"])
    monkeypatch.setattr(lty.station_series, "plan", lambda notes, files, read: [{"key": "K/1"}])
    monkeypatch.setattr(lty.station_typical, "rows", lambda part: [])
    want = f"loaded\t{lty.ROWS_PER_STATION}\n"
    p = db(["1", "K/1", "K/1", "", str(lty.ROWS_PER_STATION)], scripts=[want, want])
    assert lty.main(["--run-id", run, "--apply"] + export) == 0
    assert p.sql == [build_info(run), f"SELECT station_key FROM pub.station WHERE run_id = '{run}'", f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'",
                     f"SELECT DISTINCT station_key FROM pub.station_typical WHERE run_id = '{run}'", f"SELECT count(*) FROM pub.station_typical WHERE run_id = '{run}'"]


def test_a_station_key_with_an_apostrophe_or_a_backslash_is_one_bound_array_now():
    """The old read-back doubled the apostrophe by hand and left a backslash alone; bound, the keys are one array literal the server reads back as the keys."""
    keys = ["K/it's", "K\\1"]
    assert lse.stored_sql("r1", keys).endswith(f"AND s.station_key = ANY({bind('%s', [keys])}) ORDER BY s.station_key COLLATE \"C\";\n")
    assert "K/it''s" in bind("%s", [keys]) and bind("%s", [keys]).count("'") == 4                  # the opening and closing quote and one doubled apostrophe: a single literal
