"""dt/ingest/estat_municipal_stats.py: housing (2023) and manufacturing (2020, 2025) by municipality from e-Stat workbooks, loaded through dlt on
its duckdb destination in tmp_path: no server, no network.

The fixtures are small xlsx workbooks built here with openpyxl in the layout the loader configures for each file: title rows, header rows
with a merged upper label, the national and prefecture rows beside the municipalities, a suppressed cell marked X and one marked with a dash,
a code written as a number, a note under a blank row; for manufacturing, the municipality code written once per block, the industry code with
its name, the total row, a money figure with a triangle for its minus sign, and the unit in the header. The Japanese labels are escapes, so
that no literal CJK character is committed (the language rule).
"""

import io
import json

import dlt
import duckdb
import openpyxl
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed

from dt.ingest import estat_municipal_stats as ms

# The Japanese terms of the fixtures, in English: total dwellings, occupied, owned, rented, vacant; nation, a prefecture, a ward, a city;
# establishments, employees, persons, shipments, value added, 10,000 yen, million yen, manufacturing total, food, beverages, total; a note.
TOTAL_DWELLINGS = "\u4f4f\u5b85\u7dcf\u6570"
OCCUPIED = "\u5c45\u4f4f\u4e16\u5e2f\u3042\u308a"
OWNED = "\u6301\u3061\u5bb6"
RENTED = "\u501f\u5bb6"
VACANT = "\u7a7a\u304d\u5bb6"
NATION = "\u5168\u56fd"
NAME = "\u540d"  # a placeholder area name
ESTABLISHMENTS = "\u4e8b\u696d\u6240\u6570"
EMPLOYEES = "\u5f93\u696d\u8005\u6570"
PERSONS = "(\u4eba)"
SHIPMENTS = "\u88fd\u9020\u54c1\u51fa\u8377\u984d\u7b49"
VALUE_ADDED = "\u4ed8\u52a0\u4fa1\u5024\u984d"
TEN_THOUSAND_YEN = "(\u4e07\u5186)"
MILLION_YEN = "(\u767e\u4e07\u5186)"
MFG_TOTAL = "\u88fd\u9020\u696d\u8a08"
FOOD = "09 \u98df\u6599\u54c1\u88fd\u9020\u696d"
TOTAL = "\u8a08"
NOTE = "\u6ce8"
TRIANGLE = "\u25b3"


