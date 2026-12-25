"""dt/ingest/ingest_area_jukyu.py, the year-scoped load of the area supply-and-demand files (#1529): no database.

The parser reads the demand, PV and PV curtailment columns of synthetic CSVs in the three header layouts it handles (one header row with DATE
and TIME; a parent header over child headers, in 10 MW units; one DATE_TIME column). The load script is run against duckdb tables holding FY2024
and FY2025 rows of two areas: a FY2025 load replaces this area's FY2025 rows of both tables and leaves every other row as it was. The header words
are written by code point, so this file adds no CJK character.
"""

import datetime
import hashlib
import io
import json
import pathlib
import re
import zipfile

import duckdb
import pytest

from dt.ingest import ingest_area_jukyu as jukyu


def _w(*codes):
    return "".join(map(chr, codes))


AREA_DEMAND = _w(0x30A8, 0x30EA, 0x30A2, 0x9700, 0x8981)  # "area demand"
ACTUAL = _w(0x5B9F, 0x7E3E)  # "actual"
GENERATION = _w(0x767A, 0x96FB)  # "generation"
OUTPUT_CONTROL = _w(0x51FA, 0x529B, 0x5236, 0x5FA1, 0x91CF)  # "output control amount"
CURTAILED = _w(0x6291, 0x5236, 0x91CF)  # "curtailed amount"
UNIT_10MW = _w(0x4E07) + "kW"  # "10 MW"
PV, WIND = jukyu.PV, jukyu.WIND

ONE_ROW = (  # Tohoku: one header row, DATE and TIME, MW
    f"DATE,TIME,{AREA_DEMAND},{PV}{GENERATION}{ACTUAL},{PV}{OUTPUT_CONTROL}\n"
    "2025/3/31,23:30,7900,0,0\n"
    "2025/4/1,0:00,8000,0,0\n"
    "2025/4/1,12:00,7000,3000,150\n"
    "2025/4/1,12:30,7100,-,\n"
    "2026/3/31,23:30,7800,0,0\n"
    "2026/4/1,0:00,7700,0,0\n"
)
PARENT_CHILD = (  # Kansai and TEPCO: a unit line, a parent header row over a child row, 10 MW units
    f"unit [{UNIT_10MW}]\n"
    f"DATE,TIME,{AREA_DEMAND},{PV},,{WIND},\n"
    f",,,{ACTUAL},{CURTAILED},{ACTUAL},{CURTAILED}\n"
    "2025/4/1,12:00,1500,300,12,40,5\n"
    "2025/4/1,13:00,1510,290,0,41,0\n"
)
DATE_TIME = (  # one DATE_TIME column, MW
    f"DATE_TIME,{AREA_DEMAND},{PV}{ACTUAL},{PV}{CURTAILED}\n"
    "2025/4/1 12:00,7000,2500,300\n"
    "2025/4/1 13:00,6900,2400,0\n"
)
NO_CURTAILMENT = f"DATE,TIME,{AREA_DEMAND},{PV}{ACTUAL}\n2025/4/1,12:00,7000,2500\n"


def _file(tmp_path, name, text, encoding="cp932"):
    path = tmp_path / name
    path.write_text(text, encoding=encoding)
    return path


def test_one_header_row_gives_demand_pv_and_curtailment(tmp_path):
    rows = jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW))
    assert rows[2] == ("2025-04-01 12:00:00", "7000.0", "3000.0", "150.0")
    assert rows[3] == ("2025-04-01 12:30:00", "7100.0", "", "")  # an empty or dash cell is no value
    assert len(rows) == 6


def test_a_parent_header_over_child_headers_takes_the_pv_curtailment_not_the_wind_one_in_10_mw_units(
    tmp_path,
):
    rows = jukyu.parse(_file(tmp_path, "kansai.csv", PARENT_CHILD))
    assert rows == [
        ("2025-04-01 12:00:00", "15000.0", "3000.0", "120.0"),
        ("2025-04-01 13:00:00", "15100.0", "2900.0", "0.0"),
    ]


def test_one_date_time_column_in_utf8(tmp_path):
    rows = jukyu.parse(_file(tmp_path, "kyushu.csv", DATE_TIME, encoding="utf-8-sig"))
    assert rows == [
        ("2025-04-01 12:00:00", "7000.0", "2500.0", "300.0"),
        ("2025-04-01 13:00:00", "6900.0", "2400.0", "0.0"),
    ]


def test_a_file_with_no_curtailment_column_gives_none(tmp_path):
    assert jukyu.parse(_file(tmp_path, "no_cut.csv", NO_CURTAILMENT)) == [
        ("2025-04-01 12:00:00", "7000.0", "2500.0", None)
    ]


def test_only_the_fiscal_years_rows_are_kept(tmp_path):
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2025)
    assert [r[0] for r in rows] == [
        "2025-04-01 00:00:00",
        "2025-04-01 12:00:00",
        "2025-04-01 12:30:00",
        "2026-03-31 23:30:00",
    ]


