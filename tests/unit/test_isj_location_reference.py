"""dt/ingest/isj_location_reference.py (#2075): the parse on a synthetic two-prefecture edition, the load through dlt on its duckdb destination in
tmp_path (both tables replaced through staging copies, the frozen schema), and the fetch against a fake client, 47 files or none, never a held
edition again. No server, no network."""

import csv
import io
import json
import zipfile
from decimal import Decimal

import dlt
import duckdb
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed

from dt.ingest import isj_location_reference as isj

HEADER = ["pref", "city", "oaza", "a", "b", "c", "d", "e", "lat", "lon"]


def _zip(rows, ed="24.0a", pref=1):
    buf = io.StringIO()
    csv.writer(buf).writerows([HEADER, *rows])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(f"{pref:02d}000-{ed}.csv", buf.getvalue().encode("cp932"))
    return out.getvalue()


def _row(pref, city, oaza, lat, lon):
    return [pref, city, oaza, "", "", "", "", "", lat, lon]


KITA = [
    _row("Kita-ken", "Aoba-shi", "Chuo", "35.1", "139.2"),
    _row("Kita-ken", "Aoba-shi", "Chuo", "35.3", "139.4"),
    _row("Kita-ken", "Aoba-shi", "O'Hara", "35.5", "139.5"),
    _row("Kita-ken", "Aoba-shi", "North", "50.0", "139.5"),  # out of bounds: left out
    ["Kita-ken", "Aoba-shi", "Short"],  # a short row: left out
    _row("Kita-ken", "Aoba-shi", "Bad", "x", "139.0"),  # an unreadable latitude: left out
]
MINAMI = [_row("Minami-ken", "Naka-ku", "Ichome", "33.0", "131.0")]


def test_two_prefectures_give_the_hand_computed_chome_and_municipality_points(tmp_path):
    chome, city = isj.parse(_zip(KITA))
    assert chome == [
        ("Kita-ken", "Aoba-shi", "Chuo", Decimal("35.200000"), Decimal("139.300000"), 2),
        ("Kita-ken", "Aoba-shi", "O'Hara", Decimal("35.500000"), Decimal("139.500000"), 1),
    ]
    # the municipality: the mean of its three block points, not of its two chome points
    assert city == [("Kita-ken", "Aoba-shi", Decimal("35.300000"), Decimal("139.366667"), 3)]
    assert isj.parse(_zip(MINAMI, pref=2)) == (
        [("Minami-ken", "Naka-ku", "Ichome", Decimal("33.000000"), Decimal("131.000000"), 1)],
        [("Minami-ken", "Naka-ku", Decimal("33.000000"), Decimal("131.000000"), 1)],
    )


def test_the_stored_edition_is_the_one_every_row_of_both_tables_holds():
    assert isj.stored_edition(["25.0a", "25.0a"]) == "25.0a"
    assert isj.stored_edition(["25.0a", "24.0a"]) is None                                         # the tables differ
    assert isj.stored_edition([",25.0a", "25.0a"]) is None                                        # a row with no edition
    assert isj.stored_edition(["24.0a,25.0a", "25.0a"]) is None                                   # two editions in one table
    assert isj.stored_edition([None, None]) is None                                               # empty tables