def _book(sheets):
    """xlsx bytes of {sheet name: (cells {ref: value}, merged ranges)}."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, (cells, merged) in sheets.items():
        ws = wb.create_sheet(name)
        for ref, v in cells.items():
            ws[ref] = v
        for m in merged:
            ws.merge_cells(m)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _housing_cells(edit=None):
    cells = {
        "A1": "title",
        "C9": TOTAL_DWELLINGS,
        "D9": OCCUPIED,
        "D10": OWNED,
        "E10": RENTED,
        "F9": VACANT,
    }
    data = [
        ("00000", NATION, 1000, 600, 300, 100),
        ("13000", NAME, 400, 250, 100, 50),
        ("14000", NAME, 600, 350, 200, 50),
        ("13101", NAME, 30, 10, "X", 5),
        (1100, NAME, 20, "-", "1,500", 5),
    ]
    for n, row in enumerate(data, start=12):
        for letter, v in zip("ABCDEF", row, strict=True):
            cells[f"{letter}{n}"] = v
    cells["A18"] = NOTE + " 13101"  # a note under the blank row 17
    if edit:
        edit(cells)
    return cells


def _housing(edit=None, sheet="Sheet1"):
    return _book({sheet: (_housing_cells(edit), ["D9:E9"])})


def _manufacturing_cells(money=TEN_THOUSAND_YEN, edit=None):
    cells = {
        "A1": "title",
        "E5": ESTABLISHMENTS,
        "F5": EMPLOYEES,
        "F6": PERSONS,
        "G5": SHIPMENTS,
        "G6": money,
        "H5": VALUE_ADDED,
        "H6": money,
    }
    data = [
        ("00000", NATION, MFG_TOTAL, 100, 2000, 500000, 150000),
        (None, None, FOOD, 40, 800, 200000, 60000),
        (None, None, "10", 60, 1200, 300000, "X"),
        (13101, NAME, TOTAL, 5, 50, 10000, TRIANGLE + "200"),
        (None, None, FOOD, "X", "X", "X", "X"),
    ]
    for n, row in enumerate(data, start=7):
        for letter, v in zip("ABCEFGH", row[:3] + row[3:], strict=True):
            if v is not None:
                cells[f"{letter}{n}"] = v
    if edit:
        edit(cells)
    return cells


def _manufacturing(key, money=None, edit=None):
    money = money or (TEN_THOUSAND_YEN if key == ms.MANUFACTURES_2020 else MILLION_YEN)
    sheet = ms.SHEET_2020 if key == ms.MANUFACTURES_2020 else "Sheet1"
    return _book({sheet: (_manufacturing_cells(money, edit), [])})


def _files():
    """{dataset key: [(File, raw)]}, every workbook of every dataset; the six housing workbooks share the fixture."""
    out = {ms.HOUSING: [(f, _housing()) for f in ms.DATASETS[ms.HOUSING]["files"]]}
    for key in ms.MANUFACTURING:
        out[key] = [(f, _manufacturing(key)) for f in ms.DATASETS[key]["files"]]
    return out


def _profiles():
    return {key: ms.profile(ms.DATASETS[key], files) for key, files in _files().items()}


def _data(batch=7, mutate=None):
    files, profiles = _files(), _profiles()
    data = {
        t: [
            r
            for page in ms.items(
                t, ms.scan(ms.DATASETS[ms.DATASET_OF[t]], files[ms.DATASET_OF[t]]), batch
            )
            for r in page
        ]
        for t in ms.DATA_TABLES
    }
    if mutate:
        mutate(data)
    return data | {t: profiles[ms.DATASET_OF[t]]["lookup"] for t in ms.LOOKUPS}


def _parse(key, raw, layout=None):
    ds = ms.DATASETS[key]
    f = ds["files"][0] if layout is None else ds["files"][0] | {"layout": layout}
    return ms.parse(ds, f, raw)


@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(
        credentials=str(tmp_path / "warehouse.duckdb"), **ms.ec.destination_options()
    )
    return ms.run(data, destination, tmp_path / f"work_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
def test_a_housing_workbook_is_one_row_per_municipality_and_indicator_with_the_merged_header_carried():
    indicators, industries, rows = _parse(ms.HOUSING, _housing())
    sid = ms.DATASETS[ms.HOUSING]["files"][0]["stat_inf_id"]
    assert indicators == {
        f"{sid}_001": (1, (TOTAL_DWELLINGS,)),
        f"{sid}_002": (2, (OCCUPIED, OWNED)),
        f"{sid}_003": (3, (OCCUPIED, RENTED)),
        f"{sid}_004": (4, (VACANT,)),
    }
    assert industries == {} and len(rows) == 5 * 4
    assert [r["municipality_code"] for r in rows[::4]] == [
        "00000",
        "13000",
        "14000",
        "13101",
        "01100",
    ]  # as published, a number padded
    assert {(r["municipality_code_vintage"], r["reference_period"]) for r in rows} == {
        ("2023-10-01", "2023-10-01")
    }
    assert set(rows[0]) == {
        "municipality_code",
        "municipality_code_vintage",
        "reference_period",
        "indicator_code",
        "value",
        "suppressed",
        "mark",
    }


def test_a_suppressed_cell_is_null_with_the_flag_and_its_mark_and_never_imputed():
    _, _, rows = _parse(ms.HOUSING, _housing())
    sid = ms.DATASETS[ms.HOUSING]["files"][0]["stat_inf_id"]
    cell = {
        (r["municipality_code"], r["indicator_code"]): (r["value"], r["suppressed"], r["mark"])
        for r in rows
    }
    assert cell["13101", f"{sid}_003"] == (None, True, "X")
    assert cell["01100", f"{sid}_002"] == (
        None,
        True,
        "-",
    )  # the dash, as the source marks a suppressed cell
    assert cell["01100", f"{sid}_003"] == (
        1500.0,
        False,
        None,
    )  # a number written as text, with its comma
    assert cell["00000", f"{sid}_001"] == (1000.0, False, None)


def test_a_manufacturing_workbook_has_the_industry_the_measures_and_their_periods():
    for key in ms.MANUFACTURING:
        ds = ms.DATASETS[key]
        indicators, industries, rows = _parse(key, _manufacturing(key))
        sid = ds["files"][0]["stat_inf_id"]
        assert [parts for _, parts in indicators.values()] == [
            (ESTABLISHMENTS,),
            (EMPLOYEES, PERSONS),
            (SHIPMENTS, TEN_THOUSAND_YEN if key == ms.MANUFACTURES_2020 else MILLION_YEN),
            (VALUE_ADDED, TEN_THOUSAND_YEN if key == ms.MANUFACTURES_2020 else MILLION_YEN),
        ]
        assert industries == {"00": MFG_TOTAL, "09": FOOD[3:], "10": None}
        assert len(rows) == 5 * 4
        cell = {(r["municipality_code"], r["industry_code"], r["indicator_code"]): r for r in rows}
        assert [r["municipality_code"] for r in rows[::4]] == [
            "00000",
            "00000",
            "00000",
            "13101",
            "13101",
        ]  # the code written once per block
        assert cell["13101", "00", f"{sid}_004"]["value"] == -200.0  # the triangle is a minus sign
        assert (
            cell["00000", "10", f"{sid}_004"]["suppressed"]
            and cell["13101", "09", f"{sid}_001"]["value"] is None
        )
        periods = {r["indicator_code"]: r["reference_period"] for r in rows}
        assert periods == {
            f"{sid}_001": ds["count_period"],
            f"{sid}_002": ds["count_period"],
            f"{sid}_003": ds["money_period"],
            f"{sid}_004": ds["money_period"],
        }
        assert (ds["count_period"], ds["money_period"]) == (
            ("2020-06-01", "2019") if key == ms.MANUFACTURES_2020 else ("2025-06-01", "2024")
        )


def test_the_lookups_carry_the_japanese_label_the_english_label_the_unit_and_the_industries():
    profiles = _profiles()
    housing = [r for r in profiles[ms.HOUSING]["lookup"] if r["stat_inf_id"] == "000040209842"]
    assert [(r["label_ja"], r["label_en"], r["unit"]) for r in housing] == [
        (TOTAL_DWELLINGS, "dwellings, total", "dwellings"),
        (f"{OCCUPIED} / {OWNED}", "occupied, owned", "dwellings"),
        (f"{OCCUPIED} / {RENTED}", "occupied, rented", "dwellings"),
        (VACANT, "vacant", "dwellings"),
    ]
    assert (
        len(profiles[ms.HOUSING]["lookup"]) == 6 * 4
    )  # one per indicator of each of the six workbooks
    for key, unit in ((ms.MANUFACTURES_2020, "10,000 yen"), (ms.MANUFACTURING_2025, "million yen")):
        lookup = profiles[key]["lookup"]
        assert [(r["label_en"], r["unit"]) for r in lookup if r["dimension"] == "indicator"] == [
            ("establishments", "establishments"),
            ("employees", "persons"),
            ("value of manufactured goods shipments etc.", unit),
            ("value added", unit),
        ]
        assert [(r["code"], r["label_en"]) for r in lookup if r["dimension"] == "industry"] == [
            ("00", "manufacturing, total"),
            ("09", "food"),
            ("10", "beverages, tobacco and feed"),
        ]


def test_the_english_label_is_left_empty_where_the_terms_do_not_cover_a_part():
    ds = ms.DATASETS[ms.HOUSING]
    assert ms.label_en(ds, (OCCUPIED, "?")) == (None, "dwellings")
    assert ms.housing_part_en("1980\u5e74\u4ee5\u524d") == "built 1980 or earlier"
    assert ms.housing_part_en("1981\uff5e1990\u5e74") == "built 1981 to 1990"
    assert ms.housing_part_en("3\uff5e5\u968e\u5efa") == "3 to 5 storeys"
    assert ms.housing_part_en("1\u968e\u5efa") == "1 storey"
    assert ms.housing_part_en("6\u968e\u5efa\u4ee5\u4e0a") == "6 storeys or more"
    mfg = ms.DATASETS[ms.MANUFACTURES_2020]
    assert ms.label_en(mfg, (SHIPMENTS, TOTAL)) == (
        "value of manufactured goods shipments etc., total",
        "10,000 yen",
    )
    assert ms.label_en(mfg, (SHIPMENTS, OWNED)) == (None, "10,000 yen")


def test_a_row_class_makes_part_of_the_indicator_and_its_label():
    layout = ms.DATASETS[ms.HOUSING]["files"][0]["layout"] | {"row_class_col": "B"}
    raw = _housing(lambda c: c.update({"B12": OWNED, "B13": RENTED, "A13": "00000"}))
    indicators, _, rows = _parse(ms.HOUSING, raw, layout)
    sid = ms.DATASETS[ms.HOUSING]["files"][0]["stat_inf_id"]
    assert indicators[f"{sid}_01_001"] == (1, (OWNED, TOTAL_DWELLINGS))
    assert indicators[f"{sid}_02_004"] == (4, (RENTED, VACANT))
    assert len({(r["municipality_code"], r["indicator_code"]) for r in rows}) == len(rows)


def test_the_national_figure_is_the_national_row_else_the_prefecture_sum_never_the_municipalities():
    _, _, rows = _parse(ms.HOUSING, _housing())
    sid = ms.DATASETS[ms.HOUSING]["files"][0]["stat_inf_id"]
    assert ms.national(rows, f"{sid}_001") == (1000, "national row")
    no_nation = [r for r in rows if r["municipality_code"] != "00000"]
    assert ms.national(no_nation, f"{sid}_001") == (1000, "sum of 2 prefecture rows")
    assert (
        ms.national(
            [r for r in no_nation if not r["municipality_code"].endswith("000")], f"{sid}_001"
        )[0]
        is None
    )


def test_the_check_prints_the_counts_and_the_national_figures():
    lines = ms.summary(_profiles())
    assert lines[0] == "housing_2023 000040209842: 20 rows, 5 codes, 4 indicators, 2 suppressed"
    assert (
        lines[1]
        == "housing_2023 000040209842_001 dwellings, total (dwellings, 2023-10-01): 1000 (national row)"
    )
    assert "housing_2023: 120 rows; no English label: -" in lines
    assert "manufactures_2020 000032115236: 20 rows, 2 codes, 4 indicators, 5 suppressed" in lines
    assert (
        "manufactures_2020 000032115236_003 value of manufactured goods shipments etc. (10,000 yen, 2019): 500000 (national row)"
        in lines
    )
    assert (
        "manufacturing_2025 000040480531_004 value added (million yen, 2024): 150000 (national row)"
        in lines
    )


def _shifted(key):
    layout = ms.DATASETS[key]["files"][0]["layout"]
    return layout | {"first_data_row": layout["first_data_row"] + 1}


@pytest.mark.parametrize(
    "build, match",
    [
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"A14": "Tokyo"}))),
            "not a five-digit municipality code",
        ),
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"A14": "011002"}))),
            "not a five-digit municipality code",
        ),
        (
            lambda: _parse(ms.HOUSING, _housing(), _shifted(ms.HOUSING)),
            "above the configured first data row",
        ),
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"D13": "n/a"}))),
            "neither a number nor a suppression mark",
        ),
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.pop("D13"))),
            "neither a number nor a suppression mark",
        ),
        (lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"A14": "13000"}))), "repeats"),
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"A18": "13102", "C18": 1}))),
            "the data are split",
        ),
        (
            lambda: _parse(ms.HOUSING, _housing(lambda c: c.update({"G12": 1, "G11": None}))),
            "has no label",
        ),
        (
            lambda: _parse(ms.HOUSING, _book({"a": ({"A1": 1}, []), "b": ({"A1": 1}, [])})),
            "names no sheet",
        ),
        (lambda: _parse(ms.HOUSING, b"\xd0\xcf\x11\xe0 an xls"), "not an xlsx workbook"),
        (lambda: _parse(ms.MANUFACTURES_2020, _manufacturing(ms.MANUFACTURING_2025)), "no sheet"),
        (
            lambda: _parse(
                ms.MANUFACTURES_2020,
                _manufacturing(ms.MANUFACTURES_2020, edit=lambda c: c.update({"C9": "food"})),
            ),
            "neither a two-digit industry code",
        ),
        (
            lambda: _parse(
                ms.MANUFACTURES_2020,
                _manufacturing(ms.MANUFACTURES_2020, edit=lambda c: c.update({"E5": "other"})),
            ),
            "names no measure the loader knows",
        ),
        (
            lambda: _parse(
                ms.MANUFACTURES_2020,
                _manufacturing(ms.MANUFACTURES_2020, edit=lambda c: c.update({"C9": FOOD})),
            ),
            "repeats",
        ),
    ],
)
def test_a_workbook_that_differs_from_its_layout_is_refused(build, match):
    with pytest.raises(ms.Refused, match=match):
        build()


# ---- the files on disk -------------------------------------------------------------------------------------------------------------------
class _Client:
    """The polite client's interface: a workbook for fileKind 0, a PDF for fileKind 2."""

    def __init__(self):
        self.asked = []

    def get(self, url):
        self.asked.append(url)
        return (b"%PDF-1.7" if url.endswith("fileKind=2") else _housing()), {}


