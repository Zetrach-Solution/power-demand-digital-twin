"""The typical days of the register stations (dt/publish/station_typical.py) and their loader (db/pub/load_station_typical.py).
The SQL, including the check inside the database, is run on a real Postgres by PGDT_state/platform/typical_rehearse.py; here the database is a recorder."""
import datetime
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import load_station_typical as loader  # noqa: E402
from test_station_series import FILES, MANIFEST, NOTES, export  # noqa: E402,F401  (the fake export fixture)

from dt.db import bind  # noqa: E402
from dt.publish import hourly_export as he  # noqa: E402
from dt.publish import station_series as ss  # noqa: E402
from dt.publish import station_typical as st  # noqa: E402

START = datetime.datetime(he.FISCAL_YEAR, 4, 1)


def run_of(values):
    return np.asarray(values, dtype="<f2").tobytes()


def one_station(net, gross=None, pv=None):
    zero = np.zeros(he.HOURS)
    return {"key": "T/1", "net": run_of(net), "gross": run_of(zero if gross is None else gross), "pv": run_of(zero if pv is None else pv)}


def cell(rows, month, daytype):
    return next(r for r in rows if r["month"] == month and r["daytype"] == daytype)


def test_a_station_has_24_rows_from_april_to_march_weekday_then_weekend():
    rows = st.rows([one_station(np.zeros(he.HOURS))])
    assert len(rows) == 24 and [(r["month"], r["daytype"]) for r in rows][:4] == [(4, "weekday"), (4, "weekend"), (5, "weekday"), (5, "weekend")]
    assert [r["month"] for r in rows][-2:] == [3, 3] and all(len(r[v]) == 24 for r in rows for v in ("net", "gross", "pv"))


def test_the_hour_of_day_is_the_position_the_day_type_follows_saturday_and_sunday_and_the_month_is_the_calendar_month():
    hours = [START + datetime.timedelta(hours=h) for h in range(he.HOURS)]
    by_hour = [t.hour for t in hours]
    rows = st.rows([one_station(by_hour)])
    assert all(cell(rows, m, d)["net"] == [float(i) for i in range(24)] for m in range(1, 13) for d in st.DAYTYPES)         # every cell's mean of hour h is h
    weekend = [1.0 if t.weekday() >= 5 else 0.0 for t in hours]
    rows = st.rows([one_station(np.zeros(he.HOURS), gross=weekend)])
    assert all(set(cell(rows, m, "weekday")["gross"]) == {0.0} and set(cell(rows, m, "weekend")["gross"]) == {1.0} for m in range(1, 13))
    month = [float(t.month) for t in hours]
    rows = st.rows([one_station(np.zeros(he.HOURS), pv=month)])
    assert all(set(cell(rows, m, d)["pv"]) == {float(m)} for m in range(1, 13) for d in st.DAYTYPES)


def test_the_means_are_over_the_stored_float16_values_and_the_weighted_cells_add_back_to_the_series():
    rng = np.random.default_rng(7)
    series = rng.uniform(-30, 30, he.HOURS).astype("<f2")
    rows = st.rows([one_station(series)])
    cal = np.array(he._hour_calendar())
    flat = cal[:, 0] * 48 + cal[:, 1] * 24 + cal[:, 2]
    counts = np.bincount(flat, minlength=576)
    total = sum(counts[(m_idx * 2 + d) * 24 + h] * cell(rows, st.calendar_month(m_idx), st.DAYTYPES[d])["net"][h] for m_idx in range(12) for d in range(2) for h in range(24))
    assert abs(total - float(series.astype(np.float64).sum())) < 0.05                       # float32 means: the weighted sum equals the series total to float32 rounding


def test_a_value_that_is_not_finite_stops():
    bad = np.zeros(he.HOURS)
    bad[0] = np.float64(1e30)                       # cast to float16 is inf in the run; the typical day of that cell is then not finite
    with pytest.raises(SystemExit, match="not finite"):
        st.rows([one_station(bad)])


