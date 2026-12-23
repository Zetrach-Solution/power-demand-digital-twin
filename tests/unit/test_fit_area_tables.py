"""dt/ingest/fit_area_tables.py on sheets built here in the workbook's own shape (five header rows, one row per
area, a total row last). The header text is a stand-in, so the test pins its own digest; the real digests are the
module's. No network, no database, no workbook file."""
import datetime as dt
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from srcnorm import norm  # noqa: E402

from dt.ingest import fit_area_tables as f  # noqa: E402

HEADER = [("title",), (None, "unit"), ("h3",), ("h4",), ("h5",)]
TEST_SHA = {t: (f.header_digest(HEADER),) * 6 for t in f.TABLES}
NEW = (100.0, 7.0, 60.0, 10.0, 20.0, 10.0, 15.0, 5.0)      # lt10, of which on-site, ge10, its five bands
TRANSFERRED = (40.0, 6.0, 1.0, 2.0, 1.0, 1.0, 1.0)         # lt10, ge10, its five bands


def _sheet(i, labels, tweak=None):
    vals = NEW if f.SHEETS[i][0] != "installed_transferred" else TRANSFERRED
    rows = [r for r in HEADER]
    for label in labels:
        v = list(vals)
        if tweak:
            v = tweak(i, label, v)
        rows.append((label, *v))
    totals = [sum(r[1 + k] if isinstance(r[1 + k], float) and r[1 + k] == r[1 + k] else 0.0 for r in rows[5:])
              for k in range(len(vals))]
    rows.append((f.TOTAL_LABEL, *totals))
    return rows


def _book(labels, tweak=None, total_tweak=None):
    book = [_sheet(i, labels, tweak) for i in range(6)]
    if total_tweak:
        for sheet in book:
            sheet[-1] = total_tweak(sheet[-1])
    return book


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(f, "AREAS", {"A": (3, 3), "B": (2, 8)})
    return ["PrefA", "PrefB", "PrefC"]


def test_a_workbook_parses_into_one_row_per_area_measure_and_band(small):
    rows, found = f.parse(_book(small), "A", header_sha=TEST_SHA)
    per_area = 4 * len(f.COLUMNS["new"]) + 2 * len(f.COLUMNS["transferred"])
    assert len(rows) == 4 * per_area and found == []
    first = rows[0]
    assert first == ("PrefA", False, "installed_new", "count", "lt10kw", False, 100.0)
    transferred = [r for r in rows if r[2] == "installed_transferred" and r[0] == "PrefA" and r[3] == "count"]
    assert [r[4] for r in transferred] == ["lt10kw", "ge10kw", *f._BANDS_GE10]       # no on-site column there
    assert {r[4] for r in rows if r[5]} == {"lt10kw_with_onsite_generation", *f._BANDS_GE10}
    assert [r for r in rows if r[1]][0][6] == 300.0                                  # the total row, as published


def test_a_layout_that_is_not_the_one_profiled_is_refused(small):
    with pytest.raises(f.Refused, match="layout"):
        f.parse(_book(small), "A")                                                   # the real digests
    with pytest.raises(f.Refused, match="sheets"):
        f.parse(_book(small)[:5], "A", header_sha=TEST_SHA)
    with pytest.raises(f.Refused, match="table"):
        f.parse(_book(small), "C", header_sha=TEST_SHA)                              # the C table is never read


def test_area_rows_must_be_unique_end_in_the_total_and_number_as_expected(small):
    with pytest.raises(f.Refused, match="repeated"):
        f.parse(_book(["PrefA", "PrefA", "PrefC"]), "A", header_sha=TEST_SHA)
    with pytest.raises(f.Refused, match="areas and a total row"):
        f.parse(_book(small[:2]), "A", header_sha=TEST_SHA)
    book = _book(small)
    for sheet in book:
        sheet.append(("trailing note", 1.0))
    with pytest.raises(f.Refused, match="areas and a total row"):
        f.parse(book, "A", header_sha=TEST_SHA)