def _warehouse():
    """The two tables in an in-memory duckdb, never a shared database: the schema bears the warehouse's name only
    because the load script names it."""
    con = duckdb.connect()
    schema = "public_data"
    con.execute(f"CREATE SCHEMA {schema}")
    con.execute(
        f"CREATE TABLE {schema}.occto_supply_demand (area_code INT, ts TIMESTAMP, demand_mw DOUBLE, pv_actual_mw DOUBLE)"
    )
    con.execute(
        f"CREATE TABLE {schema}.pv_curtailment (utility TEXT, ts TIMESTAMP, pv_actual_mw DOUBLE, pv_curtail_mw DOUBLE)"
    )
    for ac, util in ((2, "TOHOKU"), (9, "KYUSHU")):
        for ts in (
            "2024-04-01 12:00:00",
            "2025-03-31 23:30:00",
            "2025-04-01 12:00:00",
            "2025-06-01 12:00:00",
        ):
            con.execute("INSERT INTO public_data.occto_supply_demand VALUES (?, ?, 1, 1)", [ac, ts])
            con.execute("INSERT INTO public_data.pv_curtailment VALUES (?, ?, 1, 1)", [util, ts])
    return con


def _run(con, script):
    """The script as psql runs it: its DELETEs as they are, each COPY block's rows inserted; nothing else may write."""
    lines = iter(script.splitlines())
    for line in lines:
        if line.startswith("DELETE "):
            con.execute(line)
        elif line.startswith("COPY "):
            table, cols = re.match(r"COPY (\S+)\(([^)]*)\)", line).groups()
            for row in iter(lambda: next(lines), r"\."):
                values = [None if v == r"\N" else v for v in row.split("\t")]
                con.execute(
                    f"INSERT INTO {table}({cols}) VALUES ({', '.join('?' * len(values))})", values
                )
        else:
            assert line in ("BEGIN;", "SET LOCAL TIME ZONE 'Asia/Tokyo';", "COMMIT;"), line


def _table(con, name):
    return sorted(con.execute(f"SELECT * FROM public_data.{name}").fetchall(), key=str)


def test_a_fy2025_load_leaves_the_fy2024_rows_of_both_tables_and_other_areas_untouched(tmp_path):
    con = _warehouse()
    before = {t: _table(con, t) for t in ("occto_supply_demand", "pv_curtailment")}
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2025)
    _run(con, jukyu.load_script("tohoku", 2025, rows))
    for table, key in (("occto_supply_demand", 2), ("pv_curtailment", "TOHOKU")):
        after = _table(con, table)
        kept = [r for r in before[table] if not (r[0] == key and r[1].isoformat() >= "2025-04-01")]
        assert [
            r for r in after if r in kept
        ] == kept  # FY2024 of this area and every row of the other one
        fy2025 = sorted(str(r[1]) for r in after if r[0] == key and str(r[1]) >= "2025-04-01")
        assert fy2025 == [r[0] for r in rows]  # this area's FY2025 is the file's, and nothing else
    assert ("TOHOKU", "2025-04-01 12:00:00", 3000.0, 150.0) in [
        (u, str(t), a, c) for u, t, a, c in _table(con, "pv_curtailment")
    ]


def test_a_file_with_no_curtailment_column_leaves_the_curtailment_table_alone(tmp_path):
    con = _warehouse()
    before = _table(con, "pv_curtailment")
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "no_cut.csv", NO_CURTAILMENT)), 2025)
    script = jukyu.load_script("tohoku", 2025, rows)
    assert "pv_curtailment" not in script
    _run(con, script)
    assert _table(con, "pv_curtailment") == before


def test_a_fy2024_load_leaves_the_curtailment_rows_of_record_alone(tmp_path):
    con = _warehouse()
    before = _table(con, "pv_curtailment")
    rows = jukyu.in_year(jukyu.parse(_file(tmp_path, "tohoku.csv", ONE_ROW)), 2024)
    assert any(r[3] is not None for r in rows)  # the file has a curtailment column
    script = jukyu.load_script("tohoku", 2024, rows)
    assert "pv_curtailment" not in script
    _run(con, script)
    assert _table(con, "pv_curtailment") == before


def test_the_script_is_one_transaction_scoped_to_the_area_and_year():
    script = jukyu.load_script("tokyo", 2025, [("2025-04-01 12:00:00", "1.0", "", "2.0")])
    lines = script.splitlines()
    assert lines[:2] == ["BEGIN;", "SET LOCAL TIME ZONE 'Asia/Tokyo';"] and lines[-1] == "COMMIT;"
    assert [line for line in lines if line.startswith("DELETE")] == [
        "DELETE FROM public_data.occto_supply_demand WHERE area_code=3 AND ts >= '2025-04-01' AND ts < '2026-04-01';",
        "DELETE FROM public_data.pv_curtailment WHERE utility='TEPCO' AND ts >= '2025-04-01' AND ts < '2026-04-01';",
    ]
    assert "TEPCO\t2025-04-01 12:00:00\t\\N\t2.0" in lines


def test_the_fiscal_year_is_required(tmp_path, capsys):
    with pytest.raises(SystemExit):
        jukyu.main(["tohoku", str(_file(tmp_path, "tohoku.csv", ONE_ROW))])
    assert "--fiscal-year" in capsys.readouterr().err


def test_a_year_the_files_do_not_hold_is_refused_before_the_database(tmp_path, monkeypatch):
    monkeypatch.setattr(jukyu._db, "psql", lambda *a, **k: pytest.fail("the database was called"))
    with pytest.raises(SystemExit) as e:
        jukyu.main(["--fiscal-year", "2023", "tohoku", str(_file(tmp_path, "tohoku.csv", ONE_ROW))])
    assert "no row of FY2023" in str(e.value.code)


