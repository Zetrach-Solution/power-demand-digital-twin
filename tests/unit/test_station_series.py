"""The series of the register stations as the publication database stores them (dt/publish/station_series.py) and the loader (db/pub/load_station_series.py).
The SQL, including the check inside the database, is run on a real Postgres by PGDT_state/platform/series_rehearse.py; here the database is a recorder."""
import hashlib
import json
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_station_series as loader  # noqa: E402

from dt.db import bind  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_series as ss  # noqa: E402


def t(en):
    return {"en": en, "ja": en}


NOTES = {"stations": {
    "TEPCO/t1": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e1"], "station_name": "Tokyo A", "tier_code": "T1_measured"},
    "TEPCO/t2": {"tier": t("x"), "series": "own", "flag": None, "engine_ids": ["e3"], "station_name": "Tokyo B", "tier_code": "T3_proxy"},
    "KANSAI/k1": {"tier": t("y"), "series": "shared", "flag": t("norm2 key collision"), "engine_ids": ["e2"], "shared_with_count": 1, "shared_with": ["Beta"], "station_name": "Alpha"},
    "KANSAI/k2": {"tier": t("y"), "series": "not_available", "flag": t("norm2 key collision"), "engine_ids": ["e2"], "station_name": "Beta"},
    "KANSAI/k3": {"tier": t("y"), "series": "own", "flag": None, "engine_ids": ["a", "b"]},
}}


def block(base):
    """A station file: net, gross, pv, each a ramp of 8,760 float16 values."""
    ramp = np.arange(he.HOURS, dtype=np.float64) / 100.0
    return np.stack([ramp + base, ramp + 2 * base, ramp * 0 + base / 10]).astype("<f2").tobytes()


FILES = {he.station_path("TEPCO", "e1"): block(1.0), he.station_path("TEPCO", "e3"): block(2.0), he.station_path("KANSAI", "e2"): block(3.0)}
MANIFEST = {n: {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)} for n, b in FILES.items()}


def fetch(path):
    return FILES[path]


def test_a_row_exists_exactly_where_the_card_draws_a_line_in_byte_order_of_the_key():
    rows = ss.plan(NOTES, MANIFEST, fetch)
    assert [r["key"] for r in rows] == ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"]              # k2 (not available) and k3 (two series, never summed) have none
    assert [r["key"] for r in ss.plan(NOTES, MANIFEST, fetch)] == [r["key"] for r in rows]


def test_the_three_runs_are_the_file_split_into_17520_bytes_each_and_the_means_are_of_the_float16_values():
    row = next(r for r in ss.plan(NOTES, MANIFEST, fetch) if r["key"] == "TEPCO/t1")
    data = FILES[he.station_path("TEPCO", "e1")]
    assert (row["net"], row["gross"], row["pv"]) == (data[:17520], data[17520:35040], data[35040:]) and len(row["net"]) == 17520
    assert row["md5"] == hashlib.md5(data).hexdigest()
    assert row["mean_net"] == float(np.float32(np.frombuffer(row["net"], dtype="<f2").astype(np.float64).mean()))
    assert abs(row["mean_pv"] - 0.1) < 1e-3


def test_a_file_the_manifest_does_not_list_or_that_does_not_match_it_or_is_not_finite_stops():
    with pytest.raises(SystemExit, match="not in the export's manifest"):
        ss.plan(NOTES, {}, fetch)
    with pytest.raises(SystemExit, match="does not match the manifest sha256"):
        ss.plan(NOTES, {n: {**e, "sha256": "0" * 64} for n, e in MANIFEST.items()}, fetch)
    with pytest.raises(SystemExit, match="bytes, expected"):
        ss.plan(NOTES, MANIFEST, lambda p: FILES[p][:-2])
    bad = bytearray(FILES[he.station_path("TEPCO", "e1")])
    bad[0:2] = np.array([np.inf], dtype="<f2").tobytes()
    manifest = {**MANIFEST, he.station_path("TEPCO", "e1"): {"sha256": hashlib.sha256(bytes(bad)).hexdigest(), "bytes": len(bad)}}
    with pytest.raises(SystemExit, match="not finite"):
        ss.plan(NOTES, manifest, lambda p: bytes(bad) if p == he.station_path("TEPCO", "e1") else FILES[p])