def test_a_cell_that_is_not_a_non_negative_number_is_refused(small):
    for bad in (None, "-", -1.0, math.nan, True):
        with pytest.raises(f.Refused, match="not a non-negative number"):
            f.parse(_book(small, tweak=lambda i, label, v: [bad] + v[1:] if label == "PrefB" else v), "A", header_sha=TEST_SHA)  # noqa: B023  (the closure runs in this iteration)


def test_the_sources_own_rounding_is_recorded_and_a_gross_difference_refused(small):
    def bands_off(by):
        return lambda i, label, v: v[:2] + [v[2] + by] + v[3:] if label == "PrefB" and i == 2 else v
    rows, found = f.parse(_book(small, tweak=bands_off(1.0)), "A", header_sha=TEST_SHA)
    assert [(c, q, e, g) for c, _, q, e, g in found] == [("bands", "capacity_kw", 61.0, 60.0), ("bands", "capacity_kw", 181.0, 180.0)]
    assert [r[6] for r in rows if r[0] == "PrefB" and r[2] == "installed_new" and r[3] == "capacity_kw" and r[4] == "ge10kw"] == [61.0]
    with pytest.raises(f.Refused, match="rounding"):
        f.parse(_book(small, tweak=bands_off(5000.0)), "A", header_sha=TEST_SHA)


def test_a_total_row_that_the_areas_do_not_add_to_is_recorded_or_refused(small):
    _, found = f.parse(_book(small, total_tweak=lambda t: (t[0], t[1] + 2.0, *t[2:])), "A", header_sha=TEST_SHA)
    assert {c for c, *_ in found} == {"total"} and len(found) == 6
    with pytest.raises(f.Refused, match="total"):
        f.parse(_book(small, total_tweak=lambda t: (t[0], t[1] + 50.0, *t[2:])), "A", header_sha=TEST_SHA)


def test_table_a_is_checked_against_the_sum_of_its_municipalities(small):
    a, _ = f.parse(_book(small), "A", header_sha=TEST_SHA)
    munis = ["PrefAx", "PrefAy", "PrefBx", "PrefCx"]

    def halve(i, label, v):
        return [x / 2 for x in v] if label.startswith("PrefA") else v
    b, _ = f.parse(_book(munis, tweak=halve), "B", header_sha=TEST_SHA)
    n, found = f.check_a_against_b(a, b)
    assert n == 3 * (4 * 8 + 2 * 7) and found == []
    b_off = [r[:6] + (r[6] + 1.0,) if r[0] == "PrefCx" and r[3] == "count" and r[4] == "lt10kw" else r for r in b]
    n, found = f.check_a_against_b(a, b_off)                     # one count more in each of the three count sheets
    assert {(c, q) for c, _, q, *_ in found} == {("a_vs_b", "count")} and len(found) == 3
    b_gross = [r[:6] + (r[6] + 1000.0,) if r[0] == "PrefCx" and r[4] == "lt10kw" else r for r in b]
    with pytest.raises(f.Refused, match="rounding"):
        f.check_a_against_b(a, b_gross)
    with pytest.raises(f.Refused, match="names no Table A prefecture"):
        f.check_a_against_b(a, [("Elsewhere", False, "installed_new", "count", "lt10kw", False, 1.0)])


def test_a_quarter_end_is_the_last_day_of_its_month():
    assert f.quarter_end("2026-03") == dt.date(2026, 3, 31) and f.quarter_end("2025-12") == dt.date(2025, 12, 31)
    assert f.quarter_end("2024-06") == dt.date(2024, 6, 30)
    for bad in ("2026-04", "2026-3", "", None):
        with pytest.raises(f.Refused):
            f.quarter_end(bad)