# ---- --fetch (#1755): recorded pages and synthetic CSVs through an injected client, no network ----------------------
PAGES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "area_supply_pages"
NOW = datetime.datetime(
    2026, 12, 23, 1, 0, tzinfo=datetime.UTC
)  # 10:00 in Tokyo: December 2026 has not ended


def _month_csv(url):
    """A one-row-layout CSV whose rows all fall in the month the url names."""
    ym = re.search(r"eria_jukyu_(\d{4})(\d{2})_", url).groups()
    return (
        f"DATE,TIME,{AREA_DEMAND},{PV}{ACTUAL}\n{int(ym[0])}/{int(ym[1])}/1,0:00,8000,0\n".encode(
            "cp932"
        )
    )


class Client:
    def __init__(self, pages=None, body=_month_csv, fail=()):
        self.pages = pages or {
            u: (PAGES / f"{n}.html").read_text(encoding="utf-8") for n, u in jukyu.LISTINGS.items()
        }
        self.body, self.fail, self.files = body, fail, []

    def get_page(self, url):
        if url in self.fail:
            raise RuntimeError(f"{url}: HTTP 503")
        return self.pages[url], {}

    def get(self, url):
        self.files.append(url)
        return self.body(url), {"etag": '"abc"', "last-modified": "Mon, 01 Dec 2026 00:00:00 GMT"}


MONTH_LISTS = {n: jukyu.FILE_INDEX[n] for n in ("kansai", "kyushu")}
MACHINE_READ = {  # Chubu's file list alone: Kansai's and Kyushu's have their own tests (month_lists)
    "FILE_INDEX": {"chubu": jukyu.FILE_INDEX["chubu"]},
    "MONTH_TEMPLATE": dict(jukyu.MONTH_TEMPLATE),
}


@pytest.fixture(autouse=True)
def listings_only(monkeypatch):
    """No file index and no month template: the tests of the LISTINGS pages; those of #1990 put them back (machine_read)."""
    monkeypatch.setattr(jukyu, "FILE_INDEX", {})
    monkeypatch.setattr(jukyu, "MONTH_TEMPLATE", {})


def _months(first, last):
    out, (y, m) = [], (int(first[:4]), int(first[4:]))
    while f"{y}{m:02d}" <= last:
        out.append(f"{y}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def test_fetch_lands_every_ended_month_not_held_with_its_record_and_a_second_run_requests_nothing(
    tmp_path,
):
    for name in ("hokkaido", "shikoku", "okinawa", "hokuriku"):
        (tmp_path / f"eria_jukyu_202504_{jukyu.AREA[name]:02d}.csv").write_bytes(b"held")
    (tmp_path / "tohoku_eria_jukyu_202504_02.csv").write_bytes(
        b"held"
    )  # a prefixed copy counts as held
    client = Client()
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 0
    newest = {"hokkaido": "202611", "tohoku": "202610", "shikoku": "202611", "okinawa": "202611"}
    want = [
        f"eria_jukyu_{ym}_{jukyu.AREA[n]:02d}.csv"
        for n in newest
        for ym in _months("202505", newest[n])
    ]  # the four listing pages' requests, as before Hokuriku joined
    hokuriku = [
        f"eria_jukyu_{ym}_05.csv" for ym in _months("202404", "202611") if ym != "202504"
    ]  # the template, from TEMPLATE_SINCE to the month before the one linked, less the held month
    assert list(jukyu.LISTINGS)[-1] == "hokuriku"
    want += hokuriku
    assert [u.rsplit("/", 1)[1] for u in client.files] == want
    assert sorted(
        p.name for p in tmp_path.glob("eria_jukyu_*.csv") if "_202504_" not in p.name
    ) == sorted(want)
    assert len(list(tmp_path.glob("*.json"))) == len(want)
    assert not [u for u in client.files if "_202612_" in u or "_202504_" in u]
    assert (
        "https://www.okiden.co.jp/business-support/service/supply-and-demand/csv/eria_jukyu_202505_10.csv"
        in client.files
    )
    assert (
        "https://setsuden.nw.tohoku-epco.co.jp/common/demand/eria_jukyu_202505_02.csv"
        in client.files
    )
    assert (tmp_path / "tohoku_eria_jukyu_202504_02.csv").read_bytes() == b"held"
    assert not (tmp_path / "eria_jukyu_202504_02.csv").exists()
    body = (tmp_path / "eria_jukyu_202606_08.csv").read_bytes()
    record = json.loads((tmp_path / "eria_jukyu_202606_08.json").read_text(encoding="utf-8"))
    assert record == {
        "utility": "shikoku",
        "yyyymm": "202606",
        "url": "https://www.yonden.co.jp/nw/supply_demand/csv/eria_jukyu_202606_08.csv",
        "page": jukyu.LISTINGS["shikoku"],
        "sha256": hashlib.sha256(body).hexdigest(),
        "size_bytes": len(body),
        "retrieved_at": "2026-12-23T01:00:00+00:00",
        "last_modified": "Mon, 01 Dec 2026 00:00:00 GMT",
        "etag": '"abc"',
        "method": "ingest_area_jukyu --fetch",
        "layout": {
            "anchor": "DATE,TIME",
            "pv": True,
            "curtailment": False,
            "multiplier": 1.0,
            "slot_minutes": None,
            "slot_end": False,
            "encoding": "cp932",
        },
    }
    templated = json.loads((tmp_path / "eria_jukyu_202505_05.json").read_text(encoding="utf-8"))
    assert (
        templated["url"] == "https://www.rikuden.co.jp/nw/denki-yoho/csv/eria_jukyu_202505_05.csv"
    )
    assert templated["page"] == jukyu.LISTINGS["hokuriku"] and templated["utility"] == "hokuriku"
    again = Client()
    assert jukyu.main(["--fetch"], folder=tmp_path, client=again, now=NOW) == 0
    assert again.files == []


