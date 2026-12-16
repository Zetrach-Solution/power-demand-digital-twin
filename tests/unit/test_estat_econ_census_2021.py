"""dt/ingest/estat_econ_census_2021.py: the 2021 Economic Census on the half mesh (e-Stat T001162 and T001165), read from the published zips and
loaded through dlt on its duckdb destination in tmp_path: no server, no network.

The fixtures (tests/fixtures/estat_econ_census_2021/) are a few synthetic half meshes of first-level meshes 5339 and 5340 in the layout of the
published text files. Their Japanese labels are written as @TOKEN@ placeholders, filled here from escapes, so that no literal CJK character is
committed (the language rule); each test encodes the file in Shift-JIS and zips it as e-Stat serves it. What is held: the long form and its
columns; a suppressed value is null with the flag set and never imputed; the mark for no value is 0; the English labels and units; a file that
differs from the profile is refused; a first-level mesh with no file is recorded as none published; every table is replaced whole through a
staging copy in `staging`; the frozen schema refuses a new column; the landed check and the catalogue row are bound.
"""

import io
import json
import pathlib
import zipfile

import dlt
import duckdb
import pytest
from dlt.pipeline.exceptions import PipelineStepFailed

from dt.ingest import estat_econ_census_2021 as ec

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "estat_econ_census_2021"
TOKENS = {
    "@EST@": "\u4e8b\u696d\u6240\u6570",  # number of establishments
    "@EMP@": "\u5f93\u696d\u8005\u6570",  # number of employees
    "@ALL@": "\u5168\u7523\u696d",  # all industries
    "@AGRI@": "\u8fb2\u6797\u6f01\u696d",  # agriculture, forestry and fisheries
    "@MANU@": "\u88fd\u9020\u696d",  # manufacturing
    "@FWE@": "\uff25",  # a full-width E
    "@TILDE@": "\uff5e",  # a full-width tilde
    "@PERSONS@": "\u4eba",  # persons
    "@OVER@": "\u4ee5\u4e0a",  # or more
    "@ORG@": "\u7d4c\u55b6\u7d44\u7e54 \u500b\u4eba",  # organisation type: individual proprietorship
}
SHA = "0" * 64


def _text(name, edit=None):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    for token, ja in TOKENS.items():
        text = text.replace(token, ja)
    return edit(text) if edit else text