def test_fetch_keeps_every_file_once_and_read_needs_every_one_pinned(tmp_path):
    import datetime as dt

    client = _Client()
    record = ms.fetch(tmp_path, client, now=dt.datetime(2026, 12, 16, tzinfo=dt.UTC))
    base = tmp_path / "data" / "estat" / "municipal_stats"
    assert client.asked == [
        ms.FILE_URL.format(stat_inf_id=s, file_kind=k) for _, s, k in ms.documents()
    ]
    assert (
        len(client.asked) == 6 + 1 + 1 + 1
    )  # six housing workbooks, the 2020 workbook and its notes, the 2025 workbook
    assert (base / "000032115234.pdf").read_bytes() == b"%PDF-1.7"
    assert (
        json.loads((base / "retrieval.json").read_text(encoding="utf-8"))["retrieved_at"]
        == "2026-12-16T00:00:00+00:00"
    )
    assert record["files"][-1] == "000040480531.xlsx"
    ms.fetch(tmp_path, client)
    assert len(client.asked) == 9  # nothing asked twice
    verified = []
    pinned = ms.read(tmp_path, verify=verified.append)
    assert len(verified) == 9 and [f["stat_inf_id"] for f, _ in pinned[ms.MANUFACTURES_2020]] == [
        "000032115236"
    ]
    (base / "000040480531.xlsx").unlink()
    with pytest.raises(SystemExit, match="not fetched: 000040480531.xlsx"):
        ms.read(tmp_path, verify=verified.append)