@pytest.fixture
def untemplated(monkeypatch):
    """No page is a template, so a blank page lists nothing rather than failing: the tests that serve one utility alone."""
    monkeypatch.setattr(jukyu, "TEMPLATE_SINCE", {})


@pytest.mark.usefixtures("untemplated")
@pytest.mark.parametrize(
    "body, said",
    [
        (lambda url: b"<!DOCTYPE html><html><body>moved</body></html>", "holds no row"),
        (lambda url: _month_csv(url.replace("_202505_", "_202506_")), "holds rows of 2025-06"),
    ],
)
def test_a_body_that_is_not_its_month_writes_nothing_and_is_named(tmp_path, capsys, body, said):
    page = jukyu.LISTINGS["tohoku"]
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[page] = '<a href="common/demand/eria_jukyu_202505_02.csv">x</a>'
    folder = tmp_path / "area"
    assert jukyu.main(["--fetch"], folder=folder, client=Client(pages, body), now=NOW) == 1
    assert not list(folder.glob("*"))
    err = capsys.readouterr().err
    assert "eria_jukyu_202505_02.csv" in err and said in err


def test_an_href_of_another_area_is_ignored_and_named(tmp_path, capsys, untemplated):
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[jukyu.LISTINGS["shikoku"]] = '<a href="csv/eria_jukyu_202505_07.csv">x</a>'
    client = Client(pages)
    folder = tmp_path / "area"
    assert jukyu.main(["--fetch"], folder=folder, client=client, now=NOW) == 0
    assert client.files == [] and not list(folder.glob("*"))
    assert "eria_jukyu_202505_07.csv" in capsys.readouterr().err


def test_a_failed_page_is_named_the_others_go_on_and_the_exit_is_non_zero(tmp_path, capsys):
    client = Client(fail=(jukyu.LISTINGS["hokkaido"],))
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 1
    assert client.files and not [u for u in client.files if u.endswith("_01.csv")]
    assert jukyu.LISTINGS["hokkaido"] in capsys.readouterr().err


def test_a_file_already_written_is_never_overwritten(tmp_path, untemplated):
    record = tmp_path / "area" / "eria_jukyu_202505_02.json"
    record.parent.mkdir()
    record.write_text("{}", encoding="utf-8")  # a record with no file: neither is written
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[jukyu.LISTINGS["tohoku"]] = '<a href="common/demand/eria_jukyu_202505_02.csv">x</a>'
    landed, refused, failed, _ = jukyu.fetch(record.parent, Client(pages), NOW)
    assert landed == [] and failed == [] and "nothing overwritten" in refused[0]
    assert [p.name for p in record.parent.iterdir()] == [record.name]
    assert record.read_text(encoding="utf-8") == "{}"


def test_since_keeps_a_linked_months_own_url_and_fills_only_up_to_the_newest_linked_month():
    page = "https://example.org/area/page.html"
    markup = (
        '<a href="csv/eria_jukyu_202503_05.csv">x</a>'
        '<a href="/old/eria_jukyu_202501_05.csv">x</a>'
        '<a href="csv/eria_jukyu_202502_06.csv">x</a>'
    )
    assert jukyu.listed(markup, page, 5) == {
        "202503": "https://example.org/area/csv/eria_jukyu_202503_05.csv",
        "202501": "https://example.org/old/eria_jukyu_202501_05.csv",
    }  # without since, as before
    assert jukyu.listed(markup, page, 5, since="202411") == {
        "202411": "https://example.org/area/csv/eria_jukyu_202411_05.csv",
        "202412": "https://example.org/area/csv/eria_jukyu_202412_05.csv",
        "202501": "https://example.org/old/eria_jukyu_202501_05.csv",
        "202502": "https://example.org/area/csv/eria_jukyu_202502_05.csv",
        "202503": "https://example.org/area/csv/eria_jukyu_202503_05.csv",
    }
    assert jukyu.listed("<html></html>", page, 5, since="202404") == {}


def test_a_templated_page_with_no_anchor_of_its_area_is_a_failed_page_and_the_others_land(
    tmp_path, capsys
):
    client = Client()
    client.pages[jukyu.LISTINGS["hokuriku"]] = '<a href="csv/eria_jukyu_202612_06.csv">x</a>'
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 1
    assert client.files and not [u for u in client.files if u.endswith("_05.csv")]
    assert not list(tmp_path.glob("eria_jukyu_*_05.*"))
    assert list(tmp_path.glob("eria_jukyu_*_08.csv"))
    err = capsys.readouterr().err
    assert (
        f"hokuriku: {jukyu.LISTINGS['hokuriku']}: links no eria_jukyu file of area 05, so the template has no anchor"
        in err
    )


