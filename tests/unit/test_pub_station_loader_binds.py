"""The station loaders of db/pub bind their run ids and station keys (#345, slice 4 of docs/proposals/2026-12-15_db_client_psycopg.md, second part): level 1 of
the plan's proof, as tests/unit/test_pub_loader_binds.py is for the first part.

For every statement the second part converted, the text sent (dt.db.bind, as apply_pub.psql binds) is compared with the text the old code built by interpolation, for
recorded-looking run ids and station keys. The old builders are copied below from the code before the change (`old_...`). Where the text changes on purpose, the test names
the change: a hand-joined or hand-quoted `IN ('a', 'b')` list is now `= ANY('{a,b}')` (the findings' keys and definitions, the headroom map's definition names, the
station keys of the headroom, rank and series read-backs and of the headroom chunk's DELETE). Those statements are the ones the pull request lists for the Lead's
level-2 and level-3 proof. The series' rollback also deletes the run's typical days since dbt writes them (#1569); the service areas (#1580) and the frames (#1591)
are dbt's. No database."""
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
import load_headroom as lh  # noqa: E402
import load_station_rank as lrk  # noqa: E402
import load_station_series as lse  # noqa: E402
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
    block = apply_pub.copy_block([{"key": k, "body": lf.as_json(bodies[k])} for k in lf.KEYS], ("key", "body"))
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


# ---- db/pub/load_station_series.py ---------------------------------------------------------------------------------------------------------------
def old_series_script(run_id, rows, commit):
    block = "".join("\t".join((r["key"], lse.hex_field(r["net"]), lse.hex_field(r["gross"]), lse.hex_field(r["pv"]), r["md5"],
                               apply_pub.format_real(r["mean_net"]), apply_pub.format_real(r["mean_pv"]))) + "\n" for r in rows)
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
    assert ("pub", "station_typical") not in lse.LATER                     # dbt's pub_station_typical has no DELETE: the series' rollback removes the typical days first
    assert p.data == [f"BEGIN;\nDELETE FROM pub.station_typical WHERE run_id = '{run}';\nDELETE FROM pub.station_mean WHERE run_id = '{run}';\n"
                      f"DELETE FROM pub.station_series WHERE run_id = '{run}';\nCOMMIT;\n"]
    monkeypatch.setattr(lse.sc, "load_notes", lambda path: {"stations": {}})
    monkeypatch.setattr(lse.station_series, "plan", lambda notes, files, read: [])
    p = db(["1", "", "", "0", "0"])
    assert lse.main(["--run-id", run, "--apply"] + export) == 0
    assert p.sql == [build_info(run), f"SELECT station_key FROM pub.station WHERE run_id = '{run}'", f"SELECT station_key FROM pub.station_series WHERE run_id = '{run}'",
                     f"SELECT count(*) FROM pub.station_series WHERE run_id = '{run}'", f"SELECT count(*) FROM pub.station_mean WHERE run_id = '{run}'"]


def test_a_station_key_with_an_apostrophe_or_a_backslash_is_one_bound_array_now():
    """The old read-back doubled the apostrophe by hand and left a backslash alone; bound, the keys are one array literal the server reads back as the keys."""
    keys = ["K/it's", "K\\1"]
    assert lse.stored_sql("r1", keys).endswith(f"AND s.station_key = ANY({bind('%s', [keys])}) ORDER BY s.station_key COLLATE \"C\";\n")
    assert "K/it''s" in bind("%s", [keys]) and bind("%s", [keys]).count("'") == 4                  # the opening and closing quote and one doubled apostrophe: a single literal
