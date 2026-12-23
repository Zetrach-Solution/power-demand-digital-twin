"""ingest_fit_setsubi_national --fetch: the hand-made portal page tests/fixtures/fit_portal_publicinfo.html and workbooks built here,
served through an injected client, so no test reads the network. The Japanese words are written by code point, so this file adds no CJK
character."""

import datetime
import functools
import io
import json
import pathlib
import re
import urllib.parse
import zipfile

import openpyxl
import pytest

from dt.ingest import ingest_fit_setsubi_national as setsubi

PAGE = (
    pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "fit_portal_publicinfo.html"
).read_text(encoding="utf-8")
OKINAWA = "\u6c96\u7e04\u770c"  # Okinawa, as the page's &#27798;&#32260;&#30476;
NOW = datetime.datetime(2027, 5, 10, 1, 0, tzinfo=datetime.UTC)  # FY2027 in Tokyo
APRIL_20 = datetime.date(2027, 4, 20)
MARCH_15 = datetime.date(2027, 3, 15)


def _name(seq):
    return OKINAWA if seq == 46 else f"Pref{seq + 1:02d}"


@functools.cache
def _workbook(seq, saved, solar=True):
    """One prefecture workbook: two facilities of distinct ids (solar unless `solar` is False), its core `modified` set to `saved`."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = setsubi.SHEET
    ws.append([None, setsubi.HEADER, None, None, None, None, "kind", "kW", "address"])
    ws.append([None, None, None, None, None, None, None, None, "representative address"])
    for k in "AB":
        ws.append([None, f"F{seq:02d}{k}", None, None, None, None, setsubi.SOLAR if solar else "wind", 50, f"Pref{seq} 1-{k}", None, 60, "2020-04-01"])
    out = io.BytesIO()
    wb.save(out)
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as z:
        parts = {i: z.read(i) for i in z.namelist()}
    parts["docProps/core.xml"] = re.sub(
        rb"(<dcterms:modified[^>]*>)[^<]+", rb"\g<1>" + f"{saved.isoformat()}T12:00:00Z".encode(), parts["docProps/core.xml"]
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, data in parts.items():
            z.writestr(n, data)
    return out.getvalue()


def _reply(seq, saved=APRIL_20, published=None):
    name = published or f"{seq + 1:02d}.{_name(seq)}_202704.xlsx"
    return _workbook(seq, saved), {
        "content-disposition": f'inline; filename="{urllib.parse.quote(name)}"',
        "last-modified": "Tue, 20 Apr 2027 03:00:00 GMT",
        "etag": None,
    }


class Client:
    def __init__(self, reply=_reply, page=PAGE):
        self.seq = {url: seq for seq, url in setsubi.listed(PAGE).items()}
        self.reply, self.page, self.files = reply, page, []

    def get_page(self, url):
        assert url == setsubi.PAGE
        return self.page, {}

    def get(self, url):
        self.files.append(url)
        return self.reply(self.seq[url])


def _hold(where, saved):
    where.mkdir(parents=True, exist_ok=True)
    for seq, name in enumerate(setsubi.WORKBOOKS):
        (where / name).write_bytes(_workbook(seq, saved))


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "fit_setsubi"


def _clean(folder, *keep):
    assert sorted(p.name for p in folder.iterdir()) == sorted(keep)  # no .landing-* folder, no date folder


def test_the_listing_takes_the_47_portal_downloads_in_order():
    got = setsubi.listed(PAGE)
    assert list(got) == list(range(47)) and got[46].endswith("file=015RA0000000000047")
    assert all(u.startswith("https://www.fit-portal.go.jp/servlet/servlet.FileDownload?") for u in got.values())
    assert setsubi._anchors(PAGE)[46][1] == OKINAWA


def test_a_page_of_46_or_48_or_a_prefecture_twice_is_refused():
    last = PAGE.rindex("<h3>")
    with pytest.raises(setsubi.Refused, match="links 46 workbooks"):
        setsubi.listed(PAGE[:last])
    extra = '<h3><a href="/servlet/servlet.FileDownload?file=015RA0000000000048">Extra</a></h3>'
    with pytest.raises(setsubi.Refused, match="links 48 workbooks"):
        setsubi.listed(PAGE.replace("</body>", extra + "</body>"))
    with pytest.raises(setsubi.Refused, match="linked twice: Pref01"):
        setsubi.listed(PAGE[:last] + PAGE[last:].replace("&#27798;&#32260;&#30476;", "Pref01"))


def test_nothing_due_requests_no_workbook(folder, capsys):
    _hold(folder / "2027-04-02", datetime.date(2027, 4, 2))  # FY2026's year-end edition
    client = Client()
    assert setsubi.main(["--fetch"], folder=folder, client=client, now=NOW) == 0
    assert client.files == [] and "FY2026's year-end edition is held: nothing is due" in capsys.readouterr().out


def test_an_edition_saved_before_april_lands_nothing(folder, capsys):
    client = Client(reply=lambda seq: _reply(seq, MARCH_15))
    assert setsubi.main(["--fetch"], folder=folder, client=client, now=NOW) == 0
    assert len(client.files) == 1 and "saved 2027-03-15, before FY2027: nothing landed" in capsys.readouterr().out
    _clean(folder)


def test_a_good_edition_lands_under_its_date_with_its_record(folder):
    _hold(folder, datetime.date(2026, 6, 9))  # FY2025's, held in FOLDER itself
    assert setsubi.held_years(folder) == [2025]
    client = Client()
    assert setsubi.main(["--fetch"], folder=folder, client=client, now=NOW) == 0
    where = folder / "2027-04-20"
    assert sorted(p.name for p in where.iterdir()) == [*setsubi.WORKBOOKS, "retrieval.json"]
    record = json.loads((where / "retrieval.json").read_text(encoding="utf-8"))
    assert (record["page"], record["method"]) == (setsubi.PAGE, "ingest_fit_setsubi_national --fetch")
    assert [w["seq"] for w in record["workbooks"]] == list(range(47)) and len(client.files) == 47
    assert record["workbooks"][46]["published"] == f"47.{OKINAWA}_202704.xlsx" and len(record["workbooks"][0]["sha256"]) == 64
    assert setsubi.held_years(folder) == [2025, 2026]
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]
    rows, _ = setsubi.read_edition(where)
    assert len(rows) == 94
    assert setsubi.main(["--fetch"], folder=folder, client=Client(), now=NOW) == 0  # a second run: nothing due


def _swap(seq, at, **kw):
    return _reply(seq, **kw) if seq == at else _reply(seq)


@pytest.mark.parametrize(
    ("reply", "said"),
    [
        (lambda s: _swap(s, 3, published="Pref04.xlsx"), "not <NN>.<prefecture>_<YYYYMM>.xlsx"),
        (lambda s: _swap(s, 3, published="48.Pref04_202704.xlsx"), "code 48 is not 01 to 47"),
        (lambda s: _swap(s, 3, published="03.Pref03_202704.xlsx"), "code 03 is not 01 to 47 or came twice"),
        (lambda s: _swap(s, 3, published="04.Pref05_202704.xlsx"), "names Pref05, its link Pref04"),
        (lambda s: _swap(s, 3, published="04.Pref04_202705.xlsx"), "of 202705, the edition's other workbooks of 202704"),
        (lambda s: (_workbook(s, APRIL_20, solar=False), _reply(s)[1]) if s == 5 else _reply(s), "06.Pref06_202704.xlsx: holds no solar row"),
        (lambda s: (b"not a zip", _reply(s)[1]) if s == 5 else _reply(s), "06.Pref06_202704.xlsx: not a facility workbook"),
    ],
)
def test_a_refused_workbook_writes_nothing(folder, capsys, reply, said):
    assert setsubi.main(["--fetch"], folder=folder, client=Client(reply=reply), now=NOW) == 1
    assert said in capsys.readouterr().err
    _clean(folder)


def test_an_existing_date_folder_is_never_overwritten(folder, capsys):
    (folder / "2027-04-20").mkdir(parents=True)
    assert setsubi.main(["--fetch"], folder=folder, client=Client(), now=NOW) == 1
    assert "2027-04-20: exists; nothing overwritten" in capsys.readouterr().err
    _clean(folder, "2027-04-20")
    assert list((folder / "2027-04-20").iterdir()) == []


def test_a_dot_folder_is_not_an_edition(folder):
    _hold(folder / ".landing-x", APRIL_20)
    assert setsubi.editions(folder) == {} and setsubi.held_years(folder) == []


def test_fetch_takes_no_year_and_no_load(folder):
    for argv in (["--fetch", "--fiscal-year", "2026"], ["--fetch", "--load"], []):
        with pytest.raises(SystemExit) as e:
            setsubi.main(argv, folder=folder, client=Client(), now=NOW)
        assert e.value.code == 2
