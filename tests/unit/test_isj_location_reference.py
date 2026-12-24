"""dt/ingest/isj_location_reference.py (#2075): the parse on a synthetic two-prefecture edition, the load as one transaction with every value bound,
and the fetch against a fake client, 47 files or none, never a held edition again. No database, no network."""

import csv
import io
import json
import zipfile
from decimal import Decimal

import pytest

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


class FakeDB:
    """dt.db's execute, copy_from_csv and rows, recorded; the staged counts are what was copied, or `staged` when given."""

    def __init__(self, staged=None):
        self.calls, self.copied, self.staged = [], {}, staged

    def execute(self, sql, params=None):
        self.calls.append(("execute", sql))

    def copy_from_csv(self, target, path):
        self.calls.append(("copy", target))
        self.copied[target] = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))

    def rows(self, sql):
        self.calls.append(("rows", sql))
        return [self.staged or [str(len(v)) for v in self.copied.values()]]


def test_the_swap_is_one_command_that_replaces_both_tables_with_the_edition_bound_and_needs_no_owner():
    swap = isj.swap_sql("25.0a")
    statements = [s.strip() for s in swap.split(";")]
    assert statements[:2] == ["DELETE FROM public_data.isj_chomoku", "DELETE FROM public_data.isj_city"]
    assert [s.split(" SELECT ")[0] for s in statements[2:4]] == [
        "INSERT INTO public_data.isj_chomoku(pref,city,oaza,lat,lon,n,edition)", "INSERT INTO public_data.isj_city(pref,city,lat,lon,n,edition)"]
    assert [s.endswith(f"n,'25.0a' FROM staging.{t}") for s, t in zip(statements[2:4], ("isj_chomoku", "isj_city"), strict=True)] == [True, True]
    assert "%s" not in swap and "BEGIN" not in swap and "COMMIT" not in swap                     # one simple query: one implicit transaction
    # only what pgdt_ingest's grants allow (DELETE, INSERT, TRUNCATE): nothing that needs the tables' owner, such as COMMENT or ALTER
    assert [s.split()[0] for s in statements] == ["DELETE", "DELETE", "INSERT", "INSERT", "TRUNCATE"]
    with pytest.raises(isj.Refused):
        isj.swap_sql("25.0a'; DROP TABLE x; --")


def test_the_stored_edition_is_the_one_every_row_of_both_tables_holds():
    assert isj.stored_edition(["25.0a", "25.0a"]) == "25.0a"
    assert isj.stored_edition(["25.0a", "24.0a"]) is None                                         # the tables differ
    assert isj.stored_edition([",25.0a", "25.0a"]) is None                                        # a row with no edition
    assert isj.stored_edition(["24.0a,25.0a", "25.0a"]) is None                                   # two editions in one table
    assert isj.stored_edition([None, None]) is None                                               # empty tables


def test_the_load_copies_every_value_as_data_checks_the_counts_then_swaps():
    chome, city = isj.parse(_zip(KITA))
    db = FakeDB()
    isj.load("25.0a", chome, city, db=db)
    assert [c[0] for c in db.calls] == ["execute", "copy", "copy", "rows", "execute"]
    assert db.calls[0][1] == isj.TRUNCATE_SQL and db.calls[-1][1] == isj.swap_sql("25.0a")
    # the values travel as COPY data, never in the SQL text: a name with an apostrophe arrives as it is
    assert db.copied[isj.STAGED[0]] == [["Kita-ken", "Aoba-shi", "Chuo", "35.200000", "139.300000", "2"],
                                        ["Kita-ken", "Aoba-shi", "O'Hara", "35.500000", "139.500000", "1"]]
    assert db.copied[isj.STAGED[1]] == [["Kita-ken", "Aoba-shi", "35.300000", "139.366667", "3"]]
    short = FakeDB(staged=["1", "1"])
    with pytest.raises(isj.Refused, match="nothing swapped"):
        isj.load("25.0a", chome, city, db=short)
    assert short.calls[-1][0] == "rows"                                                          # the published tables untouched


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


def test_the_load_is_gated_and_skips_a_loaded_edition(folder, monkeypatch):
    folder.mkdir()
    _held(folder)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        isj.run(["--load"], folder=folder)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    loaded = []
    monkeypatch.setattr(isj, "load", lambda ed, chome, city: loaded.append((ed, chome, city)))
    import dt.db.lock

    monkeypatch.setattr(dt.db.lock, "acquire_for_process", lambda name: None)
    monkeypatch.setattr(isj._db, "rows", lambda sql: [["24.0a", "24.0a"]])
    assert isj.run(["--load"], folder=folder) == 0 and loaded == []                               # every row holds it: skipped
    monkeypatch.setattr(isj._db, "rows", lambda sql: [["", ""]])                                # rows loaded before the column
    assert isj.run(["--load"], folder=folder) == 0 and len(loaded) == 1
    ed, chome, city = loaded[0]
    assert ed == "24.0a" and len(chome) == 3 and ("Minami-ken", "Naka-ku", Decimal("33.000000"), Decimal("131.000000"), 1) in city


def test_main_is_the_entry_point_and_the_module_has_no_script_guard():
    import inspect

    assert str(inspect.signature(isj.main)) == "(argv=None)"
    assert 'if __name__ == "__main__"' not in inspect.getsource(isj)