# ---- the load, through dlt -------------------------------------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(credentials=str(tmp_path / "warehouse.duckdb"), **isj.destination_options())
    return isj.load(data, destination, tmp_path / f"work_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


def _data(ed="25.0a"):
    return isj.items(ed, *isj.parse(_zip(KITA)))


def test_the_items_carry_the_edition_and_refuse_a_bad_one_or_an_empty_table():
    data = _data()
    assert data["isj_chomoku"][1] == {
        "pref": "Kita-ken", "city": "Aoba-shi", "oaza": "O'Hara", "lat": 35.5, "lon": 139.5, "n": 1, "edition": "25.0a"}
    assert data["isj_city"] == [
        {"pref": "Kita-ken", "city": "Aoba-shi", "lat": 35.3, "lon": 139.366667, "n": 3, "edition": "25.0a"}]
    with pytest.raises(isj.Refused):
        isj.items("25.0a'; DROP TABLE x; --", *isj.parse(_zip(KITA)))
    with pytest.raises(isj.Refused, match="empty"):
        isj.items("25.0a", [], [])


def test_a_load_writes_both_tables_through_dlt_with_its_load_id_and_the_declared_columns(tmp_path):
    from dt.db import bind

    data = _data()
    load_id = _load(tmp_path, data)
    for t in isj.TABLES:
        got = _query(tmp_path, f"SELECT count(*), min(_dlt_load_id), max(_dlt_load_id), min(edition) FROM public_data.{t}")
        assert got == [(len(data[t]), load_id, load_id, "25.0a")], t
        cols = [c for (c,) in _query(tmp_path, "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' "
                                               f"AND table_name = '{t}' ORDER BY ordinal_position")]
        assert cols == list(isj.COLUMNS[t]), t
    # a name with an apostrophe arrives as it is: the values are data, never SQL text
    assert _query(tmp_path, "SELECT lat, lon, n FROM public_data.isj_chomoku WHERE oaza = 'O''Hara'") == [(35.5, 139.5, 1)]
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [(load_id, isj.PIPELINE, 0)]
    (landed,) = _query(tmp_path, bind(isj.LANDED_SQL, {"load": load_id}))                        # the landed check, as dt.db binds it
    assert list(landed) == [len(data["isj_chomoku"]), len(data["isj_city"])]


def test_both_tables_are_replaced_through_staging_copies_in_the_scratch_schema(tmp_path):
    _load(tmp_path, _data("24.0a"), run=1)
    second = _load(tmp_path, _data("25.0a"), run=2)
    for t in isj.TABLES:
        assert _query(tmp_path, f"SELECT DISTINCT edition, _dlt_load_id FROM public_data.{t}") == [("25.0a", second)], t  # replaced
    tables = {f"{s}.{t}" for s, t in _query(tmp_path, "SELECT table_schema, table_name FROM information_schema.tables")
              if s in ("public_data", "staging")}
    assert tables <= set(isj.RELATIONS) and {f"staging.{t}" for t in isj.TABLES} <= tables      # the migration's relations, no other


def test_the_frozen_schema_refuses_a_new_column_and_the_old_rows_stay(tmp_path):
    _load(tmp_path, _data())
    before = _query(tmp_path, "SELECT * FROM public_data.isj_chomoku ORDER BY oaza")
    data = _data("26.0a")
    for row in data["isj_chomoku"]:
        row["extra_column"] = "x"
    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, data, run=2)
    assert _query(tmp_path, "SELECT * FROM public_data.isj_chomoku ORDER BY oaza") == before
    with pytest.raises(isj.Refused, match="both tables"):
        isj.source({"isj_chomoku": data["isj_chomoku"]})


def test_the_privileges_checked_before_a_write_are_what_dlt_runs_and_the_destination_is_the_pilots(monkeypatch):
    assert {r for r, p in isj.PRIVILEGES if p == "TRUNCATE"} == {f"{s}.{t}" for s in ("public_data", "staging") for t in isj.TABLES}
    assert {r for r, p in isj.PRIVILEGES if p == "INSERT"} == set(isj.RELATIONS)
    monkeypatch.delenv("DT_DB_ROLE", raising=False)
    monkeypatch.setenv("DT_DSN", "postgresql://pgdt_platform@db.example:5433/pgdt_db")
    seen = {}
    real = dlt.destinations.postgres
    monkeypatch.setattr(dlt.destinations, "postgres", lambda **kw: seen.update(kw) or real(**kw))
    isj.postgres_destination()
    assert seen["create_indexes"] is False and seen["replace_strategy"] == "insert-from-staging"
    assert seen["staging_dataset_name_layout"] == "staging"


# ---- the fetch -------------------------------------------------------------------------------------------------------------------------
class Client:
    """A fake polite client: serves a zip for every prefecture of the editions in `published`, and refuses the rest as a 404 would."""

    def __init__(self, published, broken=()):
        self.published, self.broken, self.asked = published, broken, []

    def get(self, url):
        self.asked.append(url)
        for ed in self.published:
            for pref in isj.PREFECTURES:
                if url == isj.URL.format(ed=ed, pref=pref) and pref not in self.broken:
                    return _zip([_row(f"P{pref}", "C", "O", "35.0", "139.0")], ed, pref), {"etag": f'"{pref}"'}
        raise RuntimeError(f"{url}: HTTP 404")