def test_a_templated_month_that_answers_404_is_refused_by_name_and_nothing_is_written(
    tmp_path, capsys
):
    missing = "https://www.rikuden.co.jp/nw/denki-yoho/csv/eria_jukyu_202407_05.csv"

    class Gone(Client):
        def get(self, url):
            if url == missing:
                self.files.append(url)
                raise RuntimeError(f"{url}: HTTP 404")
            return super().get(url)

    client = Gone()
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 1
    assert missing in client.files
    assert not list(tmp_path.glob("eria_jukyu_202407_05.*"))
    assert (tmp_path / "eria_jukyu_202408_05.csv").exists()
    assert "eria_jukyu_202407_05.csv" in capsys.readouterr().err


# ---- FILE_INDEX (Chubu's file list, one zip a fiscal year) and MONTH_TEMPLATE (Chugoku), #1990 ------------------------------------
CHUBU_INDEX = MACHINE_READ["FILE_INDEX"]["chubu"][0]
CHUGOKU = MACHINE_READ["MONTH_TEMPLATE"]["chugoku"][0]
ZIPS = "https://powergrid.chuden.co.jp/denki_yoho_content_data/"


def _zip(fy, names=None):
    """A fiscal year's zip built in memory from synthetic rows: by default its months that have ended at NOW, flat, of area 04."""
    names = names or [f"eria_jukyu_{ym}_04.csv" for ym in jukyu.fiscal_months(fy) if ym < "202612"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in (
            names
        ):  # a fixed date, so the zip's bytes, and their sha256, are the same on every build
            zf.writestr(zipfile.ZipInfo(n, (2026, 1, 1, 0, 0, 0)), _month_csv(n))
    return buf.getvalue()


def _machine_body(url, zips=None):
    if m := re.search(r"eria_jukyu_(\d{4})\.zip$", url):
        return (zips or {}).get(int(m.group(1))) or _zip(int(m.group(1)))
    return _month_csv(url)


@pytest.fixture
def machine_read(monkeypatch, untemplated):
    """FILE_INDEX and MONTH_TEMPLATE as the module declares them, the recorded Chubu file list, and blank LISTINGS pages."""
    for name, value in MACHINE_READ.items():
        monkeypatch.setattr(jukyu, name, value)
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[CHUBU_INDEX] = (PAGES / "chubu_files.json").read_text(encoding="utf-8")
    return pages


def _hold_chugoku_fy2024(folder):
    for ym in jukyu.fiscal_months(2024):  # held flat, prefixed, as on the host
        (folder / f"chugoku_eria_jukyu_{ym}_07.csv").write_bytes(_month_csv(f"eria_jukyu_{ym}_07"))


def test_chubu_lands_from_its_file_index_and_chugoku_from_its_template_and_a_second_run_requests_nothing(
    tmp_path, machine_read
):
    _hold_chugoku_fy2024(tmp_path)
    client = Client(machine_read, _machine_body)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 0
    ended = _months("202504", "202611")
    assert client.files == [f"{ZIPS}eria_jukyu_2025.zip", f"{ZIPS}eria_jukyu_2026.zip"] + [
        CHUGOKU.format(ym=ym) for ym in ended
    ]  # each year's zip once; FY2023 and FY2024 never, for either area
    for code in ("04", "07"):
        assert sorted(p.name for p in tmp_path.glob(f"eria_jukyu_*_{code}.csv")) == [
            f"eria_jukyu_{ym}_{code}.csv" for ym in ended
        ]
    body = (tmp_path / "eria_jukyu_202505_04.csv").read_bytes()
    record = json.loads((tmp_path / "eria_jukyu_202505_04.json").read_text(encoding="utf-8"))
    assert record["url"] == record["archive_url"] == f"{ZIPS}eria_jukyu_2025.zip"
    assert record["archive_sha256"] == hashlib.sha256(_zip(2025)).hexdigest()
    assert record["sha256"] == hashlib.sha256(body).hexdigest() and body == _month_csv(
        "eria_jukyu_202505_"
    )
    assert (record["member"], record["page"], record["utility"]) == (
        "eria_jukyu_202505_04.csv",
        CHUBU_INDEX,
        "chubu",
    )
    templated = json.loads((tmp_path / "eria_jukyu_202505_07.json").read_text(encoding="utf-8"))
    assert templated["url"] == CHUGOKU.format(ym="202505") and "member" not in templated
    assert jukyu.held_years(tmp_path, utility="CHUBU") == [2025]  # the release watcher's trigger
    assert jukyu.held_years(tmp_path, utility="CHUGOKU") == [2024, 2025]
    again = Client(machine_read, _machine_body)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=again, now=NOW) == 0
    assert again.files == []


@pytest.mark.parametrize(
    "member",
    ["eria_jukyu_202604_04.csv", "eria_jukyu_202505_07.csv", "csv/eria_jukyu_202506_04.csv"],
    ids=["another-month", "another-area", "a-path"],
)
def test_a_zip_with_a_member_not_of_its_year_and_area_or_with_a_path_writes_nothing_and_is_named(
    tmp_path, capsys, machine_read, member
):
    _hold_chugoku_fy2024(tmp_path)
    bad = _zip(2025, ["eria_jukyu_202504_04.csv", member])
    client = Client(machine_read, lambda url: _machine_body(url, {2025: bad}))
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 1
    landed = sorted(p.name[11:17] for p in tmp_path.glob("eria_jukyu_*_04.*"))
    assert landed and min(landed) == "202604"  # FY2026 lands from its own zip; nothing of FY2025
    err = capsys.readouterr().err
    assert (
        f"eria_jukyu_2025.zip: {ZIPS}eria_jukyu_2025.zip: member {member!r}" in err
        and "nothing written" in err
    )


