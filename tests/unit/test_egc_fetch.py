"""ingest_egc_voltage --fetch (#1784): the hand-made report page tests/fixtures/egc_report_page.html and workbooks built here, served
through an injected client, so no test reads the network. The Japanese words are written by code point, so this file adds no CJK
character."""

import datetime
import hashlib
import io
import json
import pathlib

import openpyxl
import pytest

from dt.ingest import ingest_egc_voltage as egc

PAGE = (
    pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "egc_report_page.html"
).read_text(encoding="utf-8")
NOW = datetime.datetime(
    2026, 12, 23, 1, 0, tzinfo=datetime.UTC
)  # 10:00 in Tokyo: December 2026 has not ended


def _workbook(ym, stated=True):
    """A sales workbook of the ten areas by three classes, its title row stating `ym` when `stated`."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = egc.SHEET
    ws.append([f"{int(ym[:4])}\u5e74{int(ym[5:7])}\u6708" if stated else "sales"])
    for area in egc.AREA:
        ws.append([area, *([0] * 14), 1000.0, 2000.0, 3000.0])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _page_months():
    """{url: month} of the fixture's workbooks; the anchor with no month is the one of 2026-11."""
    unmonthed: list[str] = []
    out = {url: ym for ym, url in egc.listed(PAGE, egc.OFFICIAL_URL, unmonthed).items()}
    assert len(unmonthed) == 1
    return {**out, unmonthed[0]: "2026-11-01"}


class Client:
    def __init__(self, body=None, page=PAGE, fail=False):
        self.months, self.page, self.fail, self.files = _page_months(), page, fail, []
        self.body = body or (lambda url: _workbook(self.months[url]))

    def get_page(self, url):
        assert url == egc.OFFICIAL_URL
        if self.fail:
            raise RuntimeError(f"{url}: HTTP 503")
        return self.page, {}

    def get(self, url):
        self.files.append(url)
        return self.body(url), {"etag": '"abc"', "last-modified": "Mon, 21 Dec 2026 00:00:00 GMT"}


def _hold_fy2024(folder):
    for _, name in egc.workbooks(2024):
        (folder / name).write_bytes(b"held")


def test_the_listing_reads_reiwa_months_and_keeps_only_xlsx_on_the_publisher(tmp_path):
    unmonthed: list[str] = []
    got = egc.listed(PAGE, egc.OFFICIAL_URL, unmonthed)
    assert min(got) == "2024-04-01" and max(got) == "2026-12-01" and "2026-11-01" not in got
    assert all(
        u.startswith("https://www.egc.meti.go.jp/info/business/report/data/")
        and u.endswith("b.xlsx")
        for u in got.values()
    )
    assert [u.rsplit("/", 1)[1] for u in unmonthed] == ["20261220001b.xlsx"]
    foreign = '<a href="https://example.org/x.xlsx">&#x4EE4;&#x548C;7&#x5E74;4&#x6708;</a>'
    assert egc.listed(foreign, egc.OFFICIAL_URL) == {}


def test_fetch_lands_every_ended_month_not_held_and_a_second_run_requests_nothing(tmp_path):
    _hold_fy2024(tmp_path)
    client = Client()
    assert egc.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 0
    requested = sorted(client.months[u] for u in client.files)
    assert requested == [
        ym for fy in (2025, 2026) for ym in egc.months(fy) if "2025-04-01" <= ym <= "2026-11-01"
    ]
    assert "2026-12-01" not in requested and len(requested) == 20
    record = json.loads((tmp_path / "egc_fy2026_2026-11.json").read_text(encoding="utf-8"))
    body = (tmp_path / "egc_fy2026_2026-11.xlsx").read_bytes()
    assert record["published"] == "20261220001b.xlsx" and record["yyyymm"] == "202611"
    assert record["sha256"] == hashlib.sha256(body).hexdigest() and record["size_bytes"] == len(
        body
    )
    assert (
        record["etag"] == '"abc"'
        and record["method"] == "ingest_egc_voltage --fetch"
        and record["page"] == egc.OFFICIAL_URL
    )
    assert egc.held_years(tmp_path) == [2024, 2025]
    again = Client()
    assert egc.main(["--fetch"], folder=tmp_path, client=again, now=NOW) == 0
    assert again.files == []


@pytest.mark.parametrize(
    "body",
    [lambda url: b"<!DOCTYPE html><html>not found</html>", lambda url: _workbook("2024-05-01")],
    ids=["html", "another-month"],
)
def test_a_body_that_is_not_its_months_workbook_writes_nothing(tmp_path, capsys, body):
    _hold_fy2024(tmp_path)
    assert egc.main(["--fetch"], folder=tmp_path, client=Client(body=body), now=NOW) == 1
    assert sorted(p.name for p in tmp_path.glob("egc_*")) == sorted(
        n for _, n in egc.workbooks(2024)
    )
    assert "egc_fy2025_2025-04.xlsx" in capsys.readouterr().err


def test_an_existing_record_blocks_the_write(tmp_path, capsys):
    _hold_fy2024(tmp_path)
    (tmp_path / "egc_fy2025_2025-04.json").write_text("{}", encoding="utf-8")
    assert egc.main(["--fetch"], folder=tmp_path, client=Client(), now=NOW) == 1
    assert (
        not (tmp_path / "egc_fy2025_2025-04.xlsx").exists()
        and (tmp_path / "egc_fy2025_2025-05.xlsx").exists()
    )
    assert "egc_fy2025_2025-04.xlsx: egc_fy2025_2025-04.json exists" in capsys.readouterr().err


def test_a_month_stated_nowhere_or_linked_twice_is_refused_by_name(tmp_path, capsys):
    _hold_fy2024(tmp_path)
    client = Client()
    client.body = lambda url: _workbook(
        client.months[url], stated=not url.endswith("20261220001b.xlsx")
    )
    assert egc.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 1
    assert (
        "20261220001b.xlsx" in capsys.readouterr().err
        and not (tmp_path / "egc_fy2026_2026-11.xlsx").exists()
    )
    twice = PAGE.replace(
        "</ul>",
        '<li><a href="data/20250520009b.xlsx">&#x4EE4;&#x548C;7&#x5E74;4&#x6708;</a></li></ul>',
    )
    assert egc.main(["--fetch"], folder=tmp_path, client=Client(page=twice), now=NOW) == 1
    assert "2025-04: linked twice" in capsys.readouterr().err


def test_a_held_published_name_is_not_requested_and_a_failed_page_is_non_zero(tmp_path):
    _hold_fy2024(tmp_path)
    (tmp_path / "20261220001b.xlsx").write_bytes(b"held")
    client = Client()
    assert egc.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 0
    assert not any(u.endswith("20261220001b.xlsx") for u in client.files)
    assert egc.main(["--fetch"], folder=tmp_path, client=Client(fail=True), now=NOW) == 1


def test_fetch_takes_no_fiscal_year_and_every_other_mode_needs_one():
    with pytest.raises(SystemExit):
        egc.main(["--fetch", "--fiscal-year", "2025"])
    with pytest.raises(SystemExit):
        egc.main([])