@pytest.fixture
def folder(tmp_path):
    """The data root's isj folder, apart from the temporary files the session keeps in tmp_path."""
    return tmp_path / "isj"


def test_the_fetch_lands_the_first_edition_whole_and_never_fetches_a_held_one_again(folder):
    client = Client(["24.0a"])
    assert isj.run(["--fetch"], folder=folder, client=client) == 0
    assert isj.held(folder) == ["24.0a"] and len(client.asked) == 47
    files = json.loads((folder / "24.0a" / "retrieval.json").read_text(encoding="utf-8"))
    assert files["edition"] == "24.0a" and [f["prefecture"] for f in files["files"]] == list(isj.PREFECTURES)
    # the next run asks only for the next edition, which is not published yet: nothing lands, and the task is green
    again = Client(["24.0a"])
    assert isj.run(["--fetch"], folder=folder, client=again) == 0
    assert again.asked == [isj.URL.format(ed="25.0a", pref=1)] and isj.held(folder) == ["24.0a"]
    assert sorted(p.name for p in folder.iterdir()) == ["24.0a"]


def test_a_refusal_after_the_first_file_lands_nothing_and_is_red(folder):
    (folder / "24.0a").mkdir(parents=True)
    for pref in isj.PREFECTURES:
        (folder / "24.0a" / isj.zip_name("24.0a", pref)).write_bytes(b"PK")
    (folder / "24.0a" / "retrieval.json").write_text("{}", encoding="utf-8")
    client = Client(["25.0a"], broken=(10,))
    assert isj.run(["--fetch"], folder=folder, client=client) == 1
    assert len(client.asked) == 10 and all("25.0a" in u for u in client.asked)                  # the held edition is not fetched
    assert sorted(p.name for p in folder.iterdir()) == ["24.0a"]                                 # no 25.0a, no landing folder left
    with pytest.raises(isj.Refused):
        isj.fetch(folder, Client(["25.0a"], broken=(47,)))
    assert isj.held(folder) == ["24.0a"]


def _held(tmp_path, ed="24.0a"):
    where = tmp_path / ed
    where.mkdir()
    for pref in isj.PREFECTURES:
        rows = KITA if pref == 1 else MINAMI if pref == 2 else []
        (where / isj.zip_name(ed, pref)).write_bytes(_zip(rows, ed, pref))
    (where / "retrieval.json").write_text("{}", encoding="utf-8")


def test_the_load_is_gated_skips_a_loaded_edition_and_checks_what_landed(folder, monkeypatch):
    folder.mkdir()
    _held(folder)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        isj.run(["--load"], folder=folder)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    loaded = []
    monkeypatch.setattr(isj, "load", lambda data, destination, work: loaded.append(data) or "1766500000.1")
    monkeypatch.setattr(isj, "postgres_destination", lambda: "postgres")
    monkeypatch.setattr(isj, "preflight", lambda query: None)
    import dt.db.lock

    monkeypatch.setattr(dt.db.lock, "acquire_for_process", lambda name: None)
    monkeypatch.setattr(isj._db, "rows", lambda sql, params=None: [["24.0a", "24.0a"]])
    assert isj.run(["--load"], folder=folder) == 0 and loaded == []                               # every row holds it: skipped
    answers = {isj.STORED_SQL: [["", ""]], isj.LANDED_SQL: [["3", "2"]]}                          # rows loaded before the column
    monkeypatch.setattr(isj._db, "rows", lambda sql, params=None: answers[sql])
    assert isj.run(["--load"], folder=folder) == 0 and len(loaded) == 1
    data = loaded[0]
    assert len(data["isj_chomoku"]) == 3 and {r["edition"] for r in data["isj_city"]} == {"24.0a"}
    assert {"pref": "Minami-ken", "city": "Naka-ku", "lat": 33.0, "lon": 131.0, "n": 1, "edition": "24.0a"} in data["isj_city"]
    answers[isj.LANDED_SQL] = [["3", "1"]]                                                       # a row short: red
    with pytest.raises(SystemExit, match="landed"):
        isj.run(["--load"], folder=folder)


def test_main_is_the_entry_point_and_the_module_has_no_script_guard():
    import inspect

    assert str(inspect.signature(isj.main)) == "(argv=None)"
    assert 'if __name__ == "__main__"' not in inspect.getsource(isj)
