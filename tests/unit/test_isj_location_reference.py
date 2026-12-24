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


def test_the_load_is_one_transaction_that_binds_every_value_and_names_the_edition():
    chome, city = isj.parse(_zip(KITA))
    many = chome + [("Kita-ken", "Aoba-shi", f"Oaza-{i}", Decimal("35.0"), Decimal("139.0"), 1) for i in range(isj.BATCH)]
    script = isj.load_script("25.0a", many, city)
    lines = script.splitlines()
    assert lines[0] == "BEGIN;" and lines[-1] == "COMMIT;" and script.count("BEGIN;") == script.count("COMMIT;") == 1
    assert lines[1:3] == ["DELETE FROM public_data.isj_chomoku;", "DELETE FROM public_data.isj_city;"]
    inserts = [x for x in lines if x.startswith("INSERT INTO")]
    assert [x.split("(", 1)[0] for x in inserts] == ["INSERT INTO public_data.isj_chomoku"] * 2 + ["INSERT INTO public_data.isj_city"]
    assert "%s" not in script and "{}" not in script and "'O''Hara'" in script                 # every value bound, an apostrophe quoted
    assert "('Kita-ken','Aoba-shi','Chuo',35.200000,139.300000,2)" in inserts[0]
    comments = [x for x in lines if x.startswith("COMMENT ON TABLE")]
    assert len(comments) == 2 and all("edition 25.0a:" in x for x in comments)
    assert script.index("DELETE") < script.index("INSERT") < script.index("COMMENT ON")
    assert isj.stored_edition([isj.comment(t, "25.0a") for t in isj.TABLES]) == "25.0a"
    assert isj.stored_edition([isj.comment(isj.TABLES[0], "25.0a"), "made by a migration"]) is None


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
    assert isj.main(["--fetch"], folder=folder, client=client) == 0
    assert isj.held(folder) == ["24.0a"] and len(client.asked) == 47
    files = json.loads((folder / "24.0a" / "retrieval.json").read_text(encoding="utf-8"))
    assert files["edition"] == "24.0a" and [f["prefecture"] for f in files["files"]] == list(isj.PREFECTURES)
    # the next run asks only for the next edition, which is not published yet: nothing lands, and the task is green
    again = Client(["24.0a"])
    assert isj.main(["--fetch"], folder=folder, client=again) == 0
    assert again.asked == [isj.URL.format(ed="25.0a", pref=1)] and isj.held(folder) == ["24.0a"]
    assert sorted(p.name for p in folder.iterdir()) == ["24.0a"]


def test_a_refusal_after_the_first_file_lands_nothing_and_is_red(folder):
    (folder / "24.0a").mkdir(parents=True)
    for pref in isj.PREFECTURES:
        (folder / "24.0a" / isj.zip_name("24.0a", pref)).write_bytes(b"PK")
    (folder / "24.0a" / "retrieval.json").write_text("{}", encoding="utf-8")
    client = Client(["25.0a"], broken=(10,))
    assert isj.main(["--fetch"], folder=folder, client=client) == 1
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


def test_the_load_is_gated_skips_a_loaded_edition_and_sends_one_script(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        isj.main(["--load"], folder=tmp_path)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    sent = []
    monkeypatch.setattr(isj._db, "psql", lambda args, input, capture_output: sent.append(input) or type("R", (), {"returncode": 0})())
    import dt.db.lock

    monkeypatch.setattr(dt.db.lock, "acquire_for_process", lambda name: None)
    monkeypatch.setattr(isj._db, "rows", lambda sql: [[isj.comment(t, "24.0a") for t in isj.TABLES]])
    assert isj.main(["--load"], folder=tmp_path) == 0 and sent == []                             # both comments name it: skipped
    monkeypatch.setattr(isj._db, "rows", lambda sql: [["made by a migration", ""]])
    assert isj.main(["--load"], folder=tmp_path) == 0 and len(sent) == 1
    script = sent[0].decode("utf-8")
    assert "('Minami-ken','Naka-ku','Ichome',33.000000,131.000000,1)" in script and "edition 24.0a:" in script