# ---- the loader ---------------------------------------------------------------------------------------------------------------------------------
class Db:
    def __init__(self, build=True, roster=None, series=None, stray=(), count=None, tamper=None, after_commit_only=False):
        self.tamper, self.after_commit_only = tamper or {}, after_commit_only
        self.build, self.stray, self.scripts = build, list(stray), []
        self.roster = list(NOTES["stations"]) if roster is None else list(roster)
        self.series = ["KANSAI/k1", "TEPCO/t1", "TEPCO/t2"] if series is None else list(series)
        self.count = count

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        if data is not None:
            self.scripts.append(data.decode("utf-8"))
            text = data.decode("utf-8")
            body = text.split("FROM STDIN;\n", 1)[1].split("\\.\n", 1)[0] if "FROM STDIN;" in text else ""
            lines = [x for x in body.split("\n") if x]
            return "loaded\t" + str(len(lines)) + "\n" + self.stored(lines, committed=text.rstrip().endswith("COMMIT;"))
        if "FROM metadata.build_info" in sql:
            return "1\n" if self.build else "0\n"
        if "SELECT station_key FROM pub.station WHERE" in sql:
            return "\n".join(self.roster) + "\n"
        if "SELECT station_key FROM pub.station_series" in sql:
            return "\n".join(self.series) + "\n"
        if "DISTINCT station_key FROM pub.station_typical" in sql:
            return "\n".join(self.stray) + "\n"
        if "count(*) FROM pub.station_typical" in sql:
            return f"{72 if self.count is None else self.count}\n"
        raise AssertionError(sql)

    def stored(self, lines, committed):
        """What the table would hold: exactly the rows of the COPY block that was sent (so a fault in what is sent shows in the read-back), then a tamper if the test asks for one."""
        out = ""
        for line in lines:
            key, month, daytype, net, gross, pv = line.split("\t")
            cells = {"net": net, "gross": gross, "pv": pv}
            if committed or not self.after_commit_only:
                for (k, m, d, v), text in self.tamper.items():
                    if (k, m, d) == (key, int(month), daytype):
                        cells[v] = text
            out += "\t".join(("stored", key, month, daytype, cells["net"], cells["gross"], cells["pv"])) + "\n"
        return out


def test_the_dry_run_rehearses_the_first_and_last_chunk_and_rolls_both_back(export, monkeypatch, capsys):  # noqa: F811
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "2"]) == 0
    first, last = db.scripts
    assert first.rstrip().endswith("ROLLBACK;") and last.rstrip().endswith("ROLLBACK;")
    out = capsys.readouterr().out
    assert "3 stations, 72 rows, 2 chunks" in out and "dry run: nothing was written" in out


def test_the_apply_commits_each_chunk_with_the_check_inside_the_database_and_counts_the_rows(export, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(export + ["--chunk", "2", "--apply"]) == 0
    committed = [s for s in db.scripts if s.rstrip().endswith("COMMIT;")]
    assert len(committed) == 2 and all("t.net <> i.net" in s and "RAISE EXCEPTION" in s for s in committed)
    assert "committed 72 typical-day rows" in capsys.readouterr().out
    monkeypatch.setattr(apply_pub, "psql", Db(count=71))
    with pytest.raises(SystemExit, match="COMMITTED, but"):
        loader.main(export + ["--chunk", "2", "--apply"])


def test_the_script_sends_arrays_as_copy_text_in_the_shortest_float32_form(export):  # noqa: F811
    rows = ss.plan(NOTES, MANIFEST, lambda p: FILES[p])
    script = loader.chunk_script("r1", rows[:1], commit=False)
    lines = script.split("FROM STDIN;\n")[1].split("\\.\n")[0].splitlines()
    assert len(lines) == 24
    key, month, daytype, net, gross, pv = lines[0].split("\t")
    assert (key, month, daytype) == ("KANSAI/k1", "4", "weekday") and net.startswith("{") and net.endswith("}") and len(net.strip("{}").split(",")) == 24


@pytest.mark.parametrize("kwargs, message", [({"build": False}, "metadata.build_info"), ({"roster": ["TEPCO/t1"]}, "load the roster first"),
                                             ({"series": ["TEPCO/t1"]}, "load the series first"), ({"stray": ["Z/9"]}, "not in the plan")])
def test_a_missing_build_record_roster_or_series_or_a_stray_station_stops_before_any_write(export, monkeypatch, kwargs, message):  # noqa: F811
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(export + ["--apply"])
    assert not db.scripts


def test_stations_with_a_series_must_be_the_stations_the_card_gives_a_typical_block(export, monkeypatch):  # noqa: F811
    monkeypatch.setattr(loader.sc, "typical_keys", lambda notes: ["TEPCO/t1"])
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="typical_keys"):
        loader.main(export)