def _zip(text, member="tblT001162H5339.txt", encoding="cp932"):
    """A zip as e-Stat serves one: a single text member in Shift-JIS, with CRLF line ends."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(member, text.replace("\n", "\r\n").encode(encoding))
    return buf.getvalue()


def _files():
    return {
        ec.INDUSTRY: [
            ("5339", _zip(_text("tblT001162H5339.txt"))),
            ("5340", _zip(_text("tblT001162H5340.txt"))),
        ],
        ec.SIZE: [("5339", _zip(_text("tblT001165H5339.txt"), member="tblT001165H5339.txt"))],
    }


def _profiles():
    return {s: ec.profile(s, f) for s, f in _files().items()}


def _data(batch=7, mutate=None):
    files = _files()
    data = {
        t: [
            r
            for page in ec.items(t, ec.scan(ec.STATS_OF[t], files[ec.STATS_OF[t]]), batch)
            for r in page
        ]
        for t in ec.DATA_TABLES
    }
    if mutate:
        mutate(data)
    return data | {ec.LOOKUP: ec.lookup_rows(_profiles())}


@pytest.fixture(autouse=True)
def _telemetry(monkeypatch):
    monkeypatch.setenv("RUNTIME__DLTHUB_TELEMETRY", "true")


def _load(tmp_path, data, run=1):
    destination = dlt.destinations.duckdb(
        credentials=str(tmp_path / "warehouse.duckdb"), **ec.destination_options()
    )
    return ec.run(data, destination, tmp_path / f"work_{run}")


def _query(tmp_path, sql):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        return c.execute(sql).fetchall()


# ---- reading ---------------------------------------------------------------------------------------------------------------------------
def test_a_file_is_one_row_per_mesh_and_indicator_with_the_bookkeeping_columns_read_past():
    indicators, labels, rows = ec.parse(ec.INDUSTRY, "5339", _zip(_text("tblT001162H5339.txt")))
    assert indicators == tuple(f"T00116200{n}" for n in range(1, 7)) and len(labels) == 6
    assert len(rows) == 3 * 6 and len({(r["mesh_code"], r["indicator_code"]) for r in rows}) == len(
        rows
    )
    assert set(rows[0]) == {"mesh_code", "survey_year", "indicator_code", "value", "suppressed"}
    assert {r["survey_year"] for r in rows} == {2021} and {r["mesh_code"] for r in rows} == {
        "533900011",
        "533900012",
        "533900013",
    }


def test_a_suppressed_value_is_null_and_flagged_and_the_none_mark_is_zero():
    _, _, rows = ec.parse(ec.INDUSTRY, "5339", _zip(_text("tblT001162H5339.txt")))
    cell = {(r["mesh_code"], r["indicator_code"]): (r["value"], r["suppressed"]) for r in rows}
    assert cell["533900012", "T001162001"] == (None, True)  # '*': kept secret, never imputed
    assert cell["533900012", "T001162002"] == (0, False)  # '-': no such value
    assert cell["533900011", "T001162004"] == (120, False)
    _, _, size = ec.parse(ec.SIZE, "5339", _zip(_text("tblT001165H5339.txt")))
    assert [(r["value"], r["suppressed"]) for r in size if r["indicator_code"] == "T001165006"] == [
        (None, True),
        (2, False),
    ]  # 'X'


def test_utf8_is_read_as_well_as_shift_jis():
    assert (
        ec.parse(ec.INDUSTRY, "5340", _zip(_text("tblT001162H5340.txt"), encoding="utf-8"))[2]
        == ec.parse(ec.INDUSTRY, "5340", _zip(_text("tblT001162H5340.txt")))[2]
    )


def test_the_english_labels_and_units_are_composed_from_the_published_labels():
    lookup = {r["indicator_code"]: r for r in ec.lookup_rows(_profiles())}
    assert [
        (lookup[f"T00116200{n}"]["label_en"], lookup[f"T00116200{n}"]["unit"]) for n in range(1, 7)
    ] == [
        ("establishments, all industries", "establishments"),
        (
            "establishments, industries A to B (agriculture and forestry to fisheries)",
            "establishments",
        ),
        ("establishments, industry E (manufacturing)", "establishments"),
        ("employees, all industries", "persons"),
        ("employees, industries A to B (agriculture and forestry to fisheries)", "persons"),
        ("employees, industry E (manufacturing)", "persons"),
    ]
    assert [
        (lookup[f"T00116500{n}"]["label_en"], lookup[f"T00116500{n}"]["unit"]) for n in range(1, 7)
    ] == [
        ("establishments, employee-size band 1 to 4 persons", "establishments"),
        ("establishments, employee-size band 300 persons or more", "establishments"),
        ("employees, employee-size band 1 to 4 persons", "persons"),
        ("employees, employee-size band 300 persons or more", "persons"),
        (
            None,
            "establishments",
        ),  # a label the terms do not cover: no English rather than a wrong one
        (None, None),
    ]
    assert (
        lookup["T001162004"]["label_ja"] == TOKENS["@EMP@"] + "(" + TOKENS["@ALL@"] + ")"
    )  # the published label, verbatim
    assert [r["column_no"] for r in ec.lookup_rows(_profiles()) if r["stats_id"] == ec.SIZE] == [
        1,
        2,
        3,
        4,
        5,
        6,
    ]


def test_an_english_label_two_indicators_would_share_is_left_empty():
    p = _profiles()
    p[ec.INDUSTRY]["labels"] = (p[ec.INDUSTRY]["labels"][0],) * 2 + p[ec.INDUSTRY]["labels"][2:]
    lookup = {r["indicator_code"]: r["label_en"] for r in ec.lookup_rows(p)}
    assert lookup["T001162001"] is None and lookup["T001162002"] is None and lookup["T001162003"]


def test_the_staged_indicators_and_the_national_totals_the_check_prints():
    profiles = _profiles()
    assert ec.staged_indicators(ec.lookup_rows(profiles)) == {
        "establishments": "T001162001",
        "employees": "T001162004",
        "employees_manufacturing": "T001162006",
    }
    assert (
        profiles[ec.INDUSTRY]["meshes"] == 5
        and profiles[ec.INDUSTRY]["rows"] == 30
        and profiles[ec.INDUSTRY]["suppressed"] == 4
    )
    lines = ec.summary(profiles, {ec.INDUSTRY: [], ec.SIZE: ["5340"]})
    assert lines[:2] == [
        "T001162: 5 meshes, 6 indicators, 30 rows, 4 suppressed; none published for 0: -",
        "T001165: 2 meshes, 6 indicators, 12 rows, 1 suppressed; none published for 1: 5340",
    ]
    assert lines[2:5] == [
        "T001162 establishments (T001162001): 42",
        "T001162 employees (T001162004): 505",
        "T001162 employees_manufacturing (T001162006): 145",
    ]
    assert lines[5] == "no English label: T001165005 T001165006"


def test_the_tables_written_out_are_the_ones_stats_names():
    assert ec.DATA_TABLES == tuple(s["table"] for s in ec.STATS.values())
    assert ec.STATS_OF == {s["table"]: stats_id for stats_id, s in ec.STATS.items()}


def test_the_attribution_is_the_sources_own_verbatim():
    assert ec.ATTRIBUTION == (
        "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u30fb\u7d4c\u6e08\u7523\u696d\u7701\u300c\u4ee4\u548c3\u5e74\u7d4c\u6e08\u30bb\u30f3\u30b5\u30b9"
        "\u2010\u6d3b\u52d5\u8abf\u67fb\u300d\u5730\u57df\u30e1\u30c3\u30b7\u30e5\u7d71\u8a08\uff08e-Stat \u7d71\u8a08\u5730\u7406\u60c5\u5831"
        "\u30b7\u30b9\u30c6\u30e0\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
    )
    assert len(ec.FIRST_LEVEL) == len(set(ec.FIRST_LEVEL)) == 174 and all(
        len(c) == 4 and c.isdigit() for c in ec.FIRST_LEVEL
    )


@pytest.mark.parametrize(
    "build, match",
    [
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace("10,1,2", "10,1,n/a"))),
            ),
            "neither a whole",
        ),
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace(",5,-,1,", ",5,,1,"))),
            ),
            "neither a whole",
        ),
        (
            lambda: ec.parse(ec.INDUSTRY, "5340", _zip(_text("tblT001162H5339.txt"))),
            "not a 9-digit mesh code in first-level mesh 5340",
        ),
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace("533900013", "533900011"))),
            ),
            "repeats",
        ),
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace("T001162006", "T001165006"))),
            ),
            "not distinct",
        ),
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace("KEY_CODE", "CODE"))),
            ),
            "not KEY_CODE",
        ),
        (
            lambda: ec.parse(
                ec.INDUSTRY,
                "5339",
                _zip(_text("tblT001162H5339.txt", lambda t: t.replace(",40\n", ",40,1\n"))),
            ),
            "fields",
        ),
        (lambda: ec.parse(ec.INDUSTRY, "5339", b"not a zip"), "not a zip"),
        (
            lambda: list(
                ec.scan(
                    ec.INDUSTRY,
                    [
                        ("5339", _zip(_text("tblT001162H5339.txt"))),
                        ("5340", _zip(_text("tblT001162H5340.txt", lambda t: t.replace("(", "[")))),
                    ],
                )
            ),
            "differ",
        ),
    ],
)
def test_a_file_that_differs_from_the_profile_is_refused(build, match):
    with pytest.raises(ec.Refused, match=match):
        build()


# ---- the files on disk -------------------------------------------------------------------------------------------------------------------
class _Client:
    """The polite client's interface, with e-Stat's two answers: a zip, or no file (an empty body is refused by the real client)."""

    def __init__(self, published):
        self.published, self.asked = published, []

    def get(self, url):
        self.asked.append(url)
        for (stats_id, code), raw in self.published.items():
            if f"statsId={stats_id}&code={code}&" in url:
                return raw, {}
        raise RuntimeError(f"{url}: empty body")


def test_fetch_keeps_each_file_records_the_codes_with_none_and_asks_only_for_what_is_missing(
    tmp_path,
):
    import datetime as dt

    published = {
        (ec.INDUSTRY, "5339"): _zip(_text("tblT001162H5339.txt")),
        (ec.SIZE, "5339"): _zip(_text("tblT001165H5339.txt")),
    }
    client = _Client(published)
    record = ec.fetch(
        tmp_path, client, codes=("5339", "5340"), now=dt.datetime(2026, 12, 16, tzinfo=dt.UTC)
    )
    base = tmp_path / "data" / "estat" / "econ_census_2021"
    assert (base / ec.INDUSTRY / "tblT001162_5339.zip").read_bytes() == published[
        ec.INDUSTRY, "5339"
    ]
    assert (base / ec.INDUSTRY / "tblT001162_5340.none").read_bytes() == b""
    assert record["none_published"] == {ec.INDUSTRY: ["5340"], ec.SIZE: ["5340"]}
    assert (
        json.loads((base / "retrieval.json").read_text(encoding="utf-8"))["retrieved_at"]
        == "2026-12-16T00:00:00+00:00"
    )
    assert client.asked == [
        ec.FILE_URL.format(stats_id=s, code=c) for s in ec.STATS for c in ("5339", "5340")
    ]
    ec.fetch(tmp_path, client, codes=("5339", "5340"))
    assert len(client.asked) == 4  # nothing asked twice


def test_fetch_stops_on_any_other_failure(tmp_path):
    class Refusing:
        def get(self, url):
            raise RuntimeError(f"{url}: refused by robots.txt (or robots.txt could not be read)")

    with pytest.raises(RuntimeError, match="robots"):
        ec.fetch(tmp_path, Refusing(), codes=("5339",))


def test_read_needs_every_first_level_mesh_fetched_and_every_file_pinned(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "FIRST_LEVEL", ("5339", "5340"))
    published = {
        (ec.INDUSTRY, "5339"): _zip(_text("tblT001162H5339.txt")),
        (ec.SIZE, "5339"): _zip(_text("tblT001165H5339.txt")),
    }
    with pytest.raises(SystemExit, match="not fetched for 5339, 5340"):
        ec.read(tmp_path, verify=lambda p: None)
    ec.fetch(tmp_path, _Client(published), codes=ec.FIRST_LEVEL)
    verified = []
    pinned = ec.read(tmp_path, verify=verified.append)
    assert [c for c, _ in pinned[ec.INDUSTRY][0]] == ["5339"] and pinned[ec.INDUSTRY][1] == ["5340"]
    assert len(verified) == 4  # the zips and the .none files alike
    with pytest.raises(ValueError, match="not pinned"):
        ec.read(tmp_path, verify=lambda p: (_ for _ in ()).throw(ValueError("not pinned")))


# ---- the load --------------------------------------------------------------------------------------------------------------------------
def test_a_load_writes_every_table_with_dlts_load_id(tmp_path):
    data = _data()
    load_id = _load(tmp_path, data)
    for t in ec.TABLES:
        assert _query(
            tmp_path,
            f"SELECT count(*), count(DISTINCT _dlt_load_id), min(_dlt_load_id) FROM public_data.{t}",
        ) == [(len(data[t]), 1, load_id)], t
    assert _query(
        tmp_path,
        f"SELECT DISTINCT source_id, source_sha256 <> '{SHA}', load_batch_id FROM public_data.{ec.DATA_TABLES[0]}",
    ) == [("estat_t001162_2021", True, 7)]
    assert _query(
        tmp_path, f"SELECT count(DISTINCT source_sha256) FROM public_data.{ec.DATA_TABLES[0]}"
    ) == [(2,)]  # one per file
    assert _query(tmp_path, "SELECT load_id, schema_name, status FROM public_data._dlt_loads") == [
        (load_id, ec.PIPELINE, 0)
    ]
    # the national figure, as a reader takes it: the published values; a suppressed cell is counted as unknown, never as a number
    assert _query(
        tmp_path,
        f"SELECT sum(value), count(*) FILTER (WHERE suppressed), count(*) FILTER (WHERE value IS NULL) "
        f"FROM public_data.{ec.DATA_TABLES[0]} WHERE indicator_code = 'T001162004'",
    ) == [(505, 1, 1)]


def test_the_columns_are_the_declared_ones_in_their_order(tmp_path):
    _load(tmp_path, _data())
    for t in ec.TABLES:
        cols = [
            c
            for (c,) in _query(
                tmp_path,
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public_data' "
                f"AND table_name = '{t}' ORDER BY ordinal_position",
            )
        ]
        assert cols == list(ec.COLUMNS[t]), t


def test_a_data_table_is_fed_one_file_at_a_time(tmp_path):
    files = _files()[ec.INDUSTRY]
    pages = ec.items(ec.DATA_TABLES[0], ec.scan(ec.INDUSTRY, files), 7)
    assert not isinstance(pages, list) and [len(p) for p in pages] == [18, 12]
    data = {
        t: ec.items(t, ec.scan(ec.STATS_OF[t], _files()[ec.STATS_OF[t]]), 7) for t in ec.DATA_TABLES
    } | {ec.LOOKUP: ec.lookup_rows(_profiles())}
    _load(tmp_path, data)  # the generators themselves, as the operator's run passes them
    assert _query(tmp_path, f"SELECT count(*) FROM public_data.{ec.DATA_TABLES[1]}") == [(12,)]


def test_every_table_is_replaced_through_a_staging_copy_in_the_scratch_schema(tmp_path):
    _load(tmp_path, _data(batch=7), run=1)
    second = _load(tmp_path, _data(batch=8), run=2)
    assert _query(
        tmp_path,
        f"SELECT DISTINCT load_batch_id, _dlt_load_id FROM public_data.{ec.DATA_TABLES[0]}",
    ) == [(8, second)]
    assert _query(tmp_path, f"SELECT count(*) FROM public_data.{ec.LOOKUP}") == [
        (12,)
    ]  # replaced, not appended
    tables = {
        f"{s}.{t}"
        for s, t in _query(
            tmp_path, "SELECT table_schema, table_name FROM information_schema.tables"
        )
        if s in ("public_data", "staging")
    }
    assert tables <= set(ec.RELATIONS)
    assert {f"staging.{t}" for t in ec.TABLES} <= tables


def test_a_refused_source_loads_nothing_and_the_frozen_schema_refuses_a_new_column(tmp_path):
    _load(tmp_path, _data())
    before = _query(
        tmp_path,
        f"SELECT * FROM public_data.{ec.DATA_TABLES[0]} ORDER BY mesh_code, indicator_code",
    )
    with pytest.raises(ec.Refused, match="every table"):
        ec.source({t: v for t, v in _data().items() if t != ec.LOOKUP})

    def extra(data):
        for row in data[ec.DATA_TABLES[0]]:
            row["extra_column"] = "x"

    with pytest.raises(PipelineStepFailed, match="extra_column"):
        _load(tmp_path, _data(batch=8, mutate=extra), run=2)
    assert (
        _query(
            tmp_path,
            f"SELECT * FROM public_data.{ec.DATA_TABLES[0]} ORDER BY mesh_code, indicator_code",
        )
        == before
    )


def test_the_load_needs_an_explicit_write_and_the_privileges_checked_are_what_dlt_runs(monkeypatch):
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    with pytest.raises(SystemExit, match="ALLOW_DB_WRITE=1"):
        ec.main(["--load"])
    assert {r for r, p in ec.PRIVILEGES if p == "TRUNCATE"} == {
        f"{s}.{t}" for s in ("public_data", "staging") for t in ec.TABLES
    }
    assert {r for r, p in ec.PRIVILEGES if p == "INSERT"} == set(ec.RELATIONS)


def test_the_landed_check_counts_every_table_by_its_own_name_and_runs_on_duckdb(tmp_path):
    import re

    from dt.db import bind

    named = re.findall(
        r"SELECT \d+(?: o)?, '(\w+)'(?: t)?, count\(\*\)(?: n)? FROM public_data\.(\w+) WHERE",
        ec.LANDED_SQL,
    )
    assert [a for a, _ in named] == [b for _, b in named] == list(ec.TABLES)
    data = _data()
    load_id = _load(tmp_path, data)
    with duckdb.connect(str(tmp_path / "warehouse.duckdb"), read_only=True) as c:
        (got,) = c.execute(bind(ec.LANDED_SQL, {"load": load_id})).fetchone()
    assert got == ec.expected_landed({t: len(data[t]) for t in ec.TABLES})


def test_the_catalogue_rows_carry_the_licence_attribution_and_the_codes_with_no_file():
    from dt.db import bind

    for stats_id, item in ec.STATS.items():
        sql = bind(ec.CATALOGUE_SQL, ec.catalogue_params(stats_id, 2, 123, ["5340"], "2026-12-16"))
        assert (
            item["source_id"] in sql
            and ec.TERMS_URL in sql
            and ec.ATTRIBUTION in sql
            and "CC-BY-4.0" in sql
        )
        assert (
            f"statsId={stats_id}&code=<first-level mesh>" in sql
            and "none published for 1 first-level meshes: 5340" in sql
        )
        assert f"data/estat/econ_census_2021/{stats_id}/" in sql