def test_fetch_refuses_an_answer_that_is_not_a_workbook(tmp_path):
    class Page:
        def get(self, url):
            return b"<p>not a workbook</p>", {}

    with pytest.raises(ms.Refused, match="other than an xlsx"):
        ms.fetch(tmp_path, Page())


# ---- the load --------------------------------------------------------------------------------------------------------------------------
def test_a_load_writes_every_table_with_dlts_load_id(tmp_path):
    data = _data()
    load_id = _load(tmp_path, data)
    for t in ms.TABLES:
        assert _query(
            tmp_path,
            f"SELECT count(*), count(DISTINCT _dlt_load_id), min(_dlt_load_id) FROM public_data.{t}",
        ) == [(len(data[t]), 1, load_id)], t
    assert _query(
        tmp_path,
        "SELECT DISTINCT source_id, load_batch_id FROM public_data.estat_manufactures_2020_municipality",
    ) == [("estat_census_manufactures_2020", 7)]
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [
        (load_id, ms.PIPELINE, 0)
    ]
    # the national figure as a reader takes it: the national row, never a sum over municipalities; a suppressed cell is unknown
    assert _query(
        tmp_path,
        "SELECT value FROM public_data.estat_manufacturing_2025_municipality "
        "WHERE municipality_code = '00000' AND industry_code = '00' AND indicator_code = '000040480531_003'",
    ) == [(500000.0,)]
    assert _query(
        tmp_path,
        "SELECT count(*) FROM public_data.estat_housing_2023_municipality WHERE suppressed AND value IS NULL AND mark IS NOT NULL",
    ) == [(12,)]