def test_tier_notes_other_than_the_exports_are_refused_and_the_guards_hold(export, tmp_path, monkeypatch):  # noqa: F811
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    with pytest.raises(SystemExit, match="sha256 differs"):
        loader.main(export[:4] + ["--tier-notes", str(other)])
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(export + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(export + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --"):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run] + export[2:])
    for chunk in ("0", "1001"):
        with pytest.raises(SystemExit, match="--chunk"):
            loader.main(export + ["--chunk", chunk])


def test_the_rollback_removes_the_runs_typical_days(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = db.scripts
    assert script.startswith("BEGIN;") and "DELETE FROM pub.station_typical WHERE run_id = 'r1'" in script and script.rstrip().endswith("COMMIT;")


def test_a_swap_of_net_and_gross_in_what_is_sent_stops_the_load_in_the_rehearsal(export, monkeypatch):  # noqa: F811
    real = loader.roster_loader.copy_block
    monkeypatch.setattr(loader.roster_loader, "copy_block", lambda rows, cols: real([{**r, "net": r["gross"], "gross": r["net"]} if "net" in r else r for r in rows], cols))
    monkeypatch.setattr(apply_pub, "psql", Db())
    with pytest.raises(SystemExit, match="read back something other than the files for .* rows"):
        loader.main(export + ["--chunk", "2"])


@pytest.mark.parametrize("variable", ["net", "gross", "pv"])
def test_a_stored_array_that_differs_stops_the_rehearsal_and_after_a_commit_names_the_chunks(export, monkeypatch, variable):  # noqa: F811
    tamper = {("KANSAI/k1", 4, "weekday", variable): "{" + ",".join(["1.5"] * 24) + "}"}
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper))
    with pytest.raises(SystemExit, match="rehearsal read back something other than the files for 1 rows, first 'KANSAI/k1/4/weekday'"):
        loader.main(export + ["--chunk", "2"])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(apply_pub, "psql", Db(tamper=tamper, after_commit_only=True))
    with pytest.raises(SystemExit, match="(?s)chunk 1 COMMITTED.*Chunks 1 to 1 are committed.*--rollback"):
        loader.main(export + ["--chunk", "2", "--apply"])


def test_a_row_missing_from_the_read_back_or_an_array_one_bit_off_is_caught():
    rows = st.rows([one_station(np.arange(he.HOURS) % 7)])
    tab = chr(9)

    def lines(edit=None):
        return "".join(tab.join(("stored", r["key"], str(r["month"]), r["daytype"], *[loader.array_text(edit(r, v) if edit else r[v]) for v in ("net", "gross", "pv")])) + chr(10) for r in rows)
    assert loader.mismatches(rows, lines()) == []
    assert loader.mismatches(rows, "".join(lines().splitlines(True)[1:])) == ["T/1/4/weekday"]
    nudged = lambda r, v: [float(np.nextafter(np.float32(x), np.float32(1e9))) for x in r[v]] if (r["month"], r["daytype"], v) == (4, "weekday", "net") else r[v]  # noqa: E731
    assert loader.mismatches(rows, lines(nudged)) == ["T/1/4/weekday"]