@pytest.mark.parametrize("gone, code", [("202611", 0), ("202607", 1)], ids=["newest", "older"])
def test_a_template_month_answering_404_is_not_yet_published_when_newest_and_refused_otherwise(
    tmp_path, capsys, machine_read, gone, code
):
    _hold_chugoku_fy2024(tmp_path)
    missing = CHUGOKU.format(ym=gone)

    class Gone(Client):
        def get(self, url):
            if url == missing:
                self.files.append(url)
                raise RuntimeError(f"{url}: HTTP 404")
            return super().get(url)

    client = Gone(machine_read, _machine_body)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == code
    assert missing in client.files and not list(tmp_path.glob(f"eria_jukyu_{gone}_07.*"))
    assert (tmp_path / "eria_jukyu_202608_07.csv").exists()
    err = capsys.readouterr().err
    assert f"eria_jukyu_{gone}_07.csv: {missing}: HTTP 404" in err
    assert ("not yet published" in err) == (code == 0)


# ---- FILE_INDEX of monthly files: Kansai's filelist.json and Kyushu's eria_jukyu_nendo_list.csv, as read on 2026-12-25 (#2145) -------
KANSAI_INDEX, KYUSHU_INDEX = (MONTH_LISTS[n][0] for n in ("kansai", "kyushu"))
KANSAI_FILES = "https://www.kansai-td.co.jp/interchange/denkiyoho/area-performance/"
KYUSHU_FILES = "https://www.kyuden.co.jp/td_area_jukyu/csv/"
FY_SUFFIX = _w(0x5E74, 0x5EA6)  # the two characters after a row's year


def _kansai_list(drop=(), extra=()):
    """Kansai's filelist.json: `latest` holds FY2026 up to the month in progress, `past` FY2025 to FY2023; `extra` names join FY2025."""

    def group(fy, last=None):
        names = [
            f"eria_jukyu_{ym}_06.csv" for ym in jukyu.fiscal_months(fy) if not last or ym <= last
        ]
        names = [n for n in names if n[11:17] not in drop] + (list(extra) if fy == 2025 else [])
        return {
            "year": str(fy),
            "list": [{"name": n, "label": n[11:17], "size": 123343} for n in names],
        }

    return json.dumps(
        {
            "date": "2026-12-25 09:00:00",
            "latest": [group(2026, "202612")],
            "past": [group(2025), group(2024), group(2023)],
        }
    )


def _kyushu_list(drop=(), swap=None):
    """Kyushu's eria_jukyu_nendo_list.csv: UTF-8, LF, no header; FY2024 to FY2026, the months not out (or in `drop`) as "-"."""
    rows = []
    for fy in (2024, 2025, 2026):
        cells = [
            "-" if ym > "202612" or ym in drop else f"eria_jukyu_{ym}_09.csv"
            for ym in jukyu.fiscal_months(fy)
        ]
        rows.append(",".join([f"{fy}{FY_SUFFIX}", *cells]))
    text = "\n".join(rows) + "\n"
    return text.replace(*swap) if swap else text


@pytest.fixture
def month_lists(monkeypatch, untemplated):
    """FILE_INDEX of Kansai and Kyushu alone, their recorded lists, blank LISTINGS pages, and FY2024 of both held flat, prefixed."""
    monkeypatch.setattr(jukyu, "FILE_INDEX", dict(MONTH_LISTS))
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[KANSAI_INDEX], pages[KYUSHU_INDEX] = _kansai_list(), _kyushu_list()
    return pages


def _hold_fy2024(folder, months=()):
    for name in ("kansai", "kyushu"):
        code = jukyu.AREA[name]
        for ym in [*jukyu.fiscal_months(2024), *months]:
            (folder / f"{name}_eria_jukyu_{ym}_{code:02d}.csv").write_bytes(
                _month_csv(f"eria_jukyu_{ym}_{code:02d}")
            )


def test_kansai_and_kyushu_land_every_ended_month_their_lists_name_and_a_second_run_requests_nothing(
    tmp_path, month_lists
):
    _hold_fy2024(tmp_path, ["202507"])
    month_lists[KANSAI_INDEX] = _kansai_list(extra=["eria_jukyu_202505_09.csv"])
    client = Client(month_lists)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == 0
    ended = [ym for ym in _months("202504", "202611") if ym != "202507"]
    assert client.files == [f"{KANSAI_FILES}eria_jukyu_{ym}_06.csv" for ym in ended] + [
        f"{KYUSHU_FILES}eria_jukyu_{ym}_09.csv" for ym in ended
    ]  # FY2024, the held month, the month in progress and the other area's name never
    for name, code, index in (("kansai", "06", KANSAI_INDEX), ("kyushu", "09", KYUSHU_INDEX)):
        assert sorted(p.name for p in tmp_path.glob(f"eria_jukyu_*_{code}.csv")) == [
            f"eria_jukyu_{ym}_{code}.csv" for ym in ended
        ]
        record = json.loads(
            (tmp_path / f"eria_jukyu_202603_{code}.json").read_text(encoding="utf-8")
        )
        assert (record["utility"], record["page"], record["yyyymm"]) == (name, index, "202603")
        assert "member" not in record
        assert jukyu.held_years(tmp_path, utility=name.upper()) == [
            2024,
            2025,
        ]  # the release watcher's trigger
    again = Client(month_lists)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=again, now=NOW) == 0
    assert again.files == []