def test_the_columns_are_the_declared_ones_in_their_order(tmp_path):
    _load(tmp_path, _data())
    for t in ms.TABLES:
        cols = [
            c
            for (c,) in _query(
                tmp_path,
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' "
                f"AND table_name = '{t}' ORDER BY ordinal_position",
            )
        ]
        assert cols == list(ms.COLUMNS[t]), t


def test_every_table_is_replaced_through_a_staging_copy_and_the_frozen_schema_refuses_a_new_column(
    tmp_path,
):
    _load(tmp_path, _data(batch=7), run=1)
    second = _load(tmp_path, _data(batch=8), run=2)
    assert _query(
        tmp_path,
        "SELECT DISTINCT load_batch_id, _dlt_load_id FROM public_data.estat_housing_2023_municipality",
    ) == [(8, second)]
    tables = {
        f"{s}.{t}"
        for s, t in _query(
            tmp_path, "SELECT table_schema, table_name FROM information_schema.tables"
        )
        if s in ("public_data", "staging")
    }
    assert tables <= set(ms.RELATIONS) and {f"staging.{t}" for t in ms.TABLES} <= tables
    before = _query(
        tmp_path,
        "SELECT * FROM public_data.estat_housing_2023_municipality ORDER BY municipality_code, indicator_code",
    )

    def extra(data):
        for row in data[ms.DATA_TABLES[0]]:
            row["extra_column"] = "x"

    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, _data(batch=9, mutate=extra), run=3)
    assert (
        _query(
            tmp_path,
            "SELECT * FROM public_data.estat_housing_2023_municipality ORDER BY municipality_code, indicator_code",
        )
        == before
    )
    with pytest.raises(ms.Refused, match="every table"):
        ms.ec.source(
            {t: v for t, v in _data().items() if t != ms.LOOKUPS[0]}, ms.PIPELINE, ms.COLUMNS
        )