def test_the_load_replaces_one_quarter_of_one_table_in_one_transaction(small):
    rows, _ = f.parse(_book(small), "A", header_sha=TEST_SHA)
    sql = f.load_script(dt.date(2026, 3, 31), "A", rows, small, "A_2026-03.xlsx", "b" * 64, 12)
    assert sql.startswith("BEGIN;\nDELETE FROM public_data.fit_area_pv WHERE snapshot_end = '2026-03-31' AND table_code = 'A';")
    assert "FROM STDIN WITH (FORMAT csv);" in sql and "\n\\.\n" in sql and sql.rstrip().endswith("COMMIT;")
    data = sql.split("FROM STDIN WITH (FORMAT csv);\n", 1)[1].split("\n\\.\n", 1)[0].split("\n")
    assert len(data) == len(rows) and data[0] == "2026-03-31,A,PrefA,PrefA,f,installed_new,count,lt10kw,f,100.0,A_2026-03.xlsx," + "b" * 64 + ",12"
    assert f"<> {len(rows)} THEN" in sql and "WHERE ingestion_id = 12" in sql
    assert "DROP" not in sql and "CREATE" not in sql


def test_a_label_with_a_comma_or_quote_is_quoted_for_copy():
    sql = f.load_script(dt.date(2026, 3, 31), "B", [('X, "Y"', False, "certified_new", "count", "lt10kw", False, 1.0)],
                        ["X"], "B_2026-03.xlsx", "c" * 64, 1)
    assert '\n2026-03-31,B,"X, ""Y""",X,f,' in sql


def test_the_load_refuses_input_that_is_not_plain(small):
    rows, _ = f.parse(_book(small), "A", header_sha=TEST_SHA)
    q = dt.date(2026, 3, 31)
    for args in ((q, "A", rows, small, "A_2026-03.xlsx", "nope", 1), (q, "C", rows, small, "C.xlsx", "a" * 64, 1),
                 (q, "A", [], small, "A_2026-03.xlsx", "a" * 64, 1), ("2026-03-31", "A", rows, small, "A_2026-03.xlsx", "a" * 64, 1),
                 (q, "A", rows, small, "../x;DROP.xlsx", "a" * 64, 1), (q, "A", rows, ["Elsewhere"], "A_2026-03.xlsx", "a" * 64, 1)):
        with pytest.raises(f.Refused):
            f.load_script(*args)
    with pytest.raises(f.Refused):
        f.load_script(q, "A", rows, small, "A_2026-03.xlsx", "a" * 64, 1, target="public_data.x; DROP")


def test_each_row_takes_its_prefecture_from_its_label_and_a_total_row_keeps_its_own(small):
    a, _ = f.parse(_book(small), "A", header_sha=TEST_SHA)
    prefs = f.prefectures(a)
    assert sorted(prefs) == small
    assert f.prefecture_of("PrefB", False, prefs) == "PrefB" and f.prefecture_of("PrefBx", False, prefs) == "PrefB"
    assert f.prefecture_of(f.TOTAL_LABEL, True, prefs) == f.TOTAL_LABEL
    long_first = f.prefectures([("Kyo", False), ("Kyoto", False), ("Osaka", False)])
    assert long_first[0] == "Kyoto" and f.prefecture_of("Kyotocity", False, long_first) == "Kyoto"   # the whole name wins
    with pytest.raises(f.Refused, match="names no Table A prefecture"):
        f.prefecture_of("Nowhere", False, prefs)
    with pytest.raises(f.Refused, match="prefectures in Table A"):
        f.prefectures(a[:8])                                                   # one prefecture's rows only


def test_only_xlsx_is_read():
    with pytest.raises(f.Refused, match="only .xlsx"):
        f.read_workbook("data/fit_area_tables/A/A_2017-12.xls")


def test_the_catalogue_row_states_the_terms_the_source_and_the_processing():
    assert "Government Standard Terms of Use 2.0" in f.LICENSE and "CC BY 4.0" in f.LICENSE
    assert f.OFFICIAL_URL in f.LICENSE and "processed" in f.LICENSE
    assert f.RAW == ("fit_area_tables",)                    # its own directory, beside no barred family