# ---- the loader ---------------------------------------------------------------------------------------------------------------------------------
class Db:
    def __init__(self, build=True, roster=None, stray=(), later=0, tamper=None, after_commit_only=False):
        self.build, self.stray, self.later, self.sent, self.tamper = build, list(stray), later, [], tamper or {}
        self.after_commit_only = after_commit_only
        self.roster = list(NOTES["stations"]) if roster is None else list(roster)

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        self.sent.append((sql, data))
        if sql is not None:
            if "FROM metadata.build_info" in sql:
                return "1\n" if self.build else "0\n"
            if "FROM pub.station WHERE" in sql:
                return "\n".join(self.roster) + "\n"
            if "FROM pub.station_series WHERE" in sql and "count" not in sql:
                return "\n".join(self.stray) + "\n"
            if sql.startswith("SELECT count(*) FROM pub.station_series") or sql.startswith("SELECT count(*) FROM pub.station_mean"):
                return "3\n"
            if sql.startswith("SELECT count(*)"):
                return f"{self.later}\n"
        return "loaded\t" + str(self.rows_in(data)) + "\n" + self.stored(data)

    def stored(self, data):
        """The read-back lines of the keys in the COPY block: the plan's md5 and means, with any value a test tampered with."""
        text = data.decode("utf-8")
        if "FROM STDIN;" not in text:
            return ""
        block = text.split("FROM STDIN;" + chr(10), 1)[1].split(chr(92) + "." + chr(10), 1)[0]
        tamper = self.tamper if text.rstrip().endswith("COMMIT;") or not self.after_commit_only else {}
        out = ""
        for line in [x for x in block.split(chr(10)) if x]:
            key, net, gross, pv, _md5, mean_net, mean_pv = line.split(chr(9))
            # what the tables would hold for what was SENT: the md5 of the three runs as the database computes it (from the bytes in the block, not from the md5 column the
            # loader sent), and the two means as the block gave them
            stored_md5 = hashlib.md5(b"".join(bytes.fromhex(f[3:]) for f in (net, gross, pv))).hexdigest()
            out += chr(9).join(("stored", key, stored_md5, str(tamper.get((key, "mean_net"), mean_net)), str(tamper.get((key, "mean_pv"), mean_pv)))) + chr(10)
        return out

    @staticmethod
    def rows_in(data):
        text = data.decode("utf-8")
        body = text.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0] if "FROM STDIN;" in text else ""
        return len([line for line in body.split("\n") if line])

    def scripts(self):
        return [d.decode("utf-8") for _, d in self.sent if d is not None]


@pytest.fixture
def export(tmp_path, monkeypatch):
    (tmp_path / "TEPCO").mkdir()
    folder = tmp_path / "exp"
    for path, data in FILES.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    notes = tmp_path / "tier_notes.json"
    notes.write_text(json.dumps(NOTES), encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"tier_notes_sha256": hashlib.sha256(notes.read_bytes()).hexdigest(), "files": MANIFEST}), encoding="utf-8")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(loader.sc, "load_notes", lambda path: NOTES)
    return ["--run-id", "r1", "--export", str(folder), "--tier-notes", str(notes)]


def test_the_dry_run_rehearses_the_first_and_last_chunk_and_rolls_both_back(export, monkeypatch, capsys):
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "2"]) == 0
    first, last = db.scripts()
    assert first.rstrip().endswith("ROLLBACK;") and last.rstrip().endswith("ROLLBACK;") and Db.rows_in(first.encode()) == 2 and Db.rows_in(last.encode()) == 1
    out = capsys.readouterr().out
    assert "3 stations drawn of 5, 2 chunks" in out and "dry run: nothing was written" in out