def test_the_landed_check_counts_every_table_by_its_own_name_and_runs_on_duckdb(tmp_path):
    import re

    from dt.db import bind

    named = re.findall(
        r"SELECT \d+(?: o)?, '(\w+)'(?: t)?, count\(\*\)(?: n)? FROM public_data\.(\w+) WHERE",
        ms.LANDED_SQL,
    )
    assert [a for a, _ in named] == [b for _, b in named] == list(ms.TABLES)
    data = _data()
    load_id = _load(tmp_path, data)
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        (got,) = c.execute(bind(ms.LANDED_SQL, {"load": load_id})).fetchone()
    assert got == ms.expected_landed({t: len(data[t]) for t in ms.TABLES})


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
def test_the_load_needs_an_explicit_write_and_layouts_checked_against_the_published_workbooks(
    monkeypatch,
):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        ms.main(["--load"])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert ms.unchecked() == [f["stat_inf_id"] for ds in ms.DATASETS.values() for f in ds["files"]]
    with pytest.raises(SystemExit, match="have not been checked against the published workbooks"):
        ms.main(["--load"])
    assert {r for r, p in ms.PRIVILEGES if p == "TRUNCATE"} == {
        f"{s}.{t}" for s in ("public_data", "staging") for t in ms.TABLES
    }
    assert {r for r, p in ms.PRIVILEGES if p == "INSERT"} == set(ms.RELATIONS)