def test_a_load_without_the_write_opt_in_stops_before_reading_anything(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(f, "pinned_workbooks", lambda root: pytest.fail("a workbook was looked for"))
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        f.main(["--load"])


def test_the_retrieval_record_must_name_the_same_table_and_quarter(tmp_path):
    book = tmp_path / "A_2026-03.xlsx"
    rec = {"table": "A", "content_disposition": 'inline; filename="A_pref202603.xlsx"'}
    book.with_suffix(".json").write_text(__import__("json").dumps(rec), encoding="utf-8")
    assert f.published_name_matches(book, "A", "2026-03")["table"] == "A"
    for table, period in (("A", "2025-12"), ("B", "2026-03")):
        with pytest.raises(f.Refused, match="retrieval record"):
            f.published_name_matches(book, table, period)


def test_a_corrected_edition_keeps_its_prefixed_name_but_not_another_quarter(tmp_path):
    book = tmp_path / "A_2018-09.xlsx"
    rec = {"table": "A", "content_disposition": 'inline; filename="%E3%80%90X%E3%80%91A_pref201809.xlsx"'}
    book.with_suffix(".json").write_text(__import__("json").dumps(rec), encoding="utf-8")
    assert f.published_name_matches(book, "A", "2018-09")
    rec["content_disposition"] = 'inline; filename="B_city201809.xlsx"'
    book.with_suffix(".json").write_text(__import__("json").dumps(rec), encoding="utf-8")
    with pytest.raises(f.Refused):
        f.published_name_matches(book, "A", "2018-09")


def test_a_total_row_that_is_not_last_is_refused(small):
    book = _book(small)
    for sheet in book:
        sheet.insert(5, sheet.pop())                       # the total row moved above the areas
    with pytest.raises(f.Refused, match="a total row"):
        f.parse(book, "A", header_sha=TEST_SHA)
    book = _book(small + ["PrefD"])
    for sheet in book:
        sheet[-2] = (f.TOTAL_LABEL, *sheet[-2][1:])        # two total rows
    with pytest.raises(f.Refused, match="a total row"):
        f.parse(book, "A", header_sha=TEST_SHA)


SHA_A, SHA_B = "a" * 64, "b" * 64


def _parsed():
    """main's `parsed` for two quarters, rows stood in by their count."""
    return {("A", "2017-06"): (pathlib.Path("A_2017-06.xlsx"), SHA_A, [()] * 3, []),
            ("B", "2017-06"): (pathlib.Path("B_2017-06.xlsx"), SHA_B, [()] * 5, []),
            ("A", "2018-06"): (pathlib.Path("A_2018-06.xlsx"), SHA_A, [()] * 3, []),
            ("B", "2018-06"): (pathlib.Path("B_2018-06.xlsx"), SHA_B, [()] * 5, [])}


def _batch(bid, name, sha, rows, status="success", landed=None):
    return (str(bid), status, f"{name} sha256={sha}", str(rows), str(rows if landed is None else landed))


def test_a_load_that_stopped_part_way_resumes_after_the_workbooks_it_loaded():
    batches = [_batch(49, "A_2017-06.xlsx", SHA_A, 3), _batch(50, "B_2017-06.xlsx", SHA_B, 5)]
    done, left = f.resume_plan(_parsed(), batches, "8")
    assert done == {("A", "2017-06"): 49, ("B", "2017-06"): 50}
    assert left == [("A", "2018-06"), ("B", "2018-06")]
    assert f.resume_plan(_parsed(), [], "0") == ({}, [("A", "2017-06"), ("B", "2017-06"), ("A", "2018-06"), ("B", "2018-06")])


def test_a_failed_batch_with_no_rows_is_left_and_its_workbook_loaded():
    batches = [_batch(49, "A_2017-06.xlsx", SHA_A, 3), _batch(57, "B_2017-06.xlsx", SHA_B, 0, status="failed")]
    done, left = f.resume_plan(_parsed(), batches, "3")
    assert done == {("A", "2017-06"): 49} and ("B", "2017-06") in left


@pytest.mark.parametrize("batches, table_rows, says", [
    ([_batch(49, "A_2017-06.xlsx", SHA_A, 3)], "4", "success batches account for 3"),
    ([_batch(49, "A_2017-06.xlsx", SHA_A, 3), _batch(57, "B_2017-06.xlsx", SHA_B, 0, "failed", 2)], "5", "still hold rows"),
    ([_batch(49, "A_2017-06.xlsx", SHA_A, 3, landed=2), _batch(50, "B_2017-06.xlsx", SHA_B, 0, landed=1)], "3", "rows carry it"),
    ([_batch(49, "A_2017-06.xlsx", SHA_A, 3), _batch(51, "A_2017-06.xlsx", SHA_A, 3)], "6", "two success batches"),
    ([_batch(49, "A_2017-06.xlsx", SHA_B, 3)], "3", "the pinned file is"),
    ([_batch(49, "A_2017-06.xlsx", SHA_A, 4)], "4", "parses to 3"),
    ([_batch(49, "A_2017-09.xls", SHA_A, 3)], "3", "not a workbook read"),
    ([("49", "success", None, "3", "3")], "3", "not a workbook read"),
])
def test_a_resume_is_refused_when_the_table_and_the_batches_disagree(batches, table_rows, says):
    with pytest.raises(f.Refused, match=says):
        f.resume_plan(_parsed(), batches, table_rows)


def test_the_batch_insert_goes_on_stdin_not_the_command_line():
    """2026-10-29: a quarter's discrepancy list in load_spec passed Windows' command-line limit through db.text."""
    src = pathlib.Path(f.__file__).read_text(encoding="utf-8")
    load = src[src.index("    for t, period in left:"):src.index('if __name__ == "__main__":')]
    assert "RAW_INGESTION_SQL" in load and "db.text(" not in load
    assert f.RAW_INGESTION_SQL.startswith("INSERT INTO metadata.raw_ingestion")
    assert norm('db.psql(["-v", "ON_ERROR_STOP=1", "-qtA"], strict=True, capture_output=True, input=') in norm(load)


# ---- the fetch (#1734): the page as recorded on 2026-12-23, workbooks served by an injected opener -----------------
PAGE = (ROOT / "tests" / "fixtures" / "fit_portal_summary.html").read_bytes()
DL = "https://www.fit-portal.go.jp/servlet/servlet.FileDownload?file="
URLS = {("A", "2026-06"): DL + "015hA000001K8FN", ("B", "2026-06"): DL + "015hA000001K8Ib",
        ("A", "2026-03"): DL + "015hA000001J0aA", ("B", "2026-03"): DL + "015hA000001J0bB"}
BOOK = b"PK\x03\x04 a workbook"


class _Resp:
    def __init__(self, body, headers):
        self._b, self.status, self.headers = body, 200, headers

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Portal:
    """robots.txt as the site serves it, the summary page, and each workbook with the name `names` gives it."""

    def __init__(self, names=None, body=BOOK):
        self.calls, self.body = [], body
        self.names = names or {u: f'attachment; filename="{t}_{"pref" if t == "A" else "city"}{p.replace("-", "")}.xlsx"'
                               for (t, p), u in URLS.items()}

    def __call__(self, url, timeout, headers=None):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return _Resp(b"User-agent: *\nDisallow: */secur/forgotpassword.jsp?*\nAllow: /\n", {})
        if url == f.OFFICIAL_URL:
            return _Resp(PAGE, {"Content-Type": "text/html; charset=UTF-8"})
        return _Resp(self.body, {"Content-Disposition": self.names[url], "ETag": '"e1"', "Last-Modified": "Wed, 19 Nov 2026"})

    def files(self):
        return [u for u in self.calls if "FileDownload" in u]


def _fetch(tmp_path, portal):
    from dt.ingest.polite_http import PoliteClient

    client = PoliteClient(gap=0, opener=portal, sleep=lambda s: None)
    return f.fetch(tmp_path, client, now=dt.datetime(2026, 12, 23, tzinfo=dt.UTC))


def _hold(tmp_path, *keys):
    for t, p in keys:
        d = tmp_path / "data" / "fit_area_tables" / t
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{t}_{p}.xlsx").write_bytes(b"held")


def test_the_page_lists_tables_a_and_b_by_quarter_end_and_never_table_c():
    assert f.listed(PAGE.decode()) == URLS


def test_fetch_lands_only_the_listed_quarters_data_lacks_and_a_second_run_requests_nothing(tmp_path):
    import hashlib
    import json

    _hold(tmp_path, ("A", "2026-03"), ("B", "2026-03"))
    portal = _Portal()
    landed, refused = _fetch(tmp_path, portal)
    assert refused == [] and portal.files() == [URLS[("A", "2026-06")], URLS[("B", "2026-06")]]
    assert [p.name for p in landed] == ["A_2026-06.xlsx", "B_2026-06.xlsx"]
    rec = json.loads(landed[1].with_suffix(".json").read_text(encoding="utf-8"))
    assert landed[1].read_bytes() == BOOK and rec == {
        "table": "B", "period": "2026-06", "url": URLS[("B", "2026-06")],
        "content_disposition": 'attachment; filename="B_city202606.xlsx"', "sha256": hashlib.sha256(BOOK).hexdigest(),
        "size_bytes": len(BOOK), "retrieved_at": "2026-12-23T00:00:00+00:00", "last_modified": "Wed, 19 Nov 2026",
        "etag": '"e1"', "method": "fit_area_tables --fetch"}
    assert f.published_name_matches(landed[1], "B", "2026-06")           # the record the loader reads
    assert (tmp_path / "data" / "fit_area_tables" / "A" / "A_2026-03.xlsx").read_bytes() == b"held"
    again = _Portal()
    assert _fetch(tmp_path, again) == ([], []) and again.files() == []


def test_a_body_naming_another_month_or_that_is_html_writes_nothing_and_is_named(tmp_path):
    _hold(tmp_path, ("A", "2026-03"), ("B", "2026-03"), ("B", "2026-06"))
    portal = _Portal(names=dict.fromkeys(URLS.values(), 'attachment; filename="A_pref202603.xlsx"'))
    landed, refused = _fetch(tmp_path, portal)
    assert landed == [] and len(refused) == 1 and refused[0].startswith("A_2026-06.xlsx:") and "nothing written" in refused[0]
    landed, refused = _fetch(tmp_path, _Portal(body=b"<!DOCTYPE html><html>sign in</html>"))
    assert landed == [] and refused[0].startswith("A_2026-06.xlsx:") and "HTML" in refused[0]
    assert sorted(p.name for p in (tmp_path / "data" / "fit_area_tables" / "A").iterdir()) == ["A_2026-03.xlsx"]


def test_a_refused_fetch_stops_the_run_before_anything_is_read_or_loaded(monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(f, "fetch", lambda root, client: ([], ["A_2026-06.xlsx: refused"]))
    monkeypatch.setattr(f, "pinned_workbooks", lambda root: pytest.fail("a workbook was read after a refused fetch"))
    with pytest.raises(SystemExit, match="A_2026-06.xlsx: refused"):
        f.main(["--fetch", "--load"])


def test_a_landed_workbook_the_manifest_does_not_pin_is_never_read_or_loaded(tmp_path, monkeypatch):
    # landing is not loading: the manifest stays the only voucher (SO-5), whatever the retrieval record says
    from dt.ingest import flow_source_hash as fsh

    _hold(tmp_path, ("A", "2026-03"), ("B", "2026-03"))
    landed, refused = _fetch(tmp_path, _Portal())
    assert refused == [] and len(landed) == 2                                # the record carries the fetcher's sha256
    held = {f"fit_area_tables/{t}/{t}_2026-03.{s}": (4, "0" * 64) for t in "AB" for s in ("xlsx", "json")}
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(f, "fetch", lambda root, client: ([], []))
    monkeypatch.setattr(f, "pinned_workbooks", lambda root: {("A", "2026-06"): landed[0], ("B", "2026-06"): landed[1]})
    monkeypatch.setattr(fsh, "load_manifest", lambda root: held)
    monkeypatch.setattr(f, "read_workbook", lambda p: pytest.fail("an unpinned workbook was read"))
    with pytest.raises(SystemExit, match=r"does not pin fit_area_tables/A/A_2026-06\.json, .*B_2026-06\.xlsx; run"):
        f.main(["--fetch", "--load"], root=tmp_path)
