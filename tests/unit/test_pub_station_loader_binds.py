"""The station loaders of db/pub bind their run ids and station keys (#345, slice 4 of docs/proposals/2026-12-15_db_client_psycopg.md, second part): level 1 of
the plan's proof, as tests/unit/test_pub_loader_binds.py is for the first part.

For every statement the second part converted, the text sent (dt.db.bind, as apply_pub.psql binds) is compared with the text the old code built by interpolation, for
recorded-looking run ids and station keys. The old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names
the change: a hand-joined or hand-quoted `IN ('a', 'b')` list is now `= ANY('{a,b}')` (the headroom map's definition names, the
station keys of the headroom read-back and of the headroom chunk's DELETE). Those statements are the ones the pull request lists for the Lead's
level-2 and level-3 proof. The series, the means, the typical days, the ranks, the service areas, the frames and the findings are dbt's (#1613, #1569, #1598,
#1580, #1591, #1605): their loaders and their sections here are retired. No database."""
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
import load_headroom as lh  # noqa: E402
from test_pub_loader_binds import PUB_RUNS, Pub, any_of, in_list  # noqa: E402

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


def ending(commit):
    return "COMMIT;\n" if commit else "ROLLBACK;\n"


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