def test_the_preflight_names_this_loader_and_its_relations():
    asked = []

    def query(sql, params):
        asked.append(params)
        return "public_data.estat_housing_2023_municipality" if len(asked) == 1 else ""

    with pytest.raises(
        SystemExit,
        match=r"\[estat_municipal_stats\] missing: public_data.estat_housing_2023_municipality",
    ):
        ms.ec.preflight(query, ms.RELATIONS, ms.PRIVILEGES, ms.PIPELINE)
    assert asked == [[list(ms.RELATIONS)]]


def test_the_catalogue_rows_carry_the_licence_the_attribution_and_the_comparability():
    from dt.db import bind

    for key, ds in ms.DATASETS.items():
        sql = bind(ms.CATALOGUE_SQL, ms.catalogue_params(ds, 123, "2026-12-16"))
        assert (
            ds["source_id"] in sql
            and ms.TERMS_URL in sql
            and ds["attribution"] in sql
            and "CC-BY-4.0" in sql
        ), key
        assert f"municipality codes as of {ds['code_vintage']}" in sql and "not remapped" in sql
        assert (ms.COMPARABILITY in sql) == (key in ms.MANUFACTURING)


def test_the_tables_written_out_are_the_ones_datasets_names():
    assert ms.DATA_TABLES == tuple(ds["table"] for ds in ms.DATASETS.values())
    assert ms.LOOKUPS == tuple(ds["lookup"] for ds in ms.DATASETS.values())
    assert ms.DATASET_OF == {ds["table"]: k for k, ds in ms.DATASETS.items()} | {
        ds["lookup"]: k for k, ds in ms.DATASETS.items()
    }


def test_the_attributions_are_the_sources_own_verbatim():
    assert (
        ms.ATTRIBUTION_HOUSING
        == "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u7d71\u8a08\u5c40\u300c\u4ee4\u548c5\u5e74\u4f4f\u5b85\u30fb\u571f\u5730\u7d71\u8a08\u8abf\u67fb\u300d\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )
    assert (
        ms.ATTRIBUTION_MANUFACTURES_2020
        == "\u51fa\u5178\uff1a\u7d4c\u6e08\u7523\u696d\u7701\u300c2020\u5e74\u5de5\u696d\u7d71\u8a08\u8abf\u67fb\u300d\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )
    assert ms.ATTRIBUTION_MANUFACTURING_2025 == (
        "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u30fb\u7d4c\u6e08\u7523\u696d\u7701\u300c2025\u5e74\u7d4c\u6e08\u69cb\u9020\u5b9f\u614b\u8abf\u67fb\uff08\u88fd\u9020\u696d\u4e8b\u696d\u6240\u8abf\u67fb\uff09\u300d\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )
    assert [f["stat_inf_id"] for f in ms.DATASETS[ms.HOUSING]["files"]] == [
        "000040209842",
        "000040209854",
        "000040209857",
        "000040209867",
        "000040209891",
        "000040209909",
    ]