def test_the_apply_commits_every_chunk_and_each_chunk_checks_itself_inside_the_database(export, monkeypatch, capsys):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "2", "--apply"]) == 0
    committed = [s for s in db.scripts() if s.rstrip().endswith("COMMIT;")]
    assert len(committed) == 2 and all("md5(s.net || s.gross || s.pv) <> i.md5" in s and "RAISE EXCEPTION" in s for s in committed)
    assert "committed 3 series and 3 means" in capsys.readouterr().out


def test_values_are_hex_in_a_copy_block_and_never_sql_text():
    rows = ss.plan(NOTES, MANIFEST, fetch)
    script = loader.chunk_script("r1", rows[:1], commit=False)
    line = script.split("FROM STDIN;\n")[1].split("\\.\n")[0].rstrip("\n").split("\t")
    assert line[0] == "KANSAI/k1" and line[1].startswith("\\\\x") and len(line[1]) == 2 + 1 + 2 * 17520 and line[4] == rows[0]["md5"]
    assert "\\\\x" not in script.split("\\.\n")[1]                                                    # nothing after the COPY block carries data


@pytest.mark.parametrize("kwargs, message", [({"build": False}, "metadata.build_info"), ({"roster": ["TEPCO/t1"]}, "load the roster first"),
                                             ({"stray": ["Z/9"]}, "not in the plan")])
def test_a_missing_build_record_a_different_roster_or_a_stray_series_stops_it_before_any_write(export, monkeypatch, kwargs, message):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--apply"])
    assert not db.scripts()


def test_tier_notes_other_than_the_ones_the_export_was_built_with_are_refused(export, tmp_path, monkeypatch):
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    with pytest.raises(SystemExit, match="sha256 differs"):
        loader.main(export[:4] + ["--tier-notes", str(other)])


def test_writing_modes_need_the_opt_in_the_container_name_and_a_strict_run_id_and_a_sane_chunk(export, monkeypatch):
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(export + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(export + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + export[2:])
    for chunk in ("0", "2001", "-1"):
        with pytest.raises(SystemExit, match="--chunk"):
            loader.main(export + ["--chunk", chunk])


def test_the_rollback_removes_series_and_means_but_is_refused_while_later_tables_hold_rows(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    busy = Db(later=4)
    monkeypatch.setattr(apply_pub, "psql", busy)
    with pytest.raises(SystemExit, match="later tables hold rows"):
        loader.main(["--run-id", "r1", "--rollback"])
    assert not busy.scripts()
    free = Db(later=0)
    monkeypatch.setattr(apply_pub, "psql", free)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = free.scripts()
    assert script.startswith("BEGIN;") and script.rstrip().endswith("COMMIT;") and "DELETE FROM pub.station_series WHERE run_id = 'r1'" in script


@pytest.mark.parametrize("field", ["mean_net", "mean_pv"])
def test_a_stored_mean_that_differs_from_the_files_stops_the_dry_run_and_names_the_chunks_when_it_follows_a_commit(export, monkeypatch, field):
    tamper = {("KANSAI/k1", field): 1.01}
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper))
    with pytest.raises(SystemExit, match="read back something other than the files for 1 stations, first 'KANSAI/k1'"):
        loader.main(export + ["--chunk", "2"])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper, after_commit_only=True))
    with pytest.raises(SystemExit, match="(?s)chunk 1 COMMITTED.*Chunks 1 to 1 are committed.*--rollback"):
        loader.main(export + ["--chunk", "2", "--apply"])


def test_a_stored_md5_that_differs_or_a_station_missing_from_the_read_back_is_caught():
    rows = ss.plan(NOTES, MANIFEST, fetch)
    tab = chr(9)
    good = "".join(tab.join(("stored", r["key"], r["md5"], str(r["mean_net"]), str(r["mean_pv"]))) + chr(10) for r in rows)
    assert loader.mismatches(rows, good) == []
    assert loader.mismatches(rows, good.replace(rows[0]["md5"], "0" * 32)) == [rows[0]["key"]]
    assert loader.mismatches(rows, "".join(good.splitlines(True)[1:])) == [rows[0]["key"]]