@pytest.mark.parametrize("name", ["kansai", "kyushu"])
@pytest.mark.parametrize("gone, code", [("202611", 0), ("202607", 1)], ids=["newest", "older"])
def test_a_month_its_list_lacks_is_not_yet_published_when_newest_and_refused_otherwise(
    tmp_path, capsys, month_lists, name, gone, code
):
    _hold_fy2024(tmp_path)
    index = KANSAI_INDEX if name == "kansai" else KYUSHU_INDEX
    month_lists[index] = (_kansai_list if name == "kansai" else _kyushu_list)(drop=[gone])
    client = Client(month_lists)
    assert jukyu.main(["--fetch"], folder=tmp_path, client=client, now=NOW) == code
    area = f"{jukyu.AREA[name]:02d}"
    assert not [u for u in client.files if f"_{gone}_{area}" in u]
    assert not list(tmp_path.glob(f"eria_jukyu_{gone}_{area}.*"))
    assert (tmp_path / f"eria_jukyu_202608_{area}.csv").exists()
    err = capsys.readouterr().err
    assert f"eria_jukyu_{gone}_{area}.csv: {index} lists no such file" in err
    assert ("not yet published" in err) == (code == 0)


def test_a_name_of_another_area_or_another_fiscal_year_is_left_out():
    swap = ("eria_jukyu_202505_09.csv", "eria_jukyu_202505_06.csv")
    kyushu = jukyu._kyushu_files(_kyushu_list(swap=swap), KYUSHU_INDEX, 9)
    assert "202505" not in kyushu and kyushu["202506"] == f"{KYUSHU_FILES}eria_jukyu_202506_09.csv"
    assert max(kyushu) == "202612" and min(kyushu) == "202404"
    wrong_year = _kyushu_list(swap=("2025" + FY_SUFFIX, "2023" + FY_SUFFIX))
    assert not set(jukyu.fiscal_months(2025)) & set(
        jukyu._kyushu_files(wrong_year, KYUSHU_INDEX, 9)
    )
    kansai = jukyu._kansai_files(_kansai_list(extra=["eria_jukyu_202506_09.csv"]), KANSAI_INDEX, 6)
    assert kansai["202506"] == f"{KANSAI_FILES}eria_jukyu_202506_06.csv"
    assert min(kansai) == "202304" and max(kansai) == "202612"


def test_a_list_that_fails_to_load_is_named_and_the_other_lands(tmp_path, capsys, month_lists):
    _hold_fy2024(tmp_path)
    month_lists[KANSAI_INDEX] = "<!DOCTYPE html><html>moved</html>"
    month_lists[KYUSHU_INDEX] = month_lists[KYUSHU_INDEX].replace("-,-,-", "-,-")
    assert jukyu.main(["--fetch"], folder=tmp_path, client=Client(month_lists), now=NOW) == 1
    assert not list(tmp_path.glob("eria_jukyu_*"))  # a Kyushu row of twelve cells is refused too
    err = capsys.readouterr().err
    assert f"kansai: {KANSAI_INDEX}:" in err and f"kyushu: {KYUSHU_INDEX}:" in err
    month_lists[KYUSHU_INDEX] = _kyushu_list()
    assert jukyu.main(["--fetch"], folder=tmp_path, client=Client(month_lists), now=NOW) == 1
    assert len(list(tmp_path.glob("eria_jukyu_*_09.csv"))) == len(_months("202504", "202611"))
    assert not list(tmp_path.glob("eria_jukyu_*_06.*"))


def test_fetch_takes_no_year_and_no_area(tmp_path):
    with pytest.raises(SystemExit):
        jukyu.main(["--fetch", "--fiscal-year", "2025"], folder=tmp_path, client=Client(), now=NOW)


# ---- schema drift (#1865): a month's layout against its utility's newest held month, a year's months against one another ----
CUT_HEADER = ONE_ROW.splitlines()[0]  # DATE, TIME, demand, PV, PV curtailment
NO_CUT_HEADER = NO_CURTAILMENT.splitlines()[0]  # DATE, TIME, demand, PV
REWORDED = (
    f"DATE,TIME,{AREA_DEMAND},{PV}{ACTUAL},{PV}{CURTAILED}"  # other words, the same columns found
)
UNIT_LINE = PARENT_CHILD.splitlines()[0]  # the 10 MW unit line


def _month_text(header, ym, step=30, unit=None):
    """Four rows of the month `ym`, `step` minutes apart, under `header`, with the unit line above when given."""
    rows = [
        f"{ym[:4]}/{int(ym[4:])}/1,{t // 60}:{t % 60:02d},7000,100,0"
        for t in range(0, 4 * step, step)
    ]
    return "".join(f"{line}\n" for line in ([unit] if unit else []) + [header, *rows])


def _drift_fetch(tmp_path, text):
    """--fetch of Tohoku's 202505 holding `text`, its 202504 held in the one-row layout with curtailment, in MW, every 30 minutes."""
    folder = tmp_path / "area"
    folder.mkdir()
    _file(folder, "eria_jukyu_202504_02.csv", _month_text(CUT_HEADER, "202504"))
    pages = {u: "<html></html>" for u in jukyu.LISTINGS.values()}
    pages[jukyu.LISTINGS["tohoku"]] = '<a href="common/demand/eria_jukyu_202505_02.csv">x</a>'
    code = jukyu.main(
        ["--fetch"], folder=folder, client=Client(pages, lambda url: text.encode("cp932")), now=NOW
    )
    return code, folder


@pytest.mark.usefixtures("untemplated")
@pytest.mark.parametrize(
    "text, said",
    [
        (_month_text(NO_CUT_HEADER, "202505"), "curtailment column lost"),
        (_month_text(CUT_HEADER, "202505", unit=UNIT_LINE), "unit changed from MW to 10 MW"),
        (_month_text(CUT_HEADER, "202505", step=60), "slot changed from 30 to 60 minutes"),
        (  # one DATE_TIME column and no PV column
            f"DATE_TIME,{AREA_DEMAND}\n2025/5/1 0:00,7000\n2025/5/1 0:30,7000\n",
            "anchor changed from DATE,TIME to DATE_TIME, PV column lost, curtailment column lost",
        ),
    ],
)
def test_a_month_whose_layout_changed_writes_nothing_and_is_named(tmp_path, capsys, text, said):
    code, folder = _drift_fetch(tmp_path, text)
    assert code == 1
    assert sorted(p.name for p in folder.iterdir()) == ["eria_jukyu_202504_02.csv"]
    err = capsys.readouterr().err
    assert f"eria_jukyu_202505_02.csv: layout changed from the held 202504: {said}" in err
    assert "nothing written" in err


@pytest.mark.usefixtures("untemplated")
def test_a_reworded_header_whose_columns_are_still_found_lands_and_its_record_carries_the_layout(
    tmp_path,
):
    code, folder = _drift_fetch(tmp_path, _month_text(REWORDED, "202505"))
    assert code == 0
    record = json.loads((folder / "eria_jukyu_202505_02.json").read_text(encoding="utf-8"))
    assert record["layout"] == {
        "anchor": "DATE,TIME",
        "pv": True,
        "curtailment": True,
        "multiplier": 1.0,
        "slot_minutes": 30,
        "slot_end": False,
        "encoding": "cp932",
    }


@pytest.mark.usefixtures("untemplated")
def test_an_accepted_layout_change_lands(tmp_path, monkeypatch):
    monkeypatch.setattr(jukyu, "ACCEPTED_LAYOUT_CHANGES", {("TOHOKU", "202505"): "a test"})
    code, folder = _drift_fetch(tmp_path, _month_text(NO_CUT_HEADER, "202505"))
    assert code == 0 and (folder / "eria_jukyu_202505_02.csv").exists()


def test_drift_ignores_the_encoding_and_an_unknown_slot():
    a = jukyu.Layout("DATE,TIME", True, True, 1.0, 30, False, "cp932")
    assert jukyu.drift(a, jukyu.Layout("DATE,TIME", True, True, 1.0, None, False, "utf-8")) == []


def _year(folder, changed_from=None, header=NO_CUT_HEADER):
    """Tohoku's twelve FY2025 months in `folder`, in the one-row layout with curtailment; from `changed_from` on, under `header`."""
    for ym in jukyu.fiscal_months(2025):
        drifted = changed_from is not None and ym >= changed_from
        _file(folder, f"eria_jukyu_{ym}_02.csv", _month_text(header if drifted else CUT_HEADER, ym))


def test_a_year_whose_months_mix_layouts_is_refused_before_the_database(tmp_path, monkeypatch):
    monkeypatch.setattr(jukyu._db, "psql", lambda *a, **k: pytest.fail("the database was called"))
    _year(tmp_path, changed_from="202510")
    with pytest.raises(SystemExit) as e:
        jukyu.main(["--fiscal-year", "2025", "tohoku"], folder=tmp_path)
    said = str(e.value.code)
    assert (
        "eria_jukyu_202510_02.csv differs from eria_jukyu_202504_02.csv: curtailment column lost"
        in said
    )
    assert "eria_jukyu_202603_02.csv" in said and "eria_jukyu_202509_02.csv" not in said


@pytest.mark.parametrize("accepted", [False, True])
def test_a_year_of_one_layout_or_an_accepted_change_loads_the_same_script(
    tmp_path, monkeypatch, accepted
):
    if accepted:
        monkeypatch.setattr(jukyu, "ACCEPTED_LAYOUT_CHANGES", {("TOHOKU", "202510"): "a test"})
    _year(tmp_path, changed_from="202510" if accepted else None)
    scripts = []

    class Out:
        stdout, stderr = b"COMMIT", b""

    monkeypatch.setattr(
        jukyu._db, "psql", lambda *a, **k: scripts.append(k["input"].decode()) or Out()
    )
    assert jukyu.main(["--fiscal-year", "2025", "tohoku"], folder=tmp_path) == 0
    files, _ = jukyu.year_files(2025, "tohoku", tmp_path)
    rows = jukyu.in_year([r for f in files for r in jukyu.parse(f)], 2025)
    assert scripts == [jukyu.load_script("tohoku", 2025, rows)]
